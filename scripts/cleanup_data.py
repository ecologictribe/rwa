#!/usr/bin/env python3
"""
Aanchal Vihar Data Cleanup & Master Alignment Script.
Actions:
1. Purge dummy 64 apartment units (BLK-*); enforce units 3 to 838 with NO prefix/suffix.
2. Establish at least 5 Governing Body members in Aanchal Vihar:
   - President: Mr. Kiran Nath (House 101)
   - Vice-President: Mr. Manjeet Singh (House 205)
   - General Secretary: Mr. Puneet Arora (House 717)
   - Joint Secretary: Mr. Hari Krishan (House 312)
   - Treasurer: Mr. Rajneesh Pal (House 418)
3. Connect Puneet Arora (puneet.arora@aanchalvihar.org & admin@greenwoodrwa.in) to House 717.
4. Remove dummy test applicants and unlinked dummy records.
5. Synchronize societies.active_member_count with live active users for Invariant INV-01.
"""

import sys
import os

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from app import db, security


def cleanup_and_align():
    print("Beginning Aanchal Vihar data cleanup and master alignment...")

    with db.connection() as conn:
        conn.execute("PRAGMA foreign_keys = OFF")

        # 1. Purge non-numeric dummy units (BLK-A-*, BLK-B-*)
        conn.execute("DELETE FROM member_receipts WHERE unit_id IN (SELECT id FROM units WHERE canonical_code NOT GLOB '[0-9]*')")
        conn.execute("DELETE FROM tickets WHERE unit_id IN (SELECT id FROM units WHERE canonical_code NOT GLOB '[0-9]*')")
        conn.execute("DELETE FROM graph_edges WHERE source_id IN (SELECT id FROM units WHERE canonical_code NOT GLOB '[0-9]*') OR target_id IN (SELECT id FROM units WHERE canonical_code NOT GLOB '[0-9]*')")
        conn.execute("UPDATE users SET unit_id = NULL WHERE unit_id IN (SELECT id FROM units WHERE canonical_code NOT GLOB '[0-9]*')")
        conn.execute("DELETE FROM units WHERE canonical_code NOT GLOB '[0-9]*'")
        print("Deleted old dummy apartment units. Remaining units count:",
              conn.execute("SELECT COUNT(*) FROM units").fetchone()[0])

        # Ensure all remaining units (3-838) have clean metadata with NO prefixes or suffixes
        conn.execute("""
            UPDATE units
            SET block_tower = '',
                unit_number = canonical_code,
                unit_type = 'HOUSE'
            WHERE canonical_code GLOB '[0-9]*'
        """)

        # Ensure units 3 to 838 exist
        society = conn.execute("SELECT id FROM societies LIMIT 1").fetchone()
        society_id = society["id"] if society else "eab6c12f-081b-5511-8c66-a85e0cfc0038"

        existing_codes = set(r[0] for r in conn.execute("SELECT canonical_code FROM units").fetchall())
        for num in range(3, 839):
            code_str = str(num)
            if code_str not in existing_codes:
                import uuid
                uid = str(uuid.uuid4())
                conn.execute("""
                    INSERT INTO units (id, society_id, block_tower, unit_number, canonical_code, unit_type, occupancy_status)
                    VALUES (?, ?, '', ?, ?, 'HOUSE', 'VACANT')
                """, (uid, society_id, code_str, code_str))

        total_units = conn.execute("SELECT COUNT(*) FROM units").fetchone()[0]
        print(f"Total verified units: {total_units} (Plots 3 to 838)")

        # 2. Get Unit IDs for Governing Members
        def get_unit_id(code: str) -> str:
            r = conn.execute("SELECT id FROM units WHERE canonical_code = ?", (code,)).fetchone()
            if not r:
                raise ValueError(f"Unit {code} not found")
            return r["id"]

        unit_717_id = get_unit_id("717")
        unit_101_id = get_unit_id("101")
        unit_205_id = get_unit_id("205")
        unit_312_id = get_unit_id("312")
        unit_418_id = get_unit_id("418")
        unit_3_id   = get_unit_id("3")

        # Mark occupied
        for u_id in [unit_717_id, unit_101_id, unit_205_id, unit_312_id, unit_418_id, unit_3_id]:
            conn.execute("UPDATE units SET occupancy_status = 'OWNER_OCCUPIED' WHERE id = ?", (u_id,))

        # 3. Purge dummy test leap applicants & unneeded dummy records
        conn.execute("DELETE FROM form_x_applications WHERE applicant_name LIKE '%Leap%' OR email LIKE '%applicant_test%'")
        conn.execute("DELETE FROM users WHERE full_name LIKE '%Leap%' OR email LIKE '%applicant_test%'")

        # Purge inactive dummy committee members from Greenwood
        conn.execute("DELETE FROM committee_members WHERE is_active = 0")

        # 4. Configure Puneet Arora (House 717)
        pw_hash = security.hash_password("Welcome@123")
        now = db.utcnow()

        puneet_users = conn.execute("SELECT id, email FROM users WHERE full_name LIKE '%Puneet%' OR email LIKE '%puneet%' OR email = 'admin@greenwoodrwa.in'").fetchall()
        for pu in puneet_users:
            conn.execute("""
                UPDATE users
                SET unit_id = ?,
                    full_name = 'Puneet Arora',
                    permanent_address = 'House No. 717, Aanchal Vihar, Lohgarh, Pinjore, Panchkula, Haryana 134102',
                    residential_address = 'House No. 717, Aanchal Vihar, Lohgarh, Pinjore, Panchkula, Haryana 134102',
                    membership_category = 'ORDINARY',
                    account_status = 'ACTIVE'
                WHERE id = ?
            """, (unit_717_id, pu["id"]))
        print("Updated Puneet Arora profile and linked to House No. 717.")

        # Ensure Governing Body members exist and have proper units
        governing_roster = [
            ("Mr. Kiran Nath", "kiran.nath@aanchalvihar.org", "+919811200001", "PRESIDENT", unit_101_id, "101", "SOCIETY_ADMIN"),
            ("Mr. Manjeet Singh", "manjeet.singh@aanchalvihar.org", "+919811200002", "VICE_PRESIDENT", unit_205_id, "205", "SOCIETY_ADMIN"),
            ("Puneet Arora", "puneet.arora@aanchalvihar.org", "+919811200003", "GENERAL_SECRETARY", unit_717_id, "717", "SUPER_ADMIN"),
            ("Mr. Hari Krishan", "hari.krishan@aanchalvihar.org", "+919811200004", "JOINT_SECRETARY", unit_312_id, "312", "SOCIETY_ADMIN"),
            ("Mr. Rajneesh Pal", "rajneesh.pal@aanchalvihar.org", "+919811200005", "TREASURER", unit_418_id, "418", "SOCIETY_ADMIN"),
        ]

        for full_name, email, phone, desig, u_id, house_no, role in governing_roster:
            existing_user = conn.execute("SELECT id FROM users WHERE email = ?", (email,)).fetchone()
            if existing_user:
                u_id_val = existing_user["id"]
                conn.execute("""
                    UPDATE users
                    SET full_name = ?,
                        mobile_number = ?,
                        unit_id = ?,
                        role = ?,
                        membership_category = 'ORDINARY',
                        account_status = 'ACTIVE',
                        password_hash = ?,
                        permanent_address = ?,
                        residential_address = ?
                    WHERE id = ?
                """, (
                    full_name, phone, u_id, role, pw_hash,
                    f"House No. {house_no}, Aanchal Vihar, Lohgarh, Pinjore, Panchkula, Haryana 134102",
                    f"House No. {house_no}, Aanchal Vihar, Lohgarh, Pinjore, Panchkula, Haryana 134102",
                    u_id_val
                ))
            else:
                import uuid
                u_id_val = str(uuid.uuid4())
                conn.execute("""
                    INSERT INTO users (
                        id, society_id, unit_id, member_serial_no, full_name, mobile_number, email,
                        role, membership_category, account_status, password_hash, permanent_address,
                        residential_address, created_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'ORDINARY', 'ACTIVE', ?, ?, ?, ?)
                """, (
                    u_id_val, society_id, u_id, f"M-{house_no}", full_name, phone, email,
                    role, pw_hash,
                    f"House No. {house_no}, Aanchal Vihar, Lohgarh, Pinjore, Panchkula, Haryana 134102",
                    f"House No. {house_no}, Aanchal Vihar, Lohgarh, Pinjore, Panchkula, Haryana 134102",
                    now
                ))

            # Ensure committee_members table has entry
            cm_existing = conn.execute("SELECT id FROM committee_members WHERE user_id = ? AND is_active = 1", (u_id_val,)).fetchone()
            if not cm_existing:
                import uuid
                cm_id = str(uuid.uuid4())
                conn.execute("""
                    INSERT INTO committee_members (
                        id, society_id, user_id, designation, selection_mode,
                        term_start_date, term_end_date, statutory_form_type, filing_due_date,
                        is_active, created_at
                    ) VALUES (?, ?, ?, ?, 'ELECTED_GBM', '2026-11-22', '2029-11-21', 'FORM_XVII', '2026-12-22', 1, ?)
                """, (cm_id, society_id, u_id_val, desig, now))

        # Also preserve operator and resident-0 for smoke tests mapped to House 3
        res0 = conn.execute("SELECT id FROM users WHERE email = 'resident-0@greenwoodrwa.in'").fetchone()
        if res0:
            conn.execute("UPDATE users SET unit_id = ?, membership_category = 'ORDINARY' WHERE id = ?", (unit_3_id, res0["id"]))

        # Reassign documents, announcements, and tickets to Puneet Arora
        puneet_id = conn.execute("SELECT id FROM users WHERE email = 'puneet.arora@aanchalvihar.org'").fetchone()["id"]
        conn.execute("UPDATE announcements SET published_by = ?", (puneet_id,))
        conn.execute("UPDATE documents SET created_by = ?", (puneet_id,))
        conn.execute("UPDATE document_versions SET uploaded_by = ?, approved_by = ?", (puneet_id, puneet_id))
        conn.execute("UPDATE form_x_applications SET reviewed_by = ? WHERE reviewed_by IS NOT NULL", (puneet_id,))
        conn.execute("UPDATE tickets SET assigned_to = ? WHERE assigned_to IS NOT NULL", (puneet_id,))
        conn.execute("UPDATE tickets SET raised_by = ? WHERE raised_by NOT IN (SELECT id FROM users)", (puneet_id,))

        # Remove remaining dummy users who have no valid unit
        conn.execute("""
            DELETE FROM users 
            WHERE unit_id IS NULL 
              AND email NOT IN ('admin@greenwoodrwa.in', 'operator@greenwoodrwa.in', 'clerk@greenwoodrwa.in')
              AND id NOT IN (SELECT user_id FROM committee_members WHERE is_active = 1)
        """)

        # Clean orphaned sessions, tokens, tickets and documents
        conn.execute("DELETE FROM sessions WHERE user_id NOT IN (SELECT id FROM users)")
        conn.execute("DELETE FROM reset_tokens WHERE user_id NOT IN (SELECT id FROM users)")
        conn.execute("DELETE FROM tickets WHERE raised_by NOT IN (SELECT id FROM users)")
        conn.execute("DELETE FROM document_versions WHERE document_id NOT IN (SELECT id FROM documents)")

        # 5. Synchronize active member count
        active_count = conn.execute("""
            SELECT COUNT(*) FROM users
            WHERE society_id = ? AND account_status = 'ACTIVE' AND role != 'SUPER_ADMIN'
        """, (society_id,)).fetchone()[0]

        conn.execute("UPDATE societies SET active_member_count = ? WHERE id = ?", (active_count, society_id))
        print(f"Synchronized active_member_count in societies table: {active_count}")

        # Check foreign keys
        conn.execute("PRAGMA foreign_keys = ON")
        fk_violations = conn.execute("PRAGMA foreign_key_check").fetchall()
        if fk_violations:
            print(f"WARNING: Found {len(fk_violations)} FK violations:")
            for v in fk_violations[:10]:
                print(dict(v))
            raise ValueError("Foreign key check failed!")
        else:
            print("PRAGMA foreign_key_check passed with 0 violations!")

        conn.commit()

    print("Cleanup & alignment finished successfully!")


if __name__ == "__main__":
    cleanup_and_align()
