import os
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent


def _clean_env(value: str) -> str:
    cleaned = (value or "").strip()
    if len(cleaned) >= 2 and ((cleaned[0] == '"' and cleaned[-1] == '"') or (cleaned[0] == "'" and cleaned[-1] == "'")):
        cleaned = cleaned[1:-1].strip()
    return cleaned

env_file = BASE_DIR / ".env"
if env_file.exists():
    for line in env_file.read_text(encoding="utf-8").splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith("#") or "=" not in stripped:
            continue 
        key, value = stripped.split("=", 1)
        os.environ.setdefault(key.strip(), _clean_env(value))

SECRET_KEY = _clean_env(os.getenv("DJANGO_SECRET_KEY", "dev-only-change-me"))
DEBUG = os.getenv("DJANGO_DEBUG", "True").lower() == "true"


def _parse_allowed_hosts(value: str) -> list[str]:
    cleaned = _clean_env(value)
    if not cleaned:
        return ["localhost", "127.0.0.1", ".sslip.io"]
    hosts = [_clean_env(host) for host in cleaned.split(",")]
    return [host for host in hosts if host]


ALLOWED_HOSTS = _parse_allowed_hosts(os.getenv("DJANGO_ALLOWED_HOSTS", "localhost,127.0.0.1,.sslip.io"))
for required_host in ("localhost", "127.0.0.1", ".sslip.io"):
    if required_host not in ALLOWED_HOSTS:
        ALLOWED_HOSTS.append(required_host)

INSTALLED_APPS = [
    "django.contrib.admin",
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.messages",
    "django.contrib.staticfiles",
    "registration",
    "chatbot.apps.ChatbotConfig",
]

MIDDLEWARE = [
    "django.middleware.security.SecurityMiddleware",
    "whitenoise.middleware.WhiteNoiseMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "django.contrib.messages.middleware.MessageMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
]

ROOT_URLCONF = "portal.urls"

TEMPLATES = [
    {
        "BACKEND": "django.template.backends.django.DjangoTemplates",
        "DIRS": [BASE_DIR / "templates"],
        "APP_DIRS": True,
        "OPTIONS": {
            "context_processors": [
                "django.template.context_processors.debug",
                "django.template.context_processors.request",
                "django.contrib.auth.context_processors.auth",
                "django.contrib.messages.context_processors.messages",
                "registration.context_processors.user_unread_badges",
                "registration.context_processors.portal_branding",
            ],
        },
    },
]

WSGI_APPLICATION = "portal.wsgi.application"

DATABASES = {
    "default": {
        "ENGINE": "django.db.backends.sqlite3",
        "NAME": BASE_DIR / "db.sqlite3",
    }
}

LANGUAGE_CODE = "en-us"
TIME_ZONE = "UTC"
USE_I18N = True
USE_TZ = True

STATIC_URL = "/static/"
STATICFILES_DIRS = [BASE_DIR / "static"]
STATIC_ROOT = BASE_DIR / "staticfiles"
STATICFILES_STORAGE = "whitenoise.storage.CompressedManifestStaticFilesStorage"

DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"

# Supabase — set SUPABASE_* in .env (see .env.example). Env values override defaults below.
_DEFAULT_SUPABASE_URL = "https://wqrdtrdecujklmkfvfbm.supabase.co"
_DEFAULT_SUPABASE_ANON_KEY = (
    "eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9"
    ".eyJpc3MiOiJzdXBhYmFzZSIsInJlZiI6IndxcmR0cmRlY3Vqa2xta2Z2ZmJtIiwicm9sZSI6ImFub24iLCJpYXQiOjE3NzYzMzE3NTksImV4cCI6MjA5MTkwNzc1OX0"
    ".SLZOmTQ5hN3CXB3IdhvRcaPcH_40jJLVewLfcceYMFQ"
)
_DEFAULT_SUPABASE_SERVICE_ROLE_KEY = (
    "eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9"
    ".eyJpc3MiOiJzdXBhYmFzZSIsInJlZiI6IndxcmR0cmRlY3Vqa2xta2Z2ZmJtIiwicm9sZSI6InNlcnZpY2Vfcm9sZSIsImlhdCI6MTc3NjMzMTc1OSwiZXhwIjoyMDkxOTA3NzU5fQ"
    ".J7QjY-rBV_AtZL2_KQ3B-jRz7BjfSkeDHnT36xpazpo"
)
# Supabase — env values override portal/settings.py defaults when set.
SUPABASE_URL = _clean_env(os.getenv("SUPABASE_URL", "")) or _DEFAULT_SUPABASE_URL
SUPABASE_ANON_KEY = _clean_env(os.getenv("SUPABASE_ANON_KEY", "")) or _DEFAULT_SUPABASE_ANON_KEY
SUPABASE_SERVICE_ROLE_KEY = _clean_env(os.getenv("SUPABASE_SERVICE_ROLE_KEY", "")) or _DEFAULT_SUPABASE_SERVICE_ROLE_KEY

