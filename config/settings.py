"""
Django settings for Nexivo — production-grade event booking platform.
All configuration is driven by environment variables via python-decouple.
The same codebase runs in local dev (SQLite, DEBUG=True, console email)
and production on Render (PostgreSQL, Redis, SMTP, S3).
"""

import sys
from datetime import timedelta
from pathlib import Path

from decouple import Csv, config

BASE_DIR = Path(__file__).resolve().parent.parent

BREVO_API_KEY = config("BREVO_API_KEY", default="")
SECRET_KEY = config("SECRET_KEY", default="django-insecure-CHANGE-THIS-IN-PRODUCTION")
DEBUG = config("DEBUG", default=True, cast=bool)

ALLOWED_HOSTS = config(
    "ALLOWED_HOSTS",
    default="localhost,127.0.0.1",
    cast=Csv(),
)
RENDER_EXTERNAL_HOSTNAME = config("RENDER_EXTERNAL_HOSTNAME", default="")
if RENDER_EXTERNAL_HOSTNAME:
    ALLOWED_HOSTS.append(RENDER_EXTERNAL_HOSTNAME)

# ── Apps ──────────────────────────────────────────────────────────────────
INSTALLED_APPS = [
    "django.contrib.admin",
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.messages",
    "django.contrib.staticfiles",
    "django.contrib.humanize",
    # Third-party
    "rest_framework",
    "rest_framework_simplejwt",
    "rest_framework_simplejwt.token_blacklist",
    "django_filters",
    "corsheaders",
    "django_extensions",
    "axes",
    "django_celery_beat",
    "drf_spectacular",
    # Nexivo apps
    "accounts",
    "core",
    "events",
    "bookings",
    "tickets",
    "payments",
    "payouts",
    "notifications",
    "reviews",
    "coupons",
    "disputes",
    "analytics",
    "frontend",
    "marketers",
    "affiliates",
    "ads",
    "autopilot",
    "scout",
]

# ── Middleware ─────────────────────────────────────────────────────────────
MIDDLEWARE = [
    "django.middleware.security.SecurityMiddleware",
    "whitenoise.middleware.WhiteNoiseMiddleware",
    "corsheaders.middleware.CorsMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "axes.middleware.AxesMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "django.contrib.messages.middleware.MessageMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
    "core.middleware.AuditRequestMiddleware",
    "core.middleware.RateLimitMiddleware",
]

ROOT_URLCONF = "config.urls"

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
            ],
        },
    },
]

WSGI_APPLICATION = "config.wsgi.application"
ASGI_APPLICATION = "config.asgi.application"

# ── Database ──────────────────────────────────────────────────────────────
DATABASE_URL = config("DATABASE_URL", default="")
if DATABASE_URL:
    import dj_database_url
    DATABASES = {"default": dj_database_url.parse(DATABASE_URL, conn_max_age=600)}
else:
    DATABASES = {
        "default": {
            "ENGINE": "django.db.backends.sqlite3",
            "NAME": BASE_DIR / "db.sqlite3",
        }
    }

AUTH_USER_MODEL = "accounts.User"

AUTHENTICATION_BACKENDS = [
    "axes.backends.AxesStandaloneBackend",
    "django.contrib.auth.backends.ModelBackend",
]

AUTH_PASSWORD_VALIDATORS = [
    {"NAME": "django.contrib.auth.password_validation.UserAttributeSimilarityValidator"},
    {"NAME": "django.contrib.auth.password_validation.MinimumLengthValidator", "OPTIONS": {"min_length": 9}},
    {"NAME": "django.contrib.auth.password_validation.CommonPasswordValidator"},
    {"NAME": "django.contrib.auth.password_validation.NumericPasswordValidator"},
]

# ── Internationalisation ───────────────────────────────────────────────────
LANGUAGE_CODE = "en-us"
TIME_ZONE = "Africa/Lagos"
USE_I18N = True
USE_TZ = True

# ── Static & Media ─────────────────────────────────────────────────────────
STATIC_URL = "static/"
STATIC_ROOT = BASE_DIR / "staticfiles"
STATICFILES_DIRS = [BASE_DIR / "static"]
STATICFILES_STORAGE = "whitenoise.storage.CompressedStaticFilesStorage"

