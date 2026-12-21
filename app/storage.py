"""File storage, path containment security, and statutory age utilities (SRS 9.1).

Enforces:
- Path traversal prevention using strict is_relative_to(UPLOAD_DIR) validation
- Pure-Python minimal PDF generator for archival documents
- Canonical HRRS Act 2012 Sec. 16(i) age calculation with February 29 leap-day handling
"""

from __future__ import annotations

import shutil
from datetime import date
from pathlib import Path

from fastapi import HTTPException, UploadFile, status

from . import config


def is_at_least_21(dob: date, today: date) -> bool:
    """Sec. 16(i): Member must have completed 21 years of age on admission date.
    Correctly handles Feb 29 leap day births when the 21st anniversary is non-leap.
    """
    try:
        twenty_first = dob.replace(year=dob.year + 21)
    except ValueError:
        # Born on Feb 29; 21 years later is not a leap year, so anniversary is Feb 28
        twenty_first = dob.replace(year=dob.year + 21, day=28)
    return twenty_first <= today


def get_safe_upload_path(storage_path: str | None) -> Path | None:
    """Safely resolve an upload/storage path against UPLOAD_DIR.
    Returns None if the path attempts directory traversal or escapes UPLOAD_DIR.
    """
    if not storage_path:
        return None
    # Normalize slashes and strip leading slashes
    clean = storage_path.replace("\\", "/").strip("/")
    if clean.startswith("uploads/"):
        clean = clean[len("uploads/"):]
    target = (config.UPLOAD_DIR / clean).resolve()
    base = config.UPLOAD_DIR.resolve()
    try:
        if not target.is_relative_to(base):
            return None
    except AttributeError:
        # Fallback for Python < 3.9 if ever needed
        if not str(target).startswith(str(base)):
            return None
    return target


_SYNTH_MARKER = "Official Society Document Vault - Pramana Production Node"


def _pdf_escape(text: str) -> str:
    return text.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")


def _synthesize_pdf(title: str, category: str, version: int, checksum: str,
                    signatures: list[dict] | None) -> bytes:
    """Build the placeholder record PDF.

    Without signatures the bytes are identical to the historical placeholder
    (same lines, same coordinates), so existing synthesized files are left
    untouched. With signatures (Sec. 37(2) dual sign-off) a signature block
    carrying name, designation and sign date is appended.
    """
    lines = [
        (16, 770, title),
        (12, 740, f"Category: {category} | Version: v{version}"),
        (10, 715, "Statutory Record under HRRS Act 2012 Sec. 37"),
        (9, 690, f"SHA-256 Checksum: {checksum}"),
        (9, 670, "Haryana Registration and Regulation of Societies Act, 2012"),
        (9, 650, _SYNTH_MARKER),
    ]
    if signatures:
        lines.append((11, 622, "Signature block - Sec. 37(2) dual sign-off:"))
        y = 602
        for sig in signatures:
            lines.append((10, y, f"{sig['name']}, {sig['label']} - signed {sig['date']}"))
            y -= 20
    content = "".join(
        f"BT /F1 {size} Tf 50 {y} Td ({_pdf_escape(text)}) Tj ET\n"
        for size, y, text in lines
    )
    bcontent = content.encode("latin1", "replace")
    objects = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 595 842] /Contents 4 0 R "
        b"/Resources << /Font << /F1 5 0 R >> >> >>",
        b"<< /Length " + str(len(bcontent)).encode("ascii") + b" >>\nstream\n"
        + bcontent + b"endstream",
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
    ]
    body = b"%PDF-1.4\n"
    offsets = []
    for i, obj in enumerate(objects, start=1):
        offsets.append(len(body))
        body += f"{i} 0 obj\n".encode("ascii") + obj + b"\nendobj\n"
    xref_offset = len(body)
    xref = f"xref\n0 {len(objects) + 1}\n0000000000 65535 f \n".encode("ascii")
    for off in offsets:
        xref += f"{off:010d} 00000 n \n".encode("ascii")
    xref += (f"trailer\n<< /Size {len(objects) + 1} /Root 1 0 R >>\n"
             f"startxref\n{xref_offset}\n%%EOF\n").encode("ascii")
    return body + xref


