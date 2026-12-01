"""End-to-end test for the Approval Agent role: login, application approval,
change-of-details approval, and confirming Admin can no longer act on either."""
from __future__ import annotations

import os
import sys
from pathlib import Path
from unittest.mock import MagicMock, patch

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import django

os.environ.setdefault("DJANGO_SETTINGS_MODULE", "portal.settings")
django.setup()

from django.contrib.auth.models import User
from django.test import Client
from django.urls import reverse, NoReverseMatch

from registration.views import APPROVAL_AGENT_EMAIL, APPROVAL_AGENT_PASSWORD, ADMIN_EMAIL, ADMIN_PASSWORD

HOST = "127.0.0.1"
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


APPLICATION_ROW = {
    "id": "app-1",
    "applicant_email": "applicant@example.com",
    "company_name": "Test Approval Co",
    "business_type": "Sole Proprietorship",
    "application_status": "pending",
    "submitted_at": "2026-01-01T00:00:00Z",
    "reviewed_at": None,
    "form_payload": {
        "business_type": "Sole Proprietorship",
        "proprietor_details": {"first_name": "Ama", "last_name": "Serwaa"},
        "source_form_fields": {"sole_business_name": "Test Approval Co"},
    },
}

PAYMENT_ROW = {
    "applicant_email": "applicant@example.com",
    "company_name": "Test Approval Co",
    "payment_status": "paid_verified",
    "amount_paid": 500.0,
}

CHANGE_BATCH_ROWS = [
    {
        "id": 1,
        "batch_id": "batch-1",
        "application_id": "app-1",
        "applicant_email": "applicant@example.com",
        "company_name": "Test Approval Co",
        "business_type": "Sole Proprietorship",
        "change_type": "address",
        "change_label": "Registered Address",
        "reason": "We moved offices to a new digital address.",
        "proposed_changes": {"sole_registered_digital_address": "GA-999-9999"},
        "previous_snapshot": {"sole_registered_digital_address": "GA-111-1111"},
        "fee_amount": 100.0,
        "request_status": "pending",
        "accounts_status": "approved",
        "payment_reference": "COD_TEST_REF",
        "submitted_at": "2026-01-02T00:00:00Z",
    }
]


def make_supabase_mock(*, application_row=None, payment_row=None, change_rows=None):
    application_row = dict(application_row or APPLICATION_ROW)
    payment_row = dict(payment_row or PAYMENT_ROW)
    change_rows = [dict(r) for r in (change_rows if change_rows is not None else CHANGE_BATCH_ROWS)]

    mock = MagicMock()
    updates = {"company_applications": [], "company_change_detail_requests": []}

    def table(name: str):
        t = MagicMock()

        if name == "company_applications":
            # List view: select("*").order(...).execute()
            t.select.return_value.order.return_value.execute.return_value = MagicMock(data=[application_row])
            # Action lookups: select(...).eq("id", x).limit(1).execute()
            t.select.return_value.eq.return_value.limit.return_value.execute.return_value = MagicMock(
                data=[application_row]
            )

            def update(payload):
                updates["company_applications"].append(payload)
                merged = dict(application_row)
                merged.update(payload)
                result = MagicMock()
                result.eq.return_value.execute.return_value = MagicMock(data=[merged])
                return result

            t.update.side_effect = update
            t._updates = updates["company_applications"]
            return t

        if name == "company_registration_documents":
            t.select.return_value.execute.return_value = MagicMock(data=[])
            return t

        if name == "company_application_payments":
            t.select.return_value.execute.return_value = MagicMock(data=[payment_row])
            t.select.return_value.eq.return_value.eq.return_value.limit.return_value.execute.return_value = MagicMock(
                data=[payment_row]
            )
            return t

        if name == "company_change_detail_requests":
            # Action lookup: select("*").eq("batch_id", x).execute()
            t.select.return_value.eq.return_value.execute.return_value = MagicMock(data=change_rows)
            # List view: select("*").order(...).limit(...).eq("request_status", x).execute()
            t.select.return_value.order.return_value.limit.return_value.eq.return_value.execute.return_value = (
                MagicMock(data=change_rows)
            )
            # List view with status_filter="all": select("*").order(...).limit(...).execute()
            t.select.return_value.order.return_value.limit.return_value.execute.return_value = MagicMock(
                data=change_rows
            )

            def update(payload):
                updates["company_change_detail_requests"].append(payload)
                result = MagicMock()
                result.eq.return_value.execute.return_value = MagicMock(data=change_rows)
                return result

            t.update.side_effect = update
            return t

        t.select.return_value.execute.return_value = MagicMock(data=[])
        t.select.return_value.eq.return_value.order.return_value.limit.return_value.execute.return_value = MagicMock(
            data=[]
        )
        return t

    mock.table.side_effect = table
    mock._updates = updates
    return mock


