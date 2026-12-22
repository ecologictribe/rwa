-- ============================================================================
-- RWA Governance Portal -- SQLite schema
-- Translation of the PostgreSQL blueprint in SRS v2.0.0 section 8.2.
-- Type mapping: UUID->TEXT, TIMESTAMPTZ->TEXT(ISO-8601 UTC), JSONB->TEXT,
--               BIGSERIAL->INTEGER PK AUTOINCREMENT, tsvector->TEXT.
-- Every rule_ref tag points at the Haryana Registration and Regulation of
-- Societies Act, 2012 / Rules, 2012.
-- ============================================================================

PRAGMA foreign_keys = ON;

-- 1. Societies (Sec. 10(2) & Rule 6/9 Identity)
CREATE TABLE IF NOT EXISTS societies (
    id                      TEXT PRIMARY KEY,
    name                    TEXT NOT NULL,
    registration_number     TEXT NOT NULL UNIQUE,
    registered_office_address TEXT NOT NULL,
    contact_email           TEXT,
    contact_phone           TEXT,
    active_member_count     INTEGER NOT NULL DEFAULT 0,
    -- collegium_mode_active: active_member_count > 300 (Sec. 30 & Rule 18)
    config                  TEXT NOT NULL DEFAULT '{}',
    created_at              TEXT NOT NULL
);

-- 2. Residential Units / Flats
CREATE TABLE IF NOT EXISTS units (
    id               TEXT PRIMARY KEY,
    society_id       TEXT NOT NULL REFERENCES societies(id) ON DELETE CASCADE,
    block_tower      TEXT NOT NULL,
    unit_number      TEXT NOT NULL,
    canonical_code   TEXT NOT NULL,           -- e.g. 'BLK-A-0402'
    unit_type        TEXT NOT NULL DEFAULT 'APARTMENT',
    occupancy_status TEXT NOT NULL DEFAULT 'VACANT'
                     CHECK (occupancy_status IN ('OWNER_OCCUPIED','TENANT_OCCUPIED','VACANT')),
    parking_slot     TEXT,
    UNIQUE (society_id, canonical_code)
);

-- 3. Users & Statutory Member Register (Sec. 15-18, Form-X/XI/XII)
CREATE TABLE IF NOT EXISTS users (
    id                      TEXT PRIMARY KEY,
    society_id              TEXT REFERENCES societies(id) ON DELETE CASCADE,
    unit_id                 TEXT REFERENCES units(id) ON DELETE SET NULL,
    member_serial_no        TEXT,             -- Form-XII & Form-XI serial
    full_name               TEXT NOT NULL,
    father_or_spouse_name   TEXT,             -- Rule 11(1) Form-X
    date_of_birth           TEXT,             -- must be >= 21 yrs at admission (Sec. 16(i))
    occupation              TEXT,
    qualification           TEXT,             -- Educational/Professional Qualification (Haryana Portal KYC)
    aadhaar_number          TEXT,             -- 12-digit Aadhaar UID (Sec. 21(5) KYC)
    permanent_address       TEXT,
    residential_address     TEXT,
    id_proof_path           TEXT,             -- Sec. 21(5) identity/address proof
    profile_photo_path      TEXT,             -- Optional member profile photo
    mobile_number           TEXT NOT NULL,
    email                   TEXT NOT NULL,
    role                    TEXT NOT NULL DEFAULT 'MEMBER'
                            CHECK (role IN ('SUPER_ADMIN','SOCIETY_ADMIN','DATA_OPERATOR','MEMBER')),
    membership_category     TEXT
                            CHECK (membership_category IN ('FOUNDER','LIFE','ORDINARY','ASSOCIATE','TENURE','HONORARY','NONE')),
    fee_instrument_ref      TEXT,             -- Rule 11(1) non-cash bank instrument only
    sec16_declarations      TEXT,             -- Sec. 16(iv) three attestations
    admission_date          TEXT,
    register_entry_due_date TEXT,             -- admission_date + 15 days (Sec. 18(1))
    cessation_date          TEXT,
    cessation_reason        TEXT,             -- Sec. 21
    password_hash           TEXT,             -- NULL until account is claimed
    account_status          TEXT NOT NULL DEFAULT 'PENDING'
                            CHECK (account_status IN ('PENDING','ACTIVE','SUSPENDED','CEASED')),
    theme_preference        TEXT NOT NULL DEFAULT 'retro-paper',
    is_public_contact_optin INTEGER NOT NULL DEFAULT 0, -- 4.1 privacy guardrail
    created_at              TEXT NOT NULL
);
CREATE UNIQUE INDEX IF NOT EXISTS idx_users_society_mobile
    ON users(society_id, mobile_number);
CREATE UNIQUE INDEX IF NOT EXISTS idx_users_society_email
    ON users(society_id, email);

