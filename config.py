"""
Application configuration loaded from environment variables.
"""
import logging
import os
from datetime import timedelta
from pathlib import Path

try:
    from dotenv import load_dotenv
except ImportError:
    def load_dotenv():
        return False

load_dotenv()

BASE_DIR = Path(__file__).resolve().parent
DEFAULT_APP_ENV = (
    "production"
    if os.environ.get("RAILWAY_ENVIRONMENT") or os.environ.get("RAILWAY_PUBLIC_DOMAIN")
    else os.environ.get("FLASK_ENV", "development")
)
DEFAULT_STORAGE_ROOT = (
    os.environ.get("STORAGE_ROOT")
    or os.environ.get("RAILWAY_VOLUME_MOUNT_PATH")
    or str(BASE_DIR / "storage")
)
# Bootstrap admin emails come from the environment only — no addresses are
# hardcoded in source. Set ADMIN_EMAILS (or DEFAULT_ADMIN_EMAILS) to a
# comma-separated list to auto-promote those accounts to admin on startup.
DEFAULT_ADMIN_EMAILS = {
    email.strip().lower()
    for email in os.environ.get("DEFAULT_ADMIN_EMAILS", "").split(",")
    if email.strip()
}


def runtime_folder(env_name: str, default_name: str, runtime_base: Path) -> str:
    configured = os.environ.get(env_name)
    path = Path(configured) if configured else runtime_base / default_name
    if not path.is_absolute():
        path = runtime_base / path
    return str(path)


