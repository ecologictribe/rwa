"""Annual membership-change derivation for the Form-XV government return.

Sec. 18(3) HRRS Act, 2012 (with Sec. 18(4) certification) and Rule 13 HRRS
Rules, 2012: every financial year the Society files an updated list of members
with the District Registrar, separately showing inclusions and deletions, in
Form-XV — fee Rs. 200 (Appendix-1, Sr. 9) — within 60 days of the close of the
financial year (Rule 24(2): or 30 days after the AGM, whichever is earlier).

This module derives the three Form-XV change sets from the statutory register
(``users``) for a financial year:

  A. continuing register at FY start (admitted before 1 Apr, not yet ceased)
  B. cessations dated inside the FY, classified Death / Resignation / Removal
  C. admissions dated inside the FY

The resolution entity (snapshot, sign-off, filing lifecycle) lives in
schema/routes; the PDF renderer is ``app.resolution_pdf``.
"""

from datetime import date, timedelta

from . import db
from .reports import fy_bounds, fy_label, parse_fy

# Rule 24(2): 60 days from the close of the financial year (the binding outer
# bound — the AGM + 30 days test can only be earlier if the AGM is held before
# roughly 30 April).
FILING_DEADLINE_DAYS = 60

# Form-XV, Table B column: "Reasons for cessation (Death/Resignation/Removal)"
CEASATION_BUCKETS = ("Death", "Resignation", "Removal")


def classify_cessation(reason: str | None) -> tuple[str, str]:
    """Map a cessation reason to Form-XV's (bucket, remark) pair.

    The bucket is one of Death / Resignation / Removal exactly as printed in
    Form-XV; the remark column carries "non-payment of fees or any other
    reason" detail for Removals.
    """
    text = (reason or "").strip()
    low = text.lower()
    if "demise" in low or "death" in low or "deceas" in low:
        return "Death", ""
    if "resign" in low:
        return "Resignation", ""
    if not text:
        return "Removal", "Reason not recorded"
    if "default" in low or "dues" in low or "non-payment" in low or "non payment" in low:
        return "Removal", "Non-payment of society statutory dues beyond notice period (Sec. 18)"
    # Title transfers, tenancy expiries, leasehold transfers and free-text
    # reasons are cessations the Society effectuates — Removal with the raw
    # statutory reason as the remark.
    return "Removal", text


def due_date(fy: str) -> date:
    """Statutory filing deadline (FY close + 60 days), Rule 24(2)."""
    _, end = fy_bounds(fy)
    return end + timedelta(days=FILING_DEADLINE_DAYS)


def _member_address(residential: str | None, permanent: str | None,
                    unit_code: str | None) -> str:
    """Best full address: residential, else permanent, else unit code."""
    for candidate in (residential, permanent):
        text = (candidate or "").strip()
        if text:
            return text
    return (unit_code or "").strip() or "-"


def build_change_sets(fy: str) -> dict:
    """Derive the Form-XV change sets for a financial year.

    Returns a plain-JSON-friendly dict::

        {"fy", "fy_label", "start", "end", "due_date",
         "continuing": [...], "ceased": [...], "admitted": [...],
         "warnings": [...],
         "counts": {"continuing": n, "ceased": n, "admitted": n}}

    Rows carry exactly the Form-XV columns; lists are snapshots-ready (plain
    strings only) so they can be frozen into ``snapshot_json`` on adoption.
    """
    fy = parse_fy(fy)
    start, end = fy_bounds(fy)
    s, e_incl = start.isoformat(), end.isoformat()

    _base_cols = """u.member_serial_no, u.full_name, u.occupation,
                    u.admission_date, u.cessation_date, u.cessation_reason,
                    u.date_of_birth, u.account_status,
                    u.residential_address, u.permanent_address,
                    un.canonical_code"""

    # A. Continuing register at FY start -----------------------------------
    continuing_rows = db.query_all(
        f"""SELECT {_base_cols}
            FROM users u LEFT JOIN units un ON un.id = u.unit_id
            WHERE u.role != 'SUPER_ADMIN'
              AND u.admission_date IS NOT NULL AND u.admission_date < ?
              AND (u.cessation_date IS NULL OR u.cessation_date >= ?)
            ORDER BY u.full_name""",
        (s, s),
    )
    continuing = [
        {
            "serial": r["member_serial_no"] or "-",
            "name": r["full_name"],
            "address": _member_address(r["residential_address"],
                                       r["permanent_address"],
                                       r["canonical_code"]),
            "occupation": r["occupation"] or "-",
            "enrollment_date": r["admission_date"] or "-",
        }
        for r in continuing_rows
    ]

    # B. Cessations inside the FY ------------------------------------------
    ceased_rows = db.query_all(
        f"""SELECT {_base_cols}
            FROM users u LEFT JOIN units un ON un.id = u.unit_id
            WHERE u.role != 'SUPER_ADMIN'
              AND u.cessation_date >= ? AND u.cessation_date <= ?
            ORDER BY u.cessation_date, u.full_name""",
        (s, e_incl),
    )
    ceased = []
    for r in ceased_rows:
        bucket, remark = classify_cessation(r["cessation_reason"])
        ceased.append({
            "serial": r["member_serial_no"] or "-",
            "name": r["full_name"],
            "cessation_date": r["cessation_date"],
            "reason": bucket,
            "remark": remark,
        })

    # C. Admissions inside the FY ------------------------------------------
    admitted_rows = db.query_all(
        f"""SELECT {_base_cols}
            FROM users u LEFT JOIN units un ON un.id = u.unit_id
            WHERE u.role != 'SUPER_ADMIN'
              AND u.admission_date >= ? AND u.admission_date <= ?
            ORDER BY u.admission_date, u.full_name""",
        (s, e_incl),
    )
    admitted = [
        {
            "serial": r["member_serial_no"] or "-",
            "name": r["full_name"],
            "date_of_birth": r["date_of_birth"] or "-",
            "admission_date": r["admission_date"],
            "occupation": r["occupation"] or "-",
            "address": _member_address(r["residential_address"],
                                       r["permanent_address"],
                                       r["canonical_code"]),
        }
        for r in admitted_rows
    ]

    warnings = _data_quality_warnings()

    return {
        "fy": fy,
        "fy_label": fy_label(fy),
        "start": s,
        "end": e_incl,
        "due_date": due_date(fy).isoformat(),
        "continuing": continuing,
        "ceased": ceased,
        "admitted": admitted,
        "warnings": warnings,
        "counts": {
            "continuing": len(continuing),
            "ceased": len(ceased),
            "admitted": len(admitted),
        },
    }


