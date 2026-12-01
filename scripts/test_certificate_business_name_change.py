"""Unit tests for the Certificate of Registration's business-name-change note.

Covers `_collect_approval_context` / `_build_certificate_template_context`
(picking the latest approved rename out of `amendment_history`) and the
`certificate_of_registration.html` template output (old name mentioned, new
name bolded and standing out, brief dated sentence — or nothing at all when
the business was never renamed).
"""
from __future__ import annotations

import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import django

os.environ.setdefault("DJANGO_SETTINGS_MODULE", "portal.settings")
django.setup()

from django.template.loader import render_to_string

from registration.views import _build_certificate_template_context, _collect_approval_context

PASS = 0
FAIL = 0


def ok(name: str) -> None:
    global PASS
    PASS += 1
    print(f"  PASS  {name}")


def fail(name: str, detail: str = "") -> None:
    global FAIL
    FAIL += 1
    suffix = f" — {detail}" if detail else ""
    print(f"  FAIL  {name}{suffix}")


def base_row(**overrides) -> dict:
    row = {
        "id": "app-1",
        "applicant_email": "applicant@example.com",
        "company_name": "New Name Ventures",
        "business_type": "Sole Proprietorship",
        "application_status": "approved",
        "submitted_at": "2026-01-01T00:00:00Z",
        "reviewed_at": "2026-03-15T00:00:00Z",
        "business_registration_code": "BN-TEST-001",
        "form_payload": {
            "business_type": "Sole Proprietorship",
            "proprietor_details": {"first_name": "Ama", "last_name": "Serwaa"},
        },
    }
    row.update(overrides)
    return row


def test_no_rename_yields_no_context() -> None:
    row = base_row()
    ctx = _collect_approval_context(row)
    if ctx.get("business_name_change") is not None:
        fail("no amendment_history -> business_name_change is None", str(ctx.get("business_name_change")))
    else:
        ok("no amendment_history -> business_name_change is None")

    tpl_ctx = _build_certificate_template_context(ctx)
    if tpl_ctx.get("business_name_change") is not None:
        fail("template context business_name_change is None", str(tpl_ctx.get("business_name_change")))
        return
    ok("template context business_name_change is None")

    html = render_to_string("certificate_of_registration.html", tpl_ctx)
    # ".name-change-note" also appears unconditionally in the <style> block,
    # so check for the rendered element itself, not the CSS class name.
    if '<div class="name-change-note">' in html or "has since been renamed to" in html:
        fail("certificate HTML has no name-change note when unrenamed")
    else:
        ok("certificate HTML has no name-change note when unrenamed")


def test_rejected_change_ignored() -> None:
    row = base_row(company_name="Test Approval Co")
    row["form_payload"]["amendment_history"] = [
        {
            "status": "rejected",
            "change_types": ["business_name"],
            "business_name_change": {
                "from": "Test Approval Co",
                "to": "Should Not Appear Ltd",
                "changed_at": "2026-02-01T00:00:00Z",
            },
        }
    ]
    ctx = _collect_approval_context(row)
    if ctx.get("business_name_change") is not None:
        fail("rejected rename ignored", str(ctx.get("business_name_change")))
    else:
        ok("rejected rename ignored")


def test_approved_rename_surfaces_and_renders() -> None:
    row = base_row()
    row["form_payload"]["amendment_history"] = [
        {
            "status": "approved",
            "change_types": ["address"],
            "reviewed_at": "2026-02-01T00:00:00Z",
        },
        {
            "status": "approved",
            "change_types": ["business_name"],
            "reviewed_at": "2026-03-15T00:00:00Z",
            "business_name_change": {
                "from": "Test Approval Co",
                "to": "New Name Ventures",
                "changed_at": "2026-03-15T00:00:00Z",
            },
        },
    ]
    ctx = _collect_approval_context(row)
    change = ctx.get("business_name_change")
    if not (
        isinstance(change, dict)
        and change.get("from_name") == "Test Approval Co"
        and change.get("to_name") == "New Name Ventures"
    ):
        fail("approved rename surfaced in approval context", str(change))
        return
    ok("approved rename surfaced in approval context")

    tpl_ctx = _build_certificate_template_context(ctx)
    tpl_change = tpl_ctx.get("business_name_change")
    if not (
        isinstance(tpl_change, dict)
        and tpl_change.get("from_name") == "Test Approval Co"
        and tpl_change.get("to_name") == "New Name Ventures"
        and tpl_change.get("changed_at")
    ):
        fail("template context has formatted rename", str(tpl_change))
        return
    ok("template context has formatted rename")

    html = render_to_string("certificate_of_registration.html", tpl_ctx)
    checks = [
        ("TEST APPROVAL CO", "old name mentioned in certificate HTML"),
        ("NEW NAME VENTURES", "new name mentioned in certificate HTML"),
        ('class="name-change-note-new">NEW NAME VENTURES', "new name rendered in its own standout element"),
        ("Name changed on", "brief dated sentence present"),
    ]
    for token, label in checks:
        if token in html:
            ok(label)
        else:
            fail(label, f"token={token!r} not found")


def test_multiple_renames_uses_latest() -> None:
    row = base_row(company_name="Third Name Co")
    row["form_payload"]["amendment_history"] = [
        {
            "status": "approved",
            "change_types": ["business_name"],
            "reviewed_at": "2026-01-10T00:00:00Z",
            "business_name_change": {
                "from": "Original Co",
                "to": "Second Name Co",
                "changed_at": "2026-01-10T00:00:00Z",
            },
        },
        {
            "status": "approved",
            "change_types": ["business_name"],
            "reviewed_at": "2026-04-01T00:00:00Z",
            "business_name_change": {
                "from": "Second Name Co",
                "to": "Third Name Co",
                "changed_at": "2026-04-01T00:00:00Z",
            },
        },
    ]
    ctx = _collect_approval_context(row)
    change = ctx.get("business_name_change")
    if not (
        isinstance(change, dict)
        and change.get("from_name") == "Second Name Co"
        and change.get("to_name") == "Third Name Co"
    ):
        fail("latest rename wins when there are multiple", str(change))
    else:
        ok("latest rename wins when there are multiple")


def main() -> int:
    print("Certificate business-name-change note tests\n")
    test_no_rename_yields_no_context()
    test_rejected_change_ignored()
    test_approved_rename_surfaces_and_renders()
    test_multiple_renames_uses_latest()
    print(f"\nResult: {PASS} passed, {FAIL} failed")
    return 0 if FAIL == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
