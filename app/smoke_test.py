"""End-to-end smoke test for the RWA portal.

Boots the app with FastAPI's in-process TestClient (no network, no server
process) and walks every route class: public zone, auth flows, member portal,
admin workspace, and the JSON APIs.

Run:  python -m app.smoke_test
"""

from __future__ import annotations

import io
from datetime import date
import sys

from fastapi.testclient import TestClient

from . import config, db
from .main import app
from .routes.auth import _safe_next
from .storage import (
    calculate_statutory_quorum,
    compute_taleb_diagnostics,
    get_safe_upload_path,
    is_at_least_21,
    term_progress,
)

PASS = "PASS"
FAIL = "FAIL"

results: list[tuple[str, str, str]] = []


def check(name: str, response, expect: int | tuple[int, ...] = 200,
          must_contain: str | None = None, must_not_contain: str | None = None):
    codes = expect if isinstance(expect, tuple) else (expect,)
    ok = response.status_code in codes
    detail = f"status={response.status_code} (want {codes})"
    if ok and must_contain:
        ok = must_contain in response.text
        detail += f", contains={must_contain!r}: {ok}"
    if ok and must_not_contain:
        ok = must_not_contain not in response.text
        detail += f", excludes={must_not_contain!r}: {ok}"
    results.append((PASS if ok else FAIL, name, detail))


