"""End-to-end test for Form 3B (Company Limited by Guarantee) submission."""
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

from registration.views import (
    GUARANTEE_STORAGE_BUCKET,
    _build_guarantee_form3b_payload,
    _validate_signature_data,
)

HOST = "127.0.0.1"
PASS = 0
FAIL = 0

FAKE_SIGNATURE = (
    "data:image/png;base64,"
    + "iVBORw0KGgoAAAANSUhEUgAAAAoAAAAKCAYAAACNMs+9AAAAFUlEQVR42mNk+M9Qz0AEYBxVSF+FABJADveWkH6oAAAAAElFTkSuQmCC"
    + ("A" * 80)
)

EXPECTED_DOC_KEYS = {
    "g3b_ghana_card_front",
    "g3b_ghana_card_back",
    "g3b_legal_document",
    "g3b_signature",
    "g3b_director1_ghana_card_front",
    "g3b_director1_ghana_card_back",
    "g3b_director1_signature",
    "g3b_director2_ghana_card_front",
    "g3b_director2_ghana_card_back",
    "g3b_director2_signature",
    "g3b_secretary_ghana_card_front",
    "g3b_secretary_ghana_card_back",
    "g3b_secretary_signature",
}


def ok(name: str) -> None:
    global PASS
    PASS += 1
    print(f"  PASS  {name}")


def fail(name: str, detail: str = "") -> None:
    global FAIL
    FAIL += 1
    suffix = f" — {detail}" if detail else ""
    print(f"  FAIL  {name}{suffix}")


def build_g3b_post_data() -> dict[str, str]:
    return {
        "business_type": "Company Limited by Guarantee",
        "g3b_company_name": "Test Guarantee NGO Ltd",
        "g3b_signature_data": FAKE_SIGNATURE,
        "g3b_signature_date": "2026-06-17",
        "g3b_co_business_activity_description": "Provision of community education services",
        "g3b_co_date_commencement": "2026-08-01",
        "g3b_co_isic_codes_json": '["8544"]',
        "g3b_co_primary_isic_code": "8544",
        "g3b_co_registered_house_building_flat_lmb": "House 5",
        "g3b_co_registered_street": "Independence Avenue",
        "g3b_co_registered_city": "Accra",
        "g3b_co_registered_region": "Greater Accra Region",
        "g3b_co_registered_district": "Accra Metropolitan",
        "g3b_co_registered_digital_address": "GA-100-5678",
        "g3b_co_principal_house_building_flat_lmb": "House 5",
        "g3b_co_principal_street": "Independence Avenue",
        "g3b_co_principal_city": "Accra",
        "g3b_co_principal_region": "Greater Accra Region",
        "g3b_co_principal_district": "Accra Metropolitan",
        "g3b_co_principal_digital_address": "GA-100-5678",
        "g3b_co_postal_care_of": "Test Guarantee NGO Ltd",
        "g3b_co_postal_type": "P O Box",
        "g3b_co_postal_no": "5678",
        "g3b_co_postal_region": "Greater Accra Region",
        "g3b_co_postal_district": "Accra Metropolitan",
        "g3b_co_postal_town": "Accra",
        "g3b_co_phone1": "0302999888",
        "g3b_co_phone2": "",
        "g3b_co_mobile1": "0244999888",
        "g3b_co_mobile2": "",
        "g3b_co_email": "info@testguarantee.example.com",
        "g3b_co_website": "www.testguarantee.example.com",
        "g3b_directors_count": "2",
        "g3b_director1_title": "Mr",
        "g3b_director1_first_name": "Kwame",
        "g3b_director1_middle_name": "Kofi",
        "g3b_director1_last_name": "Mensah",
        "g3b_director1_gender": "Male",
        "g3b_director1_dob": "1985-06-12",
        "g3b_director1_nationality": "Ghanaian",
        "g3b_director1_resident": "Yes",
        "g3b_director1_mobile1": "0244123456",
        "g3b_director1_phone1": "0302123456",
        "g3b_director1_email": "director1@example.com",
        "g3b_director1_occupation": "Accountant",
        "g3b_director1_house_number": "House 12",
        "g3b_director1_region": "Greater Accra Region",
        "g3b_director1_district": "Accra Metropolitan",
        "g3b_director1_city": "Accra",
        "g3b_director1_box_number": "PO Box 100",
        "g3b_director1_digital_address": "GA-100-1111",
        "g3b_director1_signature_data": FAKE_SIGNATURE,
        "g3b_director2_title": "Mrs",
        "g3b_director2_first_name": "Abena",
        "g3b_director2_middle_name": "",
        "g3b_director2_last_name": "Owusu",
        "g3b_director2_gender": "Female",
        "g3b_director2_dob": "1990-01-01",
        "g3b_director2_nationality": "Ghanaian",
        "g3b_director2_resident": "No",
        "g3b_director2_mobile1": "0244000111",
        "g3b_director2_phone1": "",
        "g3b_director2_email": "director2@example.com",
        "g3b_director2_signature_data": FAKE_SIGNATURE,
        "g3b_secretary_title": "Ms",
        "g3b_secretary_first_name": "Ama",
        "g3b_secretary_middle_name": "",
        "g3b_secretary_last_name": "Boateng",
        "g3b_secretary_gender": "Female",
        "g3b_secretary_dob": "1992-03-15",
        "g3b_secretary_nationality": "Ghanaian",
        "g3b_secretary_resident": "Yes",
        "g3b_secretary_mobile1": "0244555666",
        "g3b_secretary_phone1": "",
        "g3b_secretary_email": "secretary@example.com",
        "g3b_secretary_occupation": "Company Secretary",
        "g3b_secretary_house_number": "House 7",
        "g3b_secretary_region": "Greater Accra Region",
        "g3b_secretary_district": "Accra Metropolitan",
        "g3b_secretary_city": "Accra",
        "g3b_secretary_box_number": "PO Box 200",
        "g3b_secretary_digital_address": "GA-100-2222",
        "g3b_secretary_signature_data": FAKE_SIGNATURE,
        "g3b_beneficial_owners_count": "1",
        "g3b_bo1_first_name": "Kwame",
        "g3b_bo1_middle_name": "Kofi",
        "g3b_bo1_last_name": "Mensah",
        "g3b_bo1_ghana_card": "GHA-000000000-0",
        "g3b_bo1_ownership_percentage": "60",
        "g3b_bo1_nature_of_control": "Direct shareholding of 25% or more",
        "g3b_bo1_email": "bo1@example.com",
        "g3b_bo1_phone": "0244123456",
        "g3b_bo1_address": "12 Ring Road East, Accra",
        "payment_reference": "BRP_G3B_TEST_REF_001",
        "payment_verified": "true",
        "payment_amount": "500.00",
    }