def ensure_pdf_file_exists(target_path: Path, title: str, category: str, version: int,
                           checksum: str,
                           signatures: list[dict] | None = None) -> None:
    """Ensure a document version PDF exists on disk, synthesizing it if not.

    Uploaded archival files (no synthesis marker) are never touched. A
    synthesized placeholder is regenerated when its signature state changes,
    so a minutes PDF picks up the Chairman + Secretary block as soon as the
    dual sign-off completes (Sec. 37(2)).
    """
    expected = _synthesize_pdf(title, category, version, checksum, signatures)
    if target_path.exists() and target_path.is_file():
        current = target_path.read_bytes()
        if _SYNTH_MARKER.encode("latin1") not in current[:2048]:
            return  # uploaded archival record -- never rewritten
        if current == expected:
            return
    target_path.parent.mkdir(parents=True, exist_ok=True)
    target_path.write_bytes(expected)


def calculate_statutory_quorum(active_members: int) -> int:
    """HRRS Rules 2012 Rule 16: Minimum 40% quorum of voting members.
    Enforces exact legal ceiling arithmetic: ceil(0.40 * N) = (2 * N + 4) // 5.
    Prevents truncation artifacts where 40% of 41 (16.4) incorrectly truncates to 16 (39.02%).
    """
    if active_members <= 0:
        return 0
    return (2 * active_members + 4) // 5


def term_progress(start: date, end: date, today: date) -> tuple[int, int, int]:
    """Returns (elapsed_pct, days_left, total_days) with half-up rounding and zero-division guard."""
    total = max((end - start).days, 1)
    elapsed = min(max((today - start).days, 0), total)
    pct = (elapsed * 100 + total // 2) // total
    return pct, max(total - elapsed, 0), total


def compute_taleb_diagnostics(durations: list[float]) -> dict:
    """Nassim Nicholas Taleb Extremistan & Fat-Tail Diagnostics (Pramāna Sovereign Standard).

    Computes:
    - Sample size (N)
    - Mean and Median (p50)
    - p90 percentile
    - Maximum-to-Sum Ratio: R_n = X_max / sum(X_i)
    - Mean Absolute Deviation: MAD = sum(|X_i - Mean|) / N
    - Relative MAD: MAD / Mean (robust dispersion ratio)
    - Is Extremistan: True if R_n >= 0.15 (indicating heavy tail / chronic asset monopolization)
    """
    if not durations:
        return {
            "count": 0, "mean": 0.0, "median": 0.0, "p90": 0.0,
            "max": 0.0, "r_n": 0.0, "mad": 0.0, "rel_mad": 0.0, "is_extremistan": False,
        }
    sorted_d = sorted(durations)
    n = len(sorted_d)
    total_sum = sum(sorted_d)
    mean_val = total_sum / n
    max_val = sorted_d[-1]
    r_n = (max_val / total_sum) if total_sum > 0 else 0.0

    # Median (p50)
    mid = n // 2
    median_val = sorted_d[mid] if n % 2 != 0 else (sorted_d[mid - 1] + sorted_d[mid]) / 2.0

    # p90
    p90_idx = int(0.90 * (n - 1))
    p90_val = sorted_d[p90_idx]

    # Mean Absolute Deviation (MAD)
    mad_val = sum(abs(x - mean_val) for x in sorted_d) / n
    rel_mad = (mad_val / mean_val) if mean_val > 0 else 0.0

    # Taleb Extremistan threshold: R_n >= 0.15 indicates single event dominance
    is_extremistan = r_n >= 0.15
    return {
        "count": n,
        "mean": round(mean_val, 2),
        "median": round(median_val, 2),
        "p90": round(p90_val, 2),
        "max": round(max_val, 2),
        "r_n": round(r_n, 4),
        "mad": round(mad_val, 2),
        "rel_mad": round(rel_mad, 4),
        "is_extremistan": is_extremistan,
    }