def login_as(client: Client, email: str, password: str):
    return client.post(
        reverse("account"),
        {"action": "login", "email": email, "password": password},
        HTTP_HOST=HOST,
    )


def test_approval_agent_login():
    client = Client()
    resp = login_as(client, APPROVAL_AGENT_EMAIL, APPROVAL_AGENT_PASSWORD)
    if resp.status_code != 302 or resp.url != reverse("approval_agent_dashboard"):
        fail("approval agent login redirects to dashboard", f"status={resp.status_code}, url={getattr(resp, 'url', '')}")
        return None
    ok("approval agent login redirects to dashboard")

    session = client.session
    if session.get("is_approval_agent") is not True:
        fail("is_approval_agent session flag set")
    else:
        ok("is_approval_agent session flag set")
    if session.get("is_portal_admin") or session.get("is_accounts_unit") or session.get("is_it_unit"):
        fail("other role flags stay False")
    else:
        ok("other role flags stay False")
    return client


def test_approval_agent_applications_page(client: Client):
    supabase = make_supabase_mock()
    with patch("registration.views.get_service_supabase_client", return_value=supabase):
        resp = client.get(reverse("approval_agent_applications"), HTTP_HOST=HOST)
    if resp.status_code != 200:
        fail("approval agent applications page loads", f"status={resp.status_code}")
        return
    ok("approval agent applications page loads")
    html = resp.content.decode()
    if "Test Approval Co" not in html:
        fail("pending application row rendered")
    else:
        ok("pending application row rendered")
    if 'name="action_name" value="approve"' not in html:
        fail("approve button present on approval agent page")
    else:
        ok("approve button present on approval agent page")


def test_approval_agent_application_approve(client: Client):
    supabase = make_supabase_mock()
    with (
        patch("registration.views.get_service_supabase_client", return_value=supabase),
        patch("registration.views.send_resend_email", return_value=(True, "ok")),
        patch("registration.views._collect_approval_context", return_value={}),
        patch("registration.views._build_certificate_pdf_bytes", return_value=b"cert"),
        patch("registration.views._build_form_a_pdf_bytes", return_value=b"forma"),
    ):
        resp = client.post(
            reverse("approval_agent_application_action"),
            {"application_id": "app-1", "action_name": "approve"},
            HTTP_HOST=HOST,
        )
    if resp.status_code != 302 or resp.url != reverse("approval_agent_applications"):
        fail("application approve redirects correctly", f"status={resp.status_code}, url={getattr(resp, 'url', '')}")
        return
    ok("application approve redirects correctly")

    app_updates = supabase._updates["company_applications"]
    approved_update = next((u for u in app_updates if u.get("application_status") == "approved"), None)
    if not approved_update:
        fail("application_status set to approved", str(app_updates))
    else:
        ok("application_status set to approved")


def test_approval_agent_change_of_details_page(client: Client):
    supabase = make_supabase_mock()
    with patch("registration.views.get_service_supabase_client", return_value=supabase):
        resp = client.get(reverse("approval_agent_change_of_details") + "?status=pending", HTTP_HOST=HOST)
    if resp.status_code != 200:
        fail("approval agent change-of-details page loads", f"status={resp.status_code}")
        return
    ok("approval agent change-of-details page loads")
    html = resp.content.decode()
    if "Registered Address" not in html or 'data-cod-decide="approve"' not in html:
        fail("pending batch with approve form rendered")
    else:
        ok("pending batch with approve form rendered")


