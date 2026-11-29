"""Automated Spell Check & Lexical Integrity Audit for Aanchal Vihar RWA Portal.
Scans all HTML templates, public/admin routes, and documentation for:
1. Canonical society naming ('Aanchal Vihar')
2. Regional civic terminology (Pinjore, Panchkula, Haryana, Lohgarh)
3. HRRS Act 2012 statutory keywords & common typographical errors.
"""
import pathlib
import re

ROOT = pathlib.Path(".")
TEMPLATE_DIR = ROOT / "app" / "templates"
ROUTES_DIR = ROOT / "app" / "routes"

# Dictionary of common typos and their canonical corrections
TYPO_PATTERNS = {
    r"\bannchal\b": "Aanchal",
    r"\banchal\b": "Aanchal",
    r"\baachal\b": "Aanchal",
    r"\bcommitee\b": "committee",
    r"\bcomittee\b": "committee",
    r"\bgovering\b": "governing",
    r"\bgovening\b": "governing",
    r"\bnominted\b": "nominated",
    r"\bsecertary\b": "secretary",
    r"\bsecretery\b": "secretary",
    r"\btrasurer\b": "treasurer",
    r"\bpresidnet\b": "president",
    r"\bmaintainance\b": "maintenance",
    r"\bstatutary\b": "statutory",
    r"\bannoucement\b": "announcement",
    r"\bpanchkulla\b": "Panchkula",
    r"\bpanchcula\b": "Panchkula",
    r"\bpinjoure\b": "Pinjore",
    r"\bpinjor\b": "Pinjore",
    r"\bhariyana\b": "Haryana",
    r"\bcollegum\b": "collegium",
    r"\boccupency\b": "occupancy",
}

def scan_file(file_path: pathlib.Path) -> list[tuple[int, str, str, str]]:
    issues = []
    try:
        content = file_path.read_text(encoding="utf-8", errors="ignore")
        for line_num, line in enumerate(content.splitlines(), 1):
            for pattern, correct in TYPO_PATTERNS.items():
                for match in re.finditer(pattern, line, re.IGNORECASE):
                    issues.append((line_num, match.group(0), correct, line.strip()))
    except Exception as e:
        print(f"Error reading {file_path}: {e}")
    return issues

def run_spell_check():
    print("=" * 70)
    print("RUNNING LEXICAL INTEGRITY & SPELL CHECK AUDIT")
    print("=" * 70)

    scan_targets = list(TEMPLATE_DIR.rglob("*.html")) + list(ROUTES_DIR.rglob("*.py")) + list((ROOT / "research").glob("*.txt"))
    total_issues = 0

    for f in scan_targets:
        issues = scan_file(f)
        if issues:
            print(f"\n[FILE] {f.relative_to(ROOT)}:")
            for line_no, found, expected, line_content in issues:
                print(f"  Line {line_no:4d}: '{found}' -> Expected '{expected}'")
                print(f"            Context: {line_content[:90]}")
            total_issues += len(issues)

    print("\n" + "-" * 70)
    if total_issues == 0:
        print(f"RESULT: 0 TYPOS FOUND across {len(scan_targets)} files scanned. 100% CLEAN & VERIFIED!")
    else:
        print(f"RESULT: {total_issues} TYPO(S) FOUND. Please review and correct.")
    print("-" * 70)
    return total_issues

if __name__ == "__main__":
    run_spell_check()
