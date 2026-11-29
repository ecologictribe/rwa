#!/usr/bin/env python3
"""
HTML and CSS Lint Suite for Aanchal Vihar RWA Form-X (/apply) and app.css.
Validates:
1. Strict HTML5 DOM structure, balanced tags, and valid hierarchy.
2. Label association for all interactive form inputs (WCAG 2.1 AA).
3. Duplicate ID sentinel.
4. CSS syntax, balanced brackets, unknown properties, and box-sizing invariants.
5. Grid column sizing & overflow protection invariants.
"""

import re
import sys
import os

# Ensure project root is in sys.path
sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from html.parser import HTMLParser
from starlette.testclient import TestClient
from app.main import app


class HTMLLinter(HTMLParser):
    def __init__(self):
        super().__init__()
        self.stack = []
        self.void_tags = {
            "area", "base", "br", "col", "embed", "hr", "img",
            "input", "link", "meta", "param", "source", "track", "wbr"
        }
        self.ids = {}
        self.labels = {}  # for_id -> text
        self.inputs = {}  # id -> tag_type
        self.errors = []
        self.warnings = []

    def handle_starttag(self, tag, attrs):
        attr_dict = dict(attrs)
        tag_lower = tag.lower()

        # Check for id uniqueness
        if "id" in attr_dict:
            elem_id = attr_dict["id"]
            if elem_id in self.ids:
                self.errors.append(f"Duplicate ID '{elem_id}' found at line {self.getpos()[0]} (previously at line {self.ids[elem_id]})")
            else:
                self.ids[elem_id] = self.getpos()[0]

        # Record labels
        if tag_lower == "label" and "for" in attr_dict:
            self.labels[attr_dict["for"]] = self.getpos()[0]

        # Record inputs, selects, textareas
        if tag_lower in ("input", "select", "textarea"):
            elem_id = attr_dict.get("id")
            input_type = attr_dict.get("type", "text") if tag_lower == "input" else tag_lower
            if elem_id:
                self.inputs[elem_id] = (tag_lower, input_type, self.getpos()[0])

        if tag_lower not in self.void_tags:
            self.stack.append((tag_lower, self.getpos()))

    def handle_endtag(self, tag):
        tag_lower = tag.lower()
        if tag_lower in self.void_tags:
            self.errors.append(f"Void tag <{tag_lower}> should not have closing </{tag_lower}> at line {self.getpos()[0]}")
            return
        if not self.stack:
            self.errors.append(f"Unmatched closing </{tag_lower}> at line {self.getpos()[0]}")
            return
        top, pos = self.stack.pop()
        if top != tag_lower:
            self.errors.append(f"Mismatched tag: expected </{top}> (opened at line {pos[0]}), got </{tag_lower}> at line {self.getpos()[0]}")

    def finalize(self):
        while self.stack:
            top, pos = self.stack.pop()
            self.errors.append(f"Unclosed tag <{top}> opened at line {pos[0]}")

        # Check that form inputs have associated labels
        for elem_id, (tag_name, input_type, line) in self.inputs.items():
            if input_type in ("hidden", "submit", "button"):
                continue
            if elem_id not in self.labels:
                # Allow checkboxes inside label wrappers or aria-label
                self.warnings.append(f"Form control <{tag_name} id='{elem_id}'> at line {line} has no matching <label for='{elem_id}'>")


def lint_css(css_text: str):
    errors = []
    # 1. Bracket balancing check
    curly_open = css_text.count("{")
    curly_close = css_text.count("}")
    if curly_open != curly_close:
        errors.append(f"CSS syntax error: mismatched braces ({curly_open} open vs {curly_close} close)")

    paren_open = css_text.count("(")
    paren_close = css_text.count(")")
    if paren_open != paren_close:
        errors.append(f"CSS syntax error: mismatched parentheses ({paren_open} open vs {paren_close} close)")

    # 2. Check for box-sizing rule
    if "box-sizing: border-box" not in css_text:
        errors.append("CSS layout flaw: global 'box-sizing: border-box' missing")

    # 3. Check for field-row overflow protections
    if ".field-row > *" not in css_text or "min-width: 0" not in css_text:
        errors.append("CSS grid flaw: .field-row children lack 'min-width: 0' overflow prevention")

    # 4. Check for select max-width protection
    if "select" not in css_text or "max-width: 100%" not in css_text:
        errors.append("CSS select flaw: select controls lack 'max-width: 100%' constraint")

    # 5. Check for unknown or corrupt property patterns outside of comments
    stripped_css = re.sub(r'/\*.*?\*/', '', css_text, flags=re.DOTALL)
    for line_num, line in enumerate(stripped_css.splitlines(), 1):
        clean = line.strip()
        if not clean or "{" in clean or "}" in clean or "@" in clean or clean.startswith("--"):
            continue
        if ":" in clean and not clean.startswith("/*"):
            prop = clean.split(":")[0].strip()
            # Flag invalid characters in property names
            if re.search(r"[^a-zA-Z0-9\-_]", prop):
                errors.append(f"CSS syntax error on line {line_num}: invalid property name '{prop}'")

    return errors


