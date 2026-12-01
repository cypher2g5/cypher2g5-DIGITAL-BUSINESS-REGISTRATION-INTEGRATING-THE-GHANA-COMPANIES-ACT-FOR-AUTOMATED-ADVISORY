"""End-to-end test for Form 3 (Company by Limited Shares) submission."""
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
    LIMITED_SHARES_STORAGE_BUCKET,
    _build_form3_payload,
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
    "cls_ghana_card_front",
    "cls_ghana_card_back",
    "cls_legal_document",
    "cls_signature",
    "director1_ghana_card_front",
    "director1_ghana_card_back",
    "director1_signature",
    "director2_ghana_card_front",
    "director2_ghana_card_back",
    "director2_signature",
    "secretary_ghana_card_front",
    "secretary_ghana_card_back",
    "secretary_signature",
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


def build_cls_post_data() -> dict[str, str]:
    return {
        "business_type": "Company by Limited Shares",
        "cls_company_name": "Test Limited Shares Co Ltd",
        "cls_signature_data": FAKE_SIGNATURE,
        "cls_signature_date": "2026-06-17",
        "cls_co_business_activity_description": "General trading and retail services",
        "cls_co_date_commencement": "2026-08-01",
        "cls_co_isic_codes_json": '["4711"]',
        "cls_co_primary_isic_code": "4711",
        "cls_co_registered_house_building_flat_lmb": "House 9",
        "cls_co_registered_street": "Liberation Road",
        "cls_co_registered_city": "Accra",
        "cls_co_registered_region": "Greater Accra Region",
        "cls_co_registered_district": "Accra Metropolitan",
        "cls_co_registered_digital_address": "GA-110-4321",
        "cls_co_principal_house_building_flat_lmb": "House 9",
        "cls_co_principal_street": "Liberation Road",
        "cls_co_principal_city": "Accra",
        "cls_co_principal_region": "Greater Accra Region",
        "cls_co_principal_district": "Accra Metropolitan",
        "cls_co_principal_digital_address": "GA-110-4321",
        "cls_co_postal_care_of": "Test Limited Shares Co Ltd",
        "cls_co_postal_type": "P O Box",
        "cls_co_postal_no": "4321",
        "cls_co_postal_region": "Greater Accra Region",
        "cls_co_postal_district": "Accra Metropolitan",
        "cls_co_postal_town": "Accra",
        "cls_co_phone1": "0302888777",
        "cls_co_phone2": "",
        "cls_co_mobile1": "0244888777",
        "cls_co_mobile2": "",
        "cls_co_email": "info@testlimitedshares.example.com",
        "cls_co_website": "www.testlimitedshares.example.com",
        "directors_count": "2",
        "director1_title": "Mr",
        "director1_first_name": "Kwame",
        "director1_middle_name": "Kofi",
        "director1_last_name": "Mensah",
        "director1_gender": "Male",
        "director1_dob": "1985-06-12",
        "director1_nationality": "Ghanaian",
        "director1_resident": "Yes",
        "director1_shares": "55",
        "director1_mobile1": "0244123456",
        "director1_phone1": "0302123456",
        "director1_email": "director1@example.com",
        "director1_occupation": "Trader",
        "director1_house_number": "House 12",
        "director1_region": "Greater Accra",
        "director1_district": "Accra Metropolitan",
        "director1_city": "Accra",
        "director1_box_number": "AC 123",
        "director1_digital_address": "GA-123-4567",
        "director1_signature_data": FAKE_SIGNATURE,
        "director2_title": "Mrs",
        "director2_first_name": "Abena",
        "director2_middle_name": "",
        "director2_last_name": "Owusu",
        "director2_gender": "Female",
        "director2_dob": "1990-01-01",
        "director2_nationality": "Ghanaian",
        "director2_resident": "No",
        "director2_shares": "40",
        "director2_mobile1": "0244000111",
        "director2_phone1": "",
        "director2_email": "director2@example.com",
        "director2_occupation": "Accountant",
        "director2_house_number": "House 7",
        "director2_region": "Ashanti",
        "director2_district": "Kumasi Metropolitan",
        "director2_city": "Kumasi",
        "director2_box_number": "KS 456",
        "director2_digital_address": "AK-456-7890",
        "director2_signature_data": FAKE_SIGNATURE,
        "secretary_title": "Ms",
        "secretary_first_name": "Efua",
        "secretary_middle_name": "",
        "secretary_last_name": "Asante",
        "secretary_gender": "Female",
        "secretary_dob": "1988-09-20",
        "secretary_nationality": "Ghanaian",
        "secretary_resident": "Yes",
        "secretary_shares": "5",
        "secretary_mobile1": "0244777888",
        "secretary_phone1": "",
        "secretary_email": "secretary@example.com",
        "secretary_occupation": "Lawyer",
        "secretary_house_number": "House 3",
        "secretary_region": "Greater Accra",
        "secretary_district": "Accra Metropolitan",
        "secretary_city": "Accra",
        "secretary_box_number": "AC 789",
        "secretary_digital_address": "GA-789-0123",
        "secretary_signature_data": FAKE_SIGNATURE,
        "beneficial_owners_count": "1",
        "bo1_first_name": "Kwame",
        "bo1_middle_name": "Kofi",
        "bo1_last_name": "Mensah",
        "bo1_ghana_card": "GHA-000000000-0",
        "bo1_ownership_percentage": "60",
        "bo1_nature_of_control": "Direct shareholding of 25% or more",
        "bo1_email": "bo1@example.com",
        "bo1_phone": "0244123456",
        "bo1_address": "12 Ring Road East, Accra",
        "payment_reference": "BRP_CLS_TEST_REF_001",
        "payment_verified": "true",
        "payment_amount": "1500.00",
    }


