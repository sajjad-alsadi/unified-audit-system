from pathlib import Path
import base64
import binascii
from datetime import date
import ipaddress
import os

BASE_DIR = Path(__file__).resolve().parent.parent
PDF_FONTS_DIR = BASE_DIR / "deploy" / "fonts"
PDF_ASSETS_DIR = BASE_DIR / "deploy" / "pdf_assets"


def env_bool(name: str, default: str = "0") -> bool:
    return os.environ.get(name, default).strip().lower() in ("1", "true", "yes")


def load_field_encryption_key() -> bytes:
    """مفتاح مضبوط يجب أن يصح دائماً (م-07): القيمة المعطوبة لا تُستبدل بالأصفار حتى في التطوير.

    مفتاح الأصفار مسموح فقط في وضع التطوير وحين لا يُضبط المفتاح أصلاً.
    """
    raw = os.environ.get("FIELD_ENCRYPTION_KEY", "")
    if raw:
        try:
            key = base64.b64decode(raw, validate=True)
        except (binascii.Error, ValueError) as exc:
            raise RuntimeError("FIELD_ENCRYPTION_KEY must be base64 of 32 bytes") from exc
        if len(key) != 32:
            raise RuntimeError("FIELD_ENCRYPTION_KEY must be base64 of 32 bytes")
        return key
    if not env_bool("DEBUG"):
        raise RuntimeError("FIELD_ENCRYPTION_KEY must be base64 of 32 bytes in production")
    return b"\x00" * 32


def load_previous_field_keys() -> dict:
    ring = {}
    for item in filter(None, (part.strip() for part in os.environ.get("FIELD_ENCRYPTION_PREVIOUS_KEYS", "").split(","))):
        key_id, _, raw = item.partition(":")
        try:
            key = base64.b64decode(raw, validate=True)
            ring[int(key_id)] = key
        except (binascii.Error, ValueError) as exc:
            raise RuntimeError("FIELD_ENCRYPTION_PREVIOUS_KEYS must be id:base64 pairs") from exc
        if len(key) != 32 or not 1 <= int(key_id) <= 255:
            raise RuntimeError("FIELD_ENCRYPTION_PREVIOUS_KEYS must be id:base64 pairs of 32-byte keys")
    return ring


def load_trusted_proxies() -> tuple:
    raw = os.environ.get("TRUSTED_PROXIES", "")
    networks = []
    for part in raw.split(","):
        part = part.strip()
        if not part:
            continue
        try:
            networks.append(ipaddress.ip_network(part, strict=False))
        except ValueError as exc:
            raise RuntimeError(f"TRUSTED_PROXIES contains invalid value: {part}") from exc
    return tuple(networks)


def load_correspondence_uploads_until():
    """آخر يوم لرفع ملفات سجل البريد قبل فحص البرمجيات الخبيثة (docs/specs/correspondence.md §9).

    None = الرفع موقوف: هكذا الإنتاج حتى يُضبط التاريخ، والتطوير بلا حد. القيمة المعطوبة ترفض الإقلاع.
    """
    raw = os.environ.get("CORRESPONDENCE_UPLOADS_UNTIL", "").strip()
    if not raw:
        return date.max if env_bool("DEBUG") else None
    try:
        until = date.fromisoformat(raw)
        if until.isoformat() != raw:  # fromisoformat يقبل أيضاً 20270622 و2027-W25-2
            raise ValueError(raw)
        return until
    except ValueError as exc:
        raise RuntimeError("CORRESPONDENCE_UPLOADS_UNTIL must be an ISO date (YYYY-MM-DD)") from exc


INSECURE_DEV_SECRET_KEY = "insecure-dev-only-secret-key-change-me"
PRODUCTION_SECRET_KEY_MIN_LENGTH = 32
INSECURE_PRODUCTION_SECRET_KEYS = frozenset(
    {
        INSECURE_DEV_SECRET_KEY,
        "change-me-generate-a-random-value",
        "ci-deploy-check-secret",
        "build-only-key",
        "test",
        "secret",
        "password",
        "changeme",
        "change-me",
    }
)
INSECURE_SECRET_MARKERS = (
    "change-me",
    "generate-a-random",
    "insecure-dev-only",
    "build-only",
    "ci-deploy-check",
)


