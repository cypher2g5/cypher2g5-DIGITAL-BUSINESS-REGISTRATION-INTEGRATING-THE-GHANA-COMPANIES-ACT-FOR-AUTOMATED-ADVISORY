import logging
from urllib.parse import urlparse

from django.conf import settings
from supabase import Client, create_client

logger = logging.getLogger(__name__)


def _normalized_supabase_url(raw: str) -> str | None:
    """Return a trimmed URL or None if it cannot be used for an HTTP client."""
    url = (raw or "").strip()
    if not url:
        return None
    try:
        parsed = urlparse(url)
    except Exception:
        logger.warning("SUPABASE_URL could not be parsed")
        return None
    if parsed.scheme not in ("http", "https") or not parsed.netloc:
        logger.warning("SUPABASE_URL must be a full URL with scheme and host (e.g. https://xxxx.supabase.co)")
        return None
    return url


def get_public_supabase_client() -> Client | None:
    """Client for browser-safe operations (anon key)."""
    url = _normalized_supabase_url(getattr(settings, "SUPABASE_URL", ""))
    anon_key = (getattr(settings, "SUPABASE_ANON_KEY", "") or "").strip()
    if not url or not anon_key:
        return None
    return create_client(url, anon_key)


def get_service_supabase_client() -> Client | None:
    """Server-only client for privileged operations (service role key).
    Never expose this key in templates or frontend JavaScript.
    """
    url = _normalized_supabase_url(getattr(settings, "SUPABASE_URL", ""))
    service_key = (getattr(settings, "SUPABASE_SERVICE_ROLE_KEY", "") or "").strip()
    if not url or not service_key:
        return None
    return create_client(url, service_key)
