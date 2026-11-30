"""Self-healing production database bootstrap & data alignment.

Runs automatically on application startup (e.g. on Render, Docker, or fresh cloud deploys).
Ensures that regardless of whether the SQLite database is fresh or previously seeded:
1. Canonical society identity ('Aanchal Vihar Welfare Society') is active.
2. Units 3 to 838 exist with clean numeric formatting (no prefixes/suffixes).
3. 11 Governing Body cards (5 Elected with real members, 6 Nominated Awaited) are present.
4. Verified Service Providers Directory & resident reviews are fully populated.
5. The Proposal Notice for Verified Service Providers is published & pinned.
"""

from __future__ import annotations

import logging
import uuid

from . import config, db, security

logger = logging.getLogger("rwa.bootstrap")

AANCHAL_SOCIETY_NAME = "Aanchal Vihar Welfare Society"
AANCHAL_REG_NO = "HR-01-2023-01892"
AANCHAL_OFFICE = "Aanchal Vihar, Lohgarh, Pinjore, Panchkula, Haryana 134102"
AANCHAL_EMAIL = "office@aanchalvihar.org"
AANCHAL_PHONE = "+91 98728 56485"


def ensure_production_alignment() -> None:
    """Verifies and heals database alignment on application boot."""
    now_iso = db.utcnow()

    # 1. Verify / Heal Society Identity
    society = db.query_one("SELECT * FROM societies LIMIT 1")
    if not society:
        soc_id = str(uuid.uuid4())
        db.execute(
            """INSERT INTO societies
               (id, name, registration_number, registered_office_address,
                contact_email, contact_phone, active_member_count, config, created_at)
               VALUES (?, ?, ?, ?, ?, ?, 0, ?, ?)""",
            (soc_id, AANCHAL_SOCIETY_NAME, AANCHAL_REG_NO, AANCHAL_OFFICE,
             AANCHAL_EMAIL, AANCHAL_PHONE, db.to_json({"collegium_threshold": 300}), now_iso)
        )
        society_id = soc_id
    else:
        society_id = society["id"]
        if society["name"] != AANCHAL_SOCIETY_NAME:
            db.execute(
                """UPDATE societies SET
                    name = ?, registration_number = ?, registered_office_address = ?,
                    contact_email = ?, contact_phone = ?
                   WHERE id = ?""",
                (AANCHAL_SOCIETY_NAME, AANCHAL_REG_NO, AANCHAL_OFFICE,
                 AANCHAL_EMAIL, AANCHAL_PHONE, society_id)
            )

    # 2. Ensure Numerical Units 3 to 838 exist
    existing_codes = set(r["canonical_code"] for r in db.query_all("SELECT canonical_code FROM units"))
    # Clean non-numeric dummy units if any linger from Greenwood
    dummy_units = [c for c in existing_codes if not c.isdigit()]
    if dummy_units:
        with db.connection() as conn:
            conn.execute("PRAGMA foreign_keys = OFF")
            conn.execute("DELETE FROM member_receipts WHERE unit_id IN (SELECT id FROM units WHERE canonical_code NOT GLOB '[0-9]*')")
            conn.execute("DELETE FROM tickets WHERE unit_id IN (SELECT id FROM units WHERE canonical_code NOT GLOB '[0-9]*')")
            conn.execute("DELETE FROM graph_edges WHERE source_id IN (SELECT id FROM units WHERE canonical_code NOT GLOB '[0-9]*') OR target_id IN (SELECT id FROM units WHERE canonical_code NOT GLOB '[0-9]*')")
            conn.execute("UPDATE users SET unit_id = NULL WHERE unit_id IN (SELECT id FROM units WHERE canonical_code NOT GLOB '[0-9]*')")
            conn.execute("DELETE FROM units WHERE canonical_code NOT GLOB '[0-9]*'")

    # Seed plots 3 to 838
    new_units = []
    for num in range(3, 839):
        code_str = str(num)
        if code_str not in existing_codes:
            new_units.append((str(uuid.uuid4()), society_id, "", code_str, code_str, "HOUSE", "VACANT"))
    if new_units:
        with db.connection() as conn:
            conn.executemany(
                """INSERT INTO units (id, society_id, block_tower, unit_number, canonical_code, unit_type, occupancy_status)
                   VALUES (?, ?, ?, ?, ?, ?, ?)""",
                new_units
            )

    # Helper to resolve unit_id
    def _unit_id(code: str) -> str | None:
        r = db.query_one("SELECT id FROM units WHERE canonical_code = ?", (code,))
        return r["id"] if r else None

    # 3. Ensure Governing Body Members (5 Elected)
    pwd_hash = security.hash_password("Welcome@123")
    
    elected_roster = [
        ("Sh. Kiran Nath", "kiran.nath@aanchalvihar.org", "9896003465", "PRESIDENT", "81", "SOCIETY_ADMIN"),
        ("Sh. Manjeet Singh", "manjeet.singh@aanchalvihar.org", "9728580560", "VICE_PRESIDENT", "117", "SOCIETY_ADMIN"),
        ("Puneet Arora", "puneet.arora@aanchalvihar.org", "9872856485", "GENERAL_SECRETARY", "717", "SUPER_ADMIN"),
        ("Sh. Hari Krishan", "hari.krishan@aanchalvihar.org", "9811200004", "JOINT_SECRETARY", "312", "SOCIETY_ADMIN"),
        ("Sh. Rakesh Pal", "rakesh.pal@aanchalvihar.org", "9811200005", "TREASURER", "418", "SOCIETY_ADMIN"),
    ]

    for name, email, mobile, desig, house_no, role in elected_roster:
        u_id = _unit_id(house_no)
        if u_id:
            db.execute("UPDATE units SET occupancy_status = 'OWNER_OCCUPIED' WHERE id = ?", (u_id,))

        user = db.query_one("SELECT id FROM users WHERE email = ?", (email,))
        if user:
            user_id = user["id"]
            db.execute(
                """UPDATE users SET
                    unit_id = ?, full_name = ?, mobile_number = ?,
                    permanent_address = ?, residential_address = ?,
                    membership_category = 'ORDINARY', account_status = 'ACTIVE',
                    role = ?, password_hash = ?
                   WHERE id = ?""",
                (
                    u_id, name, mobile,
                    f"House No. {house_no}, Aanchal Vihar, Lohgarh, Pinjore, Panchkula, Haryana 134102",
                    f"House No. {house_no}, Aanchal Vihar, Lohgarh, Pinjore, Panchkula, Haryana 134102",
                    role, pwd_hash, user_id
                )
            )
        else:
            user_id = str(uuid.uuid4())
            db.execute(
                """INSERT INTO users (
                    id, society_id, unit_id, member_serial_no, full_name, father_or_spouse_name,
                    date_of_birth, mobile_number, email, password_hash, role, membership_category,
                    admission_date, account_status, residential_address, permanent_address, created_at
                ) VALUES (?, ?, ?, ?, ?, 'Sh. Member Guardian', '1980-01-01', ?, ?, ?, ?, 'ORDINARY', '2023-01-15', 'ACTIVE', ?, ?, ?)""",
                (
                    user_id, society_id, u_id, f"M-{house_no}", name, mobile, email, pwd_hash, role,
                    f"House No. {house_no}, Aanchal Vihar, Lohgarh, Pinjore",
                    f"House No. {house_no}, Aanchal Vihar, Lohgarh, Pinjore",
                    now_iso
                )
            )

        # Ensure active entry in committee_members
        cm = db.query_one("SELECT id FROM committee_members WHERE designation = ? AND is_active = 1", (desig,))
        if cm:
            db.execute("UPDATE committee_members SET user_id = ? WHERE id = ?", (user_id, cm["id"]))
        else:
            cm_id = str(uuid.uuid4())
            db.execute(
                """INSERT INTO committee_members (
                    id, society_id, user_id, designation, selection_mode,
                    election_or_cooption_ref, term_start_date, term_end_date,
                    statutory_form_type, filing_due_date, is_active, created_at
                ) VALUES (?, ?, ?, ?, 'ELECTED', 'AGM-2023-RES-01', '2023-11-23', '2026-11-22', 'FORM_XVII', '2023-12-08', 1, ?)""",
                (cm_id, society_id, user_id, desig, now_iso)
            )

    # Link admin@greenwoodrwa.in to House 717 for demo convenience if present
    u717 = _unit_id("717")
    if u717:
        db.execute("UPDATE users SET unit_id = ? WHERE email = 'admin@greenwoodrwa.in'", (u717,))

    # 4. Check & Seed Nominated Committee Members (Awaited) if missing
    nom_count = db.scalar("SELECT COUNT(*) FROM committee_members WHERE selection_mode = 'NOMINATED_COOPTED'", default=0)
    if nom_count < 6:
        try:
            from scripts import seed_nominated_members
            seed_nominated_members.run(db_path=config.DATABASE_PATH)
        except Exception as e:
            logger.warning("Could not run seed_nominated_members: %s", e)

    # 5. Check & Seed Service Providers & Proposal Notice if missing
    sp_count = db.scalar("SELECT COUNT(*) FROM service_providers", default=0)
    if sp_count == 0:
        try:
            from scripts import migrate_service_providers
            migrate_service_providers.run(db_path=config.DATABASE_PATH)
        except Exception as e:
            logger.warning("Could not run migrate_service_providers: %s", e)

    # 6. Ensure active member count is synced
    act_count = db.scalar("SELECT COUNT(*) FROM users WHERE account_status = 'ACTIVE' AND role != 'SUPER_ADMIN'", default=0)
    db.execute("UPDATE societies SET active_member_count = ? WHERE id = ?", (act_count, society_id))
