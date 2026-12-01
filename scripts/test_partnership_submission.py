"""End-to-end test for Partnership (FORM B) registration submission."""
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
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import Client
from django.urls import reverse

from registration.views import PARTNERSHIP_STORAGE_BUCKET

HOST = "127.0.0.1"
PASS = 0
FAIL = 0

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


def build_partnership_post_data() -> dict[str, str]:
    data: dict[str, str] = {
        "business_type": "Partnership",
        "partnership_name": "Test Partnership Co",
        "part_business_activity_description": "General trading",
        "part_date_commencement": "2026-01-15",
        "part_isic_codes_json": '["0111"]',
        "part_primary_isic_code": "0111",
        "part_principal_digital_address": "GA-123-4567",
        "part_principal_house": "House 12",
        "part_principal_street": "Independence Ave",
        "part_principal_city": "Accra",
        "part_principal_district": "Accra Metropolitan",
        "part_principal_region": "Greater Accra Region",
        "part_revenue_envisaged": "50000",
        "part_employees_envisaged": "3",
        "part_witness_name": "Ama Serwaa",
        "part_witness_signature_data": FAKE_SIGNATURE,
        "part_partners_count": "2",
        "payment_reference": "BRP_PART_TEST_REF_001",
        "payment_verified": "true",
        "payment_amount": "500.00",
    }
    for index in (1, 2):
        prefix = f"part_partner{index}_"
        data.update(
            {
                f"{prefix}ghana_card": f"GHA-{index}00111111",
                f"{prefix}title": "Mr",
                f"{prefix}first_name": f"Partner{index}",
                f"{prefix}last_name": "Mensah",
                f"{prefix}gender": "Male",
                f"{prefix}dob": "1985-01-15" if index == 1 else "1987-06-20",
                f"{prefix}nationality": "Ghanaian",
                f"{prefix}occupation": "Trader",
                f"{prefix}house": f"House {index}",
                f"{prefix}city": "Accra",
                f"{prefix}region": "Greater Accra Region",
                f"{prefix}district": "Accra Metropolitan",
                f"{prefix}mobile_1": f"024410011{index}",
                f"{prefix}email": f"partner{index}@example.com",
                f"{prefix}signature_data": FAKE_SIGNATURE,
            }
        )
    return data


def build_upload_files() -> dict[str, SimpleUploadedFile]:
    jpeg = SimpleUploadedFile(
        "card.jpg",
        b"\xff\xd8\xff\xe0" + b"fake-jpeg-bytes" * 20,
        content_type="image/jpeg",
    )
    agreement = SimpleUploadedFile(
        "agreement.pdf",
        b"%PDF-1.4 fake partnership agreement",
        content_type="application/pdf",
    )
    return {
        "partnership_agreement": agreement,
        "part_partner1_ghana_card_front": jpeg,
        "part_partner1_ghana_card_back": jpeg,
        "part_partner2_ghana_card_front": jpeg,
        "part_partner2_ghana_card_back": jpeg,
    }


def make_supabase_mock() -> MagicMock:
    mock = MagicMock()
    stored_apps: list[dict] = []
    stored_payments: list[dict] = []
    stored_docs: list[dict] = []
    stored_signatures: list[dict] = []
    stored_partners: list[dict] = []
    uploaded_paths: list[tuple[str, str]] = []

    def storage_from(bucket: str):
        bucket_mock = MagicMock()

        def upload(*, path: str, file, file_options=None):
            uploaded_paths.append((bucket, path))
            return MagicMock()

        bucket_mock.upload = upload
        return bucket_mock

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

        if name == "company_registration_documents":
            def upsert(rows, on_conflict=None):
                if isinstance(rows, dict):
                    rows = [rows]
                stored_docs.extend(rows)
                result = MagicMock()
                result.execute.return_value = MagicMock(data=rows)
                return result

            t.select.return_value.eq.return_value.eq.return_value.execute.return_value = MagicMock(data=[])
            t.upsert.side_effect = upsert
            t._stored = stored_docs
            return t

        if name == "company_application_signatures":
            def upsert(row, on_conflict=None):
                if isinstance(row, dict):
                    stored_signatures.append(row)
                else:
                    stored_signatures.extend(row)
                result = MagicMock()
                result.execute.return_value = MagicMock(data=[row])
                return result

            t.upsert.side_effect = upsert
            t._stored = stored_signatures
            return t

        if name == "company_application_isic_codes":
            t.delete.return_value.eq.return_value.eq.return_value.eq.return_value.execute.return_value = MagicMock(data=[])
            t.insert.return_value.execute.return_value = MagicMock(data=[])
            return t

        if name == "company_partnership_partners":
            def insert(rows):
                if isinstance(rows, dict):
                    rows = [rows]
                stored_partners.extend(rows)
                result = MagicMock()
                result.execute.return_value = MagicMock(data=rows)
                return result

            t.delete.return_value.eq.return_value.eq.return_value.execute.return_value = MagicMock(data=[])
            t.insert.side_effect = insert
            t._stored = stored_partners
            return t

        t.select.return_value.execute.return_value = MagicMock(data=[])
        t.upsert.return_value.execute.return_value = MagicMock(data=[])
        return t

    mock.table.side_effect = table
    mock.storage.from_.side_effect = storage_from
    mock._apps = stored_apps
    mock._payments = stored_payments
    mock._docs = stored_docs
    mock._partners = stored_partners
    mock._signatures = stored_signatures
    mock._uploaded_paths = uploaded_paths
    return mock


