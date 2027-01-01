import logging
import os
import sys
import tempfile
from pathlib import Path

import environ
from django.core.exceptions import ImproperlyConfigured

BASE_DIR = Path(__file__).resolve().parent.parent

env = environ.Env(
    DJANGO_DEBUG=(bool, False),
    DJANGO_ALLOWED_HOSTS=(list, ["localhost", "127.0.0.1"]),
    STRIPE_PLATFORM_FEE_PERCENT=(int, 0),
)
environ.Env.read_env(BASE_DIR / ".env")

# ---------------------------------------------------------------------------
# Core
# ---------------------------------------------------------------------------
SECRET_KEY = env("DJANGO_SECRET_KEY")
DEBUG = env("DJANGO_DEBUG")
ALLOWED_HOSTS = env("DJANGO_ALLOWED_HOSTS")
SOFT_LAUNCH = env.bool("SOFT_LAUNCH", default=False)
# A "Give feedback" button on every page. On during soft launch unless set.
FEEDBACK_BUTTON = env.bool("FEEDBACK_BUTTON", default=SOFT_LAUNCH)
# Ask search engines not to list the site, for a quiet public test.
HIDE_FROM_SEARCH = env.bool("HIDE_FROM_SEARCH", default=False)
# The release being run, recorded with feedback. Also picks the image in
# docker-compose.release.yml.
HUB_VERSION = env("HUB_VERSION", default="")

# Feature toggles — disable optional surfaces for deployments that don't
# need them. Apps stay in INSTALLED_APPS (migrations preserved); these
# flags only gate URL routing and template rendering.
FEATURE_COMMERCE = env.bool("FEATURE_COMMERCE", default=True)
FEATURE_COMMUNITY = env.bool("FEATURE_COMMUNITY", default=True)

# ---------------------------------------------------------------------------
# Applications
# ---------------------------------------------------------------------------
INSTALLED_APPS = [
    # Wagtail (must come before django.contrib.admin)
    "wagtail.contrib.forms",
    "wagtail.contrib.redirects",
    "wagtail.embeds",
    "wagtail.sites",
    "wagtail.users",
    "wagtail.snippets",
    "wagtail.documents",
    "wagtail.images",
    "wagtail.search",
    "wagtail.admin",
    "wagtail",
    "wagtail.contrib.settings",
    "taggit",
    "modelcluster",
    # Django
    "django.contrib.admin",
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.messages",
    "django.contrib.staticfiles",
    "django.contrib.sites",
    "django.contrib.sitemaps",
    # Wagtail's search index uses PostgreSQL fields. Newer Django versions
    # refuse to start without this; it does nothing on SQLite.
    "django.contrib.postgres",
    # Third-party
    "allauth",
    "allauth.account",
    "allauth.socialaccount",
    "axes",
    "simple_history",
    "django_htmx",
    "easy_thumbnails",
    "django_q",
    # Project apps (core must come first for signals)
    "apps.core",
    "apps.creators",
    "apps.venues",
    "apps.events",
    "apps.commerce",
    "apps.community",
    "apps.pages",
    "apps.hub",
]

if DEBUG:
    INSTALLED_APPS += [
        "debug_toolbar",
        "django_extensions",
    ]

SITE_ID = 1

# ---------------------------------------------------------------------------
# Middleware
# ---------------------------------------------------------------------------
MIDDLEWARE = [
    "django.middleware.security.SecurityMiddleware",
    "apps.core.middleware.HideFromSearchMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.common.CommonMiddleware",
    "apps.core.middleware.NullByteMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "django.contrib.messages.middleware.MessageMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
    "django_htmx.middleware.HtmxMiddleware",
    "allauth.account.middleware.AccountMiddleware",
    "apps.core.middleware.SuspensionMiddleware",
    "wagtail.contrib.redirects.middleware.RedirectMiddleware",
    # Captures request.user on every save so historical records know
    # who made the change.
    "simple_history.middleware.HistoryRequestMiddleware",
    # axes must come last so login attempts have already passed through
    # AuthenticationMiddleware and AccountMiddleware.
    "axes.middleware.AxesMiddleware",
]