def test_approval_agent_change_detail_approve(client: Client):
    supabase = make_supabase_mock()
    with patch("registration.views.get_service_supabase_client", return_value=supabase), \
         patch("registration.views.send_resend_email", return_value=(True, "ok")):
        resp = client.post(
            reverse("approval_agent_change_detail_action"),
            {"batch_id": "batch-1", "action_name": "approve", "admin_note": "Looks good."},
            HTTP_HOST=HOST,
        )
    if resp.status_code != 302 or resp.url != f"{reverse('approval_agent_change_of_details')}?status=approved":
        fail("change-of-details approve redirects correctly", f"status={resp.status_code}, url={getattr(resp, 'url', '')}")
        return
    ok("change-of-details approve redirects correctly")

    cdr_updates = supabase._updates["company_change_detail_requests"]
    approved_update = next((u for u in cdr_updates if u.get("request_status") == "approved"), None)
    if not approved_update:
        fail("company_change_detail_requests.request_status set to approved", str(cdr_updates))
    else:
        ok("company_change_detail_requests.request_status set to approved")

    app_updates = supabase._updates["company_applications"]
    if not app_updates or "amendment_history" not in (app_updates[-1].get("form_payload") or {}):
        fail("amendment_history written to application form_payload")
    else:
        history = app_updates[-1]["form_payload"]["amendment_history"]
        entry_ok = bool(history) and history[-1].get("status") == "approved" and "address" in (history[-1].get("change_types") or [])
        if entry_ok:
            ok("amendment_history entry shaped correctly")
        else:
            fail("amendment_history entry shaped correctly", str(history))


CHANGE_BATCH_ROWS_BUSINESS_NAME = [
    {
        "id": 2,
        "batch_id": "batch-2",
        "application_id": "app-1",
        "applicant_email": "applicant@example.com",
        "company_name": "Test Approval Co",
        "business_type": "Sole Proprietorship",
        "change_type": "business_name",
        "change_label": "Business Name",
        "reason": "Rebranding to better reflect our services.",
        "proposed_changes": {"sole_business_name": "New Name Ventures"},
        "previous_snapshot": {"sole_business_name": "Test Approval Co"},
        "fee_amount": 100.0,
        "request_status": "pending",
        "accounts_status": "approved",
        "payment_reference": "COD_TEST_REF_2",
        "submitted_at": "2026-01-03T00:00:00Z",
    }
]


def test_approval_agent_change_detail_approve_business_name(client: Client):
    supabase = make_supabase_mock(change_rows=CHANGE_BATCH_ROWS_BUSINESS_NAME)
    with patch("registration.views.get_service_supabase_client", return_value=supabase), \
         patch("registration.views.send_resend_email", return_value=(True, "ok")):
        resp = client.post(
            reverse("approval_agent_change_detail_action"),
            {"batch_id": "batch-2", "action_name": "approve", "admin_note": "Approved rebrand."},
            HTTP_HOST=HOST,
        )
    if resp.status_code != 302 or resp.url != f"{reverse('approval_agent_change_of_details')}?status=approved":
        fail(
            "business name change approve redirects correctly",
            f"status={resp.status_code}, url={getattr(resp, 'url', '')}",
        )
        return
    ok("business name change approve redirects correctly")

    app_updates = supabase._updates["company_applications"]
    if not app_updates:
        fail("application updated on business name change approval")
        return

    last_update = app_updates[-1]
    if last_update.get("company_name") != "New Name Ventures":
        fail("company_name updated to new business name", str(last_update.get("company_name")))
    else:
        ok("company_name updated to new business name")

    history = (last_update.get("form_payload") or {}).get("amendment_history") or []
    entry = history[-1] if history else {}
    change = entry.get("business_name_change")
    if (
        isinstance(change, dict)
        and change.get("from") == "Test Approval Co"
        and change.get("to") == "New Name Ventures"
        and change.get("changed_at")
    ):
        ok("business_name_change captured with from/to/changed_at")
    else:
        fail("business_name_change captured with from/to/changed_at", str(entry))


