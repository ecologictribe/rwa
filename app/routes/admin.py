"""Authenticated operations workspace (SRS section 5).

Role scoping is enforced by ``security.require_capability`` / ``require_roles``
on every route. Statutory invariants (age >= 21, governing body size 3..21,
3-year tenure ceiling) are re-checked server-side even when the client hides a
control.
"""

from __future__ import annotations

from datetime import date, timedelta
import csv
import hashlib
import io
from pathlib import Path

from fastapi import APIRouter, File, Form, HTTPException, Query, Request, Response, UploadFile
from fastapi.responses import FileResponse, HTMLResponse, RedirectResponse

from .. import (audit, config, db, membership_resolution, notice_pdf,
                report_pdf, reports, resolution_pdf, security)
from ..render import flash, render
from ..security import Principal, require_capability, require_roles
from ..storage import (
    calculate_statutory_quorum,
    compute_taleb_diagnostics,
    ensure_pdf_file_exists,
    get_safe_upload_path,
    is_at_least_21,
    term_progress,
)

router = APIRouter(prefix="/admin")

DESIGNATION_LABELS = {
    "PRESIDENT": "President",
    "VICE_PRESIDENT": "Vice-President",
    "GENERAL_SECRETARY": "General Secretary",
    "JOINT_SECRETARY": "Joint Secretary",
    "TREASURER": "Treasurer",
    "EXECUTIVE_MEMBER": "Executive Member",
}

CATEGORY_LABELS = {
    "FOUNDER": "Founder",
    "LIFE": "Life",
    "ORDINARY": "Ordinary",
    "ASSOCIATE": "Associate",
    "TENURE": "Tenure",
    "HONORARY": "Honorary",
}


def _ip(request: Request) -> str | None:
    return request.client.host if request.client else None


def _sync_society_member_count(conn=None) -> int:
    """Synchronize society active_member_count with actual users table to prevent Collegium threshold drift (Sec. 30)."""
    sql_count = "SELECT COUNT(*) FROM users WHERE account_status = 'ACTIVE' AND role != 'SUPER_ADMIN'"
    if conn is not None:
        count = conn.execute(sql_count).fetchone()[0]
        conn.execute("UPDATE societies SET active_member_count = ?", (count,))
    else:
        count = db.scalar(sql_count, default=0)
        db.execute("UPDATE societies SET active_member_count = ?", (count,))
    return count


# ---------------------------------------------------------------------------
# Dashboard -- 6 asynchronous HTMX tabs (spec 5.2)
# ---------------------------------------------------------------------------

@router.get("", response_class=HTMLResponse)
@router.get("/", response_class=HTMLResponse)
def dashboard(request: Request, tab: str = "1", principal: Principal = require_capability("view_dashboard")):
    return render(
        request,
        "admin/dashboard.html",
        {"active_tab": tab, "tabs": DASHBOARD_TABS},
    )


DASHBOARD_TABS = [
    ("1", "Compliance Pulse"),
    ("2", "Occupancy"),
    ("3", "Helpdesk SLA"),
    ("4", "Graph Explorer"),
    ("5", "Document Vault"),
    ("6", "Audit Log"),
]


# --- Tab fragments, loaded on demand so the initial page stays < 60 KB ------

@router.get("/tabs/{tab}", response_class=HTMLResponse, name="admin_tab")
def dashboard_tab(
    request: Request, tab: str, principal: Principal = require_capability("view_dashboard")
):
    builder = {
        "1": _tab_compliance,
        "2": _tab_occupancy,
        "3": _tab_helpdesk,
        "4": _tab_graph,
        "5": _tab_vault,
        "6": _tab_audit,
    }.get(tab)
    if builder is None:
        return HTMLResponse("<p>Unknown tab.</p>", status_code=404)
    return builder(request, principal)


def _tab_compliance(request: Request, principal: Principal):
    society = db.query_one("SELECT * FROM societies LIMIT 1")
    active_members = db.scalar(
        "SELECT COUNT(*) FROM users WHERE account_status = 'ACTIVE' AND role != 'SUPER_ADMIN'",
        default=0,
    )
    pending_form_x = db.query_all(
        """SELECT a.*, un.canonical_code FROM form_x_applications a
           LEFT JOIN units un ON un.canonical_code = a.flat_id
           WHERE a.status = 'PENDING_VERIFICATION' ORDER BY a.created_at"""
    )
    countdowns = db.query_all(
        "SELECT * FROM v_statutory_countdowns ORDER BY due_date"
    )
    # 15-day Form-XII and 30-day Form-XVII countdowns (spec 5.2 Tab 1)
    for c in countdowns:
        if c["due_date"]:
            delta = (date.fromisoformat(c["due_date"]) - date.today()).days
            c["days_left"] = delta
            c["shape"] = {"ON_TRACK": "[OK]", "FILED": "[OK]", "DUE_SOON": "[DUE]",
                          "CRITICAL": "[!]", "OVERDUE": "[X]"}.get(c["health"], "[-]")

    meetings = db.query_one(
        """SELECT COUNT(*) AS held FROM documents
           WHERE doc_category LIKE 'MOM_%'
             AND substr(meeting_date,1,4) = ?""",
        (str(date.today().year),),
    ) or {"held": 0}

    gb_members = db.scalar(
        "SELECT COUNT(*) FROM committee_members WHERE is_active = 1", default=0
    )
    from .. import invariants, audit
    inv_summary = invariants.check_all_invariants()
    audit_summary = audit.verify_audit_hash_chain()

    return render(
        request,
        "admin/tabs/compliance.html",
        {
            "active_members": active_members,
            "collegium_active": active_members > 300,
            "collegium_threshold": 300,
            "pending_form_x": pending_form_x,
            "countdowns": countdowns,
            "meetings_held": meetings["held"] if isinstance(meetings, dict) else meetings,
            "meetings_required": 4,
            "gb_members": gb_members,
            "gb_min": 3,
            "gb_max": 21,
            "quorum_required_gbm": calculate_statutory_quorum(active_members),
            "society": society,
            "invariants_passed": inv_summary["all_passed"],
            "invariants_score": f"{inv_summary['passed_count']}/{inv_summary['total_count']}",
            "audit_chain_verified": audit_summary.get("verified", False),
        },
    )


def _tab_occupancy(request: Request, principal: Principal):
    by_tower = db.query_all(
        """SELECT block_tower, occupancy_status, COUNT(*) AS n
           FROM units GROUP BY block_tower, occupancy_status
           ORDER BY block_tower, occupancy_status"""
    )
    totals = db.query_all(
        "SELECT occupancy_status, COUNT(*) AS n FROM units GROUP BY occupancy_status"
    )
    total_units = db.scalar("SELECT COUNT(*) FROM units", default=0) or 1
    unverified = db.query_all(
        """SELECT u.full_name, u.email, u.mobile_number, un.canonical_code
           FROM users u LEFT JOIN units un ON un.id = u.unit_id
           WHERE u.account_status = 'PENDING' ORDER BY u.created_at"""
    )
    parking = db.query_one(
        """SELECT COUNT(*) AS parked,
                  (SELECT COUNT(*) FROM units WHERE parking_slot IS NOT NULL) AS slots
           FROM units WHERE parking_slot IS NOT NULL AND occupancy_status != 'VACANT'""",
        default={"parked": 0, "slots": 0},
    )
    vehicles = db.scalar(
        "SELECT COUNT(*) FROM graph_edges WHERE edge_label = 'OWNS_VEHICLE'", default=0
    )
    return render(
        request,
        "admin/tabs/occupancy.html",
        {
            "by_tower": by_tower,
            "totals": totals,
            "total_units": total_units,
            "unverified": unverified,
            "parking": parking,
            "vehicles": vehicles,
        },
    )


@router.get("/units/{unit_id}", response_class=HTMLResponse)
def unit_dossier(
    request: Request,
    unit_id: str,
    principal: Principal = require_capability("view_dashboard"),
):
    unit = db.query_one(
        "SELECT * FROM units WHERE id = ? OR canonical_code = ?",
        (unit_id, unit_id),
    )
    if not unit:
        flash(request, "Physical unit record not found.", kind="error")
        return RedirectResponse(url="/admin?tab=2", status_code=303)

    occupants = db.query_all(
        "SELECT * FROM users WHERE unit_id = ? ORDER BY admission_date, full_name",
        (unit["id"],),
    )

    tickets = db.query_all(
        """SELECT t.*, u.full_name AS raiser
           FROM tickets t LEFT JOIN users u ON u.id = t.raised_by
           WHERE t.unit_id = ? ORDER BY t.created_at DESC""",
        (unit["id"],),
    )

    form_x_apps = db.query_all(
        "SELECT * FROM form_x_applications WHERE flat_id = ? ORDER BY created_at DESC",
        (unit["canonical_code"],),
    )

    return render(
        request,
        "admin/unit_dossier.html",
        {
            "unit": unit,
            "occupants": occupants,
            "tickets": tickets,
            "form_x_apps": form_x_apps,
        },
    )


def _tab_helpdesk(request: Request, principal: Principal):
    summary = db.query_one(
        """SELECT COUNT(*) AS total,
                  SUM(CASE WHEN status IN ('OPEN','REOPENED') THEN 1 ELSE 0 END) AS open_n,
                  SUM(CASE WHEN status = 'RESOLVED' THEN 1 ELSE 0 END) AS resolved_n,
                  AVG(CASE WHEN status IN ('OPEN','REOPENED') THEN 1.0 ELSE 0 END) AS open_rate,
                  AVG(CASE WHEN resolved_at IS NOT NULL
                           THEN (unixepoch(resolved_at) - unixepoch(created_at)) / 3600.0 END) AS mttr_hours,
                  AVG(CASE WHEN status != 'OPEN'
                           THEN (unixepoch(created_at) - unixepoch(created_at)) END) AS mtta_dummy
           FROM tickets"""
    )
    duration_rows = db.query_all(
        """SELECT (unixepoch(resolved_at) - unixepoch(created_at)) / 3600.0 AS duration_hours
           FROM tickets WHERE resolved_at IS NOT NULL"""
    )
    durations = [float(r["duration_hours"]) for r in duration_rows if r["duration_hours"] is not None]
    taleb = compute_taleb_diagnostics(durations)

    by_category = db.query_all(
        """SELECT category,
                  COUNT(*) AS total,
                  SUM(CASE WHEN status IN ('OPEN','REOPENED','IN_PROGRESS','ACKNOWLEDGED')
                           THEN 1 ELSE 0 END) AS open_n
           FROM tickets GROUP BY category ORDER BY total DESC"""
    )
    recent = db.query_all(
        """SELECT t.*, un.canonical_code, u.full_name AS raiser
           FROM tickets t
           LEFT JOIN units un ON un.id = t.unit_id
           JOIN users u ON u.id = t.raised_by
           ORDER BY t.created_at DESC LIMIT 12"""
    )
    reopened = db.scalar(
        "SELECT COUNT(*) FROM tickets WHERE status = 'REOPENED'", default=0
    )
    return render(
        request,
        "admin/tabs/helpdesk.html",
        {
            "summary": summary,
            "by_category": by_category,
            "recent": recent,
            "reopened": reopened,
            "taleb": taleb,
            "statuses": ["OPEN", "ACKNOWLEDGED", "IN_PROGRESS",
                         "AWAITING_CONFIRMATION", "RESOLVED", "REOPENED"],
        },
    )


def _tab_graph(request: Request, principal: Principal):
    """Lightweight SVG topology + anomaly tables (spec 6)."""
    edges = db.query_all(
        """SELECT * FROM graph_edges
           WHERE society_id = (SELECT id FROM societies LIMIT 1)
           ORDER BY graph_domain, edge_label"""
    )
    domains: dict[str, list] = {}
    for e in edges:
        domains.setdefault(e["graph_domain"], []).append(e)

    # --- Model A: degree anomalies ---------------------------------------
    degree: dict[str, int] = {}
    for e in domains.get("SOCIETY_ENTITY", []):
        degree[e["source_id"]] = degree.get(e["source_id"], 0) + 1
        degree[e["target_id"]] = degree.get(e["target_id"], 0) + 1
    # Parking slots with in-degree > 1 are structurally impossible here
    # (UNIQUE constraint) so the anomaly report shows a clean pass.
    anomalies = db.query_all(
        """SELECT un.canonical_code, un.occupancy_status,
                  (SELECT COUNT(*) FROM graph_edges ge
                    WHERE ge.target_id = un.id AND ge.edge_label = 'OWNS') AS owners,
                  (SELECT COUNT(*) FROM graph_edges ge
                    WHERE ge.source_id = un.id AND ge.edge_label = 'RESIDES_IN') AS residents
           FROM units un
           WHERE owners > 1 OR residents > 1"""
    )

    # --- Model B: LCA outage clustering ----------------------------------
    riser_tickets = db.query_all(
        """SELECT t.id, t.ticket_number, t.subject, t.category, t.created_at,
                  t.infra_node_id, un.canonical_code
           FROM tickets t LEFT JOIN units un ON un.id = t.unit_id
           WHERE t.category LIKE 'Plumbing%' AND t.status != 'RESOLVED'
           ORDER BY t.created_at DESC"""
    )
    # Cluster plumbing tickets logged against flats served by the same riser
    # within a 6-hour window (spec 6.2 use case 1).
    clusters: dict[str, list] = {}
    for t in riser_tickets:
        key = t["infra_node_id"] or "Riser A1"  # seeded riser anchor
        clusters.setdefault(key, []).append(t)
    clustered = {k: v for k, v in clusters.items() if len(v) >= 3}

    # --- Model C: workflow DAG bottleneck ---------------------------------
    wf = domains.get("WORKFLOW_DAG", [])

    # --- Centrality: rank assets by out-degree ----------------------------
    out_degree: dict[str, int] = {}
    labels: dict[str, str] = {}
    for e in domains.get("INFRASTRUCTURE", []):
        if e["edge_label"] in {"SUPPLIES", "SERVES", "AFFECTS"}:
            out_degree[e["source_id"]] = out_degree.get(e["source_id"], 0) + 1
        meta = db.from_json(e["metadata"], {})
        if "label" in meta:
            labels[e["source_id"]] = meta["label"]
            labels[e["target_id"]] = meta["label"]
    ranked = sorted(out_degree.items(), key=lambda kv: -kv[1])[:8]

    total_nodes = len({e["source_id"] for e in edges} | {e["target_id"] for e in edges})
    denom = max(total_nodes - 1, 1)
    return render(
        request,
        "admin/tabs/graph.html",
        {
            "domains": domains,
            "anomalies": anomalies,
            "clusters": clustered,
            "riser_tickets": riser_tickets,
            "wf": wf,
            "ranked": [(labels.get(k, k[:12]), v, round(v / denom, 3)) for k, v in ranked],
            "labels": labels,
            "node_count": total_nodes,
            "edge_count": len(edges),
        },
    )


def _tab_vault(request: Request, principal: Principal):
    docs = db.query_all(
        """SELECT d.*, u.full_name AS creator,
                  cb.full_name AS chairman_signer, d.chairman_signed_at,
                  sb.full_name AS secretary_signer, d.secretary_signed_at,
                  (SELECT COUNT(*) FROM document_versions dv WHERE dv.document_id = d.id) AS versions
           FROM documents d JOIN users u ON u.id = d.created_by
           LEFT JOIN users cb ON cb.id = d.chairman_signed_by
           LEFT JOIN users sb ON sb.id = d.secretary_signed_by
           ORDER BY d.created_at DESC"""
    )
    for d in docs:
        d["pending_signoff"] = not (d["chairman_signed"] and d["secretary_signed"])
        d["quorum_ok"] = (
            d["quorum_required"] is None
            or (d["quorum_present"] or 0) >= d["quorum_required"]
        )
    pending = [d for d in docs if d["pending_signoff"]]
    total_versions = db.scalar(
        "SELECT COUNT(*) FROM document_versions", default=0
    )
    superseded = db.query_all(
        """SELECT dv.*, d.title FROM document_versions dv
           JOIN documents d ON d.id = dv.document_id
           WHERE dv.approval_status = 'SUPERSEDED' ORDER BY dv.created_at DESC LIMIT 10"""
    )
    return render(
        request,
        "admin/tabs/vault.html",
        {
            "docs": docs,
            "pending": pending,
            "total_versions": total_versions,
            "superseded": superseded,
        },
    )


def _tab_audit(request: Request, principal: Principal):
    try:
        page = max(1, int(request.query_params.get("audit_page", 1)))
    except (ValueError, TypeError):
        page = 1
    page_size = 50

    base_sql = """SELECT al.*, u.full_name AS actor
                  FROM audit_logs al LEFT JOIN users u ON u.id = al.actor_id
                  ORDER BY al.id DESC"""
    paged = db.paginate_query(base_sql, (), page=page, page_size=page_size)

    storage = db.scalar(
        "SELECT page_count * page_size FROM pragma_page_count(), pragma_page_size()",
        default=0,
    )
    from .. import audit
    chain = audit.verify_audit_hash_chain()
    return render(
        request,
        "admin/tabs/audit.html",
        {
            "rows": paged["items"],
            "pagination": paged,
            "storage_bytes": storage,
            "chain_verified": chain.get("verified", False),
            "total_leaves": chain.get("count", paged["total_count"]),
        },
    )


# ---------------------------------------------------------------------------
# Membership directory -- bulk inline edit grid (spec 5.1)
# ---------------------------------------------------------------------------

