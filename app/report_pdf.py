"""Render a report model from ``app.reports`` into a letterheaded A4 PDF.

The output follows the conventions of an Indian statutory submission on
society letterhead (the format used by the HRRS prescribed forms):

    [society identity header -- Sec. 10(2), Rule 6]      <- every PDF export
    Report title + financial year + statutory reference
    To, / The District Registrar of Societies,           <- letter reports only
    Subject: ...
    Sir,
    ... numbered sections: narrative paragraphs, label/value pairs, tables ...
    Rule 23 verification box
    Certification paragraph
    Signature block for the elected office-bearers chosen at generation time
    [running footer: title, FY, reference, Page x of y]

Pure Python on top of the shared canvas in ``app.pdf`` -- no PDF dependency.
"""

from __future__ import annotations

from .pdf import (
    FONT,
    FONT_BOLD,
    LABEL,
    MARGIN,
    Canvas,
    wrap,
)


def _pairs(c: Canvas, rows: list[tuple[str, str]], *, size: float = 9,
           leading: float = 12) -> None:
    """Two-column label/value block (label in grey, value in black)."""
    label_frac = 0.36
    label_w = c.content_width * label_frac
    value_x = MARGIN + label_w
    label_chars = max(6, int((label_w - 8) / (size * 0.52)))
    value_chars = max(8, int((c.content_width - label_w) / (size * 0.52)))
    for label, value in rows:
        l_lines = wrap(str(label), label_chars)
        v_lines = wrap(str(value), value_chars) or ["-"]
        n = max(len(l_lines), len(v_lines))
        c.ensure(n * leading + 5)
        top = c.y
        for i, line in enumerate(l_lines):
            c.text(MARGIN, top - size - i * leading, line, size=size, color=LABEL)
        for i, line in enumerate(v_lines):
            c.text(value_x, top - size - i * leading, line, size=size)
        c.y = top - n * leading - 5
    c.advance(6)


def _letter(c: Canvas, letter: dict) -> None:
    for line in letter["to"]:
        c.paragraph(line, size=9.5, leading=13)
    c.advance(6)
    c.paragraph(f"Subject:  {letter['subject']}", size=9.5, leading=13)
    c.advance(6)
    c.paragraph(letter["salutation"], size=9.5, leading=13)
    c.advance(4)
    for para in letter.get("opening", []):
        c.paragraph(para, size=9.5, leading=13)
        c.advance(4)


def _declaration_box(c: Canvas, text: str) -> None:
    """Rule 23 verification declaration inside a ruled box."""
    max_chars = int((c.content_width - 28) / (9 * 0.52))
    lines = wrap(text, max_chars)
    heading = "VERIFICATION UNDER RULE 23"
    c.ensure(22 + 24 + len(lines) * 12 + 14)
    c.advance(8)
    c.text(MARGIN, c.y, heading, size=10.5, font=FONT_BOLD)
    c.advance(18)
    top = c.y
    h = 22 + len(lines) * 12
    c.box(MARGIN, top - h, c.content_width, h, width=0.8)
    for i, line in enumerate(lines):
        c.text(MARGIN + 14, top - 16 - i * 12, line, size=9)
    c.y = top - h
    c.advance(14)


def _signatures(c: Canvas, signatories: list[dict]) -> None:
    """Signature block: a ruled line, printed name and designation, then
    Date / Place -- the dual endorsement format the HRRS forms use."""
    if not signatories:
        return
    per_row = 3
    cell_h = 84
    for i in range(0, len(signatories), per_row):
        row = signatories[i:i + per_row]
        c.ensure(cell_h + 12)
        top = c.y
        colw = c.content_width / len(row)
        for j, sig in enumerate(row):
            x = MARGIN + j * colw
            line_y = top - 34
            c.rule(x, x + colw - 26, line_y, width=0.9)
            c.text(x, line_y - 13, sig["name"], size=9.5, font=FONT_BOLD)
            c.text(x, line_y - 25, sig["label"], size=8.5, color=LABEL)
            c.text(x, line_y - 38, "Date: __________   Place: __________",
                   size=8, color=LABEL)
        c.y = top - cell_h
    c.advance(6)


def build_report_pdf(report: dict, society: dict | None,
                     signatories: list[dict]) -> bytes:
    """Assemble a complete, valid PDF for a report model."""
    society = society or {}
    c = Canvas()

    # Society identity header required on every PDF export (Sec. 10(2), Rule 6)
    c.letterhead(society)

    # Title block
    c.text(MARGIN, c.y, report["title"], size=14, font=FONT_BOLD)
    c.advance(19)
    c.text(MARGIN, c.y,
           f"for the Financial Year {report['fy']}  ({report['fy_label']})",
           size=10)
    c.advance(13)
    c.text(MARGIN, c.y, report["ref"], size=8.5, color=LABEL)
    c.advance(16)

    # Letter framing (annual report goes to the District Registrar)
    letter = report.get("letter")
    if letter:
        _letter(c, letter)

    # Sections
    for section in report["sections"]:
        c.section(section["heading"])
        for block in section["blocks"]:
            kind = block["type"]
            if kind == "paragraph":
                c.paragraph(block["text"], size=9, leading=12.5)
                c.advance(5)
            elif kind == "bullets":
                c.bullets(block["items"], size=9)
                c.advance(4)
            elif kind == "subhead":
                c.ensure(24)
                c.advance(4)
                c.text(MARGIN, c.y, block["text"], size=9, font=FONT_BOLD)
                c.advance(15)
            elif kind == "pairs":
                _pairs(c, block["rows"])
            elif kind == "table":
                c.table([(lbl, w) for lbl, w in block["columns"]],
                        block["rows"], note=block.get("note"))
            else:  # pragma: no cover - model is built by app.reports
                raise ValueError(f"unknown report block: {kind!r}")

    # Letter closing narrative (the sign-off itself goes above the signatures)
    if letter:
        c.advance(6)
        for para in letter.get("closing", []):
            c.paragraph(para, size=9.5, leading=13)
            c.advance(6)

    # Rule 23 verification + certification
    _declaration_box(c, report["declaration"])
    c.paragraph(report["certification"], size=9, leading=12.5)
    c.advance(8)

    # Sign-off immediately above the signature block (kept on the same page)
    if letter:
        c.ensure(18 + 84 + 12)  # sign-off line + first signature row
        c.paragraph(letter.get("faithfully", "Yours faithfully,"),
                    size=9.5, leading=13)
        c.advance(18)
    _signatures(c, signatories)
    c.paragraph(
        f"Generated on {report.get('generated_on', '')} from the society "
        "portal registers. Enclosures: minutes, audited accounts, Form-XV "
        "return.",
        size=7.5, color=LABEL, leading=10,
    )

    footer = (f"{report['title']} | FY {report['fy']} | {report['ref']}")
    c.stamp_footer(c.page_count, footer)
    return c.assemble()