def build_upload_files() -> dict[str, SimpleUploadedFile]:
    jpeg = SimpleUploadedFile(
        "ghana_card.jpg",
        b"\xff\xd8\xff\xe0" + b"fake-jpeg-bytes" * 20,
        content_type="image/jpeg",
    )
    legal = SimpleUploadedFile(
        "legal_document.pdf",
        b"%PDF-1.4 fake incorporation document",
        content_type="application/pdf",
    )
    return {
        "cls_ghana_card_front": jpeg,
        "cls_ghana_card_back": jpeg,
        "cls_legal_document": legal,
        "director1_ghana_card_front": jpeg,
        "director1_ghana_card_back": jpeg,
        "director2_ghana_card_front": jpeg,
        "director2_ghana_card_back": jpeg,
        "secretary_ghana_card_front": jpeg,
        "secretary_ghana_card_back": jpeg,
    }


def make_supabase_mock() -> MagicMock:
    mock = MagicMock()
    stored_apps: list[dict] = []
    stored_payments: list[dict] = []
    stored_docs: list[dict] = []
    stored_directors: list[dict] = []
    stored_owners: list[dict] = []
    stored_secretaries: list[dict] = []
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

        if name == "company_secretaries":
            def insert(rows):
                if isinstance(rows, dict):
                    rows = [rows]
                stored_secretaries.extend(rows)
                result = MagicMock()
                result.execute.return_value = MagicMock(data=rows)
                return result

            t.delete.return_value.eq.return_value.eq.return_value.execute.return_value = MagicMock(data=[])
            t.insert.side_effect = insert
            t._stored = stored_secretaries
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
    mock._secretaries = stored_secretaries
    return mock


def test_payload_builder() -> None:
    payload = _build_form3_payload(build_cls_post_data())
    if payload.get("form_code") != "FORM_3":
        fail("payload form_code is FORM_3", str(payload.get("form_code")))
    else:
        ok("payload form_code is FORM_3")

    declaration_signature = payload.get("declarationSignature") or {}
    if declaration_signature.get("signatureData") != FAKE_SIGNATURE:
        fail("declaration signature data in payload")
    else:
        ok("declaration signature data in payload")

    registered_office = payload.get("registeredOffice") or {}
    if registered_office.get("digitalAddress") != "GA-110-4321":
        fail("registered office digital address in payload", str(registered_office.get("digitalAddress")))
    else:
        ok("registered office digital address in payload")

    docs = payload.get("documents") or {}
    if docs.get("storageBucket") != LIMITED_SHARES_STORAGE_BUCKET:
        fail("documents.storageBucket", str(docs.get("storageBucket")))
    else:
        ok("documents.storageBucket is shares")

    if docs.get("secretaryGhanaCardFront") != "secretary_ghana_card_front":
        fail("documents.secretaryGhanaCardFront", str(docs.get("secretaryGhanaCardFront")))
    else:
        ok("documents.secretaryGhanaCardFront is present")

    ok_sig, _msg = _validate_signature_data(FAKE_SIGNATURE, label="test")
    if not ok_sig:
        fail("signature validation accepts test PNG")
    else:
        ok("signature validation accepts test PNG")