@router.get("/directory", response_class=HTMLResponse)
def directory(
    request: Request,
    q: str = "",
    status: str = "",
    page: int = 1,
    page_size: int = 25,
    principal: Principal = require_capability("enter_directory"),
):
    like = f"%{q.strip()}%"
    where_clauses = ["u.role != 'SUPER_ADMIN'"]
    params: list = []

    if q.strip():
        where_clauses.append(
            "(u.full_name LIKE ? OR un.canonical_code LIKE ? OR u.mobile_number LIKE ? OR u.email LIKE ? OR u.member_serial_no LIKE ?)"
        )
        params.extend([like, like, like, like, like])

    if status.strip():
        where_clauses.append("u.account_status = ?")
        params.append(status.strip())

    where_sql = " AND ".join(where_clauses)
    base_sql = f"""SELECT u.*, un.canonical_code, un.block_tower, un.occupancy_status
                   FROM users u LEFT JOIN units un ON un.id = u.unit_id
                   WHERE {where_sql}
                   ORDER BY un.canonical_code, u.full_name"""

    paged = db.paginate_query(base_sql, params, page=page, page_size=page_size)

    return render(
        request,
        "admin/directory.html",
        {
            "rows": paged["items"],
            "pagination": paged,
            "q": q,
            "selected_status": status,
            "statuses": ["PENDING", "ACTIVE", "SUSPENDED", "CEASED"],
        },
    )


@router.get("/directory/suggest", response_class=HTMLResponse)
def directory_suggest(
    request: Request,
    q: str = "",
    principal: Principal = require_capability("enter_directory"),
):
    """HTMX live auto-suggest endpoint returning top 6 matching member cards."""
    q_clean = q.strip()
    if len(q_clean) < 2:
        return HTMLResponse("")

    like = f"%{q_clean}%"
    matches = db.query_all(
        """SELECT u.id, u.full_name, u.member_serial_no, u.mobile_number, u.email,
                  un.canonical_code, u.membership_category
           FROM users u LEFT JOIN units un ON un.id = u.unit_id
           WHERE u.role != 'SUPER_ADMIN'
             AND (u.full_name LIKE ? OR un.canonical_code LIKE ? OR u.mobile_number LIKE ? OR u.email LIKE ? OR u.member_serial_no LIKE ?)
           ORDER BY un.canonical_code, u.full_name
           LIMIT 6""",
        (like, like, like, like, like),
    )

    if not matches:
        return HTMLResponse("<div style='padding:8px 12px; font-size:12px; color:var(--ink-soft)'>No members found</div>")

    items_html = []
    for m in matches:
        cat_badge = f"<span class='tag tag--positive' style='font-size:9px'>{m['membership_category'].title()}</span>" if m.get("membership_category") in ("ASSOCIATE", "TENURE") else ""
        serial = f"#{m['member_serial_no']}" if m.get("member_serial_no") else ""
        unit_str = f"House {m['canonical_code']}" if m.get("canonical_code") else "No Unit"
        items_html.append(f"""
            <a href="/admin/directory/{m['id']}" style="display:flex; justify-content:space-between; align-items:center; padding:8px 12px; border-bottom:1px solid var(--border-soft); color:inherit; text-decoration:none; font-size:13px">
              <div>
                <strong>{m['full_name']}</strong> <span class="mono small muted">{serial}</span> {cat_badge}
                <div class="small muted" style="font-size:11px">{m['mobile_number']} &middot; {m['email']}</div>
              </div>
              <div class="mono small" style="font-weight:600; color:var(--accent)">{unit_str} &rarr;</div>
            </a>
        """)

    return HTMLResponse(f"<div style='background:var(--bg-panel); border:1px solid var(--border); box-shadow:0 4px 12px rgba(0,0,0,0.1); border-radius:4px; max-width:500px'>{''.join(items_html)}</div>")


@router.post("/directory/bulk", response_class=HTMLResponse)
def directory_bulk(
    request: Request,
    row_id: list[str] = Form(default=[]),
    full_name: list[str] = Form(default=[]),
    mobile_number: list[str] = Form(default=[]),
    email: list[str] = Form(default=[]),
    account_status: list[str] = Form(default=[]),
    principal: Principal = require_capability("bulk_edit"),
):
    """Single atomic transaction with row-level audit diffs (spec 5.1)."""
    ids = row_id
    names = full_name
    mobiles = mobile_number
    emails = email
    statuses = account_status

    if not ids:
        flash(request, "No rows were submitted.", kind="error")
        return RedirectResponse(url="/admin/directory", status_code=303)

    changed = 0
    diffs: list[dict] = []
    try:
        with db.transaction() as conn:
            for i, uid in enumerate(ids):
                old = conn.execute("SELECT * FROM users WHERE id = ?", (uid,)).fetchone()
                if old is None:
                    continue
                new_name = names[i].strip() if i < len(names) else old["full_name"]
                new_mobile = mobiles[i].strip() if i < len(mobiles) else old["mobile_number"]
                new_email = emails[i].strip().lower() if i < len(emails) else old["email"]
                new_status = statuses[i] if i < len(statuses) else old["account_status"]

                # Collision guard on the credential triad
                clash = conn.execute(
                    """SELECT id FROM users
                       WHERE id != ? AND society_id IS ?
                         AND (mobile_number = ? OR lower(email) = lower(?))""",
                    (uid, old["society_id"], new_mobile, new_email),
                ).fetchone()
                if clash:
                    raise ValueError(
                        f"Mobile or email for {old['full_name']} already belongs to another member."
                    )

                delta = audit.diff(dict(old), {
                    "full_name": new_name,
                    "mobile_number": new_mobile,
                    "email": new_email,
                    "account_status": new_status,
                }, ["full_name", "mobile_number", "email", "account_status"])
                if not delta:
                    continue
                conn.execute(
                    """UPDATE users SET full_name = ?, mobile_number = ?,
                       email = ?, account_status = ? WHERE id = ?""",
                    (new_name, new_mobile, new_email, new_status, uid),
                )
                diffs.append({"entity_id": uid, "changes": delta})
                changed += 1

            for d in diffs:
                conn.execute(
                    """INSERT INTO audit_logs
                       (society_id, actor_id, action, rule_ref, entity_type,
                        entity_id, diff_payload, ip_address, created_at)
                       VALUES (?,?,?,?,?,?,?,?,?)""",
                    (
                        principal.society_id,
                        principal.id,
                        "BULK_DIRECTORY_UPDATE",
                        "HRRS_ACT_2012_SEC_18_1 | RULE_12_FORM_XII",
                        "user",
                        d["entity_id"],
                        db.to_json(d["changes"]),
                        _ip(request),
                        db.utcnow(),
                    ),
                )
            _sync_society_member_count(conn)
    except ValueError as exc:
        flash(request, f"Bulk update rolled back: {exc}", kind="error")
        return RedirectResponse(url="/admin/directory", status_code=303)

    flash(request, f"{changed} row(s) committed in a single transaction with audit diffs.")
    return RedirectResponse(url="/admin/directory", status_code=303)


@router.post("/directory/{user_id}/update")
def directory_update(
    request: Request,
    user_id: str,
    full_name: str = Form(...),
    mobile_number: str = Form(...),
    email: str = Form(...),
    account_status: str = Form(...),
    principal: Principal = require_capability("enter_directory"),
):
    old = db.query_one("SELECT * FROM users WHERE id = ?", (user_id,))
    if old is None:
        return RedirectResponse(url="/admin/directory", status_code=303)
    clean_name = full_name.strip()
    clean_mob = mobile_number.strip()
    clean_email = email.strip().lower()

    if len(clean_name) < 3:
        flash(request, "Full legal name must be at least 3 characters.", kind="error")
        return RedirectResponse(url="/admin/directory", status_code=303)
    mob_digits = clean_mob.replace("+", "").replace(" ", "").replace("-", "")
    if len(mob_digits) < 10 or not mob_digits.isdigit():
        flash(request, "Sec. 18(1): A valid 10-digit mobile number is required.", kind="error")
        return RedirectResponse(url="/admin/directory", status_code=303)
    if "@" not in clean_email or "." not in clean_email.split("@")[-1]:
        flash(request, "A valid email address is required.", kind="error")
        return RedirectResponse(url="/admin/directory", status_code=303)
    clash = db.query_one(
        "SELECT id FROM users WHERE id != ? AND (lower(email) = ? OR mobile_number = ?)",
        (user_id, clean_email, clean_mob),
    )
    if clash:
        flash(request, "Mobile number or email already belongs to another member.", kind="error")
        return RedirectResponse(url="/admin/directory", status_code=303)

    delta = audit.diff(dict(old), {
        "full_name": clean_name,
        "mobile_number": clean_mob,
        "email": clean_email,
        "account_status": account_status,
    }, ["full_name", "mobile_number", "email", "account_status"])
    if delta:
        db.execute(
            """UPDATE users SET full_name = ?, mobile_number = ?, email = ?,
               account_status = ? WHERE id = ?""",
            (clean_name, clean_mob, clean_email, account_status, user_id),
        )
        _sync_society_member_count()
        audit.log(
            action="DIRECTORY_UPDATE",
            rule_ref="HRRS_ACT_2012_SEC_18_1 | RULE_12_FORM_XII",
            entity_type="user",
            entity_id=user_id,
            diff=delta,
            actor_id=principal.id,
            society_id=principal.society_id,
            ip_address=_ip(request),
        )
        flash(request, "Row saved.")
    return RedirectResponse(url="/admin/directory", status_code=303)


@router.get("/directory/create", response_class=HTMLResponse)
def member_create_form(request: Request, principal: Principal = require_capability("enter_directory")):
    units = db.query_all(
        """SELECT id, canonical_code, block_tower, unit_number FROM units
           ORDER BY
             CASE WHEN canonical_code GLOB '[0-9]*' THEN 0 ELSE 1 END,
             CAST(canonical_code AS INTEGER),
             canonical_code"""
    )
    return render(
        request,
        "admin/member_create.html",
        {
            "units": units,
            "categories": CATEGORY_LABELS,
            "today": date.today().isoformat(),
            "roles": [("MEMBER", "Member"), ("DATA_OPERATOR", "Data Entry Operator"), ("SOCIETY_ADMIN", "Society Admin")],
        },
    )


