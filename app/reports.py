"""Report models behind the admin-only PDF report series.

Each report is built here as a renderer-agnostic dict -- plain headings,
paragraphs, bullet lists, label/value pairs, tables -- queried straight from
the database. ``app.report_pdf`` turns that dict into a letterheaded A4 PDF,
so the same model could later be rendered to HTML without touching a single
SQL statement.

Statutory basis (Haryana Registration and Regulation of Societies Act, 2012
and the Rules made thereunder, 2012):

- **Annual Report** -- Sec. 50(1)(iv) read with Rule 24(5): *"an annual
  report on the working of the Society by the Governing Body duly certified
  by the President and Secretary"*, filed with the District Registrar within
  30 days of the AGM as part of the Sec. 50(1) package (alongside Form-XV
  under clause (i), Form-XVII-B under clause (iii) and the accounts under
  clause (v)). There is no prescribed form number for it -- Rule 24(5) is
  the free-form narrative report.
- **Compliance Report** -- the internal governance counterpart of the same
  package: Sec. 18(1) / Rule 12 register entries, Sec. 34(2) / Rule 19
  Form-XVII committee filings, Form-X admission pipeline.
- **Grievance Report** -- operational complaint handling under the bye-laws;
  no statutory form number, useful for the GBM and for the District
  Registrar when asked how grievances are handled.

Every export carries the Rule 23 verification declaration and is signed by
office-bearers chosen at generation time (any two, per Rule 23; the annual
report defaults to President + Secretary because Sec. 50(1)(iv) names them).
"""

from __future__ import annotations

from datetime import date, timedelta

from . import db

# --- vocabularies (kept local so this module has no route-layer deps) -------

DESIGNATION_LABELS = {
    "PRESIDENT": "President",
    "VICE_PRESIDENT": "Vice-President",
    "GENERAL_SECRETARY": "General Secretary",
    "JOINT_SECRETARY": "Joint Secretary",
    "TREASURER": "Treasurer",
    "EXECUTIVE_MEMBER": "Executive Member",
}

_SELECTION_ORDER = ["PRESIDENT", "VICE_PRESIDENT", "GENERAL_SECRETARY",
                    "JOINT_SECRETARY", "TREASURER", "EXECUTIVE_MEMBER"]

SELECTION_LABELS = {
    "ELECTED_GBM": "Elected (GBM)",
    "ELECTED_COLLEGIUM": "Elected (Collegium)",
    "NOMINATED_COOPTED": "Nominated / Co-opted",
}

CATEGORY_LABELS = {
    "FOUNDER": "Founder",
    "LIFE": "Life",
    "ORDINARY": "Ordinary",
    "ASSOCIATE": "Associate",
    "TENURE": "Tenure",
    "HONORARY": "Honorary",
}

MEETING_LABELS = {
    "MOM_GB": "Governing Body",
    "MOM_GBM": "General Body",
    "MOM_COLLEGIUM": "Collegium",
}

INITIATIVE_STATUS_LABELS = {
    "PROPOSED": "Proposed",
    "APPROVED": "Approved",
    "IN_PROGRESS": "In progress",
    "COMPLETED": "Completed",
}

ANNOUNCEMENT_PRIORITY_LABELS = {
    "URGENT": "Urgent",
    "SHUTDOWN": "Utility shutdown",
    "AGM_NOTICE": "AGM notice",
    "GENERAL": "General",
    "EVENT": "Event",
}

TICKET_STATUS_LABELS = {
    "OPEN": "Open",
    "ACKNOWLEDGED": "Acknowledged",
    "IN_PROGRESS": "In progress",
    "AWAITING_CONFIRMATION": "Awaiting confirmation",
    "RESOLVED": "Resolved",
    "REOPENED": "Reopened",
}

TICKET_PRIORITY_LABELS = {
    "URGENT": "Urgent",
    "HIGH": "High",
    "MEDIUM": "Medium",
    "LOW": "Low",
}

# --- report catalogue -------------------------------------------------------