def test_limited_shares_submission() -> None:
    email = "limited-shares-form3-test@example.com"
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
            return_value=(True, "Payment verified.", 1500.0),
        ),
        patch(
            "registration.views._resolve_business_registration_code",
            return_value="CLS-TEST-001",
        ),
        patch("registration.views._resolve_submission_application_status", return_value="pending"),
        patch("registration.views._queue_latest_invoice_download"),
        patch("registration.views.send_resend_email"),
        patch("registration.views._load_registered_company_names", return_value=[]),
    ):
        payload = dict(build_cls_post_data())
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
    if app_row.get("company_name") != "Test Limited Shares Co Ltd":
        fail("company name persisted", str(app_row.get("company_name")))
    else:
        ok("company name persisted")

    if form_payload.get("business_type") != "Company by Limited Shares":
        fail("business_type in form_payload")
    else:
        ok("business_type in form_payload")

    if form_payload.get("form_code") != "FORM_3":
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

    principal_activity = form_payload.get("principalActivity") or {}
    if principal_activity.get("primaryIsicCode") != "4711":
        fail("principal activity ISIC code in form_payload", str(principal_activity.get("primaryIsicCode")))
    else:
        ok("principal activity ISIC code in form_payload")

    directors_list = form_payload.get("directors") or []
    if len(directors_list) != 2:
        fail("directors list has 2 entries", f"count={len(directors_list)}")
    else:
        ok("directors list has 2 entries")

    director1_payload = directors_list[0] if directors_list else {}
    expected_director1_extra = {
        "occupation": "Trader",
        "houseNumber": "House 12",
        "region": "Greater Accra",
        "district": "Accra Metropolitan",
        "city": "Accra",
        "boxNumber": "AC 123",
        "digitalAddress": "GA-123-4567",
    }
    mismatched = {
        key: (director1_payload.get(key), expected)
        for key, expected in expected_director1_extra.items()
        if director1_payload.get(key) != expected
    }
    if mismatched:
        fail("director 1 occupation/address fields in form_payload", str(mismatched))
    else:
        ok("director 1 occupation/address fields in form_payload")

    shareholding = form_payload.get("shareholding") or {}
    if shareholding.get("totalSharesPercent") != 100:
        fail("shareholding totals 100% (directors + secretary)", str(shareholding.get("totalSharesPercent")))
    else:
        ok("shareholding totals 100% (directors + secretary)")

    if shareholding.get("secretarySharesPercent") != 5.0:
        fail("secretary shares percent in shareholding", str(shareholding.get("secretarySharesPercent")))
    else:
        ok("secretary shares percent in shareholding")

    secretary_payload = form_payload.get("secretary") or {}
    if secretary_payload.get("firstName") != "Efua" or secretary_payload.get("lastName") != "Asante":
        fail("secretary names in form_payload")
    else:
        ok("secretary names in form_payload")

    if not secretary_payload.get("signatureData"):
        fail("secretary signature data in form_payload")
    else:
        ok("secretary signature data in form_payload")

    expected_secretary_extra = {
        "occupation": "Lawyer",
        "houseNumber": "House 3",
        "region": "Greater Accra",
        "district": "Accra Metropolitan",
        "city": "Accra",
        "boxNumber": "AC 789",
        "digitalAddress": "GA-789-0123",
    }
    mismatched_secretary = {
        key: (secretary_payload.get(key), expected)
        for key, expected in expected_secretary_extra.items()
        if secretary_payload.get(key) != expected
    }
    if mismatched_secretary:
        fail("secretary occupation/address fields in form_payload", str(mismatched_secretary))
    else:
        ok("secretary occupation/address fields in form_payload")

    beneficial_owners_list = form_payload.get("beneficialOwners") or []
    if len(beneficial_owners_list) != 1 or beneficial_owners_list[0].get("ghanaCard") != "GHA-000000000-0":
        fail("beneficial owners list in form_payload")
    else:
        ok("beneficial owners list in form_payload")

    if len(supabase._directors) != 2:
        fail("company_directors table synced", f"count={len(supabase._directors)}")
    else:
        ok("company_directors table synced (2 rows)")
        director1_row = supabase._directors[0]
        expected_director1_row_extra = {
            "occupation": "Trader",
            "house_number": "House 12",
            "region": "Greater Accra",
            "district": "Accra Metropolitan",
            "city": "Accra",
            "box_number": "AC 123",
            "digital_address": "GA-123-4567",
        }
        mismatched_row = {
            key: (director1_row.get(key), expected)
            for key, expected in expected_director1_row_extra.items()
            if director1_row.get(key) != expected
        }
        if mismatched_row:
            fail("company_directors row has occupation/address columns", str(mismatched_row))
        else:
            ok("company_directors row has occupation/address columns")

    if len(supabase._owners) != 1:
        fail("company_beneficial_owners table synced", f"count={len(supabase._owners)}")
    else:
        ok("company_beneficial_owners table synced (1 row)")

    if len(supabase._secretaries) != 1:
        fail("company_secretaries table synced", f"count={len(supabase._secretaries)}")
    else:
        ok("company_secretaries table synced (1 row)")
        if supabase._secretaries[0].get("shares_percent") != 5.0:
            fail("company_secretaries shares_percent synced", str(supabase._secretaries[0].get("shares_percent")))
        else:
            ok("company_secretaries shares_percent synced")

        secretary_row = supabase._secretaries[0]
        expected_secretary_row_extra = {
            "occupation": "Lawyer",
            "house_number": "House 3",
            "region": "Greater Accra",
            "district": "Accra Metropolitan",
            "city": "Accra",
            "box_number": "AC 789",
            "digital_address": "GA-789-0123",
        }
        mismatched_secretary_row = {
            key: (secretary_row.get(key), expected)
            for key, expected in expected_secretary_row_extra.items()
            if secretary_row.get(key) != expected
        }
        if mismatched_secretary_row:
            fail("company_secretaries row has occupation/address columns", str(mismatched_secretary_row))
        else:
            ok("company_secretaries row has occupation/address columns")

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

    wrong_bucket = [row for row in supabase._docs if row.get("bucket_name") != LIMITED_SHARES_STORAGE_BUCKET]
    if wrong_bucket:
        fail("documents use shares bucket", str(wrong_bucket[0].get("bucket_name")))
    else:
        ok("documents use shares bucket")

    storage_buckets = {bucket for bucket, _path in supabase._uploaded_paths}
    if storage_buckets != {LIMITED_SHARES_STORAGE_BUCKET}:
        fail("files uploaded to shares bucket", str(storage_buckets))
    else:
        ok("files uploaded to shares bucket")

    if len(supabase._uploaded_paths) < 13:
        fail("expected 13 file uploads", f"count={len(supabase._uploaded_paths)}")
    else:
        ok(
            "expected file upload count (3 cls docs + cls signature + 4 director docs + "
            "2 director signatures + 2 secretary docs + secretary signature)"
        )


