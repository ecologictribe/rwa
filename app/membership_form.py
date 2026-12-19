"""Blank printable Form-X membership application PDF (pure Python, no deps).

Generates a standard A4 PDF that a visitor can download, print, complete by
hand and deliver to the society office. It mirrors the fields, sections and
statutory citations of the digital Form-X form in ``routes/public.py`` so the
paper and online admission paths stay aligned (HRRS Act 2012 Sec. 15-16, Sec.
18(1), Sec. 21(5); HRRS Rules 2012 Rule 11(1)).

The PDF is assembled by hand -- objects, content streams and a correct xref
table -- so the project keeps its "no heavy PDF dependency" posture (see
``storage.ensure_pdf_file_exists`` for the existing minimal generator).
"""

from __future__ import annotations

import io

# A4 portrait in PDF points.
_PAGE_W = 595
_PAGE_H = 842
_MARGIN = 56
_BOTTOM = 64

_FONT = "F1"          # Helvetica
_FONT_BOLD = "F2"     # Helvetica-Bold

_GREY_LINE = "0.62 0.62 0.62"
_FAINT_LINE = "0.82 0.82 0.82"
_LABEL = "0.22 0.22 0.22"


def _escape(s: str) -> str:
    return s.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")


def _clean(s: str) -> str:
    """Force text into the WinAnsi/latin-1 range the base fonts support."""
    return s.encode("latin-1", "replace").decode("latin-1")


def _num(v: float) -> str:
    return f"{v:.2f}".rstrip("0").rstrip(".")


def _wrap(text: str, max_chars: int) -> list[str]:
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