REPORTS: dict[str, dict] = {
    "annual": {
        "title": "Annual Report on the Working of the Society",
        "ref": "Sec. 50(1)(iv) & Rule 24(5)",
        "summary": (
            "Narrative annual report of the Society's working for the financial "
            "year -- governing body, membership movement, meetings, initiatives, "
            "grievances and compliance -- certified by the President and the "
            "Secretary and filed with the District Registrar within 30 days of "
            "the AGM as part of the Sec. 50(1) package."
        ),
        "rule_ref": "HRRS_ACT_2012_SEC_50_1_IV | RULE_24_5_ANNUAL_REPORT",
        "default_signatories": ["PRESIDENT", "GENERAL_SECRETARY"],
        "letter": True,
    },
    "compliance": {
        "title": "Statutory Filings & Compliance Report",
        "ref": "Sec. 18(1), Sec. 34(2) & Rules 12, 19",
        "summary": (
            "Governance health check for the Governing Body: statutory "
            "countdown status, Form-XVII committee filings with the District "
            "Registrar, Form-XII register-entry SLA, the Form-X admission "
            "pipeline and audit-trail coverage for the financial year."
        ),
        "rule_ref": "HRRS_ACT_2012_SEC_18_1 | RULE_12_FORM_XII",
        "default_signatories": ["GENERAL_SECRETARY", "PRESIDENT"],
        "letter": False,
    },
    "helpdesk": {
        "title": "Annual Grievance Redressal Report",
        "ref": "Bye-laws & Sec. 50(1)(iv) supporting statement",
        "summary": (
            "Complaint handling for the financial year: tickets raised, "
            "resolution turnaround, status / priority / category distribution "
            "and the outstanding items -- the evidentiary annexure a District "
            "Registrar or the GBM asks for when the annual report is discussed."
        ),
        "rule_ref": "BYE_LAWS_GRIEVANCE | HRRS_ACT_2012_SEC_50_1_IV",
        "default_signatories": ["GENERAL_SECRETARY", "PRESIDENT"],
        "letter": False,
    },
}

# --- financial-year helpers -------------------------------------------------


def current_fy(today: date | None = None) -> str:
    """Financial year label ('2026-27') containing ``today`` (FY runs Apr-Mar)."""
    today = today or date.today()
    start = today.year if today.month >= 4 else today.year - 1
    return f"{start}-{str(start + 1)[2:]}"


def fy_bounds(fy: str) -> tuple[date, date]:
    """Inclusive (start, end) dates of an 'YYYY-YY' financial year label."""
    head, _, tail = fy.partition("-")
    start_year = int(head)
    if len(tail) != 2 or int(tail) != (start_year + 1) % 100:
        raise ValueError(f"invalid financial year: {fy!r}")
    return date(start_year, 4, 1), date(start_year + 1, 3, 31)


def parse_fy(param: str | None) -> str:
    """Accept 'YYYY-YY' or a bare 'YYYY' (start year); fall back to current FY."""
    value = (param or "").strip()
    if len(value) == 4 and value.isdigit():
        value = f"{value}-{str(int(value) + 1)[2:]}"
    try:
        fy_bounds(value)
        return value
    except (ValueError, TypeError):
        return current_fy()


def offset_fy(fy: str, delta: int) -> str:
    start, _ = fy_bounds(fy)
    year = start.year + delta
    return f"{year}-{str(year + 1)[2:]}"


def fy_label(fy: str) -> str:
    start, end = fy_bounds(fy)
    return f"{start.strftime('%d %B %Y')} to {end.strftime('%d %B %Y')}"


def _fy_params(fy: str) -> tuple[str, str, str]:
    """(start_iso, end_iso_inclusive, end_iso_exclusive) string bounds."""
    start, end = fy_bounds(fy)
    return start.isoformat(), end.isoformat(), (end + timedelta(days=1)).isoformat()


# --- signatories ------------------------------------------------------------


def committee_signatories() -> list[dict]:
    """Active Governing Body members, in signature-block order."""
    case = " ".join(
        f"WHEN '{d}' THEN {i}" for i, d in enumerate(_SELECTION_ORDER, start=1)
    )
    rows = db.query_all(
        f"""SELECT cm.designation, u.full_name
            FROM committee_members cm
            JOIN users u ON u.id = cm.user_id
            WHERE cm.is_active = 1
            ORDER BY CASE cm.designation {case} ELSE 99 END,
                     u.full_name"""
    )
    return [
        {
            "designation": r["designation"],
            "label": DESIGNATION_LABELS.get(r["designation"], r["designation"]),
            "name": r["full_name"],
        }
        for r in rows
    ]