def build_upload_files() -> dict[str, SimpleUploadedFile]:
    jpeg = SimpleUploadedFile(
        "ghana_card.jpg",
        b"\xff\xd8\xff\xe0" + b"fake-jpeg-bytes" * 20,
        content_type="image/jpeg",
    )
    legal = SimpleUploadedFile(
        "legal_document.pdf",
        b"%PDF-1.4 fake legal constitution document",
        content_type="application/pdf",
    )
    return {
        "g3b_ghana_card_front": jpeg,
        "g3b_ghana_card_back": jpeg,
        "g3b_legal_document": legal,
        "g3b_director1_ghana_card_front": jpeg,
        "g3b_director1_ghana_card_back": jpeg,
        "g3b_director2_ghana_card_front": jpeg,
        "g3b_director2_ghana_card_back": jpeg,
        "g3b_secretary_ghana_card_front": jpeg,
        "g3b_secretary_ghana_card_back": jpeg,
    }


def make_supabase_mock() -> MagicMock:
    mock = MagicMock()
    stored_apps: list[dict] = []
    stored_payments: list[dict] = []
    stored_docs: list[dict] = []
    stored_directors: list[dict] = []
    stored_owners: list[dict] = []
    uploaded_paths: list[tuple[str, str]] = []

    def storage_from(bucket: str):
        bucket_mock = MagicMock()

        def upload(*, path: str, file, file_options=None):
            uploaded_paths.append((bucket, path))
            return MagicMock()

        bucket_mock.upload = upload
        return bucket_mock

    mock.storage.from_.side_effect = storage_from
    mock._uploaded_paths = uploaded_paths

    def table(name: str):
        t = MagicMock()

        if name == "portal_system_settings":
            t.select.return_value.in_.return_value.execute.return_value = MagicMock(data=[])
            return t

        if name == "company_application_drafts":
            t.select.return_value.eq.return_value.order.return_value.limit.return_value.execute.return_value = MagicMock(data=[])
            return t

        if name == "company_applications":
            def upsert(row, on_conflict=None):
                stored_apps.append(row)
                result = MagicMock()
                result.execute.return_value = MagicMock(data=[row])
                return result

            t.select.return_value.eq.return_value.eq.return_value.limit.return_value.execute.return_value = MagicMock(data=[])
            t.select.return_value.execute.return_value = MagicMock(data=[])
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

        if name == "company_directors":
            def insert(rows):
                if isinstance(rows, dict):
                    rows = [rows]
                stored_directors.extend(rows)
                result = MagicMock()
                result.execute.return_value = MagicMock(data=rows)
                return result

            t.delete.return_value.eq.return_value.eq.return_value.execute.return_value = MagicMock(data=[])
            t.insert.side_effect = insert
            t._stored = stored_directors
            return t

        if name == "company_beneficial_owners":
            def insert(rows):
                if isinstance(rows, dict):
                    rows = [rows]
                stored_owners.extend(rows)
                result = MagicMock()
                result.execute.return_value = MagicMock(data=rows)
                return result

            t.delete.return_value.eq.return_value.eq.return_value.execute.return_value = MagicMock(data=[])
            t.insert.side_effect = insert
            t._stored = stored_owners
            return t

        t.select.return_value.execute.return_value = MagicMock(data=[])
        t.upsert.return_value.execute.return_value = MagicMock(data=[])
        return t

    mock.table.side_effect = table
    mock._apps = stored_apps
    mock._payments = stored_payments
    mock._docs = stored_docs
    mock._directors = stored_directors
    mock._owners = stored_owners
    return mock


