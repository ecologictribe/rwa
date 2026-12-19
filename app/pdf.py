"""Shared A4 PDF engine -- pure Python, no third-party PDF dependency.

Two documents in this project are assembled by hand (objects, content streams
and a correct xref table) so the project keeps its "no heavy PDF dependency"
posture (see ``storage.ensure_pdf_file_exists`` for the older minimal
generator):

- the blank Form-X membership application (``membership_form``)
- the statutory report series (``report_pdf``)

This module owns the primitives both documents need: the A4 canvas with
automatic page breaks, the society identity letterhead required on every PDF
export by Sec. 10(2) / Rule 6, the per-page footer, and the object/xref
assembler.

Coordinates are PDF points, origin bottom-left, A4 portrait 595 x 842.
"""

from __future__ import annotations

import io

# A4 portrait in PDF points.
PAGE_W = 595
PAGE_H = 842
MARGIN = 56
BOTTOM = 64

FONT = "F1"          # Helvetica
FONT_BOLD = "F2"     # Helvetica-Bold

GREY_LINE = "0.62 0.62 0.62"
FAINT_LINE = "0.82 0.82 0.82"
LABEL = "0.22 0.22 0.22"


def escape(s: str) -> str:
    return s.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")


def clean_text(s: str) -> str:
    """Force text into the WinAnsi/latin-1 range the base fonts support."""
    return s.encode("latin-1", "replace").decode("latin-1")


def num(v: float) -> str:
    return f"{v:.2f}".rstrip("0").rstrip(".")


def wrap(text: str, max_chars: int) -> list[str]:
    """Greedy word wrap. Words are never split, so any single word survives
    byte-for-byte in the PDF content stream (which tests rely on)."""
    words = text.split()
    lines: list[str] = []
    cur = ""
    for w in words:
        if not cur:
            cur = w
        elif len(cur) + 1 + len(w) <= max_chars:
            cur += " " + w
        else:
            lines.append(cur)
            cur = w
    if cur:
        lines.append(cur)
    return lines


