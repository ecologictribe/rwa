"""Render the annual membership-change resolution (Form-XV) as a PDF.

The document is what the governing body signs and files with the District
Registrar under Sec. 18(3)-(4) of the HRRS Act, 2012 read with Rule 13 of the
Rules, 2012:

    [society identity header -- Sec. 10(2), Rule 6]        <- every PDF export
    RESOLUTION OF THE GOVERNING BODY (GB-RES-YYYY-n, FY)
    WHEREAS / RESOLVED clauses (shared with the HTML detail view)
    Form-XV header fields (Society name, address, reg no., bye-law limit)
    Table A -- register as at start of year
    Table B -- cessations during the year (Death / Resignation / Removal)
    Table C -- admissions during the year
    Certification (Sec. 18(4), 3 clauses)
    Signature block -- Secretary + President, signed identity or awaiting
    [running footer: Form-XV | resolution no. | FY | Page x of y]

Pure Python on top of the shared canvas in ``app.pdf`` -- no PDF dependency.
"""

from __future__ import annotations

from .pdf import (
    FONT_BOLD,
    LABEL,
    MARGIN,
    Canvas,
)


def _header_fields(c: Canvas, society: dict, snapshot: dict,
                   fy_end_year: int, max_members: str) -> None:
    """Form-XV numbered header (See Rule 13)."""
    c.section("FORM-XV -- LIST OF MEMBERS AND CHANGES THEREIN")
    rows = [
        ("1. Name of the Society", str(society.get("name") or "-")),
        ("2. Registered Office Address",
         str(society.get("registered_office_address") or "-")),
        ("3. Registration No.",
         str(society.get("registration_number") or "-")),
        ("4. Maximum limit of members as per bye-laws", str(max_members)),
        ("5. Year to which the list relates",
         f"Financial year {snapshot.get('fy', '')} "
         f"({snapshot.get('fy_label', '')}) -- year ending "
         f"31 March {fy_end_year}"),
    ]
    for label, value in rows:
        c.ensure(30)
        c.text(MARGIN, c.y, label, size=8.5, color=LABEL)
        c.advance(12)
        c.paragraph(value, size=9.5, leading=12, indent=10)
        c.advance(4)


def _signature_block(c: Canvas, row: dict) -> None:
    """Secretary + President certification block (Sec. 50(1)(i)).

    Signed identities print name + date; unsigned roles print the awaited
    line so the draft PDF can be previewed before signing.
    """
    signed = sum(1 for role in ("president", "secretary")
                 if row.get(f"{role}_signed_by"))
    c.ensure(96)
    c.advance(6)
    c.text(MARGIN, c.y, "Filed by (Sec. 50(1)(i)):", size=9,
           font=FONT_BOLD)
    c.advance(16)

    cell_h = 64
    top = c.y
    colw = c.content_width / 2
    specs = [
        (0, "secretary", "Secretary"),
        (1, "president", "President"),
    ]
    for j, role, title in specs:
        x = MARGIN + j * colw
        line_y = top - 30
        c.rule(x, x + colw - 30, line_y, width=0.9)
        if row.get(f"{role}_signed_by"):
            name = row.get(f"{role}_name") or "Signed"
            c.text(x, line_y - 13, name, size=9.5, font=FONT_BOLD)
            c.text(x, line_y - 25,
                   f"{title} -- signed "
                   f"{str(row.get(f'{role}_signed_at') or '')[:10]}",
                   size=8.5, color=LABEL)
        else:
            c.text(x, line_y - 13,
                   f"Sign. -- Name of the {title}", size=9, color=LABEL)
            c.text(x, line_y - 25, "[awaiting signature]",
                   size=8.5, color=LABEL)
    c.y = top - cell_h
    c.text(MARGIN, c.y, "Date: __________", size=8.5, color=LABEL)
    c.text(MARGIN + 160, c.y, f"Place: __________", size=8.5, color=LABEL)
    c.advance(14)
    if signed < 2:
        c.paragraph(
            f"Awaiting signatures: {signed} of 2. This draft is not valid "
            "for filing until both the President and the Secretary have "
            "certified it (Sec. 50(1)(i)).",
            size=8, color=LABEL, leading=11,
        )
        c.advance(4)