def resolve_signatories(param: list[str] | None, defaults: list[str]) -> list[dict]:
    """Map requested designation codes to people; empty/unknown -> defaults."""
    available = {s["designation"]: s for s in committee_signatories()}
    chosen: list[dict] = []
    for code in param or []:
        code = (code or "").strip().upper()
        if code in available and code not in {c["designation"] for c in chosen}:
            chosen.append(available[code])
    if chosen:
        return chosen
    return [available[c] for c in defaults if c in available]


# --- block helpers ----------------------------------------------------------


def _pairs(rows: list[tuple[str, str]]) -> dict:
    return {"type": "pairs", "rows": [(str(k), str(v if v not in (None, "") else "-"))
                                      for k, v in rows]}


def _table(columns: list[tuple[str, float]], rows: list[list],
           empty: str = "No records during the period.") -> dict:
    clean = [[("-" if c is None or c == "" else str(c)) for c in row] for row in rows]
    if not clean:
        clean = [[empty] + [""] * (len(columns) - 1)]
    return {"type": "table", "columns": columns, "rows": clean}


def _paragraph(text: str) -> dict:
    return {"type": "paragraph", "text": text}


def _bullets(items: list[str]) -> dict:
    return {"type": "bullets", "items": items}


def _subhead(text: str) -> dict:
    return {"type": "subhead", "text": text}


def _truncate(rows: list[list], limit: int, note: str) -> tuple[list[list], str | None]:
    if len(rows) > limit:
        return rows[:limit], f"{note} ({len(rows) - limit} more not shown; export the register from /admin/exports.)"
    return rows, None


def _append_note(section: dict, note: str | None) -> None:
    if note:
        section["blocks"].append(_paragraph(note))


# --- builders ---------------------------------------------------------------


def _district(address: str) -> str:
    """Best-effort district from the registered office ('..., Panchkula, Haryana ...')."""
    parts = [p.strip() for p in (address or "").split(",")]
    for i, part in enumerate(parts):
        if part.startswith("Haryana") and i > 0:
            return parts[i - 1]
    return "Haryana"


def _meeting_label(category: str) -> str:
    """Map a document's meeting category to its body name.

    Prefix-based because seeded rows carry slugged values such as
    'MOM_GB_2025_12' rather than the bare 'MOM_GB'. Longer prefixes are
    tested first so 'MOM_GBM...' is not swallowed by 'MOM_GB...'.
    """
    for prefix in ("MOM_GBM", "MOM_COLLEGIUM", "MOM_GB"):
        if (category or "").startswith(prefix):
            return MEETING_LABELS[prefix]
    return category or "-"


