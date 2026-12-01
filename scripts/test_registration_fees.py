"""Quick verification for per-business-type registration fees."""
from __future__ import annotations

import os
import re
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

from registration.business_types import BUSINESS_TYPE_SLUGS, BUSINESS_TYPES, business_type_setting_key
from registration.supabase_client import get_service_supabase_client
from registration.views import ADMIN_EMAIL, DEFAULT_REGISTRATION_FEE, load_all_registration_fees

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


def test_load_fees_with_per_type_settings() -> None:
    mock_supabase = MagicMock()
    mock_supabase.table.return_value.select.return_value.in_.return_value.execute.return_value.data = [
        {"setting_key": business_type_setting_key("Sole Proprietorship"), "setting_value": "100"},
        {"setting_key": business_type_setting_key("Partnership"), "setting_value": "200"},
        {"setting_key": business_type_setting_key("Company Limited by Guarantee"), "setting_value": "300"},
        {"setting_key": business_type_setting_key("Company by Limited Shares"), "setting_value": "400"},
    ]
    fees = load_all_registration_fees(mock_supabase)
    expected = {
        "Sole Proprietorship": 100.0,
        "Partnership": 200.0,
        "Company Limited by Guarantee": 300.0,
        "Company by Limited Shares": 400.0,
    }
    if fees == expected:
        ok("load_all_registration_fees returns per-type values")
    else:
        fail("load_all_registration_fees returns per-type values", f"got {fees}")


def test_load_fees_global_fallback() -> None:
    mock_supabase = MagicMock()
    mock_supabase.table.return_value.select.return_value.in_.return_value.execute.return_value.data = [
        {"setting_key": "registration_fee", "setting_value": "550"},
    ]
    fees = load_all_registration_fees(mock_supabase)
    if all(fees[bt] == 550.0 for bt in BUSINESS_TYPES):
        ok("load_all_registration_fees falls back to global registration_fee")
    else:
        fail("load_all_registration_fees falls back to global registration_fee", f"got {fees}")


def test_load_fees_default_without_supabase() -> None:
    fees = load_all_registration_fees(None)
    if all(fees[bt] == DEFAULT_REGISTRATION_FEE for bt in BUSINESS_TYPES):
        ok("load_all_registration_fees uses default when Supabase unavailable")
    else:
        fail("load_all_registration_fees uses default when Supabase unavailable", f"got {fees}")


def test_admin_system_get_renders_all_fee_fields() -> None:
    client = Client()
    user, _ = User.objects.get_or_create(
        username=ADMIN_EMAIL,
        defaults={"email": ADMIN_EMAIL, "is_staff": True, "is_superuser": True},
    )
    client.force_login(user)
    session = client.session
    session["is_portal_admin"] = True
    session.save()

    mock_supabase = MagicMock()
    mock_supabase.table.return_value.select.return_value.in_.return_value.execute.return_value.data = []

    with patch("registration.views.get_service_supabase_client", return_value=mock_supabase):
        response = client.get("/admin-system/", HTTP_HOST=HOST)

    if response.status_code != 200:
        fail("admin-system GET returns 200", f"status={response.status_code}")
        return

    html = response.content.decode()
    missing = [slug for slug in BUSINESS_TYPE_SLUGS.values() if f'name="registration_fee_{slug}"' not in html]
    if not missing:
        ok("admin-system GET renders all four fee inputs")
    else:
        fail("admin-system GET renders all four fee inputs", f"missing {missing}")

    for business_type in BUSINESS_TYPES:
        if business_type in html:
            ok(f"admin-system shows label for {business_type}")
        else:
            fail(f"admin-system shows label for {business_type}")