def test_submission_without_legal_document() -> None:
    """Legal Document is now optional -- submission must succeed without it."""
    email = "limited-shares-form3-no-legal-doc@example.com"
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
            return_value=(True, "Payment verified.", 1500.0),
        ),
        patch(
            "registration.views._resolve_business_registration_code",
            return_value="CLS-TEST-002",
        ),
        patch("registration.views._resolve_submission_application_status", return_value="pending"),
        patch("registration.views._queue_latest_invoice_download"),
        patch("registration.views.send_resend_email"),
        patch("registration.views._load_registered_company_names", return_value=[]),
    ):
        payload = dict(build_cls_post_data())
        payload["cls_company_name"] = "No Legal Doc Shares Ltd"
        payload["payment_reference"] = "BRP_CLS_TEST_REF_002"

        files = build_upload_files()
        files.pop("cls_legal_document", None)  # deliberately omitted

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
    if "cls_legal_document" in doc_keys:
        fail("legal document key absent when not uploaded", f"doc_keys={sorted(doc_keys)}")
    else:
        ok("legal document key absent when not uploaded (as expected)")


def test_zero_share_allocation() -> None:
    """Any split totalling 100% is valid -- including 0% holders.

    Director 1: 0%, Director 2: 100%, Secretary: 0% must submit successfully;
    only the total is constrained.
    """
    email = "limited-shares-form3-zero-shares@example.com"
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
            return_value=(True, "Payment verified.", 1500.0),
        ),
        patch(
            "registration.views._resolve_business_registration_code",
            return_value="CLS-TEST-003",
        ),
        patch("registration.views._resolve_submission_application_status", return_value="pending"),
        patch("registration.views._queue_latest_invoice_download"),
        patch("registration.views.send_resend_email"),
        patch("registration.views._load_registered_company_names", return_value=[]),
    ):
        payload = dict(build_cls_post_data())
        payload["cls_company_name"] = "Zero Share Split Ltd"
        payload["payment_reference"] = "BRP_CLS_TEST_REF_003"
        payload["director1_shares"] = "0"
        payload["director2_shares"] = "100"
        payload["secretary_shares"] = "0"
        payload.update(build_upload_files())

        response = client.post(reverse("register_company"), data=payload, HTTP_HOST=HOST)

    if response.status_code != 302:
        fail("0/100/0 allocation redirects on success (302)", f"status={response.status_code}")
        return
    ok("0/100/0 allocation redirects on success (302)")

    if not supabase._apps:
        fail("application with 0% director saved to Supabase")
        return
    ok("application with 0% director saved to Supabase")

    form_payload = supabase._apps[-1].get("form_payload") or {}
    shareholding = form_payload.get("shareholding") or {}
    if shareholding.get("totalSharesPercent") != 100:
        fail("0/100/0 totals 100%", str(shareholding.get("totalSharesPercent")))
    else:
        ok("0/100/0 totals 100%")

    if shareholding.get("secretarySharesPercent") != 0.0:
        fail("secretary recorded at 0%", str(shareholding.get("secretarySharesPercent")))
    else:
        ok("secretary recorded at 0%")

    directors = form_payload.get("directors") or []
    percents = [d.get("sharesPercent") for d in directors]
    if percents[:2] != ["0", "100"]:
        fail("director share percents recorded as 0 and 100", str(percents))
    else:
        ok("director share percents recorded as 0 and 100")