class _Canvas:
    def __init__(self) -> None:
        self._pages: list[list[str]] = [[]]
        self.y = _PAGE_H - _MARGIN

    # -- low-level operators -------------------------------------------------

    def _raw(self, op: str) -> None:
        self._pages[-1].append(op)

    def _ensure(self, needed: float) -> None:
        if self.y - needed < _BOTTOM:
            self._pages.append([])
            self.y = _PAGE_H - _MARGIN

    def text(self, x: float, y: float, s: str, *, size: float = 10,
             font: str = _FONT, color: str | None = None) -> None:
        s = _escape(_clean(s))
        if color:
            self._raw(f"{color} rg")
        self._raw(f"BT /{font} {_num(size)} Tf {_num(x)} {_num(y)} Td ({s}) Tj ET")
        if color:
            self._raw("0 0 0 rg")

    def rule(self, x1: float, x2: float, y: float, *,
             width: float = 0.6, color: str = "0 0 0") -> None:
        self._raw(f"{_num(width)} w {color} RG {_num(x1)} {_num(y)} m "
                  f"{_num(x2)} {_num(y)} l S 0 0 0 RG")

    def box(self, x: float, y: float, w: float, h: float, *,
            width: float = 0.7, color: str = "0 0 0") -> None:
        self._raw(f"{_num(width)} w {color} RG {_num(x)} {_num(y)} {_num(w)} "
                  f"{_num(h)} re S 0 0 0 RG")

    # -- layout helpers ------------------------------------------------------

    @property
    def content_width(self) -> float:
        return _PAGE_W - 2 * _MARGIN

    def advance(self, dy: float) -> None:
        self.y -= dy

    def section(self, text: str) -> None:
        self._ensure(48)
        self.advance(8)
        self.rule(_MARGIN, _PAGE_W - _MARGIN, self.y, width=0.8, color=_FAINT_LINE)
        self.advance(14)
        self.text(_MARGIN, self.y, text, size=10.5, font=_FONT_BOLD)
        self.advance(18)

    def field(self, label: str, lines: int = 1) -> None:
        self._ensure(20 + lines * 16)
        self.text(_MARGIN, self.y, label, size=8.5, color=_LABEL)
        self.advance(12)
        for _ in range(lines):
            self.rule(_MARGIN, _PAGE_W - _MARGIN, self.y, width=0.5, color=_GREY_LINE)
            self.advance(16)
        self.advance(10)

    def field_row(self, left: str, right: str) -> None:
        gap = 30
        colw = (self.content_width - gap) / 2
        xl = _MARGIN
        xr = _MARGIN + colw + gap
        self._ensure(36)
        self.text(xl, self.y, left, size=8.5, color=_LABEL)
        self.text(xr, self.y, right, size=8.5, color=_LABEL)
        self.advance(12)
        self.rule(xl, xl + colw, self.y, width=0.5, color=_GREY_LINE)
        self.rule(xr, xr + colw, self.y, width=0.5, color=_GREY_LINE)
        self.advance(24)

    def checkbox(self, text: str) -> None:
        max_chars = max(20, int((self.content_width - 16) / (9 * 0.52)))
        lines = _wrap(text, max_chars)
        self._ensure(8 + len(lines) * 18)
        self.box(_MARGIN, self.y - 7, 9, 9)
        self.text(_MARGIN + 16, self.y, lines[0], size=9)
        for line in lines[1:]:
            self.advance(18)
            self.text(_MARGIN + 16, self.y, line, size=9)
        self.advance(18)

    def photo_box(self,
                  caption: str = "Passport-size photograph of the applicant  (Sec. 21(5))",
                  label: str = "Affix one recent passport-size photograph here") -> None:
        """Reserved area for the applicant's photograph (statutory enclosure)."""
        w, h = 84, 112
        self._ensure(h + 26)
        x = _PAGE_W - _MARGIN - w
        top = self.y
        self.text(_MARGIN, top - 12, caption, size=8.5, color=_LABEL)
        self.text(_MARGIN, top - 26,
                  "Affix and staple / paste the photograph. Do not sign across it.",
                  size=8, color=_LABEL)
        self.box(x, top - h, w, h, width=0.9)
        inner = max(8, int((w - 14) / (8 * 0.52)))
        lines = _wrap(label, inner)
        block = len(lines) * 11
        y0 = top - (h - block) / 2 - 6
        for i, line in enumerate(lines):
            self.text(x + 7, y0 - i * 11, line, size=8, color=_LABEL)
        self.advance(h + 16)

    def paragraph(self, text: str, *, size: float = 8.5, color: str | None = None,
                  leading: float = 11) -> None:
        max_chars = max(20, int(self.content_width / (size * 0.52)))
        lines = _wrap(text, max_chars)
        self._ensure(len(lines) * leading + 4)
        for line in lines:
            self.text(_MARGIN, self.y, line, size=size, color=color)
            self.advance(leading)

    # -- assembly ------------------------------------------------------------

    def _content_streams(self) -> list[bytes]:
        return ["\n".join(ops).encode("latin-1") for ops in self._pages]

    def stamp_footer(self, total_pages: int) -> None:
        """Add a thin rule + page number to every page, after content is laid out."""
        for i, ops in enumerate(self._pages, start=1):
            ops.append(f"0.5 w {_FAINT_LINE} RG {_MARGIN} 44 m "
                       f"{_PAGE_W - _MARGIN} 44 l S 0 0 0 RG")
            ops.append(f"BT /{_FONT} 8 Tf {_MARGIN} 32 Td "
                       f"(Form-X - Blank Membership Application - {_clean('HRRS Act, 2012')}) Tj ET")
            ops.append(f"BT /{_FONT} 8 Tf {_PAGE_W - _MARGIN - 40} 32 Td "
                       f"(Page {i} of {total_pages}) Tj ET")


def _assemble(content_streams: list[bytes]) -> bytes:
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
            (f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 {_PAGE_W} {_PAGE_H}] "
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


