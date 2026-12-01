"""Change-of-details (post-registration amendment) configuration & helpers.

A registered applicant may amend specific parts of a submitted application, each
at a fee. Fees are admin-editable (stored in ``portal_system_settings`` like the
registration fees). Editing an application re-routes it through the normal review
flow, flagged as an amendment, with the amount paid surfaced to the Accounts Unit.
"""

from __future__ import annotations

# (slug, human label, default fee in GHS)
CHANGE_TYPES = (
    ("business_name", "Business Name", 100.0),
    ("address", "Registered Address", 100.0),
    ("activities", "Business Activities / Sectors", 100.0),
    ("officers", "Officer / Proprietor Details", 150.0),
)

CHANGE_TYPE_SLUGS = [slug for slug, _label, _fee in CHANGE_TYPES]
CHANGE_TYPE_LABELS = {slug: label for slug, label, _fee in CHANGE_TYPES}
CHANGE_TYPE_DEFAULT_FEES = {slug: fee for slug, _label, fee in CHANGE_TYPES}

# Each change type (business name, address, activities, officers) may only be
# amended this many times per application (counts approved changes only).
MAX_CHANGES_PER_TYPE = 2


def count_approved_change_type(amendment_history: list, change_type: str) -> int:
    """Count approved amendments of a given change_type in an application's history."""
    count = 0
    for entry in (amendment_history or []):
        if not isinstance(entry, dict):
            continue
        if (entry.get("status") or "").strip().lower() != "approved":
            continue
        if change_type in (entry.get("change_types") or []):
            count += 1
    return count


def change_fee_setting_key(slug: str) -> str:
    return f"change_fee_{(slug or '').strip()}"


def all_change_fee_setting_keys() -> list[str]:
    return [change_fee_setting_key(slug) for slug in CHANGE_TYPE_SLUGS]


# ── Business-name field per business type ────────────────────────────────────
BUSINESS_NAME_FIELDS = {
    "Sole Proprietorship": "sole_business_name",
    "Partnership": "partnership_name",
    "Company Limited by Guarantee": "g3b_company_name",
    "Company by Limited Shares": "cls_company_name",
    "Company Limited by Shares": "cls_company_name",
}

# ── Sector / activity checkbox options per business type ─────────────────────
# value = the actual form field name, label = display text.
_SOLE_PART_SECTORS = [
    ("legal", "Legal"), ("utilities", "Utilities"), ("tourism", "Tourism"),
    ("insurance", "Insurance"), ("agriculture", "Agriculture"), ("oil_gas", "Oil and Gas"),
    ("construction", "Construction"), ("telecom_ict", "Telecom/ICT"),
    ("estate_housing", "Estate/Housing"), ("education", "Education"),
    ("quarry_mining", "Quarry/Mining"), ("entertainment", "Entertainment"),
    ("food_industry", "Food Industry"), ("manufacturing", "Manufacturing"),
    ("pharmaceutical", "Pharmaceutical"), ("media", "Media"),
    ("shipping_port", "Shipping & Port"), ("hospitality", "Hospitality"),
    ("health_care", "Health Care"), ("securities_brokers", "Securities/Brokers"),
    ("commerce_trading", "Commerce/Trading"), ("banking_finance", "Banking and Finance"),
    ("sanitation", "Sanitation"), ("refinery_minerals", "Refinery of Minerals"),
    ("transport_aerospace", "Transport/Aerospace"),
    ("fashion_beautification", "Fashion/Beautification"), ("others", "Others"),
]

_GUARANTEE_SECTORS = [
    ("club", "Club"), ("ngo", "NGO"), ("scientific", "Scientific"),
    ("cso", "Civil Society Organisation"), ("union", "Union"), ("fngo", "FNGO"),
    ("education", "Education"), ("charity", "Charity"), ("society", "Society"),
    ("foundation", "Foundation"), ("council", "Council"), ("association", "Association"),
    ("community_project", "Community Project"), ("ministry", "Ministry/Ministries"),
    ("organisation", "Organisation"), ("chamber_commerce", "Chamber of Commerce"),
    ("chapel_church", "Chapel/Church"), ("literary_works", "Literary Works"),
    ("others", "Others"),
]

def sector_options_for(business_type: str) -> list[dict]:
    """Return [{field, label}] of activity checkboxes for a business type."""
    business_type = (business_type or "").strip()
    if business_type == "Partnership":
        return [{"field": f"part_sector_{slug}", "label": label} for slug, label in _SOLE_PART_SECTORS]
    if business_type == "Sole Proprietorship":
        return [{"field": f"sole_sector_{slug}", "label": label} for slug, label in _SOLE_PART_SECTORS]
    if business_type == "Company Limited by Guarantee":
        return [{"field": f"g_sector_{slug}", "label": label} for slug, label in _GUARANTEE_SECTORS]
    # Company (Limited by) Shares — Form 3 has no sector/nature checklist (matches Form 3B).
    return []


# ── Field bucketing for Address & Officer edits ──────────────────────────────
_OFFICER_HINTS = ("dir", "secretary", "partner", "proprietor", "auditor", "subscriber", "witness", "officer", "bo_")
_SOLE_PERSON_FIELDS = {
    "sole_title", "sole_first_name", "sole_middle_name", "sole_last_name", "sole_former_name",
    "sole_gender", "sole_dob", "sole_nationality", "sole_occupation",
    "sole_ghana_card_number", "sole_country",
}
_ADDRESS_HINTS = (
    "registered_", "principal_", "postal_", "digital_address", "_house", "_street",
    "_city", "_region", "_district", "landlord", "ownership", "members_register",
)
_SECTOR_HINTS = ("sector_", "nature_")