class Config:
    APP_ENV = os.environ.get("APP_ENV", DEFAULT_APP_ENV).lower()
    SECRET_KEY = os.environ.get("SECRET_KEY", "dev-secret-change-in-production")
    DEBUG = os.environ.get("FLASK_DEBUG", "0").lower() in {"1", "true", "yes", "on"}
    # CSRF tokens expire after 1h; long-lived tokens widen the CSRF window
    # unnecessarily. Forms re-render whenever a user keeps a tab open.
    WTF_CSRF_TIME_LIMIT = int(os.environ.get("WTF_CSRF_TIME_LIMIT", 3600))
    PREFERRED_URL_SCHEME = "https" if APP_ENV in {"production", "prod", "pilot"} else "http"
    SESSION_COOKIE_HTTPONLY = True
    SESSION_COOKIE_SAMESITE = "Lax"
    SESSION_COOKIE_SECURE = APP_ENV in {"production", "prod", "pilot"}
    PERMANENT_SESSION_LIFETIME = timedelta(days=int(os.environ.get("SESSION_LIFETIME_DAYS", 14)))
    # SEC-9: pin the Flask-Login "remember me" cookie so it does not default to
    # a 365-day lifetime and inherits the same security flags as the session
    # cookie. Kept in sync with the session lifetime unless overridden.
    REMEMBER_COOKIE_DURATION = timedelta(days=int(os.environ.get("REMEMBER_COOKIE_DAYS", os.environ.get("SESSION_LIFETIME_DAYS", 14))))
    REMEMBER_COOKIE_SECURE = APP_ENV in {"production", "prod", "pilot"}
    REMEMBER_COOKIE_HTTPONLY = True
    REMEMBER_COOKIE_SAMESITE = "Lax"
    # Single source of truth for password length minimum (auth + account flows).
    PASSWORD_MIN_LENGTH = int(os.environ.get("PASSWORD_MIN_LENGTH", 8))
    ADMIN_EMAILS = sorted(
        DEFAULT_ADMIN_EMAILS
        | {
            email.strip().lower()
            for email in os.environ.get("ADMIN_EMAILS", "").split(",")
            if email.strip()
        }
    )

    # Database: PostgreSQL on Railway/production via DATABASE_URL, else SQLite.
    _db_url = os.environ.get("DATABASE_URL", "").strip()
    if _db_url:
        # Heroku/Railway compatibility and psycopg v3 integration
        if _db_url.startswith("postgres://"):
            _db_url = _db_url.replace("postgres://", "postgresql+psycopg://", 1)
        elif _db_url.startswith("postgresql://"):
            _db_url = _db_url.replace("postgresql://", "postgresql+psycopg://", 1)
        SQLALCHEMY_DATABASE_URI = _db_url
    else:
        instance_dir = BASE_DIR / "instance"
        instance_dir.mkdir(exist_ok=True)
        SQLALCHEMY_DATABASE_URI = f"sqlite:///{instance_dir / 'academic_ar.db'}"
    SQLALCHEMY_TRACK_MODIFICATIONS = False

    # Redis is used in production for shared rate limits. Local development
    # defaults to memory storage so the app runs without a local Redis daemon.
    REDIS_URL = os.environ.get("REDIS_URL")
    RATELIMIT_STORAGE_URI = os.environ.get(
        "RATELIMIT_STORAGE_URI",
        REDIS_URL if REDIS_URL else "memory://",
    )

    # Optional MaxMind GeoLite2-Country database for the Insights "Countries"
    # card when the site is not behind Cloudflare (which sends CF-IPCountry).
    GEOIP_DB_PATH = os.environ.get("GEOIP_DB_PATH")
    # Search Console totals on the Traffic page (search_console.py): a service
    # account's JSON key (raw or base64) with access to the property.
    GSC_SERVICE_ACCOUNT_JSON = os.environ.get("GSC_SERVICE_ACCOUNT_JSON")
    GSC_SITE_URL = os.environ.get("GSC_SITE_URL", "https://academicar.com/")

    # Runtime folders. Railway filesystem is ephemeral; use external object
    # storage before relying on these paths for long-lived production files.
    STORAGE_PROVIDER = os.environ.get("STORAGE_PROVIDER", "railway_volume")
    STORAGE_ROOT = DEFAULT_STORAGE_ROOT
    _runtime_base = Path(STORAGE_ROOT) if APP_ENV in {"production", "prod", "pilot"} else BASE_DIR
    UPLOAD_FOLDER = runtime_folder("UPLOAD_FOLDER", "uploads", _runtime_base)
    CONVERTED_FOLDER = runtime_folder("CONVERTED_FOLDER", "converted", _runtime_base)
    QR_FOLDER = runtime_folder("QR_FOLDER", "qr_codes", _runtime_base)
    PDF_FOLDER = runtime_folder("PDF_FOLDER", "pdfs", _runtime_base)
    BLOG_IMAGE_FOLDER = runtime_folder("BLOG_IMAGE_FOLDER", "blog_images", _runtime_base)
    INSTITUTION_LOGO_FOLDER = runtime_folder("INSTITUTION_LOGO_FOLDER", "institution_logos", _runtime_base)
    # Raw medical scans wait here until the worker converts and deletes them.
    # Deliberately outside UPLOAD_FOLDER: backups zip (and mirror offsite) the
    # whole upload folder and must never contain a patient scan.
    MEDICAL_STAGING_FOLDER = runtime_folder("MEDICAL_STAGING_FOLDER", "medical_staging", _runtime_base)
    # Chunked uploads (uploads.py) are assembled here until the form that owns
    # them is submitted. Also outside UPLOAD_FOLDER, so backups never include a
    # half-finished upload; medical inputs use MEDICAL_STAGING_FOLDER instead.
    UPLOAD_STAGING_FOLDER = runtime_folder("UPLOAD_STAGING_FOLDER", "upload_staging", _runtime_base)
    # DB-IP lite databases for visitor country/city (geoip.py); the worker
    # downloads them monthly, so they stay out of backups.
    GEOIP_FOLDER = runtime_folder("GEOIP_FOLDER", "geoip", _runtime_base)

    # S3-compatible mirror (best-effort backup). Silently disabled if unset.
    # Works with Cloudflare R2 (set R2_ACCOUNT_ID) or any S3 provider such as
    # Backblaze B2 (set R2_ENDPOINT_URL + R2_REGION instead).
    R2_ACCOUNT_ID = os.environ.get("R2_ACCOUNT_ID")
    R2_ENDPOINT_URL = os.environ.get("R2_ENDPOINT_URL")  # S3 endpoint override; empty = R2
    R2_REGION = os.environ.get("R2_REGION", "auto")
    R2_ACCESS_KEY_ID = os.environ.get("R2_ACCESS_KEY_ID")
    R2_SECRET_ACCESS_KEY = os.environ.get("R2_SECRET_ACCESS_KEY")
    R2_BUCKET_NAME = os.environ.get("R2_BUCKET_NAME", "academicar-backup")

    # Upload limits.
    # Room for a raw medical scan (MEDICAL_UPLOAD_MAX_BYTES, 500 MB by default);
    # meshes stay capped at MAX_MODEL_FILE_BYTES (300 MB) in converters and by
    # each plan's per-model limit.
    MAX_CONTENT_LENGTH = int(os.environ.get("MAX_CONTENT_LENGTH", 520 * 1024 * 1024))
    ALLOWED_STL_EXTENSIONS = {"stl"}
    ALLOWED_PDF_EXTENSIONS = {"pdf"}
    UPLOAD_RATE_LIMIT_COUNT = int(os.environ.get("UPLOAD_RATE_LIMIT_COUNT", 5))
    UPLOAD_RATE_LIMIT_WINDOW = int(os.environ.get("UPLOAD_RATE_LIMIT_WINDOW", 600))
    # A ConversionJob left in "processing" longer than this (e.g. because the
    # worker was OOM-killed mid-conversion) is reclaimed by the worker: reset to
    # "pending" for another attempt, or marked "failed" once max_attempts is
    # exhausted. Prevents jobs (and the user's model) from getting stuck forever.
    # The default is generous (1h) so a legitimately slow conversion of a large
    # FBX (fbx2gltf + Draco + texture embedding + USDZ) is never reclaimed while
    # still running. The hard per-file size cap lives in converters/base_converter
    # (MAX_MODEL_FILE_BYTES, read from the MAX_MODEL_FILE_BYTES / MAX_CONTENT_LENGTH
    # env vars) since the worker validates without importing the Flask config.
    STUCK_JOB_TIMEOUT_SECONDS = int(os.environ.get("STUCK_JOB_TIMEOUT_SECONDS", 3600))
    # Admin backup archives the worker keeps (newest N, locally and offsite).
    BACKUP_RETENTION_COUNT = int(os.environ.get("BACKUP_RETENTION_COUNT", 14))
    # Days between scheduled archives (1 = nightly).
    BACKUP_INTERVAL_DAYS = int(os.environ.get("BACKUP_INTERVAL_DAYS", 7))
    # Size the whole offsite bucket (backups + model files) is kept under by
    # deleting the oldest archives. Default: Backblaze's free 10 GB. 0 = no limit.
    BACKUP_OFFSITE_CAPACITY_BYTES = int(os.environ.get("BACKUP_OFFSITE_CAPACITY_BYTES", 10_000_000_000))
    # How often the worker checks for a due archive / a manual request.
    BACKUP_CHECK_INTERVAL_SECONDS = int(os.environ.get("BACKUP_CHECK_INTERVAL_SECONDS", 60))
    # Archives kept on the volume itself. Unset = 2 when the offsite (R2/B2)
    # mirror is on, else BACKUP_RETENTION_COUNT; resolved at runtime by
    # backup_local_retention() in app.py. Older local copies are deleted locally
    # only; the mirror keeps up to BACKUP_RETENTION_COUNT.
    BACKUP_LOCAL_RETENTION_COUNT = (
        int(os.environ["BACKUP_LOCAL_RETENTION_COUNT"])
        if os.environ.get("BACKUP_LOCAL_RETENTION_COUNT", "").strip()
        else None
    )
    # Free space kept on the storage volume. Uploads need this much on top of
    # their own size (x2, x4 for medical scans), and backups are skipped
    # when an archive would eat into it.
    STORAGE_MIN_FREE_BYTES = int(os.environ.get("STORAGE_MIN_FREE_BYTES", 512 * 1024 * 1024))
    # Conversion scratch files (and staging dirs) older than this that no
    # pending/processing job owns are removed by the worker.
    TEMP_ARTIFACT_MAX_AGE_SECONDS = int(os.environ.get("TEMP_ARTIFACT_MAX_AGE_SECONDS", 6 * 3600))
    if APP_ENV in {"production", "prod", "pilot"}:
        DEV_INLINE_JOBS = os.environ.get("ALLOW_PRODUCTION_INLINE_JOBS", "0").lower() in {
            "1",
            "true",
            "yes",
            "on",
        }
    else:
        DEV_INLINE_JOBS = os.environ.get("DEV_INLINE_JOBS", "1").lower() in {"1", "true", "yes", "on"}

    # Development-only "instant upgrade": marks a Payment as paid without any
    # real payment gateway. Enabled by default outside production so local
    # testing works, but DISABLED by default in production/pilot so paid plans
    # are never granted for free. Set ALLOW_DEV_PAYMENTS=1 to force-enable until
    # a real payment provider (Iyzico/Stripe) is wired up.
    if APP_ENV in {"production", "prod", "pilot"}:
        ALLOW_DEV_PAYMENTS = os.environ.get("ALLOW_DEV_PAYMENTS", "0").lower() in {
            "1",
            "true",
            "yes",
            "on",
        }
    else:
        ALLOW_DEV_PAYMENTS = os.environ.get("ALLOW_DEV_PAYMENTS", "1").lower() in {
            "1",
            "true",
            "yes",
            "on",
        }

    # Payment provider. The checkout/webhook routes are provider-agnostic
    # (see payments.py). "development" settles instantly with no gateway and is
    # the default when ALLOW_DEV_PAYMENTS is on; choose a Merchant-of-Record
    # ("lemonsqueezy"/"paddle") for production so global VAT/sales tax and
    # invoicing are handled for you. See docs/MVP_ANALYSIS_AND_ROADMAP.md.
    PAYMENT_PROVIDER = os.environ.get("PAYMENT_PROVIDER", "")
    PAYMENT_CURRENCY = os.environ.get("PAYMENT_CURRENCY", "USD")
    # PayTR (Turkish gateway). Set PAYMENT_PROVIDER=paytr and the PayTR panel's
    # notification (Bildirim) URL to <SITE_URL>/payment/webhook/paytr.
    PAYTR_MERCHANT_ID = os.environ.get("PAYTR_MERCHANT_ID", "")
    PAYTR_MERCHANT_KEY = os.environ.get("PAYTR_MERCHANT_KEY", "")
    PAYTR_MERCHANT_SALT = os.environ.get("PAYTR_MERCHANT_SALT", "")
    PAYTR_TEST_MODE = os.environ.get("PAYTR_TEST_MODE", "0").lower() in {"1", "true", "yes", "on"}
    LEMONSQUEEZY_API_KEY = os.environ.get("LEMONSQUEEZY_API_KEY", "")
    LEMONSQUEEZY_STORE_ID = os.environ.get("LEMONSQUEEZY_STORE_ID", "")
    LEMONSQUEEZY_WEBHOOK_SECRET = os.environ.get("LEMONSQUEEZY_WEBHOOK_SECRET", "")
    # Map a license plan key to the provider's price/variant id (fill on go-live).
    LEMONSQUEEZY_VARIANT_ACADEMIC = os.environ.get("LEMONSQUEEZY_VARIANT_ACADEMIC", "")
    LEMONSQUEEZY_VARIANT_EXTENDED = os.environ.get("LEMONSQUEEZY_VARIANT_EXTENDED", "")

    # Content-Security-Policy. Enabled by default. Because the app currently
    # relies on CDN scripts (Tailwind play CDN needs 'unsafe-eval', model-viewer
    # from unpkg/ajax.googleapis) and lots of inline styles/scripts, the policy
    # whitelists those origins plus 'unsafe-inline'/'unsafe-eval'. Set
    # CSP_REPORT_ONLY=1 to roll it out without enforcing (violations only
    # reported), or CSP_ENABLED=0 to disable entirely as an escape hatch.
    CSP_ENABLED = os.environ.get("CSP_ENABLED", "1").lower() in {"1", "true", "yes", "on"}
    CSP_REPORT_ONLY = os.environ.get("CSP_REPORT_ONLY", "0").lower() in {"1", "true", "yes", "on"}

    # SEC-4: CSP frame-ancestors value used ONLY for the embeddable viewer
    # (?embed=1). Defaults to "*" so the read-only 3D widget can be embedded on
    # any researcher/institution page; set to a space-separated origin allowlist
    # (e.g. "'self' https://uni.edu") to restrict who may iframe the viewer.
    EMBED_FRAME_ANCESTORS = os.environ.get("EMBED_FRAME_ANCESTORS", "*")

    # Sign-up abuse protection (signup_guard.py). Bot checks = hidden honeypot
    # field + a signed form timestamp (submissions faster than
    # SIGNUP_MIN_SECONDS are rejected). Cloudflare Turnstile is added on top
    # when both keys are set. REQUIRE_EMAIL_VERIFICATION blocks unconfirmed
    # password accounts from creating projects / uploading models.
    SIGNUP_BOT_CHECKS = os.environ.get("SIGNUP_BOT_CHECKS", "1").lower() in {"1", "true", "yes", "on"}
    SIGNUP_MIN_SECONDS = float(os.environ.get("SIGNUP_MIN_SECONDS", 3))
    TURNSTILE_SITE_KEY = os.environ.get("TURNSTILE_SITE_KEY", "")
    TURNSTILE_SECRET_KEY = os.environ.get("TURNSTILE_SECRET_KEY", "")
    REQUIRE_EMAIL_VERIFICATION = os.environ.get("REQUIRE_EMAIL_VERIFICATION", "1").lower() in {"1", "true", "yes", "on"}

    # Compliance & Legal
    TERMS_VERSION = os.environ.get("TERMS_VERSION", "1.0")

    # Cache-busting token appended to static asset URLs (?v=...). Prefer the
    # deploy's git commit SHA so every release invalidates browser CSS/JS
    # caches; fall back to the process start time so a plain restart also
    # busts stale caches. Prevents "new HTML + old cached CSS" rendering bugs.
    ASSET_VERSION = (
        os.environ.get("RAILWAY_GIT_COMMIT_SHA")
        or os.environ.get("GIT_COMMIT_SHA")
        or __import__("time").strftime("%Y%m%d%H%M%S")
    )[:16]

    # Contact email advertised to external scholarly APIs (Crossref "polite
    # pool" etiquette) via the outbound User-Agent header. Override in prod.
    CONTACT_EMAIL = os.environ.get("CONTACT_EMAIL", "info.yolmed@gmail.com")

    # Address shown on /institutional for visitors who prefer email (the form
    # itself still delivers to CONTACT_EMAIL).
    INSTITUTIONAL_EMAIL = os.environ.get("INSTITUTIONAL_EMAIL", "info.yolmed@gmail.com")

    # Contact page/form. Hidden for now (no inbox to receive messages). Set
    # CONTACT_ENABLED=1 to re-expose the /contact route, its links, and sitemap entry.
    CONTACT_ENABLED = os.environ.get("CONTACT_ENABLED", "0").lower() in {"1", "true", "yes", "on"}

    # Public seller contact details shown on the Contact page and the legal
    # agreements. Required by PayTR (a gateway, not a Merchant of Record) and by
    # Turkish distance-selling rules before live mode. Env-overridable; each
    # renders only when non-empty so the page degrades gracefully if cleared.
    COMPANY_EMAIL = os.environ.get("COMPANY_EMAIL", "info.yolmed@gmail.com")
    COMPANY_ADDRESS = os.environ.get(
        "COMPANY_ADDRESS",
        "Hacılar Meydanı Mah. Şehit Mustafa Rençber Sok. 24/2/4 Merkez/Amasya",
    )
    COMPANY_PHONE = os.environ.get("COMPANY_PHONE", "+90 539 326 21 45")

    # SEC-5: transactional email (e.g. email-change confirmation). If
    # MAIL_SERVER is unset the sender logs the message instead of delivering it
    # so local development still works without an SMTP provider.
    MAIL_SERVER = os.environ.get("MAIL_SERVER")
    MAIL_PORT = int(os.environ.get("MAIL_PORT", 587))
    MAIL_USE_TLS = os.environ.get("MAIL_USE_TLS", "1").lower() in {"1", "true", "yes", "on"}
    MAIL_USERNAME = os.environ.get("MAIL_USERNAME")
    MAIL_PASSWORD = os.environ.get("MAIL_PASSWORD")
    MAIL_DEFAULT_SENDER = os.environ.get("MAIL_DEFAULT_SENDER")
    # Preferred on PaaS that block outbound SMTP (e.g. Railway): if set, email is
    # delivered via the provider's HTTP API over port 443 instead of SMTP.
    # Defaults target Brevo; override MAIL_API_URL for another provider.
    MAIL_API_KEY = os.environ.get("MAIL_API_KEY")
    MAIL_API_URL = os.environ.get("MAIL_API_URL", "https://api.brevo.com/v3/smtp/email")

    # Google OAuth.
    GOOGLE_CLIENT_ID = os.environ.get("GOOGLE_CLIENT_ID", "")
    GOOGLE_CLIENT_SECRET = os.environ.get("GOOGLE_CLIENT_SECRET", "")
    GOOGLE_DISCOVERY_URL = "https://accounts.google.com/.well-known/openid-configuration"

    # Site URL for OAuth callbacks and generated public links.
    # Turkish legal pages stay off /tr until they are approved.
    TR_LEGAL_PAGES = os.environ.get("TR_LEGAL_PAGES", "0").strip().lower() in {"1", "true", "yes", "on"}
    SITE_URL = os.environ.get(
        "SITE_URL",
        os.environ.get("RAILWAY_PUBLIC_DOMAIN", "http://localhost:5000"),
    )
    if SITE_URL and not SITE_URL.startswith(("http://", "https://")):
        SITE_URL = f"https://{SITE_URL}"

    # Google Search Console ownership verification (HTML tag method). Paste the
    # content value Search Console gives you for your property; empty = no-op.
    GOOGLE_SITE_VERIFICATION = os.environ.get("GOOGLE_SITE_VERIFICATION", "")
    # Google Analytics 4 measurement id. On by default only in production so
    # local runs and tests send nothing; set it to "" to switch the tag off.
    GA_MEASUREMENT_ID = os.environ.get(
        "GA_MEASUREMENT_ID", "G-B2VD1CTQ1Y" if APP_ENV in {"production", "prod"} else ""
    )

    @staticmethod
    def init_app(app):
        for folder in (
            app.config["UPLOAD_FOLDER"],
            app.config["CONVERTED_FOLDER"],
            app.config["QR_FOLDER"],
            app.config["PDF_FOLDER"],
            app.config["BLOG_IMAGE_FOLDER"],
            app.config["INSTITUTION_LOGO_FOLDER"],
            app.config["MEDICAL_STAGING_FOLDER"],
            app.config["UPLOAD_STAGING_FOLDER"],
            app.config["STORAGE_ROOT"],
        ):
            # A full volume must not stop the app from booting (it would
            # crash-loop and take the whole site down); uploads report the
            # problem instead, and folders are created again on first use.
            try:
                os.makedirs(folder, exist_ok=True)
            except OSError as exc:
                logging.getLogger(__name__).error("Could not create storage folder %s: %s", folder, exc)