if DEBUG:
    MIDDLEWARE.insert(2, "debug_toolbar.middleware.DebugToolbarMiddleware")
    INTERNAL_IPS = ["127.0.0.1"]

ROOT_URLCONF = "config.urls"

# ---------------------------------------------------------------------------
# Templates
# ---------------------------------------------------------------------------
TEMPLATES = [
    {
        "BACKEND": "django.template.backends.django.DjangoTemplates",
        "DIRS": [BASE_DIR / "templates"],
        # Explicit loader chain (rather than APP_DIRS=True) so the active
        # theme's templates/ directory can override anything by sitting at
        # the front. See apps.core.theming.ActiveThemeLoader.
        "OPTIONS": {
            "loaders": [
                "apps.core.theming.ActiveThemeLoader",
                "django.template.loaders.filesystem.Loader",
                "django.template.loaders.app_directories.Loader",
            ],
            "context_processors": [
                "django.template.context_processors.debug",
                "django.template.context_processors.request",
                "django.contrib.auth.context_processors.auth",
                "django.contrib.messages.context_processors.messages",
                "wagtail.contrib.settings.context_processors.settings",
                "apps.pages.context_processors.site_settings",
            ],
        },
    },
]

WSGI_APPLICATION = "config.wsgi.application"

# ---------------------------------------------------------------------------
# Database
# ---------------------------------------------------------------------------
DATABASES = {
    "default": env.db("DATABASE_URL", default="sqlite:///db.sqlite3"),
}
DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"

# ---------------------------------------------------------------------------
# Internationalization
# ---------------------------------------------------------------------------
LANGUAGE_CODE = "en-us"
# Without this, Django's global fallback is America/Chicago — every event
# time an hour off for this platform's Pennsylvania audience. Env-driven
# so forks in other regions set their own zone.
TIME_ZONE = env("TIME_ZONE", default="America/New_York")
USE_I18N = True
USE_TZ = True

# ---------------------------------------------------------------------------
# Cache & Sessions
# ---------------------------------------------------------------------------
REDIS_URL = env("REDIS_URL", default="")
if REDIS_URL:
    CACHES = {
        "default": {
            "BACKEND": "django_redis.cache.RedisCache",
            "LOCATION": REDIS_URL,
            "OPTIONS": {"CLIENT_CLASS": "django_redis.client.DefaultClient"},
        }
    }
    SESSION_ENGINE = "django.contrib.sessions.backends.cache"
    SESSION_CACHE_ALIAS = "default"

# ---------------------------------------------------------------------------
# Authentication (django-allauth)
# ---------------------------------------------------------------------------
AUTHENTICATION_BACKENDS = [
    # axes' standalone backend only counts failures; the real auth is
    # still done by ModelBackend/allauth below.
    "axes.backends.AxesStandaloneBackend",
    "django.contrib.auth.backends.ModelBackend",
    "allauth.account.auth_backends.AuthenticationBackend",
]

# Django's default password hasher is slow on purpose, and the tests create
# users constantly. Swap in a fast, insecure one for `manage.py test` only.
if sys.argv[1:2] == ["test"]:
    PASSWORD_HASHERS = ["django.contrib.auth.hashers.MD5PasswordHasher"]

# Brute-force lockout (django-axes): lock after 5 failures for the same
# (username, ip) pair, cooloff 30 minutes, reset counter on success.
AXES_FAILURE_LIMIT = 5
AXES_COOLOFF_TIME = 0.5  # hours
AXES_LOCKOUT_PARAMETERS = [["username", "ip_address"]]
AXES_RESET_ON_SUCCESS = True
# Trying again while locked out doesn't restart the 30 minutes.
AXES_RESET_COOL_OFF_ON_FAILURE_DURING_LOCKOUT = False
AXES_USERNAME_CALLABLE = "apps.core.lockout.lockout_username"
AXES_LOCKOUT_CALLABLE = "apps.core.lockout.lockout_response"
# Without this, axes also records the address and browser of every successful
# sign-in, forever. The privacy policy says we don't.
AXES_DISABLE_ACCESS_LOG = True