MEDIA_URL = "media/"
MEDIA_ROOT = BASE_DIR / "media"

# ── Cloudinary (persistent image storage) ─────────────────────────────────
CLOUDINARY_CLOUD_NAME = config("CLOUDINARY_CLOUD_NAME", default="")
CLOUDINARY_API_KEY = config("CLOUDINARY_API_KEY", default="")
CLOUDINARY_API_SECRET = config("CLOUDINARY_API_SECRET", default="")
CLOUDINARY_URL = config("CLOUDINARY_URL", default="")

if CLOUDINARY_CLOUD_NAME and CLOUDINARY_API_KEY and CLOUDINARY_API_SECRET:
    import cloudinary
    cloudinary.config(
        cloud_name=CLOUDINARY_CLOUD_NAME,
        api_key=CLOUDINARY_API_KEY,
        api_secret=CLOUDINARY_API_SECRET,
        secure=True,
    )
    STORAGES = {
        "default": {
            "BACKEND": "core.storage.CloudinaryStorage",
        },
        "staticfiles": {
            "BACKEND": "whitenoise.storage.CompressedStaticFilesStorage",
        },
    }

# Keep S3 support as fallback
USE_S3 = config("USE_S3", default=False, cast=bool)
if USE_S3 and not CLOUDINARY_URL:
    DEFAULT_FILE_STORAGE = "storages.backends.s3boto3.S3Boto3Storage"
    AWS_ACCESS_KEY_ID = config("AWS_ACCESS_KEY_ID", default="")
    AWS_SECRET_ACCESS_KEY = config("AWS_SECRET_ACCESS_KEY", default="")
    AWS_STORAGE_BUCKET_NAME = config("AWS_STORAGE_BUCKET_NAME", default="")
    AWS_S3_REGION_NAME = config("AWS_S3_REGION_NAME", default="eu-west-1")
    AWS_S3_CUSTOM_DOMAIN = config("AWS_S3_CUSTOM_DOMAIN", default="")
    AWS_DEFAULT_ACL = None
    AWS_S3_OBJECT_PARAMETERS = {"CacheControl": "max-age=86400"}

DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"

# ── DRF ───────────────────────────────────────────────────────────────────
REST_FRAMEWORK = {
    "DEFAULT_AUTHENTICATION_CLASSES": [
        "rest_framework_simplejwt.authentication.JWTAuthentication",
    ],
    "DEFAULT_PERMISSION_CLASSES": [
        "rest_framework.permissions.IsAuthenticated",
    ],
    "DEFAULT_FILTER_BACKENDS": [
        "django_filters.rest_framework.DjangoFilterBackend",
        "rest_framework.filters.SearchFilter",
        "rest_framework.filters.OrderingFilter",
    ],
    "DEFAULT_PAGINATION_CLASS": "rest_framework.pagination.PageNumberPagination",
    "PAGE_SIZE": 20,
    "DEFAULT_VERSIONING_CLASS": "rest_framework.versioning.URLPathVersioning",
    "DEFAULT_VERSION": "v1",
    "ALLOWED_VERSIONS": ["v1"],
    "DEFAULT_THROTTLE_CLASSES": [
        "rest_framework.throttling.AnonRateThrottle",
        "rest_framework.throttling.UserRateThrottle",
    ],
    "DEFAULT_THROTTLE_RATES": {
        "anon": "60/minute",
        "user": "300/minute",
        "assistant": "20/minute",
        "assistant_contact": "5/hour",
    },
    "DEFAULT_RENDERER_CLASSES": ["rest_framework.renderers.JSONRenderer"],
    "DEFAULT_SCHEMA_CLASS": "drf_spectacular.openapi.AutoSchema",
    "EXCEPTION_HANDLER": "core.exceptions.custom_exception_handler",
}

