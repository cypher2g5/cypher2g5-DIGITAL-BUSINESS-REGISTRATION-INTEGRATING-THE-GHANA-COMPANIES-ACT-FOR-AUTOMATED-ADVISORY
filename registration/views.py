from collections import Counter, defaultdict
import csv
import logging
from datetime import datetime, timedelta
import base64
import hashlib
import html as html_lib
import json
import math
import re
import secrets
import threading
import time
from io import BytesIO
from pathlib import Path
from urllib.parse import urlparse
from urllib import error as url_error, request as url_request
from uuid import uuid4

from django.conf import settings
from django.contrib import messages
from django.contrib.auth import authenticate, login, logout
from django.contrib.auth.models import User
from django.db import IntegrityError
from django.http import HttpResponse
from django.shortcuts import redirect, render
from django.http import JsonResponse
from django.urls import reverse
from django.utils import timezone
from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.units import mm
from reportlab.pdfgen import canvas

from .business_types import (
    BUSINESS_TYPES,
    BUSINESS_TYPE_SLUGS,
    all_fee_setting_keys,
    business_type_from_slug,
    business_type_setting_key,
)
from .change_of_details import (
    BUSINESS_NAME_FIELDS,
    CHANGE_TYPE_DEFAULT_FEES,
    CHANGE_TYPE_LABELS,
    CHANGE_TYPE_SLUGS,
    CHANGE_TYPES,
    MAX_CHANGES_PER_TYPE,
    all_change_fee_setting_keys,
    categorize_change_fields,
    change_fee_setting_key,
    collect_proposed_changes,
    count_approved_change_type,
    humanize_change_field,
    merge_proposed_into_source_fields,
    resolved_company_name_from_proposed,
    sector_options_for,
    validate_change_reason,
)
from .annual_filing import (
    add_years,
    annual_filing_fee_setting_key,
    build_company_filing_summary,
    compute_filing_timeline,
    expiry_notice_already_sent,
    expiry_notice_is_due,
    filing_is_approved,
    filing_is_submitted,
    filing_status_label,
    FILING_DEADLINE_UNITS,
    load_annual_filing_deadline,
    load_annual_filing_fee,
    load_filings_for_applications,
    mark_reminder_batch_run,
    parse_iso_date,
    record_expiry_notice_sent,
    record_reminder_sent,
    reminder_already_sent,
    reminder_is_due,
    should_run_reminder_batch,
)
from .email_service import send_resend_email
from .isic_codes import get_isic_class_search_entries
from .nationalities import get_nationality_list
from .supabase_client import get_service_supabase_client
from .company_name_match import build_name_index, find_conflict, normalized_core

ADMIN_EMAIL = "admin@gmail.com"
ADMIN_PASSWORD = "Scholar2025@"
ACCOUNTS_UNIT_EMAIL = "accounts@gmail.com"
ACCOUNTS_UNIT_PASSWORD = "Scholar2025@"
IT_UNIT_EMAIL = "itunit@gmail.com"
IT_UNIT_PASSWORD = "Scholar2025@"
APPROVAL_AGENT_EMAIL = "approvalunit@gmail.com"
APPROVAL_AGENT_PASSWORD = "Scholar2025@"
DEFAULT_REGISTRATION_FEE = 500.0
DEFAULT_SUPPORT_EMAIL = "support@gmail.com"

logger = logging.getLogger(__name__)


def _format_supabase_request_error(exc: BaseException) -> str:
    """
    Turn httpx / storage / PostgREST errors into short, actionable text.
    Errno -2 / 'Name or service not known' = DNS could not resolve SUPABASE_URL host.
    """
    parts: list[str] = [str(exc).strip()]
    chain: BaseException | None = getattr(exc, "__cause__", None) or getattr(exc, "__context__", None)
    depth = 0
    while chain is not None and depth < 5:
        parts.append(str(chain).strip())
        chain = getattr(chain, "__cause__", None) or getattr(chain, "__context__", None)
        depth += 1
    blob = " ".join(parts).lower()

    def _errno_walk(e: BaseException | None) -> int | None:
        depth = 0
        while e is not None and depth < 6:
            n = getattr(e, "errno", None)
            if isinstance(n, int):
                return n
            e = getattr(e, "__cause__", None) or getattr(e, "__context__", None)
            depth += 1
        return None

    errno_val = _errno_walk(exc)
    if errno_val == -2 or "name or service not known" in blob:
        return (
            "The registration server could not look up the database address (DNS error). "
            "Set SUPABASE_URL to your full Supabase URL (for example https://YOUR_PROJECT.supabase.co), "
            "confirm the key variables on the host, then redeploy."
        )
    if (
        "connecterror" in blob
        or "connection refused" in blob
        or "timed out" in blob
        or "network is unreachable" in blob
        or "temporary failure in name resolution" in blob
    ):
        return (
            "The registration server could not reach the database over the network. "
            "Check SUPABASE_URL, HTTPS outbound access, and DNS from this deployment."
        )
    return parts[0] if parts[0] else type(exc).__name__

BOT_STOPWORDS = {
    "a", "an", "the", "is", "are", "am", "was", "were", "be", "been", "being",
    "i", "you", "he", "she", "it", "we", "they", "me", "him", "her", "us", "them",
    "my", "your", "his", "their", "our", "this", "that", "these", "those",
    "of", "in", "on", "at", "to", "for", "from", "by", "with", "about", "as",
    "and", "or", "but", "if", "so", "because", "while", "not", "no", "yes",
    "do", "does", "did", "done", "can", "could", "should", "would", "may",
    "might", "must", "have", "has", "had", "will", "shall", "just", "also",
    "very", "really", "there", "here", "any", "some", "all", "each", "more",
    "most", "than", "then", "into", "out", "up", "down", "off", "over",
    "under", "again", "only", "own", "same", "such", "nor", "too", "once",
    "please", "kindly",
    # Question words — useful for IDF matching inside content but should NOT
    # count towards portal scope detection on their own
    "how", "what", "which", "who", "whom", "where", "when", "why", "whose",
}


def _email_safe(value):
    return html_lib.escape(str(value or ""))


def _build_portal_email_html(
    *,
    title: str,
    greeting_name: str,
    intro: str,
    bullet_points=None,
    details=None,
    cta_text: str = "",
    cta_url: str = "",
    footer_note: str = "",
):
    bullet_points = [p for p in (bullet_points or []) if str(p).strip()]
    details = details or {}

    bullets_html = ""
    if bullet_points:
        bullets_html = (
            "<ul style='margin:10px 0 0;padding-left:18px;color:#334155;line-height:1.6;'>"
            + "".join(f"<li>{_email_safe(item)}</li>" for item in bullet_points)
            + "</ul>"
        )

    details_rows = ""
    if details:
        details_rows = "".join(
            f"""
            <tr>
              <td style="padding:8px 10px;border-bottom:1px solid #e2e8f0;color:#475569;font-size:13px;">{_email_safe(k)}</td>
              <td style="padding:8px 10px;border-bottom:1px solid #e2e8f0;color:#0f172a;font-size:13px;font-weight:600;">{_email_safe(v)}</td>
            </tr>
            """
            for k, v in details.items()
        )
        details_rows = f"""
        <table role="presentation" width="100%" cellspacing="0" cellpadding="0"
               style="margin-top:12px;border:1px solid #e2e8f0;border-radius:8px;border-collapse:separate;border-spacing:0;background:#ffffff;">
          {details_rows}
        </table>
        """

    cta_html = ""
    if cta_text and cta_url:
        cta_html = f"""
        <div style="margin-top:16px;">
          <a href="{_email_safe(cta_url)}"
             style="display:inline-block;background:#1f7a45;color:#ffffff;text-decoration:none;
                    padding:10px 14px;border-radius:8px;font-size:13px;font-weight:700;">
            {_email_safe(cta_text)}
          </a>
        </div>
        """

    footer_note = footer_note or "This is an automated message from Business Registration Portal."
    return f"""
    <div style="margin:0;padding:24px;background:#f1f5f9;font-family:Arial,sans-serif;color:#0f172a;">
      <table role="presentation" width="100%" cellspacing="0" cellpadding="0" style="max-width:680px;margin:0 auto;">
        <tr>
          <td style="background:#ffffff;border:1px solid #dbe3ec;border-radius:12px;padding:20px;">
            <p style="margin:0 0 6px;color:#64748b;font-size:12px;font-weight:700;letter-spacing:.04em;text-transform:uppercase;">
              Business Registration Portal
            </p>
            <h2 style="margin:0;color:#0f172a;font-size:24px;line-height:1.3;">{_email_safe(title)}</h2>
            <p style="margin:12px 0 0;color:#334155;font-size:14px;line-height:1.7;">
              Hello {_email_safe(greeting_name or 'there')},
            </p>
            <p style="margin:8px 0 0;color:#334155;font-size:14px;line-height:1.7;">
              {_email_safe(intro)}
            </p>
            {bullets_html}
            {details_rows}
            {cta_html}
            <p style="margin:16px 0 0;color:#64748b;font-size:12px;line-height:1.6;">
              {_email_safe(footer_note)}
            </p>
          </td>
        </tr>
      </table>
    </div>
    """

BOT_QUESTION_WORDS = {"how", "what", "which", "who", "whom", "where", "when", "why", "whose"}

BOT_GREETINGS = {"hi", "hello", "hey", "yo", "greetings", "good morning", "good afternoon", "good evening"}
BOT_THANKS = {"thanks", "thank you", "thx", "ty", "appreciated", "grateful"}
BOT_CONTACT_INTENTS = {"contact", "support", "help", "assist", "talk to someone", "agent", "human", "email"}

# Domain-specific synonym groups for the business registration portal.
# Every token in a group is treated as equivalent during scoring.
BOT_SYNONYM_GROUPS = [
    {"register", "registration", "registering", "signup", "enroll", "enrolment", "enrollment", "apply", "application", "submit"},
    {"document", "documents", "doc", "docs", "paperwork", "file", "files", "attachment", "attachments", "upload", "uploads", "uploading"},
    {"fee", "fees", "cost", "costs", "price", "amount", "charge", "charges", "payment", "payments", "pay", "paid", "paying"},
    {"paystack", "card", "transaction", "checkout", "gateway"},
    {"company", "business", "firm", "organization", "organisation", "entity", "corporate"},
    {"director", "directors", "owner", "owners", "shareholder", "shareholders", "partner", "partners", "founder", "founders"},
    {"secretary", "company-secretary"},
    {"address", "office", "location", "premises", "place"},
    {"id", "ids", "identification", "identity", "ghanacard", "passport", "voter", "license", "licence", "driver"},
    {"long", "duration", "time", "timing", "processing", "wait", "quick", "fast", "slow"},
    {"track", "status", "progress", "monitor", "check", "checking", "state"},
    {"support", "help", "contact", "assistance", "assist", "helpdesk", "reach"},
    {"approve", "approved", "approval", "accept", "accepted"},
    {"reject", "rejected", "rejection", "declined", "decline"},
    {"login", "signin", "logon"},
    {"password", "reset", "forgot"},
    {"dashboard", "home", "profile", "account", "panel"},
    {"notification", "notifications", "message", "messages", "alert", "alerts", "inbox"},
    {"chat", "messaging", "conversation", "talk"},
    {"phone", "mobile", "number", "tel", "telephone"},
    {"region", "district", "area", "locality"},
    {"draft", "drafts", "save", "saved", "autosave"},
    {"shares", "share", "equity", "capital"},
    {"certificate", "certification", "certify", "certified"},
    {"review", "reviewed", "reviewing"},
    {"faq", "guideline", "guidelines", "instruction", "instructions", "guide"},
    {"admin", "administrator", "staff"},
    {"user", "users", "applicant", "applicants", "customer", "customers"},
    {"email", "mail", "inbox"},
]

# Flatten synonym groups to token -> group-id map.
BOT_SYNONYM_LOOKUP = {}
for _group_index, _group in enumerate(BOT_SYNONYM_GROUPS):
    for _token in _group:
        BOT_SYNONYM_LOOKUP[_token] = _group_index

# ── Portal domain scope guard ────────────────────────────────────────────────
# Any question that shares at least one stemmed/raw token with this set is
# considered in-scope for the portal assistant.  Questions with ZERO overlap
# are politely declined instead of hallucinating an answer.
BOT_PORTAL_SCOPE = {
    # registration
    "register", "registr", "registering", "signup", "enroll",
    "apply", "applic", "applicant", "submit", "submiss",
    # company / business
    "company", "compani", "business", "busi", "firm",
    "organization", "organis", "organ", "corpor", "entity", "incorporat",
    # documents
    "document", "doc", "upload", "file", "attach", "paperwork",
    "passport", "photo", "photograph", "identif", "ghanacard", "voter",
    "licens", "licenc", "utility", "bill", "tenancy", "agreement",
    # people / roles
    "director", "secretari", "shareholder", "partner", "owner", "founder",
    # payment
    "pay", "paid", "payment", "fee", "cost", "amount", "charg",
    "paystack", "transact", "checkout",
    # process / status
    "track", "status", "progress", "review", "approv", "reject",
    "process", "verif", "verifi",
    # account
    "login", "account", "dashboard", "password", "reset", "profil",
    "signout", "logout",
    # location / portal address fields (but NOT bare country names)
    "address", "region", "district", "offic", "premis",
    # portal features
    "notif", "message", "chat", "draft", "guidelin", "faq",
    "certif", "certifi", "share", "capital", "authoris",
    "portal", "form", "requir", "durat", "days", "working",
    "admin", "staff", "support", "help",
    # common question targets that are portal-specific
    "long", "much", "step", "requir",
}

# Tokens that only count as portal-scope when paired with at least one other
# portal-scope token (they are too ambiguous on their own).
BOT_WEAK_SCOPE = {"ghana", "accra", "ashanti", "time", "cost", "need", "step"}

# ── Personal / out-of-scope question patterns ────────────────────────────────
_BOT_PERSONAL_RE = re.compile(
    r"(what(?:'?s| is) (my|your|his|her|our|their)\b"
    r"|who am i\b"
    r"|my (name|age|dob|birthday|gender|height|weight|address)\b"
    # "where am i" / "where are you" only. NOT "where do i ...": that opens
    # most real questions on this portal ("where do I register?", "where do I
    # upload my documents?"), and treating those as personal-data questions
    # answered them with "I don't have access to your details".
    r"|where (?:am|are) (?:i|we|you)\b"
    r"|tell me (who|about myself)\b"
    r"|\bwhat do you (think|like|want|eat|feel)\b"
    r"|\bdo you (love|hate|like|feel|think)\b"
    r"|\bare you (a |an )?(human|robot|ai|bot|person|alive|real)\b"
    r"|\bwho (made|created|built|designed) you\b"
    r"|\byour (name|age|owner|creator|country|version)\b"
    r"|\bwhat is (your|the meaning|the purpose of life|love|happiness)\b)",
    re.I,
)

# Vocabulary that marks a message as a genuine portal/registration question.
# Used to veto the broad trivia matcher — see _detect_bot_intent.
_BOT_ON_TOPIC_RE = re.compile(
    r"\b(regist(?:er|ering|ration|rar)|incorporat|business(?:es)?|compan(?:y|ies)"
    r"|sole\s+proprietor|partnership|enterprise|firm|licence|license|permit"
    r"|certificate|document|form|fee|cost|charge|payment|pay|tin|vat|ssnit|gipc"
    r"|director|secretary|shareholder|share|capital|constitution|name\s+search"
    r"|application|apply|portal|account|dashboard|upload|renew|annual\s+return"
    r"|act\s*(?:151|152|992)|companies\s+act|tax|complian|startup|start\s+a"
    # ORC office / location vocabulary — "where do I go", "nearest office",
    # and the regional capitals are all answerable from the offices knowledge.
    r"|orc|office|branch|nearest|opening\s+hours|working\s+hours"
    r"|accra|kumasi|sekondi|takoradi|sunyani|tamale|cape\s+coast|koforidua"
    r"|bolgatanga|techiman|goaso|damongo|nalerigu|dambai|sefwi|\bho\b|\bwa\b"
    r"|ashanti|volta|ahafo|bono|savannah|oti)\b",
    re.I,
)

_BOT_GEO_TRIVIA_RE = re.compile(
    r"\b(capital (city|of)|president of|population of|history of"
    r"|currency of|flag of|language of"
    r"|\bwhere is\b.{0,30}(country|continent|planet|city|ocean|river|mountain)"
    r"|\bwhat country\b|\bwhich country\b"
    r"|\bfootball\b|\bsoccer\b|\bsports\b|\bmusic\b|\bmovie\b|\bfilm\b"
    r"|\bcelebrit\b|\bfamous\b|\bwho is [a-z]+ [a-z]+\b"
    r"|\brecipe\b|\bfood\b|\bcook\b"
    # Entertainment requests. These used to sit in _BOT_PERSONAL_RE, which
    # answered "tell me a joke" with "I don't have access to personal
    # details… check your profile" — a non-sequitur. They are simply
    # off-topic, so they belong here.
    r"|\btell me a (joke|story)\b|\bjoke\b|\bfunny\b|\bsing\b|\bdance\b)",
    re.I,
)


def _phone_value_is_valid(value: str) -> bool:
    if not value:
        return True
    return value.isdigit() and len(value) <= 10


def _digits_only_value_is_valid(value: str) -> bool:
    if not value:
        return True
    return value.isdigit()


_BUSINESS_NAME_PATTERN = re.compile(r"^[A-Za-z][A-Za-z0-9 ]*$")


def _business_name_is_valid(value: str) -> bool:
    """Business names must start with a letter; only letters, numbers and
    spaces are allowed after that — no special characters anywhere."""
    if not value:
        return True
    return bool(_BUSINESS_NAME_PATTERN.match(value))


_WEBSITE_DOMAIN_RE = re.compile(
    r"^(https?://)?"
    r"([a-zA-Z0-9]([a-zA-Z0-9\-]{0,61}[a-zA-Z0-9])?\.)"
    r"+[a-zA-Z]{2,}"
    r"(/[^\s]*)?$"
)


def _website_url_is_valid(value: str) -> bool:
    if not value:
        return True
    return bool(_WEBSITE_DOMAIN_RE.match(value.strip()))


def _business_type_code_prefix(business_type: str) -> str:
    normalized = (business_type or "").strip().lower()
    if normalized == "sole proprietorship":
        return "SOL"
    if normalized == "partnership":
        return "PAR"
    if normalized == "company limited by guarantee":
        return "GUA"
    if normalized == "company by limited shares":
        return "CLS"
    return "BUS"


def _extract_registration_code_from_payload(payload: dict) -> str:
    if not isinstance(payload, dict):
        return ""
    direct_code = (payload.get("business_registration_code") or "").strip()
    if direct_code:
        return direct_code
    nested_registration = payload.get("registration", {}) or {}
    nested_code = (nested_registration.get("business_code") or "").strip()
    if nested_code:
        return nested_code
    return ""


def _resolve_business_registration_code(*, supabase, applicant_email: str, company_name: str, business_type: str) -> str:
    prefix = _business_type_code_prefix(business_type)
    date_part = timezone.now().strftime("%Y%m%d")
    if not supabase:
        return f"{prefix}-{date_part}-{uuid4().hex[:6].upper()}"

    try:
        current_response = (
            supabase.table("company_applications")
            .select("form_payload")
            .eq("applicant_email", applicant_email)
            .eq("company_name", company_name)
            .limit(1)
            .execute()
        )
        current_row = (current_response.data or [None])[0] or {}
        existing_code = _extract_registration_code_from_payload(current_row.get("form_payload", {}) or {})
        if existing_code:
            return existing_code
    except Exception:
        pass

    known_codes = set()
    try:
        all_response = supabase.table("company_applications").select("form_payload").execute()
        for row in (all_response.data or []):
            code = _extract_registration_code_from_payload(row.get("form_payload", {}) or {})
            if code:
                known_codes.add(code)
    except Exception:
        pass

    for _ in range(20):
        candidate = f"{prefix}-{date_part}-{uuid4().hex[:6].upper()}"
        if candidate not in known_codes:
            return candidate
    return f"{prefix}-{date_part}-{uuid4().hex[:10].upper()}"


def _extract_draft_fields(post_data):
    skip_keys = {"csrfmiddlewaretoken", "action_name"}
    draft_fields = {}
    for key, value in post_data.items():
        if key in skip_keys:
            continue
        draft_fields[key] = (value or "").strip()
    return draft_fields


def _extract_partnership_partners(post_data) -> list[dict]:
    indices: set[int] = set()
    for key in post_data.keys():
        match = re.match(r"part_partner(\d+)_", key)
        if match:
            indices.add(int(match.group(1)))
    partners: list[dict] = []
    for index in sorted(indices):
        prefix = f"part_partner{index}_"
        partner = {
            "ghana_card": (post_data.get(f"{prefix}ghana_card", "") or "").strip(),
            "title": (post_data.get(f"{prefix}title", "") or "").strip(),
            "first_name": (post_data.get(f"{prefix}first_name", "") or "").strip(),
            "middle_name": (post_data.get(f"{prefix}middle_name", "") or "").strip(),
            "last_name": (post_data.get(f"{prefix}last_name", "") or "").strip(),
            "gender": (post_data.get(f"{prefix}gender", "") or "").strip(),
            "dob": (post_data.get(f"{prefix}dob", "") or "").strip(),
            "nationality": (post_data.get(f"{prefix}nationality", "") or "").strip(),
            "occupation": (post_data.get(f"{prefix}occupation", "") or "").strip(),
            "house": (post_data.get(f"{prefix}house", "") or "").strip(),
            "city": (post_data.get(f"{prefix}city", "") or "").strip(),
            "region": (post_data.get(f"{prefix}region", "") or "").strip(),
            "district": (post_data.get(f"{prefix}district", "") or "").strip(),
            "mobile_1": (post_data.get(f"{prefix}mobile_1", "") or "").strip(),
            "email": (post_data.get(f"{prefix}email", "") or "").strip(),
            "signature_data": (post_data.get(f"{prefix}signature_data", "") or "").strip(),
        }
        if any(partner.values()):
            partners.append(partner)
    return partners


def _build_partnership_upload_required_files(partners_count: int) -> dict[str, str]:
    required = {
        "partnership_agreement": "Partnership Agreement (stamped & signed)",
    }
    count = max(int(partners_count or 0), 2)
    for index in range(1, count + 1):
        required[f"part_partner{index}_ghana_card_front"] = f"Partner {index} Ghana Card (Front)"
        required[f"part_partner{index}_ghana_card_back"] = f"Partner {index} Ghana Card (Back)"
    return required


def _partnership_signatures_count(post_data, partners: list[dict]) -> int:
    try:
        count = int((post_data.get("part_partners_count") or len(partners) or 2))
    except (TypeError, ValueError):
        count = max(len(partners), 2)
    for key in post_data.keys():
        match = re.match(r"part_partner(\d+)_", key)
        if match:
            count = max(count, int(match.group(1)))
    return max(count, len(partners), 2)


def _validate_partnership_signatures(post_data, partners_count: int) -> tuple[bool, str]:
    for index in range(1, max(int(partners_count or 2), 2) + 1):
        ok, message = _validate_signature_data(
            post_data.get(f"part_partner{index}_signature_data", ""),
            label=f"Partner {index} signature",
        )
        if not ok:
            return False, message
    ok, message = _validate_signature_data(
        post_data.get("part_witness_signature_data", ""),
        label="Witness signature",
    )
    if not ok:
        return False, message
    return True, ""


def _persist_partnership_signatures(
    *,
    supabase,
    applicant_email: str,
    company_name: str,
    post_data,
    partners_count: int,
):
    if not supabase:
        return True, []
    company_slug = (company_name or "untitled-draft").strip().lower().replace(" ", "-")
    bucket_name = PARTNERSHIP_STORAGE_BUCKET
    uploaded_rows = []

    def _upload_signature(*, document_key: str, document_label: str, file_name: str, raw_value: str):
        ok, message = _validate_signature_data(raw_value, label=document_label)
        if not ok:
            return False, message
        signature_b64 = raw_value.split(",", 1)[-1].strip()
        try:
            binary = base64.b64decode(signature_b64, validate=True)
        except Exception:
            return False, f"{document_label} format is invalid. Please sign again."
        storage_path = f"{applicant_email}/{company_slug}/{document_key}_{uuid4().hex}.png"
        supabase.storage.from_(bucket_name).upload(
            path=storage_path,
            file=binary,
            file_options={"content-type": "image/png", "upsert": "true"},
        )
        uploaded_rows.append(
            {
                "applicant_email": applicant_email,
                "company_name": company_name,
                "document_key": document_key,
                "document_label": document_label,
                "file_name": file_name,
                "storage_path": storage_path,
                "content_type": "image/png",
                "file_size": len(binary),
                "uploaded_at": timezone.now().isoformat(),
                "bucket_name": bucket_name,
            }
        )
        return True, ""

    try:
        for index in range(1, max(int(partners_count or 2), 2) + 1):
            raw_value = (post_data.get(f"part_partner{index}_signature_data", "") or "").strip()
            ok, message = _upload_signature(
                document_key=f"part_partner{index}_signature",
                document_label=f"Partner {index} Signature",
                file_name=f"partner_{index}_signature.png",
                raw_value=raw_value,
            )
            if not ok:
                return False, message

        witness_raw = (post_data.get("part_witness_signature_data", "") or "").strip()
        ok, message = _upload_signature(
            document_key="part_witness_signature",
            document_label="Witness Signature",
            file_name="witness_signature.png",
            raw_value=witness_raw,
        )
        if not ok:
            return False, message
    except Exception as exc:
        return False, f"Signature upload failed — {_format_supabase_request_error(exc)}"

    if not uploaded_rows:
        return False, "Partner and witness signatures are required."

    try:
        supabase.table("company_registration_documents").upsert(
            uploaded_rows, on_conflict="applicant_email,company_name,document_key"
        ).execute()
    except Exception as exc:
        return False, f"Signatures uploaded, but saving signature details failed — {_format_supabase_request_error(exc)}"

    return True, uploaded_rows


def _save_company_draft(*, supabase, applicant_email: str, company_name: str, draft_fields: dict):
    if not supabase:
        return
    safe_company_name = (company_name or "Untitled Draft").strip() or "Untitled Draft"
    supabase.table("company_application_drafts").upsert(
        {
            "applicant_email": applicant_email,
            "company_name": safe_company_name,
            "draft_fields": draft_fields,
            "updated_at": timezone.now().isoformat(),
        },
        on_conflict="applicant_email,company_name",
    ).execute()


def _load_user_notifications(supabase, recipient_email: str, limit: int = 100):
    if not supabase or not recipient_email:
        return []
    response = (
        supabase.table("portal_notifications")
        .select("*")
        .eq("recipient_email", recipient_email)
        .order("created_at", desc=True)
        .limit(limit)
        .execute()
    )
    rows = []
    for item in (response.data or []):
        rows.append(
            {
                "id": item.get("id"),
                "title": item.get("title", "-"),
                "message_html": item.get("message_html", ""),
                "created_at": format_datetime(item.get("created_at")),
                "is_read": bool(item.get("is_read", False)),
                "read_at": format_datetime(item.get("read_at")),
                "sent_by_email": item.get("sent_by_email", "-"),
            }
        )
    return rows


def _count_unread_notifications(notifications):
    return sum(1 for item in notifications if not item.get("is_read"))


def _format_file_size(num_bytes) -> str:
    try:
        size = float(num_bytes or 0)
    except (TypeError, ValueError):
        return ""
    if size <= 0:
        return ""
    for unit in ("B", "KB", "MB", "GB"):
        if size < 1024 or unit == "GB":
            if unit == "B":
                return f"{int(size)} {unit}"
            return f"{size:.1f} {unit}"
        size /= 1024
    return ""


def _extract_signed_url(signed_response) -> str:
    if not signed_response:
        return ""
    if isinstance(signed_response, dict):
        for key in ("signedURL", "signed_url", "signedUrl", "url"):
            value = signed_response.get(key)
            if value:
                return str(value)
        data = signed_response.get("data")
        if isinstance(data, dict):
            for key in ("signedURL", "signed_url", "signedUrl", "url"):
                value = data.get(key)
                if value:
                    return str(value)
    for attr in ("signed_url", "signedURL", "signedUrl", "url"):
        value = getattr(signed_response, attr, None)
        if value:
            return str(value)
    return ""


def _load_documents_for_applications(supabase, applicant_email: str, company_names: list[str]) -> dict[str, list[dict]]:
    """
    Fetch uploaded registration documents for the given applicant + companies and
    return them keyed by lowercased company name. Each entry includes a fresh
    signed download URL (1 hour) generated from the stored bucket/path.
    """
    by_company: dict[str, list[dict]] = {}
    if not supabase or not applicant_email or not company_names:
        return by_company

    distinct_names = sorted({(name or "").strip() for name in company_names if (name or "").strip()})
    if not distinct_names:
        return by_company

    try:
        response = (
            supabase.table("company_registration_documents")
            .select(
                "document_key,document_label,file_name,storage_path,content_type,"
                "file_size,uploaded_at,bucket_name,company_name"
            )
            .eq("applicant_email", applicant_email)
            .in_("company_name", distinct_names)
            .order("uploaded_at", desc=True)
            .execute()
        )
    except Exception as exc:
        logger.warning(
            "Could not load registration documents for %s: %s",
            applicant_email,
            _format_supabase_request_error(exc),
        )
        return by_company

    for item in (response.data or []):
        storage_path = (item.get("storage_path") or "").strip()
        if not storage_path:
            continue
        bucket = (item.get("bucket_name") or "").strip() or "registration_docs"
        download_url = ""
        try:
            signed = supabase.storage.from_(bucket).create_signed_url(storage_path, 3600)
            download_url = _extract_signed_url(signed)
        except Exception:
            download_url = ""
        key = (item.get("company_name") or "").strip().lower()
        by_company.setdefault(key, []).append(
            {
                "document_key": (item.get("document_key") or "").strip(),
                "document_label": (item.get("document_label") or "").strip() or "Uploaded document",
                "file_name": (item.get("file_name") or "").strip() or "document",
                "storage_path": storage_path,
                "content_type": (item.get("content_type") or "").strip(),
                "file_size_display": _format_file_size(item.get("file_size")),
                "uploaded_at": format_datetime(item.get("uploaded_at")),
                "bucket_name": bucket,
                "download_url": download_url,
            }
        )
    return by_company


def _resolve_application_business_type(row: dict) -> str:
    payload = row.get("form_payload", {}) or {}
    business_type = (
        (row.get("business_type", "") or "").strip()
        or (payload.get("business_type", "") or "").strip()
    )
    if business_type:
        return business_type
    if payload.get("proprietor_details"):
        return "Sole Proprietorship"
    if payload.get("partnership_details"):
        return "Partnership"
    if payload.get("company_details"):
        return "Company Limited by Guarantee"
    if payload.get("limited_shares_details"):
        return "Company Limited by Shares"
    return "Business Registration"


def _is_shares_business_type(business_type: str) -> bool:
    return (business_type or "").strip().lower() in {
        "company by limited shares",
        "company limited by shares",
    }


def _is_guarantee_business_type(business_type: str) -> bool:
    return (business_type or "").strip().lower() == "company limited by guarantee"


def _is_partnership_business_type(business_type: str) -> bool:
    return (business_type or "").strip().lower() == "partnership"


def _form_label_for_business_type(business_type: str) -> str:
    """Short label for the downloadable registration-form document.

    Company by Limited Shares files Form 3, Company Limited by Guarantee
    files Form 3B (Companies Act, 2019/1963). Under the Registration of
    Business Names Act, 1962 (Act 151), a Sole Proprietorship files Form A
    and a Partnership files Form B — they are not the same form.
    """
    if _is_shares_business_type(business_type):
        return "Form 3"
    if _is_guarantee_business_type(business_type):
        return "Form 3B"
    if _is_partnership_business_type(business_type):
        return "Form B"
    return "Form A"


def _payment_has_invoice(payment_row: dict | None) -> bool:
    if not payment_row:
        return False
    status = (payment_row.get("payment_status", "") or "").strip().lower()
    return status.startswith("paid")


def _format_amount_ghs(amount) -> str:
    return f"GHS {float(amount or 0):,.2f}"


def _load_payments_for_companies(supabase, applicant_email: str, company_names: list[str]) -> dict:
    if not supabase or not applicant_email:
        return {}
    names = {(str(name or "")).strip().lower() for name in (company_names or []) if (str(name or "")).strip()}
    if not names:
        return {}
    try:
        response = (
            supabase.table("company_application_payments")
            .select("company_name,payment_reference,amount_paid,currency,payment_status,paid_at")
            .eq("applicant_email", applicant_email)
            .execute()
        )
    except Exception:
        return {}
    by_company = {}
    for item in (response.data or []):
        key = (str(item.get("company_name", "") or "")).strip().lower()
        if key in names:
            by_company[key] = item
    return by_company


def _attach_invoice_details_to_application_rows(applications: list[dict], payments_by_company: dict) -> None:
    for row in applications:
        company_key = (str(row.get("company_name", "") or "")).strip().lower()
        payment = payments_by_company.get(company_key)
        if payment and _payment_has_invoice(payment):
            reference = (payment.get("payment_reference", "") or "").strip()
            row["invoice_available"] = True
            row["invoice_amount_display"] = _format_amount_ghs(payment.get("amount_paid"))
            row["invoice_reference"] = reference or "-"
            row["invoice_reference_short"] = (
                f"{reference[:16]}…" if len(reference) > 19 else (reference or "-")
            )
            row["invoice_paid_at"] = format_datetime(payment.get("paid_at"))
            row["payment_status"] = (payment.get("payment_status", "") or "").strip().lower()
        else:
            row["invoice_available"] = False
            row["payment_status"] = (
                (payment.get("payment_status", "") or "").strip().lower() if payment else ""
            )


def _load_user_application_rows(supabase, applicant_email: str, limit: int = 200):
    if not supabase or not applicant_email:
        return []
    response = (
        supabase.table("company_applications")
        .select("id,company_name,application_status,submitted_at,reviewed_at,form_payload")
        .eq("applicant_email", applicant_email)
        .order("submitted_at", desc=True)
        .limit(limit)
        .execute()
    )
    rows = []
    for item in (response.data or []):
        payload = item.get("form_payload", {}) or {}
        admin_feedback = payload.get("admin_review_feedback", {}) or {}
        status_value = (item.get("application_status", "pending") or "pending").strip().lower()
        rows.append(
            {
                "id": item.get("id"),
                "company_name": item.get("company_name", "-"),
                "business_type": _resolve_application_business_type(item),
                "form_label": _form_label_for_business_type(_resolve_application_business_type(item)),
                "status": status_value,
                "submitted_at": format_datetime(item.get("submitted_at")),
                "reviewed_at": format_datetime(item.get("reviewed_at")),
                "admin_feedback_message": (admin_feedback.get("message", "") or "").strip(),
                "admin_feedback_sent_at": format_datetime(admin_feedback.get("sent_at")),
                "is_approved": status_value == "approved",
                "invoice_available": False,
                "accounts_verification_status": (
                    (payload.get("accounts_verification", {}) or {}).get("status", "") or ""
                ).strip().lower(),
                "accounts_verified_at": format_datetime(
                    (payload.get("accounts_verification", {}) or {}).get("verified_at")
                ),
                "is_amendment_pending": (
                    (payload.get("amendment_pending", {}) or {}).get("status", "") or ""
                ).strip().lower() == "pending",
                "amendment_labels": ", ".join(
                    (payload.get("amendment_pending", {}) or {}).get("labels", []) or []
                ),
            }
        )
    return rows


def _tracking_step(
    *,
    key: str,
    label: str,
    description: str,
    state: str,
    date: str = "",
    note: str = "",
) -> dict:
    return {
        "key": key,
        "label": label,
        "description": description,
        "state": state,
        "date": date or "",
        "note": note or "",
    }


def _accounts_verification_complete(row: dict) -> bool:
    accounts_status = (row.get("accounts_verification_status") or "").strip().lower()
    payment_status = (row.get("payment_status") or "").strip().lower()
    return accounts_status == "approved" or payment_status in {"paid_verified", "paid_approved"}


def _accounts_verification_failed(row: dict) -> bool:
    accounts_status = (row.get("accounts_verification_status") or "").strip().lower()
    payment_status = (row.get("payment_status") or "").strip().lower()
    return accounts_status == "rejected" or payment_status == "paid_rejected"


def _build_application_tracking(row: dict) -> dict:
    status = (row.get("status") or "pending").strip().lower()
    if status == "returned_for_edit":
        status = "needs_edit"

    submitted_at = row.get("submitted_at") or ""
    reviewed_at = row.get("reviewed_at") or ""
    accounts_verified_at = row.get("accounts_verified_at") or ""
    invoice_paid = bool(row.get("invoice_available"))
    amendment_pending = bool(row.get("is_amendment_pending"))
    amendment_labels = (row.get("amendment_labels") or "").strip()
    admin_feedback = (row.get("admin_feedback_message") or "").strip()

    accounts_done = _accounts_verification_complete(row)
    accounts_failed = _accounts_verification_failed(row)

    if status == "approved":
        active_unit = "it"
    elif accounts_failed:
        active_unit = "accounts"
    elif not accounts_done:
        active_unit = "accounts"
    elif status in {"rejected", "needs_edit"} or amendment_pending or status in {"pending", "review"}:
        active_unit = "admin"
    else:
        active_unit = "accounts"

    if accounts_failed:
        accounts_state = "failed"
        accounts_description = "Accounts Unit could not verify your payment. Please contact support or use chat."
    elif accounts_done:
        accounts_state = "complete"
        accounts_description = "Accounts Unit has verified your registration payment."
    elif invoice_paid:
        accounts_state = "current"
        accounts_description = "Your application is with the Accounts Unit for payment verification."
    else:
        accounts_state = "current" if submitted_at and submitted_at != "-" else "upcoming"
        accounts_description = "Waiting for payment confirmation by the Accounts Unit."

    if not accounts_done and not accounts_failed:
        admin_state = "upcoming"
        admin_description = "Admin review begins after the Accounts Unit verifies your payment."
    elif accounts_failed:
        admin_state = "upcoming"
        admin_description = "Admin review is on hold until payment verification is resolved."
    elif status == "rejected":
        admin_state = "failed"
        admin_description = admin_feedback or "Approval Agent did not approve this application."
    elif status == "needs_edit":
        admin_state = "current"
        admin_description = admin_feedback or "Approval Agent requested changes. Please update and resubmit."
    elif amendment_pending:
        admin_state = "current"
        admin_description = (
            f"Approval Agent is reviewing your change request ({amendment_labels})."
            if amendment_labels
            else "Approval Agent is reviewing your change-of-details request."
        )
    elif status in {"pending", "review"}:
        admin_state = "current"
        admin_description = "Your application is with the Approval Agent for document and details review."
    elif status == "approved":
        admin_state = "complete"
        admin_description = "Approval Agent has approved your application."
    else:
        admin_state = "upcoming"
        admin_description = "Awaiting Approval Agent review."

    if status == "approved":
        it_state = "complete"
        it_description = "IT Unit has finalized your registration. Your certificate and Form A are ready."
    elif status == "rejected":
        it_state = "upcoming"
        it_description = "IT processing applies only to approved registrations."
    else:
        it_state = "upcoming"
        it_description = "After Approval Agent approval, the IT Unit will finalize your registration and mark it ready."

    steps = [
        _tracking_step(
            key="accounts",
            label="Accounts Unit",
            description=accounts_description,
            state=accounts_state,
            date=accounts_verified_at if accounts_done and accounts_verified_at != "-" else "",
        ),
        _tracking_step(
            key="admin",
            label="Approval Agent",
            description=admin_description,
            state=admin_state,
            date=reviewed_at if admin_state == "complete" and reviewed_at != "-" else "",
            note=admin_feedback if status in {"needs_edit", "rejected"} and admin_feedback else "",
        ),
        _tracking_step(
            key="it",
            label="IT Unit — Ready",
            description=it_description,
            state=it_state,
            date=reviewed_at if status == "approved" and reviewed_at != "-" else "",
        ),
    ]

    if status == "approved":
        current_label = "Ready (IT Unit)"
        progress = 100
    elif status == "rejected":
        current_label = "Not approved (Approval Agent)"
        progress = 66
    elif status == "needs_edit":
        current_label = "Action required (Approval Agent)"
        progress = 55
    elif accounts_failed:
        current_label = "Payment issue (Accounts)"
        progress = 15
    elif active_unit == "accounts":
        current_label = "With Accounts Unit"
        progress = 33 if invoice_paid else 12
    elif active_unit == "admin":
        current_label = "With Approval Agent"
        progress = 66
    else:
        current_label = "In progress"
        progress = 20

    current_step = next((step for step in steps if step["state"] == "current"), None)
    if not current_step:
        current_step = next((step for step in steps if step["state"] == "failed"), None)

    return {
        "status": status,
        "active_unit": active_unit,
        "current_label": current_label,
        "summary": current_step["description"] if current_step else steps[-1]["description"],
        "progress": progress,
        "steps": steps,
    }


def _load_application_messages(supabase, application_id: str, limit: int = 200):
    if not supabase or not application_id:
        return []
    response = (
        supabase.table("portal_application_messages")
        .select("*")
        .eq("application_id", application_id)
        .order("created_at", desc=False)
        .limit(limit)
        .execute()
    )
    rows = []
    for item in (response.data or []):
        rows.append(
            {
                "id": item.get("id"),
                "application_id": item.get("application_id"),
                "sender_email": item.get("sender_email", "-"),
                "sender_role": item.get("sender_role", "user"),
                "message_text": item.get("message_text", ""),
                "created_at": format_datetime(item.get("created_at")),
                "is_read_by_user": bool(item.get("is_read_by_user", False)),
                "is_read_by_admin": bool(item.get("is_read_by_admin", False)),
            }
        )
    return rows


def _count_unread_admin_replies(supabase, applicant_email: str):
    if not supabase or not applicant_email:
        return 0
    response = (
        supabase.table("portal_application_messages")
        .select("id")
        .eq("applicant_email", applicant_email)
        .eq("sender_role", "admin")
        .eq("is_read_by_user", False)
        .limit(1000)
        .execute()
    )
    return len(response.data or [])


def _count_unread_user_messages_for_admin(supabase):
    if not supabase:
        return 0
    response = (
        supabase.table("portal_application_messages")
        .select("id")
        .eq("sender_role", "user")
        .eq("is_read_by_admin", False)
        .limit(1000)
        .execute()
    )
    return len(response.data or [])


def verify_paystack_transaction(*, reference: str, expected_amount: float, applicant_email: str):
    if not settings.PAYSTACK_SECRET_KEY:
        return False, "Paystack secret key is not configured.", 0.0
    if not reference:
        return False, "Payment reference is missing.", 0.0
    endpoint = f"https://api.paystack.co/transaction/verify/{reference}"
    req = url_request.Request(
        endpoint,
        headers={
            "Authorization": f"Bearer {settings.PAYSTACK_SECRET_KEY}",
            "Content-Type": "application/json",
        },
        method="GET",
    )
    try:
        with url_request.urlopen(req, timeout=20) as resp:
            raw = resp.read().decode("utf-8", errors="ignore")
        payload = json.loads(raw or "{}")
    except url_error.HTTPError as exc:
        detail = exc.read().decode("utf-8", errors="ignore")
        # Some Paystack test environments can return 403/1010 even after successful
        # client-side callback. Allow local debug fallback only.
        if settings.DEBUG and exc.code == 403 and "1010" in detail:
            return True, "Paystack sandbox fallback accepted in DEBUG mode.", float(expected_amount)
        return False, f"Paystack verification failed: HTTP {exc.code} {detail}", 0.0
    except Exception as exc:
        return False, f"Paystack verification failed: {exc}", 0.0

    if not payload.get("status"):
        return False, payload.get("message") or "Paystack verification failed.", 0.0
    data = payload.get("data") or {}
    if data.get("status") != "success":
        return False, f"Payment status is {data.get('status', 'unknown')}.", 0.0

    amount_kobo = data.get("amount") or 0
    amount_ghs = float(amount_kobo) / 100 if amount_kobo else 0.0
    if amount_ghs < float(expected_amount):
        return False, f"Paid amount GHS {amount_ghs:.2f} is below required fee GHS {expected_amount:.2f}.", amount_ghs

    paid_email = ((data.get("customer") or {}).get("email") or "").strip().lower()
    if paid_email and applicant_email and paid_email != applicant_email:
        return False, "Payment email does not match logged-in account.", amount_ghs

    return True, "Payment verified.", amount_ghs


def home(request):
    return render(request, "index.html")


def about(request):
    return render(request, "about.html")


def contact(request):
    supabase = get_service_supabase_client()
    support_email = _load_support_email(supabase)

    initial_email = ""
    if request.user.is_authenticated:
        initial_email = (request.user.email or request.user.username or "").strip().lower()

    if request.method == "POST":
        full_name = (request.POST.get("full_name", "") or "").strip()
        email = (request.POST.get("email", "") or "").strip().lower()
        subject = (request.POST.get("subject", "") or "").strip()
        message_text = (request.POST.get("message_text", "") or "").strip()
        reference_code = (request.POST.get("reference_code", "") or "").strip()

        if not full_name or not email or not subject or not message_text:
            messages.error(request, "Full name, email, subject, and message are required.")
            return render(
                request,
                "contact.html",
                {
                    "support_email": support_email,
                    "form_data": {
                        "full_name": full_name,
                        "email": email,
                        "subject": subject,
                        "message_text": message_text,
                        "reference_code": reference_code,
                    },
                },
            )

        if "@" not in email:
            messages.error(request, "Please enter a valid email address.")
            return render(
                request,
                "contact.html",
                {
                    "support_email": support_email,
                    "form_data": {
                        "full_name": full_name,
                        "email": email,
                        "subject": subject,
                        "message_text": message_text,
                        "reference_code": reference_code,
                    },
                },
            )

        if not supabase:
            messages.error(request, "Support service is not configured right now. Please try again later.")
            return render(
                request,
                "contact.html",
                {
                    "support_email": support_email,
                    "form_data": {
                        "full_name": full_name,
                        "email": email,
                        "subject": subject,
                        "message_text": message_text,
                        "reference_code": reference_code,
                    },
                },
            )

        try:
            now_iso = timezone.now().isoformat()
            supabase.table("portal_contact_inquiries").insert(
                {
                    "full_name": full_name,
                    "email": email,
                    "subject": subject,
                    "message_text": message_text,
                    "reference_code": reference_code,
                    "status": "new",
                    "replied": False,
                    "created_at": now_iso,
                    "updated_at": now_iso,
                }
            ).execute()
            messages.success(request, "Your inquiry has been submitted. Our support team will contact you.")
            return redirect("contact")
        except Exception as exc:
            messages.error(request, f"Could not submit inquiry: {exc}")
            return render(
                request,
                "contact.html",
                {
                    "support_email": support_email,
                    "form_data": {
                        "full_name": full_name,
                        "email": email,
                        "subject": subject,
                        "message_text": message_text,
                        "reference_code": reference_code,
                    },
                },
            )

    return render(
        request,
        "contact.html",
        {
            "support_email": support_email,
            "form_data": {
                "full_name": "",
                "email": initial_email,
                "subject": "",
                "message_text": "",
                "reference_code": "",
            },
        },
    )


def business_details(request):
    if request.method == "POST":
        full_name = (request.POST.get("fullName", "") or "").strip()
        email_address = (request.POST.get("emailAddress", "") or "").strip().lower()
        country = (request.POST.get("country", "") or "").strip()
        phone_number = (request.POST.get("phoneNumber", "") or "").strip()
        account_password = request.POST.get("accountPassword", "") or ""
        confirm_account_password = request.POST.get("confirmAccountPassword", "") or ""

        if not all([full_name, email_address, country, phone_number, account_password, confirm_account_password]):
            messages.error(request, "All signup fields are required.")
            return redirect("business_details")

        if not phone_number.isdigit() or len(phone_number) != 10:
            messages.error(request, "Phone number must be exactly 10 digits.")
            return redirect("business_details")

        if account_password != confirm_account_password:
            messages.error(request, "Password and confirm password must match.")
            return redirect("business_details")

        if len(account_password) < 8:
            messages.error(request, "Password must be at least 8 characters.")
            return redirect("business_details")

        try:
            user = User.objects.filter(email__iexact=email_address).first()
            if user is None:
                user = User.objects.create_user(
                    username=email_address,
                    email=email_address,
                    password=account_password,
                    first_name=full_name,
                )
            else:
                user.username = email_address
                user.email = email_address
                user.first_name = full_name
                user.set_password(account_password)
                user.save()
        except IntegrityError:
            messages.error(request, "Could not create account with this email.")
            return redirect("business_details")

        login(request, user)
        request.session["is_portal_admin"] = False
        request.session["is_accounts_unit"] = False
        account_synced = save_account_to_supabase(user=user, full_name=full_name, role="user")
        profile_synced = save_signup_profile_to_supabase(
            account_email=email_address,
            full_name=full_name,
            country=country,
            phone_number=phone_number,
        )
        if not account_synced or not profile_synced:
            messages.warning(
                request,
                "Your account is active, but the registration service could not be reached to save your "
                "profile copy. Check that SUPABASE_URL is correct on the server, then try updating your "
                "details from the dashboard or contact support.",
            )
        try:
            send_resend_email(
                to_email=email_address,
                subject="Your account has been created",
                html=_build_portal_email_html(
                    title="Account Created Successfully",
                    greeting_name=full_name or email_address,
                    intro="Your signup was completed successfully.",
                    bullet_points=[
                        "You can now login and continue your registration workflow.",
                        "Use your registered email and password to log in anytime.",
                    ],
                    details={
                        "Account Email": email_address,
                        "Country": country,
                        "Phone Number": phone_number,
                    },
                    cta_text="Open Login",
                    cta_url="http://127.0.0.1:8000/account/",
                    footer_note="If this was not you, contact support immediately.",
                ),
            )
        except Exception:
            pass
        messages.success(request, "Signup successful. You are now logged in.")
        return redirect("user_dashboard")

    return render(request, "business-details.html")


def legacy_business_details_redirect(request):
    return redirect("business_details")


def ownership_info(request):
    if request.method == "POST":
        if not request.user.is_authenticated or not request.user.email:
            messages.error(request, "Please complete business details first.")
            return redirect("business_details")

        owner_full_name = request.POST.get("ownerFullName", "").strip()
        owner_id_number = request.POST.get("ownerIdNumber", "").strip()
        owner_nationality = request.POST.get("ownerNationality", "").strip()
        ownership_share = request.POST.get("ownershipShare", "").strip()
        owner_address = request.POST.get("ownerAddress", "").strip()

        if not all([owner_full_name, owner_id_number, owner_nationality, ownership_share, owner_address]):
            messages.error(request, "All ownership fields are required.")
            return redirect("ownership_info")

        save_ownership_details_to_supabase(
            account_email=request.user.email.strip().lower(),
            owner_full_name=owner_full_name,
            owner_id_number=owner_id_number,
            owner_nationality=owner_nationality,
            ownership_share=ownership_share,
            owner_address=owner_address,
        )
        messages.success(request, "Ownership details saved successfully.")
        return redirect("upload_documents")

    return render(request, "ownership-info.html")


def _build_approved_companies_chart_data(approved_applications, filing_summaries):
    type_counter = Counter()
    month_counter = Counter()
    for app in approved_applications:
        btype = (app.get("business_type") or "Other").strip() or "Other"
        type_counter[btype] += 1

        reviewed_raw = app.get("reviewed_at_raw", "") or ""
        if reviewed_raw:
            try:
                reviewed_dt = datetime.fromisoformat(str(reviewed_raw).replace("Z", "+00:00"))
                month_counter[(reviewed_dt.strftime("%Y-%m"), reviewed_dt.strftime("%b %Y"))] += 1
            except Exception:
                pass

    type_rows = [{"label": label, "count": count} for label, count in type_counter.most_common()]
    month_items = sorted(month_counter.items(), key=lambda item: item[0][0])[-8:]
    timeline_rows = [{"label": month_label, "count": count} for (_, month_label), count in month_items]

    filing_rows = [
        {"label": "Compliant", "count": 0, "key": "compliant"},
        {"label": "Due now", "count": 0, "key": "due"},
        {"label": "Overdue", "count": 0, "key": "overdue"},
    ]
    filing_index = {row["key"]: row for row in filing_rows}
    for summary in filing_summaries:
        status = (summary.get("status") or "").strip().lower()
        if status == "overdue":
            filing_index["overdue"]["count"] += 1
        elif status == "due":
            filing_index["due"]["count"] += 1
        else:
            filing_index["compliant"]["count"] += 1

    return {
        "approved_type_rows": type_rows,
        "approved_timeline_rows": timeline_rows,
        "approved_filing_rows": [{"label": r["label"], "count": r["count"]} for r in filing_rows],
        "approved_type_count": len(type_rows),
        "latest_approval_label": next(
            (app.get("approved_at") for app in approved_applications if app.get("approved_at") and app.get("approved_at") != "-"),
            "-",
        ),
    }


def user_dashboard(request):
    if not request.user.is_authenticated:
        messages.error(request, "Please login to continue.")
        return redirect("account")
    if request.session.get("is_portal_admin"):
        return redirect("admin_dashboard")
    application_status = None
    supabase = get_service_supabase_client()
    if supabase:
        try:
            latest = (
                supabase.table("company_applications")
                .select("id,company_name,business_type,form_payload,application_status,submitted_at,reviewed_at")
                .eq("applicant_email", (request.user.email or request.user.username).strip().lower())
                .order("submitted_at", desc=True)
                .limit(1)
                .execute()
            )
            row = (latest.data or [None])[0]
            if row:
                latest_business_type = _resolve_application_business_type(row)
                application_status = {
                    "id": row.get("id"),
                    "company_name": row.get("company_name", "-"),
                    "business_type": latest_business_type,
                    "form_label": _form_label_for_business_type(latest_business_type),
                    "status": row.get("application_status", "pending"),
                    "submitted_at": format_datetime(row.get("submitted_at")),
                    "reviewed_at": format_datetime(row.get("reviewed_at")),
                    "is_approved": (row.get("application_status") or "").strip().lower() == "approved",
                }
        except Exception:
            application_status = None
    approved_applications = []
    if supabase:
        try:
            approved_resp = (
                supabase.table("company_applications")
                .select("id,company_name,business_type,form_payload,reviewed_at,application_status")
                .eq("applicant_email", (request.user.email or request.user.username).strip().lower())
                .eq("application_status", "approved")
                .order("reviewed_at", desc=True)
                .execute()
            )
            for row in (approved_resp.data or []):
                payload = row.get("form_payload", {}) or {}
                btype = (row.get("business_type") or payload.get("business_type") or "Business")
                code = (
                    (row.get("business_registration_code", "") or "").strip()
                    or (payload.get("business_registration_code", "") or "").strip()
                    or "-"
                )
                approved_applications.append(
                    {
                        "id": row.get("id"),
                        "company_name": row.get("company_name", "-"),
                        "business_type": btype,
                        "form_label": _form_label_for_business_type(btype),
                        "registration_code": code,
                        "approved_at": format_datetime(row.get("reviewed_at")),
                        "reviewed_at_raw": row.get("reviewed_at") or "",
                    }
                )
        except Exception:
            approved_applications = []

    draft_applications = []
    if supabase:
        try:
            drafts_resp = (
                supabase.table("company_application_drafts")
                .select("company_name,updated_at")
                .eq("applicant_email", (request.user.email or request.user.username).strip().lower())
                .order("updated_at", desc=True)
                .execute()
            )
            for row in (drafts_resp.data or []):
                draft_applications.append(
                    {
                        "company_name": row.get("company_name", "Untitled Draft"),
                        "updated_at": format_datetime(row.get("updated_at")),
                    }
                )
        except Exception:
            draft_applications = []

    filing_summaries = []
    if supabase:
        try:
            filing_summaries = _load_user_filing_summaries(
                supabase,
                (request.user.email or request.user.username).strip().lower(),
            )
            _process_annual_filing_reminders(supabase)
        except Exception:
            filing_summaries = []

    notifications = []
    unread_notifications_count = 0
    unread_chat_count = 0
    if supabase:
        try:
            notifications = _load_user_notifications(supabase, (request.user.email or request.user.username).strip().lower(), 50)
            unread_notifications_count = _count_unread_notifications(notifications)
            if unread_notifications_count > 0:
                messages.info(request, f"You have {unread_notifications_count} new notification(s).")
        except Exception:
            unread_notifications_count = 0
        try:
            unread_chat_count = _count_unread_admin_replies(
                supabase, (request.user.email or request.user.username).strip().lower()
            )
            if unread_chat_count > 0:
                messages.info(request, f"You have {unread_chat_count} new admin message(s) on your applications.")
        except Exception:
            unread_chat_count = 0
    filings_due_count = sum(1 for f in filing_summaries if f.get("can_file_now"))
    filings_defaulted_count = sum(1 for f in filing_summaries if (f.get("years_defaulted") or 0) > 0)
    display_name = (request.user.first_name or request.user.username or "there").strip()
    approved_chart = _build_approved_companies_chart_data(approved_applications, filing_summaries)
    return render(
        request,
        "user-dashboard.html",
        {
            "application_status": application_status,
            "unread_notifications_count": unread_notifications_count,
            "unread_chat_count": unread_chat_count,
            "latest_invoice_available": bool(request.session.get("latest_registration_invoice")),
            "approved_applications": approved_applications,
            "draft_applications": draft_applications,
            "draft_count": len(draft_applications),
            "filing_summaries": filing_summaries,
            "display_name": display_name,
            "approved_count": len(approved_applications),
            "filings_due_count": filings_due_count,
            "filings_defaulted_count": filings_defaulted_count,
            **approved_chart,
        },
    )


def _load_company_application_rows(supabase):
    response = supabase.table("company_applications").select("*").order("submitted_at", desc=True).execute()
    return response.data or []


def _build_admin_dashboard_chart_data(supabase):
    empty = {
        "status_rows": [],
        "monthly_rows": [],
        "application_total": 0,
        "pending_total": 0,
        "approved_total": 0,
        "rejected_total": 0,
    }
    if not supabase:
        return empty
    try:
        rows = _load_company_application_rows(supabase)
    except Exception:
        return empty

    status_counter = Counter()
    month_counter = Counter()
    for item in rows:
        status = (item.get("application_status", "pending") or "pending").strip().lower()
        status_counter[status] += 1

        submitted_raw = item.get("submitted_at", "") or ""
        parsed_dt = None
        if submitted_raw:
            try:
                parsed_dt = datetime.fromisoformat(str(submitted_raw).replace("Z", "+00:00"))
            except Exception:
                parsed_dt = None
        if parsed_dt:
            month_key = parsed_dt.strftime("%Y-%m")
            month_label = parsed_dt.strftime("%b %Y")
            month_counter[(month_key, month_label)] += 1

    status_rows = [
        {"label": "Pending", "count": status_counter.get("pending", 0)},
        {"label": "Approved", "count": status_counter.get("approved", 0)},
        {"label": "Rejected", "count": status_counter.get("rejected", 0)},
    ]

    month_items = sorted(month_counter.items(), key=lambda x: x[0][0])[-6:]
    monthly_rows = [
        {"label": month_label, "count": count}
        for (_, month_label), count in month_items
    ]

    return {
        "status_rows": status_rows,
        "monthly_rows": monthly_rows,
        "application_total": len(rows),
        "pending_total": status_counter.get("pending", 0),
        "approved_total": status_counter.get("approved", 0),
        "rejected_total": status_counter.get("rejected", 0),
    }


def admin_dashboard(request):
    if not request.user.is_authenticated or not request.session.get("is_portal_admin"):
        messages.error(request, "Admin access required.")
        return redirect("account")

    accounts = load_admin_accounts()
    safe_accounts = [item for item in accounts if item.get("email") and not item.get("email", "").startswith("error: ")]
    active_accounts = sum(1 for item in safe_accounts if item.get("is_active"))
    inactive_accounts = max(len(safe_accounts) - active_accounts, 0)
    business_profiles = sum(1 for item in safe_accounts if item.get("business"))
    uploaded_documents = sum(int(item.get("upload_count") or 0) for item in safe_accounts)

    role_totals = {"admin": 0, "it": 0, "user": 0, "other": 0}
    for item in safe_accounts:
        role = (item.get("role") or "user").strip().lower()
        if role in role_totals:
            role_totals[role] += 1
        else:
            role_totals["other"] += 1

    supabase = get_service_supabase_client()
    chart_data = _build_admin_dashboard_chart_data(supabase)

    context = {
        "accounts": safe_accounts,
        "dashboard_stats": {
            "total_accounts": len(safe_accounts),
            "active_accounts": active_accounts,
            "inactive_accounts": inactive_accounts,
            "business_profiles": business_profiles,
            "uploaded_documents": uploaded_documents,
            "role_totals": role_totals,
        },
        "recent_accounts": safe_accounts[:6],
        **chart_data,
    }
    return render(request, "admin-dashboard.html", context)


def _parse_non_negative_fee(raw_value: str) -> float:
    amount_value = float((raw_value or "").strip())
    if amount_value < 0:
        raise ValueError
    return round(amount_value, 2)


def load_all_registration_fees(supabase) -> dict[str, float]:
    fees = {business_type: DEFAULT_REGISTRATION_FEE for business_type in BUSINESS_TYPES}
    if not supabase:
        return fees

    stored: dict[str, float] = {}
    try:
        response = (
            supabase.table("portal_system_settings")
            .select("setting_key,setting_value")
            .in_("setting_key", all_fee_setting_keys())
            .execute()
        )
        for row in response.data or []:
            setting_key = (row.get("setting_key") or "").strip()
            raw_value = row.get("setting_value")
            if not setting_key or raw_value in (None, ""):
                continue
            try:
                stored[setting_key] = float(raw_value)
            except (TypeError, ValueError):
                continue
    except Exception:
        stored = {}

    global_fallback = stored.get("registration_fee", DEFAULT_REGISTRATION_FEE)
    for business_type in BUSINESS_TYPES:
        fees[business_type] = stored.get(business_type_setting_key(business_type), global_fallback)
    return fees


def load_registration_fee(supabase, business_type: str | None = None) -> float:
    if business_type:
        return load_all_registration_fees(supabase).get(business_type.strip(), DEFAULT_REGISTRATION_FEE)

    if not supabase:
        return DEFAULT_REGISTRATION_FEE
    try:
        response = (
            supabase.table("portal_system_settings")
            .select("setting_value")
            .eq("setting_key", "registration_fee")
            .limit(1)
            .execute()
        )
        row = (response.data or [None])[0]
        if row:
            return float(row.get("setting_value") or DEFAULT_REGISTRATION_FEE)
    except Exception:
        pass
    return DEFAULT_REGISTRATION_FEE


def load_change_of_details_fees(supabase) -> dict[str, float]:
    """Per-change-type amendment fees (admin-editable, with sensible defaults)."""
    fees = dict(CHANGE_TYPE_DEFAULT_FEES)
    if not supabase:
        return fees
    try:
        response = (
            supabase.table("portal_system_settings")
            .select("setting_key,setting_value")
            .in_("setting_key", all_change_fee_setting_keys())
            .execute()
        )
        for row in response.data or []:
            setting_key = (row.get("setting_key") or "").strip()
            raw_value = row.get("setting_value")
            for slug in CHANGE_TYPE_SLUGS:
                if setting_key == change_fee_setting_key(slug) and raw_value not in (None, ""):
                    try:
                        fees[slug] = float(raw_value)
                    except (TypeError, ValueError):
                        pass
    except Exception:
        pass
    return fees


def admin_system(request):
    if not _is_portal_admin(request):
        messages.error(request, "Admin access required.")
        return redirect("account")

    supabase = get_service_supabase_client()
    if request.method == "POST":
        fee_updates: list[dict[str, str]] = []
        for slug in BUSINESS_TYPE_SLUGS.values():
            amount_raw = (request.POST.get(f"registration_fee_{slug}", "") or "").strip()
            business_type = business_type_from_slug(slug)
            if not business_type:
                continue
            try:
                amount_value = _parse_non_negative_fee(amount_raw)
            except ValueError:
                messages.error(request, f"Registration fee for {business_type} must be a valid non-negative number.")
                return redirect("admin_system")
            fee_updates.append(
                {
                    "setting_key": business_type_setting_key(business_type),
                    "setting_value": str(amount_value),
                    "updated_at": timezone.now().isoformat(),
                }
            )

        # Change-of-details (amendment) fees.
        for slug in CHANGE_TYPE_SLUGS:
            amount_raw = (request.POST.get(f"change_fee_{slug}", "") or "").strip()
            if amount_raw == "":
                continue
            try:
                amount_value = _parse_non_negative_fee(amount_raw)
            except ValueError:
                messages.error(request, f"Change fee for {CHANGE_TYPE_LABELS[slug]} must be a valid non-negative number.")
                return redirect("admin_system")
            fee_updates.append(
                {
                    "setting_key": change_fee_setting_key(slug),
                    "setting_value": str(amount_value),
                    "updated_at": timezone.now().isoformat(),
                }
            )

        annual_fee_raw = (request.POST.get("annual_filing_fee", "") or "").strip()
        if annual_fee_raw:
            try:
                annual_fee_value = _parse_non_negative_fee(annual_fee_raw)
            except ValueError:
                messages.error(request, "Annual filing fee must be a valid non-negative number.")
                return redirect("admin_system")
            fee_updates.append(
                {
                    "setting_key": annual_filing_fee_setting_key(),
                    "setting_value": str(annual_fee_value),
                    "updated_at": timezone.now().isoformat(),
                }
            )

        deadline_value_raw = (request.POST.get("filing_deadline_value", "") or "").strip()
        deadline_unit_raw = (request.POST.get("filing_deadline_unit", "") or "").strip().lower()
        if deadline_value_raw or deadline_unit_raw:
            try:
                deadline_value = int(float(deadline_value_raw))
                if deadline_value <= 0:
                    raise ValueError
            except ValueError:
                messages.error(request, "Filing deadline must be a whole number greater than 0.")
                return redirect("admin_system")
            if deadline_unit_raw not in FILING_DEADLINE_UNITS:
                messages.error(request, "Filing deadline unit must be hours, days, or years.")
                return redirect("admin_system")
            fee_updates.append(
                {
                    "setting_key": "annual_filing_deadline_value",
                    "setting_value": str(deadline_value),
                    "updated_at": timezone.now().isoformat(),
                }
            )
            fee_updates.append(
                {
                    "setting_key": "annual_filing_deadline_unit",
                    "setting_value": deadline_unit_raw,
                    "updated_at": timezone.now().isoformat(),
                }
            )

        if not fee_updates:
            messages.error(request, "No settings were submitted.")
            return redirect("admin_system")

        if not supabase:
            messages.error(request, "Supabase is not configured.")
            return redirect("admin_system")
        try:
            supabase.table("portal_system_settings").upsert(
                fee_updates,
                on_conflict="setting_key",
            ).execute()
            messages.success(request, "Settings updated successfully.")
        except Exception as exc:
            messages.error(request, f"Could not update system settings: {exc}")
        return redirect("admin_system")

    current_fees = load_all_registration_fees(supabase)
    fee_rows = [
        {
            "business_type": business_type,
            "slug": BUSINESS_TYPE_SLUGS[business_type],
            "fee": current_fees[business_type],
        }
        for business_type in BUSINESS_TYPES
    ]
    change_fees = load_change_of_details_fees(supabase)
    change_fee_rows = [
        {"slug": slug, "label": CHANGE_TYPE_LABELS[slug], "fee": change_fees[slug]}
        for slug in CHANGE_TYPE_SLUGS
    ]
    annual_filing_fee = load_annual_filing_fee(supabase)
    filing_deadline_value, filing_deadline_unit = load_annual_filing_deadline(supabase)
    return render(
        request,
        "admin-system.html",
        {
            "fee_rows": fee_rows,
            "change_fee_rows": change_fee_rows,
            "annual_filing_fee": annual_filing_fee,
            "filing_deadline_value": filing_deadline_value,
            "filing_deadline_unit": filing_deadline_unit,
            "filing_deadline_units": FILING_DEADLINE_UNITS,
        },
    )


def _build_payment_rows(supabase):
    """Fetch and normalise all payment records from Supabase."""
    if not supabase:
        return []
    try:
        response = (
            supabase.table("company_application_payments")
            .select("*")
            .order("paid_at", desc=True)
            .execute()
        )
    except Exception:
        return []
    rows = []
    for item in (response.data or []):
        rows.append({
            "company_name": item.get("company_name") or "-",
            "applicant_email": item.get("applicant_email") or "-",
            "amount_paid": item.get("amount_paid") or 0,
            "currency": item.get("currency") or "GHS",
            "payment_reference": item.get("payment_reference") or "-",
            "status": (item.get("payment_status") or "pending").strip().lower(),
            "paid_at": format_datetime(item.get("paid_at")),
        })
    return rows


def _compute_payment_stats(payment_rows):
    SUCCESS_STATUSES = {"paid", "success", "completed", "successful"}
    FAILED_STATUSES  = {"failed", "cancelled", "rejected", "error"}

    total_amount   = sum(float(r["amount_paid"] or 0) for r in payment_rows)
    paid_rows      = [r for r in payment_rows if r["status"] in SUCCESS_STATUSES]
    pending_rows   = [r for r in payment_rows if r["status"] == "pending"]
    failed_rows    = [r for r in payment_rows if r["status"] in FAILED_STATUSES]
    paid_amount    = sum(float(r["amount_paid"] or 0) for r in paid_rows)
    pending_amount = sum(float(r["amount_paid"] or 0) for r in pending_rows)

    currency = payment_rows[0]["currency"] if payment_rows else "GHS"

    currencies = {}
    for r in payment_rows:
        c = r["currency"]
        currencies[c] = currencies.get(c, 0) + float(r["amount_paid"] or 0)

    return {
        "total_records":     len(payment_rows),
        "total_amount":      round(total_amount, 2),
        "paid_count":        len(paid_rows),
        "paid_amount":       round(paid_amount, 2),
        "pending_count":     len(pending_rows),
        "pending_amount":    round(pending_amount, 2),
        "failed_count":      len(failed_rows),
        "unique_companies":  len({r["company_name"] for r in payment_rows if r["company_name"] != "-"}),
        "unique_applicants": len({r["applicant_email"] for r in payment_rows if r["applicant_email"] != "-"}),
        "currency":          currency,
        "currencies":        currencies,
    }


def admin_payments(request):
    if not _is_portal_admin(request):
        messages.error(request, "Admin access required.")
        return redirect("account")

    supabase = get_service_supabase_client()
    payment_rows = _build_payment_rows(supabase)
    if not payment_rows and not supabase:
        messages.warning(request, "Supabase is not configured.")

    stats = _compute_payment_stats(payment_rows)
    return render(request, "admin-payments.html", {
        "payment_rows": payment_rows,
        "stats": stats,
    })


def admin_payments_export_csv(request):
    if not _is_portal_admin(request):
        messages.error(request, "Admin access required.")
        return redirect("account")

    supabase = get_service_supabase_client()
    payment_rows = _build_payment_rows(supabase)

    response = HttpResponse(content_type="text/csv")
    response["Content-Disposition"] = 'attachment; filename="payments_export.csv"'
    writer = csv.writer(response)
    writer.writerow([
        "Company Name", "Applicant Email", "Amount", "Currency",
        "Reference", "Status", "Paid At",
    ])
    for r in payment_rows:
        writer.writerow([
            r["company_name"],
            r["applicant_email"],
            r["amount_paid"],
            r["currency"],
            r["payment_reference"],
            r["status"],
            r["paid_at"] or "",
        ])
    return response


def _is_accounts_unit(request):
    return request.user.is_authenticated and request.session.get("is_accounts_unit")


def _is_it_unit(request):
    return request.user.is_authenticated and request.session.get("is_it_unit")


def _is_approval_agent(request):
    return request.user.is_authenticated and request.session.get("is_approval_agent")


def _load_it_applications(supabase):
    """Return normalized list of all applications for the IT dashboard."""
    if not supabase:
        return []
    try:
        response = (
            supabase.table("company_applications")
            .select("*")
            .order("submitted_at", desc=True)
            .execute()
        )
    except Exception:
        return []
    items = []
    for row in (response.data or []):
        payload = row.get("form_payload", {}) or {}
        status = (row.get("application_status", "pending") or "pending").strip().lower()
        business_type = (
            (row.get("business_type", "") or "").strip()
            or (payload.get("business_type", "") or "").strip()
        )
        if not business_type:
            if payload.get("proprietor_details"):
                business_type = "Sole Proprietorship"
            elif payload.get("partnership_details"):
                business_type = "Partnership"
            elif payload.get("company_details"):
                business_type = "Company Limited by Guarantee"
            else:
                business_type = "-"
        registration_code = (
            (row.get("business_registration_code", "") or "").strip()
            or (payload.get("business_registration_code", "") or "").strip()
            or "-"
        )
        items.append(
            {
                "id": row.get("id"),
                "applicant_email": (row.get("applicant_email", "") or "").strip().lower(),
                "company_name": row.get("company_name", "-") or "-",
                "business_type": business_type,
                "form_label": _form_label_for_business_type(business_type),
                "registration_code": registration_code,
                "status": status,
                "submitted_at": format_datetime(row.get("submitted_at")),
                "reviewed_at": format_datetime(row.get("reviewed_at")),
                "is_approved": status == "approved",
            }
        )
    return items


def it_dashboard(request):
    if not _is_it_unit(request):
        messages.error(request, "IT access required.")
        return redirect("account")
    supabase = get_service_supabase_client()
    applications = _load_it_applications(supabase)
    total_apps = len(applications)
    approved_apps = [app for app in applications if app["is_approved"]]
    pending_apps = [app for app in applications if app["status"] == "pending"]
    review_apps = [app for app in applications if app["status"] == "review"]
    rejected_apps = [app for app in applications if app["status"] == "rejected"]
    stats = {
        "total": total_apps,
        "approved": len(approved_apps),
        "pending": len(pending_apps),
        "review": len(review_apps),
        "rejected": len(rejected_apps),
    }
    recent_approved = approved_apps[:6]
    return render(
        request,
        "it-dashboard.html",
        {
            "stats": stats,
            "recent_approved": recent_approved,
            "active_page": "it_dashboard",
        },
    )


def it_applications(request):
    if not _is_it_unit(request):
        messages.error(request, "IT access required.")
        return redirect("account")
    supabase = get_service_supabase_client()
    applications = [app for app in _load_it_applications(supabase) if app["is_approved"]]
    search_query = (request.GET.get("q", "") or "").strip().lower()
    if search_query:
        applications = [
            app
            for app in applications
            if search_query in (app["company_name"] or "").lower()
            or search_query in (app["applicant_email"] or "").lower()
            or search_query in (app["registration_code"] or "").lower()
        ]
    return render(
        request,
        "it-applications.html",
        {
            "applications": applications,
            "search_query": search_query,
            "active_page": "it_applications",
        },
    )


def it_applications_export_csv(request):
    if not _is_it_unit(request):
        messages.error(request, "IT access required.")
        return redirect("account")
    supabase = get_service_supabase_client()
    applications = [app for app in _load_it_applications(supabase) if app["is_approved"]]
    search_query = (request.GET.get("q", "") or "").strip().lower()
    if search_query:
        applications = [
            app
            for app in applications
            if search_query in (app["company_name"] or "").lower()
            or search_query in (app["applicant_email"] or "").lower()
            or search_query in (app["registration_code"] or "").lower()
        ]
    response = HttpResponse(content_type="text/csv")
    response["Content-Disposition"] = 'attachment; filename="approved_applications.csv"'
    writer = csv.writer(response)
    writer.writerow([
        "Application Code",
        "Company Name",
        "Business Type",
        "Applicant Email",
        "Submitted",
        "Approved On",
    ])
    for app in applications:
        writer.writerow([
            app["registration_code"],
            app["company_name"],
            app["business_type"],
            app["applicant_email"],
            app["submitted_at"] or "",
            app["reviewed_at"] or "",
        ])
    return response


def _parse_date_filter(value: str):
    cleaned = (value or "").strip()
    if not cleaned:
        return None
    return datetime.fromisoformat(cleaned)


def _load_accounts_unit_payment_rows(supabase, *, status_filter: str = "all", from_date: str = "", to_date: str = ""):
    if not supabase:
        return []

    normalized_status = (status_filter or "all").strip().lower()
    from_dt = _parse_date_filter(from_date) if from_date else None
    to_dt = _parse_date_filter(to_date) if to_date else None
    response = supabase.table("company_application_payments").select("*").order("paid_at", desc=True).execute()
    app_response = supabase.table("company_applications").select("applicant_email,company_name,form_payload").execute()
    accounts_meta_by_key = {}
    amendment_by_key = {}
    for app_item in (app_response.data or []):
        app_email = (app_item.get("applicant_email", "") or "").strip().lower()
        app_company = (app_item.get("company_name", "") or "").strip().lower()
        if not app_email or not app_company:
            continue
        payload = app_item.get("form_payload", {}) or {}
        accounts_meta_by_key[(app_email, app_company)] = payload.get("accounts_verification", {}) or {}
        amendment_by_key[(app_email, app_company)] = payload.get("amendment", {}) or {}
    payment_rows = []

    for item in (response.data or []):
        raw_payment_status = (item.get("payment_status", "pending") or "pending").strip().lower()
        paid_statuses = {
            "paid",
            "paid_pending_accounts",
            "paid_verified",
            "paid_approved",
            "paid_rejected",
            "success",
            "successful",
            "completed",
            "complete",
        }
        if raw_payment_status in paid_statuses:
            status = "paid"
        elif raw_payment_status in {"failed", "abandoned", "pending"}:
            status = raw_payment_status
        else:
            status = raw_payment_status or "pending"

        if normalized_status != "all" and status != normalized_status:
            continue

        paid_at_raw = item.get("paid_at")
        paid_dt = None
        if paid_at_raw:
            try:
                paid_dt = datetime.fromisoformat(str(paid_at_raw).replace("Z", "+00:00"))
                if paid_dt.tzinfo is not None:
                    paid_dt = paid_dt.replace(tzinfo=None)
            except Exception:
                paid_dt = None

        if from_dt and (not paid_dt or paid_dt < from_dt):
            continue
        if to_dt and (not paid_dt or paid_dt > to_dt):
            continue

        amount_value = item.get("amount_paid", 0)
        try:
            amount_value = float(amount_value or 0)
        except Exception:
            amount_value = 0.0

        row_email = (item.get("applicant_email", "") or "").strip().lower()
        row_company = (item.get("company_name", "") or "").strip().lower()
        accounts_meta = accounts_meta_by_key.get((row_email, row_company), {})
        amendment_meta = amendment_by_key.get((row_email, row_company), {}) or {}
        payload_accounts_status = (accounts_meta.get("status", "") or "").strip().lower()
        if payload_accounts_status in {"approved", "rejected"}:
            accounts_verification_status = payload_accounts_status
        elif raw_payment_status in {"paid_verified", "paid_approved"}:
            accounts_verification_status = "approved"
        elif raw_payment_status in {"paid_rejected"}:
            accounts_verification_status = "rejected"
        else:
            accounts_verification_status = "pending"

        payment_rows.append(
            {
                "company_name": item.get("company_name", "-"),
                "applicant_email": item.get("applicant_email", "-"),
                "amount_paid": round(amount_value, 2),
                "amount_label": f"{round(amount_value, 2):,.2f}",
                "currency": item.get("currency", "GHS"),
                "payment_reference": item.get("payment_reference", "-"),
                "status": status,
                "status_label": status.title(),
                "paid_at": format_datetime(paid_at_raw),
                "paid_at_raw": paid_at_raw or "",
                "accounts_verification_status": accounts_verification_status,
                "accounts_verified_at": format_datetime(accounts_meta.get("verified_at")),
                "accounts_verified_by": accounts_meta.get("verified_by", "-"),
                "accounts_can_verify": status == "paid"
                and accounts_verification_status == "pending",
                "is_amendment": bool(amendment_meta.get("change_types")),
                "amendment_labels": ", ".join(amendment_meta.get("labels", []) or []),
                "amendment_paid_at": format_datetime(amendment_meta.get("paid_at")),
            }
        )
    return payment_rows


def _load_income_overview(supabase) -> dict:
    """Income broken out by source -- registration, change-of-details, and
    annual filing fees are collected into three separate tables and must
    stay reported separately, never summed into one combined figure (they
    are different revenue streams with different approval pipelines)."""
    empty = {
        "registration_total": 0.0, "registration_count": 0,
        "change_of_details_total": 0.0, "change_of_details_count": 0,
        "annual_filing_total": 0.0, "annual_filing_count": 0,
    }
    if not supabase:
        return empty

    paid_statuses = {
        "paid", "paid_pending_accounts", "paid_verified", "paid_approved",
        "success", "successful", "completed", "complete",
    }

    registration_total = 0.0
    registration_count = 0
    try:
        resp = supabase.table("company_application_payments").select("amount_paid,payment_status").execute()
        for row in resp.data or []:
            status = (row.get("payment_status", "") or "").strip().lower()
            if status in paid_statuses:
                registration_total += float(row.get("amount_paid") or 0)
                registration_count += 1
    except Exception:
        pass

    change_of_details_total = 0.0
    change_of_details_count = 0
    try:
        resp = supabase.table("company_change_detail_requests").select("fee_amount").execute()
        for row in resp.data or []:
            change_of_details_total += float(row.get("fee_amount") or 0)
            change_of_details_count += 1
    except Exception:
        pass

    annual_filing_total = 0.0
    annual_filing_count = 0
    try:
        resp = supabase.table("annual_filings").select("amount_paid,payment_status").execute()
        for row in resp.data or []:
            status = (row.get("payment_status", "") or "").strip().lower()
            if status.startswith("paid"):
                annual_filing_total += float(row.get("amount_paid") or 0)
                annual_filing_count += 1
    except Exception:
        pass

    return {
        "registration_total": round(registration_total, 2),
        "registration_count": registration_count,
        "change_of_details_total": round(change_of_details_total, 2),
        "change_of_details_count": change_of_details_count,
        "annual_filing_total": round(annual_filing_total, 2),
        "annual_filing_count": annual_filing_count,
    }


def accounts_dashboard(request):
    if not _is_accounts_unit(request):
        messages.error(request, "Accounts Unit access required.")
        return redirect("account")

    supabase = get_service_supabase_client()
    payment_rows = []
    income_overview = _load_income_overview(None)
    if supabase:
        try:
            payment_rows = _load_accounts_unit_payment_rows(supabase, status_filter="all")
        except Exception as exc:
            messages.error(request, f"Unable to load accounts dashboard payments: {exc}")
        try:
            income_overview = _load_income_overview(supabase)
        except Exception as exc:
            messages.error(request, f"Unable to load income overview: {exc}")
    else:
        messages.warning(request, "Supabase is not configured.")

    total_count = len(payment_rows)
    success_count = sum(1 for row in payment_rows if row.get("status") == "paid")
    failed_count = sum(1 for row in payment_rows if row.get("status") in {"failed", "abandoned"})
    total_amount = sum(float(row.get("amount_paid", 0) or 0) for row in payment_rows)
    status_counter = Counter(row.get("status", "pending") for row in payment_rows)

    monthly_counter = Counter()
    monthly_amount_counter = Counter()
    for row in payment_rows:
        paid_at_raw = row.get("paid_at_raw", "")
        if not paid_at_raw:
            continue
        try:
            paid_dt = datetime.fromisoformat(str(paid_at_raw).replace("Z", "+00:00"))
        except Exception:
            continue
        month_key = paid_dt.strftime("%Y-%m")
        monthly_counter[month_key] += 1
        monthly_amount_counter[month_key] += float(row.get("amount_paid", 0) or 0)

    latest_month_keys = sorted(monthly_counter.keys())[-8:]
    monthly_rows = [
        {
            "label": datetime.strptime(month_key, "%Y-%m").strftime("%b %Y"),
            "count": monthly_counter.get(month_key, 0),
            "amount": round(monthly_amount_counter.get(month_key, 0), 2),
        }
        for month_key in latest_month_keys
    ]
    context = {
        "recent_rows": payment_rows[:8],
        "metrics": {
            "total_count": total_count,
            "success_count": success_count,
            "failed_count": failed_count,
            "pending_count": sum(1 for row in payment_rows if row.get("status") == "pending"),
            "total_amount": f"{total_amount:,.2f}",
        },
        "status_rows": [
            {"label": "Successful", "count": status_counter.get("paid", 0)},
            {"label": "Failed", "count": status_counter.get("failed", 0)},
            {"label": "Abandoned", "count": status_counter.get("abandoned", 0)},
            {"label": "Pending", "count": status_counter.get("pending", 0)},
        ],
        "monthly_rows": monthly_rows,
        "income_overview": income_overview,
        "income_source_rows": [
            {"label": "Registration Fees", "amount": income_overview["registration_total"]},
            {"label": "Change of Details Fees", "amount": income_overview["change_of_details_total"]},
            {"label": "Annual Filing Fees", "amount": income_overview["annual_filing_total"]},
        ],
    }
    return render(request, "accounts-dashboard.html", context)


def accounts_payments(request):
    if not _is_accounts_unit(request):
        messages.error(request, "Accounts Unit access required.")
        return redirect("account")

    status_filter = (request.GET.get("status", "all") or "all").strip().lower()
    from_date = (request.GET.get("from_date", "") or "").strip()
    to_date = (request.GET.get("to_date", "") or "").strip()
    supabase = get_service_supabase_client()
    payment_rows = []
    if supabase:
        try:
            payment_rows = _load_accounts_unit_payment_rows(
                supabase,
                status_filter=status_filter,
                from_date=from_date,
                to_date=to_date,
            )
        except Exception as exc:
            messages.error(request, f"Unable to load payment ledger: {exc}")
    else:
        messages.warning(request, "Supabase is not configured.")

    context = {
        "payment_rows": payment_rows,
        "filters": {"status": status_filter, "from_date": from_date, "to_date": to_date},
    }
    return render(request, "accounts-payments.html", context)


def accounts_payment_verification_action(request):
    if request.method != "POST":
        return redirect("accounts_payments")
    if not _is_accounts_unit(request):
        messages.error(request, "Accounts Unit access required.")
        return redirect("account")

    applicant_email = (request.POST.get("applicant_email", "") or "").strip().lower()
    company_name = (request.POST.get("company_name", "") or "").strip()
    action_name = (request.POST.get("action_name", "") or "").strip().lower()
    if not applicant_email or not company_name or action_name != "approve":
        messages.error(request, "Invalid accounts verification request.")
        return redirect("accounts_payments")

    verifier_identity = (request.user.email or request.user.username or "accounts-officer").strip().lower()
    supabase = get_service_supabase_client()
    if not supabase:
        messages.error(request, "Supabase is not configured.")
        return redirect("accounts_payments")

    try:
        payment_query = (
            supabase.table("company_application_payments")
            .select("*")
            .eq("applicant_email", applicant_email)
            .eq("company_name", company_name)
            .limit(1)
            .execute()
        )
        payment_row = (payment_query.data or [None])[0]
        if not payment_row:
            messages.error(request, "Payment record not found.")
            return redirect("accounts_payments")

        payment_status = (payment_row.get("payment_status", "pending") or "pending").strip().lower()
        if not payment_status.startswith("paid"):
            messages.error(request, "Only paid transactions can be verified by accounts.")
            return redirect("accounts_payments")

        supabase.table("company_application_payments").update(
            {"payment_status": "paid_verified"}
        ).eq("applicant_email", applicant_email).eq("company_name", company_name).execute()

        app_query = (
            supabase.table("company_applications")
            .select("id,form_payload")
            .eq("applicant_email", applicant_email)
            .eq("company_name", company_name)
            .limit(1)
            .execute()
        )
        app_row = (app_query.data or [None])[0] or {}
        app_id = app_row.get("id")
        existing_payload = app_row.get("form_payload", {}) or {}
        existing_payload["accounts_verification"] = {
            "status": "approved",
            "verified_by": verifier_identity,
            "verified_at": timezone.now().isoformat(),
        }
        if app_id:
            supabase.table("company_applications").update({"form_payload": existing_payload}).eq("id", app_id).execute()

        messages.success(request, f"Payment verified for {company_name}. Application is now available in Admin Applications.")
    except Exception as exc:
        messages.error(request, f"Could not update payment verification: {exc}")
    return redirect("accounts_payments")


def _build_accounts_report_file_name(prefix: str, extension: str):
    timestamp = timezone.now().strftime("%Y%m%d_%H%M%S")
    return f"{prefix}_{timestamp}.{extension}"


def accounts_report_csv(request):
    if not _is_accounts_unit(request):
        messages.error(request, "Accounts Unit access required.")
        return redirect("account")

    status_filter = (request.GET.get("status", "all") or "all").strip().lower()
    from_date = (request.GET.get("from_date", "") or "").strip()
    to_date = (request.GET.get("to_date", "") or "").strip()
    supabase = get_service_supabase_client()
    if not supabase:
        messages.error(request, "Supabase is not configured.")
        return redirect("accounts_dashboard")

    try:
        payment_rows = _load_accounts_unit_payment_rows(
            supabase, status_filter=status_filter, from_date=from_date, to_date=to_date
        )
    except Exception as exc:
        messages.error(request, f"Unable to build CSV report: {exc}")
        return redirect("accounts_dashboard")

    response = HttpResponse(content_type="text/csv; charset=utf-8")
    response["Content-Disposition"] = (
        f'attachment; filename="{_build_accounts_report_file_name("accounts_unit_payments_report", "csv")}"'
    )
    response.write("\ufeff")
    writer = csv.writer(response)
    total_amount = round(sum(float(row.get("amount_paid", 0) or 0) for row in payment_rows), 2)
    writer.writerow(["Business Registration Portal - Accounts Unit Payment Report"])
    writer.writerow(["Generated At", timezone.now().strftime("%d %b %Y, %I:%M %p")])
    writer.writerow(["Status Filter", status_filter.title()])
    writer.writerow(["From Date", from_date or "-"])
    writer.writerow(["To Date", to_date or "-"])
    writer.writerow(["Total Records", len(payment_rows)])
    writer.writerow(["Grand Total Amount (GHS)", f"{total_amount:,.2f}"])
    writer.writerow([])
    writer.writerow(["Company", "Applicant Email", "Amount", "Currency", "Reference", "Status", "Paid At"])
    for row in payment_rows:
        writer.writerow(
            [
                row.get("company_name", "-"),
                row.get("applicant_email", "-"),
                row.get("amount_label", "0.00"),
                row.get("currency", "GHS"),
                row.get("payment_reference", "-"),
                row.get("status_label", "Pending"),
                row.get("paid_at", "-"),
            ]
        )
    writer.writerow([])
    writer.writerow(["GRAND TOTAL (GHS)", f"{total_amount:,.2f}"])
    return response


def accounts_report_pdf(request):
    if not _is_accounts_unit(request):
        messages.error(request, "Accounts Unit access required.")
        return redirect("account")

    status_filter = (request.GET.get("status", "all") or "all").strip().lower()
    from_date = (request.GET.get("from_date", "") or "").strip()
    to_date = (request.GET.get("to_date", "") or "").strip()
    supabase = get_service_supabase_client()
    if not supabase:
        messages.error(request, "Supabase is not configured.")
        return redirect("accounts_dashboard")

    try:
        payment_rows = _load_accounts_unit_payment_rows(
            supabase, status_filter=status_filter, from_date=from_date, to_date=to_date
        )
    except Exception as exc:
        messages.error(request, f"Unable to build PDF report: {exc}")
        return redirect("accounts_dashboard")

    buffer = BytesIO()
    pdf = canvas.Canvas(buffer, pagesize=A4)
    width, height = A4
    margin_left = 14 * mm
    margin_top = height - 14 * mm
    row_height = 7 * mm
    y = margin_top
    total_amount = round(sum(float(row.get("amount_paid", 0) or 0) for row in payment_rows), 2)

    def draw_header():
        nonlocal y
        pdf.setFillColor(colors.HexColor("#1f3f66"))
        pdf.setFont("Helvetica-Bold", 13)
        pdf.drawString(margin_left, y, "Business Registration Portal")
        y -= 6 * mm
        pdf.setFont("Helvetica-Bold", 11)
        pdf.drawString(margin_left, y, "Accounts Unit Payment Report")
        y -= 6 * mm
        pdf.setFillColor(colors.black)
        pdf.setFont("Helvetica", 9)
        pdf.drawString(margin_left, y, f"Generated At: {timezone.now().strftime('%d %b %Y, %I:%M %p')}")
        y -= 5 * mm
        pdf.drawString(margin_left, y, f"Status Filter: {status_filter.title()}  |  From: {from_date or '-'}  |  To: {to_date or '-'}")
        y -= 5 * mm
        pdf.drawString(margin_left, y, f"Total Records: {len(payment_rows)}  |  Grand Total Amount (GHS): {total_amount:,.2f}")
        y -= 8 * mm
        pdf.setFillColor(colors.HexColor("#eaf1fb"))
        pdf.rect(margin_left, y - 5 * mm, width - (2 * margin_left), 6 * mm, stroke=0, fill=1)
        pdf.setFillColor(colors.HexColor("#18324f"))
        pdf.setFont("Helvetica-Bold", 8.5)
        pdf.drawString(margin_left + 2, y - 1.4 * mm, "Company")
        pdf.drawString(margin_left + 46 * mm, y - 1.4 * mm, "Email")
        pdf.drawString(margin_left + 95 * mm, y - 1.4 * mm, "Amount")
        pdf.drawString(margin_left + 116 * mm, y - 1.4 * mm, "Status")
        pdf.drawString(margin_left + 137 * mm, y - 1.4 * mm, "Paid At")
        y -= 7 * mm

    draw_header()
    pdf.setFont("Helvetica", 8)
    pdf.setFillColor(colors.black)

    for row in payment_rows:
        if y < 20 * mm:
            pdf.showPage()
            y = margin_top
            draw_header()
            pdf.setFont("Helvetica", 8)
            pdf.setFillColor(colors.black)
        pdf.drawString(margin_left + 2, y, str(row.get("company_name", "-"))[:28])
        pdf.drawString(margin_left + 46 * mm, y, str(row.get("applicant_email", "-"))[:36])
        pdf.drawRightString(margin_left + 114 * mm, y, f"{row.get('currency', 'GHS')} {row.get('amount_label', '0.00')}")
        pdf.drawString(margin_left + 116 * mm, y, str(row.get("status_label", "Pending"))[:12])
        pdf.drawString(margin_left + 137 * mm, y, str(row.get("paid_at", "-"))[:26])
        y -= row_height

    if not payment_rows:
        pdf.setFont("Helvetica-Oblique", 9)
        pdf.drawString(margin_left + 2, y, "No payment records found for selected filter.")
    else:
        if y < 20 * mm:
            pdf.showPage()
            y = margin_top
            pdf.setFillColor(colors.black)
        y -= 2 * mm
        pdf.setFont("Helvetica-Bold", 10)
        pdf.drawString(margin_left + 2, y, f"GRAND TOTAL AMOUNT (GHS): {total_amount:,.2f}")

    pdf.showPage()
    pdf.save()
    pdf_content = buffer.getvalue()
    buffer.close()
    response = HttpResponse(pdf_content, content_type="application/pdf")
    response["Content-Disposition"] = (
        f'attachment; filename="{_build_accounts_report_file_name("accounts_unit_payments_report", "pdf")}"'
    )
    return response


def _simple_stem(token: str) -> str:
    """Light, fast stemmer suitable for this domain (no NLTK dependency)."""
    if not token or len(token) <= 3:
        return token
    for suffix in ("ization", "ational", "iveness", "fulness", "ousness"):
        if token.endswith(suffix) and len(token) > len(suffix) + 2:
            return token[: -len(suffix)]
    for suffix in ("ies",):
        if token.endswith(suffix) and len(token) > 4:
            return token[:-3] + "y"
    for suffix in ("ing", "ings"):
        if token.endswith(suffix) and len(token) > len(suffix) + 2:
            base = token[: -len(suffix)]
            if len(base) >= 3 and base[-1] == base[-2]:
                base = base[:-1]
            return base
    for suffix in ("edly", "ed"):
        if token.endswith(suffix) and len(token) > len(suffix) + 2:
            return token[: -len(suffix)]
    for suffix in ("ly", "ness", "ment", "tion", "sion", "able", "ible"):
        if token.endswith(suffix) and len(token) > len(suffix) + 2:
            return token[: -len(suffix)]
    if token.endswith("s") and not token.endswith(("ss", "us", "is", "os")) and len(token) > 3:
        return token[:-1]
    return token


_BOT_TOKEN_RE = re.compile(r"[a-z0-9]+")


def _tokenize_raw(text: str):
    if not text:
        return []
    return _BOT_TOKEN_RE.findall(text.lower())


def _tokenize_for_bot(text: str):
    """Primary tokenizer: lowercase, stopword-removed, stemmed tokens."""
    tokens = _tokenize_raw(text)
    return [_simple_stem(t) for t in tokens if len(t) > 1 and t not in BOT_STOPWORDS]


def _expand_with_synonyms(tokens):
    """Append canonical synonym-group markers to boost matching across synonyms."""
    expanded = list(tokens)
    seen_groups = set()
    for tok in tokens:
        gid = BOT_SYNONYM_LOOKUP.get(tok)
        if gid is None:
            gid = BOT_SYNONYM_LOOKUP.get(_simple_stem(tok))
        if gid is not None and gid not in seen_groups:
            seen_groups.add(gid)
            expanded.append(f"__syn{gid}")
    return expanded


def _build_bigrams(tokens):
    """Return a set of 2-gram phrases from already-cleaned tokens."""
    if len(tokens) < 2:
        return set()
    return {f"{tokens[i]}_{tokens[i + 1]}" for i in range(len(tokens) - 1)}


def _is_in_portal_scope(tokens):
    """Return True if the tokenised question overlaps the portal domain vocabulary.

    Weak-scope tokens (country names, bare question words) only contribute if
    at least one other portal token is also present, preventing bare name/geo
    questions from slipping through the scope guard.
    """
    if not tokens:
        return False
    strong_hit = False
    weak_hit = False
    for tok in tokens:
        if tok in BOT_PORTAL_SCOPE:
            strong_hit = True
            break
        if tok in BOT_WEAK_SCOPE:
            weak_hit = True
            continue
        gid = BOT_SYNONYM_LOOKUP.get(tok)
        if gid is not None:
            strong_hit = True
            break
    if strong_hit:
        return True
    # Weak tokens alone are not enough unless there are at least 2 different weak hits
    weak_tokens = [t for t in tokens if t in BOT_WEAK_SCOPE]
    return len(weak_tokens) >= 2


def _bot_phrase_hit(compact: str, words: set, phrases) -> bool:
    """True if any trigger phrase matches. Multi-word phrases (e.g. "good
    morning") are matched as substrings of the full text; single words
    (e.g. "hi", "ty", "help") are matched as whole tokens only — a naive
    substring check on the raw string would false-positive on "ty" inside
    "activity"/"penalty"/"liability" or "hi" inside "this"/"which", silently
    hijacking real questions into the canned greeting/thanks/contact reply."""
    for p in phrases:
        if " " in p:
            if p in compact:
                return True
        elif p in words:
            return True
    return False


def _detect_bot_intent(question: str):
    q = (question or "").strip().lower()
    if not q:
        return None
    compact = re.sub(r"[^a-z0-9\s'?]", " ", q).strip()
    words = set(compact.split())
    word_count = len(compact.split())

    # Greetings (short messages only)
    if _bot_phrase_hit(compact, words, BOT_GREETINGS) and word_count <= 6:
        return "greeting"
    # Thanks
    if _bot_phrase_hit(compact, words, BOT_THANKS):
        return "thanks"
    # Explicit contact request (short)
    if _bot_phrase_hit(compact, words, BOT_CONTACT_INTENTS) and word_count <= 8:
        return "contact"
    # Personal questions about the user or the bot.
    # Same veto as the trivia matcher below: if the message carries
    # registration/portal vocabulary it is a real question, whatever phrasing
    # it happens to share with a personal one ("what is my application
    # status?", "where do I register?").
    if _BOT_PERSONAL_RE.search(compact) and not _BOT_ON_TOPIC_RE.search(compact):
        return "personal"
    # General trivia / geo / celebrity questions.
    # Guarded: the trivia pattern matches sector words like "food", "music",
    # "film" and "sports", which are also perfectly good things to run a
    # business in ("can I register a food business?"). If the message carries
    # any registration/portal vocabulary it is a real question, so let the
    # retrieval pipeline answer it instead of refusing.
    if _BOT_GEO_TRIVIA_RE.search(compact) and not _BOT_ON_TOPIC_RE.search(compact):
        return "offtopic"
    return None


def _split_into_sentences(text: str):
    if not text:
        return []
    parts = re.split(r"(?<=[.!?])\s+(?=[A-Z0-9])|\n+", text.strip())
    return [p.strip() for p in parts if p and p.strip()]


def _best_snippet(content: str, query_tokens_set, stem_to_original_query):
    """Pick the most relevant sentence(s) from content for a given query."""
    sentences = _split_into_sentences(content)
    if not sentences:
        return content.strip()
    if len(sentences) == 1:
        return sentences[0]

    scored_sentences = []
    for sentence in sentences:
        s_tokens_raw = _tokenize_raw(sentence)
        s_stems = {_simple_stem(t) for t in s_tokens_raw if t not in BOT_STOPWORDS}
        overlap = len(s_stems & query_tokens_set)
        if overlap == 0:
            continue
        exact_hits = sum(1 for t in stem_to_original_query if t in sentence.lower())
        scored_sentences.append((overlap * 2 + exact_hits, sentence))

    if not scored_sentences:
        return sentences[0] + (" " + sentences[1] if len(sentences) > 1 else "")

    scored_sentences.sort(key=lambda x: x[0], reverse=True)
    top = scored_sentences[:2]
    ordered = sorted(top, key=lambda x: sentences.index(x[1]))
    return " ".join(s for _, s in ordered)


def _prepare_entry_index(entries):
    """Pre-tokenize every entry once and compute IDF over the corpus."""
    prepared = []
    df = Counter()
    for entry in entries:
        title = (entry.get("title") or "").strip()
        tags = (entry.get("tags") or "").strip()
        content = (entry.get("content") or "").strip()
        if not content:
            continue

        title_tokens = _tokenize_for_bot(title)
        tag_tokens = _tokenize_for_bot(tags)
        content_tokens = _tokenize_for_bot(content)

        all_tokens = title_tokens + tag_tokens + content_tokens
        all_tokens_expanded = _expand_with_synonyms(all_tokens)

        title_set = set(title_tokens) | set(_expand_with_synonyms(title_tokens))
        tag_set = set(tag_tokens) | set(_expand_with_synonyms(tag_tokens))
        content_set = set(all_tokens_expanded)
        content_counter = Counter(all_tokens_expanded)
        bigrams = _build_bigrams(all_tokens)

        for token in content_set:
            df[token] += 1

        prepared.append(
            {
                "id": entry.get("id"),
                "title": title or "Knowledge entry",
                "content": content,
                "title_set": title_set,
                "tag_set": tag_set,
                "content_set": content_set,
                "content_counter": content_counter,
                "bigrams": bigrams,
                "length": max(len(all_tokens), 1),
            }
        )

    corpus_size = max(len(prepared), 1)
    idf = {tok: math.log(1 + corpus_size / (1 + freq)) + 1.0 for tok, freq in df.items()}
    return prepared, idf, corpus_size


def _score_bot_knowledge(question: str, entries):
    """Smart BM25-ish scoring with synonyms, bigrams, and IDF."""
    if not entries:
        return []

    q_raw_tokens = _tokenize_for_bot(question)
    if not q_raw_tokens:
        return []

    q_expanded = _expand_with_synonyms(q_raw_tokens)
    q_bigrams = _build_bigrams(q_raw_tokens)
    q_set = set(q_expanded)
    q_counter = Counter(q_expanded)

    prepared, idf, corpus_size = _prepare_entry_index(entries)
    if not prepared:
        return []

    avg_len = sum(e["length"] for e in prepared) / max(len(prepared), 1)

    scored = []
    for entry in prepared:
        title_hits = q_set & entry["title_set"]
        tag_hits = q_set & entry["tag_set"]
        content_hits = q_set & entry["content_set"]
        bigram_hits = q_bigrams & entry["bigrams"]

        if not (title_hits or tag_hits or content_hits or bigram_hits):
            continue

        title_score = sum(idf.get(tok, 1.0) for tok in title_hits) * 2.5
        tag_score = sum(idf.get(tok, 1.0) for tok in tag_hits) * 2.0

        k1 = 1.5
        b = 0.75
        content_score = 0.0
        for tok in content_hits:
            tf = entry["content_counter"].get(tok, 0)
            if not tf:
                continue
            numerator = tf * (k1 + 1)
            denom = tf + k1 * (1 - b + b * entry["length"] / max(avg_len, 1))
            content_score += idf.get(tok, 1.0) * (numerator / max(denom, 0.0001))

        phrase_score = len(bigram_hits) * 3.0
        coverage = len(content_hits | title_hits | tag_hits) / max(len(q_set), 1)
        coverage_score = coverage * 2.5

        total = title_score + tag_score + content_score + phrase_score + coverage_score

        exact_phrase_bonus = 0.0
        if len(q_raw_tokens) >= 2:
            joined = " ".join(q_raw_tokens)
            if joined and joined in " ".join(_tokenize_for_bot(entry["content"] + " " + entry["title"])):
                exact_phrase_bonus = 4.0
        total += exact_phrase_bonus

        scored.append(
            {
                "id": entry["id"],
                "title": entry["title"],
                "content": entry["content"],
                "score": round(total, 3),
                "coverage": round(coverage, 3),
                "title_hits": sorted(title_hits),
                "content_hits": sorted(content_hits),
                "bigram_hits": sorted(bigram_hits),
            }
        )

    scored.sort(key=lambda item: item["score"], reverse=True)
    return scored


def _search_similar_knowledge(question: str, knowledge_base: list):
    """
    Practical retrieval scoring using:
    - title matches (+3)
    - tags matches (+2)
    - content matches (+1)
    Returns sorted items with best score first.
    """
    question = (question or "").lower().strip()
    if not question:
        return []

    best_score = 0
    best_item = None

    for item in knowledge_base or []:
        title = str(item.get("title", "") or "")
        tags = str(item.get("tags", "") or "")
        content = str(item.get("content", "") or "")
        if not content:
            continue

        score = 0

        # Strong title match
        if title.lower() and title.lower() in question:
            score += 10

        # Tag match
        for tag in tags.split(","):
            cleaned = tag.strip().lower()
            if cleaned and cleaned in question:
                score += 3

        # Content match
        content_l = content.lower()
        for word in question.split():
            if word in content_l:
                score += 1

        if score > best_score:
            best_score = score
            clone = dict(item)
            clone["_simple_score"] = score
            best_item = clone

    return [best_item] if best_item else []


_support_email_cached: str = ""
_support_email_cached_ts: float = 0.0
_support_email_cached_lock = threading.Lock()


def _load_support_email(supabase):
    global _support_email_cached, _support_email_cached_ts
    now = time.monotonic()
    with _support_email_cached_lock:
        if _support_email_cached and (now - _support_email_cached_ts) < 3600:
            return _support_email_cached
    if not supabase:
        return _support_email_cached or DEFAULT_SUPPORT_EMAIL
    try:
        response = (
            supabase.table("portal_system_settings")
            .select("setting_value")
            .eq("setting_key", "support_email")
            .limit(1)
            .execute()
        )
        row = (response.data or [None])[0]
        if row and row.get("setting_value"):
            email = str(row.get("setting_value")).strip()
            with _support_email_cached_lock:
                _support_email_cached = email
                _support_email_cached_ts = now
            return email
    except Exception:
        pass
    return _support_email_cached or DEFAULT_SUPPORT_EMAIL


def _background_refresh_knowledge(supabase) -> None:
    """Fetch Supabase entries + re-ingest if changed. Always runs off the request thread."""
    global _knowledge_cache_entries, _knowledge_cache_hash, _knowledge_cache_ts
    try:
        entries = _load_bot_knowledge(supabase)
        if not entries:
            return
        new_hash = hashlib.md5(
            json.dumps(
                [(e.get("id"), e.get("updated_at")) for e in entries],
                sort_keys=True,
            ).encode()
        ).hexdigest()
        with _knowledge_cache_lock:
            changed = new_hash != _knowledge_cache_hash
            _knowledge_cache_entries = entries
            _knowledge_cache_hash = new_hash
            _knowledge_cache_ts = time.monotonic()
        if changed:
            try:
                from chatbot import rag as _rag
                _rag.ingest_knowledge_entries(entries)
            except Exception:
                pass
    except Exception:
        pass


def _load_bot_knowledge(supabase):
    if not supabase:
        return []
    try:
        response = (
            supabase.table("portal_bot_knowledge")
            .select("*")
            .eq("is_active", True)
            .order("updated_at", desc=True)
            .limit(500)
            .execute()
        )
        return response.data or []
    except Exception:
        return []


# Knowledge entry cache — avoids re-fetching Supabase and re-ingesting on every request.
_knowledge_cache_lock = threading.Lock()
_knowledge_cache_entries: list = []
_knowledge_cache_hash: str = ""
_knowledge_cache_ts: float = 0.0
_KNOWLEDGE_CACHE_TTL = 300  # seconds


def _get_knowledge_with_change_flag(supabase):
    """Return (entries, changed). Fetches from Supabase at most once per TTL window.
    'changed' is True only when entries differ from the previous fetch, so the
    caller can skip re-ingestion when the knowledge base hasn't changed."""
    global _knowledge_cache_entries, _knowledge_cache_hash, _knowledge_cache_ts
    now = time.monotonic()
    with _knowledge_cache_lock:
        if now - _knowledge_cache_ts < _KNOWLEDGE_CACHE_TTL:
            return _knowledge_cache_entries, False

    entries = _load_bot_knowledge(supabase)
    new_hash = hashlib.md5(
        json.dumps(
            [(e.get("id"), e.get("updated_at")) for e in entries],
            sort_keys=True,
        ).encode()
    ).hexdigest()

    with _knowledge_cache_lock:
        changed = new_hash != _knowledge_cache_hash
        _knowledge_cache_entries = entries
        _knowledge_cache_hash = new_hash
        _knowledge_cache_ts = now

    return entries, changed


_BOT_FROM_QUESTION_RE = re.compile(r"^\s*(where\s+is|where'?s)\s+([a-z][a-z\s'.-]{1,60})\s+from\s*\??\s*$", re.I)
_BOT_FROM_FACT_RE = re.compile(r"\b([A-Z][a-z]+(?:\s+[A-Z][a-z]+)*)\s+(?:is|was)\s+from\s+([A-Z][A-Za-z\s'.-]{1,80})\b")


def _extract_known_people_from_entries(entries):
    known = {}
    for entry in entries or []:
        text = f"{entry.get('title') or ''}. {entry.get('content') or ''}".strip()
        for match in _BOT_FROM_FACT_RE.finditer(text):
            person = (match.group(1) or "").strip()
            place = (match.group(2) or "").strip().rstrip(".,;:")
            if person and place and person.lower() not in known:
                known[person.lower()] = {"person": person, "place": place}
    return known


def _maybe_answer_where_from_question(question_text, entries):
    """
    Handle direct factual pattern questions like:
    - "where is clinton from"
    If exact person exists in trained facts, answer directly.
    If not, return a helpful hint about known people in training.
    """
    q_match = _BOT_FROM_QUESTION_RE.match(question_text or "")
    if not q_match:
        return None
    asked_person = (q_match.group(2) or "").strip().rstrip("?.!,;:")
    if not asked_person:
        return None

    known = _extract_known_people_from_entries(entries)
    if not known:
        return {
            "answer": "I do not have any trained \"X is from Y\" facts yet. Add entries in that format and I can answer directly.",
            "fallback": True,
            "score": 0.0,
            "matches": [],
        }

    exact = known.get(asked_person.lower())
    if exact:
        return {
            "answer": f"{exact['person']} is from {exact['place']}.",
            "fallback": False,
            "score": 20.0,
            "matches": [],
        }

    # No exact match: show a concrete trained fact instead of a generic fallback.
    examples = list(known.values())[:3]
    examples_text = "; ".join(f"{item['person']} is from {item['place']}" for item in examples)
    return {
        "answer": (
            f"I do not have '{asked_person}' in my trained facts yet. "
            f"Current related facts: {examples_text}. "
            f"Add a training entry for {asked_person} and I will answer it directly next time."
        ),
        "fallback": True,
        "score": 0.0,
        "matches": [],
    }


_BOT_CAPABILITY_HINT = (
    "I can help with: company registration steps, required documents, fees & payment, "
    "application tracking, account login, directors & secretary requirements, Ghana regions & districts, "
    "draft saving, notifications, or anything else about this portal."
)


def _is_yes_no_question(question_text: str) -> bool:
    q = (question_text or "").strip().lower()
    if not q:
        return False
    starters = (
        "is ",
        "are ",
        "was ",
        "were ",
        "do ",
        "does ",
        "did ",
        "can ",
        "could ",
        "should ",
        "would ",
        "will ",
        "has ",
        "have ",
        "had ",
    )
    return q.startswith(starters)


def _direct_yes_no_answer(question_text: str, context_text: str):
    q = (question_text or "").strip().lower()
    ctx = (context_text or "").strip().lower()
    if not q or not ctx or not _is_yes_no_question(q):
        return None

    # Quick demo boost (requested): animal + noun.
    if "animal" in q and "noun" in q and "noun" in ctx and "animal" in ctx:
        return "Yes, an animal is a noun because it names a living thing."

    q_tokens = [t for t in _tokenize_for_bot(q) if len(t) > 2]
    if not q_tokens:
        return None

    overlaps = sum(1 for tok in q_tokens if tok in ctx)
    if overlaps >= 2:
        return "Yes. Based on the provided context, this is correct."
    return "No. Based on the provided context, this is not supported."


def _compose_bot_answer(question: str, supabase, history=None):
    """Return a grounded answer to a user question.

    Strategy:
      1. Handle conversational intents (greeting / thanks / contact / personal)
         locally for instant responses.
      2. Otherwise hand the question to the Gemini RAG engine
         (chatbot.rag.answer_question) which embeds the Supabase knowledge
         entries and asks Gemini for a grounded answer.
      3. If Gemini is not configured or errors, fall back to the legacy
         keyword-based retrieval so the portal never goes silent.
    """
    global _knowledge_cache_ts
    question_text = (question or "").strip()
    support_email = _load_support_email(supabase)

    def _result(answer, *, fallback=False, score=0.0, matches=None):
        return {
            "ok": True,
            "answer": answer,
            "is_fallback": fallback,
            "matches": matches or [],
            "support_email": support_email,
            "score": score,
        }

    if not question_text:
        return _result(
            f"Please type your question about the portal. {_BOT_CAPABILITY_HINT}",
            fallback=True,
        )

    # ── Fast intent pass ──────────────────────────────────────────────────────
    intent = _detect_bot_intent(question_text)

    if intent == "greeting":
        return _result(
            "Hello! I'm the Business Registration Portal assistant.\n"
            + _BOT_CAPABILITY_HINT,
            score=10.0,
        )
    if intent == "thanks":
        return _result(
            "You're welcome! If you have more questions about registration, documents, payment, or your application, just ask.",
            score=10.0,
        )
    if intent == "contact":
        return _result(
            f"You can reach our support team at {support_email}. "
            "Feel free to describe your issue here too — I'll do my best to help right away.",
            score=10.0,
        )
    if intent == "personal":
        return _result(
            "I'm a portal assistant — I don't have access to personal details. "
            "To view your account information, please check your profile or dashboard. "
            f"{_BOT_CAPABILITY_HINT}",
            score=10.0,
        )
    if intent == "offtopic":
        # Detected but previously unhandled, so trivia fell through to the LLM
        # and spent a request only to answer "not in my knowledge". Saying so
        # directly is instant and costs no quota.
        return _result(
            "That's outside what I can help with — I only cover business "
            f"registration in Ghana. {_BOT_CAPABILITY_HINT}",
            fallback=True,
            score=10.0,
        )

    # ── Primary: Gemini-powered RAG ─────────────────────────────────────────
    # Use cached Supabase entries immediately — never block the request thread
    # on a Supabase fetch or a Gemini re-ingestion.  When the TTL expires, a
    # fire-and-forget background thread refreshes the knowledge index.
    with _knowledge_cache_lock:
        entries = list(_knowledge_cache_entries)
        cache_age = time.monotonic() - _knowledge_cache_ts

    if supabase and cache_age >= _KNOWLEDGE_CACHE_TTL:
        # Optimistically bump timestamp to prevent a thundering herd.
        with _knowledge_cache_lock:
            _knowledge_cache_ts = time.monotonic()
        threading.Thread(
            target=_background_refresh_knowledge,
            args=(supabase,),
            daemon=True,
            name="kb-refresh",
        ).start()

    try:
        from chatbot import rag as _gemini_rag  # local import so startup stays light
    except Exception:
        _gemini_rag = None

    # Either provider is enough: Groq generates, Gemini embeds. With only Groq
    # the RAG path still answers from keyword retrieval, which beats dropping
    # to the legacy matcher below.
    _rag_available = False
    if _gemini_rag is not None:
        try:
            _rag_available = (
                _gemini_rag.is_configured() or _gemini_rag._get_groq_client() is not None
            )
        except Exception:
            _rag_available = False

    if _rag_available:
        try:
            gemini_result = _gemini_rag.answer_question(
                question_text,
                knowledge_entries=None,  # always use cached vector index — never block
                support_email=support_email,
                top_k=6,
                history=history,
            )
            if gemini_result.get("ok"):
                return _result(
                    gemini_result.get("answer") or "",
                    fallback=bool(gemini_result.get("is_fallback")),
                    score=float(gemini_result.get("score") or 0.0),
                    matches=list(gemini_result.get("matches") or []),
                )
        except Exception:
            # Fall through to legacy retrieval below.
            pass

    # Category-aware scrubbing for the legacy path so that when Gemini is
    # down/quota-exhausted, we still don't leak off-topic content (e.g.
    # "sole proprietor" question hitting a "sole or last survivor" chunk).
    _query_cat = None
    _scrub_terms: tuple = ()
    try:
        if _gemini_rag is not None:
            _query_cat = _gemini_rag._infer_query_category(question_text)
            _scrub_terms = _gemini_rag._CATEGORY_EXCLUDE.get(_query_cat or "", ()) or ()
    except Exception:
        _query_cat = None
        _scrub_terms = ()

    def _entry_is_off_topic(entry) -> bool:
        """True if the entry clearly belongs to an off-topic category.

        Two conditions trigger off-topic:
        1. The entry has a SPECIFIC category different from the query's
           (e.g. query is 'registration' but entry is 'shareholder_rights').
        2. OR the entry contains any off-topic "poison" term for this query.
        Entries tagged 'general' or untagged get the benefit of the doubt
        and are only dropped via rule 2.
        """
        if not _query_cat:
            return False
        try:
            title = str(entry.get("title") or "").lower()
            tags = str(entry.get("tags") or "").lower()
            body = str(entry.get("content") or "").lower()
        except Exception:
            return False
        try:
            entry_cat = (str(entry.get("category") or "").strip().lower()
                         or _gemini_rag._infer_category(title, tags, body))
        except Exception:
            entry_cat = ""

        # Rule 1: specific category mismatch → off-topic.
        if entry_cat and entry_cat != "general" and entry_cat != _query_cat:
            return True

        # Rule 2: poison-term check against title + tags + body.
        if _scrub_terms:
            combined = f"{title} {tags} {body}"
            if any(term in combined for term in _scrub_terms):
                return True

        return False

    # ── Legacy fallback: keyword/TF-IDF over Supabase knowledge ─────────────
    q_tokens = _tokenize_for_bot(question_text)
    if not q_tokens:
        return _result(
            f"Could you add a bit more detail? {_BOT_CAPABILITY_HINT}",
            fallback=True,
        )

    direct_fact = _maybe_answer_where_from_question(question_text, entries)
    if direct_fact:
        return _result(
            direct_fact["answer"],
            fallback=direct_fact["fallback"],
            score=direct_fact["score"],
            matches=direct_fact["matches"],
        )

    simple_results = _search_similar_knowledge(question_text, entries) or []

    # Apply category scrub to the legacy results too.
    if _query_cat:
        simple_results = [e for e in simple_results if not _entry_is_off_topic(e)]

    if not simple_results:
        topic_label = (_query_cat or "that topic").replace("_", " ")
        return _result(
            f"I couldn't find anything about {topic_label} in my trained knowledge. "
            f"For help, please contact {support_email}.",
            fallback=True,
            score=0.0,
            matches=[],
        )

    best = simple_results[0]
    context = str(best.get("content", "") or "").strip()
    if not context:
        return _result(
            "I don't know based on the current context.",
            fallback=True,
            score=float(best.get("_simple_score", 0)),
            matches=[str(best.get("id"))] if best.get("id") else [],
        )

    q_stems_set = set(_expand_with_synonyms(q_tokens))
    original_query_raw = [t for t in _tokenize_raw(question_text) if t not in BOT_STOPWORDS]
    primary_snippet = _best_snippet(context, q_stems_set, original_query_raw)

    direct_yes_no = _direct_yes_no_answer(question_text, context)
    if direct_yes_no:
        if primary_snippet and primary_snippet.lower() not in direct_yes_no.lower():
            answer = f"{direct_yes_no} {primary_snippet}".strip()
        else:
            answer = direct_yes_no.strip()
        return _result(
            answer,
            score=float(best.get("_simple_score", 0)),
            matches=[str(best.get("id"))] if best.get("id") else [],
        )

    lower_q = question_text.lower()
    if lower_q.startswith(("how ", "how's ", "how do", "how can", "how to")):
        prefix = "Here's how: "
    elif lower_q.startswith(("when ",)):
        prefix = "Timing: "
    elif lower_q.startswith(("why ",)):
        prefix = "Reason: "
    else:
        prefix = ""

    if not primary_snippet or len(primary_snippet.strip()) < 8:
        return _result(
            "I don't know based on the current context.",
            fallback=True,
            score=float(best.get("_simple_score", 0)),
            matches=[str(best.get("id"))] if best.get("id") else [],
        )

    answer = f"{prefix}{primary_snippet}".strip()
    if len(answer) > 2400:
        answer = answer[:2380].rstrip() + "..."

    return _result(
        answer,
        score=float(best.get("_simple_score", 0)),
        matches=[str(best.get("id"))] if best.get("id") else [],
    )


def _log_bot_interaction(supabase, *, asker_email, question, result):
    if not supabase:
        return
    try:
        supabase.table("portal_bot_chat_logs").insert(
            {
                "asker_email": asker_email or None,
                "question": question[:2000],
                "answer": (result.get("answer") or "")[:4000],
                "matched_entry_ids": result.get("matches") or [],
                "score": float(result.get("score") or 0.0),
                "is_fallback": bool(result.get("is_fallback")),
            }
        ).execute()
    except Exception:
        pass


def admin_bot_training(request):
    if not _is_portal_admin(request):
        messages.error(request, "Admin access required.")
        return redirect("account")

    supabase = get_service_supabase_client()
    if request.method == "POST":
        if not supabase:
            messages.error(request, "Supabase is not configured.")
            return redirect("admin_bot_training")

        action_name = (request.POST.get("action_name", "") or "").strip().lower()

        if action_name == "delete":
            entry_id = (request.POST.get("entry_id", "") or "").strip()
            if entry_id:
                try:
                    supabase.table("portal_bot_knowledge").delete().eq("id", entry_id).execute()
                    messages.success(request, "Knowledge entry deleted.")
                except Exception as exc:
                    messages.error(request, f"Could not delete entry: {exc}")
            return redirect("admin_bot_training")

        if action_name == "toggle":
            entry_id = (request.POST.get("entry_id", "") or "").strip()
            is_active = (request.POST.get("is_active", "false") or "false").strip().lower() == "true"
            if entry_id:
                try:
                    supabase.table("portal_bot_knowledge").update(
                        {"is_active": is_active, "updated_at": timezone.now().isoformat()}
                    ).eq("id", entry_id).execute()
                    messages.success(request, "Entry status updated.")
                except Exception as exc:
                    messages.error(request, f"Could not update entry: {exc}")
            return redirect("admin_bot_training")

        if action_name == "update_support_email":
            new_support = (request.POST.get("support_email", "") or "").strip()
            if not new_support or "@" not in new_support:
                messages.error(request, "Please provide a valid support email address.")
                return redirect("admin_bot_training")
            try:
                supabase.table("portal_system_settings").upsert(
                    {
                        "setting_key": "support_email",
                        "setting_value": new_support,
                        "updated_at": timezone.now().isoformat(),
                    },
                    on_conflict="setting_key",
                ).execute()
                messages.success(request, "Support email updated.")
            except Exception as exc:
                messages.error(request, f"Could not update support email: {exc}")
            return redirect("admin_bot_training")

        if action_name == "import_json":
            raw_text = (request.POST.get("json_text", "") or "").strip()
            uploaded_file = request.FILES.get("json_file")
            if uploaded_file and not raw_text:
                try:
                    raw_bytes = uploaded_file.read()
                    raw_text = raw_bytes.decode("utf-8", errors="ignore").strip()
                except Exception as exc:
                    messages.error(request, f"Could not read uploaded file: {exc}")
                    return redirect("admin_bot_training")

            if not raw_text:
                messages.error(request, "Please paste JSON or upload a .json file.")
                return redirect("admin_bot_training")

            try:
                parsed = json.loads(raw_text)
            except Exception as exc:
                messages.error(request, f"Invalid JSON: {exc}")
                return redirect("admin_bot_training")

            if isinstance(parsed, dict) and "entries" in parsed:
                parsed = parsed.get("entries")
            if isinstance(parsed, dict):
                parsed = [parsed]
            if not isinstance(parsed, list):
                messages.error(request, "JSON must be a list of entries or an object with 'entries'.")
                return redirect("admin_bot_training")

            admin_email = (request.user.email or request.user.username or "").strip().lower()
            prepared = []
            skipped = 0
            for raw_item in parsed:
                if not isinstance(raw_item, dict):
                    skipped += 1
                    continue
                title = str(raw_item.get("title", "") or "").strip()
                content = str(raw_item.get("content", "") or "").strip()
                if not title or not content:
                    skipped += 1
                    continue
                raw_tags = raw_item.get("tags", "")
                if isinstance(raw_tags, list):
                    tags_value = ", ".join(str(t).strip() for t in raw_tags if str(t).strip())
                else:
                    tags_value = str(raw_tags or "").strip()
                is_active_val = raw_item.get("is_active", True)
                if isinstance(is_active_val, str):
                    is_active_val = is_active_val.strip().lower() not in {"false", "0", "no", "off"}
                now_iso = timezone.now().isoformat()
                prepared.append(
                    {
                        "title": title[:200],
                        "tags": tags_value[:300],
                        "content": content[:6000],
                        "is_active": bool(is_active_val),
                        "created_by_email": admin_email,
                        "created_at": now_iso,
                        "updated_at": now_iso,
                    }
                )

            if not prepared:
                messages.error(
                    request,
                    f"No valid entries found. Each item needs a non-empty 'title' and 'content'. Skipped: {skipped}.",
                )
                return redirect("admin_bot_training")

            try:
                batch_size = 50
                inserted = 0
                for start in range(0, len(prepared), batch_size):
                    chunk = prepared[start : start + batch_size]
                    supabase.table("portal_bot_knowledge").insert(chunk).execute()
                    inserted += len(chunk)
                messages.success(
                    request,
                    f"Imported {inserted} knowledge entr{'y' if inserted == 1 else 'ies'}"
                    + (f" (skipped {skipped})." if skipped else "."),
                )
            except Exception as exc:
                messages.error(request, f"Import failed: {exc}")
            return redirect("admin_bot_training")

        title = (request.POST.get("title", "") or "").strip()
        tags = (request.POST.get("tags", "") or "").strip()
        content = (request.POST.get("content", "") or "").strip()
        entry_id = (request.POST.get("entry_id", "") or "").strip()
        is_active = bool(request.POST.get("is_active"))
        if not title or not content:
            messages.error(request, "Title and content are required.")
            return redirect("admin_bot_training")

        try:
            payload = {
                "title": title,
                "tags": tags,
                "content": content,
                "is_active": is_active,
                "created_by_email": (request.user.email or request.user.username).strip().lower(),
                "updated_at": timezone.now().isoformat(),
            }
            if entry_id:
                supabase.table("portal_bot_knowledge").update(payload).eq("id", entry_id).execute()
                messages.success(request, "Knowledge entry updated.")
            else:
                payload["created_at"] = timezone.now().isoformat()
                supabase.table("portal_bot_knowledge").insert(payload).execute()
                messages.success(request, "Knowledge entry added.")
        except Exception as exc:
            messages.error(request, f"Could not save entry: {exc}")
        return redirect("admin_bot_training")

    entries = []
    support_email = DEFAULT_SUPPORT_EMAIL
    recent_logs = []
    if supabase:
        try:
            response = (
                supabase.table("portal_bot_knowledge")
                .select("*")
                .order("updated_at", desc=True)
                .limit(300)
                .execute()
            )
            for item in (response.data or []):
                entries.append(
                    {
                        "id": item.get("id"),
                        "title": item.get("title", "-"),
                        "tags": item.get("tags", ""),
                        "content": item.get("content", ""),
                        "is_active": bool(item.get("is_active", True)),
                        "updated_at": format_datetime(item.get("updated_at")),
                    }
                )
        except Exception as exc:
            messages.error(request, f"Unable to load knowledge entries: {exc}")
        support_email = _load_support_email(supabase)
        try:
            logs_resp = (
                supabase.table("portal_bot_chat_logs")
                .select("question,answer,is_fallback,score,created_at,asker_email")
                .order("created_at", desc=True)
                .limit(40)
                .execute()
            )
            for row in (logs_resp.data or []):
                recent_logs.append(
                    {
                        "question": row.get("question", "-"),
                        "answer": row.get("answer", "-"),
                        "is_fallback": bool(row.get("is_fallback", False)),
                        "score": row.get("score", 0),
                        "asker_email": row.get("asker_email") or "guest",
                        "created_at": format_datetime(row.get("created_at")),
                    }
                )
        except Exception:
            recent_logs = []
    else:
        messages.warning(request, "Supabase is not configured.")

    return render(
        request,
        "admin-bot-training.html",
        {
            "entries": entries,
            "support_email": support_email,
            "recent_logs": recent_logs,
        },
    )


_BOT_HISTORY_MAX_TURNS = 6
_BOT_HISTORY_MAX_CHARS = 1000


def _parse_bot_history(raw: str):
    """Parse the JSON conversation history posted by the chat widget.

    Expected shape: [{"role": "user"|"bot", "content": "..."}, ...] oldest
    first. Everything is treated as untrusted input — the payload is bounded
    and anything malformed is discarded rather than raising, so a bad history
    can never break an otherwise valid question.
    """
    raw = (raw or "").strip()
    if not raw:
        return []
    try:
        parsed = json.loads(raw)
    except (ValueError, TypeError):
        return []
    if not isinstance(parsed, list):
        return []

    turns = []
    for item in parsed[-_BOT_HISTORY_MAX_TURNS:]:
        if not isinstance(item, dict):
            continue
        role = str(item.get("role") or "").strip().lower()
        content = str(item.get("content") or "").strip()
        if role not in ("user", "bot", "assistant") or not content:
            continue
        turns.append({"role": role, "content": content[:_BOT_HISTORY_MAX_CHARS]})
    return turns


def bot_ask(request):
    if request.method != "POST":
        return JsonResponse({"ok": False, "error": "Method not allowed."}, status=405)

    question = (request.POST.get("question", "") or "").strip()
    if not question:
        return JsonResponse({"ok": False, "error": "Question is required."}, status=400)
    if len(question) > 1000:
        question = question[:1000]

    history = _parse_bot_history(request.POST.get("history", ""))

    supabase = get_service_supabase_client()
    result = _compose_bot_answer(question, supabase, history=history)
    asker_email = ""
    if request.user.is_authenticated:
        asker_email = (request.user.email or request.user.username or "").strip().lower()
    _log_bot_interaction(supabase, asker_email=asker_email, question=question, result=result)
    return JsonResponse(result)


def admin_guidelines(request):
    if not _is_portal_admin(request):
        messages.error(request, "Admin access required.")
        return redirect("account")

    supabase = get_service_supabase_client()
    if request.method == "POST":
        if not supabase:
            messages.error(request, "Supabase is not configured.")
            return redirect("admin_guidelines")

        action_name = (request.POST.get("action_name", "") or "").strip().lower()
        if action_name == "delete":
            entry_id = (request.POST.get("entry_id", "") or "").strip()
            if not entry_id:
                messages.error(request, "Entry id is required.")
                return redirect("admin_guidelines")
            try:
                supabase.table("portal_guidelines_faq").delete().eq("id", entry_id).execute()
                messages.success(request, "Entry deleted.")
            except Exception as exc:
                messages.error(request, f"Could not delete entry: {exc}")
            return redirect("admin_guidelines")

        title = (request.POST.get("title", "") or "").strip()
        category = (request.POST.get("category", "guideline") or "guideline").strip().lower()
        content_html = (request.POST.get("content_html", "") or "").strip()
        is_published = bool(request.POST.get("is_published"))
        if not title or not content_html:
            messages.error(request, "Title and content are required.")
            return redirect("admin_guidelines")
        if category not in {"guideline", "faq"}:
            category = "guideline"
        try:
            supabase.table("portal_guidelines_faq").insert(
                {
                    "title": title,
                    "category": category,
                    "content_html": content_html,
                    "is_published": is_published,
                    "created_by_email": (request.user.email or request.user.username).strip().lower(),
                    "created_at": timezone.now().isoformat(),
                    "updated_at": timezone.now().isoformat(),
                }
            ).execute()
            messages.success(request, "Guideline/FAQ entry saved.")
        except Exception as exc:
            messages.error(request, f"Could not save entry: {exc}")
        return redirect("admin_guidelines")

    entries = []
    if supabase:
        try:
            response = supabase.table("portal_guidelines_faq").select("*").order("updated_at", desc=True).execute()
            for item in (response.data or []):
                entries.append(
                    {
                        "id": item.get("id"),
                        "title": item.get("title", "-"),
                        "category": item.get("category", "guideline"),
                        "is_published": bool(item.get("is_published", False)),
                        "updated_at": format_datetime(item.get("updated_at")),
                    }
                )
        except Exception as exc:
            messages.error(request, f"Unable to load entries: {exc}")
    else:
        messages.warning(request, "Supabase is not configured.")

    return render(request, "admin-guidelines.html", {"entries": entries})


def admin_notifications(request):
    if not _is_portal_admin(request):
        messages.error(request, "Admin access required.")
        return redirect("account")

    supabase = get_service_supabase_client()
    if request.method == "POST":
        if not supabase:
            messages.error(request, "Supabase is not configured.")
            return redirect("admin_notifications")

        title = (request.POST.get("title", "") or "").strip()
        message_html = (request.POST.get("message_html", "") or "").strip()
        target_type = (request.POST.get("target_type", "all") or "all").strip().lower()
        target_email = (request.POST.get("target_email", "") or "").strip().lower()
        if not title or not message_html:
            messages.error(request, "Title and message are required.")
            return redirect("admin_notifications")

        recipients = []
        if target_type == "specific":
            if not target_email:
                messages.error(request, "Recipient email is required for specific notifications.")
                return redirect("admin_notifications")
            recipients = [target_email]
        else:
            recipients = sorted({(u.email or "").strip().lower() for u in User.objects.all() if (u.email or "").strip()})

        try:
            now_iso = timezone.now().isoformat()
            payload = [
                {
                    "recipient_email": recipient,
                    "title": title,
                    "message_html": message_html,
                    "is_read": False,
                    "sent_by_email": (request.user.email or request.user.username).strip().lower(),
                    "created_at": now_iso,
                    "updated_at": now_iso,
                }
                for recipient in recipients
            ]
            if payload:
                supabase.table("portal_notifications").insert(payload).execute()
            messages.success(request, f"Notification sent to {len(recipients)} recipient(s).")
        except Exception as exc:
            messages.error(request, f"Could not send notification: {exc}")
        return redirect("admin_notifications")

    sent_notifications = []
    if supabase:
        try:
            response = supabase.table("portal_notifications").select("*").order("created_at", desc=True).limit(120).execute()
            for item in (response.data or []):
                sent_notifications.append(
                    {
                        "title": item.get("title", "-"),
                        "recipient_email": item.get("recipient_email", "-"),
                        "is_read": bool(item.get("is_read", False)),
                        "created_at": format_datetime(item.get("created_at")),
                    }
                )
        except Exception as exc:
            messages.error(request, f"Could not load notifications: {exc}")
    else:
        messages.warning(request, "Supabase is not configured.")

    users = sorted({(u.email or "").strip().lower() for u in User.objects.all() if (u.email or "").strip()})
    return render(request, "admin-notifications.html", {"sent_notifications": sent_notifications, "users": users})


def admin_contact_inquiries(request):
    if not _is_portal_admin(request):
        messages.error(request, "Admin access required.")
        return redirect("account")

    supabase = get_service_supabase_client()
    if request.method == "POST":
        if not supabase:
            messages.error(request, "Supabase is not configured.")
            return redirect("admin_contact_inquiries")

        action_name = (request.POST.get("action_name", "") or "").strip().lower()
        inquiry_id = (request.POST.get("inquiry_id", "") or "").strip()
        if action_name == "reply":
            recipient_email = (request.POST.get("recipient_email", "") or "").strip().lower()
            original_subject = (request.POST.get("original_subject", "") or "").strip()
            reply_message = (request.POST.get("reply_message", "") or "").strip()
            if not inquiry_id or not recipient_email or not reply_message:
                messages.error(request, "Inquiry ID, recipient email, and reply message are required.")
                return redirect("admin_contact_inquiries")

            mail_subject = f"Re: {original_subject or 'Your inquiry'}"
            mail_html = (
                f"<p>Hello,</p><p>{reply_message}</p>"
                "<p>Regards,<br>Business Registration Portal Support</p>"
            )
            success, info = send_resend_email(to_email=recipient_email, subject=mail_subject, html=mail_html)
            if not success:
                messages.error(request, f"Reply email failed: {info}")
                return redirect("admin_contact_inquiries")

            try:
                supabase.table("portal_contact_inquiries").update(
                    {
                        "status": "replied",
                        "replied": True,
                        "replied_at": timezone.now().isoformat(),
                        "reply_message": reply_message,
                        "replied_by_email": (request.user.email or request.user.username or "").strip().lower(),
                        "updated_at": timezone.now().isoformat(),
                    }
                ).eq("id", inquiry_id).execute()
                messages.success(request, "Reply sent successfully.")
            except Exception as exc:
                messages.error(request, f"Reply sent but inquiry update failed: {exc}")
            return redirect("admin_contact_inquiries")

    inquiry_rows = []
    if supabase:
        try:
            response = (
                supabase.table("portal_contact_inquiries")
                .select("*")
                .order("created_at", desc=True)
                .limit(300)
                .execute()
            )
            for item in (response.data or []):
                inquiry_rows.append(
                    {
                        "id": item.get("id"),
                        "full_name": item.get("full_name", "-"),
                        "email": item.get("email", "-"),
                        "subject": item.get("subject", "-"),
                        "message_text": item.get("message_text", ""),
                        "reference_code": item.get("reference_code", ""),
                        "status": item.get("status", "new"),
                        "replied": bool(item.get("replied", False)),
                        "reply_message": item.get("reply_message", ""),
                        "replied_by_email": item.get("replied_by_email", ""),
                        "replied_at": format_datetime(item.get("replied_at")),
                        "created_at": format_datetime(item.get("created_at")),
                    }
                )
        except Exception as exc:
            messages.error(request, f"Could not load inquiries: {exc}")
    else:
        messages.warning(request, "Supabase is not configured.")

    return render(request, "admin-contact-inquiries.html", {"inquiries": inquiry_rows})


def _load_approved_applications_for_email(supabase, applicant_email: str) -> list[dict]:
    if not supabase or not applicant_email:
        return []
    try:
        response = (
            supabase.table("company_applications")
            .select("id,company_name,business_type,application_status,submitted_at,reviewed_at,form_payload,applicant_email,business_registration_code")
            .eq("applicant_email", applicant_email)
            .eq("application_status", "approved")
            .order("reviewed_at", desc=True)
            .execute()
        )
        return list(response.data or [])
    except Exception:
        return []


def _load_user_filing_summaries(supabase, applicant_email: str) -> list[dict]:
    applications = _load_approved_applications_for_email(supabase, applicant_email)
    if not applications:
        return []
    fee = load_annual_filing_fee(supabase)
    deadline_value, deadline_unit = load_annual_filing_deadline(supabase)
    app_ids = [str(a.get("id") or "") for a in applications]
    filings_by_app = load_filings_for_applications(supabase, app_ids)
    summaries = []
    for app in applications:
        app_id = str(app.get("id") or "")
        summaries.append(
            build_company_filing_summary(
                application=app,
                filings=filings_by_app.get(app_id, []),
                fee=fee,
                format_datetime=format_datetime,
                deadline_value=deadline_value,
                deadline_unit=deadline_unit,
            )
        )
    return summaries


def _load_all_annual_filing_records(supabase, limit: int = 500) -> list[dict]:
    if not supabase:
        return []
    try:
        response = (
            supabase.table("annual_filings")
            .select("*")
            .order("submitted_at", desc=True)
            .limit(limit)
            .execute()
        )
    except Exception:
        return []
    rows = []
    for item in response.data or []:
        rows.append(
            {
                "id": item.get("id"),
                "application_id": item.get("application_id"),
                "company_name": item.get("company_name", "-"),
                "applicant_email": item.get("applicant_email", "-"),
                "business_type": item.get("business_type", "-"),
                "registration_code": item.get("registration_code", "-"),
                "filing_year": item.get("filing_year"),
                "contact_phone": item.get("contact_phone", "-"),
                "amount_paid": round(float(item.get("amount_paid") or 0), 2),
                "amount_label": f"{float(item.get('amount_paid') or 0):,.2f}",
                "currency": item.get("currency", "GHS"),
                "payment_reference": item.get("payment_reference", "-"),
                "payment_status": (item.get("payment_status", "pending") or "pending").strip().lower(),
                "filing_status": (item.get("filing_status", "submitted") or "submitted").strip().lower(),
                "accounts_status": (item.get("accounts_status", "pending") or "pending").strip().lower(),
                "accounts_verified_by": item.get("accounts_verified_by", "") or "",
                "accounts_verified_at": format_datetime(item.get("accounts_verified_at")),
                "approved_by": item.get("approved_by", "") or "",
                "approved_at": format_datetime(item.get("approved_at")),
                "status_display": filing_status_label(item),
                "period_start": item.get("period_start", "-"),
                "period_end": item.get("period_end", "-"),
                "submitted_at": format_datetime(item.get("submitted_at")),
                "paid_at": format_datetime(item.get("paid_at")),
            }
        )
    return rows


def _load_defaulted_filing_companies(supabase, limit: int = 500) -> list[dict]:
    if not supabase:
        return []
    try:
        response = (
            supabase.table("company_applications")
            .select("id,company_name,business_type,application_status,submitted_at,reviewed_at,form_payload,applicant_email,business_registration_code")
            .eq("application_status", "approved")
            .order("reviewed_at", desc=True)
            .limit(limit)
            .execute()
        )
        applications = list(response.data or [])
    except Exception:
        return []
    if not applications:
        return []
    app_ids = [str(a.get("id") or "") for a in applications]
    filings_by_app = load_filings_for_applications(supabase, app_ids)
    deadline_value, deadline_unit = load_annual_filing_deadline(supabase)
    defaulted = []
    for app in applications:
        app_id = str(app.get("id") or "")
        filings = filings_by_app.get(app_id, [])
        paid_years = {
            int(row["filing_year"])
            for row in filings
            if filing_is_approved(row) and row.get("filing_year") is not None
        }
        anchor_iso = app.get("reviewed_at") or app.get("submitted_at") or ""
        timeline = compute_filing_timeline(
            anchor_iso=anchor_iso,
            paid_years=paid_years,
            deadline_value=deadline_value,
            deadline_unit=deadline_unit,
        )
        if timeline.get("years_defaulted", 0) <= 0:
            continue
        payload = app.get("form_payload", {}) or {}
        defaulted.append(
            {
                "application_id": app_id,
                "company_name": app.get("company_name", "-"),
                "applicant_email": (app.get("applicant_email", "") or "").strip().lower(),
                "business_type": _resolve_application_business_type(app),
                "registration_code": (
                    (app.get("business_registration_code", "") or "").strip()
                    or (payload.get("business_registration_code", "") or "").strip()
                    or "-"
                ),
                "approved_at": format_datetime(app.get("reviewed_at")),
                "years_defaulted": timeline.get("years_defaulted", 0),
                "next_due_date": timeline.get("next_due_date", "-"),
                "days_until_due": timeline.get("days_until_due"),
                "status_label": timeline.get("status_label", "-"),
            }
        )
    defaulted.sort(key=lambda row: (-int(row.get("years_defaulted") or 0), row.get("company_name", "")))
    return defaulted


def _process_annual_filing_reminders(supabase):
    if not supabase or not should_run_reminder_batch(supabase):
        return
    try:
        response = (
            supabase.table("company_applications")
            .select("id,company_name,applicant_email,reviewed_at,submitted_at")
            .eq("application_status", "approved")
            .limit(1000)
            .execute()
        )
        applications = list(response.data or [])
    except Exception:
        return

    app_ids = [str(a.get("id") or "") for a in applications]
    filings_by_app = load_filings_for_applications(supabase, app_ids)
    fee = load_annual_filing_fee(supabase)
    deadline_value, deadline_unit = load_annual_filing_deadline(supabase)
    filing_url = reverse("user_filing")

    for app in applications:
        app_id = str(app.get("id") or "")
        applicant_email = (app.get("applicant_email", "") or "").strip().lower()
        company_name = (app.get("company_name", "") or "").strip() or "your company"
        if not applicant_email:
            continue
        filings = filings_by_app.get(app_id, [])
        paid_years = {
            int(row["filing_year"])
            for row in filings
            if filing_is_approved(row) and row.get("filing_year") is not None
        }
        anchor_iso = app.get("reviewed_at") or app.get("submitted_at") or ""
        timeline = compute_filing_timeline(
            anchor_iso=anchor_iso,
            paid_years=paid_years,
            deadline_value=deadline_value,
            deadline_unit=deadline_unit,
        )
        due_date = timeline.get("next_due_date") or ""

        # Don't nag someone who has already paid and submitted for the
        # current cycle and is simply waiting on Accounts/Approval Agent —
        # paid_years only reflects fully-approved years, so without this
        # check a pending filing would still look "due"/"overdue" here.
        next_filing_year = timeline.get("next_filing_year")
        has_pending_filing = next_filing_year is not None and any(
            int(row.get("filing_year") or 0) == next_filing_year
            and (row.get("filing_status") or "").strip().lower() not in {"approved", "rejected"}
            for row in filings
        )
        if has_pending_filing:
            continue

        if reminder_is_due(timeline) and not reminder_already_sent(supabase, app_id, due_date):
            days_left = timeline.get("days_until_due")
            html = _build_portal_email_html(
                title="Annual Filing Reminder",
                greeting_name=company_name,
                intro=(
                    f"Your annual company filing for {company_name} is due in "
                    f"{days_left} day{'s' if days_left != 1 else ''}. "
                    f"Please complete your filing and pay the annual fee of GHS {fee:,.2f} before the deadline."
                ),
                bullet_points=[
                    "Log in to the Business Registration Portal",
                    "Open the Filing section from your dashboard",
                    "Enter your contact phone number and pay the annual filing fee",
                ],
                details={
                    "Company": company_name,
                    "Due date": due_date,
                    "Annual filing fee": f"GHS {fee:,.2f}",
                    "Days remaining": str(days_left),
                },
                cta_text="File Now",
                cta_url=request_filing_url_absolute(filing_url),
                footer_note="Late filings may attract penalties and default status on your company record.",
            )
            try:
                send_resend_email(
                    to_email=applicant_email,
                    subject=f"Annual filing reminder — {company_name} due in {days_left} days",
                    html=html,
                )
                record_reminder_sent(
                    supabase,
                    application_id=app_id,
                    applicant_email=applicant_email,
                    company_name=company_name,
                    due_date=due_date,
                )
            except Exception:
                pass

        if expiry_notice_is_due(timeline) and not expiry_notice_already_sent(supabase, app_id, due_date):
            is_overdue = timeline.get("status") == "overdue"
            html = _build_portal_email_html(
                title="Business Registration Expiring",
                greeting_name=company_name,
                intro=(
                    f"Your business registration for {company_name} has "
                    f"{'passed its filing deadline and is now overdue' if is_overdue else 'reached its filing deadline and is expiring'}. "
                    f"Please file and pay the annual fee of GHS {fee:,.2f} as soon as possible to keep your business in good standing."
                ),
                bullet_points=[
                    "Log in to the Business Registration Portal",
                    "Open the Filing section from your dashboard",
                    "Enter your contact phone number and pay the annual filing fee",
                ],
                details={
                    "Company": company_name,
                    "Filing deadline": due_date,
                    "Annual filing fee": f"GHS {fee:,.2f}",
                    "Status": timeline.get("status_label", "-"),
                },
                cta_text="File Now",
                cta_url=request_filing_url_absolute(filing_url),
                footer_note="Continued default may result in penalties or loss of good standing for your business.",
            )
            try:
                send_resend_email(
                    to_email=applicant_email,
                    subject=f"Your business registration is expiring — {company_name}",
                    html=html,
                )
                record_expiry_notice_sent(
                    supabase,
                    application_id=app_id,
                    applicant_email=applicant_email,
                    company_name=company_name,
                    due_date=due_date,
                )
            except Exception:
                pass

    mark_reminder_batch_run(supabase)


def request_filing_url_absolute(path: str) -> str:
    base = (getattr(settings, "PORTAL_PUBLIC_BASE_URL", "") or "").strip().rstrip("/")
    if base:
        return f"{base}{path}"
    return path


def _process_annual_filing_submission(request, supabase, applicant_email: str, filing_fee: float):
    if not supabase:
        messages.error(request, "Supabase is not configured.")
        return redirect("user_filing")

    application_id = (request.POST.get("application_id", "") or "").strip()
    contact_phone = (request.POST.get("contact_phone", "") or "").strip()
    payment_reference = (request.POST.get("payment_reference", "") or "").strip()
    payment_verified = (request.POST.get("payment_verified", "") or "").strip().lower() == "true"

    if not application_id:
        messages.error(request, "Please select a registered business.")
        return redirect("user_filing")
    if not contact_phone:
        messages.error(request, "Contact phone number is required.")
        return redirect(f"{reverse('user_filing')}?application_id={application_id}")
    if not payment_verified or not payment_reference:
        messages.error(request, "Please complete payment before submitting your filing.")
        return redirect(f"{reverse('user_filing')}?application_id={application_id}")

    try:
        resp = (
            supabase.table("company_applications")
            .select("id,company_name,business_type,application_status,submitted_at,reviewed_at,form_payload,applicant_email,business_registration_code")
            .eq("id", application_id)
            .eq("applicant_email", applicant_email)
            .limit(1)
            .execute()
        )
        app_row = (resp.data or [None])[0] or {}
    except Exception as exc:
        messages.error(request, f"Unable to load business: {exc}")
        return redirect("user_filing")
    if not app_row:
        messages.error(request, "Business not found.")
        return redirect("user_filing")
    if (app_row.get("application_status", "") or "").strip().lower() != "approved":
        messages.error(request, "Only approved registrations can be filed annually.")
        return redirect("user_filing")

    filings = load_filings_for_applications(supabase, [application_id]).get(application_id, [])
    paid_years = {
        int(row["filing_year"])
        for row in filings
        if filing_is_approved(row) and row.get("filing_year") is not None
    }
    anchor_iso = app_row.get("reviewed_at") or app_row.get("submitted_at") or ""
    deadline_value, deadline_unit = load_annual_filing_deadline(supabase)
    timeline = compute_filing_timeline(
        anchor_iso=anchor_iso,
        paid_years=paid_years,
        deadline_value=deadline_value,
        deadline_unit=deadline_unit,
    )
    if not timeline.get("can_file_now"):
        messages.warning(request, "This business is not due for annual filing yet.")
        return redirect(f"{reverse('user_filing')}?application_id={application_id}")

    filing_year = int(timeline.get("next_filing_year") or 1)

    # compute_filing_timeline() only knows about fully-*approved* years
    # (paid_years), so a filing that's already been paid+submitted for this
    # exact year but is still awaiting Accounts/Approval Agent review would
    # otherwise slip through here and get silently overwritten by a second
    # payment. Block it explicitly.
    existing_for_year = next(
        (row for row in filings if int(row.get("filing_year") or 0) == filing_year), None
    )
    if existing_for_year:
        existing_status = (existing_for_year.get("filing_status") or "").strip().lower()
        if existing_status not in {"approved", "rejected"}:
            messages.warning(
                request,
                f"Your filing for {filing_year} has already been submitted and is awaiting review.",
            )
            return redirect(f"{reverse('user_filing')}?application_id={application_id}")

    anchor = parse_iso_date(anchor_iso)
    period_start = add_years(anchor, filing_year - 1) if anchor else timezone.now().date()
    period_end = add_years(anchor, filing_year) if anchor else timezone.now().date()

    ok, pay_msg, verified_amount = verify_paystack_transaction(
        reference=payment_reference,
        expected_amount=filing_fee,
        applicant_email=applicant_email,
    )
    if not ok:
        messages.error(request, pay_msg)
        return redirect(f"{reverse('user_filing')}?application_id={application_id}")

    payload = app_row.get("form_payload", {}) or {}
    registration_code = (
        (app_row.get("business_registration_code", "") or "").strip()
        or (payload.get("business_registration_code", "") or "").strip()
    )
    business_type = _resolve_application_business_type(app_row)
    company_name = (app_row.get("company_name", "") or "").strip()
    now_iso = timezone.now().isoformat()

    try:
        supabase.table("annual_filings").upsert(
            {
                "application_id": application_id,
                "applicant_email": applicant_email,
                "company_name": company_name,
                "business_type": business_type,
                "registration_code": registration_code,
                "filing_year": filing_year,
                "period_start": period_start.isoformat(),
                "period_end": period_end.isoformat(),
                "contact_phone": contact_phone,
                "payment_reference": payment_reference,
                "amount_paid": round(verified_amount, 2),
                "currency": "GHS",
                "payment_status": "paid",
                "filing_status": "submitted",
                "accounts_status": "pending",
                "paid_at": now_iso,
                "submitted_at": now_iso,
                "updated_at": now_iso,
            },
            on_conflict="application_id,filing_year",
        ).execute()
        request.session["latest_filing_invoice"] = {
            "company_name": company_name,
            "business_type": business_type,
            "applicant_email": applicant_email,
            "registration_code": registration_code,
            "payment_reference": payment_reference,
            "amount_paid": round(verified_amount, 2),
            "filing_year": filing_year,
            "period_start": period_start.isoformat(),
            "period_end": period_end.isoformat(),
            "submitted_at_iso": now_iso,
        }
        request.session.modified = True
        messages.success(
            request,
            f"Annual filing for {company_name} (year {filing_year}) submitted for Accounts Unit payment "
            f"verification. Amount paid: GHS {round(verified_amount, 2):,.2f}. Your invoice is ready below; "
            f"you'll be notified once Accounts Unit and the Approval Agent have reviewed it.",
        )
    except Exception as exc:
        messages.error(request, f"Could not save filing: {exc}")
    return redirect(f"{reverse('user_filing')}?application_id={application_id}&invoice=1")


def user_filing(request):
    if not request.user.is_authenticated:
        messages.error(request, "Please login to continue.")
        return redirect("account")
    if request.session.get("is_portal_admin"):
        return redirect("admin_dashboard")

    applicant_email = (request.user.email or request.user.username).strip().lower()
    supabase = get_service_supabase_client()
    filing_fee = load_annual_filing_fee(supabase)

    if request.method == "POST":
        return _process_annual_filing_submission(request, supabase, applicant_email, filing_fee)

    companies = []
    if supabase:
        try:
            companies = _load_user_filing_summaries(supabase, applicant_email)
            _process_annual_filing_reminders(supabase)
        except Exception as exc:
            messages.error(request, f"Unable to load your registered businesses: {exc}")
    else:
        messages.warning(request, "Supabase is not configured.")

    selected_id = (request.GET.get("application_id", "") or "").strip()
    if not selected_id and companies:
        selected_id = companies[0]["application_id"]
    selected = next((c for c in companies if c["application_id"] == selected_id), None)

    return render(
        request,
        "user-filing.html",
        {
            "companies": companies,
            "selected_company": selected,
            "selected_application_id": selected_id,
            "filing_fee": filing_fee,
            "filing_fee_display": f"GHS {filing_fee:,.2f}",
            "paystack_public_key": settings.PAYSTACK_PUBLIC_KEY,
            "applicant_email": applicant_email,
            "filing_invoice_available": bool(request.session.get("latest_filing_invoice")),
            "has_overdue_companies": any(c.get("status") == "overdue" for c in companies),
        },
    )


def _annual_filings_filter_options(filings: list[dict], defaulted: list[dict]) -> dict:
    """Distinct, sorted values used to populate the filter dropdowns for both filings tabs."""
    filing_years = sorted(
        {int(r["filing_year"]) for r in filings if r.get("filing_year") is not None},
        reverse=True,
    )
    payment_statuses = sorted({r["payment_status"] for r in filings if r.get("payment_status")})
    business_types = sorted(
        {r["business_type"] for r in defaulted if r.get("business_type") and r["business_type"] != "-"}
    )
    status_labels = sorted(
        {r["status_label"] for r in defaulted if r.get("status_label") and r["status_label"] != "-"}
    )
    return {
        "filing_year_options": filing_years,
        "payment_status_options": payment_statuses,
        "business_type_options": business_types,
        "status_label_options": status_labels,
    }


def admin_annual_filings(request):
    if not _is_portal_admin(request):
        messages.error(request, "Admin access required.")
        return redirect("account")

    supabase = get_service_supabase_client()
    active_tab = (request.GET.get("tab", "filings") or "filings").strip().lower()
    if active_tab not in {"filings", "defaulted"}:
        active_tab = "filings"

    filings = []
    defaulted = []
    if supabase:
        try:
            filings = _load_all_annual_filing_records(supabase)
            defaulted = _load_defaulted_filing_companies(supabase)
        except Exception as exc:
            messages.error(request, f"Unable to load annual filings: {exc}")
    else:
        messages.warning(request, "Supabase is not configured.")

    return render(
        request,
        "admin-annual-filings.html",
        {
            "active_tab": active_tab,
            "filing_rows": filings,
            "defaulted_rows": defaulted,
            "annual_filing_fee": load_annual_filing_fee(supabase),
            **_annual_filings_filter_options(filings, defaulted),
        },
    )


def accounts_annual_filings(request):
    if not _is_accounts_unit(request):
        messages.error(request, "Accounts access required.")
        return redirect("account")

    supabase = get_service_supabase_client()
    active_tab = (request.GET.get("tab", "filings") or "filings").strip().lower()
    if active_tab not in {"filings", "defaulted"}:
        active_tab = "filings"

    filings = []
    defaulted = []
    if supabase:
        try:
            filings = _load_all_annual_filing_records(supabase)
            defaulted = _load_defaulted_filing_companies(supabase)
        except Exception as exc:
            messages.error(request, f"Unable to load annual filings: {exc}")
    else:
        messages.warning(request, "Supabase is not configured.")

    return render(
        request,
        "accounts-annual-filings.html",
        {
            "active_tab": active_tab,
            "filing_rows": filings,
            "defaulted_rows": defaulted,
            "annual_filing_fee": load_annual_filing_fee(supabase),
            **_annual_filings_filter_options(filings, defaulted),
        },
    )


def _send_filing_decision_email(
    *, applicant_email: str, company_name: str, filing_year: int, approved: bool, note: str = ""
):
    if not applicant_email:
        return
    if approved:
        title = "Annual Filing Approved"
        intro = f"Your annual filing for {company_name} (year {filing_year}) has been approved."
        points = ["Your business remains in good standing.", "Your filing history has been updated."]
    else:
        title = "Annual Filing Not Approved"
        intro = f"Your annual filing for {company_name} (year {filing_year}) was not approved."
        points = [
            "This filing year is not yet marked as compliant.",
            "You may submit a new filing with corrected information if needed.",
        ]
    if note:
        points.insert(0, f"Note: {note}")
    try:
        send_resend_email(
            to_email=applicant_email,
            subject=f"{title} — {company_name}",
            html=_build_portal_email_html(
                title=title,
                greeting_name=company_name,
                intro=intro,
                bullet_points=points,
                details={"Company": company_name, "Filing Year": str(filing_year), "Decision": "Approved" if approved else "Not approved"},
                cta_text="View My Filings",
                cta_url=reverse("user_filing"),
            ),
        )
    except Exception:
        pass


def accounts_filing_action(request):
    if request.method != "POST":
        return redirect("accounts_annual_filings")
    if not _is_accounts_unit(request):
        messages.error(request, "Accounts Unit access required.")
        return redirect("account")

    application_id = (request.POST.get("application_id", "") or "").strip()
    filing_year_raw = (request.POST.get("filing_year", "") or "").strip()
    action_name = (request.POST.get("action_name", "") or "").strip().lower()
    if not application_id or not filing_year_raw or action_name not in {"approve", "reject"}:
        messages.error(request, "Invalid filing payment verification request.")
        return redirect("accounts_annual_filings")
    try:
        filing_year = int(filing_year_raw)
    except ValueError:
        messages.error(request, "Invalid filing year.")
        return redirect("accounts_annual_filings")

    supabase = get_service_supabase_client()
    if not supabase:
        messages.error(request, "Supabase is not configured.")
        return redirect("accounts_annual_filings")

    try:
        resp = (
            supabase.table("annual_filings")
            .select("*")
            .eq("application_id", application_id)
            .eq("filing_year", filing_year)
            .limit(1)
            .execute()
        )
        filing_row = (resp.data or [None])[0]
    except Exception as exc:
        messages.error(request, f"Could not load filing: {exc}")
        return redirect("accounts_annual_filings")

    if not filing_row:
        messages.error(request, "Filing record not found.")
        return redirect("accounts_annual_filings")

    if (filing_row.get("accounts_status", "") or "").strip().lower() != "pending":
        messages.warning(request, "This filing's payment has already been reviewed.")
        return redirect("accounts_annual_filings")

    verifier_identity = (request.user.email or request.user.username or "accounts-officer").strip().lower()
    now_iso = timezone.now().isoformat()
    accounts_status = "approved" if action_name == "approve" else "rejected"

    try:
        update_payload = {
            "accounts_status": accounts_status,
            "accounts_verified_by": verifier_identity,
            "accounts_verified_at": now_iso,
            "updated_at": now_iso,
        }
        if accounts_status == "rejected":
            # Payment rejected -- there is nothing left for the Approval
            # Agent to review, mirror change-of-details' behaviour.
            update_payload["filing_status"] = "rejected"
        supabase.table("annual_filings").update(update_payload).eq("application_id", application_id).eq(
            "filing_year", filing_year
        ).execute()
    except Exception as exc:
        messages.error(request, f"Could not update payment verification: {exc}")
        return redirect("accounts_annual_filings")

    company_name = (filing_row.get("company_name", "") or "").strip() or "-"
    applicant_email = (filing_row.get("applicant_email", "") or "").strip().lower()

    if accounts_status == "rejected":
        _send_filing_decision_email(
            applicant_email=applicant_email,
            company_name=company_name,
            filing_year=filing_year,
            approved=False,
            note="Payment could not be verified by Accounts Unit.",
        )
        messages.success(request, f"Payment rejected for {company_name} (year {filing_year}). Applicant has been emailed.")
    else:
        messages.success(
            request,
            f"Payment verified for {company_name} (year {filing_year}). Filing is now available to the Approval Agent.",
        )
    return redirect("accounts_annual_filings")


def user_change_of_details(request):
    if not request.user.is_authenticated:
        messages.error(request, "Please login to continue.")
        return redirect("account")
    if request.session.get("is_portal_admin"):
        return redirect("admin_dashboard")

    applicant_email = (request.user.email or request.user.username).strip().lower()
    supabase = get_service_supabase_client()
    change_fees = load_change_of_details_fees(supabase)

    if request.method == "POST":
        return _process_change_of_details(request, supabase, applicant_email, change_fees)

    applications = []
    if supabase:
        try:
            resp = (
                supabase.table("company_applications")
                .select("id,company_name,business_type,application_status,submitted_at,form_payload")
                .eq("applicant_email", applicant_email)
                .order("submitted_at", desc=True)
                .limit(200)
                .execute()
            )
            applications = [
                a for a in list(resp.data or [])
                if (a.get("application_status", "") or "").strip().lower() == "approved"
            ]
        except Exception as exc:
            messages.error(request, f"Unable to load your applications: {exc}")
    else:
        messages.warning(request, "Supabase is not configured.")

    app_options = [
        {
            "id": str(a.get("id") or ""),
            "company_name": a.get("company_name") or "-",
            "business_type": _resolve_application_business_type(a),
            "status": (a.get("application_status", "pending") or "pending").strip().lower(),
        }
        for a in applications
    ]

    selected_id = (request.GET.get("application_id", "") or "").strip()
    if not selected_id and app_options:
        selected_id = app_options[0]["id"]
    selected_raw = next((a for a in applications if str(a.get("id")) == selected_id), None)

    editor = None
    change_counts: dict[str, int] = {}
    if selected_raw:
        business_type = _resolve_application_business_type(selected_raw)
        payload = selected_raw.get("form_payload", {}) or {}
        source_fields = payload.get("source_form_fields", {}) or {}
        if not isinstance(source_fields, dict):
            source_fields = {}
        groups = categorize_change_fields(source_fields)
        name_field = BUSINESS_NAME_FIELDS.get(business_type, "name_of_company")
        sectors = []
        for opt in sector_options_for(business_type):
            val = str(source_fields.get(opt["field"], "") or "").strip().lower()
            sectors.append(
                {"field": opt["field"], "label": opt["label"], "checked": val in {"on", "true", "1", "yes"}}
            )
        amendment_history = payload.get("amendment_history", []) or []
        change_counts = {
            slug: count_approved_change_type(amendment_history, slug) for slug in CHANGE_TYPE_SLUGS
        }
        editor = {
            "id": selected_id,
            "company_name": selected_raw.get("company_name", "-"),
            "business_type": business_type,
            "business_name_field": name_field,
            "business_name_value": source_fields.get(name_field, selected_raw.get("company_name", "")) or "",
            "address_fields": groups.get("address", []),
            "officer_fields": groups.get("officers", []),
            "sectors": sectors,
            "change_counts": change_counts,
            "change_limit": MAX_CHANGES_PER_TYPE,
        }

    change_options = [
        {
            "slug": slug,
            "label": CHANGE_TYPE_LABELS[slug],
            "fee": change_fees[slug],
            "count": change_counts.get(slug, 0),
            "limit_reached": change_counts.get(slug, 0) >= MAX_CHANGES_PER_TYPE,
        }
        for slug in CHANGE_TYPE_SLUGS
    ]

    return render(
        request,
        "user-change-of-details.html",
        {
            "app_options": app_options,
            "selected_application_id": selected_id,
            "editor": editor,
            "change_options": change_options,
            "change_fees_json": json.dumps({slug: change_fees[slug] for slug in CHANGE_TYPE_SLUGS}),
            "paystack_public_key": settings.PAYSTACK_PUBLIC_KEY,
            "applicant_email": applicant_email,
        },
    )


def _process_change_of_details(request, supabase, applicant_email, change_fees):
    if not supabase:
        messages.error(request, "Supabase is not configured.")
        return redirect("user_change_of_details")

    application_id = (request.POST.get("application_id", "") or "").strip()
    selected_changes = [s for s in request.POST.getlist("change_types") if s in CHANGE_TYPE_SLUGS]
    if not application_id:
        messages.error(request, "Please select an application to amend.")
        return redirect("user_change_of_details")
    back_url = f"{reverse('user_change_of_details')}?application_id={application_id}"
    if not selected_changes:
        messages.error(request, "Please select at least one detail to change.")
        return redirect(back_url)

    change_reasons: dict[str, str] = {}
    for slug in selected_changes:
        reason = (request.POST.get(f"change_reason_{slug}", "") or "").strip()
        reason_error = validate_change_reason(reason, label=CHANGE_TYPE_LABELS[slug])
        if reason_error:
            messages.error(request, reason_error)
            return redirect(back_url)
        change_reasons[slug] = reason

    try:
        resp = (
            supabase.table("company_applications")
            .select("id,company_name,business_type,application_status,form_payload")
            .eq("id", application_id)
            .eq("applicant_email", applicant_email)
            .limit(1)
            .execute()
        )
        app_row = (resp.data or [None])[0] or {}
    except Exception as exc:
        messages.error(request, f"Unable to load application: {exc}")
        return redirect("user_change_of_details")
    if not app_row:
        messages.error(request, "Application not found.")
        return redirect("user_change_of_details")

    previous_status = (app_row.get("application_status", "pending") or "pending").strip().lower()
    if previous_status != "approved":
        messages.error(
            request,
            "You can only request a change of details for an application that has already been approved.",
        )
        return redirect("user_change_of_details")

    payload = app_row.get("form_payload", {}) or {}
    if (payload.get("amendment_pending") or {}).get("status") == "pending":
        messages.warning(request, "This application already has a change request awaiting admin review.")
        return redirect(back_url)

    business_type = _resolve_application_business_type(app_row)
    source_fields = dict(payload.get("source_form_fields", {}) or {})
    old_company_name = (app_row.get("company_name", "") or "").strip()

    amendment_history_for_limits = payload.get("amendment_history", []) or []
    limit_exceeded_types = [
        slug
        for slug in selected_changes
        if count_approved_change_type(amendment_history_for_limits, slug) >= MAX_CHANGES_PER_TYPE
    ]
    if limit_exceeded_types:
        exceeded_labels = ", ".join(CHANGE_TYPE_LABELS[slug] for slug in limit_exceeded_types)
        messages.error(
            request,
            f"You have reached the maximum of {MAX_CHANGES_PER_TYPE} changes allowed for: {exceeded_labels}.",
        )
        return redirect(back_url)

    expected_total = round(sum(float(change_fees[s]) for s in selected_changes), 2)
    payment_verified = (request.POST.get("payment_verified", "") or "").strip().lower() == "true"
    payment_reference = (request.POST.get("payment_reference", "") or "").strip()
    if not payment_verified or not payment_reference:
        messages.error(request, "Payment is required before submitting your changes.")
        return redirect(back_url)

    proposed_by_type, previous_by_type = collect_proposed_changes(
        selected_changes=selected_changes,
        business_type=business_type,
        source_fields=source_fields,
        post_data=request.POST,
    )
    if "business_name" in proposed_by_type:
        new_name = next(iter(proposed_by_type["business_name"].values()), "").strip()
        if new_name and not _business_name_is_valid(new_name):
            messages.error(request, "Business name must start with a letter and can only contain letters, numbers and spaces — no special characters.")
            return redirect(back_url)
    applied_labels = [CHANGE_TYPE_LABELS[slug] for slug in selected_changes]
    batch_id = str(uuid4())
    now_iso = timezone.now().isoformat()

    request_rows = []
    for slug in selected_changes:
        request_rows.append(
            {
                "batch_id": batch_id,
                "application_id": application_id,
                "applicant_email": applicant_email,
                "company_name": old_company_name,
                "business_type": business_type,
                "change_type": slug,
                "change_label": CHANGE_TYPE_LABELS[slug],
                "reason": change_reasons[slug],
                "proposed_changes": proposed_by_type.get(slug, {}),
                "previous_snapshot": previous_by_type.get(slug, {}),
                "fee_amount": round(float(change_fees[slug]), 2),
                "payment_reference": payment_reference,
                "amount_paid": round(float(change_fees[slug]), 2),
                "currency": "GHS",
                "request_status": "pending",
                "accounts_status": "pending",
                "submitted_at": now_iso,
                "updated_at": now_iso,
            }
        )

    # This is a request against an *already-submitted* (often already-approved)
    # application, tracked entirely in company_change_detail_requests. It must
    # never touch the parent application_status/accounts_verification/payment
    # record -- doing so used to make an approved company look like a brand
    # new pending application again, and collided the change request's
    # payment with the original registration's payment row (same
    # applicant_email+company_name key). amendment_pending is still recorded
    # on the payload purely as an informational flag (used by the applicant's
    # own tracking view and the admin/approval-agent application lists to
    # show "this company has a pending change request" inline) -- it is not
    # a status the parent application transitions through.
    amendment_pending = {
        "batch_id": batch_id,
        "change_types": selected_changes,
        "labels": applied_labels,
        "reasons": change_reasons,
        "status": "pending",
        "previous_status": previous_status,
        "previous_company_name": old_company_name,
        "total_fee": expected_total,
        "amount_paid": expected_total,
        "payment_reference": payment_reference,
        "paid_at": now_iso,
        "requested_at": now_iso,
    }
    updated_payload = dict(payload)
    updated_payload["amendment_pending"] = amendment_pending

    try:
        supabase.table("company_change_detail_requests").insert(request_rows).execute()
        supabase.table("company_applications").update(
            {"form_payload": updated_payload},
        ).eq("id", application_id).eq("applicant_email", applicant_email).execute()
    except Exception as exc:
        messages.error(request, f"Could not save your change request: {exc}")
        return redirect(back_url)

    messages.success(
        request,
        f"Change request submitted for Accounts Unit payment verification ({', '.join(applied_labels)}). "
        f"Amount paid: GHS {expected_total:,.2f}. You will receive an email once it has been reviewed.",
    )
    return redirect("user_applications")


def _load_change_detail_request_rows(
    supabase, *, status_filter: str = "all", limit: int = 500, applicant_email: str | None = None
) -> list[dict]:
    if not supabase:
        return []
    try:
        query = supabase.table("company_change_detail_requests").select("*").order("submitted_at", desc=True).limit(limit)
        if status_filter and status_filter != "all":
            query = query.eq("request_status", status_filter)
        if applicant_email:
            query = query.eq("applicant_email", applicant_email)
        response = query.execute()
    except Exception:
        return []
    return list(response.data or [])


def _format_change_value(value, *, boolean: bool = False) -> str:
    """Reviewer-facing rendering of a stored amendment value.

    Activity checkboxes are stored as "on"/"" -- as a bare value that reads as
    noise in a diff, so they become Selected/Not selected.
    """
    text = "" if value is None else str(value).strip()
    if boolean:
        return "Selected" if text.lower() == "on" else "Not selected"
    return text or "—"


def _build_change_field_rows(row: dict) -> list[dict]:
    """Old -> new rows for one change, labelled and flagged as changed or not.

    An address or officer amendment posts back *every* field in that bucket, so
    most rows are usually untouched; flagging them lets the reviewer UI lead
    with what actually differs.
    """
    proposed = row.get("proposed_changes", {}) or {}
    snapshot = row.get("previous_snapshot", {}) or {}
    is_activities = (row.get("change_type", "") or "").strip() == "activities"

    field_rows = []
    for key, new_raw in proposed.items():
        old_text = _format_change_value(snapshot.get(key, ""), boolean=is_activities)
        new_text = _format_change_value(new_raw, boolean=is_activities)
        field_rows.append(
            {
                "field": key,
                "label": humanize_change_field(key),
                "old_value": old_text,
                "new_value": new_text,
                "changed": old_text != new_text,
            }
        )
    field_rows.sort(key=lambda item: (not item["changed"], item["label"].lower()))
    return field_rows


def _group_change_detail_batches(rows: list[dict]) -> list[dict]:
    batches: dict[str, dict] = {}
    for row in rows:
        batch_id = str(row.get("batch_id") or "")
        if not batch_id:
            continue
        if batch_id not in batches:
            batches[batch_id] = {
                "batch_id": batch_id,
                "application_id": row.get("application_id"),
                "applicant_email": row.get("applicant_email", "-"),
                "company_name": row.get("company_name", "-"),
                "business_type": row.get("business_type", "-"),
                "submitted_at": format_datetime(row.get("submitted_at")),
                "submitted_at_raw": row.get("submitted_at") or "",
                "request_status": (row.get("request_status", "pending") or "pending").strip().lower(),
                "accounts_status": (row.get("accounts_status", "pending") or "pending").strip().lower(),
                "accounts_verified_by": row.get("accounts_verified_by", "") or "",
                "accounts_verified_at": format_datetime(row.get("accounts_verified_at")),
                "payment_reference": row.get("payment_reference", "-"),
                "total_amount": 0.0,
                "new_company_name": "",
                "changed_field_count": 0,
                "changes": [],
            }
        fee = float(row.get("fee_amount") or 0)
        batches[batch_id]["total_amount"] = round(batches[batch_id]["total_amount"] + fee, 2)

        change_type = (row.get("change_type", "") or "").strip()
        field_rows = _build_change_field_rows(row)
        changed_rows = [item for item in field_rows if item["changed"]]
        unchanged_rows = [item for item in field_rows if not item["changed"]]
        batches[batch_id]["changed_field_count"] += len(changed_rows)

        if change_type == "business_name":
            for item in changed_rows or field_rows:
                if item["new_value"] != "—":
                    batches[batch_id]["new_company_name"] = item["new_value"]
                    break

        batches[batch_id]["changes"].append(
            {
                "id": row.get("id"),
                "change_type": change_type,
                "change_label": row.get("change_label", "-"),
                "reason": row.get("reason", "-"),
                "proposed_changes": row.get("proposed_changes", {}) or {},
                "previous_snapshot": row.get("previous_snapshot", {}) or {},
                "field_rows": field_rows,
                "changed_rows": changed_rows,
                "unchanged_rows": unchanged_rows,
                "changed_count": len(changed_rows),
                "unchanged_count": len(unchanged_rows),
                "fee_amount": fee,
                "request_status": (row.get("request_status", "pending") or "pending").strip().lower(),
                "admin_note": row.get("admin_note", "") or "",
                "reviewed_by": row.get("reviewed_by", "") or "",
                "reviewed_at": format_datetime(row.get("reviewed_at")),
            }
        )
    grouped = list(batches.values())
    for batch in grouped:
        batch["ready_for_review"] = (
            batch["request_status"] == "pending" and batch["accounts_status"] == "approved"
        )
        batch["awaiting_accounts"] = (
            batch["request_status"] == "pending" and batch["accounts_status"] == "pending"
        )
        batch["change_labels"] = ", ".join(c["change_label"] for c in batch["changes"])
    grouped.sort(key=lambda item: item.get("submitted_at_raw", ""), reverse=True)
    return grouped


def _change_detail_status_label(batch: dict) -> dict:
    """Combined applicant-facing status for a change-of-details batch."""
    request_status = batch.get("request_status", "pending")
    accounts_status = batch.get("accounts_status", "pending")
    if request_status == "approved":
        return {"state": "approved", "label": "Approved"}
    if request_status == "rejected":
        return {"state": "rejected", "label": "Rejected"}
    if accounts_status == "rejected":
        return {"state": "rejected", "label": "Payment Rejected"}
    if accounts_status == "pending":
        return {"state": "pending_accounts", "label": "Pending Accounts Verification"}
    return {"state": "pending_approval", "label": "Pending Approval Agent Review"}


def _build_change_detail_tracking(batch: dict) -> dict:
    """Applicant-facing tracking for a change-of-details batch, same shape
    as _build_application_tracking() so the existing tracking modal/JS on
    user-applications.html can render either one unchanged."""
    accounts_status = (batch.get("accounts_status") or "pending").strip().lower()
    request_status = (batch.get("request_status") or "pending").strip().lower()
    changes_label = ", ".join(c.get("change_label", "-") for c in batch.get("changes", [])) or "your requested changes"
    reviewed_at = ""
    for change in batch.get("changes", []):
        if change.get("reviewed_at") and change["reviewed_at"] != "-":
            reviewed_at = change["reviewed_at"]
            break

    if accounts_status == "rejected":
        accounts_state = "failed"
        accounts_description = "Accounts Unit could not verify your payment for this change request."
    elif accounts_status == "approved":
        accounts_state = "complete"
        accounts_description = "Accounts Unit has verified your payment."
    else:
        accounts_state = "current"
        accounts_description = f"Your payment for {changes_label} is with Accounts Unit for verification."

    if accounts_status == "rejected":
        agent_state = "upcoming"
        agent_description = "Not reviewed — the payment for this request was rejected."
    elif request_status == "approved":
        agent_state = "complete"
        agent_description = "Approval Agent approved your requested changes."
    elif request_status == "rejected":
        agent_state = "failed"
        agent_description = "Approval Agent did not approve your requested changes."
    elif accounts_status == "approved":
        agent_state = "current"
        agent_description = f"Approval Agent is reviewing {changes_label}."
    else:
        agent_state = "upcoming"
        agent_description = "Review begins after Accounts Unit verifies your payment."

    steps = [
        _tracking_step(
            key="submitted",
            label="Submitted",
            description=f"You submitted a request to change: {changes_label}.",
            state="complete",
            date=batch.get("submitted_at", ""),
        ),
        _tracking_step(
            key="accounts",
            label="Accounts Unit",
            description=accounts_description,
            state=accounts_state,
            date=batch.get("accounts_verified_at", "") if accounts_status != "pending" else "",
        ),
        _tracking_step(
            key="admin",
            label="Approval Agent",
            description=agent_description,
            state=agent_state,
            date=reviewed_at,
        ),
    ]

    if request_status == "approved":
        current_label = "Approved"
        progress = 100
    elif request_status == "rejected":
        current_label = "Not approved (Approval Agent)"
        progress = 66
    elif accounts_status == "rejected":
        current_label = "Payment rejected (Accounts)"
        progress = 33
    elif accounts_status == "approved":
        current_label = "With Approval Agent"
        progress = 66
    else:
        current_label = "With Accounts Unit"
        progress = 33

    current_step = next((step for step in steps if step["state"] == "current"), None)
    if not current_step:
        current_step = next((step for step in steps if step["state"] == "failed"), None)

    status = _change_detail_status_label(batch)["state"]
    return {
        "status": status,
        "current_label": current_label,
        "summary": current_step["description"] if current_step else steps[-1]["description"],
        "progress": progress,
        "steps": steps,
    }


def _send_change_detail_decision_email(
    *,
    applicant_email: str,
    company_name: str,
    approved: bool,
    changes: list[dict],
    admin_note: str = "",
):
    if not applicant_email:
        return
    if approved:
        title = "Change of Details Approved"
        intro = f"Your requested changes for {company_name} have been approved and applied to your registration record."
        points = ["The updated details are now on your application record.", "No further action is required."]
    else:
        title = "Change of Details Not Approved"
        intro = f"Your requested changes for {company_name} were reviewed and not approved at this time."
        points = [
            "Your original registration details remain unchanged.",
            "You may submit a new change request with corrected information if needed.",
        ]
    if admin_note:
        points.insert(0, f"Admin note: {admin_note}")

    details = {"Company": company_name, "Decision": "Approved" if approved else "Not approved"}
    for idx, change in enumerate(changes, start=1):
        details[f"Change {idx}"] = change.get("change_label", "-")
        details[f"Reason {idx}"] = change.get("reason", "-")

    try:
        send_resend_email(
            to_email=applicant_email,
            subject=f"{title} — {company_name}",
            html=_build_portal_email_html(
                title=title,
                greeting_name=company_name,
                intro=intro,
                bullet_points=points,
                details=details,
                cta_text="View My Applications",
                cta_url=reverse("user_applications"),
            ),
        )
    except Exception:
        pass


def accounts_change_of_details(request):
    if not _is_accounts_unit(request):
        messages.error(request, "Accounts Unit access required.")
        return redirect("account")

    supabase = get_service_supabase_client()
    status_filter = (request.GET.get("status", "pending") or "pending").strip().lower()
    if status_filter not in {"all", "pending", "approved", "rejected"}:
        status_filter = "pending"

    rows = _load_change_detail_request_rows(supabase, status_filter="all")
    all_batches = _group_change_detail_batches(rows)
    if status_filter == "all":
        batches = all_batches
    else:
        batches = [b for b in all_batches if b["accounts_status"] == status_filter]

    pending_batches = [b for b in all_batches if b["accounts_status"] == "pending"]

    return render(
        request,
        "accounts-change-of-details.html",
        {
            "batches": batches,
            "status_filter": status_filter,
            "pending_count": len(pending_batches),
            "pending_amount": round(sum(b["total_amount"] for b in pending_batches), 2),
            "verified_count": sum(1 for b in all_batches if b["accounts_status"] == "approved"),
            "rejected_count": sum(1 for b in all_batches if b["accounts_status"] == "rejected"),
            "rename_count": sum(1 for b in pending_batches if b["new_company_name"]),
        },
    )


def accounts_change_detail_action(request):
    if request.method != "POST":
        return redirect("accounts_change_of_details")
    if not _is_accounts_unit(request):
        messages.error(request, "Accounts Unit access required.")
        return redirect("account")

    batch_id = (request.POST.get("batch_id", "") or "").strip()
    action_name = (request.POST.get("action_name", "") or "").strip().lower()
    if not batch_id or action_name not in {"approve", "reject"}:
        messages.error(request, "Invalid payment verification request.")
        return redirect("accounts_change_of_details")

    supabase = get_service_supabase_client()
    if not supabase:
        messages.error(request, "Supabase is not configured.")
        return redirect("accounts_change_of_details")

    try:
        req_resp = (
            supabase.table("company_change_detail_requests")
            .select("*")
            .eq("batch_id", batch_id)
            .execute()
        )
        request_rows = list(req_resp.data or [])
    except Exception as exc:
        messages.error(request, f"Could not load change request: {exc}")
        return redirect("accounts_change_of_details")

    if not request_rows:
        messages.error(request, "Change request batch not found.")
        return redirect("accounts_change_of_details")

    if any((row.get("accounts_status", "") or "").lower() != "pending" for row in request_rows):
        messages.warning(request, "This change request's payment has already been reviewed.")
        return redirect("accounts_change_of_details")

    verifier_identity = (request.user.email or request.user.username or "accounts-officer").strip().lower()
    now_iso = timezone.now().isoformat()
    accounts_status = "approved" if action_name == "approve" else "rejected"

    try:
        supabase.table("company_change_detail_requests").update(
            {
                "accounts_status": accounts_status,
                "accounts_verified_by": verifier_identity,
                "accounts_verified_at": now_iso,
                "updated_at": now_iso,
            }
        ).eq("batch_id", batch_id).execute()
    except Exception as exc:
        messages.error(request, f"Could not update payment verification: {exc}")
        return redirect("accounts_change_of_details")

    applicant_email = (request_rows[0].get("applicant_email", "") or "").strip().lower()
    company_name = (request_rows[0].get("company_name", "") or "").strip() or "-"

    if accounts_status == "rejected":
        # A rejected payment means the whole change request is dead -- there
        # is nothing left for the Approval Agent to review.
        application_id = str(request_rows[0].get("application_id") or "")
        try:
            supabase.table("company_change_detail_requests").update(
                {"request_status": "rejected", "updated_at": now_iso}
            ).eq("batch_id", batch_id).execute()
            app_resp = (
                supabase.table("company_applications")
                .select("id,form_payload")
                .eq("id", application_id)
                .limit(1)
                .execute()
            )
            app_row = (app_resp.data or [None])[0] or {}
            if app_row:
                payload = app_row.get("form_payload", {}) or {}
                amendment_pending = payload.get("amendment_pending", {}) or {}
                if amendment_pending.get("batch_id") == batch_id:
                    payload.pop("amendment_pending", None)
                    supabase.table("company_applications").update({"form_payload": payload}).eq(
                        "id", application_id
                    ).execute()
        except Exception:
            pass

        change_summaries = [
            {"change_label": row.get("change_label", "-"), "reason": row.get("reason", "-")}
            for row in request_rows
        ]
        _send_change_detail_decision_email(
            applicant_email=applicant_email,
            company_name=company_name,
            approved=False,
            changes=change_summaries,
            admin_note="Payment could not be verified by Accounts Unit.",
        )
        messages.success(request, f"Payment rejected for {company_name}. Applicant has been emailed.")
        return redirect(f"{reverse('accounts_change_of_details')}?status=rejected")

    messages.success(
        request,
        f"Payment verified for {company_name}. Change request is now available to the Approval Agent.",
    )
    return redirect(f"{reverse('accounts_change_of_details')}?status=approved")


def admin_change_of_details(request):
    if not _is_portal_admin(request):
        messages.error(request, "Admin access required.")
        return redirect("account")

    supabase = get_service_supabase_client()
    status_filter = (request.GET.get("status", "pending") or "pending").strip().lower()
    if status_filter not in {"all", "pending", "approved", "rejected"}:
        status_filter = "pending"

    rows = _load_change_detail_request_rows(supabase, status_filter=status_filter)
    batches = _group_change_detail_batches(rows)

    return render(
        request,
        "admin-change-of-details.html",
        {
            "batches": batches,
            "status_filter": status_filter,
            "pending_count": len(_group_change_detail_batches(_load_change_detail_request_rows(supabase, status_filter="pending"))),
        },
    )


def approval_agent_change_of_details(request):
    if not _is_approval_agent(request):
        messages.error(request, "Approval Agent access required.")
        return redirect("account")

    supabase = get_service_supabase_client()
    status_filter = (request.GET.get("status", "pending") or "pending").strip().lower()
    if status_filter not in {"all", "pending", "approved", "rejected"}:
        status_filter = "pending"

    all_batches = _group_change_detail_batches(_load_change_detail_request_rows(supabase, status_filter="all"))
    if status_filter == "all":
        batches = list(all_batches)
    else:
        batches = [b for b in all_batches if b["request_status"] == status_filter]

    # Anything Accounts has already cleared is actionable now, so surface it
    # above the requests still waiting on payment verification. Two stable
    # passes: newest first, then actionable first.
    batches.sort(key=lambda b: b.get("submitted_at_raw", ""), reverse=True)
    batches.sort(key=lambda b: not b["ready_for_review"])

    pending_batches = [b for b in all_batches if b["request_status"] == "pending"]
    ready_batches = [b for b in pending_batches if b["ready_for_review"]]

    return render(
        request,
        "approval-agent-change-of-details.html",
        {
            "batches": batches,
            "status_filter": status_filter,
            "pending_count": len(pending_batches),
            "ready_count": len(ready_batches),
            "awaiting_accounts_count": len(pending_batches) - len(ready_batches),
            "approved_count": sum(1 for b in all_batches if b["request_status"] == "approved"),
            "rejected_count": sum(1 for b in all_batches if b["request_status"] == "rejected"),
            "ready_amount": round(sum(b["total_amount"] for b in ready_batches), 2),
        },
    )


def approval_agent_change_detail_action(request):
    if request.method != "POST":
        return redirect("approval_agent_change_of_details")
    if not _is_approval_agent(request):
        messages.error(request, "Approval Agent access required.")
        return redirect("account")

    batch_id = (request.POST.get("batch_id", "") or "").strip()
    action_name = (request.POST.get("action_name", "") or "").strip().lower()
    admin_note = (request.POST.get("admin_note", "") or "").strip()
    if not batch_id or action_name not in {"approve", "reject"}:
        messages.error(request, "Invalid change review request.")
        return redirect("approval_agent_change_of_details")

    supabase = get_service_supabase_client()
    if not supabase:
        messages.error(request, "Supabase is not configured.")
        return redirect("approval_agent_change_of_details")

    try:
        req_resp = (
            supabase.table("company_change_detail_requests")
            .select("*")
            .eq("batch_id", batch_id)
            .execute()
        )
        request_rows = list(req_resp.data or [])
    except Exception as exc:
        messages.error(request, f"Could not load change request: {exc}")
        return redirect("approval_agent_change_of_details")

    if not request_rows:
        messages.error(request, "Change request batch not found.")
        return redirect("approval_agent_change_of_details")

    if any((row.get("request_status", "") or "").lower() != "pending" for row in request_rows):
        messages.warning(request, "This change request has already been reviewed.")
        return redirect("approval_agent_change_of_details")

    if any((row.get("accounts_status", "") or "").lower() != "approved" for row in request_rows):
        messages.error(request, "This change request must be verified by Accounts Unit before it can be reviewed.")
        return redirect("approval_agent_change_of_details")

    application_id = str(request_rows[0].get("application_id") or "")
    applicant_email = (request_rows[0].get("applicant_email", "") or "").strip().lower()
    company_name = (request_rows[0].get("company_name", "") or "").strip() or "-"

    try:
        app_resp = (
            supabase.table("company_applications")
            .select("id,company_name,business_type,application_status,form_payload")
            .eq("id", application_id)
            .limit(1)
            .execute()
        )
        app_row = (app_resp.data or [None])[0] or {}
    except Exception as exc:
        messages.error(request, f"Could not load application: {exc}")
        return redirect("approval_agent_change_of_details")

    if not app_row:
        messages.error(request, "Linked application not found.")
        return redirect("approval_agent_change_of_details")

    payload = app_row.get("form_payload", {}) or {}
    amendment_pending = payload.get("amendment_pending", {}) or {}
    previous_status = (amendment_pending.get("previous_status") or app_row.get("application_status") or "pending").strip().lower()
    business_type = _resolve_application_business_type(app_row)
    source_fields = dict(payload.get("source_form_fields", {}) or {})
    reviewer = (request.user.email or request.user.username or "admin").strip().lower()
    now_iso = timezone.now().isoformat()
    approved = action_name == "approve"

    if approved:
        proposed_by_type = {
            (row.get("change_type") or ""): (row.get("proposed_changes") or {})
            for row in request_rows
        }
        source_fields = merge_proposed_into_source_fields(source_fields, proposed_by_type)
        new_company_name = resolved_company_name_from_proposed(
            business_type=business_type,
            source_fields=source_fields,
            proposed_by_type=proposed_by_type,
        ) or (app_row.get("company_name", "") or "").strip()
        old_company_name = (app_row.get("company_name", "") or "").strip()
        payload["source_form_fields"] = source_fields
        next_status = previous_status if previous_status in {"approved", "pending", "review"} else "approved"
        if next_status not in {"approved", "pending", "review", "needs_edit"}:
            next_status = "approved"
    else:
        new_company_name = (amendment_pending.get("previous_company_name") or app_row.get("company_name", "") or "").strip()
        old_company_name = new_company_name
        next_status = previous_status if previous_status else (app_row.get("application_status") or "approved")

    resolved_status = "approved" if approved else "rejected"
    change_types_in_batch = [row.get("change_type") for row in request_rows]
    business_name_changed = (
        approved
        and "business_name" in change_types_in_batch
        and new_company_name
        and old_company_name
        and new_company_name.strip().lower() != old_company_name.strip().lower()
    )
    business_name_change_entry = (
        {"from": old_company_name, "to": new_company_name, "changed_at": now_iso}
        if business_name_changed
        else None
    )

    history = payload.get("amendment_history")
    history = history if isinstance(history, list) else []
    history_entry = {
        "batch_id": batch_id,
        "change_types": change_types_in_batch,
        "labels": [row.get("change_label") for row in request_rows],
        "reasons": {row.get("change_type"): row.get("reason") for row in request_rows},
        "status": resolved_status,
        "admin_note": admin_note,
        "reviewed_by": reviewer,
        "reviewed_at": now_iso,
        "amount_paid": amendment_pending.get("amount_paid", 0),
        "payment_reference": amendment_pending.get("payment_reference", ""),
    }
    if business_name_change_entry:
        history_entry["business_name_change"] = business_name_change_entry
    history.append(history_entry)
    payload["amendment_history"] = history
    payload["amendment"] = {
        "batch_id": batch_id,
        "change_types": [row.get("change_type") for row in request_rows],
        "labels": [row.get("change_label") for row in request_rows],
        "reasons": {row.get("change_type"): row.get("reason") for row in request_rows},
        "status": resolved_status,
        "admin_note": admin_note,
        "reviewed_by": reviewer,
        "reviewed_at": now_iso,
    }
    payload.pop("amendment_pending", None)
    payload["admin_review_feedback"] = {
        "status": resolved_status,
        "message": admin_note or (f"Change request {resolved_status}." if approved else "Change request not approved."),
        "sent_at": now_iso,
        "sent_by": reviewer,
    }

    try:
        supabase.table("company_change_detail_requests").update(
            {
                "request_status": resolved_status,
                "admin_note": admin_note,
                "reviewed_by": reviewer,
                "reviewed_at": now_iso,
                "updated_at": now_iso,
            }
        ).eq("batch_id", batch_id).execute()

        supabase.table("company_applications").update(
            {
                "company_name": new_company_name,
                "form_payload": payload,
                "application_status": next_status,
                "reviewed_at": now_iso,
            }
        ).eq("id", application_id).execute()
    except Exception as exc:
        messages.error(request, f"Could not finalize change review: {exc}")
        return redirect("approval_agent_change_of_details")

    if approved and new_company_name and old_company_name and new_company_name.lower() != old_company_name.lower():
        for table_name in ("company_application_payments", "company_registration_documents", "company_application_drafts"):
            try:
                supabase.table(table_name).update({"company_name": new_company_name}).eq(
                    "applicant_email", applicant_email
                ).eq("company_name", old_company_name).execute()
            except Exception:
                pass

    change_summaries = [
        {
            "change_label": row.get("change_label", "-"),
            "reason": row.get("reason", "-"),
        }
        for row in request_rows
    ]
    _send_change_detail_decision_email(
        applicant_email=applicant_email,
        company_name=new_company_name or company_name,
        approved=approved,
        changes=change_summaries,
        admin_note=admin_note,
    )

    if approved:
        messages.success(request, f"Change request approved and applied for {new_company_name or company_name}.")
        return redirect(f"{reverse('approval_agent_change_of_details')}?status=approved")
    else:
        messages.success(request, f"Change request rejected for {company_name}. Applicant has been emailed.")
        return redirect(f"{reverse('approval_agent_change_of_details')}?status=rejected")


def approval_agent_annual_filings(request):
    if not _is_approval_agent(request):
        messages.error(request, "Approval Agent access required.")
        return redirect("account")

    supabase = get_service_supabase_client()
    status_filter = (request.GET.get("status", "pending") or "pending").strip().lower()
    if status_filter not in {"all", "pending", "approved", "rejected"}:
        status_filter = "pending"

    all_filings = []
    if supabase:
        try:
            all_filings = _load_all_annual_filing_records(supabase)
        except Exception as exc:
            messages.error(request, f"Unable to load annual filings: {exc}")
    else:
        messages.warning(request, "Supabase is not configured.")

    # filing_status is stored as "submitted" (not literally "pending") while
    # awaiting a decision -- the "Pending" tab/URL value has to map onto
    # that, otherwise it silently matches nothing.
    if status_filter == "all":
        filings = all_filings
    elif status_filter == "pending":
        filings = [f for f in all_filings if f["filing_status"] == "submitted"]
    else:
        filings = [f for f in all_filings if f["filing_status"] == status_filter]

    return render(
        request,
        "approval-agent-annual-filings.html",
        {
            "filing_rows": filings,
            "status_filter": status_filter,
            "pending_count": sum(
                1 for f in all_filings if f["filing_status"] == "submitted"
            ),
        },
    )


def approval_agent_filing_action(request):
    if request.method != "POST":
        return redirect("approval_agent_annual_filings")
    if not _is_approval_agent(request):
        messages.error(request, "Approval Agent access required.")
        return redirect("account")

    application_id = (request.POST.get("application_id", "") or "").strip()
    filing_year_raw = (request.POST.get("filing_year", "") or "").strip()
    action_name = (request.POST.get("action_name", "") or "").strip().lower()
    admin_note = (request.POST.get("admin_note", "") or "").strip()
    if not application_id or not filing_year_raw or action_name not in {"approve", "reject"}:
        messages.error(request, "Invalid filing review request.")
        return redirect("approval_agent_annual_filings")
    try:
        filing_year = int(filing_year_raw)
    except ValueError:
        messages.error(request, "Invalid filing year.")
        return redirect("approval_agent_annual_filings")

    supabase = get_service_supabase_client()
    if not supabase:
        messages.error(request, "Supabase is not configured.")
        return redirect("approval_agent_annual_filings")

    try:
        resp = (
            supabase.table("annual_filings")
            .select("*")
            .eq("application_id", application_id)
            .eq("filing_year", filing_year)
            .limit(1)
            .execute()
        )
        filing_row = (resp.data or [None])[0]
    except Exception as exc:
        messages.error(request, f"Could not load filing: {exc}")
        return redirect("approval_agent_annual_filings")

    if not filing_row:
        messages.error(request, "Filing record not found.")
        return redirect("approval_agent_annual_filings")

    if (filing_row.get("filing_status", "") or "").strip().lower() != "submitted":
        messages.warning(request, "This filing has already been reviewed.")
        return redirect("approval_agent_annual_filings")

    if (filing_row.get("accounts_status", "") or "").strip().lower() != "approved":
        messages.error(request, "This filing must be verified by Accounts Unit before it can be reviewed.")
        return redirect("approval_agent_annual_filings")

    reviewer = (request.user.email or request.user.username or "admin").strip().lower()
    now_iso = timezone.now().isoformat()
    resolved_status = "approved" if action_name == "approve" else "rejected"

    try:
        supabase.table("annual_filings").update(
            {
                "filing_status": resolved_status,
                "approved_by": reviewer,
                "approved_at": now_iso,
                "updated_at": now_iso,
            }
        ).eq("application_id", application_id).eq("filing_year", filing_year).execute()
    except Exception as exc:
        messages.error(request, f"Could not finalize filing review: {exc}")
        return redirect("approval_agent_annual_filings")

    company_name = (filing_row.get("company_name", "") or "").strip() or "-"
    applicant_email = (filing_row.get("applicant_email", "") or "").strip().lower()
    _send_filing_decision_email(
        applicant_email=applicant_email,
        company_name=company_name,
        filing_year=filing_year,
        approved=resolved_status == "approved",
        note=admin_note,
    )

    if resolved_status == "approved":
        messages.success(request, f"Filing approved for {company_name} (year {filing_year}).")
    else:
        messages.success(request, f"Filing rejected for {company_name} (year {filing_year}). Applicant has been emailed.")
    return redirect("approval_agent_annual_filings")


def user_guidelines(request):
    if not request.user.is_authenticated:
        messages.error(request, "Please login to continue.")
        return redirect("account")
    if request.session.get("is_portal_admin"):
        return redirect("admin_dashboard")

    supabase = get_service_supabase_client()
    guidelines = []
    faqs = []
    unread_notifications_count = 0
    if supabase:
        try:
            response = (
                supabase.table("portal_guidelines_faq")
                .select("*")
                .eq("is_published", True)
                .order("updated_at", desc=True)
                .execute()
            )
            for item in (response.data or []):
                entry = {
                    "title": item.get("title", "-"),
                    "content_html": item.get("content_html", ""),
                    "updated_at": format_datetime(item.get("updated_at")),
                }
                if (item.get("category", "guideline") or "guideline").lower() == "faq":
                    faqs.append(entry)
                else:
                    guidelines.append(entry)
            unread_notifications_count = _count_unread_notifications(
                _load_user_notifications(supabase, (request.user.email or request.user.username).strip().lower(), 50)
            )
        except Exception as exc:
            messages.error(request, f"Unable to load guidelines: {exc}")
    else:
        messages.warning(request, "Supabase is not configured.")

    return render(
        request,
        "user-guidelines.html",
        {
            "guidelines": guidelines,
            "faqs": faqs,
            "unread_notifications_count": unread_notifications_count,
            "unread_chat_count": (
                _count_unread_admin_replies(supabase, (request.user.email or request.user.username).strip().lower())
                if supabase
                else 0
            ),
        },
    )


def user_notifications(request):
    if not request.user.is_authenticated:
        messages.error(request, "Please login to continue.")
        return redirect("account")
    if request.session.get("is_portal_admin"):
        return redirect("admin_dashboard")

    supabase = get_service_supabase_client()
    notifications = []
    unread_notifications_count = 0
    if supabase:
        try:
            notifications = _load_user_notifications(supabase, (request.user.email or request.user.username).strip().lower(), 200)
            unread_notifications_count = _count_unread_notifications(notifications)
        except Exception as exc:
            messages.error(request, f"Unable to load notifications: {exc}")
    else:
        messages.warning(request, "Supabase is not configured.")

    return render(
        request,
        "user-notifications.html",
        {
            "notifications": notifications,
            "unread_notifications_count": unread_notifications_count,
            "unread_chat_count": (
                _count_unread_admin_replies(supabase, (request.user.email or request.user.username).strip().lower())
                if supabase
                else 0
            ),
        },
    )


def user_notifications_mark_read(request):
    if request.method != "POST":
        return redirect("user_notifications")
    if not request.user.is_authenticated:
        return redirect("account")
    if request.session.get("is_portal_admin"):
        return redirect("admin_dashboard")

    supabase = get_service_supabase_client()
    if not supabase:
        messages.error(request, "Supabase is not configured.")
        return redirect("user_notifications")

    action_name = (request.POST.get("action_name", "") or "").strip().lower()
    recipient_email = (request.user.email or request.user.username).strip().lower()
    try:
        if action_name == "mark_all":
            supabase.table("portal_notifications").update(
                {"is_read": True, "read_at": timezone.now().isoformat(), "updated_at": timezone.now().isoformat()}
            ).eq("recipient_email", recipient_email).eq("is_read", False).execute()
        else:
            notification_id = (request.POST.get("notification_id", "") or "").strip()
            if notification_id:
                supabase.table("portal_notifications").update(
                    {"is_read": True, "read_at": timezone.now().isoformat(), "updated_at": timezone.now().isoformat()}
                ).eq("id", notification_id).eq("recipient_email", recipient_email).execute()
    except Exception as exc:
        messages.error(request, f"Could not update notification status: {exc}")
    return redirect("user_notifications")


def user_notifications_feed(request):
    if request.method != "GET":
        return JsonResponse({"ok": False, "error": "Method not allowed."}, status=405)
    if not request.user.is_authenticated:
        return JsonResponse({"ok": False, "error": "Authentication required."}, status=403)
    if request.session.get("is_portal_admin"):
        return JsonResponse({"ok": False, "error": "Admin not supported here."}, status=403)

    supabase = get_service_supabase_client()
    if not supabase:
        return JsonResponse({"ok": False, "error": "Supabase is not configured."}, status=500)
    try:
        notifications = _load_user_notifications(supabase, (request.user.email or request.user.username).strip().lower(), 40)
        unread_count = _count_unread_notifications(notifications)
        return JsonResponse({"ok": True, "unread_count": unread_count, "notifications": notifications})
    except Exception as exc:
        return JsonResponse({"ok": False, "error": str(exc)}, status=500)


def _build_user_applications_chart_data(applications: list[dict]) -> dict:
    """Per-applicant status/business-type breakdown for the My Applications charts."""
    status_counter = Counter()
    business_type_counter = Counter()
    for row in applications:
        raw_status = (row.get("status") or "pending").strip().lower()
        if raw_status == "review":
            bucket = "pending"
        elif raw_status == "returned_for_edit":
            bucket = "needs_edit"
        else:
            bucket = raw_status
        status_counter[bucket] += 1
        business_type_counter[row.get("business_type") or "Other"] += 1

    my_status_rows = [
        {"label": "Approved", "count": status_counter.get("approved", 0)},
        {"label": "Pending Review", "count": status_counter.get("pending", 0)},
        {"label": "Needs Edit", "count": status_counter.get("needs_edit", 0)},
        {"label": "Rejected", "count": status_counter.get("rejected", 0)},
    ]
    my_business_type_rows = [
        {"label": label, "count": count} for label, count in business_type_counter.most_common()
    ]

    return {
        "my_status_rows": my_status_rows,
        "my_business_type_rows": my_business_type_rows,
        "my_application_stats": {
            "total": len(applications),
            "approved": status_counter.get("approved", 0),
            "pending": status_counter.get("pending", 0),
            "needs_edit": status_counter.get("needs_edit", 0),
            "rejected": status_counter.get("rejected", 0),
        },
    }


def user_applications(request):
    if not request.user.is_authenticated:
        messages.error(request, "Please login to continue.")
        return redirect("account")
    if request.session.get("is_portal_admin"):
        return redirect("admin_dashboard")

    applicant_email = (request.user.email or request.user.username).strip().lower()
    supabase = get_service_supabase_client()
    applications = []
    selected_application_id = (request.GET.get("application_id", "") or "").strip()
    selected_application = None
    messages_rows = []
    unread_notifications_count = 0
    unread_chat_count = 0
    change_detail_batches = []

    if supabase:
        try:
            applications = _load_user_application_rows(supabase, applicant_email, 200)
            unread_notifications_count = _count_unread_notifications(
                _load_user_notifications(supabase, applicant_email, 50)
            )
            unread_chat_count = _count_unread_admin_replies(supabase, applicant_email)
        except Exception as exc:
            messages.error(request, f"Unable to load your applications: {exc}")
            applications = []

        try:
            change_detail_rows = _load_change_detail_request_rows(
                supabase, status_filter="all", applicant_email=applicant_email
            )
            change_detail_batches = _group_change_detail_batches(change_detail_rows)
            for batch in change_detail_batches:
                batch["status_display"] = _change_detail_status_label(batch)
                batch["tracking"] = _build_change_detail_tracking(batch)
        except Exception:
            change_detail_batches = []

        if applications:
            company_names = [str(row.get("company_name", "") or "") for row in applications]
            documents_by_company = _load_documents_for_applications(supabase, applicant_email, company_names)
            payments_by_company = _load_payments_for_companies(supabase, applicant_email, company_names)
            _attach_invoice_details_to_application_rows(applications, payments_by_company)
            for row in applications:
                company_key = (str(row.get("company_name", "") or "")).strip().lower()
                docs_for_row = documents_by_company.get(company_key, [])
                row["documents"] = docs_for_row
                row["documents_count"] = len(docs_for_row)
                row["tracking"] = _build_application_tracking(row)

        if not selected_application_id and applications:
            selected_application_id = str(applications[0].get("id") or "")
        selected_application = next((row for row in applications if str(row.get("id")) == selected_application_id), None)
        if selected_application:
            try:
                supabase.table("portal_application_messages").update(
                    {"is_read_by_user": True, "updated_at": timezone.now().isoformat()}
                ).eq("application_id", selected_application_id).eq("applicant_email", applicant_email).eq(
                    "sender_role", "admin"
                ).eq("is_read_by_user", False).execute()
                messages_rows = _load_application_messages(supabase, selected_application_id, 300)
            except Exception as exc:
                messages.error(request, f"Could not load chat messages: {exc}")
    else:
        messages.warning(request, "Supabase is not configured.")

    return render(
        request,
        "user-applications.html",
        {
            "applications": applications,
            "selected_application": selected_application,
            "selected_application_id": selected_application_id,
            "chat_messages": messages_rows,
            "unread_notifications_count": unread_notifications_count,
            "unread_chat_count": unread_chat_count,
            "applications_tracking": {
                **{str(row.get("id") or ""): row.get("tracking", {}) for row in applications},
                **{str(batch.get("batch_id") or ""): batch.get("tracking", {}) for batch in change_detail_batches},
            },
            "change_detail_batches": change_detail_batches,
            **_build_user_applications_chart_data(applications),
        },
    )


def user_application_message_send(request):
    if request.method != "POST":
        return JsonResponse({"ok": False, "error": "Method not allowed."}, status=405)
    if not request.user.is_authenticated:
        return JsonResponse({"ok": False, "error": "Authentication required."}, status=403)
    if request.session.get("is_portal_admin"):
        return JsonResponse({"ok": False, "error": "Admins should use admin inbox."}, status=403)

    application_id = (request.POST.get("application_id", "") or "").strip()
    message_text = (request.POST.get("message_text", "") or "").strip()
    if not application_id or not message_text:
        return JsonResponse({"ok": False, "error": "Application and message are required."}, status=400)
    if len(message_text) > 2000:
        return JsonResponse({"ok": False, "error": "Message is too long."}, status=400)

    applicant_email = (request.user.email or request.user.username).strip().lower()
    supabase = get_service_supabase_client()
    if not supabase:
        return JsonResponse({"ok": False, "error": "Supabase is not configured."}, status=500)

    try:
        app_resp = (
            supabase.table("company_applications")
            .select("id,company_name")
            .eq("id", application_id)
            .eq("applicant_email", applicant_email)
            .limit(1)
            .execute()
        )
        app_row = (app_resp.data or [None])[0]
        if not app_row:
            return JsonResponse({"ok": False, "error": "Application not found."}, status=404)
        now_iso = timezone.now().isoformat()
        supabase.table("portal_application_messages").insert(
            {
                "application_id": application_id,
                "applicant_email": applicant_email,
                "company_name": app_row.get("company_name", "-"),
                "sender_email": applicant_email,
                "sender_role": "user",
                "message_text": message_text,
                "is_read_by_user": True,
                "is_read_by_admin": False,
                "created_at": now_iso,
                "updated_at": now_iso,
            }
        ).execute()
        return JsonResponse({"ok": True})
    except Exception as exc:
        return JsonResponse({"ok": False, "error": str(exc)}, status=500)


def user_application_messages_feed(request):
    if request.method != "GET":
        return JsonResponse({"ok": False, "error": "Method not allowed."}, status=405)
    if not request.user.is_authenticated:
        return JsonResponse({"ok": False, "error": "Authentication required."}, status=403)
    if request.session.get("is_portal_admin"):
        return JsonResponse({"ok": False, "error": "Admin not supported here."}, status=403)

    application_id = (request.GET.get("application_id", "") or "").strip()
    if not application_id:
        return JsonResponse({"ok": False, "error": "Application id is required."}, status=400)

    applicant_email = (request.user.email or request.user.username).strip().lower()
    supabase = get_service_supabase_client()
    if not supabase:
        return JsonResponse({"ok": False, "error": "Supabase is not configured."}, status=500)

    try:
        app_resp = (
            supabase.table("company_applications")
            .select("id")
            .eq("id", application_id)
            .eq("applicant_email", applicant_email)
            .limit(1)
            .execute()
        )
        if not (app_resp.data or []):
            return JsonResponse({"ok": False, "error": "Application not found."}, status=404)
        supabase.table("portal_application_messages").update(
            {"is_read_by_user": True, "updated_at": timezone.now().isoformat()}
        ).eq("application_id", application_id).eq("applicant_email", applicant_email).eq("sender_role", "admin").eq(
            "is_read_by_user", False
        ).execute()
        rows = _load_application_messages(supabase, application_id, 300)
        unread_chat_count = _count_unread_admin_replies(supabase, applicant_email)
        return JsonResponse({"ok": True, "messages": rows, "unread_chat_count": unread_chat_count})
    except Exception as exc:
        return JsonResponse({"ok": False, "error": str(exc)}, status=500)


def user_application_edit_start(request):
    if request.method != "GET":
        return redirect("user_applications")
    if not request.user.is_authenticated:
        messages.error(request, "Please login to continue.")
        return redirect("account")
    if request.session.get("is_portal_admin"):
        return redirect("admin_dashboard")

    application_id = (request.GET.get("application_id", "") or "").strip()
    if not application_id:
        messages.error(request, "Application id is required.")
        return redirect("user_applications")

    applicant_email = (request.user.email or request.user.username).strip().lower()
    supabase = get_service_supabase_client()
    if not supabase:
        messages.error(request, "Supabase is not configured.")
        return redirect("user_applications")

    try:
        app_resp = (
            supabase.table("company_applications")
            .select("id,company_name,application_status,form_payload")
            .eq("id", application_id)
            .eq("applicant_email", applicant_email)
            .limit(1)
            .execute()
        )
        app_row = (app_resp.data or [None])[0] or {}
        if not app_row:
            messages.error(request, "Application not found.")
            return redirect("user_applications")
        app_status = (app_row.get("application_status", "") or "").strip().lower()
        if app_status not in {"needs_edit", "returned_for_edit"}:
            messages.warning(request, "This application is not currently marked for edits.")
            return redirect("user_applications")

        return redirect(f"{reverse('user_application_edit')}?application_id={application_id}")
    except Exception as exc:
        messages.error(request, f"Could not start edit: {exc}")
        return redirect("user_applications")


def _flatten_payload_for_user_edit(payload, prefix=""):
    fields = {}
    if isinstance(payload, dict):
        for key, value in payload.items():
            child_prefix = f"{prefix}.{key}" if prefix else str(key)
            fields.update(_flatten_payload_for_user_edit(value, child_prefix))
        return fields
    if isinstance(payload, list):
        for index, item in enumerate(payload):
            child_prefix = f"{prefix}[{index}]"
            fields.update(_flatten_payload_for_user_edit(item, child_prefix))
        return fields
    if payload is None:
        fields[prefix] = ""
    elif isinstance(payload, bool):
        fields[prefix] = "yes" if payload else "no"
    else:
        fields[prefix] = str(payload)
    return fields


_USER_EDIT_PROTECTED_SUBSTRINGS = (
    "payment", "amount", "paid", "currency", "reference",
    "verified", "verification", "accounts_verification",
    "admin_review_feedback", "admin_review", "admin_note",
    "business_registration_code", "registration_code",
    "business_type", "source_form_fields",
    "submitted_at", "reviewed_at", "application_status",
    "csrfmiddlewaretoken", "action_name",
    "payment_status", "payment_reference", "payment_amount",
    "bop_reference_number",
    "_tin", ".tin",
)


def _is_user_editable_key(field_key: str) -> bool:
    if not field_key:
        return False
    key_lower = field_key.lower()
    for token in _USER_EDIT_PROTECTED_SUBSTRINGS:
        if token in key_lower:
            return False
    return True


_USER_EDIT_SECTION_DEFS = [
    ("Business Details", [
        "sole_business_name", "sole_business_activity_description", "sole_date_commencement",
        "sole_isic_code_1", "sole_isic_code_2", "sole_isic_code_3", "sole_isic_codes_json", "sole_primary_isic_code",
        "partnership_name", "part_business_activity_description", "part_date_commencement",
        "part_isic_code_1", "part_isic_code_2", "part_isic_code_3", "part_isic_codes_json", "part_primary_isic_code",
        "g3b_company_name",
        "g_company_name", "g_business_activity_description", "g_date_commencement",
        "g_isic_code_1", "g_isic_code_2", "g_isic_code_3", "g_isic_code_4", "g_isic_codes_json", "g_primary_isic_code",
        "cls_company_name",
        "business_details", "partnership_details", "company_details",
        "sectionA",
    ]),
    ("Business Sectors", [
        "sole_sector_", "part_sector_", "g_sector_", "nature_",
        "sectors", "generalNatureOfBusiness",
    ]),
    ("Registered Office Address", [
        "sole_registered_", "part_registered_", "g_registered_", "registered_",
        "registered_office", "sectionB_registeredOffice",
    ]),
    ("Principal Place of Business", [
        "principal_", "principal_place", "sectionC_principalPlace",
    ]),
    ("Postal Address", [
        "postal_", "sole_postal_", "part_postal_", "g_postal_",
        "postal_address", "sectionE_postalAddress",
    ]),
    ("Contact Information", [
        "sole_phone_", "sole_mobile_", "sole_email",
        "part_phone_", "part_mobile_", "part_fax", "part_email", "part_website",
        "g_phone_", "g_mobile_", "g_fax", "g_email", "g_website",
        "company_phone", "company_mobile", "company_fax", "company_email", "company_website",
        "contact_information", "sectionF_contacts",
    ]),
    ("Proprietor / Applicant Details", [
        "sole_title", "sole_first_name", "sole_middle_name", "sole_last_name",
        "sole_gender", "sole_dob", "sole_occupation", "sole_country", "sole_signature_data",
        "proprietor_details",
    ]),
    ("Partners", [
        "partner1_", "partner2_", "part_partner", "partnership_partner",
        "partners",
    ]),
    ("Beneficial Owners", [
        "bo", "beneficial_owners_count", "beneficialOwners", "sectionG_beneficialOwners",
    ]),
    ("Directors", [
        "director1_", "director2_", "director_", "directors",
    ]),
    ("Subscribers / Members", [
        "subscriber", "member_", "g_member_", "subscribers", "members",
    ]),
    ("MSME Details", [
        "sole_revenue_envisaged", "sole_employees_envisaged",
        "part_revenue_envisaged", "part_employees_envisaged",
        "g_revenue_envisaged", "g_employees_envisaged", "g_bop_option",
        "msme_details", "msmeDetails",
    ]),
]


def _prettify_user_edit_label(field_key: str) -> str:
    key = (field_key or "").strip()
    if not key:
        return "-"
    for strip_prefix in ("sole_", "part_", "partnership_", "g_", "company_"):
        if key.startswith(strip_prefix):
            key = key[len(strip_prefix):]
            break
    key = key.replace("sectionA_", "").replace("sectionB_", "").replace("sectionC_", "")
    key = key.replace("sectionE_", "").replace("sectionF_", "")
    key = re.sub(r"([a-z])([A-Z])", r"\1 \2", key)
    key = key.replace("_", " ").replace(".", " ").replace("[", " ").replace("]", "")
    parts = [p for p in key.split(" ") if p]
    return " ".join(part.capitalize() for part in parts) or field_key


def _parse_isic_codes_from_json(raw_value: str) -> list[str]:
    raw_text = (raw_value or "").strip()
    if not raw_text:
        return []
    try:
        parsed = json.loads(raw_text)
    except (ValueError, TypeError):
        return []
    if not isinstance(parsed, list):
        return []

    codes: list[str] = []
    seen: set[str] = set()
    for item in parsed:
        if isinstance(item, dict):
            code = str(item.get("code", "") or "").strip()
        else:
            code = str(item or "").strip()
        if not code or code in seen:
            continue
        seen.add(code)
        codes.append(code)
    return codes


def _collect_isic_selection(post_data, *, json_field: str, primary_field: str, legacy_fields: list[str], max_codes: int) -> dict:
    selected_codes = _parse_isic_codes_from_json((post_data.get(json_field, "") or ""))
    seen = set(selected_codes)
    for field_name in legacy_fields:
        candidate = (post_data.get(field_name, "") or "").strip()
        if candidate and candidate not in seen:
            selected_codes.append(candidate)
            seen.add(candidate)

    if max_codes > 0:
        selected_codes = selected_codes[:max_codes]

    primary_code = (post_data.get(primary_field, "") or "").strip()
    if primary_code and primary_code not in selected_codes:
        primary_code = ""
    if not primary_code and selected_codes:
        primary_code = selected_codes[0]

    normalized_slots = selected_codes + [""] * max(0, max_codes - len(selected_codes))
    return {
        "selected_codes": selected_codes,
        "primary_code": primary_code,
        "slots": normalized_slots[:max_codes],
    }


def _upsert_application_isic_codes(
    *,
    supabase,
    applicant_email: str,
    company_name: str,
    business_type: str,
    selected_codes: list[str],
    primary_code: str,
) -> None:
    if not supabase:
        return
    try:
        (
            supabase.table("company_application_isic_codes")
            .delete()
            .eq("applicant_email", applicant_email)
            .eq("company_name", company_name)
            .eq("business_type", business_type)
            .execute()
        )
        rows = []
        for index, code in enumerate(selected_codes):
            if not code:
                continue
            rows.append(
                {
                    "applicant_email": applicant_email,
                    "company_name": company_name,
                    "business_type": business_type,
                    "isic_code": code,
                    "is_primary": code == primary_code,
                    "sort_order": index + 1,
                }
            )
        if rows:
            supabase.table("company_application_isic_codes").insert(rows).execute()
    except Exception as exc:
        logger.warning("Unable to sync company_application_isic_codes: %s", exc)


_GHANA_REGIONS = [
    "Ahafo Region", "Ashanti Region", "Bono Region", "Bono East Region",
    "Central Region", "Eastern Region", "Greater Accra Region",
    "Northern Region", "North East Region", "Oti Region",
    "Savannah Region", "Upper East Region", "Upper West Region",
    "Volta Region", "Western Region", "Western North Region",
]

_GHANA_REGION_DISTRICTS = {
    "Ahafo Region": ["Asunafo North Municipal", "Asunafo South District", "Asutifi North District", "Asutifi South District", "Tano North Municipal", "Tano South Municipal"],
    "Ashanti Region": ["Kumasi Metropolitan", "Asokore Mampong Municipal", "Oforikrom Municipal", "Suame Municipal", "Kwadaso Municipal", "Old Tafo Municipal", "Asokwa Municipal", "Ejisu Municipal", "Juaben Municipal", "Bekwai Municipal", "Obuasi Municipal", "Obuasi East District", "Bosomtwe District", "Atwima Kwanwoma District", "Atwima Mponua District", "Atwima Nwabiagya North District", "Atwima Nwabiagya South Municipal", "Afigya Kwabre North District", "Afigya Kwabre South District", "Sekyere Central District", "Sekyere East District", "Sekyere Kumawu District", "Sekyere South District", "Offinso Municipal", "Offinso North District", "Mampong Municipal", "Asante Akim Central Municipal", "Asante Akim North District", "Asante Akim South Municipal", "Amansie Central District", "Amansie West District", "Amansie South District", "Adansi North District", "Adansi South District", "Ahafo Ano North Municipal", "Ahafo Ano South West District", "Ahafo Ano South East District", "Ejura Sekyedumase Municipal", "Kwabre East Municipal", "Akrofuom District"],
    "Bono Region": ["Banda District", "Berekum East Municipal", "Berekum West District", "Dormaa Central Municipal", "Dormaa East District", "Dormaa West District", "Jaman North District", "Jaman South Municipal", "Sunyani Municipal", "Sunyani West District", "Tain District", "Wenchi Municipal"],
    "Bono East Region": ["Atebubu-Amantin Municipal", "Kintampo North Municipal", "Kintampo South District", "Nkoranza North District", "Nkoranza South Municipal", "Pru East District", "Pru West District", "Sene East District", "Sene West District", "Techiman Municipal", "Techiman North District"],
    "Central Region": ["Cape Coast Metropolitan", "Abura/Asebu/Kwamankese District", "Agona East District", "Agona West Municipal", "Ajumako Enyan Essiam District", "Assin Central Municipal", "Assin North District", "Assin South District", "Awutu Senya East Municipal", "Awutu Senya West District", "Effutu Municipal", "Ekumfi District", "Gomoa East District", "Gomoa West District", "Komenda/Edina/Eguafo/Abirem Municipal", "Mfantseman Municipal", "Twifo Atti Morkwa District", "Twifo Hemang Lower Denkyira District", "Upper Denkyira East Municipal", "Upper Denkyira West District"],
    "Eastern Region": ["New Juaben South Municipal", "New Juaben North Municipal", "Akuapem North Municipal", "Akuapem South Municipal", "Akyemansa District", "Asene Manso Akroso District", "Atiwa East District", "Atiwa West District", "Ayensuano District", "Birim Central Municipal", "Birim North District", "Birim South District", "Denkyembour District", "Fanteakwa North District", "Fanteakwa South District", "Kwaebibirem Municipal", "Kwahu Afram Plains North District", "Kwahu Afram Plains South District", "Kwahu East District", "Kwahu South District", "Kwahu West Municipal", "Lower Manya Krobo Municipal", "Upper Manya Krobo District", "Nsawam Adoagyiri Municipal", "Okere District", "Suhum Municipal", "Upper West Akim District", "West Akim Municipal", "Yilo Krobo Municipal"],
    "Greater Accra Region": ["Accra Metropolitan", "Tema Metropolitan", "Tema West Municipal", "Ablekuma Central Municipal", "Ablekuma North Municipal", "Ablekuma West Municipal", "Ayawaso Central Municipal", "Ayawaso East Municipal", "Ayawaso North Municipal", "Ayawaso West Municipal", "Ga Central Municipal", "Ga East Municipal", "Ga North Municipal", "Ga South Municipal", "Ga West Municipal", "Kpone Katamanso Municipal", "Krowor Municipal", "La Dade Kotopon Municipal", "La Nkwantanang Madina Municipal", "Ledzokuku Municipal", "Ningo Prampram District", "Ada East District", "Ada West District", "Okaikwei North Municipal", "Shai Osudoku District", "Weija Gbawe Municipal"],
    "Northern Region": ["Tamale Metropolitan", "Sagnarigu Municipal", "Kumbungu District", "Tolon District", "Yendi Municipal", "Gushegu Municipal", "Karaga District", "Saboba District", "Tatale Sanguli District", "Mion District", "Nanton District", "Nanumba North Municipal", "Nanumba South District", "Zabzugu District"],
    "North East Region": ["Bunkpurugu-Nyankpanduri District", "Chereponi District", "East Mamprusi Municipal", "Mamprugu Moagduri District", "West Mamprusi Municipal", "Yunyoo-Nasuan District"],
    "Oti Region": ["Biakoye District", "Jasikan District", "Kadjebi District", "Krachi East Municipal", "Krachi Nchumuru District", "Krachi West District", "Nkwanta North District", "Nkwanta South Municipal", "Guan District"],
    "Savannah Region": ["Bole District", "Central Gonja District", "East Gonja Municipal", "North Gonja District", "North East Gonja District", "Sawla Tuna Kalba District", "West Gonja Municipal"],
    "Upper East Region": ["Bolgatanga Municipal", "Bawku Municipal", "Bawku West District", "Binduri District", "Bongo District", "Garu District", "Kassena Nankana Municipal", "Kassena Nankana West District", "Nabdam District", "Pusiga District", "Talensi District", "Tempane District"],
    "Upper West Region": ["Wa Municipal", "Wa East District", "Wa West District", "Jirapa Municipal", "Lawra Municipal", "Nadowli Kaleo District", "Lambussie District", "Daffiama Bussie Issa District", "Sissala East Municipal", "Sissala West District", "Nandom Municipal"],
    "Volta Region": ["Ho Municipal", "Ho West District", "Adaklu District", "Afadzato South District", "Agotime Ziope District", "Akatsi North District", "Akatsi South District", "Anloga District", "Central Tongu District", "Hohoe Municipal", "Keta Municipal", "Ketu North Municipal", "Ketu South Municipal", "North Tongu District", "South Tongu District"],
    "Western Region": ["Sekondi Takoradi Metropolitan", "Shama District", "Wassa East District", "Wassa Amenfi Central District", "Wassa Amenfi East Municipal", "Wassa Amenfi West Municipal", "Ellembelle District", "Jomoro Municipal", "Nzema East Municipal", "Prestea Huni Valley Municipal", "Tarkwa Nsuaem Municipal", "Ahanta West Municipal"],
    "Western North Region": ["Sefwi Wiawso Municipal", "Bibiani Anhwiaso Bekwai Municipal", "Bodi District", "Juaboso District", "Suaman District", "Aowin Municipal", "Akontombra District"],
}


_USER_EDIT_FIELD_TYPES = {
    "title": {"type": "select", "options": ["Mr", "Mrs", "Miss", "Ms", "Dr"]},
    "gender": {"type": "select", "options": ["Male", "Female"]},
    "ownership": {"type": "select", "options": ["Rented", "Owner Occupied", "Free Use"]},
    "part_rented": {"type": "select", "options": ["No", "Yes"]},
    "partRentedIfOwnerOccupied": {"type": "select", "options": ["No", "Yes"]},
    "resident": {"type": "select", "options": ["Yes", "No"]},
    "bop_option": {"type": "select", "options": ["Apply for BOP Now", "Apply for BOP Later", "Already have BOP"]},
    "region": {"type": "select", "options": _GHANA_REGIONS},
    "district": {"type": "select", "options": []},
    "dob": {"type": "date"},
    "date_of_birth": {"type": "date"},
    "dateOfBirth": {"type": "date"},
    "date_commencement": {"type": "date"},
    "date_of_commencement": {"type": "date"},
}


def _user_edit_field_type(field_key: str) -> dict:
    key = (field_key or "").strip()
    if not key:
        return {"type": "text"}

    leaf = key
    if "." in leaf:
        leaf = leaf.rsplit(".", 1)[-1]
    if "_" in leaf:
        parts_for_match = [leaf]
        while "_" in leaf:
            leaf = leaf.split("_", 1)[1]
            parts_for_match.append(leaf)
    else:
        parts_for_match = [leaf]

    for candidate in parts_for_match + [key]:
        if candidate in _USER_EDIT_FIELD_TYPES:
            return _USER_EDIT_FIELD_TYPES[candidate]
    return {"type": "text"}


def _build_user_edit_field_dict(key, value):
    field_type_info = _user_edit_field_type(key)
    key_lower = (key or "").lower()
    field_role = "region" if "region" in key_lower else ("district" if "district" in key_lower else "")
    district_region_key = ""
    if field_role == "district":
        district_region_key = re.sub(r"district", "region", key, flags=re.IGNORECASE)
    return {
        "name": key,
        "label": _prettify_user_edit_label(key),
        "value": value,
        "input_type": field_type_info.get("type", "text"),
        "options": field_type_info.get("options", []),
        "field_role": field_role,
        "district_region_key": district_region_key,
    }


def _build_user_edit_sections(raw_fields: dict):
    editable = {
        key: value
        for key, value in (raw_fields or {}).items()
        if _is_user_editable_key(key)
    }
    remaining_keys = set(editable.keys())
    sections = []

    for section_title, prefixes in _USER_EDIT_SECTION_DEFS:
        section_items = []
        for field_key in sorted(remaining_keys):
            matched = False
            for prefix in prefixes:
                if prefix.endswith("_"):
                    if field_key.startswith(prefix) or f".{prefix}" in field_key:
                        matched = True
                        break
                else:
                    if (
                        field_key == prefix
                        or field_key.startswith(f"{prefix}_")
                        or field_key.startswith(f"{prefix}.")
                        or field_key.startswith(f"{prefix}[")
                        or f".{prefix}." in field_key
                        or f".{prefix}[" in field_key
                    ):
                        matched = True
                        break
            if matched:
                section_items.append(field_key)
        if section_items:
            sections.append(
                (
                    section_title,
                    [_build_user_edit_field_dict(key, editable[key]) for key in section_items],
                )
            )
            remaining_keys -= set(section_items)

    if remaining_keys:
        sections.append(
            (
                "Other Information",
                [_build_user_edit_field_dict(key, editable[key]) for key in sorted(remaining_keys)],
            )
        )
    return sections


def user_application_edit(request):
    if not request.user.is_authenticated:
        messages.error(request, "Please login to continue.")
        return redirect("account")
    if request.session.get("is_portal_admin"):
        return redirect("admin_dashboard")

    application_id = (request.GET.get("application_id", "") or request.POST.get("application_id", "") or "").strip()
    if not application_id:
        messages.error(request, "Application id is required.")
        return redirect("user_applications")

    applicant_email = (request.user.email or request.user.username).strip().lower()
    supabase = get_service_supabase_client()
    if not supabase:
        messages.error(request, "Supabase is not configured.")
        return redirect("user_applications")

    try:
        app_resp = (
            supabase.table("company_applications")
            .select("id,company_name,business_type,application_status,form_payload")
            .eq("id", application_id)
            .eq("applicant_email", applicant_email)
            .limit(1)
            .execute()
        )
        app_row = (app_resp.data or [None])[0] or {}
        if not app_row:
            messages.error(request, "Application not found.")
            return redirect("user_applications")
        app_status = (app_row.get("application_status", "") or "").strip().lower()
        if app_status not in {"needs_edit", "returned_for_edit"}:
            messages.warning(request, "This application is not currently marked for edits.")
            return redirect("user_applications")
    except Exception as exc:
        messages.error(request, f"Unable to load application: {exc}")
        return redirect("user_applications")

    form_payload = app_row.get("form_payload", {}) or {}
    source_fields = form_payload.get("source_form_fields", {}) or {}
    editable_fields = source_fields if source_fields else _flatten_payload_for_user_edit(form_payload)
    if not isinstance(editable_fields, dict):
        editable_fields = {}

    company_name = (app_row.get("company_name", "") or "").strip()
    business_type = (
        (app_row.get("business_type", "") or "").strip()
        or (form_payload.get("business_type", "") or "").strip()
        or "-"
    )

    existing_docs = []
    try:
        docs_resp = (
            supabase.table("company_registration_documents")
            .select("document_key,document_label,file_name,storage_path,bucket_name")
            .eq("applicant_email", applicant_email)
            .eq("company_name", company_name)
            .execute()
        )
        for doc in (docs_resp.data or []):
            doc_key = (doc.get("document_key", "") or "").strip()
            if not doc_key:
                continue
            existing_docs.append(
                {
                    "key": doc_key,
                    "label": (doc.get("document_label", "") or "").strip() or "Uploaded document",
                    "file_name": (doc.get("file_name", "") or "").strip() or "Uploaded file",
                    "bucket_name": (doc.get("bucket_name", "") or "").strip() or "registration_docs",
                    "download_url": build_download_url(
                        supabase,
                        doc.get("storage_path", ""),
                        bucket_name=(doc.get("bucket_name", "") or "").strip() or "registration_docs",
                    ),
                }
            )
    except Exception:
        existing_docs = []

    if request.method == "POST":
        updated_fields = dict(form_payload.get("source_form_fields", {}) or {})
        for key, value in request.POST.items():
            if not key.startswith("edit__"):
                continue
            field_name = key[6:]
            if not field_name or not _is_user_editable_key(field_name):
                continue
            updated_fields[field_name] = (value or "").strip()

        if not updated_fields:
            messages.error(request, "No editable fields were submitted.")
            return redirect(f"{reverse('user_application_edit')}?application_id={application_id}")

        resolved_company_name = (
            updated_fields.get("sole_business_name", "").strip()
            or updated_fields.get("partnership_name", "").strip()
            or updated_fields.get("g3b_company_name", "").strip()
            or updated_fields.get("g_company_name", "").strip()
            or updated_fields.get("cls_company_name", "").strip()
            or company_name
        )

        updated_payload = dict(form_payload)
        updated_payload["source_form_fields"] = updated_fields

        try:
            supabase.table("company_applications").update(
                {
                    "company_name": resolved_company_name,
                    "form_payload": updated_payload,
                    "application_status": "review",
                    "reviewed_at": None,
                }
            ).eq("id", application_id).eq("applicant_email", applicant_email).execute()
        except Exception as exc:
            messages.error(request, f"Could not save edits: {exc}")
            return redirect(f"{reverse('user_application_edit')}?application_id={application_id}")

        old_company_name = company_name
        if resolved_company_name and old_company_name and resolved_company_name.strip().lower() != old_company_name.strip().lower():
            try:
                for table_name in (
                    "company_application_payments",
                    "company_registration_documents",
                    "company_application_drafts",
                ):
                    supabase.table(table_name).update({"company_name": resolved_company_name}).eq(
                        "applicant_email", applicant_email
                    ).eq("company_name", old_company_name).execute()
            except Exception:
                pass

        allowed_extensions = {".pdf", ".png", ".jpg", ".jpeg", ".webp"}
        if request.FILES:
            company_slug = resolved_company_name.lower().replace(" ", "-")
            for doc in existing_docs:
                file_key = f"replace_doc__{doc['key']}"
                if file_key not in request.FILES:
                    continue
                uploaded_file = request.FILES[file_key]
                ext = Path(uploaded_file.name).suffix.lower()
                content_type = (uploaded_file.content_type or "").lower()
                is_pdf = content_type == "application/pdf" or ext == ".pdf"
                is_image = content_type.startswith("image/") or ext in {".png", ".jpg", ".jpeg", ".webp"}
                if ext not in allowed_extensions or not (is_pdf or is_image):
                    messages.error(request, f"{doc['label']} must be JPG, JPEG, PNG, WEBP, or PDF.")
                    return redirect(f"{reverse('user_application_edit')}?application_id={application_id}")
                storage_path = f"{applicant_email}/{company_slug}/{doc['key']}_{uuid4().hex}{ext}"
                try:
                    supabase.storage.from_(doc["bucket_name"]).upload(
                        path=storage_path,
                        file=uploaded_file.read(),
                        file_options={
                            "content-type": uploaded_file.content_type or "application/octet-stream",
                            "upsert": "false",
                        },
                    )
                    supabase.table("company_registration_documents").upsert(
                        {
                            "applicant_email": applicant_email,
                            "company_name": resolved_company_name,
                            "document_key": doc["key"],
                            "document_label": doc["label"],
                            "file_name": uploaded_file.name,
                            "storage_path": storage_path,
                            "content_type": uploaded_file.content_type or "application/octet-stream",
                            "file_size": uploaded_file.size,
                            "uploaded_at": timezone.now().isoformat(),
                            "bucket_name": doc["bucket_name"],
                        },
                        on_conflict="applicant_email,company_name,document_key",
                    ).execute()
                except Exception as exc:
                    messages.error(request, f"Could not replace file {doc['label']}: {exc}")
                    return redirect(f"{reverse('user_application_edit')}?application_id={application_id}")

        messages.success(request, "Application updated and resubmitted for review.")
        return redirect("user_applications")

    edit_sections = _build_user_edit_sections(editable_fields)

    return render(
        request,
        "user-application-edit.html",
        {
            "application_id": application_id,
            "company_name": company_name,
            "business_type": business_type,
            "edit_sections": edit_sections,
            "existing_docs": existing_docs,
            "ghana_region_districts_json": json.dumps(_GHANA_REGION_DISTRICTS),
        },
    )


def admin_application_messages(request):
    if not _is_portal_admin(request):
        messages.error(request, "Admin access required.")
        return redirect("account")

    supabase = get_service_supabase_client()
    applications = []
    selected_application_id = (request.GET.get("application_id", "") or "").strip()
    selected_application = None
    messages_rows = []
    unread_user_chat_count = 0
    if supabase:
        try:
            app_resp = (
                supabase.table("company_applications")
                .select("id,company_name,applicant_email,application_status,submitted_at")
                .order("submitted_at", desc=True)
                .limit(300)
                .execute()
            )
            unread_resp = (
                supabase.table("portal_application_messages")
                .select("application_id")
                .eq("sender_role", "user")
                .eq("is_read_by_admin", False)
                .execute()
            )
            unread_by_app = Counter(str(row.get("application_id")) for row in (unread_resp.data or []) if row.get("application_id"))
            for item in (app_resp.data or []):
                app_id = str(item.get("id") or "")
                applications.append(
                    {
                        "id": app_id,
                        "company_name": item.get("company_name", "-"),
                        "applicant_email": (item.get("applicant_email", "") or "").strip().lower(),
                        "status": item.get("application_status", "pending"),
                        "submitted_at": format_datetime(item.get("submitted_at")),
                        "unread_user_messages": unread_by_app.get(app_id, 0),
                    }
                )
            unread_user_chat_count = _count_unread_user_messages_for_admin(supabase)
        except Exception as exc:
            messages.error(request, f"Unable to load admin inbox: {exc}")

        if not selected_application_id and applications:
            selected_application_id = str(applications[0].get("id") or "")
        selected_application = next((row for row in applications if str(row.get("id")) == selected_application_id), None)
        if selected_application:
            try:
                supabase.table("portal_application_messages").update(
                    {"is_read_by_admin": True, "updated_at": timezone.now().isoformat()}
                ).eq("application_id", selected_application_id).eq("sender_role", "user").eq(
                    "is_read_by_admin", False
                ).execute()
                messages_rows = _load_application_messages(supabase, selected_application_id, 300)
            except Exception as exc:
                messages.error(request, f"Could not load thread: {exc}")
    else:
        messages.warning(request, "Supabase is not configured.")

    return render(
        request,
        "admin-application-messages.html",
        {
            "applications": applications,
            "selected_application": selected_application,
            "selected_application_id": selected_application_id,
            "chat_messages": messages_rows,
            "unread_user_chat_count": unread_user_chat_count,
        },
    )


def admin_application_message_send(request):
    if request.method != "POST":
        return JsonResponse({"ok": False, "error": "Method not allowed."}, status=405)
    if not _is_portal_admin(request):
        return JsonResponse({"ok": False, "error": "Admin access required."}, status=403)

    application_id = (request.POST.get("application_id", "") or "").strip()
    message_text = (request.POST.get("message_text", "") or "").strip()
    if not application_id or not message_text:
        return JsonResponse({"ok": False, "error": "Application and message are required."}, status=400)
    if len(message_text) > 2000:
        return JsonResponse({"ok": False, "error": "Message is too long."}, status=400)

    supabase = get_service_supabase_client()
    if not supabase:
        return JsonResponse({"ok": False, "error": "Supabase is not configured."}, status=500)

    try:
        app_resp = (
            supabase.table("company_applications")
            .select("id,company_name,applicant_email")
            .eq("id", application_id)
            .limit(1)
            .execute()
        )
        app_row = (app_resp.data or [None])[0]
        if not app_row:
            return JsonResponse({"ok": False, "error": "Application not found."}, status=404)
        now_iso = timezone.now().isoformat()
        supabase.table("portal_application_messages").insert(
            {
                "application_id": application_id,
                "applicant_email": (app_row.get("applicant_email", "") or "").strip().lower(),
                "company_name": app_row.get("company_name", "-"),
                "sender_email": (request.user.email or request.user.username).strip().lower(),
                "sender_role": "admin",
                "message_text": message_text,
                "is_read_by_user": False,
                "is_read_by_admin": True,
                "created_at": now_iso,
                "updated_at": now_iso,
            }
        ).execute()
        return JsonResponse({"ok": True})
    except Exception as exc:
        return JsonResponse({"ok": False, "error": str(exc)}, status=500)


def admin_application_messages_feed(request):
    if request.method != "GET":
        return JsonResponse({"ok": False, "error": "Method not allowed."}, status=405)
    if not _is_portal_admin(request):
        return JsonResponse({"ok": False, "error": "Admin access required."}, status=403)

    application_id = (request.GET.get("application_id", "") or "").strip()
    if not application_id:
        return JsonResponse({"ok": False, "error": "Application id is required."}, status=400)

    supabase = get_service_supabase_client()
    if not supabase:
        return JsonResponse({"ok": False, "error": "Supabase is not configured."}, status=500)

    try:
        app_resp = supabase.table("company_applications").select("id").eq("id", application_id).limit(1).execute()
        if not (app_resp.data or []):
            return JsonResponse({"ok": False, "error": "Application not found."}, status=404)
        supabase.table("portal_application_messages").update(
            {"is_read_by_admin": True, "updated_at": timezone.now().isoformat()}
        ).eq("application_id", application_id).eq("sender_role", "user").eq("is_read_by_admin", False).execute()
        rows = _load_application_messages(supabase, application_id, 300)
        unread_user_chat_count = _count_unread_user_messages_for_admin(supabase)
        return JsonResponse({"ok": True, "messages": rows, "unread_user_chat_count": unread_user_chat_count})
    except Exception as exc:
        return JsonResponse({"ok": False, "error": str(exc)}, status=500)


def admin_statistics(request):
    if not _is_portal_admin(request):
        messages.error(request, "Admin access required.")
        return redirect("account")

    supabase = get_service_supabase_client()
    if not supabase:
        messages.warning(request, "Supabase is not configured.")
        return render(
            request,
            "admin-statistics.html",
            {
                "kpis": {"total": 0, "pending": 0, "approved": 0, "rejected": 0, "approval_rate": 0},
                "status_rows": [],
                "monthly_rows": [],
                "nature_rows": [],
                "recent_rows": [],
            },
        )

    try:
        rows = _load_company_application_rows(supabase)
    except Exception as exc:
        messages.error(request, f"Unable to load analytics: {_format_supabase_request_error(exc)}")
        rows = []

    status_counter = Counter()
    nature_counter = Counter()
    month_counter = Counter()
    normalized_rows = []

    for item in rows:
        status = (item.get("application_status", "pending") or "pending").strip().lower()
        status_counter[status] += 1

        submitted_raw = item.get("submitted_at", "") or ""
        parsed_dt = None
        if submitted_raw:
            try:
                parsed_dt = datetime.fromisoformat(str(submitted_raw).replace("Z", "+00:00"))
            except Exception:
                parsed_dt = None
        month_key = parsed_dt.strftime("%Y-%m") if parsed_dt else "unknown"
        month_label = parsed_dt.strftime("%b %Y") if parsed_dt else "Unknown"
        month_counter[(month_key, month_label)] += 1

        payload = item.get("form_payload") or {}
        nature_map = (((payload.get("sectionA") or {}).get("generalNatureOfBusiness") or {}))
        selected = [k for k, v in nature_map.items() if isinstance(v, bool) and v]
        if selected:
            for key in selected:
                nature_counter[key] += 1
        else:
            nature_counter["unspecified"] += 1

        normalized_rows.append(
            {
                "company_name": item.get("company_name", "-"),
                "applicant_email": item.get("applicant_email", "-"),
                "status": status,
                "submitted_at": format_datetime(item.get("submitted_at")),
            }
        )

    total = len(rows)
    approved = status_counter.get("approved", 0)
    rejected = status_counter.get("rejected", 0)
    pending = status_counter.get("pending", 0)
    decided = approved + rejected
    approval_rate = round((approved / decided) * 100, 1) if decided else 0

    status_rows = [
        {"label": "Pending", "count": pending},
        {"label": "Approved", "count": approved},
        {"label": "Rejected", "count": rejected},
    ]

    month_items = sorted(month_counter.items(), key=lambda x: x[0][0], reverse=True)[:8]
    max_month_count = max((count for _, count in month_items), default=1)
    monthly_rows = [
        {
            "label": month_label,
            "count": count,
            "pct": round((count / max_month_count) * 100, 1) if max_month_count else 0,
        }
        for (_, month_label), count in reversed(month_items)
    ]

    top_natures = nature_counter.most_common(8)
    max_nature_count = max((count for _, count in top_natures), default=1)
    nature_rows = [
        {
            "label": key.replace("_", " ").replace("OilGas", "Oil Gas").title(),
            "count": count,
            "pct": round((count / max_nature_count) * 100, 1) if max_nature_count else 0,
        }
        for key, count in top_natures
    ]

    context = {
        "kpis": {
            "total": total,
            "pending": pending,
            "approved": approved,
            "rejected": rejected,
            "approval_rate": approval_rate,
        },
        "status_rows": status_rows,
        "monthly_rows": monthly_rows,
        "nature_rows": nature_rows,
        "recent_rows": normalized_rows[:12],
    }
    return render(request, "admin-statistics.html", context)


def admin_statistics_report_csv(request):
    if not _is_portal_admin(request):
        messages.error(request, "Admin access required.")
        return redirect("account")

    supabase = get_service_supabase_client()
    if not supabase:
        messages.error(request, "Supabase is not configured.")
        return redirect("admin_statistics")

    report_type = (request.GET.get("report_type", "full") or "full").strip().lower()
    status_filter = (request.GET.get("status", "all") or "all").strip().lower()
    from_date = (request.GET.get("from_date", "") or "").strip()
    to_date = (request.GET.get("to_date", "") or "").strip()

    try:
        rows = _load_company_application_rows(supabase)
    except Exception as exc:
        messages.error(request, f"Unable to generate report: {exc}")
        return redirect("admin_statistics")

    def _parse_iso(dt_raw):
        if not dt_raw:
            return None
        try:
            return datetime.fromisoformat(str(dt_raw).replace("Z", "+00:00"))
        except Exception:
            return None

    from_dt = None
    to_dt = None
    try:
        if from_date:
            from_dt = datetime.fromisoformat(from_date)
        if to_date:
            to_dt = datetime.fromisoformat(to_date)
    except Exception:
        messages.error(request, "Invalid date filter.")
        return redirect("admin_statistics")

    filtered_rows = []
    for item in rows:
        status = (item.get("application_status", "pending") or "pending").strip().lower()
        if status_filter != "all" and status != status_filter:
            continue

        submitted_dt = _parse_iso(item.get("submitted_at"))
        submitted_naive = submitted_dt.replace(tzinfo=None) if submitted_dt and submitted_dt.tzinfo else submitted_dt
        if from_dt and (not submitted_naive or submitted_naive < from_dt):
            continue
        if to_dt and (not submitted_naive or submitted_naive > to_dt):
            continue
        filtered_rows.append(item)

    response = HttpResponse(content_type="text/csv; charset=utf-8")
    timestamp = timezone.now().strftime("%Y%m%d_%H%M%S")
    response["Content-Disposition"] = f'attachment; filename="admin_statistics_report_{timestamp}.csv"'
    response.write("\ufeff")
    writer = csv.writer(response)

    writer.writerow(["Business Registration Portal - Admin Statistics Report"])
    writer.writerow(["Generated At", timezone.now().strftime("%d %b %Y, %I:%M %p")])
    writer.writerow(["Report Type", report_type.title()])
    writer.writerow(["Status Filter", status_filter.title()])
    writer.writerow(["From Date", from_date or "-"])
    writer.writerow(["To Date", to_date or "-"])
    writer.writerow(["Total Records", len(filtered_rows)])
    writer.writerow([])

    if report_type in {"summary", "full"}:
        status_counter = Counter((item.get("application_status", "pending") or "pending").strip().lower() for item in filtered_rows)
        writer.writerow(["Summary Metrics"])
        writer.writerow(["Metric", "Value"])
        writer.writerow(["Pending", status_counter.get("pending", 0)])
        writer.writerow(["Approved", status_counter.get("approved", 0)])
        writer.writerow(["Rejected", status_counter.get("rejected", 0)])
        writer.writerow([])

    writer.writerow(
        [
            "Company Name",
            "Applicant Email",
            "Status",
            "Submitted At",
            "Reviewed At",
            "Nature Other",
        ]
    )
    for item in filtered_rows:
        writer.writerow(
            [
                item.get("company_name", "-"),
                item.get("applicant_email", "-"),
                (item.get("application_status", "pending") or "pending").title(),
                format_datetime(item.get("submitted_at")),
                format_datetime(item.get("reviewed_at")),
                item.get("nature_of_business_other") or "-",
            ]
        )

    return response


def _upsert_application_signature(
    supabase,
    *,
    applicant_email: str,
    company_name: str,
    business_type: str,
    signature_data: str,
):
    if not supabase or not signature_data:
        return
    try:
        supabase.table("company_application_signatures").upsert(
            {
                "applicant_email": (applicant_email or "").strip().lower(),
                "company_name": (company_name or "").strip(),
                "business_type": (business_type or "").strip(),
                "signature_data": signature_data,
                "signed_at": timezone.now().isoformat(),
                "updated_at": timezone.now().isoformat(),
            },
            on_conflict="applicant_email,company_name,business_type",
        ).execute()
    except Exception as exc:
        logger.warning("Could not persist application signature: %s", exc)


def _is_portal_admin(request):
    return request.user.is_authenticated and request.session.get("is_portal_admin")


def format_datetime(value):
    if not value:
        return "-"
    if isinstance(value, datetime):
        dt_value = value
    else:
        raw_value = str(value).strip()
        if not raw_value:
            return "-"
        try:
            dt_value = datetime.fromisoformat(raw_value.replace("Z", "+00:00"))
        except ValueError:
            return raw_value
    if dt_value.tzinfo is not None:
        dt_value = dt_value.astimezone()
    return dt_value.strftime("%d %b %Y, %I:%M %p")


def build_download_url(supabase, storage_path: str, bucket_name: str = "docs"):
    if not storage_path:
        return ""
    try:
        signed_data = supabase.storage.from_(bucket_name).create_signed_url(storage_path, 3600)
        if isinstance(signed_data, str):
            return signed_data
        if isinstance(signed_data, dict):
            if signed_data.get("signedURL"):
                return signed_data["signedURL"]
            if signed_data.get("signedUrl"):
                return signed_data["signedUrl"]
            data = signed_data.get("data", {})
            if isinstance(data, dict):
                return data.get("signedURL") or data.get("signedUrl") or ""
    except Exception:
        pass
    return ""


def load_admin_accounts():
    accounts = []
    supabase = get_service_supabase_client()
    user_rows = User.objects.all().only("email", "is_active")
    user_status_by_email = {(item.email or "").strip().lower(): item.is_active for item in user_rows}
    if supabase:
        try:
            account_rows = supabase.table("portal_accounts").select("*").order("created_at", desc=True).execute()
            upload_rows = supabase.table("portal_uploads").select("*").order("created_at", desc=True).execute()
            business_rows = supabase.table("portal_business_details").select("*").execute()
            ownership_rows = supabase.table("portal_ownership_details").select("*").execute()
            uploads_by_email = defaultdict(list)
            business_by_email = {}
            ownership_by_email = {}
            for item in (upload_rows.data or []):
                normalized_email = (item.get("account_email", "") or "").strip().lower()
                if not normalized_email:
                    continue
                uploads_by_email[normalized_email].append(
                    {
                        "file_label": item.get("file_label", "Uploaded document"),
                        "file_name": item.get("file_name", "-"),
                        "storage_path": item.get("storage_path", "-"),
                        "download_url": build_download_url(supabase, item.get("storage_path", "")),
                        "content_type": item.get("content_type", "-"),
                        "file_size": item.get("file_size", "-"),
                        "uploaded_at": format_datetime(item.get("created_at")),
                    }
                )
            for item in (business_rows.data or []):
                normalized_email = (item.get("account_email", "") or "").strip().lower()
                if normalized_email:
                    business_by_email[normalized_email] = item
            for item in (ownership_rows.data or []):
                normalized_email = (item.get("account_email", "") or "").strip().lower()
                if normalized_email:
                    ownership_by_email[normalized_email] = item

            for row in (account_rows.data or []):
                email = (row.get("email", "") or "").strip().lower()
                row_uploads = list(uploads_by_email.get(email, []))
                known_paths = {upload.get("storage_path", "") for upload in row_uploads}

                # Fallback: read files directly from Supabase bucket so uploads still show
                # even when metadata rows are missing in portal_uploads.
                if email:
                    try:
                        bucket_items = supabase.storage.from_("docs").list(email)
                        for item in (bucket_items or []):
                            file_name = item.get("name", "")
                            if not file_name:
                                continue
                            storage_path = f"{email}/{file_name}"
                            if storage_path in known_paths:
                                continue
                            metadata = item.get("metadata") or {}
                            row_uploads.append(
                                {
                                    "file_label": "Uploaded document",
                                    "file_name": file_name,
                                    "storage_path": storage_path,
                                    "download_url": build_download_url(supabase, storage_path),
                                    "content_type": metadata.get("mimetype", "-"),
                                    "file_size": metadata.get("size", "-"),
                                    "uploaded_at": format_datetime(item.get("created_at") or item.get("updated_at")),
                                }
                            )
                    except Exception:
                        pass

                accounts.append(
                    {
                        "email": email,
                        "full_name": row.get("full_name", ""),
                        "role": row.get("role", "user"),
                        "is_active": user_status_by_email.get(email, True),
                        "can_manage": email != ADMIN_EMAIL,
                        "created_at": format_datetime(row.get("created_at", "")),
                        "business": business_by_email.get(email, {}),
                        "ownership": ownership_by_email.get(email, {}),
                        "uploads": row_uploads,
                        "upload_count": len(row_uploads),
                    }
                )
        except Exception as exc:
            # Keep dashboard rendering even if external query fails.
            accounts = [{"email": f"error: {exc}", "full_name": "", "role": "", "created_at": "", "uploads": [], "upload_count": 0}]
    return accounts


def admin_accounts(request):
    if not _is_portal_admin(request):
        messages.error(request, "Admin access required.")
        return redirect("account")

    accounts = load_admin_accounts()
    if accounts and accounts[0].get("email", "").startswith("error: "):
        messages.error(request, f"Unable to load Supabase account records: {accounts[0]['email'][7:]}")
        accounts = []
    if not get_service_supabase_client():
        messages.warning(request, "Supabase is not configured.")
    return render(request, "admin-accounts.html", {"accounts": accounts})


# FORM 3 (Company by Limited Shares) — documents and director signature
LIMITED_SHARES_STORAGE_BUCKET = "shares"
GUARANTEE_STORAGE_BUCKET = "Guarantee"
PARTNERSHIP_STORAGE_BUCKET = "Partnership"


def _build_guarantee_form3b_payload(post_data) -> dict:
    get = lambda key, default="": (post_data.get(key, default) or "").strip()

    return {
        "form_code": "FORM_3B",
        "form_title": "Company Limited by Guarantee (Supplementary Registration Form)",
        "company_name": get("g3b_company_name"),
        "principalActivity": {
            "description": get("g3b_co_business_activity_description"),
            "dateOfCommencement": get("g3b_co_date_commencement"),
        },
        "registeredOffice": {
            "houseBuildingFlatLmb": get("g3b_co_registered_house_building_flat_lmb"),
            "street": get("g3b_co_registered_street"),
            "city": get("g3b_co_registered_city"),
            "region": get("g3b_co_registered_region"),
            "district": get("g3b_co_registered_district"),
            "digitalAddress": get("g3b_co_registered_digital_address"),
        },
        "principalPlace": {
            "houseBuildingFlatLmb": get("g3b_co_principal_house_building_flat_lmb"),
            "street": get("g3b_co_principal_street"),
            "city": get("g3b_co_principal_city"),
            "region": get("g3b_co_principal_region"),
            "district": get("g3b_co_principal_district"),
            "digitalAddress": get("g3b_co_principal_digital_address"),
        },
        "companyPostalAddress": {
            "careOf": get("g3b_co_postal_care_of"),
            "postalType": get("g3b_co_postal_type"),
            "postalNo": get("g3b_co_postal_no"),
            "postalRegion": get("g3b_co_postal_region"),
            "postalDistrict": get("g3b_co_postal_district"),
            "postalTown": get("g3b_co_postal_town"),
        },
        "companyContacts": {
            "phone1": get("g3b_co_phone1"),
            "phone2": get("g3b_co_phone2"),
            "mobile1": get("g3b_co_mobile1"),
            "mobile2": get("g3b_co_mobile2"),
            "email": get("g3b_co_email"),
            "website": get("g3b_co_website"),
        },
        "declarationSignature": {
            "signatureData": get("g3b_signature_data"),
            "signatureDate": get("g3b_signature_date"),
        },
        "declarationIlliterate": {
            "readerName": get("g3b_declaration_reader_name"),
            "readerAddress": get("g3b_declaration_reader_address"),
            "language": get("g3b_declaration_language"),
            "readerSignature": get("g3b_declaration_reader_signature"),
            "readerDate": get("g3b_declaration_reader_date"),
        },
        "documents": {
            "ghanaCardFront": "g3b_ghana_card_front",
            "ghanaCardBack": "g3b_ghana_card_back",
            "legalDocument": "g3b_legal_document",
            "supportingDocument": "g3b_supporting_document",
            "signature": "g3b_signature",
            "secretaryGhanaCardFront": "g3b_secretary_ghana_card_front",
            "secretaryGhanaCardBack": "g3b_secretary_ghana_card_back",
            "secretarySignature": "g3b_secretary_signature",
            "storageBucket": GUARANTEE_STORAGE_BUCKET,
        },
    }


def _persist_g3b_signature(*, supabase, applicant_email: str, company_name: str, post_data):
    if not supabase:
        return True, []
    raw_value = (post_data.get("g3b_signature_data", "") or "").strip()
    if not raw_value:
        return True, []
    ok, message = _validate_signature_data(raw_value, label="Director signature")
    if not ok:
        return False, message
    signature_b64 = raw_value.split(",", 1)[-1].strip()
    try:
        binary = base64.b64decode(signature_b64, validate=True)
    except Exception:
        return False, "Director signature format is invalid. Please sign again."

    company_slug = (company_name or "untitled-draft").strip().lower().replace(" ", "-")
    storage_path = f"{applicant_email}/{company_slug}/g3b_signature_{uuid4().hex}.png"
    bucket_name = GUARANTEE_STORAGE_BUCKET
    try:
        supabase.storage.from_(bucket_name).upload(
            path=storage_path,
            file=binary,
            file_options={"content-type": "image/png", "upsert": "true"},
        )
        supabase.table("company_registration_documents").upsert(
            {
                "applicant_email": applicant_email,
                "company_name": company_name,
                "document_key": "g3b_signature",
                "document_label": "Form 3B Director Signature",
                "file_name": "g3b_director_signature.png",
                "storage_path": storage_path,
                "content_type": "image/png",
                "file_size": len(binary),
                "uploaded_at": timezone.now().isoformat(),
                "bucket_name": bucket_name,
            },
            on_conflict="applicant_email,company_name,document_key",
        ).execute()
    except Exception as exc:
        return False, f"Signature upload failed — {_format_supabase_request_error(exc)}"
    return True, []


def _persist_g3b_secretary_signature(*, supabase, applicant_email: str, company_name: str, post_data):
    if not supabase:
        return True, []
    raw_value = (post_data.get("g3b_secretary_signature_data", "") or "").strip()
    ok, _message = _validate_signature_data(raw_value, label="Secretary signature")
    if not ok:
        return False, "Secretary signature is required."
    signature_b64 = raw_value.split(",", 1)[-1].strip()
    try:
        binary = base64.b64decode(signature_b64, validate=True)
    except Exception:
        return False, "Secretary signature format is invalid. Please sign again."

    company_slug = (company_name or "untitled-draft").strip().lower().replace(" ", "-")
    storage_path = f"{applicant_email}/{company_slug}/g3b_secretary_signature_{uuid4().hex}.png"
    bucket_name = GUARANTEE_STORAGE_BUCKET
    try:
        supabase.storage.from_(bucket_name).upload(
            path=storage_path,
            file=binary,
            file_options={"content-type": "image/png", "upsert": "true"},
        )
        supabase.table("company_registration_documents").upsert(
            {
                "applicant_email": applicant_email,
                "company_name": company_name,
                "document_key": "g3b_secretary_signature",
                "document_label": "Form 3B Secretary Signature",
                "file_name": "g3b_secretary_signature.png",
                "storage_path": storage_path,
                "content_type": "image/png",
                "file_size": len(binary),
                "uploaded_at": timezone.now().isoformat(),
                "bucket_name": bucket_name,
            },
            on_conflict="applicant_email,company_name,document_key",
        ).execute()
    except Exception as exc:
        return False, f"Secretary signature upload failed — {_format_supabase_request_error(exc)}"
    return True, []


def _extract_guarantee_secretary(post_data) -> dict:
    prefix = "g3b_secretary_"
    return {
        "title": (post_data.get(f"{prefix}title", "") or "").strip(),
        "first_name": (post_data.get(f"{prefix}first_name", "") or "").strip(),
        "middle_name": (post_data.get(f"{prefix}middle_name", "") or "").strip(),
        "last_name": (post_data.get(f"{prefix}last_name", "") or "").strip(),
        "gender": (post_data.get(f"{prefix}gender", "") or "").strip(),
        "dob": (post_data.get(f"{prefix}dob", "") or "").strip(),
        "nationality": (post_data.get(f"{prefix}nationality", "") or "").strip(),
        "resident": (post_data.get(f"{prefix}resident", "") or "").strip(),
        "mobile1": (post_data.get(f"{prefix}mobile1", "") or "").strip(),
        "phone1": (post_data.get(f"{prefix}phone1", "") or "").strip(),
        "email": (post_data.get(f"{prefix}email", "") or "").strip(),
        "occupation": (post_data.get(f"{prefix}occupation", "") or "").strip(),
        "house_number": (post_data.get(f"{prefix}house_number", "") or "").strip(),
        "region": (post_data.get(f"{prefix}region", "") or "").strip(),
        "district": (post_data.get(f"{prefix}district", "") or "").strip(),
        "city": (post_data.get(f"{prefix}city", "") or "").strip(),
        "box_number": (post_data.get(f"{prefix}box_number", "") or "").strip(),
        "digital_address": (post_data.get(f"{prefix}digital_address", "") or "").strip(),
        "signature_data": (post_data.get(f"{prefix}signature_data", "") or "").strip(),
    }


def _extract_guarantee_directors(post_data) -> list[dict]:
    indices: set[int] = set()
    for key in post_data.keys():
        match = re.match(r"g3b_director(\d+)_", key)
        if match:
            indices.add(int(match.group(1)))
    directors: list[dict] = []
    for index in sorted(indices):
        prefix = f"g3b_director{index}_"
        director = {
            "title": (post_data.get(f"{prefix}title", "") or "").strip(),
            "first_name": (post_data.get(f"{prefix}first_name", "") or "").strip(),
            "middle_name": (post_data.get(f"{prefix}middle_name", "") or "").strip(),
            "last_name": (post_data.get(f"{prefix}last_name", "") or "").strip(),
            "gender": (post_data.get(f"{prefix}gender", "") or "").strip(),
            "dob": (post_data.get(f"{prefix}dob", "") or "").strip(),
            "nationality": (post_data.get(f"{prefix}nationality", "") or "").strip(),
            "resident": (post_data.get(f"{prefix}resident", "") or "").strip(),
            "mobile1": (post_data.get(f"{prefix}mobile1", "") or "").strip(),
            "phone1": (post_data.get(f"{prefix}phone1", "") or "").strip(),
            "email": (post_data.get(f"{prefix}email", "") or "").strip(),
            "occupation": (post_data.get(f"{prefix}occupation", "") or "").strip(),
            "house_number": (post_data.get(f"{prefix}house_number", "") or "").strip(),
            "region": (post_data.get(f"{prefix}region", "") or "").strip(),
            "district": (post_data.get(f"{prefix}district", "") or "").strip(),
            "city": (post_data.get(f"{prefix}city", "") or "").strip(),
            "box_number": (post_data.get(f"{prefix}box_number", "") or "").strip(),
            "digital_address": (post_data.get(f"{prefix}digital_address", "") or "").strip(),
            "signature_data": (post_data.get(f"{prefix}signature_data", "") or "").strip(),
        }
        if any(director.values()):
            directors.append(director)
    return directors


def _guarantee_directors_count_from_post(post_data, directors: list[dict]) -> int:
    try:
        count = int((post_data.get("g3b_directors_count") or len(directors) or 2))
    except (TypeError, ValueError):
        count = max(len(directors), 2)
    for key in post_data.keys():
        match = re.match(r"g3b_director(\d+)_", key)
        if match:
            count = max(count, int(match.group(1)))
    return max(count, len(directors), 2)


def _build_guarantee_directors_upload_required_files(directors_count: int) -> dict[str, str]:
    required: dict[str, str] = {}
    count = max(int(directors_count or 0), 2)
    for index in range(1, count + 1):
        required[f"g3b_director{index}_ghana_card_front"] = f"Director {index} Ghana Card (Front)"
        required[f"g3b_director{index}_ghana_card_back"] = f"Director {index} Ghana Card (Back)"
    return required


def _validate_guarantee_director_signatures(post_data, directors_count: int) -> tuple[bool, str]:
    for index in range(1, max(int(directors_count or 2), 2) + 1):
        ok, message = _validate_signature_data(
            post_data.get(f"g3b_director{index}_signature_data", ""),
            label=f"Director {index} signature",
        )
        if not ok:
            return False, message
    return True, ""


def _persist_guarantee_director_signatures(
    *,
    supabase,
    applicant_email: str,
    company_name: str,
    post_data,
    directors_count: int,
):
    if not supabase:
        return True, []
    company_slug = (company_name or "untitled-draft").strip().lower().replace(" ", "-")
    bucket_name = GUARANTEE_STORAGE_BUCKET
    uploaded_rows = []

    try:
        for index in range(1, max(int(directors_count or 2), 2) + 1):
            raw_value = (post_data.get(f"g3b_director{index}_signature_data", "") or "").strip()
            ok, message = _validate_signature_data(raw_value, label=f"Director {index} Signature")
            if not ok:
                return False, message
            signature_b64 = raw_value.split(",", 1)[-1].strip()
            try:
                binary = base64.b64decode(signature_b64, validate=True)
            except Exception:
                return False, f"Director {index} signature format is invalid. Please sign again."
            storage_path = f"{applicant_email}/{company_slug}/g3b_director{index}_signature_{uuid4().hex}.png"
            supabase.storage.from_(bucket_name).upload(
                path=storage_path,
                file=binary,
                file_options={"content-type": "image/png", "upsert": "true"},
            )
            uploaded_rows.append(
                {
                    "applicant_email": applicant_email,
                    "company_name": company_name,
                    "document_key": f"g3b_director{index}_signature",
                    "document_label": f"Director {index} Signature",
                    "file_name": f"g3b_director_{index}_signature.png",
                    "storage_path": storage_path,
                    "content_type": "image/png",
                    "file_size": len(binary),
                    "uploaded_at": timezone.now().isoformat(),
                    "bucket_name": bucket_name,
                }
            )
    except Exception as exc:
        return False, f"Director signature upload failed — {_format_supabase_request_error(exc)}"

    if uploaded_rows:
        try:
            supabase.table("company_registration_documents").upsert(
                uploaded_rows, on_conflict="applicant_email,company_name,document_key"
            ).execute()
        except Exception as exc:
            return False, f"Signatures uploaded, but saving signature details failed — {_format_supabase_request_error(exc)}"

    return True, uploaded_rows


def _validate_signature_data(raw_value: str, *, label: str) -> tuple[bool, str]:
    value = (raw_value or "").strip()
    if not value:
        return False, f"{label} is required."
    if not value.startswith("data:image/png;base64,"):
        return False, f"{label} format is invalid. Please sign again."
    signature_b64 = value.split(",", 1)[-1].strip()
    if len(signature_b64) < 80:
        return False, f"{label} appears blank. Please sign again."
    return True, ""


def _extract_limited_directors(post_data) -> list[dict]:
    indices: set[int] = set()
    for key in post_data.keys():
        match = re.match(r"director(\d+)_", key)
        if match:
            indices.add(int(match.group(1)))
    directors: list[dict] = []
    for index in sorted(indices):
        prefix = f"director{index}_"
        director = {
            "title": (post_data.get(f"{prefix}title", "") or "").strip(),
            "first_name": (post_data.get(f"{prefix}first_name", "") or "").strip(),
            "middle_name": (post_data.get(f"{prefix}middle_name", "") or "").strip(),
            "last_name": (post_data.get(f"{prefix}last_name", "") or "").strip(),
            "gender": (post_data.get(f"{prefix}gender", "") or "").strip(),
            "dob": (post_data.get(f"{prefix}dob", "") or "").strip(),
            "nationality": (post_data.get(f"{prefix}nationality", "") or "").strip(),
            "resident": (post_data.get(f"{prefix}resident", "") or "").strip(),
            "shares": (post_data.get(f"{prefix}shares", "") or "").strip(),
            "mobile1": (post_data.get(f"{prefix}mobile1", "") or "").strip(),
            "phone1": (post_data.get(f"{prefix}phone1", "") or "").strip(),
            "email": (post_data.get(f"{prefix}email", "") or "").strip(),
            "occupation": (post_data.get(f"{prefix}occupation", "") or "").strip(),
            "house_number": (post_data.get(f"{prefix}house_number", "") or "").strip(),
            "region": (post_data.get(f"{prefix}region", "") or "").strip(),
            "district": (post_data.get(f"{prefix}district", "") or "").strip(),
            "city": (post_data.get(f"{prefix}city", "") or "").strip(),
            "box_number": (post_data.get(f"{prefix}box_number", "") or "").strip(),
            "digital_address": (post_data.get(f"{prefix}digital_address", "") or "").strip(),
            "signature_data": (post_data.get(f"{prefix}signature_data", "") or "").strip(),
        }
        if any(director.values()):
            directors.append(director)
    return directors


def _limited_directors_count_from_post(post_data, directors: list[dict]) -> int:
    try:
        count = int((post_data.get("directors_count") or len(directors) or 2))
    except (TypeError, ValueError):
        count = max(len(directors), 2)
    for key in post_data.keys():
        match = re.match(r"director(\d+)_", key)
        if match:
            count = max(count, int(match.group(1)))
    return max(count, len(directors), 2)


def _build_limited_directors_upload_required_files(directors_count: int) -> dict[str, str]:
    required: dict[str, str] = {}
    count = max(int(directors_count or 0), 2)
    for index in range(1, count + 1):
        required[f"director{index}_ghana_card_front"] = f"Director {index} Ghana Card (Front)"
        required[f"director{index}_ghana_card_back"] = f"Director {index} Ghana Card (Back)"
    return required


def _validate_limited_director_signatures(post_data, directors_count: int) -> tuple[bool, str]:
    for index in range(1, max(int(directors_count or 2), 2) + 1):
        ok, message = _validate_signature_data(
            post_data.get(f"director{index}_signature_data", ""),
            label=f"Director {index} signature",
        )
        if not ok:
            return False, message
    return True, ""


def _persist_limited_director_signatures(
    *,
    supabase,
    applicant_email: str,
    company_name: str,
    post_data,
    directors_count: int,
):
    if not supabase:
        return True, []
    company_slug = (company_name or "untitled-draft").strip().lower().replace(" ", "-")
    bucket_name = LIMITED_SHARES_STORAGE_BUCKET
    uploaded_rows = []

    try:
        for index in range(1, max(int(directors_count or 2), 2) + 1):
            raw_value = (post_data.get(f"director{index}_signature_data", "") or "").strip()
            ok, message = _validate_signature_data(raw_value, label=f"Director {index} Signature")
            if not ok:
                return False, message
            signature_b64 = raw_value.split(",", 1)[-1].strip()
            try:
                binary = base64.b64decode(signature_b64, validate=True)
            except Exception:
                return False, f"Director {index} signature format is invalid. Please sign again."
            storage_path = f"{applicant_email}/{company_slug}/director{index}_signature_{uuid4().hex}.png"
            supabase.storage.from_(bucket_name).upload(
                path=storage_path,
                file=binary,
                file_options={"content-type": "image/png", "upsert": "true"},
            )
            uploaded_rows.append(
                {
                    "applicant_email": applicant_email,
                    "company_name": company_name,
                    "document_key": f"director{index}_signature",
                    "document_label": f"Director {index} Signature",
                    "file_name": f"director_{index}_signature.png",
                    "storage_path": storage_path,
                    "content_type": "image/png",
                    "file_size": len(binary),
                    "uploaded_at": timezone.now().isoformat(),
                    "bucket_name": bucket_name,
                }
            )
    except Exception as exc:
        return False, f"Director signature upload failed — {_format_supabase_request_error(exc)}"

    if uploaded_rows:
        try:
            supabase.table("company_registration_documents").upsert(
                uploaded_rows, on_conflict="applicant_email,company_name,document_key"
            ).execute()
        except Exception as exc:
            return False, f"Signatures uploaded, but saving signature details failed — {_format_supabase_request_error(exc)}"

    return True, uploaded_rows


def _extract_limited_secretary(post_data) -> dict:
    prefix = "secretary_"
    return {
        "title": (post_data.get(f"{prefix}title", "") or "").strip(),
        "first_name": (post_data.get(f"{prefix}first_name", "") or "").strip(),
        "middle_name": (post_data.get(f"{prefix}middle_name", "") or "").strip(),
        "last_name": (post_data.get(f"{prefix}last_name", "") or "").strip(),
        "gender": (post_data.get(f"{prefix}gender", "") or "").strip(),
        "dob": (post_data.get(f"{prefix}dob", "") or "").strip(),
        "nationality": (post_data.get(f"{prefix}nationality", "") or "").strip(),
        "resident": (post_data.get(f"{prefix}resident", "") or "").strip(),
        "shares": (post_data.get(f"{prefix}shares", "") or "").strip(),
        "mobile1": (post_data.get(f"{prefix}mobile1", "") or "").strip(),
        "phone1": (post_data.get(f"{prefix}phone1", "") or "").strip(),
        "email": (post_data.get(f"{prefix}email", "") or "").strip(),
        "occupation": (post_data.get(f"{prefix}occupation", "") or "").strip(),
        "house_number": (post_data.get(f"{prefix}house_number", "") or "").strip(),
        "region": (post_data.get(f"{prefix}region", "") or "").strip(),
        "district": (post_data.get(f"{prefix}district", "") or "").strip(),
        "city": (post_data.get(f"{prefix}city", "") or "").strip(),
        "box_number": (post_data.get(f"{prefix}box_number", "") or "").strip(),
        "digital_address": (post_data.get(f"{prefix}digital_address", "") or "").strip(),
        "signature_data": (post_data.get(f"{prefix}signature_data", "") or "").strip(),
    }


def _persist_limited_secretary_signature(*, supabase, applicant_email: str, company_name: str, post_data):
    if not supabase:
        return True, []
    raw_value = (post_data.get("secretary_signature_data", "") or "").strip()
    ok, _message = _validate_signature_data(raw_value, label="Secretary signature")
    if not ok:
        return False, "Secretary signature is required."
    signature_b64 = raw_value.split(",", 1)[-1].strip()
    try:
        binary = base64.b64decode(signature_b64, validate=True)
    except Exception:
        return False, "Secretary signature format is invalid. Please sign again."

    company_slug = (company_name or "untitled-draft").strip().lower().replace(" ", "-")
    storage_path = f"{applicant_email}/{company_slug}/secretary_signature_{uuid4().hex}.png"
    bucket_name = LIMITED_SHARES_STORAGE_BUCKET
    try:
        supabase.storage.from_(bucket_name).upload(
            path=storage_path,
            file=binary,
            file_options={"content-type": "image/png", "upsert": "true"},
        )
        supabase.table("company_registration_documents").upsert(
            {
                "applicant_email": applicant_email,
                "company_name": company_name,
                "document_key": "secretary_signature",
                "document_label": "Form 3 Secretary Signature",
                "file_name": "secretary_signature.png",
                "storage_path": storage_path,
                "content_type": "image/png",
                "file_size": len(binary),
                "uploaded_at": timezone.now().isoformat(),
                "bucket_name": bucket_name,
            },
            on_conflict="applicant_email,company_name,document_key",
        ).execute()
    except Exception as exc:
        return False, f"Secretary signature upload failed — {_format_supabase_request_error(exc)}"
    return True, []


def _extract_beneficial_owners(post_data) -> list[dict]:
    indices: set[int] = set()
    for key in post_data.keys():
        match = re.match(r"bo(\d+)_", key)
        if match:
            indices.add(int(match.group(1)))
    owners: list[dict] = []
    for index in sorted(indices):
        prefix = f"bo{index}_"
        owner = {
            "first_name": (post_data.get(f"{prefix}first_name", "") or "").strip(),
            "middle_name": (post_data.get(f"{prefix}middle_name", "") or "").strip(),
            "last_name": (post_data.get(f"{prefix}last_name", "") or "").strip(),
            "ghana_card": (post_data.get(f"{prefix}ghana_card", "") or "").strip(),
            "ownership_percentage": (post_data.get(f"{prefix}ownership_percentage", "") or "").strip(),
            "nature_of_control": (post_data.get(f"{prefix}nature_of_control", "") or "").strip(),
            "email": (post_data.get(f"{prefix}email", "") or "").strip(),
            "phone": (post_data.get(f"{prefix}phone", "") or "").strip(),
            "address": (post_data.get(f"{prefix}address", "") or "").strip(),
        }
        if any(owner.values()):
            owners.append(owner)
    return owners


def _beneficial_owners_count_from_post(post_data, owners: list[dict]) -> int:
    try:
        count = int((post_data.get("beneficial_owners_count") or len(owners) or 1))
    except (TypeError, ValueError):
        count = max(len(owners), 1)
    for key in post_data.keys():
        match = re.match(r"bo(\d+)_", key)
        if match:
            count = max(count, int(match.group(1)))
    return max(count, len(owners), 1)


def _extract_guarantee_beneficial_owners(post_data) -> list[dict]:
    indices: set[int] = set()
    for key in post_data.keys():
        match = re.match(r"g3b_bo(\d+)_", key)
        if match:
            indices.add(int(match.group(1)))
    owners: list[dict] = []
    for index in sorted(indices):
        prefix = f"g3b_bo{index}_"
        owner = {
            "first_name": (post_data.get(f"{prefix}first_name", "") or "").strip(),
            "middle_name": (post_data.get(f"{prefix}middle_name", "") or "").strip(),
            "last_name": (post_data.get(f"{prefix}last_name", "") or "").strip(),
            "ghana_card": (post_data.get(f"{prefix}ghana_card", "") or "").strip(),
            "ownership_percentage": (post_data.get(f"{prefix}ownership_percentage", "") or "").strip(),
            "nature_of_control": (post_data.get(f"{prefix}nature_of_control", "") or "").strip(),
            "email": (post_data.get(f"{prefix}email", "") or "").strip(),
            "phone": (post_data.get(f"{prefix}phone", "") or "").strip(),
            "address": (post_data.get(f"{prefix}address", "") or "").strip(),
        }
        if any(owner.values()):
            owners.append(owner)
    return owners


def _sync_company_directors_rows(
    *,
    supabase,
    applicant_email: str,
    company_name: str,
    directors: list[dict],
):
    """Best-effort mirror of a directors list into the normalized `company_directors` table.

    Shared by every business type that collects a directors list (Company by
    Limited Shares, Company Limited by Guarantee). The JSONB
    `company_applications.form_payload` remains the source of truth; this
    table (see supabase/sql/directors_and_beneficial_owners.sql) exists only
    so directors can be listed and queried without parsing JSON. If the
    table hasn't been created yet, this fails silently rather than blocking
    the actual registration submission.
    """
    if not supabase:
        return
    try:
        supabase.table("company_directors").delete().eq("applicant_email", applicant_email).eq(
            "company_name", company_name
        ).execute()
        if directors:
            director_rows = []
            for index, director in enumerate(directors, start=1):
                try:
                    shares_percent = float(director.get("shares") or 0)
                except (TypeError, ValueError):
                    shares_percent = 0
                director_rows.append(
                    {
                        "applicant_email": applicant_email,
                        "company_name": company_name,
                        "director_index": index,
                        "title": director.get("title") or None,
                        "first_name": director.get("first_name") or "",
                        "middle_name": director.get("middle_name") or None,
                        "last_name": director.get("last_name") or "",
                        "gender": director.get("gender") or None,
                        "date_of_birth": director.get("dob") or None,
                        "nationality": director.get("nationality") or None,
                        "resident_in_ghana": director.get("resident") == "Yes",
                        "shares_percent": shares_percent,
                        "mobile_1": director.get("mobile1") or None,
                        "phone_1": director.get("phone1") or None,
                        "email": director.get("email") or None,
                        "occupation": director.get("occupation") or None,
                        "house_number": director.get("house_number") or None,
                        "region": director.get("region") or None,
                        "district": director.get("district") or None,
                        "city": director.get("city") or None,
                        "box_number": director.get("box_number") or None,
                        "digital_address": director.get("digital_address") or None,
                    }
                )
            supabase.table("company_directors").insert(director_rows).execute()
    except Exception:
        logger.warning(
            "Failed to sync company_directors for %s / %s "
            "(has the supabase/sql/directors_and_beneficial_owners.sql migration been run?)",
            applicant_email,
            company_name,
            exc_info=True,
        )


def _sync_company_secretary_row(
    *,
    supabase,
    applicant_email: str,
    company_name: str,
    secretary: dict,
):
    """Best-effort mirror of a company secretary into the normalized `company_secretaries` table.

    Shared by every business type that collects a secretary (Company by
    Limited Shares, Company Limited by Guarantee) — `shares_percent` is only
    meaningful for Limited Shares and stays 0 for Guarantee. The JSONB
    `company_applications.form_payload` remains the source of truth; this
    table (see supabase/sql/guarantee_secretary.sql) exists only so the
    secretary can be listed and queried without parsing JSON. If the
    table hasn't been created yet, this fails silently rather than blocking
    the actual registration submission.
    """
    if not supabase:
        return
    try:
        supabase.table("company_secretaries").delete().eq("applicant_email", applicant_email).eq(
            "company_name", company_name
        ).execute()
        if secretary and (secretary.get("first_name") or secretary.get("last_name")):
            try:
                shares_percent = float(secretary.get("shares") or 0)
            except (TypeError, ValueError):
                shares_percent = 0
            supabase.table("company_secretaries").insert(
                {
                    "applicant_email": applicant_email,
                    "company_name": company_name,
                    "title": secretary.get("title") or None,
                    "first_name": secretary.get("first_name") or "",
                    "middle_name": secretary.get("middle_name") or None,
                    "last_name": secretary.get("last_name") or "",
                    "gender": secretary.get("gender") or None,
                    "date_of_birth": secretary.get("dob") or None,
                    "nationality": secretary.get("nationality") or None,
                    "resident_in_ghana": secretary.get("resident") == "Yes",
                    "shares_percent": shares_percent,
                    "mobile_1": secretary.get("mobile1") or None,
                    "phone_1": secretary.get("phone1") or None,
                    "email": secretary.get("email") or None,
                    "occupation": secretary.get("occupation") or None,
                    "house_number": secretary.get("house_number") or None,
                    "region": secretary.get("region") or None,
                    "district": secretary.get("district") or None,
                    "city": secretary.get("city") or None,
                    "box_number": secretary.get("box_number") or None,
                    "digital_address": secretary.get("digital_address") or None,
                }
            ).execute()
    except Exception:
        logger.warning(
            "Failed to sync company_secretaries for %s / %s "
            "(has the supabase/sql/guarantee_secretary.sql migration been run?)",
            applicant_email,
            company_name,
            exc_info=True,
        )


def _sync_company_beneficial_owners_rows(
    *,
    supabase,
    applicant_email: str,
    company_name: str,
    beneficial_owners: list[dict],
):
    if not supabase:
        return
    try:
        supabase.table("company_beneficial_owners").delete().eq("applicant_email", applicant_email).eq(
            "company_name", company_name
        ).execute()
        if beneficial_owners:
            owner_rows = []
            for index, owner in enumerate(beneficial_owners, start=1):
                try:
                    ownership_percentage = float(owner.get("ownership_percentage") or 0)
                except (TypeError, ValueError):
                    ownership_percentage = 0
                owner_rows.append(
                    {
                        "applicant_email": applicant_email,
                        "company_name": company_name,
                        "owner_index": index,
                        "first_name": owner.get("first_name") or "",
                        "middle_name": owner.get("middle_name") or None,
                        "last_name": owner.get("last_name") or "",
                        "ghana_card_number": owner.get("ghana_card") or "",
                        "email": owner.get("email") or None,
                        "phone": owner.get("phone") or None,
                        "address": owner.get("address") or None,
                        "ownership_percentage": ownership_percentage,
                        "nature_of_control": owner.get("nature_of_control") or None,
                    }
                )
            supabase.table("company_beneficial_owners").insert(owner_rows).execute()
    except Exception:
        logger.warning(
            "Failed to sync company_beneficial_owners for %s / %s "
            "(has the supabase/sql/directors_and_beneficial_owners.sql migration been run?)",
            applicant_email,
            company_name,
            exc_info=True,
        )


def _sync_partnership_partners_rows(
    *,
    supabase,
    applicant_email: str,
    company_name: str,
    partners: list[dict],
):
    """Best-effort mirror of a partners list into the normalized `company_partnership_partners` table.

    The JSONB `company_applications.form_payload` remains the source of
    truth; this table (see supabase/sql/partnership_partners.sql) exists
    only so partners can be listed and queried without parsing JSON. If the
    table hasn't been created yet, this fails silently rather than blocking
    the actual registration submission.
    """
    if not supabase:
        return
    try:
        supabase.table("company_partnership_partners").delete().eq("applicant_email", applicant_email).eq(
            "company_name", company_name
        ).execute()
        if partners:
            partner_rows = []
            for index, partner in enumerate(partners, start=1):
                partner_rows.append(
                    {
                        "applicant_email": applicant_email,
                        "company_name": company_name,
                        "partner_index": index,
                        "ghana_card_number": partner.get("ghana_card") or "",
                        "title": partner.get("title") or None,
                        "first_name": partner.get("first_name") or "",
                        "middle_name": partner.get("middle_name") or None,
                        "last_name": partner.get("last_name") or "",
                        "gender": partner.get("gender") or None,
                        "date_of_birth": partner.get("dob") or None,
                        "nationality": partner.get("nationality") or None,
                        "occupation": partner.get("occupation") or None,
                        "house": partner.get("house") or None,
                        "city": partner.get("city") or None,
                        "region": partner.get("region") or None,
                        "district": partner.get("district") or None,
                        "mobile_1": partner.get("mobile_1") or None,
                        "email": partner.get("email") or None,
                    }
                )
            supabase.table("company_partnership_partners").insert(partner_rows).execute()
    except Exception:
        logger.warning(
            "Failed to sync company_partnership_partners for %s / %s "
            "(has the supabase/sql/partnership_partners.sql migration been run?)",
            applicant_email,
            company_name,
            exc_info=True,
        )


def _sync_limited_directors_and_beneficial_owners(
    *,
    supabase,
    applicant_email: str,
    company_name: str,
    directors: list[dict],
    beneficial_owners: list[dict],
):
    _sync_company_directors_rows(
        supabase=supabase,
        applicant_email=applicant_email,
        company_name=company_name,
        directors=directors,
    )
    _sync_company_beneficial_owners_rows(
        supabase=supabase,
        applicant_email=applicant_email,
        company_name=company_name,
        beneficial_owners=beneficial_owners,
    )


def _build_form3_payload(post_data) -> dict:
    get = lambda key, default="": (post_data.get(key, default) or "").strip()

    return {
        "form_code": "FORM_3",
        "form_title": "Company Limited by Shares (Registration Form)",
        "company_name": get("cls_company_name"),
        "principalActivity": {
            "description": get("cls_co_business_activity_description"),
            "dateOfCommencement": get("cls_co_date_commencement"),
        },
        "registeredOffice": {
            "houseBuildingFlatLmb": get("cls_co_registered_house_building_flat_lmb"),
            "street": get("cls_co_registered_street"),
            "city": get("cls_co_registered_city"),
            "region": get("cls_co_registered_region"),
            "district": get("cls_co_registered_district"),
            "digitalAddress": get("cls_co_registered_digital_address"),
        },
        "principalPlace": {
            "houseBuildingFlatLmb": get("cls_co_principal_house_building_flat_lmb"),
            "street": get("cls_co_principal_street"),
            "city": get("cls_co_principal_city"),
            "region": get("cls_co_principal_region"),
            "district": get("cls_co_principal_district"),
            "digitalAddress": get("cls_co_principal_digital_address"),
        },
        "companyPostalAddress": {
            "careOf": get("cls_co_postal_care_of"),
            "postalType": get("cls_co_postal_type"),
            "postalNo": get("cls_co_postal_no"),
            "postalRegion": get("cls_co_postal_region"),
            "postalDistrict": get("cls_co_postal_district"),
            "postalTown": get("cls_co_postal_town"),
        },
        "companyContacts": {
            "phone1": get("cls_co_phone1"),
            "phone2": get("cls_co_phone2"),
            "mobile1": get("cls_co_mobile1"),
            "mobile2": get("cls_co_mobile2"),
            "email": get("cls_co_email"),
            "website": get("cls_co_website"),
        },
        "declarationSignature": {
            "signatureData": get("cls_signature_data"),
            "signatureDate": get("cls_signature_date"),
        },
        "declarationIlliterate": {
            "readerName": get("cls_declaration_reader_name"),
            "readerAddress": get("cls_declaration_reader_address"),
            "language": get("cls_declaration_language"),
            "readerSignature": get("cls_declaration_reader_signature"),
            "readerDate": get("cls_declaration_reader_date"),
        },
        "documents": {
            "ghanaCardFront": "cls_ghana_card_front",
            "ghanaCardBack": "cls_ghana_card_back",
            "legalDocument": "cls_legal_document",
            "supportingDocument": "cls_supporting_document",
            "signature": "cls_signature",
            "secretaryGhanaCardFront": "secretary_ghana_card_front",
            "secretaryGhanaCardBack": "secretary_ghana_card_back",
            "secretarySignature": "secretary_signature",
            "storageBucket": LIMITED_SHARES_STORAGE_BUCKET,
        },
    }


def _merge_director_signatures_into_draft_fields(draft_fields: dict, form_payload: dict) -> dict:
    merged = dict(draft_fields or {})
    directors = (form_payload or {}).get("directors") or []
    if not isinstance(directors, list):
        return merged
    for index, director in enumerate(directors, start=1):
        if not isinstance(director, dict):
            continue
        signature_data = (director.get("signatureData") or director.get("signature_data") or "").strip()
        if signature_data:
            merged[f"director{index}_signature_data"] = signature_data
    return merged


def _persist_cls_signature(*, supabase, applicant_email: str, company_name: str, post_data):
    if not supabase:
        return True, []
    raw_value = (post_data.get("cls_signature_data", "") or "").strip()
    if not raw_value:
        return True, []
    ok, message = _validate_signature_data(raw_value, label="Director signature")
    if not ok:
        return False, message
    signature_b64 = raw_value.split(",", 1)[-1].strip()
    try:
        binary = base64.b64decode(signature_b64, validate=True)
    except Exception:
        return False, "Director signature format is invalid. Please sign again."

    company_slug = (company_name or "untitled-draft").strip().lower().replace(" ", "-")
    storage_path = f"{applicant_email}/{company_slug}/cls_signature_{uuid4().hex}.png"
    bucket_name = LIMITED_SHARES_STORAGE_BUCKET
    try:
        supabase.storage.from_(bucket_name).upload(
            path=storage_path,
            file=binary,
            file_options={"content-type": "image/png", "upsert": "true"},
        )
        supabase.table("company_registration_documents").upsert(
            {
                "applicant_email": applicant_email,
                "company_name": company_name,
                "document_key": "cls_signature",
                "document_label": "Form 3 Director Signature",
                "file_name": "cls_director_signature.png",
                "storage_path": storage_path,
                "content_type": "image/png",
                "file_size": len(binary),
                "uploaded_at": timezone.now().isoformat(),
                "bucket_name": bucket_name,
            },
            on_conflict="applicant_email,company_name,document_key",
        ).execute()
    except Exception as exc:
        return False, f"Signature upload failed — {_format_supabase_request_error(exc)}"
    return True, []


def _upload_business_type_documents(
    *,
    supabase,
    applicant_email: str,
    company_name: str,
    files,
    required_files: dict,
    optional_files: dict,
    bucket_name: str,
):
    all_files = dict(required_files)
    all_files.update(optional_files)
    existing_required_keys = set()
    try:
        existing_docs_response = (
            supabase.table("company_registration_documents")
            .select("document_key")
            .eq("applicant_email", applicant_email)
            .eq("company_name", company_name)
            .execute()
        )
        for row in (existing_docs_response.data or []):
            row_key = (row.get("document_key", "") or "").strip()
            if row_key:
                existing_required_keys.add(row_key)
    except Exception:
        existing_required_keys = set()

    missing = [label for key, label in required_files.items() if key not in files and key not in existing_required_keys]
    if missing:
        return False, f"Missing required files: {', '.join(missing)}."

    allowed_extensions = {".pdf", ".png", ".jpg", ".jpeg", ".webp"}
    uploaded_rows = []
    company_slug = company_name.lower().replace(" ", "-")

    try:
        for key, label in all_files.items():
            if key not in files:
                continue
            uploaded_file = files[key]
            ext = Path(uploaded_file.name).suffix.lower()
            content_type = (uploaded_file.content_type or "").lower()
            is_pdf = content_type == "application/pdf" or ext == ".pdf"
            is_image = content_type.startswith("image/") or ext in {".png", ".jpg", ".jpeg", ".webp"}
            if ext not in allowed_extensions or not (is_pdf or is_image):
                return False, f"{label} must be JPG, JPEG, PNG, WEBP, or PDF."

            storage_path = f"{applicant_email}/{company_slug}/{key}_{uuid4().hex}{ext}"
            supabase.storage.from_(bucket_name).upload(
                path=storage_path,
                file=uploaded_file.read(),
                file_options={
                    "content-type": uploaded_file.content_type or "application/octet-stream",
                    "upsert": "false",
                },
            )
            uploaded_rows.append(
                {
                    "applicant_email": applicant_email,
                    "company_name": company_name,
                    "document_key": key,
                    "document_label": label,
                    "file_name": uploaded_file.name,
                    "storage_path": storage_path,
                    "content_type": uploaded_file.content_type or "application/octet-stream",
                    "file_size": uploaded_file.size,
                    "uploaded_at": timezone.now().isoformat(),
                    "bucket_name": bucket_name,
                }
            )
    except Exception as exc:
        logger.warning(
            "business_type document upload failed (%s) for %s / %s",
            bucket_name,
            applicant_email,
            company_name,
            exc_info=True,
        )
        return False, f"Document upload failed — {_format_supabase_request_error(exc)}"

    if uploaded_rows:
        try:
            supabase.table("company_registration_documents").upsert(
                uploaded_rows, on_conflict="applicant_email,company_name,document_key"
            ).execute()
        except Exception as exc:
            logger.warning(
                "company_registration_documents upsert failed for %s / %s",
                applicant_email,
                company_name,
                exc_info=True,
            )
            return False, f"Files uploaded, but saving document details failed — {_format_supabase_request_error(exc)}"
    return True, uploaded_rows


def _render_registration_invoice_pdf_response(
    *,
    business_type: str,
    company_name: str,
    applicant_email: str,
    payment_reference: str,
    amount_paid: float,
    submitted_at_iso: str,
    registration_code: str = "",
    invoice_type: str = "Registration Payment",
    fee_label: str = "Registration Fee",
    filename_prefix: str = "registration-invoice",
    pending_note: str = "Your application is pending Accounts Unit verification.",
    detail_rows: list | None = None,
    notice_lines: list | None = None,
):
    response = HttpResponse(content_type="application/pdf")
    invoice_suffix = (payment_reference or uuid4().hex[:8]).replace("/", "-")
    response["Content-Disposition"] = f'attachment; filename="{filename_prefix}-{invoice_suffix}.pdf"'

    buffer = BytesIO()
    pdf = canvas.Canvas(buffer, pagesize=A4)
    page_width, page_height = A4

    # Palette — matches the crimson portal brand.
    ACCENT = colors.HexColor("#b91646")
    INK = colors.HexColor("#241f29")
    BODY = colors.HexColor("#4c4653")
    MUTED = colors.HexColor("#8a8494")
    LABEL = colors.HexColor("#5d5667")
    LINE = colors.HexColor("#e7e0ec")
    SOFT = colors.HexColor("#faf5f8")
    NOTICE_BG = colors.HexColor("#fdf9fb")
    WHITE = colors.HexColor("#ffffff")
    BAND_SUB = colors.HexColor("#f3c9d6")
    PAID_BG = colors.HexColor("#eaf7ef")
    PAID_BORDER = colors.HexColor("#bfe6cd")
    PAID_TEXT = colors.HexColor("#1f7a45")

    margin = 16 * mm
    cl = margin
    cr = page_width - margin
    cw = cr - cl
    lp = 9 * mm  # inner padding inside banded blocks

    issued_at = timezone.now().strftime("%d %b %Y, %H:%M")
    submitted_display = format_datetime(submitted_at_iso) or "-"
    amount_text = f"GHS {float(amount_paid or 0):,.2f}"

    y = page_height - 14 * mm  # top cursor (drawing flows downward)

    # ── Header band ──────────────────────────────────────────────
    band_h = 28 * mm
    pdf.setFillColor(ACCENT)
    pdf.roundRect(cl, y - band_h, cw, band_h, 2.5 * mm, fill=1, stroke=0)
    pdf.setFillColor(WHITE)
    pdf.setFont("Helvetica-Bold", 16)
    pdf.drawString(cl + lp, y - 12.5 * mm, "Business Registration Portal")
    pdf.setFillColor(BAND_SUB)
    pdf.setFont("Helvetica", 9)
    pdf.drawString(cl + lp, y - 18 * mm, "Official Payment Invoice  •  Business Registration Services")
    pdf.setFillColor(WHITE)
    pdf.setFont("Helvetica-Bold", 19)
    pdf.drawRightString(cr - lp, y - 13 * mm, "INVOICE")
    pdf.setFillColor(BAND_SUB)
    pdf.setFont("Helvetica", 8.5)
    pdf.drawRightString(cr - lp, y - 18.2 * mm, f"Issued: {issued_at}")

    y -= band_h + 13 * mm

    # ── Status row ───────────────────────────────────────────────
    badge_w, badge_h = 24 * mm, 8 * mm
    badge_top = y
    pdf.setFillColor(PAID_BG)
    pdf.setStrokeColor(PAID_BORDER)
    pdf.setLineWidth(1)
    pdf.roundRect(cl, badge_top - badge_h, badge_w, badge_h, 1.6 * mm, fill=1, stroke=1)
    pdf.setFillColor(PAID_TEXT)
    pdf.setFont("Helvetica-Bold", 9)
    pdf.drawCentredString(cl + badge_w / 2, badge_top - badge_h + 2.7 * mm, "PAID")

    tx = cl + badge_w + 7 * mm
    pdf.setFillColor(INK)
    pdf.setFont("Helvetica", 9)
    pdf.drawString(tx, badge_top - 3.2 * mm, "Thank you for your payment. Keep this invoice for your records.")
    pdf.setFillColor(MUTED)
    pdf.drawString(tx, badge_top - 6.9 * mm, pending_note)

    y = badge_top - badge_h - 11 * mm

    # ── Section title ────────────────────────────────────────────
    pdf.setFillColor(ACCENT)
    pdf.rect(cl, y - 0.4 * mm, 3 * mm, 3 * mm, fill=1, stroke=0)
    pdf.setFillColor(INK)
    pdf.setFont("Helvetica-Bold", 10.5)
    pdf.drawString(cl + 5.5 * mm, y, "INVOICE DETAILS")

    y -= 5 * mm

    # ── Details table ────────────────────────────────────────────
    rows = detail_rows if detail_rows is not None else [
        ("Invoice Type", invoice_type),
        ("Business Type", (business_type or "-").strip()),
        ("Company Name", (company_name or "-").strip()),
        ("Applicant Email", (applicant_email or "-").strip()),
        ("Registration Code", (registration_code or "-").strip()),
        ("Payment Reference", (payment_reference or "-").strip()),
        ("Submission Time", submitted_display),
        ("Payment Status", "PAID"),
    ]
    row_h = 9.5 * mm
    table_h = row_h * len(rows)
    table_top = y
    table_bottom = table_top - table_h
    label_w = cw * 0.32

    pdf.setFillColor(SOFT)
    pdf.rect(cl, table_bottom, label_w, table_h, fill=1, stroke=0)
    pdf.setStrokeColor(LINE)
    pdf.setLineWidth(0.9)
    pdf.rect(cl, table_bottom, cw, table_h, fill=0, stroke=1)
    pdf.line(cl + label_w, table_top, cl + label_w, table_bottom)
    for i in range(1, len(rows)):
        ly = table_top - i * row_h
        pdf.line(cl, ly, cr, ly)

    for idx, (label, value) in enumerate(rows):
        baseline = table_top - idx * row_h - row_h / 2 - 1.2 * mm
        pdf.setFillColor(LABEL)
        pdf.setFont("Helvetica-Bold", 9)
        pdf.drawString(cl + 4 * mm, baseline, label)
        pdf.setFillColor(INK)
        pdf.setFont("Helvetica", 9.5)
        pdf.drawString(cl + label_w + 4 * mm, baseline, (value or "-")[:78])

    y = table_bottom - 9 * mm

    # ── Totals box (right aligned) ───────────────────────────────
    tb_w, tb_h = 80 * mm, 18 * mm
    tb_x = cr - tb_w
    tb_top = y
    tb_bottom = tb_top - tb_h
    half = tb_h / 2
    pdf.setFillColor(SOFT)
    pdf.rect(tb_x, tb_top - half, tb_w, half, fill=1, stroke=0)
    pdf.setStrokeColor(ACCENT)
    pdf.setLineWidth(1.2)
    pdf.rect(tb_x, tb_bottom, tb_w, tb_h, fill=0, stroke=1)
    pdf.setStrokeColor(LINE)
    pdf.setLineWidth(0.8)
    pdf.line(tb_x, tb_top - half, tb_x + tb_w, tb_top - half)

    pdf.setFillColor(LABEL)
    pdf.setFont("Helvetica", 9.5)
    pdf.drawString(tb_x + 5 * mm, tb_top - half + 3.3 * mm, fee_label)
    pdf.setFillColor(INK)
    pdf.drawRightString(tb_x + tb_w - 5 * mm, tb_top - half + 3.3 * mm, amount_text)
    pdf.setFillColor(INK)
    pdf.setFont("Helvetica-Bold", 11)
    pdf.drawString(tb_x + 5 * mm, tb_bottom + 3 * mm, "Amount Paid")
    pdf.setFillColor(ACCENT)
    pdf.drawRightString(tb_x + tb_w - 5 * mm, tb_bottom + 3 * mm, amount_text)

    y = tb_bottom - 11 * mm

    # ── Important notice ─────────────────────────────────────────
    notice_h = 27 * mm
    notice_top = y
    notice_bottom = notice_top - notice_h
    pdf.setFillColor(NOTICE_BG)
    pdf.setStrokeColor(LINE)
    pdf.setLineWidth(0.9)
    pdf.roundRect(cl, notice_bottom, cw, notice_h, 2 * mm, fill=1, stroke=1)
    pdf.setFillColor(ACCENT)
    pdf.setFont("Helvetica-Bold", 10)
    pdf.drawString(cl + 6 * mm, notice_top - 7 * mm, "Important Notice")
    pdf.setFillColor(BODY)
    pdf.setFont("Helvetica", 8.7)
    lines_to_draw = notice_lines if notice_lines is not None else [
        "This invoice confirms receipt of payment for the submitted business registration application.",
        "Payment confirmation does not by itself constitute approval of the application.",
        "Processing continues after verification by the Accounts Unit and relevant registration officers.",
    ]
    for i, text_line in enumerate(lines_to_draw[:3]):
        pdf.drawString(cl + 6 * mm, notice_top - 13 * mm - i * 4.6 * mm, text_line)

    y = notice_bottom - 10 * mm

    # ── Footer ───────────────────────────────────────────────────
    pdf.setStrokeColor(LINE)
    pdf.setLineWidth(0.8)
    pdf.line(cl, y, cr, y)
    col2_x = cl + cw / 2 + 4 * mm
    fy = y - 6 * mm
    pdf.setFillColor(MUTED)
    pdf.setFont("Helvetica-Bold", 8)
    pdf.drawString(cl, fy, "APPLICANT REFERENCE")
    pdf.drawString(col2_x, fy, "RECORD RETENTION")
    pdf.setFillColor(BODY)
    pdf.setFont("Helvetica", 8.5)
    pdf.drawString(cl, fy - 4.8 * mm, f"Registration Code: {(registration_code or '-').strip()}")
    pdf.drawString(cl, fy - 9 * mm, f"Payment Reference: {(payment_reference or '-').strip()}")
    pdf.drawString(col2_x, fy - 4.8 * mm, "Please print or save this invoice and present it")
    pdf.drawString(col2_x, fy - 9 * mm, "whenever requested during follow-up on your registration.")

    pdf.showPage()
    pdf.save()
    response.write(buffer.getvalue())
    buffer.close()
    return response


def _queue_latest_invoice_download(request, *, business_type: str, company_name: str, applicant_email: str, payment_reference: str, amount_paid: float, submitted_at_iso: str, registration_code: str = ""):
    request.session["latest_registration_invoice"] = {
        "business_type": (business_type or "").strip(),
        "company_name": (company_name or "").strip(),
        "applicant_email": (applicant_email or "").strip().lower(),
        "payment_reference": (payment_reference or "").strip(),
        "amount_paid": float(amount_paid or 0),
        "submitted_at_iso": submitted_at_iso,
        "registration_code": (registration_code or "").strip(),
    }
    request.session.modified = True


def _resolve_submission_application_status(supabase, *, applicant_email: str, company_name: str) -> str:
    default_status = "pending"
    if not supabase:
        return default_status
    try:
        current = (
            supabase.table("company_applications")
            .select("application_status")
            .eq("applicant_email", applicant_email)
            .eq("company_name", company_name)
            .limit(1)
            .execute()
        )
        row = (current.data or [None])[0] or {}
        existing_status = (row.get("application_status", "") or "").strip().lower()
        if existing_status in {"needs_edit", "returned_for_edit"}:
            return "review"
    except Exception:
        return default_status
    return default_status


def download_latest_registration_invoice(request):
    if not request.user.is_authenticated:
        messages.error(request, "Please login to continue.")
        return redirect("account")
    invoice_data = request.session.get("latest_registration_invoice") or {}
    if not invoice_data:
        messages.error(request, "No invoice is available right now.")
        return redirect("user_dashboard")
    owner_email = (invoice_data.get("applicant_email", "") or "").strip().lower()
    current_email = (request.user.email or request.user.username or "").strip().lower()
    if owner_email and owner_email != current_email and not request.session.get("is_portal_admin"):
        messages.error(request, "You are not allowed to access this invoice.")
        return redirect("user_dashboard")
    return _render_registration_invoice_pdf_response(
        business_type=invoice_data.get("business_type", ""),
        company_name=invoice_data.get("company_name", ""),
        applicant_email=owner_email or current_email,
        payment_reference=invoice_data.get("payment_reference", ""),
        amount_paid=float(invoice_data.get("amount_paid", 0) or 0),
        submitted_at_iso=invoice_data.get("submitted_at_iso", ""),
        registration_code=invoice_data.get("registration_code", ""),
    )


def download_filing_invoice(request):
    if not request.user.is_authenticated:
        messages.error(request, "Please login to continue.")
        return redirect("account")
    invoice_data = request.session.get("latest_filing_invoice") or {}
    if not invoice_data:
        messages.error(request, "No filing invoice is available right now.")
        return redirect("user_filing")
    owner_email = (invoice_data.get("applicant_email", "") or "").strip().lower()
    current_email = (request.user.email or request.user.username or "").strip().lower()
    if owner_email and owner_email != current_email and not request.session.get("is_portal_admin"):
        messages.error(request, "You are not allowed to access this invoice.")
        return redirect("user_filing")

    def _fmt_date(value):
        try:
            return datetime.fromisoformat(str(value)).strftime("%d %b %Y")
        except Exception:
            return str(value or "")

    registration_code = invoice_data.get("registration_code", "") or "-"
    period_start = _fmt_date(invoice_data.get("period_start"))
    period_end = _fmt_date(invoice_data.get("period_end"))
    filing_period = f"{period_start} – {period_end}" if period_start and period_end else "-"
    detail_rows = [
        ("Invoice Type", "Annual Filing Payment"),
        ("Business Type", (invoice_data.get("business_type", "-") or "-").strip() or "-"),
        ("Company Name", (invoice_data.get("company_name", "-") or "-").strip() or "-"),
        ("Applicant Email", owner_email or current_email),
        ("Registration Code", registration_code),
        ("Filing Year", f"Year {invoice_data.get('filing_year', '-')}"),
        ("Filing Period", filing_period),
        ("Payment Reference", (invoice_data.get("payment_reference", "-") or "-").strip() or "-"),
        ("Submission Time", format_datetime(invoice_data.get("submitted_at_iso")) or "-"),
        ("Payment Status", "PAID"),
    ]
    return _render_registration_invoice_pdf_response(
        business_type=invoice_data.get("business_type", ""),
        company_name=invoice_data.get("company_name", ""),
        applicant_email=owner_email or current_email,
        payment_reference=invoice_data.get("payment_reference", ""),
        amount_paid=float(invoice_data.get("amount_paid", 0) or 0),
        submitted_at_iso=invoice_data.get("submitted_at_iso", ""),
        registration_code=registration_code,
        invoice_type="Annual Filing Payment",
        fee_label="Annual Filing Fee",
        filename_prefix="annual-filing-invoice",
        pending_note="Your annual filing is pending Accounts Unit verification.",
        detail_rows=detail_rows,
        notice_lines=[
            "This invoice confirms receipt of payment for your annual filing submission.",
            "Payment confirmation does not by itself complete the annual filing review.",
            "Processing continues after verification by the Accounts Unit.",
        ],
    )


def download_application_invoice(request):
    if not request.user.is_authenticated:
        messages.error(request, "Please login to continue.")
        return redirect("account")
    if request.session.get("is_portal_admin"):
        return redirect("admin_dashboard")

    application_id = (request.GET.get("application_id", "") or "").strip()
    if not application_id:
        messages.error(request, "Application id is required.")
        return redirect("user_applications")

    applicant_email = (request.user.email or request.user.username).strip().lower()
    supabase = get_service_supabase_client()
    if not supabase:
        messages.error(request, "Supabase is not configured.")
        return redirect("user_applications")

    row = _fetch_application_for_documents(supabase, application_id)
    if not row:
        messages.error(request, "Application not found.")
        return redirect("user_applications")

    owner_email = (row.get("applicant_email") or "").strip().lower()
    if owner_email != applicant_email:
        messages.error(request, "You are not allowed to access this invoice.")
        return redirect("user_applications")

    company_name = (row.get("company_name") or "").strip()
    payment_row = None
    try:
        payment_resp = (
            supabase.table("company_application_payments")
            .select("*")
            .eq("applicant_email", applicant_email)
            .eq("company_name", company_name)
            .limit(1)
            .execute()
        )
        payment_row = (payment_resp.data or [None])[0]
    except Exception:
        payment_row = None

    if not _payment_has_invoice(payment_row):
        messages.error(request, "No payment invoice is available for this application.")
        return redirect("user_applications")

    payload = row.get("form_payload", {}) or {}
    registration_code = (
        (row.get("business_registration_code", "") or "").strip()
        or (payload.get("business_registration_code", "") or "").strip()
    )
    submitted_at = row.get("submitted_at") or payment_row.get("paid_at") or ""

    return _render_registration_invoice_pdf_response(
        business_type=_resolve_application_business_type(row),
        company_name=company_name,
        applicant_email=applicant_email,
        payment_reference=payment_row.get("payment_reference", ""),
        amount_paid=float(payment_row.get("amount_paid", 0) or 0),
        submitted_at_iso=submitted_at,
        registration_code=registration_code,
    )


# ---------------------------------------------------------------------------
# Approval documents (Certificate of Registration + Form A)
# ---------------------------------------------------------------------------

def _ordinal_day_suffix(day: int) -> str:
    if 10 <= (day % 100) <= 20:
        return "th"
    return {1: "st", 2: "nd", 3: "rd"}.get(day % 10, "th")


def _format_long_date(iso_value: str) -> str:
    if not iso_value:
        return ""
    try:
        parsed = datetime.fromisoformat((iso_value or "").replace("Z", "+00:00"))
    except Exception:
        return iso_value or ""
    return f"{parsed.day}{_ordinal_day_suffix(parsed.day)} day of {parsed.strftime('%B %Y')}"


def _format_dd_mon_yyyy(iso_value: str) -> str:
    if not iso_value:
        return ""
    try:
        parsed = datetime.fromisoformat((iso_value or "").replace("Z", "+00:00"))
    except Exception:
        return iso_value or ""
    return parsed.strftime("%d-%b-%Y")


def _first_nonempty(*values):
    for value in values:
        if value is None:
            continue
        text = str(value).strip()
        if text:
            return text
    return ""


def _collect_approval_context(application_row: dict) -> dict:
    """Normalize an application row into the data shape used by Certificate and Form A."""
    application_row = application_row or {}
    payload = application_row.get("form_payload", {}) or {}
    applicant_email = (application_row.get("applicant_email", "") or "").strip().lower()
    company_name = (application_row.get("company_name", "") or "").strip() or "-"
    business_type = _first_nonempty(
        application_row.get("business_type"),
        payload.get("business_type"),
    )
    if not business_type:
        if payload.get("proprietor_details"):
            business_type = "Sole Proprietorship"
        elif payload.get("partnership_details"):
            business_type = "Partnership"
        elif payload.get("company_details"):
            business_type = "Company Limited by Guarantee"
        else:
            business_type = "Business"

    registration_code = _first_nonempty(
        application_row.get("business_registration_code"),
        payload.get("business_registration_code"),
        (payload.get("registration", {}) or {}).get("business_code"),
    ) or "-"

    proprietor = payload.get("proprietor_details", {}) or {}
    partner_1 = (payload.get("partners", [{}, {}]) or [{}, {}])
    if isinstance(partner_1, list) and partner_1:
        partner_primary = partner_1[0] or {}
    else:
        partner_primary = {}

    owner_first = _first_nonempty(proprietor.get("first_name"), partner_primary.get("first_name"))
    owner_middle = _first_nonempty(proprietor.get("middle_name"), partner_primary.get("middle_name"))
    owner_last = _first_nonempty(proprietor.get("last_name"), partner_primary.get("last_name"))
    owner_full_name = " ".join(part for part in [owner_first, owner_middle, owner_last] if part).strip()
    if not owner_full_name:
        owner_full_name = _first_nonempty(
            (payload.get("declaration", {}) or {}).get("full_name"),
            company_name,
        )

    office = payload.get("registered_office") or payload.get("principal_place") or {}
    residential = payload.get("residential_address", {}) or proprietor.get("residential_address", {}) or {}
    contact = payload.get("contact_information", {}) or {}
    principal_activity = payload.get("principal_activity", {}) or {}
    msme = payload.get("msme_details", {}) or {}

    submitted_at_iso = application_row.get("submitted_at", "") or ""
    approved_at_iso = application_row.get("reviewed_at", "") or ""

    dob_iso = _first_nonempty(proprietor.get("dob"), partner_primary.get("dob"))

    business_name_change = None
    for entry in (payload.get("amendment_history") or []):
        if not isinstance(entry, dict):
            continue
        if (entry.get("status") or "").strip().lower() != "approved":
            continue
        change = entry.get("business_name_change")
        if isinstance(change, dict) and change.get("from") and change.get("to"):
            business_name_change = {
                "from_name": change.get("from"),
                "to_name": change.get("to"),
                "changed_at_iso": change.get("changed_at") or entry.get("reviewed_at") or "",
            }
    # Loop keeps overwriting so the last (most recent) approved rename wins.

    ctx = {
        "applicant_email": applicant_email,
        "company_name": company_name,
        "business_type": business_type,
        "registration_code": registration_code,
        "submitted_at_iso": submitted_at_iso,
        "approved_at_iso": approved_at_iso,
        "business_details": {
            "business_name": company_name,
            "start_date": _format_dd_mon_yyyy(principal_activity.get("date_of_commencement") or submitted_at_iso),
            "principal_activity": (principal_activity.get("description") or "-").upper() or "-",
            "nature_of_business": ", ".join((payload.get("sectors") or [])) or "-",
            "objects": (principal_activity.get("description") or "-").upper() or "-",
            "registration_date": _format_dd_mon_yyyy(approved_at_iso or submitted_at_iso),
            "isic_code": principal_activity.get("isic_code_1") or "-",
            "isic_description": principal_activity.get("description") or "-",
        },
        "principal_place": {
            "digital_address": office.get("digital_address") or "-",
            "house": office.get("house") or "-",
            "street": office.get("street") or "-",
            "city": office.get("city") or "-",
            "district": office.get("district") or "-",
            "region": (office.get("region") or "-").upper(),
            "postal": _first_nonempty(office.get("postal_number"), office.get("digital_address")) or "-",
            "country": "Ghana",
        },
        "owner": {
            "first_name": (owner_first or "-").upper(),
            "surname": (owner_last or "-").upper(),
            "full_name": (owner_full_name or company_name).upper(),
            "dob": _format_dd_mon_yyyy(dob_iso),
            "nationality": (proprietor.get("nationality") or partner_primary.get("nationality") or "Ghanaian"),
            "gender": (proprietor.get("gender") or partner_primary.get("gender") or "-").upper(),
            "marital_status": (proprietor.get("marital_status") or partner_primary.get("marital_status") or "-").upper(),
        },
        "residence": {
            "digital_address": residential.get("digital_address") or office.get("digital_address") or "-",
            "house": residential.get("house") or office.get("house") or "-",
            "street": residential.get("street") or office.get("street") or "-",
            "city": residential.get("city") or office.get("city") or "-",
            "district": residential.get("district") or office.get("district") or "-",
            "region": (residential.get("region") or office.get("region") or "-").upper(),
            "country": "Ghana",
        },
        "contact": {
            "phone": contact.get("phone_1") or "-",
            "mobile": contact.get("mobile_1") or "-",
            "email": contact.get("email") or applicant_email or "-",
        },
        "sme": {
            "employees": msme.get("employees_envisaged") or "-",
            "revenue": msme.get("revenue_envisaged") or "-",
        },
        "business_name_change": business_name_change,
    }
    return ctx


def _collect_form3_export_context(application_row: dict) -> dict:
    """Normalize an application row into the data shape used by the Form 3 / Form 3B export.

    Company by Limited Shares and Company Limited by Guarantee share an
    (intentionally) near-identical `form_payload` shape — `principalActivity`,
    `registeredOffice`, `principalPlace`, `companyPostalAddress`,
    `companyContacts`, `declarationSignature`, `directors`, `secretary`,
    `beneficialOwners` — so one collector serves both; `shareholding` /
    per-director `sharesPercent` only exist (and only get rendered) for
    Limited Shares.
    """
    application_row = application_row or {}
    payload = application_row.get("form_payload", {}) or {}
    applicant_email = (application_row.get("applicant_email", "") or "").strip().lower()
    company_name = (application_row.get("company_name", "") or "").strip() or "-"
    business_type = _resolve_application_business_type(application_row)
    is_shares = _is_shares_business_type(business_type)

    registration_code = _first_nonempty(
        application_row.get("business_registration_code"),
        payload.get("business_registration_code"),
    ) or "-"

    return {
        "applicant_email": applicant_email,
        "company_name": company_name,
        "business_type": business_type,
        "is_shares": is_shares,
        "form_code": "FORM 3" if is_shares else "FORM 3B",
        "form_title": (
            "Company Limited by Shares (Registration Form)"
            if is_shares
            else "Company Limited by Guarantee (Supplementary Registration Form)"
        ),
        "act_citation": (
            "THE COMPANIES ACT, 2019 (ACT 992)"
            if is_shares
            else "THE COMPANIES ACT, 1963 (ACT 179)"
        ),
        "registration_code": registration_code,
        "submitted_at_iso": application_row.get("submitted_at", "") or "",
        "approved_at_iso": application_row.get("reviewed_at", "") or "",
        "principal_activity": payload.get("principalActivity", {}) or {},
        "registered_office": payload.get("registeredOffice", {}) or {},
        "principal_place": payload.get("principalPlace", {}) or {},
        "company_postal": payload.get("companyPostalAddress", {}) or {},
        "company_contacts": payload.get("companyContacts", {}) or {},
        "declaration_signature": payload.get("declarationSignature", {}) or {},
        "declaration_illiterate": payload.get("declarationIlliterate", {}) or {},
        "directors": payload.get("directors", []) or [],
        "secretary": payload.get("secretary", {}) or {},
        "beneficial_owners": payload.get("beneficialOwners", []) or [],
        "shareholding": payload.get("shareholding", {}) or {},
    }


def _form3_person_full_name(person: dict) -> str:
    parts = [person.get("title"), person.get("firstName"), person.get("middleName"), person.get("lastName")]
    name = " ".join(part for part in parts if part)
    return name or "-"


def _build_form3_sections(ctx: dict) -> list[dict]:
    is_shares = ctx.get("is_shares")
    pa = ctx.get("principal_activity") or {}
    ro = ctx.get("registered_office") or {}
    pp = ctx.get("principal_place") or {}
    cp = ctx.get("company_postal") or {}
    cc = ctx.get("company_contacts") or {}
    sections: list[dict] = []

    sections.append({
        "title": "Part I — Company Details",
        "rows": [
            ("Company Name", ctx.get("company_name")),
            ("Business Type", ctx.get("business_type")),
            ("Registration Code", ctx.get("registration_code")),
        ],
    })

    isic_codes = pa.get("isicCodes") or []
    sections.append({
        "title": "Part II — Principal Activities",
        "rows": [
            ("Description of Business Activities", pa.get("description")),
            ("Date of Commencement", _format_dd_mon_yyyy(pa.get("dateOfCommencement"))),
            ("Primary ISIC Code", pa.get("primaryIsicCode")),
            ("ISIC Codes", ", ".join(isic_codes) if isic_codes else ""),
        ],
    })

    sections.append({
        "title": "Part III — Registered Office Address",
        "rows": [
            ("House/Building/Flat/LMB", ro.get("houseBuildingFlatLmb")),
            ("Street", ro.get("street")),
            ("City", ro.get("city")),
            ("Region", ro.get("region")),
            ("District", ro.get("district")),
            ("Digital Address", ro.get("digitalAddress")),
        ],
    })

    sections.append({
        "title": "Part IV — Principal Place of Business",
        "rows": [
            ("House/Building/Flat/LMB", pp.get("houseBuildingFlatLmb")),
            ("Street", pp.get("street")),
            ("City", pp.get("city")),
            ("Region", pp.get("region")),
            ("District", pp.get("district")),
            ("Digital Address", pp.get("digitalAddress")),
        ],
    })

    sections.append({
        "title": "Part V — Company Postal Address",
        "rows": [
            ("Care of", cp.get("careOf")),
            ("Postal Type", cp.get("postalType")),
            ("Postal No.", cp.get("postalNo")),
            ("Postal Region", cp.get("postalRegion")),
            ("Postal District", cp.get("postalDistrict")),
            ("Postal Town", cp.get("postalTown")),
        ],
    })

    sections.append({
        "title": "Part VI — Company Contacts",
        "rows": [
            ("Phone No. 1", cc.get("phone1")),
            ("Phone No. 2", cc.get("phone2")),
            ("Mobile No. 1", cc.get("mobile1")),
            ("Mobile No. 2", cc.get("mobile2")),
            ("E-mail Address", cc.get("email")),
            ("Website", cc.get("website")),
        ],
    })

    def person_rows(person: dict) -> list[tuple[str, str]]:
        rows = [
            ("Full Name", _form3_person_full_name(person)),
            ("Gender", person.get("gender")),
            ("Date of Birth", _format_dd_mon_yyyy(person.get("dateOfBirth"))),
            ("Nationality", person.get("nationality")),
            ("Resident in Ghana", person.get("resident")),
            ("Mobile", person.get("mobile1")),
            ("Phone", person.get("phone1")),
            ("Email", person.get("email")),
        ]
        if is_shares:
            shares_value = person.get("sharesPercent")
            rows.append(("Shares (%)", f"{shares_value}%" if shares_value not in (None, "") else ""))
        rows.extend([
            ("Occupation", person.get("occupation")),
            ("House Number", person.get("houseNumber")),
            ("City", person.get("city")),
            ("Region", person.get("region")),
            ("District", person.get("district")),
            ("Box Number", person.get("boxNumber")),
            ("Digital Address", person.get("digitalAddress")),
            ("Signature Provided", "Yes" if person.get("signatureData") else "No"),
        ])
        return rows

    directors = ctx.get("directors") or []
    for index, director in enumerate(directors, start=1):
        sections.append({"title": f"Part VII — Director {index}", "rows": person_rows(director)})

    secretary = ctx.get("secretary") or {}
    if secretary.get("firstName") or secretary.get("lastName"):
        sections.append({"title": "Part VIII — Secretary", "rows": person_rows(secretary)})

    if is_shares:
        shareholding = ctx.get("shareholding") or {}
        total_shares = shareholding.get("totalSharesPercent")
        secretary_shares = shareholding.get("secretarySharesPercent")
        sections.append({
            "title": "Part IX — Shareholding Summary",
            "rows": [
                ("Number of Directors", shareholding.get("directorsCount")),
                ("Total Shares Allocated (%)", f"{total_shares}%" if total_shares not in (None, "") else ""),
                ("Secretary Shares (%)", f"{secretary_shares}%" if secretary_shares not in (None, "") else ""),
            ],
        })

    beneficial_owners = ctx.get("beneficial_owners") or []
    for index, owner in enumerate(beneficial_owners, start=1):
        owner_name = " ".join(
            part for part in [owner.get("firstName"), owner.get("middleName"), owner.get("lastName")] if part
        ) or "-"
        ownership_pct = owner.get("ownershipPercentage")
        sections.append({
            "title": f"Part X — Beneficial Owner {index}",
            "rows": [
                ("Full Name", owner_name),
                ("Ghana Card Number", owner.get("ghanaCard")),
                ("Ownership / Voting Interest (%)", f"{ownership_pct}%" if ownership_pct not in (None, "") else ""),
                ("Nature of Control", owner.get("natureOfControl")),
                ("Email", owner.get("email")),
                ("Phone", owner.get("phone")),
                ("Address", owner.get("address")),
            ],
        })

    ds = ctx.get("declaration_signature") or {}
    sections.append({
        "title": "Part XI — Declaration",
        "rows": [
            ("Signature Provided", "Yes" if ds.get("signatureData") else "No"),
            ("Signature Date", _format_dd_mon_yyyy(ds.get("signatureDate"))),
        ],
    })

    di = ctx.get("declaration_illiterate") or {}
    if di.get("readerName") or di.get("readerAddress") or di.get("readerSignature"):
        sections.append({
            "title": "Part XI(b) — Declaration by Director/Signatory Who Cannot Read or Write",
            "rows": [
                ("Name of Person Who Read Document", di.get("readerName")),
                ("Address of Reader", di.get("readerAddress")),
                ("Language Used", di.get("language")),
                ("Reader's Signature", di.get("readerSignature")),
                ("Reader's Declaration Date", _format_dd_mon_yyyy(di.get("readerDate"))),
            ],
        })

    sections.append({
        "title": "Approval",
        "rows": [
            ("Approved On", format_datetime(ctx.get("approved_at_iso")) or "-"),
            ("Registration Code", ctx.get("registration_code")),
        ],
    })

    return sections


def _build_form3_pdf_bytes(ctx: dict) -> bytes:
    """Render the FORM 3 / FORM 3B export as a paginated PDF.

    Directors and beneficial owners are variable-length, so this paginates
    dynamically (unlike the fixed 3-page Form A layout): a lightweight dry
    run estimates the page count for the "Page N of M" footer, then the real
    pass draws the same sections and starts a new page whenever a section or
    row would run past the bottom margin.
    """
    buffer = BytesIO()
    pdf = canvas.Canvas(buffer, pagesize=A4)
    page_width, page_height = A4
    margin = 18 * mm
    bottom_limit = margin + 10 * mm

    title_lines = [
        ctx.get("form_code", "FORM 3"),
        ctx.get("act_citation", "THE COMPANIES ACT"),
        ctx.get("form_title", "Company Registration"),
        f"Registration – {ctx.get('business_type', 'Business')}",
    ]
    header_info = {"reg_no": ctx.get("registration_code", "-")}
    sections = _build_form3_sections(ctx)
    top_y = page_height - margin - 8 * mm - 6 * mm - 6 * mm - 4 * mm - 6 * mm - 2 * mm - 4 * mm

    def estimate_total_pages() -> int:
        page_no = 1
        y = top_y
        for section in sections:
            if y - 10 * mm < bottom_limit:
                page_no += 1
                y = top_y
            y -= 10 * mm
            for _label, _value in section["rows"]:
                if y - 6 * mm < bottom_limit:
                    page_no += 1
                    y = top_y
                y -= 6 * mm
            y -= 4 * mm
        return page_no

    total_pages = estimate_total_pages()

    page_no = 1
    y = _form_a_draw_page_frame(
        pdf,
        page_width=page_width,
        page_height=page_height,
        title_lines=title_lines,
        header_info=header_info,
        page_no=page_no,
        total_pages=total_pages,
    )

    def start_new_page():
        nonlocal page_no, y
        pdf.showPage()
        page_no += 1
        y = _form_a_draw_page_frame(
            pdf,
            page_width=page_width,
            page_height=page_height,
            title_lines=title_lines,
            header_info=header_info,
            page_no=page_no,
            total_pages=max(total_pages, page_no),
        )

    for section in sections:
        if y - 10 * mm < bottom_limit:
            start_new_page()
        y = _form_a_draw_section_title(pdf, x=margin, y=y, text=section["title"], page_width=page_width, margin=margin)
        for label, value in section["rows"]:
            if y - 6 * mm < bottom_limit:
                start_new_page()
            y = _form_a_draw_row(pdf, x=margin, y=y, label=label, value=value)
        y -= 4 * mm

    pdf.showPage()
    pdf.save()
    data = buffer.getvalue()
    buffer.close()
    return data


_CERT_IMAGE_CACHE = {}


def _fetch_certificate_image(url: str):
    """Fetch a remote image once and cache as a reportlab ImageReader.

    Returns None silently on any failure so the certificate still renders
    with clean text placeholders.
    """
    if not url:
        return None
    if url in _CERT_IMAGE_CACHE:
        return _CERT_IMAGE_CACHE[url]
    try:
        from reportlab.lib.utils import ImageReader

        req = url_request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
        with url_request.urlopen(req, timeout=6) as resp:
            data = resp.read()
        reader = ImageReader(BytesIO(data))
        _CERT_IMAGE_CACHE[url] = reader
        return reader
    except Exception:
        _CERT_IMAGE_CACHE[url] = None
        return None


def _draw_certificate_security_frame(pdf, *, page_width, page_height):
    """Recreate the blue scalloped security frame from the reference HTML.

    Mirrors the decorative ring pattern on the top/bottom bands and the
    left/right side rails of the certificate, followed by an inner
    hairline paper border.
    """
    outer_pad = 28
    strip_h = 32
    side_w = 30

    blue_light = colors.HexColor("#2748ab")
    blue_mid = colors.HexColor("#2048a3")
    blue_dark = colors.HexColor("#17378f")
    ring_outline = colors.HexColor("#1a3d9b")

    pdf.saveState()

    # Four solid blue bars forming the outer frame. We draw a gradient feel by
    # layering a slightly lighter strip on top of a darker base.
    def _filled_strip(x, y, w, h):
        pdf.setFillColor(blue_dark)
        pdf.rect(x, y, w, h, stroke=0, fill=1)
        pdf.setFillColor(blue_light)
        pdf.rect(x, y + h * 0.55, w, h * 0.45, stroke=0, fill=1)
        pdf.setFillColor(blue_mid)
        pdf.rect(x, y + h * 0.28, w, h * 0.25, stroke=0, fill=1)

    # Top / bottom bands span the full inside width
    top_band_y = page_height - outer_pad - strip_h
    bottom_band_y = outer_pad
    band_x = outer_pad
    band_w = page_width - 2 * outer_pad
    _filled_strip(band_x, top_band_y, band_w, strip_h)
    _filled_strip(band_x, bottom_band_y, band_w, strip_h)

    # Left / right rails span only the middle of the page (between bands)
    rail_y = outer_pad + strip_h
    rail_h = page_height - 2 * outer_pad - 2 * strip_h
    _filled_strip(outer_pad, rail_y, side_w, rail_h)
    _filled_strip(page_width - outer_pad - side_w, rail_y, side_w, rail_h)

    # Ring motif on the bands (repeat every 26pt along the horizontal)
    pdf.setStrokeColor(ring_outline)
    pdf.setLineWidth(1.2)

    ring_outer = 6.2
    ring_inner = 3.4
    ring_y_top = top_band_y + strip_h - 24 + 6  # align near bottom of top band
    ring_y_bot = bottom_band_y + 8 + 2
    x = outer_pad + 13
    while x < page_width - outer_pad - 6:
        for cy in (ring_y_top, ring_y_bot):
            pdf.setFillColor(ring_outline)
            pdf.circle(x, cy, ring_outer, stroke=1, fill=1)
            pdf.setFillColor(blue_dark)
            pdf.circle(x, cy, ring_inner, stroke=0, fill=1)
        x += 26

    # Ring motif on vertical rails (repeat every 26pt vertically)
    ring_x_left = outer_pad + 22
    ring_x_right = page_width - outer_pad - 22
    y = top_band_y - 14
    while y > rail_y + 14:
        for cx in (ring_x_left, ring_x_right):
            pdf.setFillColor(ring_outline)
            pdf.circle(cx, y, ring_outer, stroke=1, fill=1)
            pdf.setFillColor(blue_dark)
            pdf.circle(cx, y, ring_inner, stroke=0, fill=1)
        y -= 26

    # Inner paper hairline
    inner_pad = 44
    pdf.setStrokeColor(colors.HexColor("#e5e7eb"))
    pdf.setLineWidth(0.6)
    pdf.setFillColor(colors.white)
    pdf.rect(
        inner_pad,
        inner_pad,
        page_width - 2 * inner_pad,
        page_height - 2 * inner_pad,
        stroke=1,
        fill=0,
    )

    pdf.restoreState()


# Backwards compatible alias (kept in case any other code still imports it)
_draw_decorative_border = _draw_certificate_security_frame


def _draw_coat_of_arms_placeholder(pdf, *, cx, top_y, width=70):
    """Draw a simple stylized shield that reads as the Ghana coat of arms
    on the certificate when the online image cannot be fetched."""
    pdf.saveState()
    pdf.setStrokeColor(colors.HexColor("#14377d"))
    pdf.setFillColor(colors.HexColor("#f7f9ff"))
    pdf.setLineWidth(1.4)

    w = width
    h = width * 0.95
    left = cx - w / 2
    right = cx + w / 2
    top = top_y
    bottom = top - h

    p = pdf.beginPath()
    p.moveTo(left, top - 6)
    p.lineTo(right, top - 6)
    p.lineTo(right, top - h * 0.55)
    p.curveTo(right, bottom + h * 0.1, cx + w * 0.2, bottom, cx, bottom)
    p.curveTo(cx - w * 0.2, bottom, left, bottom + h * 0.1, left, top - h * 0.55)
    p.close()
    pdf.drawPath(p, stroke=1, fill=1)

    # Simple cross
    pdf.setStrokeColor(colors.HexColor("#c7a03a"))
    pdf.setLineWidth(1.2)
    pdf.line(cx, top - 14, cx, bottom + 14)
    pdf.line(left + 10, top - h / 2, right - 10, top - h / 2)

    # Star in centre
    pdf.setFillColor(colors.HexColor("#14377d"))
    pdf.circle(cx, top - h / 2, 3.5, stroke=0, fill=1)

    pdf.restoreState()


def _draw_orc_logo_placeholder(pdf, *, x, y, width=150):
    """Compact, formal text mark used where the online ORC logo banner sits."""
    pdf.saveState()
    height = 38
    pdf.setFillColor(colors.HexColor("#f2f6ff"))
    pdf.setStrokeColor(colors.HexColor("#14377d"))
    pdf.setLineWidth(0.8)
    pdf.roundRect(x, y - height, width, height, 5, stroke=1, fill=1)

    pdf.setFillColor(colors.HexColor("#14377d"))
    pdf.setFont("Helvetica-Bold", 11.5)
    pdf.drawString(x + 10, y - 15, "ORC")
    pdf.setFont("Helvetica-Bold", 7.8)
    pdf.drawString(x + 36, y - 14, "OFFICE OF THE REGISTRAR")
    pdf.drawString(x + 36, y - 23, "OF COMPANIES")
    pdf.setFillColor(colors.HexColor("#c7a03a"))
    pdf.setFont("Helvetica-Bold", 6.5)
    pdf.drawString(x + 36, y - 32, "GHANA BUSINESS REGISTRY")
    pdf.restoreState()


def _build_certificate_pdf_bytes(ctx: dict) -> bytes:
    """Build the Certificate of Registration PDF that mirrors the reference
    HTML template: blue scalloped security frame, Reg No meta, ORC logo
    and Ghana coat of arms, Act title, main title, certifying body paragraph,
    bold business name, ordinal date, and hand-signed signature block."""
    buffer = BytesIO()
    pdf = canvas.Canvas(buffer, pagesize=A4)
    page_width, page_height = A4

    # 1. Decorative security frame
    _draw_certificate_security_frame(pdf, page_width=page_width, page_height=page_height)

    # Inner content area starts at 44pt + padding (matches the HTML .content)
    content_left = 44 + 28
    content_right = page_width - 44 - 28
    content_top = page_height - 44 - 24

    # 2. Top meta row (Reg No)
    pdf.setFillColor(colors.HexColor("#111111"))
    pdf.setFont("Helvetica-Bold", 12)
    pdf.drawString(content_left, content_top, f"Reg No.   {ctx.get('registration_code', '-')}")

    # 3. Logo row (ORC logo left, Ghana coat of arms right)
    logo_row_top = content_top - 28
    orc_logo = _fetch_certificate_image(
        "https://managingghana.com/wp-content/uploads/2025/08/Ghanas-Company-Registry-Launches-24-Hour-Business-Registration-Service-1-1140x445.webp"
    )
    if orc_logo is not None:
        try:
            pdf.drawImage(
                orc_logo,
                content_left,
                logo_row_top - 55,
                width=170,
                height=55,
                mask="auto",
                preserveAspectRatio=True,
            )
        except Exception:
            _draw_orc_logo_placeholder(pdf, x=content_left, y=logo_row_top, width=170)
    else:
        _draw_orc_logo_placeholder(pdf, x=content_left, y=logo_row_top, width=170)

    coat_cx = content_right - 40
    coat_top = logo_row_top - 4
    coat_img = _fetch_certificate_image(
        "https://upload.wikimedia.org/wikipedia/commons/thumb/5/59/Coat_of_arms_of_Ghana.svg/500px-Coat_of_arms_of_Ghana.svg.png"
    )
    if coat_img is not None:
        try:
            pdf.drawImage(
                coat_img,
                coat_cx - 30,
                coat_top - 62,
                width=60,
                height=60,
                mask="auto",
                preserveAspectRatio=True,
            )
        except Exception:
            _draw_coat_of_arms_placeholder(pdf, cx=coat_cx, top_y=coat_top, width=64)
    else:
        _draw_coat_of_arms_placeholder(pdf, cx=coat_cx, top_y=coat_top, width=64)

    pdf.setFillColor(colors.HexColor("#333333"))
    pdf.setFont("Helvetica", 9.5)
    pdf.drawCentredString(coat_cx, coat_top - 74, "REPUBLIC OF GHANA")

    # 4. Act title
    act_y = logo_row_top - 95
    pdf.setFillColor(colors.HexColor("#111111"))
    pdf.setFont("Helvetica-Bold", 14)
    pdf.drawCentredString(
        page_width / 2.0,
        act_y,
        "The Registration of Business Names Act, 1962 (No.151)",
    )

    # 5. Main title
    main_title_y = act_y - 40
    pdf.setFillColor(colors.HexColor("#111111"))
    pdf.setFont("Helvetica", 30)
    pdf.drawCentredString(page_width / 2.0, main_title_y, "Certificate of Registration")

    # 6. Body paragraph
    body_y = main_title_y - 55
    pdf.setFillColor(colors.HexColor("#111111"))
    pdf.setFont("Helvetica", 13)
    pdf.drawCentredString(
        page_width / 2.0,
        body_y,
        "I hereby certify that the following Business Name has been",
    )
    pdf.drawCentredString(
        page_width / 2.0,
        body_y - 20,
        "registered under the above-mentioned Act as No.",
    )
    reg_code = ctx.get("registration_code", "-")
    # bold code inline, followed by ", viz,"
    code_bold_width = pdf.stringWidth(reg_code, "Helvetica-Bold", 13)
    tail_width = pdf.stringWidth(", viz,", "Helvetica", 13)
    start_x = (page_width - (code_bold_width + tail_width)) / 2
    pdf.setFont("Helvetica-Bold", 13)
    pdf.drawString(start_x, body_y - 40, reg_code)
    pdf.setFont("Helvetica", 13)
    pdf.drawString(start_x + code_bold_width, body_y - 40, ", viz,")

    # 7. Business name
    biz_y = body_y - 85
    pdf.setFont("Helvetica-Bold", 18)
    pdf.setFillColor(colors.HexColor("#111111"))
    pdf.drawCentredString(
        page_width / 2.0,
        biz_y,
        (ctx.get("company_name", "-") or "-").upper(),
    )

    # 8. Date line (left side)
    date_y = biz_y - 70
    pdf.setFont("Helvetica", 13)
    pdf.setFillColor(colors.HexColor("#111111"))
    long_date = _format_long_date(ctx.get("approved_at_iso") or ctx.get("submitted_at_iso"))
    if long_date:
        pdf.drawString(content_left + 8, date_y, f"Dated this {long_date}")

    # 8b. Business name change note — only drawn if the business was renamed
    # since first registration; pushes the signature block down to make room.
    sig_offset = 55
    name_change = ctx.get("business_name_change")
    if isinstance(name_change, dict) and name_change.get("from_name") and name_change.get("to_name"):
        note_top = date_y - 26
        note_height = 62
        note_left = content_left
        note_width = content_right - content_left
        pdf.saveState()
        pdf.setFillColor(colors.HexColor("#f7f7f7"))
        pdf.setStrokeColor(colors.HexColor("#d9d9d9"))
        pdf.setLineWidth(0.8)
        pdf.roundRect(note_left, note_top - note_height, note_width, note_height, 5, stroke=1, fill=1)

        pdf.setFillColor(colors.HexColor("#333333"))
        pdf.setFont("Helvetica", 9)
        pdf.drawCentredString(
            page_width / 2.0,
            note_top - 15,
            f"Formerly registered as {name_change['from_name'].upper()} — renamed to:",
        )
        pdf.setFillColor(colors.HexColor("#1a1a1a"))
        pdf.setFont("Helvetica-Bold", 15)
        pdf.drawCentredString(page_width / 2.0, note_top - 34, name_change["to_name"].upper())
        changed_display = _format_long_date(name_change.get("changed_at_iso", ""))
        if changed_display:
            pdf.setFillColor(colors.HexColor("#555555"))
            pdf.setFont("Helvetica-Oblique", 8.5)
            pdf.drawCentredString(page_width / 2.0, note_top - 49, f"Name changed on {changed_display}.")
        pdf.restoreState()
        sig_offset = 55 + note_height + 20

    # 9. Signature block (right side)
    sig_box_w = 200
    sig_box_x = content_right - sig_box_w
    sig_line_y = date_y - sig_offset
    # "Ofori" signature text rotated slightly
    pdf.saveState()
    pdf.translate(sig_box_x + sig_box_w / 2, sig_line_y + 20)
    pdf.rotate(-7)
    pdf.setFont("Helvetica-Oblique", 38)
    pdf.setFillColor(colors.HexColor("#333333"))
    pdf.drawCentredString(0, 0, "Ofori")
    pdf.restoreState()
    # dotted line
    pdf.setStrokeColor(colors.HexColor("#9f9f9f"))
    pdf.setLineWidth(0.8)
    pdf.setDash(1, 2)
    pdf.line(sig_box_x, sig_line_y, sig_box_x + sig_box_w, sig_line_y)
    pdf.setDash()
    pdf.setFillColor(colors.HexColor("#333333"))
    pdf.setFont("Helvetica", 10.5)
    pdf.drawCentredString(sig_box_x + sig_box_w / 2, sig_line_y - 14, "For: Registrar of Business Names")

    pdf.showPage()
    pdf.save()
    data = buffer.getvalue()
    buffer.close()
    return data


def _form_a_draw_page_frame(pdf, *, page_width, page_height, title_lines, header_info, page_no, total_pages):
    margin = 18 * mm

    # Watermark — auto-fit width so the full "CERTIFIED TRUE COPY" text
    # always renders without being clipped at the page edges.
    pdf.saveState()
    watermark_text = "CERTIFIED TRUE COPY"
    angle_deg = -30
    angle_rad = math.radians(abs(angle_deg))
    # Keep a safety margin on the rotated bounding box so the glyphs never
    # touch the page edge.
    usable_width = (page_width - 40) / math.cos(angle_rad) - 40
    font_size = 60
    while font_size > 20:
        text_width = pdf.stringWidth(watermark_text, "Helvetica-Bold", font_size)
        if text_width <= usable_width:
            break
        font_size -= 2
    pdf.setFont("Helvetica-Bold", font_size)
    pdf.setFillColor(colors.Color(0, 0, 0, alpha=0.06))
    pdf.translate(page_width / 2, page_height / 2)
    pdf.rotate(angle_deg)
    pdf.drawCentredString(0, 0, watermark_text)
    pdf.restoreState()

    # Header title block
    y = page_height - margin - 8 * mm
    pdf.setFillColor(colors.HexColor("#0f172a"))
    pdf.setFont("Helvetica-Bold", 13)
    pdf.drawCentredString(page_width / 2, y, title_lines[0])
    y -= 6 * mm
    pdf.setFont("Helvetica-Bold", 11.5)
    pdf.drawCentredString(page_width / 2, y, title_lines[1])
    y -= 6 * mm
    pdf.setFont("Helvetica-Bold", 12)
    pdf.setFillColor(colors.HexColor("#14377d"))
    pdf.drawCentredString(page_width / 2, y, title_lines[2])

    # Separator line
    y -= 4 * mm
    pdf.setStrokeColor(colors.HexColor("#0f172a"))
    pdf.setLineWidth(1.2)
    pdf.line(margin, y, page_width - margin, y)

    # Registration No row
    y -= 6 * mm
    pdf.setFillColor(colors.HexColor("#0f172a"))
    pdf.setFont("Helvetica-Bold", 10.5)
    pdf.drawString(margin, y, f"Registration No: {header_info.get('reg_no', '-')}")

    y -= 2 * mm
    pdf.setStrokeColor(colors.HexColor("#94a3b8"))
    pdf.setLineWidth(0.5)
    pdf.line(margin, y, page_width - margin, y)

    # Footer
    pdf.setFillColor(colors.HexColor("#334155"))
    pdf.setFont("Helvetica", 9)
    pdf.drawString(margin, margin - 2 * mm, title_lines[3])
    pdf.drawRightString(page_width - margin, margin - 2 * mm, f"Page {page_no} of {total_pages}")

    return y - 4 * mm


def _form_a_draw_section_title(pdf, *, x, y, text, page_width, margin):
    pdf.setStrokeColor(colors.HexColor("#0f172a"))
    pdf.setLineWidth(1.1)
    pdf.line(x, y + 4, page_width - margin, y + 4)
    pdf.setFillColor(colors.HexColor("#14377d"))
    pdf.setFont("Helvetica-Bold", 11)
    pdf.drawString(x, y - 4 * mm, text)
    return y - 10 * mm


def _form_a_draw_row(pdf, *, x, y, label, value, label_width=55 * mm):
    pdf.setFillColor(colors.HexColor("#334155"))
    pdf.setFont("Helvetica", 10)
    pdf.drawString(x, y, f"{label}")
    pdf.setFillColor(colors.HexColor("#0f172a"))
    pdf.setFont("Helvetica", 10)
    pdf.drawString(x + label_width, y, f": {value if value not in (None, '') else '-'}")
    return y - 6 * mm


def _build_form_a_pdf_bytes(ctx: dict) -> bytes:
    buffer = BytesIO()
    pdf = canvas.Canvas(buffer, pagesize=A4)
    page_width, page_height = A4
    margin = 18 * mm

    form_code = "FORM B" if _is_partnership_business_type(ctx.get("business_type", "")) else "FORM A"
    title_lines = [
        form_code,
        "REGISTRATION OF BUSINESS NAMES ACT, 1962 (ACT 151)",
        f"REGISTRATION OF BUSINESS NAME – {(ctx.get('business_type', 'BUSINESS') or 'BUSINESS').upper()}",
        f"Registration – {ctx.get('business_type', 'Business')}",
    ]
    header_info = {"reg_no": ctx.get("registration_code", "-")}
    total_pages = 3

    # ---- Page 1 ----
    y = _form_a_draw_page_frame(
        pdf,
        page_width=page_width,
        page_height=page_height,
        title_lines=title_lines,
        header_info=header_info,
        page_no=1,
        total_pages=total_pages,
    )
    y = _form_a_draw_section_title(pdf, x=margin, y=y, text="Part - I   Business Details", page_width=page_width, margin=margin)
    bd = ctx["business_details"]
    y = _form_a_draw_row(pdf, x=margin, y=y, label="Business Name", value=bd["business_name"])
    y = _form_a_draw_row(pdf, x=margin, y=y, label="Start Date", value=bd["start_date"] or "-")
    y = _form_a_draw_row(pdf, x=margin, y=y, label="Principal Activity", value=bd["principal_activity"])
    y = _form_a_draw_row(pdf, x=margin, y=y, label="Nature of Business/Sector(s)", value=bd["nature_of_business"])
    y = _form_a_draw_row(pdf, x=margin, y=y, label="Objects of the Company", value=bd["objects"])
    y = _form_a_draw_row(pdf, x=margin, y=y, label="Registration Date", value=bd["registration_date"] or "-")

    y -= 4 * mm
    y = _form_a_draw_section_title(pdf, x=margin, y=y, text="Part - II   Industrial Classification", page_width=page_width, margin=margin)
    y = _form_a_draw_row(pdf, x=margin, y=y, label="ISIC Code", value=bd["isic_code"])
    y = _form_a_draw_row(pdf, x=margin, y=y, label="ISIC Description", value=bd["isic_description"])
    y = _form_a_draw_row(pdf, x=margin, y=y, label="Primary", value="Yes")

    y -= 4 * mm
    y = _form_a_draw_section_title(pdf, x=margin, y=y, text="Part - III   Address Details", page_width=page_width, margin=margin)
    pdf.setFillColor(colors.HexColor("#0f172a"))
    pdf.setFont("Helvetica-Bold", 10)
    pdf.drawString(margin, y, "Principal Place of Business")
    y -= 6 * mm

    pp = ctx["principal_place"]
    y = _form_a_draw_row(pdf, x=margin, y=y, label="Digital Address", value=pp["digital_address"])
    y = _form_a_draw_row(pdf, x=margin, y=y, label="House/Building/Flat No.", value=pp["house"])
    y = _form_a_draw_row(pdf, x=margin, y=y, label="Street", value=pp["street"])
    y = _form_a_draw_row(pdf, x=margin, y=y, label="City", value=pp["city"])
    y = _form_a_draw_row(pdf, x=margin, y=y, label="District", value=pp["district"])
    y = _form_a_draw_row(pdf, x=margin, y=y, label="Region", value=pp["region"])
    y = _form_a_draw_row(pdf, x=margin, y=y, label="P.O Box", value=pp["postal"])
    y = _form_a_draw_row(pdf, x=margin, y=y, label="Country", value=pp["country"])

    pdf.showPage()

    # ---- Page 2 ----
    y = _form_a_draw_page_frame(
        pdf,
        page_width=page_width,
        page_height=page_height,
        title_lines=title_lines,
        header_info=header_info,
        page_no=2,
        total_pages=total_pages,
    )
    owner_section_title = (
        "Part - IV   Proprietor / Proprietress"
        if (ctx.get("business_type", "").lower().startswith("sole"))
        else "Part - IV   Primary Officer / Partner"
    )
    y = _form_a_draw_section_title(pdf, x=margin, y=y, text=owner_section_title, page_width=page_width, margin=margin)
    owner = ctx["owner"]
    y = _form_a_draw_row(pdf, x=margin, y=y, label="First Name", value=owner["first_name"])
    y = _form_a_draw_row(pdf, x=margin, y=y, label="Surname", value=owner["surname"])
    y = _form_a_draw_row(pdf, x=margin, y=y, label="Date of Birth", value=owner["dob"] or "-")
    y = _form_a_draw_row(pdf, x=margin, y=y, label="Nationality", value=owner["nationality"])
    y = _form_a_draw_row(pdf, x=margin, y=y, label="Gender", value=owner["gender"])
    y = _form_a_draw_row(pdf, x=margin, y=y, label="Marital Status", value=owner["marital_status"])

    y -= 4 * mm
    y = _form_a_draw_section_title(pdf, x=margin, y=y, text="Part - V   Residential Address", page_width=page_width, margin=margin)
    res = ctx["residence"]
    y = _form_a_draw_row(pdf, x=margin, y=y, label="Digital Address", value=res["digital_address"])
    y = _form_a_draw_row(pdf, x=margin, y=y, label="House/Flat", value=res["house"])
    y = _form_a_draw_row(pdf, x=margin, y=y, label="Street", value=res["street"])
    y = _form_a_draw_row(pdf, x=margin, y=y, label="City", value=res["city"])
    y = _form_a_draw_row(pdf, x=margin, y=y, label="District", value=res["district"])
    y = _form_a_draw_row(pdf, x=margin, y=y, label="Region", value=res["region"])
    y = _form_a_draw_row(pdf, x=margin, y=y, label="Country", value=res["country"])

    y -= 4 * mm
    y = _form_a_draw_section_title(pdf, x=margin, y=y, text="Part - VIII   Contact", page_width=page_width, margin=margin)
    contact = ctx["contact"]
    y = _form_a_draw_row(pdf, x=margin, y=y, label="Phone No", value=contact["phone"])
    y = _form_a_draw_row(pdf, x=margin, y=y, label="Mobile No", value=contact["mobile"])
    y = _form_a_draw_row(pdf, x=margin, y=y, label="Email", value=contact["email"])

    pdf.showPage()

    # ---- Page 3 ----
    y = _form_a_draw_page_frame(
        pdf,
        page_width=page_width,
        page_height=page_height,
        title_lines=title_lines,
        header_info=header_info,
        page_no=3,
        total_pages=total_pages,
    )
    y = _form_a_draw_section_title(pdf, x=margin, y=y, text="Part - IX   SME Details", page_width=page_width, margin=margin)
    sme = ctx["sme"]
    y = _form_a_draw_row(pdf, x=margin, y=y, label="No. of Employees", value=sme["employees"])
    y = _form_a_draw_row(pdf, x=margin, y=y, label="Revenue Envisaged", value=sme["revenue"])

    y -= 6 * mm
    y = _form_a_draw_section_title(pdf, x=margin, y=y, text="Part - X   Owner", page_width=page_width, margin=margin)

    owner_name_y = y
    pdf.setFillColor(colors.HexColor("#334155"))
    pdf.setFont("Helvetica", 10)
    pdf.drawString(margin, owner_name_y, f"Owner's Name:")
    pdf.setFillColor(colors.HexColor("#0f172a"))
    pdf.setFont("Helvetica-Bold", 11)
    pdf.drawString(margin + 35 * mm, owner_name_y, owner["full_name"])

    pdf.setFillColor(colors.HexColor("#334155"))
    pdf.setFont("Helvetica", 10)
    pdf.drawString(page_width / 2 + 10 * mm, owner_name_y, "Signed:")
    pdf.setStrokeColor(colors.HexColor("#0f172a"))
    pdf.setDash(1, 2)
    pdf.setLineWidth(0.6)
    pdf.line(page_width / 2 + 30 * mm, owner_name_y - 1 * mm, page_width - margin - 5 * mm, owner_name_y - 1 * mm)
    pdf.setDash()

    # Approval note
    y = owner_name_y - 30 * mm
    pdf.setFillColor(colors.HexColor("#14377d"))
    pdf.setFont("Helvetica-Bold", 11)
    pdf.drawString(margin, y, "Approval")
    pdf.setFillColor(colors.HexColor("#334155"))
    pdf.setFont("Helvetica", 10)
    approved_display = format_datetime(ctx.get("approved_at_iso")) or "-"
    pdf.drawString(margin, y - 6 * mm, f"This application was approved on: {approved_display}")
    pdf.drawString(margin, y - 12 * mm, f"Registration Code: {ctx.get('registration_code', '-')}")

    pdf.showPage()
    pdf.save()
    data = buffer.getvalue()
    buffer.close()
    return data


def _fetch_application_for_documents(supabase, application_id: str) -> dict | None:
    if not supabase or not application_id:
        return None
    try:
        response = (
            supabase.table("company_applications")
            .select("*")
            .eq("id", application_id)
            .limit(1)
            .execute()
        )
        row = (response.data or [None])[0]
        return row
    except Exception:
        return None


def _ensure_can_download_approval_docs(request, application_row: dict) -> bool:
    """Access gate: IT unit, admin, and approval agent always allowed, owner allowed only when approved."""
    if not application_row:
        return False
    is_admin = request.session.get("is_portal_admin")
    is_it = request.session.get("is_it_unit")
    is_approval_agent = request.session.get("is_approval_agent")
    if is_admin or is_it or is_approval_agent:
        return True
    applicant_email = (application_row.get("applicant_email") or "").strip().lower()
    current_email = (request.user.email or request.user.username or "").strip().lower()
    status = (application_row.get("application_status") or "").strip().lower()
    if applicant_email and applicant_email == current_email and status == "approved":
        return True
    return False


def _build_certificate_template_context(ctx: dict) -> dict:
    """Convert approval context into the template variable dict for the certificate HTML."""
    date_day = ""
    date_suffix = ""
    date_month_year = ""
    _iso = (ctx.get("approved_at_iso") or ctx.get("submitted_at_iso") or "").replace("Z", "+00:00")
    if _iso.strip("+00:00"):
        try:
            from datetime import datetime as _dt
            _parsed = _dt.fromisoformat(_iso)
            date_day = str(_parsed.day)
            date_suffix = _ordinal_day_suffix(_parsed.day)
            date_month_year = _parsed.strftime("%B %Y")
        except Exception:
            pass

    business_name_change = ctx.get("business_name_change")
    name_change_ctx = None
    if isinstance(business_name_change, dict) and business_name_change.get("from_name") and business_name_change.get("to_name"):
        name_change_ctx = {
            "from_name": business_name_change["from_name"],
            "to_name": business_name_change["to_name"],
            "changed_at": _format_long_date(business_name_change.get("changed_at_iso", "")),
        }

    return {
        "registration_code": ctx.get("registration_code", "-"),
        "company_name": ctx.get("company_name", "-"),
        "date_day": date_day,
        "date_suffix": date_suffix,
        "date_month_year": date_month_year,
        "business_name_change": name_change_ctx,
    }


def _html_to_pdf_playwright(html: str) -> bytes:
    """Render an HTML string to PDF bytes using Playwright/Chromium.

    Viewport is locked to 595×842px to match the .page div exactly, so the
    PDF page contains only the certificate with no surrounding space.
    print_background=True preserves all CSS backgrounds, gradients, and
    clip-paths so the output is pixel-accurate to the browser view.
    """
    from playwright.sync_api import sync_playwright
    with sync_playwright() as p:
        browser = p.chromium.launch()
        try:
            page = browser.new_page(viewport={"width": 595, "height": 842})
            page.set_content(html, wait_until="networkidle")
            pdf_bytes = page.pdf(
                width="595px",
                height="842px",
                print_background=True,
                margin={"top": "0", "right": "0", "bottom": "0", "left": "0"},
            )
        finally:
            browser.close()
    return pdf_bytes


def download_certificate_of_registration(request):
    if not request.user.is_authenticated:
        messages.error(request, "Please login to continue.")
        return redirect("account")
    application_id = (request.GET.get("application_id", "") or "").strip()
    supabase = get_service_supabase_client()
    row = _fetch_application_for_documents(supabase, application_id)
    if not row or not _ensure_can_download_approval_docs(request, row):
        messages.error(request, "Certificate is not available for this application.")
        return redirect("user_dashboard")
    ctx = _collect_approval_context(row)
    tpl_ctx = _build_certificate_template_context(ctx)

    if request.GET.get("format") == "pdf":
        from django.template.loader import render_to_string
        html = render_to_string("certificate_of_registration.html", tpl_ctx, request=request)
        try:
            pdf_bytes = _html_to_pdf_playwright(html)
        except Exception:
            # Fallback to ReportLab if Playwright fails
            pdf_bytes = _build_certificate_pdf_bytes(ctx)
        filename = f"certificate-{(ctx['registration_code'] or 'registration').strip()}.pdf"
        response = HttpResponse(pdf_bytes, content_type="application/pdf")
        response["Content-Disposition"] = f'attachment; filename="{filename}"'
        return response

    return render(request, "certificate_of_registration.html", tpl_ctx)


def download_form_a_registration(request):
    if not request.user.is_authenticated:
        messages.error(request, "Please login to continue.")
        return redirect("account")
    application_id = (request.GET.get("application_id", "") or "").strip()
    supabase = get_service_supabase_client()
    row = _fetch_application_for_documents(supabase, application_id)
    if not row or not _ensure_can_download_approval_docs(request, row):
        messages.error(request, "This registration document is not available for this application.")
        return redirect("user_dashboard")

    business_type = _resolve_application_business_type(row)
    if _is_shares_business_type(business_type) or _is_guarantee_business_type(business_type):
        ctx = _collect_form3_export_context(row)
        pdf_bytes = _build_form3_pdf_bytes(ctx)
        file_slug = "form-3" if ctx["is_shares"] else "form-3b"
    else:
        ctx = _collect_approval_context(row)
        pdf_bytes = _build_form_a_pdf_bytes(ctx)
        file_slug = "form-b" if _is_partnership_business_type(business_type) else "form-a"

    response = HttpResponse(pdf_bytes, content_type="application/pdf")
    filename = f"{file_slug}-{(ctx['registration_code'] or 'registration').strip()}.pdf"
    response["Content-Disposition"] = f'attachment; filename="{filename}"'
    return response


def isic_class_codes_json(request):
    """Live ISIC class code list for the registration picker.

    The same list is embedded in the register-company page, but exposing it as a
    standalone JSON endpoint lets the picker self-heal: if the inline copy is ever
    empty (e.g. a stale/cached page), the browser fetches the codes directly from
    here so search always has data to work with.
    """
    try:
        entries = list(get_isic_class_search_entries())
    except Exception:
        entries = []
    response = JsonResponse(entries, safe=False)
    response["Cache-Control"] = "no-store, no-cache, must-revalidate, max-age=0"
    return response


def nationalities_json(request):
    """Demonym nationality list for registration forms (e.g. Ghanaian)."""
    try:
        items = list(get_nationality_list())
    except Exception:
        items = []
    response = JsonResponse(items, safe=False)
    response["Cache-Control"] = "public, max-age=3600"
    return response


# ── Company-name uniqueness / phonetic ("sounds-like") guard ────────────────
_REGISTERED_NAMES_CACHE: dict[str, tuple] = {}
_REGISTERED_NAMES_TTL = 20  # seconds

# Form field that holds the company name for each business type.
COMPANY_NAME_FIELD_BY_TYPE = {
    "Sole Proprietorship": "sole_business_name",
    "Partnership": "partnership_name",
    "Company Limited by Guarantee": "g3b_company_name",
    "Company by Limited Shares": "cls_company_name",
    "Company Limited by Shares": "cls_company_name",
}


def _load_registered_company_names(supabase, *, use_cache: bool = True) -> list[str]:
    """Existing application company names (rejected ones excluded).

    Cached briefly so the as-you-type check doesn't hammer Supabase; the submit
    guard passes ``use_cache=False`` for an authoritative, fresh list.
    """
    if not supabase:
        return []
    if use_cache:
        cached = _REGISTERED_NAMES_CACHE.get("names")
        if cached and (time.monotonic() - cached[0]) < _REGISTERED_NAMES_TTL:
            return cached[1]
    names: list[str] = []
    try:
        response = (
            supabase.table("company_applications")
            .select("company_name,application_status")
            .execute()
        )
        for row in (response.data or []):
            status = (row.get("application_status", "") or "").strip().lower()
            if "reject" in status:
                continue
            name = (row.get("company_name", "") or "").strip()
            if name:
                names.append(name)
    except Exception as exc:
        logger.warning("Could not load company names for uniqueness check: %s", exc)
        return []
    _REGISTERED_NAMES_CACHE["names"] = (time.monotonic(), names)
    return names


def _company_name_conflict_message(conflict: dict) -> str:
    if conflict["reason"] == "identical":
        return (
            f"“{conflict['name']}” is already registered. "
            "Please choose a different company name."
        )
    return (
        f"This name sounds like “{conflict['name']}”, which is already registered. "
        "Names pronounced the same are not allowed — please choose a more distinct name."
    )


def check_company_name(request):
    """JSON endpoint backing the as-you-type company-name guard on the form.

    Intentionally public: company-name availability is non-sensitive registry
    data, and gating it behind auth made the as-you-type lookup fail with 403 in
    some sessions. Authoritative enforcement still runs server-side on submit.
    """
    proposed = (request.GET.get("name", "") or "").strip()
    current_name = (request.GET.get("current", "") or "").strip()  # editing: own name
    if len(normalized_core(proposed)) < 2:
        return JsonResponse({"ok": True, "available": True, "conflict": None})

    supabase = get_service_supabase_client()
    index = build_name_index(_load_registered_company_names(supabase))
    conflict = find_conflict(proposed, index, ignore_core=(normalized_core(current_name) or None))

    if conflict:
        return JsonResponse({
            "ok": True,
            "available": False,
            "conflict": conflict,
            "message": _company_name_conflict_message(conflict),
        })
    return JsonResponse({
        "ok": True,
        "available": True,
        "conflict": None,
        "message": "This name appears to be available.",
    })


def register_company(request):
    if not request.user.is_authenticated:
        messages.error(request, "Please login to register a company.")
        return redirect("account")

    supabase = get_service_supabase_client()
    status_card = None
    registration_fees = load_all_registration_fees(supabase)
    draft_fields = {}
    draft_last_saved = "-"
    preselected_business_type = ""
    existing_uploaded_docs = {}
    applicant_email = (request.user.email or request.user.username).strip().lower()

    if request.method == "POST":
        action_name = (request.POST.get("action_name", "") or "").strip().lower()
        selected_business_type = (request.POST.get("business_type", "") or "").strip()
        company_name = (request.POST.get("name_of_company", "") or "").strip()
        company_email = (request.POST.get("company_email", "") or "").strip().lower()
        mobile_1 = (request.POST.get("company_mobile1", "") or "").strip()
        phone_1 = (request.POST.get("company_phone1", "") or "").strip()
        payment_reference = (request.POST.get("payment_reference", "") or "").strip()
        payment_verified_flag = (request.POST.get("payment_verified", "") or "").strip().lower()

        if action_name == "save_draft":
            if not supabase:
                messages.error(request, "Supabase is not configured.")
                return redirect("register_company")
            try:
                _save_company_draft(
                    supabase=supabase,
                    applicant_email=applicant_email,
                    company_name=company_name,
                    draft_fields=_extract_draft_fields(request.POST),
                )
                messages.success(request, "Draft saved successfully.")
            except Exception as exc:
                messages.error(request, f"Could not save draft: {exc}")
            return redirect("register_company")

        # Enforce company-name uniqueness (same name OR same pronunciation) for
        # every business type. Backstops the as-you-type check on the form so it
        # can't be bypassed with JS disabled. Skipped while editing an existing
        # application (its own name would otherwise look like a clash).
        editing_application = bool((request.session.get("edit_application_id", "") or "").strip())
        name_field = COMPANY_NAME_FIELD_BY_TYPE.get(selected_business_type)
        proposed_name = (request.POST.get(name_field, "") or "").strip() if name_field else ""
        if proposed_name and not _business_name_is_valid(proposed_name):
            messages.error(request, "Business name must start with a letter and can only contain letters, numbers and spaces — no special characters.")
            return redirect("register_company")
        if proposed_name and not editing_application:
            name_conflict = find_conflict(
                proposed_name,
                build_name_index(_load_registered_company_names(supabase, use_cache=False)),
            )
            if name_conflict:
                messages.error(request, _company_name_conflict_message(name_conflict))
                return redirect("register_company")

        if selected_business_type == "Sole Proprietorship":
            source_form_fields = _extract_draft_fields(request.POST)
            company_name = (request.POST.get("sole_business_name", "") or "").strip()
            company_email = (request.POST.get("sole_email", "") or "").strip().lower()
            mobile_1 = (request.POST.get("sole_mobile_1", "") or "").strip()
            phone_1 = (request.POST.get("sole_phone_1", "") or "").strip()
            sole_signature_data = (request.POST.get("sole_signature_data", "") or "").strip()

            required_sole_fields = {
                "Business Name": company_name,
                "Description of business activities": (request.POST.get("sole_business_activity_description", "") or "").strip(),
                "Date of Commencement": (request.POST.get("sole_date_commencement", "") or "").strip(),
                "Registered Digital Address": (request.POST.get("sole_registered_digital_address", "") or "").strip(),
                "Registered House/Building/Flat": (request.POST.get("sole_registered_house", "") or "").strip(),
                "Registered Street": (request.POST.get("sole_registered_street", "") or "").strip(),
                "Registered City": (request.POST.get("sole_registered_city", "") or "").strip(),
                "Registered District": (request.POST.get("sole_registered_district", "") or "").strip(),
                "Registered Region": (request.POST.get("sole_registered_region", "") or "").strip(),
                "Residential Digital Address": (request.POST.get("sole_residential_digital_address", "") or "").strip(),
                "Residential House/Building/Flat": (request.POST.get("sole_residential_house", "") or "").strip(),
                "Residential Street": (request.POST.get("sole_residential_street", "") or "").strip(),
                "Residential City": (request.POST.get("sole_residential_city", "") or "").strip(),
                "Residential District": (request.POST.get("sole_residential_district", "") or "").strip(),
                "Residential Region": (request.POST.get("sole_residential_region", "") or "").strip(),
                "Phone No 1": phone_1,
                "Mobile No 1": mobile_1,
                "Email Address": company_email,
                "First Name": (request.POST.get("sole_first_name", "") or "").strip(),
                "Last Name": (request.POST.get("sole_last_name", "") or "").strip(),
                "Gender": (request.POST.get("sole_gender", "") or "").strip(),
                "Date of Birth": (request.POST.get("sole_dob", "") or "").strip(),
                "Occupation": (request.POST.get("sole_occupation", "") or "").strip(),
                "Country": (request.POST.get("sole_country", "") or "").strip(),
                "Revenue Envisaged": (request.POST.get("sole_revenue_envisaged", "") or "").strip(),
                "Employees Envisaged": (request.POST.get("sole_employees_envisaged", "") or "").strip(),
            }
            missing_sole_fields = [label for label, value in required_sole_fields.items() if not value]
            if missing_sole_fields:
                messages.error(request, f"Missing required fields: {', '.join(missing_sole_fields[:5])}")
                return redirect("register_company")

            for phone_key, phone_value in {
                "Phone No 1": phone_1,
                "Phone No 2": (request.POST.get("sole_phone_2", "") or "").strip(),
                "Mobile No 1": mobile_1,
                "Mobile No 2": (request.POST.get("sole_mobile_2", "") or "").strip(),
            }.items():
                if phone_value and not _phone_value_is_valid(phone_value):
                    messages.error(request, f"{phone_key} must be numeric and at most 10 digits.")
                    return redirect("register_company")

            for field_label, field_value in {
                "Revenue Envisaged": (request.POST.get("sole_revenue_envisaged", "") or "").strip(),
                "Employees Envisaged": (request.POST.get("sole_employees_envisaged", "") or "").strip(),
            }.items():
                if field_value and not _digits_only_value_is_valid(field_value):
                    messages.error(request, f"{field_label} must contain numbers only.")
                    return redirect("register_company")

            sole_sector_other_selected = bool(request.POST.get("sole_sector_others"))
            sole_sector_other_specify = (request.POST.get("sole_sector_others_specify", "") or "").strip()
            if sole_sector_other_selected and not sole_sector_other_specify:
                messages.error(request, 'Please specify the "Other" sector for Sole Proprietorship.')
                return redirect("register_company")

            if not sole_signature_data:
                messages.error(request, "Digital signature is required for Sole Proprietorship submission.")
                return redirect("register_company")
            if not sole_signature_data.startswith("data:image/png;base64,"):
                messages.error(request, "Digital signature format is invalid. Please sign again.")
                return redirect("register_company")
            signature_b64 = sole_signature_data.split(",", 1)[-1].strip()
            if len(signature_b64) < 80:
                messages.error(request, "Digital signature appears blank. Please sign in the signature pad.")
                return redirect("register_company")

            payment_reference = (request.POST.get("payment_reference", "") or "").strip()
            payment_verified_flag = (request.POST.get("payment_verified", "") or "").strip().lower()
            if payment_verified_flag != "true":
                messages.error(request, "Please complete payment with Paystack before submission.")
                return redirect("register_company")
            if not payment_reference:
                messages.error(request, "Payment reference is required before submission.")
                return redirect("register_company")
            if not supabase:
                messages.error(request, "Supabase is not configured.")
                return redirect("register_company")

            payment_ok, payment_message, verified_amount = verify_paystack_transaction(
                reference=payment_reference,
                expected_amount=registration_fees["Sole Proprietorship"],
                applicant_email=applicant_email,
            )
            if not payment_ok:
                messages.error(request, payment_message)
                return redirect("register_company")

            upload_ok, upload_result = _upload_business_type_documents(
                supabase=supabase,
                applicant_email=applicant_email,
                company_name=company_name,
                files=request.FILES,
                required_files={
                    "sole_ghana_card_front": "Ghana Card (Front Page)",
                    "sole_ghana_card_back": "Ghana Card (Back Page)",
                },
                optional_files={},
                bucket_name="Proprietorship",
            )
            if not upload_ok:
                messages.error(request, str(upload_result))
                return redirect("register_company")

            declaration_full_name = f"{(request.POST.get('sole_first_name', '') or '').strip()} {(request.POST.get('sole_last_name', '') or '').strip()}".strip()
            registration_code = _resolve_business_registration_code(
                supabase=supabase,
                applicant_email=applicant_email,
                company_name=company_name,
                business_type="Sole Proprietorship",
            )
            sole_isic_selection = _collect_isic_selection(
                request.POST,
                json_field="sole_isic_codes_json",
                primary_field="sole_primary_isic_code",
                legacy_fields=["sole_isic_code_1", "sole_isic_code_2", "sole_isic_code_3"],
                max_codes=3,
            )
            sole_payload = {
                "business_registration_code": registration_code,
                "business_type": "Sole Proprietorship",
                "source_form_fields": source_form_fields,
                "business_details": {"business_name": company_name},
                "sectors": [key.replace("sole_sector_", "").replace("_", " ").title() for key in request.POST.keys() if key.startswith("sole_sector_") and request.POST.get(key)],
                "sector_other_specify": sole_sector_other_specify if sole_sector_other_selected else "",
                "principal_activity": {
                    "isic_code_1": sole_isic_selection["slots"][0],
                    "isic_code_2": sole_isic_selection["slots"][1],
                    "isic_code_3": sole_isic_selection["slots"][2],
                    "isic_codes": sole_isic_selection["selected_codes"],
                    "primary_isic_code": sole_isic_selection["primary_code"],
                    "description": (request.POST.get("sole_business_activity_description", "") or "").strip(),
                    "date_of_commencement": (request.POST.get("sole_date_commencement", "") or "").strip(),
                },
                "registered_office": {
                    "digital_address": (request.POST.get("sole_registered_digital_address", "") or "").strip(),
                    "house": (request.POST.get("sole_registered_house", "") or "").strip(),
                    "street": (request.POST.get("sole_registered_street", "") or "").strip(),
                    "city": (request.POST.get("sole_registered_city", "") or "").strip(),
                    "district": (request.POST.get("sole_registered_district", "") or "").strip(),
                    "region": (request.POST.get("sole_registered_region", "") or "").strip(),
                    "ownership": (request.POST.get("sole_registered_ownership", "") or "").strip(),
                    "part_rented": (request.POST.get("sole_registered_part_rented", "") or "").strip(),
                },
                "residential_address": {
                    "digital_address": (request.POST.get("sole_residential_digital_address", "") or "").strip(),
                    "house": (request.POST.get("sole_residential_house", "") or "").strip(),
                    "street": (request.POST.get("sole_residential_street", "") or "").strip(),
                    "city": (request.POST.get("sole_residential_city", "") or "").strip(),
                    "district": (request.POST.get("sole_residential_district", "") or "").strip(),
                    "region": (request.POST.get("sole_residential_region", "") or "").strip(),
                },
                "contact_information": {
                    "phone_1": phone_1,
                    "phone_2": (request.POST.get("sole_phone_2", "") or "").strip(),
                    "mobile_1": mobile_1,
                    "mobile_2": (request.POST.get("sole_mobile_2", "") or "").strip(),
                    "email": company_email,
                },
                "proprietor_details": {
                    "title": (request.POST.get("sole_title", "") or "").strip(),
                    "first_name": (request.POST.get("sole_first_name", "") or "").strip(),
                    "middle_name": (request.POST.get("sole_middle_name", "") or "").strip(),
                    "last_name": (request.POST.get("sole_last_name", "") or "").strip(),
                    "gender": (request.POST.get("sole_gender", "") or "").strip(),
                    "dob": (request.POST.get("sole_dob", "") or "").strip(),
                    "occupation": (request.POST.get("sole_occupation", "") or "").strip(),
                    "country": (request.POST.get("sole_country", "") or "").strip(),
                },
                "msme_details": {
                    "revenue_envisaged": (request.POST.get("sole_revenue_envisaged", "") or "").strip(),
                    "employees_envisaged": (request.POST.get("sole_employees_envisaged", "") or "").strip(),
                },
                "declaration": {
                    "full_name": declaration_full_name or (request.user.first_name or applicant_email),
                    "signature": "Captured on platform",
                    "signature_data": sole_signature_data,
                    "date": timezone.now().strftime("%Y-%m-%d"),
                },
            }

            try:
                submission_status = _resolve_submission_application_status(
                    supabase,
                    applicant_email=applicant_email,
                    company_name=company_name,
                )
                supabase.table("company_application_payments").upsert(
                    {
                        "applicant_email": applicant_email,
                        "company_name": company_name,
                        "payment_reference": payment_reference,
                        "amount_paid": round(verified_amount, 2),
                        "currency": "GHS",
                        "payment_status": "paid",
                        "paid_at": timezone.now().isoformat(),
                    },
                    on_conflict="applicant_email,company_name",
                ).execute()
                supabase.table("company_applications").upsert(
                    {
                        "applicant_email": applicant_email,
                        "company_name": company_name,
                        "application_status": submission_status,
                        "form_payload": sole_payload,
                        "submitted_at": timezone.now().isoformat(),
                    },
                    on_conflict="applicant_email,company_name",
                ).execute()
                _upsert_application_signature(
                    supabase,
                    applicant_email=applicant_email,
                    company_name=company_name,
                    business_type="Sole Proprietorship",
                    signature_data=sole_signature_data,
                )
                _upsert_application_isic_codes(
                    supabase=supabase,
                    applicant_email=applicant_email,
                    company_name=company_name,
                    business_type="Sole Proprietorship",
                    selected_codes=sole_isic_selection["selected_codes"],
                    primary_code=sole_isic_selection["primary_code"],
                )
                _queue_latest_invoice_download(
                    request,
                    business_type="Sole Proprietorship",
                    company_name=company_name,
                    applicant_email=applicant_email,
                    payment_reference=payment_reference,
                    amount_paid=round(verified_amount, 2),
                    submitted_at_iso=timezone.now().isoformat(),
                    registration_code=registration_code,
                )
                messages.success(request, "Registration submitted successfully. You can now download your invoice from the dashboard.")
                return redirect("user_dashboard")
            except Exception as exc:
                messages.error(request, f"Could not save application: {exc}")
                return redirect("register_company")

        if selected_business_type == "Partnership":
            source_form_fields = _extract_draft_fields(request.POST)
            company_name = (request.POST.get("partnership_name", "") or "").strip()
            partners = _extract_partnership_partners(request.POST)

            required_partnership_fields = {
                "Partnership Name": company_name,
                "Business Activity Description": (request.POST.get("part_business_activity_description", "") or "").strip(),
                "Date of Commencement": (request.POST.get("part_date_commencement", "") or "").strip(),
                "Principal Digital Address": (request.POST.get("part_principal_digital_address", "") or "").strip(),
                "Principal House/Building/Flat": (request.POST.get("part_principal_house", "") or "").strip(),
                "Principal Street Name": (request.POST.get("part_principal_street", "") or "").strip(),
                "Principal City": (request.POST.get("part_principal_city", "") or "").strip(),
                "Principal District": (request.POST.get("part_principal_district", "") or "").strip(),
                "Principal Region": (request.POST.get("part_principal_region", "") or "").strip(),
                "Revenue Envisaged": (request.POST.get("part_revenue_envisaged", "") or "").strip(),
                "Employees Envisaged": (request.POST.get("part_employees_envisaged", "") or "").strip(),
                "Witness Name": (request.POST.get("part_witness_name", "") or "").strip(),
            }
            missing_partnership_fields = [label for label, value in required_partnership_fields.items() if not value]
            if len(partners) < 2:
                missing_partnership_fields.append("At least 2 partners")
            for partner_index, partner in enumerate(partners, start=1):
                partner_required = {
                    f"Partner {partner_index} Ghana Card": partner.get("ghana_card", ""),
                    f"Partner {partner_index} First Name": partner.get("first_name", ""),
                    f"Partner {partner_index} Last Name": partner.get("last_name", ""),
                    f"Partner {partner_index} Gender": partner.get("gender", ""),
                    f"Partner {partner_index} DOB": partner.get("dob", ""),
                    f"Partner {partner_index} Nationality": partner.get("nationality", ""),
                    f"Partner {partner_index} Occupation": partner.get("occupation", ""),
                    f"Partner {partner_index} House Number": partner.get("house", ""),
                    f"Partner {partner_index} City": partner.get("city", ""),
                    f"Partner {partner_index} Region": partner.get("region", ""),
                    f"Partner {partner_index} District": partner.get("district", ""),
                    f"Partner {partner_index} Mobile": partner.get("mobile_1", ""),
                    f"Partner {partner_index} Email": partner.get("email", ""),
                }
                missing_partnership_fields.extend(
                    label for label, value in partner_required.items() if not value
                )
            if missing_partnership_fields:
                messages.error(request, f"Missing required fields: {', '.join(missing_partnership_fields[:5])}")
                return redirect("register_company")

            partner_phone_checks = {}
            for partner_index, partner in enumerate(partners, start=1):
                partner_phone_checks[f"Partner {partner_index} Mobile"] = partner.get("mobile_1", "")
            for phone_key, phone_value in partner_phone_checks.items():
                if phone_value and not _phone_value_is_valid(phone_value):
                    messages.error(request, f"{phone_key} must be numeric and at most 10 digits.")
                    return redirect("register_company")

            for field_label, field_value in {
                "Revenue Envisaged": (request.POST.get("part_revenue_envisaged", "") or "").strip(),
                "Employees Envisaged": (request.POST.get("part_employees_envisaged", "") or "").strip(),
            }.items():
                if field_value and not _digits_only_value_is_valid(field_value):
                    messages.error(request, f"{field_label} must contain numbers only.")
                    return redirect("register_company")

            part_sector_other_selected = bool(request.POST.get("part_sector_others"))
            part_sector_other_specify = (request.POST.get("part_sector_others_specify", "") or "").strip()
            if part_sector_other_selected and not part_sector_other_specify:
                messages.error(request, 'Please specify the "Other" sector for Partnership.')
                return redirect("register_company")

            payment_reference = (request.POST.get("payment_reference", "") or "").strip()
            payment_verified_flag = (request.POST.get("payment_verified", "") or "").strip().lower()
            if payment_verified_flag != "true":
                messages.error(request, "Please complete payment with Paystack before submission.")
                return redirect("register_company")
            if not payment_reference:
                messages.error(request, "Payment reference is required before submission.")
                return redirect("register_company")
            if not supabase:
                messages.error(request, "Supabase is not configured.")
                return redirect("register_company")

            signature_count = _partnership_signatures_count(request.POST, partners)
            signature_ok, signature_message = _validate_partnership_signatures(request.POST, signature_count)
            if not signature_ok:
                messages.error(request, signature_message)
                return redirect("register_company")

            payment_ok, payment_message, verified_amount = verify_paystack_transaction(
                reference=payment_reference,
                expected_amount=registration_fees["Partnership"],
                applicant_email=applicant_email,
            )
            if not payment_ok:
                messages.error(request, payment_message)
                return redirect("register_company")

            upload_ok, upload_result = _upload_business_type_documents(
                supabase=supabase,
                applicant_email=applicant_email,
                company_name=company_name,
                files=request.FILES,
                required_files=_build_partnership_upload_required_files(len(partners)),
                optional_files={},
                bucket_name=PARTNERSHIP_STORAGE_BUCKET,
            )
            if not upload_ok:
                messages.error(request, str(upload_result))
                return redirect("register_company")

            signature_upload_ok, signature_upload_result = _persist_partnership_signatures(
                supabase=supabase,
                applicant_email=applicant_email,
                company_name=company_name,
                post_data=request.POST,
                partners_count=signature_count,
            )
            if not signature_upload_ok:
                messages.error(request, str(signature_upload_result))
                return redirect("register_company")

            partnership_registration_code = _resolve_business_registration_code(
                supabase=supabase,
                applicant_email=applicant_email,
                company_name=company_name,
                business_type="Partnership",
            )
            part_isic_selection = _collect_isic_selection(
                request.POST,
                json_field="part_isic_codes_json",
                primary_field="part_primary_isic_code",
                legacy_fields=["part_isic_code_1", "part_isic_code_2", "part_isic_code_3"],
                max_codes=3,
            )
            partnership_payload = {
                "business_registration_code": partnership_registration_code,
                "business_type": "Partnership",
                "source_form_fields": source_form_fields,
                "partnership_details": {"name": company_name},
                "sectors": [key.replace("part_sector_", "").replace("_", " ").title() for key in request.POST.keys() if key.startswith("part_sector_") and request.POST.get(key)],
                "sector_other_specify": part_sector_other_specify if part_sector_other_selected else "",
                "principal_activity": {
                    "isic_code_1": part_isic_selection["slots"][0],
                    "isic_code_2": part_isic_selection["slots"][1],
                    "isic_code_3": part_isic_selection["slots"][2],
                    "isic_codes": part_isic_selection["selected_codes"],
                    "primary_isic_code": part_isic_selection["primary_code"],
                    "description": (request.POST.get("part_business_activity_description", "") or "").strip(),
                    "date_of_commencement": (request.POST.get("part_date_commencement", "") or "").strip(),
                },
                "principal_place": {
                    "digital_address": (request.POST.get("part_principal_digital_address", "") or "").strip(),
                    "house": (request.POST.get("part_principal_house", "") or "").strip(),
                    "street": (request.POST.get("part_principal_street", "") or "").strip(),
                    "city": (request.POST.get("part_principal_city", "") or "").strip(),
                    "district": (request.POST.get("part_principal_district", "") or "").strip(),
                    "region": (request.POST.get("part_principal_region", "") or "").strip(),
                },
                "partners": [
                    {
                        **partner,
                        "signatureData": partner.get("signature_data", ""),
                    }
                    for partner in partners
                ],
                "partner_1": {
                    **(partners[0] if len(partners) > 0 else {}),
                    "signatureData": (partners[0].get("signature_data", "") if len(partners) > 0 else ""),
                },
                "partner_2": {
                    **(partners[1] if len(partners) > 1 else {}),
                    "signatureData": (partners[1].get("signature_data", "") if len(partners) > 1 else ""),
                },
                "charges_on_assets": {
                    "creation_date": (request.POST.get("part_charge_creation_date", "") or "").strip(),
                },
                "msme_details": {
                    "revenue_envisaged": (request.POST.get("part_revenue_envisaged", "") or "").strip(),
                    "employees_envisaged": (request.POST.get("part_employees_envisaged", "") or "").strip(),
                },
                "declaration": {
                    "statement": "Read and understood",
                    "witness_name": (request.POST.get("part_witness_name", "") or "").strip(),
                    "witness_signature_data": (request.POST.get("part_witness_signature_data", "") or "").strip(),
                },
                "documents": {
                    "partnershipAgreement": "partnership_agreement",
                    "witnessSignature": "part_witness_signature",
                    "partnerSignatures": [
                        f"part_partner{index}_signature" for index in range(1, signature_count + 1)
                    ],
                    "partnerGhanaCards": [
                        {
                            "front": f"part_partner{index}_ghana_card_front",
                            "back": f"part_partner{index}_ghana_card_back",
                        }
                        for index in range(1, len(partners) + 1)
                    ],
                    "storageBucket": PARTNERSHIP_STORAGE_BUCKET,
                },
                "office_use_only": {
                    "date_of_submission": timezone.now().strftime("%Y-%m-%d"),
                    "name_of_company_inspector": "Auto-assigned by system",
                    "filing_date": timezone.now().strftime("%Y-%m-%d"),
                    "signature": "System generated",
                },
            }

            try:
                submission_status = _resolve_submission_application_status(
                    supabase,
                    applicant_email=applicant_email,
                    company_name=company_name,
                )
                supabase.table("company_application_payments").upsert(
                    {
                        "applicant_email": applicant_email,
                        "company_name": company_name,
                        "payment_reference": payment_reference,
                        "amount_paid": round(verified_amount, 2),
                        "currency": "GHS",
                        "payment_status": "paid",
                        "paid_at": timezone.now().isoformat(),
                    },
                    on_conflict="applicant_email,company_name",
                ).execute()
                supabase.table("company_applications").upsert(
                    {
                        "applicant_email": applicant_email,
                        "company_name": company_name,
                        "application_status": submission_status,
                        "form_payload": partnership_payload,
                        "submitted_at": timezone.now().isoformat(),
                    },
                    on_conflict="applicant_email,company_name",
                ).execute()
                _sync_partnership_partners_rows(
                    supabase=supabase,
                    applicant_email=applicant_email,
                    company_name=company_name,
                    partners=partners,
                )
                _upsert_application_isic_codes(
                    supabase=supabase,
                    applicant_email=applicant_email,
                    company_name=company_name,
                    business_type="Partnership",
                    selected_codes=part_isic_selection["selected_codes"],
                    primary_code=part_isic_selection["primary_code"],
                )
                _queue_latest_invoice_download(
                    request,
                    business_type="Partnership",
                    company_name=company_name,
                    applicant_email=applicant_email,
                    payment_reference=payment_reference,
                    amount_paid=round(verified_amount, 2),
                    submitted_at_iso=timezone.now().isoformat(),
                    registration_code=partnership_registration_code,
                )
                messages.success(request, "Registration submitted successfully. You can now download your invoice from the dashboard.")
                return redirect("user_dashboard")
            except Exception as exc:
                messages.error(request, f"Could not save application: {exc}")
                return redirect("register_company")

        if selected_business_type == "Company Limited by Guarantee":
            source_form_fields = _extract_draft_fields(request.POST)
            company_name = (request.POST.get("g3b_company_name", "") or "").strip()

            required_guarantee_fields = {
                "Company Name": company_name,
                "Business Activity Description": (request.POST.get("g3b_co_business_activity_description", "") or "").strip(),
                "Date of Commencement": (request.POST.get("g3b_co_date_commencement", "") or "").strip(),
                "Registered Office House/Building/Flat": (request.POST.get("g3b_co_registered_house_building_flat_lmb", "") or "").strip(),
                "Registered Office Street": (request.POST.get("g3b_co_registered_street", "") or "").strip(),
                "Registered Office City": (request.POST.get("g3b_co_registered_city", "") or "").strip(),
                "Registered Office Region": (request.POST.get("g3b_co_registered_region", "") or "").strip(),
                "Registered Office District": (request.POST.get("g3b_co_registered_district", "") or "").strip(),
                "Registered Office Digital Address": (request.POST.get("g3b_co_registered_digital_address", "") or "").strip(),
                "Company Postal Type": (request.POST.get("g3b_co_postal_type", "") or "").strip(),
                "Company Postal No": (request.POST.get("g3b_co_postal_no", "") or "").strip(),
                "Company Postal Region": (request.POST.get("g3b_co_postal_region", "") or "").strip(),
                "Company Postal District": (request.POST.get("g3b_co_postal_district", "") or "").strip(),
                "Company Postal Town": (request.POST.get("g3b_co_postal_town", "") or "").strip(),
                "Company Phone No. 1": (request.POST.get("g3b_co_phone1", "") or "").strip(),
                "Company Mobile No. 1": (request.POST.get("g3b_co_mobile1", "") or "").strip(),
                "Company Email Address": (request.POST.get("g3b_co_email", "") or "").strip(),
            }
            missing_guarantee_fields = [label for label, value in required_guarantee_fields.items() if not value]
            if missing_guarantee_fields:
                messages.error(request, f"Missing required fields: {', '.join(missing_guarantee_fields[:5])}")
                return redirect("register_company")

            for phone_key, phone_value in {
                "Company Phone No. 1": (request.POST.get("g3b_co_phone1", "") or "").strip(),
                "Company Phone No. 2": (request.POST.get("g3b_co_phone2", "") or "").strip(),
                "Company Mobile No. 1": (request.POST.get("g3b_co_mobile1", "") or "").strip(),
                "Company Mobile No. 2": (request.POST.get("g3b_co_mobile2", "") or "").strip(),
            }.items():
                if phone_value and not _phone_value_is_valid(phone_value):
                    messages.error(request, f"{phone_key} must be numeric and at most 10 digits.")
                    return redirect("register_company")

            company_website = (request.POST.get("g3b_co_website", "") or "").strip()
            if company_website and not _website_url_is_valid(company_website):
                messages.error(request, "Enter a valid company website, e.g. www.mycompany.com or mycompany.com")
                return redirect("register_company")

            guarantee_directors = _extract_guarantee_directors(request.POST)
            guarantee_directors_count = _guarantee_directors_count_from_post(request.POST, guarantee_directors)

            if len(guarantee_directors) < 2:
                messages.error(request, "At least 2 directors are required.")
                return redirect("register_company")

            guarantee_has_resident_director = False
            for director_index, director in enumerate(guarantee_directors, start=1):
                director_required = {
                    f"Director {director_index} First Name": director.get("first_name", ""),
                    f"Director {director_index} Last Name": director.get("last_name", ""),
                }
                missing_director_fields = [label for label, value in director_required.items() if not value]
                if missing_director_fields:
                    messages.error(request, f"Missing required fields: {', '.join(missing_director_fields[:5])}")
                    return redirect("register_company")
                if director.get("resident") == "Yes":
                    guarantee_has_resident_director = True
                for phone_key, phone_value in {
                    f"Director {director_index} Mobile": director.get("mobile1", ""),
                    f"Director {director_index} Phone": director.get("phone1", ""),
                }.items():
                    if phone_value and not _phone_value_is_valid(phone_value):
                        messages.error(request, f"{phone_key} must be numeric and at most 10 digits.")
                        return redirect("register_company")

            if not guarantee_has_resident_director:
                messages.error(request, "At least one director must be resident in Ghana.")
                return redirect("register_company")

            guarantee_declarant_signature_raw = (request.POST.get("g3b_signature_data", "") or "").strip()
            if guarantee_declarant_signature_raw:
                signature_ok, signature_message = _validate_signature_data(
                    guarantee_declarant_signature_raw,
                    label="Executive Council Member / Director signature",
                )
                if not signature_ok:
                    messages.error(request, signature_message)
                    return redirect("register_company")

            guarantee_director_signatures_ok, guarantee_director_signatures_message = _validate_guarantee_director_signatures(
                request.POST, guarantee_directors_count
            )
            if not guarantee_director_signatures_ok:
                messages.error(request, guarantee_director_signatures_message)
                return redirect("register_company")

            signature_date = (request.POST.get("g3b_signature_date", "") or "").strip()
            if not signature_date:
                signature_date = timezone.now().strftime("%Y-%m-%d")

            guarantee_secretary = _extract_guarantee_secretary(request.POST)
            secretary_required = {
                "Secretary First Name": guarantee_secretary.get("first_name", ""),
                "Secretary Last Name": guarantee_secretary.get("last_name", ""),
            }
            missing_secretary_fields = [label for label, value in secretary_required.items() if not value]
            if missing_secretary_fields:
                messages.error(request, f"Missing required fields: {', '.join(missing_secretary_fields[:5])}")
                return redirect("register_company")
            for phone_key, phone_value in {
                "Secretary Mobile": guarantee_secretary.get("mobile1", ""),
                "Secretary Phone": guarantee_secretary.get("phone1", ""),
            }.items():
                if phone_value and not _phone_value_is_valid(phone_value):
                    messages.error(request, f"{phone_key} must be numeric and at most 10 digits.")
                    return redirect("register_company")

            secretary_signature_ok, secretary_signature_message = _validate_signature_data(
                request.POST.get("g3b_secretary_signature_data", ""),
                label="Secretary signature",
            )
            if not secretary_signature_ok:
                messages.error(request, secretary_signature_message)
                return redirect("register_company")

            guarantee_beneficial_owners = _extract_guarantee_beneficial_owners(request.POST)
            if len(guarantee_beneficial_owners) < 1:
                messages.error(request, "At least 1 beneficial owner is required.")
                return redirect("register_company")

            for owner_index, owner in enumerate(guarantee_beneficial_owners, start=1):
                owner_required = {
                    f"Beneficial Owner {owner_index} First Name": owner.get("first_name", ""),
                    f"Beneficial Owner {owner_index} Last Name": owner.get("last_name", ""),
                    f"Beneficial Owner {owner_index} Ghana Card": owner.get("ghana_card", ""),
                    f"Beneficial Owner {owner_index} Ownership %": owner.get("ownership_percentage", ""),
                    f"Beneficial Owner {owner_index} Nature of Control": owner.get("nature_of_control", ""),
                    f"Beneficial Owner {owner_index} Email": owner.get("email", ""),
                    f"Beneficial Owner {owner_index} Phone": owner.get("phone", ""),
                    f"Beneficial Owner {owner_index} Address": owner.get("address", ""),
                }
                missing_owner_fields = [label for label, value in owner_required.items() if not value]
                if missing_owner_fields:
                    messages.error(request, f"Missing required fields: {', '.join(missing_owner_fields[:5])}")
                    return redirect("register_company")
                try:
                    owner_percentage = float(owner.get("ownership_percentage") or 0)
                except (TypeError, ValueError):
                    owner_percentage = -1
                if owner_percentage <= 0 or owner_percentage > 100:
                    messages.error(
                        request,
                        f"Beneficial Owner {owner_index}: enter a valid ownership percentage between 0 and 100.",
                    )
                    return redirect("register_company")
                if owner.get("phone") and not _phone_value_is_valid(owner.get("phone")):
                    messages.error(request, f"Beneficial Owner {owner_index} Phone must be numeric and at most 10 digits.")
                    return redirect("register_company")

            payment_reference = (request.POST.get("payment_reference", "") or "").strip()
            payment_verified_flag = (request.POST.get("payment_verified", "") or "").strip().lower()
            if payment_verified_flag != "true":
                messages.error(request, "Please complete payment with Paystack before submission.")
                return redirect("register_company")
            if not payment_reference:
                messages.error(request, "Payment reference is required before submission.")
                return redirect("register_company")
            if not supabase:
                messages.error(request, "Supabase is not configured.")
                return redirect("register_company")

            payment_ok, payment_message, verified_amount = verify_paystack_transaction(
                reference=payment_reference,
                expected_amount=registration_fees["Company Limited by Guarantee"],
                applicant_email=applicant_email,
            )
            if not payment_ok:
                messages.error(request, payment_message)
                return redirect("register_company")

            guarantee_required_files = {
                "g3b_secretary_ghana_card_front": "Secretary Ghana Card (Front)",
                "g3b_secretary_ghana_card_back": "Secretary Ghana Card (Back)",
            }
            guarantee_required_files.update(_build_guarantee_directors_upload_required_files(guarantee_directors_count))
            upload_ok, upload_result = _upload_business_type_documents(
                supabase=supabase,
                applicant_email=applicant_email,
                company_name=company_name,
                files=request.FILES,
                required_files=guarantee_required_files,
                optional_files={
                    "g3b_ghana_card_front": "Ghana Card (Front)",
                    "g3b_ghana_card_back": "Ghana Card (Back)",
                    "g3b_legal_document": "Legal Document",
                    "g3b_supporting_document": "Supporting Document",
                },
                bucket_name=GUARANTEE_STORAGE_BUCKET,
            )
            if not upload_ok:
                messages.error(request, str(upload_result))
                return redirect("register_company")

            signature_upload_ok, signature_upload_result = _persist_g3b_signature(
                supabase=supabase,
                applicant_email=applicant_email,
                company_name=company_name,
                post_data=request.POST,
            )
            if not signature_upload_ok:
                messages.error(request, str(signature_upload_result))
                return redirect("register_company")

            guarantee_director_signature_upload_ok, guarantee_director_signature_upload_result = (
                _persist_guarantee_director_signatures(
                    supabase=supabase,
                    applicant_email=applicant_email,
                    company_name=company_name,
                    post_data=request.POST,
                    directors_count=guarantee_directors_count,
                )
            )
            if not guarantee_director_signature_upload_ok:
                messages.error(request, str(guarantee_director_signature_upload_result))
                return redirect("register_company")

            secretary_signature_upload_ok, secretary_signature_upload_result = _persist_g3b_secretary_signature(
                supabase=supabase,
                applicant_email=applicant_email,
                company_name=company_name,
                post_data=request.POST,
            )
            if not secretary_signature_upload_ok:
                messages.error(request, str(secretary_signature_upload_result))
                return redirect("register_company")

            guarantee_registration_code = _resolve_business_registration_code(
                supabase=supabase,
                applicant_email=applicant_email,
                company_name=company_name,
                business_type="Company Limited by Guarantee",
            )
            guarantee_isic_selection = _collect_isic_selection(
                request.POST,
                json_field="g3b_co_isic_codes_json",
                primary_field="g3b_co_primary_isic_code",
                legacy_fields=["g3b_co_isic_code_1", "g3b_co_isic_code_2", "g3b_co_isic_code_3"],
                max_codes=3,
            )
            guarantee_payload = _build_guarantee_form3b_payload(request.POST)
            guarantee_payload["business_registration_code"] = guarantee_registration_code
            guarantee_payload["business_type"] = "Company Limited by Guarantee"
            guarantee_payload["source_form_fields"] = source_form_fields
            guarantee_payload["principalActivity"]["isicCodes"] = guarantee_isic_selection["selected_codes"]
            guarantee_payload["principalActivity"]["primaryIsicCode"] = guarantee_isic_selection["primary_code"]
            guarantee_payload["declarationSignature"]["signatureDate"] = signature_date

            guarantee_payload["directors"] = [
                {
                    "title": director.get("title", ""),
                    "firstName": director.get("first_name", ""),
                    "middleName": director.get("middle_name", ""),
                    "lastName": director.get("last_name", ""),
                    "gender": director.get("gender", ""),
                    "dateOfBirth": director.get("dob", ""),
                    "nationality": director.get("nationality", ""),
                    "resident": director.get("resident", ""),
                    "mobile1": director.get("mobile1", ""),
                    "phone1": director.get("phone1", ""),
                    "email": director.get("email", ""),
                    "occupation": director.get("occupation", ""),
                    "houseNumber": director.get("house_number", ""),
                    "region": director.get("region", ""),
                    "district": director.get("district", ""),
                    "city": director.get("city", ""),
                    "boxNumber": director.get("box_number", ""),
                    "digitalAddress": director.get("digital_address", ""),
                    "signatureData": director.get("signature_data", ""),
                }
                for director in guarantee_directors
            ]
            guarantee_payload["documents"]["directorGhanaCards"] = [
                {"front": f"g3b_director{index}_ghana_card_front", "back": f"g3b_director{index}_ghana_card_back"}
                for index in range(1, len(guarantee_directors) + 1)
            ]
            guarantee_payload["documents"]["directorSignatures"] = [
                f"g3b_director{index}_signature" for index in range(1, guarantee_directors_count + 1)
            ]
            guarantee_payload["secretary"] = {
                "title": guarantee_secretary.get("title", ""),
                "firstName": guarantee_secretary.get("first_name", ""),
                "middleName": guarantee_secretary.get("middle_name", ""),
                "lastName": guarantee_secretary.get("last_name", ""),
                "gender": guarantee_secretary.get("gender", ""),
                "dateOfBirth": guarantee_secretary.get("dob", ""),
                "nationality": guarantee_secretary.get("nationality", ""),
                "resident": guarantee_secretary.get("resident", ""),
                "mobile1": guarantee_secretary.get("mobile1", ""),
                "phone1": guarantee_secretary.get("phone1", ""),
                "email": guarantee_secretary.get("email", ""),
                "occupation": guarantee_secretary.get("occupation", ""),
                "houseNumber": guarantee_secretary.get("house_number", ""),
                "region": guarantee_secretary.get("region", ""),
                "district": guarantee_secretary.get("district", ""),
                "city": guarantee_secretary.get("city", ""),
                "boxNumber": guarantee_secretary.get("box_number", ""),
                "digitalAddress": guarantee_secretary.get("digital_address", ""),
                "signatureData": guarantee_secretary.get("signature_data", ""),
            }
            guarantee_payload["beneficialOwners"] = [
                {
                    "firstName": owner.get("first_name", ""),
                    "middleName": owner.get("middle_name", ""),
                    "lastName": owner.get("last_name", ""),
                    "ghanaCard": owner.get("ghana_card", ""),
                    "ownershipPercentage": owner.get("ownership_percentage", ""),
                    "natureOfControl": owner.get("nature_of_control", ""),
                    "email": owner.get("email", ""),
                    "phone": owner.get("phone", ""),
                    "address": owner.get("address", ""),
                }
                for owner in guarantee_beneficial_owners
            ]

            try:
                submission_status = _resolve_submission_application_status(
                    supabase,
                    applicant_email=applicant_email,
                    company_name=company_name,
                )
                supabase.table("company_application_payments").upsert(
                    {
                        "applicant_email": applicant_email,
                        "company_name": company_name,
                        "payment_reference": payment_reference,
                        "amount_paid": round(verified_amount, 2),
                        "currency": "GHS",
                        "payment_status": "paid",
                        "paid_at": timezone.now().isoformat(),
                    },
                    on_conflict="applicant_email,company_name",
                ).execute()
                supabase.table("company_applications").upsert(
                    {
                        "applicant_email": applicant_email,
                        "company_name": company_name,
                        "application_status": submission_status,
                        "form_payload": guarantee_payload,
                        "submitted_at": timezone.now().isoformat(),
                    },
                    on_conflict="applicant_email,company_name",
                ).execute()
                _sync_company_directors_rows(
                    supabase=supabase,
                    applicant_email=applicant_email,
                    company_name=company_name,
                    directors=guarantee_directors,
                )
                _sync_company_secretary_row(
                    supabase=supabase,
                    applicant_email=applicant_email,
                    company_name=company_name,
                    secretary=guarantee_secretary,
                )
                _sync_company_beneficial_owners_rows(
                    supabase=supabase,
                    applicant_email=applicant_email,
                    company_name=company_name,
                    beneficial_owners=guarantee_beneficial_owners,
                )
                _upsert_application_isic_codes(
                    supabase=supabase,
                    applicant_email=applicant_email,
                    company_name=company_name,
                    business_type="Company Limited by Guarantee",
                    selected_codes=guarantee_isic_selection["selected_codes"],
                    primary_code=guarantee_isic_selection["primary_code"],
                )
                _queue_latest_invoice_download(
                    request,
                    business_type="Company Limited by Guarantee",
                    company_name=company_name,
                    applicant_email=applicant_email,
                    payment_reference=payment_reference,
                    amount_paid=round(verified_amount, 2),
                    submitted_at_iso=timezone.now().isoformat(),
                    registration_code=guarantee_registration_code,
                )
                messages.success(request, "Form 3B registration submitted successfully. You can now download your invoice from the dashboard.")
                return redirect("user_dashboard")
            except Exception as exc:
                messages.error(request, f"Could not save application: {exc}")
                return redirect("register_company")

        if selected_business_type == "Company by Limited Shares":
            source_form_fields = _extract_draft_fields(request.POST)
            company_name = (request.POST.get("cls_company_name", "") or "").strip()

            required_shares_fields = {
                "Company Name": company_name,
                "Business Activity Description": (request.POST.get("cls_co_business_activity_description", "") or "").strip(),
                "Date of Commencement": (request.POST.get("cls_co_date_commencement", "") or "").strip(),
                "Registered Office House/Building/Flat": (request.POST.get("cls_co_registered_house_building_flat_lmb", "") or "").strip(),
                "Registered Office Street": (request.POST.get("cls_co_registered_street", "") or "").strip(),
                "Registered Office City": (request.POST.get("cls_co_registered_city", "") or "").strip(),
                "Registered Office Region": (request.POST.get("cls_co_registered_region", "") or "").strip(),
                "Registered Office District": (request.POST.get("cls_co_registered_district", "") or "").strip(),
                "Registered Office Digital Address": (request.POST.get("cls_co_registered_digital_address", "") or "").strip(),
                "Company Postal Type": (request.POST.get("cls_co_postal_type", "") or "").strip(),
                "Company Postal No": (request.POST.get("cls_co_postal_no", "") or "").strip(),
                "Company Postal Region": (request.POST.get("cls_co_postal_region", "") or "").strip(),
                "Company Postal District": (request.POST.get("cls_co_postal_district", "") or "").strip(),
                "Company Postal Town": (request.POST.get("cls_co_postal_town", "") or "").strip(),
                "Company Phone No. 1": (request.POST.get("cls_co_phone1", "") or "").strip(),
                "Company Mobile No. 1": (request.POST.get("cls_co_mobile1", "") or "").strip(),
                "Company Email Address": (request.POST.get("cls_co_email", "") or "").strip(),
            }
            missing_shares_fields = [label for label, value in required_shares_fields.items() if not value]
            if missing_shares_fields:
                messages.error(request, f"Missing required fields: {', '.join(missing_shares_fields[:5])}")
                return redirect("register_company")

            for phone_key, phone_value in {
                "Company Phone No. 1": (request.POST.get("cls_co_phone1", "") or "").strip(),
                "Company Phone No. 2": (request.POST.get("cls_co_phone2", "") or "").strip(),
                "Company Mobile No. 1": (request.POST.get("cls_co_mobile1", "") or "").strip(),
                "Company Mobile No. 2": (request.POST.get("cls_co_mobile2", "") or "").strip(),
            }.items():
                if phone_value and not _phone_value_is_valid(phone_value):
                    messages.error(request, f"{phone_key} must be numeric and at most 10 digits.")
                    return redirect("register_company")

            cls_company_website = (request.POST.get("cls_co_website", "") or "").strip()
            if cls_company_website and not _website_url_is_valid(cls_company_website):
                messages.error(request, "Enter a valid company website, e.g. www.mycompany.com or mycompany.com")
                return redirect("register_company")

            directors = _extract_limited_directors(request.POST)
            directors_count = _limited_directors_count_from_post(request.POST, directors)
            beneficial_owners = _extract_beneficial_owners(request.POST)
            secretary = _extract_limited_secretary(request.POST)

            if len(directors) < 2:
                messages.error(request, "At least 2 directors are required (Companies Act, 2019 — Act 992).")
                return redirect("register_company")

            directors_share_total = 0.0
            has_resident_director = False
            for director_index, director in enumerate(directors, start=1):
                director_required = {
                    f"Director {director_index} First Name": director.get("first_name", ""),
                    f"Director {director_index} Last Name": director.get("last_name", ""),
                    f"Director {director_index} Shares (%)": director.get("shares", ""),
                }
                missing_director_fields = [label for label, value in director_required.items() if not value]
                if missing_director_fields:
                    messages.error(request, f"Missing required fields: {', '.join(missing_director_fields[:5])}")
                    return redirect("register_company")
                try:
                    director_shares = float(director.get("shares") or 0)
                except (TypeError, ValueError):
                    director_shares = -1
                # 0% is a valid holding for any director or the secretary; only
                # the batch total is constrained (checked once, further down).
                if director_shares < 0 or director_shares > 100:
                    messages.error(request, f"Director {director_index}: enter a share percentage between 0 and 100 (0 is allowed).")
                    return redirect("register_company")
                directors_share_total += director_shares
                if director.get("resident") == "Yes":
                    has_resident_director = True
                for phone_key, phone_value in {
                    f"Director {director_index} Mobile": director.get("mobile1", ""),
                    f"Director {director_index} Phone": director.get("phone1", ""),
                }.items():
                    if phone_value and not _phone_value_is_valid(phone_value):
                        messages.error(request, f"{phone_key} must be numeric and at most 10 digits.")
                        return redirect("register_company")

            if not has_resident_director:
                messages.error(request, "At least one director must be resident in Ghana (Companies Act, 2019 — Act 992).")
                return redirect("register_company")

            secretary_required = {
                "Secretary First Name": secretary.get("first_name", ""),
                "Secretary Last Name": secretary.get("last_name", ""),
            }
            missing_secretary_fields = [label for label, value in secretary_required.items() if not value]
            if missing_secretary_fields:
                messages.error(request, f"Missing required fields: {', '.join(missing_secretary_fields[:5])}")
                return redirect("register_company")

            secretary_shares_raw = (secretary.get("shares") or "").strip()
            if secretary_shares_raw:
                try:
                    secretary_shares = float(secretary_shares_raw)
                except (TypeError, ValueError):
                    secretary_shares = -1
                if secretary_shares < 0 or secretary_shares > 100:
                    messages.error(request, "Secretary: enter a valid share percentage between 0 and 100.")
                    return redirect("register_company")
            else:
                secretary_shares = 0.0
            directors_share_total += secretary_shares

            for phone_key, phone_value in {
                "Secretary Mobile": secretary.get("mobile1", ""),
                "Secretary Phone": secretary.get("phone1", ""),
            }.items():
                if phone_value and not _phone_value_is_valid(phone_value):
                    messages.error(request, f"{phone_key} must be numeric and at most 10 digits.")
                    return redirect("register_company")

            secretary_signature_ok, secretary_signature_message = _validate_signature_data(
                secretary.get("signature_data", ""),
                label="Secretary signature",
            )
            if not secretary_signature_ok:
                messages.error(request, secretary_signature_message)
                return redirect("register_company")

            if abs(directors_share_total - 100) > 0.01:
                messages.error(
                    request,
                    f"Director and Secretary shares must total 100%. Current total: {directors_share_total:.2f}%.",
                )
                return redirect("register_company")

            if len(beneficial_owners) < 1:
                messages.error(request, "At least 1 beneficial owner is required.")
                return redirect("register_company")

            for owner_index, owner in enumerate(beneficial_owners, start=1):
                owner_required = {
                    f"Beneficial Owner {owner_index} First Name": owner.get("first_name", ""),
                    f"Beneficial Owner {owner_index} Last Name": owner.get("last_name", ""),
                    f"Beneficial Owner {owner_index} Ghana Card": owner.get("ghana_card", ""),
                    f"Beneficial Owner {owner_index} Ownership %": owner.get("ownership_percentage", ""),
                    f"Beneficial Owner {owner_index} Nature of Control": owner.get("nature_of_control", ""),
                    f"Beneficial Owner {owner_index} Email": owner.get("email", ""),
                    f"Beneficial Owner {owner_index} Phone": owner.get("phone", ""),
                    f"Beneficial Owner {owner_index} Address": owner.get("address", ""),
                }
                missing_owner_fields = [label for label, value in owner_required.items() if not value]
                if missing_owner_fields:
                    messages.error(request, f"Missing required fields: {', '.join(missing_owner_fields[:5])}")
                    return redirect("register_company")
                try:
                    owner_percentage = float(owner.get("ownership_percentage") or 0)
                except (TypeError, ValueError):
                    owner_percentage = -1
                if owner_percentage <= 0 or owner_percentage > 100:
                    messages.error(
                        request,
                        f"Beneficial Owner {owner_index}: enter a valid ownership percentage between 0 and 100.",
                    )
                    return redirect("register_company")
                if owner.get("phone") and not _phone_value_is_valid(owner.get("phone")):
                    messages.error(request, f"Beneficial Owner {owner_index} Phone must be numeric and at most 10 digits.")
                    return redirect("register_company")

            cls_declarant_signature_raw = (request.POST.get("cls_signature_data", "") or "").strip()
            if cls_declarant_signature_raw:
                signature_ok, signature_message = _validate_signature_data(
                    cls_declarant_signature_raw,
                    label="Director signature",
                )
                if not signature_ok:
                    messages.error(request, signature_message)
                    return redirect("register_company")

            director_signatures_ok, director_signatures_message = _validate_limited_director_signatures(
                request.POST, directors_count
            )
            if not director_signatures_ok:
                messages.error(request, director_signatures_message)
                return redirect("register_company")

            signature_date = (request.POST.get("cls_signature_date", "") or "").strip()
            if not signature_date:
                signature_date = timezone.now().strftime("%Y-%m-%d")

            payment_reference = (request.POST.get("payment_reference", "") or "").strip()
            payment_verified_flag = (request.POST.get("payment_verified", "") or "").strip().lower()
            if payment_verified_flag != "true":
                messages.error(request, "Please complete payment with Paystack before submission.")
                return redirect("register_company")
            if not payment_reference:
                messages.error(request, "Payment reference is required before submission.")
                return redirect("register_company")
            if not supabase:
                messages.error(request, "Supabase is not configured.")
                return redirect("register_company")

            payment_ok, payment_message, verified_amount = verify_paystack_transaction(
                reference=payment_reference,
                expected_amount=registration_fees["Company by Limited Shares"],
                applicant_email=applicant_email,
            )
            if not payment_ok:
                messages.error(request, payment_message)
                return redirect("register_company")

            cls_required_files = {
                "secretary_ghana_card_front": "Secretary Ghana Card (Front)",
                "secretary_ghana_card_back": "Secretary Ghana Card (Back)",
            }
            cls_required_files.update(_build_limited_directors_upload_required_files(directors_count))
            upload_ok, upload_result = _upload_business_type_documents(
                supabase=supabase,
                applicant_email=applicant_email,
                company_name=company_name,
                files=request.FILES,
                required_files=cls_required_files,
                optional_files={
                    "cls_ghana_card_front": "Ghana Card (Front)",
                    "cls_ghana_card_back": "Ghana Card (Back)",
                    "cls_legal_document": "Legal Document",
                    "cls_supporting_document": "Supporting Document",
                },
                bucket_name=LIMITED_SHARES_STORAGE_BUCKET,
            )
            if not upload_ok:
                messages.error(request, str(upload_result))
                return redirect("register_company")

            signature_upload_ok, signature_upload_result = _persist_cls_signature(
                supabase=supabase,
                applicant_email=applicant_email,
                company_name=company_name,
                post_data=request.POST,
            )
            if not signature_upload_ok:
                messages.error(request, str(signature_upload_result))
                return redirect("register_company")

            director_signature_upload_ok, director_signature_upload_result = _persist_limited_director_signatures(
                supabase=supabase,
                applicant_email=applicant_email,
                company_name=company_name,
                post_data=request.POST,
                directors_count=directors_count,
            )
            if not director_signature_upload_ok:
                messages.error(request, str(director_signature_upload_result))
                return redirect("register_company")

            secretary_signature_upload_ok, secretary_signature_upload_result = _persist_limited_secretary_signature(
                supabase=supabase,
                applicant_email=applicant_email,
                company_name=company_name,
                post_data=request.POST,
            )
            if not secretary_signature_upload_ok:
                messages.error(request, str(secretary_signature_upload_result))
                return redirect("register_company")

            shares_registration_code = _resolve_business_registration_code(
                supabase=supabase,
                applicant_email=applicant_email,
                company_name=company_name,
                business_type="Company by Limited Shares",
            )
            shares_isic_selection = _collect_isic_selection(
                request.POST,
                json_field="cls_co_isic_codes_json",
                primary_field="cls_co_primary_isic_code",
                legacy_fields=["cls_co_isic_code_1", "cls_co_isic_code_2", "cls_co_isic_code_3"],
                max_codes=3,
            )
            shares_payload = _build_form3_payload(request.POST)
            shares_payload["business_registration_code"] = shares_registration_code
            shares_payload["business_type"] = "Company by Limited Shares"
            shares_payload["source_form_fields"] = source_form_fields
            shares_payload["principalActivity"]["isicCodes"] = shares_isic_selection["selected_codes"]
            shares_payload["principalActivity"]["primaryIsicCode"] = shares_isic_selection["primary_code"]
            shares_payload["declarationSignature"]["signatureDate"] = signature_date

            shares_payload["directors"] = [
                {
                    "title": director.get("title", ""),
                    "firstName": director.get("first_name", ""),
                    "middleName": director.get("middle_name", ""),
                    "lastName": director.get("last_name", ""),
                    "gender": director.get("gender", ""),
                    "dateOfBirth": director.get("dob", ""),
                    "nationality": director.get("nationality", ""),
                    "resident": director.get("resident", ""),
                    "sharesPercent": director.get("shares", ""),
                    "mobile1": director.get("mobile1", ""),
                    "phone1": director.get("phone1", ""),
                    "email": director.get("email", ""),
                    "occupation": director.get("occupation", ""),
                    "houseNumber": director.get("house_number", ""),
                    "region": director.get("region", ""),
                    "district": director.get("district", ""),
                    "city": director.get("city", ""),
                    "boxNumber": director.get("box_number", ""),
                    "digitalAddress": director.get("digital_address", ""),
                    "signatureData": director.get("signature_data", ""),
                }
                for director in directors
            ]
            shares_payload["shareholding"] = {
                "directorsCount": len(directors),
                "totalSharesPercent": round(directors_share_total, 2),
            }
            shares_payload["beneficialOwners"] = [
                {
                    "firstName": owner.get("first_name", ""),
                    "middleName": owner.get("middle_name", ""),
                    "lastName": owner.get("last_name", ""),
                    "ghanaCard": owner.get("ghana_card", ""),
                    "ownershipPercentage": owner.get("ownership_percentage", ""),
                    "natureOfControl": owner.get("nature_of_control", ""),
                    "email": owner.get("email", ""),
                    "phone": owner.get("phone", ""),
                    "address": owner.get("address", ""),
                }
                for owner in beneficial_owners
            ]
            shares_payload["documents"]["directorGhanaCards"] = [
                {"front": f"director{index}_ghana_card_front", "back": f"director{index}_ghana_card_back"}
                for index in range(1, len(directors) + 1)
            ]
            shares_payload["documents"]["directorSignatures"] = [
                f"director{index}_signature" for index in range(1, directors_count + 1)
            ]
            shares_payload["documents"]["secretaryGhanaCardFront"] = "secretary_ghana_card_front"
            shares_payload["documents"]["secretaryGhanaCardBack"] = "secretary_ghana_card_back"
            shares_payload["documents"]["secretarySignature"] = "secretary_signature"
            shares_payload["secretary"] = {
                "title": secretary.get("title", ""),
                "firstName": secretary.get("first_name", ""),
                "middleName": secretary.get("middle_name", ""),
                "lastName": secretary.get("last_name", ""),
                "gender": secretary.get("gender", ""),
                "dateOfBirth": secretary.get("dob", ""),
                "nationality": secretary.get("nationality", ""),
                "resident": secretary.get("resident", ""),
                "sharesPercent": secretary_shares,
                "mobile1": secretary.get("mobile1", ""),
                "phone1": secretary.get("phone1", ""),
                "email": secretary.get("email", ""),
                "occupation": secretary.get("occupation", ""),
                "houseNumber": secretary.get("house_number", ""),
                "region": secretary.get("region", ""),
                "district": secretary.get("district", ""),
                "city": secretary.get("city", ""),
                "boxNumber": secretary.get("box_number", ""),
                "digitalAddress": secretary.get("digital_address", ""),
                "signatureData": secretary.get("signature_data", ""),
            }
            shares_payload["shareholding"]["secretarySharesPercent"] = secretary_shares

            try:
                submission_status = _resolve_submission_application_status(
                    supabase,
                    applicant_email=applicant_email,
                    company_name=company_name,
                )
                supabase.table("company_application_payments").upsert(
                    {
                        "applicant_email": applicant_email,
                        "company_name": company_name,
                        "payment_reference": payment_reference,
                        "amount_paid": round(verified_amount, 2),
                        "currency": "GHS",
                        "payment_status": "paid",
                        "paid_at": timezone.now().isoformat(),
                    },
                    on_conflict="applicant_email,company_name",
                ).execute()
                supabase.table("company_applications").upsert(
                    {
                        "applicant_email": applicant_email,
                        "company_name": company_name,
                        "application_status": submission_status,
                        "form_payload": shares_payload,
                        "submitted_at": timezone.now().isoformat(),
                    },
                    on_conflict="applicant_email,company_name",
                ).execute()
                _sync_limited_directors_and_beneficial_owners(
                    supabase=supabase,
                    applicant_email=applicant_email,
                    company_name=company_name,
                    directors=directors,
                    beneficial_owners=beneficial_owners,
                )
                _sync_company_secretary_row(
                    supabase=supabase,
                    applicant_email=applicant_email,
                    company_name=company_name,
                    secretary=secretary,
                )
                _upsert_application_isic_codes(
                    supabase=supabase,
                    applicant_email=applicant_email,
                    company_name=company_name,
                    business_type="Company by Limited Shares",
                    selected_codes=shares_isic_selection["selected_codes"],
                    primary_code=shares_isic_selection["primary_code"],
                )
                _queue_latest_invoice_download(
                    request,
                    business_type="Company by Limited Shares",
                    company_name=company_name,
                    applicant_email=applicant_email,
                    payment_reference=payment_reference,
                    amount_paid=round(verified_amount, 2),
                    submitted_at_iso=timezone.now().isoformat(),
                    registration_code=shares_registration_code,
                )
                messages.success(request, "Company registration submitted successfully. You can now download your invoice from the dashboard.")
                return redirect("user_dashboard")
            except Exception as exc:
                messages.error(request, f"Could not save application: {exc}")
                return redirect("register_company")

    if supabase:
        edit_application_id = (request.session.get("edit_application_id", "") or "").strip()
        if edit_application_id:
            try:
                edit_app_response = (
                    supabase.table("company_applications")
                    .select("id,company_name,business_type,form_payload")
                    .eq("id", edit_application_id)
                    .eq("applicant_email", applicant_email)
                    .limit(1)
                    .execute()
                )
                edit_app_row = (edit_app_response.data or [None])[0] or {}
                if edit_app_row:
                    edit_payload = edit_app_row.get("form_payload", {}) or {}
                    preselected_business_type = (
                        (edit_app_row.get("business_type", "") or "").strip()
                        or (edit_payload.get("business_type", "") or "").strip()
                    )
                    if edit_payload.get("source_form_fields"):
                        draft_fields = edit_payload.get("source_form_fields", {}) or {}
                    draft_fields = _merge_director_signatures_into_draft_fields(draft_fields, edit_payload)
                    edit_company_name = (edit_app_row.get("company_name", "") or "").strip()
                    docs_response = (
                        supabase.table("company_registration_documents")
                        .select("document_key,file_name,storage_path,bucket_name")
                        .eq("applicant_email", applicant_email)
                        .eq("company_name", edit_company_name)
                        .execute()
                    )
                    for doc in (docs_response.data or []):
                        doc_key = (doc.get("document_key", "") or "").strip()
                        if not doc_key:
                            continue
                        existing_uploaded_docs[doc_key] = {
                            "file_name": doc.get("file_name", "Uploaded file"),
                            "download_url": build_download_url(
                                supabase,
                                doc.get("storage_path", ""),
                                bucket_name=doc.get("bucket_name", "registration_docs"),
                            ),
                        }
                    if draft_fields:
                        draft_last_saved = "Loaded from selected application"
                else:
                    request.session.pop("edit_application_id", None)
            except Exception:
                request.session.pop("edit_application_id", None)

        try:
            latest = (
                supabase.table("company_applications")
                .select("application_status,submitted_at,reviewed_at,company_name")
                .eq("applicant_email", (request.user.email or request.user.username).strip().lower())
                .order("submitted_at", desc=True)
                .limit(1)
                .execute()
            )
            row = (latest.data or [None])[0]
            if row:
                status_card = {
                    "status": row.get("application_status", "pending"),
                    "company_name": row.get("company_name", "-"),
                    "submitted_at": format_datetime(row.get("submitted_at")),
                    "reviewed_at": format_datetime(row.get("reviewed_at")),
                }
        except Exception:
            status_card = None
        try:
            latest_draft = (
                supabase.table("company_application_drafts")
                .select("company_name,draft_fields,updated_at")
                .eq("applicant_email", applicant_email)
                .order("updated_at", desc=True)
                .limit(1)
                .execute()
            )
            draft_row = (latest_draft.data or [None])[0]
            if draft_row and not draft_fields:
                draft_fields = draft_row.get("draft_fields", {}) or {}
                draft_last_saved = format_datetime(draft_row.get("updated_at"))
        except Exception:
            draft_fields = {}
            draft_last_saved = "-"

    try:
        isic_class_entries = list(get_isic_class_search_entries())
    except Exception:
        isic_class_entries = []

    limited_shares_fee = registration_fees["Company by Limited Shares"]
    response = render(
        request,
        "register-company.html",
        {
            "status_card": status_card,
            "registration_fees": registration_fees,
            "registration_fees_json": json.dumps(registration_fees),
            "registration_fee_sole": f"{registration_fees['Sole Proprietorship']:.2f}",
            "registration_fee_partnership": f"{registration_fees['Partnership']:.2f}",
            "registration_fee_guarantee": f"{registration_fees['Company Limited by Guarantee']:.2f}",
            "registration_fee_limited_shares": f"{limited_shares_fee:.2f}",
            "registration_fee": f"{limited_shares_fee:.2f}",
            "registration_fee_amount": float(limited_shares_fee),
            "paystack_public_key": settings.PAYSTACK_PUBLIC_KEY,
            "draft_fields_json": json.dumps(draft_fields),
            "draft_last_saved": draft_last_saved,
            "preselected_business_type": preselected_business_type,
            "existing_uploaded_docs_json": json.dumps(existing_uploaded_docs),
            "is_edit_mode": bool((request.session.get("edit_application_id", "") or "").strip()),
            "isic_class_entries_json": json.dumps(isic_class_entries),
        },
    )
    # The ISIC list is embedded in the page; never let a browser serve a stale
    # cached copy (which would leave the picker with zero codes to search).
    response["Cache-Control"] = "no-store, no-cache, must-revalidate, max-age=0"
    return response


def register_company_draft_autosave(request):
    if request.method != "POST":
        return JsonResponse({"ok": False, "error": "Method not allowed."}, status=405)
    if not request.user.is_authenticated:
        return JsonResponse({"ok": False, "error": "Authentication required."}, status=403)

    supabase = get_service_supabase_client()
    if not supabase:
        return JsonResponse({"ok": False, "error": "Supabase is not configured."}, status=500)

    company_name = (request.POST.get("name_of_company", "") or "").strip()
    applicant_email = (request.user.email or request.user.username).strip().lower()
    try:
        _save_company_draft(
            supabase=supabase,
            applicant_email=applicant_email,
            company_name=company_name,
            draft_fields=_extract_draft_fields(request.POST),
        )
        return JsonResponse({"ok": True, "saved_at": timezone.now().isoformat()})
    except Exception as exc:
        return JsonResponse({"ok": False, "error": str(exc)}, status=500)


def _load_admin_application_rows(supabase) -> list[dict]:
    """Full application listing shared by Admin's read-only view and the Approval Agent's
    read-write view. Raises on Supabase errors; callers decide how to surface them."""
    response = supabase.table("company_applications").select("*").order("submitted_at", desc=True).execute()
    docs_response = supabase.table("company_registration_documents").select("*").execute()
    payments_response = supabase.table("company_application_payments").select("*").execute()
    docs_by_key = defaultdict(list)
    payments_by_key = {}
    for doc in (docs_response.data or []):
        applicant_email = (doc.get("applicant_email", "") or "").strip().lower()
        company_name = (doc.get("company_name", "") or "").strip().lower()
        if not applicant_email or not company_name:
            continue
        docs_by_key[(applicant_email, company_name)].append(
            {
                "label": doc.get("document_label", "Document"),
                "name": doc.get("file_name", "-"),
                "download_url": build_download_url(
                    supabase, doc.get("storage_path", ""), bucket_name=doc.get("bucket_name", "registration_docs")
                ),
            }
        )
    for payment in (payments_response.data or []):
        applicant_email = (payment.get("applicant_email", "") or "").strip().lower()
        company_name = (payment.get("company_name", "") or "").strip().lower()
        if not applicant_email or not company_name:
            continue
        payments_by_key[(applicant_email, company_name)] = payment
    applications = []
    for item in (response.data or []):
        applicant_email = (item.get("applicant_email", "") or "").strip().lower()
        company_name = (item.get("company_name", "") or "").strip().lower()
        status = item.get("application_status", "pending")
        payment_row = payments_by_key.get((applicant_email, company_name), {})
        payment_status = (payment_row.get("payment_status", "unpaid") or "unpaid").strip().lower()
        payload_data = item.get("form_payload", {}) or {}
        resolved_business_type = (
            (item.get("business_type", "") or "").strip()
            or (payload_data.get("business_type", "") or "").strip()
        )
        if not resolved_business_type:
            if payload_data.get("proprietor_details"):
                resolved_business_type = "Sole Proprietorship"
            elif payload_data.get("partnership_details"):
                resolved_business_type = "Partnership"
            elif payload_data.get("company_details"):
                resolved_business_type = "Company Limited by Guarantee"
            elif payload_data.get("sectionA"):
                resolved_business_type = "Company by Limited Shares"
            else:
                resolved_business_type = "-"
        accounts_meta = payload_data.get("accounts_verification", {}) or {}
        accounts_verification_status = (accounts_meta.get("status", "pending") or "pending").strip().lower()
        amendment_meta = payload_data.get("amendment", {}) or {}
        amendment_pending = payload_data.get("amendment_pending", {}) or {}
        is_amendment_pending = (amendment_pending.get("status") or "").strip().lower() == "pending"
        amendment_reasons = amendment_pending.get("reasons", {}) or {}
        if not amendment_reasons and amendment_meta.get("reasons"):
            amendment_reasons = amendment_meta.get("reasons", {}) or {}
        resolved_registration_code = (
            (item.get("business_registration_code", "") or "").strip()
            or ((item.get("registration_code", "") or "").strip())
            or (payload_data.get("business_registration_code", "") or "").strip()
            or (((payload_data.get("registration", {}) or {}).get("business_code", "") or "").strip())
        )
        if not resolved_registration_code and applicant_email and company_name:
            resolved_registration_code = _resolve_business_registration_code(
                supabase=supabase,
                applicant_email=applicant_email,
                company_name=item.get("company_name", "") or company_name,
                business_type=resolved_business_type,
            )
            try:
                payload_for_save = dict(payload_data)
                payload_for_save["business_registration_code"] = resolved_registration_code
                supabase.table("company_applications").update(
                    {"form_payload": payload_for_save}
                ).eq("id", item.get("id")).execute()
            except Exception:
                pass
        applications.append(
            {
                "id": item.get("id"),
                "applicant_email": applicant_email,
                "company_name": item.get("company_name", ""),
                "business_type": resolved_business_type,
                "registration_code": resolved_registration_code or "-",
                "status": status,
                "submitted_at": format_datetime(item.get("submitted_at")),
                "reviewed_at": format_datetime(item.get("reviewed_at")),
                "submitted_at_raw": item.get("submitted_at") or "",
                "nature_of_business_other": item.get("nature_of_business_other", "")
                or payload_data.get("nature_of_business_other", ""),
                "form_payload": item.get("form_payload", {}) or {},
                "form_payload_json": json.dumps(item.get("form_payload", {}) or {}),
                "form_payload_b64": base64.b64encode(
                    json.dumps(item.get("form_payload", {}) or {}).encode("utf-8")
                ).decode("utf-8"),
                "documents": docs_by_key.get((applicant_email, company_name), []),
                "documents_json": json.dumps(docs_by_key.get((applicant_email, company_name), [])),
                "documents_b64": base64.b64encode(
                    json.dumps(docs_by_key.get((applicant_email, company_name), [])).encode("utf-8")
                ).decode("utf-8"),
                "payment_status": payment_status,
                "payment_amount": payment_row.get("amount_paid", 0),
                "accounts_verification_status": accounts_verification_status,
                "accounts_verified_by": accounts_meta.get("verified_by", "-"),
                "accounts_verified_at": format_datetime(accounts_meta.get("verified_at")),
                "is_amendment": bool(amendment_meta.get("change_types")) or is_amendment_pending,
                "is_amendment_pending": is_amendment_pending,
                "amendment_labels": ", ".join(amendment_pending.get("labels", []) or amendment_meta.get("labels", []) or []),
                "amendment_reasons": amendment_reasons,
                "amendment_reasons_display": "; ".join(
                    f"{CHANGE_TYPE_LABELS.get(k, k)}: {v}"
                    for k, v in amendment_reasons.items()
                    if v
                ),
                "amendment_batch_id": amendment_pending.get("batch_id", ""),
                "amendment_amount": amendment_pending.get("amount_paid", 0) or amendment_meta.get("amount_paid", 0),
            }
        )
    status_rank = {"pending": 0, "approved": 1, "rejected": 2}
    applications.sort(key=lambda app: app.get("submitted_at_raw", ""), reverse=True)
    applications.sort(key=lambda app: status_rank.get((app.get("status") or "").lower(), 99))
    return applications


def admin_applications(request):
    if not _is_portal_admin(request):
        messages.error(request, "Admin access required.")
        return redirect("account")

    supabase = get_service_supabase_client()
    applications = []
    if supabase:
        try:
            applications = _load_admin_application_rows(supabase)
        except Exception as exc:
            messages.error(request, f"Unable to load applications: {exc}")
    else:
        messages.warning(request, "Supabase is not configured.")

    return render(request, "admin-applications.html", {"applications": applications})


def approval_agent_dashboard(request):
    if not _is_approval_agent(request):
        messages.error(request, "Approval Agent access required.")
        return redirect("account")

    supabase = get_service_supabase_client()
    pending_change_requests = 0
    if supabase:
        try:
            pending_batches = _group_change_detail_batches(
                _load_change_detail_request_rows(supabase, status_filter="pending")
            )
            pending_change_requests = len(pending_batches)
        except Exception:
            pending_change_requests = 0

    chart_data = _build_admin_dashboard_chart_data(supabase)

    return render(
        request,
        "approval-agent-dashboard.html",
        {
            "pending_applications": chart_data.get("pending_total", 0),
            "pending_change_requests": pending_change_requests,
            **chart_data,
        },
    )


def approval_agent_applications(request):
    if not _is_approval_agent(request):
        messages.error(request, "Approval Agent access required.")
        return redirect("account")

    supabase = get_service_supabase_client()
    applications = []
    if supabase:
        try:
            applications = _load_admin_application_rows(supabase)
        except Exception as exc:
            messages.error(request, f"Unable to load applications: {exc}")
    else:
        messages.warning(request, "Supabase is not configured.")

    return render(request, "approval-agent-applications.html", {"applications": applications})


def approval_agent_application_action(request):
    if request.method != "POST":
        return redirect("approval_agent_applications")
    if not _is_approval_agent(request):
        messages.error(request, "Approval Agent access required.")
        return redirect("account")

    application_id = (request.POST.get("application_id", "") or "").strip()
    action_name = (request.POST.get("action_name", "") or "").strip().lower()
    if not application_id or action_name not in {"approve", "reject", "request_changes"}:
        messages.error(request, "Invalid application action request.")
        return redirect("approval_agent_applications")

    status = (
        "approved"
        if action_name == "approve"
        else "rejected"
        if action_name == "reject"
        else "needs_edit"
    )
    reviewer_message = (request.POST.get("reviewer_message", "") or "").strip()
    supabase = get_service_supabase_client()
    if not supabase:
        messages.error(request, "Supabase is not configured.")
        return redirect("approval_agent_applications")

    try:
        current_application = (
            supabase.table("company_applications")
            .select("applicant_email,company_name,form_payload")
            .eq("id", application_id)
            .limit(1)
            .execute()
        )
        current_row = (current_application.data or [None])[0]
        applicant_email = ((current_row or {}).get("applicant_email") or "").strip().lower()
        company_name = (current_row or {}).get("company_name") or "-"

        payment_check = (
            supabase.table("company_application_payments")
            .select("payment_status")
            .eq("applicant_email", applicant_email)
            .eq("company_name", company_name)
            .limit(1)
            .execute()
        )
        payment_row = (payment_check.data or [None])[0] or {}
        if not payment_row:
            # Fallback for legacy rows where company name casing/spacing changed.
            payment_fallback = (
                supabase.table("company_application_payments")
                .select("company_name,payment_status,paid_at")
                .eq("applicant_email", applicant_email)
                .order("paid_at", desc=True)
                .limit(10)
                .execute()
            )
            fallback_rows = payment_fallback.data or []
            normalized_company = (company_name or "").strip().lower()
            matched_row = next(
                (
                    row
                    for row in fallback_rows
                    if ((row.get("company_name", "") or "").strip().lower() == normalized_company)
                ),
                None,
            )
            payment_row = matched_row or (fallback_rows[0] if fallback_rows else {})
        payment_status = (payment_row.get("payment_status", "unpaid") or "unpaid").strip().lower()
        app_payload = (current_row or {}).get("form_payload", {}) or {}
        accounts_meta = app_payload.get("accounts_verification", {}) or {}
        accounts_verification_status = (accounts_meta.get("status", "pending") or "pending").strip().lower()
        paid_equivalent_statuses = {
            "paid_verified",
            "paid_approved",
            "paid",
            "paid_pending_accounts",
            "success",
            "successful",
            "completed",
            "complete",
        }
        payment_is_paid = payment_status in paid_equivalent_statuses
        payment_or_accounts_verified = payment_status in {"paid_verified", "paid_approved"} or accounts_verification_status == "approved"
        if not (payment_is_paid and payment_or_accounts_verified):
            messages.error(request, "Application cannot be reviewed until payment is paid and verified by Accounts Unit.")
            return redirect("approval_agent_applications")

        update_payload = {"application_status": status, "reviewed_at": timezone.now().isoformat()}
        reviewer_identity = (request.user.email or request.user.username or "admin").strip().lower()
        if action_name == "request_changes":
            app_payload["admin_review_feedback"] = {
                "status": "needs_edit",
                "message": reviewer_message,
                "sent_at": timezone.now().isoformat(),
                "sent_by": reviewer_identity,
            }
            update_payload["form_payload"] = app_payload
        elif action_name == "reject":
            existing_history = app_payload.get("admin_review_history", []) or []
            if not isinstance(existing_history, list):
                existing_history = []
            existing_history.append(
                {
                    "status": "rejected",
                    "message": reviewer_message,
                    "at": timezone.now().isoformat(),
                    "by": reviewer_identity,
                }
            )
            app_payload["admin_review_history"] = existing_history
            app_payload["admin_review_feedback"] = {
                "status": "rejected",
                "message": reviewer_message,
                "sent_at": timezone.now().isoformat(),
                "sent_by": reviewer_identity,
            }
            update_payload["form_payload"] = app_payload
        elif action_name == "approve":
            existing_history = app_payload.get("admin_review_history", []) or []
            if not isinstance(existing_history, list):
                existing_history = []
            existing_history.append(
                {
                    "status": "approved",
                    "message": reviewer_message,
                    "at": timezone.now().isoformat(),
                    "by": reviewer_identity,
                }
            )
            app_payload["admin_review_history"] = existing_history
            app_payload["admin_review_feedback"] = {
                "status": "approved",
                "message": reviewer_message,
                "sent_at": timezone.now().isoformat(),
                "sent_by": reviewer_identity,
            }
            update_payload["form_payload"] = app_payload
        supabase.table("company_applications").update(update_payload).eq("id", application_id).execute()
        email_attachments = None
        if status == "approved":
            # Re-fetch fresh row so we have the newly set reviewed_at timestamp
            try:
                refreshed = (
                    supabase.table("company_applications")
                    .select("*")
                    .eq("id", application_id)
                    .limit(1)
                    .execute()
                )
                approval_row = (refreshed.data or [None])[0] or {}
                if approval_row:
                    approval_ctx = _collect_approval_context(approval_row)
                    approval_business_type = _resolve_application_business_type(approval_row)
                    try:
                        cert_bytes = _build_certificate_pdf_bytes(approval_ctx)
                        if _is_shares_business_type(approval_business_type) or _is_guarantee_business_type(approval_business_type):
                            form3_ctx = _collect_form3_export_context(approval_row)
                            form_bytes = _build_form3_pdf_bytes(form3_ctx)
                            form_slug = "form-3" if form3_ctx["is_shares"] else "form-3b"
                        else:
                            form_bytes = _build_form_a_pdf_bytes(approval_ctx)
                            form_slug = "form-b" if _is_partnership_business_type(approval_business_type) else "form-a"
                        safe_code = (approval_ctx.get("registration_code") or "registration").strip() or "registration"
                        email_attachments = [
                            {
                                "filename": f"certificate-{safe_code}.pdf",
                                "content": cert_bytes,
                                "content_type": "application/pdf",
                            },
                            {
                                "filename": f"{form_slug}-{safe_code}.pdf",
                                "content": form_bytes,
                                "content_type": "application/pdf",
                            },
                        ]
                    except Exception:
                        email_attachments = None
            except Exception:
                email_attachments = None
        if applicant_email:
            if status == "approved":
                mail_title = "Application Approved"
                mail_intro = "Great news. Your business registration application has been approved."
                mail_points = [
                    "Your Certificate of Registration and Form A are attached to this email.",
                    "You can also download them anytime from your dashboard or My Applications.",
                    "Keep both documents safely for your business records.",
                ]
            elif status == "rejected":
                mail_title = "Application Rejected - Under Review"
                mail_intro = (
                    "Your business registration application has been rejected after admin review. "
                    "This decision is not final - the admin team can revisit and approve it later."
                )
                mail_points = []
                if reviewer_message:
                    mail_points.append(f"Reason from the admin: {reviewer_message}")
                mail_points.extend(
                    [
                        "No further action is required from you right now.",
                        "The admin can re-open this application, review it again, and approve it at any time.",
                        "You will receive a follow-up email when the status changes.",
                        "If you have questions, you can reply directly to this email or open the chat on My Applications.",
                    ]
                )
            else:
                mail_title = "Application Returned for Edits"
                mail_intro = "Your application was returned to you for updates. Please login to your dashboard, edit, and resubmit."
                mail_points = [
                    "Open your dashboard and go to Register Company to update your submission.",
                    "After resubmission, your application will move to Review.",
                ]
                if reviewer_message:
                    mail_points.append(f"Admin note: {reviewer_message}")
            try:
                send_resend_email(
                    to_email=applicant_email,
                    subject=f"Application {status.title()} - {company_name}",
                    html=_build_portal_email_html(
                        title=mail_title,
                        greeting_name=applicant_email,
                        intro=mail_intro,
                        bullet_points=mail_points,
                        details={
                            "Company Name": company_name,
                            "Application Status": status.replace("_", " ").title(),
                            "Reviewed At": format_datetime(timezone.now().isoformat()),
                        },
                        cta_text="View Dashboard",
                        cta_url="http://127.0.0.1:8000/dashboard/",
                    ),
                    attachments=email_attachments,
                )
            except Exception:
                pass
        if action_name == "request_changes":
            messages.success(request, "Application sent back to user for edits.")
        else:
            messages.success(request, f"Application {status}.")
    except Exception as exc:
        messages.error(request, f"Could not update application: {exc}")
    return redirect("approval_agent_applications")


def admin_application_email_action(request):
    if request.method != "POST":
        return redirect("admin_applications")
    if not _is_portal_admin(request):
        messages.error(request, "Admin access required.")
        return redirect("account")

    target_email = (request.POST.get("target_email", "") or "").strip().lower()
    company_name = (request.POST.get("company_name", "") or "").strip()
    subject = (request.POST.get("email_subject", "") or "").strip()
    body = (request.POST.get("email_message", "") or "").strip()

    if not target_email or not subject or not body:
        messages.error(request, "Applicant email, subject, and message are required.")
        return redirect("admin_applications")

    message_lines = [line.strip() for line in body.splitlines() if line.strip()]
    intro = message_lines[0] if message_lines else body.strip()
    follow_up_points = message_lines[1:] if len(message_lines) > 1 else []
    html = _build_portal_email_html(
        title=subject,
        greeting_name=target_email,
        intro=intro,
        bullet_points=follow_up_points,
        details={
            "Company Name": company_name or "-",
            "Sent By": (request.user.email or request.user.username or "Portal Admin").strip(),
            "Sent At": format_datetime(timezone.now().isoformat()),
        },
        cta_text="Open Dashboard",
        cta_url="http://127.0.0.1:8000/dashboard/",
        footer_note="Reply to this email if you need clarification from the admin team.",
    )
    success, info = send_resend_email(to_email=target_email, subject=subject, html=html)
    if success:
        messages.success(request, f"Email sent to {target_email}.")
    else:
        messages.error(request, f"Could not send email: {info}")
    return redirect("admin_applications")


def approval_agent_application_edit_action(request):
    if request.method != "POST":
        return redirect("approval_agent_applications")
    if not _is_approval_agent(request):
        messages.error(request, "Approval Agent access required.")
        return redirect("account")

    application_id = (request.POST.get("application_id", "") or "").strip()
    company_name = (request.POST.get("company_name", "") or "").strip()
    business_type = (request.POST.get("business_type", "") or "").strip()
    raw_payload = (request.POST.get("form_payload_json", "") or "").strip()
    if not application_id or not company_name or not raw_payload:
        messages.error(request, "Application id, company name, and payload JSON are required.")
        return redirect("approval_agent_applications")

    try:
        payload = json.loads(raw_payload)
        if not isinstance(payload, dict):
            raise ValueError("Payload must be a JSON object.")
    except Exception as exc:
        messages.error(request, f"Invalid JSON payload: {exc}")
        return redirect("approval_agent_applications")

    if business_type:
        payload["business_type"] = business_type

    supabase = get_service_supabase_client()
    if not supabase:
        messages.error(request, "Supabase is not configured.")
        return redirect("approval_agent_applications")

    try:
        current_row_resp = (
            supabase.table("company_applications")
            .select("applicant_email,company_name")
            .eq("id", application_id)
            .limit(1)
            .execute()
        )
        current_row = (current_row_resp.data or [None])[0] or {}
        current_applicant_email = (current_row.get("applicant_email", "") or "").strip().lower()
        current_company_name = (current_row.get("company_name", "") or "").strip()

        supabase.table("company_applications").update(
            {
                "company_name": company_name,
                "form_payload": payload,
                "reviewed_at": timezone.now().isoformat(),
            }
        ).eq("id", application_id).execute()

        # Keep related records in sync so edited applications do not disappear
        # from admin listing filters that join by applicant_email + company_name.
        if current_applicant_email and current_company_name and current_company_name != company_name:
            supabase.table("company_application_payments").update(
                {"company_name": company_name}
            ).eq("applicant_email", current_applicant_email).eq("company_name", current_company_name).execute()
            supabase.table("company_registration_documents").update(
                {"company_name": company_name}
            ).eq("applicant_email", current_applicant_email).eq("company_name", current_company_name).execute()
            supabase.table("company_application_drafts").update(
                {"company_name": company_name}
            ).eq("applicant_email", current_applicant_email).eq("company_name", current_company_name).execute()

        messages.success(request, "Application updated successfully.")
    except Exception as exc:
        messages.error(request, f"Could not edit application: {exc}")
    return redirect("approval_agent_applications")


def admin_account_action(request):
    if request.method != "POST":
        return redirect("admin_accounts")
    if not _is_portal_admin(request):
        messages.error(request, "Admin access required.")
        return redirect("account")

    action = (request.POST.get("action_name", "") or "").strip().lower()
    target_email = (request.POST.get("account_email", "") or "").strip().lower()

    if not action or not target_email:
        messages.error(request, "Invalid account action request.")
        return redirect("admin_accounts")

    if target_email == ADMIN_EMAIL:
        messages.error(request, "Admin account cannot be modified.")
        return redirect("admin_accounts")

    target_user = User.objects.filter(email__iexact=target_email).first()
    supabase = get_service_supabase_client()

    if action == "activate":
        if target_user:
            target_user.is_active = True
            target_user.save(update_fields=["is_active"])
            try:
                send_resend_email(
                    to_email=target_email,
                    subject="Account activated",
                    html=_build_portal_email_html(
                        title="Account Activated",
                        greeting_name=target_user.first_name or target_email,
                        intro="Your portal account was activated by the administrator.",
                        details={"Account Email": target_email, "Status": "Active"},
                        cta_text="Login",
                        cta_url="http://127.0.0.1:8000/account/",
                    ),
                )
            except Exception:
                pass
            messages.success(request, f"Account activated: {target_email}")
        else:
            messages.warning(request, f"No local user record found for {target_email}.")
        return redirect("admin_accounts")

    if action == "deactivate":
        if target_user:
            target_user.is_active = False
            target_user.save(update_fields=["is_active"])
            try:
                send_resend_email(
                    to_email=target_email,
                    subject="Account deactivated",
                    html=_build_portal_email_html(
                        title="Account Deactivated",
                        greeting_name=target_user.first_name or target_email,
                        intro="Your portal account has been deactivated by the administrator.",
                        details={"Account Email": target_email, "Status": "Inactive"},
                        footer_note="If you believe this was a mistake, contact support.",
                    ),
                )
            except Exception:
                pass
            messages.success(request, f"Account deactivated: {target_email}")
        else:
            messages.warning(request, f"No local user record found for {target_email}.")
        return redirect("admin_accounts")

    if action == "delete":
        if target_user:
            target_user.delete()

        if supabase:
            try:
                supabase.table("portal_uploads").delete().eq("account_email", target_email).execute()
                supabase.table("portal_business_details").delete().eq("account_email", target_email).execute()
                supabase.table("portal_ownership_details").delete().eq("account_email", target_email).execute()
                supabase.table("portal_accounts").delete().eq("email", target_email).execute()
            except Exception as exc:
                messages.warning(request, f"Account removed locally, but Supabase cleanup failed: {exc}")

            try:
                bucket_items = supabase.storage.from_("docs").list(target_email)
                file_paths = [f"{target_email}/{item.get('name', '')}" for item in (bucket_items or []) if item.get("name")]
                if file_paths:
                    supabase.storage.from_("docs").remove(file_paths)
            except Exception:
                pass

        messages.success(request, f"Account deleted: {target_email}")
        return redirect("admin_accounts")

    messages.error(request, "Unsupported action.")
    return redirect("admin_accounts")


def save_account_to_supabase(*, user: User, full_name: str, role: str) -> bool:
    """
    Upsert portal_accounts. Returns True if nothing to do or write succeeded,
    False if Supabase was unreachable or rejected the write (caller may warn the user).
    """
    supabase = get_service_supabase_client()
    if not supabase:
        return True
    payload = {
        "email": user.email,
        "full_name": full_name,
        "role": role,
        "django_user_id": user.id,
        "is_admin": role == "admin",
        "last_login_at": timezone.now().isoformat(),
    }
    try:
        supabase.table("portal_accounts").upsert(payload, on_conflict="email").execute()
        return True
    except Exception as exc:
        logger.warning(
            "portal_accounts upsert failed for %s: %s",
            getattr(user, "email", user),
            exc,
            exc_info=True,
        )
        return False


def save_business_details_to_supabase(
    *,
    account_email: str,
    business_name: str,
    business_type: str,
    owner_name: str,
    contact_number: str,
):
    supabase = get_service_supabase_client()
    if not supabase:
        return
    payload = {
        "account_email": account_email,
        "business_name": business_name,
        "business_type": business_type,
        "owner_name": owner_name,
        "contact_number": contact_number,
        "updated_at": timezone.now().isoformat(),
    }
    supabase.table("portal_business_details").upsert(payload, on_conflict="account_email").execute()


def save_signup_profile_to_supabase(*, account_email: str, full_name: str, country: str, phone_number: str) -> bool:
    if not (account_email or "").strip():
        return True
    supabase = get_service_supabase_client()
    if not supabase:
        return True
    payload = {
        "account_email": (account_email or "").strip().lower(),
        "full_name": full_name,
        "country": country,
        "phone_number": phone_number,
        "updated_at": timezone.now().isoformat(),
    }
    try:
        supabase.table("portal_signup_profiles").upsert(payload, on_conflict="account_email").execute()
        return True
    except Exception as exc:
        logger.warning("portal_signup_profiles upsert failed for %s: %s", account_email, exc, exc_info=True)
        return False


def save_ownership_details_to_supabase(
    *,
    account_email: str,
    owner_full_name: str,
    owner_id_number: str,
    owner_nationality: str,
    ownership_share: str,
    owner_address: str,
):
    supabase = get_service_supabase_client()
    if not supabase:
        return
    payload = {
        "account_email": account_email,
        "owner_full_name": owner_full_name,
        "owner_id_number": owner_id_number,
        "owner_nationality": owner_nationality,
        "ownership_share": ownership_share,
        "owner_address": owner_address,
        "updated_at": timezone.now().isoformat(),
    }
    supabase.table("portal_ownership_details").upsert(payload, on_conflict="account_email").execute()


def upload_documents(request):
    if request.method == "POST":
        required_files = {
            "idProofInput": "ID proof",
            "businessFormInput": "Business registration form",
            "addressProofInput": "Proof of address",
        }

        missing = [label for key, label in required_files.items() if key not in request.FILES]
        if missing:
            messages.error(request, f"Missing required files: {', '.join(missing)}.")
            return redirect("upload_documents")

        supabase = get_service_supabase_client()
        if not supabase:
            messages.error(request, "Supabase is not configured. Set SUPABASE_URL and SUPABASE_SERVICE_ROLE_KEY.")
            return redirect("upload_documents")

        user_prefix = request.user.username if request.user.is_authenticated else "guest"
        allowed_extensions = {".pdf", ".png", ".jpg", ".jpeg", ".gif", ".webp", ".bmp", ".tiff"}

        uploaded_records = []
        try:
            for file_key in required_files:
                uploaded_file = request.FILES[file_key]
                ext = Path(uploaded_file.name).suffix.lower()
                content_type = (uploaded_file.content_type or "").lower()
                is_pdf = content_type == "application/pdf" or ext == ".pdf"
                is_image = content_type.startswith("image/") or ext in allowed_extensions - {".pdf"}
                if not (is_pdf or is_image):
                    messages.error(
                        request,
                        f"{required_files[file_key]} must be an image file or PDF only.",
                    )
                    return redirect("upload_documents")

                storage_path = f"{user_prefix}/{uuid4()}_{uploaded_file.name}"
                supabase.storage.from_("docs").upload(
                    path=storage_path,
                    file=uploaded_file.read(),
                    file_options={
                        "content-type": uploaded_file.content_type or "application/octet-stream",
                        "upsert": "false",
                    },
                )
                uploaded_records.append(
                    {
                        "account_email": request.user.email if request.user.is_authenticated else "guest",
                        "file_label": required_files[file_key],
                        "file_name": uploaded_file.name,
                        "storage_path": storage_path,
                        "content_type": uploaded_file.content_type or "application/octet-stream",
                        "file_size": uploaded_file.size,
                    }
                )
        except Exception as exc:
            logger.warning("docs bucket upload failed for %s", user_prefix, exc_info=True)
            messages.error(request, f"Upload to Supabase failed — {_format_supabase_request_error(exc)}")
            return redirect("upload_documents")

        if uploaded_records:
            try:
                supabase.table("portal_uploads").insert(uploaded_records).execute()
            except Exception as exc:
                messages.warning(
                    request,
                    f"Files uploaded, but saving upload details failed — {_format_supabase_request_error(exc)}",
                )

        messages.success(request, "Registration successful.")
        if request.user.is_authenticated and request.user.email:
            send_resend_email(
                to_email=request.user.email,
                subject="Documents received",
                html=_build_portal_email_html(
                    title="Documents Received",
                    greeting_name=request.user.first_name or request.user.email,
                    intro="Your files were uploaded successfully to the Business Registration Portal.",
                    bullet_points=[
                        "Your submission is now in queue for processing.",
                        "You will receive updates as review progresses.",
                    ],
                    cta_text="Open Dashboard",
                    cta_url="http://127.0.0.1:8000/dashboard/",
                ),
            )
        if request.user.is_authenticated and request.session.get("is_portal_admin"):
            return redirect("admin_dashboard")
        if request.user.is_authenticated:
            return redirect("user_dashboard")
        return redirect("account")

    return render(request, "upload-documents.html")


def smart_assist(request):
    if request.user.is_authenticated and request.session.get("is_portal_admin"):
        return redirect("admin_dashboard")
    if request.user.is_authenticated:
        return redirect("user_dashboard")
    return redirect("home")


def healthz_supabase(request):
    """
    Admin-only diagnostic that runs DNS + HTTPS probes for SUPABASE_URL
    *from inside this deployment*. Useful for distinguishing a missing/wrong
    env var from a network egress problem. Never echoes any secret value.

    Access is allowed when the request is from an authenticated portal admin,
    OR when ?token=... matches the HEALTHZ_TOKEN env var.
    """
    import socket
    import ssl
    import time
    from urllib import error as _url_error, request as _url_request

    expected_token = (os.getenv("HEALTHZ_TOKEN", "") or "").strip()
    provided_token = (request.GET.get("token", "") or "").strip()
    is_admin = bool(request.user.is_authenticated and request.session.get("is_portal_admin"))
    is_token_ok = bool(expected_token) and provided_token == expected_token
    if not (is_admin or is_token_ok):
        return JsonResponse({"ok": False, "error": "unauthorized"}, status=404)

    from django.conf import settings as _settings
    raw_url = (getattr(_settings, "SUPABASE_URL", "") or "").strip()
    anon_key = (getattr(_settings, "SUPABASE_ANON_KEY", "") or "").strip()
    service_key = (getattr(_settings, "SUPABASE_SERVICE_ROLE_KEY", "") or "").strip()

    report: dict = {
        "supabase_url_set": bool(raw_url),
        "anon_key_set": bool(anon_key),
        "service_role_key_set": bool(service_key),
        "supabase_url_preview": "",
        "host": "",
        "dns": {"ok": False},
        "https_probe": {"ok": False},
    }

    if not raw_url:
        report["error"] = "SUPABASE_URL is not set in the deployment environment."
        return JsonResponse(report, status=200)

    try:
        parsed = urlparse(raw_url)
    except Exception as exc:
        report["error"] = f"Could not parse SUPABASE_URL: {exc}"
        return JsonResponse(report, status=200)

    host = (parsed.hostname or "").strip()
    report["host"] = host
    report["supabase_url_preview"] = f"{parsed.scheme}://{host}"

    if not host or parsed.scheme not in ("http", "https"):
        report["error"] = "SUPABASE_URL must look like https://<project>.supabase.co"
        return JsonResponse(report, status=200)

    dns_start = time.perf_counter()
    try:
        infos = socket.getaddrinfo(host, 443, type=socket.SOCK_STREAM)
        addresses = sorted({info[4][0] for info in infos if info and info[4]})
        report["dns"] = {
            "ok": True,
            "addresses": addresses,
            "duration_ms": int((time.perf_counter() - dns_start) * 1000),
        }
    except Exception as exc:
        report["dns"] = {
            "ok": False,
            "error_type": type(exc).__name__,
            "error": str(exc),
            "duration_ms": int((time.perf_counter() - dns_start) * 1000),
        }
        report["error"] = (
            "DNS lookup for the Supabase host failed from this deployment. "
            "Check container DNS / /etc/resolv.conf and verify SUPABASE_URL."
        )
        return JsonResponse(report, status=200)

    probe_url = raw_url.rstrip("/") + "/rest/v1/"
    headers = {"Accept": "application/json"}
    if anon_key:
        headers["apikey"] = anon_key
        headers["Authorization"] = f"Bearer {anon_key}"

    probe_req = _url_request.Request(probe_url, headers=headers, method="GET")
    probe_start = time.perf_counter()
    try:
        with _url_request.urlopen(probe_req, timeout=8, context=ssl.create_default_context()) as response:
            status = response.getcode()
            report["https_probe"] = {
                "ok": True,
                "status": status,
                "duration_ms": int((time.perf_counter() - probe_start) * 1000),
            }
    except _url_error.HTTPError as exc:
        report["https_probe"] = {
            "ok": True,
            "status": exc.code,
            "note": "Got HTTP error response (network is fine).",
            "duration_ms": int((time.perf_counter() - probe_start) * 1000),
        }
    except Exception as exc:
        report["https_probe"] = {
            "ok": False,
            "error_type": type(exc).__name__,
            "error": _format_supabase_request_error(exc),
            "duration_ms": int((time.perf_counter() - probe_start) * 1000),
        }
        report["error"] = (
            "DNS resolved but HTTPS to Supabase could not be completed from this deployment. "
            "Likely outbound HTTPS / firewall / proxy restriction on the host."
        )
        return JsonResponse(report, status=200)

    report["ok"] = True
    return JsonResponse(report, status=200)


def _normalize_account_email(value: str) -> str:
    return (value or "").strip().lower()


def _hash_password_reset_code(*, account_email: str, reset_code: str) -> str:
    base = f"{_normalize_account_email(account_email)}::{reset_code}::{settings.SECRET_KEY}"
    return hashlib.sha256(base.encode("utf-8")).hexdigest()


def _create_password_reset_request(*, account_email: str, request) -> tuple[bool, str]:
    supabase = get_service_supabase_client()
    if not supabase:
        return False, "Supabase is not configured. Set SUPABASE_URL and SUPABASE_SERVICE_ROLE_KEY."

    normalized_email = _normalize_account_email(account_email)
    reset_code = f"{secrets.randbelow(900000) + 100000}"
    expires_at = (timezone.now() + timedelta(minutes=15)).isoformat()
    reset_payload = {
        "account_email": normalized_email,
        "reset_code_hash": _hash_password_reset_code(account_email=normalized_email, reset_code=reset_code),
        "expires_at": expires_at,
        "used": False,
        "requested_ip": (request.META.get("REMOTE_ADDR", "") or "")[:80],
        "request_user_agent": (request.META.get("HTTP_USER_AGENT", "") or "")[:300],
    }

    try:
        # Invalidate any still-active codes for this email before issuing a new one.
        supabase.table("portal_password_resets").update(
            {"used": True, "used_at": timezone.now().isoformat()}
        ).eq("account_email", normalized_email).eq("used", False).execute()
        supabase.table("portal_password_resets").insert(reset_payload).execute()
    except Exception as exc:
        return False, f"Could not save reset request to Supabase: {exc}"

    reset_link = request.build_absolute_uri(reverse("account"))
    email_ok, email_info = send_resend_email(
        to_email=normalized_email,
        subject="Password reset code",
        html=_build_portal_email_html(
            title="Reset Your Password",
            greeting_name=normalized_email,
            intro="Use the verification code below to reset your account password.",
            bullet_points=[
                "The code expires in 15 minutes.",
                "Requesting a new code will invalidate previous codes.",
            ],
            details={
                "Verification Code": reset_code,
                "Expires In": "15 minutes",
            },
            cta_text="Open Reset Form",
            cta_url=reset_link,
            footer_note="If you did not request this, you can ignore this email.",
        ),
    )
    if not email_ok:
        return False, f"Could not send reset code email: {email_info}"
    return True, "ok"


def _validate_password_reset_code(*, account_email: str, reset_code: str) -> tuple[bool, str]:
    supabase = get_service_supabase_client()
    if not supabase:
        return False, "Supabase is not configured. Set SUPABASE_URL and SUPABASE_SERVICE_ROLE_KEY."
    normalized_email = _normalize_account_email(account_email)
    hashed_code = _hash_password_reset_code(account_email=normalized_email, reset_code=reset_code)
    try:
        response = (
            supabase.table("portal_password_resets")
            .select("id,expires_at,used")
            .eq("account_email", normalized_email)
            .eq("reset_code_hash", hashed_code)
            .eq("used", False)
            .order("created_at", desc=True)
            .limit(1)
            .execute()
        )
    except Exception as exc:
        return False, f"Could not validate code from Supabase: {exc}"

    rows = response.data or []
    if not rows:
        return False, "Invalid verification code."
    row = rows[0]
    expires_at_raw = row.get("expires_at")
    if not expires_at_raw:
        return False, "This verification code is invalid."
    try:
        expires_at = datetime.fromisoformat(str(expires_at_raw).replace("Z", "+00:00"))
    except Exception:
        return False, "This verification code is invalid."
    if expires_at <= timezone.now():
        return False, "This verification code has expired."
    return True, str(row.get("id") or "")


def _mark_password_reset_code_used(reset_row_id: str):
    if not reset_row_id:
        return
    supabase = get_service_supabase_client()
    if not supabase:
        return
    try:
        supabase.table("portal_password_resets").update(
            {"used": True, "used_at": timezone.now().isoformat()}
        ).eq("id", reset_row_id).execute()
    except Exception:
        pass


def account(request):
    if request.method == "POST":
        action = request.POST.get("action", "")
        email = request.POST.get("email", "").strip().lower()
        password = request.POST.get("password", "")

        if action == "signup":
            full_name = request.POST.get("full_name", "").strip()
            confirm_password = request.POST.get("confirm_password", "")
            if not full_name or not email or not password or not confirm_password:
                messages.error(request, "All signup fields are required.")
                return redirect("account")
            if password != confirm_password:
                messages.error(request, "Password and confirm password must match.")
                return redirect("account")
            if len(password) < 8:
                messages.error(request, "Password must be at least 8 characters.")
                return redirect("account")
            try:
                user = User.objects.create_user(
                    username=email,
                    email=email,
                    password=password,
                    first_name=full_name,
                )
            except IntegrityError:
                messages.error(request, "Account already exists for this email.")
                return redirect("account")

            login(request, user)
            request.session["is_portal_admin"] = False
            request.session["is_accounts_unit"] = False
            request.session["is_it_unit"] = False
            request.session["is_approval_agent"] = False
            save_account_to_supabase(user=user, full_name=full_name, role="user")
            try:
                send_resend_email(
                    to_email=email,
                    subject="Welcome - account created",
                    html=_build_portal_email_html(
                        title="Welcome to Business Registration Portal",
                        greeting_name=full_name or email,
                        intro="Your account has been created successfully.",
                        bullet_points=[
                            "Use your email and password to login.",
                            "Start company registration from the signup flow.",
                        ],
                        details={"Account Email": email, "Status": "Active"},
                        cta_text="Start Registration",
                        cta_url="http://127.0.0.1:8000/business-details/",
                    ),
                )
            except Exception:
                pass
            messages.success(request, "Account created successfully.")
            return redirect("user_dashboard")

        if action == "login":
            if not email or not password:
                messages.error(request, "Email and password are required to login.")
                return redirect("account")

            if email == ADMIN_EMAIL and password == ADMIN_PASSWORD:
                admin_user, _ = User.objects.get_or_create(
                    username=ADMIN_EMAIL,
                    defaults={
                        "email": ADMIN_EMAIL,
                        "is_staff": True,
                        "is_superuser": True,
                        "first_name": "Portal Admin",
                    },
                )
                admin_user.email = ADMIN_EMAIL
                admin_user.is_staff = True
                admin_user.is_superuser = True
                admin_user.first_name = admin_user.first_name or "Portal Admin"
                admin_user.set_password(ADMIN_PASSWORD)
                admin_user.save()

                login(request, admin_user)
                request.session["is_portal_admin"] = True
                request.session["is_accounts_unit"] = False
                request.session["is_it_unit"] = False
                request.session["is_approval_agent"] = False
                save_account_to_supabase(user=admin_user, full_name=admin_user.first_name, role="admin")
                messages.success(request, "Admin login successful.")
                return redirect("admin_dashboard")

            if email == ACCOUNTS_UNIT_EMAIL and password == ACCOUNTS_UNIT_PASSWORD:
                accounts_user, _ = User.objects.get_or_create(
                    username=ACCOUNTS_UNIT_EMAIL,
                    defaults={
                        "email": ACCOUNTS_UNIT_EMAIL,
                        "is_staff": True,
                        "first_name": "Accounts Unit",
                    },
                )
                accounts_user.email = ACCOUNTS_UNIT_EMAIL
                accounts_user.is_staff = True
                accounts_user.first_name = accounts_user.first_name or "Accounts Unit"
                accounts_user.set_password(ACCOUNTS_UNIT_PASSWORD)
                accounts_user.save()

                login(request, accounts_user)
                request.session["is_portal_admin"] = False
                request.session["is_accounts_unit"] = True
                request.session["is_it_unit"] = False
                request.session["is_approval_agent"] = False
                save_account_to_supabase(user=accounts_user, full_name=accounts_user.first_name, role="accounts")
                messages.success(request, "Accounts Unit login successful.")
                return redirect("accounts_dashboard")

            if email == IT_UNIT_EMAIL and password == IT_UNIT_PASSWORD:
                it_user, _ = User.objects.get_or_create(
                    username=IT_UNIT_EMAIL,
                    defaults={
                        "email": IT_UNIT_EMAIL,
                        "is_staff": True,
                        "first_name": "IT Unit",
                    },
                )
                it_user.email = IT_UNIT_EMAIL
                it_user.is_staff = True
                it_user.first_name = it_user.first_name or "IT Unit"
                it_user.set_password(IT_UNIT_PASSWORD)
                it_user.save()

                login(request, it_user)
                request.session["is_portal_admin"] = False
                request.session["is_accounts_unit"] = False
                request.session["is_it_unit"] = True
                request.session["is_approval_agent"] = False
                save_account_to_supabase(user=it_user, full_name=it_user.first_name, role="it")
                messages.success(request, "IT Unit login successful.")
                return redirect("it_dashboard")

            if email == APPROVAL_AGENT_EMAIL and password == APPROVAL_AGENT_PASSWORD:
                approval_agent_user, _ = User.objects.get_or_create(
                    username=APPROVAL_AGENT_EMAIL,
                    defaults={
                        "email": APPROVAL_AGENT_EMAIL,
                        "is_staff": True,
                        "first_name": "Approval Agent",
                    },
                )
                approval_agent_user.email = APPROVAL_AGENT_EMAIL
                approval_agent_user.is_staff = True
                approval_agent_user.first_name = approval_agent_user.first_name or "Approval Agent"
                approval_agent_user.set_password(APPROVAL_AGENT_PASSWORD)
                approval_agent_user.save()

                login(request, approval_agent_user)
                request.session["is_portal_admin"] = False
                request.session["is_accounts_unit"] = False
                request.session["is_it_unit"] = False
                request.session["is_approval_agent"] = True
                save_account_to_supabase(user=approval_agent_user, full_name=approval_agent_user.first_name, role="approval_agent")
                messages.success(request, "Approval Agent login successful.")
                return redirect("approval_agent_dashboard")

            user = authenticate(request, username=email, password=password)
            if user is None:
                messages.error(request, "Invalid login credentials.")
                return redirect("account")

            login(request, user)
            request.session["is_portal_admin"] = False
            request.session["is_accounts_unit"] = False
            request.session["is_it_unit"] = False
            request.session["is_approval_agent"] = False
            save_account_to_supabase(user=user, full_name=user.first_name or user.username, role="user")
            messages.success(request, "Welcome back.")
            return redirect("user_dashboard")

        messages.error(request, "Unsupported account action.")
        return redirect("account")

    return render(request, "account.html")


def forgot_password(request):
    if request.method == "POST":
        reset_email = _normalize_account_email(request.POST.get("reset_email", ""))
        if not reset_email:
            messages.error(request, "Please enter your account email.")
            return redirect("forgot_password")
        user = User.objects.filter(email__iexact=reset_email).first() or User.objects.filter(
            username__iexact=reset_email
        ).first()
        if not user:
            messages.info(request, "If that email exists, a verification code has been sent.")
            return redirect("forgot_password")
        created, info = _create_password_reset_request(account_email=reset_email, request=request)
        if not created:
            messages.error(request, info)
            return redirect("forgot_password")
        messages.success(request, "A password reset code has been sent to your email.")
        return redirect("reset_password")
    return render(request, "forgot-password.html")


def reset_password(request):
    if request.method == "POST":
        reset_email = _normalize_account_email(request.POST.get("reset_email", ""))
        reset_code = (request.POST.get("reset_code", "") or "").strip()
        new_password = request.POST.get("new_password", "")
        confirm_new_password = request.POST.get("confirm_new_password", "")
        if not reset_email or not reset_code or not new_password or not confirm_new_password:
            messages.error(request, "Please complete all reset password fields.")
            return redirect("reset_password")
        if new_password != confirm_new_password:
            messages.error(request, "New password and confirm password must match.")
            return redirect("reset_password")
        if len(new_password) < 8:
            messages.error(request, "New password must be at least 8 characters.")
            return redirect("reset_password")
        user = User.objects.filter(email__iexact=reset_email).first() or User.objects.filter(
            username__iexact=reset_email
        ).first()
        if not user:
            messages.error(request, "No account found for that email.")
            return redirect("reset_password")
        is_valid_code, code_info = _validate_password_reset_code(account_email=reset_email, reset_code=reset_code)
        if not is_valid_code:
            messages.error(request, code_info)
            return redirect("reset_password")
        user.set_password(new_password)
        user.save()
        _mark_password_reset_code_used(code_info)
        request.session["is_portal_admin"] = False
        request.session["is_accounts_unit"] = False
        request.session["is_it_unit"] = False
        request.session["is_approval_agent"] = False
        try:
            send_resend_email(
                to_email=reset_email,
                subject="Your password was reset",
                html=_build_portal_email_html(
                    title="Password Reset Successful",
                    greeting_name=user.first_name or reset_email,
                    intro="Your account password has been updated successfully.",
                    bullet_points=[
                        "You can now login with your new password.",
                        "If this was not you, contact support immediately.",
                    ],
                    cta_text="Open Login",
                    cta_url=request.build_absolute_uri(reverse("account")),
                ),
            )
        except Exception:
            pass
        messages.success(request, "Password reset successful. Please login with your new password.")
        return redirect("account")
    return render(request, "reset-password.html")


def logout_account(request):
    request.session.pop("is_portal_admin", None)
    request.session.pop("is_accounts_unit", None)
    request.session.pop("is_it_unit", None)
    request.session.pop("is_approval_agent", None)
    logout(request)
    messages.success(request, "You have been logged out.")
    return redirect("account")
