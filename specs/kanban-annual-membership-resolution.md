# Kanban — Annual Membership-Change Resolution (Form-XV)

Watchdog board for the "every-year membership changes → government resolution PDF" feature.
Same discipline as `kanban-signed-notices.md`: research → plan → decompose → execute card-by-card.

## Requirement (user)

> Every year I need to add or remove/delete membership records — some people shift, some
> die, some new people join. Every year this has to be done. Incorporate this feature so
> that this resolution can be made automatically from the dataset and exported as PDF,
> and then we (governing body) sign it and send it to the government.

## Research — statutory basis (verified against primary sources, 2026-12-22)

Sources: HRRS Act, 2012 (indiankanoon docs 187334164, 58839370); HRRS Rules, 2012
(jvmgrr.ac.in PDF, 119 pp, downloaded to `var/rhrs_rules_2012.pdf`; text extraction via
pypdf, installed in `.venv` only — not a runtime dependency).

| Fact | Provision |
|---|---|
| Society maintains register of members; admission/removal/cessation entered within **15 days** | Sec. 18(1) Act |
| **Annual updated list of members, separately showing inclusions and deletions**, filed with District Registrar within **60 days of FY close**, physical or electronic | **Sec. 18(3) Act** |
| While filing, the **authorised officer certifies** inclusions/deletions are per Act, rules and bye-laws | **Sec. 18(4) Act** |
| Prescribed form = **Form-XV** (See Rule 13) | **Rule 13 Rules** |
| Annual return of member list under Sec. 18(3) **and Sec. 50(1)(i)** filed in Form-XV within **60 days of FY close OR 30 days after AGM, whichever is earlier**, with Appendix-1 fee | **Rule 24(2) Rules** |
| AGM within **6 months of FY close** | Rule 24(1) Rules |
| Annual return includes **list of members as on 31st March, duly certified by President and Secretary**, separately showing additions/deletions | Sec. 50(1)(i) Act |
| Copy of the special/resolution filed with annual returns | Sec. 50(1)(vi) Act |
| (Related, out of scope unless stretched) annual GB office-bearer list = Form XVII-B within 60 days of FY close | Rule 19(3), Sec. 33(4)(iii) |
| Register of members itself = Form-XII | Rule 12 Rules |

**Form-XV exact structure (extracted from Rules PDF page 46–47):**

- Title: *List of members of the Society along with changes therein to be filed with
  District Registrar under section 18(3) … (See Rule 13)*; subtitle *List of members and
  changes therein during the year ______*
- Header fields: 1. Name of the Society · 2. Registered Office Address ·
  3. Registration No. · 4. Maximum limit of members in bye-laws, if any
- **A.** List of members as submitted for the **previous year ending March ____**
  — Sr | Name | Membership No | Full address | Occupation | Date of enrollment
- **B.** List of members who **ceased** during the year — Sr | Name | Membership No |
  Date of Cessation | Reasons (Death/Resignation/Removal) | Remarks if removed
  (non-payment of fees or other reason)
- **C.** List of persons **admitted as new members** during the year after last filing —
  Sr | Name | Membership No | Date of Birth | Date of admission | Occupation | Full address
- **5. Certification** (three clauses): (i) inclusions/deletions per bye-laws + HRRS Act
  + rules; (ii) total members within bye-law limit; (iii) no other changes in the
  register during the year and list is as per the Sec. 18 register
- **Filed by:** Sign + Name of the **Secretary** · Sign + Name of the **President** ·
  Date · Place

**Design implications:**

1. The deliverable = **Governing Body resolution adopting the annual membership changes +
   the Form-XV lists in one PDF** (resolution preamble, WHEREAS/RESOLVED, then lists
   A/B/C, then the Sec. 18(4)/Form-XV certification, then President + Secretary
   signature block). Sec. 50(1)(i) requires President + Secretary certification — that is
   the 2-signature gate for this document (consistent with the signed-notices workflow).
2. Data is **derived from the dataset** for a financial year (1 Apr → 31 Mar):
   - List A = members active at FY start (continuing register as of 1 April)
   - List B = cessations dated inside the FY (death / resignation / removal / moved out)
   - C = admissions dated inside the FY
