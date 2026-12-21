"""Public Transparency Zone -- zero login required (SRS section 1.1, 4).

Pages: home, governance dashboard, notices, emergency contacts, Form-X
self-registration application.
"""

from __future__ import annotations

import io
import shutil
from datetime import date, datetime
from pathlib import Path

import markdown as md
from fastapi import APIRouter, File, Form, Request, UploadFile
from fastapi.responses import HTMLResponse, RedirectResponse, Response

from .. import audit, config, db, notice_pdf, security
from ..membership_form import build_blank_membership_form_pdf
from ..render import flash, render
from ..storage import is_at_least_21, term_progress

router = APIRouter()

CATEGORY_LABELS = {
    "FOUNDER": "Founder",
    "LIFE": "Life",
    "ORDINARY": "Ordinary",
    "ASSOCIATE": "Associate",
    "TENURE": "Tenure",
    "HONORARY": "Honorary",
}


def _notice_endorsements(ann_id: str) -> list[dict]:
    """Office-bearer signatures recorded against a notice, oldest first."""
    return db.query_all(
        """SELECT e.designation, e.endorsed_at, u.full_name
           FROM notice_endorsements e JOIN users u ON u.id = e.user_id
           WHERE e.announcement_id = ? ORDER BY e.endorsed_at""",
        (ann_id,),
    )

DESIGNATION_LABELS = {
    "PRESIDENT": "President",
    "VICE_PRESIDENT": "Vice-President",
    "GENERAL_SECRETARY": "General Secretary",
    "JOINT_SECRETARY": "Joint Secretary",
    "TREASURER": "Treasurer",
    "EXECUTIVE_MEMBER": "Executive Member",
}

STATUS_LABELS = {
    "PROPOSED": "Proposed",
    "APPROVED": "Approved in GB/GBM",
    "IN_PROGRESS": "In Progress",
    "COMPLETED": "Completed & Verified",
}

# Health of a statutory countdown, rendered as shape + text (colourblind-safe).
HEALTH_SHAPE = {"ON_TRACK": "[OK]", "FILED": "[OK]", "DUE_SOON": "[DUE]",
                "CRITICAL": "[!]", "OVERDUE": "[X]", "NOT_APPLICABLE": "[-]"}


def days_between(a: date, b: date) -> int:
    return (b - a).days


# ---------------------------------------------------------------------------
# Home
# ---------------------------------------------------------------------------

def card_shade_class(c: dict) -> str:
    """Returns distinctive visual shade tokens for each Governing Body card."""
    desig = c.get("designation")
    if desig == "PRESIDENT":
        return "card--shade-president"
    elif desig == "VICE_PRESIDENT":
        return "card--shade-vp"
    elif desig == "GENERAL_SECRETARY":
        return "card--shade-sec"
    elif desig == "JOINT_SECRETARY":
        return "card--shade-joint-sec"
    elif desig == "TREASURER":
        return "card--shade-treasurer"

    port = (c.get("portfolio") or "").lower()
    if "infra" in port or "road" in port:
        return "card--shade-infra"
    elif "horticulture" in port or "green" in port:
        return "card--shade-horticulture"
    elif "security" in port or "cctv" in port:
        return "card--shade-security"
    elif "water" in port or "sanitation" in port:
        return "card--shade-water"
    elif "elect" in port or "solar" in port or "power" in port:
        return "card--shade-power"
    elif "legal" in port or "compliance" in port:
        return "card--shade-legal"
    return "card--shade-default"


@router.get("/", response_class=HTMLResponse)
def home(request: Request):
    society = db.query_one("SELECT * FROM societies LIMIT 1")
    today = date.today()

    # Public home shows published-for-everyone notices only; pinning affects
    # ordering, never the audience gate (a pinned members-only notice must not
    # leak onto the open web).
    notices = db.query_all(
        """SELECT * FROM announcements
           WHERE is_public = 1 AND status = 'PUBLISHED'
           ORDER BY is_pinned DESC, published_at DESC LIMIT 5"""
    )
    initiatives = db.query_all(
        """SELECT * FROM committee_initiatives
           WHERE is_public = 1 ORDER BY completion_pct DESC LIMIT 4"""
    )
    committee = db.query_all(
        """SELECT cm.*, u.full_name, un.canonical_code FROM committee_members cm
           JOIN users u ON u.id = cm.user_id
           LEFT JOIN units un ON un.id = u.unit_id
           WHERE cm.is_active = 1
           ORDER BY CASE cm.designation
                      WHEN 'PRESIDENT' THEN 1 WHEN 'VICE_PRESIDENT' THEN 2
                      WHEN 'GENERAL_SECRETARY' THEN 3 WHEN 'JOINT_SECRETARY' THEN 4
                      WHEN 'TREASURER' THEN 5 ELSE 6 END,
                    CASE cm.selection_mode
                      WHEN 'ELECTED_GBM' THEN 1 WHEN 'ELECTED_COLLEGIUM' THEN 2
                      ELSE 3 END,
                    cm.created_at ASC"""
    )
    for c in committee:
        c["shade_class"] = card_shade_class(c)

    stats = _governance_stats(committee, today)

    # Helpdesk SLA without resident PII (spec 4.2).
    sla = db.query_one(
        """SELECT COUNT(*) AS total,
                  SUM(CASE WHEN status = 'RESOLVED' THEN 1 ELSE 0 END) AS resolved,
                  AVG(CASE WHEN resolved_at IS NOT NULL
                           THEN (unixepoch(resolved_at) - unixepoch(created_at)) / 86400.0 END) AS mean_days
           FROM tickets"""
    )

    active_members = db.scalar(
        "SELECT COUNT(*) FROM users WHERE account_status = 'ACTIVE' AND role != 'SUPER_ADMIN'",
        default=0,
    ) or 0

    return render(
        request,
        "public/home.html",
        {
            "notices": notices,
            "initiatives": initiatives,
            "committee": committee,
            "stats": stats,
            "sla": sla,
            "designation_labels": DESIGNATION_LABELS,
            "status_labels": STATUS_LABELS,
            "active_members": active_members,
        },
    )