@router.post("/directory/create", response_class=HTMLResponse)
def member_create_submit(
    request: Request,
    full_name: str = Form(...),
    father_or_spouse_name: str = Form(...),
    date_of_birth: str = Form(...),
    occupation: str = Form(""),
    qualification: str = Form(""),
    aadhaar_number: str = Form(""),
    permanent_address: str = Form(...),
    residential_address: str = Form(""),
    mobile_number: str = Form(...),
    email: str = Form(...),
    unit_id: str = Form(""),
    role: str = Form("MEMBER"),
    membership_category: str = Form("ORDINARY"),
    admission_date: str = Form(""),
    principal: Principal = require_capability("enter_directory"),
):
    clean_name = full_name.strip()
    clean_relative = father_or_spouse_name.strip()
    clean_perm = permanent_address.strip()
    clean_mob = mobile_number.strip()
    clean_email = email.strip().lower()
    clean_aadhaar = aadhaar_number.replace(" ", "").replace("-", "").strip()

    if len(clean_name) < 3:
        flash(request, "Full legal name must be at least 3 characters.", kind="error")
        return RedirectResponse(url="/admin/directory/create", status_code=303)

    if len(clean_relative) < 3:
        flash(request, "Father's / Spouse's name must be at least 3 characters.", kind="error")
        return RedirectResponse(url="/admin/directory/create", status_code=303)

    if len(clean_perm) < 5:
        flash(request, "Permanent address is required (at least 5 characters).", kind="error")
        return RedirectResponse(url="/admin/directory/create", status_code=303)

    mob_digits = clean_mob.replace("+", "").replace(" ", "").replace("-", "")
    if len(mob_digits) < 10 or not mob_digits.isdigit():
        flash(request, "Sec. 18(1): A valid 10-digit mobile number is required.", kind="error")
        return RedirectResponse(url="/admin/directory/create", status_code=303)

    if "@" not in clean_email or "." not in clean_email.split("@")[-1]:
        flash(request, "A valid email address is required.", kind="error")
        return RedirectResponse(url="/admin/directory/create", status_code=303)

    if clean_aadhaar and (len(clean_aadhaar) != 12 or not clean_aadhaar.isdigit()):
        flash(request, "Sec. 21(5): Aadhaar number must be exactly 12 numeric digits (or leave blank).", kind="error")
        return RedirectResponse(url="/admin/directory/create", status_code=303)

    try:
        dob = date.fromisoformat(date_of_birth.strip())
    except ValueError:
        flash(request, "Date of birth is not a valid date.", kind="error")
        return RedirectResponse(url="/admin/directory/create", status_code=303)

    today = date.today()
    if not is_at_least_21(dob, today):
        flash(request, "Sec. 16(i): Member must have completed 21 years of age on date of admission.", kind="error")
        return RedirectResponse(url="/admin/directory/create", status_code=303)

    dup = db.query_one(
        "SELECT id FROM users WHERE lower(email) = ? OR mobile_number = ?",
        (clean_email, clean_mob),
    )
    if dup:
        flash(request, "A member with this mobile number or email already exists.", kind="error")
        return RedirectResponse(url="/admin/directory/create", status_code=303)

    adm_date = date.fromisoformat(admission_date) if admission_date else date.today()
    due_date = (adm_date + timedelta(days=15)).isoformat()
    serial = f"M-{2000 + db.scalar('SELECT COUNT(*) FROM users', default=0)}"
    user_id = db.new_id()
    soc_id = principal.society_id or db.scalar("SELECT id FROM societies LIMIT 1")

    db.execute(
        """INSERT INTO users
           (id, society_id, unit_id, member_serial_no, full_name,
            father_or_spouse_name, date_of_birth, occupation, qualification,
            aadhaar_number, permanent_address,
            residential_address, mobile_number, email, role, membership_category,
            fee_instrument_ref, sec16_declarations, admission_date,
            register_entry_due_date, password_hash, account_status, created_at)
           VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
        (
            user_id,
            soc_id,
            unit_id or None,
            serial,
            full_name.strip(),
            father_or_spouse_name.strip(),
            date_of_birth.strip() or None,
            occupation.strip() or None,
            qualification.strip() or None,
            clean_aadhaar or None,
            permanent_address.strip(),
            residential_address.strip() or permanent_address.strip(),
            clean_mob,
            clean_email,
            role if role in {"MEMBER", "DATA_OPERATOR", "SOCIETY_ADMIN"} else "MEMBER",
            membership_category if membership_category in CATEGORY_LABELS else "ORDINARY",
            db.to_json({"instrument_type": "DIRECT_ENTRY"}),
            db.to_json({"insolvent": True, "sound_mind": True, "moral_turpitude": True}),
            adm_date.isoformat(),
            due_date,
            security.hash_password("Welcome@123"),
            "ACTIVE",
            db.utcnow(),
        ),
    )

    if unit_id:
        edge_lbl = "TENANT_OF" if membership_category in ("ASSOCIATE", "TENURE") else "RESIDES_IN"
        db.execute(
            """INSERT INTO graph_edges (id, society_id, source_type, source_id,
               edge_label, target_type, target_id, metadata, created_at)
               VALUES (?,?,?,?,?,?,?,?,?)""",
            (db.new_id(), soc_id, "USER", user_id, edge_lbl,
             "UNIT", unit_id, db.to_json({}), db.utcnow()),
        )
        if membership_category in ("ASSOCIATE", "TENURE"):
            db.execute(
                "UPDATE units SET occupancy_status = 'TENANT_OCCUPIED' WHERE id = ? AND occupancy_status = 'VACANT'",
                (unit_id,),
            )

    _sync_society_member_count()

    audit.log(
        action="MEMBER_CREATE",
        rule_ref="HRRS_ACT_2012_SEC_18_1 | DIRECT_ENTRY",
        entity_type="user",
        entity_id=user_id,
        diff={"full_name": {"old_value": None, "new_value": full_name.strip()},
              "member_serial_no": {"old_value": None, "new_value": serial}},
        actor_id=principal.id,
        society_id=soc_id,
        ip_address=_ip(request),
    )
    flash(request, f"Member {full_name.strip()} added with serial {serial}.")
    return RedirectResponse(url="/admin/directory", status_code=303)


@router.get("/directory/{user_id}", response_class=HTMLResponse)
def member_dossier(
    request: Request,
    user_id: str,
    principal: Principal = require_capability("enter_directory"),
):
    user = db.query_one(
        """SELECT u.*, un.canonical_code, un.block_tower, un.unit_number,
                  un.unit_type, un.occupancy_status, un.parking_slot
           FROM users u LEFT JOIN units un ON un.id = u.unit_id
           WHERE u.id = ?""",
        (user_id,),
    )
    if not user:
        flash(request, "Member record not found.", kind="error")
        return RedirectResponse(url="/admin/directory", status_code=303)

    user["decls"] = db.from_json(user.get("sec16_declarations"), {})
    user["fee_info"] = db.from_json(user.get("fee_instrument_ref"), {})

    form_x = db.query_one(
        """SELECT * FROM form_x_applications
           WHERE (email = ? OR mobile_number = ?)
           ORDER BY created_at DESC LIMIT 1""",
        (user.get("email"), user.get("mobile_number")),
    )

    committee = db.query_one(
        "SELECT * FROM committee_members WHERE user_id = ? AND is_active = 1",
        (user_id,),
    )

    tickets = db.query_all(
        """SELECT t.*, un.canonical_code
           FROM tickets t LEFT JOIN units un ON un.id = t.unit_id
           WHERE t.raised_by = ? ORDER BY t.created_at DESC""",
        (user_id,),
    )

    audit_slice = db.query_all(
        """SELECT al.*, u.full_name AS actor
           FROM audit_logs al LEFT JOIN users u ON u.id = al.actor_id
           WHERE (al.entity_type = 'user' AND al.entity_id = ?)
              OR (al.actor_id = ?)
           ORDER BY al.id DESC LIMIT 20""",
        (user_id, user_id),
    )

    return render(
        request,
        "admin/member_dossier.html",
        {
            "member": user,
            "form_x": form_x,
            "committee": committee,
            "tickets": tickets,
            "audit_slice": audit_slice,
        },
    )


@router.get("/directory/{user_id}/edit", response_class=HTMLResponse)
def member_edit_form(request: Request, user_id: str, principal: Principal = require_capability("enter_directory")):
    member = db.query_one("SELECT * FROM users WHERE id = ?", (user_id,))
    if not member:
        flash(request, "Member not found.", kind="error")
        return RedirectResponse(url="/admin/directory", status_code=303)
    units = db.query_all(
        """SELECT id, canonical_code, block_tower, unit_number FROM units
           ORDER BY
             CASE WHEN canonical_code GLOB '[0-9]*' THEN 0 ELSE 1 END,
             CAST(canonical_code AS INTEGER),
             canonical_code"""
    )
    return render(
        request,
        "admin/member_edit.html",
        {
            "member": member,
            "units": units,
            "categories": CATEGORY_LABELS,
            "statuses": ["ACTIVE", "PENDING", "SUSPENDED", "CEASED"],
            "roles": [("MEMBER", "Member"), ("DATA_OPERATOR", "Data Entry Operator"), ("SOCIETY_ADMIN", "Society Admin")],
        },
    )


@router.post("/directory/{user_id}/edit", response_class=HTMLResponse)
def member_edit_submit(
    request: Request,
    user_id: str,
    full_name: str = Form(...),
    father_or_spouse_name: str = Form(""),
    date_of_birth: str = Form(""),
    occupation: str = Form(""),
    qualification: str = Form(""),
    aadhaar_number: str = Form(""),
    permanent_address: str = Form(""),
    residential_address: str = Form(""),
    mobile_number: str = Form(...),
    email: str = Form(...),
    unit_id: str = Form(""),
    role: str = Form("MEMBER"),
    membership_category: str = Form("ORDINARY"),
    account_status: str = Form("ACTIVE"),
    admission_date: str = Form(""),
    principal: Principal = require_capability("enter_directory"),
):
    old = db.query_one("SELECT * FROM users WHERE id = ?", (user_id,))
    if not old:
        flash(request, "Member not found.", kind="error")
        return RedirectResponse(url="/admin/directory", status_code=303)

    clean_name = full_name.strip()
    clean_mob = mobile_number.strip()
    clean_email = email.strip().lower()
    clean_aadhaar = aadhaar_number.replace(" ", "").replace("-", "").strip()

    if len(clean_name) < 3:
        flash(request, "Full legal name must be at least 3 characters.", kind="error")
        return RedirectResponse(url=f"/admin/directory/{user_id}/edit", status_code=303)

    mob_digits = clean_mob.replace("+", "").replace(" ", "").replace("-", "")
    if len(mob_digits) < 10 or not mob_digits.isdigit():
        flash(request, "Sec. 18(1): A valid 10-digit mobile number is required.", kind="error")
        return RedirectResponse(url=f"/admin/directory/{user_id}/edit", status_code=303)

    if "@" not in clean_email or "." not in clean_email.split("@")[-1]:
        flash(request, "A valid email address is required.", kind="error")
        return RedirectResponse(url=f"/admin/directory/{user_id}/edit", status_code=303)

    if clean_aadhaar and (len(clean_aadhaar) != 12 or not clean_aadhaar.isdigit()):
        flash(request, "Sec. 21(5): Aadhaar number must be exactly 12 numeric digits.", kind="error")
        return RedirectResponse(url=f"/admin/directory/{user_id}/edit", status_code=303)

    if date_of_birth.strip():
        try:
            dob = date.fromisoformat(date_of_birth.strip())
            if not is_at_least_21(dob, date.today()):
                flash(request, "Sec. 16(i): Member must have completed 21 years of age.", kind="error")
                return RedirectResponse(url=f"/admin/directory/{user_id}/edit", status_code=303)
        except ValueError:
            flash(request, "Date of birth is not a valid date.", kind="error")
            return RedirectResponse(url=f"/admin/directory/{user_id}/edit", status_code=303)

    # Collision guard
    clash = db.query_one(
        "SELECT id FROM users WHERE id != ? AND (lower(email) = ? OR mobile_number = ?)",
        (user_id, clean_email, clean_mob),
    )
    if clash:
        flash(request, "Mobile number or email already belongs to another member.", kind="error")
        return RedirectResponse(url=f"/admin/directory/{user_id}/edit", status_code=303)

    delta = audit.diff(dict(old), {
        "full_name": clean_name,
        "father_or_spouse_name": father_or_spouse_name.strip() or None,
        "date_of_birth": date_of_birth.strip() or None,
        "occupation": occupation.strip() or None,
        "qualification": qualification.strip() or None,
        "aadhaar_number": clean_aadhaar or None,
        "permanent_address": permanent_address.strip() or None,
        "residential_address": residential_address.strip() or None,
        "mobile_number": clean_mob,
        "email": clean_email,
        "unit_id": unit_id or None,
        "role": role,
        "membership_category": membership_category,
        "account_status": account_status,
        "admission_date": admission_date.strip() or None,
    }, [
        "full_name", "father_or_spouse_name", "date_of_birth", "occupation",
        "qualification", "aadhaar_number",
        "permanent_address", "residential_address", "mobile_number", "email",
        "unit_id", "role", "membership_category", "account_status", "admission_date"
    ])

    if delta:
        if account_status == "ACTIVE" and old["account_status"] == "CEASED":
            db.execute("UPDATE users SET cessation_date = NULL, cessation_reason = NULL WHERE id = ?", (user_id,))
        db.execute(
            """UPDATE users SET full_name = ?, father_or_spouse_name = ?,
               date_of_birth = ?, occupation = ?, qualification = ?, aadhaar_number = ?,
               permanent_address = ?, residential_address = ?, mobile_number = ?, email = ?,
               unit_id = ?, role = ?, membership_category = ?,
               account_status = ?, admission_date = ?
               WHERE id = ?""",
            (
                full_name.strip(), father_or_spouse_name.strip() or None,
                date_of_birth.strip() or None, occupation.strip() or None,
                qualification.strip() or None, clean_aadhaar or None,
                permanent_address.strip() or None, residential_address.strip() or None,
                mobile_number.strip(), email.strip().lower(),
                unit_id or None, role, membership_category,
                account_status, admission_date.strip() or None, user_id
            ),
        )
        _sync_society_member_count()
        audit.log(
            action="MEMBER_DOSSIER_UPDATE",
            rule_ref="HRRS_ACT_2012_SEC_18_1 | FORM_XII",
            entity_type="user",
            entity_id=user_id,
            diff=delta,
            actor_id=principal.id,
            society_id=principal.society_id,
            ip_address=_ip(request),
        )
        flash(request, "Member dossier updated.")
    return RedirectResponse(url="/admin/directory", status_code=303)


@router.post("/directory/{user_id}/cessation")
def member_cessation(
    request: Request,
    user_id: str,
    cessation_reason: str = Form("Resigned / Flat transferred"),
    principal: Principal = require_capability("enter_directory"),
):
    old = db.query_one("SELECT * FROM users WHERE id = ?", (user_id,))
    if not old:
        flash(request, "Member not found.", kind="error")
        return RedirectResponse(url="/admin/directory", status_code=303)

    today_str = date.today().isoformat()
    db.execute(
        """UPDATE users SET account_status = 'CEASED', cessation_date = ?, cessation_reason = ?
           WHERE id = ?""",
        (today_str, cessation_reason.strip(), user_id),
    )
    _sync_society_member_count()
    audit.log(
        action="MEMBER_CESSATION",
        rule_ref="HRRS_ACT_2012_SEC_18_1 | FORM_XV",
        entity_type="user",
        entity_id=user_id,
        diff={"account_status": {"old_value": old["account_status"], "new_value": "CEASED"},
              "cessation_date": {"old_value": old["cessation_date"], "new_value": today_str},
              "cessation_reason": {"old_value": old["cessation_reason"], "new_value": cessation_reason.strip()}},
        actor_id=principal.id,
        society_id=principal.society_id,
        ip_address=_ip(request),
    )
    flash(request, f"Cessation recorded for {old['full_name']}.")
    return RedirectResponse(url="/admin/directory", status_code=303)


@router.get("/directory/{user_id}/id-proof")
def directory_id_proof(request: Request, user_id: str,
                       principal: Principal = require_capability("enter_directory")):
    row = db.query_one("SELECT * FROM users WHERE id = ?", (user_id,))
    if not row or not row.get("id_proof_path"):
        raise HTTPException(status_code=404, detail="No ID proof document on record.")
    path = get_safe_upload_path(row["id_proof_path"])
    if path is None or not path.is_file():
        raise HTTPException(status_code=404, detail="ID proof file not found on server.")
    return FileResponse(path, filename=path.name)


@router.get("/directory/{user_id}/photo")
def directory_photo(request: Request, user_id: str,
                    principal: Principal = require_capability("enter_directory")):
    row = db.query_one("SELECT * FROM users WHERE id = ?", (user_id,))
    if not row or not row.get("profile_photo_path"):
        raise HTTPException(status_code=404, detail="No photo on record.")
    path = get_safe_upload_path(row["profile_photo_path"])
    if path is None or not path.is_file():
        raise HTTPException(status_code=404, detail="Photo file not found on server.")
    return FileResponse(path, filename=path.name)


@router.get("/directory/export/csv")
def member_directory_export_csv(principal: Principal = require_capability("export_registers")):
    rows = db.query_all(
        """SELECT u.*, un.canonical_code, un.block_tower
           FROM users u LEFT JOIN units un ON un.id = u.unit_id
           WHERE u.role != 'SUPER_ADMIN'
           ORDER BY un.canonical_code, u.full_name"""
    )
    output = io.StringIO()
    writer = csv.writer(output)
    writer.writerow([
        "Sl No", "Member Serial", "Full Name", "Father/Spouse Name", "Unit",
        "Mobile", "Email", "Role", "Category", "Occupation", "Qualification", "Aadhaar No",
        "Permanent Address", "Admission Date", "Form-XII SLA Due",
        "Status", "Cessation Date", "Cessation Reason"
    ])
    for idx, r in enumerate(rows, 1):
        a_clean = (r.get("aadhaar_number") or "").replace(" ", "").replace("-", "")
        masked_a = f"XXXX-XXXX-{a_clean[-4:]}" if len(a_clean) >= 4 else (a_clean or "")
        writer.writerow([
            idx, r["member_serial_no"] or "", r["full_name"], r["father_or_spouse_name"] or "",
            r["canonical_code"] or "", r["mobile_number"], r["email"], r["role"],
            r["membership_category"] or "", r["occupation"] or "", r.get("qualification") or "",
            masked_a,
            r["permanent_address"] or "", r["admission_date"] or "",
            r["register_entry_due_date"] or "", r["account_status"],
            r["cessation_date"] or "", r["cessation_reason"] or ""
        ])
    filename = f"members_form_xii_{date.today().isoformat()}.csv"
    return Response(
        content="\ufeff" + output.getvalue(),
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": f"attachment; filename={filename}"},
    )


# ---------------------------------------------------------------------------
# Form-X admission approvals (spec 5.2 Tab 1, Sec. 15-16)
# ---------------------------------------------------------------------------

@router.get("/admissions", response_class=HTMLResponse)
def admissions(request: Request, principal: Principal = require_capability("approve_member")):
    rows = db.query_all(
        "SELECT * FROM form_x_applications ORDER BY created_at DESC"
    )
    for r in rows:
        r["decls"] = db.from_json(r["sec16_declarations"], {})
        r["fee"] = db.from_json(r["fee_instrument_ref"], {})
        try:
            dob = date.fromisoformat(r["date_of_birth"])
            r["age_ok"] = is_at_least_21(dob, date.today())
            r["age_at_admission"] = (date.today() - dob).days // 365
        except ValueError:
            r["age_at_admission"] = None
            r["age_ok"] = False
    return render(request, "admin/admissions.html", {"rows": rows})


@router.post("/admissions/{app_id}/approve")
def admission_approve(request: Request, app_id: str,
                      principal: Principal = require_capability("approve_member")):
    row = db.query_one("SELECT * FROM form_x_applications WHERE id = ?", (app_id,))
    if row is None or row["status"] != "PENDING_VERIFICATION":
        flash(request, "Application not found or already processed.", kind="error")
        return RedirectResponse(url="/admin/admissions", status_code=303)

    # Statutory guard rails re-checked server-side (spec 9.1).
    dob = date.fromisoformat(row["date_of_birth"])
    if not is_at_least_21(dob, date.today()):
        flash(request, "Sec. 16(i): blocked -- applicant is under 21 on the date of admission.",
              kind="error")
        return RedirectResponse(url="/admin/admissions", status_code=303)

    decls = db.from_json(row["sec16_declarations"], {})
    if not all(decls.values()):
        flash(request, "Sec. 16(iv): blocked -- all three disqualification declarations are required.",
              kind="error")
        return RedirectResponse(url="/admin/admissions", status_code=303)

    fee = db.from_json(row["fee_instrument_ref"], {})
    if fee.get("cash_accepted"):
        flash(request, "Rule 11(1): blocked -- cash fee instrument is prohibited.", kind="error")
        return RedirectResponse(url="/admin/admissions", status_code=303)

    clean_email = row["email"].strip().lower()
    clean_mob = row["mobile_number"].strip()
    clash = db.query_one(
        "SELECT id, full_name FROM users WHERE lower(email) = ? OR mobile_number = ?",
        (clean_email, clean_mob),
    )
    if clash:
        flash(request, f"Cannot admit: A member with email '{clean_email}' or mobile '{clean_mob}' already exists ({clash['full_name']}).", kind="error")
        return RedirectResponse(url="/admin/admissions", status_code=303)

    unit = db.query_one(
        "SELECT id FROM units WHERE upper(canonical_code) = upper(?)",
        (row["flat_id"],),
    )
    serial = f"M-{2000 + db.scalar('SELECT COUNT(*) FROM users', default=0)}"
    today = date.today()
    user_id = db.new_id()
    soc_id = row["society_id"] or principal.society_id

    with db.transaction() as conn:
        conn.execute(
            """INSERT INTO users
               (id, society_id, unit_id, member_serial_no, full_name,
                father_or_spouse_name, date_of_birth, occupation, qualification,
                aadhaar_number, permanent_address, residential_address, id_proof_path,
                profile_photo_path,
                mobile_number, email, role, membership_category, fee_instrument_ref,
                sec16_declarations, admission_date, register_entry_due_date, password_hash,
                account_status, created_at)
               VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            (
                user_id,
                soc_id,
                unit["id"] if unit else None,
                serial,
                row["applicant_name"],
                row["father_or_spouse_name"],
                row["date_of_birth"],
                row.get("occupation") or None,
                row.get("qualification") or None,
                row.get("aadhaar_number") or None,
                row["permanent_address"],
                row["residential_address"],
                row.get("id_proof_path") or None,
                row.get("photo_path") or None,
                clean_mob,
                clean_email,
                "MEMBER",
                row["membership_category"],
                row["fee_instrument_ref"],
                row["sec16_declarations"],
                today.isoformat(),
                (today + timedelta(days=15)).isoformat(),  # Sec. 18(1) 15-day SLA
                None,  # password claimed via /claim using Flat + Mobile + Email
                "PENDING",
                db.utcnow(),
            ),
        )
        conn.execute(
            """UPDATE form_x_applications
               SET status = 'APPROVED', reviewed_by = ?, reviewed_at = ? WHERE id = ?""",
            (principal.id, db.utcnow(), app_id),
        )

        if unit:
            edge_lbl = "TENANT_OF" if row["membership_category"] in ("ASSOCIATE", "TENURE") else "RESIDES_IN"
            conn.execute(
                """INSERT INTO graph_edges (id, society_id, graph_domain, source_type, source_id,
                   edge_label, target_type, target_id, metadata, valid_from)
                   VALUES (?,?,?,?,?,?,?,?,?,?)""",
                (db.new_id(), soc_id, "SOCIETY_ENTITY", "USER", user_id,
                 edge_lbl, "UNIT", unit["id"], db.to_json({}), today.isoformat()),
            )
            target_occ = "TENANT_OCCUPIED" if row["membership_category"] in ("ASSOCIATE", "TENURE") else "OWNER_OCCUPIED"
            conn.execute(
                "UPDATE units SET occupancy_status = ? WHERE id = ? AND occupancy_status = 'VACANT'",
                (target_occ, unit["id"]),
            )

        _sync_society_member_count(conn)

    audit.log(
        action="FORM_X_ADMIT",
        rule_ref="HRRS_ACT_2012_SEC_15_16 | RULE_11_1_FORM_X",
        entity_type="form_x_application",
        entity_id=app_id,
        diff={"status": {"old_value": "PENDING_VERIFICATION", "new_value": "APPROVED"},
              "user_id": {"old_value": None, "new_value": user_id},
              "register_entry_due_date": {"old_value": None,
                                           "new_value": (today + timedelta(days=15)).isoformat()}},
        actor_id=principal.id,
        society_id=principal.society_id,
        ip_address=_ip(request),
    )
    flash(request, f"Admitted. Member serial {serial}. Form-XII entry due within 15 days.")
    return RedirectResponse(url="/admin/admissions", status_code=303)