def build_resolution_pdf(row: dict, snapshot: dict, clauses: dict,
                         society: dict | None,
                         max_members: str = "As per Bye-laws") -> bytes:
    """Assemble the complete resolution + Form-XV PDF for one FY."""
    society = society or {}
    c = Canvas()

    # Society identity header required on every PDF export (Sec. 10(2), Rule 6)
    c.letterhead(society)

    # Title block
    c.text(MARGIN, c.y, clauses["title"], size=14, font=FONT_BOLD)
    c.advance(19)
    c.paragraph(clauses["subtitle"], size=10, leading=13)
    c.advance(4)
    status = row.get("status", "DRAFT")
    status_line = f"Resolution No.: {row.get('resolution_no') or 'DRAFT'}  |  Status: {status}"
    if status == "FILED":
        status_line += (
            f" (filed {str(row.get('filed_at') or '')[:10]}, "
            f"{row.get('filing_mode') or '-'}"
            + (f", ack {row['filing_ack']}" if row.get("filing_ack") else "")
            + ")"
        )
    c.text(MARGIN, c.y, status_line, size=8.5, color=LABEL)
    c.advance(15)

    # WHEREAS / RESOLVED clauses (shared verbatim with the HTML view)
    c.section("RESOLUTION")
    c.ensure(14)
    c.text(MARGIN, c.y, "WHEREAS --", size=9.5, font=FONT_BOLD)
    c.advance(15)
    for i, text in enumerate(clauses["whereas"], 1):
        c.paragraph(f"({i}) {text}", size=9, leading=12.5)
        c.advance(3)
    c.advance(6)
    c.ensure(14)
    c.text(MARGIN, c.y, "RESOLVED THAT --", size=9.5, font=FONT_BOLD)
    c.advance(15)
    for i, text in enumerate(clauses["resolved"], 1):
        c.paragraph(f"({i}) {text}", size=9, leading=12.5)
        c.advance(3)

    # Form-XV header + change tables
    fy_end_year = int(str(snapshot.get("fy", "2026-27")[:4])) + 1
    _header_fields(c, society, snapshot, fy_end_year, max_members)

    c.section(
        f"TABLE A -- REGISTER AS AT START OF YEAR "
        f"({len(snapshot.get('continuing', []))} members)"
    )
    c.table(
        [("Sl.", 4), ("Name of the Member", 16), ("Membership No", 9),
         ("Full address of the member", 24), ("Occupation", 10),
         ("Date of enrollment", 9)],
        [[str(i), m.get("name") or "-", m.get("serial") or "-",
          m.get("address") or "-", m.get("occupation") or "-",
          m.get("enrollment_date") or "-"]
         for i, m in enumerate(snapshot.get("continuing", []), 1)],
        size=7.5, leading=9.5,
    )

    c.section(
        f"TABLE B -- MEMBERS WHO CEASED DURING THE YEAR "
        f"({len(snapshot.get('ceased', []))} cessations)"
    )
    c.table(
        [("Sl.", 4), ("Name of the Member", 16), ("Membership No", 9),
         ("Date of Cessation", 9),
         ("Reasons for cessation (Death/Resignation/Removal)", 20),
         ("Remarks, if removed", 18)],
        [[str(i), m.get("name") or "-", m.get("serial") or "-",
          m.get("cessation_date") or "-", m.get("reason") or "-",
          m.get("remark") or "-"]
         for i, m in enumerate(snapshot.get("ceased", []), 1)],
        size=7.5, leading=9.5,
        note="No member ceased during the year."
        if not snapshot.get("ceased") else None,
    )

    c.section(
        f"TABLE C -- PERSONS ADMITTED AS NEW MEMBERS DURING THE YEAR "
        f"({len(snapshot.get('admitted', []))} admissions)"
    )
    c.table(
        [("Sl.", 4), ("Name of the Member", 15), ("Membership No", 9),
         ("Date of Birth", 9), ("Date of admission", 9),
         ("Occupation", 9), ("Full address of the member", 20)],
        [[str(i), m.get("name") or "-", m.get("serial") or "-",
          m.get("date_of_birth") or "-", m.get("admission_date") or "-",
          m.get("occupation") or "-", m.get("address") or "-"]
         for i, m in enumerate(snapshot.get("admitted", []), 1)],
        size=7.5, leading=9.5,
        note="No new member was admitted during the year."
        if not snapshot.get("admitted") else None,
    )

    # Sec. 18(4) certification -- the three Form-XV clauses
    c.section(f"5. CERTIFICATION (SEC. 18(4)) -- YEAR ENDING 31 MARCH "
              f"{fy_end_year}")
    c.paragraph("This is to certify that --", size=9, leading=12.5)
    c.advance(2)
    certifications = [
        "the members who have been included and/or the members whose "
        "name(s) has been deleted in the register of members during the "
        f"year ending 31 March {fy_end_year} are as per the provisions of "
        "the Bye-laws of the Society and the Haryana Registration and "
        "Regulation of Societies Act, 2012 and the rules made there under;",
        "the total number of members is within the limit specified in the "
        "bye-laws of the Society; and",
        "there are no other changes in the register of members during the "
        "year, and the above list is as per the Register of Members "
        "maintained by the Society under Section 18 of the Act.",
    ]
    for i, text in enumerate(certifications, 1):
        c.paragraph(f"({i}) {text}", size=9, leading=12.5)
        c.advance(3)
    c.advance(8)

    _signature_block(c, row)

    c.paragraph(
        f"Filing deadline: {row.get('due_date') or ''} (Rule 24(2): sixty "
        "days from the close of the financial year or thirty days after the "
        "Annual General Meeting, whichever is earlier). Prescribed fee "
        "Rs. 200 (Appendix-1, Sr. 9). Mode of filing: physical or "
        "electronic (Sec. 18(3)).",
        size=7.5, color=LABEL, leading=10,
    )
    c.advance(4)
    c.paragraph(
        "Endorsed under Rule 23 by two Governing Body office-bearers. "
        "Generated from the Society's statutory register of members "
        "(Sec. 18(1)); the snapshot above was frozen at adoption and cannot "
        "be rewritten by later register edits.",
        size=7.5, color=LABEL, leading=10,
    )

    footer = (f"Form-XV Annual Membership-Change Return | "
              f"{row.get('resolution_no') or 'DRAFT'} | FY "
              f"{row.get('fy', '')} | Sec. 18(3)-(4) & Rule 13")
    c.stamp_footer(c.page_count, footer)
    return c.assemble()