-- 4. Governing Body & Committee Roster (Sec. 34, Form-XVII series)
CREATE TABLE IF NOT EXISTS committee_members (
    id                    TEXT PRIMARY KEY,
    society_id            TEXT NOT NULL REFERENCES societies(id) ON DELETE CASCADE,
    user_id               TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    designation           TEXT NOT NULL
                          CHECK (designation IN ('PRESIDENT','VICE_PRESIDENT','GENERAL_SECRETARY',
                                                 'JOINT_SECRETARY','TREASURER','EXECUTIVE_MEMBER')),
    portfolio             TEXT,
    selection_mode        TEXT NOT NULL
                          CHECK (selection_mode IN ('ELECTED_GBM','ELECTED_COLLEGIUM','NOMINATED_COOPTED')),
    election_or_cooption_ref TEXT,            -- GB-RES-2026-04 style reference
    term_start_date       TEXT NOT NULL,
    term_end_date         TEXT NOT NULL,      -- max 3 years (Sec. 34(3))
    statutory_form_type   TEXT NOT NULL DEFAULT 'FORM_XVII',
    filing_due_date       TEXT NOT NULL,      -- term_start + 30 days (Sec. 34(2), Rule 19)
    filed_with_registrar_on TEXT,
    is_active             INTEGER NOT NULL DEFAULT 1,
    public_bio            TEXT,
    public_contact_email  TEXT,
    created_at            TEXT NOT NULL
);

-- 5. Public Committee Civic Initiatives & Manifesto Progress Ledger
CREATE TABLE IF NOT EXISTS committee_initiatives (
    id                        TEXT PRIMARY KEY,
    society_id                TEXT NOT NULL REFERENCES societies(id) ON DELETE CASCADE,
    title                     TEXT NOT NULL,
    category                  TEXT NOT NULL,
    summary                   TEXT NOT NULL,
    resolution_reference      TEXT,           -- e.g. 'GB-RES-2026-04' (Sec. 37)
    authorizing_document_id   TEXT,
    status                    TEXT NOT NULL DEFAULT 'PROPOSED'
                              CHECK (status IN ('PROPOSED','APPROVED','IN_PROGRESS','COMPLETED')),
    completion_pct            INTEGER NOT NULL DEFAULT 0
                              CHECK (completion_pct BETWEEN 0 AND 100),
    milestone_notes           TEXT,
    lead_committee_member_id  TEXT REFERENCES committee_members(id),
    is_public                 INTEGER NOT NULL DEFAULT 1,
    created_at                TEXT NOT NULL,
    updated_at                TEXT NOT NULL
);

-- 6. Graph Edges (Society Entity, Infrastructure Dependency & Workflow DAG)
CREATE TABLE IF NOT EXISTS graph_edges (
    id           TEXT PRIMARY KEY,
    society_id   TEXT NOT NULL REFERENCES societies(id) ON DELETE CASCADE,
    graph_domain TEXT NOT NULL
                 CHECK (graph_domain IN ('SOCIETY_ENTITY','INFRASTRUCTURE','WORKFLOW_DAG')),
    source_type  TEXT NOT NULL,
    source_id    TEXT NOT NULL,
    edge_label   TEXT NOT NULL,
    target_type  TEXT NOT NULL,
    target_id    TEXT NOT NULL,
    metadata     TEXT NOT NULL DEFAULT '{}',
    valid_from   TEXT NOT NULL,
    valid_to     TEXT
);
CREATE INDEX IF NOT EXISTS idx_graph_edges_src ON graph_edges(society_id, graph_domain, source_id);
CREATE INDEX IF NOT EXISTS idx_graph_edges_tgt ON graph_edges(society_id, graph_domain, target_id);

