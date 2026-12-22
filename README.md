# RWA Governance, Membership & Operations Portal

*"From the Desk Of Puneet Arora."* — a FastAPI + Jinja2 + SQLite portal for Resident
Welfare Association governance, with every screen traceable to the Haryana Registration
and Regulation of Societies Act, 2012 (HRRS) and Rules.

Three surfaces:

- **Public Transparency Zone** (zero login) — statutory identity header, committee
  accountability dashboard, notices/circulars, emergency contacts, Form-X
  self-registration.
- **Member Portal** — own unit, receipts, documents, tickets, profile.
- **Admin Workspace** — directory, admissions, minutes vault, notices, helpdesk,
  statutory reports, immutable audit log.

## Quick start

```powershell
python -m venv .venv
.\.venv\Scripts\pip install -r requirements.txt
python -m app.seed           # create + seed the demo database (data/rwa.db)
uvicorn app.main:app --reload   # http://127.0.0.1:8000
```

End-to-end smoke suite (in-process TestClient, no server needed):

```powershell
python -m app.smoke_test
```

Environment knobs: `RWA_ENV`, `RWA_DATA_DIR`, `RWA_DATABASE_PATH` (the smoke suite
points these at a scratch DB so `data/` stays untouched).

## Signed notices & minutes workflow

Policy rule (user directive): **every notice is signed by at least two elected-body
members, and minutes carry the statutory Chairman + Secretary signatures with identity.**
Signed PDFs are the record; HTML stays the delivery channel.

### Notices: `DRAFT → PUBLISHED → WITHDRAWN`

- **Draft first.** A new notice is created as `DRAFT` and is invisible on every public
  surface (home, `/notices`, detail, share API, member portal, governance circulars,
  annual report).
- **Two-signature publish gate.** Two *distinct* Governing Body office-bearers must sign
  it (`POST /admin/announcements/{id}/endorse`, active committee seat required) before
  `POST /admin/announcements/{id}/publish` succeeds. Each endorsement is recorded in
  `notice_endorsements` (name, designation, timestamp) and hash-chained as
  `NOTICE_ENDORSED`.
- **Material edits reset signatures.** Editing a published notice returns it to `DRAFT`
  and clears its endorsements — the signatures covered the previous text.
- **Signed PDF on the fly.** `GET /admin/announcements/{id}/pdf` (drafts state
  *"Awaiting signatures: 0 of 2"*) and public `GET /notices/{slug}/pdf` (published +
  public only) render a letterheaded PDF with the endorsement block — printed names,
  designations, sign dates — audited as `NOTICE_PDF_EXPORTED`.
- **Withdraw, never delete.** `POST /admin/announcements/{id}/withdraw` requires a
  written reason; the row keeps text, signatures, reason, actor and timestamp
  (`NOTICE_WITHDRAWN` in the audit chain) while every public surface 404s the slug.
  The legacy hard-delete route is gone.

### Minutes: signer identity + signed record PDF

- Every sign-off (`POST /admin/vault/{id}/signoff`) records **who** signed **when**
  (`chairman_signed_by/at`, `secretary_signed_by/at`) in addition to the Sec. 37(2)
  flag; the dossier, vault list and member portal show *"name (Chairman) — date"*.
- The vault download synthesizes the record PDF with a **Sec. 37(2) signature block**
  (names, designations, sign dates) once the document is dual-signed, and regenerates
  the placeholder when the signature state changes. Uploaded archival files are never
  rewritten (synthesis marker check). Sign-offs without identity on record (pre-feature
  rows) render the plain placeholder.
- Unchanged statutory guards: `Rule 16` quorum block on sign-off, `Sec. 37(3)`
  succeeding-meeting confirmation gate, version `SHA-256` chain.

### Statutory basis (condensed)

| Fact | Provision |
|---|---|
| Minutes signed by Chairman + Secretary, confirmed in succeeding meeting | Sec. 37(1)–(3) |
| 14 clear days' GB/AGM notice; copy endorsed to District Registrar | Sec. 31(2),(3),(7),(10) |
| Issuance authority for society notices/records | Sec. 10(2) with Sec. 34 |
| Two-bearer verification pattern (accounts/returns/registers) | Rule 23 |
| **Who signs a notice is NOT specified in Haryana law** → the two-signature rule is a bye-law/policy rule modelled on Rule 23 | — |

Withdrawal has no HRRS procedure (compared: Maharashtra bye-law 109; Telangana HC 2024
upheld bona-fide withdrawal *with reasons*), so the workflow retains everything and
requires a written reason — disputes hinge on service proof.