# ── JWT ────────────────────────────────────────────────────────────────────
SIMPLE_JWT = {
    "ACCESS_TOKEN_LIFETIME": timedelta(minutes=30),
    "REFRESH_TOKEN_LIFETIME": timedelta(days=14),
    "ROTATE_REFRESH_TOKENS": True,
    "BLACKLIST_AFTER_ROTATION": True,
    "ALGORITHM": "HS256",
    "SIGNING_KEY": SECRET_KEY,
    "AUTH_HEADER_TYPES": ("Bearer",),
    "USER_ID_FIELD": "id",
    "USER_ID_CLAIM": "user_id",
}

# ── CORS / CSRF ────────────────────────────────────────────────────────────
CORS_ALLOWED_ORIGINS = config(
    "CORS_ALLOWED_ORIGINS",
    default="http://localhost:3000,http://localhost:8000",
    cast=Csv(),
)
CORS_ALLOW_CREDENTIALS = True
CSRF_TRUSTED_ORIGINS = config("CSRF_TRUSTED_ORIGINS", default="", cast=Csv())

SECURE_BROWSER_XSS_FILTER = True
SECURE_CONTENT_TYPE_NOSNIFF = True
X_FRAME_OPTIONS = "DENY"

if not DEBUG:
    SECURE_SSL_REDIRECT = True
    SESSION_COOKIE_SECURE = True
    CSRF_COOKIE_SECURE = True
    SECURE_HSTS_SECONDS = 31536000
    SECURE_HSTS_INCLUDE_SUBDOMAINS = True
    SECURE_HSTS_PRELOAD = True
    SECURE_PROXY_SSL_HEADER = ("HTTP_X_FORWARDED_PROTO", "https")

# ── Security: django-axes ──────────────────────────────────────────────────
AXES_FAILURE_LIMIT = 5
AXES_COOLOFF_TIME = 1  # hours
AXES_LOCKOUT_PARAMETERS = ["ip_address", "username"]
AXES_RESET_ON_SUCCESS = True
AXES_HANDLER = "axes.handlers.database.AxesDatabaseHandler"
AXES_ENABLED = True

# ── Field-level encryption ────────────────────────────────────────────────
FIELD_ENCRYPTION_KEY = config("FIELD_ENCRYPTION_KEY", default="")

# ── CAPTCHA ────────────────────────────────────────────────────────────────
CAPTCHA_PROVIDER = config("CAPTCHA_PROVIDER", default="hcaptcha")
CAPTCHA_SECRET_KEY = config("CAPTCHA_SECRET_KEY", default="")
CAPTCHA_SITE_KEY = config("CAPTCHA_SITE_KEY", default="")

# ── Payment gateways ──────────────────────────────────────────────────────
PAYSTACK_SECRET_KEY = config("PAYSTACK_SECRET_KEY", default="")
PAYSTACK_PUBLIC_KEY = config("PAYSTACK_PUBLIC_KEY", default="")

FLUTTERWAVE_SECRET_KEY = config("FLUTTERWAVE_SECRET_KEY", default="")
FLUTTERWAVE_PUBLIC_KEY = config("FLUTTERWAVE_PUBLIC_KEY", default="")
FLUTTERWAVE_ENCRYPTION_KEY = config("FLUTTERWAVE_ENCRYPTION_KEY", default="")
FLUTTERWAVE_WEBHOOK_SECRET_HASH = config("FLUTTERWAVE_WEBHOOK_SECRET_HASH", default="")

STRIPE_SECRET_KEY = config("STRIPE_SECRET_KEY", default="")
STRIPE_PUBLISHABLE_KEY = config("STRIPE_PUBLISHABLE_KEY", default="")
STRIPE_WEBHOOK_SECRET = config("STRIPE_WEBHOOK_SECRET", default="")

# ── OAuth ──────────────────────────────────────────────────────────────────
GOOGLE_OAUTH_CLIENT_ID = config("GOOGLE_OAUTH_CLIENT_ID", default="")
GOOGLE_OAUTH_CLIENT_SECRET = config("GOOGLE_OAUTH_CLIENT_SECRET", default="")
APPLE_OAUTH_CLIENT_ID = config("APPLE_OAUTH_CLIENT_ID", default="")


