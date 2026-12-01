"""Annual company filing — fee config, due-date logic, and Supabase helpers."""

from __future__ import annotations

from datetime import date, datetime, timedelta
from datetime import timezone as dt_timezone

from django.utils import timezone

ANNUAL_FILING_FEE_SETTING_KEY = "annual_filing_fee"
ANNUAL_FILING_REMINDER_LAST_RUN_KEY = "annual_filing_reminder_last_run"
ANNUAL_FILING_DEADLINE_VALUE_KEY = "annual_filing_deadline_value"
ANNUAL_FILING_DEADLINE_UNIT_KEY = "annual_filing_deadline_unit"
DEFAULT_ANNUAL_FILING_FEE = 100.0
REMINDER_DAYS_BEFORE = 30

# The filing cycle length is admin-configurable (Admin > System Settings):
# every company's next filing/renewal deadline is `deadline_value` units
# (minutes / hours / days / years) after its previous anchor, instead of a
# hardcoded calendar year. Defaults preserve the original "1 year" behaviour
# exactly.
FILING_DEADLINE_UNITS = ("minutes", "hours", "days", "years")
DEFAULT_ANNUAL_FILING_DEADLINE_VALUE = 1
DEFAULT_ANNUAL_FILING_DEADLINE_UNIT = "years"


def annual_filing_fee_setting_key() -> str:
    return ANNUAL_FILING_FEE_SETTING_KEY


def annual_filing_deadline_setting_keys() -> list[str]:
    return [ANNUAL_FILING_DEADLINE_VALUE_KEY, ANNUAL_FILING_DEADLINE_UNIT_KEY]


def load_annual_filing_deadline(supabase) -> tuple[int, str]:
    """Return (value, unit) for the configurable filing/renewal deadline."""
    value = DEFAULT_ANNUAL_FILING_DEADLINE_VALUE
    unit = DEFAULT_ANNUAL_FILING_DEADLINE_UNIT
    if not supabase:
        return value, unit
    try:
        response = (
            supabase.table("portal_system_settings")
            .select("setting_key,setting_value")
            .in_("setting_key", annual_filing_deadline_setting_keys())
            .execute()
        )
        for row in response.data or []:
            key = (row.get("setting_key") or "").strip()
            raw = row.get("setting_value")
            if key == ANNUAL_FILING_DEADLINE_VALUE_KEY and raw not in (None, ""):
                try:
                    parsed = int(float(raw))
                    if parsed > 0:
                        value = parsed
                except (TypeError, ValueError):
                    pass
            elif key == ANNUAL_FILING_DEADLINE_UNIT_KEY and raw:
                candidate = str(raw).strip().lower()
                if candidate in FILING_DEADLINE_UNITS:
                    unit = candidate
    except Exception:
        pass
    return value, unit


def load_annual_filing_fee(supabase) -> float:
    if not supabase:
        return DEFAULT_ANNUAL_FILING_FEE
    try:
        response = (
            supabase.table("portal_system_settings")
            .select("setting_value")
            .eq("setting_key", ANNUAL_FILING_FEE_SETTING_KEY)
            .limit(1)
            .execute()
        )
        row = (response.data or [None])[0]
        if row and row.get("setting_value") not in (None, ""):
            return round(float(row["setting_value"]), 2)
    except Exception:
        pass
    return DEFAULT_ANNUAL_FILING_FEE


def parse_iso_date(value) -> date | None:
    if not value:
        return None
    raw = str(value).strip()
    if not raw:
        return None
    try:
        cleaned = raw.replace("Z", "+00:00")
        if "T" in cleaned:
            return datetime.fromisoformat(cleaned).date()
        return date.fromisoformat(cleaned[:10])
    except Exception:
        return None


def add_years(d: date, years: int) -> date:
    try:
        return d.replace(year=d.year + years)
    except ValueError:
        return d.replace(month=2, day=28, year=d.year + years)


