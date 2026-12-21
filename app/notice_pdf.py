"""Letterheaded PDF rendering for statutory notices (HRRS Act Sec. 10(2)).

HTML is the delivery channel; the PDF is the signed record. The document
follows the society's statutory export conventions:

    [society identity header -- Sec. 10(2), Rule 6]      <- every PDF export
    Notice title + priority / issued / status metadata
    Notice body (markdown rendered to printable lines)
    Office-bearer endorsement block
        - published: ruled lines with printed name, designation and the
          date each endorser signed (two signatures gate publication)
        - draft: explicit "awaiting signatures" statement
    [running footer: title, notice, Sec. 10(2) & Rule 6, Page x of y]

Pure Python on top of the shared canvas in ``app.pdf`` -- no PDF dependency.
"""

from __future__ import annotations

import re
from datetime import date

from .pdf import FONT_BOLD, LABEL, MARGIN, Canvas
from .reports import ANNOUNCEMENT_PRIORITY_LABELS, DESIGNATION_LABELS


def _plain_lines(markdown_src: str) -> list[str]:
    """Minimal markdown -> printable lines (headings, emphasis, lists, links)."""
    lines: list[str] = []
    for raw in (markdown_src or "").splitlines():
        line = raw.rstrip()
        if not line.strip():
            lines.append("")
            continue
        line = re.sub(r"^#{1,6}\s*", "", line)
        line = re.sub(r"\*\*(.+?)\*\*", r"\1", line)
        line = re.sub(r"\*(.+?)\*", r"\1", line)
        line = re.sub(r"`(.+?)`", r"\1", line)
        line = re.sub(r"\[([^\]]+)\]\(([^)]+)\)", r"\1 (\2)", line)
        line = re.sub(r"^\s*[-*+]\s+", "\u2022 ", line)
        lines.append(line)
    return lines


def _endorsement_block(c: Canvas, endorsements: list[dict],
                       status: str = "DRAFT") -> None:
    """Ruled signature lines with printed name, designation and sign date."""
    c.section("Office-bearer endorsements")
    if not endorsements:
        if status == "PUBLISHED":
            c.paragraph(
                "Issued before the two-signature gate came into force; "
                "office-bearer signatures are pending on this legacy notice.",
                size=9, leading=12.5, color=LABEL,
            )
        else:
            c.paragraph(
                "Awaiting signatures: 0 of 2 office-bearer endorsements. This "
                "draft is not valid for circulation until two distinct Governing "
                "Body members have signed it.",
                size=9, leading=12.5, color=LABEL,
            )
        c.advance(8)
        return

    sigs = [
        {
            "name": e["full_name"],
            "label": DESIGNATION_LABELS.get(
                e["designation"],
                (e["designation"] or "").replace("_", " ").title(),
            ),
            "date": (e.get("endorsed_at") or "")[:10] or "-",
        }
        for e in endorsements
    ]
    c.paragraph(
        f"{len(sigs)} of 2 required office-bearer signatures recorded "
        "(two-bearer verification as under Rule 23).",
        size=8.5, leading=11.5, color=LABEL,
    )
    c.advance(6)

    per_row = 3
    cell_h = 74
    for i in range(0, len(sigs), per_row):
        row = sigs[i:i + per_row]
        c.ensure(cell_h + 12)
        top = c.y
        colw = c.content_width / len(row)
        for j, sig in enumerate(row):
            x = MARGIN + j * colw
            line_y = top - 30
            c.rule(x, x + colw - 26, line_y, width=0.9)
            c.text(x, line_y - 13, sig["name"], size=9.5, font=FONT_BOLD)
            c.text(x, line_y - 25, sig["label"], size=8.5, color=LABEL)
            c.text(x, line_y - 37, f"Signed: {sig['date']}", size=8, color=LABEL)
        c.y = top - cell_h
    c.advance(6)


def build_notice_pdf(announcement: dict, society: dict | None,
                     endorsements: list[dict],
                     issuer: str | None = None) -> bytes:
    """Assemble a complete, valid PDF for one notice.

    ``endorsements`` rows carry ``full_name``, ``designation`` and
    ``endorsed_at`` (empty list for an unsigned draft).
    """
    society = society or {}
    c = Canvas()
    c.letterhead(society)

    # Title block + statutory metadata (issuance authority Sec. 10(2), Rule 6)
    c.text(MARGIN, c.y, announcement["title"], size=14, font=FONT_BOLD)
    c.advance(19)
    issued = (announcement.get("published_at") or "")[:10]
    priority = ANNOUNCEMENT_PRIORITY_LABELS.get(
        announcement.get("priority", "GENERAL"),
        announcement.get("priority", "GENERAL"),
    )
    c.text(
        MARGIN, c.y,
        f"Priority: {priority}  |  Issued: {issued or '-'}  |  "
        f"Status: {announcement.get('status', '-')}",
        size=9.5,
    )
    c.advance(13)
    if issuer:
        c.text(MARGIN, c.y, f"Issued by: {issuer}", size=8.5, color=LABEL)
        c.advance(14)
    c.advance(4)

    # Notice body
    for line in _plain_lines(announcement.get("body_markdown", "")):
        if not line:
            c.advance(6)
            continue
        c.paragraph(line, size=9.5, leading=13)
        c.advance(4)

    c.advance(6)
    _endorsement_block(c, endorsements, status=announcement.get("status", "DRAFT"))

    c.paragraph(
        f"Generated on {date.today().isoformat()} from the society portal. "
        "This PDF is the signed record of the notice; the HTML page is its "
        "delivery channel.",
        size=7.5, color=LABEL, leading=10,
    )
    footer = f"{announcement['title']} | Notice | Sec. 10(2) & Rule 6"
    c.stamp_footer(c.page_count, footer)
    return c.assemble()