def test_payload_builder() -> None:
    payload = _build_guarantee_form3b_payload(build_g3b_post_data())
    if payload.get("form_code") != "FORM_3B":
        fail("payload form_code is FORM_3B", str(payload.get("form_code")))
    else:
        ok("payload form_code is FORM_3B")

    declaration_signature = payload.get("declarationSignature") or {}
    if declaration_signature.get("signatureData") != FAKE_SIGNATURE:
        fail("declaration signature data in payload")
    else:
        ok("declaration signature data in payload")

    docs = payload.get("documents") or {}
    if docs.get("storageBucket") != GUARANTEE_STORAGE_BUCKET:
        fail("documents.storageBucket", str(docs.get("storageBucket")))
    else:
        ok("documents.storageBucket is Guarantee")

    if docs.get("secretaryGhanaCardFront") != "g3b_secretary_ghana_card_front":
        fail("documents.secretaryGhanaCardFront", str(docs.get("secretaryGhanaCardFront")))
    else:
        ok("documents.secretaryGhanaCardFront is present")

    ok_sig, _msg = _validate_signature_data(FAKE_SIGNATURE, label="test")
    if not ok_sig:
        fail("signature validation accepts test PNG")
    else:
        ok("signature validation accepts test PNG")


def test_guarantee_submission() -> None:
    email = "guarantee-form3b-test@example.com"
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
            return_value="G3B-TEST-001",
        ),
        patch("registration.views._resolve_submission_application_status", return_value="pending"),
        patch("registration.views._queue_latest_invoice_download"),
        patch("registration.views.send_resend_email"),
        patch("registration.views._load_registered_company_names", return_value=[]),
    ):
        payload = dict(build_g3b_post_data())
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
    if app_row.get("company_name") != "Test Guarantee NGO Ltd":
        fail("company name persisted", str(app_row.get("company_name")))
    else:
        ok("company name persisted")

    if form_payload.get("business_type") != "Company Limited by Guarantee":
        fail("business_type in form_payload")
    else:
        ok("business_type in form_payload")

    if form_payload.get("form_code") != "FORM_3B":
        fail("form_code in form_payload")
    else:
        ok("form_code in form_payload")

    declaration_signature = form_payload.get("declarationSignature") or {}
    if not declaration_signature.get("signatureData"):
        fail("signature data in form_payload")
    else:
        ok("signature data in form_payload")

    if not declaration_signature.get("signatureDate"):
        fail("signature date in form_payload")
    else:
        ok("signature date in form_payload")

    directors_list = form_payload.get("directors") or []
    if len(directors_list) != 2:
        fail("directors list has 2 entries", f"count={len(directors_list)}")
    else:
        ok("directors list has 2 entries")

    if len(supabase._directors) != 2:
        fail("company_directors table synced", f"count={len(supabase._directors)}")
    else:
        ok("company_directors table synced (2 rows)")

    beneficial_owners_list = form_payload.get("beneficialOwners") or []
    if len(beneficial_owners_list) != 1 or beneficial_owners_list[0].get("ghanaCard") != "GHA-000000000-0":
        fail("beneficial owners list in form_payload")
    else:
        ok("beneficial owners list in form_payload")

    if len(supabase._owners) != 1:
        fail("company_beneficial_owners table synced", f"count={len(supabase._owners)}")
    else:
        ok("company_beneficial_owners table synced (1 row)")

    principal_activity = form_payload.get("principalActivity") or {}
    if principal_activity.get("primaryIsicCode") != "8544":
        fail("principal activity ISIC code in form_payload", str(principal_activity.get("primaryIsicCode")))
    else:
        ok("principal activity ISIC code in form_payload")

    registered_office = form_payload.get("registeredOffice") or {}
    if registered_office.get("digitalAddress") != "GA-100-5678":
        fail("registered office address in form_payload", str(registered_office.get("digitalAddress")))
    else:
        ok("registered office address in form_payload")

    if not supabase._payments:
        fail("payment saved to Supabase")
    else:
        ok("payment saved to Supabase")

    if not supabase._docs:
        fail("documents metadata saved")
        return
    ok("documents metadata saved")

    doc_keys = {row.get("document_key") for row in supabase._docs}
    missing = EXPECTED_DOC_KEYS - doc_keys
    if missing:
        fail("all document keys saved", f"missing={sorted(missing)}")
    else:
        ok("all document keys saved")

    wrong_bucket = [row for row in supabase._docs if row.get("bucket_name") != GUARANTEE_STORAGE_BUCKET]
    if wrong_bucket:
        fail("documents use Guarantee bucket", str(wrong_bucket[0].get("bucket_name")))
    else:
        ok("documents use Guarantee bucket")

    storage_buckets = {bucket for bucket, _path in supabase._uploaded_paths}
    if storage_buckets != {GUARANTEE_STORAGE_BUCKET}:
        fail("files uploaded to Guarantee bucket", str(storage_buckets))
    else:
        ok("files uploaded to Guarantee bucket")

    if len(supabase._uploaded_paths) < 13:
        fail("expected 13 file uploads", f"count={len(supabase._uploaded_paths)}")
    else:
        ok(
            "expected file upload count (3 g3b docs + g3b signature + 4 director docs + "
            "2 director signatures + 2 secretary docs + secretary signature)"
        )

    secretary_payload = form_payload.get("secretary") or {}
    if secretary_payload.get("firstName") != "Ama" or secretary_payload.get("lastName") != "Boateng":
        fail("secretary names in form_payload")
    else:
        ok("secretary names in form_payload")

    if not secretary_payload.get("signatureData"):
        fail("secretary signature data in form_payload")
    else:
        ok("secretary signature data in form_payload")