def _governance_stats(committee, today: date) -> dict:
    if not committee:
        return {}
    ends = [date.fromisoformat(c["term_end_date"]) for c in committee]
    starts = [date.fromisoformat(c["term_start_date"]) for c in committee]
    worst_left = min(days_between(today, e) for e in ends)
    avg_pct, _, _ = term_progress(min(starts), max(ends), today)

    meetings = db.scalar(
        """SELECT COUNT(*) FROM documents
           WHERE doc_category LIKE 'MOM_%'
             AND substr(meeting_date, 1, 4) = ?""",
        (str(today.year),),
        default=0,
    )
    filings_due = db.scalar(
        "SELECT COUNT(*) FROM committee_members WHERE is_active = 1 "
        "AND filed_with_registrar_on IS NULL",
        default=0,
    )
    filings_overdue = db.scalar(
        "SELECT COUNT(*) FROM committee_members WHERE is_active = 1 "
        "AND filed_with_registrar_on IS NULL AND date(filing_due_date) < date('now')",
        default=0,
    )
    active_members = db.scalar(
        "SELECT COUNT(*) FROM users WHERE account_status = 'ACTIVE' AND role != 'SUPER_ADMIN'",
        default=0,
    ) or 0
    return {
        "term_avg_pct": avg_pct,
        "term_days_left": worst_left,
        "meetings_held": meetings,
        "meetings_required": 4,  # Sec. 36(1): at least once per quarter
        "filings_due": filings_due,
        "filings_overdue": filings_overdue,
        "collegium_active": active_members > 300,
    }


# ---------------------------------------------------------------------------
# Governance dashboard (public, Form-XVII view)
# ---------------------------------------------------------------------------

@router.get("/governance", response_class=HTMLResponse)
def governance(request: Request, filter: str = "all"):
    today = date.today()
    society = db.query_one("SELECT * FROM societies LIMIT 1")

    where = "cm.is_active = 1"
    params: list = []
    if filter == "elected_bearers":
        where += " AND cm.designation IN ('PRESIDENT','VICE_PRESIDENT','GENERAL_SECRETARY','JOINT_SECRETARY','TREASURER')"
    elif filter == "elected_executive":
        where += " AND cm.designation = 'EXECUTIVE_MEMBER'"
    elif filter == "nominated":
        where += " AND cm.selection_mode = 'NOMINATED_COOPTED'"

    cols = "cm.*, u.full_name, un.canonical_code"
    committee = db.query_all(
        f"""SELECT {cols}
            FROM committee_members cm 
            JOIN users u ON u.id = cm.user_id
            LEFT JOIN units un ON un.id = u.unit_id
            WHERE {where}
            ORDER BY CASE cm.designation
                       WHEN 'PRESIDENT' THEN 1 WHEN 'VICE_PRESIDENT' THEN 2
                       WHEN 'GENERAL_SECRETARY' THEN 3 WHEN 'JOINT_SECRETARY' THEN 4
                       WHEN 'TREASURER' THEN 5 ELSE 6 END,
                     CASE cm.selection_mode
                       WHEN 'ELECTED_GBM' THEN 1 WHEN 'ELECTED_COLLEGIUM' THEN 2
                       ELSE 3 END,
                     cm.created_at ASC""",
        params,
    )

    for c in committee:
        start = date.fromisoformat(c["term_start_date"])
        end = date.fromisoformat(c["term_end_date"])
        c["term_pct"], c["term_days_left"], c["term_total"] = term_progress(start, end, today)
        c["designation_label"] = DESIGNATION_LABELS.get(c["designation"], c["designation"])
        c["selection_label"] = {
            "ELECTED_GBM": "Elected - General Body",
            "ELECTED_COLLEGIUM": "Elected - Collegium",
            "NOMINATED_COOPTED": "Nominated / Co-Opted",
        }[c["selection_mode"]]
        if c["selection_mode"] == "NOMINATED_COOPTED" and "Awaited" in (c.get("election_or_cooption_ref") or ""):
            c["filing_label"] = "NOMINATION IN PROGRESS"
            c["filing_class"] = "pill--muted"
            c["filing_shape"] = "[-]"
        elif c["filed_with_registrar_on"]:
            c["filing_label"] = f"FILED: {c['filed_with_registrar_on']}"
            c["filing_class"] = "pill--ok"
            c["filing_shape"] = "[OK]"
        else:
            due = date.fromisoformat(c["filing_due_date"])
            delta = days_between(today, due)
            if delta < 0:
                c["filing_label"] = f"OVERDUE BY {-delta}D"
                c["filing_class"] = "pill--over"
                c["filing_shape"] = "[X]"
            elif delta <= 30:
                c["filing_label"] = f"DUE IN {delta}D (Sec. 34(4))"
                c["filing_class"] = "pill--due"
                c["filing_shape"] = "[DUE]"
            else:
                c["filing_label"] = f"DUE {c['filing_due_date']}"
                c["filing_class"] = "pill--muted"
                c["filing_shape"] = "[-]"
        c["shade_class"] = card_shade_class(c)
        # Privacy guardrail (4.1): only the opt-in official contact is shown.
        c["show_contact"] = bool(c["public_contact_email"]) and True

    initiatives = db.query_all(
        """SELECT ci.*, cm.designation AS lead_designation, u.full_name AS lead_name
           FROM committee_initiatives ci
           LEFT JOIN committee_members cm ON cm.id = ci.lead_committee_member_id
           LEFT JOIN users u ON u.id = cm.user_id
           WHERE ci.is_public = 1 ORDER BY ci.completion_pct DESC"""
    )
    for i in initiatives:
        i["status_label"] = STATUS_LABELS[i["status"]]
        i["stage_index"] = ["PROPOSED", "APPROVED", "IN_PROGRESS", "COMPLETED"].index(i["status"])

    circulars = db.query_all(
        """SELECT * FROM announcements WHERE is_public = 1 AND status = 'PUBLISHED'
           ORDER BY published_at DESC LIMIT 6"""
    )

    stats = _governance_stats(
        db.query_all("SELECT * FROM committee_members WHERE is_active = 1"), today
    )

    sla = db.query_one(
        """SELECT COUNT(*) AS total,
                  SUM(CASE WHEN status = 'RESOLVED' THEN 1 ELSE 0 END) AS resolved,
                  AVG(CASE WHEN resolved_at IS NOT NULL
                           THEN (unixepoch(resolved_at) - unixepoch(created_at)) / 86400.0 END) AS mean_days
           FROM tickets"""
    )

    return render(
        request,
        "public/governance.html",
        {
            "committee": committee,
            "initiatives": initiatives,
            "circulars": circulars,
            "stats": stats,
            "sla": sla,
            "active_filter": filter,
            "status_labels": STATUS_LABELS,
            "active_members": society["active_member_count"] if society else 0,
            "collegium_threshold": 300,
        },
    )


