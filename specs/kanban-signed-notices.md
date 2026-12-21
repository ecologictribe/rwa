# Kanban — Signed Notices & Minutes + Notice Lifecycle

**Goal:** every notice and resolution carries ≥ 2 elected-body signatures; minutes carry the
statutory Chairman + Secretary signatures with identity; signed PDFs are the record while HTML
stays the delivery channel; notices can be members-only or withdrawn (never deleted).

**Watchdog rules:** a card only sits in one column. It moves Backlog → Ready → In Progress →
Review → Done as work lands. A card may only enter Done when its acceptance criteria are green
in the smoke suite.

---

## Design decisions (from research, 2026-12-19)

1. **Two-layer signature workflow** (not either/or):
   - *Everyday*: in-app attestation by two office-bearers (name, designation, timestamp, audit
     hash) → on-the-fly **signed PDF** downloadable beside the HTML notice.
   - *Registrar / physical proceedings book*: generate → print → wet-sign → scan → upload into
     the existing vault (SHA-256 already recorded). Aadhaar e-sign (IT Act s.3A ≈ ₹5–25) is
     legally equivalent but unnecessary at RWA scale; DSC is not required for HRRS filings.
2. **Notice lifecycle:** `DRAFT → PUBLISHED → WITHDRAWN` (new `status` column; orthogonal to
   `is_public`, which stays the *audience* switch). **Withdrawal is never deletion** — reason +
   actor + timestamp retained, public detail 404s, original stays in admin + audit forever.
3. **Publish gate:** a notice goes PUBLISHED only after **≥ 2 distinct office-bearer
   endorsements**. Existing notices grandfather to PUBLISHED. A material edit of a published
   notice returns it to DRAFT with signatures cleared (the signatures covered the old text).
4. **Resolutions need no separate entity** — they live inside minutes, so Chairman + Secretary
   minute-signatures cover them (Sec. 37(4) already invalidates inconsistent resolutions).

### Statutory basis (condensed)

| Fact | Provision | Source |
|---|---|---|
| Minutes signed by **Chairman + Secretary**, separate proceedings books, confirmed in succeeding meeting | Sec. 37(1)–(3) | indiankanoon.org/doc/107916284/ |
| **14 clear days'** GB/AGM notice, copy endorsed to District Registrar; EGM without notice not duly convened | Sec. 31(2),(3),(7),(10) | indiankanoon.org/doc/67909276/ |
| GB-level notice: 3 clear days by the Secretary | Sec. 36(2) | as above |
| Website posting is a sanctioned notice channel (balance sheet w/ AGM notice) | Sec. 38 | as above |
| Email service is an accepted mode; **who signs a notice is NOT specified in Haryana law** → our two-signature rule is policy/bye-law (user directive), not Rule 23 | Model bye-laws Annexure-5 cl. 13; Rule 23 covers accounts/returns/registers only | HRRS Rules PDF |
| No HRRS withdrawal procedure found (flagged *unverified-absent*); Maharashtra bye-law 109: resolutions not cancellable within 6 months; Telangana HC 2024 upheld bona-fide withdrawal **with reasons**; disputes hinge on **service proof** → retain everything | comparative | indiankanoon.org/doc/112414373/ |
| Scanned wet signature valid; court use needs Evidence Act s.65B(4) certificate (*Anvar P.V. v. P.K. Basheer*) | Evidence Act 65B | api.sci.gov.in/judgment/judis/41931.pdf |

---

## Columns

### ▶ In Progress

*(empty — all execution-order cards done)*

### 📋 Ready (ordered by execution sequence)

*(empty)*

### 🔖 Backlog

- [ ] **K10 — Signed withdrawal notice PDF** *(needs K4, K5, stretch)* — letterhead withdrawal
  letter with reason + two signatories.

- [ ] **K12 — Rebrand demo logins `@greenwoodrwa.in` → `@aanchalvihar.org`** *(needs user
  go-ahead — credential change)* — seed.py literals + printed block, smoke_test references,
  bootstrap.py:153-156 link, one-time UPDATE on live `data/rwa.db`.

### 🔍 Review

*(empty)*

### ✅ Done

- [x] **K1 — Public surface must hide members-only notices** *(done 2026-12-19)*
  Pre-existing leak: `GET /notices` and `/notices/{slug}` ignored `is_public`, and public home
  let `is_pinned` bypass it — members-only notices rendered on the open web; the "withdrawn or
  never existed" 404 copy (public.py:343) was dead text.
  **Done:** 4 public queries gated (`public.py` home/list/detail + `api.py` share); smoke suite
  **173/173 green** including the four new checks.

- [x] **K2 — Notice lifecycle schema + migration** *(done 2026-12-19)*
  **Done:** `status` CHECK + withdrawal columns in schema.sql and the `db.py:init_db`
  migration list. Probe verified on the existing populated DB (4 columns added, 7/7 rows
  grandfathered PUBLISHED), on a fresh DB, and that the CHECK rejects bogus states
  (isolated from the pre-existing title-length trigger).