def test_share_total_must_still_be_100() -> None:
    """Relaxing the per-person rule must not relax the 100% total rule."""
    email = "limited-shares-form3-bad-total@example.com"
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
            return_value=(True, "Payment verified.", 1500.0),
        ),
        patch("registration.views._resolve_submission_application_status", return_value="pending"),
        patch("registration.views.send_resend_email"),
        patch("registration.views._load_registered_company_names", return_value=[]),
    ):
        payload = dict(build_cls_post_data())
        payload["cls_company_name"] = "Bad Total Shares Ltd"
        payload["payment_reference"] = "BRP_CLS_TEST_REF_004"
        payload["director1_shares"] = "0"
        payload["director2_shares"] = "0"
        payload["secretary_shares"] = "0"
        payload.update(build_upload_files())

        response = client.post(reverse("register_company"), data=payload, HTTP_HOST=HOST)

    if supabase._apps:
        fail("all-zero allocation rejected (total != 100%)", "application was saved")
    else:
        ok("all-zero allocation rejected (total != 100%)")


def main() -> int:
    global PASS, FAIL
    print("Form 3 (Company by Limited Shares) submission test\n")
    print("Unit checks:")
    test_payload_builder()
    print("\nIntegration:")
    test_limited_shares_submission()
    print("\nOptional Legal Document:")
    test_submission_without_legal_document()
    print("\nShare allocation:")
    test_zero_share_allocation()
    test_share_total_must_still_be_100()
    print(f"\nResult: {PASS} passed, {FAIL} failed")
    return 0 if FAIL == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