# ---------------------------------------------------------------------------
# Notices
# ---------------------------------------------------------------------------

@router.get("/notices", response_class=HTMLResponse)
def notices(request: Request):
    rows = db.query_all(
        """SELECT a.*, u.full_name AS publisher
           FROM announcements a JOIN users u ON u.id = a.published_by
           WHERE a.is_public = 1 AND a.status = 'PUBLISHED'
           ORDER BY a.is_pinned DESC, a.published_at DESC"""
    )
    for r in rows:
        r["body_html"] = md.markdown(r["body_markdown"], extensions=["tables", "fenced_code"])
        r["endorsements"] = _notice_endorsements(r["id"])
    return render(request, "public/notices.html", {"notices": rows})


@router.get("/notices/{slug}", response_class=HTMLResponse)
def notice_detail(request: Request, slug: str):
    row = db.query_one(
        """SELECT a.*, u.full_name AS publisher
           FROM announcements a JOIN users u ON u.id = a.published_by
           WHERE a.slug = ? AND a.is_public = 1 AND a.status = 'PUBLISHED'""",
        (slug,),
    )
    if row is None:
        return render(
            request,
            "error.html",
            {"error_code": "404", "error_title": "Notice not found",
             "error_text": "This notice has been withdrawn or never existed."},
            status_code=404,
        )
    row["body_html"] = md.markdown(row["body_markdown"], extensions=["tables", "fenced_code"])
    row["endorsements"] = _notice_endorsements(row["id"])
    return render(request, "public/notice_detail.html", {"notice": row})