def test_partnership_page_has_only_principal_address() -> None:
    email = "partnership-page-check@example.com"
    user, _ = User.objects.get_or_create(username=email, defaults={"email": email})
    client = Client()
    client.force_login(user)

    with patch("registration.views.get_service_supabase_client", return_value=make_supabase_mock()):
        response = client.get(reverse("register_company"), HTTP_HOST=HOST)

    html = response.content.decode()
    checks = [
        ("part_principal_digital_address", "principal address present", True),
        ("part_registered_digital_address", "registered address removed", False),
        ("part_postal_care_of", "postal address removed", False),
        ("part_email", "partnership email field removed", False),
        ("part_phone_1", "partnership phone field removed", False),
        ("part_website", "partnership website field removed", False),
    ]
    for token, label, want in checks:
        exists = token in html
        if exists == want:
            ok(label)
        else:
            fail(label, f"token={token}, exists={exists}")


def test_partnership_submission_success() -> None:
    email = "partnership-submit-test@example.com"
    user, _ = User.objects.get_or_create(
        username=email,
        defaults={"email": email, "first_name": "Ama"},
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
            return_value="PART-TEST-001",
        ),
        patch("registration.views._resolve_submission_application_status", return_value="pending"),
        patch("registration.views._queue_latest_invoice_download"),
        patch("registration.views.send_resend_email"),
    ):
        payload = dict(build_partnership_post_data())
        payload.update(build_upload_files())
        response = client.post(
            reverse("register_company"),
            data=payload,
            HTTP_HOST=HOST,
        )

    if response.status_code != 302:
        fail("submission redirects on success", f"status={response.status_code}")
        return
    ok("submission redirects on success (302)")

    if response.url != reverse("user_dashboard"):
        fail("redirects to user dashboard", f"url={response.url}")
    else:
        ok("redirects to user dashboard")

    if not supabase._apps:
        fail("application saved to Supabase")
        return
    ok("application saved to Supabase")

    app_row = supabase._apps[0]
    form_payload = app_row.get("form_payload", {})

    if form_payload.get("business_type") != "Partnership":
        fail("business_type in form_payload")
    else:
        ok("business_type in form_payload")

    if "registered_office" in form_payload:
        fail("registered_office absent from payload")
    else:
        ok("registered_office absent from payload")

    if "postal_address" in form_payload:
        fail("postal_address absent from payload")
    else:
        ok("postal_address absent from payload")

    if "contact_information" in form_payload:
        fail("contact_information absent from payload")
    else:
        ok("contact_information absent from payload")

    principal = form_payload.get("principal_place", {})
    if principal.get("digital_address") != "GA-123-4567":
        fail("principal_place saved in payload", str(principal))
    else:
        ok("principal_place saved in payload")

    partners = form_payload.get("partners", [])
    if len(partners) != 2:
        fail("both partners saved in payload", f"count={len(partners)}")
    else:
        ok("both partners saved in payload")

    partner_1 = partners[0] if partners else {}
    if (
        partner_1.get("house") != "House 1"
        or partner_1.get("city") != "Accra"
        or partner_1.get("region") != "Greater Accra Region"
        or partner_1.get("district") != "Accra Metropolitan"
    ):
        fail("partner residential address saved in payload", str(partner_1))
    else:
        ok("partner residential address saved in payload")

    if len(supabase._partners) != 2:
        fail("company_partnership_partners table synced", f"count={len(supabase._partners)}")
    else:
        ok("company_partnership_partners table synced (2 rows)")
        synced_partner_1 = supabase._partners[0]
        if (
            synced_partner_1.get("house") != "House 1"
            or synced_partner_1.get("region") != "Greater Accra Region"
            or synced_partner_1.get("occupation") != "Trader"
        ):
            fail("synced partner row has address/occupation", str(synced_partner_1))
        else:
            ok("synced partner row has address/occupation")


def test_partnership_partner_address_required() -> None:
    email = "partnership-missing-address@example.com"
    user, _ = User.objects.get_or_create(username=email, defaults={"email": email})
    client = Client()
    client.force_login(user)

    with patch("registration.views.get_service_supabase_client", return_value=make_supabase_mock()):
        payload = dict(build_partnership_post_data())
        payload.update(build_upload_files())
        # Strip partner 1's residential address — submission must be rejected.
        for field in ("house", "city", "region", "district"):
            payload.pop(f"part_partner1_{field}", None)
        response = client.post(
            reverse("register_company"),
            data=payload,
            HTTP_HOST=HOST,
        )

    if response.status_code == 302 and "register" in (response.url or ""):
        ok("submission missing partner address rejected")
    else:
        fail(
            "submission missing partner address rejected",
            f"status={response.status_code}, url={getattr(response, 'url', '')}",
        )


def main() -> int:
    print("Partnership (FORM B) submission tests\n")
    test_partnership_page_has_only_principal_address()
    test_partnership_submission_success()
    test_partnership_partner_address_required()
    print(f"\nResult: {PASS} passed, {FAIL} failed")
    return 0 if FAIL == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