def _annual(start: date, end: date, fy: str) -> dict:
    s, e_incl, e_excl = _fy_params(fy)
    society = db.query_one("SELECT * FROM societies LIMIT 1") or {}
    name = society.get("name") or "the Society"
    reg = society.get("registration_number") or "-"

    # Membership movement ---------------------------------------------------
    active = db.scalar(
        """SELECT COUNT(*) FROM users
           WHERE role != 'SUPER_ADMIN' AND account_status = 'ACTIVE'""",
        default=0,
    )
    admitted = db.scalar(
        """SELECT COUNT(*) FROM users
           WHERE role != 'SUPER_ADMIN' AND admission_date >= ? AND admission_date <= ?""",
        (s, e_incl), default=0,
    )
    ceased = db.scalar(
        """SELECT COUNT(*) FROM users
           WHERE role != 'SUPER_ADMIN' AND cessation_date >= ? AND cessation_date <= ?""",
        (s, e_incl), default=0,
    )
    pending_apps = db.scalar(
        "SELECT COUNT(*) FROM form_x_applications WHERE status = 'PENDING_VERIFICATION'",
        default=0,
    )
    by_category = db.query_all(
        """SELECT membership_category AS cat,
                  SUM(CASE WHEN account_status = 'ACTIVE' THEN 1 ELSE 0 END) AS on_roll,
                  SUM(CASE WHEN admission_date >= ? AND admission_date <= ? THEN 1 ELSE 0 END) AS admitted,
                  SUM(CASE WHEN cessation_date >= ? AND cessation_date <= ? THEN 1 ELSE 0 END) AS ceased
           FROM users WHERE role != 'SUPER_ADMIN'
           GROUP BY membership_category
           ORDER BY on_roll DESC, cat""",
        (s, e_incl, s, e_incl),
    )

    # Governing Body --------------------------------------------------------
    committee = db.query_all(
        """SELECT cm.*, u.full_name FROM committee_members cm
           JOIN users u ON u.id = cm.user_id
           WHERE cm.is_active = 1
           ORDER BY CASE cm.designation
                      WHEN 'PRESIDENT' THEN 1 WHEN 'VICE_PRESIDENT' THEN 2
                      WHEN 'GENERAL_SECRETARY' THEN 3 WHEN 'JOINT_SECRETARY' THEN 4
                      WHEN 'TREASURER' THEN 5 ELSE 6 END"""
    )
    filed = sum(1 for c in committee if c.get("filed_with_registrar_on"))
    gb_rows = [
        [i, DESIGNATION_LABELS.get(c["designation"], c["designation"]),
         c["full_name"], SELECTION_LABELS.get(c["selection_mode"], c["selection_mode"]),
         f"{c['term_start_date']} to {c['term_end_date']}"]
        for i, c in enumerate(committee, start=1)
    ]

    # Meetings --------------------------------------------------------------
    meetings = db.query_all(
        """SELECT doc_category, title, meeting_date, quorum_present, quorum_required
           FROM documents
           WHERE doc_category LIKE 'MOM_%' AND meeting_date >= ? AND meeting_date <= ?
           ORDER BY meeting_date DESC""",
        (s, e_incl),
    )
    meeting_rows = [
        [m["meeting_date"] or "-",
         _meeting_label(m["doc_category"]),
         m["title"],
         f"{m['quorum_present']}/{m['quorum_required']}" if m["quorum_present"] is not None else "-"]
        for m in meetings
    ]
    meeting_rows, meeting_note = _truncate(
        meeting_rows, 12, "Minutes of further meetings are held in the document vault")

    # Initiatives -----------------------------------------------------------
    initiatives = db.query_all(
        """SELECT title, category, status, completion_pct
           FROM committee_initiatives
           WHERE created_at < ?
           ORDER BY CASE status WHEN 'IN_PROGRESS' THEN 1 WHEN 'APPROVED' THEN 2
                                WHEN 'PROPOSED' THEN 3 ELSE 4 END,
                    completion_pct DESC, title""",
        (e_excl,),
    )
    initiative_rows = [
        [i["title"], i["category"],
         INITIATIVE_STATUS_LABELS.get(i["status"], i["status"]),
         f"{i['completion_pct']}%"]
        for i in initiatives
    ]
    initiative_rows, initiative_note = _truncate(
        initiative_rows, 15, "Further initiatives are tracked on the dashboard")

    # Notices ---------------------------------------------------------------
    notices = db.query_all(
        """SELECT title, priority, published_at FROM announcements
           WHERE published_at >= ? AND published_at < ?
             AND status = 'PUBLISHED'
           ORDER BY published_at DESC""",
        (s, e_excl),
    )
    notice_rows = [
        [(n["published_at"] or "")[:10],
         ANNOUNCEMENT_PRIORITY_LABELS.get(n["priority"], n["priority"]),
         n["title"]]
        for n in notices
    ]
    notice_rows, notice_note = _truncate(
        notice_rows, 10, "Older notices remain on the notices page")

    # Grievances ------------------------------------------------------------
    raised = db.scalar(
        "SELECT COUNT(*) FROM tickets WHERE created_at >= ? AND created_at < ?",
        (s, e_excl), default=0,
    )
    resolved = db.scalar(
        """SELECT COUNT(*) FROM tickets
           WHERE created_at >= ? AND created_at < ? AND status = 'RESOLVED'""",
        (s, e_excl), default=0,
    )
    avg_days = db.scalar(
        """SELECT ROUND(AVG(julianday(resolved_at) - julianday(created_at)), 1)
           FROM tickets
           WHERE created_at >= ? AND created_at < ? AND resolved_at IS NOT NULL""",
        (s, e_excl), default=0,
    ) or 0

    # Compliance ------------------------------------------------------------
    overdue_register = db.scalar(
        """SELECT COUNT(*) FROM v_statutory_countdowns
           WHERE form_ref = 'FORM_XII' AND health IN ('OVERDUE', 'CRITICAL')""",
        default=0,
    )

    sections = [
        {"heading": "PARTICULARS OF THE SOCIETY", "blocks": [
            _pairs([
                ("Society", name),
                ("Registration No.", reg),
                ("Registered Office", society.get("registered_office_address") or "-"),
                ("Contact", " | ".join(p for p in (society.get("contact_phone"),
                                                   society.get("contact_email")) if p) or "-"),
                ("Financial Year", f"{fy} ({fy_label(fy)})"),
                ("Members on roll at close of the year", str(active)),
            ]),
        ]},
        {"heading": "GOVERNING BODY AND OFFICE-BEARERS  (Sec. 34)", "blocks": [
            _paragraph(
                f"The Society is governed by a body of {len(committee)} member(s) "
                "holding office for a term not exceeding three years (Sec. 34(3)). "
                f"{filed} of {len(committee)} current members' appointments have been "
                "filed with the District Registrar under Sec. 34(2) / Rule 19 "
                "(Form-XVII / XVII-A)."
            ),
            _table(
                [("Sl.", 0.5), ("Designation", 2.2), ("Name", 2.4),
                 ("Selection", 1.8), ("Term of office", 2.1)],
                gb_rows,
                empty="No active Governing Body members recorded.",
            ),
        ]},
        {"heading": "MOVEMENT IN MEMBERSHIP  (Sec. 15, Sec. 18)", "blocks": [
            _pairs([
                ("Members on roll at close of the year", str(active)),
                ("Admissions during the year", str(admitted)),
                ("Cessations during the year", str(ceased)),
                ("Applications under verification (Form-X)", str(pending_apps)),
            ]),
            _table(
                [("Category", 2.5), ("On roll", 1.2), ("Admitted", 1.2), ("Ceased", 1.2)],
                [[CATEGORY_LABELS.get(r["cat"] or "NONE", r["cat"] or "Not stated"),
                  r["on_roll"], r["admitted"], r["ceased"]] for r in by_category],
                empty="No members recorded.",
            ),
        ]},
        {"heading": "MEETINGS AND MINUTES  (Sec. 37, Rule 16)", "blocks": [
            _paragraph(
                f"{len(meetings)} meeting(s) of the Governing Body / General Body / "
                "Collegium were held during the financial year and their minutes "
                "are recorded in the versioned document vault, signed by the "
                "Chairman and Secretary and confirmed at the succeeding meeting "
                "as required by Sec. 37."
            ),
            _table(
                [("Date", 1.3), ("Body", 1.4), ("Minutes", 4.6), ("Quorum", 1.0)],
                meeting_rows,
                empty="No minutes recorded during the year.",
            ),
        ]},
        {"heading": "ACTIVITIES AND INITIATIVES OF THE GOVERNING BODY", "blocks": [
            _paragraph(
                "The following initiatives were taken up by the Governing Body "
                "during the financial year, each traceable to a resolution "
                "reference where applicable (Sec. 37)."
            ),
            _table(
                [("Initiative", 4.4), ("Category", 1.8), ("Status", 1.6), ("Progress", 1.0)],
                initiative_rows,
                empty="No initiatives recorded during the year.",
            ),
        ]},
        {"heading": "NOTICES AND COMMUNICATIONS ISSUED", "blocks": [
            _pairs([("Notices published during the year", str(len(notices)))]),
            _table(
                [("Published", 1.3), ("Priority", 1.5), ("Notice", 5.4)],
                notice_rows,
                empty="No notices published during the year.",
            ),
        ]},
        {"heading": "GRIEVANCE REDRESSAL", "blocks": [
            _pairs([
                ("Complaints received during the year", str(raised)),
                ("Complaints resolved", str(resolved)),
                ("Pending at close of the year", str(raised - resolved)),
                ("Average days to resolution", str(avg_days)),
            ]),
            _paragraph(
                "Complaints are logged through the society helpdesk with a "
                "ticket number, assigned to a committee member and closed only "
                "after the resident confirms resolution; the full log is "
                "available in the Helpdesk register."
            ),
        ]},
        {"heading": "STATUTORY COMPLIANCE", "blocks": [
            _pairs([
                ("Form-XVII committee filings made / pending",
                 f"{filed} / {len(committee) - filed}"),
                ("Form-XII register entries overdue (Sec. 18(1), Rule 12)",
                 str(overdue_register)),
                ("Form-XV inclusion / deletion return",
                 "Filed with this Sec. 50(1) package (Rule 13, Rule 24(2))"),
            ]),
        ]},
        {"heading": "FINANCIAL STATEMENT  (Sec. 50(1)(v))", "blocks": [
            _paragraph(
                "The audited balance sheet, the receipt and expenditure "
                "statement and the auditor's report for the financial year "
                "were adopted by the Annual General Meeting held under Rule "
                "24(1) and are furnished with this report under Sec. 50(1)(v) "
                "of the Act. No cash transactions above the permitted limits "
                "were made; admissions fees are accepted only through banking "
                "channels (Rule 11(1))."
            ),
        ]},
    ]
    _append_note(sections[3], meeting_note)
    _append_note(sections[4], initiative_note)
    _append_note(sections[5], notice_note)

    letter = {
        "to": [f"The District Registrar of Societies,",
               f"{_district(society.get('registered_office_address') or '')}, Haryana"],
        "subject": (f"Annual Report on the Working of the Society for the "
                    f"Financial Year {fy} - Sec. 50(1)(iv) read with Rule 24(5) "
                    f"of the HRRS Rules, 2012"),
        "salutation": "Sir,",
        "opening": [
            f"The Governing Body of {name} (Registration No. {reg}) has the "
            f"honour to submit the annual report on the working of the Society "
            f"for the financial year {fy} ({fy_label(fy)}), as required under "
            "Sec. 50(1)(iv) of the Haryana Registration and Regulation of "
            "Societies Act, 2012 read with Rule 24(5) of the Rules made "
            "thereunder.",
        ],
        "closing": [
            "A copy of the minutes of the meetings held during the financial "
            "year, the audited accounts with the auditor's report, and the "
            "Form-XV return of members accompany this report under clauses "
            "(i), (v) and (vi) of Sec. 50(1).",
        ],
        "faithfully": "Yours faithfully,",
    }
    return {"letter": letter, "sections": sections}


