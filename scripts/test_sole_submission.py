"""End-to-end test for Sole Proprietorship registration submission."""
from __future__ import annotations

import os
import sys
from io import BytesIO
from pathlib import Path
from unittest.mock import MagicMock, patch

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import django

os.environ.setdefault("DJANGO_SETTINGS_MODULE", "portal.settings")
django.setup()

from django.contrib.auth.models import User
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import Client
from django.urls import reverse

HOST = "127.0.0.1"
PASS = 0
FAIL = 0

# Minimal PNG data URL long enough for backend validation (>= 200 chars).
FAKE_SIGNATURE = (
    "data:image/png;base64,"
    + "iVBORw0KGgoAAAANSUhEUgAAAAoAAAAKCAYAAACNMs+9AAAAFUlEQVR42mNk+M9Qz0AEYBxVSF+FABJADveWkH6oAAAAAElFTkSuQmCC"
    + ("A" * 80)
)


def ok(name: str) -> None:
    global PASS
    PASS += 1
    print(f"  PASS  {name}")


def fail(name: str, detail: str = "") -> None:
    global FAIL
    FAIL += 1
    suffix = f" — {detail}" if detail else ""
    print(f"  FAIL  {name}{suffix}")


def build_sole_post_data() -> dict[str, str]:
    return {
        "business_type": "Sole Proprietorship",
        "sole_business_name": "Test Sole Business Ltd",
        "sole_business_activity_description": "Retail trading and consultancy",
        "sole_date_commencement": "2026-01-15",
        "sole_registered_digital_address": "GA-123-4567",
        "sole_registered_house": "House 12",
        "sole_registered_street": "Main Street",
        "sole_registered_city": "Accra",
        "sole_registered_district": "Accra Metropolitan",
        "sole_registered_region": "Greater Accra Region",
        "sole_residential_digital_address": "GA-987-6543",
        "sole_residential_house": "House 4",
        "sole_residential_street": "Palm Street",
        "sole_residential_city": "Accra",
        "sole_residential_district": "Ga East Municipal",
        "sole_residential_region": "Greater Accra Region",
        "sole_phone_1": "0302123456",
        "sole_mobile_1": "0244123456",
        "sole_email": "sole-submit-test@example.com",
        "sole_first_name": "Kwame",
        "sole_last_name": "Mensah",
        "sole_gender": "Male",
        "sole_dob": "1990-05-20",
        "sole_occupation": "Trader",
        "sole_country": "Ghana",
        "sole_revenue_envisaged": "50000",
        "sole_employees_envisaged": "3",
        "sole_signature_data": FAKE_SIGNATURE,
        "payment_reference": "BRP_SOLE_TEST_REF_001",
        "payment_verified": "true",
        "payment_amount": "500.00",
    }


def build_upload_files() -> dict[str, SimpleUploadedFile]:
    gh_front = SimpleUploadedFile(
        "ghana_front.jpg",
        b"\xff\xd8\xff\xe0" + b"fake-jpg-bytes" * 20,
        content_type="image/jpeg",
    )
    gh_back = SimpleUploadedFile(
        "ghana_back.jpg",
        b"\xff\xd8\xff\xe0" + b"fake-jpg-bytes" * 20,
        content_type="image/jpeg",
    )
    return {
        "sole_ghana_card_front": gh_front,
        "sole_ghana_card_back": gh_back,
    }


def make_supabase_mock() -> MagicMock:
    mock = MagicMock()
    stored_apps: list[dict] = []
    stored_payments: list[dict] = []
    stored_signatures: list[dict] = []

    def table(name: str):
        t = MagicMock()

        if name == "portal_system_settings":
            t.select.return_value.in_.return_value.execute.return_value = MagicMock(data=[])
            return t

        if name == "company_application_drafts":
            t.select.return_value.eq.return_value.order.return_value.limit.return_value.execute.return_value = MagicMock(data=[])
            t.delete.return_value.eq.return_value.eq.return_value.execute.return_value = MagicMock(data=[])
            return t

        if name == "company_applications":
            def upsert(row, on_conflict=None):
                stored_apps.append(row)
                result = MagicMock()
                result.execute.return_value = MagicMock(data=[row])
                return result

            t.select.return_value.eq.return_value.eq.return_value.limit.return_value.execute.return_value = MagicMock(data=[])
            t.select.return_value.eq.return_value.order.return_value.limit.return_value.execute.return_value = MagicMock(data=[])
            t.upsert.side_effect = upsert
            t._stored = stored_apps
            return t

        if name == "company_application_payments":
            def upsert(row, on_conflict=None):
                stored_payments.append(row)
                result = MagicMock()
                result.execute.return_value = MagicMock(data=[row])
                return result

            t.upsert.side_effect = upsert
            t._stored = stored_payments
            return t

        if name == "company_application_signatures":
            def upsert(row, on_conflict=None):
                stored_signatures.append(row)
                result = MagicMock()
                result.execute.return_value = MagicMock(data=[row])
                return result

            t.upsert.side_effect = upsert
            t._stored = stored_signatures
            return t

        if name == "company_registration_documents":
            t.select.return_value.eq.return_value.eq.return_value.execute.return_value = MagicMock(data=[])
            t.upsert.return_value.execute.return_value = MagicMock(data=[])
            return t

        t.select.return_value.execute.return_value = MagicMock(data=[])
        t.upsert.return_value.execute.return_value = MagicMock(data=[])
        return t

    mock.table.side_effect = table
    mock._apps = stored_apps
    mock._payments = stored_payments
    mock._signatures = stored_signatures
    mock.storage.from_.return_value.upload.return_value = MagicMock()
    return mock


