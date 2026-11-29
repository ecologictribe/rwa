"""Standardized society options, qualifications, categories, and auto-suggest vocabularies.

Used across Form-X application, admin governance, and member self-service.
"""

QUALIFICATION_OPTIONS: list[str] = [
    "Undergraduate / High School",
    "Graduate (B.A. / B.Sc. / B.Com)",
    "Engineering (B.Tech / B.E.)",
    "Post Graduate (M.A. / M.Sc. / M.Com)",
    "Management (MBA / PGDM)",
    "Legal Professional (LL.B / LL.M)",
    "Finance & Accounts (CA / CS / CMA / CFA)",
    "Medical Professional (MBBS / MD / BDS)",
    "Doctorate / Research (Ph.D / Post-Doc)",
    "Diploma / Technical Trade",
    "Armed Forces Veteran",
    "Other Professional Degree",
]

OCCUPATION_OPTIONS: list[str] = [
    "Private Sector Service",
    "Government / Public Sector Service",
    "Business / Entrepreneur / Merchant",
    "Information Technology / Software Engineer",
    "Legal Practice / Advocate",
    "Chartered Accountant / Financial Consultant",
    "Medical Doctor / Healthcare Professional",
    "Banking / Insurance Professional",
    "Armed Forces / Veteran",
    "Teaching / Professor / Education",
    "Architect / Civil Engineer",
    "Homemaker",
    "Retired",
    "Self-Employed / Consultant",
]

BANK_AND_PAYMENT_APP_OPTIONS: list[str] = [
    "State Bank of India (SBI)",
    "HDFC Bank",
    "ICICI Bank",
    "Punjab National Bank (PNB)",
    "Axis Bank",
    "Kotak Mahindra Bank",
    "Bank of Baroda",
    "Canara Bank",
    "Union Bank of India",
    "IndusInd Bank",
    "GooglePay / UPI",
    "PhonePe / UPI",
    "Paytm / UPI",
    "BHIM UPI",
    "Cred / UPI",
]

RECEIPT_CATEGORIES: dict[str, str] = {
    "MAINTENANCE": "Maintenance Fee",
    "PARKING": "Vehicle Parking Fee / Sticker",
    "ADMISSION_FEE": "Society Admission Fee (Rule 11(1))",
    "SPECIAL_LEVY": "Special Repair / Corpus Fund",
    "OTHER": "Other Contribution",
}

RECEIPT_TITLE_SUGGESTIONS: list[str] = [
    "Society Maintenance Q1 (Apr-Jun 2026-27)",
    "Society Maintenance Q2 (Jul-Sep 2026-27)",
    "Society Maintenance Q3 (Oct-Dec 2026-27)",
    "Society Maintenance Q4 (Jan-Mar 2026-27)",
    "Annual Vehicle Parking Sticker Renewal 2026-27",
    "Admission Fee (Form-X Rule 11(1))",
    "DG Backup Power Charges",
    "Clubhouse Event Booking Security Deposit",
    "Special Sinking / Corpus Fund Levy",
]

HELPDESK_COMMON_SUBJECTS: list[str] = [
    "Water pressure low / supply interruption",
    "Main electrical fuse blown / MCB tripping",
    "Lift jerk / leveling error / door sensor fault",
    "Corridor / Staircase lighting tube fused",
    "Seepage from upper floor / plumbing shaft",
    "Main entrance gate boom barrier malfunction",
    "Garbage collection missed for flat",
    "Visitor parking slot obstructed",
    "Intercom line noisy / no dial tone",
    "Storm water drain choking near block entrance",
]

HELPDESK_COMMON_LANDMARKS: list[str] = [
    "Block Entrance & Lift Lobby",
    "Basement Parking Bay",
    "Substation Transformer & DG Yard",
    "Main Security Gate No. 1",
    "Clubhouse & Swimming Pool Deck",
    "Central Children's Park",
    "Overhead Water Tank Roof Access",
    "Fire Hydrant Booster Pump Room",
]

STATUTORY_CESSATION_REASONS: list[str] = [
    "Sold flat / Title transferred under registered conveyance deed",
    "Tenancy expired / Vacated society premises",
    "Voluntary resignation under Society Bye-laws (Sec. 16)",
    "Demise of primary member (Succession mutation pending)",
    "Default in society statutory dues beyond notice period (Sec. 18)",
    "Ceased possession / Transferred leasehold rights",
]

FORM_X_REJECTION_REASONS: list[str] = [
    "Disqualification under Sec. 16(i): Applicant has not completed 21 years of age",
    "Disqualification under Sec. 16(iv): Declarations missing or convicted/insolvent",
    "Rule 11(1) Violation: Cash fee instrument is strictly prohibited",
    "Incomplete / Illegible Identity or Address Proof (Sec. 21(5))",
    "Unit mismatch: Selected flat does not match submitted property allotment/title deed",
    "Duplicate admission: Account already exists for this mobile number or email",
]

COMMITTEE_PORTFOLIOS: list[str] = [
    "Public Works & Civil Maintenance",
    "Finance, Accounts & Statutory Audit",
    "Security, Gate Management & Surveillance",
    "Legal Affairs, Registrar & Municipal Liaison",
    "Water Supply, STP & Rainwater Harvesting",
    "Electrical Infrastructure & Solar Power",
    "Horticulture, Parks & Greenery",
    "Cultural Welfare, Sports & Community Events",
]

NOTICE_TITLE_TEMPLATES: list[str] = [
    "Urgent: Municipal Water Supply Interruption",
    "Quarterly Fire Standpipe & Extinguisher Testing",
    "Annual General Meeting (AGM) Statutory Notice (Sec. 36)",
    "Annual Vehicle Parking Sticker Renewal Drive",
    "Pre-Monsoon Storm Water Drain & Roof Cleaning",
    "Diesel Generator (DG) Routine Maintenance & Test Run",
    "Security Advisory: Visitor Verification at Main Gate",
    "Tree Pruning and Horticulture Cleanup Drive",
]

ARCHIVAL_VERSION_REASONS: list[str] = [
    "Initial handwritten camera scan upload with SHA-256 seal",
    "Corrected typographical error in attendee quorum register",
    "Incorporated Chairman & Secretary dual-signed statutory addendum (Sec. 37(2))",
    "Superseded draft by final confirmed minutes in succeeding meeting (Sec. 37(3))",
    "Uploaded certified copy received from District Registrar of Societies",
]
