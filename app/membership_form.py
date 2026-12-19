"""Blank printable Form-X membership application PDF (pure Python, no deps).

Generates a standard A4 PDF that a visitor can download, print, complete by
hand and deliver to the society office. It mirrors the fields, sections and
statutory citations of the digital Form-X form in ``routes/public.py`` so the
paper and online admission paths stay aligned (HRRS Act 2012 Sec. 15-16, Sec.
18(1), Sec. 21(5); HRRS Rules 2012 Rule 11(1)).

Layout primitives (letterhead, page breaks, xref assembly) live in ``app.pdf``
and are shared with the statutory report series in ``app.report_pdf``.
"""

from __future__ import annotations

from .pdf import (
    FAINT_LINE,
    FONT,
    FONT_BOLD,
    LABEL,
    MARGIN,
    PAGE_W,
    Canvas,
    wrap,
)

# A4 portrait in PDF points (re-exported for backwards compatibility).
_PAGE_W = PAGE_W
_MARGIN = MARGIN
_FONT = FONT
_FONT_BOLD = FONT_BOLD
_LABEL = LABEL
_FAINT_LINE = FAINT_LINE


def _wrap(text: str, max_chars: int) -> list[str]:
    return wrap(text, max_chars)


def photo_box(c: Canvas,
              caption: str = "Passport-size photograph of the applicant  (Sec. 21(5))",
              label: str = "Affix one recent passport-size photograph here") -> None:
    """Reserved area for the applicant's photograph (statutory enclosure)."""
    w, h = 84, 112
    c.ensure(h + 26)
    x = PAGE_W - MARGIN - w
    top = c.y
    c.text(MARGIN, top - 12, caption, size=8.5, color=LABEL)
    c.text(MARGIN, top - 26,
           "Affix and staple / paste the photograph. Do not sign across it.",
           size=8, color=LABEL)
    c.box(x, top - h, w, h, width=0.9)
    inner = max(8, int((w - 14) / (8 * 0.52)))
    lines = wrap(label, inner)
    block = len(lines) * 11
    y0 = top - (h - block) / 2 - 6
    for i, line in enumerate(lines):
        c.text(x + 7, y0 - i * 11, line, size=8, color=LABEL)
    c.advance(h + 16)


def build_blank_membership_form_pdf(society: dict | None = None) -> bytes:
    """Render the blank Form-X application as a complete, valid PDF."""
    society = society or {}

    c = Canvas()

    # -- Society statutory header (Sec. 10(2)) -------------------------------
    c.letterhead(society, name_fallback="Resident Welfare Association")
    c.text(MARGIN, c.y, "FORM-X  -  APPLICATION FOR ADMISSION AS A MEMBER",
           size=13, font=FONT_BOLD)
    c.advance(20)

    c.text(MARGIN, c.y, "Instructions", size=9, font=FONT_BOLD)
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
            c.text(MARGIN if i == 0 else MARGIN + 14, c.y, part, size=8.5)
            c.advance(11)

    # -- Part A --------------------------------------------------------------
    c.section("PART A - PERSONAL PARTICULARS")
    c.field_row("Applicant Full Legal Name", "Father's / Spouse's Name")
    c.field_row("Date of Birth (DD/MM/YYYY)", "Membership Category")
    c.field_row("Aadhaar Number (12 digits)", "House / Flat / Plot No.")
    c.field_row("Educational / Professional Qualification", "Occupation")
    photo_box(c)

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
        color=LABEL,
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
        color=LABEL,
    )

    c.stamp_footer(c.page_count,
                   "Form-X - Blank Membership Application - HRRS Act, 2012")
    return c.assemble()