def parse_iso_datetime(value) -> datetime | None:
    """Like parse_iso_date, but keeps time-of-day precision (aware, UTC).

    Needed once the filing cycle length can be as short as a single hour —
    truncating to a bare date (as parse_iso_date does) would make an
    hours-based deadline meaningless.
    """
    if not value:
        return None
    raw = str(value).strip()
    if not raw:
        return None
    try:
        cleaned = raw.replace("Z", "+00:00")
        parsed = datetime.fromisoformat(cleaned) if "T" in cleaned else datetime.fromisoformat(f"{cleaned[:10]}T00:00:00+00:00")
    except Exception:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=dt_timezone.utc)
    return parsed


def add_interval(moment: datetime, count: int, unit: str) -> datetime:
    """Advance `moment` by `count` of `unit` ("minutes" | "hours" | "days" | "years")."""
    normalized_unit = (unit or DEFAULT_ANNUAL_FILING_DEADLINE_UNIT).strip().lower()
    if normalized_unit == "minutes":
        return moment + timedelta(minutes=count)
    if normalized_unit == "hours":
        return moment + timedelta(hours=count)
    if normalized_unit == "days":
        return moment + timedelta(days=count)
    # years — calendar-aware, same leap-day fallback as add_years()
    try:
        return moment.replace(year=moment.year + count)
    except ValueError:
        return moment.replace(month=2, day=28, year=moment.year + count)


def filing_is_submitted(row: dict | None) -> bool:
    """True once payment has been made for this filing row -- regardless of
    whether Accounts/Approval Agent have signed off yet. Used only to detect
    an existing in-flight submission (so the user can't pay and submit twice
    for the same cycle while one is still under review)."""
    if not row:
        return False
    status = (row.get("payment_status", "") or "").strip().lower()
    return status.startswith("paid")


def filing_is_approved(row: dict | None) -> bool:
    """True only once the Approval Agent has fully approved this filing.

    This is what actually counts a cycle as compliant / not-in-default —
    paying alone (see filing_is_submitted) isn't enough, the same way an
    applicant's payment alone doesn't approve a fresh registration. A
    filing that's merely paid+submitted still shows as due/overdue in
    compute_filing_timeline() until it clears both Accounts Unit (payment
    verification) and the Approval Agent (final decision); the pending
    state itself is surfaced separately by build_company_filing_summary().
    """
    if not row:
        return False
    status = (row.get("filing_status", "") or "").strip().lower()
    return status == "approved"


def filing_status_label(row: dict | None) -> dict:
    """Combined applicant-facing status for a single filing row, same
    state/label shape as _change_detail_status_label() in views.py."""
    if not row:
        return {"state": "unknown", "label": "Unknown"}
    filing_status = (row.get("filing_status") or "submitted").strip().lower()
    accounts_status = (row.get("accounts_status") or "pending").strip().lower()
    if filing_status == "approved":
        return {"state": "approved", "label": "Approved"}
    if filing_status == "rejected":
        return {"state": "rejected", "label": "Rejected"}
    if accounts_status == "rejected":
        return {"state": "rejected", "label": "Payment Rejected"}
    if accounts_status == "pending":
        return {"state": "pending_accounts", "label": "Pending Accounts Verification"}
    return {"state": "pending_approval", "label": "Pending Approval Agent Review"}