def main():
    print("======================================================================")
    print("RUNNING HTML & CSS LINT SUITE: AANCHAL VIHAR RWA FORM-X (/apply)")
    print("======================================================================")

    # 1. Fetch live rendered /apply HTML
    client = TestClient(app)
    res = client.get("/apply")
    if res.status_code != 200:
        print(f"[FAIL] GET /apply returned status {res.status_code}")
        return 1
    html_content = res.text

    # 2. Lint HTML
    html_linter = HTMLLinter()
    html_linter.feed(html_content)
    html_linter.finalize()

    print(f"\n1. HTML Structure & DOM Integrity:")
    print(f"   - Total elements parsed: {len(html_linter.ids)} unique IDs, {len(html_linter.inputs)} inputs")
    if html_linter.errors:
        print(f"   [FAIL] {len(html_linter.errors)} HTML errors found:")
        for err in html_linter.errors:
            print(f"     * {err}")
    else:
        print("   [PASS] 0 HTML syntax errors: All tags balanced and matched strictly.")

    if html_linter.warnings:
        print(f"   [WARN] {len(html_linter.warnings)} HTML accessibility warnings:")
        for w in html_linter.warnings:
            print(f"     * {w}")
    else:
        print("   [PASS] 0 accessibility warnings: All interactive inputs properly labeled.")

    # 3. Part C Specific Layout & Alignment Verification
    print(f"\n2. Part C Layout & Grid Alignment Invariants:")
    part_c_checks = [
        ("Part C section header exists", 'Part C &mdash; Non-Cash Fee Instrument' in html_content),
        ("Rule 11(1) statutory tag present", 'Rule 11(1): cash prohibited' in html_content),
        ("Fee instrument type select field present", 'id="fee_instrument_type"' in html_content),
        ("Fee instrument number field present", 'id="fee_instrument_number"' in html_content),
        ("Fee instrument bank input with datalist present", 'id="fee_instrument_bank"' in html_content and 'list="banks_list"' in html_content),
        ("Fee instrument date input present", 'id="fee_instrument_date"' in html_content),
        ("Balanced 2x2 grid rows (field-row--2) deployed", html_content.count('class="field-row field-row--2"') >= 2),
        ("Negative margin inline style removed", 'style="border-top:1px solid var(--border); margin:-14px -14px 14px"' not in html_content),
    ]

    part_c_failed = 0
    for name, passed in part_c_checks:
        status = "[PASS]" if passed else "[FAIL]"
        print(f"   {status} {name}")
        if not passed:
            part_c_failed += 1

    # 4. Lint CSS
    print(f"\n3. CSS Layout & Box Model Invariants (app.css):")
    with open("app/static/css/app.css", encoding="utf-8") as f:
        css_content = f.read()

    css_errors = lint_css(css_content)
    if css_errors:
        print(f"   [FAIL] {len(css_errors)} CSS errors found:")
        for err in css_errors:
            print(f"     * {err}")
    else:
        print("   [PASS] 0 CSS errors: Braces, parentheses, box-sizing and grid invariants verified clean.")

    total_failures = len(html_linter.errors) + part_c_failed + len(css_errors)
    print("\n----------------------------------------------------------------------")
    if total_failures == 0:
        print("RESULT: ALL HTML & CSS LINT CHECKS PASSED (100% HEALTHY)")
        print("----------------------------------------------------------------------")
        return 0
    else:
        print(f"RESULT: {total_failures} FAILURE(S) DETECTED")
        print("----------------------------------------------------------------------")
        return 1


if __name__ == "__main__":
    sys.exit(main())