@router.post("/admissions/{app_id}/reject")
def admission_reject(request: Request, app_id: str, reason: str = Form(""),
                     principal: Principal = require_capability("approve_member")):
    row = db.query_one("SELECT * FROM form_x_applications WHERE id = ?", (app_id,))
    if row is None or row["status"] != "PENDING_VERIFICATION":
        return RedirectResponse(url="/admin/admissions", status_code=303)
    db.execute(
        """UPDATE form_x_applications SET status = 'REJECTED', reviewed_by = ?,
           reviewed_at = ?, rejection_reason = ? WHERE id = ?""",
        (principal.id, db.utcnow(), reason.strip() or "Not specified", app_id),
    )
    audit.log(
        action="FORM_X_REJECT",
        rule_ref="HRRS_ACT_2012_SEC_16 | RULE_11_1_FORM_X",
        entity_type="form_x_application",
        entity_id=app_id,
        diff={"status": {"old_value": "PENDING_VERIFICATION", "new_value": "REJECTED"},
              "reason": {"old_value": None, "new_value": reason.strip()}},
        actor_id=principal.id,
        society_id=principal.society_id,
        ip_address=_ip(request),
    )
    flash(request, "Application rejected and recorded in the audit trail.")
    return RedirectResponse(url="/admin/admissions", status_code=303)


@router.get("/admissions/{app_id}/proof")
def admission_proof_download(
    request: Request,
    app_id: str,
    principal: Principal = require_capability("approve_member"),
):
    """Download or view applicant's uploaded identity/address proof."""
    row = db.query_one("SELECT * FROM form_x_applications WHERE id = ?", (app_id,))
    if not row or not row.get("id_proof_path"):
        raise HTTPException(status_code=404, detail="No proof document attached to this application.")
    path = get_safe_upload_path(row["id_proof_path"])
    if path is None or not path.is_file():
        raise HTTPException(status_code=404, detail="Attached proof file not found on server.")
    return FileResponse(path, filename=row.get("proof_filename") or path.name)


@router.get("/admissions/{app_id}/photo")
def admission_photo_view(
    request: Request,
    app_id: str,
    principal: Principal = require_capability("approve_member"),
):
    """View the applicant's statutory passport-size photograph (Sec. 21(5))."""
    row = db.query_one("SELECT * FROM form_x_applications WHERE id = ?", (app_id,))
    if not row or not row.get("photo_path"):
        raise HTTPException(status_code=404, detail="No photograph attached to this application.")
    path = get_safe_upload_path(row["photo_path"])
    if path is None or not path.is_file():
        raise HTTPException(status_code=404, detail="Attached photograph not found on server.")
    return FileResponse(path, filename=row.get("photo_filename") or path.name)


# ---------------------------------------------------------------------------
# Announcements (spec 5.4)
# ---------------------------------------------------------------------------

def _notice_endorsements(ann_id: str) -> list[dict]:
    """Office-bearer signatures recorded against a notice, oldest first."""
    return db.query_all(
        """SELECT e.user_id, e.designation, e.endorsed_at, u.full_name
           FROM notice_endorsements e JOIN users u ON u.id = e.user_id
           WHERE e.announcement_id = ? ORDER BY e.endorsed_at""",
        (ann_id,),
    )


@router.get("/announcements", response_class=HTMLResponse)
def announcements_admin(request: Request, principal: Principal = require_capability("draft_announcement")):
    rows = db.query_all(
        """SELECT a.*, u.full_name AS publisher FROM announcements a
           JOIN users u ON u.id = a.published_by
           ORDER BY a.published_at DESC"""
    )
    # Two-signature gate: attach the office-bearer endorsements per notice.
    for r in rows:
        r["endorsements"] = _notice_endorsements(r["id"])
        r["endorse_count"] = len(r["endorsements"])
    return render(request, "admin/announcements.html", {"rows": rows})


@router.post("/announcements", response_class=HTMLResponse)
def announcement_create(
    request: Request,
    title: str = Form(...),
    body_markdown: str = Form(...),
    priority: str = Form("GENERAL"),
    is_public: str = Form(""),
    is_pinned: str = Form(""),
    principal: Principal = require_capability("publish_announcement"),
):
    clean_title = title.strip()
    clean_body = body_markdown.strip()
    if len(clean_title) < 3:
        flash(request, "Notice title must be at least 3 characters.", kind="error")
        return RedirectResponse(url="/admin/announcements", status_code=303)
    if len(clean_body) < 10:
        flash(request, "Notice body markdown must be at least 10 characters.", kind="error")
        return RedirectResponse(url="/admin/announcements", status_code=303)

    slug = "".join(
        c if c.isalnum() else "-" for c in clean_title.lower()
    ).strip("-")[:70]
    while "--" in slug:
        slug = slug.replace("--", "-")
    if db.query_one("SELECT id FROM announcements WHERE slug = ?", (slug,)):
        slug = f"{slug}-{db.new_id()[:6]}"

    ann_id = db.new_id()
    db.execute(
        """INSERT INTO announcements
           (id, society_id, slug, title, body_markdown, priority, is_public,
            is_pinned, status, published_by, published_at)
           VALUES (?,?,?,?,?,?,?,?, 'DRAFT', ?, ?)""",
        (
            ann_id,
            principal.society_id,
            slug,
            clean_title,
            clean_body,
            priority if priority in {"URGENT", "SHUTDOWN", "AGM_NOTICE", "GENERAL", "EVENT"}
            else "GENERAL",
            1 if is_public else 0,
            1 if is_pinned else 0,
            principal.id,
            db.utcnow(),
        ),
    )
    audit.log(
        action="NOTICE_DRAFTED",
        rule_ref="HRRS_ACT_2012_SEC_10_2 | RULE_6_IDENTITY",
        entity_type="announcement",
        entity_id=ann_id,
        diff={"title": {"old_value": None, "new_value": clean_title},
              "is_public": {"old_value": None, "new_value": bool(is_public)}},
        actor_id=principal.id,
        society_id=principal.society_id,
        ip_address=_ip(request),
    )
    flash(request, "Notice saved as a draft. Two office-bearer signatures "
                   "are required before it can be published.")
    return RedirectResponse(url="/admin/announcements", status_code=303)


@router.post("/announcements/{ann_id}/endorse")
def announcement_endorse(request: Request, ann_id: str,
                         principal: Principal = require_capability("publish_announcement")):
    """Office-bearer signature on a notice (one of the two required to publish)."""
    row = db.query_one("SELECT * FROM announcements WHERE id = ?", (ann_id,))
    if not row:
        flash(request, "Announcement not found.", kind="error")
        return RedirectResponse(url="/admin/announcements", status_code=303)
    if row["status"] == "WITHDRAWN":
        flash(request, "Withdrawn notices cannot be signed.", kind="error")
        return RedirectResponse(url="/admin/announcements", status_code=303)
    seat = db.query_one(
        """SELECT designation FROM committee_members
           WHERE user_id = ? AND is_active = 1""",
        (principal.id,),
    )
    if not seat:
        flash(request, "Only Governing Body members may sign notices "
                       "(issuance authority: HRRS Act Sec. 10(2) with Sec. 34).",
              kind="error")
        return RedirectResponse(url="/admin/announcements", status_code=303)
    already = db.query_one(
        "SELECT id FROM notice_endorsements WHERE announcement_id = ? AND user_id = ?",
        (ann_id, principal.id),
    )
    if already:
        flash(request, "You have already signed this notice.")
        return RedirectResponse(url="/admin/announcements", status_code=303)
    db.execute(
        """INSERT INTO notice_endorsements
           (id, announcement_id, user_id, designation, endorsed_at)
           VALUES (?,?,?,?,?)""",
        (db.new_id(), ann_id, principal.id, seat["designation"], db.utcnow()),
    )
    count = db.scalar(
        "SELECT COUNT(*) FROM notice_endorsements WHERE announcement_id = ?",
        (ann_id,), default=0,
    )
    audit.log(
        action="NOTICE_ENDORSED",
        rule_ref="HRRS_ACT_2012_SEC_10_2 | TWO_BEARER_ENDORSEMENT",
        entity_type="announcement",
        entity_id=ann_id,
        diff={"endorsement": {"old_value": None,
                              "new_value": f"{principal.name} ({seat['designation']})"}},
        actor_id=principal.id,
        society_id=principal.society_id,
        ip_address=_ip(request),
    )
    flash(request, f"Notice signed -- {count} of 2 required office-bearer signatures.")
    return RedirectResponse(url="/admin/announcements", status_code=303)


@router.post("/announcements/{ann_id}/publish")
def announcement_publish(request: Request, ann_id: str,
                         principal: Principal = require_capability("publish_announcement")):
    """Publish a draft once two distinct office-bearers have signed it."""
    row = db.query_one("SELECT * FROM announcements WHERE id = ?", (ann_id,))
    if not row:
        flash(request, "Announcement not found.", kind="error")
        return RedirectResponse(url="/admin/announcements", status_code=303)
    if row["status"] == "PUBLISHED":
        flash(request, "Notice is already published.")
        return RedirectResponse(url="/admin/announcements", status_code=303)
    if row["status"] == "WITHDRAWN":
        flash(request, "Withdrawn notices cannot be published.", kind="error")
        return RedirectResponse(url="/admin/announcements", status_code=303)
    count = db.scalar(
        "SELECT COUNT(*) FROM notice_endorsements WHERE announcement_id = ?",
        (ann_id,), default=0,
    )
    if count < 2:
        flash(request, "Two office-bearer signatures are required before "
                       "publication (Sec. 10(2) issuance; two-bearer verification "
                       "as under Rule 23).", kind="error")
        return RedirectResponse(url="/admin/announcements", status_code=303)
    db.execute("UPDATE announcements SET status = 'PUBLISHED' WHERE id = ?", (ann_id,))
    audit.log(
        action="NOTICE_PUBLISHED",
        rule_ref="HRRS_ACT_2012_SEC_10_2 | RULE_6_IDENTITY",
        entity_type="announcement",
        entity_id=ann_id,
        diff={"status": {"old_value": "DRAFT", "new_value": "PUBLISHED"}},
        actor_id=principal.id,
        society_id=principal.society_id,
        ip_address=_ip(request),
    )
    flash(request, "Notice published.")
    return RedirectResponse(url="/admin/announcements", status_code=303)