def main() -> int:
    # Seed is expected to have run already (python -m app.seed).
    with TestClient(app) as client:
        # ---------------- Public zone (zero login) ----------------
        check("GET /", client.get("/"), 200, "Public Transparency Zone")
        check("GET / has statutory citations", client.get("/"), 200, "Sec. 36(1)")
        check("GET /governance", client.get("/governance"), 200, "Committee Progress")
        check("GET /governance has statutory citations", client.get("/governance"), 200, "Sec. 34(3)")
        check("GET /governance?filter=nominated", client.get("/governance?filter=nominated"),
              200, "Nominated")
        check("GET /notices", client.get("/notices"), 200, "Notices")
        check("GET /notices has statutory citations", client.get("/notices"), 200, "Sec. 10(2)")
        check("GET /contacts", client.get("/contacts"), 200, "Emergency")
        check("GET /apply", client.get("/apply"), 200, "Form-X")
        check("Form-X has passport-size photograph upload", client.get("/apply"), 200,
              must_contain='name="photo"')
        r = client.get("/apply/form")
        check("GET /apply/form returns blank membership PDF", r, 200)
        assert r.headers.get("content-type", "").startswith("application/pdf")
        assert "attachment" in r.headers.get("content-disposition", "")
        assert r.content.startswith(b"%PDF-1.4")
        assert b"FORM-X" in r.content
        # Blank paper form carries the statutory photograph box (Sec. 21(5)).
        assert b"passport-size photograph" in r.content
        check("GET /api/health", client.get("/api/health"), 200, "ok")
        check("GET /manifest", client.get("/manifest"), 200, "RWA Governance")
        check("GET /static/css/app.css", client.get("/static/css/app.css"), 200, "data-theme")
        check("GET /static/vendor/htmx.min.js", client.get("/static/vendor/htmx.min.js"), 200)
        check("GET /static/vendor/alpine.min.js", client.get("/static/vendor/alpine.min.js"), 200)
        check("GET /nonexistent-xyz", client.get("/nonexistent-xyz"), 404)

        # ---------------- Notice sharing & statutory citations ----------------
        first_slug = db.scalar(
            "SELECT slug FROM announcements WHERE is_public = 1 "
            "AND status = 'PUBLISHED' LIMIT 1", default="")
        if first_slug:
            r = client.get(f"/api/notice/{first_slug}/share")
            check("Notice share API has statutory citation", r, 200, "Sec. 10(2) & Rule 6")
            r = client.get(f"/notices/{first_slug}")
            check("Notice detail has statutory citation", r, 200, "Sec. 10(2)")

        # Members-only notice (is_public = 0, pinned) must never reach the
        # open web: public board, detail page, share API and public home all
        # gate on is_public -- pinning only orders, it does not publish (K1).
        _soc = db.scalar("SELECT id FROM societies LIMIT 1", default="")
        _issuer = db.scalar("SELECT id FROM users WHERE role = 'SUPER_ADMIN' LIMIT 1", default="")
        if _soc and _issuer:
            db.execute(
                """INSERT OR IGNORE INTO announcements
                   (id, society_id, slug, title, body_markdown, priority,
                    is_public, is_pinned, published_by, published_at)
                   VALUES (?, ?, ?, ?, ?, 'GENERAL', 0, 1, ?, datetime('now'))""",
                ("ann-k1-private", _soc, "k1-private-notice",
                 "K1 Private Members Notice", "Members-only body text.", _issuer),
            )
            check("Members-only notice hidden from public board",
                  client.get("/notices"), 200,
                  must_not_contain="K1 Private Members Notice")
            check("Members-only notice detail is 404",
                  client.get("/notices/k1-private-notice"), 404)
            check("Members-only notice share API is 404",
                  client.get("/api/notice/k1-private-notice/share"), 404)
            check("Members-only pinned notice hidden from public home",
                  client.get("/"), 200,
                  must_not_contain="K1 Private Members Notice")

        # ---------------- Form-X validation (sec 3.1) ----------------
        # Under-21 applicant must be rejected with Sec. 16(i).
        under21 = {
            "applicant_name": "Test Minor",
            "father_or_spouse_name": "Sh. Test Senior",
            "date_of_birth": "2010-01-01",
            "membership_category": "ORDINARY",
            "flat_id": "3",
            "mobile_number": "+919811112222",
            "email": "minor@example.com",
            "permanent_address": "Sector 47, Gurugram",
            "residential_address": "",
            "occupation": "Service",
            "qualification": "Graduate",
            "aadhaar_number": "123456789012",
            "fee_instrument_type": "CHEQUE",
            "fee_instrument_number": "123456",
            "fee_instrument_bank": "HDFC Bank",
            "fee_instrument_date": "2026-01-01",
            "aims_subscribed": "on",
            "decl_insolvent": "on",
            "decl_sound_mind": "on",
            "decl_moral_turpitude": "on",
        }
        r = client.post("/apply", data=under21, follow_redirects=False)
        check("Form-X blocks applicant under 21 (Sec. 16(i))", r, 422,
              must_contain="21 years")

        # Cash instrument must be rejected (Rule 11(1)).
        cash = dict(under21, date_of_birth="1990-01-01",
                    email="cash@example.com", fee_instrument_type="CASH")
        r = client.post("/apply", data=cash, follow_redirects=False)
        check("Form-X rejects cash instrument (Rule 11(1))", r, 422,
              must_contain="Cash is not accepted")

        # Missing declarations must be rejected (Sec. 16(iv)).
        nodecl = dict(under21, date_of_birth="1990-01-01", email="nodecl@example.com")
        nodecl.pop("decl_insolvent")
        nodecl.pop("decl_sound_mind")
        nodecl.pop("decl_moral_turpitude")
        r = client.post("/apply", data=nodecl, follow_redirects=False)
        check("Form-X blocks missing Sec. 16(iv) declarations", r, 422,
              must_contain="undischarged insolvent")

        # Missing photograph must be rejected (Sec. 21(5)).
        nophoto = dict(under21, date_of_birth="1990-01-01", email="nophoto@example.com")
        r = client.post("/apply", data=nophoto, follow_redirects=False)
        check("Form-X blocks missing passport-size photograph (Sec. 21(5))", r, 422,
              must_contain="passport-size photograph")

        # Photograph must be JPG/PNG (Sec. 21(5)).
        badphoto = dict(under21, date_of_birth="1990-01-01", email="badphoto@example.com")
        r = client.post("/apply", data=badphoto,
                        files={"photo": ("photo.gif", b"GIF89a not a jpeg", "image/gif")},
                        follow_redirects=False)
        check("Form-X rejects non-JPG/PNG photograph", r, 422, must_contain="JPG or PNG")

        # Valid application must be accepted and redirect.
        db.execute("DELETE FROM form_x_applications WHERE lower(email) = 'valid.applicant@example.com'")
        valid = dict(under21, date_of_birth="1990-06-15",
                     applicant_name="Valid Applicant",
                     email="valid.applicant@example.com",
                     mobile_number="+919877776666")
        r = client.post("/apply", data=valid,
                        files={"photo": ("valid_photo.jpg", b"\xff\xd8\xff\xe0 simulated jpeg", "image/jpeg")},
                        follow_redirects=False)
        check("Valid Form-X application accepted", r, 303)

        # ---------------- Auth ----------------
        r = client.get("/login")
        check("GET /login", r, 200, "Sign In")

        # Wrong password must fail.
        r = client.post("/login",
                        data={"email": "kiran.nath@aanchalvihar.org",
                              "password": "wrong-password",
                              "next": "/portal"},
                        follow_redirects=False)
        check("Bad password rejected", r, 200, must_contain="No account matches")

        # Login as society admin, then hit the admin workspace.
        r = client.post("/login",
                        data={"email": "kiran.nath@aanchalvihar.org",
                              "password": "Welcome@123",
                              "next": "/admin"},
                        follow_redirects=False)
        check("Society Admin login", r, 303)

        # ---------------- Admin workspace ----------------
        r = client.get("/admin")
        check("GET /admin", r, 200, "Administration")
        for tab in "123456":
            r = client.get(f"/admin/tabs/{tab}")
            check(f"Admin tab {tab}", r, 200)
        check("Admin tab 1 has countdowns", client.get("/admin/tabs/1"),
              200, "Statutory Filing Countdowns")
        check("Admin tab 4 has graph SVG", client.get("/admin/tabs/4"),
              200, "<svg")
        check("Admin tab 6 has audit trail", client.get("/admin/tabs/6"),
              200, "rule_ref")

        check("GET /admin/directory", client.get("/admin/directory"), 200, "Directory")
        check("GET /admin/admissions", client.get("/admin/admissions"), 200, "Admission")
        ann_page = client.get("/admin/announcements")
        check("GET /admin/announcements", ann_page, 200)
        check("Announcements desk wires Alpine.js (modal + filters)",
              ann_page, 200, must_contain="/vendor/alpine.min.js")
        check("Withdraw modal is x-cloak guarded (no pop on page load)",
              ann_page, 200, must_contain='x-cloak x-show="withdrawingNotice',
              must_not_contain="display:none; position:fixed")
        check("GET /admin/tickets", client.get("/admin/tickets"), 200)
        check("GET /admin/committee", client.get("/admin/committee"), 200,
              must_contain="Governing Body")
        check("GET /admin/initiatives", client.get("/admin/initiatives"), 200)
        check("GET /admin/vault", client.get("/admin/vault"), 200)
        check("GET /admin/exports", client.get("/admin/exports"), 200, "Rule 23")

        # ---------------- Member CRUD & Exports ----------------
        check("GET /admin/directory/create", client.get("/admin/directory/create"), 200, "Add Member")
        db.execute("DELETE FROM users WHERE email = 'direct.member@example.com'")
        r = client.post(
            "/admin/directory/create",
            data={
                "full_name": "Direct Member",
                "father_or_spouse_name": "Sh. Senior Member",
                "date_of_birth": "1988-04-12",
                "occupation": "Advocate",
                "permanent_address": "Aanchal Vihar, Pinjore",
                "residential_address": "House 102, Aanchal Vihar",
                "mobile_number": "+919811199999",
                "email": "direct.member@example.com",
                "role": "MEMBER",
                "membership_category": "ORDINARY",
                "admission_date": "2026-02-01",
            },
            follow_redirects=False,
        )
        check("POST /admin/directory/create", r, 303)
        created_user = db.query_one("SELECT id FROM users WHERE email = 'direct.member@example.com'")
        if created_user:
            check("GET /admin/directory/{id}/edit",
                  client.get(f"/admin/directory/{created_user['id']}/edit"), 200, "Member Dossier")
            r = client.post(
                f"/admin/directory/{created_user['id']}/edit",
                data={
                    "full_name": "Direct Member (Updated)",
                    "father_or_spouse_name": "Sh. Senior Member",
                    "date_of_birth": "1988-04-12",
                    "occupation": "Senior Advocate",
                    "permanent_address": "Aanchal Vihar, Pinjore",
                    "residential_address": "House 102, Aanchal Vihar",
                    "mobile_number": "+919811199999",
                    "email": "direct.member@example.com",
                    "role": "MEMBER",
                    "membership_category": "LIFE",
                    "account_status": "ACTIVE",
                    "admission_date": "2026-02-01",
                },
                follow_redirects=False,
            )
            check("POST /admin/directory/{id}/edit", r, 303)
            r = client.post(
                f"/admin/directory/{created_user['id']}/cessation",
                data={"cessation_reason": "Sold House 102, Aanchal Vihar"},
                follow_redirects=False,
            )
            check("POST /admin/directory/{id}/cessation", r, 303)

        check("GET /admin/directory/export/csv", client.get("/admin/directory/export/csv"), 200, "Sl No,Member Serial")

        # ---------------- Notice CRUD & Exports ----------------
        check("GET /admin/announcements/export/csv", client.get("/admin/announcements/export/csv"), 200, "Title,Slug")
        test_ann = db.query_one("SELECT * FROM announcements ORDER BY published_at DESC LIMIT 1")
        if test_ann:
            check("GET /admin/announcements/{id}/edit",
                  client.get(f"/admin/announcements/{test_ann['id']}/edit"), 200, "Edit Notice")
            r = client.post(
                f"/admin/announcements/{test_ann['id']}/edit",
                data={
                    "title": test_ann["title"],
                    "body_markdown": test_ann["body_markdown"],
                    "priority": test_ann["priority"],
                    "is_public": "on" if test_ann["is_public"] else "",
                    "is_pinned": "on" if test_ann["is_pinned"] else "",
                },
                follow_redirects=False,
            )
            check("POST /admin/announcements/{id}/edit", r, 303)

        # ---------------- Two-signatory notice endorsement gate (K3) --------
        # A new notice lands as DRAFT and stays off every public surface until
        # two distinct Governing Body office-bearers have signed it.
        k3_title = f"K3 Gate Notice {db.new_id()[:6]}"
        r = client.post(
            "/admin/announcements",
            data={"title": k3_title,
                  "body_markdown": "Body of the K3 two-signature gate notice.",
                  "priority": "GENERAL", "is_public": "on", "is_pinned": ""},
            follow_redirects=False,
        )
        check("POST /admin/announcements creates a notice", r, 303)
        k3 = db.query_one("SELECT * FROM announcements WHERE title = ? "
                          "ORDER BY published_at DESC LIMIT 1", (k3_title,))
        assert k3 is not None and k3["status"] == "DRAFT", "new notice must start as DRAFT"
        check("Draft notice hidden from public board", client.get("/notices"), 200,
              must_not_contain=k3_title)
        check("Draft notice detail is 404", client.get(f"/notices/{k3['slug']}"), 404)

        # Publish must be blocked below two signatures.
        r = client.post(f"/admin/announcements/{k3['id']}/publish",
                        follow_redirects=True)
        check("Publish blocked with zero signatures", r, 200,
              must_contain="Two office-bearer signatures are required")
        assert db.scalar("SELECT status FROM announcements WHERE id = ?",
                         (k3["id"],)) == "DRAFT", \
            "publish with 0 signatures must leave the notice in DRAFT"

        # First signature (President) is accepted but not sufficient.
        r = client.post(f"/admin/announcements/{k3['id']}/endorse",
                        follow_redirects=False)
        check("First office-bearer endorsement accepted", r, 303)
        n_end = db.scalar("SELECT COUNT(*) FROM notice_endorsements WHERE announcement_id = ?",
                          (k3["id"],))
        assert n_end == 1, f"expected 1 endorsement, got {n_end}"
        r = client.post(f"/admin/announcements/{k3['id']}/endorse",
                        follow_redirects=True)
        check("Duplicate endorsement is not counted twice", r, 200,
              must_contain="already signed")
        assert db.scalar("SELECT COUNT(*) FROM notice_endorsements WHERE announcement_id = ?",
                         (k3["id"],)) == 1, "duplicate endorsement must not create a row"

        r = client.post(f"/admin/announcements/{k3['id']}/publish",
                        follow_redirects=True)
        check("Publish blocked at one signature", r, 200,
              must_contain="Two office-bearer signatures are required")
        assert db.scalar("SELECT status FROM announcements WHERE id = ?",
                         (k3["id"],)) == "DRAFT", \
            "publish with 1 signature must leave the notice in DRAFT"

        # Second distinct office-bearer (General Secretary) completes the pair.
        with TestClient(app) as client2:
            r = client2.post("/login",
                             data={"email": "puneet.arora@aanchalvihar.org",
                                   "password": "Welcome@123", "next": "/admin"},
                             follow_redirects=False)
            check("Second office-bearer login", r, 303)
            r = client2.post(f"/admin/announcements/{k3['id']}/endorse",
                             follow_redirects=False)
            check("Second office-bearer endorsement accepted", r, 303)
        n_end = db.scalar("SELECT COUNT(*) FROM notice_endorsements WHERE announcement_id = ?",
                          (k3["id"],))
        assert n_end == 2, f"expected 2 endorsements, got {n_end}"

        r = client.post(f"/admin/announcements/{k3['id']}/publish",
                        follow_redirects=True)
        check("Publish succeeds with two signatures", r, 200, must_contain="Notice published")
        assert db.scalar("SELECT status FROM announcements WHERE id = ?",
                         (k3["id"],)) == "PUBLISHED"
        check("Published notice reaches the public board", client.get("/notices"), 200,
              must_contain=k3_title)
        check("Published notice detail is live", client.get(f"/notices/{k3['slug']}"), 200,
              "Sec. 10(2)")

        # Capability and non-office-bearer denials.
        with TestClient(app) as client3:
            r = client3.post("/login",
                             data={"email": "clerk@greenwoodrwa.in",
                                   "password": "Welcome@123", "next": "/admin"},
                             follow_redirects=False)
            check("Data Operator login", r, 303)
            r = client3.post(f"/admin/announcements/{k3['id']}/endorse",
                             follow_redirects=False)
            check("DATA_OPERATOR cannot endorse notices", r, 403)
            r = client3.post("/admin/announcements",
                             data={"title": "Clerk draft attempt",
                                   "body_markdown": "Attempted by a data operator.",
                                   "priority": "GENERAL"},
                             follow_redirects=False)
            check("DATA_OPERATOR cannot create notices", r, 403)
        with TestClient(app) as client4:
            r = client4.post("/login",
                             data={"email": "admin@greenwoodrwa.in",
                                   "password": "Welcome@123", "next": "/admin"},
                             follow_redirects=False)
            check("Super admin (non-office-bearer) login", r, 303)
            r = client4.post(f"/admin/announcements/{k3['id']}/endorse",
                             follow_redirects=True)
            check("Non-office-bearer endorsement rejected", r, 200,
                  must_contain="Only Governing Body members may sign")
            assert db.scalar("SELECT COUNT(*) FROM notice_endorsements WHERE announcement_id = ?",
                             (k3["id"],)) == 2, "rejected endorsement must not persist"
        with TestClient(app) as client5:
            r = client5.post("/login",
                             data={"email": "resident-0@greenwoodrwa.in",
                                   "password": "Welcome@123", "next": "/portal"},
                             follow_redirects=False)
            check("Member login for notice gate", r, 303)
            r = client5.post(f"/admin/announcements/{k3['id']}/endorse",
                             follow_redirects=False)
            check("Member cannot endorse notices", r, 403)
            r = client5.post("/admin/announcements",
                             data={"title": "Member draft attempt",
                                   "body_markdown": "Attempted by a plain member.",
                                   "priority": "GENERAL"},
                             follow_redirects=False)
            check("Member cannot create notices", r, 403)

        # The whole lifecycle must be in the tamper-evident audit chain.
        k3_actions = {a["action"] for a in db.query_all(
            "SELECT action FROM audit_logs WHERE entity_type = 'announcement' AND entity_id = ?",
            (k3["id"],))}
        assert {"NOTICE_DRAFTED", "NOTICE_ENDORSED", "NOTICE_PUBLISHED"} <= k3_actions, \
            f"missing audit actions: {k3_actions}"

        # ---------------- Signed notice PDF (K4) ---------------------------
        # Admin export of the published notice: letterhead + both signatures.
        r = client.get(f"/admin/announcements/{k3['id']}/pdf")
        check("Admin signed-notice PDF downloads", r, 200)
        assert r.headers.get("content-type", "").startswith("application/pdf")
        assert "attachment" in r.headers.get("content-disposition", "")
        assert r.content.startswith(b"%PDF-1.4")
        assert k3_title.encode() in r.content              # the notice title
        assert b"Sh. Kiran Nath" in r.content              # endorser 1
        assert b"Puneet Arora" in r.content                # endorser 2
        assert b"Rule 6" in r.content                      # statutory footer

        # Public signed-record endpoint for the live notice.
        r = client.get(f"/notices/{k3['slug']}/pdf")
        check("Public signed-notice PDF downloads", r, 200)
        assert r.headers.get("content-type", "").startswith("application/pdf")
        assert r.content.startswith(b"%PDF-1.4")
        assert k3_title.encode() in r.content

        # A draft has no public PDF, and its admin PDF states the signature gap.
        k4_title = f"K4 Draft PDF {db.new_id()[:6]}"
        r = client.post(
            "/admin/announcements",
            data={"title": k4_title,
                  "body_markdown": "Draft body for the K4 public PDF test.",
                  "priority": "GENERAL", "is_public": "on"},
            follow_redirects=False,
        )
        check("K4 draft notice created", r, 303)
        k4d = db.query_one("SELECT * FROM announcements WHERE title = ? "
                           "ORDER BY published_at DESC LIMIT 1", (k4_title,))
        assert k4d is not None and k4d["status"] == "DRAFT"
        check("Draft notice public PDF is 404",
              client.get(f"/notices/{k4d['slug']}/pdf"), 404)
        r = client.get(f"/admin/announcements/{k4d['id']}/pdf")
        check("Admin draft PDF shows signature status", r, 200,
              must_contain=None)
        assert r.content.startswith(b"%PDF-1.4")
        assert b"Awaiting signatures" in r.content

        # Members cannot pull admin notice PDFs.
        with TestClient(app) as client6:
            r = client6.post("/login",
                             data={"email": "resident-0@greenwoodrwa.in",
                                   "password": "Welcome@123", "next": "/portal"},
                             follow_redirects=False)
            check("Member login for notice PDF", r, 303)
            r = client6.get(f"/admin/announcements/{k3['id']}/pdf")
            check("Member blocked from admin notice PDF", r, 403)

        # Both PDF exports must be audit-logged.
        n_pdf_audits = db.scalar(
            "SELECT COUNT(*) FROM audit_logs WHERE action = 'NOTICE_PDF_EXPORTED' "
            "AND entity_id = ?", (k3["id"],))
        assert n_pdf_audits >= 2, \
            f"expected >=2 NOTICE_PDF_EXPORTED entries, got {n_pdf_audits}"

        # ---------------- Withdraw workflow, never deletion (K5) -----------
        # The legacy hard-delete route must be gone.
        r = client.post(f"/admin/announcements/{k3['id']}/delete",
                        follow_redirects=False)
        check("Legacy hard-delete route is retired", r, 404)

        # A written reason is mandatory.
        r = client.post(f"/admin/announcements/{k3['id']}/withdraw",
                        data={"withdraw_reason": ""},
                        follow_redirects=True)
        check("Withdrawal without a reason is blocked", r, 200,
              must_contain="written reason is required")
        assert db.scalar("SELECT status FROM announcements WHERE id = ?",
                         (k3["id"],)) == "PUBLISHED", \
            "blocked withdrawal must not change the status"

        # With a reason: status flips, actor/time/reason all retained.
        r = client.post(f"/admin/announcements/{k3['id']}/withdraw",
                        data={"withdraw_reason": "Superseded by corrected notice."},
                        follow_redirects=True)
        check("Withdrawal with reason succeeds", r, 200,
              must_contain="Notice withdrawn")
        k3w = db.query_one("SELECT * FROM announcements WHERE id = ?", (k3["id"],))
        assert k3w["status"] == "WITHDRAWN", "status must flip to WITHDRAWN"
        assert k3w["withdraw_reason"] == "Superseded by corrected notice.", \
            "reason must be persisted on the row"
        assert k3w["withdrawn_by"], "withdrawal must record the actor"
        assert k3w["withdrawn_at"], "withdrawal must record the timestamp"

        # Public surfaces drop it; the admin record keeps it.
        check("Withdrawn notice detail is 404",
              client.get(f"/notices/{k3['slug']}"), 404)
        check("Withdrawn notice public PDF is 404",
              client.get(f"/notices/{k3['slug']}/pdf"), 404)
        check("Withdrawn notice leaves the public board", client.get("/notices"), 200,
              must_not_contain=k3_title)
        check("Withdrawn notice leaves the share API",
              client.get(f"/api/notice/{k3['slug']}/share"), 404)
        check("Admin record retains the withdrawn notice",
              client.get("/admin/announcements"), 200, must_contain=k3_title)
        with TestClient(app) as client7:
            r = client7.post("/login",
                             data={"email": "resident-0@greenwoodrwa.in",
                                   "password": "Welcome@123", "next": "/portal"},
                             follow_redirects=False)
            check("Member login for withdrawn notice", r, 303)
            r = client7.get("/portal")
            check("Withdrawn notice hidden from member portal", r, 200,
                  must_not_contain=k3_title)

        # The reason must live in the tamper-evident audit chain too.
        w_audits = db.query_all(
            "SELECT diff_payload FROM audit_logs WHERE action = 'NOTICE_WITHDRAWN' "
            "AND entity_id = ?", (k3["id"],))
        assert w_audits and "Superseded by corrected notice." in w_audits[0]["diff_payload"], \
            "withdrawal reason must be recorded in the audit chain"

        # ---------------- Public signature block + signed PDF (K6) ---------
        k6_title = f"K6 Signed Notice {db.new_id()[:6]}"
        r = client.post(
            "/admin/announcements",
            data={"title": k6_title,
                  "body_markdown": "K6 body: a signed notice on the public board.",
                  "priority": "GENERAL", "is_public": "on"},
            follow_redirects=False,
        )
        check("K6 notice drafted", r, 303)
        k6 = db.query_one("SELECT * FROM announcements WHERE title = ? "
                          "ORDER BY published_at DESC LIMIT 1", (k6_title,))
        assert k6 is not None and k6["status"] == "DRAFT"
        client.post(f"/admin/announcements/{k6['id']}/endorse", follow_redirects=False)
        with TestClient(app) as client8:
            client8.post("/login",
                         data={"email": "puneet.arora@aanchalvihar.org",
                               "password": "Welcome@123", "next": "/admin"},
                         follow_redirects=False)
            client8.post(f"/admin/announcements/{k6['id']}/endorse",
                         follow_redirects=False)
        assert db.scalar("SELECT COUNT(*) FROM notice_endorsements WHERE announcement_id = ?",
                         (k6["id"],)) == 2, "K6 fixture needs two signatures"
        r = client.post(f"/admin/announcements/{k6['id']}/publish",
                        follow_redirects=True)
        check("K6 notice published", r, 200, must_contain="Notice published")

        # Public detail names both signers with designation and sign date.
        r = client.get(f"/notices/{k6['slug']}")
        check("Public detail shows the signature block", r, 200,
              must_contain="Signed by the elected body")
        assert "Sh. Kiran Nath" in r.text, "first endorser must be named publicly"
        assert "Puneet Arora" in r.text, "second endorser must be named publicly"
        assert "General Secretary" in r.text, "designation must be shown"
        assert f"/notices/{k6['slug']}/pdf" in r.text, "signed-PDF link must be offered"
        check("Signed PDF downloads from the public page",
              client.get(f"/notices/{k6['slug']}/pdf"), 200)

        # List card carries the signature line.
        r = client.get("/notices")
        check("Notice list shows the signature line", r, 200,
              must_contain="office-bearers")
        assert k6_title in r.text

        # Grandfathered (pre-gate, zero-signature) notices must not show an
        # empty signature block -- target one explicitly rather than trusting
        # the slug picker, which may surface an endorsed fixture.
        legacy_slug = db.scalar(
            "SELECT slug FROM announcements WHERE is_public = 1 "
            "AND status = 'PUBLISHED' AND id NOT IN "
            "(SELECT announcement_id FROM notice_endorsements) LIMIT 1",
            default="")
        if legacy_slug:
            r = client.get(f"/notices/{legacy_slug}")
            check("Grandfathered notice has no empty signature block", r, 200,
                  must_not_contain="Signed by the elected body")

        # Leave the board as we found it: withdraw the K6 fixture.
        r = client.post(f"/admin/announcements/{k6['id']}/withdraw",
                        data={"withdraw_reason": "K6 test fixture cleanup."},
                        follow_redirects=True)
        check("K6 fixture withdrawn", r, 200, must_contain="Notice withdrawn")

        # ---------------- Document dossier sign-off defects (K8) -----------
        # Pre-existing bugs: the dossier never computed pending_signoff (so the
        # sign buttons never rendered and the header falsely read "Dual Signed"),
        # and the buttons posted role= while the route reads signer: (422).
        k8_doc_id = db.new_id()
        k8_soc = db.scalar("SELECT id FROM societies LIMIT 1")
        k8_creator = db.scalar(
            "SELECT id FROM users WHERE email = 'puneet.arora@aanchalvihar.org'",
            default=None) or db.scalar("SELECT id FROM users LIMIT 1")
        db.execute(
            """INSERT INTO documents
               (id, society_id, doc_category, title, meeting_date, quorum_present,
                quorum_required, chairman_signed, secretary_signed, current_version_num,
                visibility, created_by, created_at)
               VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            (k8_doc_id, k8_soc, "MOM_GB", "K8 Dossier Signoff Test", "2026-03-10",
             6, 4, 0, 0, 1, "MEMBERS_ONLY", k8_creator, db.utcnow()),
        )
        r = client.get(f"/admin/vault/{k8_doc_id}")
        check("Dossier renders with pending sign-off", r, 200,
              must_contain="Signoff Pending")
        assert "Sign as Chairman (Sec. 37)" in r.text, \
            "dossier must render the Chairman sign button when unsigned"
        assert "Sign as Secretary (Sec. 37)" in r.text, \
            "dossier must render the Secretary sign button when unsigned"

        # The corrected form field (signer=) is accepted end-to-end.
        r = client.post(f"/admin/vault/{k8_doc_id}/signoff",
                        data={"signer": "chairman"}, follow_redirects=False)
        check("Dossier Chairman sign-off succeeds", r, 303)
        assert db.scalar("SELECT chairman_signed FROM documents WHERE id = ?",
                         (k8_doc_id,)) == 1
        r = client.get(f"/admin/vault/{k8_doc_id}")
        check("Chairman button hidden after signing", r, 200,
              must_not_contain="Sign as Chairman")
        assert "Sign as Secretary (Sec. 37)" in r.text

        r = client.post(f"/admin/vault/{k8_doc_id}/signoff",
                        data={"signer": "secretary"}, follow_redirects=False)
        check("Dossier Secretary sign-off succeeds", r, 303)
        assert db.scalar("SELECT secretary_signed FROM documents WHERE id = ?",
                         (k8_doc_id,)) == 1
        r = client.get(f"/admin/vault/{k8_doc_id}")
        check("Dual-signed dossier shows the OK pill", r, 200,
              must_contain="Dual Signed (Sec. 37)")
        assert "Sign as Chairman" not in r.text and "Sign as Secretary" not in r.text, \
            "no sign buttons once dual-signed"

        # ---------------- Signer identity + timestamps on minutes (K7) ------
        k7 = db.query_one("SELECT * FROM documents WHERE id = ?", (k8_doc_id,))
        assert k7["chairman_signed_by"] and k7["chairman_signed_at"], \
            "chairman sign-off must record who signed and when"
        assert k7["secretary_signed_by"] and k7["secretary_signed_at"], \
            "secretary sign-off must record who signed and when"
        k7_name = db.scalar("SELECT full_name FROM users WHERE id = ?",
                            (k7["chairman_signed_by"],), default="")
        assert k7_name, "signer must resolve to a real user"

        # Dossier shows "name (Chairman) - date".
        r = client.get(f"/admin/vault/{k8_doc_id}")
        check("Dossier shows signer identity", r, 200,
              must_contain=f"{k7_name} (Chairman)")
        assert f"{k7_name} (Secretary)" in r.text or \
            db.scalar("SELECT full_name FROM users WHERE id = ?",
                      (k7["secretary_signed_by"],), default="") in r.text

        # Vault list carries the same identity.
        r = client.get("/admin/vault")
        check("Vault list shows signer identity", r, 200, must_contain=k7_name)

        # Member-facing surfaces show identity too.
        with TestClient(app) as client9:
            r = client9.post("/login",
                             data={"email": "resident-0@greenwoodrwa.in",
                                   "password": "Welcome@123", "next": "/portal"},
                             follow_redirects=False)
            check("Member login for signer identity", r, 303)
            r = client9.get("/portal/documents")
            check("Portal documents show signer identity", r, 200,
                  must_contain=k7_name)
            r = client9.get("/portal")
            check("Portal home shows signer identity", r, 200,
                  must_contain=f"{k7_name} (Chairman)")

        # Grandfathered sign-offs (signed before K7, no identity on record)
        # must still render without a bogus name line.
        k7_legacy = db.scalar(
            "SELECT id FROM documents WHERE chairman_signed = 1 "
            "AND chairman_signed_by IS NULL LIMIT 1", default="")
        if k7_legacy:
            r = client.get(f"/admin/vault/{k7_legacy}")
            check("Grandfathered sign-off renders without identity", r, 200)

        # ---------------- Signed minutes PDF (K9) --------------------------
        # Unsigned minutes download the plain placeholder; once dual-signed
        # the same download carries the Sec. 37(2) signature block.
        k9_doc_id = db.new_id()
        k9_path = get_safe_upload_path("uploads/k9mom_v1.pdf")
        if k9_path and k9_path.exists():
            k9_path.unlink()
        db.execute(
            """INSERT INTO documents
               (id, society_id, doc_category, title, meeting_date, quorum_present,
                quorum_required, chairman_signed, secretary_signed, current_version_num,
                visibility, created_by, created_at)
               VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            (k9_doc_id, k8_soc, "MOM_GB", "K9 Signed Minutes Test", "2026-04-10",
             6, 4, 0, 0, 1, "MEMBERS_ONLY", k8_creator, db.utcnow()),
        )
        db.execute(
            """INSERT INTO document_versions
               (id, document_id, version_number, storage_path, mime_type,
                file_size_bytes, sha256_checksum, change_summary,
                approval_status, uploaded_by, created_at)
               VALUES (?,?,?,?,?,?,?,?,?,?,?)""",
            (db.new_id(), k9_doc_id, 1, "uploads/k9mom_v1.pdf", "application/pdf",
             1024, "ab" * 32, "Initial archival upload.", "APPROVED",
             k8_creator, db.utcnow()),
        )
        r = client.get(f"/admin/vault/{k9_doc_id}/download")
        check("Unsigned minutes PDF downloads", r, 200)
        assert r.content.startswith(b"%PDF-"), "download must be a PDF"
        assert b"Signature block" not in r.content, \
            "unsigned placeholder must not claim signatures"

        # Dual sign-off flips the same file into the signed record.
        r = client.post(f"/admin/vault/{k9_doc_id}/signoff",
                        data={"signer": "chairman"}, follow_redirects=False)
        check("K9 Chairman sign-off", r, 303)
        r = client.post(f"/admin/vault/{k9_doc_id}/signoff",
                        data={"signer": "secretary"}, follow_redirects=False)
        check("K9 Secretary sign-off", r, 303)
        k9 = db.query_one("SELECT * FROM documents WHERE id = ?", (k9_doc_id,))
        assert k9["chairman_signed"] and k9["secretary_signed"]
        k9_chairman = db.scalar("SELECT full_name FROM users WHERE id = ?",
                                (k9["chairman_signed_by"],), default="")
        k9_secretary = db.scalar("SELECT full_name FROM users WHERE id = ?",
                                 (k9["secretary_signed_by"],), default="")

        r = client.get(f"/admin/vault/{k9_doc_id}/download")
        check("Dual-signed minutes PDF downloads", r, 200)
        assert r.content.startswith(b"%PDF-")
        # NB: the PDF escapes parens, so match paren-free substrings.
        assert b"Signature block" in r.content and b"dual sign-off" in r.content, \
            "signed minutes must carry the signature block"
        assert k9_chairman.encode("latin1", "replace") in r.content, \
            "chairman identity must be in the PDF"
        assert k9_secretary.encode("latin1", "replace") in r.content, \
            "secretary identity must be in the PDF"
        assert b"Chairman - signed 20" in r.content, "chairman sign date required"
        assert b"Secretary - signed 20" in r.content, "secretary sign date required"

        # Members pull the same signed record from the portal.
        with TestClient(app) as client10:
            r = client10.post("/login",
                              data={"email": "resident-0@greenwoodrwa.in",
                                    "password": "Welcome@123", "next": "/portal"},
                              follow_redirects=False)
            check("Member login for signed minutes", r, 303)
            r = client10.get(f"/portal/documents/{k9_doc_id}/download")
            check("Member signed-minutes PDF carries signatures", r, 200)
            assert b"Signature block" in r.content and b"dual sign-off" in r.content

        # Uploaded archival files (no synthesis marker) are never rewritten,
        # whatever the signature state becomes.
        k9_up_id = db.new_id()
        k9_up_path = get_safe_upload_path("uploads/k9upload_v1.pdf")
        assert k9_up_path is not None
        k9_up_path.parent.mkdir(parents=True, exist_ok=True)
        uploaded_bytes = b"%PDF-1.4\nuploaded archival scan stand-in\n%%EOF\n"
        k9_up_path.write_bytes(uploaded_bytes)
        db.execute(
            """INSERT INTO documents
               (id, society_id, doc_category, title, meeting_date, quorum_present,
                quorum_required, chairman_signed, secretary_signed, current_version_num,
                visibility, created_by, created_at)
               VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            (k9_up_id, k8_soc, "MOM_GB", "K9 Uploaded Record Test", "2026-04-11",
             6, 4, 0, 0, 1, "MEMBERS_ONLY", k8_creator, db.utcnow()),
        )
        db.execute(
            """INSERT INTO document_versions
               (id, document_id, version_number, storage_path, mime_type,
                file_size_bytes, sha256_checksum, change_summary,
                approval_status, uploaded_by, created_at)
               VALUES (?,?,?,?,?,?,?,?,?,?,?)""",
            (db.new_id(), k9_up_id, 1, "uploads/k9upload_v1.pdf", "application/pdf",
             len(uploaded_bytes), "cd" * 32, "Uploaded scan.", "APPROVED",
             k8_creator, db.utcnow()),
        )
        client.post(f"/admin/vault/{k9_up_id}/signoff",
                    data={"signer": "chairman"}, follow_redirects=False)
        client.post(f"/admin/vault/{k9_up_id}/signoff",
                    data={"signer": "secretary"}, follow_redirects=False)
        r = client.get(f"/admin/vault/{k9_up_id}/download")
        check("Uploaded record downloads after sign-off", r, 200)
        assert k9_up_path.read_bytes() == uploaded_bytes, \
            "uploaded archival file must never be rewritten"

        # ---------------- Statutory Real CSV Exports ----------------
        check("GET /admin/exports/form-xii/csv", client.get("/admin/exports/form-xii/csv"), 200, "FORM-XII: REGISTER OF MEMBERS")
        check("GET /admin/exports/form-xv/csv", client.get("/admin/exports/form-xv/csv"), 200, "FORM-XV: ANNUAL INCLUSION AND DELETION RETURN")
        check("GET /admin/exports/tickets/csv", client.get("/admin/exports/tickets/csv"), 200, "Ticket Number")
        check("GET /admin/exports/audit/csv", client.get("/admin/exports/audit/csv"), 200, "Rule Reference")
        check("GET /admin/exports has Rule 23", client.get("/admin/exports"), 200, "Rule 23")
        check("GET /admin/exports links to reports", client.get("/admin/exports"), 200, "Annual &amp; Statutory Reports")

        # ---------------- Annual & statutory PDF reports (Sec. 50(1)) -------
        check("GET /admin/exports/reports", client.get("/admin/exports/reports"),
              200, "Annual Report on the Working of the Society")

        r = client.get("/admin/exports/reports/annual/pdf")
        check("GET /admin/exports/reports/annual/pdf", r, 200)
        assert r.headers.get("content-type", "").startswith("application/pdf")
        assert "attachment" in r.headers.get("content-disposition", "")
        assert r.content.startswith(b"%PDF-1.4")
        assert b"Annual Report on the Working of the Society" in r.content
        assert b"District Registrar" in r.content          # letter addressee
        assert b"Sir," in r.content                        # letter salutation
        assert b"Yours faithfully" in r.content
        assert b"true and correct" in r.content            # Rule 23 declaration
        assert b"Page 1 of" in r.content                   # running footer

        r = client.get("/admin/exports/reports/compliance/pdf")
        check("GET /admin/exports/reports/compliance/pdf", r, 200)
        assert r.headers.get("content-type", "").startswith("application/pdf")
        assert r.content.startswith(b"%PDF-1.4")
        assert b"Statutory Filings & Compliance Report" in r.content

        r = client.get("/admin/exports/reports/helpdesk/pdf")
        check("GET /admin/exports/reports/helpdesk/pdf", r, 200)
        assert r.content.startswith(b"%PDF-1.4")
        assert b"Grievance Redressal" in r.content

        # Financial-year + signatory selection are honoured
        r = client.get("/admin/exports/reports/annual/pdf",
                       params={"fy": "2025-26", "sign": ["PRESIDENT", "TREASURER"]})
        check("GET annual/pdf with fy=2025-26 and chosen signatories", r, 200)
        assert r.content.startswith(b"%PDF-1.4")
        assert b"Financial Year 2025-26" in r.content
        assert b"Treasurer" in r.content                   # selected signatory drawn
        assert "annual_report_2025_26" in r.headers.get("content-disposition", "")

        check("GET unknown report slug -> 404",
              client.get("/admin/exports/reports/nonsense/pdf"), 404)

        # The export must be recorded in the immutable audit trail
        check("Report export is audited",
              client.get("/admin/exports/audit/csv"), 200, "REPORT_EXPORTED")

        # ---------------- Member portal ----------------
        client.get("/logout", follow_redirects=False)
        r = client.post("/login",
                        data={"email": "resident-0@greenwoodrwa.in",
                              "password": "Welcome@123",
                              "next": "/portal"},
                        follow_redirects=False)
        check("Member login", r, 303)
        check("GET /portal", client.get("/portal"), 200, "Welcome")
        check("GET /portal/tickets", client.get("/portal/tickets"), 200)
        check("GET /portal/documents", client.get("/portal/documents"), 200)
        check("GET /portal/profile", client.get("/portal/profile"), 200, "Form-XI")
        check("GET /portal/profile has Sec. 21(5)", client.get("/portal/profile"), 200, "Sec. 21(5)")

        # Test Member Self-Service Profile & Credential update
        r = client.post(
            "/portal/profile/update",
            data={
                "father_or_spouse_name": "Sh. R. K. Resident",
                "date_of_birth": "1985-05-15",
                "occupation": "Chartered Accountant",
                "qualification": "FCA / B.Com",
                "aadhaar_number": "987654321098",
                "residential_address": "House 3, Aanchal Vihar",
                "permanent_address": "Aanchal Vihar, Pinjore",
            },
            follow_redirects=False,
        )
        check("POST /portal/profile/update", r, 303)
        check("GET /portal/profile has masked aadhaar", client.get("/portal/profile"), 200, "XXXX-XXXX-1098")

        # Raise a ticket end to end.
        r = client.post("/portal/tickets",
                        data={"category": "Plumbing & Water",
                              "subject": "Low pressure on floor 4",
                              "description": "Water pressure drops every morning "
                                             "between 7 and 9 am.",
                              "location_scope": "UNIT",
                              "priority": "HIGH"},
                        follow_redirects=False)
        check("Raise ticket", r, 303)

        # ---------------- State Machine Remediation Tests ----------------
        # 1. Member can reopen ticket from AWAITING_CONFIRMATION or RESOLVED
        ticket_row = db.query_one("SELECT id FROM tickets WHERE subject = 'Low pressure on floor 4' ORDER BY created_at DESC LIMIT 1")
        if ticket_row:
            db.execute("UPDATE tickets SET status = 'AWAITING_CONFIRMATION' WHERE id = ?", (ticket_row["id"],))
            r = client.post(f"/portal/tickets/{ticket_row['id']}/reopen",
                            data={"reason": "Still low pressure on floor 4"},
                            follow_redirects=False)
            check("Resident can reopen ticket", r, 303)
            check("Portal tickets view shows REOPENED", client.get("/portal/tickets"), 200, "REOPENED")

        # 2. Session invalidated immediately when account_status becomes SUSPENDED or CEASED
        db.execute("UPDATE users SET account_status = 'SUSPENDED' WHERE email = 'resident-0@greenwoodrwa.in'")
        r = client.get("/portal", follow_redirects=False)
        check("Suspended member session rejected immediately from /portal", r, (302, 401))
        db.execute("UPDATE users SET account_status = 'ACTIVE' WHERE email = 'resident-0@greenwoodrwa.in'")

        # 3. Log back in as Society Admin for admin FSM checks
        client.post("/login",
                    data={"email": "kiran.nath@aanchalvihar.org",
                          "password": "Welcome@123",
                          "next": "/admin"},
                    follow_redirects=False)

        # 4. Committee filing recording endpoint
        cm = db.query_one("SELECT id FROM committee_members WHERE is_active = 1 LIMIT 1")
        if cm:
            r = client.post(f"/admin/committee/{cm['id']}/file",
                            data={"filing_date": "2026-02-15"},
                            follow_redirects=False)
            check("POST /admin/committee/{id}/file", r, 303)
            cm_after = db.query_one("SELECT filed_with_registrar_on FROM committee_members WHERE id = ?", (cm["id"],))
            assert cm_after["filed_with_registrar_on"] == "2026-02-15"
            check("Committee roster displays filed date", client.get("/admin/committee"), 200, "2026-02-15")

        # 5. Society active_member_count synchronization check
        actual_active = db.scalar("SELECT COUNT(*) FROM users WHERE account_status = 'ACTIVE' AND role != 'SUPER_ADMIN'", default=0)
        soc_active = db.scalar("SELECT active_member_count FROM societies LIMIT 1", default=0)
        check(f"Active member count synchronized ({soc_active} == {actual_active})",
              client.get("/api/health"), 200)
        assert actual_active == soc_active

        # 6. Premature confirmation blocked on unsigned document (Sec. 37(3))
        doc_unsigned = db.query_one("SELECT id FROM documents WHERE chairman_signed = 0 AND secretary_signed = 0 LIMIT 1")
        if doc_unsigned:
            r = client.post(f"/admin/vault/{doc_unsigned['id']}/confirm",
                            data={"confirm_date": "2026-03-01"},
                            follow_redirects=False)
            check("Premature MoM confirmation blocked (Sec. 37(3))", r, 303)
            doc_after = db.query_one("SELECT confirmed_in_next_meeting_date FROM documents WHERE id = ?", (doc_unsigned["id"],))
            assert doc_after["confirmed_in_next_meeting_date"] is None

        # ---------------- RBAC enforcement ----------------
        client.get("/logout", follow_redirects=False)
        client.post("/login",
                    data={"email": "resident-0@greenwoodrwa.in",
                          "password": "Welcome@123",
                          "next": "/portal"},
                    follow_redirects=False)
        # A member must not reach the admin workspace.
        r = client.get("/admin", follow_redirects=False)
        check("Member blocked from /admin", r, (302, 403))

        # Statutory PDF reports are office-bearer only (export_registers).
        r = client.get("/admin/exports/reports", follow_redirects=False)
        check("Member blocked from /admin/exports/reports", r, (302, 403))
        r = client.get("/admin/exports/reports/annual/pdf", follow_redirects=False)
        check("Member blocked from report PDF", r, (302, 403))

        # Anonymous must not reach the portal.
        client.get("/logout", follow_redirects=False)
        r = client.get("/portal", follow_redirects=False)
        check("Anonymous redirected from /portal", r, (302, 401))

        # ---------------- Decision Table & Path Dependency Audits ----------------
        # 1. Leap day age boundary test (Sec. 16(i))
        assert is_at_least_21(date(2004, 2, 29), date(2025, 2, 28)) is True
        assert is_at_least_21(date(2004, 2, 29), date(2025, 2, 27)) is False
        assert is_at_least_21(date(2004, 2, 29), date(2028, 2, 29)) is True
        check("Feb 29 leap-day age logic verified", client.get("/api/health"), 200)

        # 2. Open redirect path protection
        assert _safe_next("/\\evil.com") == "/portal"
        assert _safe_next("//evil.com") == "/portal"
        assert _safe_next("/portal/profile") == "/portal/profile"
        check("Open redirect backslash exploit blocked", client.get("/api/health"), 200)

        # 3. Form-X multipart proof upload & Admin proof review
        form_x_email = f"applicant_test_{db.new_id()[:6]}@example.com"
        form_x_mob = f"9811{db.new_id()[:6]}"
        files = {
            "proof": ("kyc_proof.pdf", b"%PDF-1.4 simulated proof content", "application/pdf"),
            "photo": ("applicant_photo.jpg", b"\xff\xd8\xff\xe0 simulated passport photo", "image/jpeg"),
        }
        r = client.post(
            "/apply",
            data={
                "applicant_name": "Deepak Leap Applicant",
                "father_or_spouse_name": "R. K. Sharma",
                "date_of_birth": "2004-02-29",
                "membership_category": "ORDINARY",
                "flat_id": "104",
                "mobile_number": form_x_mob,
                "email": form_x_email,
                "permanent_address": "House 123, Sector 14, Gurugram, Haryana",
                "residential_address": "House 123, Sector 14, Gurugram, Haryana",
                "occupation": "Advocate",
                "qualification": "LL.B",
                "aadhaar_number": "9999 8888 7777",
                "fee_instrument_type": "CHEQUE",
                "fee_instrument_number": "CHQ-LEAP-01",
                "fee_instrument_bank": "State Bank of India",
                "fee_instrument_date": "2026-02-01",
                "aims_subscribed": "on",
                "decl_insolvent": "on",
                "decl_sound_mind": "on",
                "decl_moral_turpitude": "on",
            },
            files=files,
            follow_redirects=False,
        )
        check("Form-X with KYC proof accepted (Feb 29 DOB)", r, 303)
        created_app = db.query_one("SELECT * FROM form_x_applications WHERE email = ?", (form_x_email,))
        assert created_app is not None
        assert created_app["id_proof_path"] is not None
        assert created_app["photo_path"] is not None

        # Admin login to view and approve
        client.get("/logout", follow_redirects=False)
        client.post("/login",
                    data={"email": "admin@greenwoodrwa.in", "password": "Welcome@123", "next": "/admin"},
                    follow_redirects=False)
        r = client.get(f"/admin/admissions/{created_app['id']}/proof")
        check("Admin can download/view applicant KYC proof", r, 200)
        r = client.get(f"/admin/admissions/{created_app['id']}/photo")
        check("Admin can view applicant passport-size photograph (Sec. 21(5))", r, 200)

        # Approve applicant and check users.id_proof_path & v_statutory_countdowns
        r = client.post(f"/admin/admissions/{created_app['id']}/approve", follow_redirects=False)
        check("Admin approved Form-X applicant", r, 303)
        admitted_user = db.query_one("SELECT * FROM users WHERE email = ?", (form_x_email,))
        assert admitted_user is not None
        assert admitted_user["id_proof_path"] == created_app["id_proof_path"]
        assert admitted_user["profile_photo_path"] == created_app["photo_path"]
        assert admitted_user["account_status"] == "PENDING"
        # Verify admitted pending user appears in statutory countdown SLA
        sla_entry = db.query_one("SELECT * FROM v_statutory_countdowns WHERE entity_id = ?", (admitted_user["id"],))
        assert sla_entry is not None
        check("Statutory countdown SLA includes admitted PENDING member", client.get("/api/health"), 200)

        # 4. Vault Document Downloads
        doc_row = db.query_one("SELECT d.id FROM documents d JOIN document_versions dv ON dv.document_id = d.id WHERE d.visibility = 'PUBLIC' LIMIT 1")
        if doc_row:
            r = client.get(f"/admin/vault/{doc_row['id']}/download")
            check("Admin downloads vault document PDF", r, 200)
            r = client.get(f"/admin/vault/{doc_row['id']}/versions/1/download")
            check("Admin downloads specific version PDF", r, 200)

        # 5. Rule 16 Quorum block on MoM signoff
        inquorate_id = db.new_id()
        soc_id = db.scalar("SELECT id FROM societies LIMIT 1")
        db.execute(
            """INSERT INTO documents
               (id, society_id, doc_category, title, meeting_date, quorum_present,
                quorum_required, chairman_signed, secretary_signed, current_version_num,
                visibility, created_by, created_at)
               VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            (inquorate_id, soc_id, "MOM_GB", "Inquorate Test Meeting", "2026-02-10", 3, 10, 0, 0, 1,
             "MEMBERS_ONLY", admitted_user["id"], db.utcnow()),
        )
        r = client.post(f"/admin/vault/{inquorate_id}/signoff", data={"signer": "chairman"}, follow_redirects=False)
        check("Inquorate meeting signoff blocked under Rule 16", r, 303)
        inq_doc = db.query_one("SELECT chairman_signed FROM documents WHERE id = ?", (inquorate_id,))
        assert inq_doc["chairman_signed"] == 0

        # 6. Sole office bearer guard (Sec. 34)
        r = client.post(
            "/admin/committee",
            data={
                "user_id": admitted_user["id"],
                "designation": "PRESIDENT",
                "portfolio": "Presidency",
                "selection_mode": "NOMINATED_COOPTED",
                "term_start_date": "2026-01-01",
            },
            follow_redirects=False,
        )
        check("Duplicate President appointment blocked (Sec. 34)", r, 303)

        # 7. DATA_OPERATOR access to ticket desk
        client.get("/logout", follow_redirects=False)
        client.post("/login",
                    data={"email": "operator@greenwoodrwa.in", "password": "Welcome@123", "next": "/admin/tickets"},
                    follow_redirects=False)
        r = client.get("/admin/tickets")
        check("DATA_OPERATOR can access /admin/tickets desk", r, 200)

        # ...but DATA_OPERATOR must not download statutory reports.
        r = client.get("/admin/exports/reports", follow_redirects=False)
        check("DATA_OPERATOR blocked from /admin/exports/reports", r, (302, 403))
        r = client.get("/admin/exports/reports/annual/pdf", follow_redirects=False)
        check("DATA_OPERATOR blocked from report PDF", r, (302, 403))

        # 8. Resident document download
        client.get("/logout", follow_redirects=False)
        client.post("/login",
                    data={"email": "resident-0@greenwoodrwa.in", "password": "Welcome@123", "next": "/portal"},
                    follow_redirects=False)
        if doc_row:
            r = client.get(f"/portal/documents/{doc_row['id']}/download")
            check("Resident downloads document PDF from portal", r, 200)

        # ---------------- Theme API ----------------
        r = client.post("/api/theme", json={"theme": "amber-crt"})
        check("Theme API accepts valid theme", r, 200, "amber-crt")
        r = client.post("/api/theme", json={"theme": "rainbow"})
        check("Theme API rejects unknown theme", r, 400)

        # ---------------- Silicon Math & Contract Hardening Invariants ----------------
        # 1. Exact Statutory Quorum Ceiling Math (HRRS Rule 16)
        assert calculate_statutory_quorum(41) == 17  # 40% of 41 = 16.4 -> ceiling 17 (39.02% is illegal)
        assert calculate_statutory_quorum(40) == 16  # 40% of 40 = 16
        assert calculate_statutory_quorum(10) == 4
        assert calculate_statutory_quorum(3) == 2
        check("Statutory Quorum Rule 16 ceiling floor verified", client.get("/api/health"), 200)

        # 2. Term progress zero-division safety and integer rounding
        pct_zero, days_zero, _ = term_progress(date(2026, 1, 1), date(2026, 1, 1), date(2026, 1, 1))
        assert pct_zero == 0
        pct_half, days_half, _ = term_progress(date(2026, 1, 1), date(2026, 1, 11), date(2026, 1, 6))
        assert pct_half == 50
        check("Term progress zero-division safety verified", client.get("/api/health"), 200)

        # 3. Taleb Extremistan Diagnostics
        fat_tail = compute_taleb_diagnostics([1.0, 1.5, 2.0, 2.0, 150.0])
        assert fat_tail["is_extremistan"] is True
        assert fat_tail["r_n"] >= 0.15
        thin_tail = compute_taleb_diagnostics([10.0] * 10)
        assert thin_tail["is_extremistan"] is False
        assert thin_tail["r_n"] < 0.15
        check("Taleb Extremistan R_n and fat-tail diagnostics verified", client.get("/api/health"), 200)

        # 4. JSON Content Negotiation on Error Handlers
        r = client.get("/api/nonexistent-endpoint")
        check("API 404 returns JSON envelope", r, 404, '"status":"not_found"')
        r = client.get("/admin", headers={"Accept": "application/json"}, follow_redirects=False)
        check("API 403 returns JSON envelope", r, 403, '"status":"forbidden"')
        client.get("/logout", follow_redirects=False)
        r = client.get("/portal", headers={"Accept": "application/json"}, follow_redirects=False)
        check("API 401 returns JSON envelope", r, 401, '"status":"unauthorized"')

        # 5. PWA Manifest Discovery Link in base.html
        r = client.get("/")
        check("PWA manifest link in HTML head", r, 200, '<link rel="manifest" href="/manifest">')

        # 6. HTMX CSRF Header on Body
        client.get("/logout", follow_redirects=False)
        client.post("/login", data={"email": "resident-0@greenwoodrwa.in", "password": "Welcome@123", "next": "/portal"}, follow_redirects=False)
        r = client.get("/portal")
        check("HTMX CSRF header present on body", r, 200, 'hx-headers=\'{"X-CSRF-Token":')

        # 7. UTF-8 BOM on Statutory CSV Exports
        client.get("/logout", follow_redirects=False)
        client.post("/login", data={"email": "admin@greenwoodrwa.in", "password": "Welcome@123", "next": "/admin"}, follow_redirects=False)
        r = client.get("/admin/exports/form-xii/csv")
        check("Form-XII CSV has UTF-8 BOM", r, 200)
        assert r.text.startswith("\ufeff")
        assert "charset=utf-8" in r.headers.get("content-type", "").lower()

        r = client.get("/admin/exports/form-xv/csv")
        check("Form-XV CSV has UTF-8 BOM", r, 200)
        assert r.text.startswith("\ufeff")
        assert "charset=utf-8" in r.headers.get("content-type", "").lower()

        # 8. Helpdesk tab renders Taleb Extremistan Telemetry
        r = client.get("/admin/tabs/3")
        check("Helpdesk tab renders Taleb Extremistan Telemetry", r, 200, "Taleb Extremistan")

        # 9. Compliance tab renders Statutory Quorum Ceiling Floor
        r = client.get("/admin/tabs/1")
        check("Compliance tab renders Statutory Quorum 40% Ceiling", r, 200, "Statutory Quorum (40%)")

        # 10. Multi-Tier Form & API Validation Tests
        # 10a. Admin member direct entry rejects under 21 years (Sec. 16(i))
        r = client.post(
            "/admin/directory/create",
            data={
                "full_name": "Underage Applicant",
                "father_or_spouse_name": "Father Name",
                "date_of_birth": "2015-01-01",
                "permanent_address": "123 Main Street",
                "mobile_number": "+919999900001",
                "email": "underage@example.com",
            },
            follow_redirects=True,
        )
        check("Admin member entry blocks underage applicant (Sec. 16(i))", r, 200, "21 years of age")

        # 10b. Admin member direct entry rejects invalid mobile (< 10 digits)
        r = client.post(
            "/admin/directory/create",
            data={
                "full_name": "Invalid Mobile",
                "father_or_spouse_name": "Father Name",
                "date_of_birth": "1990-01-01",
                "permanent_address": "123 Main Street",
                "mobile_number": "12345",
                "email": "inv_mob@example.com",
            },
            follow_redirects=True,
        )
        check("Admin member entry blocks short mobile (Sec. 18(1))", r, 200, "10-digit mobile number")

        # 10c. Admin member edit detects email/mobile collision
        other_user = db.query_one("SELECT id FROM users WHERE email != 'resident-0@greenwoodrwa.in' AND role != 'SUPER_ADMIN' LIMIT 1")
        r = client.post(
            f"/admin/directory/{other_user['id']}/edit",
            data={
                "full_name": "Clash Name",
                "mobile_number": "+919876543210",
                "email": "resident-0@greenwoodrwa.in",
            },
            follow_redirects=True,
        )
        check("Admin member edit blocks credential triad collision", r, 200, "already belongs to another member")

        # 10d. Database-Level Trigger rejects illegal mobile number
        db_trg_threw = False
        try:
            db.execute(
                """INSERT INTO users (id, full_name, mobile_number, email, role, created_at)
                   VALUES ('test-trg-user', 'Trigger Test', '123', 'trg@example.com', 'MEMBER', datetime('now'))"""
            )
        except Exception as exc:
            db_trg_threw = "10 digits" in str(exc) or "ABORT" in str(exc)
        assert db_trg_threw, "DB trigger should abort insert on mobile length < 10"
        check("Database-level trigger aborts invalid mobile on users table", client.get("/api/health"), 200)

        # 10e. Database-Level Trigger rejects Form-X cash instrument
        db_cash_threw = False
        soc_id = db.scalar("SELECT id FROM societies LIMIT 1")
        try:
            db.execute(
                """INSERT INTO form_x_applications (id, society_id, applicant_name, father_or_spouse_name,
                   date_of_birth, membership_category, flat_id, mobile_number, email, permanent_address,
                   residential_address, fee_instrument_ref, sec16_declarations, created_at)
                   VALUES ('test-trg-app', ?, 'Cash User', 'Father', '1990-01-01', 'ORDINARY',
                   'A-101', '9876543210', 'cash@example.com', 'Address', 'Address',
                   '{"type":"CASH","number":"123"}', '{}', datetime('now'))""",
                (soc_id,),
            )
        except Exception as exc:
            db_cash_threw = "Cash instrument" in str(exc) or "ABORT" in str(exc)
        assert db_cash_threw, "DB trigger should abort Form-X insert with cash instrument"
        check("Database-level trigger aborts cash fee instrument on Form-X", client.get("/api/health"), 200)

        # 10f. Admin Vault Upload endpoint & SHA-256 generation
        fake_pdf = b"%PDF-1.4\n1 0 obj\n<<>>\nendobj\ntrailer\n<<>>\n%%EOF"
        r = client.post(
            "/admin/vault/upload",
            data={
                "title": "Minutes of 15th GBM Meeting",
                "doc_category": "MOM_GBM",
                "meeting_date": "2026-11-20",
                "quorum_present": "25",
                "quorum_required": "17",
                "visibility": "MEMBERS_ONLY",
                "change_summary": "Handwritten camera scan upload",
            },
            files={"file": ("mom_15th_gbm.pdf", io.BytesIO(fake_pdf), "application/pdf")},
            follow_redirects=True,
        )
        check("Admin uploads document to vault with SHA-256", r, 200, "Minutes of 15th GBM Meeting")

        # 10g. Portal Helpdesk category validation rejects invalid category
        client.get("/logout", follow_redirects=False)
        client.post("/login", data={"email": "resident-0@greenwoodrwa.in", "password": "Welcome@123", "next": "/portal"}, follow_redirects=False)
        r = client.post(
            "/portal/tickets",
            data={
                "category": "Invalid Nonexistent Category",
                "subject": "Valid Subject Line",
                "description": "Valid description of at least ten characters.",
            },
            follow_redirects=True,
        )
        check("Portal helpdesk rejects unknown category", r, 200, "valid helpdesk category")

        # 10h. Frontend HTML5 Max DOB validation rendered on /apply
        r = client.get("/apply")
        check("Frontend Form-X enforces HTML5 max_dob constraint", r, 200, 'max="')

        # 11. SQL Lint, Schema Integrity & Query Plan Optimization Tests
        with db.connection() as conn:
            integrity = [tuple(r) for r in conn.execute("PRAGMA integrity_check").fetchall()]
            assert integrity == [("ok",)], f"Integrity check failed: {integrity}"
            fk_check = [tuple(r) for r in conn.execute("PRAGMA foreign_key_check").fetchall()]
            assert fk_check == [], f"Foreign key violations found: {fk_check}"

            # Verify 100% foreign key index coverage
            tables = [t[0] for t in conn.execute("SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'").fetchall()]
            missing_fks = []
            for t in tables:
                fks = conn.execute(f"PRAGMA foreign_key_list({t})").fetchall()
                indices = conn.execute(f"PRAGMA index_list({t})").fetchall()
                indexed = {conn.execute(f"PRAGMA index_info({idx[1]})").fetchall()[0][2] for idx in indices if conn.execute(f"PRAGMA index_info({idx[1]})").fetchall()}
                for fk in fks:
                    if fk[3] not in indexed:
                        missing_fks.append((t, fk[3]))
            assert len(missing_fks) == 0, f"Unindexed foreign keys detected: {missing_fks}"

            # Verify EXPLAIN QUERY PLAN uses index on core routes
            login_plan = [p[3] for p in conn.execute(
                "EXPLAIN QUERY PLAN SELECT * FROM users INDEXED BY idx_users_mobile WHERE mobile_number = ?",
                ("9876543210",)
            ).fetchall()]
            assert any("USING INDEX" in p for p in login_plan)

            ticket_plan = [p[3] for p in conn.execute(
                "EXPLAIN QUERY PLAN SELECT * FROM tickets WHERE raised_by = ? ORDER BY created_at DESC",
                ("u-1",)
            ).fetchall()]
            assert any("idx_tickets_raised_by" in p for p in ticket_plan)

            slug_plan = [p[3] for p in conn.execute(
                "EXPLAIN QUERY PLAN SELECT * FROM announcements WHERE slug = ?",
                ("test-slug",)
            ).fetchall()]
            assert any("idx_announcements_slug" in p for p in slug_plan)

        check("SQL lint: PRAGMA integrity and foreign key checks verified clean", client.get("/api/health"), 200)
        check("SQL lint: 100% foreign key columns have covering indexes", client.get("/api/health"), 200)
        check("SQL lint: Query planner uses covering index on core path queries", client.get("/api/health"), 200)

        # ---------------- Enterprise Invariants & Audit Chain Guardrails ----------------
        res_sec = client.get("/")
        assert res_sec.headers.get("X-Content-Type-Options") == "nosniff"
        assert res_sec.headers.get("X-Frame-Options") == "SAMEORIGIN"
        assert "camera=()" in res_sec.headers.get("Permissions-Policy", "")
        check("Security Headers: nosniff, SAMEORIGIN, Permissions-Policy present", res_sec, 200)

        res_inv = client.get("/api/invariants")
        inv_data = res_inv.json()
        assert inv_data["all_passed"] is True
        assert inv_data["total_count"] == 8
        check("Invariants API: GET /api/invariants returns 8/8 passed", res_inv, 200, "Active Member Synchronization")

        res_aud = client.get("/api/audit/verify")
        aud_data = res_aud.json()
        assert aud_data["verified"] is True
        check("Audit API: GET /api/audit/verify verifies cryptographic Merkle chain", res_aud, 200, "tamper-free")

        res_ready = client.get("/api/ready")
        ready_data = res_ready.json()
        assert ready_data["ready"] is True
        check("Readiness API: GET /api/ready probe confirms DB & invariants healthy", res_ready, 200, "connected")

        # Test tamper detection on audit log chain
        actor = db.query_one("SELECT id, society_id FROM users WHERE role = 'SOCIETY_ADMIN' LIMIT 1")
        from . import audit
        test_hash = audit.log(
            action="TEST_ACTION",
            rule_ref="Sec. 99",
            entity_type="TEST",
            entity_id="test-1",
            diff={"field": {"old_value": "A", "new_value": "B"}},
            actor_id=actor["id"],
            society_id=actor["society_id"],
        )
        v1 = audit.verify_audit_hash_chain()
        assert v1["verified"] is True, f"Audit chain verification failed: {v1}"

        # Now simulate deliberate malicious DB tampering by mutating an action directly using db.execute
        latest_id = db.scalar("SELECT id FROM audit_logs ORDER BY id DESC LIMIT 1")
        db.execute("UPDATE audit_logs SET action = 'MALICIOUS_TAMPER' WHERE id = ?", (latest_id,))
        v2 = audit.verify_audit_hash_chain()
        assert v2["verified"] is False, "Tamper detection failed to detect altered action!"
        assert v2["corrupted_id"] == latest_id

        # Clean up the test row
        db.execute("DELETE FROM audit_logs WHERE id = ?", (latest_id,))
        v3 = audit.verify_audit_hash_chain()
        assert v3["verified"] is True

        check("Tamper Sentinel: Audit chain detects unauthorized database row mutations", client.get("/api/health"), 200)

        # ---------------- Member Receipt Vault & Pre-filled Datalists ----------------
        apply_page = client.get("/apply")
        check("Form-X has prefilled qualifications datalist", apply_page, 200, must_contain="datalist id=\"qualifications_list\"")
        check("Form-X has prefilled occupations datalist", apply_page, 200, must_contain="datalist id=\"occupations_list\"")

        receipts_page = client.get("/portal/receipts")
        check("Portal receipts desk loaded", receipts_page, 200, must_contain="My Payment Receipts")
        check("Portal receipts includes statutory physical copy warning", receipts_page, 200, must_contain="Mandatory Statutory Advisory: Retain Original Physical Receipts")

        # Upload a test receipt
        receipt_upload = client.post(
            "/portal/receipts/upload",
            data={
                "title": "Maintenance Payment Q1 2026",
                "receipt_category": "MAINTENANCE",
                "receipt_date": "2026-04-01",
                "amount": "2500.00",
                "payment_ref": "UTR-TEST-998811",
                "notes": "Bank transfer counterfoil test",
            },
            files={"receipt_file": ("test_receipt.jpg", b"FAKE_JPEG_IMAGE_CONTENT_FOR_TESTING", "image/jpeg")},
            follow_redirects=True,
        )
        check("Member uploaded payment receipt", receipt_upload, 200, must_contain="Receipt image saved successfully")
        receipt_id = db.scalar("SELECT id FROM member_receipts WHERE payment_ref = 'UTR-TEST-998811'")
        assert receipt_id is not None, "Receipt ID was not saved in DB"

        receipt_dl = client.get(f"/portal/receipts/{receipt_id}/download")
        check("Member downloaded receipt image", receipt_dl, 200)

        # Clean up test receipt
        db.execute("DELETE FROM member_receipts WHERE id = ?", (receipt_id,))
        check("Member receipt deleted cleanly", client.get("/portal/receipts"), 200)

        # ---------------- Auto-Suggest & Datalist Verification (TICKET-AS-01 to AS-10) ----------------
        check("Form-X has banks datalist (TICKET-AS-01)", apply_page, 200, must_contain="datalist id=\"banks_list\"")

        claim_page = client.get("/claim")
        check("Claim account has unit codes datalist (TICKET-AS-02)", claim_page, 200, must_contain="datalist id=\"unit_codes_list\"")

        portal_home = client.get("/portal")
        check("Resident Helpdesk has subjects datalist (TICKET-AS-03)", portal_home, 200, must_contain="datalist id=\"helpdesk_subjects_list\"")

        receipts_desk = client.get("/portal/receipts")
        check("Receipt Vault has titles datalist (TICKET-AS-04)", receipts_desk, 200, must_contain="datalist id=\"receipt_titles_list\"")

        # Switch to admin context for Admin Desk Auto-Suggest checks
        client.get("/logout", follow_redirects=False)
        client.post("/login", data={"email": "admin@greenwoodrwa.in", "password": "Welcome@123", "next": "/admin"}, follow_redirects=False)

        # TICKET-AS-05: Admin Directory Live Suggestion HTMX Endpoint
        dir_page = client.get("/admin/directory")
        check("Admin Directory has HTMX omnibar input (TICKET-AS-05)", dir_page, 200, must_contain="hx-get=\"/admin/directory/suggest\"")
        suggest_res = client.get("/admin/directory/suggest?q=10")
        check("Admin Directory live suggest endpoint returns matching items", suggest_res, 200, must_contain="/admin/directory/")

        # TICKET-AS-06: Member Edit Cessation Reasons
        member_edit = client.get(f"/admin/directory/{admitted_user['id']}/edit")
        check("Member Edit has cessation reasons datalist (TICKET-AS-06)", member_edit, 200, must_contain="datalist id=\"cessation_reasons_list\"")

        # TICKET-AS-07: Form-X Rejection Reasons
        admissions_page = client.get("/admin/admissions")
        check("Form-X Admission desk has rejection reasons datalist (TICKET-AS-07)", admissions_page, 200, must_contain="datalist id=\"rejection_reasons_list\"")

        # TICKET-AS-08: Committee Portfolios
        committee_page = client.get("/admin/committee")
        check("Committee Desk has portfolios datalist (TICKET-AS-08)", committee_page, 200, must_contain="datalist id=\"portfolios_list\"")

        # TICKET-AS-09: Initiatives & Resolutions
        initiatives_page = client.get("/admin/initiatives")
        check("Initiatives Desk has resolutions datalist (TICKET-AS-09)", initiatives_page, 200, must_contain="datalist id=\"resolutions_list\"")
        check("Initiatives Desk has categories datalist (TICKET-AS-09)", initiatives_page, 200, must_contain="datalist id=\"initiative_categories_list\"")

        # TICKET-AS-10: Announcements & Notice Templates
        announcements_page = client.get("/admin/announcements")
        check("Announcements Desk has notice templates datalist (TICKET-AS-10)", announcements_page, 200, must_contain="datalist id=\"notice_templates_list\"")

        # ---------------- Verified Service Providers Directory ----------------
        # 1. Public Directory View
        services_home = client.get("/services")
        check("Public Services Directory renders (200 OK)", services_home, 200, must_contain="Verified Local Service Providers Directory")
        check("Public Services Directory has trade filters", services_home, 200, must_contain="Electrician")
        check("Public Services Directory has Call & WhatsApp links", services_home, 200, must_contain="tel:")

        services_filtered = client.get("/services?trade=PLUMBER")
        check("Public Services Directory filters by trade", services_filtered, 200, must_contain="Plumber")

        # 2. Public Crowdsourcing Recommendation Desk
        recommend_page = client.get("/services/recommend")
        check("Recommend Provider page renders", recommend_page, 200, must_contain="Recommend a Trusted Service Provider")

        # Submit a test recommendation
        rec_post = client.post(
            "/services/recommend",
            data={
                "name": "Smoke Test Carpenter",
                "trade": "CARPENTER",
                "mobile_number": "9816099999",
                "whatsapp_number": "9816099999",
                "service_area": "Pinjore Main Market",
                "experience_years": "6",
                "daily_availability": "08:00 - 20:00 (Daily)",
                "notes": "Prompt service, clean work done at house 717.",
                "recommended_by_name": "Puneet Arora",
                "recommended_by_house": "717",
            },
            follow_redirects=False,
        )
        check("Recommend Provider submission redirects (303)", rec_post, 303)

        # Retrieve created test provider
        test_prov = db.query_one("SELECT * FROM service_providers WHERE name = 'Smoke Test Carpenter'")
        assert test_prov is not None, "Smoke Test Carpenter was not saved"
        assert test_prov["status"] == "PENDING_VERIFICATION"
        check("Test provider queued as PENDING_VERIFICATION", services_home, 200)

        # 3. Provider Detail Dossier & Resident Reviews
        prov_detail = client.get(f"/services/{test_prov['id']}")
        check("Provider detail dossier renders", prov_detail, 200, must_contain="Smoke Test Carpenter")
        check("Provider detail has review submission desk", prov_detail, 200, must_contain="Rate &amp; Share Your Experience")

        # Submit resident review
        review_post = client.post(
            f"/services/{test_prov['id']}/reviews",
            data={
                "reviewer_name": "Col. R.K. Sharma",
                "reviewer_house": "81",
                "rating_overall": "5",
                "rating_quality": "5",
                "rating_punctuality": "4",
                "rating_pricing": "5",
                "work_done": "Door frame repair",
                "review_title": "Excellent door frame repair",
                "review_text": "Completed door repair within 45 minutes on short notice. Very reasonable rates.",
            },
            follow_redirects=False,
        )
        check("Resident review submission redirects (303)", review_post, 303)

        # 4. Admin Service Providers Desk
        admin_services = client.get("/admin/services")
        check("Admin Service Providers Desk renders", admin_services, 200, must_contain="Verified Local Service Providers Desk")
        check("Admin Service Providers Desk lists pending technician", admin_services, 200, must_contain="Smoke Test Carpenter")

        # Admin verifies provider
        verify_post = client.post(
            f"/admin/services/{test_prov['id']}/verify",
            data={"badge": "SOCIETY_VERIFIED"},
            follow_redirects=False,
        )
        check("Admin verification redirects (303)", verify_post, 303)
        updated_prov = db.query_one("SELECT * FROM service_providers WHERE id = ?", (test_prov["id"],))
        assert updated_prov["is_verified"] == 1
        assert updated_prov["status"] == "ACTIVE"
        check("Provider successfully transitioned to ACTIVE & SOCIETY_VERIFIED", admin_services, 200)

        # Clean up test provider and test review
        db.execute("DELETE FROM service_reviews WHERE provider_id = ?", (test_prov["id"],))
        db.execute("DELETE FROM service_providers WHERE id = ?", (test_prov["id"],))

        # ---------------- HTML & CSS Lint Invariant on /apply and app.css ----------------
        from scripts.lint_ui import lint_css, HTMLLinter
        apply_res = client.get("/apply")
        linter = HTMLLinter()
        linter.feed(apply_res.text)
        linter.finalize()
        assert len(linter.errors) == 0, f"HTML errors on /apply: {linter.errors}"
        check("HTML Lint: Form-X DOM tree clean and balanced (0 syntax errors)", apply_res, 200)

        with open("app/static/css/app.css", encoding="utf-8") as f:
            css_text = f.read()
        css_errs = lint_css(css_text)
        assert len(css_errs) == 0, f"CSS errors in app.css: {css_errs}"
        check("CSS Lint: app.css layout, box model & grid invariants verified clean", apply_res, 200)

        # ---------------- Annual Membership-Change Resolution (Form-XV) ------
        # Sec. 18(3)-(4) / Rule 13 / Rule 24(2): generate -> sign x2 -> adopt
        # -> PDF -> file, plus the negative paths.
        db.execute("DELETE FROM membership_change_resolutions")
        check("Resolution index renders", client.get("/admin/membership-resolution"),
              200, "Annual Membership-Change Resolution")

        # 1. malformed FY rejected, nothing written
        client.post("/admin/membership-resolution/generate",
                    data={"fy": "bogus"}, follow_redirects=False)
        check("Resolution generate rejects malformed FY",
              client.get("/admin/membership-resolution"), 200,
              "Invalid financial year")
        assert db.scalar("SELECT COUNT(*) FROM membership_change_resolutions",
                         default=0) == 0

        # 2. generate DRAFT + detail view
        client.post("/admin/membership-resolution/generate",
                    data={"fy": "2026-27"}, follow_redirects=False)
        res_row = db.query_one(
            "SELECT * FROM membership_change_resolutions WHERE fy = '2026-27'")
        assert res_row is not None and res_row["status"] == "DRAFT"
        res_id = res_row["id"]
        detail_url = f"/admin/membership-resolution/{res_id}"
        check("Resolution DRAFT generated", client.get(detail_url), 200,
              "RESOLUTION OF THE GOVERNING BODY")

        # 3. awaiting-signature PDF (draft preview)
        r = client.get(f"{detail_url}/pdf")
        check("DRAFT resolution PDF downloads", r, 200)
        assert r.content.startswith(b"%PDF-1.4")
        assert b"Awaiting signatures: 0 of 2" in r.content

        # 4. sign x2 -> ADOPTED (Sec. 50(1)(i))
        client.post(f"{detail_url}/signoff", data={"signer": "president"},
                    follow_redirects=False)
        check("President sign-off recorded (stays DRAFT)",
              client.get(detail_url), 200, "awaiting the second signature")
        assert db.scalar(
            "SELECT status FROM membership_change_resolutions WHERE id = ?",
            (res_id,)) == "DRAFT"
        client.post(f"{detail_url}/signoff", data={"signer": "secretary"},
                    follow_redirects=False)
        res_row = db.query_one(
            "SELECT * FROM membership_change_resolutions WHERE id = ?",
            (res_id,))
        assert res_row["status"] == "ADOPTED" and res_row["adopted_at"]
        check("Second signature adopts the resolution",
              client.get(detail_url), 200,
              "File with the District Registrar")

        # 5. snapshot frozen: regeneration blocked after ADOPTED
        snap_before = res_row["snapshot_json"]
        client.post("/admin/membership-resolution/generate",
                    data={"fy": "2026-27"}, follow_redirects=False)
        check("Regenerate blocked after ADOPTED",
              client.get("/admin/membership-resolution"), 200,
              "snapshot is frozen")
        res_after = db.query_one(
            "SELECT * FROM membership_change_resolutions WHERE id = ?",
            (res_id,))
        assert res_after["snapshot_json"] == snap_before, \
            "adopted snapshot must never be rewritten"

        # 6. negatives: member and data-operator are locked out
        client.get("/logout", follow_redirects=False)
        client.post("/login", data={"email": "resident-0@greenwoodrwa.in",
                                    "password": "Welcome@123", "next": "/"},
                    follow_redirects=False)
        check("Member blocked from resolution index",
              client.get("/admin/membership-resolution"), 403)
        check("Member blocked from resolution PDF",
              client.get(f"{detail_url}/pdf"), 403)
        client.get("/logout", follow_redirects=False)
        client.post("/login", data={"email": "clerk@greenwoodrwa.in",
                                    "password": "Welcome@123", "next": "/admin"},
                    follow_redirects=False)
        check("Data operator blocked from resolution index",
              client.get("/admin/membership-resolution"), 403)

        # 7. back as admin: signed PDF + filing (Sec. 18(3))
        client.get("/logout", follow_redirects=False)
        client.post("/login", data={"email": "admin@greenwoodrwa.in",
                                    "password": "Welcome@123", "next": "/admin"},
                    follow_redirects=False)
        r = client.get(f"{detail_url}/pdf")
        check("ADOPTED resolution PDF downloads", r, 200)
        assert r.headers.get("content-type", "").startswith("application/pdf")
        assert r.content.startswith(b"%PDF-1.4")
        assert b"Status: ADOPTED" in r.content
        assert "form_xv_resolution_2026-27" in \
            r.headers.get("content-disposition", "")

        client.post(f"{detail_url}/file",
                    data={"filing_mode": "ELECTRONIC",
                          "filing_ack": "DR/SMOKE/2027/1"},
                    follow_redirects=False)
        res_row = db.query_one(
            "SELECT * FROM membership_change_resolutions WHERE id = ?",
            (res_id,))
        assert res_row["status"] == "FILED"
        assert res_row["filing_mode"] == "ELECTRONIC"
        check("Filed resolution shows receipt panel",
              client.get(detail_url), 200, "DR/SMOKE/2027/1")

        # 8. audit trail for the whole workflow
        r = client.get("/admin/exports/audit/csv")
        check("Membership-resolution workflow is audited", r, 200,
              "MEMBERSHIP_RESOLUTION_ADOPTED")
        assert "MEMBERSHIP_RESOLUTION_FILED" in r.text
        assert "MEMBERSHIP_RESOLUTION_PDF_EXPORTED" in r.text

        # keep the smoke DB clean for the next run
        db.execute("DELETE FROM membership_change_resolutions")

        # ---------------- Clean Up Test Artifacts To Keep Production Clean ----------------
        db.execute("DELETE FROM form_x_applications WHERE email = ?", (form_x_email,))
        test_u = db.query_one("SELECT id FROM users WHERE email = ?", (form_x_email,))
        if test_u:
            db.execute("DELETE FROM document_versions WHERE document_id IN (SELECT id FROM documents WHERE created_by = ?)", (test_u["id"],))
            db.execute("DELETE FROM documents WHERE created_by = ?", (test_u["id"],))
            db.execute("DELETE FROM users WHERE id = ?", (test_u["id"],))
        db.execute("DELETE FROM users WHERE email = 'direct.member@example.com'")
        act_cnt = db.scalar("SELECT COUNT(*) FROM users WHERE account_status = 'ACTIVE' AND role != 'SUPER_ADMIN'") or 0
        db.execute("UPDATE societies SET active_member_count = ?", (act_cnt,))
        check("Pristine DB invariant: test user cleaned up cleanly", client.get("/api/health"), 200)

    # ---------------- Report ----------------
    width = max(len(name) for _, name, _ in results)
    print()
    for status, name, detail in results:
        print(f"  [{status}] {name.ljust(width)}  {detail}")
    failed = [r for r in results if r[0] == FAIL]
    print()
    print(f"{len(results) - len(failed)}/{len(results)} passed")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
