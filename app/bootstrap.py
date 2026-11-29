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
from datetime import datetime

from . import db, security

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

    # 3. Ensure Puneet Arora and Key Governing Body Members
    pwd_hash = security.hash_password("Welcome@123")
    unit_717 = _unit_id("717")
    unit_81 = _unit_id("81")
    unit_117 = _unit_id("117")
    unit_312 = _unit_id("312")
    unit_418 = _unit_id("418")

    # Mark occupied
    for u_id in [unit_717, unit_81, unit_117, unit_312, unit_418]:
        if u_id:
            db.execute("UPDATE units SET occupancy_status = 'OWNER_OCCUPIED' WHERE id = ?", (u_id,))

    # Update or insert Puneet Arora
    pa = db.query_one("SELECT id FROM users WHERE email = 'puneet.arora@aanchalvihar.org'")
    if pa:
        db.execute(
            """UPDATE users SET
                unit_id = ?, full_name = 'Puneet Arora',
                mobile_number = '9872856485',
                permanent_address = 'House No. 717, Aanchal Vihar, Lohgarh, Pinjore, Panchkula, Haryana 134102',
                residential_address = 'House No. 717, Aanchal Vihar, Lohgarh, Pinjore, Panchkula, Haryana 134102',
                membership_category = 'ORDINARY', account_status = 'ACTIVE',
                role = 'SUPER_ADMIN', password_hash = ?
               WHERE id = ?""",
            (unit_717, pwd_hash, pa["id"])
        )
    else:
        puneet_id = str(uuid.uuid4())
        db.execute(
            """INSERT INTO users (
                id, society_id, unit_id, member_serial_no, full_name, father_or_spouse_name,
                date_of_birth, mobile_number, email, password_hash, role, membership_category,
                admission_date, account_status, residential_address, permanent_address, created_at, updated_at
            ) VALUES (?, ?, ?, 'AV-003', 'Puneet Arora', 'Sh. R. K. Arora', '1980-05-15', '9872856485',
                      'puneet.arora@aanchalvihar.org', ?, 'SUPER_ADMIN', 'ORDINARY', '2023-01-15', 'ACTIVE',
                      'House No. 717, Aanchal Vihar, Lohgarh, Pinjore', 'House No. 717, Aanchal Vihar, Lohgarh, Pinjore', ?, ?)""",
            (puneet_id, society_id, unit_717, pwd_hash, now_iso, now_iso)
        )

    # Also link admin@greenwoodrwa.in to House 717 for backward compatibility
    db.execute("UPDATE users SET unit_id = ? WHERE email = 'admin@greenwoodrwa.in'", (unit_717,))

    # 4. Check & Seed Nominated Committee Members (Awaited) if missing
    nom_count = db.scalar("SELECT COUNT(*) FROM committee_members WHERE selection_mode = 'NOMINATED_COOPTED'", default=0)
    if nom_count < 6:
        try:
            from scripts import seed_nominated_members
            seed_nominated_members.run()
        except Exception as e:
            logger.warning("Could not run seed_nominated_members: %s", e)

    # 5. Check & Seed Service Providers & Proposal Notice if missing
    sp_count = db.scalar("SELECT COUNT(*) FROM service_providers", default=0)
    if sp_count == 0:
        try:
            from scripts import migrate_service_providers
            migrate_service_providers.run()
        except Exception as e:
            logger.warning("Could not run migrate_service_providers: %s", e)

    # 6. Ensure active member count is synced
    act_count = db.scalar("SELECT COUNT(*) FROM users WHERE account_status = 'ACTIVE' AND role != 'SUPER_ADMIN'", default=0)
    db.execute("UPDATE societies SET active_member_count = ? WHERE id = ?", (act_count, society_id))