def test_admin_read_only():
    client = Client()
    resp = login_as(client, ADMIN_EMAIL, ADMIN_PASSWORD)
    if resp.status_code != 302 or resp.url != reverse("admin_dashboard"):
        fail("admin login still works", f"status={resp.status_code}")
        return
    ok("admin login still works")

    supabase = make_supabase_mock()
    with patch("registration.views.get_service_supabase_client", return_value=supabase):
        apps_resp = client.get(reverse("admin_applications"), HTTP_HOST=HOST)
        cod_resp = client.get(reverse("admin_change_of_details") + "?status=pending", HTTP_HOST=HOST)

    apps_html = apps_resp.content.decode()
    if 'name="action_name" value="approve"' in apps_html or "data-open-edit-modal" in apps_html:
        fail("admin applications page has no approve/edit controls")
    else:
        ok("admin applications page has no approve/edit controls")
    if "Test Approval Co" in apps_html:
        ok("admin can still see application data (read-only)")
    else:
        fail("admin can still see application data (read-only)")

    cod_html = cod_resp.content.decode()
    if 'value="approve"' in cod_html or 'value="reject"' in cod_html:
        fail("admin change-of-details page has no approve/reject controls")
    else:
        ok("admin change-of-details page has no approve/reject controls")
    if "Registered Address" in cod_html:
        ok("admin can still see change-of-details data (read-only)")
    else:
        fail("admin can still see change-of-details data (read-only)")

    # The old action URL names must no longer exist at all.
    for old_name in ("admin_application_action", "admin_application_edit_action", "admin_change_detail_action"):
        try:
            reverse(old_name)
            fail(f"old URL name removed: {old_name}", "reverse() unexpectedly succeeded")
        except NoReverseMatch:
            ok(f"old URL name removed: {old_name}")

    # Posting to the raw legacy paths must 404 now that the routes are gone.
    for path in ("/admin-applications/action/", "/admin-applications/edit/", "/admin-change-of-details/action/"):
        resp = client.post(path, {}, HTTP_HOST=HOST)
        if resp.status_code == 404:
            ok(f"legacy path 404s: {path}")
        else:
            fail(f"legacy path 404s: {path}", f"status={resp.status_code}")


def test_admin_cannot_use_approval_agent_endpoints():
    client = Client()
    login_as(client, ADMIN_EMAIL, ADMIN_PASSWORD)
    supabase = make_supabase_mock()
    with patch("registration.views.get_service_supabase_client", return_value=supabase):
        resp = client.post(
            reverse("approval_agent_application_action"),
            {"application_id": "app-1", "action_name": "approve"},
            HTTP_HOST=HOST,
        )
    if resp.status_code == 302 and resp.url == reverse("account"):
        ok("admin blocked from approval_agent_application_action")
    else:
        fail("admin blocked from approval_agent_application_action", f"status={resp.status_code}, url={getattr(resp, 'url', '')}")

    if supabase._updates["company_applications"]:
        fail("admin's blocked request made no application_status writes", str(supabase._updates["company_applications"]))
    else:
        ok("admin's blocked request made no application_status writes")


def main() -> int:
    print("Approval Agent role — end-to-end test\n")

    client = test_approval_agent_login()
    if client is not None:
        test_approval_agent_applications_page(client)
        test_approval_agent_application_approve(client)
        test_approval_agent_change_of_details_page(client)
        test_approval_agent_change_detail_approve(client)
        test_approval_agent_change_detail_approve_business_name(client)

    test_admin_read_only()
    test_admin_cannot_use_approval_agent_endpoints()

    print(f"\nResult: {PASS} passed, {FAIL} failed")
    return 0 if FAIL == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