class Canvas:
    """A4 canvas that opens a new page whenever the cursor crosses ``BOTTOM``."""

    def __init__(self) -> None:
        self._pages: list[list[str]] = [[]]
        self.y = PAGE_H - MARGIN

    # -- low-level operators -------------------------------------------------

    def _raw(self, op: str) -> None:
        self._pages[-1].append(op)

    def _ensure(self, needed: float) -> None:
        if self.y - needed < BOTTOM:
            self._pages.append([])
            self.y = PAGE_H - MARGIN

    def ensure(self, needed: float) -> None:
        """Reserve ``needed`` points of vertical space, opening a new page
        first when the cursor is too close to the bottom margin."""
        self._ensure(needed)

    def text(self, x: float, y: float, s: str, *, size: float = 10,
             font: str = FONT, color: str | None = None) -> None:
        s = escape(clean_text(s))
        if color:
            self._raw(f"{color} rg")
        self._raw(f"BT /{font} {num(size)} Tf {num(x)} {num(y)} Td ({s}) Tj ET")
        if color:
            self._raw("0 0 0 rg")

    def rule(self, x1: float, x2: float, y: float, *,
             width: float = 0.6, color: str = "0 0 0") -> None:
        self._raw(f"{num(width)} w {color} RG {num(x1)} {num(y)} m "
                  f"{num(x2)} {num(y)} l S 0 0 0 RG")

    def box(self, x: float, y: float, w: float, h: float, *,
            width: float = 0.7, color: str = "0 0 0") -> None:
        self._raw(f"{num(width)} w {color} RG {num(x)} {num(y)} {num(w)} "
                  f"{num(h)} re S 0 0 0 RG")

    def fill_box(self, x: float, y: float, w: float, h: float,
                 fill: str) -> None:
        """Solid rectangle (used for table header bands)."""
        self._raw(f"{fill} rg {num(x)} {num(y)} {num(w)} {num(h)} re f 0 0 0 rg")

    # -- layout helpers ------------------------------------------------------

    @property
    def content_width(self) -> float:
        return PAGE_W - 2 * MARGIN

    @property
    def page_count(self) -> int:
        return len(self._pages)

    def advance(self, dy: float) -> None:
        self.y -= dy

    def gap(self, dy: float) -> None:
        """Vertical gap that also respects the page break."""
        self._ensure(dy)
        self.y -= dy

    def section(self, text: str) -> None:
        self._ensure(48)
        self.advance(8)
        self.rule(MARGIN, PAGE_W - MARGIN, self.y, width=0.8, color=FAINT_LINE)
        self.advance(14)
        self.text(MARGIN, self.y, text, size=10.5, font=FONT_BOLD)
        self.advance(18)

    def field(self, label: str, lines: int = 1) -> None:
        self._ensure(20 + lines * 16)
        self.text(MARGIN, self.y, label, size=8.5, color=LABEL)
        self.advance(12)
        for _ in range(lines):
            self.rule(MARGIN, PAGE_W - MARGIN, self.y, width=0.5, color=GREY_LINE)
            self.advance(16)
        self.advance(10)

    def field_row(self, left: str, right: str) -> None:
        gap = 30
        colw = (self.content_width - gap) / 2
        xl = MARGIN
        xr = MARGIN + colw + gap
        self._ensure(36)
        self.text(xl, self.y, left, size=8.5, color=LABEL)
        self.text(xr, self.y, right, size=8.5, color=LABEL)
        self.advance(12)
        self.rule(xl, xl + colw, self.y, width=0.5, color=GREY_LINE)
        self.rule(xr, xr + colw, self.y, width=0.5, color=GREY_LINE)
        self.advance(24)

    def checkbox(self, text: str) -> None:
        max_chars = max(20, int((self.content_width - 16) / (9 * 0.52)))
        lines = wrap(text, max_chars)
        self._ensure(8 + len(lines) * 18)
        self.box(MARGIN, self.y - 7, 9, 9)
        self.text(MARGIN + 16, self.y, lines[0], size=9)
        for line in lines[1:]:
            self.advance(18)
            self.text(MARGIN + 16, self.y, line, size=9)
        self.advance(18)

    def table(self, columns: list[tuple[str, float]], rows: list[list[str]], *,
              size: float = 8, leading: float = 10, pad: float = 4,
              header_fill: str = "0.94 0.94 0.94",
              note: str | None = None) -> None:
        """Draw a table with a shaded header band and hairline row rules.

        ``columns`` is a list of ``(label, weight)``; weights set the relative
        column widths. Cell text is word-wrapped inside its column and the
        header band is redrawn whenever the table breaks across pages.
        """
        total_w = sum(w for _, w in columns) or 1.0
        gap = 8.0
        widths = [(self.content_width - gap * (len(columns) - 1)) * w / total_w
                  for _, w in columns]
        xs = [MARGIN]
        for w in widths[:-1]:
            xs.append(xs[-1] + w + gap)

        def draw_header() -> None:
            h = 16
            self.ensure(h + 20)
            top = self.y
            self.fill_box(MARGIN, top - h, self.content_width, h, header_fill)
            for (label, _), x, w in zip(columns, xs, widths):
                for i, line in enumerate(wrap(label, max(4, int((w - 6) / (size * 0.52))))[:2]):
                    self.text(x + 3, top - h + 9 - i * (leading - 1) - size + 7,
                              line, size=size, font=FONT_BOLD)
            self.rule(MARGIN, PAGE_W - MARGIN, top - h, width=0.7)
            self.y = top - h

        draw_header()
        for row in rows:
            cells = [
                wrap("-" if c is None or c == "" else str(c),
                     max(4, int((w - 6) / (size * 0.52))))
                for c, w in zip(row, widths)
            ]
            n = max((len(c) for c in cells), default=1)
            h = n * leading + 2 * pad
            if self.y - h < BOTTOM:
                self._pages.append([])
                self.y = PAGE_H - MARGIN
                draw_header()
            top = self.y
            for lines, x in zip(cells, xs):
                for i, line in enumerate(lines):
                    self.text(x + 3, top - pad - size - i * leading, line, size=size)
            self.y = top - h
            self.rule(MARGIN, PAGE_W - MARGIN, self.y, width=0.4, color=FAINT_LINE)
        self.advance(8)
        if note:
            self.paragraph(note, size=7.5, color=LABEL, leading=10)

    def paragraph(self, text: str, *, size: float = 8.5, color: str | None = None,
                  leading: float = 11, indent: float = 0) -> None:
        max_chars = max(20, int((self.content_width - indent) / (size * 0.52)))
        lines = wrap(text, max_chars)
        self._ensure(len(lines) * leading + 4)
        for line in lines:
            self.text(MARGIN + indent, self.y, line, size=size, color=color)
            self.advance(leading)

    def bullets(self, items: list[str], *, size: float = 8.5,
                color: str | None = None) -> None:
        """Dash-led list; wraps with a hanging indent."""
        indent = 12
        for item in items:
            self._ensure(14)
            self.text(MARGIN, self.y, "-", size=size, color=color)
            self.paragraph(item, size=size, color=color, indent=indent)

    def letterhead(self, society: dict | None = None, *,
                   name_fallback: str = "Resident Welfare Association",
                   rule_width: float = 1.2) -> None:
        """Society identity header required on every PDF export
        (HRRS Act 2012 Sec. 10(2); Rules 2012 Rule 6, Rule 9)."""
        society = society or {}
        name = society.get("name") or name_fallback
        reg = society.get("registration_number") or ""
        address = society.get("registered_office_address") or ""
        email = society.get("contact_email") or ""
        phone = society.get("contact_phone") or ""

        self.text(MARGIN, self.y, name, size=15, font=FONT_BOLD)
        self.advance(18)
        if reg:
            self.text(MARGIN, self.y, f"Registration No.: {reg}", size=9)
            self.advance(13)
        if address:
            self.text(MARGIN, self.y, f"Registered Office: {address}", size=9)
            self.advance(13)
        if phone or email:
            contact = " | ".join(part for part in (phone, email) if part)
            self.text(MARGIN, self.y, f"Contact: {contact}", size=9)
            self.advance(13)
        self.advance(6)
        self.rule(MARGIN, PAGE_W - MARGIN, self.y, width=rule_width)
        self.advance(16)

    def stamp_footer(self, total_pages: int, left_text: str) -> None:
        """Add a thin rule + running footer to every page, after layout."""
        for i, ops in enumerate(self._pages, start=1):
            ops.append(f"0.5 w {FAINT_LINE} RG {MARGIN} 44 m "
                       f"{PAGE_W - MARGIN} 44 l S 0 0 0 RG")
            ops.append(f"BT /{FONT} 8 Tf {MARGIN} 32 Td "
                       f"({escape(clean_text(left_text))}) Tj ET")
            ops.append(f"BT /{FONT} 8 Tf {PAGE_W - MARGIN - 60} 32 Td "
                       f"(Page {i} of {total_pages}) Tj ET")

    # -- assembly ------------------------------------------------------------

    def content_streams(self) -> list[bytes]:
        return ["\n".join(ops).encode("latin-1") for ops in self._pages]

    def assemble(self) -> bytes:
        return assemble(self.content_streams())