# Field names that should never appear as editable amendment rows.
_SKIP_FIELDS = {"business_type", "presented_by", "action_name"}


def _humanize(field_name: str) -> str:
    name = field_name
    for prefix in ("sole_", "partnership_", "part_", "g3b_", "cls_", "g_", "registered_", "principal_", "postal_"):
        if name.startswith(prefix):
            name = name[len(prefix):]
            break
    if name.startswith("co_"):
        name = name[3:]
    name = name.replace("_", " ").strip()
    return name[:1].upper() + name[1:] if name else field_name


# Sector/activity checkbox field name -> display label, so an "Activities"
# amendment shows "Banking and Finance" rather than "sole_sector_banking_finance".
_SECTOR_FIELD_LABELS: dict[str, str] = {}
for _slug, _label in _SOLE_PART_SECTORS:
    _SECTOR_FIELD_LABELS[f"sole_sector_{_slug}"] = _label
    _SECTOR_FIELD_LABELS[f"part_sector_{_slug}"] = _label
for _slug, _label in _GUARANTEE_SECTORS:
    _SECTOR_FIELD_LABELS[f"g_sector_{_slug}"] = _label


def humanize_change_field(field_name: str) -> str:
    """Reviewer-facing label for any amendable form field name."""
    key = (field_name or "").strip()
    if key in _SECTOR_FIELD_LABELS:
        return _SECTOR_FIELD_LABELS[key]
    return _humanize(key)


def categorize_change_fields(source_fields: dict) -> dict[str, list[dict]]:
    """Bucket existing application fields into business_name / address / officers.

    (Activities is handled separately via the full sector checklist.) Returns
    {category: [{name, label, value, type}]} preserving useful, editable fields.
    """
    groups: dict[str, list[dict]] = {"business_name": [], "address": [], "officers": []}
    name_fields = set(BUSINESS_NAME_FIELDS.values())

    for name, value in (source_fields or {}).items():
        key = (name or "").strip()
        low = key.lower()
        if not key or key in _SKIP_FIELDS:
            continue
        if any(hint in low for hint in _SECTOR_HINTS):
            continue  # activities handled by the checklist
        value_str = "" if value is None else str(value)

        if key in name_fields:
            category = "business_name"
        elif key in _SOLE_PERSON_FIELDS or any(hint in low for hint in _OFFICER_HINTS):
            category = "officers"
        elif any(hint in low for hint in _ADDRESS_HINTS):
            category = "address"
        else:
            continue  # leave unrelated fields untouched

        field_type = "date" if low.endswith("dob") or "date" in low else "text"
        groups[category].append(
            {"name": key, "label": _humanize(key), "value": value_str, "type": field_type}
        )

    return groups


MIN_CHANGE_REASON_LENGTH = 10


def validate_change_reason(reason: str, *, label: str) -> str | None:
    cleaned = (reason or "").strip()
    if not cleaned:
        return f"Reason for {label} is required."
    if len(cleaned) < MIN_CHANGE_REASON_LENGTH:
        return f"Please provide a reason for {label} (at least {MIN_CHANGE_REASON_LENGTH} characters)."
    if len(cleaned) > 2000:
        return f"Reason for {label} is too long (max 2000 characters)."
    return None


def collect_proposed_changes(
    *,
    selected_changes: list[str],
    business_type: str,
    source_fields: dict,
    post_data,
) -> tuple[dict[str, dict], dict[str, dict]]:
    """Return (proposed_by_type, previous_snapshot_by_type) without mutating source_fields."""
    groups = categorize_change_fields(source_fields)
    proposed: dict[str, dict] = {}
    previous: dict[str, dict] = {}

    if "business_name" in selected_changes:
        name_field = BUSINESS_NAME_FIELDS.get(business_type, "name_of_company")
        posted = (post_data.get(f"change__{name_field}", "") or "").strip()
        proposed["business_name"] = {name_field: posted}
        previous["business_name"] = {name_field: source_fields.get(name_field, "")}

    if "address" in selected_changes:
        proposed["address"] = {}
        previous["address"] = {}
        for field in groups.get("address", []):
            key = field["name"]
            proposed["address"][key] = (post_data.get(f"change__{key}", "") or "").strip()
            previous["address"][key] = source_fields.get(key, "")

    if "officers" in selected_changes:
        proposed["officers"] = {}
        previous["officers"] = {}
        for field in groups.get("officers", []):
            key = field["name"]
            proposed["officers"][key] = (post_data.get(f"change__{key}", "") or "").strip()
            previous["officers"][key] = source_fields.get(key, "")

    if "activities" in selected_changes:
        proposed["activities"] = {}
        previous["activities"] = {}
        for opt in sector_options_for(business_type):
            key = opt["field"]
            proposed["activities"][key] = "on" if post_data.get(f"change__{key}") else ""
            previous["activities"][key] = source_fields.get(key, "")

    return proposed, previous


def merge_proposed_into_source_fields(source_fields: dict, proposed_by_type: dict[str, dict]) -> dict:
    merged = dict(source_fields or {})
    for _change_type, fields in (proposed_by_type or {}).items():
        if isinstance(fields, dict):
            merged.update(fields)
    return merged


def resolved_company_name_from_proposed(*, business_type: str, source_fields: dict, proposed_by_type: dict) -> str:
    name_field = BUSINESS_NAME_FIELDS.get(business_type, "name_of_company")
    if "business_name" in (proposed_by_type or {}):
        candidate = (proposed_by_type["business_name"].get(name_field, "") or "").strip()
        if candidate:
            return candidate
    return (source_fields.get(name_field, "") or "").strip()