# Resend email settings
RESEND_API_KEY = _clean_env(os.getenv("RESEND_API_KEY", ""))
RESEND_FROM_EMAIL = _clean_env(os.getenv("RESEND_FROM_EMAIL", "support@academicdigital.space"))

# SMTP settings (Resend SMTP compatible)
# Host: smtp.resend.com
# Port: 465 (SSL) or 587 (TLS)
EMAIL_USE_SMTP = _clean_env(os.getenv("EMAIL_USE_SMTP", "False")).lower() == "true"
EMAIL_BACKEND = _clean_env(
    os.getenv(
        "EMAIL_BACKEND",
        "django.core.mail.backends.smtp.EmailBackend" if EMAIL_USE_SMTP else "django.core.mail.backends.console.EmailBackend",
    )
)
EMAIL_HOST = _clean_env(os.getenv("EMAIL_HOST", "smtp.resend.com"))
EMAIL_PORT = int(_clean_env(os.getenv("EMAIL_PORT", "465")) or "465")
EMAIL_HOST_USER = _clean_env(os.getenv("EMAIL_HOST_USER", "resend"))
EMAIL_HOST_PASSWORD = _clean_env(os.getenv("EMAIL_HOST_PASSWORD", RESEND_API_KEY))
EMAIL_USE_SSL = _clean_env(os.getenv("EMAIL_USE_SSL", "True")).lower() == "true"
EMAIL_USE_TLS = _clean_env(os.getenv("EMAIL_USE_TLS", "False")).lower() == "true"
DEFAULT_FROM_EMAIL = _clean_env(os.getenv("DEFAULT_FROM_EMAIL", RESEND_FROM_EMAIL))

# Paystack settings — env values override the defaults below when set.
_DEFAULT_PAYSTACK_SECRET_KEY = "sk_test_185fc53d96addab7232060c86f4221918ab59d1c"
_DEFAULT_PAYSTACK_PUBLIC_KEY = "pk_test_af37d26c0fa360522c4e66495f3877e498c18850"
PAYSTACK_SECRET_KEY = _clean_env(os.getenv("PAYSTACK_SECRET_KEY", "")) or _DEFAULT_PAYSTACK_SECRET_KEY
PAYSTACK_PUBLIC_KEY = _clean_env(os.getenv("PAYSTACK_PUBLIC_KEY", "")) or _DEFAULT_PAYSTACK_PUBLIC_KEY

# Gemini / AI assistant (embeddings + generation fallback)
GOOGLE_API_KEY = _clean_env(os.getenv("GOOGLE_API_KEY", ""))
GEMINI_GEN_MODEL = _clean_env(os.getenv("GEMINI_GEN_MODEL", "gemini-2.5-flash"))
GEMINI_EMBED_MODEL = _clean_env(os.getenv("GEMINI_EMBED_MODEL", "gemini-embedding-001"))
GEMINI_EMBED_DIM = int(_clean_env(os.getenv("GEMINI_EMBED_DIM", "768")) or "768")

# GroqCloud — primary generation engine (faster, smarter reasoning)
GROQ_API_KEY = _clean_env(os.getenv("GROQ_API_KEY", ""))
GROQ_GEN_MODEL = _clean_env(os.getenv("GROQ_GEN_MODEL", "openai/gpt-oss-120b"))
GROQ_GEN_MODEL_FALLBACK = _clean_env(os.getenv("GROQ_GEN_MODEL_FALLBACK", "llama-3.3-70b-versatile"))