def assemble(content_streams: list[bytes]) -> bytes:
    """Write a valid PDF 1.4 file: catalog, page tree, fonts, one content
    stream per page, then a correct xref table and trailer."""
    n_pages = len(content_streams)
    font_regular, font_bold = 3, 4
    first_page = 5

    objects: list[bytes] = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        (f"<< /Type /Pages /Kids [{(' '.join(f'{first_page + 2 * i} 0 R' for i in range(n_pages)))}] "
         f"/Count {n_pages} >>").encode("ascii"),
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica /Encoding /WinAnsiEncoding >>",
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica-Bold /Encoding /WinAnsiEncoding >>",
    ]
    for i, cs in enumerate(content_streams):
        page_obj = first_page + 2 * i
        content_obj = page_obj + 1
        objects.append(
            (f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 {PAGE_W} {PAGE_H}] "
             f"/Resources << /Font << /F1 {font_regular} 0 R /F2 {font_bold} 0 R >> >> "
             f"/Contents {content_obj} 0 R >>").encode("ascii")
        )
        objects.append(
            b"<< /Length " + str(len(cs)).encode("ascii") + b" >>\nstream\n"
            + cs + b"\nendstream"
        )

    out = io.BytesIO()
    out.write(b"%PDF-1.4\n")
    offsets: list[int] = []
    for idx, body in enumerate(objects):
        offsets.append(out.tell())
        out.write(f"{idx + 1} 0 obj\n".encode("ascii"))
        out.write(body)
        out.write(b"\nendobj\n")

    xref_pos = out.tell()
    total = len(objects) + 1
    out.write(f"xref\n0 {total}\n".encode("ascii"))
    out.write(b"0000000000 65535 f \n")
    for off in offsets:
        out.write(f"{off:010d} 00000 n \n".encode("ascii"))
    out.write(f"trailer\n<< /Size {total} /Root 1 0 R >>\nstartxref\n{xref_pos}\n%%EOF\n".encode("ascii"))
    return out.getvalue()