def _valid_production_secret_key(value):
    if not value or value != value.strip() or len(value) < PRODUCTION_SECRET_KEY_MIN_LENGTH:
        return False
    normalized = value.lower()
    if normalized in INSECURE_PRODUCTION_SECRET_KEYS:
        return False
    if any(marker in normalized for marker in INSECURE_SECRET_MARKERS):
        return False
    return len(set(value)) >= 8


SECRET_KEY = os.environ.get("SECRET_KEY", INSECURE_DEV_SECRET_KEY)
DEBUG = env_bool("DEBUG")
if not DEBUG and not _valid_production_secret_key(SECRET_KEY):
    raise RuntimeError(
        "SECRET_KEY must be a unique random value of at least 32 characters in production (PRD A6/B12)"
    )
ALLOWED_HOSTS = [h.strip() for h in os.environ.get("ALLOWED_HOSTS", "localhost,127.0.0.1").split(",") if h.strip()]
TRUSTED_PROXIES = load_trusted_proxies()

INSTALLED_APPS = [
    "django.contrib.admin",
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.messages",
    "django.contrib.staticfiles",
    "apps.core",
    "apps.auditlog",
    "apps.accounts",
    "apps.universe",
    "apps.planning",
    "apps.engagements",
    "apps.tasks",
    "apps.workpapers",
    "apps.findings",
    "apps.responses",
    "apps.notifications",
    "apps.reports",
    "apps.periodic_review",
    "apps.settings_i18n",
    "apps.ops",
    "apps.retention",
    "apps.rcm",
    "apps.sampling",
    "apps.txn_analysis",
    "apps.correspondence",
]

MIDDLEWARE = [
    "django.middleware.security.SecurityMiddleware",
    "whitenoise.middleware.WhiteNoiseMiddleware",
    "apps.accounts.middleware.NoStoreMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "apps.accounts.middleware.LocaleResetMiddleware",
    "django.middleware.locale.LocaleMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "django.contrib.messages.middleware.MessageMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
    "apps.accounts.middleware.ContentSecurityPolicyMiddleware",
    "apps.accounts.middleware.SessionPolicyMiddleware",
    "apps.core.editor.EditorRedirectMiddleware",
]

ROOT_URLCONF = "config.urls"

TEMPLATES = [
    {
        "BACKEND": "django.template.backends.django.DjangoTemplates",
        "DIRS": [BASE_DIR / "templates", BASE_DIR / "templates_pdf"],
        "APP_DIRS": True,
        "OPTIONS": {
            "context_processors": [
                "django.template.context_processors.debug",
                "django.template.context_processors.request",
                "django.template.context_processors.i18n",
                "django.contrib.auth.context_processors.auth",
                "django.contrib.messages.context_processors.messages",
                "apps.notifications.context_processors.unread_notifications",
                "apps.core.context_processors.app_version",
                "apps.core.context_processors.navigation",
                "apps.accounts.context_processors.password_expiry",
                "apps.accounts.context_processors.session_policy",
            ],
        },
    },
]

WSGI_APPLICATION = "config.wsgi.application"

if os.environ.get("POSTGRES_HOST"):
    DATABASES = {
        "default": {
            "ENGINE": "django.db.backends.postgresql",
            "NAME": os.environ.get("POSTGRES_DB", "audit_system"),
            "USER": os.environ.get("POSTGRES_USER", "audit_app"),
            "PASSWORD": os.environ.get("POSTGRES_PASSWORD", ""),
            "HOST": os.environ.get("POSTGRES_HOST", "db"),
            "PORT": os.environ.get("POSTGRES_PORT", "5432"),
            "CONN_MAX_AGE": 60,
        }
    }
elif DEBUG or env_bool("ALLOW_SQLITE"):
    DATABASES = {
        "default": {
            "ENGINE": "django.db.backends.sqlite3",
            "NAME": BASE_DIR / "db.sqlite3",
        }
    }
else:
    # خارج التطوير بلا POSTGRES_HOST ولا موافقة صريحة ALLOW_SQLITE=1: لا قاعدة بيانات أصلاً (م-07).
    # المحرك الوهمي يرفض أي استعلام فيفشل التطبيق مغلقاً بدل الرجوع الصامت إلى SQLite بلا حماية سجل التدقيق،
    # وتبقى الأوامر التي لا تمس القاعدة (مثل collectstatic عند بناء الصورة) تعمل.
    DATABASES = {"default": {"ENGINE": "django.db.backends.dummy"}}

AUTH_USER_MODEL = "accounts.User"