# Data retention (issue #93). Routine change-history and stale notifications
# age out on these windows; safety facts persist durably in ModerationEvent.
# Pruned daily by apps.core.tasks.prune_old_data (scheduled via Django Q).
HISTORY_RETENTION_DAYS = env.int("HISTORY_RETENTION_DAYS", default=180)
NOTIFICATION_RETENTION_DAYS = env.int("NOTIFICATION_RETENTION_DAYS", default=90)
RESOLVED_REPORT_RETENTION_DAYS = env.int("RESOLVED_REPORT_RETENTION_DAYS", default=365)
# Behind the production proxy chain REMOTE_ADDR is always nginx's container
# IP. Without this, every visitor shares one lockout bucket and 5 bad
# passwords lock a username out for everyone (trivial account-lockout DoS).
AXES_CLIENT_IP_CALLABLE = "apps.core.request_ip.client_ip"
# New allauth settings format (v65+)
ACCOUNT_LOGIN_METHODS = {"email", "username"}
ACCOUNT_SIGNUP_FIELDS = ["email*", "username*", "password1*", "password2*"]
ACCOUNT_EMAIL_VERIFICATION = "mandatory"
ACCOUNT_SIGNUP_REDIRECT_URL = "/welcome/"
# New members confirm their email signed out, so the setting above never applies
# to them. Send them on to the welcome page once they sign in.
ACCOUNT_EMAIL_CONFIRMATION_ANONYMOUS_REDIRECT_URL = "/accounts/login/?next=/welcome/"
LOGIN_REDIRECT_URL = "/"
ACCOUNT_LOGOUT_REDIRECT_URL = "/"
ACCOUNT_ADAPTER = "apps.core.adapters.AccountAdapter"
ACCOUNT_FORMS = {"signup": "apps.core.forms.TurnstileSignupForm"}

# ---------------------------------------------------------------------------
# Cloudflare Turnstile
# ---------------------------------------------------------------------------
TURNSTILE_SITE_KEY = env("TURNSTILE_SITE_KEY", default="")
TURNSTILE_SECRET_KEY = env("TURNSTILE_SECRET_KEY", default="")

# ---------------------------------------------------------------------------
# Email
# ---------------------------------------------------------------------------
# Use filebased backend in dev to avoid quoted-printable line wrapping
# that mangles confirmation URLs in the console backend.
# Emails are written to /tmp/oilregion-emails/ as plain text files.
# In production, use django.core.mail.backends.smtp.EmailBackend with
# your Modoboa SMTP credentials.
EMAIL_BACKEND = env(
    "EMAIL_BACKEND",
    default="django.core.mail.backends.filebased.EmailBackend" if DEBUG
    else "django.core.mail.backends.smtp.EmailBackend",
)
if EMAIL_BACKEND == "django.core.mail.backends.filebased.EmailBackend":
    EMAIL_FILE_PATH = BASE_DIR / "tmp_emails"
    EMAIL_FILE_PATH.mkdir(exist_ok=True)
EMAIL_HOST = env("EMAIL_HOST", default="localhost")
EMAIL_PORT = env.int("EMAIL_PORT", default=587)
EMAIL_HOST_USER = env("EMAIL_HOST_USER", default="")
EMAIL_HOST_PASSWORD = env("EMAIL_HOST_PASSWORD", default="")
EMAIL_USE_TLS = env.bool("EMAIL_USE_TLS", default=True)
# Bounds SMTP connect/send so a hung mail server can't pin a gunicorn
# worker for minutes during request-time sends (signup verification).
EMAIL_TIMEOUT = env.int("EMAIL_TIMEOUT", default=10)
DEFAULT_FROM_EMAIL = env("DEFAULT_FROM_EMAIL", default="noreply@oilregionindie.com")
SERVER_EMAIL = env("SERVER_EMAIL", default="errors@oilregionindie.com")