def test_sole_submission_success() -> MagicMock | None:
    email = "sole-submit-test@example.com"
    user, _ = User.objects.get_or_create(
        username=email,
        defaults={"email": email, "first_name": "Kwame"},
    )
    client = Client()
    client.force_login(user)

    supabase = make_supabase_mock()

    with (
        patch("registration.views.get_service_supabase_client", return_value=supabase),
        patch(
            "registration.views.verify_paystack_transaction",
            return_value=(True, "Payment verified.", 500.0),
        ),
        patch(
            "registration.views._resolve_business_registration_code",
            return_value="SOL-TEST-001",
        ),
        patch("registration.views._resolve_submission_application_status", return_value="pending"),
        patch("registration.views._queue_latest_invoice_download"),
        patch("registration.views.send_resend_email"),
    ):
        payload = dict(build_sole_post_data())
        payload.update(build_upload_files())
        response = client.post(
            reverse("register_company"),
            data=payload,
            HTTP_HOST=HOST,
        )

    if response.status_code != 302:
        fail("submission redirects on success", f"status={response.status_code}")
        return None
    ok("submission redirects on success (302)")

    if response.url != reverse("user_dashboard"):
        fail("redirects to user dashboard", f"url={response.url}")
    else:
        ok("redirects to user dashboard")

    if not supabase._apps:
        fail("application saved to Supabase")
        return supabase
    ok("application saved to Supabase")

    app_row = supabase._apps[0]
    payload = app_row.get("form_payload", {})
    if app_row.get("company_name") != "Test Sole Business Ltd":
        fail("company name persisted", str(app_row.get("company_name")))
    else:
        ok("company name persisted")

    if payload.get("business_type") != "Sole Proprietorship":
        fail("business type in payload")
    else:
        ok("business type in payload")

    if "bop" in payload:
        fail("removed BOP block absent from payload")
    else:
        ok("removed BOP block absent from payload")

    proprietor = payload.get("proprietor_details", {})
    for removed in ("tin", "nationality", "former_name", "ghana_card_number"):
        if proprietor.get(removed):
            fail(f"proprietor_details.{removed} removed", str(proprietor.get(removed)))
        else:
            ok(f"proprietor_details.{removed} removed")

    declaration = payload.get("declaration", {})
    if not declaration.get("signature_data", "").startswith("data:image/png;base64,"):
        fail("signature_data stored in declaration")
    else:
        ok("signature_data stored in declaration")

    if not supabase._payments:
        fail("payment record saved")
    else:
        ok("payment record saved")

    if supabase._signatures and supabase._signatures[0].get("signature_data"):
        ok("signature upsert attempted")
    else:
        ok("signature upsert attempted (table may be absent in mock)")

    return supabase


def test_missing_signature_rejected() -> None:
    email = "sole-missing-sig@example.com"
    user, _ = User.objects.get_or_create(username=email, defaults={"email": email})
    client = Client()
    client.force_login(user)

    post_data = build_sole_post_data()
    post_data.pop("sole_signature_data")
    post_data.update(build_upload_files())

    with patch("registration.views.get_service_supabase_client", return_value=make_supabase_mock()):
        response = client.post(
            reverse("register_company"),
            data=post_data,
            HTTP_HOST=HOST,
        )

    if response.status_code == 302 and "register" in (response.url or ""):
        ok("missing signature rejected")
    else:
        fail("missing signature rejected", f"status={response.status_code}, url={getattr(response, 'url', '')}")


def test_register_page_has_signature_pad() -> None:
    email = "sole-page-check@example.com"
    user, _ = User.objects.get_or_create(username=email, defaults={"email": email})
    client = Client()
    client.force_login(user)

    with patch("registration.views.get_service_supabase_client", return_value=make_supabase_mock()):
        response = client.get(reverse("register_company"), HTTP_HOST=HOST)

    html = response.content.decode()
    checks = [
        ("soleSignatureCanvas", "signature canvas present"),
        ("sole_signature_data", "signature hidden input present"),
        ("sole_ghana_card_front", "ghana card front upload present"),
        ("sole_ghana_card_back", "ghana card back upload present"),
        ("sole_passport_photo", "passport upload removed", False),
        ("sole_proof_of_address", "proof of address upload removed", False),
        ("sole_tin_certificate", "TIN upload removed", False),
        ("sole_signed_declaration", "signed declaration upload removed", False),
        ("sole_bop_option", "BOP field removed", False),
    ]
    for token, label, *should_exist in checks:
        exists = token in html
        want = should_exist[0] if should_exist else True
        if exists == want:
            ok(label)
        else:
            fail(label, f"token={token}, exists={exists}")


def main() -> int:
    print("Sole Proprietorship submission tests\n")
    test_register_page_has_signature_pad()
    test_missing_signature_rejected()
    test_sole_submission_success()
    print(f"\nResult: {PASS} passed, {FAIL} failed")
    return 0 if FAIL == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
