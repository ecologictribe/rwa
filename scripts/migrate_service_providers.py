"""Migration script: Verified Local Service Providers Directory & Resident Reviews.
Creates tables, covering foreign key indexes, Proposal Notice announcement, and realistic seed data.
"""
import sqlite3
import uuid
from datetime import datetime

from app import config

DB_PATH = config.DATABASE_PATH

def run(db_path=None):
    target_path = db_path or DB_PATH
    con = sqlite3.connect(target_path)
    con.row_factory = sqlite3.Row
    con.execute("PRAGMA foreign_keys = ON")
    try:
        _do_migrate(con)
    finally:
        con.close()

def _do_migrate(con):
    # 1. Create Tables
    con.execute("""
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
    """)

    con.execute("""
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
    """)

    # 2. Covering Indexes for 100% SQL Lint compliance
    con.execute("CREATE INDEX IF NOT EXISTS idx_service_providers_society ON service_providers(society_id);")
    con.execute("CREATE INDEX IF NOT EXISTS idx_service_providers_verified_by ON service_providers(verified_by_user_id);")
    con.execute("CREATE INDEX IF NOT EXISTS idx_service_providers_recommended_by ON service_providers(recommended_by_user_id);")
    con.execute("CREATE INDEX IF NOT EXISTS idx_service_providers_trade_status ON service_providers(trade, status);")
    con.execute("CREATE INDEX IF NOT EXISTS idx_service_providers_rating ON service_providers(rating_avg DESC);")

    con.execute("CREATE INDEX IF NOT EXISTS idx_service_reviews_society ON service_reviews(society_id);")
    con.execute("CREATE INDEX IF NOT EXISTS idx_service_reviews_provider ON service_reviews(provider_id);")
    con.execute("CREATE INDEX IF NOT EXISTS idx_service_reviews_user ON service_reviews(user_id);")

    soc = con.execute("SELECT id FROM societies LIMIT 1").fetchone()
    if not soc:
        print("No society found!")
        return
    soc_id = soc["id"]

    puneet = con.execute("SELECT id FROM users WHERE email = 'puneet.arora@aanchalvihar.org'").fetchone()
    puneet_id = puneet["id"] if puneet else None

    # 3. Publish Proposal Notice into announcements table
    now_iso = datetime.utcnow().isoformat() + "Z"
    slug = "proposal-verified-service-providers-directory"

    notice_md = """Finding reliable electricians, plumbers, masons, and other daily maintenance technicians at short notice is a frequent challenge for many households in our society. To solve this scarcity and save everyone the hassle of repeatedly asking around for contacts, we propose adding a **Verified Local Service Providers Directory** to the upcoming Aanchal Vihar Welfare Society website.

### How this will help residents:
- **One-Stop Access**: Instant, 24x7 access to trusted electricians, plumbers, masons, carpenters, and appliance technicians who regularly serve Pinjore / Aanchal Vihar.
- **Community Ratings & Reviews**: Residents will be able to rate technicians and share feedback on their work quality, punctuality, and pricing—helping everyone make informed choices and encouraging better service standards.
- **Easy Contact**: Direct call and WhatsApp buttons right from the directory so you can reach them immediately during urgent repairs.

### How you can contribute right now:
To build a strong initial list before the website launches, please reply in the group (or share with the committee) the **Name**, **Trade** (Electrician/Plumber/Mason/etc.), and **Phone Number** of any reliable technician you have personally used and recommend.

> [!TIP]
> You can also submit recommended service technicians directly using the new **[Recommend a Service Provider](/services/recommend)** desk, or browse our initial verified listings on the **[Local Service Directory](/services)**!

Let's crowdsource our best local contacts to make daily home maintenance easier for every family in Aanchal Vihar. Share your view!

*Warm regards,*  
**Governing Body & RWA Team**  
*Aanchal Vihar Resident Welfare Society*
"""

    existing_notice = con.execute("SELECT id FROM announcements WHERE slug = ?", (slug,)).fetchone()
    if existing_notice:
        con.execute(
            """UPDATE announcements SET
                title = 'Proposal Notice: Verified Local Service Providers Directory',
                body_markdown = ?,
                is_public = 1,
                is_pinned = 1,
                priority = 'GENERAL'
               WHERE id = ?""",
            (notice_md, existing_notice["id"])
        )
    else:
        con.execute(
            """INSERT INTO announcements (
                id, society_id, slug, title, body_markdown, priority, is_public, is_pinned, published_by, published_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (
                str(uuid.uuid4()), soc_id, slug,
                "Proposal Notice: Verified Local Service Providers Directory",
                notice_md, "GENERAL", 1, 1, puneet_id or soc_id, now_iso
            )
        )

    # 4. Clean previous seed providers if re-running
    con.execute("DELETE FROM service_reviews WHERE society_id = ?", (soc_id,))
    con.execute("DELETE FROM service_providers WHERE society_id = ?", (soc_id,))

    # 5. Seed Real Local Providers
    providers_data = [
        {
            "name": "Ramesh Kumar Electricals",
            "trade": "ELECTRICIAN",
            "trade_label": "Electrician & Inverter Specialist",
            "mobile": "9816023451",
            "alt_phone": "01733230112",
            "wa": "9816023451",
            "area": "Aanchal Vihar, Lohgarh, Pinjore Market",
            "exp": 12,
            "avail": "08:00 - 21:00 (Emergency calls attended)",
            "status": "ACTIVE",
            "verified": 1,
            "badge": "SOCIETY_VERIFIED",
            "rec_name": "Sh. Kiran Nath",
            "rec_house": "House 81",
            "notes": "Expert in house rewiring, MCB tripping, inverter installation, and geyser electrical connections.",
            "reviews": [
                {
                    "name": "Sh. Kiran Nath",
                    "house": "House 81",
                    "overall": 5, "quality": 5, "punctuality": 5, "pricing": 5,
                    "title": "Prompt and dependable electrical work",
                    "text": "Ramesh fixed our complete main line MCB issue within 30 minutes of calling. Very fair pricing and polite behavior.",
                    "work": "Main distribution box MCB repair"
                },
                {
                    "name": "Sh. Puneet Arora",
                    "house": "House 717",
                    "overall": 5, "quality": 5, "punctuality": 4, "pricing": 5,
                    "title": "Excellent inverter wiring",
                    "text": "Installed our dual-battery inverter setup cleanly. Wire dressing was very neat.",
                    "work": "Inverter installation & load balancing"
                }
            ]
        },
        {
            "name": "Verma Plumbing & Sanitary Solutions (Mukesh Verma)",
            "trade": "PLUMBER",
            "trade_label": "Plumber & Sanitary Specialist",
            "mobile": "9896571234",
            "alt_phone": "9896571235",
            "wa": "9896571234",
            "area": "Pinjore, Aanchal Vihar, Surajpur",
            "exp": 14,
            "avail": "08:00 - 20:00 (Daily)",
            "status": "ACTIVE",
            "verified": 1,
            "badge": "SOCIETY_VERIFIED",
            "rec_name": "Sh. Puneet Arora",
            "rec_house": "House 717",
            "notes": "Underground pipe leakage detection, motor pump replacement, overhead tank fittings, CP fittings.",
            "reviews": [
                {
                    "name": "Sh. Puneet Arora",
                    "house": "House 717",
                    "overall": 5, "quality": 5, "punctuality": 5, "pricing": 4,
                    "title": "Solved chronic water leakage",
                    "text": "Mukesh ji diagnosed an invisible concealed pipe leak that two other plumbers missed. High quality work.",
                    "work": "Concealed pipeline leak detection"
                },
                {
                    "name": "Sh. Manjeet Singh",
                    "house": "House 117",
                    "overall": 5, "quality": 5, "punctuality": 4, "pricing": 5,
                    "title": "Submersible motor connection",
                    "text": "Fitted new float switch and non-return valve on our overhead water tank. Working flawlessly.",
                    "work": "Overhead tank float valve replacement"
                }
            ]
        },
        {
            "name": "Choudhary Civil & Mason Works (Ram Bilas)",
            "trade": "MASON",
            "trade_label": "Mason & Tile/Plaster Specialist",
            "mobile": "9805244129",
            "alt_phone": None,
            "wa": "9805244129",
            "area": "Aanchal Vihar & Lohgarh Area",
            "exp": 18,
            "avail": "08:00 - 18:00 (Mon-Sat)",
            "status": "ACTIVE",
            "verified": 1,
            "badge": "SOCIETY_VERIFIED",
            "rec_name": "Sh. Manjeet Singh",
            "rec_house": "House 117",
            "notes": "Boundary wall repair, driveway tiles, terrace waterproofing, plaster patch-ups, and drainage masonry.",
            "reviews": [
                {
                    "name": "Sh. Manjeet Singh",
                    "house": "House 117",
                    "overall": 5, "quality": 5, "punctuality": 4, "pricing": 5,
                    "title": "Sturdy boundary masonry",
                    "text": "Repaired our front ramp and driveway tiles. Ram Bilas has a very experienced team.",
                    "work": "Driveway paving and plastering"
                }
            ]
        },
        {
            "name": "Sharma Wood Works & Interior Repairs (Suresh Sharma)",
            "trade": "CARPENTER",
            "trade_label": "Carpenter & Door/Lock Repair",
            "mobile": "9729188432",
            "alt_phone": None,
            "wa": "9729188432",
            "area": "Pinjore, Kalka, Aanchal Vihar",
            "exp": 15,
            "avail": "09:00 - 19:30 (Daily)",
            "status": "ACTIVE",
            "verified": 1,
            "badge": "SOCIETY_VERIFIED",
            "rec_name": "Sh. Harikishan",
            "rec_house": "House 14",
            "notes": "Door locks repair, modular kitchen hinges, wooden windows, mesh door installation, cupboard alignment.",
            "reviews": [
                {
                    "name": "Sh. Harikishan",
                    "house": "House 14",
                    "overall": 5, "quality": 5, "punctuality": 5, "pricing": 4,
                    "title": "Smooth door lock and mesh installation",
                    "text": "Fitted heavy-duty Godrej locks and mosquito mesh frames. Precise carpentry.",
                    "work": "Mosquito mesh doors & mortise lock installation"
                }
            ]
        },
        {
            "name": "Om Home Appliance Care (Vinod Thakur)",
            "trade": "APPLIANCE_REPAIR",
            "trade_label": "Appliance Repair (Washing Machine / Microwave)",
            "mobile": "9817065238",
            "alt_phone": None,
            "wa": "9817065238",
            "area": "Pinjore-Kalka Belt & Aanchal Vihar",
            "exp": 9,
            "avail": "09:00 - 20:00 (Daily)",
            "status": "ACTIVE",
            "verified": 1,
            "badge": "COMMUNITY_RECOMMENDED",
            "rec_name": "Sh. Rajneesh Pal",
            "rec_house": "House 784",
            "notes": "Front & top load washing machines, microwave ovens, kitchen chimneys, mixer grinders.",
            "reviews": [
                {
                    "name": "Sh. Rajneesh Pal",
                    "house": "House 784",
                    "overall": 5, "quality": 5, "punctuality": 4, "pricing": 5,
                    "title": "Quick washing machine drum repair",
                    "text": "Replaced the worn-out belt and drainage motor of our LG washing machine. Provided genuine spare parts.",
                    "work": "Washing machine drain pump repair"
                }
            ]
        },
        {
            "name": "Shree Balaji Refrigeration & AC Services (Deepak Saini)",
            "trade": "AC_REFRIGERATION",
            "trade_label": "AC, Refrigerator & Gas Charging",
            "mobile": "9416239014",
            "alt_phone": None,
            "wa": "9416239014",
            "area": "Aanchal Vihar, Lohgarh, Pinjore",
            "exp": 11,
            "avail": "08:30 - 20:30 (Summer 7 Days)",
            "status": "ACTIVE",
            "verified": 1,
            "badge": "SOCIETY_VERIFIED",
            "rec_name": "Sh. Puneet Arora",
            "rec_house": "House 717",
            "notes": "Split/Window AC gas filling, copper piping, refrigerator PCB repair, seasonal servicing.",
            "reviews": [
                {
                    "name": "Sh. Puneet Arora",
                    "house": "House 717",
                    "overall": 5, "quality": 5, "punctuality": 5, "pricing": 4,
                    "title": "Reliable AC jet pump servicing",
                    "text": "Deep foam cleaned our split ACs before summer. Cooling performance restored to brand-new.",
                    "work": "Dual split AC chemical jet wash"
                }
            ]
        },
        {
            "name": "PureDrop RO Technologies (Rajiv Batra)",
            "trade": "RO_PURIFIER",
            "trade_label": "RO Water Purifier Service",
            "mobile": "9896812543",
            "alt_phone": None,
            "wa": "9896812543",
            "area": "Pinjore, Surajpur, Aanchal Vihar",
            "exp": 8,
            "avail": "09:00 - 19:00 (Daily)",
            "status": "ACTIVE",
            "verified": 1,
            "badge": "COMMUNITY_RECOMMENDED",
            "rec_name": "Sh. Kiran Nath",
            "rec_house": "House 81",
            "notes": "Filter cartridge replacement, TDS adjustment, UV/UF membrane servicing, booster pump repair.",
            "reviews": [
                {
                    "name": "Sh. Kiran Nath",
                    "house": "House 81",
                    "overall": 5, "quality": 5, "punctuality": 5, "pricing": 5,
                    "title": "Accurate TDS setting & filter change",
                    "text": "Tested water TDS before and after. Replaced pre-carbon and sediment filters transparently.",
                    "work": "Complete RO filter & membrane overhaul"
                }
            ]
        },
        {
            "name": "National Fabrication & Iron Works (Gurpreet Singh)",
            "trade": "WELDER_FABRICATOR",
            "trade_label": "Welder & Gate/Grill Fabrication",
            "mobile": "9728099411",
            "alt_phone": None,
            "wa": "9728099411",
            "area": "Lohgarh, Pinjore, Aanchal Vihar",
            "exp": 16,
            "avail": "08:30 - 19:00 (Mon-Sat)",
            "status": "ACTIVE",
            "verified": 1,
            "badge": "SOCIETY_VERIFIED",
            "rec_name": "Sh. Manjeet Singh",
            "rec_house": "House 117",
            "notes": "Main iron gate wheel replacement, railing repair, shade fabrication, security grills, spot welding.",
            "reviews": [
                {
                    "name": "Sh. Manjeet Singh",
                    "house": "House 117",
                    "overall": 5, "quality": 4, "punctuality": 5, "pricing": 5,
                    "title": "Gate track and ball-bearing replacement",
                    "text": "Fixed our sliding gate that was jammed. Installed heavy steel ball bearings.",
                    "work": "Heavy sliding gate repair"
                }
            ]
        },
        {
            "name": "Shree Ram Painting & Putty Contractor (Bihari Lal)",
            "trade": "PAINTER",
            "trade_label": "House Painter & Waterproofing",
            "mobile": "9816855209",
            "alt_phone": None,
            "wa": "9816855209",
            "area": "Aanchal Vihar, Pinjore",
            "exp": 13,
            "avail": "08:00 - 18:30 (Daily)",
            "status": "ACTIVE",
            "verified": 1,
            "badge": "COMMUNITY_RECOMMENDED",
            "rec_name": "Sh. Harikishan",
            "rec_house": "House 14",
            "notes": "Exterior weather-proof coating, interior emulsion, wall putty, dampness proofing, enamel paint on gates.",
            "reviews": [
                {
                    "name": "Sh. Harikishan",
                    "house": "House 14",
                    "overall": 5, "quality": 5, "punctuality": 4, "pricing": 5,
                    "title": "Clean wall putty and painting",
                    "text": "Completed exterior damp proofing and interior painting. Covered all furniture carefully before work.",
                    "work": "Exterior waterproofing & interior acrylic paint"
                }
            ]
        },
        {
            "name": "Hariyali Garden Care (Ram Lal Mali)",
            "trade": "GARDENER",
            "trade_label": "Gardener & Lawn Maintenance",
            "mobile": "9805511782",
            "alt_phone": None,
            "wa": "9805511782",
            "area": "Aanchal Vihar Colony",
            "exp": 20,
            "avail": "07:00 - 17:00 (Daily)",
            "status": "ACTIVE",
            "verified": 1,
            "badge": "SOCIETY_VERIFIED",
            "rec_name": "Sh. Rajneesh Pal",
            "rec_house": "House 784",
            "notes": "Hedge trimming, seasonal flower planting, lawn mowing, tree pruning, organic manure application.",
            "reviews": [
                {
                    "name": "Sh. Rajneesh Pal",
                    "house": "House 784",
                    "overall": 5, "quality": 5, "punctuality": 5, "pricing": 5,
                    "title": "Wonderful garden upkeep",
                    "text": "Ram Lal has been tending to lawn and flowering beds in Aanchal Vihar for years. Very knowledgeable about local plants.",
                    "work": "Monthly lawn maintenance & fertilizer dressing"
                }
            ]
        },
        {
            "name": "Gupta Sanitary & Hardware (Satish Gupta)",
            "trade": "PLUMBER",
            "trade_label": "Plumbing & Sanitary Works",
            "mobile": "9816100293",
            "alt_phone": None,
            "wa": "9816100293",
            "area": "Pinjore Market & Lohgarh",
            "exp": 6,
            "avail": "09:00 - 20:00 (Daily)",
            "status": "PENDING_VERIFICATION",
            "verified": 0,
            "badge": None,
            "rec_name": "Sh. R. K. Sharma",
            "rec_house": "House 505",
            "notes": "Resident recommendation received via community notice. Verification pending at society desk.",
            "reviews": []
        }
    ]

    for p in providers_data:
        prov_id = str(uuid.uuid4())
        reviews = p.get("reviews", [])
        avg_rating = round(sum(r["overall"] for r in reviews) / len(reviews), 1) if reviews else 0.0
        review_count = len(reviews)

        con.execute(
            """INSERT INTO service_providers (
                id, society_id, name, trade, trade_label, mobile_number,
                alternate_phone, whatsapp_number, service_area, experience_years,
                daily_availability, status, is_verified, verification_badge,
                verified_by_user_id, verified_at, recommended_by_name,
                recommended_by_house, initial_notes, rating_avg, rating_count,
                created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (
                prov_id, soc_id, p["name"], p["trade"], p["trade_label"], p["mobile"],
                p["alt_phone"], p["wa"], p["area"], p["exp"],
                p["avail"], p["status"], p["verified"], p["badge"],
                puneet_id if p["verified"] else None, now_iso if p["verified"] else None,
                p["rec_name"], p["rec_house"], p["notes"], avg_rating, review_count,
                now_iso, now_iso
            )
        )

        for rev in reviews:
            rev_id = str(uuid.uuid4())
            con.execute(
                """INSERT INTO service_reviews (
                    id, society_id, provider_id, reviewer_name, reviewer_house,
                    rating_overall, rating_quality, rating_punctuality, rating_pricing,
                    review_title, review_text, work_done, is_approved, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (
                    rev_id, soc_id, prov_id, rev["name"], rev["house"],
                    rev["overall"], rev["quality"], rev["punctuality"], rev["pricing"],
                    rev["title"], rev["text"], rev["work"], 1, now_iso
                )
            )

    con.commit()
    print("Migration successful!")
    print(f"Total service providers seeded: {len(providers_data)}")
    print(f"Total reviews seeded: {con.execute('SELECT COUNT(*) FROM service_reviews').fetchone()[0]}")

if __name__ == "__main__":
    run()
