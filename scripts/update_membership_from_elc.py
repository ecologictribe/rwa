"""Update membership table in data/rwa.db from research/elc.txt.
Ensures real mobile numbers, house numbers, addresses, and seeded passwords for all members.
"""
import sqlite3
from app.security import hash_password

DB_PATH = "data/rwa.db"
DEFAULT_PASSWORD = "Welcome@123"

def run():
    con = sqlite3.connect(DB_PATH)
    con.row_factory = sqlite3.Row
    con.execute("PRAGMA foreign_keys = ON")

    pwd_hash = hash_password(DEFAULT_PASSWORD)

    # 1. Update Elected Members from research/elc.txt
    # Sh Kiran Nath
    u81 = con.execute("SELECT id FROM units WHERE canonical_code = '81'").fetchone()
    con.execute("UPDATE units SET occupancy_status = 'OWNER_OCCUPIED' WHERE canonical_code = '81'")
    con.execute("UPDATE units SET occupancy_status = 'VACANT' WHERE canonical_code = '101'")
    con.execute(
        """UPDATE users SET 
            full_name = 'Sh. Kiran Nath',
            mobile_number = '9896003465',
            unit_id = ?,
            permanent_address = 'House no. 81, Aanchal Vihar Colony, Lohgarh, Pinjore',
            residential_address = 'House no. 81, Aanchal Vihar Colony, Lohgarh, Pinjore',
            member_serial_no = 'AV-001',
            password_hash = ?
           WHERE email = 'kiran.nath@aanchalvihar.org'""",
        (u81["id"], pwd_hash)
    )

    # Sh Manjeet Singh
    u117 = con.execute("SELECT id FROM units WHERE canonical_code = '117'").fetchone()
    con.execute("UPDATE units SET occupancy_status = 'OWNER_OCCUPIED' WHERE canonical_code = '117'")
    con.execute("UPDATE units SET occupancy_status = 'VACANT' WHERE canonical_code = '205'")
    con.execute(
        """UPDATE users SET 
            full_name = 'Sh. Manjeet Singh',
            mobile_number = '9728580560',
            unit_id = ?,
            permanent_address = 'House no. 117, Aanchal Vihar Colony, Lohgarh, Pinjore',
            residential_address = 'House no. 117, Aanchal Vihar Colony, Lohgarh, Pinjore',
            member_serial_no = 'AV-002',
            password_hash = ?
           WHERE email = 'manjeet.singh@aanchalvihar.org'""",
        (u117["id"], pwd_hash)
    )

    # Sh Puneet Arora
    u717 = con.execute("SELECT id FROM units WHERE canonical_code = '717'").fetchone()
    con.execute("UPDATE units SET occupancy_status = 'OWNER_OCCUPIED' WHERE canonical_code = '717'")
    con.execute(
        """UPDATE users SET 
            full_name = 'Sh. Puneet Arora',
            mobile_number = '9872856485',
            unit_id = ?,
            permanent_address = 'House no. 717, Aanchal Vihar Colony, Lohgarh, Pinjore',
            residential_address = 'House no. 717, Aanchal Vihar Colony, Lohgarh, Pinjore',
            member_serial_no = 'AV-003',
            password_hash = ?
           WHERE email = 'puneet.arora@aanchalvihar.org'""",
        (u717["id"], pwd_hash)
    )

    # Sh Harikishan
    u14 = con.execute("SELECT id FROM units WHERE canonical_code = '14'").fetchone()
    con.execute("UPDATE units SET occupancy_status = 'OWNER_OCCUPIED' WHERE canonical_code = '14'")
    con.execute("UPDATE units SET occupancy_status = 'VACANT' WHERE canonical_code = '312'")
    con.execute(
        """UPDATE users SET 
            full_name = 'Sh. Harikishan',
            mobile_number = '7018121047',
            email = 'harikishan@aanchalvihar.org',
            unit_id = ?,
            permanent_address = 'House no. 14, Aanchal Vihar Colony, Lohgarh, Pinjore',
            residential_address = 'House no. 14, Aanchal Vihar Colony, Lohgarh, Pinjore',
            member_serial_no = 'AV-004',
            password_hash = ?
           WHERE email = 'hari.krishan@aanchalvihar.org' OR email = 'harikishan@aanchalvihar.org'""",
        (u14["id"], pwd_hash)
    )

    # Sh Rajneesh Pal
    u784 = con.execute("SELECT id FROM units WHERE canonical_code = '784'").fetchone()
    con.execute("UPDATE units SET occupancy_status = 'OWNER_OCCUPIED' WHERE canonical_code = '784'")
    con.execute("UPDATE units SET occupancy_status = 'VACANT' WHERE canonical_code = '418'")
    con.execute(
        """UPDATE users SET 
            full_name = 'Sh. Rajneesh Pal',
            mobile_number = '9816279968',
            email = 'rajneesh.pal@aanchalvihar.org',
            unit_id = ?,
            permanent_address = 'House no. 784, Aanchal Vihar Colony, Lohgarh, Pinjore',
            residential_address = 'House no. 784, Aanchal Vihar Colony, Lohgarh, Pinjore',
            member_serial_no = 'AV-005',
            password_hash = ?
           WHERE email = 'rakesh.pal@aanchalvihar.org' OR email = 'rajneesh.pal@aanchalvihar.org'""",
        (u784["id"], pwd_hash)
    )

    # 2. Seed passwords & serial numbers for the 6 Nominated members
    nominee_map = [
        ("nominee.infra@aanchalvihar.org", "AV-006"),
        ("nominee.horticulture@aanchalvihar.org", "AV-007"),
        ("nominee.security@aanchalvihar.org", "AV-008"),
        ("nominee.water@aanchalvihar.org", "AV-009"),
        ("nominee.power@aanchalvihar.org", "AV-010"),
        ("nominee.legal@aanchalvihar.org", "AV-011"),
    ]
    for email, sno in nominee_map:
        con.execute(
            """UPDATE users SET 
                member_serial_no = ?,
                password_hash = ?
               WHERE email = ?""",
            (sno, pwd_hash, email)
        )

    con.commit()
    print("Database membership table successfully updated from elc.txt!")

    # Verify
    users = con.execute(
        """SELECT u.id, u.full_name, u.email, u.mobile_number, un.canonical_code, u.member_serial_no, 
                  CASE WHEN u.password_hash IS NOT NULL THEN 1 ELSE 0 END as has_pwd
           FROM users u
           LEFT JOIN units un ON un.id = u.unit_id
           WHERE u.email LIKE '%@aanchalvihar.org' OR u.email = 'admin@greenwoodrwa.in'
           ORDER BY u.member_serial_no"""
    ).fetchall()

    for u in users:
        print(f"[{u['member_serial_no'] or 'ADMIN'}] {u['full_name']} | House {u['canonical_code']} | Mob: {u['mobile_number']} | Email: {u['email']} | PwdSet: {u['has_pwd']}")

    con.close()

if __name__ == "__main__":
    run()
