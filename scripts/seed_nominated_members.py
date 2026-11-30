"""Seed 6 Nominated (Awaited) Governing Body members into Aanchal Vihar RWA.
Total Governing Body: 5 Elected + 6 Nominated = 11 Cards.
"""
from __future__ import annotations

import sqlite3
import uuid

from app import config

DB_PATH = config.DATABASE_PATH


def run(db_path=None):
    target_path = db_path or DB_PATH
    con = sqlite3.connect(target_path)
    try:
        con.row_factory = sqlite3.Row
        con.execute("PRAGMA foreign_keys = ON")

        soc = con.execute("SELECT id FROM societies LIMIT 1").fetchone()
        if not soc:
            print("No society found.")
            return
        soc_id = soc["id"]

        nominees = [
            ("Sh. R. K. Sharma (Awaited)", "Civic Infrastructure & Roads", "505", "nominee.infra@aanchalvihar.org", "9810100001"),
            ("Smt. Sunita Verma (Awaited)", "Horticulture & Greenery", "512", "nominee.horticulture@aanchalvihar.org", "9810100002"),
            ("Sh. V. P. Gupta (Awaited)", "Security & CCTV Surveillance", "520", "nominee.security@aanchalvihar.org", "9810100003"),
            ("Sh. Rajinder Prasad (Awaited)", "Water Supply & Sanitation", "535", "nominee.water@aanchalvihar.org", "9810100004"),
            ("Sh. S. K. Malik (Awaited)", "Electrical Grid & Solar", "548", "nominee.power@aanchalvihar.org", "9810100005"),
            ("Adv. Ramesh Chander (Awaited)", "Legal & Statutory Compliance", "560", "nominee.legal@aanchalvihar.org", "9810100006"),
        ]

        # Nullify foreign key references from committee_initiatives before cleaning old nominees
        con.execute("UPDATE committee_initiatives SET lead_committee_member_id = NULL WHERE lead_committee_member_id IN (SELECT id FROM committee_members WHERE selection_mode = 'NOMINATED_COOPTED')")

        # Clean any previous nominee entries if rerunning
        existing_nominees = con.execute(
            "SELECT id, user_id FROM committee_members WHERE selection_mode = 'NOMINATED_COOPTED'"
        ).fetchall()
        for cm in existing_nominees:
            con.execute("DELETE FROM committee_members WHERE id = ?", (cm["id"],))
            con.execute("DELETE FROM users WHERE id = ?", (cm["user_id"],))

        now = "2026-11-22T17:00:00+00:00"

        for name, portfolio, unit_code, email, mobile in nominees:
            unit = con.execute("SELECT id FROM units WHERE canonical_code = ?", (unit_code,)).fetchone()
            unit_id = unit["id"] if unit else None
            user_id = str(uuid.uuid4())
            cm_id = str(uuid.uuid4())

            # Update unit to occupied
            if unit_id:
                con.execute("UPDATE units SET occupancy_status = 'OWNER_OCCUPIED' WHERE id = ?", (unit_id,))

            # Insert user
            con.execute(
                """INSERT INTO users (
                    id, society_id, unit_id, full_name, mobile_number, email,
                    role, membership_category, date_of_birth, occupation,
                    permanent_address, residential_address, fee_instrument_ref,
                    sec16_declarations, admission_date, account_status, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (
                    user_id, soc_id, unit_id, name, mobile, email,
                    "MEMBER", "ORDINARY", "1980-01-01", "Service / Professional",
                    f"House {unit_code}, Aanchal Vihar, Pinjore",
                    f"House {unit_code}, Aanchal Vihar, Pinjore",
                    "UPI-TRANSFER-2026",
                    '{"solvent":true,"citizen":true,"unsound_mind":false,"convicted":false}',
                    "2026-11-22", "ACTIVE", now
                )
            )

            # Insert committee member
            con.execute(
                """INSERT INTO committee_members (
                    id, society_id, user_id, designation, portfolio, selection_mode,
                    election_or_cooption_ref, term_start_date, term_end_date,
                    statutory_form_type, filing_due_date, filed_with_registrar_on,
                    is_active, public_bio, public_contact_email, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (
                    cm_id, soc_id, user_id, "EXECUTIVE_MEMBER", portfolio,
                    "NOMINATED_COOPTED", "Nomination Awaited (Sec. 34)",
                    "2026-11-22", "2029-11-21", "FORM_XVII_A", "2026-12-22",
                    None, 1,
                    f"Executive Member nominee for {portfolio}. Formal nomination and co-option in progress.",
                    None, now
                )
            )

        # Sync societies.active_member_count
        active_count = con.execute(
            "SELECT COUNT(*) FROM users WHERE society_id = ? AND account_status = 'ACTIVE' AND role != 'SUPER_ADMIN'",
            (soc_id,)
        ).fetchone()[0]
        con.execute("UPDATE societies SET active_member_count = ? WHERE id = ?", (active_count, soc_id))

        con.commit()

        total_cm = con.execute("SELECT COUNT(*) FROM committee_members WHERE is_active = 1").fetchone()[0]
        elected_cm = con.execute("SELECT COUNT(*) FROM committee_members WHERE selection_mode = 'ELECTED_GBM' AND is_active = 1").fetchone()[0]
        nominated_cm = con.execute("SELECT COUNT(*) FROM committee_members WHERE selection_mode = 'NOMINATED_COOPTED' AND is_active = 1").fetchone()[0]
        print(f"Successfully seeded! Total Committee: {total_cm} ({elected_cm} Elected, {nominated_cm} Nominated)")
        print(f"Active members synced: {active_count}")
    finally:
        con.close()


if __name__ == "__main__":
    run()