def _compliance(start: date, end: date, fy: str) -> dict:
    s, e_incl, e_excl = _fy_params(fy)
    society = db.query_one("SELECT * FROM societies LIMIT 1") or {}

    countdowns = db.query_all(
        """SELECT form_ref, health, COUNT(*) AS n, MIN(due_date) AS earliest
           FROM v_statutory_countdowns
           GROUP BY form_ref, health
           ORDER BY form_ref, health"""
    )
    health_labels = {
        "ON_TRACK": "On track", "DUE_SOON": "Due soon", "CRITICAL": "Critical",
        "OVERDUE": "Overdue", "FILED": "Filed", "NOT_APPLICABLE": "Not applicable",
    }
    countdown_rows = [
        [c["form_ref"], health_labels.get(c["health"], c["health"]),
         c["n"], c["earliest"] or "-"]
        for c in countdowns
    ]

    committee = db.query_all(
        """SELECT cm.*, u.full_name FROM committee_members cm
           JOIN users u ON u.id = cm.user_id
           WHERE cm.is_active = 1
           ORDER BY CASE cm.designation
                      WHEN 'PRESIDENT' THEN 1 WHEN 'VICE_PRESIDENT' THEN 2
                      WHEN 'GENERAL_SECRETARY' THEN 3 WHEN 'JOINT_SECRETARY' THEN 4
                      WHEN 'TREASURER' THEN 5 ELSE 6 END"""
    )
    filing_rows = [
        [DESIGNATION_LABELS.get(c["designation"], c["designation"]),
         c["full_name"], c["statutory_form_type"] or "FORM_XVII",
         c["filing_due_date"] or "-",
         c["filed_with_registrar_on"] or "PENDING"]
        for c in committee
    ]

    app_counts = {
        r["status"]: r["n"]
        for r in db.query_all(
            """SELECT status, COUNT(*) AS n FROM form_x_applications
               WHERE created_at >= ? AND created_at < ? GROUP BY status""",
            (s, e_excl),
        )
    }
    audit_total = db.scalar("SELECT COUNT(*) FROM audit_logs", default=0)
    audit_latest = db.scalar("SELECT MAX(created_at) FROM audit_logs", default=None)

    sections = [
        {"heading": "PARTICULARS", "blocks": [
            _pairs([
                ("Society", society.get("name") or "-"),
                ("Registration No.", society.get("registration_number") or "-"),
                ("Financial Year", f"{fy} ({fy_label(fy)})"),
                ("Report generated", date.today().isoformat()),
            ]),
        ]},
        {"heading": "STATUTORY COUNTDOWN STATUS  (v_statutory_countdowns)", "blocks": [
            _paragraph(
                "Live status of every dated statutory obligation the portal "
                "tracks: Form-XII register entries due within 15 days of "
                "admission (Sec. 18(1) / Rule 12) and Form-XVII committee "
                "filings due within 30 days of appointment (Sec. 34(2) / "
                "Rule 19)."
            ),
            _table(
                [("Form", 1.6), ("Health", 1.8), ("Items", 1.0), ("Earliest due", 1.8)],
                countdown_rows,
                empty="No statutory obligations currently tracked.",
            ),
        ]},
        {"heading": "COMMITTEE FILINGS WITH THE DISTRICT REGISTRAR", "blocks": [
            _table(
                [("Designation", 2.2), ("Name", 2.6), ("Form", 1.5),
                 ("Filing due", 1.6), ("Filed on", 1.6)],
                filing_rows,
                empty="No active committee members recorded.",
            ),
        ]},
        {"heading": "FORM-X ADMISSION PIPELINE  (Sec. 15-16, Rule 11(1))",
         "blocks": [
            _pairs([
                ("Applications received in the year",
                 str(sum(app_counts.values()))),
                ("Pending verification", str(app_counts.get("PENDING_VERIFICATION", 0))),
                ("Approved", str(app_counts.get("APPROVED", 0))),
                ("Rejected", str(app_counts.get("REJECTED", 0))),
            ]),
            _paragraph(
                "Every admission is checked for minimum age of 21 years "
                "(Sec. 16(i)), KYC particulars including a passport-size "
                "photograph (Sec. 21(5)) and non-cash payment of the fee "
                "(Rule 11(1)) before approval."
            ),
        ]},
        {"heading": "IMMUTABLE AUDIT TRAIL", "blocks": [
            _pairs([
                ("Audit entries recorded", str(audit_total)),
                ("Latest entry", str(audit_latest or "-")),
                ("Integrity", "Hash-chained entries (prev_hash / entry_hash)"),
            ]),
        ]},
    ]
    return {"letter": None, "sections": sections}