# ── Notifications ──────────────────────────────────────────────────────────
WHATSAPP_API_URL = config("WHATSAPP_API_URL", default="")
WHATSAPP_API_TOKEN = config("WHATSAPP_API_TOKEN", default="")

EMAIL_BACKEND = config(
    "EMAIL_BACKEND",
    default="django.core.mail.backends.console.EmailBackend",
)
EMAIL_HOST = config("EMAIL_HOST", default="smtp.gmail.com")
EMAIL_PORT = config("EMAIL_PORT", default=587, cast=int)
EMAIL_USE_TLS = config("EMAIL_USE_TLS", default=True, cast=bool)
EMAIL_HOST_USER = config("EMAIL_HOST_USER", default="")
EMAIL_HOST_PASSWORD = config("EMAIL_HOST_PASSWORD", default="")
DEFAULT_FROM_EMAIL = config("DEFAULT_FROM_EMAIL", default="Nexivo <noreply@nexivo.com>")

# ── Caching ────────────────────────────────────────────────────────────────
REDIS_URL = config("REDIS_URL", default="")
if REDIS_URL:
    CACHES = {
        "default": {
            "BACKEND": "django_redis.cache.RedisCache",
            "LOCATION": REDIS_URL,
            "OPTIONS": {"CLIENT_CLASS": "django_redis.client.DefaultClient"},
        }
    }
else:
    CACHES = {"default": {"BACKEND": "django.core.cache.backends.locmem.LocMemCache"}}

# ── Celery ─────────────────────────────────────────────────────────────────
# Celery is used only when Redis actually exists. Without it the old default
# (redis://localhost) made every queued job hang the web request, so ticket
# emails silently never went out. See notifications/background.py.
CELERY_ENABLED = bool(REDIS_URL)
CELERY_BROKER_URL = REDIS_URL or "memory://"
CELERY_RESULT_BACKEND = REDIS_URL or None
CELERY_BROKER_CONNECTION_TIMEOUT = 3
CELERY_BROKER_TRANSPORT_OPTIONS = {"socket_connect_timeout": 3, "socket_timeout": 5}
# Tests run background work inline so they can assert on it.
BACKGROUND_TASKS_INLINE = config("BACKGROUND_TASKS_INLINE", default=False, cast=bool)
CELERY_ACCEPT_CONTENT = ["json"]
CELERY_TASK_SERIALIZER = "json"
CELERY_RESULT_SERIALIZER = "json"
CELERY_TIMEZONE = "Africa/Lagos"
CELERY_TASK_TRACK_STARTED = True
CELERY_TASK_TIME_LIMIT = 300
CELERY_TASK_SOFT_TIME_LIMIT = 240
CELERY_WORKER_MAX_TASKS_PER_CHILD = 50

# If the Celery worker hasn't sent a paid ticket within this many seconds, the
# web process sends it itself. 0 turns the watchdog off.
TICKET_EMAIL_WATCHDOG_SECONDS = config("TICKET_EMAIL_WATCHDOG_SECONDS", default=90, cast=int)

# ── API Docs (drf-spectacular) ─────────────────────────────────────────────
SPECTACULAR_SETTINGS = {
    "TITLE": "Nexivo API",
    "DESCRIPTION": (
        "Premium event booking platform API. "
        "Supports Paystack, Flutterwave, and Stripe split payments (95/5). "
        "All monetary values in NGN unless otherwise specified."
    ),
    "VERSION": "1.0.0",
    "SERVE_INCLUDE_SCHEMA": False,
    "SCHEMA_PATH_PREFIX": "/api/v1/",
    "CONTACT": {"email": "support@nexivo.com"},
    "SWAGGER_UI_SETTINGS": {
        "persistAuthorization": True,
        "displayRequestDuration": True,
        "filter": True,
    },
    "TAGS": [
        {"name": "auth", "description": "Authentication, OAuth, JWT"},
        {"name": "events", "description": "Event management and discovery"},
        {"name": "bookings", "description": "Ticket checkout and booking management"},
        {"name": "tickets", "description": "Individual tickets, QR scanning, transfers"},
        {"name": "payments", "description": "Payments, webhooks, refunds, reconciliation"},
        {"name": "payouts", "description": "Host earnings and payout management"},
        {"name": "reviews", "description": "Customer reviews and moderation"},
        {"name": "coupons", "description": "Discount code management"},
        {"name": "disputes", "description": "Customer dispute resolution"},
        {"name": "analytics", "description": "Host and platform analytics"},
        {"name": "notifications", "description": "Notification inbox and preferences"},
    ],
}