3. **Snapshot on adoption**: the generated lists must be frozen when the resolution is
   adopted/filed (later member edits must not silently rewrite a filed return).
4. **Never hard-delete** member records (consistent with K5 withdraw-never-delete):
   cessation = status + date + reason on the member row (or its history), audited.
5. Deadlines surface in UI: due date = earlier of (FY close + 60d) and (AGM + 30d).
6. Lifecycle mirrors the notice workflow: `DRAFT → ADOPTED → FILED` (+ filing metadata:
   date, mode physical/electronic, acknowledgment/serial no.).

## Plan (decomposed cards)

Execution order: `R1 → R2 → R3 → R4 → R5 → R6 → R7 → R8 → R9`. Stretch: R10.

**Design decisions (post-exploration):**

1. **New entity** `membership_change_resolutions` — the report pipeline alone can't do it:
   a filed government return must be **frozen** (member edits/ re-activations null
   `cessation_date` and would silently rewrite history), needs a lifecycle
   `DRAFT → ADOPTED → FILED`, recorded President/Secretary sign-off identity (K7 pattern),
   and filing metadata. Lists are **snapshotted as JSON** on the row; regenerate allowed
   only while DRAFT.
2. **Sign-off = President + Secretary** (Sec. 50(1)(i) "duly certified by the President
   and the Secretary"; Form-XV "Filed by: Secretary + President"). Two-layer, same as the
   signed-notices workflow: in-app attestation → signed PDF (electronic filing), or print
   → wet-sign → scan (physical filing). Second sign-off = **ADOPTED** (snapshot locks).
3. **Derivation** (new `app/membership_resolution.py`): FY Apr–Mar via `reports.fy_bounds`;
   Table A = register at FY start (admitted ≤ 31 Mar, not ceased before 1 Apr, excludes
   `SUPER_ADMIN`); Table B = `cessation_date` inside FY with reason (death/resignation/
   removal classified from `constants.STATUTORY_CESSATION_REASONS`); Table C =
   `admission_date` inside FY. Data-quality warning for `CEASED` rows with no
   `cessation_date` (can't be placed in a year).
4. **PDF** = one document: letterhead → Resolution preamble (auto `GB-RES-YYYY-n`,
   WHEREAS/RESOLVED) → Form-XV header fields → Tables A/B/C (`Canvas.table`, header
   repeats across pages) → 3-clause certification → President+Secretary signature block
   (signed identities or "Awaiting signatures: 0 of 2") → footer with
   Sec. 18(3)/Rule 13/Rule 24(2) deadline + Rs. 200 fee note.
5. **Deadline** = FY close + 60 days (Rule 24(2) outer bound; note re AGM+30d whichever
   earlier shown in UI).
6. **Fix** the buggy `export_form_xv_csv` (calendar year → FY bounds; unbounded
   deletions → FY-bounded).
7. Audit actions: `MEMBERSHIP_RESOLUTION_GENERATED`, `MEMBERSHIP_RESOLUTION_ADOPTED`,
   `MEMBERSHIP_RESOLUTION_FILED`, `MEMBERSHIP_RESOLUTION_PDF_EXPORTED` (free-form strings,
   hash-chained via `audit.log`).

## Columns

### ▶ In Progress

*(empty — all cards executed)*

### 📋 Ready (ordered by execution sequence)

*(empty)*

### 🔖 Backlog

- [ ] **R10 — Reopen an ADOPTED (not yet FILED) resolution** *(stretch)* — clears
  sign-offs with audit trail, back to DRAFT.

### 🔍 Review

*(empty)*

### ✅ Done

- [x] **R1 — Change-set derivation + Form-XV CSV fix** *(done 2026-12-22)*
  **Done:** new `app/membership_resolution.py` — `build_change_sets(fy)` derives the
  three Form-XV change sets (A continuing register at FY start, B cessations inside the
  FY classified Death/Resignation/Removal via `classify_cessation`, C admissions inside
  the FY), `due_date(fy)` = FY close + 60 days (Rule 24(2)), plus data-quality warnings
  (CEASED without date, no admission date, dated-but-active). Rows are plain-JSON
  snapshot-ready. `GET /admin/exports/form-xv/csv` rewritten: FY-bounded (was calendar
  year + all-time deletions), takes `?fy=`, emits Form-XV's A/B/C sections, deadline
  header, Rule 18(4) certification line, data-quality comments, audit
  `FORM_XV_CSV_EXPORTED` (hash-chained). Probe green (7 classification cases, FY
  fallback, JSON round-trip, BOM, FY-bounded section B). Smoke **235/235**.

- [x] **R3 — Generate/refresh + index page** *(done 2026-12-22)*
  **Done:** `GET /admin/membership-resolution` (stat strip: current FY, Rule 24(2)
  deadline countdown, resolutions count, data-quality warnings; generate form with
  live preview counts; resolutions table; Form-XV explainer panel) and
  `POST /admin/membership-resolution/generate` — strict `fy_bounds` validation
  (`parse_fy` would silently fall back to the current FY), upsert keyed on
  `(society_id, fy)`, `GB-RES-<filing-year>-<n>` numbering, refresh blocked once not
  DRAFT, audit `MEMBERSHIP_RESOLUTION_GENERATED`. Template
  `admin/membership_resolution.html`; linked from the exports hub (page-head button +
  FORM-XV card). Probe green: 403 for member + data-operator, generate/refresh/bogus-FY,
  stable numbering, hash-chained audit. Smoke **235/235**.

- [x] **R4 — Resolution detail view (HTML)** *(done 2026-12-22)*
  **Done:** `GET /admin/membership-resolution/{id}` — status/count stat-strip,
  shared `membership_resolution.resolution_clauses()` (WHEREAS/RESOLVED preamble,
  verbatim-identical in HTML and the R6 PDF), Form-XV header fields (society identity,
  bye-law member limit from `society.config` with "As per Bye-laws" fallback), Tables
  A/B/C rendered from the frozen snapshot, Sec. 18(4) certification with Secretary +
  President signature block (signed identity or `[awaiting]`), DRAFT → sign-off panel
  (forms post `signer=president|secretary`), ADOPTED → filing form, FILED → filing
  receipt panel. Template `admin/membership_resolution_detail.html`; index resolution
  no. now links to detail; `fy_end_year` passed from route (fixed a `fy[5:7]` year
  bug). Probe green: 403 member, 30 content needles, snapshot counts, 404 unknown id.
  Smoke **235/235**.

- [x] **R5 — Sign-off routes** *(done 2026-12-22)*
  **Done:** `POST /admin/membership-resolution/{id}/signoff` gated on `sign_mom` —
  validates `signer=president|secretary` (404 unknown id, error flash unknown block),
  records `{role}_signed_by/at` = acting principal + now, rejects double-sign and any
  non-DRAFT sign-off. Second signature flips status → `ADOPTED` + `adopted_at` (snapshot
  frozen; regenerate already blocked in R3). Audit: `MEMBERSHIP_RESOLUTION_SIGNED` per
  signature (diff: signer/signed_by/at) + `MEMBERSHIP_RESOLUTION_ADOPTED` on adoption
  (diff: fy, resolution_no, snapshot_frozen). Probe green: 403 member, first-sig stays
  DRAFT, double-sign/late-sign blocks, adoption → filing panel replaces sign panel,
  snapshot byte-identical after blocked regenerate, hash-chained audit, 404 unknown id.
  Smoke **235/235**.

- [x] **R6 — PDF renderer `app/resolution_pdf.py`** *(done 2026-12-22)*
  **Done:** `build_resolution_pdf(row, snapshot, clauses, society, max_members)` —
  letterhead (Sec. 10(2)/Rule 6) → title + resolution no. + status line (ADOPTED or
  FILED with mode/ack) → WHEREAS/RESOLVED clauses (shared verbatim with HTML via
  `resolution_clauses`) → Form-XV numbered header (5 fields incl. year ending 31 March)
  → Table A/B/C via `Canvas.table` (header repeats across page breaks; empty tables get
  placeholder notes) → Sec. 18(4) 3-clause certification → Secretary+President
  signature block (signed name+date, or `Sign. -- Name of the X` + `[awaiting signature]`
  + "Awaiting signatures: N of 2 … not valid for filing") → Rule 24(2) deadline +
  Rs. 200 fee + Rule 23 endorsement notes → statutory footer. Probe green: adopted
  4-page PDF with 29 needles (paren-free per K9), draft awaiting state, per-page
  footers, byte-deterministic. Smoke **235/235**.

- [x] **R7 — PDF + filing routes** *(done 2026-12-22)*
  **Done:** `GET /admin/membership-resolution/{id}/pdf` — loads row + signer names via
  `_load_resolution`, injects `due_date`, renders `resolution_pdf`, audits
  `MEMBERSHIP_RESOLUTION_PDF_EXPORTED` (diff: fy, resolution_no, status, bytes),
  attachment `form_xv_resolution_<fy>_<res-no>.pdf`; 404 unknown id.
  `POST .../{id}/file` — only ADOPTED may file (DRAFT/FILED rejected with flash),
  mode validated `PHYSICAL|ELECTRONIC` (case-insensitive), optional ack, sets
  `FILED/filed_at/filing_mode/filing_ack`, audits `MEMBERSHIP_RESOLUTION_FILED`
  (diff: mode, ack, filed_at), Rule 24(2) clock closed on record. Probe green: 403
  member, draft/bad-mode/double-file rejections, filed PDF shows ack + status,
  hash-chained audit diffs. Smoke **235/235**.

- [x] **R8 — Smoke suite** *(done 2026-12-22)*
  **Done:** new R-block in `app/smoke_test.py` (13 checks, suite now **248/248**) —
  end-to-end generate → sign ×2 → adopt → PDF → file with negatives: malformed FY
  rejected + nothing written, DRAFT PDF carries "Awaiting signatures: 0 of 2", first
  sign-off stays DRAFT with flash, second adopts (filing panel appears), regenerate
  after ADOPTED blocked + `snapshot_json` byte-identical, member AND data-operator
  403 on index + PDF, ADOPTED PDF is `application/pdf` with `Status: ADOPTED` +
  `form_xv_resolution_` attachment, filing records `FILED/ELECTRONIC` + ack shown on
  receipt panel, workflow actions present in the audit CSV
  (`MEMBERSHIP_RESOLUTION_ADOPTED/FILED/PDF_EXPORTED`). Block self-resets
  (`DELETE` at start and end) so repeat runs are deterministic.

- [x] **R9 — Docs** *(done 2026-12-22)*
  **Done:** README gained the "Annual membership-change resolution (Form-XV)" section
  (statutory basis line, DRAFT→ADOPTED→FILED workflow bullets, audit action list,
  code-map table, links to board + spec). Technical spec gained **§5.6 Annual
  Membership-Change Resolution (Form-XV, Sec. 18(3)-(4) & Rule 13)** — inserted with
  UTF-16 LE encoding preserved (file is UTF-16, the `read` tool sees it as binary).
  Board close-out: every card R1–R9 Done. Final suite **248/248**.

### 🏁 Feature complete (2026-12-22)

All nine cards executed in order, every card probed + smoke-verified before moving on.
Final state: **248/248 smoke checks** (baseline was 235; +13 for this feature), zero
regressions throughout. R10 (reopen ADOPTED) left in Backlog as an unrequested stretch.

- [x] **R2 — Schema: `membership_change_resolutions`** *(done 2026-12-22)*
  **Done:** new table in `schema.sql` (8b) — `fy` UNIQUE per society, `resolution_no`,
  `status DRAFT/ADOPTED/FILED` CHECK, `snapshot_json`, president/secretary
  `signed_by/at`, `adopted_at`, `filed_at/filing_mode/filing_ack`, `created_by/at`.
  5 FK/status indexes in section 15 — safe there because table + indexes both run in
  the same executescript (unlike ALTERed columns, cf. K7). No db.py migration needed.
  Probe green: fresh DB + existing smoke3 DB (table, indexes, CHECK/UNIQUE intact,
  data survives). Smoke **235/235**.