def compute_filing_timeline(
    *,
    anchor_iso: str,
    paid_years: set[int],
    deadline_value: int = DEFAULT_ANNUAL_FILING_DEADLINE_VALUE,
    deadline_unit: str = DEFAULT_ANNUAL_FILING_DEADLINE_UNIT,
    today: datetime | date | None = None,
) -> dict:
    """Return due dates, compliance status, and cycles in default.

    Each filing cycle is `deadline_value` `deadline_unit`s long (admin-
    configurable on the System Settings page — hours/days/years). Cycle
    numbering ("filing year" 1, 2, 3…) is unchanged regardless of unit; only
    how much wall-clock time each cycle spans changes.
    """
    if today is None:
        now = timezone.now()
    elif isinstance(today, datetime):
        now = today if today.tzinfo else today.replace(tzinfo=dt_timezone.utc)
    else:
        now = datetime.combine(today, datetime.min.time(), tzinfo=dt_timezone.utc)
    normalized_unit = (deadline_unit or DEFAULT_ANNUAL_FILING_DEADLINE_UNIT).strip().lower()
    cycle_unit_plural = normalized_unit
    cycle_unit_singular = normalized_unit[:-1] if normalized_unit.endswith("s") else normalized_unit

    anchor = parse_iso_datetime(anchor_iso)
    if not anchor:
        return {
            "anchor_date": None,
            "next_due_date": None,
            "next_filing_year": None,
            "days_until_due": None,
            "years_defaulted": 0,
            "status": "unknown",
            "status_label": "Unknown",
            "can_file_now": False,
            "cycle_unit_singular": cycle_unit_singular,
            "cycle_unit_plural": cycle_unit_plural,
        }

    def cycle_boundary(cycle_number: int) -> datetime:
        return add_interval(anchor, cycle_number * deadline_value, deadline_unit)

    years_elapsed = 0
    while cycle_boundary(years_elapsed + 1) <= now:
        years_elapsed += 1

    years_defaulted = sum(1 for y in range(1, years_elapsed + 1) if y not in paid_years)

    if years_defaulted > 0:
        next_filing_year = min(y for y in range(1, years_elapsed + 1) if y not in paid_years)
        next_due = cycle_boundary(next_filing_year)
        status = "overdue"
        status_label = "Overdue"
        can_file_now = True
    elif years_elapsed == 0:
        next_filing_year = 1
        next_due = cycle_boundary(1)
        if next_due <= now:
            status = "due"
            status_label = "Due now"
            can_file_now = True
        else:
            status = "upcoming"
            status_label = "Upcoming"
            can_file_now = False
    else:
        next_filing_year = years_elapsed + 1
        next_due = cycle_boundary(next_filing_year)
        if next_due <= now:
            status = "due"
            status_label = "Due now"
            can_file_now = True
        else:
            status = "current"
            status_label = "Compliant"
            can_file_now = False

    days_until_due = (next_due - now).days if next_due else None
    seconds_until_due = (next_due - now).total_seconds() if next_due else None

    return {
        "anchor_date": anchor.isoformat(),
        "next_due_date": next_due.isoformat() if next_due else None,
        "next_filing_year": next_filing_year,
        "days_until_due": days_until_due,
        "hours_until_due": (seconds_until_due / 3600) if seconds_until_due is not None else None,
        "years_defaulted": years_defaulted,
        "status": status,
        "status_label": status_label,
        "can_file_now": can_file_now,
        "cycle_unit_singular": cycle_unit_singular,
        "cycle_unit_plural": cycle_unit_plural,
        "years_defaulted_unit_label": cycle_unit_singular if years_defaulted == 1 else cycle_unit_plural,
    }


def format_short_date(value) -> str:
    d = parse_iso_date(value)
    if d:
        return d.strftime("%d %b %Y")
    return "-"


def compute_cycle_progress(*, anchor_iso: str, next_due_iso: str | None, today: date | None = None) -> int:
    today = today or timezone.now().date()
    anchor = parse_iso_date(anchor_iso)
    next_due = parse_iso_date(next_due_iso)
    if not anchor or not next_due or next_due <= anchor:
        return 0
    total = (next_due - anchor).days
    if total <= 0:
        return 0
    elapsed = (today - anchor).days
    return max(0, min(100, int((elapsed / total) * 100)))


def human_countdown_label(*, days_until_due: int | None, status: str) -> str:
    if days_until_due is None:
        return "—"
    if days_until_due < 0:
        n = abs(days_until_due)
        return f"{n} day{'s' if n != 1 else ''} overdue"
    if days_until_due == 0:
        return "Due today"
    if status in {"upcoming", "current"}:
        return f"Due in {days_until_due} day{'s' if days_until_due != 1 else ''}"
    return f"{days_until_due} day{'s' if days_until_due != 1 else ''} left"