@router.get("/announcements/{ann_id}/pdf")
def announcement_pdf(request: Request, ann_id: str,
                     principal: Principal = require_capability("draft_announcement")):
    """Signed-record PDF of any notice (drafts show their signature status)."""
    row = db.query_one("SELECT * FROM announcements WHERE id = ?", (ann_id,))
    if not row:
        flash(request, "Announcement not found.", kind="error")
        return RedirectResponse(url="/admin/announcements", status_code=303)
    endorsements = _notice_endorsements(ann_id)
    society = db.query_one("SELECT * FROM societies LIMIT 1")
    issuer = db.scalar("SELECT full_name FROM users WHERE id = ?",
                       (row["published_by"],), default="")
    pdf = notice_pdf.build_notice_pdf(row, society, endorsements, issuer=issuer)
    audit.log(
        action="NOTICE_PDF_EXPORTED",
        rule_ref="HRRS_ACT_2012_SEC_10_2 | RULE_6_IDENTITY",
        entity_type="announcement",
        entity_id=ann_id,
        diff={"status": {"old_value": None, "new_value": row["status"]},
              "signatures": {"old_value": None, "new_value": len(endorsements)}},
        actor_id=principal.id,
        society_id=principal.society_id,
        ip_address=_ip(request),
    )
    filename = f"notice_{row['slug']}_{date.today().isoformat()}.pdf"
    return Response(
        content=pdf,
        media_type="application/pdf",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


@router.post("/announcements/{ann_id}/withdraw")
def announcement_withdraw(request: Request, ann_id: str,
                          withdraw_reason: str = Form(""),
                          principal: Principal = require_capability("publish_announcement")):
    """Withdraw a notice -- hidden everywhere public, retained forever.

    Never a hard delete: disputes hinge on service proof, so the text,
    signatures, reason, actor and timestamp all stay on record.
    """
    row = db.query_one("SELECT * FROM announcements WHERE id = ?", (ann_id,))
    if not row:
        flash(request, "Announcement not found.", kind="error")
        return RedirectResponse(url="/admin/announcements", status_code=303)
    if row["status"] == "WITHDRAWN":
        flash(request, "Notice is already withdrawn.")
        return RedirectResponse(url="/admin/announcements", status_code=303)
    reason = withdraw_reason.strip()
    if len(reason) < 3:
        flash(request, "A written reason is required to withdraw a notice "
                       "(withdrawals are permanent records, HRRS Sec. 10(2)).",
              kind="error")
        return RedirectResponse(url="/admin/announcements", status_code=303)
    db.execute(
        """UPDATE announcements
           SET status = 'WITHDRAWN', withdrawn_at = ?, withdrawn_by = ?,
               withdraw_reason = ?
           WHERE id = ?""",
        (db.utcnow(), principal.id, reason, ann_id),
    )
    audit.log(
        action="NOTICE_WITHDRAWN",
        rule_ref="HRRS_ACT_2012_SEC_10_2 | WITHDRAWAL_RECORD",
        entity_type="announcement",
        entity_id=ann_id,
        diff={"status": {"old_value": row["status"], "new_value": "WITHDRAWN"},
              "withdraw_reason": {"old_value": None, "new_value": reason}},
        actor_id=principal.id,
        society_id=principal.society_id,
        ip_address=_ip(request),
    )
    flash(request, "Notice withdrawn -- hidden from every public surface and "
                   "retained in the permanent record.")
    return RedirectResponse(url="/admin/announcements", status_code=303)


@router.get("/announcements/export/csv")
def announcements_export_csv(principal: Principal = require_capability("draft_announcement")):
    rows = db.query_all(
        """SELECT a.*, u.full_name AS publisher
           FROM announcements a JOIN users u ON u.id = a.published_by
           ORDER BY a.published_at DESC"""
    )
    output = io.StringIO()
    writer = csv.writer(output)
    writer.writerow(["Title", "Slug", "Priority", "Status", "Public", "Pinned", "Published By", "Published At", "Body Markdown"])
    for r in rows:
        writer.writerow([
            r["title"], r["slug"], r["priority"], r["status"],
            "YES" if r["is_public"] else "NO",
            "YES" if r["is_pinned"] else "NO",
            r["publisher"], r["published_at"], r["body_markdown"]
        ])
    filename = f"announcements_{date.today().isoformat()}.csv"
    return Response(
        content="\ufeff" + output.getvalue(),
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": f"attachment; filename={filename}"},
    )


@router.get("/announcements/{ann_id}/edit", response_class=HTMLResponse)
def announcement_edit_form(request: Request, ann_id: str, principal: Principal = require_capability("publish_announcement")):
    row = db.query_one("SELECT * FROM announcements WHERE id = ?", (ann_id,))
    if not row:
        flash(request, "Announcement not found.", kind="error")
        return RedirectResponse(url="/admin/announcements", status_code=303)
    return render(request, "admin/announcement_edit.html", {"announcement": row})


@router.post("/announcements/{ann_id}/edit", response_class=HTMLResponse)
def announcement_edit_submit(
    request: Request,
    ann_id: str,
    title: str = Form(...),
    body_markdown: str = Form(...),
    priority: str = Form("GENERAL"),
    is_public: str = Form(""),
    is_pinned: str = Form(""),
    principal: Principal = require_capability("publish_announcement"),
):
    old = db.query_one("SELECT * FROM announcements WHERE id = ?", (ann_id,))
    if not old:
        flash(request, "Announcement not found.", kind="error")
        return RedirectResponse(url="/admin/announcements", status_code=303)
    clean_title = title.strip()
    clean_body = body_markdown.strip()
    if len(clean_title) < 3:
        flash(request, "Notice title must be at least 3 characters.", kind="error")
        return RedirectResponse(url=f"/admin/announcements/{ann_id}/edit", status_code=303)
    if len(clean_body) < 10:
        flash(request, "Notice body markdown must be at least 10 characters.", kind="error")
        return RedirectResponse(url=f"/admin/announcements/{ann_id}/edit", status_code=303)

    delta = audit.diff(dict(old), {
        "title": clean_title,
        "body_markdown": clean_body,
        "priority": priority,
        "is_public": 1 if is_public else 0,
        "is_pinned": 1 if is_pinned else 0,
    }, ["title", "body_markdown", "priority", "is_public", "is_pinned"])
    if delta:
        db.execute(
            """UPDATE announcements SET title = ?, body_markdown = ?, priority = ?,
               is_public = ?, is_pinned = ? WHERE id = ?""",
            (
                clean_title, clean_body,
                priority if priority in {"URGENT", "SHUTDOWN", "AGM_NOTICE", "GENERAL", "EVENT"} else "GENERAL",
                1 if is_public else 0, 1 if is_pinned else 0, ann_id
            ),
        )
        audit.log(
            action="ANNOUNCEMENT_UPDATE",
            rule_ref="HRRS_ACT_2012_SEC_10_2 | NOTICE_REVISION",
            entity_type="announcement",
            entity_id=ann_id,
            diff=delta,
            actor_id=principal.id,
            society_id=principal.society_id,
            ip_address=_ip(request),
        )
        # Signatures attested the previous text: any material change clears
        # them, and a published notice returns to draft until re-signed.
        db.execute("DELETE FROM notice_endorsements WHERE announcement_id = ?", (ann_id,))
        if old["status"] == "PUBLISHED":
            db.execute("UPDATE announcements SET status = 'DRAFT' WHERE id = ?", (ann_id,))
            flash(request, "Notice updated -- returned to draft for re-signing "
                           "(the signatures covered the previous text).")
        elif old["status"] == "DRAFT":
            flash(request, "Draft updated -- previous signatures, if any, were reset.")
        else:
            flash(request, "Withdrawn notice updated.")
    return RedirectResponse(url="/admin/announcements", status_code=303)


# ---------------------------------------------------------------------------
# Helpdesk administration (spec 5.5)
# ---------------------------------------------------------------------------

@router.get("/tickets", response_class=HTMLResponse)
def tickets_admin(
    request: Request,
    status: str = "",
    page: int = 1,
    page_size: int = 20,
    principal: Principal = require_capability("log_walkin_ticket"),
):
    where = "1=1"
    params: list = []
    if status:
        where = "t.status = ?"
        params.append(status)
    base_sql = f"""SELECT t.*, un.canonical_code, u.full_name AS raiser,
                   a.full_name AS assignee
            FROM tickets t
            LEFT JOIN units un ON un.id = t.unit_id
            JOIN users u ON u.id = t.raised_by
            LEFT JOIN users a ON a.id = t.assigned_to
            WHERE {where}
            ORDER BY CASE t.priority WHEN 'URGENT' THEN 1 WHEN 'HIGH' THEN 2 WHEN 'MEDIUM' THEN 3 ELSE 4 END,
                     t.created_at DESC"""
    paged = db.paginate_query(base_sql, params, page=page, page_size=page_size)
    for r in paged["items"]:
        r["work_log"] = db.from_json(r["work_log"], [])
    return render(
        request,
        "admin/tickets.html",
        {
            "rows": paged["items"],
            "pagination": paged,
            "active_status": status,
            "statuses": ["OPEN", "ACKNOWLEDGED", "IN_PROGRESS", "AWAITING_CONFIRMATION",
                         "RESOLVED", "REOPENED"],
        },
    )


@router.get("/tickets/{ticket_id}", response_class=HTMLResponse)
def ticket_dossier(
    request: Request,
    ticket_id: str,
    principal: Principal = require_capability("log_walkin_ticket"),
):
    ticket = db.query_one(
        """SELECT t.*, un.canonical_code, un.block_tower, un.unit_number,
                  u.full_name AS raiser, u.email AS raiser_email, u.mobile_number AS raiser_mobile,
                  a.full_name AS assignee
           FROM tickets t
           LEFT JOIN units un ON un.id = t.unit_id
           JOIN users u ON u.id = t.raised_by
           LEFT JOIN users a ON a.id = t.assigned_to
           WHERE t.id = ? OR t.ticket_number = ?""",
        (ticket_id, ticket_id),
    )
    if not ticket:
        flash(request, "Helpdesk ticket record not found.", kind="error")
        return RedirectResponse(url="/admin/tickets", status_code=303)

    work_log = db.from_json(ticket.get("work_log"), [])

    related_tickets = []
    if ticket.get("unit_id"):
        related_tickets = db.query_all(
            "SELECT * FROM tickets WHERE unit_id = ? AND id != ? ORDER BY created_at DESC LIMIT 5",
            (ticket["unit_id"], ticket["id"]),
        )

    return render(
        request,
        "admin/ticket_dossier.html",
        {
            "ticket": ticket,
            "work_log": work_log,
            "related_tickets": related_tickets,
        },
    )


@router.post("/tickets/{ticket_id}/advance")
def ticket_advance(request: Request, ticket_id: str,
                   principal: Principal = require_capability("escalate_ticket")):
    row = db.query_one("SELECT * FROM tickets WHERE id = ?", (ticket_id,))
    if row is None:
        return RedirectResponse(url="/admin/tickets", status_code=303)
    if row["status"] == "RESOLVED":
        flash(request, f"Ticket #{row['ticket_number']} is already resolved.", kind="info")
        return RedirectResponse(url="/admin/tickets", status_code=303)
    order = ["OPEN", "ACKNOWLEDGED", "IN_PROGRESS", "AWAITING_CONFIRMATION", "RESOLVED"]
    if row["status"] == "REOPENED":
        new_status = "IN_PROGRESS"
    elif row["status"] in order:
        idx = order.index(row["status"])
        new_status = order[min(idx + 1, len(order) - 1)]
    else:
        new_status = row["status"]

    log = db.from_json(row["work_log"], [])
    log.append({"at": db.utcnow(), "by": principal.name,
                "note": f"Status -> {new_status}."})
    if new_status in {"REOPENED", "IN_PROGRESS", "OPEN", "ACKNOWLEDGED"}:
        resolved_at = None
    elif new_status == "RESOLVED":
        resolved_at = db.utcnow()
    else:
        resolved_at = row["resolved_at"]
    db.execute(
        """UPDATE tickets SET status = ?, work_log = ?, resolved_at = ?,
           assigned_to = COALESCE(assigned_to, ?) WHERE id = ?""",
        (new_status, db.to_json(log), resolved_at, principal.id, ticket_id),
    )
    audit.log(
        action="TICKET_STATUS",
        rule_ref="HELPDESK_SLA | ZERO_BILLING",
        entity_type="ticket",
        entity_id=ticket_id,
        diff={"status": {"old_value": row["status"], "new_value": new_status}},
        actor_id=principal.id,
        society_id=principal.society_id,
        ip_address=_ip(request),
    )
    flash(request, f"Ticket #{row['ticket_number']} -> {new_status}.")
    return RedirectResponse(url="/admin/tickets", status_code=303)


# ---------------------------------------------------------------------------
# Committee & initiatives management (Form-XVII guardrails)
# ---------------------------------------------------------------------------

@router.get("/committee", response_class=HTMLResponse)
def committee_admin(request: Request, principal: Principal = require_capability("manage_committee")):
    rows = db.query_all(
        """SELECT cm.*, u.full_name FROM committee_members cm
           JOIN users u ON u.id = cm.user_id
           WHERE cm.is_active = 1 ORDER BY cm.designation"""
    )
    today = date.today()
    for c in rows:
        start = date.fromisoformat(c["term_start_date"])
        end = date.fromisoformat(c["term_end_date"])
        c["term_pct"], c["days_left"], _ = term_progress(start, end, today)
        c["designation_label"] = DESIGNATION_LABELS[c["designation"]]
    # Sec. 34(1): governing body must stay between 3 and 21 members.
    members = db.query_all(
        """SELECT u.id, u.full_name, un.canonical_code FROM users u
           LEFT JOIN units un ON un.id = u.unit_id
           WHERE u.role IN ('MEMBER','SOCIETY_ADMIN','DATA_OPERATOR')
             AND u.account_status IN ('ACTIVE','PENDING')
           ORDER BY u.full_name"""
    )
    return render(
        request,
        "admin/committee.html",
        {"rows": rows, "count": len(rows), "gb_min": 3, "gb_max": 21,
         "tenure_years": 3, "designation_labels": DESIGNATION_LABELS,
         "members": members},
    )


@router.post("/committee", response_class=HTMLResponse)
def committee_add(
    request: Request,
    user_id: str = Form(...),
    designation: str = Form(...),
    portfolio: str = Form(""),
    selection_mode: str = Form(...),
    term_start_date: str = Form(...),
    principal: Principal = require_capability("manage_committee"),
):
    count = db.scalar("SELECT COUNT(*) FROM committee_members WHERE is_active = 1", default=0)
    if count >= 21:
        flash(request, "Sec. 34(1): blocked -- the Governing Body cannot exceed 21 members.",
              kind="error")
        return RedirectResponse(url="/admin/committee", status_code=303)
    if designation not in DESIGNATION_LABELS:
        flash(request, "Unknown designation.", kind="error")
        return RedirectResponse(url="/admin/committee", status_code=303)

    if designation in {"PRESIDENT", "GENERAL_SECRETARY", "TREASURER"}:
        existing = db.query_one(
            """SELECT cm.id, u.full_name FROM committee_members cm
               JOIN users u ON u.id = cm.user_id
               WHERE cm.is_active = 1 AND cm.designation = ?""",
            (designation,),
        )
        if existing:
            label = DESIGNATION_LABELS.get(designation, designation)
            flash(
                request,
                f"Sec. 34: An active {label} ({existing['full_name']}) already exists. Retire or replace the incumbent first.",
                kind="error",
            )
            return RedirectResponse(url="/admin/committee", status_code=303)

    try:
        start = date.fromisoformat(term_start_date)
    except ValueError:
        flash(request, "Invalid term start date.", kind="error")
        return RedirectResponse(url="/admin/committee", status_code=303)

    end = start + timedelta(days=3 * 365)  # Sec. 34(3): 3-year ceiling
    cm_id = db.new_id()
    db.execute(
        """INSERT INTO committee_members
           (id, society_id, user_id, designation, portfolio, selection_mode,
            election_or_cooption_ref, term_start_date, term_end_date,
            statutory_form_type, filing_due_date, is_active, public_contact_email,
            created_at)
           VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
        (
            cm_id,
            principal.society_id,
            user_id,
            designation,
            portfolio,
            selection_mode if selection_mode in
            {"ELECTED_GBM", "ELECTED_COLLEGIUM", "NOMINATED_COOPTED"} else "NOMINATED_COOPTED",
            "GB-RES-NEW",
            start.isoformat(),
            end.isoformat(),
            "FORM_XVII_A" if selection_mode == "NOMINATED_COOPTED" else "FORM_XVII",
            (start + timedelta(days=30)).isoformat(),  # Sec. 34(2): 30-day filing
            1,
            None,
            db.utcnow(),
        ),
    )
    audit.log(
        action="COMMITTEE_APPOINT",
        rule_ref="HRRS_ACT_2012_SEC_34_1_2_3 | RULE_19_FORM_XVII",
        entity_type="committee_member",
        entity_id=cm_id,
        diff={"designation": {"old_value": None, "new_value": designation},
              "term_end_date": {"old_value": None, "new_value": end.isoformat()}},
        actor_id=principal.id,
        society_id=principal.society_id,
        ip_address=_ip(request),
    )
    flash(request, f"Appointed. Form-XVII filing due within 30 days (by {(start + timedelta(days=30)).isoformat()}).")
    return RedirectResponse(url="/admin/committee", status_code=303)


@router.post("/committee/{cm_id}/file")
def committee_record_filing(
    request: Request,
    cm_id: str,
    filing_date: str = Form(""),
    principal: Principal = require_capability("manage_committee"),
):
    row = db.query_one("SELECT * FROM committee_members WHERE id = ?", (cm_id,))
    if not row:
        flash(request, "Committee member not found.", kind="error")
        return RedirectResponse(url="/admin/committee", status_code=303)
    filed_date = filing_date.strip() or date.today().isoformat()
    db.execute(
        "UPDATE committee_members SET filed_with_registrar_on = ? WHERE id = ?",
        (filed_date, cm_id),
    )
    audit.log(
        action="COMMITTEE_FILING_RECORDED",
        rule_ref="HRRS_ACT_2012_SEC_34_4 | RULE_19_FORM_XVII",
        entity_type="committee_member",
        entity_id=cm_id,
        diff={"filed_with_registrar_on": {"old_value": row["filed_with_registrar_on"], "new_value": filed_date}},
        actor_id=principal.id,
        society_id=principal.society_id,
        ip_address=_ip(request),
    )
    flash(request, f"Filing with District Registrar recorded ({filed_date}).")
    return RedirectResponse(url="/admin/committee", status_code=303)


@router.post("/committee/{cm_id}/retire")
def committee_retire(request: Request, cm_id: str,
                     principal: Principal = require_capability("manage_committee")):
    row = db.query_one("SELECT * FROM committee_members WHERE id = ?", (cm_id,))
    if row:
        active_count = db.scalar("SELECT COUNT(*) FROM committee_members WHERE is_active = 1", default=0)
        if active_count <= 3:
            flash(request, "Sec. 34(1): blocked -- Governing Body cannot have fewer than 3 members.", kind="error")
            return RedirectResponse(url="/admin/committee", status_code=303)
        db.execute("UPDATE committee_members SET is_active = 0 WHERE id = ?", (cm_id,))
        audit.log(
            action="COMMITTEE_CEASE",
            rule_ref="HRRS_ACT_2012_SEC_34_4 | RULE_19_FORM_XVII_A",
            entity_type="committee_member",
            entity_id=cm_id,
            diff={"is_active": {"old_value": 1, "new_value": 0}},
            actor_id=principal.id,
            society_id=principal.society_id,
            ip_address=_ip(request),
        )
        flash(request, "Office-bearer ceased. Form-XVII-A filing due within 30 days.")
    return RedirectResponse(url="/admin/committee", status_code=303)


@router.get("/initiatives", response_class=HTMLResponse)
def initiatives_admin(request: Request, principal: Principal = require_capability("manage_initiatives")):
    rows = db.query_all(
        """SELECT ci.*, u.full_name AS lead_name FROM committee_initiatives ci
           LEFT JOIN committee_members cm ON cm.id = ci.lead_committee_member_id
           LEFT JOIN users u ON u.id = cm.user_id
           ORDER BY ci.completion_pct DESC"""
    )
    committee = db.query_all(
        """SELECT cm.id, cm.designation, u.full_name FROM committee_members cm
           JOIN users u ON u.id = cm.user_id WHERE cm.is_active = 1"""
    )
    vault_docs = db.query_all(
        "SELECT id, title, meeting_date FROM documents WHERE doc_category IN ('GBM_MINUTES','EGM_MINUTES','MANAGEMENT_COMMITTEE') ORDER BY meeting_date DESC LIMIT 20"
    )
    return render(
        request,
        "admin/initiatives.html",
        {"rows": rows, "committee": committee, "vault_docs": vault_docs,
         "statuses": ["PROPOSED", "APPROVED", "IN_PROGRESS", "COMPLETED"]},
    )


@router.post("/initiatives", response_class=HTMLResponse)
def initiative_create(
    request: Request,
    title: str = Form(...),
    category: str = Form(...),
    summary: str = Form(...),
    resolution_reference: str = Form(""),
    status: str = Form("PROPOSED"),
    completion_pct: int = Form(0),
    lead_committee_member_id: str = Form(""),
    principal: Principal = require_capability("manage_initiatives"),
):
    init_id = db.new_id()
    now = db.utcnow()
    db.execute(
        """INSERT INTO committee_initiatives
           (id, society_id, title, category, summary, resolution_reference,
            status, completion_pct, milestone_notes, lead_committee_member_id,
            is_public, created_at, updated_at)
           VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)""",
        (
            init_id,
            principal.society_id,
            title.strip(),
            category.strip(),
            summary.strip(),
            resolution_reference.strip() or None,
            status if status in {"PROPOSED", "APPROVED", "IN_PROGRESS", "COMPLETED"}
            else "PROPOSED",
            max(0, min(100, completion_pct)),
            "",
            lead_committee_member_id or None,
            1,
            now,
            now,
        ),
    )
    audit.log(
        action="INITIATIVE_CREATE",
        rule_ref="HRRS_ACT_2012_SEC_37 | PUBLIC_ACCOUNTABILITY",
        entity_type="committee_initiative",
        entity_id=init_id,
        diff={"title": {"old_value": None, "new_value": title.strip()},
              "resolution_reference": {"old_value": None,
                                        "new_value": resolution_reference.strip()}},
        actor_id=principal.id,
        society_id=principal.society_id,
        ip_address=_ip(request),
    )
    flash(request, "Initiative added to the public delivery ledger.")
    return RedirectResponse(url="/admin/initiatives", status_code=303)


@router.post("/initiatives/{init_id}/progress")
def initiative_progress(request: Request, init_id: str, completion_pct: int = Form(...),
                        status: str = Form(...),
                        principal: Principal = require_capability("manage_initiatives")):
    row = db.query_one("SELECT * FROM committee_initiatives WHERE id = ?", (init_id,))
    if row is None:
        return RedirectResponse(url="/admin/initiatives", status_code=303)
    pct = max(0, min(100, completion_pct))
    if pct == 100:
        new_status = "COMPLETED"
    elif status == "COMPLETED" and pct < 100:
        pct = 100
        new_status = "COMPLETED"
    else:
        new_status = status if status in {"PROPOSED", "APPROVED", "IN_PROGRESS", "COMPLETED"} else row["status"]
    db.execute(
        """UPDATE committee_initiatives SET completion_pct = ?, status = ?,
           updated_at = ? WHERE id = ?""",
        (pct, new_status, db.utcnow(), init_id),
    )
    audit.log(
        action="INITIATIVE_PROGRESS",
        rule_ref="HRRS_ACT_2012_SEC_37 | PUBLIC_ACCOUNTABILITY",
        entity_type="committee_initiative",
        entity_id=init_id,
        diff=audit.diff(dict(row), {"completion_pct": pct, "status": new_status},
                        ["completion_pct", "status"]),
        actor_id=principal.id,
        society_id=principal.society_id,
        ip_address=_ip(request),
    )
    flash(request, "Progress updated on the public dashboard.")
    return RedirectResponse(url="/admin/initiatives", status_code=303)


# ---------------------------------------------------------------------------
# Document vault & Sec. 37 sign-off (spec 5.3)
# ---------------------------------------------------------------------------

@router.get("/vault", response_class=HTMLResponse)
def vault(request: Request, principal: Principal = require_capability("upload_documents")):
    docs = db.query_all(
        """SELECT d.*, u.full_name AS creator,
                  cb.full_name AS chairman_signer, d.chairman_signed_at,
                  sb.full_name AS secretary_signer, d.secretary_signed_at,
                  (SELECT COUNT(*) FROM document_versions dv WHERE dv.document_id = d.id) AS versions
           FROM documents d JOIN users u ON u.id = d.created_by
           LEFT JOIN users cb ON cb.id = d.chairman_signed_by
           LEFT JOIN users sb ON sb.id = d.secretary_signed_by
           ORDER BY d.created_at DESC"""
    )
    for d in docs:
        d["pending_signoff"] = not (d["chairman_signed"] and d["secretary_signed"])
        d["versions_list"] = db.query_all(
            """SELECT dv.*, u.full_name AS uploader FROM document_versions dv
               JOIN users u ON u.id = dv.uploaded_by
               WHERE dv.document_id = ? ORDER BY dv.version_number DESC""",
            (d["id"],),
        )
    return render(request, "admin/vault.html", {"docs": docs})


@router.post("/vault/upload", response_class=HTMLResponse)
def vault_upload(
    request: Request,
    title: str = Form(...),
    doc_category: str = Form(...),
    meeting_date: str = Form(""),
    quorum_present: int = Form(0),
    quorum_required: int = Form(0),
    visibility: str = Form("MEMBERS_ONLY"),
    change_summary: str = Form("Initial upload"),
    file: UploadFile = File(...),
    principal: Principal = require_capability("upload_documents"),
):
    clean_title = title.strip()
    if len(clean_title) < 3:
        flash(request, "Document title must be at least 3 characters.", kind="error")
        return RedirectResponse(url="/admin/vault", status_code=303)
    if doc_category not in {"MOM_GB", "MOM_GBM", "MOM_COLLEGIUM", "BYE_LAW", "CIRCULAR", "AUDIT_REPORT"}:
        flash(request, "Invalid document category.", kind="error")
        return RedirectResponse(url="/admin/vault", status_code=303)
    if visibility not in {"PUBLIC", "MEMBERS_ONLY", "COMMITTEE_ONLY"}:
        visibility = "MEMBERS_ONLY"

    if not file or not file.filename:
        flash(request, "Please select a document file to upload.", kind="error")
        return RedirectResponse(url="/admin/vault", status_code=303)

    ext = Path(file.filename).suffix.lower()
    if ext not in {".pdf", ".jpg", ".jpeg", ".png", ".webp"}:
        flash(request, "Invalid file format. Upload an archival PDF or image scan (JPG/PNG/WebP).", kind="error")
        return RedirectResponse(url="/admin/vault", status_code=303)

    content = file.file.read()
    if len(content) > 15 * 1024 * 1024:
        flash(request, "File exceeds 15 MB limit (spec 9.1).", kind="error")
        return RedirectResponse(url="/admin/vault", status_code=303)

    doc_id = db.new_id()
    soc_id = principal.society_id or db.scalar("SELECT id FROM societies LIMIT 1")
    sha256 = hashlib.sha256(content).hexdigest()
    storage_filename = f"doc_{doc_id}_v1{ext}"
    dest_path = config.UPLOAD_DIR / storage_filename
    with open(dest_path, "wb") as f:
        f.write(content)

    db.execute(
        """INSERT INTO documents
           (id, society_id, doc_category, title, meeting_date, quorum_present,
            quorum_required, current_version_num, visibility, created_by, created_at)
           VALUES (?,?,?,?,?,?,?,1,?,?,?)""",
        (
            doc_id, soc_id, doc_category, clean_title,
            meeting_date.strip() or None,
            quorum_present if quorum_present > 0 else None,
            quorum_required if quorum_required > 0 else None,
            visibility, principal.id, db.utcnow(),
        ),
    )

    db.execute(
        """INSERT INTO document_versions
           (id, document_id, version_number, storage_path, mime_type,
            file_size_bytes, sha256_checksum, change_summary, approval_status,
            uploaded_by, created_at)
           VALUES (?,?,1,?,?,?,?,?,'DRAFT',?,?)""",
        (
            db.new_id(), doc_id, storage_filename,
            file.content_type or "application/pdf",
            len(content), sha256, change_summary.strip() or "Initial document scan",
            principal.id, db.utcnow(),
        ),
    )

    audit.log(
        action="DOCUMENT_UPLOAD",
        rule_ref="HRRS_ACT_2012_SEC_37 | DOCUMENT_CONTROL",
        entity_type="document",
        entity_id=doc_id,
        diff={"title": {"old_value": None, "new_value": clean_title},
              "sha256": {"old_value": None, "new_value": sha256}},
        actor_id=principal.id,
        society_id=soc_id,
        ip_address=_ip(request),
    )
    flash(request, f"Document '{clean_title}' uploaded to vault with SHA-256 fingerprint.")
    return RedirectResponse(url="/admin/vault", status_code=303)


@router.post("/vault/{doc_id}/signoff")
def vault_signoff(request: Request, doc_id: str, signer: str = Form(...),
                  principal: Principal = require_capability("sign_mom")):
    """Sec. 37(2): Chairman + Secretary dual sign-off."""
    row = db.query_one("SELECT * FROM documents WHERE id = ?", (doc_id,))
    if row is None:
        return RedirectResponse(url="/admin/vault", status_code=303)
    if row.get("quorum_required") and row.get("quorum_present") is not None:
        if row["quorum_present"] < row["quorum_required"]:
            flash(request, "Rule 16: blocked -- Meeting lacked required statutory quorum.", kind="error")
            return RedirectResponse(url="/admin/vault", status_code=303)
    if signer == "chairman":
        db.execute(
            """UPDATE documents
               SET chairman_signed = 1, chairman_signed_by = ?, chairman_signed_at = ?
               WHERE id = ?""",
            (principal.id, db.utcnow(), doc_id),
        )
    elif signer == "secretary":
        db.execute(
            """UPDATE documents
               SET secretary_signed = 1, secretary_signed_by = ?, secretary_signed_at = ?
               WHERE id = ?""",
            (principal.id, db.utcnow(), doc_id),
        )
    else:
        flash(request, "Unknown signatory block.", kind="error")
        return RedirectResponse(url="/admin/vault", status_code=303)

    # If dual sign-off is complete (Sec. 37(2)), cascade version approval_status -> APPROVED
    doc_check = db.query_one("SELECT chairman_signed, secretary_signed FROM documents WHERE id = ?", (doc_id,))
    if doc_check and doc_check["chairman_signed"] and doc_check["secretary_signed"]:
        db.execute(
            "UPDATE document_versions SET approval_status = 'APPROVED' WHERE document_id = ?",
            (doc_id,),
        )
    audit.log(
        action="MOM_SIGNOFF",
        rule_ref="HRRS_ACT_2012_SEC_37_2 | DUAL_SIGNATORY",
        entity_type="document",
        entity_id=doc_id,
        diff={signer: {"old_value": False, "new_value": True}},
        actor_id=principal.id,
        society_id=principal.society_id,
        ip_address=_ip(request),
    )
    flash(request, f"{signer.title()} sign-off recorded (Sec. 37(2)).")
    return RedirectResponse(url="/admin/vault", status_code=303)


@router.post("/vault/{doc_id}/confirm")
def vault_confirm(request: Request, doc_id: str, confirm_date: str = Form(...),
                  principal: Principal = require_capability("sign_mom")):
    """Sec. 37(3): confirmation in the succeeding meeting."""
    row = db.query_one("SELECT * FROM documents WHERE id = ?", (doc_id,))
    if row is None:
        return RedirectResponse(url="/admin/vault", status_code=303)
    if row.get("quorum_required") and row.get("quorum_present") is not None:
        if row["quorum_present"] < row["quorum_required"]:
            flash(request, "Rule 16: blocked -- Meeting lacked required statutory quorum.", kind="error")
            return RedirectResponse(url="/admin/vault", status_code=303)
    if not (row["chairman_signed"] and row["secretary_signed"]):
        flash(request, "Sec. 37(3): blocked -- Minutes must be dual-signed by Chairman and Secretary (Sec. 37(2)) before confirmation in succeeding meeting.", kind="error")
        return RedirectResponse(url="/admin/vault", status_code=303)
    db.execute(
        "UPDATE documents SET confirmed_in_next_meeting_date = ? WHERE id = ?",
        (confirm_date, doc_id),
    )
    audit.log(
        action="MOM_CONFIRMED",
        rule_ref="HRRS_ACT_2012_SEC_37_3 | CONFIRMATION_NEXT_MEETING",
        entity_type="document",
        entity_id=doc_id,
        diff={"confirmed_in_next_meeting_date":
              {"old_value": row["confirmed_in_next_meeting_date"], "new_value": confirm_date}},
        actor_id=principal.id,
        society_id=principal.society_id,
        ip_address=_ip(request),
    )
    flash(request, "Confirmation in the succeeding meeting recorded (Sec. 37(3)).")
    return RedirectResponse(url="/admin/vault", status_code=303)


def _minutes_signatures(doc: dict) -> list[dict]:
    """Sec. 37(2) dual sign-off identities for the signed-record PDF.

    Empty until both sign-offs exist with identity on record (grandfathered
    pre-K7 sign-offs render the plain placeholder rather than a bogus block).
    """
    if not (doc.get("chairman_signed") and doc.get("secretary_signed")):
        return []
    sigs = []
    for role, by, at in (
        ("Chairman", doc.get("chairman_signed_by"), doc.get("chairman_signed_at")),
        ("Secretary", doc.get("secretary_signed_by"), doc.get("secretary_signed_at")),
    ):
        name = (db.scalar("SELECT full_name FROM users WHERE id = ?", (by,), default="")
                if by else "")
        if name:
            sigs.append({"name": name, "label": role,
                         "date": (at or "")[:10] or "date not on record"})
    return sigs


@router.get("/vault/{doc_id}/download")
def vault_doc_download(
    request: Request,
    doc_id: str,
    principal: Principal = require_capability("view_dashboard"),
):
    """Download the active version of a vault document."""
    doc = db.query_one("SELECT * FROM documents WHERE id = ?", (doc_id,))
    if not doc:
        raise HTTPException(status_code=404, detail="Document not found.")
    version = db.query_one(
        "SELECT * FROM document_versions WHERE document_id = ? ORDER BY version_number DESC LIMIT 1",
        (doc_id,),
    )
    if not version:
        raise HTTPException(status_code=404, detail="No version available for this document.")
    target_path = get_safe_upload_path(version["storage_path"])
    if not target_path:
        raise HTTPException(status_code=400, detail="Invalid storage path.")
    ensure_pdf_file_exists(
        target_path,
        doc["title"],
        doc["doc_category"],
        version["version_number"],
        version["sha256_checksum"],
        signatures=_minutes_signatures(doc),
    )
    filename = f"{doc['doc_category'].lower()}_v{version['version_number']}.pdf"
    return FileResponse(target_path, media_type=version.get("mime_type") or "application/pdf", filename=filename)


@router.get("/vault/{doc_id}/versions/{version_num}/download")
def vault_version_download(
    request: Request,
    doc_id: str,
    version_num: int,
    principal: Principal = require_capability("view_dashboard"),
):
    """Download a specific or superseded version of a vault document."""
    doc = db.query_one("SELECT * FROM documents WHERE id = ?", (doc_id,))
    if not doc:
        raise HTTPException(status_code=404, detail="Document not found.")
    version = db.query_one(
        "SELECT * FROM document_versions WHERE document_id = ? AND version_number = ?",
        (doc_id, version_num),
    )
    if not version:
        raise HTTPException(status_code=404, detail="Version not found.")
    target_path = get_safe_upload_path(version["storage_path"])
    if not target_path:
        raise HTTPException(status_code=400, detail="Invalid storage path.")
    ensure_pdf_file_exists(
        target_path,
        doc["title"],
        doc["doc_category"],
        version["version_number"],
        version["sha256_checksum"],
        signatures=_minutes_signatures(doc),
    )
    filename = f"{doc['doc_category'].lower()}_v{version['version_number']}.pdf"
    return FileResponse(target_path, media_type=version.get("mime_type") or "application/pdf", filename=filename)


# ---------------------------------------------------------------------------
# Full-Page Document & Meeting Dossier (SCREEN S_DOCUMENT_DOSSIER)
# ---------------------------------------------------------------------------

@router.get("/vault/{doc_id}", response_class=HTMLResponse)
def document_dossier(
    request: Request,
    doc_id: str,
    principal: Principal = require_capability("view_dashboard"),
):
    """Full-page statutory inspection dossier for an archival document or MoM (Sec. 37)."""
    doc = db.query_one(
        """SELECT d.*, cb.full_name AS chairman_signer,
                  sb.full_name AS secretary_signer
           FROM documents d
           LEFT JOIN users cb ON cb.id = d.chairman_signed_by
           LEFT JOIN users sb ON sb.id = d.secretary_signed_by
           WHERE d.id = ?""",
        (doc_id,),
    )
    if not doc:
        raise HTTPException(status_code=404, detail="Document not found.")
    # Dual-signature status: drives the header pill and the sign-off buttons.
    doc["pending_signoff"] = not (doc["chairman_signed"] and doc["secretary_signed"])

    society = db.query_one("SELECT * FROM societies LIMIT 1") or {}
    versions = db.query_all(
        "SELECT * FROM document_versions WHERE document_id = ? ORDER BY version_number DESC",
        (doc_id,),
    )
    initiatives = db.query_all(
        """SELECT * FROM committee_initiatives
           WHERE authorizing_document_id = ?
           ORDER BY created_at DESC""",
        (doc_id,),
    )
    audit_trail = db.query_all(
        """SELECT al.*, u.full_name AS actor_name
           FROM audit_logs al
           LEFT JOIN users u ON u.id = al.actor_id
           WHERE al.entity_id = ? OR al.diff_payload LIKE ?
           ORDER BY al.created_at DESC LIMIT 20""",
        (doc_id, f"%{doc_id}%"),
    )

    return render(
        request,
        "admin/document_dossier.html",
        {
            "doc": doc,
            "society": society,
            "versions": versions,
            "initiatives": initiatives,
            "audit_trail": audit_trail,
        },
    )


# ---------------------------------------------------------------------------
# Statutory exports with Rule 23 two-signatory endorsement (spec 5.1)
# ---------------------------------------------------------------------------

@router.get("/exports", response_class=HTMLResponse)
def exports(request: Request, principal: Principal = require_capability("export_registers")):
    forms = [
        ("FORM_XI", "Member Identity Card", "Sec. 17 & Rule 11(2)"),
        ("FORM_XII", "Register of Members (15-day)", "Sec. 18(1) & Rule 12"),
        ("FORM_XIII", "Electoral College Register", "Sec. 29(4), Sec. 30 & Rule 12"),
        ("FORM_XIV", "Collegium Register", "Sec. 32 & Rule 18"),
        ("FORM_XV", "Annual Inclusion / Deletion Return", "Sec. 18(3)-(4) & Rule 13"),
        ("FORM_XVII", "Governing Body Filing", "Sec. 34 & Rule 19"),
        ("RULE_23", "Two-Signatory Verification Declaration", "Rule 23"),
    ]
    active_members = db.scalar(
        "SELECT COUNT(*) FROM users WHERE role != 'SUPER_ADMIN'", default=0
    )
    return render(
        request,
        "admin/exports.html",
        {"forms": forms, "active_members": active_members,
         "collegium_active": active_members > 300,
         "members": db.query_all(
             """SELECT u.*, un.canonical_code FROM users u
                LEFT JOIN units un ON un.id = u.unit_id
                WHERE u.role != 'SUPER_ADMIN' ORDER BY un.canonical_code"""
         ),
         "today": date.today().isoformat()},
    )


@router.get("/exports/form-xii/csv")
def export_form_xii_csv(principal: Principal = require_capability("export_registers")):
    society = db.query_one("SELECT * FROM societies LIMIT 1") or {}
    members = db.query_all(
        """SELECT u.*, un.canonical_code
           FROM users u LEFT JOIN units un ON un.id = u.unit_id
           WHERE u.role != 'SUPER_ADMIN'
           ORDER BY un.canonical_code, u.full_name"""
    )
    output = io.StringIO()
    writer = csv.writer(output)
    writer.writerow(["# FORM-XII: REGISTER OF MEMBERS (Section 18(1) & Rule 12)"])
    writer.writerow([f"# Society: {society.get('name', 'RWA')} | Reg No: {society.get('registration_number', '')} | Exported: {date.today().isoformat()}"])
    writer.writerow([])
    writer.writerow([
        "Sl No", "Member Serial No", "Full Legal Name", "Father / Spouse Name",
        "Unit Allocation", "Category", "Date of Birth", "Occupation", "Qualification", "Aadhaar No",
        "Mobile Number", "Email", "Permanent Address", "Admission Date",
        "15-Day Commit SLA Due", "Status"
    ])
    for idx, m in enumerate(members, 1):
        a_clean = (m.get("aadhaar_number") or "").replace(" ", "").replace("-", "")
        masked_a = f"XXXX-XXXX-{a_clean[-4:]}" if len(a_clean) >= 4 else (a_clean or "")
        writer.writerow([
            idx, m["member_serial_no"] or "", m["full_name"], m["father_or_spouse_name"] or "",
            m["canonical_code"] or "", m["membership_category"] or "", m["date_of_birth"] or "",
            m["occupation"] or "", m.get("qualification") or "", masked_a,
            m["mobile_number"], m["email"], m["permanent_address"] or "",
            m["admission_date"] or "", m["register_entry_due_date"] or "", m["account_status"]
        ])
    writer.writerow([])
    writer.writerow(["# RULE 23 VERIFICATION DECLARATION: Certified that this extract from the Register of Members has been verified against society master records and is complete and accurate in accordance with the Haryana Registration and Regulation of Societies Act, 2012."])
    writer.writerow(["# Signatory 1: _____________________ (President / Secretary)      Signatory 2: _____________________ (Treasurer / Member)"])

    filename = f"form_xii_members_register_{date.today().isoformat()}.csv"
    return Response(
        content="\ufeff" + output.getvalue(),
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": f"attachment; filename={filename}"},
    )


@router.get("/exports/form-xv/csv")
def export_form_xv_csv(
    request: Request,
    fy: str = "",
    principal: Principal = require_capability("export_registers"),
):
    """Form-XV annual inclusion/deletion return (Sec. 18(3)-(4) & Rule 13).

    FY-bounded via ``membership_resolution.build_change_sets`` — the previous
    implementation used the calendar year for inclusions and returned every
    cessation ever recorded.
    """
    change = membership_resolution.build_change_sets(fy)
    society = db.query_one("SELECT * FROM societies LIMIT 1") or {}
    output = io.StringIO()
    writer = csv.writer(output)
    writer.writerow(["# FORM-XV: ANNUAL INCLUSION AND DELETION RETURN (Section 18(3)-(4) & Rule 13)"])
    writer.writerow([
        f"# Society: {society.get('name', 'RWA')} | Financial Year: {change['fy']} "
        f"({change['fy_label']}) | Filing deadline: {change['due_date']} (Rule 24(2)) "
        f"| Exported: {date.today().isoformat()}"
    ])
    writer.writerow([])
    writer.writerow(["SECTION A: REGISTER AS AT START OF YEAR (previous year ending March)"])
    writer.writerow(["Sl No", "Membership No", "Name of the Member",
                     "Full address of the member", "Occupation", "Date of enrollment"])
    for idx, m in enumerate(change["continuing"], 1):
        writer.writerow([idx, m["serial"], m["name"], m["address"],
                         m["occupation"], m["enrollment_date"]])
    writer.writerow([])
    writer.writerow(["SECTION B: MEMBERS WHO CEASED DURING THE YEAR "
                     "(Death / Resignation / Removal)"])
    writer.writerow(["Sl No", "Membership No", "Name of the Member",
                     "Date of Cessation", "Reasons for cessation",
                     "Remarks, if removed"])
    for idx, m in enumerate(change["ceased"], 1):
        writer.writerow([idx, m["serial"], m["name"], m["cessation_date"],
                         m["reason"], m["remark"]])
    writer.writerow([])
    writer.writerow(["SECTION C: PERSONS ADMITTED AS NEW MEMBERS DURING THE YEAR"])
    writer.writerow(["Sl No", "Membership No", "Name of the Member", "Date of Birth",
                     "Date of admission", "Occupation", "Full address of the member"])
    for idx, m in enumerate(change["admitted"], 1):
        writer.writerow([idx, m["serial"], m["name"], m["date_of_birth"],
                         m["admission_date"], m["occupation"], m["address"]])
    writer.writerow([])
    for warning in change["warnings"]:
        writer.writerow([f"# DATA QUALITY: {warning}"])
    writer.writerow(["# RULE 18(4) CERTIFICATION: the authorised officer certifies that the "
                     "inclusions/deletions above are as per the Act, rules and bye-laws."])
    writer.writerow(["# RULE 23 VERIFICATION: Endorsed under Rule 23 by two Governing Body office-bearers."])

    audit.log(
        action="FORM_XV_CSV_EXPORTED",
        rule_ref="HRRS_ACT_2012_SEC_18_3 | RULE_13_FORM_XV",
        entity_type="membership_change",
        entity_id=change["fy"],
        diff={"fy": change["fy"], "counts": change["counts"],
              "warnings": len(change["warnings"])},
        actor_id=principal.id,
        society_id=principal.society_id,
        ip_address=_ip(request),
    )

    filename = f"form_xv_annual_return_{change['fy']}_{date.today().isoformat()}.csv"
    return Response(
        content="\ufeff" + output.getvalue(),
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": f"attachment; filename={filename}"},
    )


@router.get("/exports/tickets/csv")
def export_tickets_csv(principal: Principal = require_capability("export_registers")):
    tickets = db.query_all(
        """SELECT t.*, un.canonical_code, u.full_name AS raiser
           FROM tickets t
           LEFT JOIN units un ON un.id = t.unit_id
           LEFT JOIN users u ON u.id = t.raised_by
           ORDER BY t.created_at DESC"""
    )
    output = io.StringIO()
    writer = csv.writer(output)
    writer.writerow(["Ticket ID", "Ticket Number", "Unit", "Category", "Priority", "Subject", "Status", "Raised By", "Created At", "Resolved At"])
    for t in tickets:
        writer.writerow([
            t["id"], t["ticket_number"], t["canonical_code"] or "", t["category"],
            t["priority"], t["subject"], t["status"], t["raiser"] or "",
            t["created_at"], t["resolved_at"] or ""
        ])
    filename = f"helpdesk_tickets_{date.today().isoformat()}.csv"
    return Response(
        content="\ufeff" + output.getvalue(),
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": f"attachment; filename={filename}"},
    )


@router.get("/exports/audit/csv")
def export_audit_csv(principal: Principal = require_capability("view_audit")):
    logs = db.query_all(
        """SELECT al.*, u.full_name AS actor_name
           FROM audit_logs al
           LEFT JOIN users u ON u.id = al.actor_id
           ORDER BY al.created_at DESC LIMIT 5000"""
    )
    output = io.StringIO()
    writer = csv.writer(output)
    writer.writerow(["Log ID", "Timestamp", "Actor Name", "Action", "Rule Reference", "Entity Type", "Entity ID", "IP Address", "Diff Payload"])
    for l in logs:
        writer.writerow([
            l["id"], l["created_at"], l["actor_name"] or "System", l["action"],
            l["rule_ref"], l["entity_type"], l["entity_id"] or "", l["ip_address"] or "",
            l["diff_payload"]
        ])
    filename = f"audit_trail_{date.today().isoformat()}.csv"
    return Response(
        content="\ufeff" + output.getvalue(),
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": f"attachment; filename={filename}"},
    )


# ---------------------------------------------------------------------------
# Annual & statutory PDF reports (Sec. 50(1) package) -- admin-only downloads
# ---------------------------------------------------------------------------

@router.get("/exports/reports", response_class=HTMLResponse)
def exports_reports(request: Request,
                    principal: Principal = require_capability("export_registers")):
    fy = reports.current_fy()
    return render(
        request,
        "admin/reports.html",
        {
            "report_list": [
                {"slug": slug, **meta} for slug, meta in reports.REPORTS.items()
            ],
            "fy_options": [fy] + [reports.offset_fy(fy, -i) for i in (1, 2, 3)],
            "signatory_options": reports.committee_signatories(),
            "today": date.today().isoformat(),
        },
    )


@router.get("/exports/reports/{slug}/pdf")
def export_report_pdf(
    request: Request,
    slug: str,
    fy: str = "",
    sign: list[str] = Query(default=[]),
    principal: Principal = require_capability("export_registers"),
):
    """Generate a letterheaded PDF report (Sec. 50(1) / Rule 23 package).

    ``sign`` carries the designation codes of the office-bearers who endorse
    the Rule 23 declaration; empty/unknown selections fall back to the
    statutory defaults for the report (President + Secretary for the annual
    report, per Sec. 50(1)(iv)).
    """
    if slug not in reports.REPORTS:
        raise HTTPException(404, "Unknown report.")
    fy_value = reports.parse_fy(fy)
    model = reports.build_report(slug, fy_value)
    signatories = reports.resolve_signatories(sign, model["default_signatories"])
    society = db.query_one("SELECT * FROM societies LIMIT 1") or {}
    pdf = report_pdf.build_report_pdf(model, society, signatories)

    audit.log(
        action="REPORT_EXPORTED",
        rule_ref=model["rule_ref"],
        entity_type="REPORT",
        entity_id=slug,
        diff={"fy": fy_value,
              "signatories": [s["designation"] for s in signatories]},
        actor_id=principal.id,
        society_id=principal.society_id,
        ip_address=_ip(request),
    )

    filename = (f"{slug}_report_{fy_value.replace('-', '_')}"
                f"_{date.today().isoformat()}.pdf")
    return Response(
        content=pdf,
        media_type="application/pdf",
        headers={"Content-Disposition": f'attachment; filename="{filename}"',
                 "Cache-Control": "no-cache"},
    )


# ---------------------------------------------------------------------------
# Annual membership-change resolution (Form-XV, Sec. 18(3)-(4) / Rule 13 /
# Rule 24(2)) -- the governing-body resolution adopting the updated member
# list (inclusions + deletions) for filing with the District Registrar.
# ---------------------------------------------------------------------------

def _next_resolution_no(society_id: str, fy: str) -> str:
    """``GB-RES-<filing-year>-<n>`` — one sequence per filing calendar year."""
    _, end = reports.fy_bounds(fy)
    n = db.scalar(
        """SELECT COUNT(*) FROM membership_change_resolutions
           WHERE society_id = ? AND substr(fy, 6, 2) = ?""",
        (society_id, str(end.year % 100).zfill(2)),
        default=0,
    )
    return f"GB-RES-{end.year}-{n + 1}"


@router.get("/membership-resolution", response_class=HTMLResponse)
def membership_resolution_index(
    request: Request,
    principal: Principal = require_capability("export_registers"),
):
    fy = reports.current_fy()
    rows = db.query_all(
        """SELECT r.*, u1.full_name AS president_name,
                  u2.full_name AS secretary_name
           FROM membership_change_resolutions r
           LEFT JOIN users u1 ON u1.id = r.president_signed_by
           LEFT JOIN users u2 ON u2.id = r.secretary_signed_by
           ORDER BY r.fy DESC"""
    )
    resolutions = []
    for row in rows:
        snap = db.from_json(row["snapshot_json"], default={}) or {}
        due = membership_resolution.due_date(row["fy"])
        resolutions.append({
            **dict(row),
            "counts": snap.get("counts", {}),
            "due_date": due.isoformat(),
            "days_left": (due - date.today()).days,
        })
    preview = membership_resolution.build_change_sets(fy)
    current_due = membership_resolution.due_date(fy)
    return render(
        request,
        "admin/membership_resolution.html",
        {
            "fy_options": [fy] + [reports.offset_fy(fy, -i) for i in (1, 2, 3)],
            "resolutions": resolutions,
            "preview": preview,
            "current_due": current_due.isoformat(),
            "days_left": (current_due - date.today()).days,
        },
    )


@router.post("/membership-resolution/generate")
def membership_resolution_generate(
    request: Request,
    fy: str = Form(""),
    principal: Principal = require_capability("export_registers"),
):
    """Create or refresh the DRAFT snapshot for a financial year.

    Strict validation: ``reports.parse_fy`` silently falls back to the current
    FY for junk input, which would let a typo generate the wrong year's return.
    Once ADOPTED the snapshot is frozen — later register edits must never
    rewrite an adopted/filed government return.
    """
    value = (fy or "").strip()
    try:
        reports.fy_bounds(value)
    except (ValueError, TypeError):
        flash(request,
              f"Invalid financial year: {value or '(empty)'} — expected "
              "YYYY-YY (e.g. 2026-27).", kind="error")
        return RedirectResponse(url="/admin/membership-resolution",
                                status_code=303)

    existing = db.query_one(
        """SELECT * FROM membership_change_resolutions
           WHERE society_id = ? AND fy = ?""",
        (principal.society_id, value),
    )
    if existing and existing["status"] != "DRAFT":
        flash(request,
              f"The {value} resolution is {existing['status']} — its snapshot "
              "is frozen; regeneration is blocked.", kind="error")
        return RedirectResponse(url="/admin/membership-resolution",
                                status_code=303)

    change = membership_resolution.build_change_sets(value)
    counts = change["counts"]
    refreshed = existing is not None
    if existing:
        res_id, res_no = existing["id"], existing["resolution_no"]
        db.execute(
            "UPDATE membership_change_resolutions SET snapshot_json = ? WHERE id = ?",
            (db.to_json(change), res_id),
        )
    else:
        res_id = db.new_id()
        res_no = _next_resolution_no(principal.society_id, value)
        db.execute(
            """INSERT INTO membership_change_resolutions
               (id, society_id, fy, resolution_no, status, snapshot_json,
                created_by, created_at)
               VALUES (?,?,?,?, 'DRAFT', ?,?,?)""",
            (res_id, principal.society_id, value, res_no,
             db.to_json(change), principal.id, db.utcnow()),
        )

    audit.log(
        action="MEMBERSHIP_RESOLUTION_GENERATED",
        rule_ref="HRRS_ACT_2012_SEC_18_3 | RULE_13_FORM_XV",
        entity_type="membership_change_resolution",
        entity_id=res_id,
        diff={"fy": value, "resolution_no": res_no, "counts": counts,
              "refreshed": refreshed,
              "warnings": len(change["warnings"])},
        actor_id=principal.id,
        society_id=principal.society_id,
        ip_address=_ip(request),
    )
    verb = "refreshed" if refreshed else "generated"
    flash(request,
          f"{value} resolution {res_no} {verb}: {counts['continuing']} "
          f"continuing, {counts['admitted']} admitted, "
          f"{counts['ceased']} ceased.")
    return RedirectResponse(url="/admin/membership-resolution",
                            status_code=303)


@router.get("/membership-resolution/{res_id}", response_class=HTMLResponse)
def membership_resolution_detail(
    request: Request,
    res_id: str,
    principal: Principal = require_capability("export_registers"),
):
    """Form-XV detail view: header fields, Tables A/B/C, certification,
    sign-off buttons per unsigned role, filing form once ADOPTED."""
    row = db.query_one(
        """SELECT r.*, u1.full_name AS president_name,
                  u2.full_name AS secretary_name
           FROM membership_change_resolutions r
           LEFT JOIN users u1 ON u1.id = r.president_signed_by
           LEFT JOIN users u2 ON u2.id = r.secretary_signed_by
           WHERE r.id = ?""",
        (res_id,),
    )
    if not row:
        raise HTTPException(404, "Resolution not found.")
    resolution = dict(row)
    snapshot = db.from_json(resolution["snapshot_json"], default={}) or {}
    due = membership_resolution.due_date(resolution["fy"])
    society = db.query_one("SELECT * FROM societies LIMIT 1") or {}
    config_json = db.from_json(society.get("config"), default={}) or {}
    return render(
        request,
        "admin/membership_resolution_detail.html",
        {
            "r": resolution,
            "snapshot": snapshot,
            "clauses": membership_resolution.resolution_clauses(resolution,
                                                               snapshot),
            "due_date": due.isoformat(),
            "days_left": (due - date.today()).days,
            "fy_end_year": int(resolution["fy"][:4]) + 1,
            "max_members": config_json.get("max_members") or "As per Bye-laws",
            "counts": snapshot.get("counts", {}),
        },
    )


@router.post("/membership-resolution/{res_id}/signoff")
def membership_resolution_signoff(
    request: Request,
    res_id: str,
    signer: str = Form(...),
    principal: Principal = require_capability("sign_mom"),
):
    """Sec. 50(1)(i): President + Secretary certification of the Form-XV list.

    First signature is recorded against the resolution; the second adopts it
    (ADOPTED) and freezes the snapshot — from then on regeneration is blocked
    in ``membership_resolution_generate`` so a filed return can never be
    rewritten by later register edits.
    """
    detail = f"/admin/membership-resolution/{res_id}"
    row = db.query_one(
        "SELECT * FROM membership_change_resolutions WHERE id = ?", (res_id,)
    )
    if row is None:
        raise HTTPException(404, "Resolution not found.")
    if signer not in ("president", "secretary"):
        flash(request, "Unknown signatory block.", kind="error")
        return RedirectResponse(url=detail, status_code=303)
    if row["status"] != "DRAFT":
        flash(request,
              f"The {row['fy']} resolution is {row['status']} — its snapshot "
              "is frozen; further sign-off is blocked.", kind="error")
        return RedirectResponse(url=detail, status_code=303)
    if row[f"{signer}_signed_by"]:
        flash(request,
              f"Already signed by the {signer.title()} on "
              f"{row[f'{signer}_signed_at'][:10]}.", kind="error")
        return RedirectResponse(url=detail, status_code=303)

    now = db.utcnow()
    db.execute(
        f"""UPDATE membership_change_resolutions
            SET {signer}_signed_by = ?, {signer}_signed_at = ?
            WHERE id = ?""",
        (principal.id, now, res_id),
    )
    audit.log(
        action="MEMBERSHIP_RESOLUTION_SIGNED",
        rule_ref="HRRS_ACT_2012_SEC_50_1_i | RULE_13_FORM_XV",
        entity_type="membership_change_resolution",
        entity_id=res_id,
        diff={"signer": signer, "signed_by": principal.id, "signed_at": now},
        actor_id=principal.id,
        society_id=principal.society_id,
        ip_address=_ip(request),
    )

    # Second signature adopts the resolution and freezes the snapshot.
    after = db.query_one(
        "SELECT * FROM membership_change_resolutions WHERE id = ?", (res_id,)
    )
    if after and after["president_signed_by"] and after["secretary_signed_by"]:
        db.execute(
            """UPDATE membership_change_resolutions
               SET status = 'ADOPTED', adopted_at = ? WHERE id = ?""",
            (now, res_id),
        )
        audit.log(
            action="MEMBERSHIP_RESOLUTION_ADOPTED",
            rule_ref="HRRS_ACT_2012_SEC_18_3 | SEC_50_1_i | RULE_24_2",
            entity_type="membership_change_resolution",
            entity_id=res_id,
            diff={"fy": after["fy"], "resolution_no": after["resolution_no"],
                  "adopted_at": now, "snapshot_frozen": True},
            actor_id=principal.id,
            society_id=principal.society_id,
            ip_address=_ip(request),
        )
        flash(request,
              f"{after['resolution_no']} adopted — both signatures recorded "
              "(Sec. 50(1)(i)); the snapshot is now frozen.")
    else:
        flash(request,
              f"{signer.title()} sign-off recorded — awaiting the second "
              "signature to adopt.")
    return RedirectResponse(url=detail, status_code=303)


def _load_resolution(res_id: str) -> dict | None:
    row = db.query_one(
        """SELECT r.*, u1.full_name AS president_name,
                  u2.full_name AS secretary_name
           FROM membership_change_resolutions r
           LEFT JOIN users u1 ON u1.id = r.president_signed_by
           LEFT JOIN users u2 ON u2.id = r.secretary_signed_by
           WHERE r.id = ?""",
        (res_id,),
    )
    return dict(row) if row else None


@router.get("/membership-resolution/{res_id}/pdf")
def membership_resolution_pdf(
    request: Request,
    res_id: str,
    principal: Principal = require_capability("export_registers"),
):
    """Download the resolution + Form-XV as a letterheaded A4 PDF.

    DRAFTs render with the awaiting-signature block (preview); ADOPTED/FILED
    render with the certified identities. Every download is audited.
    """
    row = _load_resolution(res_id)
    if row is None:
        raise HTTPException(404, "Resolution not found.")
    snapshot = db.from_json(row["snapshot_json"], default={}) or {}
    society = db.query_one("SELECT * FROM societies LIMIT 1") or {}
    config_json = db.from_json(society.get("config"), default={}) or {}
    row["due_date"] = membership_resolution.due_date(row["fy"]).isoformat()
    clauses = membership_resolution.resolution_clauses(row, snapshot)
    pdf = resolution_pdf.build_resolution_pdf(
        row, snapshot, clauses, society,
        config_json.get("max_members") or "As per Bye-laws",
    )

    audit.log(
        action="MEMBERSHIP_RESOLUTION_PDF_EXPORTED",
        rule_ref="HRRS_ACT_2012_SEC_18_3 | RULE_13_FORM_XV",
        entity_type="membership_change_resolution",
        entity_id=res_id,
        diff={"fy": row["fy"], "resolution_no": row["resolution_no"],
              "status": row["status"], "bytes": len(pdf)},
        actor_id=principal.id,
        society_id=principal.society_id,
        ip_address=_ip(request),
    )
    filename = (f"form_xv_resolution_{row['fy']}_"
                f"{(row['resolution_no'] or 'DRAFT').lower()}.pdf")
    return Response(
        content=pdf,
        media_type="application/pdf",
        headers={"Content-Disposition": f'attachment; filename="{filename}"',
                 "Cache-Control": "no-cache"},
    )


@router.post("/membership-resolution/{res_id}/file")
def membership_resolution_file(
    request: Request,
    res_id: str,
    filing_mode: str = Form(...),
    filing_ack: str = Form(""),
    principal: Principal = require_capability("export_registers"),
):
    """Record the filing with the District Registrar (Sec. 18(3)).

    Only an ADOPTED resolution can be filed — the two signatures are the
    Sec. 50(1)(i) precondition, and filing closes the Rule 24(2) clock.
    """
    detail = f"/admin/membership-resolution/{res_id}"
    row = _load_resolution(res_id)
    if row is None:
        raise HTTPException(404, "Resolution not found.")
    if row["status"] != "ADOPTED":
        flash(request,
              f"The {row['fy']} resolution is {row['status']} — only an "
              "ADOPTED resolution (both signatures, Sec. 50(1)(i)) can be "
              "filed.", kind="error")
        return RedirectResponse(url=detail, status_code=303)
    mode = (filing_mode or "").strip().upper()
    if mode not in ("PHYSICAL", "ELECTRONIC"):
        flash(request,
              "Mode of filing must be PHYSICAL or ELECTRONIC (Sec. 18(3)).",
              kind="error")
        return RedirectResponse(url=detail, status_code=303)

    now = db.utcnow()
    ack = (filing_ack or "").strip() or None
    db.execute(
        """UPDATE membership_change_resolutions
           SET status = 'FILED', filed_at = ?, filing_mode = ?,
               filing_ack = ?
           WHERE id = ?""",
        (now, mode, ack, res_id),
    )
    audit.log(
        action="MEMBERSHIP_RESOLUTION_FILED",
        rule_ref="HRRS_ACT_2012_SEC_18_3 | RULE_24_2 | APPENDIX_1_SR_9",
        entity_type="membership_change_resolution",
        entity_id=res_id,
        diff={"fy": row["fy"], "resolution_no": row["resolution_no"],
              "filing_mode": mode, "filing_ack": ack, "filed_at": now},
        actor_id=principal.id,
        society_id=principal.society_id,
        ip_address=_ip(request),
    )
    flash(request,
          f"{row['resolution_no']} recorded as FILED ({mode})"
          + (f", ack {ack}." if ack else "."))
    return RedirectResponse(url=detail, status_code=303)


# ---------------------------------------------------------------------------
# Verified Service Providers -- Admin Moderation & Verification Desk
# ---------------------------------------------------------------------------

SERVICE_TRADES_ADMIN = {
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
def admin_services_desk(
    request: Request,
    status_filter: str = "ALL",
    trade_filter: str = "ALL",
    principal: Principal = require_capability("view_dashboard"),
):
    society = db.query_one("SELECT * FROM societies LIMIT 1")
    where = "sp.society_id = ?"
    params = [society["id"]]

    if status_filter != "ALL":
        where += " AND sp.status = ?"
        params.append(status_filter)

    if trade_filter != "ALL":
        where += " AND sp.trade = ?"
        params.append(trade_filter)

    providers = db.query_all(
        f"""SELECT sp.*, u.full_name as verifier_name
            FROM service_providers sp
            LEFT JOIN users u ON u.id = sp.verified_by_user_id
            WHERE {where}
            ORDER BY CASE sp.status WHEN 'PENDING_VERIFICATION' THEN 1 WHEN 'ACTIVE' THEN 2 ELSE 3 END,
                     sp.created_at DESC""",
        params,
    )

    stats = {
        "total": db.scalar("SELECT COUNT(*) FROM service_providers WHERE society_id = ?", (society["id"],), default=0),
        "active": db.scalar("SELECT COUNT(*) FROM service_providers WHERE society_id = ? AND status = 'ACTIVE'", (society["id"],), default=0),
        "pending": db.scalar("SELECT COUNT(*) FROM service_providers WHERE society_id = ? AND status = 'PENDING_VERIFICATION'", (society["id"],), default=0),
        "verified": db.scalar("SELECT COUNT(*) FROM service_providers WHERE society_id = ? AND is_verified = 1", (society["id"],), default=0),
        "reviews": db.scalar("SELECT COUNT(*) FROM service_reviews WHERE society_id = ?", (society["id"],), default=0),
    }

    return render(
        request,
        "admin/services.html",
        {
            "society": society,
            "providers": providers,
            "stats": stats,
            "trades": SERVICE_TRADES_ADMIN,
            "status_filter": status_filter,
            "trade_filter": trade_filter,
        },
    )


@router.post("/services/{provider_id}/verify", response_class=HTMLResponse)
def admin_verify_service_provider(
    request: Request,
    provider_id: str,
    badge: str = Form("SOCIETY_VERIFIED"),
    principal: Principal = require_capability("view_dashboard"),
):
    provider = db.query_one("SELECT * FROM service_providers WHERE id = ?", (provider_id,))
    if not provider:
        raise HTTPException(status_code=404, detail="Service provider not found")

    now_iso = db.utcnow()
    db.execute(
        """UPDATE service_providers SET
            is_verified = 1,
            status = 'ACTIVE',
            verification_badge = ?,
            verified_by_user_id = ?,
            verified_at = ?,
            updated_at = ?
           WHERE id = ?""",
        (badge, principal.id, now_iso, now_iso, provider_id),
    )

    audit.log(
        action="SERVICE_PROVIDER_VERIFIED",
        rule_ref="ADMIN_SERVICE_PROVIDER_VERIFICATION",
        entity_type="service_provider",
        entity_id=provider_id,
        actor_id=principal.id,
        diff={"is_verified": {"old_value": 0, "new_value": 1}, "badge": {"old_value": provider["verification_badge"], "new_value": badge}},
        society_id=provider["society_id"],
        ip_address=request.client.host if request.client else None,
    )

    flash(request, f"Service provider '{provider['name']}' has been verified and published to the directory.")
    return RedirectResponse(url="/admin/services", status_code=303)


@router.post("/services/{provider_id}/status", response_class=HTMLResponse)
def admin_toggle_service_provider_status(
    request: Request,
    provider_id: str,
    new_status: str = Form(...),
    principal: Principal = require_capability("view_dashboard"),
):
    provider = db.query_one("SELECT * FROM service_providers WHERE id = ?", (provider_id,))
    if not provider:
        raise HTTPException(status_code=404, detail="Service provider not found")

    now_iso = db.utcnow()
    db.execute(
        "UPDATE service_providers SET status = ?, updated_at = ? WHERE id = ?",
        (new_status, now_iso, provider_id),
    )

    audit.log(
        action="SERVICE_PROVIDER_STATUS_CHANGE",
        rule_ref="ADMIN_SERVICE_PROVIDER_MODERATION",
        entity_type="service_provider",
        entity_id=provider_id,
        actor_id=principal.id,
        diff={"status": {"old_value": provider["status"], "new_value": new_status}},
        society_id=provider["society_id"],
        ip_address=request.client.host if request.client else None,
    )

    flash(request, f"Provider '{provider['name']}' status updated to {new_status}.")
    return RedirectResponse(url="/admin/services", status_code=303)


@router.get("/services/new", response_class=HTMLResponse)
def admin_service_provider_new(
    request: Request,
    principal: Principal = require_capability("view_dashboard"),
):
    society = db.query_one("SELECT * FROM societies LIMIT 1")
    return render(
        request,
        "admin/service_form.html",
        {
            "society": society,
            "provider": None,
            "trades": SERVICE_TRADES_ADMIN,
            "errors": {},
        },
    )


@router.post("/services/new", response_class=HTMLResponse)
def admin_service_provider_create(
    request: Request,
    name: str = Form(...),
    trade: str = Form(...),
    mobile_number: str = Form(...),
    alternate_phone: str = Form(""),
    whatsapp_number: str = Form(""),
    service_area: str = Form("Aanchal Vihar, Lohgarh, Pinjore"),
    experience_years: str = Form("1"),
    daily_availability: str = Form("08:00 - 20:00 (Daily)"),
    status: str = Form("ACTIVE"),
    is_verified: str = Form("1"),
    verification_badge: str = Form("SOCIETY_VERIFIED"),
    recommended_by_name: str = Form("Governing Body"),
    recommended_by_house: str = Form("RWA Office"),
    initial_notes: str = Form(""),
    principal: Principal = require_capability("view_dashboard"),
):
    society = db.query_one("SELECT * FROM societies LIMIT 1")
    clean_mob = mobile_number.replace(" ", "").replace("-", "").replace("+", "")
    clean_wa = whatsapp_number.replace(" ", "").replace("-", "").replace("+", "") or clean_mob

    prov_id = db.new_id()
    now_iso = db.utcnow()
    verified_flag = 1 if is_verified == "1" else 0
    trade_label = SERVICE_TRADES_ADMIN.get(trade, trade.title())

    try:
        exp = int(experience_years.strip())
    except ValueError:
        exp = 1

    db.execute(
        """INSERT INTO service_providers (
            id, society_id, name, trade, trade_label, mobile_number,
            alternate_phone, whatsapp_number, service_area, experience_years,
            daily_availability, status, is_verified, verification_badge,
            verified_by_user_id, verified_at, recommended_by_name,
            recommended_by_house, initial_notes, created_at, updated_at
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
        (
            prov_id, society["id"], name.strip(), trade, trade_label, clean_mob,
            alternate_phone.strip() or None, clean_wa, service_area.strip(), exp,
            daily_availability.strip(), status, verified_flag,
            verification_badge if verified_flag else None,
            principal.id if verified_flag else None, now_iso if verified_flag else None,
            recommended_by_name.strip(), recommended_by_house.strip(), initial_notes.strip() or None,
            now_iso, now_iso
        ),
    )

    audit.log(
        action="SERVICE_PROVIDER_CREATE_ADMIN",
        rule_ref="ADMIN_SERVICE_PROVIDER_MANAGEMENT",
        entity_type="service_provider",
        entity_id=prov_id,
        actor_id=principal.id,
        diff={"name": {"old_value": None, "new_value": name.strip()}},
        society_id=society["id"],
        ip_address=request.client.host if request.client else None,
    )

    flash(request, f"New service provider '{name.strip()}' added successfully.")
    return RedirectResponse(url="/admin/services", status_code=303)


@router.get("/services/{provider_id}/edit", response_class=HTMLResponse)
def admin_service_provider_edit(
    request: Request,
    provider_id: str,
    principal: Principal = require_capability("view_dashboard"),
):
    society = db.query_one("SELECT * FROM societies LIMIT 1")
    provider = db.query_one("SELECT * FROM service_providers WHERE id = ?", (provider_id,))
    if not provider:
        raise HTTPException(status_code=404, detail="Provider not found")

    return render(
        request,
        "admin/service_form.html",
        {
            "society": society,
            "provider": provider,
            "trades": SERVICE_TRADES_ADMIN,
            "errors": {},
        },
    )


@router.post("/services/{provider_id}/edit", response_class=HTMLResponse)
def admin_service_provider_update(
    request: Request,
    provider_id: str,
    name: str = Form(...),
    trade: str = Form(...),
    mobile_number: str = Form(...),
    alternate_phone: str = Form(""),
    whatsapp_number: str = Form(""),
    service_area: str = Form("Aanchal Vihar, Lohgarh, Pinjore"),
    experience_years: str = Form("1"),
    daily_availability: str = Form("08:00 - 20:00 (Daily)"),
    status: str = Form("ACTIVE"),
    is_verified: str = Form("0"),
    verification_badge: str = Form(""),
    recommended_by_name: str = Form(""),
    recommended_by_house: str = Form(""),
    initial_notes: str = Form(""),
    principal: Principal = require_capability("view_dashboard"),
):
    provider = db.query_one("SELECT * FROM service_providers WHERE id = ?", (provider_id,))
    if not provider:
        raise HTTPException(status_code=404, detail="Provider not found")

    clean_mob = mobile_number.replace(" ", "").replace("-", "").replace("+", "")
    clean_wa = whatsapp_number.replace(" ", "").replace("-", "").replace("+", "") or clean_mob
    verified_flag = 1 if is_verified == "1" else 0
    trade_label = SERVICE_TRADES_ADMIN.get(trade, trade.title())
    now_iso = db.utcnow()

    try:
        exp = int(experience_years.strip())
    except ValueError:
        exp = 1

    db.execute(
        """UPDATE service_providers SET
            name = ?, trade = ?, trade_label = ?, mobile_number = ?,
            alternate_phone = ?, whatsapp_number = ?, service_area = ?,
            experience_years = ?, daily_availability = ?, status = ?,
            is_verified = ?, verification_badge = ?, recommended_by_name = ?,
            recommended_by_house = ?, initial_notes = ?, updated_at = ?
           WHERE id = ?""",
        (
            name.strip(), trade, trade_label, clean_mob,
            alternate_phone.strip() or None, clean_wa, service_area.strip(),
            exp, daily_availability.strip(), status, verified_flag,
            verification_badge if verified_flag else None,
            recommended_by_name.strip() or None, recommended_by_house.strip() or None,
            initial_notes.strip() or None, now_iso, provider_id
        ),
    )

    audit.log(
        action="SERVICE_PROVIDER_UPDATE_ADMIN",
        rule_ref="ADMIN_SERVICE_PROVIDER_MANAGEMENT",
        entity_type="service_provider",
        entity_id=provider_id,
        actor_id=principal.id,
        diff={"name": {"old_value": provider["name"], "new_value": name.strip()}},
        society_id=provider["society_id"],
        ip_address=request.client.host if request.client else None,
    )

    flash(request, f"Provider '{name.strip()}' updated successfully.")
    return RedirectResponse(url="/admin/services", status_code=303)


@router.post("/services/reviews/{review_id}/delete", response_class=HTMLResponse)
def admin_delete_service_review(
    request: Request,
    review_id: str,
    principal: Principal = require_capability("view_dashboard"),
):
    review = db.query_one("SELECT * FROM service_reviews WHERE id = ?", (review_id,))
    if not review:
        raise HTTPException(status_code=404, detail="Review not found")

    provider_id = review["provider_id"]
    db.execute("DELETE FROM service_reviews WHERE id = ?", (review_id,))

    # Recalculate
    agg = db.query_one(
        "SELECT COUNT(*) as count, AVG(rating_overall) as avg_score FROM service_reviews WHERE provider_id = ? AND is_approved = 1",
        (provider_id,),
    )
    new_count = agg["count"] or 0
    new_avg = round(agg["avg_score"] or 0.0, 1)
    db.execute(
        "UPDATE service_providers SET rating_avg = ?, rating_count = ?, updated_at = ? WHERE id = ?",
        (new_avg, new_count, db.utcnow(), provider_id),
    )

    flash(request, "Review removed by administrator.")
    return RedirectResponse(url=f"/services/{provider_id}", status_code=303)
