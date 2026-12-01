"""Canonical business types and registration-fee setting keys."""

BUSINESS_TYPES = (
    "Sole Proprietorship",
    "Partnership",
    "Company Limited by Guarantee",
    "Company by Limited Shares",
)

# URL/form field slug for each business type (no spaces).
BUSINESS_TYPE_SLUGS = {
    "Sole Proprietorship": "sole_proprietorship",
    "Partnership": "partnership",
    "Company Limited by Guarantee": "company_limited_by_guarantee",
    "Company by Limited Shares": "company_by_limited_shares",
}

_SLUG_TO_BUSINESS_TYPE = {slug: label for label, slug in BUSINESS_TYPE_SLUGS.items()}

_GLOBAL_FEE_SETTING_KEY = "registration_fee"


def business_type_setting_key(business_type: str) -> str:
    slug = BUSINESS_TYPE_SLUGS.get((business_type or "").strip())
    if slug:
        return f"registration_fee_{slug}"
    return _GLOBAL_FEE_SETTING_KEY


def all_fee_setting_keys() -> list[str]:
    keys = [business_type_setting_key(bt) for bt in BUSINESS_TYPES]
    keys.append(_GLOBAL_FEE_SETTING_KEY)
    return keys


def business_type_from_slug(slug: str) -> str | None:
    return _SLUG_TO_BUSINESS_TYPE.get((slug or "").strip())