def build_company_filing_summary(
    *,
    application: dict,
    filings: list[dict],
    fee: float,
    format_datetime,
    deadline_value: int = DEFAULT_ANNUAL_FILING_DEADLINE_VALUE,
    deadline_unit: str = DEFAULT_ANNUAL_FILING_DEADLINE_UNIT,
) -> dict:
    payload = application.get("form_payload", {}) or {}
    anchor_iso = application.get("reviewed_at") or application.get("submitted_at") or ""
    paid_years = {
        int(row["filing_year"])
        for row in filings
        if filing_is_approved(row) and row.get("filing_year") is not None
    }
    timeline = compute_filing_timeline(
        anchor_iso=anchor_iso,
        paid_years=paid_years,
        deadline_value=deadline_value,
        deadline_unit=deadline_unit,
    )
    registration_code = (
        (application.get("business_registration_code", "") or "").strip()
        or (payload.get("business_registration_code", "") or "").strip()
        or "-"
    )
    latest_paid = None
    for row in sorted(filings, key=lambda r: int(r.get("filing_year") or 0), reverse=True):
        if filing_is_approved(row):
            latest_paid = row
            break

    # A filing that's been paid+submitted for the currently-due cycle but
    # hasn't cleared Accounts Unit / Approval Agent yet must not still read
    # as "Overdue" -- the user already acted, they're just waiting on
    # review. paid_years (and therefore the raw timeline status) only
    # reflects fully-approved cycles, so surface the in-review state here
    # and override the timeline's raw status/can_file_now with it.
    next_filing_year = timeline.get("next_filing_year")
    pending_filing = None
    if next_filing_year is not None:
        for row in filings:
            if int(row.get("filing_year") or 0) != next_filing_year:
                continue
            filing_status = (row.get("filing_status") or "").strip().lower()
            if filing_status not in {"approved", "rejected"}:
                pending_filing = row
                break

    days = timeline.get("days_until_due")
    status = timeline.get("status", "")
    countdown_label = human_countdown_label(days_until_due=days, status=status)
    next_due_iso = timeline.get("next_due_date")

    overrides = {}
    if pending_filing:
        pending_status = filing_status_label(pending_filing)
        overrides = {
            "status": pending_status["state"],
            "status_label": pending_status["label"],
            "can_file_now": False,
            "pending_filing": True,
            "pending_filing_submitted_at": format_datetime(pending_filing.get("submitted_at")),
            "pending_filing_accounts_status": (pending_filing.get("accounts_status") or "pending").strip().lower(),
        }
        countdown_label = pending_status["label"]

    return {
        "application_id": str(application.get("id") or ""),
        "company_name": application.get("company_name", "-"),
        "business_type": (
            (application.get("business_type") or "").strip()
            or (payload.get("business_type") or "").strip()
            or "Business"
        ),
        "registration_code": registration_code,
        "applicant_email": (application.get("applicant_email", "") or "").strip().lower(),
        "approved_at": format_datetime(application.get("reviewed_at")),
        "approved_at_short": format_short_date(application.get("reviewed_at")),
        "anchor_iso": anchor_iso,
        "filing_fee": fee,
        "filing_fee_display": f"GHS {fee:,.2f}",
        "latest_paid_year": latest_paid.get("filing_year") if latest_paid else None,
        "latest_paid_at": format_datetime(latest_paid.get("paid_at")) if latest_paid else "-",
        "filings": filings,
        "pending_filing": False,
        **timeline,
        "next_due_display": format_short_date(next_due_iso),
        "countdown_label": countdown_label,
        "cycle_progress_percent": compute_cycle_progress(anchor_iso=anchor_iso, next_due_iso=next_due_iso),
        "days_abs": abs(days) if days is not None else 0,
        **overrides,
    }