# Site admins — receive profile submission notifications and error emails
# Format: "Name:email,Name:email" e.g. "Jerome:jerome@oilregionindie.com"
_admins_raw = env.list("DJANGO_ADMINS", default=[])
ADMINS = [tuple(a.split(":")) for a in _admins_raw if ":" in a]

# ---------------------------------------------------------------------------
# Static & Media
# ---------------------------------------------------------------------------
STATIC_URL = "/static/"
# `themes/` is exposed at /static/themes/<name>/... so any theme's
# theme.css and assets are reachable regardless of which is active.
STATICFILES_DIRS = [
    BASE_DIR / "static",
    ("themes", BASE_DIR / "themes"),
]
STATIC_ROOT = BASE_DIR / "staticfiles"

MEDIA_URL = "/media/"
MEDIA_ROOT = BASE_DIR / "media"
if sys.argv[1:2] == ["test"]:
    # Uploads made by tests go in a folder that is deleted when they finish.
    # Parallel test processes load this file again, and share it by name.
    if "TEST_MEDIA_ROOT" not in os.environ:
        _test_media = tempfile.TemporaryDirectory(prefix="hub-test-media-")
        os.environ["TEST_MEDIA_ROOT"] = _test_media.name
    MEDIA_ROOT = Path(os.environ["TEST_MEDIA_ROOT"])

# Default storage backends — overridden below when S3 is configured.
# In production (not DEBUG), use ManifestStaticFilesStorage so each
# collectstatic run rewrites filenames with a content hash. Without
# this, deploys that change CSS/JS may serve stale assets to repeat
# visitors despite long Cache-Control headers.
STORAGES = {
    "default": {
        "BACKEND": "django.core.files.storage.FileSystemStorage",
    },
    # Files people pay for. Never put these in the public bucket.
    "paid_files": {
        "BACKEND": "apps.commerce.storage.PaidFileSystemStorage",
    },
    "staticfiles": {
        "BACKEND": (
            "django.contrib.staticfiles.storage.StaticFilesStorage" if DEBUG
            else "django.contrib.staticfiles.storage.ManifestStaticFilesStorage"
        ),
    },
}

# S3-compatible storage (production)
if env("AWS_STORAGE_BUCKET_NAME", default=""):
    STORAGES["default"]["BACKEND"] = "storages.backends.s3boto3.S3Boto3Storage"
    AWS_ACCESS_KEY_ID = env("AWS_ACCESS_KEY_ID")
    AWS_SECRET_ACCESS_KEY = env("AWS_SECRET_ACCESS_KEY")
    AWS_STORAGE_BUCKET_NAME = env("AWS_STORAGE_BUCKET_NAME")
    # Blank means AWS itself; boto3 rejects an empty string.
    AWS_S3_ENDPOINT_URL = env("AWS_S3_ENDPOINT_URL", default="") or None
    AWS_S3_REGION_NAME = env("AWS_S3_REGION_NAME", default="us-east-1")
    # Where browsers load files from, when that isn't the upload endpoint
    # (always the case on Cloudflare R2). A bare domain, without https://.
    AWS_S3_CUSTOM_DOMAIN = (
        env("AWS_S3_CUSTOM_DOMAIN", default="").removeprefix("https://").rstrip("/")
    )
    AWS_QUERYSTRING_AUTH = False
    # Off by default: R2 and new AWS buckets reject uploads that set an ACL.
    # Set "public-read" for providers that make files public one at a time.
    AWS_DEFAULT_ACL = env("AWS_DEFAULT_ACL", default="") or None
    # Give a same-named upload a new name, as local storage does. The
    # default replaces the existing file, even another user's.
    AWS_S3_FILE_OVERWRITE = False

    # Paid files need a bucket with no public access. Without one they stay
    # on the server's own disk.
    AWS_PRIVATE_BUCKET_NAME = env("AWS_PRIVATE_BUCKET_NAME", default="")
    if AWS_PRIVATE_BUCKET_NAME == AWS_STORAGE_BUCKET_NAME:
        raise ImproperlyConfigured(
            "AWS_PRIVATE_BUCKET_NAME must not be the public AWS_STORAGE_BUCKET_NAME."
        )
    if AWS_PRIVATE_BUCKET_NAME:
        STORAGES["paid_files"] = {
            "BACKEND": "storages.backends.s3.S3Storage",
            "OPTIONS": {
                "bucket_name": AWS_PRIVATE_BUCKET_NAME,
                "default_acl": None,
                "custom_domain": None,
                "querystring_auth": True,  # links are signed and expire
            },
        }