def test_submission_without_legal_document() -> None:
    """Legal Document is now optional -- submission must succeed without it."""
    email = "guarantee-form3b-no-legal-doc@example.com"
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
            return_value="G3B-TEST-002",
        ),
        patch("registration.views._resolve_submission_application_status", return_value="pending"),
        patch("registration.views._queue_latest_invoice_download"),
        patch("registration.views.send_resend_email"),
        patch("registration.views._load_registered_company_names", return_value=[]),
    ):
        payload = dict(build_g3b_post_data())
        payload["g3b_company_name"] = "No Legal Doc NGO"
        payload["payment_reference"] = "BRP_G3B_TEST_REF_002"

        files = build_upload_files()
        files.pop("g3b_legal_document", None)  # deliberately omitted

        payload.update(files)
        response = client.post(
            reverse("register_company"),
            data=payload,
            HTTP_HOST=HOST,
        )

    if response.status_code != 302:
        fail("submission without legal document redirects on success (302)", f"status={response.status_code}")
        return
    ok("submission without legal document redirects on success (302)")

    if not supabase._apps:
        fail("application saved to Supabase without legal document")
        return
    ok("application saved to Supabase without legal document")

    doc_keys = {row.get("document_key") for row in supabase._docs}
    if "g3b_legal_document" in doc_keys:
        fail("legal document key absent when not uploaded", f"doc_keys={sorted(doc_keys)}")
    else:
        ok("legal document key absent when not uploaded (as expected)")


def main() -> int:
    global PASS, FAIL
    print("Form 3B (Company Limited by Guarantee) submission test\n")
    print("Unit checks:")
    test_payload_builder()
    print("\nIntegration:")
    test_guarantee_submission()
    print("\nOptional Legal Document:")
    test_submission_without_legal_document()
    print(f"\nResult: {PASS} passed, {FAIL} failed")
    return 0 if FAIL == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