def build_blank_membership_form_pdf(society: dict | None = None) -> bytes:
    """Render the blank Form-X application as a complete, valid PDF."""
    society = society or {}
    name = society.get("name") or "Resident Welfare Association"
    reg = society.get("registration_number") or ""
    address = society.get("registered_office_address") or ""
    email = society.get("contact_email") or ""
    phone = society.get("contact_phone") or ""

    c = _Canvas()

    # -- Society statutory header (Sec. 10(2)) -------------------------------
    c.text(_MARGIN, c.y, name, size=15, font=_FONT_BOLD)
    c.advance(18)
    if reg:
        c.text(_MARGIN, c.y, f"Registration No.: {reg}", size=9)
        c.advance(13)
    if address:
        c.text(_MARGIN, c.y, f"Registered Office: {address}", size=9)
        c.advance(13)
    if phone or email:
        contact = " | ".join(part for part in (phone, email) if part)
        c.text(_MARGIN, c.y, f"Contact: {contact}", size=9)
        c.advance(13)
    c.advance(6)
    c.rule(_MARGIN, _PAGE_W - _MARGIN, c.y, width=1.2)
    c.advance(16)
    c.text(_MARGIN, c.y, "FORM-X  -  APPLICATION FOR ADMISSION AS A MEMBER",
           size=13, font=_FONT_BOLD)
    c.advance(20)

    c.text(_MARGIN, c.y, "Instructions", size=9, font=_FONT_BOLD)
    c.advance(12)
    instr_max = max(20, int(c.content_width / (8.5 * 0.52)))
    for line in (
        "1.  Complete this form in BLOCK LETTERS and submit it, with the required enclosures, to the society office.",
        "2.  Enclose: a self-attested Aadhaar / identity and address proof, one recent passport-size photograph (paste it in the box provided in Part A), and proof of the non-cash admission fee.",
        "3.  Cash is not accepted. The admission fee must be paid from the applicant's own bank account (Rule 11(1)).",
        "4.  Minimum age for admission is 21 years on the date of admission (Sec. 16(i)).",
        "5.  Alternatively, complete the digital Form-X on the society portal - the fields are identical.",
    ):
        for i, part in enumerate(_wrap(line, instr_max)):
            c.text(_MARGIN if i == 0 else _MARGIN + 14, c.y, part, size=8.5)
            c.advance(11)

    # -- Part A --------------------------------------------------------------
    c.section("PART A - PERSONAL PARTICULARS")
    c.field_row("Applicant Full Legal Name", "Father's / Spouse's Name")
    c.field_row("Date of Birth (DD/MM/YYYY)", "Membership Category")
    c.field_row("Aadhaar Number (12 digits)", "House / Flat / Plot No.")
    c.field_row("Educational / Professional Qualification", "Occupation")
    c.photo_box()

    # -- Part B --------------------------------------------------------------
    c.section("PART B - UNIT & CONTACT DETAILS")
    c.field_row("Mobile Number", "Email Address")
    c.field("Permanent Address", lines=2)
    c.field("Residential Address (if different from permanent address)", lines=2)

    # -- Part C --------------------------------------------------------------
    c.section("PART C - NON-CASH ADMISSION FEE  (Rule 11(1))")
    c.paragraph(
        "Cash is strictly prohibited. Payment must be made from the applicant's "
        "own bank account via UPI / QR Code, Online Transfer, Cheque, Demand "
        "Draft or Pay Order.",
        color=_LABEL,
    )
    c.advance(4)
    c.field("Instrument Type  (UPI / QR / Online Transfer / Cheque / Demand Draft / Pay Order)")
    c.field_row("Transaction Ref / UTR / Cheque No.", "Bank / Payment App Name")
    c.field_row("Instrument / Payment Date", "Instrument Amount (Rs.)")

    # -- Part D --------------------------------------------------------------
    c.section("PART D - SUBSCRIPTION TO AIMS & OBJECTS")
    c.checkbox("I subscribe to the aims, objects and registered Bye-laws of the Society.  (Sec. 16(ii), Sec. 20(1))")

    # -- Part E --------------------------------------------------------------
    c.section("PART E - DISQUALIFICATION DECLARATIONS")
    c.checkbox("(a)  I am not an undischarged insolvent.")
    c.checkbox("(b)  I am not of unsound mind.")
    c.checkbox("(c)  I have not been convicted of an offence involving moral turpitude "
               "punishable with imprisonment of one year or more.")

    # -- Declaration & signature ---------------------------------------------
    c.section("DECLARATION & SIGNATURE")
    c.field("I hereby declare that the particulars furnished above are true and correct "
            "to the best of my knowledge and belief.")
    c.field_row("Applicant Signature", "Date")
    c.field_row("Full Name (Block Letters)", "Place")

    # -- Office use only -----------------------------------------------------
    c.section("FOR OFFICE USE ONLY")
    c.field_row("Received By", "Date of Receipt")
    c.field("Application Reference / Serial No.")
    c.checkbox("Verified: Age 21+ (Sec. 16(i)), KYC particulars (Sec. 21(5)), non-cash fee (Rule 11(1)).")

    # -- Statutory basis footer note -----------------------------------------
    c.advance(6)
    c.paragraph(
        "Statutory basis: Haryana Registration and Regulation of Societies Act, 2012 "
        "(Sec. 15-16, Sec. 18(1), Sec. 21(5)); HRRS Rules, 2012 (Rule 11(1) Form-X).",
        size=8,
        color=_LABEL,
    )

    c.stamp_footer(len(c._pages))
    return _assemble(c._content_streams())