# ── Logging ────────────────────────────────────────────────────────────────
LOGGING = {
    "version": 1,
    "disable_existing_loggers": False,
    "formatters": {
        "verbose": {"format": "[{asctime}] {levelname} {name}: {message}", "style": "{"},
    },
    "handlers": {
        "console": {"class": "logging.StreamHandler", "formatter": "verbose"},
    },
    "root": {"handlers": ["console"], "level": "INFO"},
    "loggers": {
        "django": {"handlers": ["console"], "level": "INFO", "propagate": False},
        "payments": {"handlers": ["console"], "level": "INFO", "propagate": False},
        "nexivo": {"handlers": ["console"], "level": "DEBUG", "propagate": False},
    },
}

FRONTEND_URL = config("FRONTEND_URL", default="http://localhost:8000")

# ── Test overrides ─────────────────────────────────────────────────────────
# Applied only when running the test suite so tests are fast, isolated,
# and don't need real external services.
if "test" in sys.argv or "pytest" in sys.modules:
    # Disable axes DB lookups in tests to avoid transaction interference
    AXES_ENABLED = False
    # Remove rate-limit middleware so tests aren't blocked by IP limits
    MIDDLEWARE = [m for m in MIDDLEWARE if "RateLimitMiddleware" not in m]
    # Provide a stable test encryption key when none is set in the environment
    if not FIELD_ENCRYPTION_KEY:
        FIELD_ENCRYPTION_KEY = "6jIZuulmq1gkdxAXiMrih47KcST-_7VzLC4p31ienxA="
    # Use fast in-memory email backend in tests
    EMAIL_BACKEND = "django.core.mail.backends.locmem.EmailBackend"
# ── Advertising ────────────────────────────────────────────────────────────
# Price of one day of advertising, in naira. Change it on Render without
# touching the code.
ADS_RATE_PER_DAY = config("ADS_RATE_PER_DAY", default=2000, cast=int)

# Extra addresses (comma-separated) emailed when a host creates an event.
NEXORA_ALERT_EMAILS = config("NEXORA_ALERT_EMAILS", default="teetimo29@gmail.com")

# ── Organiser finder (scout app) ───────────────────────────────────────────
SCOUT_ENABLED = config("SCOUT_ENABLED", default=True, cast=bool)
SCOUT_DAILY_LIMIT = config("SCOUT_DAILY_LIMIT", default=30, cast=int)
SCOUT_SEARCHES_PER_RUN = config("SCOUT_SEARCHES_PER_RUN", default=4, cast=int)
TAVILY_API_KEY = config("TAVILY_API_KEY", default="")
SERPER_API_KEY = config("SERPER_API_KEY", default="")
GOOGLE_CSE_KEY = config("GOOGLE_CSE_KEY", default="")
GOOGLE_CSE_ID = config("GOOGLE_CSE_ID", default="")
BRAVE_SEARCH_KEY = config("BRAVE_SEARCH_KEY", default="")
SCOUT_GMAIL_CLIENT_ID = config("SCOUT_GMAIL_CLIENT_ID", default="")
SCOUT_GMAIL_CLIENT_SECRET = config("SCOUT_GMAIL_CLIENT_SECRET", default="")
SCOUT_GMAIL_REFRESH_TOKEN = config("SCOUT_GMAIL_REFRESH_TOKEN", default="")
SCOUT_BREVO_API_KEY = config("SCOUT_BREVO_API_KEY", default="")
SCOUT_FROM_EMAIL = config("SCOUT_FROM_EMAIL", default="")
SCOUT_REPLY_TO = config("SCOUT_REPLY_TO", default="teetimo29@gmail.com")
