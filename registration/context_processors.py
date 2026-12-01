from .supabase_client import get_service_supabase_client


def portal_branding(request):
    """Sidebar brand: the signed-in user's registered company name (cached in the
    session so it isn't re-queried each request), with sensible role fallbacks."""
    default_brand = "BizRegister"
    user = getattr(request, "user", None)
    if not user or not user.is_authenticated:
        return {"sidebar_brand": default_brand}

    session = request.session
    if session.get("is_portal_admin"):
        return {"sidebar_brand": ""}
    if session.get("is_accounts_unit"):
        return {"sidebar_brand": "Accounts Unit"}
    if session.get("is_it_unit"):
        return {"sidebar_brand": "IT Console"}

    cached = (session.get("sidebar_company_name") or "").strip()
    if cached:
        return {"sidebar_brand": cached}

    user_email = (user.email or user.username or "").strip().lower()
    company_name = ""
    supabase = get_service_supabase_client()
    if supabase and user_email:
        try:
            resp = (
                supabase.table("company_applications")
                .select("company_name,submitted_at")
                .eq("applicant_email", user_email)
                .order("submitted_at", desc=True)
                .limit(1)
                .execute()
            )
            row = (resp.data or [None])[0] or {}
            company_name = (row.get("company_name") or "").strip()
        except Exception:
            company_name = ""

    if company_name:
        session["sidebar_company_name"] = company_name
        session.modified = True
        return {"sidebar_brand": company_name}

    fallback = (getattr(user, "first_name", "") or "").strip()
    return {"sidebar_brand": fallback or default_brand}


def user_unread_badges(request):
    default_payload = {"unread_notifications_count": 0, "unread_chat_count": 0}
    if not getattr(request, "user", None) or not request.user.is_authenticated:
        return default_payload
    if request.session.get("is_portal_admin"):
        return default_payload

    user_email = (request.user.email or request.user.username or "").strip().lower()
    if not user_email:
        return default_payload

    supabase = get_service_supabase_client()
    if not supabase:
        return default_payload

    try:
        notifications_resp = (
            supabase.table("portal_notifications")
            .select("id")
            .eq("recipient_email", user_email)
            .eq("is_read", False)
            .limit(1000)
            .execute()
        )
        unread_notifications_count = len(notifications_resp.data or [])
    except Exception:
        unread_notifications_count = 0

    try:
        chat_resp = (
            supabase.table("portal_application_messages")
            .select("id")
            .eq("applicant_email", user_email)
            .eq("sender_role", "admin")
            .eq("is_read_by_user", False)
            .limit(1000)
            .execute()
        )
        unread_chat_count = len(chat_resp.data or [])
    except Exception:
        unread_chat_count = 0

    return {
        "unread_notifications_count": unread_notifications_count,
        "unread_chat_count": unread_chat_count,
    }