def test_admin_system_post_upserts_all_fees() -> None:
    client = Client()
    user, _ = User.objects.get_or_create(
        username=ADMIN_EMAIL,
        defaults={"email": ADMIN_EMAIL, "is_staff": True, "is_superuser": True},
    )
    client.force_login(user)
    session = client.session
    session["is_portal_admin"] = True
    session.save()

    upsert_payload: list[dict] = []

    def capture_upsert(rows, on_conflict=None):
        if isinstance(rows, list):
            upsert_payload.extend(rows)
        else:
            upsert_payload.append(rows)
        result = MagicMock()
        result.execute.return_value = MagicMock(data=[])
        return result

    mock_supabase = MagicMock()
    mock_supabase.table.return_value.select.return_value.in_.return_value.execute.return_value.data = []
    mock_supabase.table.return_value.upsert.side_effect = capture_upsert

    post_data = {f"registration_fee_{slug}": str(100 + idx * 50) for idx, slug in enumerate(BUSINESS_TYPE_SLUGS.values())}

    with patch("registration.views.get_service_supabase_client", return_value=mock_supabase):
        response = client.post("/admin-system/", post_data, HTTP_HOST=HOST)

    if response.status_code != 302:
        fail("admin-system POST redirects after save", f"status={response.status_code}")
        return
    ok("admin-system POST redirects after save")

    saved_keys = {row["setting_key"] for row in upsert_payload}
    expected_keys = {business_type_setting_key(bt) for bt in BUSINESS_TYPES}
    if saved_keys == expected_keys:
        ok("admin-system POST upserts all four fee setting keys")
    else:
        fail("admin-system POST upserts all four fee setting keys", f"saved={saved_keys}")


def test_register_company_context_includes_per_type_fees() -> None:
    client = Client()
    user, _ = User.objects.get_or_create(
        username="fee-test-user@example.com",
        defaults={"email": "fee-test-user@example.com"},
    )
    client.force_login(user)

    mock_supabase = MagicMock()
    mock_supabase.table.return_value.select.return_value.in_.return_value.execute.return_value.data = [
        {"setting_key": business_type_setting_key("Sole Proprietorship"), "setting_value": "120"},
        {"setting_key": business_type_setting_key("Partnership"), "setting_value": "220"},
        {"setting_key": business_type_setting_key("Company Limited by Guarantee"), "setting_value": "320"},
        {"setting_key": business_type_setting_key("Company by Limited Shares"), "setting_value": "420"},
    ]
    mock_supabase.table.return_value.select.return_value.eq.return_value.order.return_value.limit.return_value.execute.return_value.data = []
    mock_supabase.table.return_value.select.return_value.eq.return_value.limit.return_value.execute.return_value.data = []

    with patch("registration.views.get_service_supabase_client", return_value=mock_supabase):
        response = client.get("/register-company/", HTTP_HOST=HOST)

    if response.status_code != 200:
        fail("register-company GET returns 200", f"status={response.status_code}")
        return

    html = response.content.decode()
    checks = [
        ("registration_fee_sole", "120.00"),
        ("registration_fee_partnership", "220.00"),
        ("registration_fee_guarantee", "320.00"),
        ("registration_fee_limited_shares", "420.00"),
    ]
    for label, amount in checks:
        if amount in html:
            ok(f"register-company displays GHS {amount}")
        else:
            fail(f"register-company displays GHS {amount}")

    if '"Sole Proprietorship": 120.0' in html or '"Sole Proprietorship":120.0' in html.replace(" ", ""):
        ok("register-company embeds per-type fees JSON for Paystack")
    else:
        fail("register-company embeds per-type fees JSON for Paystack")


def test_live_supabase_and_http() -> None:
    supabase = get_service_supabase_client()
    if not supabase:
        fail("live Supabase client configured")
        return
    ok("live Supabase client configured")

    try:
        fees = load_all_registration_fees(supabase)
        ok(f"live load_all_registration_fees ({len(fees)} types)")
        for bt in BUSINESS_TYPES:
            print(f"         {bt}: GHS {fees[bt]:.2f}")
    except Exception as exc:
        fail("live load_all_registration_fees", str(exc))
        return

    try:
        import urllib.request

        with urllib.request.urlopen("http://127.0.0.1:8000/admin-system/", timeout=5) as resp:
            if resp.status in (200, 302):
                ok("live /admin-system/ reachable (redirects to login if unauthenticated)")
            else:
                fail("live /admin-system/ reachable", f"status={resp.status}")
    except Exception as exc:
        fail("live /admin-system/ reachable", str(exc))


def main() -> int:
    print("Registration fee tests\n")
    print("Unit / view tests:")
    test_load_fees_with_per_type_settings()
    test_load_fees_global_fallback()
    test_load_fees_default_without_supabase()
    test_admin_system_get_renders_all_fee_fields()
    test_admin_system_post_upserts_all_fees()
    test_register_company_context_includes_per_type_fees()
    print("\nLive integration:")
    test_live_supabase_and_http()
    print(f"\nResult: {PASS} passed, {FAIL} failed")
    return 0 if FAIL == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
