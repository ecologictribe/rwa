"""Merge the stale "Sh. Rakesh Pal" treasurer row into "Sh. Rajneesh Pal".

Context (verified 2026-12-23):

- The Governing Body roster carried TREASURER on a stale user row
  ("Sh. Rakesh Pal", House 418, email rakesh.pal@aanchalvihar.org) that had
  never logged in, while the real person -- Sh. Rajneesh Pal, House 784,
  serial AV-005, email rajneesh.pal@aanchalvihar.org -- holds the active
  sessions.  ``scripts/update_membership_from_elc.py`` and
  ``research/elc.txt`` both record the name as Rajneesh Pal.
- The user directed (2026-12-23): correct "Rakesh" to "Rajneesh" in every
  instance, including the databases and the GB resolution export, and chose
  the merge over an in-place rename.

What this script does (idempotent, safe to rerun):

1. Repoints the TREASURER committee seat from the stale row to the real
   Rajneesh Pal row.
2. Retires the stale row without deleting it: full_name corrected to
   "Sh. Rajneesh Pal", email moved off the rakesh.pal@ key (the unique
   society+email index forbids reusing rajneesh.pal@), account_status set to
   CEASED with a dated removal reason so the Form-XV register books it as a
   Removal rather than a data-quality warning.
3. Decrements societies.active_member_count by one per ACTIVE row retired so
   INV-01 (active member synchronization) keeps passing.
4. Rewrites "Rakesh"/"rakesh" to "Rajneesh"/"rajneesh" inside announcement
   bodies (the published 22 Nov 2026 election notice names the Treasurer
   twice).

Usage:  python scripts/merge_treasurer_duplicate.py [path/to/rwa.db]
"""

from __future__ import annotations

import os
import sqlite3
import sys

OLD_NAME = "Sh. Rakesh Pal"
OLD_EMAIL = "rakesh.pal@aanchalvihar.org"
NEW_NAME = "Sh. Rajneesh Pal"
NEW_EMAIL = "rajneesh.pal@aanchalvihar.org"
# The retired duplicate needs a unique, valid, Rakesh-free address because
# users.email is NOT NULL and UNIQUE per society.
RETIRED_EMAIL = "retired.duplicate.418@aanchalvihar.org"
CEASED_ON = "2026-12-23"
CEASE_REASON = (
    "Duplicate record merged with AV-005 (Sh. Rajneesh Pal, House 784)"
)


def merge(path: str) -> None:
    if not os.path.exists(path):
        print(f"skip (not found): {path}")
        return
    con = sqlite3.connect(path)
    con.row_factory = sqlite3.Row
    print(f"\n== {path} ==")

    stale = con.execute(
        "SELECT id, account_status FROM users "
        "WHERE email = ? OR full_name = ?",
        (OLD_EMAIL, OLD_NAME),
    ).fetchone()
    real = con.execute(
        "SELECT id FROM users WHERE email = ?", (NEW_EMAIL,)
    ).fetchone()

    if stale is None:
        print("  stale row already merged/absent -- nothing to do")
    elif real is None:
        # Single-row databases (e.g. a freshly bootstrapped smoke database):
        # there is no duplicate to merge, so correct the row in place.  The
        # seat already points at it; only the identity keys were wrong.
        con.execute(
            "UPDATE users SET full_name = ?, email = ? WHERE id = ?",
            (NEW_NAME, NEW_EMAIL, stale["id"]),
        )
        print("  single row corrected in place (no duplicate present)")
    else:
        # 1. Repoint the treasurer seat.
        cur = con.execute(
            "UPDATE committee_members SET user_id = ? "
            "WHERE user_id = ? AND designation = 'TREASURER'",
            (real["id"], stale["id"]),
        )
        print(f"  treasurer seat repointed: {cur.rowcount} row(s)")

        # 2. Retire the stale row (rename + re-key + cease, never delete).
        was_active = stale["account_status"] == "ACTIVE"
        con.execute(
            """UPDATE users SET
                   full_name = ?, email = ?, account_status = 'CEASED',
                   cessation_date = ?, cessation_reason = ?
               WHERE id = ?""",
            (NEW_NAME, RETIRED_EMAIL, CEASED_ON, CEASE_REASON, stale["id"]),
        )
        print("  stale row retired: renamed, re-keyed, CEASED with date")

        # 3. Keep INV-01 (active_member_count) in sync.
        if was_active:
            con.execute(
                "UPDATE societies SET active_member_count = "
                "MAX(0, active_member_count - 1)"
            )
            print("  societies.active_member_count decremented by 1")

    # 4. Published notice text: Rakesh -> Rajneesh wherever it appears.
    cur = con.execute(
        "UPDATE announcements SET "
        "body_markdown = replace(replace(body_markdown, "
        "'Rakesh', 'Rajneesh'), 'rakesh', 'rajneesh'), "
        "title = replace(replace(title, 'Rakesh', 'Rajneesh'), "
        "'rakesh', 'rajneesh')"
    )
    if cur.rowcount:
        print(f"  announcements rewritten: {cur.rowcount} row(s) scanned")

    con.commit()

    # Verify: no Rakesh instance remains anywhere in this database.
    hits = []
    tables = [r[0] for r in con.execute(
        "SELECT name FROM sqlite_master WHERE type='table'")]
    for t in tables:
        cols = [r[1] for r in con.execute(f"PRAGMA table_info({t})")]
        for c in cols:
            try:
                n = con.execute(
                    f"SELECT COUNT(*) FROM {t} "
                    f"WHERE lower(CAST({c} AS TEXT)) LIKE '%rakesh%'",
                ).fetchone()[0]
            except sqlite3.Error:
                continue
            if n:
                hits.append(f"{t}.{c}: {n}")
    print("  residual 'rakesh' instances:",
          ", ".join(hits) if hits else "NONE")

    seat = con.execute(
        """SELECT u.full_name, u.email, u.account_status
           FROM committee_members cm JOIN users u ON u.id = cm.user_id
           WHERE cm.designation = 'TREASURER' AND cm.is_active = 1"""
    ).fetchone()
    print("  treasurer seat now:",
          dict(seat) if seat else "NONE")
    con.close()


if __name__ == "__main__":
    targets = sys.argv[1:] or ["data/rwa.db", "var/smoke3/rwa.db"]
    for db_path in targets:
        merge(db_path)