def _helpdesk(start: date, end: date, fy: str) -> dict:
    s, e_incl, e_excl = _fy_params(fy)
    society = db.query_one("SELECT * FROM societies LIMIT 1") or {}

    def _count(where: str, params: tuple) -> int:
        return db.scalar(
            f"SELECT COUNT(*) FROM tickets WHERE {where}", params, default=0
        )

    raised = _count("created_at >= ? AND created_at < ?", (s, e_excl))
    resolved = _count("created_at >= ? AND created_at < ? AND status = 'RESOLVED'",
                      (s, e_excl))
    pending = _count("created_at >= ? AND created_at < ? AND status != 'RESOLVED'",
                     (s, e_excl))
    avg_days = db.scalar(
        """SELECT ROUND(AVG(julianday(resolved_at) - julianday(created_at)), 1)
           FROM tickets
           WHERE created_at >= ? AND created_at < ? AND resolved_at IS NOT NULL""",
        (s, e_excl), default=0,
    ) or 0
    avg_rating = db.scalar(
        """SELECT ROUND(AVG(feedback_rating), 2) FROM tickets
           WHERE created_at >= ? AND created_at < ? AND feedback_rating IS NOT NULL""",
        (s, e_excl), default=None,
    )

    def _dist(column: str, labels: dict, order: str) -> list[list]:
        return [
            [labels.get(r[column], r[column]), r["n"]]
            for r in db.query_all(
                f"""SELECT {column}, COUNT(*) AS n FROM tickets
                    WHERE created_at >= ? AND created_at < ?
                    GROUP BY {column} ORDER BY {order}""",
                (s, e_excl),
            )
        ]

    by_status = _dist("status", TICKET_STATUS_LABELS, "n DESC")
    by_priority = _dist(
        "priority", TICKET_PRIORITY_LABELS,
        "CASE priority WHEN 'URGENT' THEN 1 WHEN 'HIGH' THEN 2 "
        "WHEN 'MEDIUM' THEN 3 ELSE 4 END",
    )
    by_category = _dist("category", {}, "n DESC LIMIT 8")

    detail = db.query_all(
        """SELECT t.created_at, t.priority, t.category, t.subject, t.status,
                  un.canonical_code
           FROM tickets t
           LEFT JOIN units un ON un.id = t.unit_id
           WHERE t.created_at >= ? AND t.created_at < ?
           ORDER BY t.created_at DESC""",
        (s, e_excl),
    )
    detail_rows = [
        [(t["created_at"] or "")[:10],
         TICKET_PRIORITY_LABELS.get(t["priority"], t["priority"]),
         t["category"], t["subject"],
         TICKET_STATUS_LABELS.get(t["status"], t["status"]),
         t["canonical_code"] or "-"]
        for t in detail
    ]
    detail_rows, detail_note = _truncate(
        detail_rows, 15, "Older tickets are available in the helpdesk register")

    sections = [
        {"heading": "PARTICULARS", "blocks": [
            _pairs([
                ("Society", society.get("name") or "-"),
                ("Financial Year", f"{fy} ({fy_label(fy)})"),
            ]),
        ]},
        {"heading": "OVERVIEW", "blocks": [
            _pairs([
                ("Complaints received", str(raised)),
                ("Resolved during the year", str(resolved)),
                ("Pending at close of the year", str(pending)),
                ("Average days to resolution", str(avg_days)),
                ("Average resident feedback rating (1-5)",
                 str(avg_rating) if avg_rating is not None else "-"),
            ]),
        ]},
        {"heading": "ANALYSIS", "blocks": [
            _subhead("By status"),
            _table([("Status", 3.0), ("Tickets", 1.0)], by_status,
                   empty="No tickets raised during the year."),
            _subhead("By priority"),
            _table([("Priority", 3.0), ("Tickets", 1.0)], by_priority,
                   empty="No tickets raised during the year."),
            _subhead("By category (top 8)"),
            _table([("Category", 3.0), ("Tickets", 1.0)], by_category,
                   empty="No tickets raised during the year."),
        ]},
        {"heading": "TICKETS RAISED DURING THE YEAR", "blocks": [
            _table(
                [("Date", 1.2), ("Priority", 1.1), ("Category", 1.6),
                 ("Subject", 3.9), ("Status", 1.5), ("Unit", 0.9)],
                detail_rows,
                empty="No tickets raised during the year.",
            ),
        ]},
    ]
    _append_note(sections[3], detail_note)
    return {"letter": None, "sections": sections}