-- 7. Versioned Documents & Handwritten MoM (Sec. 37)
CREATE TABLE IF NOT EXISTS documents (
    id                       TEXT PRIMARY KEY,
    society_id               TEXT NOT NULL REFERENCES societies(id) ON DELETE CASCADE,
    doc_category             TEXT NOT NULL,   -- MOM_GB, MOM_GBM, MOM_COLLEGIUM, BYE_LAW, CIRCULAR...
    title                    TEXT NOT NULL,
    meeting_date             TEXT,
    quorum_present           INTEGER,         -- Rule 16: >= 40% check
    quorum_required          INTEGER,
    chairman_signed          INTEGER NOT NULL DEFAULT 0,  -- Sec. 37(2)
    secretary_signed         INTEGER NOT NULL DEFAULT 0,  -- Sec. 37(2)
    chairman_signed_by       TEXT REFERENCES users(id),   -- Sec. 37(2) identity
    chairman_signed_at       TEXT,
    secretary_signed_by      TEXT REFERENCES users(id),
    secretary_signed_at      TEXT,
    confirmed_in_next_meeting_date TEXT,                 -- Sec. 37(3)
    current_version_num      INTEGER NOT NULL DEFAULT 1,
    visibility               TEXT NOT NULL DEFAULT 'MEMBERS_ONLY'
                             CHECK (visibility IN ('PUBLIC','MEMBERS_ONLY','COMMITTEE_ONLY')),
    search_text              TEXT,
    created_by               TEXT NOT NULL REFERENCES users(id),
    created_at               TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS document_versions (
    id               TEXT PRIMARY KEY,
    document_id      TEXT NOT NULL REFERENCES documents(id) ON DELETE CASCADE,
    version_number   INTEGER NOT NULL,
    storage_path     TEXT NOT NULL,
    raw_source_path  TEXT,                    -- raw mobile camera scans retained
    mime_type        TEXT NOT NULL,
    file_size_bytes  INTEGER NOT NULL,
    sha256_checksum  TEXT NOT NULL,
    change_summary   TEXT NOT NULL,
    typed_transcript TEXT,
    approval_status  TEXT NOT NULL DEFAULT 'DRAFT'
                     CHECK (approval_status IN ('DRAFT','APPROVED','SUPERSEDED')),
    uploaded_by      TEXT NOT NULL REFERENCES users(id),
    approved_by      TEXT REFERENCES users(id),
    created_at       TEXT NOT NULL,
    UNIQUE (document_id, version_number)
);

-- 8. Announcements
CREATE TABLE IF NOT EXISTS announcements (
    id                 TEXT PRIMARY KEY,
    society_id         TEXT NOT NULL REFERENCES societies(id) ON DELETE CASCADE,
    slug               TEXT NOT NULL,
    title              TEXT NOT NULL,
    body_markdown      TEXT NOT NULL,
    priority           TEXT NOT NULL DEFAULT 'GENERAL'
                       CHECK (priority IN ('URGENT','SHUTDOWN','AGM_NOTICE','GENERAL','EVENT')),
    is_public          INTEGER NOT NULL DEFAULT 0,
    is_pinned          INTEGER NOT NULL DEFAULT 0,
    -- Lifecycle is orthogonal to the is_public audience switch:
    -- DRAFT (admin only) -> PUBLISHED (visible per is_public) -> WITHDRAWN
    -- (retained forever, hidden from every public surface; never deleted).
    status             TEXT NOT NULL DEFAULT 'PUBLISHED'
                       CHECK (status IN ('DRAFT','PUBLISHED','WITHDRAWN')),
    withdrawn_at       TEXT,
    withdrawn_by       TEXT REFERENCES users(id),
    withdraw_reason    TEXT,
    attachment_doc_id  TEXT REFERENCES documents(id),
    published_by       TEXT NOT NULL REFERENCES users(id),
    published_at       TEXT NOT NULL,
    UNIQUE (society_id, slug)
);

-- 8a. Notice endorsements -- publication gate. A notice goes live only after
-- two distinct office-bearers have signed it (policy rule modelled on the
-- Rule 23 two-bearer verification; issuance authority HRRS Sec. 10(2)/Sec. 34).
CREATE TABLE IF NOT EXISTS notice_endorsements (
    id               TEXT PRIMARY KEY,
    announcement_id  TEXT NOT NULL REFERENCES announcements(id) ON DELETE CASCADE,
    user_id          TEXT NOT NULL REFERENCES users(id),
    designation      TEXT NOT NULL,
    endorsed_at      TEXT NOT NULL,
    UNIQUE (announcement_id, user_id)
);
CREATE INDEX IF NOT EXISTS idx_notice_endorsements_ann
    ON notice_endorsements (announcement_id);
CREATE INDEX IF NOT EXISTS idx_notice_endorsements_user
    ON notice_endorsements (user_id);

-- 8b. Annual membership-change resolution (Form-XV). HRRS Sec. 18(3)-(4) +
-- Rule 13: every financial year the Society files an updated list of members
-- with the District Registrar, separately showing inclusions and deletions;
-- Sec. 50(1)(i) requires President + Secretary certification; Rule 24(2)
-- sets the deadline (FY close + 60 days, or AGM + 30 days, whichever earlier).
-- One row per FY. The change lists are snapshotted as JSON on generate and
-- frozen at ADOPTED so later register edits never rewrite a filed return.
CREATE TABLE IF NOT EXISTS membership_change_resolutions (
    id                     TEXT PRIMARY KEY,
    society_id             TEXT NOT NULL REFERENCES societies(id) ON DELETE CASCADE,
    fy                     TEXT NOT NULL,          -- 'YYYY-YY' (Apr-Mar)
    resolution_no          TEXT,                   -- GB-RES-YYYY-n
    -- DRAFT (regenerable) -> ADOPTED (2 sign-offs, snapshot frozen) -> FILED
    status                 TEXT NOT NULL DEFAULT 'DRAFT'
                           CHECK (status IN ('DRAFT','ADOPTED','FILED')),
    snapshot_json          TEXT NOT NULL,          -- frozen Form-XV change sets
    president_signed_by    TEXT REFERENCES users(id),
    president_signed_at    TEXT,
    secretary_signed_by    TEXT REFERENCES users(id),
    secretary_signed_at    TEXT,
    adopted_at             TEXT,
    filed_at               TEXT,
    filing_mode            TEXT CHECK (filing_mode IN ('PHYSICAL','ELECTRONIC')),
    filing_ack             TEXT,                   -- acknowledgment / serial no.
    created_by             TEXT NOT NULL REFERENCES users(id),
    created_at             TEXT NOT NULL,
    UNIQUE (society_id, fy)
);

-- 9. Helpdesk / Complaint Tickets (zero billing)
CREATE TABLE IF NOT EXISTS tickets (
    id                     TEXT PRIMARY KEY,
    society_id             TEXT NOT NULL REFERENCES societies(id) ON DELETE CASCADE,
    ticket_number          INTEGER NOT NULL,
    unit_id                TEXT REFERENCES units(id),
    infra_node_id          TEXT,              -- Graph Model B anchor
    raised_by              TEXT NOT NULL REFERENCES users(id),
    assigned_to            TEXT REFERENCES users(id),
    category               TEXT NOT NULL,
    location_scope         TEXT NOT NULL DEFAULT 'COMMON_AREA'
                           CHECK (location_scope IN ('UNIT','COMMON_AREA')),
    subject                TEXT NOT NULL,
    description            TEXT NOT NULL,
    status                 TEXT NOT NULL DEFAULT 'OPEN'
                           CHECK (status IN ('OPEN','ACKNOWLEDGED','IN_PROGRESS',
                                             'AWAITING_CONFIRMATION','RESOLVED','REOPENED')),
    priority               TEXT NOT NULL DEFAULT 'MEDIUM'
                           CHECK (priority IN ('LOW','MEDIUM','HIGH','URGENT')),
    cluster_root_ticket_id TEXT REFERENCES tickets(id),
    work_log               TEXT NOT NULL DEFAULT '[]',
    feedback_rating        INTEGER,
    created_at             TEXT NOT NULL,
    resolved_at            TEXT,
    UNIQUE (society_id, ticket_number)
);

-- 10. Immutable statutory & operational audit log
CREATE TABLE IF NOT EXISTS audit_logs (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    society_id  TEXT,
    actor_id    TEXT,
    action      TEXT NOT NULL,
    rule_ref    TEXT NOT NULL,                -- e.g. 'HRRS_ACT_2012_SEC_18_1 | RULE_12_FORM_XII'
    entity_type TEXT NOT NULL,
    entity_id   TEXT,
    diff_payload TEXT NOT NULL DEFAULT '{}',
    ip_address  TEXT,
    prev_hash   TEXT,
    entry_hash  TEXT,
    created_at  TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_audit_entity ON audit_logs(entity_type, entity_id);

-- 11. Server-side sessions (spec 9.1: HttpOnly, SameSite=Lax signed cookies;
--     the raw token never touches the database, only its SHA-256 hash).
CREATE TABLE IF NOT EXISTS sessions (
    id            TEXT PRIMARY KEY,
    user_id       TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    token_hash    TEXT NOT NULL UNIQUE,
    csrf_token    TEXT NOT NULL,
    ip_address    TEXT,
    created_at    TEXT NOT NULL,
    expires_at    TEXT NOT NULL,
    last_seen_at  TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_sessions_user ON sessions(user_id);

-- 12. Password reset tokens (no SMS OTP -- email magic token or in-person code)
CREATE TABLE IF NOT EXISTS reset_tokens (
    id         TEXT PRIMARY KEY,
    user_id    TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    token_hash TEXT NOT NULL,
    expires_at TEXT NOT NULL,
    used_at    TEXT,
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_reset_tokens_user ON reset_tokens(user_id);

-- 13. Self-service Form-X admission queue (spec 2.2 onboarding workflow 2)
CREATE TABLE IF NOT EXISTS form_x_applications (
    id                    TEXT PRIMARY KEY,
    society_id            TEXT NOT NULL REFERENCES societies(id) ON DELETE CASCADE,
    applicant_name        TEXT NOT NULL,
    father_or_spouse_name TEXT NOT NULL,
    date_of_birth         TEXT NOT NULL,
    occupation            TEXT,
    qualification         TEXT,               -- Optional Educational/Professional Qualification
    aadhaar_number        TEXT,               -- Optional 12-digit Aadhaar UID
    membership_category   TEXT NOT NULL,
    flat_id               TEXT NOT NULL,
    mobile_number         TEXT NOT NULL,
    email                 TEXT NOT NULL,
    permanent_address     TEXT NOT NULL,
    residential_address   TEXT NOT NULL,
    fee_instrument_ref    TEXT NOT NULL,      -- Rule 11(1): cash strictly disabled
    sec16_declarations    TEXT NOT NULL,      -- Sec. 16(iv): three attestations
    aims_subscribed       INTEGER NOT NULL DEFAULT 0, -- Sec. 16(ii)/20(1)
    proof_filename        TEXT,
    id_proof_path         TEXT,
    photo_filename        TEXT,               -- Passport-size photograph of the applicant
    photo_path            TEXT,               -- Sec. 21(5): statutory photograph on record
    status                TEXT NOT NULL DEFAULT 'PENDING_VERIFICATION'
                          CHECK (status IN ('PENDING_VERIFICATION','APPROVED','REJECTED')),
    reviewed_by           TEXT REFERENCES users(id),
    reviewed_at           TEXT,
    rejection_reason      TEXT,
    created_at            TEXT NOT NULL
);

-- 14. Member Payment & Deposit Receipts Archive (Rule 11(1) digital convenience ledger)
CREATE TABLE IF NOT EXISTS member_receipts (
    id                TEXT PRIMARY KEY,
    society_id        TEXT NOT NULL REFERENCES societies(id) ON DELETE CASCADE,
    user_id           TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    unit_id           TEXT REFERENCES units(id),
    title             TEXT NOT NULL,
    receipt_category  TEXT NOT NULL DEFAULT 'MAINTENANCE',
    receipt_date      TEXT NOT NULL,
    amount            REAL,
    payment_ref       TEXT,
    storage_path      TEXT NOT NULL,
    original_filename TEXT NOT NULL,
    mime_type         TEXT NOT NULL,
    sha256_checksum   TEXT NOT NULL,
    notes             TEXT,
    created_at        TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_member_receipts_user ON member_receipts(user_id);
CREATE INDEX IF NOT EXISTS idx_member_receipts_unit ON member_receipts(unit_id);
CREATE INDEX IF NOT EXISTS idx_member_receipts_society ON member_receipts(society_id);

-- Statutory filing / SLA countdown helper view (Sec. 18(1), Sec. 34(2), Rule 19)
CREATE VIEW IF NOT EXISTS v_statutory_countdowns AS
SELECT 'FORM_XII' AS form_ref,
       id AS entity_id,
       full_name AS label,
       register_entry_due_date AS due_date,
       CASE WHEN register_entry_due_date IS NULL THEN 'NOT_APPLICABLE'
            WHEN date(register_entry_due_date) < date('now') THEN 'OVERDUE'
            WHEN CAST((unixepoch(date(register_entry_due_date)) - unixepoch(date('now'))) / 86400 AS INTEGER) <= 3 THEN 'CRITICAL'
            ELSE 'ON_TRACK' END AS health,
       'HRRS_ACT_2012_SEC_18_1 | RULE_12_FORM_XII' AS rule_ref
FROM users
WHERE register_entry_due_date IS NOT NULL AND account_status IN ('ACTIVE', 'PENDING')
UNION ALL
SELECT 'FORM_XVII', id, designation || ' - ' || IFNULL(portfolio,''),
       filing_due_date,
       CASE WHEN filed_with_registrar_on IS NOT NULL THEN 'FILED'
            WHEN date(filing_due_date) < date('now') THEN 'OVERDUE'
            WHEN CAST((unixepoch(date(filing_due_date)) - unixepoch(date('now'))) / 86400 AS INTEGER) <= 3 THEN 'CRITICAL'
            ELSE 'DUE_SOON' END,
       'HRRS_ACT_2012_SEC_34_2 | RULE_19_FORM_XVII'
FROM committee_members
WHERE is_active = 1 AND filed_with_registrar_on IS NULL;

-- ============================================================================
-- 14. Enterprise Database Integrity & Validation Triggers (HRRS Statutory Invariants)
-- ============================================================================

-- Users: Mobile length >= 10, valid email, Aadhaar 12-digit numeric, age >= 21
CREATE TRIGGER IF NOT EXISTS trg_users_validate_ins
BEFORE INSERT ON users
BEGIN
    SELECT CASE
        WHEN length(replace(replace(replace(NEW.mobile_number, ' ', ''), '+', ''), '-', '')) < 10
        THEN RAISE(ABORT, 'Sec. 18(1): Mobile number must contain at least 10 digits')
        WHEN NEW.email NOT LIKE '%@%.%'
        THEN RAISE(ABORT, 'Sec. 18(1): Email format is invalid')
        WHEN NEW.aadhaar_number IS NOT NULL AND length(replace(replace(NEW.aadhaar_number, ' ', ''), '-', '')) != 12
        THEN RAISE(ABORT, 'Sec. 21(5): Aadhaar number must be exactly 12 digits')
        WHEN NEW.aadhaar_number IS NOT NULL AND length(replace(replace(NEW.aadhaar_number, ' ', ''), '-', '')) = 12
             AND replace(replace(NEW.aadhaar_number, ' ', ''), '-', '') NOT GLOB '[0-9][0-9][0-9][0-9][0-9][0-9][0-9][0-9][0-9][0-9][0-9][0-9]'
        THEN RAISE(ABORT, 'Sec. 21(5): Aadhaar number must contain only numeric digits')
        WHEN NEW.date_of_birth IS NOT NULL AND date(NEW.date_of_birth) > date('now', '-21 years')
        THEN RAISE(ABORT, 'Sec. 16(i): Member must have completed 21 years of age')
    END;
END;

CREATE TRIGGER IF NOT EXISTS trg_users_validate_upd
BEFORE UPDATE ON users
BEGIN
    SELECT CASE
        WHEN length(replace(replace(replace(NEW.mobile_number, ' ', ''), '+', ''), '-', '')) < 10
        THEN RAISE(ABORT, 'Sec. 18(1): Mobile number must contain at least 10 digits')
        WHEN NEW.email NOT LIKE '%@%.%'
        THEN RAISE(ABORT, 'Sec. 18(1): Email format is invalid')
        WHEN NEW.aadhaar_number IS NOT NULL AND length(replace(replace(NEW.aadhaar_number, ' ', ''), '-', '')) != 12
        THEN RAISE(ABORT, 'Sec. 21(5): Aadhaar number must be exactly 12 digits')
        WHEN NEW.aadhaar_number IS NOT NULL AND length(replace(replace(NEW.aadhaar_number, ' ', ''), '-', '')) = 12
             AND replace(replace(NEW.aadhaar_number, ' ', ''), '-', '') NOT GLOB '[0-9][0-9][0-9][0-9][0-9][0-9][0-9][0-9][0-9][0-9][0-9][0-9]'
        THEN RAISE(ABORT, 'Sec. 21(5): Aadhaar number must contain only numeric digits')
        WHEN NEW.date_of_birth IS NOT NULL AND date(NEW.date_of_birth) > date('now', '-21 years')
        THEN RAISE(ABORT, 'Sec. 16(i): Member must have completed 21 years of age')
    END;
END;

-- Form-X Applications: Minimum age 21, no cash instruments, mobile >= 10, valid email
CREATE TRIGGER IF NOT EXISTS trg_form_x_validate_ins
BEFORE INSERT ON form_x_applications
BEGIN
    SELECT CASE
        WHEN date(NEW.date_of_birth) > date('now', '-21 years')
        THEN RAISE(ABORT, 'Sec. 16(i): Form-X applicant must have completed 21 years of age')
        WHEN length(replace(replace(replace(NEW.mobile_number, ' ', ''), '+', ''), '-', '')) < 10
        THEN RAISE(ABORT, 'Sec. 18(1): Mobile number must contain at least 10 digits')
        WHEN NEW.email NOT LIKE '%@%.%'
        THEN RAISE(ABORT, 'Sec. 18(1): Email format is invalid')
        WHEN NEW.fee_instrument_ref LIKE '%"type":"CASH"%'
        THEN RAISE(ABORT, 'Rule 11(1): Cash instrument strictly prohibited for admission fees')
        WHEN NEW.aadhaar_number IS NOT NULL AND length(replace(replace(NEW.aadhaar_number, ' ', ''), '-', '')) != 12
        THEN RAISE(ABORT, 'Sec. 21(5): Aadhaar number must be exactly 12 digits')
        WHEN NEW.membership_category NOT IN ('FOUNDER','LIFE','ORDINARY','ASSOCIATE','TENURE','HONORARY')
        THEN RAISE(ABORT, 'Sec. 15: Invalid statutory membership category')
    END;
END;

-- Tickets: Subject min 5 chars, Description min 10 chars, Feedback 1-5
CREATE TRIGGER IF NOT EXISTS trg_tickets_validate_ins
BEFORE INSERT ON tickets
BEGIN
    SELECT CASE
        WHEN length(trim(NEW.subject)) < 5
        THEN RAISE(ABORT, 'Helpdesk SLA: Ticket subject must be at least 5 characters')
        WHEN length(trim(NEW.description)) < 10
        THEN RAISE(ABORT, 'Helpdesk SLA: Ticket description must be at least 10 characters')
        WHEN NEW.feedback_rating IS NOT NULL AND (NEW.feedback_rating < 1 OR NEW.feedback_rating > 5)
        THEN RAISE(ABORT, 'Helpdesk SLA: Feedback rating must be between 1 and 5')
    END;
END;

-- Announcements: Title min 3 chars, Body min 5 chars
CREATE TRIGGER IF NOT EXISTS trg_announcements_validate_ins
BEFORE INSERT ON announcements
BEGIN
    SELECT CASE
        WHEN length(trim(NEW.title)) < 3
        THEN RAISE(ABORT, 'Sec. 10(2): Notice title must be at least 3 characters')
        WHEN length(trim(NEW.body_markdown)) < 5
        THEN RAISE(ABORT, 'Sec. 10(2): Notice body must be at least 5 characters')
    END;
END;

CREATE TRIGGER IF NOT EXISTS trg_announcements_validate_upd
BEFORE UPDATE ON announcements
BEGIN
    SELECT CASE
        WHEN length(trim(NEW.title)) < 3
        THEN RAISE(ABORT, 'Sec. 10(2): Notice title must be at least 3 characters')
        WHEN length(trim(NEW.body_markdown)) < 5
        THEN RAISE(ABORT, 'Sec. 10(2): Notice body must be at least 5 characters')
    END;
END;

-- Committee Members: Term end >= term start
CREATE TRIGGER IF NOT EXISTS trg_committee_validate_ins
BEFORE INSERT ON committee_members
BEGIN
    SELECT CASE
        WHEN date(NEW.term_end_date) < date(NEW.term_start_date)
        THEN RAISE(ABORT, 'Sec. 34(3): Term end date cannot precede term start date')
    END;
END;

-- ============================================================================
-- 15. Performance Index Optimization (Foreign Key Coverage & B-Tree Pathing)
-- ============================================================================

-- Foreign Key Coverage Indexes (Eliminate child table scans on parent operations)
CREATE INDEX IF NOT EXISTS idx_units_society ON units(society_id);
CREATE INDEX IF NOT EXISTS idx_users_unit ON users(unit_id);
CREATE INDEX IF NOT EXISTS idx_users_society ON users(society_id);
CREATE INDEX IF NOT EXISTS idx_users_lower_email ON users(lower(email));
CREATE INDEX IF NOT EXISTS idx_users_mobile ON users(mobile_number);
CREATE INDEX IF NOT EXISTS idx_users_serial ON users(member_serial_no COLLATE NOCASE);
CREATE INDEX IF NOT EXISTS idx_committee_society ON committee_members(society_id);
CREATE INDEX IF NOT EXISTS idx_committee_user ON committee_members(user_id);
CREATE INDEX IF NOT EXISTS idx_committee_active_designation ON committee_members(is_active, designation);
CREATE INDEX IF NOT EXISTS idx_initiatives_society ON committee_initiatives(society_id);
CREATE INDEX IF NOT EXISTS idx_initiatives_lead ON committee_initiatives(lead_committee_member_id);
CREATE INDEX IF NOT EXISTS idx_documents_society ON documents(society_id);
CREATE INDEX IF NOT EXISTS idx_documents_created_by ON documents(created_by);
-- Signer-identity indexes live in db.py after the column migration: on an
-- existing database executescript runs CREATE TABLE IF NOT EXISTS (a no-op)
-- before the ALTERs, so an index on the new columns would fail here.
CREATE INDEX IF NOT EXISTS idx_doc_versions_doc_num ON document_versions(document_id, version_number);
CREATE INDEX IF NOT EXISTS idx_doc_versions_uploaded_by ON document_versions(uploaded_by);
CREATE INDEX IF NOT EXISTS idx_doc_versions_approved_by ON document_versions(approved_by);
CREATE INDEX IF NOT EXISTS idx_announcements_society ON announcements(society_id);
CREATE INDEX IF NOT EXISTS idx_announcements_published_by ON announcements(published_by);
CREATE INDEX IF NOT EXISTS idx_announcements_attachment ON announcements(attachment_doc_id);
CREATE INDEX IF NOT EXISTS idx_announcements_slug ON announcements(slug);
CREATE INDEX IF NOT EXISTS idx_announcements_public_published ON announcements(is_public, published_at DESC);
CREATE INDEX IF NOT EXISTS idx_tickets_society ON tickets(society_id);
CREATE INDEX IF NOT EXISTS idx_tickets_unit ON tickets(unit_id);
CREATE INDEX IF NOT EXISTS idx_tickets_raised_by ON tickets(raised_by, created_at DESC);
CREATE INDEX IF NOT EXISTS idx_tickets_assigned_to ON tickets(assigned_to);
CREATE INDEX IF NOT EXISTS idx_tickets_cluster ON tickets(cluster_root_ticket_id);
CREATE INDEX IF NOT EXISTS idx_tickets_status ON tickets(status, created_at DESC);
CREATE INDEX IF NOT EXISTS idx_form_x_society ON form_x_applications(society_id);
CREATE INDEX IF NOT EXISTS idx_form_x_reviewed_by ON form_x_applications(reviewed_by);
CREATE INDEX IF NOT EXISTS idx_form_x_status ON form_x_applications(status, created_at DESC);
-- Membership-change resolutions: table + indexes are both created in this
-- script, so on existing databases the index follows CREATE TABLE IF NOT
-- EXISTS and is safe here (unlike the signer columns, which are ALTERed
-- after executescript and therefore indexed in db.py).
CREATE INDEX IF NOT EXISTS idx_membership_resolutions_society
    ON membership_change_resolutions(society_id);
CREATE INDEX IF NOT EXISTS idx_membership_resolutions_status
    ON membership_change_resolutions(status, fy DESC);
CREATE INDEX IF NOT EXISTS idx_membership_resolutions_created_by
    ON membership_change_resolutions(created_by);
CREATE INDEX IF NOT EXISTS idx_membership_resolutions_president
    ON membership_change_resolutions(president_signed_by);
CREATE INDEX IF NOT EXISTS idx_membership_resolutions_secretary
    ON membership_change_resolutions(secretary_signed_by);

-- 16. Verified Local Service Providers & Resident Reviews Directory
CREATE TABLE IF NOT EXISTS service_providers (
    id                      TEXT PRIMARY KEY,
    society_id              TEXT NOT NULL REFERENCES societies(id) ON DELETE CASCADE,
    name                    TEXT NOT NULL,
    trade                   TEXT NOT NULL,
    trade_label             TEXT NOT NULL,
    mobile_number           TEXT NOT NULL,
    alternate_phone         TEXT,
    whatsapp_number         TEXT,
    service_area            TEXT NOT NULL DEFAULT 'Aanchal Vihar, Lohgarh, Pinjore',
    experience_years        INTEGER DEFAULT 1,
    daily_availability      TEXT DEFAULT '08:00 - 20:00 (Daily)',
    status                  TEXT NOT NULL DEFAULT 'ACTIVE'
                            CHECK (status IN ('PENDING_VERIFICATION', 'ACTIVE', 'SUSPENDED', 'REJECTED')),
    is_verified             INTEGER NOT NULL DEFAULT 0,
    verification_badge      TEXT,
    verified_by_user_id     TEXT REFERENCES users(id) ON DELETE SET NULL,
    verified_at             TEXT,
    recommended_by_user_id  TEXT REFERENCES users(id) ON DELETE SET NULL,
    recommended_by_name     TEXT,
    recommended_by_house    TEXT,
    initial_notes           TEXT,
    rating_avg              REAL NOT NULL DEFAULT 0.0,
    rating_count            INTEGER NOT NULL DEFAULT 0,
    created_at              TEXT NOT NULL,
    updated_at              TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS service_reviews (
    id                      TEXT PRIMARY KEY,
    society_id              TEXT NOT NULL REFERENCES societies(id) ON DELETE CASCADE,
    provider_id             TEXT NOT NULL REFERENCES service_providers(id) ON DELETE CASCADE,
    user_id                 TEXT REFERENCES users(id) ON DELETE SET NULL,
    reviewer_name           TEXT NOT NULL,
    reviewer_house          TEXT NOT NULL,
    rating_overall          INTEGER NOT NULL CHECK (rating_overall BETWEEN 1 AND 5),
    rating_quality          INTEGER CHECK (rating_quality BETWEEN 1 AND 5),
    rating_punctuality      INTEGER CHECK (rating_punctuality BETWEEN 1 AND 5),
    rating_pricing          INTEGER CHECK (rating_pricing BETWEEN 1 AND 5),
    review_title            TEXT,
    review_text             TEXT NOT NULL,
    work_done               TEXT,
    is_approved             INTEGER NOT NULL DEFAULT 1,
    created_at              TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_service_providers_society ON service_providers(society_id);
CREATE INDEX IF NOT EXISTS idx_service_providers_verified_by ON service_providers(verified_by_user_id);
CREATE INDEX IF NOT EXISTS idx_service_providers_recommended_by ON service_providers(recommended_by_user_id);
CREATE INDEX IF NOT EXISTS idx_service_providers_trade_status ON service_providers(trade, status);
CREATE INDEX IF NOT EXISTS idx_service_providers_rating ON service_providers(rating_avg DESC);

CREATE INDEX IF NOT EXISTS idx_service_reviews_society ON service_reviews(society_id);
CREATE INDEX IF NOT EXISTS idx_service_reviews_provider ON service_reviews(provider_id);
CREATE INDEX IF NOT EXISTS idx_service_reviews_user ON service_reviews(user_id);