def load_filings_for_applications(supabase, application_ids: list[str]) -> dict[str, list[dict]]:
    if not supabase or not application_ids:
        return {}
    ids = [str(i).strip() for i in application_ids if str(i).strip()]
    if not ids:
        return {}
    try:
        response = (
            supabase.table("annual_filings")
            .select("*")
            .in_("application_id", ids)
            .order("filing_year", desc=False)
            .execute()
        )
    except Exception:
        return {}
    grouped: dict[str, list[dict]] = {}
    for row in response.data or []:
        key = str(row.get("application_id") or "")
        grouped.setdefault(key, []).append(row)
    return grouped


def reminder_is_due(timeline: dict) -> bool:
    days = timeline.get("days_until_due")
    if days is None:
        return False
    return 0 < days <= REMINDER_DAYS_BEFORE and timeline.get("status") in {"upcoming", "current", "due"}


def reminder_already_sent(supabase, application_id: str, due_date: str) -> bool:
    if not supabase or not application_id or not due_date:
        return False
    try:
        response = (
            supabase.table("annual_filing_reminders")
            .select("id")
            .eq("application_id", application_id)
            .eq("due_date", due_date)
            .limit(1)
            .execute()
        )
        return bool(response.data)
    except Exception:
        return False


def record_reminder_sent(supabase, *, application_id: str, applicant_email: str, company_name: str, due_date: str):
    if not supabase:
        return
    now_iso = timezone.now().isoformat()
    try:
        supabase.table("annual_filing_reminders").upsert(
            {
                "application_id": application_id,
                "applicant_email": applicant_email,
                "company_name": company_name,
                "due_date": due_date,
                "sent_at": now_iso,
            },
            on_conflict="application_id,due_date",
        ).execute()
    except Exception:
        pass


def expiry_notice_is_due(timeline: dict) -> bool:
    """True once a company's filing cycle has actually reached its deadline.

    Distinct from reminder_is_due(), which fires *before* the due date —
    this fires once the company is at/past it ("due" or "overdue"), which is
    when we tell them their registration is expiring/has expired.
    """
    return timeline.get("status") in {"due", "overdue"}


def expiry_notice_already_sent(supabase, application_id: str, due_date: str) -> bool:
    if not supabase or not application_id or not due_date:
        return False
    try:
        response = (
            supabase.table("annual_filing_expiry_notices")
            .select("id")
            .eq("application_id", application_id)
            .eq("due_date", due_date)
            .limit(1)
            .execute()
        )
        return bool(response.data)
    except Exception:
        return False


def record_expiry_notice_sent(supabase, *, application_id: str, applicant_email: str, company_name: str, due_date: str):
    if not supabase:
        return
    now_iso = timezone.now().isoformat()
    try:
        supabase.table("annual_filing_expiry_notices").upsert(
            {
                "application_id": application_id,
                "applicant_email": applicant_email,
                "company_name": company_name,
                "due_date": due_date,
                "sent_at": now_iso,
            },
            on_conflict="application_id,due_date",
        ).execute()
    except Exception:
        pass


def should_run_reminder_batch(supabase) -> bool:
    if not supabase:
        return False
    try:
        response = (
            supabase.table("portal_system_settings")
            .select("setting_value")
            .eq("setting_key", ANNUAL_FILING_REMINDER_LAST_RUN_KEY)
            .limit(1)
            .execute()
        )
        row = (response.data or [None])[0]
        if not row or not row.get("setting_value"):
            return True
        last = datetime.fromisoformat(str(row["setting_value"]).replace("Z", "+00:00"))
        if last.tzinfo is not None:
            last = last.replace(tzinfo=None)
        return datetime.now() - last >= timedelta(hours=12)
    except Exception:
        return True


def mark_reminder_batch_run(supabase):
    if not supabase:
        return
    try:
        supabase.table("portal_system_settings").upsert(
            {
                "setting_key": ANNUAL_FILING_REMINDER_LAST_RUN_KEY,
                "setting_value": timezone.now().isoformat(),
                "updated_at": timezone.now().isoformat(),
            },
            on_conflict="setting_key",
        ).execute()
    except Exception:
        pass