- [x] **K3 — Two-signatory endorsement + publish gate** *(done 2026-12-19)*
  **Done:** `notice_endorsements` table (+ FK indexes — the FK-index invariant caught the
  missing `user_id` index); composer creates DRAFT; `endorse` requires an active committee
  seat; `publish` blocked below 2 distinct signatures with the statute-quoted flash; every
  read surface (public home/list/detail/share, portal, governance circulars, annual report's
  notice section, smoke's slug picker) now filters `status = 'PUBLISHED'`; material edits
  return a published notice to DRAFT and clear signatures; admin list shows status +
  signature count with Sign/Publish actions; CSV gained a Status column. Audits
  `NOTICE_DRAFTED` / `NOTICE_ENDORSED` / `NOTICE_PUBLISHED`. Smoke **193/193 green**
  (16 new checks incl. DATA_OPERATOR/member/non-office-bearer denials).

- [x] **K4 — Signed notice PDF (on-the-fly)** *(done 2026-12-19)*
  **Done:** new `app/notice_pdf.py` (letterhead → title/meta → markdown body → endorsement
  block with ruled lines, printed names/designations and sign dates, or explicit
  "Awaiting signatures: 0 of 2" for drafts → Sec. 10(2) & Rule 6 footer). Routes:
  `GET /admin/announcements/{id}/pdf` (draft_announcement capability) and public
  `GET /notices/{slug}/pdf` (PUBLISHED + is_public only, else 404), both audited as
  `NOTICE_PDF_EXPORTED`; admin list gained a PDF button. Smoke **200/200 green**
  (7 new checks: headers/bytes/title/both signatory names, draft 404 + signature status,
  member 403, ≥2 audit entries).

- [x] **K5 — Withdraw workflow (replaces hard delete)** *(done 2026-12-19)*
  **Done:** `POST /admin/announcements/{id}/withdraw` with mandatory reason (≥3 chars),
  sets `status/withdrawn_at/withdrawn_by/withdraw_reason`, audits `NOTICE_WITHDRAWN` with the
  reason in the hash-chained diff; the `DELETE FROM announcements` route is gone (POST → 404);
  withdrawal modal repointed with a required reason field and retention copy. Public detail,
  public PDF, board, share API and member portal all drop it; admin list retains it.
  Smoke **210/210 green** (10 new checks).

- [x] **K6 — Public notice page: signature block + signed-PDF button + withdrawn state**
  *(done 2026-12-19)*
  **Done:** public detail renders "Signed by the elected body" (name, designation, sign date,
  N/2 count) only when endorsements exist — grandfathered notices show no empty block (the
  check targets zero-signature notices explicitly; the slug picker can surface endorsed
  fixtures); list cards carry a "Signed by X & Y (2/2 office-bearers)" line; detail gained a
  "Download signed PDF" button; `notice_pdf` draft/legacy wording distinguishes "Awaiting
  signatures" from "Issued before the two-signature gate". Smoke **217/217 green**.

- [x] **K8 — Fix document dossier defects** *(done 2026-12-21; pre-existing bugs)*
  **Done:** `document_dossier` now computes `pending_signoff` (the header pill falsely read
  "Dual Signed" and the sign buttons never rendered); the forms posted `role=CHAIRMAN` while
  the route reads `signer:` (422) — repointed to `signer=chairman/secretary`. Buttons render
  per unsigned role, disappear once signed, and sign end-to-end. Smoke **222/222 green**
  (6 new checks).

- [x] **K7 — Minutes: signer identity + timestamps** *(done 2026-12-21)*
  **Done:** `documents` gained `chairman_signed_by/at`, `secretary_signed_by/at` (schema +
  `db.py` migration + FK indexes created *after* the ALTER loop — an index in schema.sql
  breaks `executescript` on existing DBs); `vault_signoff` records the acting user + now;
  dossier, vault list, portal home and portal documents all show "name (Chairman) — date"
  via LEFT JOINs; grandfathered sign-offs render without a bogus name. Probe verified fresh
  and existing-DB migration + FK-index coverage. Smoke **228/228 green** (7 new checks).

- [x] **K9 — Signed minutes PDF** *(done 2026-12-21)*
  **Done:** `storage.ensure_pdf_file_exists` gained `signatures` — synthesized placeholders
  render the Sec. 37(2) signature block (name, designation, sign date) once dual-signed and
  regenerate when the signature state changes; uploaded archival files (no synthesis
  marker) are never rewritten. All three download routes (admin active/version, portal
  member) pass identities via `_minutes_signatures` (empty for grandfathered sign-offs).
  NB: the PDF escapes parens (`Sec. 37\(2\)`), so smoke assertions match paren-free
  substrings. Smoke **235/235 green** (7 new checks).

- [x] **K11 — Full smoke suite green** *(done 2026-12-21; final gate)*
  **Done:** full suite **235/235 green** — 62 new checks across K1–K9 (visibility gating,
  lifecycle migration, endorsement gate, signed notice PDFs, withdrawal, public signature
  blocks, dossier fixes, minutes signer identity, signed minutes PDF), plus every
  pre-existing check; the historically flaky `Admin tab 4 has graph SVG` check passed in
  the final runs.

- [x] **K13 — Docs/spec update** *(done 2026-12-21)*
  **Done:** technical specification gained §5.3 *Signer Identity & Signed Minutes PDF* and
  §5.4 *Two-Signature Publication Gate & Notice Lifecycle* (UTF-16 preserved, script in
  `.quarantine/k13_spec_update.py`); new root `README.md` documents quick start, the full
  signed notices/minutes workflow, statutory basis table, audit actions and a code map.

---

## Execution order

`K1 ✅ → K2 ✅ → K3 ✅ → K4 ✅ → K5 ✅ → K6 ✅ → K8 ✅ → K7 ✅ → K9 ✅ → K11 ✅ → K13 ✅` · stretch: K10 (open) · pending approval: K12