AUTHENTICATION_BACKENDS = ["django.contrib.auth.backends.ModelBackend"]

LOGIN_URL = "accounts:login"
LOGIN_REDIRECT_URL = "core:dashboard"
LOGOUT_REDIRECT_URL = "accounts:login"

AUTH_PASSWORD_VALIDATORS = [
    {"NAME": "apps.accounts.password_validation.MinimumLengthValidator", "OPTIONS": {"min_length": 12}},
    {
        "NAME": "django.contrib.auth.password_validation.UserAttributeSimilarityValidator",
        # نموذج المستخدم يحفظ الاسم في full_name لا first_name/last_name (ن-10)
        "OPTIONS": {"user_attributes": ("username", "full_name", "email")},
    },
    {"NAME": "apps.accounts.password_validation.CharacterClassValidator"},
    {"NAME": "apps.accounts.password_validation.PasswordHistoryValidator"},
]

PASSWORD_HASHERS = [
    "django.contrib.auth.hashers.Argon2PasswordHasher",
    "django.contrib.auth.hashers.PBKDF2PasswordHasher",
    "django.contrib.auth.hashers.PBKDF2SHA1PasswordHasher",
]

LANGUAGE_CODE = "ar"
LANGUAGES = [("ar", "العربية"), ("en", "English")]
LOCALE_PATHS = [BASE_DIR / "locale"]
FORMAT_MODULE_PATH = "config.formats"  # صيغ إدخال التاريخ المغلقة (yyyy/mm/dd وISO) — انظر config/formats
DATE_INPUT_FORMATS = ["%Y/%m/%d", "%Y-%m-%d"]  # احتياط بلا لغة مفعّلة؛ صيغ اللغتين في config/formats (تتغلب على الإعدادات)

TIME_ZONE = "Asia/Baghdad"
USE_I18N = True
USE_TZ = True

STATIC_URL = "static/"
STATIC_ROOT = BASE_DIR / "staticfiles"
STATICFILES_DIRS = [BASE_DIR / "static"]
MEDIA_URL = "/media/"
MEDIA_ROOT = BASE_DIR / "media"
# الأدلة المرفوعة لا تُقرأ لغير مالك العملية ومجموعته (ن-44)؛ الافتراضي يتبع umask فيخرج غالباً 0644
FILE_UPLOAD_PERMISSIONS = 0o640
FILE_UPLOAD_DIRECTORY_PERMISSIONS = 0o750
STORAGES = {
    "default": {"BACKEND": "django.core.files.storage.FileSystemStorage"},
    "staticfiles": {
        "BACKEND": (
            "whitenoise.storage.CompressedManifestStaticFilesStorage"
            if not DEBUG
            else "django.contrib.staticfiles.storage.StaticFilesStorage"
        )
    },
}

DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"

SESSION_ENGINE = "django.contrib.sessions.backends.db"
SESSION_COOKIE_NAME = "uas_session"
SESSION_COOKIE_HTTPONLY = True
SESSION_COOKIE_SAMESITE = "Lax"
SESSION_COOKIE_SECURE = not DEBUG
SESSION_SAVE_EVERY_REQUEST = True
SESSION_EXPIRE_AT_BROWSER_CLOSE = True

CSRF_COOKIE_SECURE = not DEBUG
CSRF_COOKIE_SAMESITE = "Lax"
SECURE_CONTENT_TYPE_NOSNIFF = True
SECURE_REFERRER_POLICY = "same-origin"
X_FRAME_OPTIONS = "DENY"
# م-08: hash السكربت المضمّن الوحيد (تهيئة السمة في templates/base.html وtemplates/base_auth.html) ونمط مؤشر htmx
# المضمّن؛ تغيير أيٍّ منهما يلزمه تحديث القيمة هنا (يحرسه tests/test_review_rest_identity_csp.py).
CSP_SCRIPT_HASHES = ("sha256-xCr3vtMk+5qQ+fKihGW8PI4VuvN8z3EUUTl2pfXiIWA=",)
CSP_STYLE_HASHES = ("sha256-pgn1TCGZX6O77zDvy0oTODMOxemn0oj0LeCnQTRj7Kg=",)