# ---------------------------------------------------------------------------
# Stripe
# ---------------------------------------------------------------------------
STRIPE_PUBLIC_KEY = env("STRIPE_PUBLIC_KEY", default="")
STRIPE_SECRET_KEY = env("STRIPE_SECRET_KEY", default="")
STRIPE_WEBHOOK_SECRET = env("STRIPE_WEBHOOK_SECRET", default="")
STRIPE_PLATFORM_FEE_PERCENT = env("STRIPE_PLATFORM_FEE_PERCENT")

# ---------------------------------------------------------------------------
# Wagtail
# ---------------------------------------------------------------------------
WAGTAIL_SITE_NAME = env("WAGTAIL_SITE_NAME", default="Oil Region Creative Hub")
WAGTAILADMIN_BASE_URL = env("WAGTAILADMIN_BASE_URL", default="http://localhost:8000")
WAGTAILSEARCH_BACKENDS = {
    "default": {
        "BACKEND": "wagtail.search.backends.database",
    }
}
WAGTAILIMAGES_MAX_UPLOAD_SIZE = 10 * 1024 * 1024  # 10MB

# ---------------------------------------------------------------------------
# Django-Q2 (task queue)
# ---------------------------------------------------------------------------
Q_CLUSTER = {
    # Names this hub's task queue in Redis. Hubs that share a Redis server
    # need different names, or their workers take each other's tasks, and
    # different database numbers in REDIS_URL. See DEPLOYMENT.md section 9.
    "name": env("Q_CLUSTER_NAME", default="oilregion"),
    "workers": 2,
    "recycle": 500,
    "timeout": 60,
    "compress": True,
    "save_limit": 250,
    "queue_limit": 500,
    "cpu_affinity": 1,
    "label": "Django Q",
    "orm": "default",
}
if REDIS_URL:
    Q_CLUSTER.update(
        {
            "redis": REDIS_URL,
            "orm": None,
        }
    )

# ---------------------------------------------------------------------------
# Thumbnails
# ---------------------------------------------------------------------------
THUMBNAIL_ALIASES = {
    "": {
        "avatar": {"size": (300, 300), "crop": True},
        "card": {"size": (400, 300), "crop": True},
        "header": {"size": (1200, 400), "crop": True},
        "product": {"size": (600, 600), "crop": True},
    },
}

# ---------------------------------------------------------------------------
# Security (production overrides)
# ---------------------------------------------------------------------------
if not DEBUG:
    SECURE_BROWSER_XSS_FILTER = True
    SECURE_CONTENT_TYPE_NOSNIFF = True
    SESSION_COOKIE_SECURE = True
    CSRF_COOKIE_SECURE = True
    SECURE_SSL_REDIRECT = True
    # Safe to trust: gunicorn is only reachable through nginx, which always
    # sets this header (see docker/nginx.prod.conf). Without it, SSL_REDIRECT
    # loops forever behind a TLS-terminating proxy.
    SECURE_PROXY_SSL_HEADER = ("HTTP_X_FORWARDED_PROTO", "https")
    # HSTS is staged: one hour by default so a TLS misstep during launch
    # week is recoverable. Raise SECURE_HSTS_SECONDS to 31536000 in .env
    # after a stable week; enable preload only after actually submitting
    # the domain to the preload list.
    SECURE_HSTS_SECONDS = env.int("SECURE_HSTS_SECONDS", default=3600)
    SECURE_HSTS_INCLUDE_SUBDOMAINS = True
    SECURE_HSTS_PRELOAD = env.bool("SECURE_HSTS_PRELOAD", default=False)