@router.get("/notices/{slug}/pdf")
def notice_detail_pdf(request: Request, slug: str):
    """Signed-record PDF of a live public notice (the archival artifact)."""
    row = db.query_one(
        """SELECT a.*, u.full_name AS publisher
           FROM announcements a JOIN users u ON u.id = a.published_by
           WHERE a.slug = ? AND a.is_public = 1 AND a.status = 'PUBLISHED'""",
        (slug,),
    )
    if row is None:
        return render(
            request,
            "error.html",
            {"error_code": "404", "error_title": "Notice not found",
             "error_text": "This notice has been withdrawn or never existed."},
            status_code=404,
        )
    endorsements = db.query_all(
        """SELECT e.user_id, e.designation, e.endorsed_at, u.full_name
           FROM notice_endorsements e JOIN users u ON u.id = e.user_id
           WHERE e.announcement_id = ? ORDER BY e.endorsed_at""",
        (row["id"],),
    )
    society = db.query_one("SELECT * FROM societies LIMIT 1")
    pdf = notice_pdf.build_notice_pdf(row, society, endorsements,
                                      issuer=row["publisher"])
    audit.log(
        action="NOTICE_PDF_EXPORTED",
        rule_ref="HRRS_ACT_2012_SEC_10_2 | RULE_6_IDENTITY",
        entity_type="announcement",
        entity_id=row["id"],
        diff={"status": {"old_value": None, "new_value": "PUBLIC_DOWNLOAD"},
              "signatures": {"old_value": None, "new_value": len(endorsements)}},
        society_id=row["society_id"],
        ip_address=request.client.host if request.client else None,
    )
    filename = f"notice_{row['slug']}_{date.today().isoformat()}.pdf"
    return Response(
        content=pdf,
        media_type="application/pdf",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


# ---------------------------------------------------------------------------
# Contacts & emergency numbers
# ---------------------------------------------------------------------------

def load_emergency_contacts() -> list[tuple[str, str, str]]:
    """Loads verified emergency and civic services from research/research.txt if available,
    with an authoritative local fallback for Pinjore / Kalka / Panchkula (Haryana)."""
    research_file = Path(__file__).resolve().parent.parent.parent / "research" / "research.txt"
    if research_file.exists():
        try:
            import csv
            with open(research_file, mode="r", encoding="utf-8") as f:
                reader = csv.reader(f)
                rows = [r for r in reader if r and any(c.strip() for c in r)]
                if rows and rows[0][0].strip().lower() == "service":
                    return [(r[0].strip(), r[1].strip(), r[2].strip()) for r in rows[1:] if len(r) >= 3]
        except Exception:
            pass

    return [
        ("Police Control Room (Emergency)", "112", "All emergencies (Integrated Haryana ERSS)"),
        ("Fire & Rescue", "101 / 0172-2560926", "Fire, rescue, evacuation (Panchkula Fire HQ)"),
        ("Ambulance", "108 / 102", "Medical emergency & patient transport"),
        ("Women Helpline", "1091 / 181", "Women in distress / domestic abuse"),
        ("Pinjore Police Station (SHO)", "01733-231403 / 97299-90502", "Local Pinjore police station desk"),
        ("ACP Kalka (Sub-Division)", "01733-222200 / 97299-90500", "Sub-divisional police supervision (Pinjore-Kalka)"),
        ("Panchkula Police Control Room", "0172-2582100", "District police control room"),
        ("District Disaster / DC Control Room", "0172-2566262 / 0172-2561262", "Panchkula district emergency & disaster desk"),
        ("Nearest Govt. Hospital (SDH Kalka)", "01733-220891", "24x7 Sub-Divisional Hospital emergency (Kalka)"),
        ("Local Health Centre (PHC Surajpur / Pinjore)", "89264-84848 / 01733-230844", "Primary health centre (134102)"),
        ("Electricity (UHBVN)", "1912 / 1800-180-1550", "Power outage, line fault, or electrical hazard"),
        ("Gas Leak (All LPG — Indane, HP, Bharat)", "1906", "24x7 emergency LPG leakage response"),
        ("LPG Customer Service (All Brands)", "1800-233-3555", "Non-emergency cylinder/regulator service"),
        ("Municipal Council Kalka-Pinjore", "01733-220818", "Civic emergencies, stray cattle, waterlogging, sanitation"),
    ]


@router.get("/contacts", response_class=HTMLResponse)
def contacts(request: Request):
    society = db.query_one("SELECT * FROM societies LIMIT 1")
    committee = db.query_all(
        """SELECT cm.*, u.full_name, un.canonical_code 
           FROM committee_members cm
           JOIN users u ON u.id = cm.user_id
           LEFT JOIN units un ON un.id = u.unit_id
           WHERE cm.is_active = 1 
           ORDER BY CASE cm.designation
                      WHEN 'PRESIDENT' THEN 1 WHEN 'VICE_PRESIDENT' THEN 2
                      WHEN 'GENERAL_SECRETARY' THEN 3 WHEN 'JOINT_SECRETARY' THEN 4
                      WHEN 'TREASURER' THEN 5 ELSE 6 END,
                    CASE cm.selection_mode
                      WHEN 'ELECTED_GBM' THEN 1 WHEN 'ELECTED_COLLEGIUM' THEN 2
                      ELSE 3 END,
                    cm.created_at ASC"""
    )
    for c in committee:
        c["designation_label"] = DESIGNATION_LABELS.get(c["designation"], c["designation"])
        c["shade_class"] = card_shade_class(c)
        # Privacy guardrail: personal numbers are never published.
        c["show_contact"] = bool(c["public_contact_email"])

    emergency = load_emergency_contacts()
    return render(
        request,
        "public/contacts.html",
        {"committee": committee, "emergency": emergency, "society": society},
    )


# ---------------------------------------------------------------------------
# Form-X self-registration (spec 2.2 workflow 2, section 3.1)
# ---------------------------------------------------------------------------

@router.get("/apply", response_class=HTMLResponse)
def apply_form(
    request: Request,
    errors: list[str] | None = None,
    values: dict | None = None,
    status_code: int = 200,
):
    units = db.query_all(
        """SELECT u.*, (SELECT COUNT(*) FROM users x WHERE x.unit_id = u.id) AS occupants
           FROM units u
           ORDER BY
             CASE WHEN u.canonical_code GLOB '[0-9]*' THEN 0 ELSE 1 END,
             CAST(u.canonical_code AS INTEGER),
             u.canonical_code"""
    )
    return render(
        request,
        "public/apply.html",
        {
            "errors": errors or [],
            "values": values or {},
            "units": units,
            "categories": CATEGORY_LABELS,
            "today": date.today().isoformat(),
        },
        status_code=status_code,
    )


@router.get("/apply/form")
def apply_blank_form(request: Request):
    """Download a blank, printable Form-X membership application (PDF).

    Lets applicants who prefer the paper path fill the form by hand and deliver
    it to the society office instead of submitting the digital form.
    """
    society = db.query_one("SELECT * FROM societies LIMIT 1") or {}
    pdf = build_blank_membership_form_pdf(society)
    return Response(
        content=pdf,
        media_type="application/pdf",
        headers={
            "Content-Disposition": 'attachment; filename="form-x-membership-application-blank.pdf"',
            "Cache-Control": "no-cache",
        },
    )


@router.post("/apply", response_class=HTMLResponse)
async def apply_submit(
    request: Request,
    applicant_name: str = Form(...),
    father_or_spouse_name: str = Form(...),
    date_of_birth: str = Form(...),
    membership_category: str = Form(...),
    flat_id: str = Form(...),
    mobile_number: str = Form(...),
    email: str = Form(...),
    permanent_address: str = Form(...),
    residential_address: str = Form(""),
    occupation: str = Form(""),
    qualification: str = Form(""),
    aadhaar_number: str = Form(""),
    fee_instrument_type: str = Form(...),
    fee_instrument_number: str = Form(...),
    fee_instrument_bank: str = Form(...),
    fee_instrument_date: str = Form(...),
    aims_subscribed: str = Form(""),
    decl_insolvent: str = Form(""),
    decl_sound_mind: str = Form(""),
    decl_moral_turpitude: str = Form(""),
    proof: UploadFile = File(None),
    photo: UploadFile = File(None),
):
    errors: list[str] = []
    values = {
        "applicant_name": applicant_name,
        "father_or_spouse_name": father_or_spouse_name,
        "date_of_birth": date_of_birth,
        "membership_category": membership_category,
        "flat_id": flat_id,
        "mobile_number": mobile_number,
        "email": email,
        "permanent_address": permanent_address,
        "residential_address": residential_address,
        "occupation": occupation,
        "qualification": qualification,
        "aadhaar_number": aadhaar_number,
        "fee_instrument_type": fee_instrument_type,
        "fee_instrument_number": fee_instrument_number,
        "fee_instrument_bank": fee_instrument_bank,
        "fee_instrument_date": fee_instrument_date,
    }

    # --- Sec. 16(i): minimum age 21 on the date of admission ---------------
    try:
        dob = date.fromisoformat(date_of_birth)
    except ValueError:
        dob = None
        errors.append("Date of birth is not a valid date.")
    today = date.today()
    if dob:
        if not is_at_least_21(dob, today):
            errors.append(
                "Sec. 16(i): an applicant must have completed 21 years of age "
                "on the date of admission."
            )

    # --- Required fields (Rule 11(1)) -------------------------------------
    if len(applicant_name.strip()) < 3:
        errors.append("Applicant full legal name is required (at least 3 characters, Sec. 18(1)).")
    if len(father_or_spouse_name.strip()) < 3:
        errors.append("Father's / spouse's name is required (at least 3 characters, Rule 11(1)).")
    if membership_category not in CATEGORY_LABELS:
        errors.append("Select a membership category registered under the bye-laws (Sec. 15).")
    if not flat_id:
        errors.append("Flat / house / plot ID is required.")
    if len(mobile_number.replace(" ", "").replace("+", "").replace("-", "")) < 10:
        errors.append("A valid 10-digit mobile number is required (Sec. 18(1)).")
    if "@" not in email or "." not in email.split("@")[-1]:
        errors.append("A valid email address is required.")
    if len(permanent_address.strip()) < 5:
        errors.append("Permanent address is required (at least 5 characters, Sec. 21(5)).")
    if not residential_address.strip():
        residential_address = permanent_address

    # --- Mandatory Aadhaar & Educational Qualification (Sec. 21(5)) -------
    clean_aadhaar = aadhaar_number.replace(" ", "").replace("-", "")
    if not clean_aadhaar or len(clean_aadhaar) != 12 or not clean_aadhaar.isdigit():
        errors.append("Aadhaar Number is mandatory and must be a valid 12-digit numeric UID (Sec. 21(5)).")
    if not qualification.strip():
        errors.append("Educational / Professional Qualification is mandatory under Society Bye-laws (Sec. 21(5)).")
    if not occupation.strip():
        errors.append("Occupation is mandatory (Rule 11(1)).")

    # --- Rule 11(1): cash is strictly disabled ---------------------------
    if fee_instrument_type.upper() in {"CASH", "CASH_", "NOTES"}:
        errors.append(
            "Rule 11(1): admission fee must be paid from the applicant's own "
            "bank account by UPI / QR code / online transfer / cheque / demand draft / pay order. Cash is not accepted."
        )
    ALLOWED_FEE_INSTRUMENTS = {"UPI_QR", "ONLINE_TRANSFER", "CHEQUE", "DEMAND_DRAFT", "PAY_ORDER"}
    if fee_instrument_type not in ALLOWED_FEE_INSTRUMENTS:
        errors.append("Select a valid non-cash payment instrument (UPI/QR, Online Transfer, Cheque, Demand Draft, or Pay Order).")
    if not fee_instrument_number.strip():
        errors.append("Payment transaction reference, UTR, or cheque number is required (Rule 11(1)).")
    if not fee_instrument_bank.strip():
        errors.append("Bank or payment app name is required (Rule 11(1)).")
    try:
        date.fromisoformat(fee_instrument_date)
    except ValueError:
        errors.append("Instrument date must be a valid date (Rule 11(1)).")

    # --- Sec. 16(ii)/20(1): aims subscription -----------------------------
    if aims_subscribed != "on":
        errors.append("You must subscribe to the Society's aims, objects and bye-laws (Sec. 16(ii)).")

    # --- Sec. 16(iv): three disqualification attestations ------------------
    if decl_insolvent != "on":
        errors.append("Declaration (a): you must attest that you are not an undischarged insolvent.")
    if decl_sound_mind != "on":
        errors.append("Declaration (b): you must attest that you are not of unsound mind.")
    if decl_moral_turpitude != "on":
        errors.append(
            "Declaration (c): you must attest that you have not been convicted of an "
            "offence involving moral turpitude punishable with imprisonment of one year or more."
        )

    # --- Duplicate credential triad check ---------------------------------
    if not errors:
        dup = db.query_one(
            "SELECT id FROM users WHERE lower(email) = lower(?) OR mobile_number = ?",
            (email.strip(), mobile_number.strip()),
        )
        if dup:
            errors.append(
                "An account already exists for this mobile number or email. "
                "Contact the society desk for an in-person reset."
            )
    dup_app = db.query_one(
        """SELECT id FROM form_x_applications
           WHERE (lower(email) = lower(?) OR mobile_number = ?)
             AND status = 'PENDING_VERIFICATION'""",
        (email.strip(), mobile_number.strip()),
    )
    if dup_app:
        errors.append("A Form-X application from this email or mobile number is already awaiting verification.")

    # --- Proof file upload validation ------------------------------------
    proof_filename = None
    id_proof_path = None
    if proof and proof.filename:
        ext = Path(proof.filename).suffix.lower()
        if ext not in {".pdf", ".jpg", ".jpeg", ".png"}:
            errors.append("Identity proof must be a PDF, JPG, or PNG file (Sec. 21(5)).")
        else:
            proof_filename = Path(proof.filename).name

    # --- Passport-size photograph (Sec. 21(5)) ----------------------------
    photo_filename = None
    photo_path = None
    if not photo or not photo.filename:
        errors.append(
            "A recent passport-size photograph of the applicant is mandatory "
            "on Form-X (Sec. 21(5), Rule 11(1))."
        )
    else:
        photo_ext = Path(photo.filename).suffix.lower()
        if photo_ext not in config.PHOTO_ALLOWED_EXTS:
            errors.append(
                "Photograph must be a JPG or PNG file (Sec. 21(5))."
            )
        else:
            photo.file.seek(0, io.SEEK_END)
            photo_size = photo.file.tell()
            photo.file.seek(0)
            if photo_size == 0:
                errors.append("The uploaded photograph is empty. Re-select the file.")
            elif photo_size > config.PHOTO_MAX_UPLOAD_BYTES:
                errors.append(
                    "Photograph must be smaller than "
                    f"{config.PHOTO_MAX_UPLOAD_BYTES // (1024 * 1024)} MB "
                    "(Sec. 21(5))."
                )
            else:
                photo_filename = Path(photo.filename).name

    if errors:
        return apply_form(request, errors=errors, values=values, status_code=422)

    # --- Persist ----------------------------------------------------------
    society_id = db.scalar("SELECT id FROM societies LIMIT 1")
    app_id = db.new_id()

    if proof and proof.filename and proof_filename:
        ext = Path(proof.filename).suffix.lower()
        id_proof_path = f"form_x_{app_id}{ext}"
        target_dest = config.UPLOAD_DIR / id_proof_path
        with open(target_dest, "wb") as buffer:
            shutil.copyfileobj(proof.file, buffer)

    if photo and photo.filename and photo_filename:
        photo_ext = Path(photo.filename).suffix.lower()
        photo_path = f"form_x_photo_{app_id}{photo_ext}"
        with open(config.UPLOAD_DIR / photo_path, "wb") as buffer:
            shutil.copyfileobj(photo.file, buffer)

    db.execute(
        """INSERT INTO form_x_applications
           (id, society_id, applicant_name, father_or_spouse_name, date_of_birth,
            occupation, qualification, aadhaar_number,
            membership_category, flat_id, mobile_number, email, permanent_address,
            residential_address, proof_filename, id_proof_path,
            photo_filename, photo_path, fee_instrument_ref,
            sec16_declarations, aims_subscribed, status, created_at)
           VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
        (
            app_id,
            society_id,
            applicant_name.strip(),
            father_or_spouse_name.strip(),
            date_of_birth,
            occupation.strip() or None,
            qualification.strip() or None,
            clean_aadhaar or None,
            membership_category,
            flat_id,
            mobile_number.strip(),
            email.strip().lower(),
            permanent_address.strip(),
            residential_address.strip(),
            proof_filename,
            id_proof_path,
            photo_filename,
            photo_path,
            db.to_json({
                "type": fee_instrument_type,
                "number": fee_instrument_number.strip(),
                "bank": fee_instrument_bank.strip(),
                "date": fee_instrument_date,
                "cash_accepted": False,  # strictly disabled per Rule 11(1)
            }),
            db.to_json({
                "not_insolvent": decl_insolvent == "on",
                "sound_mind": decl_sound_mind == "on",
                "no_moral_turpitude": decl_moral_turpitude == "on",
            }),
            1 if aims_subscribed == "on" else 0,
            "PENDING_VERIFICATION",
            db.utcnow(),
        ),
    )
    audit.log(
        action="FORM_X_SUBMIT",
        rule_ref="HRRS_ACT_2012_SEC_18_1 | RULE_11_1_FORM_X",
        entity_type="form_x_application",
        entity_id=app_id,
        diff={"status": {"old_value": None, "new_value": "PENDING_VERIFICATION"}},
        society_id=society_id,
        ip_address=request.client.host if request.client else None,
    )

    flash(
        request,
        "Form-X application received. It will be verified by the society "
        "office and you will be notified within the statutory cycle. "
        f"Reference: {app_id[:8].upper()}",
    )
    return RedirectResponse(url="/apply?submitted=1", status_code=303)


# ---------------------------------------------------------------------------
# Verified Local Service Providers Directory (Proposal Notice Feature)
# ---------------------------------------------------------------------------

SERVICE_TRADES = {
    "ELECTRICIAN": "Electrician & Inverter",
    "PLUMBER": "Plumber & Sanitary",
    "MASON": "Mason & Civil Works",
    "CARPENTER": "Carpenter & Wood Work",
    "APPLIANCE_REPAIR": "Appliance Repair",
    "AC_REFRIGERATION": "AC & Refrigeration",
    "RO_PURIFIER": "RO Water Purifier",
    "WELDER_FABRICATOR": "Welder & Gate Fabrication",
    "PAINTER": "Painter & Waterproofing",
    "GARDENER": "Gardener & Lawn Care",
    "SANITATION": "Sanitation & Cleaning",
}


@router.get("/services", response_class=HTMLResponse)
def services_directory(
    request: Request,
    trade: str = "ALL",
    verified_only: str = "0",
    q: str = "",
):
    society = db.query_one("SELECT * FROM societies LIMIT 1")
    where = "society_id = ? AND status = 'ACTIVE'"
    params = [society["id"]]

    if trade and trade != "ALL":
        where += " AND trade = ?"
        params.append(trade)

    if verified_only == "1":
        where += " AND is_verified = 1"

    if q.strip():
        where += " AND (name LIKE ? OR trade_label LIKE ? OR mobile_number LIKE ? OR initial_notes LIKE ?)"
        term = f"%{q.strip()}%"
        params.extend([term, term, term, term])

    providers = db.query_all(
        f"""SELECT * FROM service_providers
            WHERE {where}
            ORDER BY is_verified DESC, rating_avg DESC, rating_count DESC, created_at DESC""",
        params,
    )

    stats = {
        "total_active": db.scalar("SELECT COUNT(*) FROM service_providers WHERE society_id = ? AND status = 'ACTIVE'", (society["id"],), default=0),
        "total_verified": db.scalar("SELECT COUNT(*) FROM service_providers WHERE society_id = ? AND status = 'ACTIVE' AND is_verified = 1", (society["id"],), default=0),
        "total_reviews": db.scalar("SELECT COUNT(*) FROM service_reviews WHERE society_id = ? AND is_approved = 1", (society["id"],), default=0),
        "trades_count": len(set(p["trade"] for p in providers)) if providers else 0,
        "pending_submissions": db.scalar("SELECT COUNT(*) FROM service_providers WHERE society_id = ? AND status = 'PENDING_VERIFICATION'", (society["id"],), default=0),
    }

    return render(
        request,
        "public/services.html",
        {
            "society": society,
            "providers": providers,
            "stats": stats,
            "trades": SERVICE_TRADES,
            "current_trade": trade,
            "verified_only": verified_only,
            "q": q.strip(),
        },
    )


@router.get("/services/recommend", response_class=HTMLResponse)
def service_recommend_form(request: Request, submitted: str = "0"):
    society = db.query_one("SELECT * FROM societies LIMIT 1")
    return render(
        request,
        "public/service_recommend.html",
        {
            "society": society,
            "trades": SERVICE_TRADES,
            "submitted": submitted == "1",
            "errors": {},
            "values": {},
        },
    )


@router.post("/services/recommend", response_class=HTMLResponse)
def service_recommend_submit(
    request: Request,
    name: str = Form(...),
    trade: str = Form(...),
    mobile_number: str = Form(...),
    alternate_phone: str = Form(""),
    whatsapp_number: str = Form(""),
    service_area: str = Form("Aanchal Vihar, Lohgarh, Pinjore"),
    experience_years: str = Form("1"),
    daily_availability: str = Form("08:00 - 20:00 (Daily)"),
    recommended_by_name: str = Form(...),
    recommended_by_house: str = Form(...),
    notes: str = Form(""),
):
    society = db.query_one("SELECT * FROM societies LIMIT 1")
    errors = {}
    values = {
        "name": name, "trade": trade, "mobile_number": mobile_number,
        "alternate_phone": alternate_phone, "whatsapp_number": whatsapp_number,
        "service_area": service_area, "experience_years": experience_years,
        "daily_availability": daily_availability,
        "recommended_by_name": recommended_by_name,
        "recommended_by_house": recommended_by_house,
        "notes": notes,
    }

    if not name.strip():
        errors["name"] = "Technician / Provider Name is required."
    clean_mob = mobile_number.replace(" ", "").replace("-", "").replace("+", "")
    if len(clean_mob) < 10 or not clean_mob.isdigit():
        errors["mobile_number"] = "Valid 10-digit mobile number is required for direct call contact."
    if not recommended_by_name.strip():
        errors["recommended_by_name"] = "Recommender name is required for verification authenticity."
    if not recommended_by_house.strip():
        errors["recommended_by_house"] = "House / Unit number is required (e.g. House 717)."

    if errors:
        return render(
            request,
            "public/service_recommend.html",
            {
                "society": society,
                "trades": SERVICE_TRADES,
                "submitted": False,
                "errors": errors,
                "values": values,
            },
            status_code=422,
        )

    try:
        exp = int(experience_years.strip())
    except ValueError:
        exp = 1

    clean_wa = whatsapp_number.replace(" ", "").replace("-", "").replace("+", "") or clean_mob

    prov_id = db.new_id()
    now_iso = db.utcnow()
    trade_label = SERVICE_TRADES.get(trade, trade.title())

    db.execute(
        """INSERT INTO service_providers (
            id, society_id, name, trade, trade_label, mobile_number,
            alternate_phone, whatsapp_number, service_area, experience_years,
            daily_availability, status, is_verified, verification_badge,
            recommended_by_name, recommended_by_house, initial_notes,
            created_at, updated_at
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
        (
            prov_id, society["id"], name.strip(), trade, trade_label, clean_mob,
            alternate_phone.strip() or None, clean_wa, service_area.strip(), exp,
            daily_availability.strip(), "PENDING_VERIFICATION", 0, None,
            recommended_by_name.strip(), recommended_by_house.strip(), notes.strip() or None,
            now_iso, now_iso
        ),
    )

    audit.log(
        action="SERVICE_PROVIDER_RECOMMEND",
        rule_ref="CIVIC_SERVICE_DIRECTORY_CROWDSOURCE",
        entity_type="service_provider",
        entity_id=prov_id,
        diff={"name": {"old_value": None, "new_value": name.strip()}, "trade": {"old_value": None, "new_value": trade}},
        society_id=society["id"],
        ip_address=request.client.host if request.client else None,
    )

    flash(
        request,
        f"Thank you! Recommendation for '{name.strip()}' ({trade_label}) submitted successfully. "
        "The RWA team will verify the contact and publish it to the Verified Directory."
    )
    return RedirectResponse(url="/services/recommend?submitted=1", status_code=303)


@router.get("/services/{provider_id}", response_class=HTMLResponse)
def service_provider_detail(request: Request, provider_id: str):
    society = db.query_one("SELECT * FROM societies LIMIT 1")
    provider = db.query_one("SELECT * FROM service_providers WHERE id = ?", (provider_id,))
    if not provider:
        return render(request, "error.html", {"status_code": 404, "message": "Service provider not found."}, status_code=404)

    reviews = db.query_all(
        """SELECT * FROM service_reviews
           WHERE provider_id = ? AND is_approved = 1
           ORDER BY created_at DESC""",
        (provider_id,),
    )

    quality_avg = round(sum(r["rating_quality"] or r["rating_overall"] for r in reviews) / len(reviews), 1) if reviews else 0.0
    punctuality_avg = round(sum(r["rating_punctuality"] or r["rating_overall"] for r in reviews) / len(reviews), 1) if reviews else 0.0
    pricing_avg = round(sum(r["rating_pricing"] or r["rating_overall"] for r in reviews) / len(reviews), 1) if reviews else 0.0

    return render(
        request,
        "public/service_detail.html",
        {
            "society": society,
            "provider": provider,
            "reviews": reviews,
            "quality_avg": quality_avg,
            "punctuality_avg": punctuality_avg,
            "pricing_avg": pricing_avg,
            "trades": SERVICE_TRADES,
        },
    )


@router.post("/services/{provider_id}/reviews", response_class=HTMLResponse)
def service_provider_add_review(
    request: Request,
    provider_id: str,
    reviewer_name: str = Form(...),
    reviewer_house: str = Form(...),
    rating_overall: int = Form(...),
    rating_quality: int = Form(5),
    rating_punctuality: int = Form(5),
    rating_pricing: int = Form(5),
    work_done: str = Form(""),
    review_title: str = Form(""),
    review_text: str = Form(...),
):
    society = db.query_one("SELECT * FROM societies LIMIT 1")
    provider = db.query_one("SELECT * FROM service_providers WHERE id = ?", (provider_id,))
    if not provider:
        return render(request, "error.html", {"status_code": 404, "message": "Service provider not found."}, status_code=404)

    rev_id = db.new_id()
    now_iso = db.utcnow()

    db.execute(
        """INSERT INTO service_reviews (
            id, society_id, provider_id, reviewer_name, reviewer_house,
            rating_overall, rating_quality, rating_punctuality, rating_pricing,
            review_title, review_text, work_done, is_approved, created_at
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
        (
            rev_id, society["id"], provider_id, reviewer_name.strip(), reviewer_house.strip(),
            rating_overall, rating_quality, rating_punctuality, rating_pricing,
            review_title.strip() or None, review_text.strip(), work_done.strip() or None, 1, now_iso
        ),
    )

    agg = db.query_one(
        "SELECT COUNT(*) as count, AVG(rating_overall) as avg_score FROM service_reviews WHERE provider_id = ? AND is_approved = 1",
        (provider_id,),
    )
    new_count = agg["count"] or 0
    new_avg = round(agg["avg_score"] or 0.0, 1)

    db.execute(
        "UPDATE service_providers SET rating_avg = ?, rating_count = ?, updated_at = ? WHERE id = ?",
        (new_avg, new_count, now_iso, provider_id),
    )

    audit.log(
        action="SERVICE_REVIEW_ADD",
        rule_ref="COMMUNITY_SERVICE_FEEDBACK_SUBMIT",
        entity_type="service_review",
        entity_id=rev_id,
        diff={"provider_id": {"old_value": None, "new_value": provider_id}, "score": {"old_value": None, "new_value": rating_overall}},
        society_id=society["id"],
        ip_address=request.client.host if request.client else None,
    )

    flash(request, f"Thank you! Your verified review for '{provider['name']}' has been published.")
    return RedirectResponse(url=f"/services/{provider_id}#reviews", status_code=303)