if not DEBUG:
    SECURE_SSL_REDIRECT = env_bool("SECURE_SSL_REDIRECT", "1")
    SECURE_HSTS_SECONDS = 31536000
    SECURE_HSTS_INCLUDE_SUBDOMAINS = True
    SECURE_HSTS_PRELOAD = True
    SECURE_PROXY_SSL_HEADER = ("HTTP_X_FORWARDED_PROTO", "https")
    SESSION_COOKIE_SECURE = True
    CSRF_COOKIE_SECURE = True

IDLE_SESSION_MINUTES = 15
SESSION_LAST_SEEN_WRITE_SECONDS = 60
# مدة مطلقة للجلسة مهما استمر النشاط (ن-10)؛ بعدها يلزم الدخول من جديد بكلمة المرور والمصادقة الثنائية
ABSOLUTE_SESSION_HOURS = int(os.environ.get("ABSOLUTE_SESSION_HOURS", "10"))
LOCKOUT_ATTEMPTS = 3
LOCKOUT_MINUTES = 30
TOTP_MAX_ATTEMPTS = 3
TOTP_BLOCK_MINUTES = 15
RECOVERY_MAX_ATTEMPTS = 3
RECOVERY_BLOCK_MINUTES = 15
RECOVERY_CODES_COUNT = 8
PASSWORD_HISTORY_DEPTH = 4
PASSWORD_EXPIRY_DAYS = 90
PASSWORD_RESET_TOKEN_MINUTES = 15
PASSWORD_RESET_MAX_PER_HOUR = 3
LOGIN_IP_MAX_FAILURES = int(os.environ.get("LOGIN_IP_MAX_FAILURES", "20"))
LOGIN_IP_WINDOW_MINUTES = int(os.environ.get("LOGIN_IP_WINDOW_MINUTES", "15"))
CORRESPONDENCE_UPLOADS_UNTIL = load_correspondence_uploads_until()
POLICY_NOTICE_VERSION = "1.0"
APP_VERSION = "0.28.0"

FIELD_ENCRYPTION_KEY_BYTES = load_field_encryption_key()
# معرّف المفتاح الحالي يُكتب في كل كتلة مشفّرة (ن-06)؛ عند التدوير تُرفع القيمة ويُنقل المفتاح السابق
# إلى FIELD_ENCRYPTION_PREVIOUS_KEYS بصيغة "id:base64,id:base64" فتبقى الكتل القديمة مقروءة.
FIELD_ENCRYPTION_KEY_ID = int(os.environ.get("FIELD_ENCRYPTION_KEY_ID", "1"))
if not 1 <= FIELD_ENCRYPTION_KEY_ID <= 255:
    raise RuntimeError("FIELD_ENCRYPTION_KEY_ID must be between 1 and 255")
FIELD_ENCRYPTION_KEYRING = load_previous_field_keys()
FIELD_ENCRYPTION_KEYRING[FIELD_ENCRYPTION_KEY_ID] = FIELD_ENCRYPTION_KEY_BYTES

DEFAULT_FROM_EMAIL = os.environ.get("DEFAULT_FROM_EMAIL", "audit-system@alsaqi.iq")
NOTIFICATIONS_BASE_URL = os.environ.get("NOTIFICATIONS_BASE_URL", "")
SMTP_HOST = os.environ.get("SMTP_HOST", "").strip()
if not DEBUG and not SMTP_HOST:
    raise RuntimeError("SMTP_HOST must be configured with TLS in production")
if SMTP_HOST and not DEBUG and not env_bool("SMTP_TLS", "1"):
    raise RuntimeError("SMTP_TLS must be enabled in production")
if SMTP_HOST:
    EMAIL_BACKEND = "django.core.mail.backends.smtp.EmailBackend"
    EMAIL_HOST = SMTP_HOST
    EMAIL_PORT = int(os.environ.get("SMTP_PORT", "25"))
    EMAIL_HOST_USER = os.environ.get("SMTP_USER", "")
    EMAIL_HOST_PASSWORD = os.environ.get("SMTP_PASSWORD", "")
    EMAIL_USE_TLS = env_bool("SMTP_TLS", "1")
else:
    EMAIL_BACKEND = "django.core.mail.backends.console.EmailBackend"

LOGGING = {
    "version": 1,
    "disable_existing_loggers": False,
    "formatters": {
        "standard": {"format": "[{asctime}] {levelname} {name} {message}", "style": "{"},
    },
    "handlers": {
        "console": {"class": "logging.StreamHandler", "formatter": "standard"},
    },
    "root": {"handlers": ["console"], "level": os.environ.get("LOG_LEVEL", "INFO")},
}