# ---------------------------------------------------------------------------
# Logging
# ---------------------------------------------------------------------------
LOGGING = {
    "version": 1,
    "disable_existing_loggers": False,
    "formatters": {
        "verbose": {
            "format": "{levelname} {asctime} {module} {message}",
            "style": "{",
        },
    },
    "filters": {
        "require_debug_false": {"()": "django.utils.log.RequireDebugFalse"},
    },
    "handlers": {
        "console": {
            "class": "logging.StreamHandler",
            "formatter": "verbose",
        },
        # Defining LOGGING replaces Django's default config, which is what
        # emailed unhandled errors to ADMINS — restore that here or the
        # DJANGO_ADMINS setting silently does nothing for errors.
        "mail_admins": {
            "class": "django.utils.log.AdminEmailHandler",
            "level": "ERROR",
            "filters": ["require_debug_false"],
        },
    },
    "root": {
        "handlers": ["console", "mail_admins"],
        "level": "INFO",
    },
    "loggers": {
        "django": {
            "handlers": ["console", "mail_admins"],
            "level": "INFO",
            "propagate": False,
        },
        "apps": {"handlers": ["console"], "level": "DEBUG" if DEBUG else "INFO"},
        # At INFO, httpx logs every URL it requests, and geocoding URLs
        # contain street addresses.
        "httpx": {"level": "WARNING"},
    },
}

# ---------------------------------------------------------------------------
# Error monitoring (Sentry)
#
# Activated only when SENTRY_DSN is set in .env. Without a DSN, sentry_sdk
# is initialised with empty arguments and is a no-op — safe to keep the
# import unconditional. Add your DSN at https://sentry.io/ (or GlitchTip
# self-hosted) and paste it into .env to start receiving error reports.
# ---------------------------------------------------------------------------
SENTRY_DSN = env("SENTRY_DSN", default="")
if SENTRY_DSN:
    import sentry_sdk
    from sentry_sdk.integrations.django import DjangoIntegration
    from sentry_sdk.integrations.logging import LoggingIntegration

    sentry_sdk.init(
        dsn=SENTRY_DSN,
        integrations=[
            # Cache keys can contain what a visitor typed.
            DjangoIntegration(cache_spans=False),
            # Report logger.error()/exception(). Don't send other log lines:
            # httpx logs full URLs, which include geocoded addresses.
            LoggingIntegration(
                event_level=logging.ERROR, breadcrumb_level=None, level=None,
            ),
        ],
        # Performance monitoring sample rate. Soft-launch default of 0.1
        # means 10 % of requests are traced — plenty of signal without
        # filling the free-tier quota.
        traces_sample_rate=env.float("SENTRY_TRACES_SAMPLE_RATE", default=0.1),
        # Leave personal data out of reports. Every category here is collected
        # by default, so check new ones when upgrading. Text the app puts in
        # an exception or an error log message is still sent as written.
        data_collection={
            "user_info": False,
            "cookies": {"mode": "off"},
            "url_query_params": {"mode": "off"},
            "http_bodies": [],
            "http_headers": {
                "request": {
                    "mode": "allowlist",
                    "terms": ["user-agent", "content-type", "accept"],
                },
            },
            "database_query_data": False,
            "queues": False,
            # Local variables hold form input, such as messages and emails.
            "stack_frame_variables": False,
        },
        environment=env("SENTRY_ENVIRONMENT", default="production" if not DEBUG else "development"),
        release=env("SENTRY_RELEASE", default=""),
    )