### Code map

| Piece | Where |
|---|---|
| Notice lifecycle + endorsement + withdraw routes | `app/routes/admin.py` |
| Public gating & signed-PDF endpoints | `app/routes/public.py`, `app/routes/api.py`, `app/routes/portal.py` |
| Notice PDF renderer | `app/notice_pdf.py` |
| Minutes signature identities in downloads | `app/routes/admin.py` (`_minutes_signatures`), `app/routes/portal.py` |
| Synthesized record PDF + signature block | `app/storage.py` (`ensure_pdf_file_exists`) |
| Schema (`status` columns, `notice_endorsements`, signer columns) | `app/schema.sql` + `app/db.py` migration list |
| Audit actions | `NOTICE_DRAFTED`, `NOTICE_ENDORSED`, `NOTICE_PUBLISHED`, `NOTICE_WITHDRAWN`, `NOTICE_PDF_EXPORTED`, `MOM_SIGNOFF` |

Design decisions, statutory sources and the task board live in
[`specs/kanban-signed-notices.md`](specs/kanban-signed-notices.md); the full functional
specification is [`specs/rwa_portal_technical_functional_specification.txt`](specs/rwa_portal_technical_functional_specification.txt)
(§5.3 minutes vault, §5.4 notices).

## Annual membership-change resolution (Form-XV)

Every financial year the membership changes (deaths, moves, new joiners) are **derived
from the dataset** into the government filing: a governing-body resolution adopting the
updated member list, exported as PDF, signed by the President and Secretary, then filed
with the District Registrar. Statutory basis: **Sec. 18(3)–(4) + Rule 13 (Form-XV),
Sec. 50(1)(i) (President + Secretary certification), Rule 24(2) (deadline), Appendix-1
Sr. 9 (Rs. 200 fee).**

### Workflow: `DRAFT → ADOPTED → FILED`

- **Generate.** `POST /admin/membership-resolution/generate` derives three change sets
  for the chosen `YYYY-YY` financial year — Table A (register as at 1 April), Table B
  (cessations inside the FY, classified Death / Resignation / Removal), Table C
  (admissions inside the FY) — plus data-quality warnings (CEASED without date, no
  admission date). Malformed FY input is rejected outright; refreshing re-derives from
  the live register while the status is `DRAFT`. Resolution numbers run
  `GB-RES-<filing-year>-<n>`.
- **Two signatures adopt.** `POST /admin/membership-resolution/{id}/signoff` records
  `signer=president|secretary` with the acting officer's identity and time. The first
  signature stays `DRAFT`; the **second flips to `ADOPTED` and freezes `snapshot_json`**
  — from then on regeneration is blocked, so a filed government return can never be
  rewritten by later register edits (Sec. 50(1)(i)).
- **PDF.** `GET /admin/membership-resolution/{id}/pdf` renders letterhead + resolution
  preamble + Form-XV tables + Sec. 18(4) certification + signature block (signed
  identities, or *"Awaiting signatures: 0 of 2"* on a draft) + statutory footer.
- **File, never delete.** `POST /admin/membership-resolution/{id}/file` records mode
  (physical/electronic), date and acknowledgment number; status becomes `FILED` and the
  Rule 24(2) clock (FY close + 60 days, or AGM + 30 days, whichever earlier) is closed
  on record. `GET /admin/exports/form-xv/csv` exports the same FY-bounded change sets
  as a CSV.
- **Audit chain.** `MEMBERSHIP_RESOLUTION_GENERATED / _SIGNED / _ADOPTED / _FILED /
  _PDF_EXPORTED`, `FORM_XV_CSV_EXPORTED` — all hash-chained.

### Code map

| Piece | Where |
|---|---|
| Change-set derivation, FY due date, resolution clauses | `app/membership_resolution.py` |
| Generate / detail / sign-off / PDF / filing routes | `app/routes/admin.py` |
| Resolution + Form-XV PDF renderer | `app/resolution_pdf.py` |
| Schema (`membership_change_resolutions`, one row per FY) | `app/schema.sql` (§8b) + indexes (§15) |
| Index & workflow pages | `app/templates/admin/membership_resolution.html`, `…_detail.html` |
| FY helpers (`fy_bounds`, `current_fy`) | `app/reports.py` |

Design decisions, statutory sources and the task board live in
[`specs/kanban-annual-membership-resolution.md`](specs/kanban-annual-membership-resolution.md);
the functional specification is §5.6 of
[`specs/rwa_portal_technical_functional_specification.txt`](specs/rwa_portal_technical_functional_specification.txt).