_BUILDERS = {
    "annual": _annual,
    "compliance": _compliance,
    "helpdesk": _helpdesk,
}


def build_report(slug: str, fy: str) -> dict:
    """Build the full report model for ``slug`` covering financial year ``fy``."""
    meta = REPORTS[slug]
    start, end = fy_bounds(fy)
    body = _BUILDERS[slug](start, end, fy)
    return {
        "slug": slug,
        "title": meta["title"],
        "ref": meta["ref"],
        "rule_ref": meta["rule_ref"],
        "fy": fy,
        "fy_label": fy_label(fy),
        "generated_on": date.today().isoformat(),
        "default_signatories": list(meta["default_signatories"]),
        "letter": body["letter"],
        "sections": body["sections"],
        "declaration": (
            "We declare that the particulars furnished above are true and "
            "correct to the best of our knowledge and belief."
        ),
        "certification": {
            "annual": (
                "Certified that the above annual report on the working of the "
                "Society has been prepared by the Governing Body and is "
                "submitted under Sec. 50(1)(iv) of the Haryana Registration "
                "and Regulation of Societies Act, 2012 read with Rule 24(5) "
                "of the Rules made thereunder."
            ),
            "compliance": (
                "Certified that the filings and statutory positions stated "
                "above are true and correct to the best of our knowledge and "
                "are supported by the registers maintained under the Haryana "
                "Registration and Regulation of Societies Act, 2012."
            ),
            "helpdesk": (
                "Certified that the grievance record stated above is a true "
                "extract of the helpdesk register maintained by the Society."
            ),
        }[slug],
    }