def resolution_clauses(row: dict, snapshot: dict) -> dict:
    """WHEREAS / RESOLVED text of the governing-body resolution.

    Shared verbatim by the HTML detail view and the PDF renderer so the
    on-screen resolution and the filed document can never diverge.
    """
    society = db.query_one("SELECT * FROM societies LIMIT 1") or {}
    counts = snapshot.get("counts", {})
    cont = counts.get("continuing", 0)
    adm = counts.get("admitted", 0)
    ces = counts.get("ceased", 0)
    fy = row.get("fy", "")
    fy_text = snapshot.get("fy_label", fy)
    due = snapshot.get("due_date", "")
    return {
        "title": "RESOLUTION OF THE GOVERNING BODY",
        "subtitle": (f"Adoption of the updated list of members (Form-XV) for "
                     f"the financial year {fy}"),
        "whereas": [
            (f"The Society, {society.get('name', 'the Society')}, maintains a "
             "register of its members at its registered office under Section "
             "18(1) of the Haryana Registration and Regulation of Societies "
             "Act, 2012 and Rule 12 thereof (Form-XII), and enters therein "
             "every admission or removal within fifteen days."),
            ("Section 18(3) of the Act read with Rule 13 of the Haryana "
             "Registration and Regulation of Societies Rules, 2012 requires "
             "the Society to file an updated list of members, separately "
             "showing the inclusions and deletions, with the District "
             "Registrar within sixty days of the close of the financial "
             "year, certified under Section 18(4)."),
            (f"The updated list of members for the financial year {fy_text} "
             f"has been prepared from the said register and reconciled, "
             f"showing {cont} continuing members as on 1 April, {adm} "
             f"inclusions (new admissions) and {ces} deletions (cessations) "
             f"during the year."),
        ],
        "resolved": [
            (f"That the updated list of members set out in Tables A, B and C "
             f"hereto, containing {cont} continuing members, {adm} inclusions "
             f"and {ces} deletions, be and is hereby adopted as the true and "
             f"complete list of members of the Society for the financial year "
             f"{fy_text} for the purposes of Section 18(3) and Section "
             f"50(1)(i) of the Act."),
            (f"That the President and the Secretary of the Society be and are "
             f"hereby authorised to certify, sign and file the said list in "
             f"Form-XV with the District Registrar, physically or "
             f"electronically, together with the prescribed fee of Rs. 200 "
             f"(Appendix-1, Sr. 9), on or before {due} (Rule 24(2): sixty "
             f"days from the close of the financial year or thirty days "
             f"after the Annual General Meeting, whichever is earlier)."),
            ("That the list so adopted, as snapshot on the date of adoption, "
             "shall be the Society's record of membership changes for the "
             "year; any subsequent correction in the register shall be "
             "recorded in the next year's return."),
        ],
    }


def _data_quality_warnings() -> list[str]:
    """Register rows the FY-bounded queries cannot place in any year."""
    warnings: list[str] = []

    undated = db.query_all(
        """SELECT full_name FROM users
           WHERE role != 'SUPER_ADMIN' AND account_status = 'CEASED'
             AND cessation_date IS NULL
           ORDER BY full_name"""
    )
    if undated:
        names = ", ".join(r["full_name"] for r in undated[:5])
        extra = f" (+{len(undated) - 5} more)" if len(undated) > 5 else ""
        warnings.append(
            f"{len(undated)} member(s) marked CEASED without a cessation date — "
            f"cannot be placed in any year's deletion list: {names}{extra}"
        )

    no_admission = db.scalar(
        """SELECT COUNT(*) FROM users
           WHERE role != 'SUPER_ADMIN' AND admission_date IS NULL""",
        default=0,
    )
    if no_admission:
        warnings.append(
            f"{no_admission} member(s) have no admission date — excluded from "
            "the continuing register (Table A)"
        )

    dated_but_active = db.query_all(
        """SELECT full_name FROM users
           WHERE role != 'SUPER_ADMIN' AND cessation_date IS NOT NULL
             AND account_status != 'CEASED'
           ORDER BY full_name"""
    )
    if dated_but_active:
        names = ", ".join(r["full_name"] for r in dated_but_active[:5])
        warnings.append(
            f"{len(dated_but_active)} member(s) carry a cessation date but are "
            f"not CEASED (re-activated?) — review before filing: {names}"
        )

    return warnings
