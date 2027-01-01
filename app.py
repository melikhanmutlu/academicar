"""AcademicAR Flask application entry point."""
import hashlib
import hmac
import json
import logging
import math
import os
import re
import secrets
import shutil
import struct
import subprocess
import tempfile
import time
import types
import uuid
import zipfile
from datetime import UTC, datetime, timedelta
from urllib.parse import urljoin, urlparse

from flask import Flask, Response, abort, current_app, flash, g, jsonify, make_response, redirect, render_template, request, send_from_directory, session, url_for
from flask_limiter.errors import RateLimitExceeded
from flask_login import COOKIE_NAME, LoginManager, current_user, login_required, login_user
from flask_migrate import Migrate
from flask_wtf.csrf import CSRFError
from slugify import slugify
from sqlalchemy import and_, case, extract, func, or_, text
from sqlalchemy.exc import IntegrityError, OperationalError, SQLAlchemyError
from sqlalchemy.orm import defer, selectinload
from werkzeug.exceptions import RequestEntityTooLarge
from werkzeug.middleware.proxy_fix import ProxyFix
from werkzeug.utils import secure_filename

from auth import auth_bp, init_oauth, is_safe_redirect_url
from config import Config
from extensions import csrf, limiter, rate_limit_key
from converters import FBXConverter, OBJConverter, STLConverter
from converters.medical.common import CUSTOM_HU_MAX, CUSTOM_HU_MIN, parse_custom_preset
from converters.glb_quality import (
    GLBQualityError,
    apply_pbr_factors,
    bake_base_color_factor,
    embed_external_textures,
    ensure_pbr_materials,
    has_base_color_textures,
    mask_cutout_textures,
    repair_transparent_base_color,
    set_base_color_factor,
    validate_glb_quality,
)
from converters.glb_optimize import normalize_specular_glossiness, optimize_glb
from converters.glb_scale import clamp_oversized_glb
from converters.poster import generate_poster
from converters.layer_metrics import compute_layer_metrics, restrict_metrics
from converters.layers import normalize_layers, read_layers
from converters.scene_variant import build_scene_variant
from converters.stl_converter import _srgb_to_linear, convert_glb_to_usdz, enrich_glb_for_ar
from licensing import (
    PLAN_FEATURES,
    USER_SELECTABLE_PLAN_KEYS,
    apply_model_license_defaults,
    get_license_plan,
    get_license_plans,
    is_access_expired,
    license_expires_at,
    model_access_status,
    model_file_limit_error,
    model_is_accessible,
    model_upgrade_options,
    normalize_license_type,
    plan_supports_feature,
    project_supports_feature,
    refresh_license_plan_cache,
    strongest_project_plan_key,
)
from blog_content import (
    MERGED_POSTS,
    blog_cta,
    code_post_slugs,
    cover_image_path,
    faq_items,
    get_all_posts,
    get_post,
    related_posts,
    render_body,
)
from blog_content_tr import get_turkish_post, turkish_posts
from discipline_content import all_disciplines, discipline_slugs, get_discipline, related_disciplines
from institution_panel import institution_bp
from layer_editor import default_ar_materials, layer_editor_bp, model_has_layers, model_layers, viewer_layer_metrics
from viewer_lighting import viewer_lighting_bp
from embed_config import effective_embed_config, clean_embed_config, embed_settings_bp
from model_media import model_media_bp
from comparisons import comparisons_bp
from promo_contents import SECTIONS as PROMO_SECTIONS
from example_projects import example_projects_bp
from presentation import TALK_TYPE, presentation_bp, process_powerpoint_glb_job, talk_media_paths
from talk_audience import heard_by_audience, talk_audience_bp
from talk_follow import talk_follow_bp
from talk_live import opening_view, talk_live_bp
from talk_export import talk_export_bp
from talk_import import make_slides, talk_import_bp, waiting
from talk_library import library_media_paths, talk_library_bp
from talk_templates import talk_templates_bp, template_media_paths
from talk_use import talk_use_bp, talk_use_snapshot
from talk_versions import talk_versions_bp
from scenes import (
    remove_scene_ar_files,
    scene_ar_enabled,
    scene_ar_keys,
    scene_ar_signature,
    scenes_bp,
    scenes_for_viewer,
)
from uploads import resolve_staged_upload, uploads_bp
from collaborators import (
    add_collaborator,
    can_edit_project,
    claim_pending_collaborations,
    project_role,
    send_collaborator_email,
    shared_projects_for,
)
from institutions import (
    _funded_models_query,
    apply_institutional_license,
    end_institution_access_now,
    get_active_membership,
    institution_admin_emails,
    institution_can_fund_upload,
    institution_coverage_label,
    institution_status_notice,
    invite_state,
    institution_scene_ar_bytes,
    institution_usage,
    reapply_model_license,
    renew_institution_contract,
)
from models import AnalyticsEvent, AuditLog, BlogPost, ConversionJob, Coupon, Institution, InstitutionInvite, InstitutionMember, LibrarySlide, LicensePlanConfig, Model3D, ModelAnnotation, ModelScene, ModelVersion, Paper, PaperSlugAlias, Payment, ProjectArticle, ProjectAttachment, ProjectCollaborator, QRLink, TalkTemplate, User, db
from services.r2_mirror import _is_enabled as r2_mirror_enabled
from services.r2_mirror import mirror_file, mirror_file_sync, mirror_directory, mirror_directory_sync, mirror_delete, ensure_local
from services.r2_mirror import delete_all_versions, list_offsite_objects, purge_hidden_versions
from services.monitoring import init_error_monitoring
from services import qr_assets
from payments import (
    PAID_PLAN_KEYS,
    ForexRateUnavailable,
    apply_successful_payment,
    get_payment_provider,
    plan_amount_minor_units,
)
from url_helpers import public_url
from localization import (
    INDEXED_ENDPOINTS, LEGAL_ENDPOINTS, LocalizedFlask, has_turkish, init_localization, language, translate, translate_data, use_language,
)
from traffic import mark_qr_visit, record_page_view, traffic_snapshot
from analytics import (
    ALLOWED_BROWSER_EVENTS,
    ga_content_group,
    pop_ga_events,
    queue_ga_event,
    analytics_snapshot,
    apply_analytics_cookie,
    browser_event_is_duplicate,
    funnel_snapshot,
    model_snapshot,
    track_event,
)
from utils.page_cache import drop_page_cache
from utils.security import require_model_editor, require_model_ownership, require_paper_editor, require_paper_ownership
from services.storage_service import (
    STORAGE_FULL_MESSAGE,
    StorageError,
    is_out_of_space_error,
    safe_move_file,
    safe_save_file,
    save_companion_files,
    upload_space_shortfall,
)


_log_level = getattr(logging, os.environ.get("LOG_LEVEL", "INFO").upper(), logging.INFO)
logging.basicConfig(level=_log_level, format="%(asctime)s [%(levelname)s] %(message)s")
logger = logging.getLogger(__name__)

# Baseline Content-Security-Policy. Whitelists the CDNs the app currently
# depends on (Google model-viewer on unpkg/ajax.googleapis, Google Fonts).
# Tailwind is a compiled stylesheet (static/css/tailwind.css), so the Play CDN
# host is gone. 'unsafe-eval' stays: model-viewer's Draco decoder compiles
# WebAssembly, and Safari < 16 has no narrower 'wasm-unsafe-eval'. Inline
# <script>/<style> blocks need 'unsafe-inline'; nonce-based scripts are a
# follow-up.
CONTENT_SECURITY_POLICY = "; ".join(
    [
        "default-src 'self'",
        "script-src 'self' 'unsafe-inline' 'unsafe-eval' "
        "https://unpkg.com https://ajax.googleapis.com https://www.gstatic.com https://cdnjs.cloudflare.com "
        "https://www.googletagmanager.com https://challenges.cloudflare.com",
        "style-src 'self' 'unsafe-inline' https://fonts.googleapis.com",
        "font-src 'self' data: https://fonts.gstatic.com",
        "img-src 'self' data: blob: https:",
        "connect-src 'self' blob: https://unpkg.com https://ajax.googleapis.com https://www.gstatic.com "
        "https://www.googletagmanager.com https://*.google-analytics.com https://*.analytics.google.com",
        "worker-src 'self' blob:",
        # Cloudflare Turnstile (sign-up bot check) renders in an iframe.
        "frame-src 'self' https://challenges.cloudflare.com",
        "object-src 'none'",
        "base-uri 'self'",
        # PayTR hosted checkout: the upgrade form POSTs to our own route, which
        # 302-redirects to https://www.paytr.com/odeme/... — browsers apply
        # form-action to that redirect target, so PayTR must be allowlisted or
        # the payment redirect is blocked.
        "form-action 'self' https://www.paytr.com",
        # SEC-4: modern equivalent of X-Frame-Options: DENY for all pages. The
        # embeddable viewer relaxes this per-response (see set_security_headers).
        "frame-ancestors 'none'",
    ]
)

# csrf, limiter and rate_limit_key are defined in extensions.py (imported above)
# so blueprints can attach rate limits without importing app.py.


def create_app(test_config: dict | None = None) -> Flask:
    app = LocalizedFlask(__name__)
    app.config.from_object(Config)
    if test_config:
        app.config.update(test_config)
        # A configured UPLOAD_FOLDER (tests) moves the medical staging folder
        # with it unless that folder was configured explicitly.
        if "UPLOAD_FOLDER" in test_config and "MEDICAL_STAGING_FOLDER" not in test_config:
            app.config["MEDICAL_STAGING_FOLDER"] = os.path.join(
                os.path.dirname(os.path.abspath(test_config["UPLOAD_FOLDER"])), "medical_staging"
            )
        if "UPLOAD_FOLDER" in test_config and "UPLOAD_STAGING_FOLDER" not in test_config:
            app.config["UPLOAD_STAGING_FOLDER"] = os.path.join(
                os.path.dirname(os.path.abspath(test_config["UPLOAD_FOLDER"])), "upload_staging"
            )
    app_env = str(app.config.get("APP_ENV", "development")).lower()
    if app.config.get("TESTING"):
        app.config["RATELIMIT_STORAGE_URI"] = "memory://"
    elif app_env not in {"production", "prod", "pilot"} and not os.environ.get("RATELIMIT_STORAGE_URI"):
        app.config["RATELIMIT_STORAGE_URI"] = "memory://"
    else:
        app.config["RATELIMIT_STORAGE_URI"] = (
            app.config.get("RATELIMIT_STORAGE_URI")
            or app.config.get("REDIS_URL")
            or "memory://"
        )
    app.config.setdefault("RATELIMIT_HEADERS_ENABLED", True)
    validate_secret_key(app)
    Config.init_app(app)
    if not app.config.get("TESTING"):
        init_error_monitoring(app_env)
    # ProxyFix is enabled whenever a reverse proxy is in front of us. In dev
    # the test client and Flask's dev server set remote_addr correctly so this
    # has no effect; in production it lets request.remote_addr reflect the
    # real client (one trusted hop) without trusting raw X-Forwarded-For.
    proxy_hops = int(app.config.get("PROXY_FIX_HOPS", 1 if app.config.get("APP_ENV") in {"production", "prod", "pilot"} else 0))
    if proxy_hops > 0:
        app.wsgi_app = ProxyFix(
            app.wsgi_app,
            x_for=proxy_hops,
            x_proto=proxy_hops,
            x_host=proxy_hops,
            x_port=proxy_hops,
        )

    db.init_app(app)
    Migrate(app, db)
    csrf.init_app(app)
    limiter.init_app(app)

    login_manager = LoginManager()
    login_manager.init_app(app)
    login_manager.login_view = "auth.login"
    login_manager.login_message = "Please log in to access this page."
    login_manager.login_message_category = "info"

    @login_manager.user_loader
    def load_user(user_id):
        account_id = user_id.partition(".")[0]
        user = db.session.get(User, int(account_id)) if account_id.isdecimal() else None
        # The password changed since this session was signed in (User.get_id).
        if user is not None and not hmac.compare_digest(user_id.encode(), user.get_id().encode()):
            return None
        # Deactivated accounts must not resolve to a live session, so an admin
        # deactivation takes effect immediately for already-logged-in users too.
        if user is not None and user.deactivated_at is not None:
            return None
        return user

    init_oauth(app)
    app.register_blueprint(auth_bp)
    app.register_blueprint(institution_bp)
    app.register_blueprint(layer_editor_bp)
    app.register_blueprint(viewer_lighting_bp)
    app.register_blueprint(embed_settings_bp)
    app.register_blueprint(model_media_bp)
    app.register_blueprint(comparisons_bp)
    app.register_blueprint(scenes_bp)
    app.register_blueprint(uploads_bp)
    app.register_blueprint(presentation_bp)
    app.register_blueprint(talk_live_bp)
    app.register_blueprint(talk_audience_bp)
    app.register_blueprint(talk_follow_bp)
    app.register_blueprint(talk_versions_bp)
    app.register_blueprint(talk_import_bp)
    app.register_blueprint(talk_library_bp)
    app.register_blueprint(talk_export_bp)
    app.register_blueprint(talk_use_bp)
    app.register_blueprint(talk_templates_bp)
    app.register_blueprint(example_projects_bp)

    @app.context_processor
    def inject_globals():
        return {
            "current_year": datetime.now(UTC).year,
            "pop_ga_events": pop_ga_events,
            "ga_content_group": ga_content_group,
            "asset_version": app.config.get("ASSET_VERSION", ""),
            "format_file_size": format_file_size,
            "public_url": public_url,
            "canonical_url": canonical_url,
            "model_asset_token": model_asset_token,
            "license_plans": get_license_plans(),
            "get_license_plan": get_license_plan,
            "model_resolver_url": model_resolver_url,
            "model_access_status": model_access_status,
            "model_open_to_request": model_open_to_request,
            "model_upgrade_options": model_upgrade_options,
            "institution_admin_emails": institution_admin_emails,
            "upload_funding_context": upload_funding_context,
            "institution_coverage_label": institution_coverage_label,
            "institution_status_notice": institution_status_notice,
            "invite_state": invite_state,
            "join_invite_institution": join_invite_institution,
            "user_selectable_plan_keys": USER_SELECTABLE_PLAN_KEYS,
            "format_model_dimensions_cm": format_model_dimensions_cm,
            "academic_fields": ACADEMIC_FIELDS,
            "institution_departments": INSTITUTION_DEPARTMENTS,
            "project_types": PROJECT_TYPES,
            "project_workflow_stages": PROJECT_WORKFLOW_STAGES,
            "project_visibility": project_visibility,
            "project_role": project_role,
            "project_landing_url": project_landing_url,
            "active_models": active_models,
            "share_image_url": share_image_url,
            "paper_is_deleted": paper_is_deleted,
            "visibility_label": visibility_label,
            "visibility_labels": VISIBILITY_LABELS,
            "project_supports_feature": request_project_supports_feature,
            "admin_chip_class": admin_chip_class,
            "admin_nav_counts": admin_nav_counts,
            "format_duration": format_duration,
            "access_window_label": access_window_label,
            "user_is_configured_admin": user_is_configured_admin,
        }

    @app.after_request
    def set_security_headers(response):
        # Lightweight set of always-on hardening headers.
        response.headers.setdefault("X-Content-Type-Options", "nosniff")
        # SEC-4/AR-1: the public viewer in embed mode (?embed=1) is meant to be
        # framed by third-party sites, so it must NOT carry X-Frame-Options:DENY.
        # Instead we relax CSP frame-ancestors to a configurable allowlist for
        # those responses only; every other page stays frame-denied.
        embed_viewer = request.endpoint == "view_model" and request.args.get("embed")
        # The presenter's own viewer (split view) is framed by the presenter page only.
        presenter_viewer = request.endpoint in {"presentation.present_viewer", "presentation.shared_talk_viewer", "talk_follow.follow_page"}
        if presenter_viewer:
            response.headers.setdefault("X-Frame-Options", "SAMEORIGIN")
        elif not embed_viewer:
            response.headers.setdefault("X-Frame-Options", "DENY")
        response.headers.setdefault("Referrer-Policy", "strict-origin-when-cross-origin")
        if app.config.get("APP_ENV") in {"production", "prod", "pilot"}:
            response.headers.setdefault(
                "Strict-Transport-Security",
                "max-age=31536000; includeSubDomains",
            )
        if app.config.get("CSP_ENABLED", True):
            header_name = (
                "Content-Security-Policy-Report-Only"
                if app.config.get("CSP_REPORT_ONLY")
                else "Content-Security-Policy"
            )
            policy = CONTENT_SECURITY_POLICY
            if embed_viewer:
                ancestors = (app.config.get("EMBED_FRAME_ANCESTORS") or "*").strip()
                policy = policy.replace("frame-ancestors 'none'", f"frame-ancestors {ancestors}")
            elif request.endpoint in {"presentation.present_material", "presentation.shared_talk"}:
                # The presenter saves the font files with the talk (offline, "Download talk").
                policy = policy.replace(
                    "connect-src 'self'", "connect-src 'self' https://fonts.googleapis.com https://fonts.gstatic.com",
                ) + "; media-src 'self' blob:"  # videos on slides are played from memory (they work offline too)
            elif presenter_viewer:
                policy = policy.replace("frame-ancestors 'none'", "frame-ancestors 'self'") + "; media-src 'self' blob:"
            response.headers.setdefault(header_name, policy)
        return apply_analytics_cookie(response)

    init_localization(app)
    register_error_handlers(app)
    register_routes(app)

    with app.app_context():
        try:
            db.create_all()
        except OperationalError as exc:
            if "already exists" not in str(exc).lower():
                raise
            logger.warning("SQLite schema already existed during create_all; continuing with compatibility checks.")
        # Add missing columns first: the admin sync below loads User rows,
        # which select every mapped column.
        ensure_sqlite_schema(app)
        sync_configured_admins(app)
        seed_license_plans(app)
        seed_builtin_blog_posts(app)
        stamp_alembic_version_if_needed(app)

    return app


# Canonical academic field/discipline options for the publication form's
# "Field" dropdown. Single source of truth for both the template (rendered via
# inject_globals) and server-side validation in validate_paper_form(). Distinct
# from discipline_content.DISCIPLINES, which is a separate, marketing-oriented
# taxonomy powering the /ar-for-* SEO landing pages (who the AR feature serves,
# not what academic field a publication belongs to) — spelling of overlapping
# terms (Biology, Archaeology, Chemistry, Engineering) is kept consistent
# between the two, but the lists are not merged into one.
ACADEMIC_FIELDS = (
    "Medicine", "Dentistry", "Engineering", "Architecture", "Biology",
    "Archaeology", "Veterinary Medicine", "Chemistry", "Other",
)
# Medical departments follow the 44 departments (anabilim dalı) of the
# Istanbul University-Cerrahpaşa Faculty of Medicine, in English. Names that
# were already in use ("Plastic Surgery", "Orthopaedics", …) stay canonical so
# saved projects keep grouping together; the official long forms are aliases.
MEDICAL_DEPARTMENTS = (
    # Basic medical sciences
    "Anatomy", "Biophysics", "Biostatistics and Medical Informatics",
    "Histology and Embryology", "History of Medicine and Ethics",
    "Medical Biochemistry", "Medical Biology", "Medical Education",
    "Medical Microbiology", "Physiology",
    # Internal medical sciences
    "Cardiology", "Child and Adolescent Psychiatry", "Dermatology and Venereology",
    "Emergency Medicine", "Family Medicine", "Forensic Medicine",
    "Infectious Diseases and Clinical Microbiology", "Internal Medicine",
    "Medical Genetics", "Medical Pharmacology", "Neurology", "Nuclear Medicine",
    "Pediatrics", "Physical Medicine and Rehabilitation", "Psychiatry",
    "Public Health", "Pulmonary Medicine", "Radiation Oncology", "Radiology",
    "Sports Medicine",
    # Surgical medical sciences
    "Anesthesiology and Reanimation", "Cardiovascular Surgery", "General Surgery",
    "Neurosurgery", "Obstetrics and Gynecology", "Ophthalmology",
    "Oral and Maxillofacial Surgery", "Orthopaedics", "Otorhinolaryngology",
    "Pathology", "Pediatric Surgery", "Plastic Surgery", "Thoracic Surgery",
    "Urology",
)
INSTITUTION_DEPARTMENTS = MEDICAL_DEPARTMENTS + (
    "Dentistry", "Civil Engineering", "Electrical Engineering",
    "Mechanical Engineering", "Architecture", "Biomedical Engineering",
)

_DEPARTMENT_ALIASES = {
    "orthopedics": "Orthopaedics",
    "orthopedic surgery": "Orthopaedics",
    "orthopaedic surgery": "Orthopaedics",
    "orthopaedics and traumatology": "Orthopaedics",
    "orthopedics and traumatology": "Orthopaedics",
    "plastic and reconstructive surgery": "Plastic Surgery",
    "plastic, reconstructive and aesthetic surgery": "Plastic Surgery",
    "plastics": "Plastic Surgery",
    "paediatrics": "Pediatrics",
    "child health and diseases": "Pediatrics",
    "paediatric surgery": "Pediatric Surgery",
    "anaesthesiology and reanimation": "Anesthesiology and Reanimation",
    "anesthesiology": "Anesthesiology and Reanimation",
    "anaesthesiology": "Anesthesiology and Reanimation",
    "chest diseases": "Pulmonary Medicine",
    "pulmonology": "Pulmonary Medicine",
    "chest surgery": "Thoracic Surgery",
    "brain and nerve surgery": "Neurosurgery",
    "ear, nose and throat": "Otorhinolaryngology",
    "ent": "Otorhinolaryngology",
    "otolaryngology": "Otorhinolaryngology",
    "eye diseases": "Ophthalmology",
    "gynecology and obstetrics": "Obstetrics and Gynecology",
    "obstetrics and gynaecology": "Obstetrics and Gynecology",
    "medical pathology": "Pathology",
    "dermatology": "Dermatology and Venereology",
    "infectious diseases": "Infectious Diseases and Clinical Microbiology",
    "mental health and diseases": "Psychiatry",
    "child and adolescent mental health and diseases": "Child and Adolescent Psychiatry",
    "physical therapy and rehabilitation": "Physical Medicine and Rehabilitation",
    "civil eng": "Civil Engineering",
    "electrical and electronics engineering": "Electrical Engineering",
    "electrical engineering and electronics": "Electrical Engineering",
    "mechanical eng": "Mechanical Engineering",
    "architecture and design": "Architecture",
}


def normalize_department(value: str | None) -> str | None:
    """Collapse whitespace and map common department spelling variants."""
    cleaned = " ".join((value or "").split())
    if not cleaned:
        return None
    canonical = {name.casefold(): name for name in INSTITUTION_DEPARTMENTS}
    return canonical.get(cleaned.casefold()) or _DEPARTMENT_ALIASES.get(cleaned.casefold()) or cleaned

PROJECT_TYPES = (
    "research_project", "publication", "thesis", "teaching_training",
    "engineering_design", "collection_archive", "other",
)
PROJECT_WORKFLOW_STAGES = ("in_progress", "ready_for_review", "published", "archived")
PROJECT_VISIBILITIES = ("private", "unlisted", "public")

SUPPORTED_MODEL_EXTENSIONS = {"stl", "glb", "obj", "fbx"}
# CAD (STEP) and medical inputs. STEP is normalised to source_format "step";
# medical uploads become "dicom" (a CT/MR series in a ZIP, thresholded with a
# preset) or "segmentation" (NIfTI / NRRD / DICOM-SEG / ZIP of masks), decided
# from the file itself by converters.medical.detect_medical_format.
STEP_MODEL_EXTENSIONS = {"step", "stp"}
MEDICAL_MODEL_EXTENSIONS = {"zip", "nii", "nii.gz", "nrrd", "dcm"}
MEDICAL_SOURCE_FORMATS = {"dicom", "segmentation"}
# Formats whose units are carried by the file itself (no unit picker).
EMBEDDED_UNIT_FORMATS = {"glb", "fbx", "step", "dicom", "segmentation"}
# Raw medical uploads can be far larger than meshes; they are capped
# separately and only the resulting GLB counts toward the plan's storage.
MEDICAL_UPLOAD_MAX_BYTES = int(os.environ.get("MEDICAL_UPLOAD_MAX_BYTES", 500 * 1024 * 1024))
SUPPORTED_DOCUMENT_EXTENSIONS = {"pdf", "ppt", "pptx"}
# Photos added to a project's library (e.g. print results) are combined into
# one PDF per upload, so they use the same reader, presenter and offline cache.
MATERIAL_IMAGE_EXTENSIONS = {"jpg", "jpeg", "png"}
MATERIAL_IMAGE_MAX_FILES = 40
MATERIAL_IMAGE_MAX_EDGE = 2400
MATERIAL_IMAGE_MAX_PIXELS = 100_000_000
COMPANION_FILE_EXTENSIONS = {".mtl", ".png", ".jpg", ".jpeg", ".webp"}
# Blog post inline images (admin upload). SVG is excluded on purpose (it can
# carry script). Raster formats only.
ALLOWED_BLOG_IMAGE_EXTENSIONS = {"png", "jpg", "jpeg", "webp", "gif"}
MAX_BLOG_IMAGE_BYTES = 10 * 1024 * 1024
# Institution showcase logos: raster only (no SVG — script injection risk).
ALLOWED_INSTITUTION_LOGO_EXTENSIONS = {"png", "jpg", "jpeg", "webp"}
MAX_INSTITUTION_LOGO_BYTES = 2 * 1024 * 1024
# Combined-screenshot figure, composited client-side and uploaded as a PNG.
MAX_COLLAGE_IMAGE_BYTES = 8 * 1024 * 1024
# Rows per page for paginated admin tables (users, papers, models, payments,
# QR records, audit log, conversion jobs).
ADMIN_PER_PAGE = 50
APPEARANCE_BACKUP_SUFFIX = ".appearance_backup"
ERROR_MESSAGE_MAX_LENGTH = 2000
COLOR_COMMAND_PATTERN = re.compile(
    r"\b(black|white|red|green|blue|yellow|orange|purple|pink|brown|cyan|magenta|gray|grey|"
    r"silver|gold|navy|teal|olive|maroon|lime|aqua|indigo)\b",
    re.IGNORECASE,
)
LIGHT_DARK_PATTERN = re.compile(r"\b(very\s+)?(light|dark)\b", re.IGNORECASE)
HEX_COLOR_PATTERN = re.compile(r"#[0-9A-Fa-f]{6}\b")

# Upper bounds for admin-entered numbers: the matching columns are 32-bit
# Integers (cents, bytes) so anything larger overflows or is plainly a typo.
MAX_PLAN_PRICE_USD = 10_000
MAX_PLAN_DURATION_DAYS = 36_500
MAX_PLAN_STORAGE_MB = 2_047  # LicensePlanConfig.storage_limit_bytes is an Integer
MAX_COUPON_REDEMPTIONS = 1_000_000
MAX_INSTITUTION_AMOUNT = 10_000_000  # major units; cents must fit an Integer
MAX_INSTITUTION_MODEL_QUOTA = 1_000_000
MAX_INSTITUTION_STORAGE_MB = 10_000_000
NAMED_COLORS = {
    "black": "#000000", "white": "#ffffff", "red": "#cc0000", "green": "#0a7a3a",
    "blue": "#1e44ad", "yellow": "#f5c61b", "orange": "#e07b14", "purple": "#7a3fa9",
    "pink": "#e8689b", "brown": "#7a4a23", "cyan": "#16b3c2", "magenta": "#c4239b",
    "gray": "#7a7a7a", "grey": "#7a7a7a", "silver": "#bfbfbf", "gold": "#d6a324",
    "navy": "#001f4d", "teal": "#0d8a83", "olive": "#7a7a14", "maroon": "#5e0f0f",
    "lime": "#86c41e", "aqua": "#16d4d4", "indigo": "#3a1aa1",
}


def model_upload_extension(filename: str) -> str:
    """Lower-case extension of an uploaded model file; ".nii.gz" stays whole."""
    name = (filename or "").lower()
    if name.endswith(".nii.gz"):
        return "nii.gz"
    return name.rsplit(".", 1)[1] if "." in name else ""


def allowed_model(filename: str) -> bool:
    ext = model_upload_extension(filename)
    return ext in SUPPORTED_MODEL_EXTENSIONS or ext in STEP_MODEL_EXTENSIONS or ext in MEDICAL_MODEL_EXTENSIONS


def resolve_source_format(path: str, original_name: str) -> tuple[str | None, str | None]:
    """(source_format, error) for a saved upload. Medical files are inspected
    (headers / ZIP listing only, no pixel data) to tell a scan from a
    segmentation."""
    ext = model_upload_extension(original_name)
    if ext in SUPPORTED_MODEL_EXTENSIONS:
        return ext, None
    if ext in STEP_MODEL_EXTENSIONS:
        return "step", None
    if ext in MEDICAL_MODEL_EXTENSIONS:
        from converters.medical import detect_medical_format

        kind, error = detect_medical_format(path, original_name)
        if error:
            return None, error
        if kind in MEDICAL_SOURCE_FORMATS:
            return kind, None
    return None, "Unsupported file type."


def allowed_pdf(filename: str) -> bool:
    return "." in filename and filename.rsplit(".", 1)[1].lower() == "pdf"


def allowed_project_document(filename: str) -> bool:
    return "." in filename and filename.rsplit(".", 1)[1].lower() in SUPPORTED_DOCUMENT_EXTENSIONS


def is_material_image(filename: str) -> bool:
    return "." in filename and filename.rsplit(".", 1)[1].lower() in MATERIAL_IMAGE_EXTENSIONS


def client_ip() -> str | None:
    """Best-effort client IP for audit / consent records.

    When ProxyFix is active (production / pilot), ``request.remote_addr``
    already reflects the trusted proxy chain. Outside that we fall through to
    remote_addr to avoid trusting client-supplied X-Forwarded-For headers.
    """
    if not request:
        return None
    return request.remote_addr


def is_uuid(value: str) -> bool:
    try:
        uuid.UUID(value)
        return True
    except (TypeError, ValueError):
        return False


def human_file_size(limit_bytes: int) -> str:
    return f"{limit_bytes / (1024 * 1024):.0f} MB"


_CAMERA_TOKEN = re.compile(r"^(auto|-?\d+(?:\.\d+)?(?:[eE][-+]?\d+)?)(rad|deg|mm|cm|m|%)?$")


def _compact_camera_value(value, *, parts: int, bare_unit: str | None = None) -> str | None:
    """A model-viewer camera value ("<n><unit> <n><unit> <n><unit>" or one value)
    rewritten with 6 significant digits, or None when it does not parse.
    ``bare_unit`` is added to a unitless number (getFieldOfView() returns degrees)."""
    tokens = str(value or "").split()
    if len(tokens) != parts:
        return None
    out = []
    for token in tokens:
        match = _CAMERA_TOKEN.match(token)
        if not match:
            return None
        number, unit = match.groups()
        if number == "auto":
            out.append("auto")
            continue
        unit = unit or bare_unit
        if not unit:
            return None
        out.append(f"{float(number):.6g}{unit}")
    return " ".join(out)


def format_file_size(size_bytes: int | None) -> str:
    if not size_bytes:
        return "0 B"
    size = float(size_bytes)
    for unit in ("B", "KB", "MB", "GB"):
        if size < 1024 or unit == "GB":
            return f"{size:.1f} {unit}" if unit != "B" else f"{int(size)} B"
        size /= 1024
    return f"{size_bytes} B"


_ADMIN_CHIP_GOOD = {"ready", "active", "public", "paid", "completed", "admin"}
_ADMIN_CHIP_WARN = {"queued", "pending", "processing"}
# "private" is a normal choice, not an error: it gets the neutral chip.
_ADMIN_CHIP_BAD = {"failed", "replacement_failed", "expired", "cancelled", "refunded", "deleted", "disabled", "suspended", "revoked", "exhausted"}


def parse_finite_number(raw) -> float | None:
    """float(raw), or None when it is garbage, nan, inf or overflows (``1e400``)."""
    try:
        value = float(raw)
    except (TypeError, ValueError):
        return None
    return value if math.isfinite(value) else None


def worker_stall_minutes() -> int:
    """WORKER_STALL_MINUTES with a safe default: a bad value must not 500 /health/worker or /admin/system."""
    try:
        minutes = int(os.environ.get("WORKER_STALL_MINUTES", "30"))
    except ValueError:
        return 30
    return minutes if minutes > 0 else 30


def normalize_currency_code(raw, default: str) -> str | None:
    """Upper-cased 3-letter currency code (``default`` when blank), or None when invalid."""
    code = (raw or "").strip().upper() or default
    return code if len(code) == 3 and code.isascii() and code.isalpha() else None


def access_window_label(days) -> str:
    """Public wording for a plan's access window; ``None`` days means unlimited."""
    if days is None:
        return "Unlimited"
    if days < 365:
        return f"{days} days"
    return f"{days // 365} years"


def format_duration(seconds) -> str:
    """Compact admin-facing duration: "42s", "7m 5s", "3h 12m", "2d 4h"; "-" for None."""
    if seconds is None:
        return "-"
    seconds = max(int(seconds), 0)
    if seconds < 60:
        return f"{seconds}s"
    minutes, secs = divmod(seconds, 60)
    if minutes < 60:
        return f"{minutes}m {secs}s"
    hours, minutes = divmod(minutes, 60)
    if hours < 24:
        return f"{hours}h {minutes}m"
    days, hours = divmod(hours, 24)
    return f"{days}d {hours}h"


def admin_return_url(admin_page: str, **kwargs) -> str:
    """Where an admin POST action redirects: the page the form was posted from
    (its ``next`` hidden field, so filters and pagination survive) when that is
    a local admin URL, else the given admin page."""
    target = (request.form.get("next") or "").strip()
    if target.startswith("/admin") and "//" not in target and "\\" not in target:
        return request.script_root + target  # stay on the Turkish panel (/tr)
    return url_for("admin_dashboard", admin_page=admin_page, **kwargs)


def admin_like_pattern(text: str) -> str:
    """Lower-cased ``%text%`` LIKE pattern with ``%``, ``_`` and the escape
    character itself escaped, so admin searches match them literally. Pair with
    ``.like(pattern, escape="\\")``."""
    escaped = (text or "").lower().replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
    return f"%{escaped}%"


_AUDIT_EMAIL_RE = re.compile(r"[\w.+'-]+@[\w-]+(?:\.[\w-]+)+")
_AUDIT_TEXT_KEYS = {"message", "body", "text", "notes", "comment"}
# B2B leads the admin has to answer: shown in full (IP is still masked).
_AUDIT_UNMASKED_EVENTS = {"institution_inquiry_submitted"}
# High-volume view/redirect events hidden from the default "Actions" view.
_AUDIT_NOISE_EVENTS = ("public_model_viewed", "qr_resolved", "admin_backup_downloaded")


def mask_email(value: str | None) -> str:
    """``jane@example.com`` -> ``j***@example.com`` (display/export only)."""
    value = (value or "").strip()
    if "@" not in value:
        return value
    local, _, domain = value.rpartition("@")
    return f"{local[:1]}***@{domain}"


def mask_ip(value: str | None) -> str:
    """Truncate an IP to its /24 (IPv4) or /48 (IPv6) network for display."""
    import ipaddress

    value = (value or "").strip()
    if not value:
        return ""
    try:
        addr = ipaddress.ip_address(value)
    except ValueError:
        return "***"
    prefix = 24 if addr.version == 4 else 48
    return str(ipaddress.ip_network(f"{addr}/{prefix}", strict=False))


def _mask_audit_value(key: str, value, event_type: str):
    if isinstance(value, dict):
        return {k: _mask_audit_value(str(k), v, event_type) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_mask_audit_value(key, v, event_type) for v in value]
    if not isinstance(value, str):
        return value
    if key in _AUDIT_TEXT_KEYS:
        return f"[{len(value)} chars]"
    if event_type == "user_login_failed" and key == "email":
        # The "email" typed at login may really be a password: keep at most a
        # plausible domain.
        domain = value.rpartition("@")[2] if "@" in value else ""
        return f"***@{domain}" if "." in domain and " " not in domain else "***"
    return _AUDIT_EMAIL_RE.sub(lambda m: mask_email(m.group(0)), value)


def mask_audit_details(event_type: str, details):
    """Copy of an audit row's ``details`` with emails, free-text bodies and
    login-attempt identifiers masked. Shared by the admin page and its CSV."""
    if not details or event_type in _AUDIT_UNMASKED_EVENTS:
        return details
    return _mask_audit_value("", details, event_type or "")


def audit_details_text(event_type: str, details) -> str:
    masked = mask_audit_details(event_type, details)
    if not masked:
        return ""
    if isinstance(masked, dict):
        return " · ".join(f"{k}: {v}" for k, v in masked.items())
    return str(masked)


def _audit_date_arg(name: str):
    try:
        return datetime.strptime((request.args.get(name) or "").strip(), "%Y-%m-%d")
    except ValueError:
        return None


def audit_filtered_query():
    """AuditLog query for the current request's audit_* filters (page + CSV).

    ``audit_event``: ``actions`` (default, hides high-volume view noise),
    ``all``, or one exact event type. Dates are inclusive, UTC."""
    event = (request.args.get("audit_event") or "actions").strip().lower()
    text = (request.args.get("audit_q") or "").strip()
    user = (request.args.get("audit_user") or "").strip()
    query = AuditLog.query
    if event == "actions":
        query = query.filter(
            AuditLog.event_type.notin_(_AUDIT_NOISE_EVENTS),
            AuditLog.event_type.notlike("%\\_viewed", escape="\\"),
        )
    elif event != "all":
        query = query.filter(AuditLog.event_type == event)
    if user.isdigit():
        query = query.filter(AuditLog.user_id == int(user))
    start, end = _audit_date_arg("audit_from"), _audit_date_arg("audit_to")
    if start:
        query = query.filter(AuditLog.timestamp >= start)
    if end:
        query = query.filter(AuditLog.timestamp < end + timedelta(days=1))
    if text:
        pattern = admin_like_pattern(text)
        query = query.filter(
            or_(
                func.lower(AuditLog.event_type).like(pattern, escape="\\"),
                func.lower(AuditLog.resource_id).like(pattern, escape="\\"),
                func.lower(AuditLog.ip_address).like(pattern, escape="\\"),
            )
        )
    return query


def audit_event_type_options() -> list[str]:
    """Distinct event types for the filter, cached per app for 5 minutes (the
    DISTINCT scan is expensive on a large audit table)."""
    cache = current_app.extensions.setdefault("audit_event_types_cache", {"at": 0.0, "types": []})
    if not cache["types"] or time.monotonic() - cache["at"] > 300:
        cache["types"] = [
            row[0] for row in db.session.query(AuditLog.event_type).distinct().order_by(AuditLog.event_type).all()
        ]
        cache["at"] = time.monotonic()
    return cache["types"]


def audit_row_views(events) -> list[dict]:
    """Display data per audit row: masked user/IP/details, one user query."""
    ids = {e.user_id for e in events if e.user_id}
    emails = {u.id: u.email for u in User.query.filter(User.id.in_(ids)).all()} if ids else {}
    rows = []
    for e in events:
        if e.user_id and e.user_id in emails:
            user_label, user_id = mask_email(emails[e.user_id]), e.user_id
        elif e.user_id:
            user_label, user_id = f"Deleted user #{e.user_id}", None
        elif e.event_type in ("account_deleted", "admin_user_deleted"):
            user_label, user_id = "Deleted user", None
        else:
            user_label, user_id = "Visitor / system", None
        rows.append({
            "event": e,
            "user_label": user_label,
            "user_id": user_id,
            "ip": mask_ip(e.ip_address),
            "details": audit_details_text(e.event_type, e.details),
        })
    return rows


ADMIN_FAILED_JOBS_WINDOW_DAYS = 7


def admin_nav_counts() -> dict[str, int]:
    """Failed/pending job counts for the admin sidebar badge. One small query,
    memoised per request, shared by every admin render (list and detail pages)
    and never raising into a page render.

    "Failed" means *needs action now*: a conversion job (model upload/replace,
    the ones that leave a user without a model) that failed within the last
    ``ADMIN_FAILED_JOBS_WINDOW_DAYS``. Counting every failure ever kept the
    badge orange forever; optional jobs (poster, metrics, mirror retry) never
    fail a model and are listed on the jobs page instead. The overview's
    "Needs attention" alert uses the same number."""
    cached = getattr(g, "_admin_nav_counts", None)
    if cached is None:
        cached = {"failed_jobs": 0, "pending_jobs": 0}
        failed_since = datetime.now(UTC) - timedelta(days=ADMIN_FAILED_JOBS_WINDOW_DAYS)
        try:
            for status, count in (
                db.session.query(ConversionJob.status, func.count(ConversionJob.id))
                .filter(
                    or_(
                        ConversionJob.status == "pending",
                        and_(
                            ConversionJob.status == "failed",
                            ConversionJob.job_type.in_(("model_upload", "model_replace")),
                            func.coalesce(ConversionJob.finished_at, ConversionJob.created_at) >= failed_since,
                        ),
                    )
                )
                .group_by(ConversionJob.status)
                .all()
            ):
                cached[f"{status}_jobs"] = int(count or 0)
        except SQLAlchemyError:
            db.session.rollback()
        g._admin_nav_counts = cached
    return cached


def admin_chip_class(value) -> str:
    """Map an admin status/label string to a status-chip color modifier."""
    key = (value or "").strip().lower()
    if key in _ADMIN_CHIP_GOOD:
        return "is-ready"
    if key in _ADMIN_CHIP_WARN:
        return "is-queued"
    if key in _ADMIN_CHIP_BAD:
        return "is-failed"
    return ""


def _model_glb_candidate_paths(model: Model3D) -> list[str]:
    paths: list[str] = []
    if model.glb_path:
        paths.append(model.glb_path)
        if not os.path.isabs(model.glb_path):
            paths.append(os.path.join(current_app.config["CONVERTED_FOLDER"], model.glb_path))
    if model.storage_key:
        paths.append(os.path.join(current_app.config["CONVERTED_FOLDER"], model.storage_key))
    return paths


def _glb_dimensions_from_accessors(glb_path: str) -> list[float] | None:
    """Read bounding-box extents (in GLB units) from POSITION accessor min/max,
    applying node world transforms. Works even on Draco-compressed geometry,
    since accessor min/max are preserved in the glTF JSON regardless of
    geometry compression. Returns [x, y, z] extents or None.
    """
    try:
        import numpy as np
        import pygltflib

        gltf = pygltflib.GLTF2().load(glb_path)
        if not gltf or not gltf.meshes:
            return None

        def node_local_matrix(node) -> "np.ndarray":
            if node.matrix:
                # glTF stores matrices column-major; reshape and transpose.
                return np.array(node.matrix, dtype=float).reshape(4, 4).T
            m = np.identity(4)
            if node.scale:
                m[0, 0], m[1, 1], m[2, 2] = node.scale
            t = np.identity(4)
            if node.translation:
                t[:3, 3] = node.translation
            r = np.identity(4)
            if node.rotation:
                x, y, z, w = node.rotation
                r[:3, :3] = [
                    [1 - 2 * (y * y + z * z), 2 * (x * y - z * w), 2 * (x * z + y * w)],
                    [2 * (x * y + z * w), 1 - 2 * (x * x + z * z), 2 * (y * z - x * w)],
                    [2 * (x * z - y * w), 2 * (y * z + x * w), 1 - 2 * (x * x + y * y)],
                ]
            return t @ r @ m

        world_min = np.array([np.inf, np.inf, np.inf])
        world_max = np.array([-np.inf, -np.inf, -np.inf])

        scene = gltf.scenes[gltf.scene or 0] if gltf.scenes else None
        roots = scene.nodes if scene else list(range(len(gltf.nodes or [])))

        stack = [(idx, np.identity(4)) for idx in roots]
        while stack:
            idx, parent = stack.pop()
            node = gltf.nodes[idx]
            world = parent @ node_local_matrix(node)
            if node.mesh is not None:
                mesh = gltf.meshes[node.mesh]
                for prim in mesh.primitives:
                    pos = prim.attributes.POSITION
                    if pos is None:
                        continue
                    acc = gltf.accessors[pos]
                    if not acc.min or not acc.max:
                        continue
                    lo, hi = acc.min[:3], acc.max[:3]
                    corners = np.array([
                        [lo[0], lo[1], lo[2], 1], [hi[0], lo[1], lo[2], 1],
                        [lo[0], hi[1], lo[2], 1], [hi[0], hi[1], lo[2], 1],
                        [lo[0], lo[1], hi[2], 1], [hi[0], lo[1], hi[2], 1],
                        [lo[0], hi[1], hi[2], 1], [hi[0], hi[1], hi[2], 1],
                    ], dtype=float)
                    transformed = (world @ corners.T).T[:, :3]
                    world_min = np.minimum(world_min, transformed.min(axis=0))
                    world_max = np.maximum(world_max, transformed.max(axis=0))
            for child in (node.children or []):
                stack.append((child, world))

        if not np.all(np.isfinite(world_min)) or not np.all(np.isfinite(world_max)):
            return None
        return [float(axis) for axis in (world_max - world_min)]
    except Exception:
        logger.warning("Accessor-based dimension read failed for %s", glb_path, exc_info=True)
        return None


def compute_glb_dimensions_cm(glb_path: str | None) -> str | None:
    """Measure a GLB's bounding-box extents and return a formatted string like
    "12.3 x 4.5 x 6.7 cm", or None if it cannot be measured.

    Tries trimesh first (accurate for uncompressed GLBs), then falls back to
    reading POSITION accessor min/max — which survives Draco compression, so
    optimized GLBs and previously-stored models can still be measured.
    """
    if not glb_path or not os.path.exists(glb_path):
        return None

    extents = None
    try:
        import trimesh

        loaded = trimesh.load(glb_path, force="scene")
        bounds = getattr(loaded, "bounds", None)
        if bounds is not None:
            candidate = [float(axis) for axis in (bounds[1] - bounds[0])]
            if candidate and max(candidate) > 0:
                extents = candidate
    except Exception:
        logger.info("trimesh could not measure %s; trying accessor min/max", glb_path)

    if extents is None:
        extents = _glb_dimensions_from_accessors(glb_path)

    if not extents or max(extents) <= 0:
        return None
    extents_cm = [axis * 100 for axis in extents]
    return " x ".join(f"{axis:.1f}" for axis in extents_cm) + " cm"


def format_model_dimensions_cm(model: Model3D | None) -> str:
    if not model:
        return "Not measured"
    if getattr(model, "dimensions_cm", None):
        return model.dimensions_cm
    glb_path = next((path for path in _model_glb_candidate_paths(model) if path and os.path.exists(path)), None)
    measured = compute_glb_dimensions_cm(glb_path)
    if measured:
        try:
            model.dimensions_cm = measured
            db.session.commit()
        except Exception:
            db.session.rollback()
        return measured
    return "Not measured"


def human_scale_reference(dimensions_cm: str | None) -> str | None:
    """Return a real-world size reference like '~ credit card (8.5 cm)'."""
    if not dimensions_cm:
        return None
    try:
        parts = dimensions_cm.replace(" cm", "").split(" x ")
        longest = max(float(p.strip()) for p in parts)
    except (ValueError, TypeError):
        return None
    references = [
        (0.5, "grain of rice"),
        (1.5, "fingernail"),
        (3.0, "coin"),
        (5.0, "thumb"),
        (8.5, "credit card"),
        (15.0, "hand span"),
        (22.0, "A5 paper"),
        (30.0, "ruler"),
        (45.0, "laptop"),
        (60.0, "desk width"),
        (100.0, "arm span"),
        (180.0, "human height"),
    ]
    best = None
    best_dist = float("inf")
    for ref_cm, ref_name in references:
        dist = abs(longest - ref_cm)
        if dist < best_dist:
            best_dist = dist
            best = (ref_cm, ref_name)
    if best:
        return f"≈ {best[1]} ({best[0]} cm)"
    return None


def configured_admin_emails(app: Flask | None = None) -> set[str]:
    source = (app or current_app).config.get("ADMIN_EMAILS", [])
    if isinstance(source, str):
        source = source.split(",")
    return {str(email).strip().lower() for email in source if str(email).strip()}


def user_is_configured_admin(user: User | None, app: Flask | None = None) -> bool:
    if not user or not getattr(user, "email", None):
        return False
    target = app or current_app
    # Only a confirmed address counts (see auth._apply_configured_admin).
    if target.config.get("REQUIRE_EMAIL_VERIFICATION", True) and user.email_verified_at is None:
        return False
    return user.email.strip().lower() in configured_admin_emails(app)


def sync_configured_admins(app: Flask) -> None:
    emails = configured_admin_emails(app)
    if not emails:
        return
    try:
        users = [
            user
            for user in User.query.filter(func.lower(User.email).in_(emails), User.is_admin.is_(False)).all()
            if user_is_configured_admin(user, app)
        ]
        for user in users:
            user.is_admin = True
        if users:
            db.session.commit()
            logger.info("Promoted %s configured admin user(s).", len(users))
    except SQLAlchemyError:
        db.session.rollback()
        logger.exception("Could not sync configured admin users")


def seed_license_plans(app: Flask) -> None:
    """Idempotent: insert a license_plans row for any Python-fallback key that
    doesn't have one yet. Never touches a key that already has a row, so an
    admin's prior edits survive every restart. Mirrors sync_configured_admins.
    """
    from licensing import default_license_plans, refresh_license_plan_cache

    try:
        existing_rows = {row.key: row for row in LicensePlanConfig.query.all()}
        existing = set(existing_rows)
        to_insert = [
            LicensePlanConfig(
                key=plan.key,
                label=plan.label,
                price_usd_cents=int(round(plan.price_usd * 100)),
                duration_days=plan.duration_days,
                storage_limit_bytes=plan.storage_limit_bytes,
                is_purchasable=plan.is_purchasable,
                max_models_per_project=plan.max_models_per_project,
                features=sorted(plan.features),
            )
            for key, plan in default_license_plans().items()
            if key not in existing
        ]
        if to_insert:
            db.session.add_all(to_insert)
            logger.info("Seeded %s license plan row(s): %s", len(to_insert), [p.key for p in to_insert])
        # One-time compatibility backfill for rows created before capability
        # controls existed. An explicit [] remains an intentional admin choice.
        defaults = default_license_plans()
        backfilled = False
        for key, row in existing_rows.items():
            if row.features is None and key in defaults:
                row.features = sorted(defaults[key].features)
                row.max_models_per_project = defaults[key].max_models_per_project
                backfilled = True
        if to_insert or backfilled:
            db.session.commit()
    except SQLAlchemyError:
        db.session.rollback()
        logger.exception("Could not seed license plan rows")
    refresh_license_plan_cache()


def seed_builtin_blog_posts(app: Flask) -> None:
    """Idempotent: insert a blog_posts row for any built-in code post (see
    blog_content.py) whose slug has no DB row yet, so the launch articles are
    editable from the admin panel like any other post. Never touches a slug
    that already has a row, so an admin's edits (or a deliberate delete)
    survive every restart — mirrors seed_license_plans.

    A seeded row nobody has edited (``updated_at`` still equals ``created_at``)
    is refreshed from the code post instead, so later changes to a built-in
    article (wording, figures) reach the live blog.
    """
    try:
        _refresh_unedited_builtin_blog_posts()
        existing = {slug for (slug,) in db.session.query(BlogPost.slug).all()} | deleted_builtin_blog_slugs()
        to_insert = [
            BlogPost(
                slug=p["slug"],
                title=p["title"],
                description=p.get("description"),
                body=p["body"],
                tags=", ".join(p.get("tags") or []) or None,
                persona=p.get("persona"),
                author=p.get("author") or "AcademicAR Team",
                read_minutes=p.get("read_minutes"),
                is_published=True,
                created_at=datetime.strptime(p["date"], "%Y-%m-%d").replace(tzinfo=UTC),
                updated_at=datetime.strptime(p["date"], "%Y-%m-%d").replace(tzinfo=UTC),
            )
            for p in get_all_posts()
            if p["slug"] not in existing
        ]
        if to_insert:
            db.session.add_all(to_insert)
            db.session.commit()
            logger.info("Seeded %s built-in blog post row(s): %s", len(to_insert), [p.slug for p in to_insert])
    except SQLAlchemyError:
        db.session.rollback()
        logger.exception("Could not seed built-in blog post rows")


def _refresh_unedited_builtin_blog_posts() -> None:
    code_posts = {p["slug"]: p for p in get_all_posts()}
    rows = BlogPost.query.filter(BlogPost.slug.in_(code_posts)).all()
    changed = []
    for row in rows:
        if row.updated_at != row.created_at:
            continue  # edited (or published/unpublished) from the admin panel
        p = code_posts[row.slug]
        fields = {
            "title": p["title"],
            "description": p.get("description"),
            "body": p["body"],
            "tags": ", ".join(p.get("tags") or []) or None,
            "persona": p.get("persona"),
            "read_minutes": p.get("read_minutes"),
        }
        if all(getattr(row, k) == v for k, v in fields.items()):
            continue
        # A bulk UPDATE with an explicit updated_at skips the column's onupdate,
        # so the row still counts as unedited next time.
        BlogPost.query.filter_by(id=row.id).update(
            {**fields, "updated_at": row.created_at}, synchronize_session=False
        )
        changed.append(row.slug)
    if changed:
        db.session.commit()
        logger.info("Refreshed %s unedited built-in blog post row(s): %s", len(changed), changed)


def day_label(value: datetime) -> str:
    return value.strftime("%m-%d")


def month_label(value: datetime) -> str:
    return value.strftime("%Y-%m")


def paid_revenue_by_currency(*filters) -> dict[str, int]:
    """Paid Payment totals (minor units) per currency. Amounts in different
    currencies (USD self-serve checkouts, TRY institution contracts) must
    never be added together."""
    rows = (
        db.session.query(Payment.currency, func.coalesce(func.sum(Payment.amount_kurus), 0))
        .filter(Payment.status == "paid", *filters)
        .group_by(Payment.currency)
        .all()
    )
    totals = {}
    for currency, amount in rows:
        key = (currency or current_app.config.get("PAYMENT_CURRENCY") or "USD").upper()
        totals[key] = totals.get(key, 0) + int(amount or 0)
    return totals


def format_money_by_currency(totals: dict[str, int] | None) -> str:
    """"2586.51 USD · 25000.00 TRY" (or "0.00 <site currency>")."""
    if not totals or not any(totals.values()):
        return f"0.00 {current_app.config.get('PAYMENT_CURRENCY', 'USD')}"
    return " · ".join(f"{amount / 100:.2f} {currency}" for currency, amount in sorted(totals.items()) if amount)


def last_n_month_starts(now: datetime, count: int) -> list[datetime]:
    """First day of each of the last ``count`` calendar months, oldest first
    (stepping by 31 days skipped and repeated months)."""
    year, month = now.year, now.month
    starts = []
    for _ in range(count):
        starts.append(now.replace(year=year, month=month, day=1, hour=0, minute=0, second=0, microsecond=0))
        month -= 1
        if month == 0:
            year, month = year - 1, 12
    return list(reversed(starts))


def scan_folder_size(path: str) -> tuple[int, int]:
    total_size = 0
    total_files = 0
    if not path or not os.path.exists(path):
        return total_size, total_files
    for root, _, files in os.walk(path):
        for filename in files:
            file_path = os.path.join(root, filename)
            try:
                total_size += os.path.getsize(file_path)
                total_files += 1
            except OSError:
                continue
    return total_size, total_files


# converted folder -> (time.monotonic(), leftover_models, storage_breakdown)
_ADMIN_FILE_SCAN_CACHE: dict[str, tuple] = {}
ADMIN_FILE_SCAN_CACHE_SECONDS = 300


MODEL_ID_PATTERN = re.compile(r"[0-9a-f]{8}(-[0-9a-f]{4}){3}-[0-9a-f]{12}")
# An upload writes its folder before its row: leave anything recent alone.
LEFTOVER_MIN_AGE_SECONDS = 24 * 3600


def find_leftover_models(app: Flask) -> list[dict]:
    """Files under ``uploads/``, ``converted/`` and ``qr_codes/`` whose model row
    is gone (deleted before deletes took every file along), largest first.
    Models of a deleted project still have their row, so they are never listed."""
    paths: dict[str, list[str]] = {}
    for key, prefix, suffix in (("UPLOAD_FOLDER", "", ""), ("CONVERTED_FOLDER", "", ""), ("QR_FOLDER", "qr_", ".png")):
        folder = app.config[key]
        for entry in os.listdir(folder) if os.path.isdir(folder) else ():
            model_id = entry.removeprefix(prefix).removesuffix(suffix)
            if entry == f"{prefix}{model_id}{suffix}" and MODEL_ID_PATTERN.fullmatch(model_id):
                paths.setdefault(model_id, []).append(os.path.join(folder, entry))
    for (model_id,) in db.session.query(Model3D.id).all():
        paths.pop(model_id, None)
    leftovers = []
    for model_id, found in paths.items():
        files = [path for path in found if os.path.isfile(path)]
        files += [os.path.join(root, name) for path in found for root, _, names in os.walk(path) for name in names]
        try:
            modified = max(_newest_mtime(path) for path in found)
            size = sum(os.path.getsize(path) for path in files)
        except OSError:
            continue
        if modified > time.time() - LEFTOVER_MIN_AGE_SECONDS:
            continue
        originals = sorted(os.path.basename(path) for path in files if path.startswith(os.path.join(app.config["UPLOAD_FOLDER"], "")))
        leftovers.append({
            "id": model_id,
            "name": originals[0] if originals else model_id,
            "paths": found,
            "files": len(files),
            "size": size,
            "modified": datetime.fromtimestamp(modified, UTC),
        })
    return sorted(leftovers, key=lambda item: -item["size"])


def _describe_cli_resolution(command: list[str]) -> dict:
    """Side-effect-free presence check for a converter CLI: does the resolved
    command point at a local file, or would it fall through to an on-demand
    `npx` fetch? Never executes the command, so this can never hang or make a
    network call — unlike an actual `--version` invocation would if the
    package isn't cached locally.
    """
    if not command:
        return {"available": False, "mode": "missing", "detail": "not configured"}
    if command[0] == "npx":
        # Not installed locally, but runnable on demand: not "missing".
        return {
            "available": False,
            "mode": "npx",
            "detail": f"npx fallback (not installed locally): {' '.join(command)}",
        }
    target = command[-1]
    available = os.path.isfile(target) or bool(shutil.which(command[0]))
    return {"available": available, "mode": "local" if available else "missing", "detail": " ".join(command)}


def _admin_system_health() -> dict:
    """Read-only, side-effect-free dependency + worker-liveness snapshot for
    the admin System Health page. Deliberately does not run any subprocess
    (unlike /admin/ar-doctor's live GLB->USDZ test) so this is safe and fast
    to compute on every page visit.
    """
    from converters.external_converter import FBXConverter, OBJConverter
    from converters.glb_optimize import _find_cli as find_gltf_transform_cli

    blender_path = shutil.which("blender")
    oldest_pending = (
        ConversionJob.query.filter_by(status="pending").order_by(ConversionJob.created_at.asc()).first()
    )
    oldest_pending_age_seconds = None
    if oldest_pending and oldest_pending.created_at:
        oldest_pending_age_seconds = int(
            (datetime.now(UTC) - oldest_pending.created_at.replace(tzinfo=UTC)).total_seconds()
        )
    completed_recent = (
        ConversionJob.query.filter(
            ConversionJob.status == "completed",
            ConversionJob.started_at.isnot(None),
            ConversionJob.finished_at.isnot(None),
        )
        .order_by(ConversionJob.finished_at.desc())
        .limit(20)
        .all()
    )
    durations = [
        (job.finished_at - job.started_at).total_seconds()
        for job in completed_recent
        if job.finished_at and job.started_at and job.finished_at >= job.started_at
    ]
    avg_recent_seconds = int(sum(durations) / len(durations)) if durations else None
    return {
        "blender": {
            "available": bool(blender_path),
            "mode": "local" if blender_path else "missing",
            "detail": blender_path or "not on PATH",
        },
        "disk": storage_disk_status(current_app),
        "gltf_transform": _describe_cli_resolution(find_gltf_transform_cli()),
        "obj2gltf": _describe_cli_resolution(OBJConverter()._command()),
        "fbx2gltf": _describe_cli_resolution(FBXConverter()._command()),
        "oldest_pending_age_seconds": oldest_pending_age_seconds,
        "avg_recent_job_seconds": avg_recent_seconds,
        "pending_job_count": ConversionJob.query.filter_by(status="pending").count(),
        # Same threshold /health/worker uses to report a stalled worker.
        "worker_stalled": (
            oldest_pending_age_seconds is not None
            and oldest_pending_age_seconds > worker_stall_minutes() * 60
        ),
    }


def backup_folder(app: Flask) -> str:
    path = os.path.join(app.config["STORAGE_ROOT"], "admin_backups")
    os.makedirs(path, exist_ok=True)
    return path


def list_backup_archives(app: Flask) -> list[dict]:
    folder = backup_folder(app)
    backups = []
    for filename in os.listdir(folder):
        if not filename.endswith(".zip"):
            continue
        file_path = os.path.join(folder, filename)
        try:
            stat = os.stat(file_path)
        except OSError:
            continue
        backups.append(
            {
                "filename": filename,
                "size": stat.st_size,
                "created_at": datetime.fromtimestamp(stat.st_mtime, UTC),
            }
        )
    return sorted(backups, key=lambda item: item["created_at"], reverse=True)


def iter_backup_files(folder: str):
    """Files of ``folder`` that belong in a backup. Conversion scratch (medical
    ``.medical*`` work dirs, ``*.step-tmp.glb``, ``*.optimized.glb``) and
    ``_replace_*`` staging dirs are transient, can be huge, and are skipped."""
    if not folder or not os.path.exists(folder):
        return
    for root, dirs, files in os.walk(folder):
        dirs[:] = [d for d in dirs if not d.startswith((".medical", "_replace_"))]
        for filename in files:
            if filename.endswith((".step-tmp.glb", ".optimized.glb")):
                continue
            yield os.path.join(root, filename)


def add_folder_to_zip(zip_file: zipfile.ZipFile, folder: str, archive_prefix: str) -> int:
    added = 0
    for file_path in iter_backup_files(folder):
        arcname = os.path.join(archive_prefix, os.path.relpath(file_path, folder))
        zip_file.write(file_path, arcname)
        drop_page_cache(file_path)
        added += 1
    return added


def estimate_backup_size(app: Flask) -> int:
    """Upper bound (no compression) of the next archive: every file it will
    include plus the SQLite database file."""
    total = 0
    for key in ("UPLOAD_FOLDER", "CONVERTED_FOLDER", "QR_FOLDER", "PDF_FOLDER", "BLOG_IMAGE_FOLDER", "INSTITUTION_LOGO_FOLDER"):
        for file_path in iter_backup_files(app.config[key]):
            try:
                total += os.path.getsize(file_path)
            except OSError:
                continue
    db_uri = app.config.get("SQLALCHEMY_DATABASE_URI", "")
    if db_uri.startswith("sqlite:///"):
        try:
            total += os.path.getsize(db_uri.replace("sqlite:///", "", 1))
        except OSError:
            pass
    return total


class BackupSkippedLowDisk(Exception):
    """The archive would not fit with STORAGE_MIN_FREE_BYTES to spare."""


def _dump_postgres_into_zip(zip_file: zipfile.ZipFile, db_uri: str) -> bool:
    """Best-effort ``pg_dump`` of a PostgreSQL database into the backup archive.

    Returns True only when a SQL dump was actually written. Never raises: a
    non-PostgreSQL URI, a missing ``pg_dump`` binary, or a failed dump just logs
    and returns False so the rest of the backup (files) still completes. The
    dump is a plain-text ``pg_restore``/``psql``-loadable SQL script.
    """
    if "postgres" not in db_uri:
        return False
    # SQLAlchemy uses a driver-qualified scheme (postgresql+psycopg://); pg_dump
    # needs a plain libpq URL.
    libpq_url = re.sub(r"^postgres(?:ql)?\+\w+://", "postgresql://", db_uri)
    pg_dump = shutil.which("pg_dump")
    if not pg_dump:
        logger.warning("pg_dump not found on PATH; database NOT included in backup")
        return False
    tmp_path = None
    try:
        with tempfile.NamedTemporaryFile(suffix=".sql", delete=False) as tmp:
            tmp_path = tmp.name
        result = subprocess.run(
            [pg_dump, "--no-owner", "--no-privileges", "--file", tmp_path, libpq_url],
            capture_output=True,
            text=True,
            timeout=300,
        )
        if result.returncode != 0:
            logger.warning("pg_dump failed (rc=%s): %s", result.returncode, result.stderr.strip())
            return False
        zip_file.write(tmp_path, "database/postgres_dump.sql")
        logger.info("pg_dump included in backup archive")
        return True
    except Exception:
        logger.warning("pg_dump errored; database NOT included in backup", exc_info=True)
        return False
    finally:
        if tmp_path and os.path.exists(tmp_path):
            try:
                os.remove(tmp_path)
            except OSError:
                pass


def create_backup_archive(app: Flask, created_by_user_id: int | None = None, reason: str = "manual") -> str:
    folder = backup_folder(app)
    estimated = estimate_backup_size(app)
    min_free = int(app.config.get("STORAGE_MIN_FREE_BYTES") or 0)
    free = shutil.disk_usage(folder).free
    if free < estimated + min_free:
        details = {
            "reason": reason,
            "estimated_bytes": estimated,
            "free_bytes": free,
            "min_free_bytes": min_free,
            "required_bytes": estimated + min_free,
        }
        logger.error(
            "Backup skipped, not enough free disk: archive needs ~%d bytes + %d reserve, %d free",
            estimated, min_free, free,
        )
        log_audit("admin_backup_skipped_low_disk", user_id=created_by_user_id, details=details)
        raise BackupSkippedLowDisk(f"{free} bytes free, {estimated + min_free} required")
    timestamp = datetime.now(UTC).strftime("%Y%m%d-%H%M%S")
    filename = f"academic_ar_backup_{timestamp}.zip"
    archive_path = os.path.join(folder, filename)
    # Written under a temporary name and renamed when complete, so the admin
    # backups page (which lists *.zip) never offers a half-written archive.
    partial_path = archive_path + ".partial"
    for leftover in os.listdir(folder):
        if leftover.endswith(".zip.partial"):  # from a worker killed mid-backup
            try:
                os.remove(os.path.join(folder, leftover))
            except OSError:
                pass
    manifest_lines = [
        "format_version=1",
        f"created_at={datetime.now(UTC).isoformat()}",
        f"created_by_user_id={created_by_user_id or ''}",
        f"reason={reason}",
        f"site_url={app.config.get('SITE_URL', '')}",
    ]
    qr_manifest = []
    for qr in QRLink.query.order_by(QRLink.created_at.asc()).all():
        qr_manifest.append(
            f"{qr.public_id}\t{qr.status}\t{model_resolver_url(qr.model)}\t{qr.model_id}\t{qr.target_type}"
        )
    try:
        with zipfile.ZipFile(partial_path, "w", zipfile.ZIP_DEFLATED) as zip_file:
            db_uri = app.config.get("SQLALCHEMY_DATABASE_URI", "")
            if db_uri.startswith("sqlite:///"):
                db_path = db_uri.replace("sqlite:///", "", 1)
                if os.path.exists(db_path):
                    zip_file.write(db_path, "database/academic_ar.db")
                    manifest_lines.append("database=sqlite")
            elif _dump_postgres_into_zip(zip_file, db_uri):
                manifest_lines.append("database=postgres_dump")
            else:
                manifest_lines.append("database=unavailable")
            manifest_lines.append(f"uploads_files={add_folder_to_zip(zip_file, app.config['UPLOAD_FOLDER'], 'uploads')}")
            manifest_lines.append(f"converted_files={add_folder_to_zip(zip_file, app.config['CONVERTED_FOLDER'], 'converted')}")
            manifest_lines.append(f"qr_files={add_folder_to_zip(zip_file, app.config['QR_FOLDER'], 'qr_codes')}")
            manifest_lines.append(f"pdf_files={add_folder_to_zip(zip_file, app.config['PDF_FOLDER'], 'pdfs')}")
            manifest_lines.append(f"blog_image_files={add_folder_to_zip(zip_file, app.config['BLOG_IMAGE_FOLDER'], 'blog_images')}")
            manifest_lines.append(f"institution_logo_files={add_folder_to_zip(zip_file, app.config['INSTITUTION_LOGO_FOLDER'], 'institution_logos')}")
            zip_file.writestr("manifest.txt", "\n".join(manifest_lines) + "\n")
            zip_file.writestr("qr_links.tsv", "public_id\tstatus\tresolver_url\tmodel_id\ttarget_type\n" + "\n".join(qr_manifest) + "\n")
        os.replace(partial_path, archive_path)
        drop_page_cache(archive_path, flush=True)
    except Exception:
        # A half-written archive (typically ENOSPC) would only eat more disk.
        try:
            os.remove(partial_path)
        except OSError:
            pass
        raise
    _record_backup_in_index(app, filename)
    log_audit(
        "admin_backup_created",
        user_id=created_by_user_id,
        resource_id=filename,
        details={"reason": reason, "filename": filename},
    )
    mirror_backup_archive(app, filename)
    return filename


BACKUP_MIRROR_ATTEMPTS = 3
BACKUP_MIRROR_RETRY_SECONDS = 30
BACKUP_UNMIRRORED_SUFFIX = ".unmirrored"


def unmirrored_backup_archives(app: Flask) -> list[str]:
    """Archives on the volume whose offsite upload has not succeeded yet
    (marked by an empty ``<archive>.unmirrored`` file next to them)."""
    folder = backup_folder(app)
    names = []
    for entry in os.listdir(folder):
        if entry.endswith(BACKUP_UNMIRRORED_SUFFIX):
            name = entry[: -len(BACKUP_UNMIRRORED_SUFFIX)]
            if os.path.isfile(os.path.join(folder, name)):
                names.append(name)
    return sorted(names)


def mirror_backup_archive(app: Flask, filename: str, attempts: int | None = None, audit: bool = True) -> bool:
    """Upload one archive to the offsite mirror, synchronously and with
    retries (a multi-GB upload to B2/R2 is regularly cut mid-transfer). Until
    it succeeds the archive carries an ``.unmirrored`` marker, which keeps it
    on the volume (prune_backup_archives) and queues it for the worker's
    retry_unmirrored_backups. True when offsite or when no mirror is set up."""
    if not r2_mirror_enabled():
        return True
    path = os.path.join(backup_folder(app), filename)
    marker = path + BACKUP_UNMIRRORED_SUFFIX
    try:
        open(marker, "a").close()
    except OSError:
        logger.warning("Could not mark backup %s as unmirrored", filename, exc_info=True)
    _make_offsite_room(app, filename)
    attempts = attempts or BACKUP_MIRROR_ATTEMPTS
    for attempt in range(attempts):
        if mirror_file_sync(path, f"admin_backups/{filename}"):
            try:
                os.remove(marker)
            except OSError:
                pass
            return True
        if attempt + 1 < attempts:
            time.sleep(BACKUP_MIRROR_RETRY_SECONDS)
    logger.warning("Backup %s is not in the offsite mirror yet; it stays on the volume and will be retried", filename)
    if audit:
        log_audit("admin_backup_mirror_failed", resource_id=filename, details={"filename": filename})
    return False


# Newest archives always kept offsite, however full the account is.
BACKUP_OFFSITE_MIN_KEEP = 2


def _make_offsite_room(app: Flask, filename: str) -> None:
    """Delete the oldest offsite archives until the whole bucket plus
    ``filename`` fits BACKUP_OFFSITE_CAPACITY_BYTES. Going by size, not by
    refused uploads, matters: Backblaze checks the cap about once a day, so an
    upload can still be refused for hours after room was made, and must not
    cost more archives. Keeps the newest BACKUP_OFFSITE_MIN_KEEP, never deletes
    an archive newer than ``filename``, and nothing if the bucket cannot be
    listed."""
    capacity = int(app.config.get("BACKUP_OFFSITE_CAPACITY_BYTES") or 0)
    if capacity <= 0:
        return
    new_key = f"admin_backups/{filename}"
    try:
        objects = [row for row in list_offsite_objects("") if row["Key"] != new_key]
        total = sum(row["Size"] or 0 for row in objects) + os.path.getsize(os.path.join(backup_folder(app), filename))
        # Archive names carry their UTC time, so they sort by age.
        archives = sorted(
            (row for row in objects if row["Key"].startswith("admin_backups/") and row["Key"].endswith(".zip")),
            key=lambda row: row["Key"],
        )
        for row in archives[:-BACKUP_OFFSITE_MIN_KEEP]:
            if total <= capacity or row["Key"] > new_key:
                break
            delete_all_versions(row["Key"])
            total -= row["Size"] or 0
            name = row["Key"].rsplit("/", 1)[-1]
            logger.info("Deleted the oldest offsite backup %s to make room for %s", name, filename)
            log_audit("admin_backup_offsite_rotated", resource_id=name, details={"deleted": name, "for": filename})
    except Exception:
        logger.warning("Could not make room in the offsite mirror", exc_info=True)


OFFSITE_PURGE_INTERVAL_SECONDS = 6 * 3600
_last_offsite_purge: list[float] = []


def purge_offsite_space(force: bool = False) -> dict | None:
    """Worker: free the offsite bucket's space held by hidden/overwritten
    versions and abandoned uploads (B2 keeps them, so rotated-out backups and
    replaced model files kept filling it until uploads failed). At most every
    OFFSITE_PURGE_INTERVAL_SECONDS; None when skipped or the mirror is off."""
    if not r2_mirror_enabled():
        return None
    now = time.monotonic()
    if not force and _last_offsite_purge and now - _last_offsite_purge[-1] < OFFSITE_PURGE_INTERVAL_SECONDS:
        return None
    _last_offsite_purge[:] = [now]
    return purge_hidden_versions()


def retry_unmirrored_backups(app: Flask) -> int:
    """Worker: upload archives whose offsite copy is still missing. Returns
    how many reached the mirror."""
    folder = backup_folder(app)
    pending = unmirrored_backup_archives(app)
    for entry in os.listdir(folder):  # markers whose archive was deleted
        if entry.endswith(BACKUP_UNMIRRORED_SUFFIX) and entry[: -len(BACKUP_UNMIRRORED_SUFFIX)] not in pending:
            try:
                os.remove(os.path.join(folder, entry))
            except OSError:
                pass
    return sum(1 for name in pending if mirror_backup_archive(app, name, attempts=1, audit=False))


def ensure_daily_backup(app: Flask, created_by_user_id: int | None = None) -> str | None:
    """Make the scheduled archive when the newest one (on the volume or only
    offsite) is BACKUP_INTERVAL_DAYS (default 7) calendar days old."""
    interval = max(1, int(app.config.get("BACKUP_INTERVAL_DAYS") or 7))
    made = [item["created_at"] for item in list_backup_archives(app)] + list(_read_backup_index(app).values())
    if made and max(made).date() > (datetime.now(UTC) - timedelta(days=interval)).date():
        return None
    return create_backup_archive(app, created_by_user_id=created_by_user_id, reason="daily")


BACKUP_INDEX_FILENAME = "backup_index.json"
BACKUP_RETRY_AFTER_SECONDS = 3600
# backup folder -> time.monotonic() before which the worker will not retry a
# daily backup that failed or was skipped (it runs every BACKUP_CHECK_INTERVAL_SECONDS).
_backup_retry_not_before: dict[str, float] = {}


def backup_local_retention(app: Flask) -> int:
    """Archives kept on the volume: BACKUP_LOCAL_RETENTION_COUNT, else 2 when
    the offsite mirror holds the rest, else BACKUP_RETENTION_COUNT."""
    configured = app.config.get("BACKUP_LOCAL_RETENTION_COUNT")
    if configured is not None:
        return max(1, int(configured))
    retention = int(app.config.get("BACKUP_RETENTION_COUNT") or 14)
    return min(2, retention) if r2_mirror_enabled() else retention


def _read_backup_index(app: Flask) -> dict[str, datetime]:
    """Archive names (and creation times) the offsite mirror may hold, which
    survive the local copy being deleted."""
    try:
        with open(os.path.join(backup_folder(app), BACKUP_INDEX_FILENAME), encoding="utf-8") as handle:
            rows = json.load(handle).get("archives", [])
        return {
            row["filename"]: datetime.fromisoformat(row["created_at"]).replace(tzinfo=UTC)
            for row in rows
            if str(row.get("filename", "")).endswith(".zip")
        }
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        return {}


def _write_backup_index(app: Flask, entries: dict[str, datetime]) -> None:
    path = os.path.join(backup_folder(app), BACKUP_INDEX_FILENAME)
    rows = [
        {"filename": name, "created_at": created.astimezone(UTC).replace(tzinfo=None).isoformat()}
        for name, created in sorted(entries.items(), key=lambda item: item[1], reverse=True)
    ]
    tmp_path = path + ".tmp"
    try:
        with open(tmp_path, "w", encoding="utf-8") as handle:
            json.dump({"archives": rows}, handle)
        os.replace(tmp_path, path)
    except OSError:
        logger.warning("Could not update the backup index", exc_info=True)
        try:
            os.remove(tmp_path)
        except OSError:
            pass


def _record_backup_in_index(app: Flask, filename: str) -> None:
    entries = _read_backup_index(app)
    entries[filename] = datetime.now(UTC)
    _write_backup_index(app, entries)


def _forget_backup_in_index(app: Flask, filename: str) -> None:
    entries = _read_backup_index(app)
    if entries.pop(filename, None) is not None:
        _write_backup_index(app, entries)


def prune_backup_archives(app: Flask, keep: int | None = None, local_keep: int | None = None) -> list[str]:
    """Keep the newest ``keep`` archives (BACKUP_RETENTION_COUNT, default 14)
    in the R2/B2 mirror and the newest ``local_keep`` (backup_local_retention)
    on the volume. Older ones are deleted; names already gone locally are still
    known from the backup index so the mirror is pruned too. Returns the
    removed filenames."""
    keep = keep if keep is not None else int(app.config.get("BACKUP_RETENTION_COUNT") or 14)
    if keep < 1:
        return []
    local_keep = min(local_keep if local_keep is not None else backup_local_retention(app), keep)
    local = list_backup_archives(app)
    local_names = {item["filename"] for item in local}
    known = {item["filename"]: item["created_at"] for item in local}
    for name, created in _read_backup_index(app).items():
        known.setdefault(name, created)
    ordered = sorted(known.items(), key=lambda item: item[1], reverse=True)
    retained, expired = ordered[:keep], ordered[keep:]
    # Record the names before any local copy goes, so the mirror can still be
    # pruned later. (A failed write only costs a stale offsite copy.)
    if {name for name, _ in retained} != set(_read_backup_index(app)):
        _write_backup_index(app, dict(retained))
    removed = []
    folder = backup_folder(app)
    for name, _ in expired:
        if name in local_names:
            try:
                os.remove(os.path.join(folder, name))
            except OSError:
                logger.warning("Could not delete old backup %s", name, exc_info=True)
                continue
        mirror_delete(f"admin_backups/{name}")
        removed.append(name)
    unmirrored = set(unmirrored_backup_archives(app))
    for name, _ in retained[local_keep:]:
        # Never drop the only copy: an archive that has not reached the mirror stays.
        if name in local_names and name not in unmirrored:
            try:
                os.remove(os.path.join(folder, name))
            except OSError:
                logger.warning("Could not delete old local backup %s", name, exc_info=True)
                continue
            removed.append(name)
    if removed:
        logger.info("Pruned %d old backup archive(s): %s", len(removed), removed)
    return removed


def pending_backup_request() -> AuditLog | None:
    """The newest admin "Create backup now" request that no archive (or
    failure) has answered yet."""
    request_row = (
        AuditLog.query.filter_by(event_type="admin_backup_requested").order_by(AuditLog.timestamp.desc()).first()
    )
    if request_row is None:
        return None
    answered = AuditLog.query.filter(
        AuditLog.event_type.in_(("admin_backup_created", "admin_backup_failed", "admin_backup_skipped_low_disk")),
        AuditLog.timestamp >= request_row.timestamp,
    ).first()
    return None if answered is not None else request_row


def latest_backup_skip() -> AuditLog | None:
    """The newest "skipped, disk too full" audit row, unless a later archive
    was created since."""
    skipped = (
        AuditLog.query.filter_by(event_type="admin_backup_skipped_low_disk").order_by(AuditLog.timestamp.desc()).first()
    )
    if skipped is None:
        return None
    made = AuditLog.query.filter(
        AuditLog.event_type == "admin_backup_created", AuditLog.timestamp >= skipped.timestamp
    ).first()
    return None if made is not None else skipped


def latest_backup_failure() -> AuditLog | None:
    """The newest failed backup attempt, unless a later archive was created."""
    failed = AuditLog.query.filter_by(event_type="admin_backup_failed").order_by(AuditLog.timestamp.desc()).first()
    if failed is None:
        return None
    made = AuditLog.query.filter(
        AuditLog.event_type == "admin_backup_created", AuditLog.timestamp >= failed.timestamp
    ).first()
    return None if made is not None else failed


def run_scheduled_backups(app: Flask) -> str | None:
    """Worker entry point: apply retention, answer a pending manual request,
    otherwise make sure today's daily archive exists; then apply retention
    again. Pruning first matters: a full disk cannot take a new archive, so
    only freeing old ones can ever fix it. Zipping the database and every
    stored file is heavy, so it never runs in a web request in production.

    A daily archive that failed or was skipped for lack of space is retried at
    most once an hour; a manual request is always answered (the failure or skip
    audit row answers it)."""
    try:
        prune_backup_archives(app)
    except Exception:
        logger.exception("Backup retention pruning failed")
    request_row = pending_backup_request()
    folder = backup_folder(app)
    if request_row is None and time.monotonic() < _backup_retry_not_before.get(folder, 0.0):
        return None
    try:
        if request_row is not None:
            filename = create_backup_archive(app, created_by_user_id=request_row.user_id, reason="manual")
        else:
            filename = ensure_daily_backup(app)
    except BackupSkippedLowDisk:
        # Already logged and audited (which also answers a manual request).
        _backup_retry_not_before[folder] = time.monotonic() + BACKUP_RETRY_AFTER_SECONDS
        return None
    except Exception as exc:
        logger.exception("Backup archive failed")
        log_audit("admin_backup_failed", details={"error": f"{type(exc).__name__}: {exc}"[:300]})
        _backup_retry_not_before[folder] = time.monotonic() + BACKUP_RETRY_AFTER_SECONDS
        return None
    if filename:
        prune_backup_archives(app)
    return filename


def storage_disk_status(app: Flask) -> dict | None:
    """Total/used/free of the volume holding STORAGE_ROOT and whether it is
    low: under STORAGE_MIN_FREE_BYTES or under 10% free. None if unreadable."""
    try:
        usage = shutil.disk_usage(app.config["STORAGE_ROOT"])
    except OSError:
        return None
    min_free = int(app.config.get("STORAGE_MIN_FREE_BYTES") or 0)
    return {
        "total": usage.total,
        "used": usage.used,
        "free": usage.free,
        "free_percent": round(100 * usage.free / usage.total, 1) if usage.total else 0.0,
        "min_free_bytes": min_free,
        "below_min_free": usage.free < min_free,
        "low": usage.free < min_free or (usage.total > 0 and usage.free < usage.total * 0.10),
    }


def warn_if_storage_low(app: Flask) -> bool:
    """Worker hook (hourly): WARNING when the volume has less than
    STORAGE_MIN_FREE_BYTES free, so it shows in logs before uploads start
    being refused. Returns True when it warned."""
    status = storage_disk_status(app)
    if status is None or not status["below_min_free"]:
        return False
    logger.warning(
        "Storage volume is low: %d of %d bytes free (minimum %d). Uploads and backups will be refused; "
        "delete old backups or stale files.",
        status["free"], status["total"], status["min_free_bytes"],
    )
    return True


def _active_job_paths(app: Flask) -> list[str]:
    """Paths owned by pending/processing conversion jobs: every absolute path in
    the payload plus the per-model folders of their model ids."""
    paths: list[str] = []
    for job in ConversionJob.query.filter(ConversionJob.status.in_(("pending", "processing"))).all():
        for value in (job.payload or {}).values():
            if isinstance(value, str) and os.path.isabs(value):
                paths.append(os.path.abspath(value))
        for key in ("CONVERTED_FOLDER", "UPLOAD_FOLDER", "MEDICAL_STAGING_FOLDER"):
            paths.append(os.path.abspath(os.path.join(app.config[key], job.model_id)))
    return paths


def _newest_mtime(path: str) -> float:
    newest = os.path.getmtime(path)
    if os.path.isdir(path):
        for root, dirs, files in os.walk(path):
            for name in dirs + files:
                try:
                    newest = max(newest, os.path.getmtime(os.path.join(root, name)))
                except OSError:
                    continue
    return newest


def sweep_orphaned_temp_artifacts(app: Flask, max_age_seconds: int | None = None) -> dict:
    """Remove conversion scratch left by a worker that died mid-job, once it is
    older than TEMP_ARTIFACT_MAX_AGE_SECONDS: ``.medical*`` work dirs,
    ``*.step-tmp.glb`` and ``*.optimized.glb`` under CONVERTED_FOLDER,
    ``_replace_*`` staging dirs under UPLOAD_FOLDER, and everything in
    MEDICAL_STAGING_FOLDER (raw scans), and everything in UPLOAD_STAGING_FOLDER
    (chunked uploads nobody finished). Nothing a pending/processing job owns is
    touched. Logs counts and bytes only (staging holds patient scans)."""
    if max_age_seconds is None:
        max_age_seconds = int(app.config.get("TEMP_ARTIFACT_MAX_AGE_SECONDS") or 0)
    result = {"removed": 0, "freed_bytes": 0}
    if max_age_seconds <= 0:
        return result
    cutoff = time.time() - max_age_seconds
    candidates: set[str] = set()
    converted = app.config["CONVERTED_FOLDER"]
    if os.path.isdir(converted):
        for root, dirs, files in os.walk(converted):
            for name in [d for d in dirs if d.startswith(".medical")]:
                dirs.remove(name)
                candidates.add(os.path.join(root, name))
            candidates.update(os.path.join(root, f) for f in files if f.endswith((".step-tmp.glb", ".optimized.glb")))
    for folder, only_replace_dirs in (
        (app.config["UPLOAD_FOLDER"], True),
        (app.config["MEDICAL_STAGING_FOLDER"], False),
        (app.config["UPLOAD_STAGING_FOLDER"], False),
    ):
        if not os.path.isdir(folder):
            continue
        for name in os.listdir(folder):
            if not only_replace_dirs or name.startswith("_replace_"):
                candidates.add(os.path.join(folder, name))
    if not candidates:
        return result
    active = _active_job_paths(app)
    for path in sorted(candidates):
        candidate = os.path.abspath(path)
        if any(
            candidate == other or other.startswith(candidate + os.sep) or candidate.startswith(other + os.sep)
            for other in active
        ):
            continue
        try:
            if _newest_mtime(candidate) > cutoff:
                continue
            size = scan_folder_size(candidate)[0] if os.path.isdir(candidate) else os.path.getsize(candidate)
            if os.path.isdir(candidate):
                shutil.rmtree(candidate)
            else:
                os.remove(candidate)
        except OSError:
            logger.warning("Could not remove stale temp artifact", exc_info=True)
            continue
        result["removed"] += 1
        result["freed_bytes"] += size
    if result["removed"]:
        logger.info(
            "Swept %d temp artifact(s) older than %ds, freed %d bytes",
            result["removed"], max_age_seconds, result["freed_bytes"],
        )
    return result


def validate_secret_key(app: Flask) -> None:
    app_env = str(app.config.get("APP_ENV", "development")).lower()
    secret_key = app.config.get("SECRET_KEY")
    if app_env in {"production", "prod", "pilot"} and (
        not secret_key or secret_key == "dev-secret-change-in-production"
    ):
        raise RuntimeError("SECRET_KEY must be set for pilot/production environments.")


def ensure_sqlite_schema(app: Flask) -> None:
    """Add newer columns to legacy SQLite DBs that predate them (papers
    soft-delete columns, models.dimensions_cm).

    Idempotent: each ALTER is guarded by a PRAGMA column check, so running this
    on an already-migrated (or freshly create_all'd) database is a no-op. Only
    needed for SQLite because the corresponding Alembic migration skips
    add_column on SQLite.
    """
    if not str(app.config.get("SQLALCHEMY_DATABASE_URI", "")).startswith("sqlite"):
        return
    with db.engine.begin() as connection:
        user_columns = {row[1] for row in connection.execute(text("PRAGMA table_info(users)")).fetchall()}
        if user_columns and "email_verified_at" not in user_columns:
            # Same as migration e2f3a4b5c6d7: existing accounts count as verified.
            connection.execute(text("ALTER TABLE users ADD COLUMN email_verified_at DATETIME"))
            connection.execute(text("UPDATE users SET email_verified_at = COALESCE(created_at, CURRENT_TIMESTAMP)"))
        if user_columns and "locale" not in user_columns:
            connection.execute(text("ALTER TABLE users ADD COLUMN locale VARCHAR(5)"))
        if user_columns and "impact_report_opt_out" not in user_columns:
            connection.execute(text("ALTER TABLE users ADD COLUMN impact_report_opt_out BOOLEAN NOT NULL DEFAULT 0"))
        columns = {row[1] for row in connection.execute(text("PRAGMA table_info(papers)")).fetchall()}
        if "deleted_at" not in columns:
            connection.execute(text("ALTER TABLE papers ADD COLUMN deleted_at DATETIME"))
        if "deleted_by_user_id" not in columns:
            connection.execute(text("ALTER TABLE papers ADD COLUMN deleted_by_user_id INTEGER"))
        if "department" not in columns:
            connection.execute(text("ALTER TABLE papers ADD COLUMN department VARCHAR(120)"))
        model_columns = {row[1] for row in connection.execute(text("PRAGMA table_info(models)")).fetchall()}
        if model_columns and "dimensions_cm" not in model_columns:
            connection.execute(text("ALTER TABLE models ADD COLUMN dimensions_cm VARCHAR(50)"))
        if model_columns and "uploaded_by_user_id" not in model_columns:
            connection.execute(text("ALTER TABLE models ADD COLUMN uploaded_by_user_id INTEGER"))
        if model_columns and "layer_info" not in model_columns:
            connection.execute(text("ALTER TABLE models ADD COLUMN layer_info JSON"))
        payment_columns = {row[1] for row in connection.execute(text("PRAGMA table_info(payments)")).fetchall()}
        if payment_columns and "model_id" not in payment_columns:
            connection.execute(text("ALTER TABLE payments ADD COLUMN model_id VARCHAR(36)"))
        if payment_columns and "plan_key" not in payment_columns:
            connection.execute(text("ALTER TABLE payments ADD COLUMN plan_key VARCHAR(30)"))
        if payment_columns and "amount_before_discount" not in payment_columns:
            connection.execute(text("ALTER TABLE payments ADD COLUMN amount_before_discount INTEGER"))
        if payment_columns and "discount_amount" not in payment_columns:
            connection.execute(text("ALTER TABLE payments ADD COLUMN discount_amount INTEGER NOT NULL DEFAULT 0"))
        if payment_columns and "coupon_id" not in payment_columns:
            connection.execute(text("ALTER TABLE payments ADD COLUMN coupon_id INTEGER"))
        if payment_columns and "coupon_code" not in payment_columns:
            connection.execute(text("ALTER TABLE payments ADD COLUMN coupon_code VARCHAR(64)"))
        if payment_columns and "coupon_reservation_active" not in payment_columns:
            connection.execute(
                text("ALTER TABLE payments ADD COLUMN coupon_reservation_active BOOLEAN NOT NULL DEFAULT 0")
            )
        plan_columns = {row[1] for row in connection.execute(text("PRAGMA table_info(license_plans)")).fetchall()}
        if plan_columns and "max_models_per_project" not in plan_columns:
            connection.execute(text("ALTER TABLE license_plans ADD COLUMN max_models_per_project INTEGER"))
        if plan_columns and "features" not in plan_columns:
            connection.execute(text("ALTER TABLE license_plans ADD COLUMN features JSON"))
        coupon_columns = {row[1] for row in connection.execute(text("PRAGMA table_info(coupons)")).fetchall()}
        if coupon_columns and "reservation_count" not in coupon_columns:
            connection.execute(
                text("ALTER TABLE coupons ADD COLUMN reservation_count INTEGER NOT NULL DEFAULT 0")
            )
        user_columns = {row[1] for row in connection.execute(text("PRAGMA table_info(users)")).fetchall()}
        if user_columns and "deactivated_at" not in user_columns:
            connection.execute(text("ALTER TABLE users ADD COLUMN deactivated_at DATETIME"))
        if model_columns and "r2_mirror_failed_at" not in model_columns:
            connection.execute(text("ALTER TABLE models ADD COLUMN r2_mirror_failed_at DATETIME"))
        if model_columns and "processing_progress" not in model_columns:
            connection.execute(text("ALTER TABLE models ADD COLUMN processing_progress INTEGER"))
        if model_columns and "processing_stage" not in model_columns:
            connection.execute(text("ALTER TABLE models ADD COLUMN processing_stage VARCHAR(120)"))
        if model_columns and "viewer_lighting" not in model_columns:
            connection.execute(text("ALTER TABLE models ADD COLUMN viewer_lighting JSON"))
        if model_columns and "embed_config" not in model_columns:
            connection.execute(text("ALTER TABLE models ADD COLUMN embed_config JSON"))
        if model_columns and "sort_index" not in model_columns:
            connection.execute(text("ALTER TABLE models ADD COLUMN sort_index INTEGER"))


def _alembic_head_revision(app: Flask) -> str | None:
    """Resolve the current Alembic head revision from the migrations/ folder.

    Returns None if it cannot be determined (e.g. migrations dir missing).
    """
    try:
        from alembic.script import ScriptDirectory

        migrations_dir = os.path.join(app.root_path, "migrations")
        if not os.path.isdir(migrations_dir):
            return None
        script = ScriptDirectory(migrations_dir)
        return script.get_current_head()
    except Exception:
        logger.exception("Could not determine Alembic head revision")
        return None


def stamp_alembic_version_if_needed(app: Flask) -> None:
    """
    Stamp a non-SQLite database (e.g. PostgreSQL on Railway) with the CURRENT
    Alembic head revision when tables already exist but ``alembic_version`` is
    missing.

    The schema is bootstrapped by ``db.create_all()`` (the project's de-facto
    baseline), so it already matches the latest models. Stamping to the head
    revision — resolved dynamically instead of a hardcoded id — tells Alembic
    the DB is fully up to date and prevents ``flask db upgrade`` from trying to
    re-apply migrations whose columns/indexes already exist.
    """
    import sqlalchemy as sa
    from sqlalchemy import text
    try:
        with app.app_context():
            # Only relevant for non-SQLite databases (PostgreSQL on Railway).
            if db.engine.dialect.name == "sqlite":
                return

            inspector = sa.inspect(db.engine)
            tables = inspector.get_table_names()

            # Schema is populated but alembic_version has not been created yet.
            if "models" in tables and "alembic_version" not in tables:
                head = _alembic_head_revision(app)
                if not head:
                    logger.warning(
                        "Tables exist without alembic_version, but the Alembic head "
                        "revision could not be resolved; skipping stamp."
                    )
                    return
                logger.info(
                    "Tables found but no alembic_version table. Stamping to head '%s'...",
                    head,
                )
                with db.engine.begin() as connection:
                    connection.execute(
                        text("CREATE TABLE alembic_version (version_num VARCHAR(32) NOT NULL PRIMARY KEY)")
                    )
                    connection.execute(
                        text("INSERT INTO alembic_version (version_num) VALUES (:rev)"),
                        {"rev": head},
                    )
                logger.info("Successfully stamped alembic_version to '%s'.", head)
    except Exception as e:
        logger.error(f"Error checking or stamping alembic version: {e}")


# rate_limit_key() is imported from extensions.py.


def upload_rate_limit_value() -> str:
    limit = int(current_app.config.get("UPLOAD_RATE_LIMIT_COUNT", Config.UPLOAD_RATE_LIMIT_COUNT))
    window = int(current_app.config.get("UPLOAD_RATE_LIMIT_WINDOW", Config.UPLOAD_RATE_LIMIT_WINDOW))
    return f"{max(limit, 1)} per {max(window, 1)} seconds"


def upload_rate_limit_disabled() -> bool:
    limit = int(current_app.config.get("UPLOAD_RATE_LIMIT_COUNT", Config.UPLOAD_RATE_LIMIT_COUNT))
    window = int(current_app.config.get("UPLOAD_RATE_LIMIT_WINDOW", Config.UPLOAD_RATE_LIMIT_WINDOW))
    return limit <= 0 or window <= 0


def validate_stl_file(file_path: str) -> list[str]:
    """Return user-friendly STL validation errors before trimesh parsing."""
    if not os.path.exists(file_path) or not os.path.isfile(file_path):
        return ["STL file was not found."]

    size = os.path.getsize(file_path)
    if size == 0:
        return ["STL file is empty."]
    if size < 15:
        return ["STL file is too small or appears to be corrupted."]

    with open(file_path, "rb") as f:
        header = f.read(512)

    lower_header = header.lower()
    is_ascii_stl = lower_header.lstrip().startswith(b"solid") and (
        b"facet" in lower_header or b"endsolid" in lower_header
    )

    is_binary_stl = False
    if size >= 84:
        with open(file_path, "rb") as f:
            f.seek(80)
            triangle_count_raw = f.read(4)
        if len(triangle_count_raw) == 4:
            triangle_count = struct.unpack("<I", triangle_count_raw)[0]
            expected_size = 84 + triangle_count * 50
            is_binary_stl = triangle_count > 0 and expected_size <= size

    if not is_ascii_stl and not is_binary_stl:
        return ["STL header could not be recognized or the file is corrupted."]
    return []


ALLOWED_MODEL_FILES_MESSAGE = (
    "Accepted files: GLB, STL, OBJ, FBX, STEP/STP, or a medical scan "
    "(DICOM series as ZIP, NIfTI, NRRD, DICOM-SEG)."
)


def validate_step_file(file_path: str) -> list[str]:
    """Cheap STEP check for the upload request: the ISO-10303-21 header."""
    try:
        with open(file_path, "rb") as handle:
            head = handle.read(2048)
    except OSError:
        return ["File could not be read."]
    head = head.lstrip(b"\xef\xbb\xbf").lstrip()
    if not head.startswith(b"ISO-10303-21"):
        return ["missing the ISO-10303-21 header (export the model as STEP AP203/AP214/AP242)"]
    return []


def medical_upload_error(medical_confirm: str | None) -> str | None:
    """Medical scans need their own confirmation on top of the general one."""
    if medical_confirm != "yes":
        return (
            "For medical scans, confirm that patient-identifying information has been removed "
            "and that the result is for education and presentation, not diagnosis."
        )
    return None


def medical_neutral_name(original_name: str) -> str:
    """Neutral on-disk / stored name for a medical upload.

    Scan filenames often carry patient names (``Smith_John_CT_1970.zip``), so
    the user's filename is never stored or shown. Only the extension that
    format detection needs is kept."""
    name = (original_name or "").lower()
    ext = model_upload_extension(name)
    if ext == "nii.gz":
        return "segmentation.nii.gz"
    if ext == "nii":
        return "segmentation.nii"
    if ext == "nrrd":
        return "segmentation.seg.nrrd" if name.endswith(".seg.nrrd") else "segmentation.nrrd"
    return f"scan.{ext}"


MEDICAL_PRESET_ORDER = ("bone", "skin", "contrast", "auto")
MEDICAL_DEFAULT_NAMES = {"dicom": "CT/MR scan", "segmentation": "Segmentation"}


def normalize_medical_presets(values) -> str | None:
    """Comma-joined presets in canonical order (``"bone,skin"``, a custom HU
    threshold last: ``"bone,custom:300:900"``), or None when nothing valid was
    chosen. Accepts a list of form values or one string."""
    if isinstance(values, str):
        values = [values]
    chosen = {part.strip().lower() for value in (values or []) for part in str(value).split(",") if part.strip()}
    custom = {value for value in chosen if parse_custom_preset(value) is not None}
    if not chosen or len(custom) > 1 or not chosen - custom <= set(MEDICAL_PRESET_ORDER):
        return None
    return ",".join([name for name in MEDICAL_PRESET_ORDER if name in chosen] + sorted(custom))


def custom_threshold_error(preset: str | None, license_type: str | None) -> str | None:
    """Error when a custom HU threshold was chosen but the model's plan lacks it."""
    if not preset or "custom:" not in preset or plan_supports_feature(license_type, "custom_threshold"):
        return None
    return f"A custom threshold is not included in the {get_license_plan(license_type).label} plan. Choose a preset instead."


def medical_presets_from_form(form) -> list[str]:
    """The ``medical_preset`` checkboxes, with "custom" turned into a
    ``custom:<min>[:<max>]`` key from the HU fields. An unusable custom range
    stays the bare "custom" (rejected by normalize_medical_presets)."""
    values = [value for value in form.getlist("medical_preset") if value != "custom"]
    if "custom" in form.getlist("medical_preset"):
        low = (form.get("medical_hu_min") or "").strip()
        high = (form.get("medical_hu_max") or "").strip()
        key = f"custom:{low}" + (f":{high}" if high else "")
        values.append(key if parse_custom_preset(key) is not None else "custom")
    return values


def inspect_medical_upload(path: str, original_name: str, file_size: int, presets) -> tuple[str | None, str | None, str | None]:
    """(source_format, presets, error) for a saved medical upload. ``presets``
    is the list of chosen structures; the result is the canonical comma-joined
    string stored in the job payload."""
    if MEDICAL_UPLOAD_MAX_BYTES and file_size > MEDICAL_UPLOAD_MAX_BYTES:
        limit_mb = MEDICAL_UPLOAD_MAX_BYTES // (1024 * 1024)
        return None, None, (
            f"This scan is {file_size // (1024 * 1024)} MB; the limit is {limit_mb} MB. "
            "Upload a thicker-slice series or crop it to the region you need."
        )
    source_format, error = resolve_source_format(path, original_name)
    if error:
        return None, None, error
    if source_format != "dicom":
        return source_format, None, None
    if any(str(value).strip().lower() == "custom" for value in ([presets] if isinstance(presets, str) else presets or [])):
        return None, None, (
            f"Enter a custom threshold between {CUSTOM_HU_MIN} and {CUSTOM_HU_MAX} HU "
            "(the upper limit is optional and must be above the lower one)."
        )
    preset = normalize_medical_presets(presets)
    if preset is None:
        return None, None, "Choose what to extract from the scan (bone, skin, contrast, automatic or a custom threshold)."
    return source_format, preset, None


def validate_glb_file(file_path: str) -> list[str]:
    if not os.path.exists(file_path) or not os.path.isfile(file_path):
        return ["GLB file was not found."]
    if os.path.getsize(file_path) < 20:
        return ["GLB file is empty or too small."]
    with open(file_path, "rb") as f:
        if f.read(4) != b"glTF":
            return ["GLB header is not valid."]
    return []


def validate_pdf_file(file_path: str) -> list[str]:
    if not os.path.exists(file_path) or not os.path.isfile(file_path):
        return ["PDF file was not found."]
    if os.path.getsize(file_path) == 0:
        return ["PDF file is empty."]
    with open(file_path, "rb") as f:
        if f.read(5) != b"%PDF-":
            return ["PDF file does not appear to be a valid PDF."]
    return []


def validate_presentation_file(file_path: str, extension: str) -> list[str]:
    """Lightweight signature validation for PPT/PPTX uploads."""
    if not os.path.isfile(file_path) or os.path.getsize(file_path) == 0:
        return ["Presentation file is empty."]
    extension = extension.lower()
    with open(file_path, "rb") as source:
        signature = source.read(8)
    if extension == "ppt" and signature != bytes.fromhex("D0CF11E0A1B11AE1"):
        return ["PPT file does not have a valid PowerPoint signature."]
    if extension == "pptx":
        if not zipfile.is_zipfile(file_path):
            return ["PPTX file is not a valid Office document."]
        try:
            with zipfile.ZipFile(file_path) as archive:
                names = set(archive.namelist())
                if "[Content_Types].xml" not in names or not any(name.startswith("ppt/") for name in names):
                    return ["PPTX file does not contain a PowerPoint presentation."]
        except (OSError, zipfile.BadZipFile):
            return ["PPTX file could not be read."]
    return []


def convert_presentation_to_pdf(source_path: str, target_name: str) -> str | None:
    """Best-effort LibreOffice conversion; the source stays downloadable if unavailable."""
    executable = shutil.which("soffice") or shutil.which("libreoffice")
    if not executable:
        logger.info("LibreOffice is unavailable; skipping preview for %s", source_path)
        return None
    with tempfile.TemporaryDirectory(prefix="academicar-presentation-") as output_dir:
        try:
            result = subprocess.run(
                [executable, "--headless", "--convert-to", "pdf", "--outdir", output_dir, source_path],
                capture_output=True,
                text=True,
                timeout=120,
                check=False,
            )
        except (OSError, subprocess.TimeoutExpired):
            logger.exception("PowerPoint preview conversion failed for %s", source_path)
            return None
        generated = os.path.join(output_dir, f"{os.path.splitext(os.path.basename(source_path))[0]}.pdf")
        if result.returncode != 0 or not os.path.isfile(generated) or validate_pdf_file(generated):
            logger.warning("LibreOffice did not produce a valid PDF preview: %s", result.stderr[-500:])
            return None
        destination = os.path.join(current_app.config["PDF_FOLDER"], target_name)
        shutil.copy2(generated, destination)
        return target_name


def _article_form_rows(form, files) -> tuple[list[dict], list[str]]:
    """Parse optional repeatable article inputs while preserving row order."""
    field_names = ("article_id", "article_title", "article_authors", "article_year", "article_doi", "article_pmid", "article_abstract")
    values = {name: list(form.getlist(f"{name}[]")) for name in field_names}
    uploads = list(files.getlist("article_pdf[]"))
    count = max([len(items) for items in values.values()] + [len(uploads), 1])
    rows, errors = [], []
    for index in range(count):
        row_values = {
            name: (items[index] if index < len(items) else "").strip()
            for name, items in values.items()
        }
        upload = uploads[index] if index < len(uploads) else None
        row = {
            "id": row_values["article_id"],
            "title": row_values["article_title"][:500] or None,
            "authors": row_values["article_authors"][:500] or None,
            "doi": row_values["article_doi"][:200] or None,
            "pmid": row_values["article_pmid"][:100] or None,
            "abstract": row_values["article_abstract"][:5000] or None,
            "year": None,
            "upload": upload if upload and upload.filename else None,
        }
        year_raw = row_values["article_year"]
        if year_raw:
            try:
                row["year"] = int(year_raw)
            except ValueError:
                errors.append(f"Article {index + 1}: year must be numeric.")
            else:
                if row["year"] < 1900 or row["year"] > datetime.now(UTC).year + 1:
                    errors.append(f"Article {index + 1}: year is outside the supported range.")
        if row["upload"] and not allowed_pdf(row["upload"].filename):
            errors.append(f"Article {index + 1}: only PDF files are accepted.")
        row["has_content"] = any(row[key] for key in ("title", "authors", "doi", "pmid", "abstract", "year", "upload"))
        rows.append(row)
    return rows, errors


def _store_pdf_upload(upload, prefix: str) -> tuple[str, str]:
    filename = f"{prefix}_{uuid.uuid4().hex}_{secure_filename(upload.filename)}"
    path = os.path.join(current_app.config["PDF_FOLDER"], filename)
    safe_save_file(upload, path)
    errors = validate_pdf_file(path)
    if errors:
        cleanup_file(path)
        raise StorageError("Invalid PDF file: " + "; ".join(errors))
    return filename, path


def sync_project_articles(project: Paper, form, files) -> tuple[list[str], list[str]]:
    """Create/update/delete article children. Returns (old paths, new paths)."""
    rows, errors = _article_form_rows(form, files)
    if errors:
        raise ValueError(" ".join(errors))
    existing = {str(article.id): article for article in project.articles}
    old_paths, new_paths = [], []
    for order_index, row in enumerate(rows):
        article = existing.get(row["id"]) if row["id"] else None
        # An article whose only content is an already-uploaded PDF is still an
        # article: keep it. Rows are removed on purpose via "Remove article",
        # which drops the row from the submitted form (handled below).
        if not row["has_content"] and not (article and article.pdf_path):
            if article:
                if article.pdf_path:
                    old_paths.append(os.path.join(current_app.config["PDF_FOLDER"], os.path.basename(article.pdf_path)))
                db.session.delete(article)
            continue
        if row["id"] and article is None:
            raise ValueError("An article row does not belong to this project.")
        if article is None:
            article = ProjectArticle(project=project)
            db.session.add(article)
        article.title = row["title"]
        article.authors = row["authors"]
        article.year = row["year"]
        article.doi = row["doi"]
        article.pmid = row["pmid"]
        article.abstract = row["abstract"]
        article.order_index = order_index
        if row["upload"]:
            try:
                stored_name, stored_path = _store_pdf_upload(row["upload"], "article")
            except (OSError, StorageError):
                for created_path in new_paths:
                    cleanup_file(created_path)
                raise
            new_paths.append(stored_path)
            if article.pdf_path:
                old_paths.append(os.path.join(current_app.config["PDF_FOLDER"], os.path.basename(article.pdf_path)))
            article.pdf_path = stored_name
    submitted_ids = {row["id"] for row in rows if row["id"]}
    for article_id, article in existing.items():
        if article_id not in submitted_ids:
            if article.pdf_path:
                old_paths.append(os.path.join(current_app.config["PDF_FOLDER"], os.path.basename(article.pdf_path)))
            db.session.delete(article)
    return old_paths, new_paths


def images_to_pdf(uploads, target_path: str) -> None:
    """Write JPG/PNG uploads, in order, as the pages of one PDF.

    Pages are appended one at a time so only one photo is decoded in memory.
    Photos are turned upright from their EXIF orientation, shrunk to
    MATERIAL_IMAGE_MAX_EDGE and re-encoded, which also drops EXIF/GPS data.
    """
    from PIL import Image, ImageOps, UnidentifiedImageError

    for upload in uploads:
        try:
            upload.stream.seek(0)
            image = Image.open(upload.stream)
            if image.format not in {"JPEG", "PNG"}:
                raise ValueError(f"{upload.filename} is not a JPG or PNG image.")
            if image.width * image.height > MATERIAL_IMAGE_MAX_PIXELS:
                raise ValueError(f"{upload.filename} is too large (over 100 megapixels).")
            if image.format == "JPEG":
                image.draft("RGB", (MATERIAL_IMAGE_MAX_EDGE, MATERIAL_IMAGE_MAX_EDGE))
            image = ImageOps.exif_transpose(image)
            if image.mode in {"RGBA", "LA", "P", "PA"}:
                image = image.convert("RGBA")
                page = Image.new("RGB", image.size, "white")
                page.paste(image, mask=image.getchannel("A"))
                image = page
            elif image.mode != "RGB":
                image = image.convert("RGB")
            image.thumbnail((MATERIAL_IMAGE_MAX_EDGE, MATERIAL_IMAGE_MAX_EDGE), Image.LANCZOS)
            image.save(target_path, "PDF", append=os.path.exists(target_path), resolution=200, quality=88)
        except (UnidentifiedImageError, Image.DecompressionBombError, SyntaxError) as exc:
            raise ValueError(f"{upload.filename} could not be read as an image.") from exc


def add_project_attachments(project: Paper, form, files) -> list[str]:
    selected = [item for item in files.getlist("materials[]") if item and item.filename]
    images = [upload for upload in selected if is_material_image(upload.filename)]
    uploads = [upload for upload in selected if not is_material_image(upload.filename)]
    new_paths = []
    if any(not allowed_project_document(upload.filename) for upload in uploads):
        raise ValueError("Teaching materials must be PDF, PPT, PPTX, JPG or PNG files.")
    if len(images) > MATERIAL_IMAGE_MAX_FILES:
        raise ValueError(f"Add at most {MATERIAL_IMAGE_MAX_FILES} images at a time.")
    if images:
        # All photos chosen together become one PDF, ordered by file name
        # (browsers do not keep the order the files were clicked in).
        images.sort(key=lambda upload: [
            int(part) if part.isdigit() else part for part in re.split(r"(\d+)", upload.filename.lower())
        ])
        first_stem = os.path.splitext(secure_filename(images[0].filename))[0] or "images"
        stored_name = f"material_{uuid.uuid4().hex}_{first_stem[:80]}.pdf"
        stored_path = os.path.join(current_app.config["PDF_FOLDER"], stored_name)
        new_paths.append(stored_path)
        try:
            images_to_pdf(images, stored_path)
        except (OSError, ValueError):
            cleanup_file(stored_path)
            raise
        title = first_stem if len(images) == 1 else f"{first_stem} ({len(images)} images)"
        db.session.add(ProjectAttachment(
            project=project,
            title=title[:300],
            original_filename=f"{first_stem[:240]}.pdf",
            file_type="pdf",
            source_path=stored_name,
            preview_pdf_path=stored_name,
            preview_status="ready",
            order_index=len(project.attachments) + len(uploads),
        ))
    for index, upload in enumerate(uploads):
        extension = upload.filename.rsplit(".", 1)[1].lower()
        stored_name = f"material_{uuid.uuid4().hex}_{secure_filename(upload.filename)}"
        stored_path = os.path.join(current_app.config["PDF_FOLDER"], stored_name)
        new_paths.append(stored_path)
        try:
            safe_save_file(upload, stored_path)
            errors = (
                validate_pdf_file(stored_path)
                if extension == "pdf"
                else validate_presentation_file(stored_path, extension)
            )
            if errors:
                raise ValueError("Invalid teaching material: " + "; ".join(errors))
            # PDFs are their own preview. PowerPoint needs LibreOffice, which
            # can take minutes, so it is queued for the worker
            # (process_next_attachment_preview) rather than run in this
            # request; tests and DEV_INLINE_JOBS convert inline.
            preview_name = stored_name if extension == "pdf" else None
            preview_status = "ready" if extension == "pdf" else "pending"
            if extension != "pdf" and _run_jobs_inline(current_app):
                preview_name = convert_presentation_to_pdf(stored_path, f"preview_{uuid.uuid4().hex}.pdf")
                preview_status = "ready" if preview_name else _preview_failure_status()
            if preview_name and preview_name != stored_name:
                new_paths.append(os.path.join(current_app.config["PDF_FOLDER"], preview_name))
            db.session.add(ProjectAttachment(
                project=project,
                title=os.path.splitext(secure_filename(upload.filename))[0][:300]
                or "Presentation material",
                original_filename=secure_filename(upload.filename)[:255],
                file_type=extension,
                source_path=stored_name,
                preview_pdf_path=preview_name,
                preview_status=preview_status,
                order_index=len(project.attachments) + index,
            ))
        except (OSError, StorageError, ValueError):
            for created_path in new_paths:
                cleanup_file(created_path)
            raise
    return new_paths


def _run_jobs_inline(app: Flask) -> bool:
    return bool(app.config.get("TESTING") or app.config.get("DEV_INLINE_JOBS"))


def _preview_failure_status() -> str:
    """'unavailable' when the host has no converter at all, else 'failed'."""
    return "failed" if (shutil.which("soffice") or shutil.which("libreoffice")) else "unavailable"


def process_next_attachment_preview(app: Flask) -> bool:
    """Worker step: build the PDF preview for one queued PowerPoint upload.

    Returns True when an attachment was handled (so the worker loop can poll
    again immediately), False when nothing was queued.
    """
    with app.app_context():
        # A worker killed mid-conversion leaves a row in "processing"; give up
        # on rows stuck longer than the converter's own timeout allows.
        stale_before = datetime.now(UTC) - timedelta(minutes=30)
        ProjectAttachment.query.filter(
            ProjectAttachment.preview_status == "processing",
            ProjectAttachment.created_at < stale_before,
        ).update({"preview_status": "failed"}, synchronize_session=False)
        attachment = (
            ProjectAttachment.query.filter_by(preview_status="pending")
            .order_by(ProjectAttachment.created_at.asc(), ProjectAttachment.id.asc())
            .first()
        )
        if attachment is None:
            db.session.commit()
            return False
        attachment.preview_status = "processing"
        db.session.commit()
        attachment_id = attachment.id
        source = os.path.join(app.config["PDF_FOLDER"], os.path.basename(attachment.source_path))
        try:
            ensure_local(source, f"pdfs/{os.path.basename(source)}")
            # A file already taken in as pages comes back to be made editable.
            preview_name = attachment.preview_pdf_path or convert_presentation_to_pdf(source, f"preview_{uuid.uuid4().hex}.pdf")
        except Exception:
            logger.exception("Presentation preview failed for attachment %s", attachment_id)
            preview_name = None
        attachment = db.session.get(ProjectAttachment, attachment_id)
        if attachment is None:  # deleted while converting
            if preview_name:
                cleanup_file(os.path.join(app.config["PDF_FOLDER"], preview_name))
            return True
        if preview_name and waiting(attachment):
            try:
                make_slides(attachment)
            except Exception:  # its pages are there
                logger.exception("Slides could not be made from attachment %s", attachment_id)
                db.session.rollback()
                attachment = db.session.get(ProjectAttachment, attachment_id)
                attachment.model_slides = {**attachment.model_slides, "editable": "failed"}
        if preview_name:
            attachment.preview_pdf_path = preview_name
            attachment.preview_status = "ready"
            preview_path = os.path.join(app.config["PDF_FOLDER"], preview_name)
            if os.path.exists(preview_path):
                mirror_file(preview_path, f"pdfs/{preview_name}")
        else:
            attachment.preview_status = _preview_failure_status()
        db.session.commit()
        return True


def _paper_slug_taken(slug: str, paper_id: int | None = None) -> bool:
    """A slug is taken by another project's current slug, or by a slug another
    project used before a rename (its printed QR codes still point there)."""
    if Paper.query.filter(Paper.slug == slug, Paper.id != paper_id).first() is not None:
        return True
    alias = db.session.get(PaperSlugAlias, slug)
    return alias is not None and alias.paper_id != paper_id


def make_slug(title: str, paper_id: int | None = None) -> str:
    base = slugify(title)[:200] or "paper"
    slug = base
    counter = 1
    while _paper_slug_taken(slug, paper_id):
        counter += 1
        if counter > 10000:
            slug = f"{base}-{uuid.uuid4().hex[:8]}"
            break
        slug = f"{base}-{counter}"
    return slug


def refresh_paper_slug(paper: Paper) -> bool:
    """Point the project's slug at its current title after a rename. The old
    slug is kept as an alias so /p/<old-slug> links and printed QR codes
    redirect to the new one. Returns True when the slug changed."""
    base = slugify(paper.title or "")[:200] or "paper"
    current = paper.slug or ""
    if current == base or re.fullmatch(re.escape(base) + r"-[0-9a-f]+", current):
        return False
    new_slug = make_slug(paper.title or "", paper_id=paper.id)
    if new_slug == current:
        return False
    reclaimed = db.session.get(PaperSlugAlias, new_slug)
    if reclaimed is not None:  # renamed back to a title it had before
        db.session.delete(reclaimed)
    if current and db.session.get(PaperSlugAlias, current) is None:
        db.session.add(PaperSlugAlias(slug=current, paper_id=paper.id))
    paper.slug = new_slug
    return True


def make_blog_slug(title: str, exclude_id: int | None = None) -> str:
    """Unique blog slug from a title, avoiding both DB and built-in code slugs."""
    reserved = code_post_slugs()
    base = slugify(title)[:200] or "post"
    slug = base
    counter = 1
    while True:
        existing = BlogPost.query.filter_by(slug=slug).first()
        clashes = (existing is not None and existing.id != exclude_id) or slug in reserved
        if not clashes:
            return slug
        counter += 1
        if counter > 10000:
            return f"{base}-{uuid.uuid4().hex[:8]}"
        slug = f"{base}-{counter}"


def make_institution_slug(name: str) -> str:
    """Unique institution showcase slug (/i/<slug>) from the name."""
    base = slugify(name)[:200] or "institution"
    slug = base
    counter = 1
    while Institution.query.filter_by(slug=slug).first() is not None:
        counter += 1
        if counter > 10000:
            slug = f"{base}-{uuid.uuid4().hex[:8]}"
            break
        slug = f"{base}-{counter}"
    return slug


def _db_blogpost_to_view(bp: BlogPost) -> dict:
    """Normalize a DB BlogPost to the dict shape the blog templates expect."""
    created = bp.created_at or datetime.now(UTC)
    return {
        "slug": bp.slug,
        "title": bp.title,
        "description": bp.description or "",
        "date": created.strftime("%Y-%m-%d"),
        "author": bp.author or "AcademicAR Team",
        "tags": [t.strip() for t in (bp.tags or "").split(",") if t.strip()],
        "persona": bp.persona or "",
        "read_minutes": bp.read_minutes or 4,
        "body": bp.body,
        "source": "db",
        "id": bp.id,
        "created_at": bp.created_at,
        "updated_at": bp.updated_at,
    }


def blog_post_modified_date(post: dict) -> str:
    """Last content change (YYYY-MM-DD) for dateModified and sitemap lastmod.

    A seeded row nobody edited keeps ``updated_at == created_at`` even after
    _refresh_unedited_builtin_blog_posts rewrites its body (that equality is
    the "unedited" marker), so for those rows and for code posts the built-in
    post's optional ``"updated"`` date is used instead."""
    updated = post.get("updated_at")
    if updated is not None and updated != post.get("created_at"):
        return updated.strftime("%Y-%m-%d")
    code_post = get_post(post["slug"])
    return (code_post or {}).get("updated") or post["date"]


def _code_blogpost_to_view(p: dict) -> dict:
    return {**p, "tags": list(p.get("tags") or []), "source": "code"}


def deleted_builtin_blog_slugs() -> set[str]:
    """Slugs an admin deleted (from the blog_post_deleted audit trail). A
    built-in post deleted from the admin panel must not be re-seeded or served
    from code again."""
    rows = AuditLog.query.filter_by(event_type="blog_post_deleted").all()
    return {(row.details or {}).get("slug") for row in rows if isinstance(row.details, dict)} - {None}


def _builtin_blog_fallback_blocked() -> set[str]:
    """Code posts are only a fallback for slugs with no DB row at all: a row
    that exists but is unpublished (a draft) or was deleted hides the post."""
    return {slug for (slug,) in db.session.query(BlogPost.slug).all()} | deleted_builtin_blog_slugs()


# Alternative homepage designs served at /design/home/<key> for review.
HOME_DESIGNS: dict[str, dict[str, str]] = {
    "a": {"name": "Kesit", "summary": "Scroll-driven 3D hero and a scrollytelling tour of the viewer tools."},
    "b": {"name": "Makale", "summary": "The page reads like a journal article with a live Fig. 1."},
    "c": {"name": "Sahne", "summary": "Dark cinematic stage in the viewer's own look, with a horizontal feature reel."},
    "d": {"name": "Hat", "summary": "Interactive conversion pipeline from file formats to viewer, AR and QR."},
    "e": {"name": "Baskı", "summary": "From a printed poster to AR: a desk scene with parallax layers."},
}


def merged_blog_posts() -> list[dict]:
    """Published DB posts + built-in code posts, newest first (DB wins on slug)."""
    db_views = [_db_blogpost_to_view(b) for b in BlogPost.query.filter_by(is_published=True).all()]
    blocked = _builtin_blog_fallback_blocked()
    code_views = [_code_blogpost_to_view(p) for p in get_all_posts() if p["slug"] not in blocked]
    views = [v for v in db_views + code_views if v["slug"] not in MERGED_POSTS]
    return sorted(views, key=lambda v: v["date"], reverse=True)


def find_blog_post(slug: str) -> dict | None:
    bp = BlogPost.query.filter_by(slug=slug, is_published=True).first()
    if bp is not None:
        return _db_blogpost_to_view(bp)
    if slug in _builtin_blog_fallback_blocked():
        return None
    code_post = get_post(slug)
    return _code_blogpost_to_view(code_post) if code_post else None


def validate_project_form(form) -> tuple[dict, list[str]]:
    title = (form.get("title") or "").strip()
    authors = (form.get("authors") or "").strip()
    field = (form.get("field") or "").strip()
    abstract = (form.get("abstract") or "").strip()
    doi = (form.get("doi") or "").strip()
    institution = (form.get("institution") or "").strip()
    department = normalize_department(form.get("department")) or ""
    pmid = (form.get("pmid") or "").strip()
    visibility = (form.get("visibility") or "private").strip().lower()
    project_type = (form.get("project_type") or "research_project").strip().lower()
    workflow_stage = (form.get("workflow_stage") or "in_progress").strip().lower()
    year_raw = (form.get("year") or "").strip()
    errors = []

    if visibility not in PROJECT_VISIBILITIES:
        errors.append("Invalid visibility option.")
    if project_type not in PROJECT_TYPES:
        errors.append("Invalid project type.")
    if workflow_stage not in PROJECT_WORKFLOW_STAGES:
        errors.append("Invalid project stage.")

    if not title:
        errors.append("Title is required.")
    elif len(title) > 500:
        errors.append("Title can be at most 500 characters.")

    length_limits = {
        "Authors": (authors, 500),
        "Field": (field, 100),
        "Abstract": (abstract, 5000),
        "DOI": (doi, 200),
        "Institution / Journal": (institution, 300),
        "Department": (department, 120),
        "PMID": (pmid, 100),
    }
    for label, (value, limit) in length_limits.items():
        if len(value) > limit:
            errors.append(f"{label} can be at most {limit} characters.")

    if field and field not in ACADEMIC_FIELDS:
        errors.append("Invalid field selection.")

    year_int = None
    if year_raw:
        try:
            year_int = int(year_raw)
        except ValueError:
            errors.append("Year must be numeric.")
        else:
            max_year = datetime.now(UTC).year + 1
            if year_int < 1900 or year_int > max_year:
                errors.append(f"Year must be between 1900 and {max_year}.")

    return (
        {
            "title": title,
            "authors": authors or None,
            "year": year_int,
            "field": field or None,
            "abstract": abstract or None,
            "doi": doi or None,
            "institution": institution or None,
            "department": department or None,
            "pmid": pmid or None,
            "project_type": project_type,
            "workflow_stage": workflow_stage,
            "visibility": visibility,
            "is_public": visibility == "public",
        },
        errors,
    )


# Internal compatibility for routes and admin actions that have not yet been
# renamed. All new user-facing flows call validate_project_form().
validate_paper_form = validate_project_form


def paper_is_deleted(paper: Paper | None) -> bool:
    return not paper or (paper.status or "active").lower() == "deleted"


def active_models(project: Paper | None) -> list:
    """Models a visitor can actually open (ready and inside their access
    window). Counts and lists on public pages use this so a header never says
    "3 models available" above an empty list."""
    if project is None:
        return []
    return [model for model in project.models if model_access_status(model) == "active"]


DEFAULT_SHARE_IMAGE = "images/clinical-spatial-hero.png"


def share_image_url(project: Paper | None = None, model: Model3D | None = None) -> str:
    """Absolute og:image for link previews (WhatsApp, LinkedIn, X...): the
    model's poster when a crawler can fetch it (public project, model open to
    visitors), otherwise the generic AcademicAR image. For a project, the
    first openable model with a poster is used."""
    if project is None and model is not None:
        project = getattr(model, "paper", None)
    # Demo pages pass plain namespaces, not database rows.
    if not isinstance(project, Paper):
        return public_url("static", filename=DEFAULT_SHARE_IMAGE)
    candidates = [model] if model is not None else active_models(project)
    if project_visibility(project) == "public" and not paper_is_deleted(project):
        for candidate in candidates:
            if candidate is not None and candidate.poster_path and model_access_status(candidate) == "active":
                return public_url("serve_poster", unique_id=candidate.id)
    return public_url("static", filename=DEFAULT_SHARE_IMAGE)


def project_landing_url(project: Paper, absolute: bool = False) -> str:
    """URL a visitor should use to reach a project: the review link for
    unlisted projects (whose /p/<slug> page is 404 to visitors), otherwise the
    public project page. Mirrors the target encoded in the project QR."""
    build = public_url if absolute else url_for
    if project_visibility(project) == "unlisted" and project.share_token:
        return build("project_share", share_token=project.share_token)
    return build("paper_public", slug=project.slug)


VISIBILITY_LABELS = {"private": "Private", "unlisted": "Review link", "public": "Public"}


def visibility_label(project: Paper | None) -> str:
    """One user-facing name per visibility state (the form, chips and stats
    used to say "Review link", "Unlisted" and "Private" for the same thing)."""
    return VISIBILITY_LABELS[project_visibility(project)]


def project_visibility(project: Paper | None) -> str:
    """Return v26 visibility while honouring pre-v26 ``is_public`` rows."""
    if not project:
        return "private"
    return getattr(project, "visibility", None) or (
        "public" if getattr(project, "is_public", False) else "private"
    )




def paper_visible_to_request(paper: Paper) -> bool:
    """A project is visible if shared publicly/unlisted, owned by the user,
    or the viewer is an admin (the admin panel links to users' private
    models; answering those with "Page not found" hid live models)."""
    if paper_is_deleted(paper):
        return False
    if project_visibility(paper) in {"public", "unlisted"}:
        return True
    if not current_user.is_authenticated:
        return False
    return current_user.id == paper.user_id or bool(current_user.is_admin) or can_edit_project(paper)


def model_open_to_request(model: Model3D) -> bool:
    """A model opens while its access window runs; a signed-in admin can also
    open one whose window has ended. Nobody else's access changes."""
    status = model_access_status(model)
    return status == "active" or (
        status == "expired" and current_user.is_authenticated and bool(current_user.is_admin)
    )


def private_project_response(paper: Paper):
    """Visitors following a link or QR of a private project get an
    explanation instead of a bare "Page not found" (deleted projects stay
    404). Nothing about the project itself is shown."""
    if paper_is_deleted(paper):
        abort(404)
    return (
        render_template(
            "model_access_unavailable.html", model=None, paper=None,
            status="private", is_owner=False,
        ),
        403,
    )


QR_ASSETS = {
    # asset name -> (mimetype, builder(url, title) -> bytes|str)
    "qr.svg": ("image/svg+xml", lambda url, title: qr_assets.qr_svg(url)),
    "qr-print.png": ("image/png", lambda url, title: qr_assets.qr_png(url)),
    "label.svg": ("image/svg+xml", qr_assets.qr_label_svg),
    "label.png": ("image/png", qr_assets.qr_label_png),
}


def qr_asset_response(asset, url, title, stem):
    """Print-quality QR download (vector SVG, high-res PNG, poster label)."""
    if asset not in QR_ASSETS:
        abort(404)
    mimetype, build = QR_ASSETS[asset]
    body = build(url, title)
    response = Response(body.encode() if isinstance(body, str) else body, mimetype=mimetype)
    response.headers["Content-Disposition"] = f'attachment; filename="{stem}-{asset}"'
    response.headers["Cache-Control"] = "private, no-cache"
    return response

def intended_project_plan_for_user(user_id: int | None) -> str:
    """Plan context for a new topic before its first model exists."""
    membership = get_active_membership(user_id)
    if membership is not None:
        can_fund, _reason = institution_can_fund_upload(membership.institution, 0)
        if can_fund:
            return "institutional"
    return "free"


def upload_funding_context(owner_id: int | None = None) -> dict:
    """What the next upload starts on, for the upload forms. Models belong to
    the project owner, so pass ``owner_id`` when an editor uploads to someone
    else's project (default: the current user).

    kind is "institutional" (the member's institution covers it) or "free";
    for a member whose institution cannot fund it, reason says why
    (suspended / contract_expired / quota_models / quota_storage)."""
    if not current_user.is_authenticated:
        return {"kind": "free", "institution": None, "reason": None}
    membership = get_active_membership(owner_id or current_user.id)
    if membership is None:
        return {"kind": "free", "institution": None, "reason": None}
    institution = membership.institution
    can_fund, reason = institution_can_fund_upload(institution, 0)
    return {"kind": "institutional" if can_fund else "free", "institution": institution, "reason": reason}


def join_invite_institution() -> Institution | None:
    """On login/register reached from an institution invite (?next=/institution/
    join/<token>), the institution being joined, so the page can say which
    email to use. None for any other next, or an invalid invite."""
    next_page = request.args.get("next") or ""
    prefix = "/institution/join/"
    if not next_page.startswith(prefix):
        return None
    from institution_panel import _load_valid_invite

    invite = _load_valid_invite(next_page[len(prefix):].split("?", 1)[0])
    return invite.institution if invite is not None else None


def request_project_supports_feature(project: Paper | None, feature: str) -> bool:
    """Template/request wrapper that handles a not-yet-created topic."""
    intended_plan = None
    if project is None and current_user.is_authenticated:
        intended_plan = intended_project_plan_for_user(current_user.id)
    return project_supports_feature(project, feature, intended_plan=intended_plan)


def active_coupon(code: str | None, plan_key: str) -> tuple[Coupon | None, str | None]:
    normalized = re.sub(r"[^A-Z0-9_-]", "", (code or "").strip().upper())[:64]
    if not normalized:
        return None, None
    coupon = Coupon.query.filter(func.upper(Coupon.code) == normalized).first()
    if not coupon or not coupon.is_active:
        return None, "Coupon code is invalid or inactive."
    error = coupon_validation_error(coupon, plan_key)
    if error:
        return None, error
    return coupon, None


def coupon_validation_error(coupon: Coupon, plan_key: str) -> str | None:
    now = datetime.now(UTC)
    starts_at = coupon.starts_at
    expires_at = coupon.expires_at
    if starts_at and starts_at.tzinfo is None:
        starts_at = starts_at.replace(tzinfo=UTC)
    if expires_at and expires_at.tzinfo is None:
        expires_at = expires_at.replace(tzinfo=UTC)
    if starts_at and starts_at > now:
        return "Coupon is not active yet."
    if expires_at and expires_at < now:
        return "Coupon has expired."
    if (
        coupon.max_redemptions is not None
        and coupon.redemption_count + coupon.reservation_count >= coupon.max_redemptions
    ):
        return "Coupon redemption limit has been reached."
    applicable = coupon.applicable_plan_keys or []
    if applicable and plan_key not in applicable:
        return "Coupon does not apply to the selected plan."
    return None


def reserve_coupon(coupon_id: int, plan_key: str) -> tuple[Coupon | None, str | None]:
    """Lock a coupon and reserve one checkout slot atomically."""
    query = Coupon.query.filter_by(id=coupon_id)
    lockable = db.engine.dialect.name in {"postgresql", "mysql"}
    if lockable:
        query = query.with_for_update()
    coupon = query.first()
    if coupon is None or not coupon.is_active:
        return None, "Coupon code is invalid or inactive."

    # Abandoned hosted checkouts must not hold a finite coupon forever.
    stale_cutoff = datetime.now(UTC) - timedelta(hours=1)
    stale_query = Payment.query.filter(
        Payment.coupon_id == coupon.id,
        Payment.coupon_reservation_active.is_(True),
        Payment.status == "pending",
        Payment.created_at < stale_cutoff,
    )
    if lockable:
        stale_query = stale_query.with_for_update()
    stale = stale_query.all()
    for payment in stale:
        payment.coupon_reservation_active = False
    if stale:
        coupon.reservation_count = max(0, coupon.reservation_count - len(stale))

    error = coupon_validation_error(coupon, plan_key)
    if error:
        return None, error
    coupon.reservation_count += 1
    return coupon, None


def settle_coupon_reservation(
    payment: Payment,
    *,
    redeemed: bool,
    count_unreserved: bool = False,
) -> None:
    """Release a checkout reservation and optionally record one redemption."""
    if payment.coupon_id is None:
        return
    query = Coupon.query.filter_by(id=payment.coupon_id)
    if db.engine.dialect.name in {"postgresql", "mysql"}:
        query = query.with_for_update()
    coupon = query.first()
    if coupon is None:
        payment.coupon_reservation_active = False
        return
    was_reserved = payment.coupon_reservation_active
    if was_reserved:
        coupon.reservation_count = max(0, coupon.reservation_count - 1)
        payment.coupon_reservation_active = False
    if redeemed and (was_reserved or count_unreserved):
        coupon.redemption_count += 1


def coupon_price(original_minor: int, coupon: Coupon | None, plan_key: str) -> tuple[int, int]:
    if coupon is None:
        return original_minor, 0
    if coupon.percent_off:
        discount = int(round(original_minor * min(max(coupon.percent_off, 0), 100) / 100))
    elif coupon.fixed_discount_usd_cents:
        base_usd_cents = max(int(round(get_license_plan(plan_key).price_usd * 100)), 1)
        discount = int(round(original_minor * coupon.fixed_discount_usd_cents / base_usd_cents))
    else:
        discount = 0
    discount = min(max(discount, 0), original_minor)
    return original_minor - discount, discount


def new_project_share_token() -> str:
    """Opaque, stable identifier for an unlisted reviewer link."""
    return secrets.token_urlsafe(24)


def active_paper_query():
    return Paper.query.filter(or_(Paper.status.is_(None), Paper.status != "deleted"))


# Unadvertised fair-use cap: one account can hold this many live Free models.
FREE_MODEL_LIMIT = 5


def free_model_limit_error(owner_user_id: int | None) -> str | None:
    """Error when the owner already holds FREE_MODEL_LIMIT live Free models.

    Failed, expired and deleted models (and models in deleted projects) do not
    count, so upgrading or letting a Free model lapse frees a slot. Admins are
    exempt.
    """
    owner = db.session.get(User, owner_user_id) if owner_user_id else None
    if owner is None or owner.is_admin:
        return None
    free_models = (
        Model3D.query.join(Paper, Model3D.paper_id == Paper.id)
        .filter(Model3D.user_id == owner.id)
        .filter(or_(Model3D.license_type.is_(None), Model3D.license_type == "free"))
        .filter(or_(Paper.status.is_(None), Paper.status != "deleted"))
        .all()
    )
    live = [m for m in free_models if model_access_status(m) not in {"failed", "expired", "deleted"}]
    if len(live) < FREE_MODEL_LIMIT:
        return None
    return (
        f"Free access covers up to {FREE_MODEL_LIMIT} models at a time. "
        "Upgrade or delete one of your Free models to add another."
    )


def new_public_id() -> str:
    """Cryptographically random URL-safe public id for QR resolver targets."""
    return secrets.token_urlsafe(16)[:32]


def model_resolver_url(model: Model3D) -> str:
    """Stable public URL the QR code encodes. Falls back to /view/<id> for
    legacy rows that do not yet have a public_id."""
    if not model:
        return ""
    if model.public_id:
        return public_url("model_resolver", public_id=model.public_id)
    return public_url("view_model", model_id=model.id)


def build_share_snippets(model: Model3D, resolver_url: str) -> dict:
    """Ready-to-paste figure caption and citation for a published model.

    Pure string builder (takes the resolver URL as an argument) so it is
    testable without a request context. Both strings carry the stable resolver
    URL an author drops into a paper, poster or slide deck.
    """
    name = (getattr(model, "display_name", None) or getattr(model, "original_filename", None) or "3D model") if model else "3D model"
    caption = (
        f"Interactive 3D model of {name}. "
        f"View in 3D and augmented reality: {resolver_url}"
    )

    paper = getattr(model, "paper", None) if model else None
    parts: list[str] = []
    if paper is not None:
        authors = (paper.authors or "").strip().rstrip(".")
        year = paper.year
        if authors and year:
            parts.append(f"{authors} ({year}).")
        elif authors:
            parts.append(f"{authors}.")
        elif year:
            parts.append(f"({year}).")
        title = (paper.title or "").strip().rstrip(".")
        if title:
            parts.append(f"{title}.")
    parts.append(f"Interactive 3D model [{name}]. AcademicAR.")
    doi = (getattr(paper, "doi", None) or "").strip() if paper is not None else ""
    if doi:
        if doi.lower().startswith("http"):
            parts.append(doi)
        elif doi.lower().startswith("10."):
            parts.append(f"https://doi.org/{doi}")
        else:
            parts.append(doi)
    parts.append(f"Available at: {resolver_url}")
    return {"caption": caption, "citation": " ".join(parts)}


def ensure_model_qr_link(model: Model3D) -> QRLink:
    """Ensure the model has a stable public_id and a QRLink record (new links are active).

    Idempotent: callable many times for the same model. The QRLink survives
    license upgrades, replacements, and color updates so QR codes never break.
    """
    if not model.public_id:
        public_id = new_public_id()
        while (
            QRLink.query.filter_by(public_id=public_id).first()
            or Model3D.query.filter_by(public_id=public_id).first()
        ):
            public_id = new_public_id()
        model.public_id = public_id
    qr_link = QRLink.query.filter_by(model_id=model.id, target_type="model_viewer").first()
    if qr_link is None:
        qr_link = QRLink(
            public_id=model.public_id,
            model_id=model.id,
            status="active",
            target_type="model_viewer",
        )
        db.session.add(qr_link)
        try:
            db.session.flush()
        except IntegrityError:
            db.session.rollback()
            qr_link = QRLink.query.filter_by(model_id=model.id, target_type="model_viewer").first()
            if qr_link is None:
                raise
    elif qr_link.public_id != model.public_id:
        qr_link.public_id = model.public_id
    # An existing link keeps its status: an admin-disabled QR must not come
    # back because its image was regenerated or printed.
    return qr_link


def generate_model_qr(model: Model3D, qr_folder: str) -> str:
    """Render the QR code that encodes the managed resolver URL.

    Returns the QR filename (relative to qr_folder)."""
    import qrcode

    target_url = model_resolver_url(model)
    qr = qrcode.QRCode(
        version=1,
        error_correction=qrcode.constants.ERROR_CORRECT_M,
        box_size=10,
        border=4,
    )
    qr.add_data(target_url)
    qr.make(fit=True)
    img = qr.make_image(fill_color="black", back_color="white")
    filename = f"qr_{model.id}.png"
    os.makedirs(qr_folder, exist_ok=True)
    qr_path = os.path.join(qr_folder, filename)
    img.save(qr_path)
    mirror_file(qr_path, f"qr_codes/{filename}")
    return filename


def archive_source_file(model: Model3D, source_path: str, version: int, app: Flask) -> str:
    """Move a model source file (and any companion files in its directory)
    into a versioned archive directory under UPLOAD_FOLDER.

    Returns the archived path of the primary source file.
    """
    archive_root = os.path.join(app.config["UPLOAD_FOLDER"], model.id, f"v{version}")
    os.makedirs(archive_root, exist_ok=True)
    src_dir = os.path.dirname(source_path)
    dest_path = os.path.join(archive_root, os.path.basename(source_path))
    shutil.copy2(source_path, dest_path)
    if src_dir and os.path.isdir(src_dir):
        for entry in os.listdir(src_dir):
            full = os.path.join(src_dir, entry)
            if not os.path.isfile(full) or full == source_path:
                continue
            ext = os.path.splitext(entry)[1].lower()
            if ext in COMPANION_FILE_EXTENSIONS:
                shutil.copy2(full, os.path.join(archive_root, entry))
    mirror_directory(str(archive_root), f"uploads/{model.id}/v{version}")
    return dest_path


_NAMED_SHADES = {
    # Hand-tuned to match common UI grayscale ramps. "light gray" → #d9d9d9
    # is the canonical web "light gray" (CSS's named "lightgray" is #d3d3d3,
    # we round to a slightly cleaner value so AR captures stay neutral).
    ("light", "gray"): "#d9d9d9",
    ("light", "grey"): "#d9d9d9",
    ("dark", "gray"): "#4a4a4a",
    ("dark", "grey"): "#4a4a4a",
    ("very light", "gray"): "#ededed",
    ("very light", "grey"): "#ededed",
    ("very dark", "gray"): "#242424",
    ("very dark", "grey"): "#242424",
}


def color_from_command(command: str | None) -> str | None:
    """Parse a free-form color command like "make it light gray" -> "#d9d9d9".

    Returns a 7-char hex string on success, None otherwise.
    """
    if not command:
        return None
    text_in = command.strip().lower()
    if not text_in:
        return None
    # Direct hex passthrough.
    hex_match = HEX_COLOR_PATTERN.search(command)
    if hex_match:
        return hex_match.group(0).lower()
    color_match = COLOR_COMMAND_PATTERN.search(text_in)
    if not color_match:
        return None
    base_name = color_match.group(0).lower()
    base = NAMED_COLORS.get(base_name)
    if not base:
        return None
    mod_match = LIGHT_DARK_PATTERN.search(text_in)
    if not mod_match:
        return base
    very = bool(mod_match.group(1))
    direction = mod_match.group(2).lower()
    modifier = ("very " if very else "") + direction
    named = _NAMED_SHADES.get((modifier, base_name))
    if named:
        return named
    return _shift_color(base, lighten=(direction == "light"), strong=very)


def _shift_color(hex_color: str, *, lighten: bool, strong: bool) -> str:
    """Lighten or darken a hex color by a fixed amount."""
    factor = 0.7 if strong else 0.5
    try:
        r = int(hex_color[1:3], 16)
        g = int(hex_color[3:5], 16)
        b = int(hex_color[5:7], 16)
    except (ValueError, IndexError):
        return hex_color
    if lighten:
        r = int(r + (255 - r) * factor)
        g = int(g + (255 - g) * factor)
        b = int(b + (255 - b) * factor)
    else:
        r = int(r * (1 - factor))
        g = int(g * (1 - factor))
        b = int(b * (1 - factor))
    return f"#{r:02x}{g:02x}{b:02x}"


def hex_to_rgba(hex_color: str | None) -> tuple[float, float, float, float] | None:
    """Convert "#RRGGBB" (sRGB) to a linear RGBA tuple for glTF's baseColorFactor.
    Returns None for invalid input."""
    if not hex_color or not isinstance(hex_color, str):
        return None
    color = hex_color.strip()
    if not color.startswith("#") or len(color) != 7:
        return None
    try:
        r, g, b = (_srgb_to_linear(int(color[i:i + 2], 16) / 255.0) for i in (1, 3, 5))
    except ValueError:
        return None
    return (r, g, b, 1.0)


def _refresh_model_poster(model) -> str | None:
    """Regenerate a dashboard poster after a GLB material/colour change."""
    glb_path = model.glb_path
    if not glb_path or not os.path.exists(glb_path):
        return None
    poster_path = os.path.join(os.path.dirname(glb_path), "poster.png")
    if not generate_poster(glb_path, poster_path):
        return None
    model.poster_path = poster_path
    return poster_path


def _apply_model_appearance_change(model, form):
    """Parse and apply an appearance/description change to a model's GLB.

    Shared by the owner route (model_appearance_update) and the admin
    override (admin_model_appearance_update) so the GLB backup/restore-on-
    failure logic and R2 re-mirror never diverge between the two callers.

    Returns (ok, message, flash_category, changes). ``changes`` is the dict
    of fields actually applied, for the caller's own audit log entry (the two
    callers use different event names) — or None on failure.
    """
    # The edit pages send color_changed / finish_changed so saving only the
    # name or note never rewrites the GLB (which would flatten a multi-colour
    # model to the pre-filled swatch). Callers without the flags (the inline
    # registry colour form) keep the old always-apply behaviour.
    tracks_changes = "color_changed" in form or "finish_changed" in form
    color_changed = not tracks_changes or form.get("color_changed") == "1"
    finish_changed = not tracks_changes or form.get("finish_changed") == "1"

    new_color = model.appearance_color
    rgba = None
    if color_changed:
        # Only validate the colour when it is being changed: layered models
        # have no colour input, yet still save their name/description/placement.
        color_command = form.get("color_command")
        color_input = (form.get("color") or "").strip() or None
        # text command takes precedence so users can type "make it light gray".
        parsed = color_from_command(color_command) if color_command else None
        new_color = parsed or color_input
        if not new_color or HEX_COLOR_PATTERN.fullmatch(new_color) is None:
            return False, "Provide a valid hex color (#RRGGBB) or a known color name.", "danger", None

        rgba = hex_to_rgba(new_color)
        if rgba is None:
            return False, "Invalid color value.", "danger", None

    roughness_raw = form.get("roughness")
    metallic_raw = form.get("metallic")
    stored_roughness = model.appearance_roughness if model.appearance_roughness is not None else 0.35
    stored_metallic = model.appearance_metallic if model.appearance_metallic is not None else 0.05
    try:
        roughness = max(0.0, min(1.0, float(roughness_raw))) if roughness_raw else stored_roughness
        metallic = max(0.0, min(1.0, float(metallic_raw))) if metallic_raw else stored_metallic
    except (ValueError, TypeError):
        return False, "Provide valid roughness and metallic values (0–1).", "danger", None

    if not finish_changed:
        roughness, metallic = stored_roughness, stored_metallic

    ar_placement_raw = form.get("ar_placement")
    ar_placement = ar_placement_raw if ar_placement_raw in ("floor", "wall") else (model.ar_placement or "floor")

    glb_path = model.glb_path
    # Restore the working GLB from the R2 mirror if the local copy is gone.
    ensure_local(glb_path, f"converted/{model.id}/model.glb")
    backup_path = glb_path + APPEARANCE_BACKUP_SUFFIX
    try:
        if os.path.exists(glb_path):
            shutil.copy2(glb_path, backup_path)
        try:
            # Textured models (e.g. FBX exports with baseColor/normal/metallic-
            # roughness maps) keep their artwork: only the metallic/roughness
            # factors are tuned, so dropping metallic to 0 removes a golden FBX
            # sheen without flattening the texture to a solid colour. Untextured
            # models still get the solid-colour enrichment (the color picker).
            baked = True
            if not color_changed and not finish_changed:
                pass
            elif not color_changed or has_base_color_textures(glb_path):
                baked = apply_pbr_factors(glb_path, roughness=roughness, metallic=metallic)
            else:
                baked = enrich_glb_for_ar(glb_path, rgba, roughness=roughness, metallic=metallic)
        except Exception as exc:
            logger.exception("Appearance enrichment failed; restoring backup")
            if os.path.exists(backup_path):
                shutil.copy2(backup_path, glb_path)
            glb_exists = os.path.exists(glb_path)
            detail = f" (GLB {'found' if glb_exists else 'NOT found'} at {glb_path}; {type(exc).__name__}: {exc})"
            return False, f"The model appearance could not be updated. The previous version is still active.{detail}", "warning", None
        if not baked:
            # The converters return False (no exception) when the GLB is missing
            # or unreadable: nothing was baked, so do not record a colour/finish
            # the viewer will never show.
            glb_exists = os.path.exists(glb_path)
            detail = f" (GLB {'found' if glb_exists else 'NOT found'} at {glb_path}; it could not be rewritten)"
            return False, f"The model appearance could not be updated. The previous version is still active.{detail}", "warning", None

        model.appearance_color = new_color
        model.appearance_roughness = roughness
        model.appearance_metallic = metallic
        model.ar_placement = ar_placement
        # The edit page saves the model name/note in this same form (one
        # "Save Changes"). Only touch them when the fields are present so the
        # inline registry color form (which omits them) can't wipe them.
        if "display_name" in form:
            model.display_name = (form.get("display_name") or "").strip()[:255] or None
        if "description" in form:
            model.description = (form.get("description") or "").strip()[:5000] or None
        glb_rewritten = color_changed or finish_changed
        refreshed_poster = None
        if glb_rewritten:
            try:
                model.file_size = os.path.getsize(glb_path)
            except OSError:
                pass
            refreshed_poster = _refresh_model_poster(model)
        db.session.commit()
        # Re-mirror the rewritten GLB so R2 doesn't keep the pre-recolor copy.
        if glb_rewritten:
            mirror_file(glb_path, f"converted/{model.id}/model.glb")
        if refreshed_poster:
            mirror_file(refreshed_poster, f"converted/{model.id}/poster.png")
        if glb_rewritten:
            # The AR files (USDZ, a default-view ar.glb, scene variants) are built
            # from the GLB: rebuild them in the worker so AR shows the new look.
            flask_app = current_app._get_current_object()
            try:
                enqueue_conversion_job(
                    flask_app, model=model, job_type="usdz_regen",
                    job_kwargs={
                        "model_id": model.id, "glb_path": model.glb_path,
                        "usdz_path": os.path.join(flask_app.config["CONVERTED_FOLDER"], model.id, "model.usdz"),
                    },
                )
            except SQLAlchemyError:
                db.session.rollback()
                logger.exception("Could not enqueue USDZ regen after appearance change for %s", model.id)
            requeue_scene_ar(flask_app, model, include_default=False)
        changes = {"color": new_color, "roughness": roughness, "metallic": metallic, "ar_placement": ar_placement}
        return True, "Changes saved.", "success", changes
    except SQLAlchemyError:
        db.session.rollback()
        if os.path.exists(backup_path):
            try:
                shutil.copy2(backup_path, glb_path)
            except OSError:
                logger.exception("Failed to restore appearance backup after DB error")
        return False, "The model appearance could not be updated.", "danger", None
    finally:
        if os.path.exists(backup_path):
            cleanup_file(backup_path)


def _bake_viewer_color(model, color):
    """Persist a solid viewer-chosen colour into the model's GLB.

    Sets ``baseColorFactor`` on every material — the persistent twin of the
    public viewer's live ``setBaseColorFactor`` preview — so the saved GLB
    matches exactly what the owner previewed, for textured and untextured models
    alike. (The edit-page pipeline in ``_apply_model_appearance_change``
    deliberately keeps a textured model's artwork and so never changes its
    colour; the viewer's swatch flow is the opposite intent — apply the chosen
    tint.) Backs up the GLB and restores it on failure, updates
    ``appearance_color``/``file_size``, and re-mirrors to R2.

    Returns (ok, message).
    """
    rgba = hex_to_rgba(color)
    if rgba is None:
        return False, "Invalid color value."

    glb_path = model.glb_path
    # Restore the working GLB from the R2 mirror if the local copy is gone.
    ensure_local(glb_path, f"converted/{model.id}/model.glb")
    backup_path = glb_path + APPEARANCE_BACKUP_SUFFIX
    try:
        if os.path.exists(glb_path):
            shutil.copy2(glb_path, backup_path)
        try:
            set_base_color_factor(glb_path, rgba)
        except Exception as exc:
            logger.exception("Viewer color bake failed; restoring backup")
            if os.path.exists(backup_path):
                shutil.copy2(backup_path, glb_path)
            glb_exists = os.path.exists(glb_path)
            detail = f" ({type(exc).__name__}: {exc})" if glb_exists else ""
            return False, f"The color could not be saved. The previous version is still active.{detail}"

        model.appearance_color = color
        try:
            model.file_size = os.path.getsize(glb_path)
        except OSError:
            pass
        refreshed_poster = _refresh_model_poster(model)
        db.session.commit()
        # Re-mirror the rewritten GLB so R2 doesn't keep the pre-recolor copy.
        mirror_file(glb_path, f"converted/{model.id}/model.glb")
        if refreshed_poster:
            mirror_file(refreshed_poster, f"converted/{model.id}/poster.png")
        return True, "Color saved to the model."
    except SQLAlchemyError:
        db.session.rollback()
        if os.path.exists(backup_path):
            try:
                shutil.copy2(backup_path, glb_path)
            except OSError:
                logger.exception("Failed to restore GLB backup after DB error")
        return False, "The color could not be saved."
    finally:
        if os.path.exists(backup_path):
            cleanup_file(backup_path)


ADMIN_CSV_EXPORT_ROW_LIMIT = 5000


def _csv_response(rows: list[dict], columns: list[str], filename: str, truncated: bool = False) -> Response:
    """Build a downloadable CSV response from a list of plain dicts.

    ``truncated`` only affects the note appended in the admin route's flash
    message (via a query-string echo), not the file itself — the file always
    contains exactly the rows it was given.
    """
    import csv
    import io

    buf = io.StringIO()
    writer = csv.DictWriter(buf, fieldnames=columns, extrasaction="ignore")
    writer.writeheader()
    for row in rows:
        # Spreadsheet formula injection: a user-entered title such as
        # "=HYPERLINK(...)" must stay text when an admin opens the export.
        writer.writerow({
            key: ("'" + value if isinstance(value, str) and value[:1] in ("=", "+", "-", "@", "\t", "\r") else value)
            for key, value in row.items()
        })
    response = Response(buf.getvalue(), mimetype="text/csv")
    response.headers["Content-Disposition"] = f"attachment; filename={filename}"
    return response


def build_invoice_number(payment_id: int) -> str:
    return f"AAR-{datetime.now(UTC).strftime('%Y%m')}-{payment_id:05d}"


def model_asset_token(model) -> str:
    """Short cache-busting token for a model's served GLB/USDZ.

    <model-viewer> caches the model by its src URL, so recoloring or rescaling a
    model (which rewrites the same /files/<id>/model.glb path) would otherwise
    keep showing the stale version. Appending ?v=<token> makes the URL change
    whenever the asset changes, forcing a re-fetch.
    """
    raw = "|".join(
        str(getattr(model, attr, "") or "")
        for attr in (
            "appearance_color",
            "appearance_roughness",
            "appearance_metallic",
            "dimensions_cm",
            "version",
            "replaced_at",
            "file_size",
        )
    )
    return hashlib.md5(raw.encode("utf-8")).hexdigest()[:10]


def canonical_url() -> str:
    """Absolute canonical URL for the current request.

    Built from SITE_URL (never the raw Host header) and the request path with
    the query string dropped, so search engines see one canonical URL per page.
    """
    site_url = (current_app.config.get("SITE_URL") or "").strip().rstrip("/")
    path = request.path or "/"
    if language() == "tr" and has_turkish(request.endpoint):
        path = f"/tr{path}"
    if site_url:
        return f"{site_url}{path}"
    return request.host_url.rstrip("/") + path


# Single source of truth for the public FAQ: rendered as visible Q&A AND as
# FAQPage JSON-LD (rich result) on /faq, so the two never drift apart.
FAQ_ITEMS = (
    {
        "q": "What is AcademicAR?",
        "a": "AcademicAR turns the 3D models behind your research into an "
             "interactive web viewer with augmented reality and a stable QR "
             "code, so readers can explore your specimen, molecule, or artifact "
             "from a paper, thesis, poster, or slide.",
    },
    {
        "q": "Which 3D file formats can I upload?",
        "a": "You can upload GLB, STL, OBJ, FBX and STEP/STP (CAD) files. We "
             "automatically convert and optimize them to web-friendly GLB "
             "(Draco-compressed geometry) and generate an iOS-ready USDZ for AR. "
             "The parts of a STEP assembly stay separate, so viewers can show or "
             "hide them in the Layers panel.",
    },
    {
        "q": "Can I upload CT or MR scans?",
        "a": "Yes. Upload a DICOM series as a ZIP and pick what to extract (bone, "
             "skin, contrast-filled vessels, or an automatic threshold), or upload "
             "a segmentation you made in 3D Slicer, ITK-SNAP or TotalSegmentator "
             "(NIfTI, NRRD, DICOM-SEG, or a ZIP of masks): each structure becomes "
             "its own layer with its volume. Remove patient-identifying information "
             "first; the raw scan is deleted after processing. The result is for "
             "education and presentation, not diagnosis.",
    },
    {
        "q": "Can I prepare views for a talk, a poster or a paper figure?",
        "a": "Yes, on paid plans. Save up to 12 scenes per model (which layers "
             "are shown or faded, the camera angle, labels and a section plane); "
             "each scene gets its own link and QR code, opens in AR with only "
             "its visible structures, and plays as a presentation. You can also "
             "cut the model with a section plane, read structure sizes and the "
             "shortest distance between structures, export a high-resolution "
             "figure with a scale bar and legend, and share a before / after "
             "comparison of two models behind one link.",
    },
    {
        "q": "Do my readers need to install an app to view the model?",
        "a": "No. The viewer runs in any modern browser. On most phones and "
             "tablets, readers can also tap to place the model in augmented "
             "reality without installing anything.",
    },
    {
        "q": "What is the QR code for, and does it keep working?",
        "a": "Every model gets a stable QR code and short link. The QR resolves "
             "to the same model even after you replace the file, change its "
             "color, or upgrade its license, so printed posters and PDFs never "
             "break.",
    },
    {
        "q": "How long does the model stay online?",
        "a": "Access depends on the model's plan: Free access lasts {free}, "
             "Academic gives {academic}, and Extended Archive keeps it online for "
             "{extended_archive}. You can upgrade a model at any time without changing its "
             "link or QR code.",
    },
    {
        "q": "Can I embed the viewer in my website or institutional repository?",
        "a": "Yes. On a public project, the Embed button on each model card copies "
             "a ready-made iframe, so you can place the interactive 3D model on a "
             "lab page, blog, course page (Moodle, Canvas) or repository alongside "
             "your publication.",
    },
    {
        "q": "Who owns the uploaded models and data?",
        "a": "You retain ownership of everything you upload. Uploading requires "
             "confirming that the content is anonymized where needed and that "
             "you hold the rights to share it.",
    },
    {
        "q": "Is AcademicAR suitable for anatomy, biology, chemistry, and archaeology?",
        "a": "Yes. AcademicAR works across disciplines — anatomical and medical "
             "models, molecular structures, biological specimens, archaeological "
             "and paleontological scans, geological samples, and engineering "
             "parts all render in the same interactive viewer.",
    },
)


def paper_qr_filename(paper_id: int) -> str:
    return f"qr_paper_{paper_id}.png"


def ensure_paper_qr(paper: Paper) -> str:
    """Lazily generate the paper-level QR (encoding the public landing URL)
    if it doesn't yet exist on disk. Returns the filename."""
    import qrcode

    qr_folder = current_app_qr_folder()
    filename = paper_qr_filename(paper.id)
    full_path = os.path.join(qr_folder, filename)
    if os.path.exists(full_path):
        return filename

    if project_visibility(paper) == "unlisted":
        if not paper.share_token:
            paper.share_token = secrets.token_urlsafe(24)
            db.session.commit()
        target_url = public_url("project_share", share_token=paper.share_token)
    else:
        target_url = public_url("paper_public", slug=paper.slug)
    qr = qrcode.QRCode(
        version=1,
        error_correction=qrcode.constants.ERROR_CORRECT_M,
        box_size=10,
        border=4,
    )
    qr.add_data(target_url)
    qr.make(fit=True)
    img = qr.make_image(fill_color="black", back_color="white")
    img.save(full_path)
    mirror_file(full_path, f"qr_codes/{filename}")
    return filename


def invalidate_paper_qr(paper: Paper) -> None:
    """Drop the cached project QR so it is regenerated for the current
    visibility (public page vs. review link) on next request."""
    filename = paper_qr_filename(paper.id)
    cleanup_file(os.path.join(current_app_qr_folder(), filename))
    try:
        mirror_delete(f"qr_codes/{filename}")
    except Exception:  # best-effort; the regenerated file is re-mirrored
        logger.warning("Could not delete mirrored project QR %s", filename, exc_info=True)


def current_app_qr_folder() -> str:
    from flask import current_app

    return current_app.config["QR_FOLDER"]


def converter_message(converter: STLConverter, fallback: str) -> str:
    return "; ".join(converter.errors) if converter.errors else fallback


def cleanup_dir(path: str | None) -> None:
    if not path:
        return
    import shutil

    try:
        if os.path.isdir(path):
            shutil.rmtree(path)
    except OSError as e:
        logger.warning("Failed to remove directory %s: %s", path, e)


def cleanup_file(path: str | None) -> None:
    if not path:
        return
    try:
        if os.path.exists(path):
            os.remove(path)
    except OSError as e:
        logger.warning("Failed to remove file %s: %s", path, e)


def cleanup_model_files(app: Flask, model: Model3D) -> None:
    cleanup_paths(collect_model_file_paths(app, model))


def collect_model_file_paths(app: Flask, model: Model3D) -> list[tuple[str, str]]:
    paths = []
    if model.glb_path:
        paths.append(("dir", os.path.dirname(model.glb_path)))
    # The originals (uploads/<id>/v<n>), and a raw scan still waiting for the worker.
    paths += [("dir", os.path.join(app.config[key], model.id)) for key in ("UPLOAD_FOLDER", "MEDICAL_STAGING_FOLDER")]
    if model.qr_code_path:
        paths.append(("file", os.path.join(app.config["QR_FOLDER"], os.path.basename(model.qr_code_path))))
    return paths


def model_r2_keys(model_id: str) -> list[str]:
    """R2 keys of a model's mirrored files. A key ending in "/" stands for
    everything in that folder."""
    return [f"converted/{model_id}/", f"uploads/{model_id}/", f"qr_codes/qr_{model_id}.png"]


def collect_paper_r2_keys(app: Flask, paper: Paper) -> list[str]:
    """R2 keys of a project's models, documents and QR code."""
    prefixes = {os.path.join(app.config["PDF_FOLDER"], ""): "pdfs", os.path.join(app.config["QR_FOLDER"], ""): "qr_codes"}
    keys = [key for model in paper.models for key in model_r2_keys(model.id)]
    for _, path in collect_paper_file_paths(app, paper):
        prefix = prefixes.get(os.path.join(os.path.dirname(path), ""))
        if prefix:
            keys.append(f"{prefix}/{os.path.basename(path)}")
    return list(dict.fromkeys(keys))


def collect_paper_file_paths(app: Flask, paper: Paper) -> list[tuple[str, str]]:
    paths = []
    for model in paper.models:
        paths.extend(collect_model_file_paths(app, model))
    if paper.pdf_path:
        paths.append(("file", os.path.join(app.config["PDF_FOLDER"], os.path.basename(paper.pdf_path))))
    for article in paper.articles:
        if article.pdf_path:
            paths.append(("file", os.path.join(app.config["PDF_FOLDER"], os.path.basename(article.pdf_path))))
    for attachment in paper.attachments:
        if attachment.source_path:
            paths.append(("file", os.path.join(app.config["PDF_FOLDER"], os.path.basename(attachment.source_path))))
        if attachment.preview_pdf_path and attachment.preview_pdf_path != attachment.source_path:
            paths.append(("file", os.path.join(app.config["PDF_FOLDER"], os.path.basename(attachment.preview_pdf_path))))
        paths.extend(("file", path) for path in talk_media_paths(attachment.id))
    paths.append(("file", os.path.join(app.config["QR_FOLDER"], paper_qr_filename(paper.id))))
    return paths


def mark_model_failed(
    model_id: str,
    message: str,
    *,
    is_replacement: bool = False,
    job: ConversionJob | None = None,
    version: ModelVersion | None = None,
) -> None:
    model = db.session.get(Model3D, model_id)
    if not model:
        return
    truncated = (message or "")[:ERROR_MESSAGE_MAX_LENGTH]
    if is_replacement:
        # Preserve the previous working processing_status (e.g. "ready") so
        # the public viewer keeps serving the old GLB. Surface the failure
        # via the dedicated replacement_* fields plus a marker status.
        model.processing_status = "replacement_failed"
        model.replacement_status = "replacement_failed"
        model.replacement_error = truncated
    else:
        model.processing_status = "failed"
        model.processing_error = truncated
    if job is not None:
        job.status = "failed"
        job.error = truncated
        job.finished_at = datetime.now(UTC)
    if version is not None:
        version.status = "failed"
        version.error = truncated
    try:
        db.session.commit()
        track_event(
            "model_conversion_failed",
            owner_user_id=model.user_id,
            project_id=model.paper_id,
            model_id=model.id,
            properties={"replacement": is_replacement},
        )
    except SQLAlchemyError:
        db.session.rollback()


PROGRESS_WRITE_INTERVAL_SECONDS = 0.5
QUEUED_STAGE = "Waiting for the converter"
_progress_state = {"model_id": None, "stage_key": None, "at": 0.0}


def report_processing_progress(model_id: str, percent: float, stage: str | None = None) -> None:
    """Record live conversion progress (0-100 + a short stage label) on the model.

    Uses its own short connection (one UPDATE, committed at once), so the job's
    ORM session and any rows it holds are left alone. Writes are throttled to one
    per PROGRESS_WRITE_INTERVAL_SECONDS, except when the stage label changes
    (digits ignored, so "slices 12 / 240" and "slices 13 / 240" are one stage).
    Best-effort: a failed write never fails the conversion. The label must never
    contain filenames or patient data.
    """
    percent = max(0, min(100, int(round(percent))))
    stage = (stage or "").strip()[:120] or None
    stage_key = re.sub(r"\d+", "#", stage or "")
    now = time.monotonic()
    state = _progress_state
    if state["model_id"] == model_id and state["stage_key"] == stage_key and now - state["at"] < PROGRESS_WRITE_INTERVAL_SECONDS:
        return
    state.update(model_id=model_id, stage_key=stage_key, at=now)
    table = Model3D.__table__
    try:
        with db.engine.begin() as connection:
            connection.execute(
                table.update().where(table.c.id == model_id).values(processing_progress=percent, processing_stage=stage)
            )
    except SQLAlchemyError:
        logger.warning("Could not record conversion progress for model %s", model_id, exc_info=True)


def conversion_queue_position(model_id: str) -> int | None:
    """1 = next in line, for the model's waiting conversion job; None when it
    is not waiting (already running, or nothing queued). Counts every pending
    job created before it: the worker runs jobs one at a time, oldest first."""
    job = (
        ConversionJob.query.filter(
            ConversionJob.model_id == model_id,
            ConversionJob.status == "pending",
            ConversionJob.job_type.in_(("model_upload", "model_replace")),
        )
        .order_by(ConversionJob.id.desc())
        .first()
    )
    if job is None:
        return None
    ahead = ConversionJob.query.filter(
        ConversionJob.status == "pending",
        or_(
            ConversionJob.created_at < job.created_at,
            (ConversionJob.created_at == job.created_at) & (ConversionJob.id < job.id),
        ),
    ).count()
    return ahead + 1


def _converter_progress_reporter(model_id: str, low: float, high: float):
    """Callback for converters: maps their own 0-100 into the [low, high] slice of the whole job."""
    app = current_app._get_current_object()

    def report(percent: float, stage: str | None = None) -> None:
        percent = max(0.0, min(100.0, float(percent)))
        with app.app_context():  # medical progress arrives from a poller thread
            report_processing_progress(model_id, low + (high - low) * percent / 100.0, stage)

    return report


def _get_converter_for_format(source_format: str, medical_preset: str | None = None):
    """Return a fresh converter instance for the given source format, or None."""
    fmt = (source_format or "").lower()
    if fmt == "stl":
        return STLConverter()
    if fmt == "obj":
        return OBJConverter()
    if fmt == "fbx":
        return FBXConverter()
    if fmt == "step":
        from converters.step_converter import STEPConverter

        return STEPConverter()
    if fmt in MEDICAL_SOURCE_FORMATS:
        from converters.medical import MedicalConverter

        return MedicalConverter(fmt, preset=medical_preset)
    return None


def merge_converter_layer_details(layers: list[dict], converter) -> list[dict]:
    """Add what the converter knows about each layer (e.g. a segmented
    structure's volume and colour) to the layers found in the GLB."""
    details = {item.get("name"): item for item in (getattr(converter, "layers", None) or [])}
    for layer in layers:
        extra = details.get(layer.get("name")) or {}
        if extra.get("volume_ml") is not None:
            layer["volume_ml"] = round(float(extra["volume_ml"]), 1)
        if extra.get("color") and not layer.get("color"):
            layer["color"] = extra["color"]
    return layers


def verified_layer_info(
    glb_path: str, layers: list[dict], notes: list[str] | None = None, metrics: dict | None = None
) -> dict | None:
    """Layer info stored on the model, or None. Re-read after optimization:
    the panel toggles materials by name, so every layer's materials must
    still be there. ``metrics`` (see converters/layer_metrics.py) is kept for
    the layers that remain."""
    notes = [note for note in (notes or []) if note]
    if not layers:
        return {"layers": [], "notes": notes} if notes else None
    try:
        present = {name for item in read_layers(glb_path) for name in item.get("materials", [])}
    except Exception:
        logger.exception("Could not re-read layers from %s", glb_path)
        present = set()
    if any(name not in present for layer in layers for name in layer.get("materials", [])):
        logger.warning("Layer materials did not survive optimization for %s; hiding the layer panel", glb_path)
        notes.append("The parts of this model could not be kept as separate layers, so it is shown as one piece.")
        return {"layers": [], "notes": notes}
    keep = ("name", "materials", "color", "volume_ml", "count")
    info = {"layers": [{key: layer[key] for key in keep if layer.get(key) is not None} for layer in layers], "notes": notes}
    metrics = restrict_metrics(metrics, (layer.get("name") for layer in layers))
    if metrics:
        info["metrics"] = metrics
        info["metrics_public"] = True
    return info


def _run_converter(converter, source_path: str, glb_path: str, *, color: str | None, source_unit: str) -> bool:
    """Call converter.convert with backwards-compatible kwargs."""
    try:
        return converter.convert(source_path, glb_path, color=color, source_unit=source_unit)
    except TypeError:
        return converter.convert(source_path, glb_path, color=color)


def finalize_converted_glb(glb_path: str, *, source_dir: str, keep_layers: bool = False) -> None:
    """Pack texture references, ensure baseline PBR materials, optimize, and validate GLB output.

    keep_layers: the model has viewer layers (one named material per part), so
    the optimizer must not merge parts or materials."""
    embed_external_textures(glb_path, search_dirs=[source_dir, os.path.dirname(glb_path)])
    # Normalize any KHR_materials_pbrSpecularGlossiness materials (FBX-derived or
    # legacy GLB uploads) to core metallic-roughness so model-viewer renders
    # their textures. Best-effort; runs before optimize so webp compression and
    # prune operate on the final material set.
    normalize_specular_glossiness(glb_path)
    # Repair FBX2glTF's opacity-to-alpha mapping bug: materials that carried an
    # FBX transparency channel can land with baseColorFactor alpha 0.0 (fully
    # transparent → textured but invisible, e.g. tree foliage). Restore them so
    # the texture renders. Runs before optimize so prune/webp see final alpha.
    repair_transparent_base_color(glb_path)
    # Foliage/leaf-card materials come out of FBX2glTF as alphaMode=BLEND, which
    # renders the alpha-cutout cards washed/semi-transparent (white leaves) — worse
    # in iOS AR. Switch textured BLEND materials to MASK (alpha cutout) for crisp
    # foliage in both model-viewer and AR.
    mask_cutout_textures(glb_path)
    # Bake a non-white baseColorFactor tint into its baseColorTexture so the colour
    # lives in the texture itself. Spec-gloss FBX (after metalrough conversion) keeps
    # the diffuse colour in baseColorFactor with a neutral texture; model-viewer
    # renders texture × factor fine, but Blender's USD exporter drops the factor
    # multiply, so iOS AR shows grey foliage. Runs before optimize_glb (which prunes
    # the orphaned originals) and before validation. Web output is unchanged (the
    # product is computed in linear space, exactly as the renderer would).
    bake_base_color_factor(glb_path)
    ensure_pbr_materials(glb_path)
    # Tame absurd sizes (almost always a unit error, e.g. an FBX mis-converted to
    # ~150 m) so AR doesn't place a giant model you stand inside. Runs before
    # optimize_glb because Draco-compressed geometry can't be measured. Legitimate
    # large models (under AR_MAX_PLAUSIBLE_EXTENT_M) are left untouched.
    clamp_oversized_glb(glb_path)
    optimize_glb(glb_path, keep_layers=keep_layers)
    validate_glb_quality(glb_path)


def process_model_upload_job(
    app: Flask,
    *,
    model_id: str,
    upload_dir: str,
    converted_dir: str,
    source_path: str,
    glb_path: str,
    usdz_path: str,
    source_format: str,
    color: str | None,
    source_unit: str,
    is_replacement: bool = False,
    job_id: int | None = None,
    version_id: int | None = None,
    medical_preset: str | None = None,
) -> None:
    """Convert/copy the uploaded model and update Model3D / ConversionJob /
    ModelVersion rows. Runs synchronously in tests, or in the isolated worker
    process via the DB-backed queue.

    Atomicity: replacement writes go to a sibling ".new" file first and are
    swapped in only after a successful conversion, so the previous working
    GLB is preserved on failure.
    """
    with app.app_context():
        model = db.session.get(Model3D, model_id)
        if not model:
            cleanup_dir(upload_dir)
            cleanup_dir(converted_dir)
            return

        job = db.session.get(ConversionJob, job_id) if job_id is not None else None
        version = db.session.get(ModelVersion, version_id) if version_id is not None else None
        if job is not None and job.status != "processing":
            # The worker path (run_next_conversion_job) already claimed the job
            # (status/started_at/attempts) under the row lock. Only the inline
            # path (tests / DEV_INLINE_JOBS) reaches here still 'pending', so
            # claim once here — incrementing again would double-count attempts
            # and halve the production retry budget.
            job.status = "processing"
            job.started_at = datetime.now(UTC)
            job.attempts = (job.attempts or 0) + 1
        if version is not None:
            version.status = "processing"
        if not is_replacement:
            model.processing_status = "processing"
            model.processing_error = None
        else:
            model.replacement_status = "replacement_processing"
            model.replacement_error = None
        db.session.commit()
        report_processing_progress(model_id, 2, "Checking the file" if source_format == "glb" else "Converting")

        # For replacements we write to a sibling "<basename>.new.glb" path
        # (keeping the .glb extension so trimesh and friends pick the right
        # exporter) and only os.replace() it onto glb_path on success. This
        # guarantees that a failed conversion never corrupts the previously
        # working GLB.
        if is_replacement:
            base, ext = os.path.splitext(glb_path)
            target_glb = f"{base}.new{ext}"
        else:
            target_glb = glb_path

        try:
            converter = None
            if source_format == "glb":
                glb_errors = validate_glb_file(source_path)
                if glb_errors:
                    cleanup_file(target_glb)
                    mark_model_failed(
                        model_id,
                        "Invalid GLB file: " + "; ".join(glb_errors),
                        is_replacement=is_replacement,
                        job=job,
                        version=version,
                    )
                    cleanup_dir(upload_dir)
                    return
                os.makedirs(os.path.dirname(target_glb), exist_ok=True)
                shutil.copy2(source_path, target_glb)
                if color:
                    rgba = hex_to_rgba(color)
                    if rgba is not None:
                        try:
                            enrich_glb_for_ar(target_glb, rgba)
                        except Exception:
                            logger.exception("enrich_glb_for_ar failed for direct GLB upload")
            elif source_format == "stl":
                stl_errors = validate_stl_file(source_path)
                if stl_errors:
                    cleanup_file(target_glb)
                    mark_model_failed(
                        model_id,
                        "Invalid STL file: " + "; ".join(stl_errors),
                        is_replacement=is_replacement,
                        job=job,
                        version=version,
                    )
                    cleanup_dir(upload_dir)
                    return
                converter = STLConverter()
                report_processing_progress(model_id, 5, "Converting")
                success = _run_converter(
                    converter, source_path, target_glb, color=color, source_unit=source_unit
                )
                if not success or not os.path.exists(target_glb):
                    cleanup_file(target_glb)
                    mark_model_failed(
                        model_id,
                        "Conversion failed: "
                        + converter_message(converter, "The file could not be converted to GLB."),
                        is_replacement=is_replacement,
                        job=job,
                        version=version,
                    )
                    cleanup_dir(upload_dir)
                    return
            else:
                converter = _get_converter_for_format(source_format, medical_preset)
                if converter is None:
                    mark_model_failed(
                        model_id,
                        f"Unsupported source format: {source_format}",
                        is_replacement=is_replacement,
                        job=job,
                        version=version,
                    )
                    cleanup_dir(upload_dir)
                    return
                # Converters with real sub-progress (medical, STEP) report into the 5-65% slice.
                converter.progress_callback = _converter_progress_reporter(model_id, 5, 65)
                report_processing_progress(model_id, 5, "Converting")
                success = _run_converter(
                    converter, source_path, target_glb, color=color, source_unit=source_unit
                )
                if not success or not os.path.exists(target_glb):
                    cleanup_file(target_glb)
                    mark_model_failed(
                        model_id,
                        "Conversion failed: "
                        + converter_message(converter, "The file could not be converted to GLB."),
                        is_replacement=is_replacement,
                        job=job,
                        version=version,
                    )
                    cleanup_dir(upload_dir)
                    return

            # Measure bounding-box dimensions from the *uncompressed* GLB before
            # finalize_converted_glb() applies Draco compression. trimesh cannot
            # read Draco-compressed geometry, so measuring afterwards yields
            # "Not measured". Captured here and cached on the model row below.
            report_processing_progress(model_id, 66, "Building layers")
            measured_dimensions_cm = compute_glb_dimensions_cm(target_glb)

            # Viewer layers: one named material per part / structure, so the
            # viewer can show and hide them. Best-effort; a model without
            # layers simply has no layer panel.
            layers = []
            try:
                layers = normalize_layers(target_glb)
            except Exception:
                logger.exception("normalize_layers failed for model %s; continuing without layers", model_id)
            layers = merge_converter_layer_details(layers, converter)

            # Measurements need the uncompressed geometry, so they are taken
            # before finalize_converted_glb() applies Draco. Best-effort.
            if len(layers) >= 2:
                report_processing_progress(model_id, 72, "Measuring layers")
            layer_metrics = compute_layer_metrics(target_glb, layers) if len(layers) >= 2 else None
            if len(layers) >= 2 and layer_metrics is None:
                logger.warning("Layer measurements unavailable for model %s", model_id)

            report_processing_progress(model_id, 78, "Compressing geometry")
            try:
                finalize_converted_glb(target_glb, source_dir=os.path.dirname(source_path), keep_layers=bool(layers))
            except GLBQualityError as e:
                cleanup_file(target_glb)
                mark_model_failed(
                    model_id,
                    "Conversion quality check failed: " + str(e),
                    is_replacement=is_replacement,
                    job=job,
                    version=version,
                )
                cleanup_dir(upload_dir)
                return

            # Atomic swap for replacements: the previous working GLB is only
            # overwritten when the new GLB is fully on disk.
            if is_replacement and target_glb != glb_path:
                os.replace(target_glb, glb_path)

            # On a replacement the GLB was just swapped for new geometry, so a
            # USDZ left from the previous version is stale — drop it so the iOS
            # AR companion is regenerated from the new GLB (otherwise Quick Look
            # keeps serving the old model).
            if is_replacement and os.path.exists(usdz_path):
                cleanup_file(usdz_path)
            if os.path.exists(glb_path) and not os.path.exists(usdz_path):
                report_processing_progress(model_id, 88, "Preparing iPhone AR file")
                try:
                    convert_glb_to_usdz(glb_path, usdz_path)
                except Exception:  # USDZ companion is best-effort.
                    logger.exception("USDZ generation failed; continuing without iOS companion.")

            report_processing_progress(model_id, 94, "Creating preview image")
            model = db.session.get(Model3D, model_id)
            if not model:
                return

            ensure_model_qr_link(model)
            qr_filename = generate_model_qr(model, app.config["QR_FOLDER"])
            model.qr_code_path = qr_filename
            model.file_size = os.path.getsize(glb_path)
            # Dimensions were measured above from the uncompressed GLB (trimesh
            # cannot read the Draco-compressed output). Fall back to a post-
            # finalize measurement only if the pre-compression read failed.
            model.dimensions_cm = measured_dimensions_cm or compute_glb_dimensions_cm(glb_path)
            poster_png = os.path.join(os.path.dirname(glb_path), "poster.png")
            if generate_poster(glb_path, poster_png):
                model.poster_path = poster_png
            report_processing_progress(model_id, 97, "Finishing")
            model.processing_status = "ready"
            model.processing_error = None
            model.processing_progress = 100
            model.processing_stage = None
            previous_info = model.layer_info if isinstance(model.layer_info, dict) else {}
            model.layer_info = verified_layer_info(glb_path, layers, getattr(converter, "notes", None), layer_metrics)
            if model.layer_info and model.layer_info.get("metrics") and "metrics_public" in previous_info:
                model.layer_info["metrics_public"] = bool(previous_info["metrics_public"])  # kept across replacements
            if color:
                model.appearance_color = color
            if is_replacement:
                model.replacement_status = "ready"
                model.replacement_error = None
            reapply_model_license(model)

            if job is not None:
                job.status = "completed"
                job.error = None
                job.finished_at = datetime.now(UTC)
            if version is not None:
                version.status = "ready"
                version.glb_path = glb_path
                version.file_size = model.file_size
                version.material_color = color
                version.error = None
            if source_format in MEDICAL_SOURCE_FORMATS:
                # The raw scan may carry patient data: keep only the GLB.
                model.original_source_path = None
                model.current_source_path = None
                if version is not None:
                    version.source_path = None

            db.session.add(
                AuditLog(
                    event_type="model_replaced" if is_replacement else "model_processed",
                    user_id=model.user_id,
                    resource_id=model_id,
                    details={"source_format": source_format},
                )
            )
            db.session.commit()
            if source_format in MEDICAL_SOURCE_FORMATS:
                cleanup_dir(upload_dir)
            track_event(
                "model_conversion_completed",
                owner_user_id=model.user_id,
                project_id=model.paper_id,
                model_id=model.id,
                properties={"source_format": source_format, "replacement": is_replacement},
            )
            # Mirror synchronously in the worker: the previous fire-and-forget
            # daemon threads could be killed when the worker exits/redeploys,
            # leaving a model marked "ready" whose files never reached R2 (then
            # lost on the next ephemeral-volume recycle).
            mirror_ok = mirror_directory_sync(
                os.path.join(app.config["CONVERTED_FOLDER"], model_id),
                f"converted/{model_id}",
            )
            model.r2_mirror_failed_at = None if mirror_ok else datetime.now(UTC)
            db.session.commit()
            if is_replacement:
                requeue_scene_ar(app, model)  # scene AR variants were cut from the old geometry
            if not mirror_ok:
                logger.error(
                    "R2 mirror incomplete for model %s; converted files may be "
                    "lost if the local volume is recycled.",
                    model_id,
                )
        except Exception:
            db.session.rollback()
            logger.exception("Background model processing failed")
            cleanup_file(target_glb)
            mark_model_failed(
                model_id,
                "Unexpected conversion error. Please check the file and try again.",
                is_replacement=is_replacement,
                job=job,
                version=version,
            )
            cleanup_dir(upload_dir)
            if not is_replacement:
                cleanup_dir(converted_dir)


def _build_default_ar_files(app: Flask, model: Model3D, glb_path: str, usdz_path: str) -> None:
    """The AR files for the model's default view. When the owner saved a layer
    view that hides or fades layers, Android gets converted/<id>/ar.glb (the GLB
    without / with those layers faded) and the USDZ is built from the same file
    (faded layers keep their opacity). Otherwise, or when that variant cannot be
    built, ar.glb is removed and the USDZ comes from the full GLB."""
    from layer_editor import default_ar_materials

    ar_glb = os.path.join(app.config["CONVERTED_FOLDER"], model.id, "ar.glb")
    hidden, faded = default_ar_materials(model)
    if (hidden or faded) and build_scene_variant(glb_path, ar_glb, hidden, faded):
        mirror_file(ar_glb, f"converted/{model.id}/ar.glb")
        convert_glb_to_usdz(ar_glb, usdz_path)
    else:
        if hidden or faded:
            logger.warning("Default-view AR variant failed for model %s; AR shows the full model", model.id)
        if os.path.exists(ar_glb):
            cleanup_file(ar_glb)
        mirror_delete(f"converted/{model.id}/ar.glb")
        convert_glb_to_usdz(glb_path, usdz_path)
    if os.path.exists(usdz_path):
        mirror_file(usdz_path, f"converted/{model.id}/model.usdz")


def process_usdz_regen_job(
    app: Flask,
    *,
    model_id: str,
    glb_path: str,
    usdz_path: str,
    job_id: int | None = None,
) -> None:
    """Regenerate a model's iOS USDZ companion from its (already-recolored) GLB.

    A viewer/edit recolor bakes the new color into the GLB inline (fast), but the
    Blender USDZ export is heavy and must stay in the worker — the web request
    only enqueues this. The GLB itself is not touched here.
    """
    with app.app_context():
        model = db.session.get(Model3D, model_id)
        job = db.session.get(ConversionJob, job_id) if job_id is not None else None
        if job is not None and job.status != "processing":
            # Inline path (tests / DEV_INLINE_JOBS) reaches here still "pending";
            # the worker path already claimed it under the row lock.
            job.status = "processing"
            job.started_at = datetime.now(UTC)
            job.attempts = (job.attempts or 0) + 1
            db.session.commit()
        if model is not None:
            ensure_local(glb_path, f"converted/{model_id}/model.glb")
            if not os.path.exists(glb_path):
                logger.warning("USDZ regen skipped: GLB missing for model %s", model_id)
            else:
                # Drop the stale companion so the recolored GLB is re-exported;
                # Quick Look would otherwise keep serving the old color.
                if os.path.exists(usdz_path):
                    cleanup_file(usdz_path)
                try:
                    _build_default_ar_files(app, model, glb_path, usdz_path)
                except Exception:  # USDZ is a best-effort companion.
                    logger.exception(
                        "USDZ regen failed for model %s (color is saved to the GLB regardless)",
                        model_id,
                    )
        if job is not None:
            job.status = "completed"
            job.error = None
            job.finished_at = datetime.now(UTC)
            try:
                db.session.commit()
            except SQLAlchemyError:
                db.session.rollback()


def build_ar_doctor_report(app: Flask, model: Model3D | None) -> dict:
    """Diagnose iOS USDZ generation: is Blender on PATH and can it convert?

    Reports whether the `blender` binary is present, its version, the Python
    environment Blender uses, and the result of a live GLB->USDZ conversion on
    ``model``. Runs Blender (minutes of CPU), so it is only ever called from
    the worker (``ar_doctor`` job), never from a web request.
    """
    import shutil as _shutil
    import subprocess as _subprocess
    import tempfile as _tempfile

    report = {
        "blender_on_path": _shutil.which("blender"),
        "blender_version": None,
        "blender_python": None,
        "test_model_id": None,
        "glb_found": False,
        "conversion_ok": None,
        "conversion_stderr": None,
    }

    if report["blender_on_path"]:
        try:
            vproc = _subprocess.run(
                ["blender", "--version"],
                stdout=_subprocess.PIPE, stderr=_subprocess.PIPE,
                text=True, timeout=60,
            )
            report["blender_version"] = (vproc.stdout or vproc.stderr or "").strip().splitlines()[:2]
        except Exception as exc:  # noqa: BLE001
            report["blender_version"] = f"error running blender --version: {exc}"

        # Probe the python environment Blender actually uses, so we know
        # exactly where numpy must live (Blender's bundled python vs system).
        probe = (
            "import sys,os\n"
            "print('PREFIX', sys.prefix)\n"
            "print('PYVER', '%d.%d' % sys.version_info[:2])\n"
            "print('EXEC', sys.executable)\n"
            "bindir = os.path.join(sys.prefix, 'bin')\n"
            "print('BINDIR_EXISTS', os.path.isdir(bindir))\n"
            "print('BIN', sorted(f for f in (os.listdir(bindir) if os.path.isdir(bindir) else []) if f.startswith('python')))\n"
            "try:\n"
            "    import numpy; print('NUMPY_OK', numpy.__version__, numpy.__file__)\n"
            "except Exception as e:\n"
            "    print('NUMPY_FAIL', repr(e))\n"
        )
        try:
            pproc = _subprocess.run(
                ["blender", "--background", "--factory-startup", "--python-expr", probe],
                stdout=_subprocess.PIPE, stderr=_subprocess.PIPE,
                text=True, timeout=120,
            )
            combined = (pproc.stdout or "") + "\n" + (pproc.stderr or "")
            report["blender_python"] = [
                ln for ln in combined.splitlines()
                if ln.startswith(("PREFIX", "PYVER", "EXEC", "BINDIR_EXISTS", "BIN", "NUMPY_"))
            ]
        except Exception as exc:  # noqa: BLE001
            report["blender_python"] = f"probe error: {exc}"

    if model is not None:
        report["test_model_id"] = model.id
        glb_path = os.path.join(app.config["CONVERTED_FOLDER"], model.id, "model.glb")
        if not os.path.exists(glb_path):
            ensure_local(glb_path, f"converted/{model.id}/model.glb")
        report["glb_found"] = os.path.exists(glb_path)
        if report["glb_found"] and report["blender_on_path"]:
            blender_script = os.path.join(
                os.path.dirname(os.path.abspath(__file__)),
                "tools", "blender_usdz_export.py",
            )
            with _tempfile.TemporaryDirectory() as tmp:
                out_usdz = os.path.join(tmp, "test.usdz")
                # Mirror convert_glb_to_usdz: feed Blender a Draco-free copy,
                # since stored GLBs are Draco-compressed and Debian's Blender
                # importer cannot decode Draco.
                from converters.glb_optimize import decompress_glb
                input_glb = glb_path
                plain = os.path.join(tmp, "plain.glb")
                report["decompressed"] = bool(decompress_glb(glb_path, plain))
                if report["decompressed"]:
                    input_glb = plain
                try:
                    cproc = _subprocess.run(
                        ["blender", "--background", "--python", blender_script,
                         "--", input_glb, out_usdz],
                        stdout=_subprocess.PIPE, stderr=_subprocess.PIPE,
                        text=True, timeout=300,
                    )
                    produced = os.path.exists(out_usdz) and os.path.getsize(out_usdz) > 0
                    report["conversion_ok"] = bool(cproc.returncode == 0 and produced)
                    report["conversion_stderr"] = (cproc.stderr or cproc.stdout or "")[-1500:]
                except Exception as exc:  # noqa: BLE001
                    report["conversion_ok"] = False
                    report["conversion_stderr"] = f"exception: {exc}"

    return report


def process_ar_doctor_job(
    app: Flask,
    *,
    model_id: str,
    job_id: int | None = None,
) -> None:
    """Worker side of the admin "AR doctor": store the report on the job."""
    with app.app_context():
        model = db.session.get(Model3D, model_id)
        job = db.session.get(ConversionJob, job_id) if job_id is not None else None
        if job is not None and job.status != "processing":
            job.status = "processing"
            job.started_at = datetime.now(UTC)
            job.attempts = (job.attempts or 0) + 1
            db.session.commit()
        error = None
        try:
            report = build_ar_doctor_report(app, model)
        except Exception as exc:
            logger.exception("AR doctor job failed")
            report = None
            error = f"{type(exc).__name__}: {exc}"[:ERROR_MESSAGE_MAX_LENGTH]
        if job is not None:
            job.status = "failed" if error else "completed"
            job.error = error
            job.finished_at = datetime.now(UTC)
            job.payload = {**(job.payload or {}), "report": report}
        try:
            db.session.commit()
        except SQLAlchemyError:
            db.session.rollback()


def process_poster_job(
    app: Flask,
    *,
    model_id: str,
    job_id: int | None = None,
) -> None:
    """Render (or re-render) a model's poster.png preview in the worker.

    Optional job: a failure is recorded on the job only, never on the model.
    The render backend used ("pyrender", or the flat "rasterize" fallback when
    OSMesa is unavailable) is kept on the job payload for the admin.
    """
    from converters.poster import generate_poster_backend

    with app.app_context():
        model = db.session.get(Model3D, model_id)
        job = db.session.get(ConversionJob, job_id) if job_id is not None else None
        if job is not None and job.status != "processing":
            job.status = "processing"
            job.started_at = datetime.now(UTC)
            job.attempts = (job.attempts or 0) + 1
            db.session.commit()
        backend = None
        error = None
        try:
            if model is None or not model.glb_path:
                error = "Model or its GLB path is missing."
            else:
                glb_path = model.glb_path
                ensure_local(glb_path, f"converted/{model_id}/model.glb")
                if not os.path.exists(glb_path):
                    error = "The converted GLB file is missing."
                else:
                    poster_png = os.path.join(os.path.dirname(glb_path), "poster.png")
                    backend = generate_poster_backend(glb_path, poster_png)
                    if backend:
                        model.poster_path = poster_png
                        db.session.commit()
                        mirror_file(poster_png, f"converted/{model_id}/poster.png")
                    else:
                        error = "No poster render backend could render this GLB."
        except Exception as exc:
            db.session.rollback()
            logger.exception("Poster job failed for model %s", model_id)
            error = f"{type(exc).__name__}: {exc}"[:ERROR_MESSAGE_MAX_LENGTH]
        if job is not None:
            job.status = "failed" if error else "completed"
            job.error = error
            job.finished_at = datetime.now(UTC)
            if backend:
                job.payload = {**(job.payload or {}), "backend": backend}
        try:
            db.session.commit()
        except SQLAlchemyError:
            db.session.rollback()


def process_r2_mirror_job(
    app: Flask,
    *,
    model_id: str,
    job_id: int | None = None,
    requested_by: int | None = None,
) -> None:
    """Re-upload a model's converted folder to R2 (admin "Retry mirror").

    Optional job: a failure is recorded on the job and keeps the model's
    ``r2_mirror_failed_at`` flag; only a real, complete mirror clears it.
    ``mirror_directory_sync`` reports success when R2 is off or the folder is
    missing, so both are refused here as well as in the web request.
    """
    with app.app_context():
        model = db.session.get(Model3D, model_id)
        job = db.session.get(ConversionJob, job_id) if job_id is not None else None
        if job is not None and job.status != "processing":
            job.status = "processing"
            job.started_at = datetime.now(UTC)
            job.attempts = (job.attempts or 0) + 1
            db.session.commit()
        error = None
        try:
            local_dir = os.path.join(app.config["CONVERTED_FOLDER"], model_id)
            if model is None:
                error = "Model is missing."
            elif not r2_mirror_enabled():
                error = "R2 mirror is not enabled on this server."
            elif not os.path.isdir(local_dir):
                error = "The converted files for this model are missing locally."
            elif mirror_directory_sync(local_dir, f"converted/{model_id}"):
                model.r2_mirror_failed_at = None
                db.session.add(AuditLog(
                    event_type="admin_model_mirror_retried", user_id=requested_by, resource_id=model_id,
                ))
            else:
                model.r2_mirror_failed_at = datetime.now(UTC)
                error = "R2 mirror failed again. Check R2 credentials/connectivity."
        except Exception as exc:
            db.session.rollback()
            logger.exception("R2 mirror job failed for model %s", model_id)
            error = f"{type(exc).__name__}: {exc}"[:ERROR_MESSAGE_MAX_LENGTH]
        if job is not None:
            job.status = "failed" if error else "completed"
            job.error = error
            job.finished_at = datetime.now(UTC)
        try:
            db.session.commit()
        except SQLAlchemyError:
            db.session.rollback()


def process_layer_metrics_job(
    app: Flask,
    *,
    model_id: str,
    glb_path: str,
    job_id: int | None = None,
) -> None:
    """Backfill per-layer measurements for a model processed before they existed.

    Reads the stored GLB (decompressing a Draco copy into a temp dir first, as
    trimesh cannot read Draco geometry) and writes ``layer_info["metrics"]``.
    The GLB itself is never touched. Skips quietly when the model has fewer
    than two layers or its GLB is missing.
    """
    from converters.glb_optimize import decompress_glb, glb_has_draco

    with app.app_context():
        model = db.session.get(Model3D, model_id)
        job = db.session.get(ConversionJob, job_id) if job_id is not None else None
        if job is not None and job.status != "processing":
            job.status = "processing"
            job.started_at = datetime.now(UTC)
            job.attempts = (job.attempts or 0) + 1
            db.session.commit()
        try:
            layers = model_layers(model) if model is not None else []
            if len(layers) >= 2:
                ensure_local(glb_path, f"converted/{model_id}/model.glb")
            if len(layers) < 2 or not os.path.exists(glb_path):
                logger.info("Layer measurements skipped for model %s: no layers or GLB missing", model_id)
            else:
                with tempfile.TemporaryDirectory(prefix="academicar-metrics-") as tmp:
                    source = glb_path
                    if glb_has_draco(glb_path):
                        plain = os.path.join(tmp, "plain.glb")
                        source = plain if decompress_glb(glb_path, plain) else None
                    metrics = compute_layer_metrics(source, layers) if source else None
                if metrics is None:
                    logger.warning("Layer measurements unavailable for model %s", model_id)
                else:
                    db.session.refresh(model)  # the layer editor may have run meanwhile
                    current = model_layers(model)
                    metrics = restrict_metrics(metrics, (layer.get("name") for layer in current))
                    if metrics:
                        info = dict(model.layer_info)
                        info["metrics"] = metrics
                        info.setdefault("metrics_public", True)
                        model.layer_info = info  # new dict: JSON columns do not track in-place changes
        except Exception:
            db.session.rollback()
            logger.exception("Layer measurements job failed for model %s", model_id)
        if job is not None:
            job.status = "completed"
            job.error = None
            job.finished_at = datetime.now(UTC)
        try:
            db.session.commit()
        except SQLAlchemyError:
            db.session.rollback()


def _scene_ar_materials(scene: ModelScene, model: Model3D) -> tuple[set, dict, dict]:
    """(hidden material names, faded material name -> opacity, material name ->
    "#rrggbb" colour) of a saved scene. Layer names the model no longer has (a
    stale scene) are ignored."""
    by_name = {str(layer.get("name")): layer.get("materials") or [] for layer in model_layers(model)}
    hidden: set = set()
    faded: dict = {}
    colors: dict = {}
    layers = (scene.state or {}).get("layers")
    for name, entry in (layers.items() if isinstance(layers, dict) else []):
        if name not in by_name or not isinstance(entry, dict):
            continue
        if entry.get("color"):
            colors.update({material: entry["color"] for material in by_name[name]})
        if entry.get("visible") is False:
            hidden.update(by_name[name])
        elif (entry.get("opacity", 1.0) or 0) < 1:
            for material in by_name[name]:
                faded[material] = min(faded.get(material, 1.0), float(entry["opacity"]))
    return hidden, {m: o for m, o in faded.items() if m not in hidden}, {m: c for m, c in colors.items() if m not in hidden}


def _set_scene_ar(scene: ModelScene, status: str, glb: str | None = None, usdz: str | None = None) -> None:
    scene.ar_status = status
    scene.ar_glb_path = glb
    scene.ar_usdz_path = usdz
    sizes = [os.path.getsize(p) for p in (glb, usdz) if p and os.path.exists(p)]
    scene.ar_file_size = sum(sizes) if sizes else None


def process_scene_ar_job(app: Flask, *, scene_id: int, job_id: int | None = None) -> None:
    """Build a saved scene's AR variant: a GLB (and iOS USDZ) with only the
    layers the scene shows.

    Android Scene Viewer / iOS Quick Look have no layer or section controls,
    so a scene that hides, fades or recolours layers or cuts the model needs
    its own file. Files go to
    converted/<model>/scenes/<scene>.glb|usdz and are mirrored to R2. Optional
    like the layer-metrics backfill: a failure leaves ``ar_status`` "failed"
    (the viewer then opens the full model in AR) and never touches the model.
    """
    with app.app_context():
        scene = db.session.get(ModelScene, scene_id)
        job = db.session.get(ConversionJob, job_id) if job_id is not None else None
        if job is not None and job.status != "processing":
            job.status = "processing"
            job.started_at = datetime.now(UTC)
            job.attempts = (job.attempts or 0) + 1
            db.session.commit()
        try:
            model = scene.model if scene is not None else None
            if scene is None or model is None:
                logger.info("Scene AR skipped: scene %s no longer exists", scene_id)
            else:
                _build_scene_ar(app, scene, model)
        except Exception:
            db.session.rollback()
            logger.exception("Scene AR job failed for scene %s", scene_id)
            scene = db.session.get(ModelScene, scene_id)
            if scene is not None:
                remove_scene_ar_files(app.config["CONVERTED_FOLDER"], scene.model_id, scene.id)
                _set_scene_ar(scene, "failed")
        if job is not None:
            job.status = "completed"
            job.error = None
            job.finished_at = datetime.now(UTC)
        try:
            db.session.commit()
        except SQLAlchemyError:
            db.session.rollback()


def _build_scene_ar(app: Flask, scene: ModelScene, model: Model3D) -> None:
    folder = app.config["CONVERTED_FOLDER"]
    scene_dir = os.path.join(folder, model.id, "scenes")
    final_glb = os.path.join(scene_dir, f"{scene.id}.glb")
    final_usdz = os.path.join(scene_dir, f"{scene.id}.usdz")
    signature = scene_ar_signature(scene.state)
    hidden, faded, colors = _scene_ar_materials(scene, model)
    section = (scene.state or {}).get("section") if isinstance((scene.state or {}).get("section"), dict) else None

    if not scene_ar_enabled(model) or not (hidden or faded or colors or section):
        # Nothing to build: the full model is already this scene's AR view.
        remove_scene_ar_files(folder, model.id, scene.id)
        _set_scene_ar(scene, "none")
        return

    source = model.glb_path
    ensure_local(source, f"converted/{model.id}/model.glb")
    if not os.path.exists(source):
        logger.warning("Scene AR failed for scene %s: model GLB is missing", scene.id)
        remove_scene_ar_files(folder, model.id, scene.id)
        _set_scene_ar(scene, "failed")
        return
    # GLB + USDZ + working copies; same reserve rule as an upload.
    shortfall = upload_space_shortfall(
        folder, os.path.getsize(source), medical=False, min_free=int(app.config.get("STORAGE_MIN_FREE_BYTES") or 0)
    )
    if shortfall is not None:
        logger.error(
            "Storage low: skipping AR variant of scene %s (free=%d bytes, required=%d)",
            scene.id, shortfall["free"], shortfall["required"],
        )
        remove_scene_ar_files(folder, model.id, scene.id)
        _set_scene_ar(scene, "failed")
        return

    ok = build_scene_variant(source, final_glb, hidden, faded, colors=colors, section=section)
    usdz_ok = False
    if ok:
        with tempfile.TemporaryDirectory(prefix="academicar-scene-ar-") as tmp:
            # Blender carries each faded layer's opacity into the USDZ (Quick Look
            # renders UsdPreviewSurface opacity), so iOS shows the same view.
            usdz_source = final_glb
            tmp_usdz = os.path.join(tmp, "scene.usdz")
            try:
                usdz_ok = bool(usdz_source) and bool(convert_glb_to_usdz(usdz_source, tmp_usdz)) and os.path.exists(tmp_usdz)
            except Exception:  # USDZ is a best-effort companion, as for the full model.
                logger.exception("Scene USDZ failed for scene %s", scene.id)
            if usdz_ok:
                part = final_usdz + ".part"
                shutil.copyfile(tmp_usdz, part)
                os.replace(part, final_usdz)
    if not usdz_ok:
        cleanup_file(final_usdz)

    db.session.refresh(scene)
    if scene_ar_signature(scene.state) != signature:
        return  # saved again meanwhile: the job queued by that save builds the current view
    if not ok:
        remove_scene_ar_files(folder, model.id, scene.id)
        _set_scene_ar(scene, "failed")
        return
    glb_key, usdz_key = scene_ar_keys(model.id, scene.id)
    if not mirror_file_sync(final_glb, glb_key):
        logger.error("R2 mirror failed for scene %s AR variant", scene.id)
    if usdz_ok:
        mirror_file_sync(final_usdz, usdz_key)
    else:
        mirror_delete(usdz_key)
    _set_scene_ar(scene, "ready", final_glb, final_usdz if usdz_ok else None)


def requeue_scene_ar(app: Flask, model: Model3D, include_default: bool = True) -> None:
    """A new GLB (replacement, rescale, unit change) makes every scene variant
    stale: rebuild the ones whose scene hides or fades layers, and (unless the
    caller queues it itself) the AR files of a saved default layer view."""
    from layer_editor import default_ar_materials

    if include_default and any(default_ar_materials(model)):
        try:
            enqueue_conversion_job(
                app, model=model, job_type="usdz_regen",
                job_kwargs={
                    "model_id": model.id, "glb_path": model.glb_path,
                    "usdz_path": os.path.join(app.config["CONVERTED_FOLDER"], model.id, "model.usdz"),
                },
            )
        except SQLAlchemyError:
            db.session.rollback()
            logger.exception("Could not re-queue the default AR files for model %s", model.id)
    if not scene_ar_enabled(model):
        return
    try:
        for scene in list(model.scenes):
            if scene_ar_signature(scene.state):
                scene.ar_status = "queued"
                db.session.commit()
                enqueue_conversion_job(app, model=model, job_kwargs={"scene_id": scene.id}, job_type="scene_ar")
    except SQLAlchemyError:
        db.session.rollback()
        logger.exception("Could not re-queue scene AR variants for model %s", model.id)


def requeue_layer_metrics(app: Flask, model: Model3D) -> None:
    """Layer measurements are taken in the GLB's units, so a rescale or unit
    change leaves them stale: drop them and let the worker measure again."""
    info = model.layer_info if isinstance(model.layer_info, dict) else None
    if not info or not info.get("metrics"):
        return
    info = dict(info)
    info.pop("metrics", None)
    model.layer_info = info  # new dict: JSON columns do not track in-place changes
    try:
        db.session.commit()
        enqueue_conversion_job(
            app, model=model, job_kwargs={"model_id": model.id, "glb_path": model.glb_path}, job_type="layer_metrics"
        )
    except SQLAlchemyError:
        db.session.rollback()
        logger.exception("Could not re-queue layer measurements for model %s", model.id)


# Jobs that only add a convenience (measurements, scene AR files): when they run
# out of attempts they are failed on their own and never fail the model.
OPTIONAL_JOB_TYPES = ("layer_metrics", "scene_ar", "poster", "ar_doctor", "r2_mirror", "powerpoint_glb")


def _fail_scene_ar(job: ConversionJob) -> None:
    scene = db.session.get(ModelScene, (job.payload or {}).get("scene_id"))
    if scene is not None and scene.ar_status == "queued":
        scene.ar_status = "failed"  # the viewer falls back to the full model


def enqueue_conversion_job(
    app: Flask,
    *,
    model: Model3D,
    job_kwargs: dict,
    job_type: str = "model_upload",
) -> ConversionJob:
    """Persist a ConversionJob row for the isolated worker service.

    Tests and explicit local development runs may opt into inline execution,
    but production web processes only enqueue work and return.
    """
    job = ConversionJob(
        job_type=job_type,
        status="pending",
        model_id=model.id,
        user_id=model.user_id,
        payload=dict(job_kwargs),
    )
    db.session.add(job)
    db.session.commit()
    job_kwargs = dict(job_kwargs)
    job_kwargs["job_id"] = job.id
    if app.config.get("TESTING") or app.config.get("DEV_INLINE_JOBS"):
        # Tests and explicit local dev (DEV_INLINE_JOBS=1) run conversion inline
        # so uploads appear immediately without a separate worker process.
        if job_type == "usdz_regen":
            process_usdz_regen_job(app, **job_kwargs)
        elif job_type == "layer_metrics":
            process_layer_metrics_job(app, **job_kwargs)
        elif job_type == "poster":
            process_poster_job(app, **job_kwargs)
        elif job_type == "r2_mirror":
            process_r2_mirror_job(app, **job_kwargs)
        elif job_type == "ar_doctor":
            process_ar_doctor_job(app, **job_kwargs)
        elif job_type == "scene_ar":
            process_scene_ar_job(app, **job_kwargs)
        elif job_type == "powerpoint_glb":
            process_powerpoint_glb_job(app, **job_kwargs)
        else:
            process_model_upload_job(app, **job_kwargs)
    # Otherwise the ConversionJob row stays "pending" for the isolated worker
    # (worker.py / run_next_conversion_job) to claim. Production web processes
    # MUST NOT run CPU/RAM-heavy 3D conversions inline; doing so here would also
    # race the worker for the same job.
    return job


def reclaim_stuck_conversion_jobs(app: Flask) -> int:
    """Recover ConversionJob rows wedged in "processing".

    A job is only ever set to "processing" by an active worker; if it stays
    there past ``STUCK_JOB_TIMEOUT_SECONDS`` the worker that claimed it died
    mid-conversion (e.g. OOM-killed on a huge mesh) without ever reaching
    ``mark_model_failed``. Such jobs are reset to "pending" for another attempt,
    or marked "failed" (and the model surfaced as failed) once they have already
    burned through ``max_attempts``. Returns the number of jobs reclaimed.
    """
    timeout = int(app.config.get("STUCK_JOB_TIMEOUT_SECONDS", 3600) or 0)
    if timeout <= 0:
        return 0
    cutoff = datetime.now(UTC) - timedelta(seconds=timeout)
    # Only fetch rows that could actually be stale: aged past the cutoff, or
    # missing a start timestamp (so we can stamp one). Fresh, legitimately
    # running jobs are left untouched without loading them.
    candidates = (
        ConversionJob.query
        .filter(ConversionJob.status == "processing")
        .filter(or_(ConversionJob.started_at < cutoff, ConversionJob.started_at.is_(None)))
        .all()
    )
    reclaimed = 0
    for job in candidates:
        started = job.started_at
        if started is None:
            # No start timestamp to age out against; stamp one so the next pass
            # can reclaim it rather than leaving it wedged indefinitely. This
            # counts as a reclaim so the commit below actually runs — otherwise
            # the stamp is discarded and the job stays NULL/processing forever.
            job.started_at = datetime.now(UTC)
            reclaimed += 1
            continue
        if started.tzinfo is None:
            started = started.replace(tzinfo=UTC)
        if started >= cutoff:
            continue
        # model_replace jobs carry is_replacement so the model is surfaced as
        # "replacement_failed" (the previous working GLB keeps being served)
        # instead of a hard "failed" that would break the live viewer/QR.
        is_replacement = bool((job.payload or {}).get("is_replacement"))
        if (job.attempts or 0) >= (job.max_attempts or 3):
            app.logger.warning(
                "Reaping stuck conversion job %s (model=%s, attempts=%s): retry limit reached, marking failed.",
                job.id, job.model_id, job.attempts,
            )
            if job.job_type in OPTIONAL_JOB_TYPES:
                job.status = "failed"  # optional job: the model itself is fine
                job.error = "Background job did not finish (worker stopped)."
                job.finished_at = datetime.now(UTC)
                if job.job_type == "scene_ar":
                    _fail_scene_ar(job)
                reclaimed += 1
                continue
            mark_model_failed(
                job.model_id,
                "Conversion did not finish (worker stopped) and the retry limit was reached.",
                is_replacement=is_replacement,
                job=job,
            )
            # A raw medical scan must not outlive its failed job.
            payload = job.payload or {}
            if payload.get("source_format") in MEDICAL_SOURCE_FORMATS and payload.get("upload_dir"):
                cleanup_dir(payload["upload_dir"])
        else:
            app.logger.warning(
                "Reaping stuck conversion job %s (model=%s, attempts=%s): re-queuing for another attempt.",
                job.id, job.model_id, job.attempts,
            )
            job.status = "pending"
            job.started_at = None
        reclaimed += 1
    if reclaimed:
        try:
            db.session.commit()
        except SQLAlchemyError:
            db.session.rollback()
            return 0
    return reclaimed


def run_next_conversion_job(app: Flask) -> bool:
    """Pick up the oldest pending ConversionJob and run it.

    Used by ``worker.py`` for the Railway worker service. Returns True when a
    job was processed (or attempted), so the caller can immediately poll for
    the next job rather than sleeping.
    """
    with app.app_context():
        # First recover any jobs a previously-crashed worker left wedged in
        # "processing" so they re-enter the queue instead of getting stuck.
        reclaim_stuck_conversion_jobs(app)
        # Claim the oldest pending job atomically. On PostgreSQL/MySQL we take a
        # row lock with SKIP LOCKED so multiple concurrent workers never grab the
        # same job. SQLite ignores FOR UPDATE (single-writer), which is fine for
        # local/dev single-worker setups.
        query = (
            ConversionJob.query
            .filter(ConversionJob.status == "pending")
            .order_by(ConversionJob.created_at.asc())
        )
        if db.engine.dialect.name in {"postgresql", "mysql"}:
            query = query.with_for_update(skip_locked=True)
        job = query.first()
        if job is None:
            return False
        # Stop retrying a job that has already exhausted its attempts so a
        # deterministically-failing conversion cannot loop forever. Preserve the
        # replacement semantics so a failed model_replace keeps serving the old
        # GLB instead of breaking the live viewer.
        if job.job_type in OPTIONAL_JOB_TYPES and (job.attempts or 0) >= (job.max_attempts or 3):
            job.status = "failed"
            job.error = "Background job failed repeatedly."
            job.finished_at = datetime.now(UTC)
            if job.job_type == "scene_ar":
                _fail_scene_ar(job)
            db.session.commit()
            return True
        if (job.attempts or 0) >= (job.max_attempts or 3):
            mark_model_failed(
                job.model_id,
                "Conversion failed repeatedly and reached the retry limit.",
                is_replacement=bool((job.payload or {}).get("is_replacement")),
                job=job,
            )
            return True
        job.status = "processing"
        job.started_at = datetime.now(UTC)
        job.attempts = (job.attempts or 0) + 1
        try:
            db.session.commit()
        except SQLAlchemyError:
            db.session.rollback()
            return False
        payload = dict(job.payload or {})
        payload["job_id"] = job.id
        job_kind = job.job_type
    if job_kind == "usdz_regen":
        process_usdz_regen_job(app, **payload)
    elif job_kind == "layer_metrics":
        process_layer_metrics_job(app, **payload)
    elif job_kind == "poster":
        process_poster_job(app, **payload)
    elif job_kind == "r2_mirror":
        process_r2_mirror_job(app, **payload)
    elif job_kind == "ar_doctor":
        process_ar_doctor_job(app, **payload)
    elif job_kind == "scene_ar":
        process_scene_ar_job(app, **payload)
    elif job_kind == "powerpoint_glb":
        process_powerpoint_glb_job(app, **payload)
    else:
        process_model_upload_job(app, **payload)
    return True


def _upload_space_is_short(folder: str, *, medical: bool, what: str, staged_bytes: int = 0) -> bool:
    """True (after logging an ERROR with the numbers, which reaches Sentry)
    when the volume cannot take this request's upload plus the free-space
    reserve. Checked before anything is written. ``staged_bytes``: size of a
    chunked upload already on the volume (the finishing request is tiny)."""
    shortfall = upload_space_shortfall(
        folder,
        staged_bytes or request.content_length,
        medical=medical,
        min_free=int(current_app.config.get("STORAGE_MIN_FREE_BYTES") or 0),
        already_written=staged_bytes,
    )
    if shortfall is None:
        return False
    logger.error(
        "Storage low: refusing %s (free=%d bytes, required=%d = request %d x %d + reserve %d)",
        what, shortfall["free"], shortfall["required"], shortfall["request_bytes"], shortfall["factor"], shortfall["min_free"],
    )
    return True


def _storage_failure_message(exc: BaseException) -> str:
    """Friendly message for a failed upload write. Out-of-space errors become
    STORAGE_FULL_MESSAGE; any other OSError is a real bug and propagates."""
    if isinstance(exc, StorageError):
        return str(exc)
    if is_out_of_space_error(exc):
        logger.error("Storage full while saving an upload: %s", exc)
        return STORAGE_FULL_MESSAGE
    raise exc


def _create_model_for_paper(
    paper: Paper,
    file,
    companion_files: list,
    *,
    display_name: str | None,
    description: str | None,
    color: str | None,
    source_unit: str | None,
    compliance_confirm: str | None,
    medical_preset=None,
    medical_confirm: str | None = None,
) -> tuple[bool, str]:
    """Shared model upload pipeline used by paper_new (first-model) and the
    /papers/<slug>/upload-model endpoint.

    Returns (ok, flash_message). Always commits a Model3D + ModelVersion +
    ConversionJob trio. Conversion runs synchronously only in tests/local
    DEV_INLINE_JOBS; production workers pick up the DB-backed job.
    """
    from flask import current_app

    if not allowed_model(file.filename):
        return False, ALLOWED_MODEL_FILES_MESSAGE
    if compliance_confirm != "yes":
        return False, (
            "You must confirm that the model is anonymized and that you have "
            "the right to share it."
        )
    # Self-serve uploads always start on the free (3-day) tier. Paid plans are
    # granted only through the checkout flow (upgrade_model_license) or an admin
    # override (admin_model_license_update); never trust a license picked on the
    # upload form, or a model could get a paid window for free. The institutional
    # plan is likewise a server-side grant (membership + quota check below).
    license_normalized = "free"
    display_name = (display_name or "").strip()[:255] or None
    description = (description or "").strip()[:5000] or None
    color = (color or "").strip() or None
    if color and HEX_COLOR_PATTERN.fullmatch(color) is None:
        color = None
    raw_source_unit = (source_unit or "").strip().lower()

    unique_id = str(uuid.uuid4())
    original_name = secure_filename(file.filename)
    upload_ext = model_upload_extension(original_name)
    is_medical_upload = upload_ext in MEDICAL_MODEL_EXTENSIONS
    # Provisional until the saved file is inspected (medical uploads).
    source_format = "step" if upload_ext in STEP_MODEL_EXTENSIONS else upload_ext
    if is_medical_upload:
        error = medical_upload_error(medical_confirm)
        if error:
            return False, error
        # The user's filename may carry patient data: never store or show it.
        original_name = medical_neutral_name(original_name)
        color = None  # scans take their colours from the preset / segmentation

    # Source unit. STL/OBJ are unitless, so the user must explicitly declare
    # mm/cm/m (no magnitude guessing). FBX/GLB/STEP and medical scans already
    # carry real units, so they are kept as authored ("embedded"). Validated
    # before any files are written.
    if source_format in {"stl", "obj"}:
        if raw_source_unit not in {"mm", "cm", "m"}:
            return False, "Please choose the source unit (mm, cm, or m) for STL/OBJ files."
        source_unit_norm = raw_source_unit
    else:
        source_unit_norm = "embedded"

    # Raw scans are staged outside UPLOAD_FOLDER so backups never include them.
    upload_dir = os.path.join(
        current_app.config["MEDICAL_STAGING_FOLDER"] if is_medical_upload else current_app.config["UPLOAD_FOLDER"],
        unique_id,
    )
    converted_dir = os.path.join(current_app.config["CONVERTED_FOLDER"], unique_id)
    if _upload_space_is_short(
        os.path.dirname(upload_dir), medical=is_medical_upload, what="model upload",
        staged_bytes=getattr(file, "staged_bytes", 0),
    ):
        return False, STORAGE_FULL_MESSAGE
    try:
        os.makedirs(upload_dir, exist_ok=True)
        os.makedirs(converted_dir, exist_ok=True)
    except OSError as e:
        cleanup_dir(upload_dir)
        cleanup_dir(converted_dir)
        return False, _storage_failure_message(e)
    source_path = os.path.join(upload_dir, original_name)
    glb_path = os.path.join(converted_dir, "model.glb")
    usdz_path = os.path.join(converted_dir, "model.usdz")

    try:
        safe_save_file(file, source_path)
    except (StorageError, OSError) as e:
        cleanup_dir(upload_dir)
        cleanup_dir(converted_dir)
        return False, _storage_failure_message(e)

    if source_format == "obj" and companion_files:
        try:
            save_companion_files(companion_files, upload_dir, COMPANION_FILE_EXTENSIONS)
        except (StorageError, OSError) as e:
            cleanup_dir(upload_dir)
            cleanup_dir(converted_dir)
            return False, _storage_failure_message(e)

    file_size = os.path.getsize(source_path)

    if is_medical_upload:
        source_format, preset, error = inspect_medical_upload(source_path, original_name, file_size, medical_preset)
        if error:
            cleanup_dir(upload_dir)
            cleanup_dir(converted_dir)
            return False, error
        medical_preset = preset
        display_name = display_name or MEDICAL_DEFAULT_NAMES[source_format]
    else:
        medical_preset = None

    # Institutional grant: a member's upload is covered by their institution's
    # contract while it is active, current, and within quota. Decided here
    # (file_size is known) so the per-file limit check below already enforces
    # the institutional plan's own cap.
    funding_institution = None
    institutional_fallback_reason = None
    membership = get_active_membership(paper.user_id)
    if membership is not None:
        # A raw scan is not stored (only the resulting GLB, whose size is not
        # known yet), so it must not count against the storage quota.
        can_fund, reason = institution_can_fund_upload(membership.institution, 0 if is_medical_upload else file_size)
        if can_fund:
            license_normalized = "institutional"
            funding_institution = membership.institution
        else:
            institutional_fallback_reason = reason

    if license_normalized == "free":
        free_error = free_model_limit_error(paper.user_id)
        if free_error:
            cleanup_dir(upload_dir)
            cleanup_dir(converted_dir)
            return False, free_error

    # A raw scan is not what gets stored (only the resulting GLB), so it is
    # capped by MEDICAL_UPLOAD_MAX_BYTES above instead of the plan's model limit.
    size_error = (
        custom_threshold_error(medical_preset, license_normalized)
        if is_medical_upload
        else model_file_limit_error(file_size, license_normalized)
    )
    if size_error:
        cleanup_dir(upload_dir)
        cleanup_dir(converted_dir)
        return False, size_error

    # Cheap preflight on the formats we can introspect without external tools.
    if source_format == "glb":
        preflight_errors = validate_glb_file(source_path)
    elif source_format == "stl":
        preflight_errors = validate_stl_file(source_path)
    elif source_format == "step":
        preflight_errors = validate_step_file(source_path)
    else:
        preflight_errors = []
    if preflight_errors:
        cleanup_dir(upload_dir)
        cleanup_dir(converted_dir)
        return False, f"Invalid {source_format.upper()} file: " + "; ".join(preflight_errors)

    # Archive the originals into a versioned directory so conversions can be
    # rerun and replacements can be audited later. Raw medical scans are never
    # archived: they may carry patient data and are deleted once converted.
    archive_root = os.path.join(current_app.config["UPLOAD_FOLDER"], unique_id, "v1")
    try:
        if is_medical_upload:
            archived_source = source_path
        else:
            os.makedirs(archive_root, exist_ok=True)
            archived_source = os.path.join(archive_root, original_name)
            shutil.copy2(source_path, archived_source)
        if source_format == "obj":
            for entry in os.listdir(upload_dir):
                full = os.path.join(upload_dir, entry)
                if not os.path.isfile(full) or full == source_path:
                    continue
                ext = os.path.splitext(entry)[1].lower()
                if ext in COMPANION_FILE_EXTENSIONS:
                    shutil.copy2(full, os.path.join(archive_root, entry))
    except OSError as e:
        cleanup_dir(upload_dir)
        cleanup_dir(converted_dir)
        return False, _storage_failure_message(e)

    model = Model3D(
        id=unique_id,
        paper_id=paper.id,
        user_id=paper.user_id,
        uploaded_by_user_id=current_user.id if current_user.is_authenticated else None,
        display_name=display_name,
        description=description,
        original_filename=original_name,
        original_source_path=archived_source,
        current_source_path=archived_source,
        glb_path=glb_path,
        storage_provider=current_app.config.get("STORAGE_PROVIDER", "railway_volume"),
        storage_key=os.path.relpath(glb_path, current_app.config["CONVERTED_FOLDER"]).replace("\\", "/"),
        qr_code_path=None,
        # A raw scan is not stored (only its GLB, sized by the worker), so it
        # must not count toward institution storage while queued.
        file_size=0 if is_medical_upload else file_size,
        source_format=source_format,
        source_unit=source_unit_norm,
        appearance_color=color,
        version=1,
        processing_status="queued",
        processing_progress=0,
        processing_stage=QUEUED_STAGE,
        anonymization_confirmed=True,
        rights_confirmed=True,
        ethics_responsibility_confirmed=True,
        consent_confirmed_at=datetime.now(UTC),
        consent_ip=client_ip(),
        terms_version=current_app.config.get("TERMS_VERSION", "1.0"),
    )
    if funding_institution is not None:
        apply_institutional_license(model, funding_institution)
    else:
        apply_model_license_defaults(model, license_normalized)
    db.session.add(model)
    # Public id + QR record exist from the moment the model is created so QR
    # codes can be printed even before conversion completes.
    ensure_model_qr_link(model)
    version_row = ModelVersion(
        model_id=unique_id,
        version_number=1,
        source_path=archived_source,
        glb_path=glb_path,
        source_format=source_format,
        file_size=0 if is_medical_upload else file_size,
        material_color=color,
        storage_provider=model.storage_provider,
        storage_key=model.storage_key,
        status="queued",
    )
    db.session.add(version_row)
    try:
        db.session.commit()
    except SQLAlchemyError:
        db.session.rollback()
        cleanup_dir(upload_dir)
        cleanup_dir(converted_dir)
        logger.exception("Could not persist Model3D / ModelVersion rows")
        return False, "The model could not be saved. Please try again."

    job_kwargs = {
        "model_id": unique_id,
        "upload_dir": upload_dir,
        "converted_dir": converted_dir,
        "source_path": archived_source,
        "glb_path": glb_path,
        "usdz_path": usdz_path,
        "source_format": source_format,
        "color": color,
        "source_unit": source_unit_norm,
        "version_id": version_row.id,
    }
    if medical_preset:
        job_kwargs["medical_preset"] = medical_preset
    enqueue_conversion_job(current_app, model=model, job_kwargs=job_kwargs, job_type="model_upload")
    audit_details = {}
    if funding_institution is not None:
        audit_details["institution_id"] = funding_institution.id
    elif institutional_fallback_reason:
        audit_details["institutional_fallback_reason"] = institutional_fallback_reason
    log_audit(
        "model_upload_queued",
        user_id=paper.user_id,
        resource_id=unique_id,
        details=audit_details or None,
    )
    track_event(
        "model_uploaded",
        owner_user_id=paper.user_id,
        project_id=paper.id,
        model_id=model.id,
        properties={"source_format": source_format},
    )
    queue_ga_event("model_upload", format=source_format, plan=model.license_type)
    message = "Model upload accepted. Processing has started in the background."
    if funding_institution is not None:
        message += f" Covered by {funding_institution.name}'s institutional license"
        if funding_institution.contract_ends_at is not None:
            message += f" until {funding_institution.contract_ends_at.strftime('%Y-%m-%d')}"
        message += "."
    elif institutional_fallback_reason in {"quota_models", "quota_storage"}:
        message += " Your institution's quota is currently full, so this model uses the Free plan."
    elif institutional_fallback_reason in {"contract_expired", "suspended"}:
        message += " Your institution's contract is not active, so this model uses the Free plan."
    return True, message


def cleanup_paths(paths: list[tuple[str, str]]) -> None:
    for path_type, path in paths:
        if path_type == "dir":
            cleanup_dir(path)
        else:
            cleanup_file(path)


def register_error_handlers(app: Flask) -> None:
    @app.errorhandler(CSRFError)
    def csrf_error(error):
        # Script callers (fetch with X-CSRFToken / JSON) parse the response, so
        # keep them on a JSON 400. ``error`` is shown to people as-is, so it is
        # the readable sentence; ``code`` is for programs.
        wants_json = (
            request.is_json
            or bool(request.headers.get("X-CSRFToken"))
            or request.accept_mimetypes.best == "application/json"
        )
        if wants_json:
            return jsonify({
                "code": "csrf_expired",
                "error": "This page has been open too long. Reload it and try again.",
            }), 400
        # A browser form whose token expired (tab left open past
        # WTF_CSRF_TIME_LIMIT) or whose session ended: send the person back to
        # the page they were on, with an explanation, instead of a dead end.
        # If that page needs a login, its own @login_required sends them to the
        # login page with ?next= pointing back here; public forms (e.g. the
        # institutional enquiry) simply reload for visitors without accounts.
        back = None
        referrer = request.referrer
        if referrer and is_safe_redirect_url(referrer):
            parsed = urlparse(referrer)
            path = parsed.path or "/"
            # "//host" or "/\host" would be read by browsers as another site.
            if path.startswith("/") and not path.startswith(("//", "/\\")):
                # restore_draft=1 lets long forms (e.g. new project) refill
                # the values the browser kept in sessionStorage.
                kept = [q for q in parsed.query.split("&") if q and not q.startswith("restore_draft=")]
                back = f"{path}?{'&'.join(kept + ['restore_draft=1'])}"
        if request.mimetype == "multipart/form-data" and error.description == "The CSRF token is missing.":
            # A cut-off upload is parsed as an empty form (Werkzeug drops the
            # unfinished body), which reads as a missing token, not an expired one.
            flash("The upload was interrupted before it finished. Please try again.", "warning")
        else:
            flash("This page had been open too long, so the form was not sent. Please submit it again.", "warning")
        if back:
            return redirect(back, code=303)
        # No usable referrer: never fall back to request.path, which is often a
        # POST-only URL (405 on GET).
        return redirect(url_for("dashboard" if current_user.is_authenticated else "landing"), code=303)

    @app.errorhandler(RequestEntityTooLarge)
    def file_too_large(error):
        limit = human_file_size(app.config["MAX_CONTENT_LENGTH"])
        flash(f"File size can be at most {limit}.", "danger")
        return render_template("errors/413.html", limit=limit, pv_skip=True), 413

    @app.errorhandler(RateLimitExceeded)
    def rate_limit_exceeded(error):
        log_audit(
            "rate_limit_exceeded",
            user_id=(current_user.id if current_user.is_authenticated else None),
            resource_id=request.endpoint,
            details={"path": request.path},
        )
        flash("Too many attempts in a short time. Please wait a few minutes and try again.", "warning")
        referrer = request.referrer or url_for("dashboard")
        return redirect(referrer)

    @app.errorhandler(403)
    def forbidden(error):
        return render_template("errors/403.html", pv_skip=True), 403

    @app.errorhandler(404)
    def not_found(error):
        return render_template("errors/404.html", pv_skip=True), 404

    @app.errorhandler(500)
    def server_error(error):
        db.session.rollback()
        logger.exception("Unhandled server error")
        return render_template("errors/500.html", pv_skip=True), 500


def log_audit(event_type: str, user_id: int | None = None, resource_id: str | None = None, details: dict | None = None) -> None:
    """Log an audit event for privacy and compliance tracking."""
    try:
        ip_address = client_ip()
        audit_log = AuditLog(
            event_type=event_type,
            user_id=user_id,
            resource_id=resource_id,
            details=details or {},
            ip_address=ip_address,
        )
        db.session.add(audit_log)
        db.session.commit()
    except Exception as e:
        logger.exception(f"Failed to log audit event {event_type}: {e}")
        db.session.rollback()


_PLACEHOLDER_TITLE_RE = re.compile(
    r"^\s*(test|testing|deneme|demo|sample|example|untitled|new project|asdf|qwerty|xxx|aaa)[\s_-]*\d*\s*$",
    re.IGNORECASE,
)


def is_placeholder_title(title: str | None) -> bool:
    """True for throwaway project titles ("test1", "Deneme 2") that should not
    be offered to search engines."""
    return bool(_PLACEHOLDER_TITLE_RE.match(title or ""))


_KEYBOARD_MASH_RE = re.compile(r"([a-z])\1{4,}", re.IGNORECASE)


def is_thin_project(paper) -> bool:
    """True for public projects search should skip: a throwaway title, or no
    real abstract (80+ characters, not keyboard mash) and no article with a
    DOI. The page still works for anyone with the link."""
    if is_placeholder_title(paper.title):
        return True
    abstract = re.sub(r"<[^>]+>", " ", paper.abstract or "").strip()
    if len(abstract) >= 80 and not _KEYBOARD_MASH_RE.search(abstract):
        return False
    dois = [paper.doi] + [article.doi for article in paper.articles]
    return not any((doi or "").strip() for doi in dois)


def _queue_ga_purchase(model) -> None:
    """Queue a GA4 purchase for the newest paid payment of ``model``, once."""
    if not current_app.config.get("GA_MEASUREMENT_ID"):
        return
    payment = (
        Payment.query.filter_by(model_id=model.id, user_id=current_user.id, status="paid")
        .order_by(Payment.id.desc())
        .first()
    )
    if payment is None:
        return
    reported = list(session.get("ga_purchases") or [])
    if payment.id in reported:
        return
    session["ga_purchases"] = (reported + [payment.id])[-20:]
    queue_ga_event(
        "purchase",
        transaction_id=payment.invoice_number or str(payment.id),
        value=round((payment.amount_kurus or 0) / 100, 2),
        currency=payment.currency or "TRY",
        plan=payment.plan_key,
    )


def register_routes(app: Flask) -> None:
    def require_admin() -> None:
        if not current_user.is_authenticated:
            abort(403)
        if user_is_configured_admin(current_user, app) and not current_user.is_admin:
            current_user.is_admin = True
            db.session.commit()
        if not current_user.is_admin:
            abort(403)

    @app.route("/health")
    def health():
        try:
            db.session.execute(db.text("SELECT 1"))
            body = {"status": "ok"}
            # Informational only: a full volume must not make the platform
            # restart-loop the web process, so it never changes the status code.
            disk = storage_disk_status(app)
            if disk is not None:
                body["disk"] = {"free_bytes": disk["free"], "total_bytes": disk["total"], "low_disk": disk["low"]}
            return jsonify(body), 200
        except Exception:
            return jsonify({"status": "error"}), 500

    @app.route("/health/worker")
    def health_worker():
        """For an uptime monitor: 503 when the oldest queued conversion job
        has waited longer than WORKER_STALL_MINUTES (the worker process is
        down or stuck). Kept separate from /health so a busy queue never makes
        the platform restart the web process."""
        stall_minutes = worker_stall_minutes()
        try:
            oldest = (
                db.session.query(func.min(ConversionJob.created_at))
                .filter(ConversionJob.status == "pending")
                .scalar()
            )
        except Exception:
            return jsonify({"status": "error"}), 500
        waited = None
        if oldest is not None:
            if oldest.tzinfo is None:
                oldest = oldest.replace(tzinfo=UTC)
            waited = int((datetime.now(UTC) - oldest).total_seconds())
        stalled = waited is not None and waited > stall_minutes * 60
        body = {"status": "stalled" if stalled else "ok", "oldest_pending_seconds": waited}
        return jsonify(body), 503 if stalled else 200

    def render_home_design(variant, live_home=False):
        posts = []
        guides = merged_blog_posts()
        if language() == "tr":
            ready = turkish_posts()
            guides = ready + [p for p in guides if p["slug"] not in {t["english"] for t in ready}]
        for post in guides[:6]:
            posts.append({**post, "cover": cover_image_path(post.get("body") or "")})
        return render_template(
            f"home_designs/{variant}.html",
            designs=HOME_DESIGNS,
            design_key=variant,
            disciplines=all_disciplines(),
            posts=posts,
            live_home=live_home,
        )

    # The live homepage is design A · Kesit (chosen 2026-11-01); the previous
    # homepage stays reviewable at /design/home/old.
    @app.route("/")
    def landing():
        return render_home_design("a", live_home=True)

    # Alternative homepage designs for review (preview only, noindex, not linked
    # from the site).
    @app.route("/design/home")
    @app.route("/design/home/<variant>")
    def home_design(variant=None):
        if variant is None:
            return render_template("home_designs/index.html", designs=HOME_DESIGNS)
        if variant == "old":
            return render_template("landing.html", disciplines=all_disciplines())
        if variant not in HOME_DESIGNS:
            abort(404)
        return render_home_design(variant)

    @app.route("/pricing")
    def pricing():
        return render_template("pricing.html", plan_features=PLAN_FEATURES)

    @app.route("/demo/mitochondria/ar")
    def demo_mitochondria_ar():
        log_audit("demo_mitochondria_ar_opened", details={"source": request.args.get("source") or "direct"})
        demo_model = types.SimpleNamespace(
            id="demo-mitochondria",
            display_name="Mitochondria",
            original_filename="mitochondria.glb",
            file_size=2_400_000,
            ar_placement="floor",
            poster_path=None,
            description="Cross-section of a mitochondrion showing the inner membrane cristae, outer membrane, and matrix. Prepared for interactive 3D visualization and augmented reality placement in academic publications.",
            appearance_color=None,
        )
        demo_paper = types.SimpleNamespace(
            title="Cellular Organelle Morphology in Human Hepatocytes",
            authors="Dr. Sarah Chen, Prof. James Miller, Dr. Ayşe Yılmaz",
            year=2025,
            field="Cell Biology",
            institution="ETH Zurich — Department of Biology",
            doi="10.1234/cellbio.2025.mito",
            pmid="39281047",
            abstract="This study presents high-resolution 3D reconstructions of mitochondrial ultrastructure in human hepatocytes using serial block-face scanning electron microscopy. Interactive models enable spatial exploration of cristae morphology and membrane topology, bridging the gap between 2D micrographs and volumetric understanding.",
            slug="demo-mitochondria",
            is_public=True,
        )
        return render_template(
            "viewer.html",
            model=demo_model,
            paper=demo_paper,
            has_usdz=False,
            annotations=[],
            scale_reference="About the size of a tennis ball (scaled 50,000×)",
            dimensions_cm="5.2 × 3.1 × 2.8 cm",
            is_owner=False,
            demo_mode=True,
        )

    @app.route("/demo/dashboard")
    def demo_dashboard():
        """Public, no-login preview of a researcher's dashboard, populated with
        fabricated sample publications. Mirrors the /demo/mitochondria/ar
        pattern: SimpleNamespace stand-ins + the real dashboard.html rendered
        with demo_mode=True (action links become sign-up CTAs)."""
        log_audit("demo_dashboard_opened", details={"source": request.args.get("source") or "direct"})
        now = datetime.now(UTC)

        def _paper(title, authors, institution, field, year, doi, pmid, is_public, has_pdf, model_count, age_days):
            paper = types.SimpleNamespace(
                title=title, authors=authors, institution=institution, field=field,
                year=year, doi=doi, pmid=pmid, is_public=is_public,
                pdf_path=("demo.pdf" if has_pdf else None),
                slug="demo-publication",
                created_at=now - timedelta(days=age_days),
                models=[],
            )
            paper.models = [
                types.SimpleNamespace(
                    id=f"demo-model-{age_days}-{index}",
                    display_name=f"{title.split()[0]} model {index + 1}",
                    original_filename=None,
                    poster_path=None,
                    created_at=now - timedelta(days=age_days, minutes=index),
                    paper=paper,
                )
                for index in range(model_count)
            ]
            return paper

        demo_papers = [
            _paper("Cellular Organelle Morphology in Human Hepatocytes",
                   "Dr. Sarah Chen, Prof. James Miller", "ETH Zurich — Department of Biology",
                   "Biology", 2025, "10.1234/cellbio.2025.mito", "39281047", True, True, 2, 3),
            _paper("Cranial Suture Fusion Patterns in Archaeological Samples",
                   "Dr. Elena Rossi", "University of Bologna — Archaeology",
                   "Archaeology", 2025, "10.1234/archaeo.2025.0142", None, True, False, 1, 12),
            _paper("Finite-Element Stress Model of a Cantilever Bracket",
                   "Prof. Ahmet Kaya, M. Demir", "METU — Mechanical Engineering",
                   "Engineering", 2024, None, None, False, True, 1, 27),
            _paper("Occlusal Anatomy from Intraoral Optical Scans",
                   "Dr. Laura Weber", "Charité — Department of Dentistry",
                   "Dentistry", 2024, "10.1234/dent.2024.0077", None, True, False, 3, 41),
        ]
        demo_models = sorted(
            (model for paper in demo_papers for model in paper.models),
            key=lambda model: model.created_at,
            reverse=True,
        )
        return render_template(
            "dashboard.html",
            papers=demo_papers,
            latest_models=demo_models[:6],
            institution_membership=None,
            demo_mode=True,
            demo_cross_url=url_for("demo_institution"),
            demo_cross_label="institution dashboard",
        )

    @app.route("/demo/institution")
    def demo_institution():
        """Public, no-login preview of the institution admin panel. All four
        tabs (overview / members / invites / models) render from the *real*
        panel templates with a fabricated (unsaved) Institution and sample
        rows, so domain_list() / contract_is_current() behave exactly as in
        production. ?tab= selects the section; sample counts are derived from
        the same rows so every tab agrees with the overview metrics."""
        tab = (request.args.get("tab") or "overview").lower()
        if tab not in {"overview", "members", "invites", "models"}:
            tab = "overview"
        log_audit(
            "demo_institution_opened",
            details={"source": request.args.get("source") or "direct", "tab": tab},
        )
        now = datetime.now(UTC)
        MB = 1024 * 1024
        demo_inst = Institution(
            name="Northfield University — Research Computing",
            slug=None,  # no live public showcase for the demo; hides /i/<slug> links
            email_domains="northfield.edu, students.northfield.edu",
            status="active",
            contract_starts_at=now - timedelta(days=95),
            contract_ends_at=now + timedelta(days=270),
            quota_model_count=20,
            quota_storage_bytes=8 * 1024 * MB,
            public_description="Interactive 3D & AR models from Northfield University research groups.",
            logo_path=None,
        )

        # --- Sample people (shared across members / contributors / authors) ---
        def _person(uid, name, email, role, age_days):
            return types.SimpleNamespace(
                id=uid, user_id=uid, role=role,
                user=types.SimpleNamespace(id=uid, username=name, email=email),
                joined_at=now - timedelta(days=age_days),
            )

        people = [
            _person(101, "Elif Demir", "elif.demir@northfield.edu", "admin", 214),
            _person(102, "Prof. Kenan Aksoy", "kenan.aksoy@northfield.edu", "admin", 176),
            _person(103, "Dr. Marco Rossi", "marco.rossi@northfield.edu", "member", 132),
            _person(104, "Zeynep Kaya", "zeynep.kaya@students.northfield.edu", "member", 61),
            _person(105, "Ayşe Yıldız", "ayse.yildiz@northfield.edu", "member", 33),
            _person(106, "Can Öztürk", "can.ozturk@northfield.edu", "member", 22),
            _person(107, "Dr. Leyla Şahin", "leyla.sahin@northfield.edu", "member", 13),
            _person(108, "Mehmet Arı", "mehmet.ari@students.northfield.edu", "member", 6),
        ]
        by_name = {p.user.username: p for p in people}
        recent_members = sorted(people, key=lambda p: p.joined_at, reverse=True)[:5]

        # --- Sample funded models. `is_public=False` rows demonstrate that a
        #     member can keep an upload private: it still counts against quota
        #     and shows here for the admin, but never links out or reaches the
        #     public showcase. Private examples are patient/cadaver material,
        #     the realistic reason a researcher withholds a model. ---
        def _model(mid, title, paper_title, slug, author, age_days, is_public, size_mb):
            person = by_name[author]
            return types.SimpleNamespace(
                id=mid, display_name=title,
                original_filename=title.lower().replace(" ", "_") + ".glb",
                paper=types.SimpleNamespace(
                    title=paper_title, slug=slug, is_public=is_public,
                    user_id=person.user_id,
                ),
                user=types.SimpleNamespace(id=person.user_id, username=author),
                created_at=now - timedelta(days=age_days),
                poster_path=None, file_size=size_mb * MB,
                license_type="institutional",
                access_expires_at=demo_inst.contract_ends_at,
            )

        models = [
            _model("demo-m1", "Hippocampal Neuron Reconstruction", "Dendritic Spine Density in Aging", "dendritic-spine-density", "Elif Demir", 1, True, 340),
            _model("demo-m2", "Zeolite Framework Unit Cell", "Pore Geometry of Microporous Solids", "pore-geometry-microporous", "Prof. Kenan Aksoy", 3, True, 180),
            _model("demo-m3", "Aortic Aneurysm Teaching Model", "Vascular Anatomy (Case Series)", None, "Dr. Marco Rossi", 5, False, 870),
            _model("demo-m4", "Trabecular Bone Microarchitecture", "Load-Bearing Trabeculae under Stress", "load-bearing-trabeculae", "Dr. Marco Rossi", 8, True, 520),
            _model("demo-m5", "Fault Block Structural Model", "Extensional Tectonics in the Aegean", "extensional-tectonics-aegean", "Zeynep Kaya", 12, True, 460),
            _model("demo-m6", "Mandible Reconstruction Case", "Craniofacial Anatomy Teaching", None, "Dr. Leyla Şahin", 16, False, 690),
            _model("demo-m7", "Ottoman Ceramic Sherd Assemblage", "Glaze Composition of Iznik Ware", "glaze-composition-iznik", "Ayşe Yıldız", 20, True, 305),
            _model("demo-m8", "SARS-CoV-2 Spike Binding Pocket", "Inhibitor Docking at the RBD Interface", "inhibitor-docking-rbd", "Can Öztürk", 24, True, 270),
            _model("demo-m9", "Cadaveric Knee Ligament Study", "Anatomy Teaching Collection", None, "Mehmet Arı", 28, False, 740),
            _model("demo-m10", "Synaptic Vesicle Cryo-EM Density", "Presynaptic Architecture at Nanoscale", "presynaptic-architecture", "Elif Demir", 41, True, 610),
            _model("demo-m11", "Coronary Artery Calcium Model", "CT-Derived Plaque Morphology", None, "Dr. Marco Rossi", 55, False, 820),
            _model("demo-m12", "Microfluidic Chip Lattice", "Lab-on-Chip Flow Simulation", "lab-on-chip-flow", "Elif Demir", 72, True, 150),
        ]
        recent_models = models[:4]

        # Counts are derived from the sample rows so tabs never contradict.
        contrib_counts = {}
        for m in models:
            contrib_counts[m.user.username] = contrib_counts.get(m.user.username, 0) + 1
        top_contributors = [
            {"user": types.SimpleNamespace(username=name), "model_count": count}
            for name, count in sorted(contrib_counts.items(), key=lambda kv: kv[1], reverse=True)[:5]
        ]

        # --- Sample invite links ---
        def _invite(iid, token, expires_days, use_count, max_uses, state):
            return {
                "invite": types.SimpleNamespace(
                    id=iid, token=token,
                    expires_at=(now + timedelta(days=expires_days)) if expires_days else None,
                    use_count=use_count, max_uses=max_uses,
                    revoked_at=(now - timedelta(days=2)) if state == "revoked" else None,
                ),
                "state": state,
                "join_url": public_url("institution.join", token=token),
            }

        invites = [
            _invite(1, "demo-lab-neuro-2026", 12, 3, 25, "active"),
            _invite(2, "demo-open-seminar", None, 8, None, "active"),
            _invite(3, "demo-old-cohort", -4, 5, 5, "revoked"),
        ]

        def _page(items):
            # pages=1 keeps the pagination control hidden (its login-gated
            # page links would 401 in the demo); the sample fits one page.
            return types.SimpleNamespace(items=items, total=len(items), pages=1, page=1)

        usage_bytes = sum(m.file_size for m in models)
        common = dict(
            institution=demo_inst,
            logo_url=url_for("static", filename="images/demo-institution-logo.svg"),
            active_tab=tab,
            demo_mode=True,
            demo_cross_url=url_for("demo_dashboard"),
            demo_cross_label="researcher dashboard",
        )

        if tab == "members":
            return render_template("institution/members.html", members_pagination=_page(people), **common)
        if tab == "invites":
            return render_template("institution/invites.html", invites=invites, **common)
        if tab == "models":
            return render_template("institution/models.html", models_pagination=_page(models), **common)

        return render_template(
            "institution/overview.html",
            usage_models=len(models),
            usage_bytes=usage_bytes,
            member_count=len(people),
            active_invites=sum(1 for row in invites if row["state"] == "active"),
            recent_members=recent_members,
            recent_models=recent_models,
            models_last_30d=sum(1 for m in models if (now - m.created_at).days < 30),
            top_contributors=top_contributors,
            **common,
        )

    @app.route("/demo/mitochondria/qr.png")
    def demo_mitochondria_qr():
        import io
        import qrcode
        from qrcode.image.styledpil import StyledPilImage
        from qrcode.image.styles.moduledrawers import RoundedModuleDrawer
        from qrcode.image.styles.colormasks import SolidFillColorMask

        qr = qrcode.QRCode(
            version=1,
            error_correction=qrcode.constants.ERROR_CORRECT_M,
            box_size=8,
            border=2,
        )
        qr.add_data(public_url("demo_mitochondria_ar", source="hero_qr"))
        qr.make(fit=True)
        img = qr.make_image(
            image_factory=StyledPilImage,
            module_drawer=RoundedModuleDrawer(),
            color_mask=SolidFillColorMask(back_color=(255, 255, 255), front_color=(0, 0, 0))
        )
        buffer = io.BytesIO()
        img.save(buffer, format="PNG")
        buffer.seek(0)
        response = current_app.response_class(buffer.getvalue(), mimetype="image/png")
        response.headers["Cache-Control"] = "public, max-age=3600"
        return response

    @app.route("/terms")
    def terms():
        return render_template("legal/terms.html")

    @app.route("/privacy")
    def privacy():
        return render_template("legal/privacy.html")

    @app.route("/data-protection")
    def data_protection():
        return render_template("legal/data_protection.html")

    @app.route("/content-policy")
    def content_policy():
        return render_template("legal/content_policy.html")

    @app.route("/refund-policy")
    def refund_policy():
        return render_template("legal/refund_policy.html")

    @app.route("/distance-sales-agreement")
    def distance_sales_agreement():
        return render_template("legal/distance_sales_agreement.html")

    @app.route("/contact-info")
    def contact_info():
        return render_template("legal/contact_info.html")

    @app.route("/faq")
    def faq():
        windows = {key: translate(access_window_label(plan.duration_days)) for key, plan in get_license_plans().items()}
        faqs = [
            {**item, "a": item["a"].format(**windows)} if "{free}" in item["a"] else item
            for item in translate_data(FAQ_ITEMS)
        ]
        return render_template("faq.html", faqs=faqs)

    @app.route("/about")
    def about():
        return render_template("about.html")

    @app.route("/ar-for")
    def ar_for_index():
        """Hub page linking every discipline landing page (topic-cluster center)."""
        disciplines = translate_data(all_disciplines())
        return render_template(
            "disciplines_index.html",
            disciplines=disciplines,
            share_image=public_url("static", filename=disciplines[0]["image"]),
        )

    @app.route("/ar-for-<discipline>")
    def ar_for(discipline):
        """Programmatic SEO landing page for one field, e.g. /ar-for-anatomy."""
        data = get_discipline(discipline)
        if not data:
            abort(404)
        # Related blog guides for internal links; unpublished or removed
        # posts simply drop out.
        posts_by_slug = {post["slug"]: post for post in merged_blog_posts()}
        if language() == "tr":
            posts_by_slug.update({post["english"]: post for post in turkish_posts()})
        guides = [
            {**posts_by_slug[slug], "cover": cover_image_path(posts_by_slug[slug].get("body") or "")}
            for slug in data["guide_slugs"]
            if slug in posts_by_slug
        ]
        return render_template(
            "discipline.html",
            discipline=translate_data(data),
            related=translate_data(related_disciplines(data["slug"])),
            guides=guides,
            share_image=public_url("static", filename=data["image"]),
        )

    @app.route("/contact", methods=["GET", "POST"])
    @limiter.limit("5 per hour", methods=["POST"])
    def contact():
        # Hidden for now (no inbox). Re-enable with CONTACT_ENABLED=1.
        if not current_app.config.get("CONTACT_ENABLED"):
            abort(404)
        if request.method == "POST":
            name = (request.form.get("name") or "").strip()
            email = (request.form.get("email") or "").strip()
            message = (request.form.get("message") or "").strip()
            if not name or not email or not message:
                flash("Please fill in your name, email, and message.", "danger")
                return redirect(url_for("contact"))
            from utils.email import send_email

            recipient = current_app.config.get("CONTACT_EMAIL") or "info.yolmed@gmail.com"
            send_email(
                recipient,
                "AcademicAR contact form",
                f"From: {name} <{email}>\n\n{message}",
            )
            log_audit("contact_message_submitted", details={"from_email": email})
            queue_ga_event("generate_lead", form="contact")
            flash("Thanks — your message has been sent. We'll get back to you soon.", "success")
            return redirect(url_for("contact"))
        return render_template("contact.html")

    @app.route("/tanitim", methods=["GET", "POST"], endpoint="medical_tr")
    @app.route("/institutional", methods=["GET", "POST"])
    @limiter.limit("5 per hour", methods=["POST"])
    def institutional_inquiry():
        # /tanitim is the Turkish page for physicians: same enquiry form, own copy.
        turkish = request.endpoint == "medical_tr"

        def page(**context):
            if not turkish:
                return render_template("institutional.html", **context)
            plans = get_license_plans()
            windows = {
                key: f"{days // 365} yıl" if days % 365 == 0 else f"{days} gün"
                for key, days in ((key, plan.duration_days) for key, plan in plans.items())
                if days
            }
            return render_template("tanitim.html", plans=plans, windows=windows, **context)

        # Unlike /contact this is NOT gated by CONTACT_ENABLED: B2B leads are
        # the point of the institutional offering, so the form stays live even
        # while the general contact inbox is disabled.
        if request.method == "POST":
            institution_name = (request.form.get("institution_name") or "").strip()[:200]
            contact_name = (request.form.get("contact_name") or "").strip()[:120]
            email = (request.form.get("email") or "").strip()[:200]
            estimated_members = (request.form.get("estimated_members") or "").strip()[:40]
            message = (request.form.get("message") or "").strip()[:5000]
            inquiry = {
                "institution_name": institution_name,
                "contact_name": contact_name,
                "email": email,
                "estimated_members": estimated_members,
                "message": message,
            }
            # Validation errors re-render with what the visitor typed instead
            # of redirecting to an empty form.
            if not institution_name or not contact_name or not email:
                flash(
                    "Lütfen adınızı, kurumunuzu ve e-posta adresinizi yazın."
                    if turkish
                    else "Please fill in the institution name, your name, and your work email.",
                    "danger",
                )
                return page(inquiry=inquiry)
            if (
                "@" not in email
                or "." not in email.rsplit("@", 1)[-1]
                or any(ch.isspace() or ord(ch) < 32 for ch in email)
            ):
                flash(
                    "E-posta adresi geçerli görünmüyor, kontrol eder misiniz?"
                    if turkish
                    else "Please enter a valid work email address.",
                    "danger",
                )
                return page(inquiry=inquiry)
            from utils import email as email_utils

            recipient = current_app.config.get("CONTACT_EMAIL") or "info.yolmed@gmail.com"
            delivered = email_utils.send_email(
                recipient,
                "AcademicAR görüşme talebi (/tanitim)" if turkish else "AcademicAR institutional inquiry",
                (
                    f"Institution: {institution_name}\n"
                    f"Contact: {contact_name}\n"
                    f"Email: {email}\n"
                    f"Estimated members: {estimated_members or '-'}\n\n"
                    f"{message or '(no message)'}"
                ),
                reply_to=email,
            )
            # The audit row keeps the whole enquiry, so a lead survives even
            # when email delivery is down and can be followed up from admin.
            log_audit(
                "institution_inquiry_submitted",
                details={**inquiry, "delivered": bool(delivered)},
            )
            queue_ga_event("generate_lead", form="tanitim" if turkish else "institutional")
            if delivered is False:
                public_email = current_app.config.get("INSTITUTIONAL_EMAIL") or recipient
                flash(
                    f"Talebinizi kaydettik ama bize bildirim e-postası gitmedi. "
                    f"Hemen görmemiz için {public_email} adresine de yazabilir misiniz?"
                    if turkish
                    else f"We saved your inquiry, but our email notification failed. "
                    f"To be sure we see it soon, please also write to {public_email}.",
                    "warning",
                )
                return page(inquiry=inquiry)
            flash(
                "Teşekkürler, talebinizi aldık. Size e-postayla döneceğiz."
                if turkish
                else "Thanks — we received your inquiry and will reach out shortly.",
                "success",
            )
            return redirect(url_for(request.endpoint))
        return page()

    @app.route("/blog")
    def blog_index():
        posts = turkish_posts() if language() == "tr" else merged_blog_posts()
        return render_template("blog_list.html", posts=posts)

    @app.route("/blog/<slug>")
    def blog_post(slug):
        if slug in MERGED_POSTS:
            return redirect(url_for("blog_post", slug=MERGED_POSTS[slug]), code=301)
        turkish = language() == "tr"  # only posts in blog_content_tr.py get here
        post = get_turkish_post(slug) if turkish else find_blog_post(slug)
        draft_preview = False
        if not post and current_user.is_authenticated and current_user.is_admin:
            # Admins can preview a draft before publishing it.
            draft = BlogPost.query.filter_by(slug=slug, is_published=False).first()
            if draft is not None:
                post, draft_preview = _db_blogpost_to_view(draft), True
        if not post:
            abort(404)
        if draft_preview:
            flash("Draft preview: this post is not published, so visitors get a 404.", "info")
        cache_key = (
            f"db:{post['id']}:{post['updated_at']}" if post.get("source") == "db" else post["slug"]
        )
        cover = cover_image_path(post["body"])
        return render_template(
            "blog_post.html",
            post=post,
            body_html=render_body(post["body"], cache_key=cache_key),
            cover_url=urljoin(public_url("landing"), cover.lstrip("/")) if cover else None,
            date_modified=blog_post_modified_date(post),
            faq=faq_items(post["body"]),
            related=related_posts(post, turkish_posts() if turkish else merged_blog_posts()),
            cta=translate_data(blog_cta({"slug": post["english"]} if turkish else post)),
        )

    @app.route("/i/<slug>")
    def institution_showcase(slug):
        """Public showcase for an institution: its public publications that
        contain institution-funded models. Marketing surface for the B2B
        side; no login required."""
        institution = Institution.query.filter_by(slug=slug).first()
        if institution is None:
            abort(404)
        papers = (
            Paper.query.options(selectinload(Paper.models), selectinload(Paper.articles), selectinload(Paper.attachments))
            .join(Model3D, Model3D.paper_id == Paper.id)
            .filter(
                Model3D.institution_id == institution.id,
                Model3D.license_type == "institutional",
                Paper.is_public.is_(True),
                or_(Paper.status.is_(None), Paper.status != "deleted"),
            )
            .distinct()
            .order_by(Paper.created_at.desc())
            .limit(200)
            .all()
        )
        # Public count: funded models a visitor can actually open (public
        # project, access window active) — not private or expired ones.
        model_count = sum(
            1
            for paper in papers
            for model in paper.models
            if model.institution_id == institution.id
            and model.license_type == "institutional"
            and model_is_accessible(model)
        )
        member_count = InstitutionMember.query.filter_by(institution_id=institution.id).count()
        normalized_department_groups = {}
        for paper in papers:
            if not paper.articles:
                continue
            department = normalize_department(paper.department or paper.field) or "Interdisciplinary"
            # Group legacy rows case-insensitively as well as normalising known
            # aliases, while retaining a human-readable canonical label.
            group = normalized_department_groups.setdefault(
                department.casefold(),
                {"label": department, "items": []},
            )
            group["items"].extend(
                {"article": article, "project": paper} for article in paper.articles
            )
        department_groups = {
            group["label"]: group["items"]
            for group in normalized_department_groups.values()
        }
        return render_template(
            "institution/showcase.html",
            institution=institution,
            papers=papers,
            model_count=model_count,
            member_count=member_count,
            department_groups=department_groups,
        )

    @app.route("/institution-logos/<path:filename>")
    def serve_institution_logo(filename):
        safe = os.path.basename(filename)
        local = os.path.join(app.config["INSTITUTION_LOGO_FOLDER"], safe)
        if not os.path.exists(local):
            ensure_local(local, f"institution_logos/{safe}")
        if not os.path.exists(local):
            abort(404)
        response = send_from_directory(app.config["INSTITUTION_LOGO_FOLDER"], safe, conditional=True)
        response.headers["Cache-Control"] = "public, max-age=86400"
        return response

    @app.route("/blog-images/<path:filename>")
    def serve_blog_image(filename):
        safe = os.path.basename(filename)
        local = os.path.join(app.config["BLOG_IMAGE_FOLDER"], safe)
        if not os.path.exists(local):
            ensure_local(local, f"blog_images/{safe}")
        if not os.path.exists(local):
            abort(404)
        response = send_from_directory(app.config["BLOG_IMAGE_FOLDER"], safe, conditional=True)
        response.headers["Cache-Control"] = "public, max-age=86400"
        return response

    # Promo videos and brochures. Unlisted on purpose: no menu link, no sitemap
    # entry, noindex. Reached only by the link the team sends out.
    @app.route("/icerikler")
    def promo_contents():
        folder = os.path.join(current_app.static_folder, "icerikler")
        sizes = {entry.name: entry.stat().st_size for entry in os.scandir(folder)}
        response = make_response(render_template("icerikler.html", sections=PROMO_SECTIONS, sizes=sizes))
        response.headers["X-Robots-Tag"] = "noindex, nofollow"
        return response

    @app.route("/robots.txt")
    def robots_txt():
        if current_app.config.get("APP_ENV") not in {"production", "prod", "pilot"}:
            return current_app.response_class("User-agent: *\nDisallow: /\n", mimetype="text/plain")
        body = "\n".join(
            [
                "User-agent: *",
                "Allow: /",
                "Disallow: /admin",
                "Disallow: /dashboard",
                "Disallow: /profile",
                "Disallow: /account",
                "Disallow: /auth",
                "Disallow: /papers",
                "Disallow: /models",
                "Disallow: /qr-print",
                "Disallow: /pdfs",
                "Disallow: /payment",
                *(f"Disallow: /tr/{path}" for path in ("dashboard", "profile", "account", "auth", "papers", "models", "qr-print", "payment")),
                f"Sitemap: {public_url('sitemap_xml')}",
                "",
            ]
        )
        return current_app.response_class(body, mimetype="text/plain")

    @app.route("/sitemap.xml")
    def sitemap_xml():
        from xml.sax.saxutils import escape

        urls: list[str] = []
        for endpoint in (
            "landing",
            "pricing",
            "faq",
            "about",
            "ar_for_index",
            "medical_tr",
            "blog_index",
            "terms",
            "privacy",
            "data_protection",
            "refund_policy",
            "distance_sales_agreement",
            "contact_info",
            "demo_mitochondria_ar",
            "demo_dashboard",
            "demo_institution",
        ):
            try:
                urls.append(public_url(endpoint))
            except Exception:
                continue
        if current_app.config.get("CONTACT_ENABLED"):
            try:
                urls.append(public_url("contact"))
            except Exception:
                pass
        for slug in discipline_slugs():
            try:
                urls.append(public_url("ar_for", discipline=slug))
            except Exception:
                continue
        lastmods: dict[str, str] = {}
        for post in merged_blog_posts():
            try:
                url = public_url("blog_post", slug=post["slug"])
            except Exception:
                continue
            urls.append(url)
            lastmods[url] = blog_post_modified_date(post)
        # Public, non-deleted publication pages are indexable SEO assets.
        public_papers = (
            Paper.query.options(selectinload(Paper.models), selectinload(Paper.articles))
            .filter(Paper.is_public.is_(True))
            .filter(db.or_(Paper.status.is_(None), Paper.status != "deleted"))
            .order_by(Paper.created_at.desc())
            .limit(5000)
            .all()
        )
        for paper in public_papers:
            if is_thin_project(paper):
                continue  # "test", no abstract…: kept public, but out of search
            if paper.models and all(model_access_status(m) == "expired" for m in paper.models):
                continue  # nothing left to view: a dead end for a search visitor
            try:
                urls.append(public_url("paper_public", slug=paper.slug))
            except Exception:
                continue
        # Institution showcases with at least one public funded paper.
        showcase_institutions = (
            Institution.query.filter(Institution.slug.isnot(None))
            .join(Model3D, Model3D.institution_id == Institution.id)
            .join(Paper, Model3D.paper_id == Paper.id)
            .filter(
                Model3D.license_type == "institutional",
                Paper.is_public.is_(True),
                db.or_(Paper.status.is_(None), Paper.status != "deleted"),
            )
            .distinct()
            .all()
        )
        for institution in showcase_institutions:
            try:
                urls.append(public_url("institution_showcase", slug=institution.slug))
            except Exception:
                continue
        # Pages that exist in both languages list each other (hreflang).
        site = public_url("landing").rstrip("/")
        both = [endpoint for endpoint in INDEXED_ENDPOINTS | LEGAL_ENDPOINTS | {"blog_index"} if has_turkish(endpoint) and endpoint != "ar_for"]
        paired = {public_url(endpoint) for endpoint in both}
        paired |= {public_url("ar_for", discipline=slug) for slug in discipline_slugs()}
        alternates = {}
        for url in [u for u in urls if u in paired]:
            turkish = f"{site}/tr{url[len(site):]}"
            links = "".join(
                f'<xhtml:link rel="alternate" hreflang="{code}" href="{escape(href)}"/>'
                for code, href in (("en", url), ("tr", turkish), ("x-default", url))
            )
            alternates[url] = alternates[turkish] = links
            urls.append(turkish)
        for post in turkish_posts():
            turkish = f"{site}/tr/blog/{post['slug']}"
            english = f"{site}/blog/{post['english']}"
            pair = (("en", english), ("tr", turkish), ("x-default", english)) if english in urls else ()
            alternates[turkish] = "".join(
                f'<xhtml:link rel="alternate" hreflang="{code}" href="{escape(href)}"/>' for code, href in pair
            )
            alternates[english] = alternates[turkish]
            lastmods[turkish] = post.get("updated") or post["date"]
            urls.append(turkish)
        items = "".join(
            f"<url><loc>{escape(u)}</loc>{alternates.get(u, '')}"
            + (f"<lastmod>{escape(lastmods[u])}</lastmod>" if u in lastmods else "")
            + "</url>"
            for u in urls
        )
        xml = (
            '<?xml version="1.0" encoding="UTF-8"?>'
            '<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9" xmlns:xhtml="http://www.w3.org/1999/xhtml">'
            f"{items}</urlset>"
        )
        return current_app.response_class(xml, mimetype="application/xml")

    @app.route("/models/<model_id>/upgrade/<plan>", methods=["POST"])
    @login_required
    @require_model_ownership
    @limiter.limit("10 per hour", methods=["POST"])
    def upgrade_model_license(model_id, plan):
        """Start a paid upgrade of a single model to a longer access window.

        Provider-agnostic: a pending Payment is created, then the configured
        provider returns either an internal success URL (dev provider settles
        instantly) or an external hosted-checkout URL. The license is granted in
        :func:`apply_successful_payment` — here for the dev provider, or later
        from the webhook for a real Merchant of Record.
        """
        model = db.session.get(Model3D, model_id)
        if not model:
            abort(404)
        plan_key = (plan or "").strip().lower()
        if plan_key not in PAID_PLAN_KEYS or not get_license_plan(plan_key).is_purchasable:
            flash("Choose a valid paid plan to upgrade this model.", "danger")
            return redirect(request.referrer or url_for("dashboard"))

        current_plan = get_license_plan(model.license_type)
        if not current_plan.is_purchasable:
            flash(
                "This model is managed by an institution or administrator and "
                "cannot be changed through self-service checkout.",
                "info",
            )
            return redirect(url_for("model_upgrade_page", model_id=model.id))

        # Never let this paid route apply a downgrade (a plan cheaper than the
        # model already has) — that would charge the user to *reduce* access.
        # Renewing the same plan (equal price) and upgrading (higher price) are
        # both fine. Downgrades are an admin-only action via /models/<id>/license.
        if get_license_plan(plan_key).price_usd < current_plan.price_usd:
            flash(
                "This model already has a higher-tier license. You can renew it "
                "or upgrade to a longer plan, but not switch to a cheaper one here.",
                "info",
            )
            return redirect(request.referrer or url_for("dashboard"))

        provider = get_payment_provider()
        payment_currency = current_app.config.get("PAYMENT_CURRENCY", "USD")
        try:
            amount_before_discount = plan_amount_minor_units(plan_key, payment_currency)
        except ForexRateUnavailable:
            flash("Could not start the upgrade: exchange rate unavailable. Please try again shortly.", "danger")
            return redirect(request.referrer or url_for("dashboard"))
        coupon, coupon_error = active_coupon(request.form.get("coupon_code"), plan_key)
        # On a coupon problem, return to the picker with the chosen plan and the
        # typed code still filled in so a typo can be corrected in place.
        retry_url = url_for(
            "model_upgrade_page",
            model_id=model.id,
            plan=plan_key,
            coupon=(request.form.get("coupon_code") or "").strip()[:64] or None,
        )
        if coupon_error:
            flash(coupon_error, "danger")
            return redirect(retry_url)
        if coupon is not None:
            coupon, coupon_error = reserve_coupon(coupon.id, plan_key)
            if coupon_error:
                db.session.rollback()
                flash(coupon_error, "danger")
                return redirect(retry_url)
        amount_kurus, discount_amount = coupon_price(amount_before_discount, coupon, plan_key)
        payment = Payment(
            user_id=current_user.id,
            paper_id=model.paper_id,
            model_id=model.id,
            plan_key=plan_key,
            amount_kurus=amount_kurus,
            amount_before_discount=amount_before_discount,
            discount_amount=discount_amount,
            coupon_id=(coupon.id if coupon else None),
            coupon_code=(coupon.code if coupon else None),
            coupon_reservation_active=bool(coupon),
            currency=payment_currency,
            provider=provider.name,
            provider_reference=f"{provider.name}-{uuid.uuid4().hex[:12]}",
            status="pending",
        )
        db.session.add(payment)
        try:
            db.session.flush()
            payment.invoice_number = build_invoice_number(payment.id)
            # Land the buyer back on the publication page (their management hub)
            # with a success marker, NOT on the viewer: the license is granted by
            # the async provider webhook, so a viewer landing can race ahead of it
            # and render the 410 "access unavailable" state to someone who just
            # paid. paper_detail always renders for the owner and shows the banner.
            success_url = public_url("paper_detail", slug=model.paper.slug, upgraded=model.id)
            # A cancelled/failed payment returns to the plan picker so they can retry.
            cancel_url = public_url("model_upgrade_page", model_id=model.id)
            was_paid = payment.status == "paid"
            if amount_kurus == 0:
                apply_successful_payment(payment, model, plan_key)
                settle_coupon_reservation(payment, redeemed=bool(coupon))
                # Same-origin path, not the SITE_URL success_url: the form is
                # bound by CSP form-action 'self', so a redirect to another
                # host (custom domain vs. Railway host) is silently blocked.
                checkout_url = url_for("paper_detail", slug=model.paper.slug, upgraded=model.id)
            else:
                checkout_url = provider.create_checkout(
                    payment=payment,
                    model=model,
                    plan_key=plan_key,
                    user=current_user,
                    success_url=success_url,
                    cancel_url=cancel_url,
                )
            if amount_kurus != 0 and coupon and not was_paid and payment.status == "paid":
                settle_coupon_reservation(payment, redeemed=True)
            if not checkout_url and payment.coupon_reservation_active:
                settle_coupon_reservation(payment, redeemed=False)
                payment.status = "failed"
            db.session.commit()
        except SQLAlchemyError:
            db.session.rollback()
            flash("Could not start the upgrade. Please try again.", "danger")
            return redirect(request.referrer or url_for("dashboard"))

        if not checkout_url:
            flash(
                "Online payment isn't configured yet. Please contact support to "
                "upgrade this model.",
                "warning",
            )
            return redirect(url_for("view_model", model_id=model.id))

        log_audit(
            "model_upgrade_initiated",
            user_id=current_user.id,
            resource_id=model.id,
            details={
                "plan": plan_key, "provider": provider.name, "payment_id": payment.id,
                "coupon": payment.coupon_code, "discount_minor": payment.discount_amount,
                "amount_minor": payment.amount_kurus, "currency": payment.currency,
            },
        )
        # Funnel: purchase intent. Fires for a real hosted checkout; the instant
        # dev/zero-amount settle below goes straight to payment_succeeded instead.
        if payment.status != "paid":
            track_event(
                "checkout_started",
                owner_user_id=model.user_id,
                project_id=model.paper_id,
                model_id=model.id,
                properties={"plan": plan_key, "provider": provider.name},
            )
        if payment.status == "paid":
            track_event(
                "payment_succeeded",
                owner_user_id=model.user_id,
                project_id=model.paper_id,
                model_id=model.id,
                properties={"plan": plan_key, "provider": provider.name, "instant": True},
            )
            flash("Upgrade complete — this model's access window has been extended.", "success")
        return redirect(checkout_url)

    @app.route("/models/<model_id>/upgrade", methods=["GET"])
    @login_required
    @require_model_ownership
    def model_upgrade_page(model_id):
        """Per-model licensing page: pick a plan and continue to the payment
        provider's checkout (the form posts to upgrade_model_license)."""
        model = db.session.get(Model3D, model_id)
        if not model:
            abort(404)
        return render_template(
            "model_upgrade.html",
            model=model,
            paper=model.paper,
            options=model_upgrade_options(model),
            current_plan=get_license_plan(model.license_type),
            access_state=model_access_status(model),
            plan_features=PLAN_FEATURES,
        )

    @app.route("/payment/webhook/<provider_name>", methods=["POST"])
    @csrf.exempt
    def payment_webhook(provider_name):
        """Receive a provider's 'order paid' webhook and grant the license.

        Idempotent: a duplicate event for an already-paid order is a no-op. The
        plan is restricted to user-buyable paid plans so a forged webhook can
        never grant the institutional tier.
        """
        provider = get_payment_provider()
        if provider.name != (provider_name or "").strip().lower():
            abort(404)
        if not provider.verify_webhook(request):
            # A signature mismatch could mean a forged callback or a
            # misconfigured merchant key/salt; leave a durable trail like every
            # other webhook rejection branch below, instead of a bare 400.
            log_audit(
                "payment_webhook_signature_invalid",
                resource_id=provider_name,
                details={"path": request.path},
            )
            abort(400)

        # Some gateways (PayTR) require a literal "OK" acknowledgement; others
        # accept JSON. Build the right ack for whichever resolved.
        def ack(**payload):
            if getattr(provider, "webhook_ack", None) is not None:
                return current_app.response_class(provider.webhook_ack, mimetype="text/plain")
            return jsonify({"ok": True, **payload}), 200

        event = provider.parse_event(request) or {}
        event_status = (event.get("status") or "").lower()
        if event_status != "paid":
            # Release a finite-coupon reservation when the authenticated
            # provider reports a failed/cancelled checkout. Duplicate failures
            # are harmless because the active flag is cleared on first use.
            provider_reference = event.get("provider_reference")
            payment = None
            payment_id = event.get("payment_id")
            lockable = db.engine.dialect.name in {"postgresql", "mysql"}
            if payment_id is not None:
                try:
                    payment = db.session.get(
                        Payment,
                        int(payment_id),
                        with_for_update=lockable or None,
                    )
                except (TypeError, ValueError):
                    payment = None
            if payment is None and provider_reference:
                query = Payment.query.filter_by(provider_reference=provider_reference)
                if lockable:
                    query = query.with_for_update()
                payment = query.first()
            if payment is not None and payment.coupon_reservation_active:
                settle_coupon_reservation(payment, redeemed=False)
                if event_status in {"failed", "cancelled", "canceled", "refunded"}:
                    payment.status = "failed"
                try:
                    db.session.commit()
                except SQLAlchemyError:
                    db.session.rollback()
                    return jsonify({"ok": False}), 500
            return ack(ignored=True)

        provider_reference = event.get("provider_reference")
        plan_key = (event.get("plan_key") or "").strip().lower()
        effective_plan = plan_key if plan_key in PAID_PLAN_KEYS else None
        model_id = event.get("model_id")

        # Lock the Payment row on engines that support it so two concurrent,
        # identical webhooks cannot both clear the paid-check below and
        # double-process the same order. Applied to BOTH lookup paths
        # (payment_id and provider_reference).
        lockable = db.engine.dialect.name in {"postgresql", "mysql"}
        payment = None
        payment_id = event.get("payment_id")
        if payment_id is not None:
            try:
                payment = db.session.get(
                    Payment, int(payment_id), with_for_update=lockable or None
                )
            except (TypeError, ValueError):
                payment = None
        if payment is None and provider_reference:
            ref_query = Payment.query.filter_by(provider_reference=provider_reference)
            if lockable:
                ref_query = ref_query.with_for_update()
            payment = ref_query.first()
        if payment is not None and payment.status == "paid":
            return ack(duplicate=True)

        # Recover the plan from the stored Payment when the callback omits it
        # (PayTR's notification carries no custom data) BEFORE we decide whether
        # to act, so the recovery can rescue an otherwise unmappable event.
        if effective_plan is None and payment is not None and (payment.plan_key or "") in PAID_PLAN_KEYS:
            effective_plan = payment.plan_key

        # A paid notification we cannot map to a buyable paid plan must NOT fall
        # through to apply_successful_payment: that normalises None -> "free" and
        # would silently downgrade the model's license (and create a bogus zero
        # amount Payment row). Acknowledge so the gateway stops retrying, but
        # leave any existing license untouched.
        if effective_plan is None:
            current_app.logger.warning(
                "Paid webhook with no resolvable paid plan; ignoring (provider=%s, ref=%s)",
                provider.name,
                provider_reference,
            )
            # Leave a durable audit record so a real payment that cannot be
            # mapped to a plan can be reconciled manually (app logs are not a
            # reliable financial trail).
            log_audit(
                "payment_webhook_unmapped",
                user_id=(payment.user_id if payment else None),
                resource_id=(payment.model_id if payment else None),
                details={
                    "provider": provider.name,
                    "provider_reference": provider_reference,
                    "payment_id": (payment.id if payment else None),
                    "event_plan_key": plan_key or None,
                },
            )
            return ack(ignored=True, reason="no_plan")

        # Which model gets the license is decided by the stored Payment, never by
        # an unverified event field. If the event also names a model_id it must
        # match the Payment's, otherwise a (replayed/crafted) callback could grant
        # the paid license to a model the payer never bought (IDOR).
        if payment is not None and payment.model_id:
            if model_id and str(model_id) != str(payment.model_id):
                log_audit(
                    "payment_model_mismatch",
                    user_id=payment.user_id,
                    resource_id=payment.model_id,
                    details={
                        "provider": provider.name,
                        "payment_id": payment.id,
                        "event_model_id": str(model_id),
                        "provider_reference": provider_reference,
                    },
                )
                db.session.rollback()
                return jsonify({"ok": False, "error": "model_mismatch"}), 400
            model = payment.model
        else:
            model = db.session.get(Model3D, model_id) if model_id else (payment.model if payment else None)

        if payment is None:
            payment_currency = current_app.config.get("PAYMENT_CURRENCY", "USD")
            try:
                amount_kurus = plan_amount_minor_units(effective_plan, payment_currency)
            except ForexRateUnavailable:
                current_app.logger.error(
                    "FX rate unavailable while reconstructing an orphaned payment "
                    "(provider=%s, ref=%s); returning 500 so the gateway retries.",
                    provider.name, provider_reference,
                )
                return jsonify({"ok": False, "error": "fx_rate_unavailable"}), 500
            payment = Payment(
                user_id=(model.user_id if model else None),
                paper_id=(model.paper_id if model else None),
                model_id=(model.id if model else None),
                plan_key=effective_plan,
                amount_kurus=amount_kurus,
                currency=payment_currency,
                provider=provider.name,
                provider_reference=provider_reference,
                status="pending",
            )
            db.session.add(payment)
            db.session.flush()
            if not payment.invoice_number:
                payment.invoice_number = build_invoice_number(payment.id)
        elif provider_reference and not payment.provider_reference:
            payment.provider_reference = provider_reference

        # Defense-in-depth: the signature only proves the callback is authentic,
        # not that the correct amount was captured. Reject a "paid" event that
        # reports less than what we asked the gateway to charge (both in the same
        # minor units, set together at checkout) before granting the license.
        paid_minor = event.get("amount_minor")
        if (
            paid_minor is not None
            and payment is not None
            and payment.amount_kurus
            and int(paid_minor) < int(payment.amount_kurus)
        ):
            log_audit(
                "payment_amount_mismatch",
                user_id=(payment.user_id or (model.user_id if model else None)),
                resource_id=(model.id if model else None),
                details={
                    "provider": provider.name,
                    "expected_minor": int(payment.amount_kurus),
                    "paid_minor": int(paid_minor),
                    "provider_reference": provider_reference,
                },
            )
            db.session.rollback()
            return jsonify({"ok": False, "error": "amount_mismatch"}), 400

        was_already_paid = payment.status == "paid"
        apply_successful_payment(payment, model, effective_plan)
        if payment.coupon is not None and not was_already_paid:
            settle_coupon_reservation(
                payment,
                redeemed=True,
                count_unreserved=True,
            )
        try:
            db.session.commit()
        except SQLAlchemyError:
            db.session.rollback()
            return jsonify({"ok": False}), 500

        log_audit(
            "payment_completed",
            user_id=(model.user_id if model else None),
            resource_id=(model.id if model else None),
            details={
                "provider": provider.name,
                "plan": effective_plan,
                "payment_id": payment.id,
                "provider_reference": provider_reference,
            },
        )
        # Funnel: final revenue stage. The webhook has no acting user, so the
        # owner is the funnel subject (funnel_snapshot coalesces to owner).
        if not was_already_paid:
            track_event(
                "payment_succeeded",
                owner_user_id=(model.user_id if model else None),
                project_id=(model.paper_id if model else None),
                model_id=(model.id if model else None),
                properties={"provider": provider.name, "plan": effective_plan},
            )
        return ack()

    @app.route("/view/<model_id>")
    def view_model(model_id):
        model = db.session.get(Model3D, model_id)
        if not model:
            abort(404)
        if not _paper_visible_to_request(model.paper):
            return _private_project_response(model.paper)
        status = model_access_status(model)
        is_owner = current_user.is_authenticated and current_user.id == model.user_id
        # An embedded viewer shows what visitors get, also to an admin.
        embedded = request.args.get("embed") in ("true", "1")
        if status != "active" and (embedded or not model_open_to_request(model)):
            return (
                render_template(
                    "model_access_unavailable.html",
                    model=model,
                    paper=model.paper,
                    status=status,
                    is_owner=is_owner,
                ),
                410,
            )
        usdz_path = os.path.join(
            app.config["CONVERTED_FOLDER"], model.id, "model.usdz"
        )
        if not os.path.exists(usdz_path):
            ensure_local(usdz_path, f"converted/{model.id}/model.usdz")
        has_usdz = os.path.exists(usdz_path)
        # The saved default layer view hides or fades layers: Android AR opens ar.glb.
        default_ar_url = None
        if plan_supports_feature(model.license_type, "ar") and any(default_ar_materials(model)):
            ar_glb = os.path.join(app.config["CONVERTED_FOLDER"], model.id, "ar.glb")
            if os.path.exists(ar_glb) or ensure_local(ar_glb, f"converted/{model.id}/ar.glb"):
                # The file's own time busts the cache: a view-only save leaves the GLB token as is.
                default_ar_url = url_for("serve_glb", unique_id=model.id, filename="ar.glb") + f"?v={int(os.path.getmtime(ar_glb))}"
        usdz_version = int(os.path.getmtime(usdz_path)) if has_usdz else 0
        annotations = ModelAnnotation.query.filter_by(model_id=model.id).order_by(ModelAnnotation.order_index).all()
        # Owners and project editors manage the model from the viewer
        # (labels, colour); their visits and admin previews are not reader views
        # (neither for analytics nor for the admin viewer statistics).
        can_edit = can_edit_project(model.paper)
        if not can_edit and not _is_admin_preview(model.user_id):
            log_audit(
                "public_model_viewed",
                user_id=current_user.id if current_user.is_authenticated else None,
                resource_id=model.id,
                details={"paper_id": model.paper_id, "public_id": model.public_id},
            )
            track_event("model_viewed", owner_user_id=model.user_id, project_id=model.paper_id, model_id=model.id)
        scale_ref = human_scale_reference(format_model_dimensions_cm(model))
        # Saved scenes (paid plans); ?scene=<id> opens the viewer on one of them.
        scenes = scenes_for_viewer(model)
        active_scene_id = request.args.get("scene", type=int)
        if active_scene_id not in {scene["id"] for scene in scenes}:
            active_scene_id = None
        # An embedded viewer shows visitors' view: no owner tools, and the model's
        # saved embed settings (the owner's Embed page previews unsaved ones via ?cfg=).
        embed_cfg = None
        if embedded:
            preview = None
            if can_edit and request.args.get("cfg"):
                try:
                    preview = clean_embed_config(json.loads(request.args["cfg"]))
                except ValueError:  # bad JSON (JSONDecodeError) or bad settings
                    preview = None
            embed_cfg = effective_embed_config(model, preview)
            # The presenter's split view (presentation.py) frames the full
            # viewer with every visitor tool, whatever the embed settings say;
            # only for the project's editors, who present their own talk, and for
            # visitors of a talk its owner shared (shared_talk_viewer).
            if (can_edit or g.get("talk_viewer")) and request.args.get("presenter") == "1":
                embed_cfg = {**embed_cfg, "layout": "full"}
            can_edit = False
        return render_template(
            "viewer.html", model=model, paper=model.paper, has_usdz=has_usdz,
            annotations=annotations, scale_reference=scale_ref,
            dimensions_cm=format_model_dimensions_cm(model),
            is_owner=can_edit,
            access_expired=status == "expired",
            embed_cfg=embed_cfg,
            scenes=scenes,
            active_scene_id=active_scene_id,
            opening_view=opening_view(model.id),
            viewer_metrics=viewer_layer_metrics(model, can_edit),
            default_ar_url=default_ar_url,
            usdz_version=usdz_version,
        )

    @app.route("/view/<model_id>/gallery.json")
    def viewer_gallery(model_id):
        """Models the visitor may switch to from the viewer: the other ready
        models of this project plus, when signed in, the ones in projects they
        own or edit. Each model is checked like its own /view page."""
        model = db.session.get(Model3D, model_id)
        if not model or not _paper_visible_to_request(model.paper):
            abort(404)
        papers = {model.paper_id: model.paper}
        if current_user.is_authenticated:
            for paper in active_paper_query().filter(Paper.user_id == current_user.id).all():
                papers.setdefault(paper.id, paper)
            for paper in shared_projects_for(current_user):
                papers.setdefault(paper.id, paper)
        candidates = (
            Model3D.query.filter(Model3D.paper_id.in_(list(papers)))
            .order_by(Model3D.created_at.desc())
            .limit(120)
            .all()
        )
        items = []
        for candidate in candidates:
            if (candidate.processing_status or "ready") != "ready" or not model_open_to_request(candidate):
                continue
            paper = papers[candidate.paper_id]
            if paper_is_deleted(paper) or not _paper_visible_to_request(paper):
                continue
            items.append({
                "id": candidate.id,
                "name": candidate.display_name or candidate.original_filename or "3D model",
                "project": paper.title,
                "poster": url_for("serve_poster", unique_id=candidate.id) if candidate.poster_path else None,
                "url": url_for("view_model", model_id=candidate.id),
                "current": candidate.id == model.id,
                "same_project": candidate.paper_id == model.paper_id,
            })
        items.sort(key=lambda item: (not item["current"], not item["same_project"]))
        return jsonify(models=items[:60])

    @app.route("/m/<public_id>")
    def model_resolver(public_id):
        """Managed QR resolver: stable public URL that survives storage and
        license changes. Always returns one of: 302 redirect to viewer, 410
        unavailable page, or 404."""
        qr_link = QRLink.query.filter_by(public_id=public_id).first()
        model = qr_link.model if qr_link else Model3D.query.filter_by(public_id=public_id).first()
        if not model:
            abort(404)
        # An admin-disabled QR link must stop resolving (takedown/abuse control);
        # otherwise the disable action is a no-op. Explain it instead of a
        # bare 404 so a scanned poster does not look broken.
        if qr_link is not None and qr_link.status != "active":
            return (
                render_template(
                    "model_access_unavailable.html",
                    model=model,
                    paper=model.paper if _paper_visible_to_request(model.paper) else None,
                    status="disabled",
                    is_owner=False,
                ),
                410,
            )
        if qr_link is not None:
            qr_link.last_resolved_at = datetime.now(UTC)
            try:
                db.session.commit()
            except SQLAlchemyError:
                db.session.rollback()
            log_audit(
                "qr_resolved",
                resource_id=qr_link.public_id,
                details={"model_id": model.id, "target_type": qr_link.target_type},
            )
        track_event("qr_scanned", owner_user_id=model.user_id, project_id=model.paper_id, model_id=model.id)
        queue_ga_event("qr_scan")
        mark_qr_visit()
        if not _paper_visible_to_request(model.paper):
            return _private_project_response(model.paper)
        status = model_access_status(model)
        if not model_open_to_request(model):
            is_owner = current_user.is_authenticated and current_user.id == model.user_id
            return (
                render_template(
                    "model_access_unavailable.html",
                    model=model,
                    paper=model.paper,
                    status=status,
                    is_owner=is_owner,
                ),
                410,
            )
        return redirect(url_for("view_model", model_id=model.id))

    @app.route("/a/pv", methods=["POST"])
    @csrf.exempt
    @limiter.limit("60 per minute")
    def record_pageview_beacon():
        """Page-view beacon for the admin Traffic page (traffic.py). Sent with
        navigator.sendBeacon as text/plain JSON: {p: path, q: search, r: referrer}."""
        try:
            payload = json.loads(request.get_data(cache=False, as_text=True)[:4000] or "{}")
        except ValueError:
            payload = {}
        if not isinstance(payload, dict):
            payload = {}
        result = record_page_view(payload)
        return ("", 204) if result == "ok" else (jsonify({"ignored": result}), 202)

    @app.route("/analytics/event", methods=["POST"])
    @csrf.exempt
    @limiter.limit("30 per minute")
    def analytics_browser_event():
        """Accept a very small allowlist of anonymous viewer interactions."""
        payload = request.get_json(silent=True) or {}
        event_name = (payload.get("event") or "").strip()
        model_id = (payload.get("model_id") or "").strip()
        if event_name not in ALLOWED_BROWSER_EVENTS or not is_uuid(model_id):
            return jsonify({"ok": False}), 400
        model = db.session.get(Model3D, model_id)
        if not model or not _paper_visible_to_request(model.paper):
            return jsonify({"ok": False}), 404
        if _is_admin_preview(model.user_id):
            return jsonify({"ok": True, "ignored": True}), 202
        if browser_event_is_duplicate(event_name, model_id):
            return jsonify({"ok": True, "duplicate": True}), 202
        track_event(event_name, owner_user_id=model.user_id, project_id=model.paper_id, model_id=model.id)
        return jsonify({"ok": True}), 202

    @app.route("/files/<unique_id>/<path:filename>")
    def serve_glb(unique_id, filename):
        if not is_uuid(unique_id) or filename not in {"model.glb", "model.usdz", "ar.glb"}:
            abort(404)
        model = db.session.get(Model3D, unique_id)
        if not model:
            abort(404)
        if not _paper_visible_to_request(model.paper) or not model_open_to_request(model):
            abort(404)
        if filename in ("model.usdz", "ar.glb") and not plan_supports_feature(model.license_type, "ar"):
            abort(403)
        directory = os.path.join(app.config["CONVERTED_FOLDER"], unique_id)
        target = os.path.join(directory, filename)
        if not os.path.exists(target):
            # Local volume is ephemeral on Railway; restore from the R2 mirror.
            ensure_local(target, f"converted/{unique_id}/{filename}")
        if not os.path.exists(target):
            abort(404)
        mimetype = (
            "model/vnd.usdz+zip" if filename == "model.usdz" else "model/gltf-binary"
        )
        # send_from_directory adds ETag + Last-Modified and honours
        # If-None-Match / If-Modified-Since (conditional=True by default), so a
        # repeat view gets a cheap 304 instead of re-downloading the whole GLB.
        response = send_from_directory(directory, filename, mimetype=mimetype, conditional=True)
        response.headers["Content-Disposition"] = f'inline; filename="{filename}"'
        # "private, no-cache" = never cached by shared/CDN caches and the browser
        # must revalidate every time (so our access checks above always run), but
        # it MAY keep the bytes and reuse them on a 304. A replace/appearance
        # update rewrites the file, changing the ETag, which invalidates the copy.
        response.headers["Cache-Control"] = "private, no-cache"
        response.headers["X-Robots-Tag"] = "noindex, nofollow, noarchive"
        return response

    @app.route("/files/<unique_id>/poster.png")
    def serve_poster(unique_id):
        if not is_uuid(unique_id):
            abort(404)
        model = db.session.get(Model3D, unique_id)
        if not model:
            abort(404)
        # The owner's own dashboard/management pages show a thumbnail even once
        # the model's access window has expired (the public/QR viewer still
        # shows the graceful "unavailable" state via model_is_accessible below).
        # Admins previewing a user's dashboard see the same thumbnails.
        is_owner = current_user.is_authenticated and (
            current_user.id == model.user_id or bool(current_user.is_admin) or can_edit_project(model.paper)
        )
        if not _paper_visible_to_request(model.paper) or not (is_owner or model_is_accessible(model)):
            abort(404)
        directory = os.path.join(app.config["CONVERTED_FOLDER"], unique_id)
        poster = os.path.join(directory, "poster.png")
        if not os.path.exists(poster):
            ensure_local(poster, f"converted/{unique_id}/poster.png")
        if not os.path.exists(poster):
            glb_path = os.path.join(directory, "model.glb")
            if not os.path.exists(glb_path):
                ensure_local(glb_path, f"converted/{unique_id}/model.glb")
            if not os.path.exists(glb_path) or not generate_poster(glb_path, poster):
                abort(404)
            model.poster_path = poster
            try:
                db.session.commit()
            except SQLAlchemyError:
                db.session.rollback()
                abort(500)
            mirror_file(poster, f"converted/{unique_id}/poster.png")
            log_audit("model_poster_backfilled", user_id=model.user_id, resource_id=model.id)
        response = send_from_directory(directory, "poster.png", mimetype="image/png", conditional=True)
        response.headers["Cache-Control"] = "private, no-cache"
        return response

    @app.route("/files/<unique_id>/collage.png")
    def serve_collage(unique_id):
        """Serve the user-composed "combined view" figure (see
        model_collage_save). Same visibility rule as serve_poster: the owner
        always sees it, everyone else only while the model is accessible."""
        if not is_uuid(unique_id):
            abort(404)
        model = db.session.get(Model3D, unique_id)
        if not model or not model.collage_path:
            abort(404)
        # Admins previewing a user's dashboard see the same thumbnails.
        is_owner = current_user.is_authenticated and (
            current_user.id == model.user_id or bool(current_user.is_admin) or can_edit_project(model.paper)
        )
        if not _paper_visible_to_request(model.paper) or not (is_owner or model_is_accessible(model)):
            abort(404)
        directory = os.path.join(app.config["CONVERTED_FOLDER"], unique_id)
        collage = os.path.join(directory, "collage.png")
        if not os.path.exists(collage):
            if not ensure_local(collage, f"converted/{unique_id}/collage.png"):
                abort(404)
        response = send_from_directory(directory, "collage.png", mimetype="image/png", conditional=True)
        response.headers["Cache-Control"] = "private, no-cache"
        return response

    @app.route("/models/<model_id>/collage", methods=["POST"])
    @login_required
    @require_model_editor
    def model_collage_save(model_id):
        """Persist a client-composed "combined view" figure (several viewer
        screenshots, optionally with a QR badge, merged into one PNG in the
        browser — see the viewer's "Combine screenshots" tool). Owner-only:
        require_model_ownership enforces this via the model_id kwarg."""
        model = db.session.get(Model3D, model_id)
        if not model:
            abort(404)
        if not plan_supports_feature(model.license_type, "combined_view"):
            return jsonify({"error": "Combined view is disabled for this plan."}), 403
        file = request.files.get("image")
        if not file or not file.filename:
            return jsonify({"error": "No image provided."}), 400
        directory = os.path.join(app.config["CONVERTED_FOLDER"], model_id)
        collage_path = os.path.join(directory, "collage.png")
        tmp_path = collage_path + ".upload"
        try:
            safe_save_file(file, tmp_path)
        except StorageError as e:
            return jsonify({"error": str(e)}), 500
        try:
            if os.path.getsize(tmp_path) > MAX_COLLAGE_IMAGE_BYTES:
                cleanup_file(tmp_path)
                return jsonify({"error": "Image is too large (max 8 MB)."}), 400
            from PIL import Image, UnidentifiedImageError
            try:
                with Image.open(tmp_path) as img:
                    img.verify()
            except (UnidentifiedImageError, OSError):
                cleanup_file(tmp_path)
                return jsonify({"error": "Not a valid image file."}), 400
        except OSError:
            cleanup_file(tmp_path)
            return jsonify({"error": "Could not read the uploaded image."}), 500
        os.replace(tmp_path, collage_path)
        model.collage_path = collage_path
        try:
            db.session.commit()
        except SQLAlchemyError:
            db.session.rollback()
            return jsonify({"error": "Could not save the combined figure."}), 500
        mirror_file(collage_path, f"converted/{model_id}/collage.png")
        log_audit("model_collage_saved", user_id=current_user.id, resource_id=model_id)
        return jsonify({"ok": True, "url": url_for("serve_collage", unique_id=model_id)})

    @app.route("/models/<model_id>/collage", methods=["DELETE"])
    @login_required
    @require_model_editor
    def model_collage_delete(model_id):
        model = db.session.get(Model3D, model_id)
        if not model:
            abort(404)
        if not plan_supports_feature(model.license_type, "combined_view"):
            return jsonify({"error": "Combined view is disabled for this plan."}), 403
        if model.collage_path:
            old_path = model.collage_path
            model.collage_path = None
            try:
                db.session.commit()
            except SQLAlchemyError:
                db.session.rollback()
                return jsonify({"error": "Could not remove the combined figure."}), 500
            cleanup_file(old_path)
            mirror_delete(f"converted/{model_id}/collage.png")
            log_audit("model_collage_removed", user_id=current_user.id, resource_id=model_id)
        return jsonify({"ok": True})

    @app.route("/qr-image/<model_id>")
    def qr_image(model_id):
        model = db.session.get(Model3D, model_id)
        if not model:
            abort(404)
        if not model.paper:
            abort(404)
        if not _paper_visible_to_request(model.paper):
            abort(404)
        scene_id = request.args.get("scene", type=int)
        if scene_id is not None:
            # QR of one saved scene's link (publication figures); same visibility as the model's QR.
            from models import ModelScene
            from scenes import scene_url, scenes_enabled

            scene = db.session.get(ModelScene, scene_id)
            if scenes_enabled(model) and scene and scene.model_id == model.id:
                response = Response(qr_assets.qr_png(scene_url(scene), 1000), mimetype="image/png")
                response.headers["Cache-Control"] = "private, no-cache"
                return response
        ensure_model_qr_link(model)
        qr_name = os.path.basename(model.qr_code_path or f"qr_{model.id}.png")
        local_path = os.path.join(app.config["QR_FOLDER"], qr_name)
        if not os.path.isfile(local_path):
            ensure_local(local_path, f"qr_codes/{qr_name}")
        if not os.path.isfile(local_path):
            try:
                qr_name = generate_model_qr(model, app.config["QR_FOLDER"])
                model.qr_code_path = qr_name
                db.session.commit()
            except (OSError, SQLAlchemyError):
                db.session.rollback()
                logger.exception("Could not self-heal QR image for model %s", model.id)
                abort(500)
        return send_from_directory(app.config["QR_FOLDER"], qr_name)

    @app.route("/qr-print/<model_id>")
    @login_required
    def qr_print(model_id):
        model = db.session.get(Model3D, model_id)
        if not model:
            abort(404)
        if not model.paper:
            abort(404)
        if not can_edit_project(model.paper):
            abort(403)
        share = build_share_snippets(model, model_resolver_url(model))
        return render_template("qr_page.html", model=model, paper=model.paper, share=share)

    _qr_asset_response = qr_asset_response

    @app.route("/qr-print/<model_id>/<asset>")
    @login_required
    def qr_print_asset(model_id, asset):
        """Print-quality QR downloads (vector SVG, high-res PNG, poster label)
        for the owner; same target URL as the stored QR image."""
        model = db.session.get(Model3D, model_id)
        if not model or not model.paper:
            abort(404)
        if not can_edit_project(model.paper):
            abort(403)
        ensure_model_qr_link(model)
        title = model.display_name or model.original_filename or model.paper.title or "3D model"
        return _qr_asset_response(asset, model_resolver_url(model), title, f"qr-{model.public_id or model.id}")

    @app.route("/qr-print/paper/<int:paper_id>/<asset>")
    @login_required
    def qr_print_paper_asset(paper_id, asset):
        paper = db.session.get(Paper, paper_id)
        if not paper or paper_is_deleted(paper):
            abort(404)
        if not can_edit_project(paper):
            abort(403)
        if project_visibility(paper) == "unlisted" and not paper.share_token:
            paper.share_token = new_project_share_token()
            db.session.commit()
        return _qr_asset_response(asset, project_landing_url(paper, absolute=True), paper.title, f"qr-project-{paper.id}")

    @app.route("/pdfs/<int:paper_id>")
    @login_required
    def serve_pdf(paper_id):
        paper = db.session.get(Paper, paper_id)
        if not paper or paper_is_deleted(paper) or not paper.pdf_path:
            abort(404)
        if not can_edit_project(paper):
            abort(403)
        pdf_name = os.path.basename(paper.pdf_path)
        ensure_local(os.path.join(app.config["PDF_FOLDER"], pdf_name), f"pdfs/{pdf_name}")
        return send_from_directory(app.config["PDF_FOLDER"], pdf_name)

    _paper_visible_to_request = paper_visible_to_request
    _private_project_response = private_project_response

    def _is_admin_preview(owner_user_id) -> bool:
        """An admin looking at someone else's model; kept out of the owner's
        view analytics."""
        return (
            current_user.is_authenticated
            and bool(current_user.is_admin)
            and current_user.id != owner_user_id
        )

    @app.route("/qr-image/paper/<int:paper_id>")
    def qr_image_paper(paper_id):
        paper = db.session.get(Paper, paper_id)
        if not paper:
            abort(404)
        if not _paper_visible_to_request(paper):
            abort(404)
        filename = ensure_paper_qr(paper)
        return send_from_directory(app.config["QR_FOLDER"], filename)

    @app.route("/qr-print/paper/<int:paper_id>")
    @login_required
    def qr_print_paper(paper_id):
        paper = db.session.get(Paper, paper_id)
        if not paper or paper_is_deleted(paper):
            abort(404)
        if not can_edit_project(paper):
            abort(403)
        ensure_paper_qr(paper)
        return render_template("qr_page_paper.html", paper=paper)

    _PROJECT_SLUG_RULES = ("/p/<slug>", "/projects/<slug>", "/papers/<slug>")

    @app.before_request
    def redirect_renamed_project_slug():
        """Old slugs of renamed projects (printed QR codes, shared links)
        redirect to the same page under the current slug."""
        rule = request.url_rule
        slug = (request.view_args or {}).get("slug")
        if not slug or rule is None or not rule.rule.startswith(_PROJECT_SLUG_RULES):
            return None
        if Paper.query.filter_by(slug=slug).first() is not None:
            return None
        alias = db.session.get(PaperSlugAlias, slug)
        if alias is None:
            return None
        paper = active_paper_query().filter_by(id=alias.paper_id).first()
        if paper is None:
            abort(404)
        # Don't reveal a private or review-link project's new name in the URL.
        disclosed = project_visibility(paper) == "public" or (
            current_user.is_authenticated
            and (current_user.is_admin or can_edit_project(paper))
        )
        if not disclosed and not rule.rule.startswith(("/projects/", "/papers/")):
            return _private_project_response(paper)
        if not disclosed:
            return login_manager.unauthorized() if not current_user.is_authenticated else abort(403)
        values = {**request.view_args, "slug": paper.slug}
        target = url_for(request.endpoint, **values)
        if request.query_string:
            target += "?" + request.query_string.decode("latin-1")
        return redirect(target, code=301 if request.method in ("GET", "HEAD") else 308)

    @app.route("/p/<slug>")
    def paper_public(slug):
        paper = active_paper_query().filter_by(slug=slug).first_or_404()
        # Unlisted projects are intentionally not reachable through their
        # human-readable slug; reviewers receive the opaque /share/ URL. A
        # printed public QR of a project later switched to a review link gets
        # the "not shared" page (no project details) instead of a dead 404.
        if project_visibility(paper) == "unlisted" and not (
            current_user.is_authenticated
            and (current_user.id == paper.user_id or current_user.is_admin)
        ):
            return _private_project_response(paper)
        if not _paper_visible_to_request(paper):
            return _private_project_response(paper)
        if not _is_admin_preview(paper.user_id):
            track_event("project_viewed", owner_user_id=paper.user_id, project_id=paper.id)
        return render_template("paper_public.html", paper=paper, noindex=is_thin_project(paper))

    @app.route("/share/<share_token>")
    def project_share(share_token):
        paper = active_paper_query().filter_by(share_token=share_token).first_or_404()
        if project_visibility(paper) != "unlisted" and not _paper_visible_to_request(paper):
            return _private_project_response(paper)
        track_event("review_link_opened", owner_user_id=paper.user_id, project_id=paper.id)
        response = make_response(render_template("paper_public.html", paper=paper, unlisted_share=True))
        response.headers["X-Robots-Tag"] = "noindex, nofollow, noarchive"
        return apply_analytics_cookie(response)

    @app.route("/p/<slug>/pdf")
    def paper_public_pdf(slug):
        paper = active_paper_query().filter_by(slug=slug).first_or_404()
        if not _paper_visible_to_request(paper):
            abort(404)
        if not paper.pdf_path:
            abort(404)
        return render_template(
            "pdf_reader.html",
            paper=paper,
            document_title=paper.title,
            document_subtitle=paper.authors,
            file_url=url_for("paper_public_pdf_file", slug=paper.slug),
            download_url=url_for("paper_public_pdf_file", slug=paper.slug),
            preview_available=True,
        )

    @app.route("/p/<slug>/pdf/file")
    def paper_public_pdf_file(slug):
        paper = active_paper_query().filter_by(slug=slug).first_or_404()
        if not _paper_visible_to_request(paper):
            abort(404)
        if not paper.pdf_path:
            abort(404)
        pdf_name = os.path.basename(paper.pdf_path)
        ensure_local(os.path.join(app.config["PDF_FOLDER"], pdf_name), f"pdfs/{pdf_name}")
        response = send_from_directory(
            app.config["PDF_FOLDER"],
            pdf_name,
            mimetype="application/pdf",
        )
        # Inline so the iframe can render it; discourage indexing.
        response.headers["Content-Disposition"] = 'inline; filename="paper.pdf"'
        response.headers["X-Robots-Tag"] = "noindex, nofollow"
        # SEC-8: PDFs can embed JavaScript. Serve them under a locked-down CSP
        # (no scripts/plugins, only same-origin framing) set explicitly so the
        # permissive app-wide CSP/X-Frame-Options is not applied via setdefault.
        # SAMEORIGIN still allows our own pdf_reader.html iframe to render it.
        response.headers["Content-Security-Policy"] = (
            "default-src 'none'; img-src 'self' blob: data:; "
            "style-src 'unsafe-inline'; object-src 'none'; script-src 'none'; "
            "frame-ancestors 'self'"
        )
        response.headers["X-Frame-Options"] = "SAMEORIGIN"
        return response

    def _project_document_response(project: Paper, stored_name: str, *, inline_pdf: bool = False):
        if not _paper_visible_to_request(project):
            abort(404)
        safe_name = os.path.basename(stored_name or "")
        if not safe_name:
            abort(404)
        path = os.path.join(app.config["PDF_FOLDER"], safe_name)
        ensure_local(path, f"pdfs/{safe_name}")
        if not os.path.isfile(path):
            abort(404)
        response = send_from_directory(
            app.config["PDF_FOLDER"],
            safe_name,
            mimetype="application/pdf" if inline_pdf else None,
            as_attachment=not inline_pdf,
            download_name=safe_name,
        )
        response.headers["X-Robots-Tag"] = "noindex, nofollow"
        if inline_pdf:
            response.headers["Content-Disposition"] = f'inline; filename="{safe_name}"'
            response.headers["Content-Security-Policy"] = (
                "default-src 'none'; img-src 'self' blob: data:; style-src 'unsafe-inline'; "
                "object-src 'none'; script-src 'none'; frame-ancestors 'self'"
            )
            response.headers["X-Frame-Options"] = "SAMEORIGIN"
        return response

    @app.route("/p/<slug>/articles/<int:article_id>")
    def project_article_reader(slug, article_id):
        project = active_paper_query().filter_by(slug=slug).first_or_404()
        if not _paper_visible_to_request(project):
            abort(404)
        article = ProjectArticle.query.filter_by(id=article_id, project_id=project.id).first_or_404()
        if not article.pdf_path:
            abort(404)
        if not _is_admin_preview(project.user_id):
            track_event("article_viewed", owner_user_id=project.user_id, project_id=project.id)
        return render_template(
            "pdf_reader.html",
            paper=project,
            document_title=article.title or "Related article",
            document_subtitle=article.authors,
            file_url=url_for("project_article_file", slug=slug, article_id=article.id),
            download_url=url_for("project_article_file", slug=slug, article_id=article.id, download=1),
            preview_available=True,
        )

    @app.route("/p/<slug>/articles/<int:article_id>/file")
    def project_article_file(slug, article_id):
        project = active_paper_query().filter_by(slug=slug).first_or_404()
        article = ProjectArticle.query.filter_by(id=article_id, project_id=project.id).first_or_404()
        return _project_document_response(project, article.pdf_path, inline_pdf=request.args.get("download") != "1")

    @app.route("/p/<slug>/materials/<int:attachment_id>")
    def project_attachment_reader(slug, attachment_id):
        project = active_paper_query().filter_by(slug=slug).first_or_404()
        if not _paper_visible_to_request(project):
            abort(404)
        if not project_supports_feature(project, "presentation_library"):
            abort(403)
        attachment = ProjectAttachment.query.filter_by(id=attachment_id, project_id=project.id).first_or_404()
        if attachment.file_type == TALK_TYPE:  # only the project's editors open a talk
            return redirect(url_for("presentation.present_material", slug=slug, attachment_id=attachment.id))
        if not _is_admin_preview(project.user_id):
            track_event("material_viewed", owner_user_id=project.user_id, project_id=project.id)
        return render_template(
            "pdf_reader.html",
            paper=project,
            document_title=attachment.title or attachment.original_filename,
            document_subtitle=f"{attachment.file_type.upper()} presentation material",
            file_url=(url_for("project_attachment_preview", slug=slug, attachment_id=attachment.id) if attachment.preview_pdf_path else None),
            download_url=url_for("project_attachment_file", slug=slug, attachment_id=attachment.id),
            preview_available=bool(attachment.preview_pdf_path),
            preview_pending=(not attachment.preview_pdf_path and attachment.preview_status in {"pending", "processing"}),
            present_url=(
                url_for("presentation.present_material", slug=slug, attachment_id=attachment.id)
                if attachment.preview_pdf_path and current_user.is_authenticated and can_edit_project(project) else None
            ),
        )

    @app.route("/p/<slug>/materials/<int:attachment_id>/preview")
    def project_attachment_preview(slug, attachment_id):
        project = active_paper_query().filter_by(slug=slug).first_or_404()
        if not project_supports_feature(project, "presentation_library"):
            abort(403)
        attachment = ProjectAttachment.query.filter_by(id=attachment_id, project_id=project.id).first_or_404()
        if not attachment.preview_pdf_path or (attachment.file_type == TALK_TYPE and not can_edit_project(project)):
            abort(404)
        return _project_document_response(project, attachment.preview_pdf_path, inline_pdf=True)

    @app.route("/p/<slug>/materials/<int:attachment_id>/file")
    def project_attachment_file(slug, attachment_id):
        project = active_paper_query().filter_by(slug=slug).first_or_404()
        if not project_supports_feature(project, "presentation_library"):
            abort(403)
        attachment = ProjectAttachment.query.filter_by(id=attachment_id, project_id=project.id).first_or_404()
        if attachment.file_type == TALK_TYPE and not (attachment.source_path and can_edit_project(project)):
            abort(404)
        return _project_document_response(project, attachment.source_path, inline_pdf=False)

    @app.route("/dashboard")
    @login_required
    def dashboard():
        # PERF-2: eager-load models so the template's per-row p.models access
        # does not trigger an N+1 query storm.
        papers = (
            active_paper_query()
            .options(selectinload(Paper.models))
            .filter_by(user_id=current_user.id)
            .order_by(Paper.created_at.desc())
            .all()
        )
        latest_models = (
            Model3D.query
            .join(Paper)
            .options(selectinload(Model3D.paper))
            .filter(
                Model3D.user_id == current_user.id,
                Paper.deleted_at.is_(None),
            )
            .order_by(Model3D.created_at.desc())
            .limit(6)
            .all()
        )
        # Invites sent to this (confirmed) address before the account existed.
        claim_pending_collaborations(current_user)
        shared_projects = shared_projects_for(current_user)
        talk_projects = [p for p in [*papers, *shared_projects] if project_supports_feature(p, "presentation_library")]
        talks = (
            ProjectAttachment.query
            .options(selectinload(ProjectAttachment.project))
            .filter(
                ProjectAttachment.project_id.in_([p.id for p in talk_projects]),
                ProjectAttachment.file_type == TALK_TYPE,
            )
            .order_by(ProjectAttachment.id.desc())
            .limit(6)
            .all()
        ) if talk_projects else []
        return render_template(
            "dashboard.html",
            papers=papers,
            shared_projects=shared_projects,
            talks=talks,
            latest_models=latest_models,
            analytics=analytics_snapshot(current_user.id),
            institution_membership=get_active_membership(current_user.id),
        )

    @app.route("/insights")
    @login_required
    def insights():
        days = _insights_days()
        project_id = _insights_project_id()
        return render_template(
            "insights.html",
            analytics=analytics_snapshot(current_user.id, days=days, project_id=project_id),
            generated_on=datetime.now(UTC).strftime("%d %b %Y"),
        )

    @app.route("/insights/model/<model_id>")
    @login_required
    def insights_model(model_id):
        if not is_uuid(model_id):
            abort(404)
        model = db.session.get(Model3D, model_id)
        if not model or model.user_id != current_user.id or (model.paper and model.paper.deleted_at):
            abort(404)
        days = _insights_days()
        return render_template(
            "insights_model.html",
            model=model,
            analytics=model_snapshot(model, days=days),
            generated_on=datetime.now(UTC).strftime("%d %b %Y"),
        )

    INSIGHTS_PERIODS = (7, 30, 90, 365)

    def _insights_days() -> int:
        days = request.args.get("days", type=int) or 30
        return days if days in INSIGHTS_PERIODS else 30

    def _insights_project_id() -> int | None:
        """Optional project filter; only the signed-in user's own live projects."""
        project_id = request.args.get("project", type=int)
        if project_id is None:
            return None
        paper = db.session.get(Paper, project_id)
        if not paper or paper.user_id != current_user.id or paper.deleted_at:
            return None
        return project_id

    @app.route("/insights/export.csv")
    @login_required
    def insights_export():
        """Per-model numbers for the chosen period, for grant reports and CVs."""
        days = _insights_days()
        analytics = analytics_snapshot(current_user.id, days=days, project_id=_insights_project_id())
        rows = [
            {
                "model": item["model"].display_name or item["model"].original_filename or item["model"].id,
                "project": item["model"].paper.title if item["model"].paper else "",
                "viewer_link": model_resolver_url(item["model"]),
                "views": item["views"],
                "unique_visitors": item["unique_visitors"],
                "qr_scans": item["qr_scans"],
                "ar_starts": item["ar_starts"],
                "link_copies": item["shares"],
                "engagement_rate_percent": "" if item["engagement_rate"] is None else item["engagement_rate"],
                "last_viewed_at": item["last_viewed_at"],
            }
            for item in analytics["model_metrics"]
        ]
        return _csv_response(
            rows,
            ["model", "project", "viewer_link", "views", "unique_visitors", "qr_scans", "ar_starts",
             "link_copies", "engagement_rate_percent", "last_viewed_at"],
            f"academicar-insights-{days}d.csv",
        )

    def admin_user_filters(args) -> dict:
        since_raw = (args.get("user_since") or "").strip()
        try:
            since = datetime.strptime(since_raw, "%Y-%m-%d") if since_raw else None
        except ValueError:
            since, since_raw = None, ""
        return {
            "user_q": (args.get("user_q") or "").strip(),
            "user_role": (args.get("user_role") or "all").strip().lower(),
            "user_since": since_raw,
            "_since": since,
        }

    def admin_users_query(filters: dict):
        """Users list / CSV export / bulk delete share one filter."""
        query = User.query
        if filters["user_q"]:
            pattern = admin_like_pattern(filters["user_q"])
            query = query.filter(
                or_(
                    func.lower(User.email).like(pattern, escape="\\"),
                    func.lower(User.username).like(pattern, escape="\\"),
                )
            )
        role = filters["user_role"]
        if role == "admin":
            query = query.filter(User.is_admin.is_(True))
        elif role == "member":
            query = query.filter(User.is_admin.is_(False))
        elif role == "unverified":
            query = query.filter(User.email_verified_at.is_(None))
        if filters["_since"] is not None:
            # "Joined on or after" this day (UTC).
            query = query.filter(User.created_at >= filters["_since"])
        return query

    @app.route("/admin", defaults={"admin_page": "overview"})
    @app.route("/admin/<admin_page>")
    @login_required
    def admin_dashboard(admin_page):
        require_admin()
        admin_pages = {
            "overview",
            "users",
            "content",
            "models",
            "jobs",
            "annotations",
            "access",
            "revenue",
            "pricing",
            "security",
            "storage",
            "system",
            "logs",
            "backups",
            "blog",
            "institutions",
            "inquiries",
            "analytics",
            "traffic",
            "presentations",
        }
        if admin_page not in admin_pages:
            abort(404)
        page = max(request.args.get("page", type=int) or 1, 1)
        user_query_text = (request.args.get("user_q") or "").strip()
        user_role_filter = (request.args.get("user_role") or "all").strip().lower()
        model_status_filter = (request.args.get("model_status") or "all").strip().lower()
        job_status_filter = (request.args.get("job_status") or "all").strip().lower()
        job_type_filter = (request.args.get("job_type") or "all").strip().lower()
        audit_event_filter = (request.args.get("audit_event") or "actions").strip().lower()
        audit_query_text = (request.args.get("audit_q") or "").strip()
        annotation_query_text = (request.args.get("annotation_q") or "").strip()
        audit_user_filter = (request.args.get("audit_user") or "").strip()
        paper_query_text = (request.args.get("paper_q") or "").strip()
        paper_visibility_filter = (request.args.get("paper_visibility") or "all").strip().lower()
        paper_status_filter = (request.args.get("paper_status") or "all").strip().lower()
        pay_status_filter = (request.args.get("pay_status") or "all").strip().lower()
        pay_provider_filter = (request.args.get("provider") or "all").strip().lower()
        pay_query_text = (request.args.get("pay_q") or "").strip()
        qr_status_filter = (request.args.get("qr_status") or "all").strip().lower()
        qr_query_text = (request.args.get("qr_q") or "").strip()

        user_filters = admin_user_filters(request.args)
        users_query = admin_users_query(user_filters)

        # Projects list (admin sees deleted rows too, so it can restore them).
        papers_query = Paper.query.options(selectinload(Paper.author))
        if paper_query_text:
            paper_pattern = admin_like_pattern(paper_query_text)
            papers_query = papers_query.outerjoin(User, Paper.user_id == User.id).filter(
                or_(
                    func.lower(Paper.title).like(paper_pattern, escape="\\"),
                    func.lower(Paper.slug).like(paper_pattern, escape="\\"),
                    func.lower(User.email).like(paper_pattern, escape="\\"),
                )
            )
        if paper_visibility_filter in PROJECT_VISIBILITIES:
            papers_query = papers_query.filter(Paper.visibility == paper_visibility_filter)
        if paper_status_filter == "active":
            papers_query = papers_query.filter(or_(Paper.status.is_(None), Paper.status != "deleted"))
        elif paper_status_filter == "deleted":
            papers_query = papers_query.filter(Paper.status == "deleted")

        models_query = Model3D.query
        if model_status_filter != "all":
            models_query = models_query.filter(Model3D.processing_status == model_status_filter)
        model_query_text = (request.args.get("model_q") or "").strip()
        if model_query_text:
            model_pattern = admin_like_pattern(model_query_text)
            models_query = models_query.outerjoin(User, Model3D.user_id == User.id).filter(
                or_(
                    func.lower(Model3D.id).like(model_pattern, escape="\\"),
                    func.lower(Model3D.public_id).like(model_pattern, escape="\\"),
                    func.lower(Model3D.display_name).like(model_pattern, escape="\\"),
                    func.lower(Model3D.original_filename).like(model_pattern, escape="\\"),
                    func.lower(User.email).like(model_pattern, escape="\\"),
                )
            )

        payments_query = Payment.query.options(selectinload(Payment.user), selectinload(Payment.institution))
        if pay_status_filter in {"pending", "paid", "failed", "refunded"}:
            payments_query = payments_query.filter(Payment.status == pay_status_filter)
        if pay_provider_filter != "all":
            payments_query = payments_query.filter(Payment.provider == pay_provider_filter)
        if pay_query_text:
            pay_pattern = admin_like_pattern(pay_query_text)
            payments_query = (
                payments_query.outerjoin(User, Payment.user_id == User.id)
                .outerjoin(Institution, Payment.institution_id == Institution.id)
                .filter(
                    or_(
                        func.lower(Payment.invoice_number).like(pay_pattern, escape="\\"),
                        func.lower(Payment.provider_reference).like(pay_pattern, escape="\\"),
                        func.lower(User.email).like(pay_pattern, escape="\\"),
                        func.lower(Institution.name).like(pay_pattern, escape="\\"),
                    )
                )
            )

        qr_query = QRLink.query.options(selectinload(QRLink.model))
        if qr_status_filter in {"active", "disabled"}:
            qr_query = qr_query.filter(QRLink.status == qr_status_filter)
        if qr_query_text:
            qr_pattern = admin_like_pattern(qr_query_text)
            qr_query = qr_query.filter(
                or_(
                    func.lower(QRLink.public_id).like(qr_pattern, escape="\\"),
                    func.lower(QRLink.model_id).like(qr_pattern, escape="\\"),
                )
            )

        jobs_query = ConversionJob.query
        if job_status_filter != "all":
            jobs_query = jobs_query.filter(ConversionJob.status == job_status_filter)
        if job_type_filter != "all":
            jobs_query = jobs_query.filter(ConversionJob.job_type == job_type_filter)

        annotations_query = ModelAnnotation.query.options(
            selectinload(ModelAnnotation.model).selectinload(Model3D.paper)
        )
        if annotation_query_text:
            annotation_pattern = admin_like_pattern(annotation_query_text)
            annotations_query = annotations_query.filter(
                or_(
                    func.lower(ModelAnnotation.label).like(annotation_pattern, escape="\\"),
                    func.lower(ModelAnnotation.description).like(annotation_pattern, escape="\\"),
                )
            )

        audit_query = audit_filtered_query() if admin_page == "logs" else None

        # Paginated lists (50 rows/page). Each page passes both the items (as the
        # existing template variable) and the Pagination object for the controls.
        # Only the list the current page renders is queried; the others stay empty.
        def admin_list(name, query, order):
            if admin_page != name:
                return [], None
            pagination = query.order_by(order).paginate(page=page, per_page=ADMIN_PER_PAGE, error_out=False)
            if pagination.pages and page > pagination.pages:
                # A stale ?page= past the end (e.g. after deleting rows) shows
                # the last page instead of an empty table.
                pagination = query.order_by(order).paginate(
                    page=pagination.pages, per_page=ADMIN_PER_PAGE, error_out=False
                )
            return pagination.items, pagination

        users, users_pagination = admin_list("users", users_query, User.created_at.desc())
        # Eager-load relationships the admin templates touch per row, to avoid an
        # N+1 query storm (each model row reads paper+author; each QR row reads model).
        papers, papers_pagination = admin_list(
            "content", papers_query.options(selectinload(Paper.models)), Paper.created_at.desc()
        )
        models, models_pagination = admin_list(
            "models",
            models_query.options(selectinload(Model3D.paper).selectinload(Paper.author)),
            Model3D.created_at.desc(),
        )
        payments, payments_pagination = admin_list("revenue", payments_query, Payment.created_at.desc())
        qr_links, qr_pagination = admin_list("access", qr_query, QRLink.created_at.desc())
        audit_logs, audit_pagination = admin_list("logs", audit_query, AuditLog.timestamp.desc())
        jobs, jobs_pagination = admin_list(
            "jobs", jobs_query.options(selectinload(ConversionJob.model)), ConversionJob.created_at.desc()
        )
        annotations, annotations_pagination = admin_list(
            "annotations", annotations_query, ModelAnnotation.created_at.desc()
        )
        now = datetime.now(UTC)
        last_7_days = now - timedelta(days=7)
        last_30_days = now - timedelta(days=30)

        def page_is(*names):
            return admin_page in names

        # Each page computes only what its template renders. Everything else
        # keeps an empty default so template variable names stay stable.
        # The failed/pending job counts feed the sidebar badge on every admin
        # page, so they come from the shared (cached) nav helper.
        nav_counts = admin_nav_counts()
        totals = {
            "users": 0,
            "admins": 0,
            "papers": 0,
            "public_papers": 0,
            "models": 0,
            "active_models": 0,
            "qr_links": 0,
            "payments": 0,
            "paid_revenue": format_money_by_currency({}),
            "pending_jobs": nav_counts["pending_jobs"],
            "failed_jobs": nav_counts["failed_jobs"],
        }
        stats = {
            "new_users_7d": 0,
            "new_papers_30d": 0,
            "total_model_storage": 0,
            "average_conversion_seconds": None,
            "qr_resolved_30d": 0,
            "last_qr_resolved_at": None,
            "disabled_qr_count": 0,
            "expired_qr_count": 0,
        }
        # Live-project scope: exclude soft-deleted papers (and their models) so
        # headline counts and breakdowns add up and match active_paper_query().
        live_model = Model3D.paper.has(or_(Paper.status.is_(None), Paper.status != "deleted"))

        def flag_sum(condition):
            return func.coalesce(func.sum(case((condition, 1), else_=0)), 0)

        if page_is("overview"):
            user_row = db.session.query(
                func.count(User.id),
                flag_sum(User.is_admin.is_(True)),
                flag_sum(User.created_at >= last_7_days),
            ).one()
            totals["users"], totals["admins"] = int(user_row[0]), int(user_row[1])
            stats["new_users_7d"] = int(user_row[2])
            totals["qr_links"] = QRLink.query.count()
            totals["payments"] = Payment.query.count()
            totals["paid_revenue"] = format_money_by_currency(paid_revenue_by_currency())
        elif page_is("revenue"):
            totals["paid_revenue"] = format_money_by_currency(paid_revenue_by_currency())

        if page_is("overview"):
            # Only the overview headline cards render these (the content page
            # lists projects without totals).
            paper_row = (
                db.session.query(
                    func.count(Paper.id),
                    flag_sum(Paper.is_public.is_(True)),
                    flag_sum(Paper.created_at >= last_30_days),
                )
                .filter(or_(Paper.status.is_(None), Paper.status != "deleted"))
                .one()
            )
            totals["papers"], totals["public_papers"] = int(paper_row[0]), int(paper_row[1])
            stats["new_papers_30d"] = int(paper_row[2])

        if page_is("overview", "storage"):
            model_row = (
                db.session.query(
                    func.count(Model3D.id),
                    flag_sum(
                        and_(
                            Model3D.processing_status.notin_(["queued", "processing", "failed"]),
                            or_(Model3D.access_expires_at.is_(None), Model3D.access_expires_at >= now),
                        )
                    ),
                    func.coalesce(func.sum(Model3D.file_size), 0),
                )
                .filter(live_model)
                .one()
            )
            totals["models"], totals["active_models"] = int(model_row[0]), int(model_row[1])
            stats["total_model_storage"] = int(model_row[2] or 0)

        def grouped_counts(column, id_column, default_key, *filters):
            counts = {}
            for value, count in db.session.query(column, func.count(id_column)).filter(*filters).group_by(column).all():
                key = value or default_key
                counts[key] = counts.get(key, 0) + count
            return counts

        processing_counts = (
            grouped_counts(Model3D.processing_status, Model3D.id, "ready", live_model)
            if page_is("overview", "models")
            else {}
        )
        payment_counts = (
            grouped_counts(Payment.status, Payment.id, "pending") if page_is("revenue") else {}
        )

        if page_is("access"):
            stats["qr_resolved_30d"] = QRLink.query.filter(QRLink.last_resolved_at >= last_30_days).count()
            stats["last_qr_resolved_at"] = db.session.query(func.max(QRLink.last_resolved_at)).scalar()
            stats["disabled_qr_count"] = QRLink.query.filter(QRLink.status != "active").count()
            # A model is "expired" only when it is not still queued/processing/failed
            # and not kept-alive as replacement_failed, and its access window has
            # lapsed (mirrors licensing.model_access_status, but in SQL).
            stats["expired_qr_count"] = (
                db.session.query(func.count(QRLink.id))
                .join(Model3D, QRLink.model_id == Model3D.id)
                .filter(
                    Model3D.processing_status.notin_(["queued", "processing", "failed", "replacement_failed"]),
                    Model3D.access_expires_at.isnot(None),
                    Model3D.access_expires_at < now,
                )
                .scalar()
            ) or 0

        near_limit_models = (
            Model3D.query.filter(
                live_model,
                Model3D.file_size.isnot(None),
                Model3D.storage_limit_bytes.isnot(None),
                Model3D.file_size >= Model3D.storage_limit_bytes * 0.8,
            )
            .order_by(Model3D.file_size.desc())
            .limit(10)
            .all()
            if page_is("overview")
            else []
        )
        largest_models = (
            Model3D.query.filter(live_model, Model3D.file_size.isnot(None))
            .order_by(Model3D.file_size.desc())
            .limit(5)
            .all()
            if page_is("overview")
            else []
        )
        top_uploaders = (
            db.session.query(User, func.count(Model3D.id).label("model_count"))
            .join(Model3D, Model3D.user_id == User.id)
            .filter(live_model)
            .group_by(User.id)
            .order_by(func.count(Model3D.id).desc(), User.id.asc())
            .limit(5)
            .all()
            if page_is("overview")
            else []
        )
        expiring_models = (
            Model3D.query.filter(
                live_model,
                Model3D.access_expires_at.isnot(None),
                Model3D.access_expires_at >= now,
                Model3D.access_expires_at <= now + timedelta(days=30),
            )
            .order_by(Model3D.access_expires_at.asc())
            .limit(10)
            .all()
            if page_is("overview")
            else []
        )
        average_conversion_seconds = None
        failed_format_counts: dict[str, int] = {}
        if admin_page == "models":
            # Recent window only: averaging every job ever loaded the whole table.
            conversion_job_types = ("model_upload", "model_replace")
            completed_jobs = (
                ConversionJob.query.filter(
                    ConversionJob.status == "completed",
                    ConversionJob.job_type.in_(conversion_job_types),
                    ConversionJob.started_at.isnot(None),
                    ConversionJob.finished_at.isnot(None),
                )
                .order_by(ConversionJob.finished_at.desc())
                .limit(200)
                .all()
            )
            conversion_durations = [
                (job.finished_at - job.started_at).total_seconds()
                for job in completed_jobs
                if job.finished_at and job.started_at and job.finished_at >= job.started_at
            ]
            average_conversion_seconds = int(sum(conversion_durations) / len(conversion_durations)) if conversion_durations else None
            # Count models (not jobs) whose conversion currently failed.
            for source_format, count in (
                db.session.query(Model3D.source_format, func.count(Model3D.id))
                .filter(live_model, Model3D.processing_status.in_(("failed", "replacement_failed")))
                .group_by(Model3D.source_format)
                .all()
            ):
                failed_format_counts[source_format or "unknown"] = count
            near_limit_models = (
                Model3D.query.filter(
                    live_model,
                    Model3D.file_size.isnot(None),
                    Model3D.storage_limit_bytes.isnot(None),
                    Model3D.file_size >= Model3D.storage_limit_bytes * 0.8,
                )
                .order_by(Model3D.file_size.desc())
                .limit(10)
                .all()
            )
        stats["average_conversion_seconds"] = average_conversion_seconds
        monthly_revenue = []
        monthly_revenue_currency = None
        payment_providers = []
        if admin_page == "revenue":
            # Real providers in use (manual, paytr, lemonsqueezy, development...),
            # plus the selected one so a stale ?provider= link still shows.
            payment_providers = sorted(
                {row[0] for row in db.session.query(Payment.provider).distinct() if row[0]}
                | ({pay_provider_filter} - {"all"})
            )
            month_starts = last_n_month_starts(now, 12)
            window_end = (month_starts[-1].replace(day=28) + timedelta(days=4)).replace(day=1)
            paid_year, paid_month = extract("year", Payment.paid_at), extract("month", Payment.paid_at)
            # One grouped query for the whole year instead of one per month.
            month_totals: dict[tuple[int, int], dict[str, int]] = {}
            for currency, year, month, amount in (
                db.session.query(
                    Payment.currency, paid_year, paid_month, func.coalesce(func.sum(Payment.amount_kurus), 0)
                )
                .filter(Payment.status == "paid", Payment.paid_at >= month_starts[0], Payment.paid_at < window_end)
                .group_by(Payment.currency, paid_year, paid_month)
                .all()
            ):
                key = (currency or current_app.config.get("PAYMENT_CURRENCY") or "USD").upper()
                bucket = month_totals.setdefault((int(year), int(month)), {})
                bucket[key] = bucket.get(key, 0) + int(amount or 0)
            for month_seed in month_starts:
                by_currency = month_totals.get((month_seed.year, month_seed.month), {})
                monthly_revenue.append({
                    "label": month_label(month_seed),
                    "by_currency": by_currency,
                    "summary": format_money_by_currency(by_currency),
                })
            # Bars are drawn in one currency: the one that earned the most over
            # the year (amounts in different currencies are never added), so a
            # TRY-only year is not an empty USD chart.
            year_totals: dict[str, int] = {}
            for m in monthly_revenue:
                for currency, amount in m["by_currency"].items():
                    year_totals[currency] = year_totals.get(currency, 0) + amount
            monthly_revenue_currency = (
                max(year_totals, key=year_totals.get)
                if year_totals and any(year_totals.values())
                else (current_app.config.get("PAYMENT_CURRENCY") or "USD").upper()
            )
            for m in monthly_revenue:
                m["amount"] = m["by_currency"].get(monthly_revenue_currency, 0)
            _max_month = max((m["amount"] for m in monthly_revenue), default=0) or 1
            for m in monthly_revenue:
                # Bar height in px, scaled to the busiest month; empty months stay flat.
                m["bar_px"] = 8 + int(132 * m["amount"] / _max_month) if m["amount"] else 2
        storage_by_user = []
        if admin_page == "storage":
            storage_rows = (
                db.session.query(
                    Model3D.user_id,
                    func.coalesce(func.sum(Model3D.file_size), 0),
                    func.count(Model3D.id),
                )
                .filter(live_model)
                .group_by(Model3D.user_id)
                .order_by(func.coalesce(func.sum(Model3D.file_size), 0).desc())
                .limit(10)
                .all()
            )
            storage_user_ids = [r[0] for r in storage_rows]
            storage_users_map = {u.id: u for u in User.query.filter(User.id.in_(storage_user_ids)).all()} if storage_user_ids else {}
            storage_by_user = [
                {"user": storage_users_map.get(user_id), "user_id": user_id, "size": total_size or 0, "models": model_count}
                for user_id, total_size, model_count in storage_rows
            ]
        # Filesystem scanning (os.walk over four folders) and orphan detection
        # are expensive, so only run them on the pages that actually display the
        # results: "overview" needs the leftover count for critical
        # alerts, and "storage" renders the full breakdown. Other pages get
        # cheap defaults.
        leftover_models = []
        storage_breakdown = {
            "uploads": {"size": 0, "files": 0},
            "models": {"size": 0, "files": 0},
            "pdfs": {"size": 0, "files": 0},
            "qr": {"size": 0, "files": 0},
        }
        scan_cache_key = app.config["CONVERTED_FOLDER"]
        cached_scan = _ADMIN_FILE_SCAN_CACHE.get(scan_cache_key)
        if (
            admin_page == "overview"
            and cached_scan is not None
            and time.monotonic() - cached_scan[0] < ADMIN_FILE_SCAN_CACHE_SECONDS
        ):
            # The landing page must not walk the whole volume on every load;
            # the Storage page always rescans (and refreshes this cache).
            leftover_models, storage_breakdown = cached_scan[1], cached_scan[2]
        elif admin_page in {"overview", "storage"}:
            qr_size, qr_files = scan_folder_size(app.config["QR_FOLDER"])
            pdf_size, pdf_files = scan_folder_size(app.config["PDF_FOLDER"])
            converted_size, converted_files = scan_folder_size(app.config["CONVERTED_FOLDER"])
            upload_size, upload_files = scan_folder_size(app.config["UPLOAD_FOLDER"])
            leftover_models = find_leftover_models(app)
            storage_breakdown = {
                "uploads": {"size": upload_size, "files": upload_files},
                "models": {"size": converted_size, "files": converted_files},
                "pdfs": {"size": pdf_size, "files": pdf_files},
                "qr": {"size": qr_size, "files": qr_files},
            }
            _ADMIN_FILE_SCAN_CACHE[scan_cache_key] = (time.monotonic(), leftover_models, storage_breakdown)
        security_events = {}
        if admin_page == "security":
            # One grouped query for the last 30 days; the admin_* family is a
            # LIKE pattern, so it keeps its own count (changes only: page views
            # and downloads are logged as admin_* too).
            security_since = now - timedelta(days=30)
            security_event_names = {
                "failed_logins": "user_login_failed",
                "rate_limit_hits": "rate_limit_exceeded",
                "webhook_signature_failures": "payment_webhook_signature_invalid",
                "account_deleted": "account_deleted",
                "email_changed": "email_changed",
                "password_changed": "password_changed",
            }
            grouped = dict(
                db.session.query(AuditLog.event_type, func.count(AuditLog.id))
                .filter(
                    AuditLog.timestamp >= security_since,
                    AuditLog.event_type.in_(list(security_event_names.values())),
                )
                .group_by(AuditLog.event_type)
                .all()
            )
            security_events = {key: grouped.get(event, 0) for key, event in security_event_names.items()}
            security_events["admin_actions"] = AuditLog.query.filter(
                AuditLog.timestamp >= security_since,
                AuditLog.event_type.like("admin_%"),
                AuditLog.event_type.notlike("%_viewed"),
                AuditLog.event_type != "admin_backup_downloaded",
            ).count()
        mirror_failed_count = (
            Model3D.query.filter(Model3D.r2_mirror_failed_at.isnot(None), live_model).count()
            if page_is("storage", "overview")
            else 0
        )
        mirror_failed_models = (
            Model3D.query.filter(Model3D.r2_mirror_failed_at.isnot(None), live_model)
            .order_by(Model3D.r2_mirror_failed_at.desc())
            .limit(20)
            .all()
            if admin_page == "storage"
            else []
        )
        # statvfs is cheap, but only the storage page and the alert lists use it.
        storage_disk = storage_disk_status(app) if page_is("overview", "storage") else None
        storage_extra = {"backups": 0, "medical_staging": 0}
        if admin_page == "storage":
            storage_extra = {
                "backups": scan_folder_size(backup_folder(app))[0],
                "medical_staging": scan_folder_size(app.config["MEDICAL_STAGING_FOLDER"])[0],
            }
        critical_alerts = []
        if page_is("overview"):
            if storage_disk and storage_disk["low"]:
                critical_alerts.append({
                    "text": f"Storage volume is nearly full ({format_file_size(storage_disk['free'])} free)",
                    "url": url_for("admin_dashboard", admin_page="storage"),
                })
            if totals["failed_jobs"]:
                critical_alerts.append({
                    "text": f"{totals['failed_jobs']} failed conversion {'job' if totals['failed_jobs'] == 1 else 'jobs'}",
                    "url": url_for("admin_dashboard", admin_page="jobs", job_status="failed"),
                })
            if near_limit_models:
                critical_alerts.append({
                    "text": f"{len(near_limit_models)} {'model' if len(near_limit_models) == 1 else 'models'} near storage limit",
                    "url": url_for("admin_dashboard", admin_page="models"),
                })
            leftover_files = sum(item["files"] for item in leftover_models)
            if leftover_files:
                critical_alerts.append({
                    "text": f"{leftover_files} orphan {'file' if leftover_files == 1 else 'files'} detected",
                    "url": url_for("admin_dashboard", admin_page="storage"),
                })
            if mirror_failed_count:
                critical_alerts.append({
                    "text": f"{mirror_failed_count} {'model' if mirror_failed_count == 1 else 'models'} failed to mirror to R2",
                    "url": url_for("admin_dashboard", admin_page="storage"),
                })
        # Daily archives are made by the worker (run_scheduled_backups).
        backups = list_backup_archives(app) if admin_page == "backups" else []
        backup_requested = pending_backup_request() if admin_page == "backups" else None
        backup_skipped = latest_backup_skip() if admin_page == "backups" else None
        backup_failed = latest_backup_failure() if admin_page == "backups" else None
        backup_keep = int(app.config.get("BACKUP_RETENTION_COUNT") or 14)
        backup_interval_days = max(1, int(app.config.get("BACKUP_INTERVAL_DAYS") or 7))
        backup_local_keep = min(backup_local_retention(app), backup_keep)
        backup_offsite = bool(r2_mirror_enabled()) if admin_page == "backups" else False
        backup_age_hours = (
            int((datetime.now(UTC) - backups[0]["created_at"]).total_seconds() // 3600) if backups else None
        )
        if admin_page == "blog":
            # Self-heal on every visit (cheap, idempotent).
            seed_builtin_blog_posts(app)
        blog_posts = (
            BlogPost.query.options(defer(BlogPost.body)).order_by(BlogPost.created_at.desc()).all()
            if admin_page == "blog"
            else []
        )
        editing_post = None
        blog_form = None
        blog_form_open = False
        if admin_page == "blog":
            stashed = getattr(g, "blog_form", None)  # set by create/update on a validation error
            edit_id = str(getattr(g, "blog_edit_id", None) or request.args.get("edit") or "").strip()
            if edit_id:
                editing_post = db.session.get(BlogPost, int(edit_id)) if edit_id.isdigit() else None
                if editing_post is None:
                    flash("Post not found.", "warning")
                    return redirect(url_for("admin_dashboard", admin_page="blog"))
            source = stashed or (
                {
                    "title": editing_post.title,
                    "description": editing_post.description,
                    "tags": editing_post.tags,
                    "persona": editing_post.persona,
                    "author": editing_post.author,
                    "read_minutes": editing_post.read_minutes,
                    "body": editing_post.body,
                    "is_published": editing_post.is_published,
                }
                if editing_post
                else {"is_published": True}
            )
            blog_form = {
                "title": source.get("title") or "",
                "description": source.get("description") or "",
                "tags": source.get("tags") or "",
                "persona": source.get("persona") or "",
                "author": source.get("author") or "AcademicAR Team",
                "read_minutes": source.get("read_minutes") or "",
                "body": source.get("body") or "",
                "is_published": bool(source.get("is_published")),
            }
            blog_form_open = bool(editing_post or stashed)
        institutions_rows = []
        institutions_pagination = None
        institution_member_counts = {}
        institution_usage_map = {}
        if admin_page == "institutions":
            institutions_pagination = Institution.query.order_by(Institution.created_at.desc()).paginate(
                page=page, per_page=ADMIN_PER_PAGE, error_out=False
            )
            institutions_rows = institutions_pagination.items
            institution_ids = [inst.id for inst in institutions_rows]
            if institution_ids:
                institution_member_counts = dict(
                    db.session.query(InstitutionMember.institution_id, func.count(InstitutionMember.id))
                    .filter(InstitutionMember.institution_id.in_(institution_ids))
                    .group_by(InstitutionMember.institution_id)
                    .all()
                )
                usage_rows = (
                    db.session.query(
                        Model3D.institution_id,
                        func.count(Model3D.id),
                        func.coalesce(func.sum(Model3D.file_size), 0),
                    )
                    .join(Paper, Model3D.paper_id == Paper.id)
                    .filter(
                        Model3D.institution_id.in_(institution_ids),
                        Model3D.license_type == "institutional",
                        or_(Paper.status.is_(None), Paper.status != "deleted"),
                    )
                    .group_by(Model3D.institution_id)
                    .all()
                )
                scene_ar_bytes = institution_scene_ar_bytes(institution_ids)
                institution_usage_map = {
                    row[0]: {"models": int(row[1] or 0), "bytes": int(row[2] or 0) + scene_ar_bytes.get(row[0], 0)}
                    for row in usage_rows
                }
        inquiries_pagination = (
            AuditLog.query.filter_by(event_type="institution_inquiry_submitted")
            .order_by(AuditLog.timestamp.desc())
            .paginate(page=page, per_page=ADMIN_PER_PAGE, error_out=False)
            if admin_page == "inquiries"
            else None
        )
        audit_event_types = audit_event_type_options() if admin_page == "logs" else []
        audit_rows = audit_row_views(audit_logs) if admin_page == "logs" else []
        audit_export_args = {k: v for k, v in request.args.items() if k != "page"}
        system_health = _admin_system_health() if admin_page == "system" else {}
        ar_doctor_job = (
            ConversionJob.query.filter_by(job_type="ar_doctor").order_by(ConversionJob.created_at.desc()).first()
            if admin_page == "system"
            else None
        )
        analytics = analytics_snapshot(days=30, include_trend=False) if admin_page == "analytics" else None
        funnel = funnel_snapshot(days=30) if admin_page == "analytics" else None
        traffic = (
            traffic_snapshot(days=request.args.get("days", type=int) or 30) if admin_page == "traffic" else None
        )
        talk_use = talk_use_snapshot(request.args.get("days", type=int) or 30) if admin_page == "presentations" else None
        pricing_rows = []
        coupons = []
        if admin_page == "pricing":
            # Self-heal only when a default plan row is missing or still needs
            # the features backfill; otherwise skip the seed commit + cache refresh.
            plan_order = {"free": 0, "academic": 1, "extended_archive": 2, "institutional": 3}
            pricing_rows = LicensePlanConfig.query.all()
            if len(pricing_rows) < len(plan_order) or any(r.features is None for r in pricing_rows):
                seed_license_plans(app)
                pricing_rows = LicensePlanConfig.query.all()
            pricing_rows = sorted(pricing_rows, key=lambda r: plan_order.get(r.key, 99))
            coupons = Coupon.query.order_by(Coupon.created_at.desc()).all()
        return render_template(
            f"admin/{admin_page}.html",
            users=users,
            papers=papers,
            models=models,
            payments=payments,
            qr_links=qr_links,
            audit_logs=audit_logs,
            audit_event_types=audit_event_types,
            audit_rows=audit_rows,
            audit_export_args=audit_export_args,
            jobs=jobs,
            annotations=annotations,
            annotations_pagination=annotations_pagination,
            system_health=system_health,
            ar_doctor_job=ar_doctor_job,
            funnel=funnel,
            pricing_rows=pricing_rows,
            plan_features=PLAN_FEATURES,
            coupons=coupons,
            users_pagination=users_pagination,
            papers_pagination=papers_pagination,
            models_pagination=models_pagination,
            payments_pagination=payments_pagination,
            qr_pagination=qr_pagination,
            audit_pagination=audit_pagination,
            jobs_pagination=jobs_pagination,
            totals=totals,
            stats=stats,
            processing_counts=processing_counts,
            payment_counts=payment_counts,
            failed_format_counts=failed_format_counts,
            largest_models=largest_models,
            top_uploaders=top_uploaders,
            expiring_models=expiring_models,
            near_limit_models=near_limit_models,
            monthly_revenue=monthly_revenue,
            monthly_revenue_currency=monthly_revenue_currency,
            payment_providers=payment_providers,
            storage_by_user=storage_by_user,
            storage_breakdown=storage_breakdown,
            storage_disk=storage_disk,
            storage_extra=storage_extra,
            leftover_models=leftover_models,
            mirror_failed_count=mirror_failed_count,
            mirror_failed_models=mirror_failed_models,
            security_events=security_events,
            critical_alerts=[{**alert, "text": translate(alert["text"])} for alert in critical_alerts],
            backups=backups,
            backup_requested=backup_requested,
            backup_skipped=backup_skipped,
            backup_failed=backup_failed,
            backup_keep=backup_keep,
            backup_local_keep=backup_local_keep,
            backup_offsite=backup_offsite,
            backup_age_hours=backup_age_hours,
            backup_interval_days=backup_interval_days,
            blog_posts=blog_posts,
            editing_post=editing_post,
            blog_form=blog_form,
            blog_form_open=blog_form_open,
            institutions=institutions_rows,
            institutions_pagination=institutions_pagination,
            institution_member_counts=institution_member_counts,
            institution_usage_map=institution_usage_map,
            inquiries_pagination=inquiries_pagination,
            active_page=admin_page,
            analytics=analytics,
            traffic=traffic,
            talk_use=talk_use,
            filters={
                "user_q": user_query_text,
                "user_role": user_role_filter,
                "user_since": user_filters["user_since"],
                "model_status": model_status_filter,
                "model_q": model_query_text,
                "job_status": job_status_filter,
                "job_type": job_type_filter,
                "audit_event": audit_event_filter,
                "audit_q": audit_query_text,
                "annotation_q": annotation_query_text,
                "audit_user": audit_user_filter,
                "audit_from": (request.args.get("audit_from") or "").strip(),
                "audit_to": (request.args.get("audit_to") or "").strip(),
                "paper_q": paper_query_text,
                "paper_visibility": paper_visibility_filter,
                "paper_status": paper_status_filter,
                "pay_status": pay_status_filter,
                "provider": pay_provider_filter,
                "pay_q": pay_query_text,
                "qr_status": qr_status_filter,
                "qr_q": qr_query_text,
            },
        )

    @app.route("/admin/users/export.csv")
    @login_required
    def admin_users_export():
        require_admin()
        query = admin_users_query(admin_user_filters(request.args))
        rows = [
            {
                "id": u.id, "email": u.email, "username": u.username,
                "is_admin": u.is_admin, "deactivated_at": u.deactivated_at,
                "created_at": u.created_at,
            }
            for u in query.order_by(User.created_at.desc()).limit(ADMIN_CSV_EXPORT_ROW_LIMIT).all()
        ]
        if len(rows) >= ADMIN_CSV_EXPORT_ROW_LIMIT:
            flash(f"Export truncated to the first {ADMIN_CSV_EXPORT_ROW_LIMIT} matching rows.", "warning")
        return _csv_response(rows, ["id", "email", "username", "is_admin", "deactivated_at", "created_at"], "users.csv")

    @app.route("/admin/content/export.csv")
    @login_required
    def admin_content_export():
        require_admin()
        paper_query_text = (request.args.get("paper_q") or "").strip()
        paper_visibility_filter = (request.args.get("paper_visibility") or "all").strip().lower()
        paper_status_filter = (request.args.get("paper_status") or "all").strip().lower()
        query = Paper.query.options(selectinload(Paper.author))
        if paper_query_text:
            pattern = admin_like_pattern(paper_query_text)
            query = query.outerjoin(User, Paper.user_id == User.id).filter(
                or_(func.lower(Paper.title).like(pattern, escape="\\"), func.lower(Paper.slug).like(pattern, escape="\\"), func.lower(User.email).like(pattern, escape="\\"))
            )
        # Same filter as the Projects page (Paper.visibility: private /
        # unlisted "review link" / public), so the CSV matches the table.
        if paper_visibility_filter in PROJECT_VISIBILITIES:
            query = query.filter(Paper.visibility == paper_visibility_filter)
        if paper_status_filter == "active":
            query = query.filter(or_(Paper.status.is_(None), Paper.status != "deleted"))
        elif paper_status_filter == "deleted":
            query = query.filter(Paper.status == "deleted")
        rows = [
            {
                "id": p.id, "title": p.title, "slug": p.slug, "owner_email": (p.author.email if p.author else None),
                "visibility": project_visibility(p), "status": p.status, "field": p.field, "year": p.year,
                "created_at": p.created_at,
            }
            for p in query.order_by(Paper.created_at.desc()).limit(ADMIN_CSV_EXPORT_ROW_LIMIT).all()
        ]
        if len(rows) >= ADMIN_CSV_EXPORT_ROW_LIMIT:
            flash(f"Export truncated to the first {ADMIN_CSV_EXPORT_ROW_LIMIT} matching rows.", "warning")
        return _csv_response(rows, ["id", "title", "slug", "owner_email", "visibility", "status", "field", "year", "created_at"], "projects.csv")

    @app.route("/admin/revenue/export.csv")
    @login_required
    def admin_revenue_export():
        require_admin()
        pay_status_filter = (request.args.get("pay_status") or "all").strip().lower()
        pay_provider_filter = (request.args.get("provider") or "all").strip().lower()
        pay_query_text = (request.args.get("pay_q") or "").strip()
        query = Payment.query.options(selectinload(Payment.user), selectinload(Payment.institution))
        if pay_status_filter in {"pending", "paid", "failed", "refunded"}:
            query = query.filter(Payment.status == pay_status_filter)
        if pay_provider_filter != "all":
            query = query.filter(Payment.provider == pay_provider_filter)
        if pay_query_text:
            pattern = admin_like_pattern(pay_query_text)
            query = (
                query.outerjoin(User, Payment.user_id == User.id)
                .outerjoin(Institution, Payment.institution_id == Institution.id)
                .filter(
                    or_(
                        func.lower(Payment.invoice_number).like(pattern, escape="\\"),
                        func.lower(Payment.provider_reference).like(pattern, escape="\\"),
                        func.lower(User.email).like(pattern, escape="\\"),
                        func.lower(Institution.name).like(pattern, escape="\\"),
                    )
                )
            )
        rows = [
            {
                "id": p.id, "invoice_number": p.invoice_number, "user_email": (p.user.email if p.user else None),
                "institution": (p.institution.name if p.institution else None),
                "plan_key": p.plan_key, "model_id": p.model_id,
                "amount_major": p.amount_kurus / 100.0, "currency": p.currency,
                "discount_major": (p.discount_amount or 0) / 100.0, "coupon_code": p.coupon_code,
                "status": p.status,
                "provider": p.provider, "provider_reference": p.provider_reference,
                "created_at": p.created_at, "paid_at": p.paid_at,
            }
            for p in query.order_by(Payment.created_at.desc()).limit(ADMIN_CSV_EXPORT_ROW_LIMIT).all()
        ]
        if len(rows) >= ADMIN_CSV_EXPORT_ROW_LIMIT:
            flash(f"Export truncated to the first {ADMIN_CSV_EXPORT_ROW_LIMIT} matching rows.", "warning")
        return _csv_response(
            rows,
            ["id", "invoice_number", "user_email", "institution", "plan_key", "model_id", "amount_major", "currency",
             "discount_major", "coupon_code", "status", "provider", "provider_reference", "created_at", "paid_at"],
            "payments.csv",
        )

    @app.route("/admin/analytics/export.csv")
    @login_required
    def admin_analytics_export():
        require_admin()
        snapshot = analytics_snapshot(days=30, include_trend=False)
        rows = [{
            "period_days": snapshot["days"],
            "model_views": snapshot["views"],
            "unique_visitors": snapshot["unique_visitors"],
            "qr_scans": snapshot["qr_scans"],
            "review_visits": snapshot["review_visits"],
            "ar_starts": snapshot["ar_starts"],
            "projects_created": snapshot["projects_created"],
            "models_uploaded": snapshot["models_uploaded"],
            "active_creators": snapshot["active_creators"],
            "conversions_completed": snapshot["conversion_completed"],
            "conversions_failed": snapshot["conversion_failed"],
        }]
        return _csv_response(rows, list(rows[0]), "analytics_30_day_summary.csv")

    @app.route("/admin/logs/export.csv")
    @login_required
    def admin_logs_export():
        require_admin()
        fetched = (
            audit_filtered_query().order_by(AuditLog.timestamp.desc()).limit(ADMIN_CSV_EXPORT_ROW_LIMIT + 1).all()
        )
        if len(fetched) > ADMIN_CSV_EXPORT_ROW_LIMIT:
            fetched = fetched[:ADMIN_CSV_EXPORT_ROW_LIMIT]
            flash(f"Export truncated to the first {ADMIN_CSV_EXPORT_ROW_LIMIT} matching rows.", "warning")
        # Same masking as the page; the stored rows are unchanged.
        rows = [
            {
                "id": a.id, "event_type": a.event_type, "user_id": a.user_id, "resource_id": a.resource_id,
                "ip_address": mask_ip(a.ip_address), "timestamp": a.timestamp,
                "details": json.dumps(mask_audit_details(a.event_type, a.details), default=str, sort_keys=True)
                if a.details else "",
            }
            for a in fetched
        ]
        return _csv_response(
            rows, ["id", "event_type", "user_id", "resource_id", "ip_address", "timestamp", "details"], "audit_log.csv"
        )

    @app.route("/admin/users/<int:user_id>")
    @login_required
    def admin_user_detail(user_id):
        require_admin()
        user = db.session.get(User, user_id)
        if not user:
            abort(404)
        # log_audit commits, which expires every loaded object: record the view
        # before the queries so the template does not re-fetch each row lazily.
        log_audit("admin_user_detail_viewed", user_id=current_user.id, resource_id=str(user.id))
        papers = active_paper_query().options(selectinload(Paper.models)).filter_by(user_id=user.id).order_by(Paper.created_at.desc()).all()
        # Same live-project scope as the Projects list, so the counters agree.
        models = (
            Model3D.query.join(Paper, Model3D.paper_id == Paper.id)
            .options(selectinload(Model3D.paper))
            .filter(Model3D.user_id == user.id, or_(Paper.status.is_(None), Paper.status != "deleted"))
            .order_by(Model3D.created_at.desc())
            .all()
        )
        payments = Payment.query.filter_by(user_id=user.id).order_by(Payment.created_at.desc()).limit(100).all()
        # The user's own events plus admin actions taken on this account (those
        # are logged under the acting admin, with the target in resource_id).
        audit_events = (
            AuditLog.query.filter(
                or_(
                    AuditLog.user_id == user.id,
                    and_(
                        AuditLog.event_type.like("admin_user_%"),
                        AuditLog.event_type.notlike("%_viewed"),
                        AuditLog.resource_id == str(user.id),
                    ),
                )
            )
            .order_by(AuditLog.timestamp.desc())
            .limit(50)
            .all()
        )
        # Never add amounts in different currencies together.
        total_spent = format_money_by_currency(paid_revenue_by_currency(Payment.user_id == user.id))
        return render_template(
            "admin/user_detail.html",
            user=user,
            papers=papers,
            models=models,
            payments=payments,
            audit_events=audit_events,
            total_spent=total_spent,
            active_page="users",
        )

    @app.route("/admin/users/<int:user_id>/dashboard")
    @login_required
    def admin_user_dashboard(user_id):
        require_admin()
        user = db.session.get(User, user_id)
        if not user:
            abort(404)
        # Audit first: its commit would expire the rows loaded below (N+1 refetch).
        log_audit("admin_user_dashboard_viewed", user_id=current_user.id, resource_id=str(user.id))
        papers = active_paper_query().options(selectinload(Paper.models)).filter_by(user_id=user.id).order_by(Paper.created_at.desc()).all()
        latest_models = (
            Model3D.query.join(Paper).options(selectinload(Model3D.paper))
            .filter(Model3D.user_id == user.id, Paper.deleted_at.is_(None))
            .order_by(Model3D.created_at.desc()).limit(6).all()
        )
        return render_template(
            "dashboard.html",
            papers=papers,
            latest_models=latest_models,
            admin_view=True,
            viewed_user=user,
        )

    def _institution_or_404(institution_id):
        institution = db.session.get(Institution, institution_id)
        if institution is None:
            abort(404)
        return institution

    def _normalize_institution_domains(raw: str) -> str | None:
        """Lowercase, strip whitespace and leading '@', dedupe, keep order."""
        seen = []
        for piece in (raw or "").split(","):
            domain = piece.strip().lower().lstrip("@")
            if domain and domain not in seen:
                seen.append(domain)
        return ", ".join(seen) or None

    def _parse_institution_date(raw, end_of_day=False):
        raw = (raw or "").strip()
        if not raw:
            return None
        for fmt in ("%Y-%m-%dT%H:%M", "%Y-%m-%d %H:%M"):
            try:
                return datetime.strptime(raw, fmt)
            except ValueError:
                continue
        try:
            day = datetime.strptime(raw, "%Y-%m-%d")
        except ValueError:
            raise ValueError(raw) from None
        # A contract that "ends on" a date covers that whole day.
        return day.replace(hour=23, minute=59, second=59) if end_of_day else day

    def _institution_form_values():
        """Parse and validate the shared create/update institution form.
        Returns (values, error_message)."""
        name = (request.form.get("name") or "").strip()[:200]
        if not name:
            return None, "Institution name is required."
        try:
            starts_at = _parse_institution_date(request.form.get("contract_starts_at"))
            ends_at = _parse_institution_date(request.form.get("contract_ends_at"), end_of_day=True)
        except ValueError:
            return None, "Contract dates must be valid (YYYY-MM-DD)."
        if starts_at and ends_at and ends_at < starts_at:
            return None, "Contract end cannot be before its start."
        price_raw = (request.form.get("annual_price") or "").strip()
        annual_price_cents = None
        if price_raw:
            annual_price_major = parse_finite_number(price_raw)
            if annual_price_major is None:
                return None, "Annual price must be a number."
            if annual_price_major < 0:
                return None, "Annual price cannot be negative."
            if annual_price_major > MAX_INSTITUTION_AMOUNT:
                return None, f"Annual price cannot exceed {MAX_INSTITUTION_AMOUNT:,}."
            annual_price_cents = int(round(annual_price_major * 100))
        currency = normalize_currency_code(request.form.get("currency"), "TRY")
        if currency is None:
            return None, "Currency must be a 3-letter code (e.g. TRY)."
        quota_models_raw = (request.form.get("quota_model_count") or "").strip()
        quota_model_count = None
        if quota_models_raw:
            if not (quota_models_raw.isascii() and quota_models_raw.isdigit()):
                return None, "Model quota must be a whole number."
            quota_model_count = int(quota_models_raw)
            if quota_model_count > MAX_INSTITUTION_MODEL_QUOTA:
                return None, f"Model quota cannot exceed {MAX_INSTITUTION_MODEL_QUOTA:,}."
        quota_storage_raw = (request.form.get("quota_storage_mb") or "").strip()
        quota_storage_bytes = None
        if quota_storage_raw:
            quota_storage_mb = parse_finite_number(quota_storage_raw)
            if quota_storage_mb is None:
                return None, "Storage quota must be a number of MB."
            if quota_storage_mb < 0:
                return None, "Storage quota cannot be negative."
            if quota_storage_mb > MAX_INSTITUTION_STORAGE_MB:
                return None, f"Storage quota cannot exceed {MAX_INSTITUTION_STORAGE_MB:,} MB."
            quota_storage_bytes = int(quota_storage_mb * 1024 * 1024)
        return {
            "name": name,
            "email_domains": _normalize_institution_domains(request.form.get("email_domains") or ""),
            "contract_starts_at": starts_at,
            "contract_ends_at": ends_at,
            "annual_price_cents": annual_price_cents,
            "currency": currency,
            "quota_model_count": quota_model_count,
            "quota_storage_bytes": quota_storage_bytes,
            "notes": (request.form.get("notes") or "").strip()[:5000] or None,
            "public_description": (request.form.get("public_description") or "").strip()[:1000] or None,
        }, None

    @app.route("/admin/institutions/<int:institution_id>")
    @login_required
    def admin_institution_detail(institution_id):
        require_admin()
        institution = _institution_or_404(institution_id)
        # log_audit commits, which expires every loaded object: record the view
        # before the queries so the template does not re-fetch each row lazily.
        log_audit("admin_institution_detail_viewed", user_id=current_user.id, resource_id=str(institution.id))
        members = (
            InstitutionMember.query.options(selectinload(InstitutionMember.user))
            .filter_by(institution_id=institution.id)
            .order_by(InstitutionMember.joined_at.asc())
            .all()
        )
        invites = (
            InstitutionInvite.query.filter_by(institution_id=institution.id)
            .order_by(InstitutionInvite.created_at.desc())
            .all()
        )
        payments = (
            Payment.query.filter_by(institution_id=institution.id)
            .order_by(Payment.created_at.desc())
            .all()
        )
        model_count, bytes_used = institution_usage(institution.id)
        page = max(request.args.get("page", type=int) or 1, 1)
        # Same rows the Usage metric counts (institutional license, live project).
        funded_models_pagination = (
            _funded_models_query(institution.id)
            .options(selectinload(Model3D.paper))
            .order_by(Model3D.created_at.desc())
            .paginate(page=page, per_page=ADMIN_PER_PAGE, error_out=False)
        )
        return render_template(
            "admin/institution_detail.html",
            institution=institution,
            members=members,
            invites=invites,
            payments=payments,
            usage_models=model_count,
            usage_bytes=bytes_used,
            funded_models_pagination=funded_models_pagination,
            active_page="institutions",
        )

    @app.route("/admin/institutions/create", methods=["POST"])
    @login_required
    def admin_institution_create():
        require_admin()
        values, error = _institution_form_values()
        if error:
            flash(error, "danger")
            # Keep what the admin typed: the list page refills the form.
            session["institution_form_draft"] = {k: v for k, v in request.form.items() if k != "csrf_token"}
            return redirect(url_for("admin_dashboard", admin_page="institutions") + "#create")
        existing = Institution.query.filter(func.lower(Institution.name) == values["name"].lower()).first()
        if existing is not None:
            session["institution_form_draft"] = {k: v for k, v in request.form.items() if k != "csrf_token"}
            flash("An institution with that name already exists.", "danger")
            return redirect(url_for("admin_dashboard", admin_page="institutions"))
        institution = Institution(slug=make_institution_slug(values["name"]), **values)
        db.session.add(institution)
        try:
            db.session.commit()
        except SQLAlchemyError:
            db.session.rollback()
            flash("Could not create the institution. Please try again.", "danger")
            return redirect(url_for("admin_dashboard", admin_page="institutions"))
        log_audit(
            "institution_created",
            user_id=current_user.id,
            resource_id=str(institution.id),
            details={"name": institution.name},
        )
        flash("Institution created.", "success")
        return redirect(url_for("admin_institution_detail", institution_id=institution.id))

    @app.route("/admin/institutions/<int:institution_id>/update", methods=["POST"])
    @login_required
    def admin_institution_update(institution_id):
        require_admin()
        institution = _institution_or_404(institution_id)
        values, error = _institution_form_values()
        if error:
            flash(error, "danger")
            return redirect(url_for("admin_institution_detail", institution_id=institution.id))
        duplicate = Institution.query.filter(
            func.lower(Institution.name) == values["name"].lower(), Institution.id != institution.id
        ).first()
        if duplicate is not None:
            flash("An institution with that name already exists.", "danger")
            return redirect(url_for("admin_institution_detail", institution_id=institution.id))
        previous_end = institution.contract_ends_at
        new_end = values.pop("contract_ends_at")
        if previous_end and new_end and previous_end.date() == new_end.date():
            # Same calendar day (e.g. a row stored at 00:00 before end dates
            # became inclusive): not a renewal, keep the stored value.
            new_end = previous_end
        mib = 1024 * 1024
        if (
            institution.quota_storage_bytes is not None
            and values["quota_storage_bytes"] is not None
            and round(institution.quota_storage_bytes / mib, 2) == round(values["quota_storage_bytes"] / mib, 2)
        ):
            # The form shows the quota in MB with two decimals; an unchanged
            # field must not shift a byte-exact contract quota.
            values["quota_storage_bytes"] = institution.quota_storage_bytes
        for field, value in values.items():
            setattr(institution, field, value)
        if not institution.slug:
            # Self-heal rows created before the showcase slug existed.
            institution.slug = make_institution_slug(institution.name)
        models_updated = 0
        if new_end != previous_end:
            # Contract end drives every funded model's access window; the bulk
            # update must never be forgotten, so it lives in the same helper.
            models_updated = renew_institution_contract(institution, new_end)
        try:
            db.session.commit()
        except SQLAlchemyError:
            db.session.rollback()
            flash("Could not update the institution. Please try again.", "danger")
            return redirect(url_for("admin_institution_detail", institution_id=institution.id))
        log_audit(
            "institution_updated",
            user_id=current_user.id,
            resource_id=str(institution.id),
            details={
                "old_contract_ends_at": previous_end.isoformat() if previous_end else None,
                "new_contract_ends_at": new_end.isoformat() if new_end else None,
                "models_updated": models_updated,
            },
        )
        if new_end != previous_end:
            flash(f"Institution updated. Access window refreshed on {models_updated} model(s).", "success")
        else:
            flash("Institution updated.", "success")
            if institution.status == "suspended":
                flash(
                    "The contract end date is unchanged, so funded models were not restored. "
                    "Reactivate the institution to restore access.",
                    "info",
                )
        if new_end is not None and (new_end if new_end.tzinfo else new_end.replace(tzinfo=UTC)) < datetime.now(UTC):
            flash("Contract end is in the past: funded models are offline.", "warning")
        return redirect(url_for("admin_institution_detail", institution_id=institution.id))

    @app.route("/admin/institutions/<int:institution_id>/status", methods=["POST"])
    @login_required
    def admin_institution_status(institution_id):
        require_admin()
        institution = _institution_or_404(institution_id)
        new_status = (request.form.get("status") or "").strip().lower()
        if new_status not in {"active", "suspended"}:
            flash("Invalid institution status.", "danger")
            return redirect(url_for("admin_institution_detail", institution_id=institution.id))
        previous = institution.status
        institution.status = new_status
        restored = None
        if new_status == "active" and previous != "active" and institution.contract_is_current():
            # "End access now" expired the funded models while the contract end
            # stayed put; a current contract must bring them back on reactivate.
            restored = renew_institution_contract(institution, institution.contract_ends_at)
        db.session.commit()
        log_audit(
            "institution_status_changed",
            user_id=current_user.id,
            resource_id=str(institution.id),
            details={"from": previous, "to": new_status, "models_restored": restored},
        )
        if restored is not None:
            flash(f"Institution active. Access restored on {restored} model(s).", "success")
        else:
            flash(f"Institution {new_status}.", "success")
        return redirect(url_for("admin_institution_detail", institution_id=institution.id))

    @app.route("/admin/institutions/<int:institution_id>/end-access", methods=["POST"])
    @login_required
    def admin_institution_end_access(institution_id):
        require_admin()
        institution = _institution_or_404(institution_id)
        expired = end_institution_access_now(institution, datetime.now(UTC))
        # Without this the institution would still look active and fund new
        # member uploads right after its access was cut.
        was_active = institution.status == "active"
        institution.status = "suspended"
        db.session.commit()
        log_audit(
            "institution_access_ended",
            user_id=current_user.id,
            resource_id=str(institution.id),
            details={"models_expired": expired, "suspended": was_active},
        )
        flash(
            f"Access ended now on {expired} model(s) and the institution is suspended, so new uploads "
            "are not covered. To restore: reactivate the institution (or set a later contract end date).",
            "success",
        )
        return redirect(url_for("admin_institution_detail", institution_id=institution.id))

    @app.route("/admin/institutions/<int:institution_id>/admins", methods=["POST"])
    @login_required
    def admin_institution_admin_assign(institution_id):
        require_admin()
        institution = _institution_or_404(institution_id)
        email = (request.form.get("email") or "").strip().lower()
        user = User.query.filter(func.lower(User.email) == email).first() if email else None
        if user is None:
            flash("No account found with that email.", "danger")
            return redirect(url_for("admin_institution_detail", institution_id=institution.id))
        membership = InstitutionMember.query.filter_by(user_id=user.id).first()
        if membership is not None and membership.institution_id != institution.id:
            flash("That user already belongs to another institution.", "danger")
            return redirect(url_for("admin_institution_detail", institution_id=institution.id))
        if membership is None:
            membership = InstitutionMember(institution_id=institution.id, user_id=user.id, role="admin")
            db.session.add(membership)
        else:
            membership.role = "admin"
        db.session.commit()
        log_audit(
            "institution_admin_assigned",
            user_id=current_user.id,
            resource_id=str(institution.id),
            details={"member_user_id": user.id},
        )
        flash(f"{user.email} is now an institution admin.", "success")
        if not institution.email_matches_domains(user.email):
            flash(
                f"Note: {user.email} is outside this institution's email domains "
                f"({', '.join(institution.domain_list())}). Check this is the right person.",
                "warning",
            )
        return redirect(url_for("admin_institution_detail", institution_id=institution.id))

    @app.route("/admin/institutions/<int:institution_id>/members/<int:member_id>/remove", methods=["POST"])
    @login_required
    def admin_institution_member_remove(institution_id, member_id):
        require_admin()
        institution = _institution_or_404(institution_id)
        member = InstitutionMember.query.filter_by(id=member_id, institution_id=institution.id).first()
        if member is None:
            abort(404)
        if member.role == "admin" and not InstitutionMember.query.filter(
            InstitutionMember.institution_id == institution.id,
            InstitutionMember.role == "admin",
            InstitutionMember.id != member.id,
        ).first():
            # Never leave an institution without anyone who can run its panel.
            flash("This is the last institution admin. Assign another admin before removing them.", "danger")
            return redirect(url_for("admin_institution_detail", institution_id=institution.id))
        removed_user_id = member.user_id
        db.session.delete(member)
        db.session.commit()
        log_audit(
            "institution_member_removed",
            user_id=current_user.id,
            resource_id=str(institution.id),
            details={"member_user_id": removed_user_id, "removed_by": "platform_admin"},
        )
        flash("Member removed from the institution.", "success")
        return redirect(url_for("admin_institution_detail", institution_id=institution.id))

    @app.route("/admin/institutions/<int:institution_id>/payments", methods=["POST"])
    @login_required
    def admin_institution_payment_create(institution_id):
        require_admin()
        institution = _institution_or_404(institution_id)
        amount_raw = (request.form.get("amount") or "").strip()
        amount_major = parse_finite_number(amount_raw)
        if amount_major is None:
            flash("Amount must be a number.", "danger")
            return redirect(url_for("admin_institution_detail", institution_id=institution.id))
        if amount_major <= 0:
            flash("Amount must be greater than zero.", "danger")
            return redirect(url_for("admin_institution_detail", institution_id=institution.id))
        if amount_major > MAX_INSTITUTION_AMOUNT:
            flash(f"Amount cannot exceed {MAX_INSTITUTION_AMOUNT:,}.", "danger")
            return redirect(url_for("admin_institution_detail", institution_id=institution.id))
        amount_minor = int(round(amount_major * 100))
        currency = normalize_currency_code(request.form.get("currency"), institution.currency or "TRY")
        if currency is None:
            flash("Currency must be a 3-letter code (e.g. TRY).", "danger")
            return redirect(url_for("admin_institution_detail", institution_id=institution.id))
        status_value = (request.form.get("status") or "pending").strip().lower()
        if status_value not in {"pending", "paid"}:
            flash("Institution payments can only be created as pending or paid.", "danger")
            return redirect(url_for("admin_institution_detail", institution_id=institution.id))
        payment = Payment(
            institution_id=institution.id,
            plan_key="institutional",
            amount_kurus=amount_minor,
            currency=currency,
            provider="manual",
            provider_reference=(request.form.get("reference") or "").strip()[:200] or None,
            status=status_value,
        )
        if status_value == "paid":
            payment.paid_at = datetime.now(UTC)
        db.session.add(payment)
        try:
            db.session.flush()
            if status_value == "paid":
                payment.invoice_number = build_invoice_number(payment.id)
            db.session.commit()
        except SQLAlchemyError:
            db.session.rollback()
            flash("Could not record the payment. Please try again.", "danger")
            return redirect(url_for("admin_institution_detail", institution_id=institution.id))
        log_audit(
            "institution_payment_created",
            user_id=current_user.id,
            resource_id=str(payment.id),
            details={"institution_id": institution.id, "status": status_value, "amount_kurus": amount_minor},
        )
        flash("Institution payment recorded.", "success")
        return redirect(url_for("admin_institution_detail", institution_id=institution.id))

    @app.route("/admin/institutions/<int:institution_id>/logo", methods=["POST"])
    @login_required
    def admin_institution_logo_update(institution_id):
        require_admin()
        institution = _institution_or_404(institution_id)
        redirect_target = redirect(url_for("admin_institution_detail", institution_id=institution.id))
        if request.form.get("remove") == "1":
            if institution.logo_path:
                old = os.path.join(app.config["INSTITUTION_LOGO_FOLDER"], os.path.basename(institution.logo_path))
                institution.logo_path = None
                db.session.commit()
                cleanup_file(old)
                log_audit("institution_logo_updated", user_id=current_user.id, resource_id=str(institution.id), details={"removed": True})
            flash("Logo removed.", "success")
            return redirect_target
        file = request.files.get("logo")
        if not file or not file.filename:
            flash("Choose a logo file first.", "danger")
            return redirect_target
        ext = os.path.splitext(file.filename)[1].lower().lstrip(".")
        if ext not in ALLOWED_INSTITUTION_LOGO_EXTENSIONS:
            flash("Unsupported logo type. Use PNG, JPG, or WEBP.", "danger")
            return redirect_target
        safe = secure_filename(file.filename) or f"logo.{ext}"
        filename = f"inst{institution.id}_{uuid.uuid4().hex[:10]}_{safe}"
        dest = os.path.join(app.config["INSTITUTION_LOGO_FOLDER"], filename)
        try:
            safe_save_file(file, dest)
        except StorageError:
            flash("Could not save the logo. Please try again.", "danger")
            return redirect_target
        try:
            if os.path.getsize(dest) > MAX_INSTITUTION_LOGO_BYTES:
                os.remove(dest)
                flash("Logo is too large (max 2 MB).", "danger")
                return redirect_target
        except OSError:
            pass
        # Check the bytes, not just the extension, before replacing a working
        # logo (a renamed text file broke the showcase and viewer attribution).
        from PIL import Image, UnidentifiedImageError
        try:
            with Image.open(dest) as img:
                img.verify()
        except (UnidentifiedImageError, OSError):
            cleanup_file(dest)
            flash("That file is not a valid PNG, JPG, or WEBP image. The current logo was kept.", "danger")
            return redirect_target
        old_path = institution.logo_path
        institution.logo_path = filename
        db.session.commit()
        mirror_file(dest, f"institution_logos/{filename}")
        if old_path:
            cleanup_file(os.path.join(app.config["INSTITUTION_LOGO_FOLDER"], os.path.basename(old_path)))
        log_audit("institution_logo_updated", user_id=current_user.id, resource_id=str(institution.id), details={"filename": filename})
        flash("Logo updated.", "success")
        return redirect_target

    @app.route("/admin/institutions/<int:institution_id>/members.csv")
    @login_required
    def admin_institution_members_csv(institution_id):
        require_admin()
        institution = _institution_or_404(institution_id)
        members = (
            InstitutionMember.query.options(selectinload(InstitutionMember.user))
            .filter_by(institution_id=institution.id)
            .order_by(InstitutionMember.joined_at.asc())
            .all()
        )
        rows = [
            {
                "email": m.user.email if m.user else "",
                "username": m.user.username if m.user else "",
                "role": m.role,
                "joined_at": m.joined_at,
            }
            for m in members
        ]
        return _csv_response(rows, ["email", "username", "role", "joined_at"], f"institution_{institution.id}_members.csv")

    @app.route("/admin/ar-doctor")
    @login_required
    def admin_ar_doctor():
        """The AR doctor report lives on the System health page."""
        require_admin()
        return redirect(url_for("admin_dashboard", admin_page="system", _anchor="ar-doctor"))

    @app.route("/admin/ar-doctor/run", methods=["POST"])
    @login_required
    def admin_ar_doctor_run():
        """Queue a live GLB->USDZ diagnostic for the worker (it runs Blender)."""
        require_admin()
        if ConversionJob.query.filter(
            ConversionJob.job_type == "ar_doctor", ConversionJob.status.in_(("pending", "processing"))
        ).first():
            flash("An AR doctor run is already queued.", "info")
            return redirect(url_for("admin_dashboard", admin_page="system", _anchor="ar-doctor"))
        model = (
            Model3D.query.filter(Model3D.processing_status == "ready")
            .order_by(Model3D.created_at.desc())
            .first()
        )
        if model is None:
            flash("The AR doctor needs at least one ready model to test a conversion on.", "warning")
            return redirect(url_for("admin_dashboard", admin_page="system", _anchor="ar-doctor"))
        enqueue_conversion_job(app, model=model, job_kwargs={"model_id": model.id}, job_type="ar_doctor")
        log_audit("admin_ar_doctor_run", user_id=current_user.id, resource_id=model.id)
        flash("AR doctor queued; the worker runs it shortly. Refresh this page for the report.", "success")
        return redirect(url_for("admin_dashboard", admin_page="system", _anchor="ar-doctor"))

    @app.route("/admin/backups/create", methods=["POST"])
    @login_required
    def admin_backup_create():
        require_admin()
        if app.config.get("TESTING") or app.config.get("DEV_INLINE_JOBS"):
            # Tests and explicit local dev build the archive inline.
            try:
                filename = create_backup_archive(app, created_by_user_id=current_user.id, reason="manual")
            except BackupSkippedLowDisk:
                flash("Backup skipped: not enough free disk space. Delete old backups or free space first.", "danger")
                return redirect(url_for("admin_dashboard", admin_page="backups"))
            prune_backup_archives(app)
            flash(f"Backup created: {filename}", "success")
            return redirect(url_for("admin_dashboard", admin_page="backups"))
        if pending_backup_request() is None:
            log_audit("admin_backup_requested", user_id=current_user.id)
        flash("Backup requested. The worker builds it in the background; refresh this page in a minute or two.", "success")
        return redirect(url_for("admin_dashboard", admin_page="backups"))

    @app.route("/admin/layer-metrics/backfill", methods=["POST"])
    @login_required
    def admin_layer_metrics_backfill():
        require_admin()
        busy = {
            row.model_id
            for row in ConversionJob.query.filter(
                ConversionJob.job_type == "layer_metrics",
                ConversionJob.status.in_(("pending", "processing")),
            )
        }
        candidates = [
            model
            for model in Model3D.query.filter(
                Model3D.processing_status == "ready", Model3D.layer_info.isnot(None),
                Model3D.paper.has(or_(Paper.status.is_(None), Paper.status != "deleted")),
            )
            if model_has_layers(model) and not model.layer_info.get("metrics") and model.id not in busy
        ]
        queued = 0
        for model in candidates:
            try:
                enqueue_conversion_job(
                    app,
                    model=model,
                    job_kwargs={"model_id": model.id, "glb_path": model.glb_path},
                    job_type="layer_metrics",
                )
                queued += 1
            except SQLAlchemyError:
                db.session.rollback()
                logger.exception("Could not enqueue layer measurements for model %s", model.id)
        log_audit("admin_layer_metrics_backfill", user_id=current_user.id, details={"queued": queued})
        flash(
            f"Queued layer measurements for {queued} model{'s' if queued != 1 else ''}."
            if queued
            else "No models need layer measurements.",
            "success" if queued else "info",
        )
        return redirect(url_for("admin_dashboard", admin_page="storage"))

    @app.route("/admin/backups/<filename>")
    @login_required
    def admin_backup_download(filename):
        require_admin()
        safe_name = os.path.basename(filename)
        # Archives only (not backup_index.json), and log only real downloads.
        if (
            safe_name != filename
            or not safe_name.endswith(".zip")
            or not os.path.isfile(os.path.join(backup_folder(app), safe_name))
        ):
            abort(404)
        log_audit("admin_backup_downloaded", user_id=current_user.id, resource_id=safe_name)
        return send_from_directory(backup_folder(app), safe_name, as_attachment=True)

    def delete_backup_archive(name: str) -> bool:
        """Delete one archive here and from the mirror; False when it is not one."""
        archive_path = os.path.join(backup_folder(app), os.path.basename(name))
        if os.path.basename(name) != name or not name.endswith(".zip") or not os.path.isfile(archive_path):
            return False
        try:
            os.remove(archive_path)
        except OSError:
            logger.warning("Could not delete backup %s", name, exc_info=True)
            return False
        _forget_backup_in_index(app, name)
        mirror_delete(f"admin_backups/{name}")
        return True

    @app.route("/admin/backups/<filename>/delete", methods=["POST"])
    @login_required
    def admin_backup_delete(filename):
        """Free volume space: delete one archive locally and from the mirror."""
        require_admin()
        safe_name = os.path.basename(filename)
        archive_path = os.path.join(backup_folder(app), safe_name)
        if safe_name != filename or not safe_name.endswith(".zip") or not os.path.isfile(archive_path):
            abort(404)
        if not delete_backup_archive(safe_name):
            flash("The backup could not be deleted. Please try again.", "danger")
            return redirect(url_for("admin_dashboard", admin_page="backups"))
        log_audit("admin_backup_deleted", user_id=current_user.id, resource_id=safe_name)
        flash(f"Backup deleted: {safe_name}", "success")
        return redirect(url_for("admin_dashboard", admin_page="backups"))

    @app.route("/admin/users/<int:user_id>/role", methods=["POST"])
    @login_required
    def admin_user_role_update(user_id):
        require_admin()
        user = db.session.get(User, user_id)
        if not user:
            abort(404)
        make_admin = request.form.get("is_admin") == "1"
        if user.id == current_user.id and not make_admin:
            flash("You cannot remove your own admin access.", "warning")
            return redirect(admin_return_url("users"))
        if not make_admin and user_is_configured_admin(user):
            # ADMIN_EMAILS re-promotes this account on its next request/login,
            # so a demotion here would silently not stick.
            flash(f"{user.email} is a configured admin (ADMIN_EMAILS); remove it there to revoke admin access.", "warning")
            return redirect(admin_return_url("users"))
        previous = user.is_admin
        if previous == make_admin:
            flash("Admin access is unchanged.", "info")
            return redirect(admin_return_url("users"))
        user.is_admin = make_admin
        try:
            db.session.commit()
        except SQLAlchemyError:
            db.session.rollback()
            flash("Could not update. Please try again.", "danger")
            return redirect(admin_return_url("users"))
        log_audit(
            "admin_user_role_changed",
            user_id=current_user.id,
            resource_id=str(user.id),
            details={"from": previous, "to": make_admin},
        )
        flash(f"Admin access updated for {user.email}.", "success")
        return redirect(admin_return_url("users"))

    @app.route("/admin/papers/<int:paper_id>/visibility", methods=["POST"])
    @login_required
    def admin_paper_visibility_update(paper_id):
        require_admin()
        paper = db.session.get(Paper, paper_id)
        if not paper:
            abort(404)
        previous = {"visibility": project_visibility(paper), "status": paper.status}
        # Accept legacy admin forms while v26 clients submit the explicit
        # three-state visibility value.
        visibility = (request.form.get("visibility") or (
            "public" if request.form.get("is_public") == "1" else "private"
        )).strip().lower()
        if visibility not in PROJECT_VISIBILITIES:
            flash("Invalid visibility value.", "danger")
            return redirect(admin_return_url("content"))
        new_status = (request.form.get("status") or "active").strip().lower()
        if new_status not in {"active", "deleted"}:
            flash("Invalid status value.", "danger")
            return redirect(admin_return_url("content"))
        if previous["status"] == "deleted" and new_status == "deleted":
            # A deleted project is always private; there is nothing to change.
            flash("Project is deleted and stays private. Restore it to change its visibility.", "info")
            return redirect(admin_return_url("content"))
        paper.visibility = visibility
        paper.is_public = visibility == "public"
        if visibility != previous["visibility"]:
            invalidate_paper_qr(paper)
        if visibility == "unlisted" and not paper.share_token:
            paper.share_token = new_project_share_token()
        paper.status = new_status
        if paper.status == "deleted":
            paper.is_public = False
            paper.visibility = "private"
            if previous["status"] != "deleted":
                paper.deleted_at = datetime.now(UTC)
                paper.deleted_by_user_id = current_user.id
        elif previous["status"] == "deleted":
            # Un-deleting through this form must clear the deletion stamp too
            # (dashboards and Insights filter on deleted_at), like Restore does.
            paper.deleted_at = None
            paper.deleted_by_user_id = None
        try:
            db.session.commit()
        except SQLAlchemyError:
            db.session.rollback()
            flash("Could not update. Please try again.", "danger")
            return redirect(admin_return_url("content"))
        log_audit(
            "admin_paper_visibility_changed",
            user_id=current_user.id,
            resource_id=str(paper.id),
            details={"from": previous, "to": {"visibility": project_visibility(paper), "status": paper.status}},
        )
        flash(f"Project updated: {paper.title}.", "success")
        return redirect(admin_return_url("content"))

    @app.route("/admin/papers/<int:paper_id>/restore", methods=["POST"])
    @login_required
    def admin_paper_restore(paper_id):
        require_admin()
        paper = db.session.get(Paper, paper_id)
        if not paper:
            abort(404)
        previous = {"status": paper.status, "deleted_at": paper.deleted_at.isoformat() if paper.deleted_at else None}
        paper.status = "active"
        paper.deleted_at = None
        paper.deleted_by_user_id = None
        # A delete (by the admin or the owner) forces the project private;
        # bring back the visibility it had right before that delete.
        last_event = (
            AuditLog.query.filter(
                AuditLog.resource_id == str(paper.id),
                AuditLog.event_type.in_(("admin_paper_visibility_changed", "paper_deleted")),
            )
            .order_by(AuditLog.timestamp.desc(), AuditLog.id.desc())
            .first()
        )
        details = (last_event.details or {}) if last_event else {}
        if last_event is not None and last_event.event_type == "paper_deleted":
            restored_visibility = details.get("visibility")
        elif (details.get("to") or {}).get("status") == "deleted":
            restored_visibility = (details.get("from") or {}).get("visibility")
        else:
            restored_visibility = None
        if restored_visibility in PROJECT_VISIBILITIES:
            paper.visibility = restored_visibility
            paper.is_public = paper.visibility == "public"
            if paper.visibility == "unlisted" and not paper.share_token:
                paper.share_token = new_project_share_token()
        try:
            db.session.commit()
        except SQLAlchemyError:
            db.session.rollback()
            flash("Could not update. Please try again.", "danger")
            return redirect(admin_return_url("content"))
        log_audit(
            "admin_paper_restored",
            user_id=current_user.id,
            resource_id=str(paper.id),
            details={"from": previous, "to": {"status": paper.status}},
        )
        flash(f"Project restored: {paper.title} ({visibility_label(paper)}).", "success")
        return redirect(admin_return_url("content"))

    def _admin_model_redirect(next_hint, model, default_page="models"):
        """Redirect back to the models list, a model's consolidated detail
        page, or the owning user's detail page, restricted to a known-safe
        set of targets (same pattern as _admin_paper_redirect)."""
        if next_hint == "user_detail":
            return redirect(url_for("admin_user_detail", user_id=model.user_id))
        if next_hint == "model_detail":
            return redirect(url_for("admin_model_detail", model_id=model.id))
        return redirect(admin_return_url(default_page))

    @app.route("/admin/models/<model_id>/license", methods=["POST"])
    @login_required
    def admin_model_license_update(model_id):
        require_admin()
        model = db.session.get(Model3D, model_id)
        if not model:
            abort(404)
        next_hint = (request.form.get("next") or "").strip()
        new_license = (request.form.get("license_type") or "").strip().lower()
        if new_license not in get_license_plans():
            flash("Unknown license plan; nothing was changed.", "danger")
            return _admin_model_redirect(next_hint, model)
        previous = model.license_type
        # Saving a plan recomputes the access window from the plan duration,
        # replacing any manual window set under "Access window".
        apply_model_license_defaults(model, new_license)
        try:
            db.session.commit()
        except SQLAlchemyError:
            db.session.rollback()
            flash("Could not update. Please try again.", "danger")
            return _admin_model_redirect(next_hint, model)
        log_audit(
            "admin_model_license_changed",
            user_id=current_user.id,
            resource_id=model.id,
            details={"from": previous, "to": new_license},
        )
        window_end = model.access_expires_at.strftime("%Y-%m-%d %H:%M UTC") if model.access_expires_at else "never"
        flash(
            f"Model license updated to {get_license_plan(new_license).label}. Access window reset: expires {window_end}.",
            "success",
        )
        return _admin_model_redirect(next_hint, model)

    @app.route("/admin/pricing/<plan_key>", methods=["POST"])
    @login_required
    def admin_pricing_update(plan_key):
        require_admin()
        plan_row = LicensePlanConfig.query.filter_by(key=plan_key).first()
        if not plan_row:
            abort(404)
        label = (request.form.get("label") or "").strip()
        if not label:
            flash("Label is required.", "danger")
            return redirect(url_for("admin_dashboard", admin_page="pricing"))
        # Free is never sold (price stays 0, offers stay visible) and
        # Institutional is an offline contract (price/purchasable are not its
        # business and its window follows contract_ends_at), so those fields
        # are never taken from the form for them. Free's duration IS its real
        # access window (apply_model_license_defaults), so it stays editable.
        price_locked = plan_key in {"free", "institutional"}
        duration_locked = plan_key == "institutional"
        price_major = plan_row.price_usd_cents / 100.0
        if not price_locked:
            price_major = parse_finite_number((request.form.get("price_usd") or "").strip())
            if price_major is None:
                flash("Price must be a number.", "danger")
                return redirect(url_for("admin_dashboard", admin_page="pricing"))
            if price_major < 0:
                flash("Price cannot be negative.", "danger")
                return redirect(url_for("admin_dashboard", admin_page="pricing"))
            if price_major > MAX_PLAN_PRICE_USD:
                flash(f"Price cannot exceed ${MAX_PLAN_PRICE_USD:,}.", "danger")
                return redirect(url_for("admin_dashboard", admin_page="pricing"))
        duration_raw = (request.form.get("duration_days") or "").strip()
        duration_days = plan_row.duration_days
        if not duration_locked:
            duration_days = None
            if duration_raw:
                try:
                    duration_days = int(duration_raw)
                except ValueError:
                    flash("Duration must be a whole number of days, or blank for unlimited.", "danger")
                    return redirect(url_for("admin_dashboard", admin_page="pricing"))
                if duration_days <= 0:
                    flash("Duration must be positive, or blank for unlimited.", "danger")
                    return redirect(url_for("admin_dashboard", admin_page="pricing"))
                if duration_days > MAX_PLAN_DURATION_DAYS:
                    flash(f"Duration cannot exceed {MAX_PLAN_DURATION_DAYS} days.", "danger")
                    return redirect(url_for("admin_dashboard", admin_page="pricing"))
        try:
            storage_mb = int((request.form.get("storage_limit_mb") or "").strip())
        except ValueError:
            flash("Storage limit must be a whole number of MB.", "danger")
            return redirect(url_for("admin_dashboard", admin_page="pricing"))
        if storage_mb <= 0:
            flash("Storage limit must be positive.", "danger")
            return redirect(url_for("admin_dashboard", admin_page="pricing"))
        if storage_mb > MAX_PLAN_STORAGE_MB:
            flash(f"Storage limit cannot exceed {MAX_PLAN_STORAGE_MB} MB.", "danger")
            return redirect(url_for("admin_dashboard", admin_page="pricing"))
        is_purchasable = plan_row.is_purchasable if price_locked else request.form.get("is_purchasable") == "1"
        enabled_features = plan_row.features or []
        if request.form.get("features_present") == "1":
            submitted_features = request.form.getlist("features")
            known_features = {key for key, _ in PLAN_FEATURES}
            enabled_features = sorted({key for key in submitted_features if key in known_features})

        previous = {
            "label": plan_row.label,
            "price_usd": plan_row.price_usd_cents / 100.0,
            "duration_days": plan_row.duration_days,
            "storage_limit_bytes": plan_row.storage_limit_bytes,
            "is_purchasable": plan_row.is_purchasable,
            "features": plan_row.features or [],
        }
        plan_row.label = label
        if not price_locked:
            plan_row.price_usd_cents = int(round(price_major * 100))
        plan_row.duration_days = duration_days
        plan_row.storage_limit_bytes = storage_mb * 1024 * 1024
        plan_row.is_purchasable = is_purchasable
        plan_row.features = enabled_features
        try:
            db.session.commit()
        except SQLAlchemyError:
            db.session.rollback()
            flash("Could not update the plan. Please try again.", "danger")
            return redirect(url_for("admin_dashboard", admin_page="pricing"))

        refresh_license_plan_cache()  # this dyno reflects the edit immediately

        log_audit(
            "admin_pricing_changed",
            user_id=current_user.id,
            resource_id=plan_key,
            details={
                "from": previous,
                "to": {
                    "label": plan_row.label,
                    "price_usd": plan_row.price_usd_cents / 100.0,
                    "duration_days": plan_row.duration_days,
                    "storage_limit_bytes": plan_row.storage_limit_bytes,
                    "is_purchasable": plan_row.is_purchasable,
                    "features": plan_row.features or [],
                },
            },
        )
        flash(f"Pricing updated for {plan_row.label}.", "success")
        return redirect(url_for("admin_dashboard", admin_page="pricing"))

    @app.route("/admin/coupons", methods=["POST"])
    @login_required
    def admin_coupon_create():
        require_admin()
        code = re.sub(r"[^A-Z0-9_-]", "", (request.form.get("code") or "").strip().upper())[:64]
        if len(code) < 3:
            flash("Coupon code must contain at least 3 letters or numbers.", "danger")
            return redirect(url_for("admin_dashboard", admin_page="pricing"))
        discount_type = (request.form.get("discount_type") or "percent").strip()
        discount_value = parse_finite_number((request.form.get("discount_value") or "").strip())
        if discount_value is None:
            flash("Coupon discount must be a number.", "danger")
            return redirect(url_for("admin_dashboard", admin_page="pricing"))
        percent_off, fixed_discount_usd_cents = None, None
        if discount_type == "percent":
            if discount_value <= 0 or discount_value > 100 or not discount_value.is_integer():
                flash("Percentage discount must be a whole number from 1 to 100.", "danger")
                return redirect(url_for("admin_dashboard", admin_page="pricing"))
            percent_off = int(discount_value)
        elif discount_type == "fixed":
            if discount_value <= 0:
                flash("Fixed USD discount must be positive.", "danger")
                return redirect(url_for("admin_dashboard", admin_page="pricing"))
            if discount_value > MAX_PLAN_PRICE_USD:
                flash(f"Fixed USD discount cannot exceed ${MAX_PLAN_PRICE_USD:,}.", "danger")
                return redirect(url_for("admin_dashboard", admin_page="pricing"))
            fixed_discount_usd_cents = int(round(discount_value * 100))
        else:
            flash("Invalid coupon discount type.", "danger")
            return redirect(url_for("admin_dashboard", admin_page="pricing"))
        max_redemptions_raw = (request.form.get("max_redemptions") or "").strip()
        max_redemptions = None
        if max_redemptions_raw:
            if (
                not (max_redemptions_raw.isascii() and max_redemptions_raw.isdigit())
                or not 0 < int(max_redemptions_raw) <= MAX_COUPON_REDEMPTIONS
            ):
                flash(f"Maximum redemptions must be between 1 and {MAX_COUPON_REDEMPTIONS:,}, or blank.", "danger")
                return redirect(url_for("admin_dashboard", admin_page="pricing"))
            max_redemptions = int(max_redemptions_raw)
        expires_raw = (request.form.get("expires_at") or "").strip()
        try:
            expires_at = datetime.fromisoformat(expires_raw).replace(tzinfo=UTC) if expires_raw else None
        except ValueError:
            flash("Coupon expiry date is invalid.", "danger")
            return redirect(url_for("admin_dashboard", admin_page="pricing"))
        plan_keys = [key for key in request.form.getlist("plan_keys") if key in PAID_PLAN_KEYS]
        if not plan_keys:
            plan_keys = list(PAID_PLAN_KEYS)
        coupon = Coupon(
            code=code,
            percent_off=percent_off,
            fixed_discount_usd_cents=fixed_discount_usd_cents,
            applicable_plan_keys=plan_keys,
            max_redemptions=max_redemptions,
            expires_at=expires_at,
            is_active=True,
        )
        db.session.add(coupon)
        try:
            db.session.commit()
        except IntegrityError:
            db.session.rollback()
            flash("That coupon code already exists.", "danger")
            return redirect(url_for("admin_dashboard", admin_page="pricing"))
        log_audit("admin_coupon_created", user_id=current_user.id, resource_id=str(coupon.id), details={"code": code})
        flash(f"Coupon {code} created.", "success")
        return redirect(url_for("admin_dashboard", admin_page="pricing"))

    @app.route("/admin/coupons/<int:coupon_id>/toggle", methods=["POST"])
    @login_required
    def admin_coupon_toggle(coupon_id):
        require_admin()
        coupon = db.session.get(Coupon, coupon_id)
        if not coupon:
            abort(404)
        coupon.is_active = not coupon.is_active
        db.session.commit()
        log_audit("admin_coupon_toggled", user_id=current_user.id, resource_id=str(coupon.id), details={"active": coupon.is_active})
        flash(f"Coupon {coupon.code} {'activated' if coupon.is_active else 'paused'}.", "success")
        return redirect(url_for("admin_dashboard", admin_page="pricing"))

    @app.route("/admin/models/<model_id>/processing", methods=["POST"])
    @login_required
    def admin_model_processing_update(model_id):
        require_admin()
        model = db.session.get(Model3D, model_id)
        if not model:
            abort(404)
        next_hint = (request.form.get("next") or "").strip()
        new_status = (request.form.get("processing_status") or "").strip().lower()
        # queued/processing are worker states: set by hand with no job behind
        # them, the model would wait for a converter forever.
        if new_status not in {"ready", "failed", "replacement_failed"}:
            flash("Invalid model processing status.", "danger")
            return _admin_model_redirect(next_hint, model)
        if new_status == "ready" and not (
            model.glb_path and ensure_local(model.glb_path, f"converted/{model.id}/model.glb")
        ):
            flash("This model has no converted GLB file, so it cannot be marked ready. Retry its conversion job instead.", "danger")
            return _admin_model_redirect(next_hint, model)
        previous = model.processing_status
        model.processing_status = new_status
        if new_status != "failed":
            model.processing_error = None
        try:
            db.session.commit()
        except SQLAlchemyError:
            db.session.rollback()
            flash("Could not update. Please try again.", "danger")
            return _admin_model_redirect(next_hint, model)
        log_audit(
            "admin_model_processing_changed",
            user_id=current_user.id,
            resource_id=model.id,
            details={"from": previous, "to": new_status},
        )
        flash("Model processing status updated.", "success")
        return _admin_model_redirect(next_hint, model)

    @app.route("/admin/qr-links/<int:qr_id>/status", methods=["POST"])
    @login_required
    def admin_qr_status_update(qr_id):
        require_admin()
        qr_link = db.session.get(QRLink, qr_id)
        if not qr_link:
            abort(404)
        new_status = (request.form.get("status") or "").strip().lower()
        if new_status not in {"active", "disabled"}:
            flash("Invalid QR status.", "danger")
            return redirect(admin_return_url("access"))
        previous = qr_link.status
        if previous == new_status:
            flash(f"QR record {qr_link.public_id} is already {new_status}.", "info")
            return redirect(admin_return_url("access"))
        qr_link.status = new_status
        try:
            db.session.commit()
        except SQLAlchemyError:
            db.session.rollback()
            flash("Could not update. Please try again.", "danger")
            return redirect(admin_return_url("access"))
        log_audit(
            "admin_qr_status_changed",
            user_id=current_user.id,
            resource_id=qr_link.public_id,
            details={"from": previous, "to": new_status},
        )
        flash(f"QR record {qr_link.public_id} updated.", "success")
        return redirect(admin_return_url("access"))

    def _apply_payment_license_effects(payment, previous, new_status):
        """Reconcile a payment's model license state with its money state.

        Shared by admin_payment_status_update and admin_payment_create so the
        grant-on-paid / revoke-on-refund logic never diverges between the two.
        """
        if payment.institution_id is not None and payment.model_id is None:
            # Institution contract payments (offline invoices) carry no model;
            # their license effects are managed via the institution's contract
            # dates, never through payment status flips.
            return
        if payment.model is None:
            return
        if new_status == "paid" and previous != "paid" and (payment.plan_key or "") in PAID_PLAN_KEYS:
            # Grant only on the transition into "paid": re-saving an already
            # paid row must not hand out a fresh access window.
            payment.model.access_starts_at = datetime.now(UTC)
            apply_model_license_defaults(payment.model, payment.plan_key)
        elif previous == "paid" and new_status != "paid":
            # Another paid payment for the same model still covers it: fall back
            # to the newest one instead of cutting the model off.
            covering = (
                Payment.query.filter(
                    Payment.model_id == payment.model_id,
                    Payment.id != payment.id,
                    Payment.status == "paid",
                    Payment.plan_key.in_(list(PAID_PLAN_KEYS)),
                )
                .order_by(Payment.paid_at.desc(), Payment.id.desc())
                .first()
            )
            if covering is not None:
                payment.model.access_starts_at = covering.paid_at or datetime.now(UTC)
                apply_model_license_defaults(payment.model, covering.plan_key)
            else:
                apply_model_license_defaults(payment.model, "free")
                payment.model.access_expires_at = datetime.now(UTC)  # revoke access now

    @app.route("/admin/payments/<int:payment_id>/status", methods=["POST"])
    @login_required
    def admin_payment_status_update(payment_id):
        require_admin()
        payment = db.session.get(Payment, payment_id)
        if not payment:
            abort(404)
        new_status = (request.form.get("status") or "pending").strip().lower()
        if new_status not in {"pending", "paid", "failed", "refunded"}:
            flash("Invalid payment status.", "danger")
            return redirect(admin_return_url("revenue"))
        previous = payment.status
        if new_status == previous:
            flash("Payment status unchanged.", "info")
            return redirect(admin_return_url("revenue"))
        # A payment counts at most one coupon redemption over its lifetime:
        # paid_at survives paid -> failed/pending, so it marks "was paid before".
        was_paid_before = payment.paid_at is not None
        payment.status = new_status
        if new_status == "paid":
            if not payment.paid_at:
                payment.paid_at = datetime.now(UTC)
            if not payment.invoice_number:
                payment.invoice_number = build_invoice_number(payment.id)
        if previous == "pending" or new_status == "paid":
            # Keep coupon counters in step with the money state, like the
            # provider webhook does: release the checkout reservation and count
            # the redemption once the payment is paid (not again after a refund).
            settle_coupon_reservation(
                payment,
                redeemed=new_status == "paid",
                count_unreserved=new_status == "paid" and previous != "refunded" and not was_paid_before,
            )
        _apply_payment_license_effects(payment, previous, new_status)
        try:
            db.session.commit()
        except SQLAlchemyError:
            db.session.rollback()
            flash("Could not update. Please try again.", "danger")
            return redirect(admin_return_url("revenue"))
        log_audit(
            "admin_payment_status_changed",
            user_id=current_user.id,
            resource_id=str(payment.id),
            details={"from": previous, "to": new_status},
        )
        flash("Payment status updated.", "success")
        return redirect(admin_return_url("revenue"))

    @app.route("/admin/payments/<int:payment_id>/delete", methods=["POST"])
    @login_required
    def admin_payment_delete(payment_id):
        """Remove a single billing record (e.g. test-run noise).

        Deleting a Payment row does NOT change any license it granted — it only
        removes the record. Adjust access via the model's license controls if
        needed. Kept separate from status changes so an accidental "Save" never
        deletes.
        """
        require_admin()
        payment = db.session.get(Payment, payment_id)
        if not payment:
            abort(404)
        invoice = payment.invoice_number or str(payment.id)
        try:
            settle_coupon_reservation(payment, redeemed=False)
            db.session.delete(payment)
            db.session.commit()
        except SQLAlchemyError:
            db.session.rollback()
            flash("Could not delete the payment. Please try again.", "danger")
            return redirect(admin_return_url("revenue"))
        log_audit("admin_payment_deleted", user_id=current_user.id, resource_id=str(payment_id), details={"invoice": invoice})
        flash(f"Payment record deleted: {invoice}.", "success")
        return redirect(admin_return_url("revenue"))

    @app.route("/admin/payments/delete-pending", methods=["POST"])
    @login_required
    def admin_payments_delete_pending():
        """Bulk-delete every pending payment (abandoned checkouts / test noise).

        Only ``pending`` rows are touched, never paid/refunded/failed records, so
        the financial trail for money that actually moved is preserved. A pending
        row deleted while a real checkout is still in flight is harmless: the
        provider webhook reconstructs the payment when it settles.
        """
        require_admin()
        try:
            pending = Payment.query.filter_by(status="pending").all()
            for payment in pending:
                # Release coupon checkout slots before the rows (and with them
                # any trace of the reservation) disappear.
                settle_coupon_reservation(payment, redeemed=False)
                db.session.delete(payment)
            deleted = len(pending)
            db.session.commit()
        except SQLAlchemyError:
            db.session.rollback()
            flash("Could not clear pending payments. Please try again.", "danger")
            return redirect(admin_return_url("revenue"))
        log_audit("admin_payments_pending_cleared", user_id=current_user.id, details={"count": deleted})
        flash(f"Deleted {deleted} pending payment record(s).", "success")
        return redirect(admin_return_url("revenue"))

    @app.route("/admin/jobs/<int:job_id>/retry", methods=["POST"])
    @login_required
    def admin_job_retry(job_id):
        require_admin()
        job = db.session.get(ConversionJob, job_id)
        if not job:
            abort(404)
        if job.status not in {"failed", "cancelled"}:
            flash("Only failed or cancelled jobs can be retried.", "warning")
            return redirect(admin_return_url("jobs"))
        payload = job.payload or {}
        if job.job_type in ("model_upload", "model_replace"):
            # Two conversions for one model would race on the same GLB, and
            # re-running an old attempt after a newer one would swap stale
            # output over the live model.
            busy_or_newer = ConversionJob.query.filter(
                ConversionJob.model_id == job.model_id,
                ConversionJob.id != job.id,
                ConversionJob.job_type.in_(("model_upload", "model_replace")),
                or_(
                    ConversionJob.status.in_(("pending", "processing")),
                    and_(ConversionJob.id > job.id, ConversionJob.status == "completed"),
                ),
            ).first()
            if busy_or_newer is not None:
                flash(
                    f"Not retried: job #{busy_or_newer.id} for this model is "
                    f"{'newer' if busy_or_newer.status == 'completed' else busy_or_newer.status}.",
                    "warning",
                )
                return redirect(admin_return_url("jobs"))
        if payload.get("source_format") in MEDICAL_SOURCE_FORMATS and not (
            payload.get("upload_dir") and os.path.isdir(payload["upload_dir"])
        ):
            flash("Not retried: the raw scan was deleted after the failure (by design). Ask the owner to upload it again.", "warning")
            return redirect(admin_return_url("jobs"))
        attempts_before = job.attempts
        # Reset the row so the isolated worker re-claims it. attempts MUST return
        # to 0, otherwise the worker's attempts>=max_attempts guard fails it again
        # on the next poll. The web process NEVER runs the conversion inline.
        job.status = "pending"
        job.error = None
        job.started_at = None
        job.finished_at = None
        job.attempts = 0
        is_replacement = bool((job.payload or {}).get("is_replacement"))
        is_conversion = job.job_type in ("model_upload", "model_replace")
        if is_conversion and not is_replacement and job.model is not None and job.model.processing_status == "failed":
            job.model.processing_status = "queued"
            job.model.processing_error = None
        try:
            db.session.commit()
        except SQLAlchemyError:
            db.session.rollback()
            flash("Could not retry the job. Please try again.", "danger")
            return redirect(admin_return_url("jobs"))
        log_audit(
            "admin_job_retried",
            user_id=current_user.id,
            resource_id=str(job.id),
            details={"job_type": job.job_type, "attempts_before": attempts_before},
        )
        flash("Conversion job re-queued.", "success")
        return redirect(admin_return_url("jobs"))

    @app.route("/admin/jobs/<int:job_id>/cancel", methods=["POST"])
    @login_required
    def admin_job_cancel(job_id):
        require_admin()
        job = db.session.get(ConversionJob, job_id)
        if not job:
            abort(404)
        # Only a pending job is safe to cancel; a processing job is owned by a
        # live worker and cancelling it would race the worker's own writes.
        if job.status != "pending":
            flash("Only pending (queued) jobs can be cancelled.", "warning")
            return redirect(admin_return_url("jobs"))
        job.status = "cancelled"
        job.finished_at = datetime.now(UTC)
        job.error = "Cancelled by administrator."
        payload = job.payload or {}
        is_replacement = bool(payload.get("is_replacement"))
        is_conversion = job.job_type in ("model_upload", "model_replace")
        if is_conversion and not is_replacement and job.model is not None and job.model.processing_status == "queued":
            job.model.processing_status = "failed"
            job.model.processing_error = "Conversion cancelled by an administrator."
        if is_replacement and job.model is not None and job.model.replacement_status == "replacement_processing":
            # Otherwise the owner sees "Replacement processing" forever; the
            # previous GLB keeps being served.
            job.model.replacement_status = "replacement_failed"
            job.model.replacement_error = "Replacement cancelled by an administrator."
        if payload.get("version_id"):
            version = db.session.get(ModelVersion, payload["version_id"])
            if version is not None and version.status not in ("ready", "failed"):
                version.status = "failed"
                version.error = "Cancelled by administrator."
        try:
            db.session.commit()
        except SQLAlchemyError:
            db.session.rollback()
            flash("Could not cancel the job. Please try again.", "danger")
            return redirect(admin_return_url("jobs"))
        if payload.get("source_format") in MEDICAL_SOURCE_FORMATS and payload.get("upload_dir"):
            # A raw medical scan must not outlive its job.
            cleanup_dir(payload["upload_dir"])
        log_audit(
            "admin_job_cancelled",
            user_id=current_user.id,
            resource_id=str(job.id),
            details={"job_type": job.job_type},
        )
        flash("Conversion job cancelled.", "success")
        return redirect(admin_return_url("jobs"))

    def _admin_paper_redirect(next_hint, paper):
        """Redirect back to content list or the owner's detail page after a
        paper edit, restricted to a known-safe set of targets."""
        if next_hint == "user_detail" and paper is not None:
            return redirect(url_for("admin_user_detail", user_id=paper.user_id))
        return redirect(admin_return_url("content"))

    @app.route("/admin/papers/<int:paper_id>/metadata", methods=["POST"])
    @login_required
    def admin_paper_metadata_update(paper_id):
        require_admin()
        paper = db.session.get(Paper, paper_id)
        if not paper:
            abort(404)
        next_hint = (request.form.get("next") or "").strip()
        title = (request.form.get("title") or "").strip()
        if not title:
            flash("Title is required.", "danger")
            return _admin_paper_redirect(next_hint, paper)
        year_raw = (request.form.get("year") or "").strip()
        year_value = paper.year
        if year_raw:
            if year_raw.isdigit() and 1500 <= int(year_raw) <= 2100:
                year_value = int(year_raw)
            else:
                flash("Year must be a number between 1500 and 2100.", "danger")
                return _admin_paper_redirect(next_hint, paper)
        else:
            year_value = None
        # slug is intentionally NOT editable (public URL stability).
        project_type = (request.form.get("project_type") or paper.project_type or "research_project").strip()
        workflow_stage = (request.form.get("workflow_stage") or paper.workflow_stage or "in_progress").strip()
        if project_type not in PROJECT_TYPES or workflow_stage not in PROJECT_WORKFLOW_STAGES:
            flash("Invalid project type or stage.", "danger")
            return _admin_paper_redirect(next_hint, paper)
        new_values = {
            "title": title[:500],
            "authors": (request.form.get("authors") or "").strip()[:500] or None,
            "year": year_value,
            "field": (request.form.get("field") or "").strip()[:100] or None,
            "doi": (request.form.get("doi") or "").strip()[:200] or None,
            "pmid": (request.form.get("pmid") or "").strip()[:100] or None,
            "institution": (request.form.get("institution") or "").strip()[:300] or None,
            "project_type": project_type,
            "workflow_stage": workflow_stage,
        }
        changed = {}
        for attr, value in new_values.items():
            before = getattr(paper, attr)
            if before != value:
                changed[attr] = [
                    before.isoformat() if hasattr(before, "isoformat") else before,
                    value.isoformat() if hasattr(value, "isoformat") else value,
                ]
                setattr(paper, attr, value)
        try:
            db.session.commit()
        except SQLAlchemyError:
            db.session.rollback()
            flash("Could not update the publication. Please try again.", "danger")
            return _admin_paper_redirect(next_hint, paper)
        log_audit(
            "admin_paper_metadata_changed",
            user_id=current_user.id,
            resource_id=str(paper.id),
            details={"changed": changed},
        )
        flash(f"Project updated: {paper.title}.", "success")
        return _admin_paper_redirect(next_hint, paper)

    @app.route("/admin/models/<model_id>/access-window", methods=["POST"])
    @login_required
    def admin_model_access_window_update(model_id):
        require_admin()
        model = db.session.get(Model3D, model_id)
        if not model:
            abort(404)
        next_hint = (request.form.get("next") or "").strip()
        redirect_target = _admin_model_redirect(next_hint, model)

        def _parse_dt(raw):
            raw = (raw or "").strip()
            if not raw:
                return None
            for fmt in ("%Y-%m-%dT%H:%M", "%Y-%m-%d %H:%M", "%Y-%m-%d"):
                try:
                    return datetime.strptime(raw, fmt)
                except ValueError:
                    continue
            raise ValueError(raw)

        try:
            starts_at = _parse_dt(request.form.get("access_starts_at"))
            expires_at = _parse_dt(request.form.get("access_expires_at"))
        except ValueError:
            flash("Dates must be valid (YYYY-MM-DD or YYYY-MM-DDTHH:MM).", "danger")
            return redirect_target
        if starts_at is None:
            flash("Access start is required.", "danger")
            return redirect_target
        if expires_at is not None and expires_at < starts_at:
            flash("Access expiry cannot be before the access start.", "danger")
            return redirect_target
        previous = {
            "access_starts_at": model.access_starts_at.isoformat() if model.access_starts_at else None,
            "access_expires_at": model.access_expires_at.isoformat() if model.access_expires_at else None,
        }
        # Deliberate manual override: does NOT call apply_model_license_defaults
        # (which would recompute expiry from the plan duration). license_type and
        # storage_limit_bytes are left untouched.
        model.access_starts_at = starts_at
        model.access_expires_at = expires_at
        try:
            db.session.commit()
        except SQLAlchemyError:
            db.session.rollback()
            flash("Could not update the access window. Please try again.", "danger")
            return redirect_target
        log_audit(
            "admin_model_access_window_changed",
            user_id=current_user.id,
            resource_id=model.id,
            details={
                "from": previous,
                "to": {
                    "access_starts_at": starts_at.isoformat() if starts_at else None,
                    "access_expires_at": expires_at.isoformat() if expires_at else None,
                },
            },
        )
        flash("Model access window updated.", "success")
        return redirect_target

    @app.route("/admin/models/<model_id>/appearance", methods=["POST"])
    @login_required
    def admin_model_appearance_update(model_id):
        require_admin()
        model = db.session.get(Model3D, model_id)
        if not model:
            abort(404)
        next_hint = (request.form.get("next") or "").strip()
        redirect_target = _admin_model_redirect(next_hint, model)
        form_tracks_changes = "color_changed" in request.form or "finish_changed" in request.form
        if model_has_layers(model) and (not form_tracks_changes or request.form.get("color_changed") == "1"):
            # Same guard as the owner route: one colour on every material would
            # wipe the per-layer colours irreversibly.
            flash("Colours are set per layer for this model. Use the Layers panel in the model editor.", "danger")
            return redirect_target
        ok, message, category, changes = _apply_model_appearance_change(model, request.form)
        if ok:
            log_audit("admin_model_appearance_changed", user_id=current_user.id, resource_id=model.id, details=changes)
        flash(message, category)
        return redirect_target

    @app.route("/admin/models/<model_id>/qr/regenerate", methods=["POST"])
    @login_required
    def admin_model_qr_regenerate(model_id):
        require_admin()
        model = db.session.get(Model3D, model_id)
        if not model:
            abort(404)
        next_hint = (request.form.get("next") or "").strip()
        redirect_target = _admin_model_redirect(next_hint, model, default_page="access")
        # ensure_model_qr_link is idempotent and never rotates an existing
        # public_id, so the resolver URL and any printed QR keep working.
        ensure_model_qr_link(model)
        try:
            model.qr_code_path = generate_model_qr(model, app.config["QR_FOLDER"])
            db.session.commit()
        except SQLAlchemyError:
            db.session.rollback()
            flash("Could not regenerate the QR image. Please try again.", "danger")
            return redirect_target
        except Exception:  # noqa: BLE001
            db.session.rollback()
            flash("Could not regenerate the QR image. Please try again.", "danger")
            return redirect_target
        log_audit(
            "admin_model_qr_regenerated",
            user_id=current_user.id,
            resource_id=model.id,
            details={"public_id": model.public_id},
        )
        flash("QR image regenerated.", "success")
        return redirect_target

    @app.route("/admin/models/<model_id>")
    @login_required
    def admin_model_detail(model_id):
        require_admin()
        model = db.session.get(Model3D, model_id)
        if not model:
            abort(404)
        versions = (
            ModelVersion.query.filter_by(model_id=model_id)
            .order_by(ModelVersion.version_number.desc())
            .all()
        )
        jobs = (
            ConversionJob.query.filter_by(model_id=model.id)
            .order_by(ConversionJob.created_at.desc())
            .limit(10)
            .all()
        )
        return render_template(
            "admin/model_detail.html",
            model=model,
            versions=versions,
            jobs=jobs,
            has_layers=model_has_layers(model),
            active_page="models",
        )

    def _admin_model_download_target(model: Model3D, kind: str) -> tuple[str, str] | None:
        """(local path, R2 key) of one stored file of a model, or None. Medical
        raw scans are deleted after conversion, so their source is never here."""
        if kind in ("glb", "usdz"):
            filename = f"model.{kind}"
            return os.path.join(app.config["CONVERTED_FOLDER"], model.id, filename), f"converted/{model.id}/{filename}"
        if kind == "source" and model.current_source_path:
            path = os.path.abspath(model.current_source_path)
            upload_root = os.path.abspath(app.config["UPLOAD_FOLDER"])
            if os.path.commonpath([path, upload_root]) != upload_root:
                return None
            return path, "uploads/" + os.path.relpath(path, upload_root).replace(os.sep, "/")
        return None

    @app.route("/admin/models/<model_id>/download/<any(glb,usdz,source):kind>")
    @login_required
    def admin_model_download(model_id, kind):
        """Admin copy of a user's model (support / moderation); every download is audited."""
        require_admin()
        model = db.session.get(Model3D, model_id)
        if not model:
            abort(404)
        target = _admin_model_download_target(model, kind)
        if not target:
            abort(404)
        path, r2_key = target
        if not os.path.isfile(path):
            ensure_local(path, r2_key)
        if not os.path.isfile(path):
            abort(404)
        log_audit("admin_model_downloaded", user_id=current_user.id, resource_id=model.id, details={"kind": kind})
        stem = secure_filename(os.path.splitext(model.display_name or model.original_filename or "")[0]) or model.id
        name = os.path.basename(path) if kind == "source" else f"{stem}.{kind}"
        return send_from_directory(os.path.dirname(path), os.path.basename(path), as_attachment=True, download_name=name)

    @app.route("/admin/models/<model_id>/versions")
    @login_required
    def admin_model_versions(model_id):
        # Version history is now a section on the consolidated model detail
        # page; this route survives as a redirect so any bookmarked or
        # external links to it keep working.
        require_admin()
        model = db.session.get(Model3D, model_id)
        if not model:
            abort(404)
        return redirect(url_for("admin_model_detail", model_id=model_id) + "#versions")

    @app.route("/admin/models/<model_id>/poster/regenerate", methods=["POST"])
    @login_required
    def admin_model_poster_regenerate(model_id):
        require_admin()
        model = db.session.get(Model3D, model_id)
        if not model:
            abort(404)
        next_hint = (request.form.get("next") or "").strip()
        redirect_target = _admin_model_redirect(next_hint, model)
        if _queue_poster_jobs([model]) == 0:
            flash("A preview job for this model is already queued.", "info")
            return redirect_target
        log_audit("admin_model_poster_regenerated", user_id=current_user.id, resource_id=model.id)
        flash("Poster regeneration queued; the worker renders it shortly (see Conversion jobs).", "success")
        return redirect_target

    def _queue_poster_jobs(models) -> int:
        """Enqueue a ``poster`` worker job per model, skipping models that
        already have one waiting. Rendering never runs in the web request."""
        ids = [model.id for model in models]
        if not ids:
            return 0
        busy = {
            row[0]
            for row in db.session.query(ConversionJob.model_id).filter(
                ConversionJob.job_type == "poster",
                ConversionJob.status.in_(("pending", "processing")),
                ConversionJob.model_id.in_(ids),
            )
        }
        queued = 0
        for model in models:
            if model.id in busy:
                continue
            enqueue_conversion_job(app, model=model, job_kwargs={"model_id": model.id}, job_type="poster")
            queued += 1
        return queued

    @app.route("/admin/models/posters/generate-missing", methods=["POST"])
    @login_required
    def admin_generate_missing_posters():
        """Backfill preview images for legacy models in a bounded admin batch.

        With ``force`` set, regenerate posters for ALL ready models (not only the
        ones missing a poster) — needed after a poster-render change, since
        serve_poster keeps serving the stale cached poster.png otherwise. The
        renders run in the worker (``poster`` jobs); each job's payload records
        whether the rich "pyrender" render or the flat-grey "rasterize"
        fallback was used (i.e. OSMesa/pyrender unavailable on the host).
        """
        require_admin()
        force = bool((request.form.get("force") or "").strip())
        query = Model3D.query.filter(
            Model3D.processing_status.in_(("ready", "replacement_failed")),
            Model3D.paper.has(or_(Paper.status.is_(None), Paper.status != "deleted")),
        )
        if not force:
            query = query.filter(or_(Model3D.poster_path.is_(None), Model3D.poster_path == ""))
        else:
            # Repeated rebuilds walk through the library: skip models whose
            # poster job was queued recently instead of re-picking the oldest 100.
            recent_poster = db.session.query(ConversionJob.model_id).filter(
                ConversionJob.job_type == "poster",
                ConversionJob.created_at >= datetime.now(UTC) - timedelta(hours=24),
            )
            query = query.filter(~Model3D.id.in_(recent_poster))
        models = query.order_by(Model3D.created_at.asc()).limit(100).all()
        queued = _queue_poster_jobs(models)
        log_audit(
            "admin_model_posters_backfilled",
            user_id=current_user.id,
            details={"queued": queued, "checked": len(models), "force": force},
        )
        flash(
            f"Queued {queued} preview job(s) for the worker."
            + (" Each job records the render backend it used (Conversion jobs → Details)." if queued else ""),
            "success" if queued else "info",
        )
        return redirect(admin_return_url("models"))

    @app.route("/admin/models/<model_id>/mirror/retry", methods=["POST"])
    @login_required
    def admin_model_mirror_retry(model_id):
        require_admin()
        model = db.session.get(Model3D, model_id)
        if not model:
            abort(404)
        redirect_target = redirect(url_for("admin_dashboard", admin_page="storage"))
        # mirror_directory_sync reports "success" when R2 is off or the folder
        # is missing; neither is a real mirror, so refuse up front instead of
        # queuing a job that could never clear the failure flag.
        local_dir = os.path.join(app.config["CONVERTED_FOLDER"], model_id)
        if not r2_mirror_enabled():
            flash("R2 mirror is not enabled on this server; nothing was retried.", "warning")
            return redirect_target
        if not os.path.isdir(local_dir):
            flash("The converted files for this model are missing locally; nothing was retried.", "warning")
            return redirect_target
        # The upload itself runs in the worker (process_r2_mirror_job): a whole
        # converted folder can take minutes, far too long for a web request.
        already_queued = ConversionJob.query.filter(
            ConversionJob.job_type == "r2_mirror",
            ConversionJob.model_id == model.id,
            ConversionJob.status.in_(("pending", "processing")),
        ).first()
        if already_queued is not None:
            flash("A mirror retry for this model is already queued.", "info")
            return redirect_target
        enqueue_conversion_job(
            app,
            model=model,
            job_kwargs={"model_id": model.id, "requested_by": current_user.id},
            job_type="r2_mirror",
        )
        flash("R2 mirror retry queued; the worker uploads the files shortly (see Conversion jobs).", "success")
        return redirect_target

    @app.route("/admin/jobs/<int:job_id>/max-attempts", methods=["POST"])
    @login_required
    def admin_job_max_attempts_update(job_id):
        require_admin()
        job = db.session.get(ConversionJob, job_id)
        if not job:
            abort(404)
        raw = (request.form.get("max_attempts") or "").strip()
        try:
            new_max = int(raw)
        except ValueError:
            flash("Max attempts must be a whole number.", "danger")
            return redirect(admin_return_url("jobs"))
        if new_max < 1 or new_max > 20:
            flash("Max attempts must be between 1 and 20.", "danger")
            return redirect(admin_return_url("jobs"))
        previous = job.max_attempts
        job.max_attempts = new_max
        try:
            db.session.commit()
        except SQLAlchemyError:
            db.session.rollback()
            flash("Could not update max attempts. Please try again.", "danger")
            return redirect(admin_return_url("jobs"))
        log_audit(
            "admin_job_max_attempts_changed",
            user_id=current_user.id,
            resource_id=str(job.id),
            details={"from": previous, "to": new_max},
        )
        flash("Max attempts updated.", "success")
        return redirect(admin_return_url("jobs"))

    @app.route("/admin/annotations/<int:annotation_id>/delete", methods=["POST"])
    @login_required
    def admin_annotation_delete(annotation_id):
        # Admin-only moderation path: unlike model_annotation_delete (the owner
        # route), this deliberately bypasses require_model_ownership so a
        # public model's abusive/inappropriate hotspot can be removed without
        # the owner's cooperation.
        require_admin()
        annotation = db.session.get(ModelAnnotation, annotation_id)
        if not annotation:
            abort(404)
        details = {"label": annotation.label, "model_id": annotation.model_id}
        db.session.delete(annotation)
        try:
            db.session.commit()
        except SQLAlchemyError:
            db.session.rollback()
            flash("Could not delete the annotation. Please try again.", "danger")
            return redirect(admin_return_url("annotations"))
        log_audit(
            "admin_annotation_deleted",
            user_id=current_user.id,
            resource_id=str(annotation_id),
            details=details,
        )
        flash("Annotation deleted.", "success")
        return redirect(admin_return_url("annotations"))

    @app.route("/admin/payments/create", methods=["POST"])
    @login_required
    def admin_payment_create():
        require_admin()
        email = (request.form.get("user_email") or "").strip().lower()
        target_user = User.query.filter(func.lower(User.email) == email).first() if email else None
        if target_user is None:
            flash("No user found for that email.", "danger")
            return redirect(admin_return_url("revenue"))
        model_id = (request.form.get("model_id") or "").strip()
        model = db.session.get(Model3D, model_id) if model_id else None
        if model_id and model is None:
            flash("No model found for that id.", "danger")
            return redirect(admin_return_url("revenue"))
        plan_key = (request.form.get("plan_key") or "").strip()
        if plan_key and plan_key not in PAID_PLAN_KEYS:
            flash("Invalid plan key.", "danger")
            return redirect(admin_return_url("revenue"))
        amount_raw = (request.form.get("amount") or "").strip()
        amount_major = parse_finite_number(amount_raw)
        if amount_major is None:
            flash("Amount must be a number.", "danger")
            return redirect(admin_return_url("revenue"))
        if amount_major <= 0:
            flash("Amount must be greater than zero.", "danger")
            return redirect(admin_return_url("revenue"))
        if amount_major > MAX_INSTITUTION_AMOUNT:
            flash(f"Amount cannot exceed {MAX_INSTITUTION_AMOUNT:,}.", "danger")
            return redirect(admin_return_url("revenue"))
        amount_minor = int(round(amount_major * 100))
        currency = normalize_currency_code(request.form.get("currency"), app.config.get("PAYMENT_CURRENCY") or "TRY")
        if currency is None:
            flash("Currency must be a 3-letter code (e.g. TRY).", "danger")
            return redirect(admin_return_url("revenue"))
        status_value = (request.form.get("status") or "pending").strip().lower()
        if status_value not in {"pending", "paid"}:
            flash("Manual payments can only be created as pending or paid.", "danger")
            return redirect(admin_return_url("revenue"))
        payment = Payment(
            user_id=target_user.id,
            paper_id=model.paper_id if model else None,
            model_id=model.id if model else None,
            plan_key=plan_key or None,
            amount_kurus=amount_minor,
            currency=currency,
            provider="manual",
            provider_reference=(request.form.get("reference") or "").strip()[:200] or None,
            status=status_value,
        )
        if status_value == "paid":
            payment.paid_at = datetime.now(UTC)
        db.session.add(payment)
        try:
            db.session.flush()
            if status_value == "paid":
                payment.invoice_number = build_invoice_number(payment.id)
                _apply_payment_license_effects(payment, "pending", "paid")
            db.session.commit()
        except SQLAlchemyError:
            db.session.rollback()
            flash("Could not create the payment. Please try again.", "danger")
            return redirect(admin_return_url("revenue"))
        log_audit(
            "admin_payment_created",
            user_id=current_user.id,
            resource_id=str(payment.id),
            details={"user_id": target_user.id, "model_id": payment.model_id, "status": status_value, "amount_kurus": amount_minor},
        )
        flash("Manual payment recorded.", "success")
        return redirect(admin_return_url("revenue"))

    @app.route("/admin/users/<int:user_id>/email", methods=["POST"])
    @login_required
    def admin_user_email_update(user_id):
        require_admin()
        user = db.session.get(User, user_id)
        if not user:
            abort(404)
        if user.google_id:
            flash("This account is linked to Google; its email cannot be changed here.", "warning")
            return redirect(url_for("admin_user_detail", user_id=user.id))
        new_email = (request.form.get("email") or "").strip().lower()
        if "@" not in new_email or "." not in new_email.split("@")[-1]:
            flash("Enter a valid email address.", "danger")
            return redirect(url_for("admin_user_detail", user_id=user.id))
        clash = User.query.filter(func.lower(User.email) == new_email, User.id != user.id).first()
        if clash is not None:
            flash("Another account already uses that email.", "danger")
            return redirect(url_for("admin_user_detail", user_id=user.id))
        previous = user.email
        if previous == new_email:
            flash("Email is unchanged.", "info")
            return redirect(url_for("admin_user_detail", user_id=user.id))
        user.email = new_email
        # The new address has not been confirmed by its owner; a verified flag
        # carried over would let it pass domain-restricted invites and Google
        # account linking.
        user.email_verified_at = None
        try:
            db.session.commit()
        except SQLAlchemyError:
            db.session.rollback()
            flash("Could not update the email. Please try again.", "danger")
            return redirect(url_for("admin_user_detail", user_id=user.id))
        log_audit(
            "admin_user_email_changed",
            user_id=current_user.id,
            resource_id=str(user.id),
            details={"from": previous, "to": new_email},
        )
        from auth import send_verification_email

        sent = send_verification_email(user)
        flash(
            "Email updated. The account must confirm the new address"
            + (" (a confirmation link was sent)." if sent else "; mail is not configured, so no link was sent.")
            + " Note: configured-admin promotion is matched by email.",
            "success",
        )
        return redirect(url_for("admin_user_detail", user_id=user.id))

    @app.route("/admin/users/<int:user_id>/deactivate", methods=["POST"])
    @login_required
    def admin_user_deactivate(user_id):
        require_admin()
        user = db.session.get(User, user_id)
        if not user:
            abort(404)
        if user.id == current_user.id:
            flash("You cannot deactivate your own account.", "warning")
            return redirect(url_for("admin_user_detail", user_id=user.id))
        if user_is_configured_admin(user):
            flash("Configured admin accounts cannot be deactivated.", "warning")
            return redirect(url_for("admin_user_detail", user_id=user.id))
        if user.deactivated_at is not None:
            flash("Account is already deactivated.", "info")
            return redirect(url_for("admin_user_detail", user_id=user.id))
        user.deactivated_at = datetime.now(UTC)
        try:
            db.session.commit()
        except SQLAlchemyError:
            db.session.rollback()
            flash("Could not deactivate the account. Please try again.", "danger")
            return redirect(url_for("admin_user_detail", user_id=user.id))
        log_audit("admin_user_deactivated", user_id=current_user.id, resource_id=str(user.id))
        flash(f"Account deactivated: {user.email}.", "success")
        return redirect(url_for("admin_user_detail", user_id=user.id))

    @app.route("/admin/users/<int:user_id>/reactivate", methods=["POST"])
    @login_required
    def admin_user_reactivate(user_id):
        require_admin()
        user = db.session.get(User, user_id)
        if not user:
            abort(404)
        if user.deactivated_at is None:
            flash("Account is already active.", "info")
            return redirect(url_for("admin_user_detail", user_id=user.id))
        user.deactivated_at = None
        try:
            db.session.commit()
        except SQLAlchemyError:
            db.session.rollback()
            flash("Could not reactivate the account. Please try again.", "danger")
            return redirect(url_for("admin_user_detail", user_id=user.id))
        log_audit("admin_user_reactivated", user_id=current_user.id, resource_id=str(user.id))
        flash(f"Account reactivated: {user.email}.", "success")
        return redirect(url_for("admin_user_detail", user_id=user.id))

    def _own_slide_files(user_id) -> tuple[list[tuple[str, str]], list[str]]:
        """Files and offsite keys of a person's slide library and PowerPoint templates."""
        paths = [path for row in LibrarySlide.query.filter_by(user_id=user_id) for path in library_media_paths(row.id)]
        paths += [path for row in TalkTemplate.query.filter_by(user_id=user_id) for path in template_media_paths(row.id)]
        return [("file", path) for path in paths], [f"pdfs/{os.path.basename(path)}" for path in paths]

    def delete_user_account(user) -> bool:
        """Delete a user and everything they own (single and bulk admin delete).
        Returns False, after a rollback, when the database delete fails."""
        # Collect on-disk files (GLB/USDZ/QR/poster/PDF) before the DB cascade
        # removes the rows we'd need to locate them.
        files_to_remove = []
        r2_keys = []
        for paper in user.papers:
            files_to_remove.extend(collect_paper_file_paths(app, paper))
            r2_keys += collect_paper_r2_keys(app, paper)

        uid = user.id
        user_email = user.email
        own_files, own_keys = _own_slide_files(uid)
        files_to_remove += own_files
        r2_keys += own_keys
        try:
            LibrarySlide.query.filter_by(user_id=uid).delete()
            TalkTemplate.query.filter_by(user_id=uid).delete()
            # Preserve the financial + audit trail: detach these rows (nullable
            # user_id) instead of deleting them, so revenue/audit history survives.
            ConversionJob.query.filter_by(user_id=uid).update({"user_id": None})
            Payment.query.filter_by(user_id=uid).update({"user_id": None})
            AuditLog.query.filter(AuditLog.user_id == uid).update({"user_id": None})
            Paper.query.filter_by(deleted_by_user_id=uid).update({"deleted_by_user_id": None})
            # Their seats on other people's projects go; models they uploaded
            # there stay with the project owner.
            ProjectCollaborator.query.filter_by(user_id=uid).delete()
            ProjectCollaborator.query.filter_by(invited_by_user_id=uid).update({"invited_by_user_id": None})
            Model3D.query.filter_by(uploaded_by_user_id=uid).update({"uploaded_by_user_id": None})
            # InstitutionMember.user_id is NOT NULL, so the ORM can't null it out
            # on the User cascade — remove the membership row explicitly first.
            membership = InstitutionMember.query.filter_by(user_id=uid).first()
            if membership is not None:
                db.session.delete(membership)
            db.session.delete(user)  # cascades papers -> models -> annotations/qr/versions
            db.session.commit()
        except SQLAlchemyError:
            db.session.rollback()
            logger.exception("Admin user deletion failed")
            return False

        # Logged only once the deletion has actually committed.
        log_audit("admin_user_deleted", user_id=current_user.id, resource_id=str(uid), details={"email": user_email})
        cleanup_paths(files_to_remove)
        for key in r2_keys:
            mirror_delete(key)
        return True

    @app.route("/admin/users/<int:user_id>/delete", methods=["POST"])
    @login_required
    def admin_user_delete(user_id):
        """Permanently delete a user and everything they own.

        Mirrors the self-serve /account/delete flow (files collected up front,
        financial + audit rows detached rather than destroyed, then the User is
        deleted so papers -> models cascade). Guards: an admin cannot delete
        their own account here, and configured (env ADMIN_EMAILS) admins are
        protected. This is irreversible; the reversible option is Deactivate.
        """
        require_admin()
        user = db.session.get(User, user_id)
        if not user:
            abort(404)
        if user.id == current_user.id:
            flash("You cannot delete your own account from here.", "warning")
            return redirect(url_for("admin_user_detail", user_id=user.id))
        if user_is_configured_admin(user):
            flash("Configured admin accounts cannot be deleted.", "warning")
            return redirect(url_for("admin_user_detail", user_id=user.id))

        user_email = user.email
        uid = user.id
        if not delete_user_account(user):
            flash("Could not delete the account. Please try again.", "danger")
            return redirect(url_for("admin_user_detail", user_id=uid))
        flash(f"Account permanently deleted: {user_email}.", "success")
        return redirect(admin_return_url("users"))

    ADMIN_BULK_DELETE_LIMIT = 200

    @app.route("/admin/users/bulk-delete", methods=["POST"])
    @login_required
    def admin_users_bulk_delete():
        """Permanently delete the users ticked on the Users page.

        Admin accounts (including the acting admin and configured admins) are
        always skipped, so a bulk delete can only remove members.
        """
        require_admin()
        ids = []
        for raw in request.form.getlist("user_ids"):
            try:
                ids.append(int(raw))
            except (TypeError, ValueError):
                continue
        ids = list(dict.fromkeys(ids))[:ADMIN_BULK_DELETE_LIMIT]
        if not ids:
            flash("Select at least one user to delete.", "warning")
            return redirect(admin_return_url("users"))
        deleted = skipped = failed = 0
        for user in User.query.filter(User.id.in_(ids)).all():
            if user.is_admin or user.id == current_user.id or user_is_configured_admin(user):
                skipped += 1
            elif delete_user_account(user):
                deleted += 1
            else:
                failed += 1
        message = f"Deleted {deleted} {'account' if deleted == 1 else 'accounts'}."
        if skipped:
            message += f" Skipped {skipped} admin {'account' if skipped == 1 else 'accounts'}."
        if failed:
            message += f" {failed} could not be deleted; try again."
        flash(message, "warning" if (failed or not deleted) else "success")
        return redirect(admin_return_url("users"))

    def _delete_admin_inquiries(ids):
        rows = AuditLog.query.filter(
            AuditLog.event_type == "institution_inquiry_submitted", AuditLog.id.in_(ids)
        ).all()
        for row in rows:
            db.session.delete(row)
        db.session.commit()
        return len(rows)

    def _delete_admin_payments(ids):
        """Like admin_payment_delete: the records go, granted licenses stay."""
        payments = Payment.query.filter(Payment.id.in_(ids)).all()
        for payment in payments:
            settle_coupon_reservation(payment, redeemed=False)
            db.session.delete(payment)
        db.session.commit()
        return len(payments)

    def _delete_admin_annotations(ids):
        rows = ModelAnnotation.query.filter(ModelAnnotation.id.in_(ids)).all()
        for row in rows:
            db.session.delete(row)
        db.session.commit()
        return len(rows)

    def _delete_admin_posts(ids):
        rows = BlogPost.query.filter(BlogPost.id.in_(ids)).all()
        slugs = [(row.id, row.slug) for row in rows]
        for row in rows:
            db.session.delete(row)
        db.session.commit()
        for post_id, slug in slugs:
            # One event per post: deleted_builtin_blog_slugs() reads the slug, so
            # built-in posts are not seeded again.
            log_audit("blog_post_deleted", user_id=current_user.id, resource_id=str(post_id), details={"slug": slug})
        return len(rows)

    def _delete_admin_coupons(ids):
        """A coupon held by an open checkout stays until that checkout settles."""
        rows = Coupon.query.filter(Coupon.id.in_(ids), func.coalesce(Coupon.reservation_count, 0) == 0).all()
        for row in rows:
            db.session.delete(row)
        db.session.commit()
        return len(rows)

    def _delete_admin_jobs(ids):
        """Finished jobs only: a queued or running one belongs to the worker."""
        conversions = ("model_upload", "model_replace")
        rows = ConversionJob.query.filter(
            ConversionJob.id.in_(ids), ConversionJob.status.in_(("completed", "failed", "cancelled"))
        ).all()
        count = len(rows)
        for row in rows:
            if row.job_type in conversions and row.status == "completed":
                # admin_job_retry refuses an older attempt while a newer completed
                # one is on record; without that record a retry would swap stale
                # output over the live model, so the older attempts go too.
                ConversionJob.query.filter(
                    ConversionJob.model_id == row.model_id,
                    ConversionJob.id < row.id,
                    ConversionJob.id.notin_(ids),
                    ConversionJob.job_type.in_(conversions),
                    ConversionJob.status.in_(("failed", "cancelled")),
                ).delete(synchronize_session=False)
            db.session.delete(row)
        db.session.commit()
        return count

    def _delete_admin_models(ids):
        """Permanent, like the owner's model_delete: rows, files and mirror copies."""
        deleted = 0
        for model in Model3D.query.filter(Model3D.id.in_(ids)).all():
            model_id = model.id
            file_paths = collect_model_file_paths(app, model)
            r2_keys = model_r2_keys(model.id)
            db.session.delete(model)
            db.session.commit()
            log_audit("model_deleted", user_id=current_user.id, resource_id=model_id)
            cleanup_paths(file_paths)
            for key in r2_keys:
                mirror_delete(key)
            deleted += 1
        return deleted

    def _delete_admin_projects(ids):
        """Take projects offline; they can be restored (admin_paper_restore)."""
        changed = []
        for paper in Paper.query.filter(Paper.id.in_(ids)).all():
            if paper.status == "deleted":
                continue
            changed.append((paper.id, {"visibility": project_visibility(paper), "status": paper.status}))
            paper.status = "deleted"
            paper.is_public = False
            paper.visibility = "private"
            paper.deleted_at = datetime.now(UTC)
            paper.deleted_by_user_id = current_user.id
        db.session.commit()
        for paper_id, previous in changed:
            # Same event as the row's own form: Restore reads the visibility here.
            log_audit(
                "admin_paper_visibility_changed",
                user_id=current_user.id,
                resource_id=str(paper_id),
                details={"from": previous, "to": {"visibility": "private", "status": "deleted"}},
            )
        return len(changed)

    def _purge_admin_projects(ids):
        """Remove already deleted projects for good, with their models and files."""
        purged = 0
        for paper in Paper.query.filter(Paper.id.in_(ids), Paper.status == "deleted").all():
            files = collect_paper_file_paths(app, paper)
            r2_keys = collect_paper_r2_keys(app, paper)
            db.session.delete(paper)
            db.session.commit()
            cleanup_paths(files)
            for key in r2_keys:
                mirror_delete(key)
            purged += 1
        return purged

    def _delete_admin_backups(names):
        deleted = 0
        for name in names:
            if delete_backup_archive(name):
                log_audit("admin_backup_deleted", user_id=current_user.id, resource_id=name)
                deleted += 1
        return deleted

    def _delete_admin_leftovers(ids):
        """Files whose model is gone, here and offsite. The list is made again,
        so nothing that belongs to a model can be named."""
        leftovers = {item["id"]: item for item in find_leftover_models(app)}
        deleted = 0
        for model_id in ids:
            item = leftovers.get(model_id)
            if item is None:
                continue
            for path in item["paths"]:
                cleanup_dir(path) if os.path.isdir(path) else cleanup_file(path)
            for key in model_r2_keys(model_id):
                mirror_delete(key)
            deleted += not any(os.path.exists(path) for path in item["paths"])
        return deleted

    # kind -> (admin page, delete function, id type, why a row can be left out)
    admin_deleters = {
        "inquiries": ("inquiries", _delete_admin_inquiries, int, ""),
        "payments": ("revenue", _delete_admin_payments, int, ""),
        "annotations": ("annotations", _delete_admin_annotations, int, ""),
        "posts": ("blog", _delete_admin_posts, int, ""),
        "coupons": ("pricing", _delete_admin_coupons, int, "A coupon used by an open checkout stays."),
        "jobs": ("jobs", _delete_admin_jobs, int, "Queued and running jobs stay."),
        "models": ("models", _delete_admin_models, str, ""),
        "projects": ("content", _delete_admin_projects, int, ""),
        "projects-permanent": ("content", _purge_admin_projects, int, "Only deleted projects can be removed for good."),
        "backups": ("backups", _delete_admin_backups, str, ""),
        "leftovers": ("storage", _delete_admin_leftovers, str, "Files of an existing model stay."),
    }

    @app.route("/admin/delete/<kind>", methods=["POST"])
    @login_required
    def admin_delete_selected(kind):
        """Delete the rows ticked on an admin list, or one row from its button."""
        require_admin()
        if kind not in admin_deleters:
            abort(404)
        page, delete_rows, id_type, skip_note = admin_deleters[kind]
        ids = []
        for raw in request.form.getlist("ids"):
            try:
                ids.append(id_type(raw))
            except (TypeError, ValueError):
                continue
        ids = list(dict.fromkeys(ids))[:ADMIN_BULK_DELETE_LIMIT]
        if not ids:
            flash("Select at least one row to delete.", "warning")
            return redirect(admin_return_url(page))
        try:
            deleted = delete_rows(ids)
        except SQLAlchemyError:
            db.session.rollback()
            logger.exception("Admin delete failed (%s)", kind)
            flash("Could not delete the selection. Please try again.", "danger")
            return redirect(admin_return_url(page))
        log_audit(
            "admin_rows_deleted",
            user_id=current_user.id,
            details={"kind": kind, "count": deleted, "ids": [str(item) for item in ids[:50]]},
        )
        if deleted:
            flash(f"Deleted: {deleted}.", "success")
        if deleted < len(ids):
            flash(f"Not deleted: {len(ids) - deleted}.", "warning")
            if skip_note:
                flash(skip_note, "warning")
        return redirect(admin_return_url(page))

    @app.route("/admin/institutions/<int:institution_id>/delete", methods=["POST"])
    @login_required
    def admin_institution_delete(institution_id):
        """Remove an institution that funds no model. Payment records stay."""
        require_admin()
        institution = _institution_or_404(institution_id)
        if Model3D.query.filter_by(institution_id=institution.id).first() is not None:
            flash("This institution still funds models, so it cannot be deleted. End its access instead.", "warning")
            return redirect(url_for("admin_institution_detail", institution_id=institution.id))
        name = institution.name
        logo = institution.logo_path
        try:
            db.session.delete(institution)
            db.session.commit()
        except SQLAlchemyError:
            db.session.rollback()
            logger.exception("Institution delete failed")
            flash("Could not delete the institution. Please try again.", "danger")
            return redirect(url_for("admin_institution_detail", institution_id=institution_id))
        if logo:
            cleanup_file(os.path.join(app.config["INSTITUTION_LOGO_FOLDER"], os.path.basename(logo)))
        log_audit("institution_deleted", user_id=current_user.id, resource_id=str(institution_id), details={"name": name})
        flash(f"Institution deleted: {name}.", "success")
        return redirect(url_for("admin_dashboard", admin_page="institutions"))

    def _read_blog_form() -> dict:
        rm = (request.form.get("read_minutes") or "").strip()
        return {
            "title": (request.form.get("title") or "").strip(),
            "description": (request.form.get("description") or "").strip() or None,
            "body": (request.form.get("body") or "").strip(),
            "tags": (request.form.get("tags") or "").strip() or None,
            "persona": (request.form.get("persona") or "").strip() or None,
            "author": (request.form.get("author") or "").strip() or "AcademicAR Team",
            "read_minutes": int(rm) if rm.isdigit() else None,
            "is_published": (request.form.get("is_published") or "").lower() in {"on", "1", "true", "yes"},
        }

    @app.route("/admin/blog/create", methods=["POST"])
    @login_required
    def admin_blog_create():
        require_admin()
        data = _read_blog_form()
        if not data["title"] or not data["body"]:
            flash("Title and body are required.", "danger")
            g.blog_form = data  # re-render with what was typed instead of redirecting
            return admin_dashboard(admin_page="blog")
        post = BlogPost(
            slug=make_blog_slug(data["title"]),
            title=data["title"][:300],
            description=(data["description"] or None) and data["description"][:500],
            body=data["body"],
            tags=data["tags"],
            persona=data["persona"],
            author=data["author"][:120],
            read_minutes=data["read_minutes"],
            is_published=data["is_published"],
        )
        db.session.add(post)
        try:
            db.session.commit()
        except SQLAlchemyError:
            db.session.rollback()
            flash("Could not create the post. Please try again.", "danger")
            return redirect(url_for("admin_dashboard", admin_page="blog"))
        log_audit("blog_post_created", user_id=current_user.id, resource_id=str(post.id), details={"slug": post.slug})
        flash(f"Blog post '{post.title}' created.", "success")
        return redirect(url_for("admin_dashboard", admin_page="blog"))

    @app.route("/admin/blog/<int:post_id>/update", methods=["POST"])
    @login_required
    def admin_blog_update(post_id):
        require_admin()
        post = db.session.get(BlogPost, post_id)
        if not post:
            abort(404)
        data = _read_blog_form()
        if not data["title"] or not data["body"]:
            flash("Title and body are required.", "danger")
            g.blog_form = data
            g.blog_edit_id = post_id
            return admin_dashboard(admin_page="blog")
        # Slug stays stable so existing links don't break.
        post.title = data["title"][:300]
        post.description = (data["description"] or None) and data["description"][:500]
        post.body = data["body"]
        post.tags = data["tags"]
        post.persona = data["persona"]
        post.author = data["author"][:120]
        post.read_minutes = data["read_minutes"]
        post.is_published = data["is_published"]
        try:
            db.session.commit()
        except SQLAlchemyError:
            db.session.rollback()
            flash("Could not update the post. Please try again.", "danger")
            return redirect(url_for("admin_dashboard", admin_page="blog", edit=post_id))
        log_audit("blog_post_updated", user_id=current_user.id, resource_id=str(post.id), details={"slug": post.slug})
        flash("Blog post updated.", "success")
        return redirect(url_for("admin_dashboard", admin_page="blog"))

    @app.route("/admin/blog/<int:post_id>/publish", methods=["POST"])
    @login_required
    def admin_blog_publish(post_id):
        require_admin()
        post = db.session.get(BlogPost, post_id)
        if not post:
            abort(404)
        post.is_published = not post.is_published
        db.session.commit()
        log_audit(
            "blog_post_publish_toggled",
            user_id=current_user.id,
            resource_id=str(post.id),
            details={"is_published": post.is_published},
        )
        flash("Post published." if post.is_published else "Post moved to drafts.", "success")
        return redirect(url_for("admin_dashboard", admin_page="blog"))

    @app.route("/admin/blog/<int:post_id>/delete", methods=["POST"])
    @login_required
    def admin_blog_delete(post_id):
        require_admin()
        post = db.session.get(BlogPost, post_id)
        if not post:
            abort(404)
        slug = post.slug
        db.session.delete(post)
        db.session.commit()
        log_audit("blog_post_deleted", user_id=current_user.id, resource_id=str(post_id), details={"slug": slug})
        flash("Blog post deleted.", "success")
        return redirect(url_for("admin_dashboard", admin_page="blog"))

    @app.route("/admin/blog/upload-image", methods=["POST"])
    @login_required
    @limiter.limit("60 per hour", methods=["POST"])
    def admin_blog_upload_image():
        """Admin-only inline image upload for blog posts. Returns JSON with a
        same-origin URL + a ready-to-paste Markdown snippet. Stored locally and
        mirrored to R2 like every other asset."""
        require_admin()
        file = request.files.get("image")
        if not file or not file.filename:
            return jsonify({"error": "No image was provided."}), 400
        ext = os.path.splitext(file.filename)[1].lower().lstrip(".")
        if ext not in ALLOWED_BLOG_IMAGE_EXTENSIONS:
            return jsonify({"error": "Unsupported type. Use PNG, JPG, WEBP, or GIF."}), 400
        if request.content_length and request.content_length > MAX_BLOG_IMAGE_BYTES + 64 * 1024:
            # Refuse before writing a huge body to disk.
            return jsonify({"error": "Image is too large (max 10 MB)."}), 400
        safe = secure_filename(file.filename) or f"image.{ext}"
        filename = f"{uuid.uuid4().hex[:12]}_{safe}"
        dest = os.path.join(app.config["BLOG_IMAGE_FOLDER"], filename)
        try:
            safe_save_file(file, dest)
        except StorageError:
            return jsonify({"error": "Could not save the image. Please try again."}), 500
        try:
            if os.path.getsize(dest) > MAX_BLOG_IMAGE_BYTES:
                os.remove(dest)
                return jsonify({"error": "Image is too large (max 10 MB)."}), 400
        except OSError:
            pass
        # The extension alone proves nothing: make sure it really is an image.
        try:
            from PIL import Image

            with Image.open(dest) as img:
                img.verify()
        except Exception:
            cleanup_file(dest)
            return jsonify({"error": "That file is not a valid image."}), 400
        mirror_file(dest, f"blog_images/{filename}")
        url = url_for("serve_blog_image", filename=filename)
        log_audit("blog_image_uploaded", user_id=current_user.id, details={"filename": filename})
        return jsonify({"url": url, "markdown": f"![]({url})"})

    @app.route("/profile")
    @login_required
    def profile():
        # Licensing is per-model (each Model3D carries its own license_type and
        # access window), so the profile no longer sells an account-level plan.
        # Upgrades/renewals happen per model from the publication detail page and
        # the expired-viewer CTA, which route through /models/<id>/upgrade/<plan>.

        # Profile statistics. PERF-2: eager-load models to avoid N+1 in the
        # Python aggregation loops below.
        # Soft-deleted projects are hidden everywhere else, so leave them out
        # of the counts too.
        user_papers = (
            active_paper_query().options(selectinload(Paper.models))
            .filter_by(user_id=current_user.id)
            .all()
        )
        paper_count = len(user_papers)
        # Licensing lives at the model level (license_type drives real AR/QR
        # access), so report the model license distribution.
        user_models = [m for p in user_papers for m in p.models]
        free_model_count = sum(1 for m in user_models if (m.license_type or "free") == "free")
        academic_model_count = sum(1 for m in user_models if m.license_type == "academic")
        extended_model_count = sum(1 for m in user_models if m.license_type == "extended_archive")
        institutional_model_count = sum(1 for m in user_models if m.license_type == "institutional")
        visibilities = [project_visibility(p) for p in user_papers]
        public_paper_count = visibilities.count("public")
        review_paper_count = visibilities.count("unlisted")
        private_paper_count = paper_count - public_paper_count - review_paper_count
        pdf_paper_count = sum(1 for p in user_papers if p.pdf_path)
        model_count = len(user_models)
        recent_payments = (
            Payment.query.filter_by(user_id=current_user.id)
            .order_by(Payment.created_at.desc())
            .limit(5)
            .all()
        )
        # BUG-3: real count of models whose AR/QR access expires within 7 days.
        soon = datetime.now(UTC) + timedelta(days=7)
        expiring_soon = 0
        for m in user_models:
            exp = m.access_expires_at
            if not exp or is_access_expired(exp):
                continue
            if exp.tzinfo is None:
                exp = exp.replace(tzinfo=UTC)
            if exp <= soon:
                expiring_soon += 1

        return render_template(
            "profile.html",
            user=current_user,
            paper_count=paper_count,
            free_model_count=free_model_count,
            academic_model_count=academic_model_count,
            extended_model_count=extended_model_count,
            institutional_model_count=institutional_model_count,
            public_paper_count=public_paper_count,
            review_paper_count=review_paper_count,
            private_paper_count=private_paper_count,
            pdf_paper_count=pdf_paper_count,
            model_count=model_count,
            expiring_soon=expiring_soon,
            has_password=bool(current_user.password_hash),
            recent_payments=recent_payments,
        )

    @app.route("/account/password", methods=["POST"])
    @login_required
    @limiter.limit("5 per hour", methods=["POST"])
    def account_change_password():
        current_pw = request.form.get("current_password") or ""
        new_pw = request.form.get("new_password") or ""
        confirm = request.form.get("confirm_password") or ""

        if not current_user.password_hash:
            flash(
                "Your account uses Google sign-in. Set a password from your Google account.",
                "warning",
            )
            return redirect(url_for("profile"))
        if not current_user.check_password(current_pw):
            flash("Current password is incorrect.", "danger")
            return redirect(url_for("profile"))
        min_length = app.config.get("PASSWORD_MIN_LENGTH", 8)
        max_length = 1024
        if len(new_pw) < min_length:
            flash(f"New password must be at least {min_length} characters.", "danger")
            return redirect(url_for("profile"))
        if len(new_pw) > max_length:
            flash(f"Password must be at most {max_length} characters.", "danger")
            return redirect(url_for("profile"))
        if new_pw != confirm:
            flash("New password and confirmation do not match.", "danger")
            return redirect(url_for("profile"))
        if new_pw == current_pw:
            flash("New password must be different from the current one.", "warning")
            return redirect(url_for("profile"))

        current_user.set_password(new_pw)
        try:
            db.session.commit()
            # Every session of the old password just ended; renew this one, and
            # its remember-me cookie when it had one.
            remembered = app.config.get("REMEMBER_COOKIE_NAME", COOKIE_NAME) in request.cookies
            login_user(current_user._get_current_object(), remember=remembered)
            log_audit("password_changed", user_id=current_user.id)
            flash("Password updated.", "success")
        except SQLAlchemyError:
            db.session.rollback()
            flash("Could not update password. Please try again.", "danger")
        return redirect(url_for("profile"))

    @app.route("/account/email", methods=["POST"])
    @login_required
    @limiter.limit("5 per hour", methods=["POST"])
    def account_change_email():
        new_email = (request.form.get("new_email") or "").strip().lower()
        password = request.form.get("current_password") or ""

        if not new_email or "@" not in new_email or len(new_email) > 120:
            flash("Please enter a valid email address.", "danger")
            return redirect(url_for("profile"))
        if new_email == (current_user.email or "").lower():
            flash("That is already your email address.", "info")
            return redirect(url_for("profile"))
        if current_user.password_hash and not current_user.check_password(password):
            flash("Current password is incorrect.", "danger")
            return redirect(url_for("profile"))
        if User.query.filter(User.email == new_email, User.id != current_user.id).first():
            flash("That email is already in use by another account.", "danger")
            return redirect(url_for("profile"))

        # SEC-5: never switch the email until the new address is verified. Send
        # a signed, time-limited confirmation link to the NEW address; the email
        # only changes when that link is opened (see account_confirm_email).
        from itsdangerous import URLSafeTimedSerializer

        serializer = URLSafeTimedSerializer(app.config["SECRET_KEY"], salt="email-change")
        token = serializer.dumps({"uid": current_user.id, "new_email": new_email})
        confirm_url = url_for("account_confirm_email", token=token, _external=True)
        from utils.email import send_email

        send_email(
            new_email,
            "Confirm your new AcademicAR email address",
            (
                "We received a request to change the email address on your "
                "AcademicAR account.\n\n"
                f"To confirm {new_email}, open this link within 1 hour:\n"
                f"{confirm_url}\n\n"
                "If you did not request this change, you can ignore this email; "
                "your current address stays active."
            ),
        )
        log_audit(
            "email_change_requested",
            user_id=current_user.id,
            details={"from": current_user.email, "to": new_email},
        )
        flash(
            f"We sent a confirmation link to {new_email}. Open it to finish "
            "changing your email. Your current address stays active until then.",
            "info",
        )
        return redirect(url_for("profile"))

    @app.route("/account/email/confirm/<token>")
    @login_required
    def account_confirm_email(token):
        from itsdangerous import BadSignature, SignatureExpired, URLSafeTimedSerializer

        serializer = URLSafeTimedSerializer(app.config["SECRET_KEY"], salt="email-change")
        try:
            data = serializer.loads(token, max_age=3600)
        except SignatureExpired:
            flash("This confirmation link has expired. Please request the change again.", "warning")
            return redirect(url_for("profile"))
        except BadSignature:
            abort(404)

        if data.get("uid") != current_user.id:
            abort(403)
        new_email = (data.get("new_email") or "").strip().lower()
        if not new_email or "@" not in new_email:
            abort(400)
        if User.query.filter(User.email == new_email, User.id != current_user.id).first():
            flash("That email is already in use by another account.", "danger")
            return redirect(url_for("profile"))

        previous = current_user.email
        current_user.email = new_email
        # The link was sent to the new address, so it is proven too.
        current_user.email_verified_at = datetime.now(UTC)
        try:
            db.session.commit()
            log_audit(
                "email_changed",
                user_id=current_user.id,
                details={"from": previous, "to": new_email},
            )
            flash("Email address confirmed and updated.", "success")
        except (IntegrityError, SQLAlchemyError):
            db.session.rollback()
            flash("Could not update email. Please try again.", "danger")
        return redirect(url_for("profile"))

    @app.route("/account/profile", methods=["POST"])
    @login_required
    @limiter.limit("10 per hour", methods=["POST"])
    def account_update_profile():
        username = (request.form.get("username") or "").strip()
        if len(username) < 2 or len(username) > 80:
            flash("Full name must be between 2 and 80 characters.", "danger")
            return redirect(url_for("profile"))

        previous = current_user.username
        current_user.username = username
        try:
            db.session.commit()
            log_audit(
                "profile_updated",
                user_id=current_user.id,
                details={"username_changed": previous != username},
            )
            flash("Profile information updated.", "success")
        except SQLAlchemyError:
            db.session.rollback()
            flash("Could not update profile information. Please try again.", "danger")
        return redirect(url_for("profile"))

    @app.route("/account/impact-report", methods=["POST"])
    @login_required
    def account_impact_report():
        current_user.impact_report_opt_out = request.form.get("impact_report") != "on"
        db.session.commit()
        flash(
            "Monthly impact emails are off." if current_user.impact_report_opt_out
            else "You will get a monthly summary of how readers use your models.",
            "success",
        )
        return redirect(url_for("profile") + "#email-preferences")

    @app.route("/account/impact-report/unsubscribe/<token>", methods=["GET", "POST"])
    def impact_report_unsubscribe(token):
        """Link from the monthly email. GET only shows a button: mail
        scanners open links, and must not unsubscribe anyone."""
        from lifecycle import user_id_from_impact_unsubscribe_token

        user = db.session.get(User, user_id_from_impact_unsubscribe_token(token) or 0)
        if user is None:
            abort(404)
        if request.method == "POST":
            user.impact_report_opt_out = True
            db.session.commit()
            log_audit("impact_report_unsubscribed", user_id=user.id)
            return render_template("impact_unsubscribe.html", done=True)
        return render_template("impact_unsubscribe.html", done=False, token=token)

    @app.route("/account/delete", methods=["POST"])
    @login_required
    @limiter.limit("3 per hour", methods=["POST"])
    def account_delete():
        confirm = (request.form.get("confirm") or "").strip()
        password = request.form.get("current_password") or ""
        if confirm != "DELETE":
            flash('Type DELETE in the confirmation box to proceed.', "danger")
            return redirect(url_for("profile"))
        if current_user.password_hash and not current_user.check_password(password):
            flash("Current password is incorrect.", "danger")
            return redirect(url_for("profile"))

        files_to_remove = []
        r2_keys = []
        for paper in current_user.papers:
            files_to_remove.extend(collect_paper_file_paths(app, paper))
            r2_keys += collect_paper_r2_keys(app, paper)

        user_id = current_user.id
        user_email = current_user.email
        own_files, own_keys = _own_slide_files(user_id)
        files_to_remove += own_files
        r2_keys += own_keys
        try:
            LibrarySlide.query.filter_by(user_id=user_id).delete()
            TalkTemplate.query.filter_by(user_id=user_id).delete()
            log_audit("account_deleted", user_id=user_id, details={"email": user_email})
            ConversionJob.query.filter_by(user_id=user_id).update({"user_id": None})
            Payment.query.filter_by(user_id=user_id).update({"user_id": None})
            AuditLog.query.filter(AuditLog.user_id == user_id, AuditLog.event_type != "account_deleted").update({"user_id": None})
            Paper.query.filter_by(deleted_by_user_id=user_id).update({"deleted_by_user_id": None})
            ProjectCollaborator.query.filter_by(user_id=user_id).delete()
            ProjectCollaborator.query.filter_by(invited_by_user_id=user_id).update({"invited_by_user_id": None})
            Model3D.query.filter_by(uploaded_by_user_id=user_id).update({"uploaded_by_user_id": None})
            # InstitutionMember.user_id is NOT NULL, so the ORM cannot null it
            # out on the User cascade (same as the admin delete path).
            InstitutionMember.query.filter_by(user_id=user_id).delete()
            db.session.delete(current_user)
            db.session.commit()
        except SQLAlchemyError:
            db.session.rollback()
            logger.exception("Account deletion failed")
            flash("Could not delete account. Please try again.", "danger")
            return redirect(url_for("profile"))

        cleanup_paths(files_to_remove)
        for key in r2_keys:
            mirror_delete(key)
        from flask_login import logout_user
        logout_user()
        flash("Your account and all associated data were permanently deleted.", "info")
        return redirect(url_for("landing"))

    @app.route("/papers/fetch-metadata", methods=["POST"])
    @login_required
    @limiter.limit("30 per hour", methods=["POST"])
    @limiter.limit("6 per minute", methods=["POST"])
    def papers_fetch_metadata():
        """API endpoint to fetch paper metadata by DOI or PMID using public APIs."""
        import urllib.request
        import urllib.parse
        import json
        import re

        data = request.get_json() or {}
        query = (data.get("query") or "").strip()

        if not query:
            return jsonify({"success": False, "error": "Query cannot be empty"}), 400

        is_pmid = query.isdigit()
        is_doi = query.startswith("10.") or "doi.org/" in query.lower()

        if not is_pmid and not is_doi:
            if re.search(r'\b10\.\d{4,9}/[-._;()/:A-Z0-9]+\b', query, re.IGNORECASE):
                is_doi = True
            else:
                return jsonify({"success": False, "error": "Please enter a valid DOI (e.g. 10.1148/radiol.210408) or PMID"}), 400

        if is_doi:
            doi = query
            doi = re.sub(r'^(https?://)?(dx\.)?doi\.org/', '', doi, flags=re.IGNORECASE)
            url = f"https://api.crossref.org/works/{urllib.parse.quote(doi)}"
            headers = {"User-Agent": f"AcademicAR/1.0 (mailto:{current_app.config.get('CONTACT_EMAIL', 'info.yolmed@gmail.com')})"}
            req = urllib.request.Request(url, headers=headers)
            try:
                with urllib.request.urlopen(req, timeout=5) as response:
                    if response.status == 200:
                        res_data = json.loads(response.read().decode('utf-8'))
                        message = res_data.get("message", {})
                        
                        titles = message.get("title", [])
                        title = titles[0] if titles else ""
                        
                        author_list = []
                        for author in message.get("author", []):
                            given = author.get("given", "")
                            family = author.get("family", "")
                            if given and family:
                                author_list.append(f"{family} {given}")
                            elif family:
                                author_list.append(family)
                        authors = ", ".join(author_list)
                        
                        year = None
                        for date_field in ["published-print", "published-online", "created"]:
                            date_parts = message.get(date_field, {}).get("date-parts", [])
                            if date_parts and date_parts[0]:
                                year = date_parts[0][0]
                                break
                        
                        abstract = message.get("abstract", "")
                        abstract = re.sub(r'<[^>]+>', '', abstract)
                        abstract = re.sub(r'\s+', ' ', abstract).strip()
                        
                        publisher = message.get("publisher", "")
                        container = message.get("container-title", [])
                        journal = container[0] if container else publisher
                        
                        return jsonify({
                            "success": True,
                            "title": title,
                            "authors": authors,
                            "year": year,
                            "abstract": abstract,
                            "institution": journal,
                            "doi": doi,
                            "pmid": ""
                        })
            except Exception as e:
                logger.error(f"Error fetching DOI {doi}: {e}")
                return jsonify({"success": False, "error": "DOI not found or service is currently unavailable"}), 404

        elif is_pmid:
            url = f"https://eutils.ncbi.nlm.nih.gov/entrez/eutils/esummary.fcgi?db=pubmed&id={query}&retmode=json"
            req = urllib.request.Request(url, headers={"User-Agent": f"AcademicAR/1.0 (mailto:{current_app.config.get('CONTACT_EMAIL', 'info.yolmed@gmail.com')})"})
            try:
                with urllib.request.urlopen(req, timeout=5) as response:
                    if response.status == 200:
                        res_data = json.loads(response.read().decode('utf-8'))
                        result = res_data.get("result", {})
                        uid_data = result.get(query, {})
                        
                        if "error" in uid_data or not uid_data.get("title"):
                            return jsonify({"success": False, "error": f"PMID {query} not found"}), 404
                        
                        title = uid_data.get("title", "")
                        
                        author_list = []
                        for author in uid_data.get("authors", []):
                            name = author.get("name", "")
                            if name:
                                author_list.append(name)
                        authors = ", ".join(author_list)
                        
                        pubdate = uid_data.get("pubdate", "")
                        year_match = re.search(r'\b(19|20)\d{2}\b', pubdate)
                        year = int(year_match.group(0)) if year_match else None
                        
                        journal = uid_data.get("source", "")
                        
                        doi = ""
                        for articleid in uid_data.get("articleids", []):
                            if articleid.get("idtype") == "doi":
                                doi = articleid.get("value", "")
                                break
                                
                        return jsonify({
                            "success": True,
                            "title": title,
                            "authors": authors,
                            "year": year,
                            "abstract": "",
                            "institution": journal,
                            "doi": doi,
                            "pmid": query
                        })
            except Exception as e:
                logger.error(f"Error fetching PMID {query}: {e}")
                return jsonify({"success": False, "error": "PMID not found or service is currently unavailable"}), 404

        return jsonify({"success": False, "error": "Could not parse query"}), 400

    @app.route("/papers/new", methods=["GET", "POST"], endpoint="paper_new")
    @app.route("/projects/new", methods=["GET", "POST"], endpoint="project_new")
    @login_required
    @limiter.limit(
        upload_rate_limit_value,
        methods=["POST"],
        exempt_when=lambda: upload_rate_limit_disabled()
        or not (
            (request.files.get("model_file") and request.files.get("model_file").filename)
            or request.form.get("upload_id")
        ),
    )
    def project_new():
        from auth import EMAIL_VERIFICATION_REQUIRED_MESSAGE, email_verification_pending

        if email_verification_pending():
            flash(EMAIL_VERIFICATION_REQUIRED_MESSAGE, "warning")
            return redirect(url_for("dashboard"))
        if request.method == "POST":
            # A model uploaded in chunks (uploads.py) arrives as ``upload_id``; resolved up
            # front so the staged file is removed whichever way this request ends.
            staged_model, staged_error = resolve_staged_upload("new_project", None)
            paper_data, paper_errors = validate_project_form(request.form)
            _article_rows, article_errors = _article_form_rows(request.form, request.files)
            paper_errors.extend(article_errors)
            material_uploads = [
                item for item in request.files.getlist("materials[]")
                if item and item.filename
            ]
            intended_plan = intended_project_plan_for_user(current_user.id)
            if material_uploads and not project_supports_feature(
                None,
                "presentation_library",
                intended_plan=intended_plan,
            ):
                paper_errors.append(
                    "PDF / PowerPoint supporting materials are disabled for your current plan."
                )
            if paper_errors:
                flash(" ".join(paper_errors), "danger")
                return render_template("paper_new.html", form=request.form)

            # Licensing is per-model (Model3D.license_type); papers carry no
            # plan/package and never expire on their own.
            paper = Paper(
                title=paper_data["title"],
                authors=paper_data["authors"],
                year=paper_data["year"],
                field=paper_data["field"],
                abstract=paper_data["abstract"],
                doi=paper_data["doi"],
                institution=paper_data["institution"],
                department=paper_data["department"],
                pmid=paper_data["pmid"],
                project_type=paper_data["project_type"],
                workflow_stage=paper_data["workflow_stage"],
                visibility=paper_data["visibility"],
                share_token=(new_project_share_token() if paper_data["visibility"] == "unlisted" else None),
                is_public=paper_data["is_public"],
                slug=make_slug(paper_data["title"]),
                user_id=current_user.id,
            )

            saved_pdf_path = None
            pdf_file = request.files.get("pdf")
            if pdf_file and pdf_file.filename:
                if not allowed_pdf(pdf_file.filename):
                    flash("Only .pdf files are accepted.", "danger")
                    return render_template("paper_new.html", form=request.form)
                pdf_filename = f"{uuid.uuid4()}_{secure_filename(pdf_file.filename)}"
                saved_pdf_path = os.path.join(app.config["PDF_FOLDER"], pdf_filename)
                try:
                    safe_save_file(pdf_file, saved_pdf_path)
                except StorageError as e:
                    flash(str(e), "danger")
                    return render_template("paper_new.html", form=request.form)
                pdf_errors = validate_pdf_file(saved_pdf_path)
                if pdf_errors:
                    cleanup_file(saved_pdf_path)
                    flash("Invalid PDF file: " + "; ".join(pdf_errors), "danger")
                    return render_template("paper_new.html", form=request.form)
                paper.pdf_path = pdf_filename

            # Persist the topic, related articles, and supporting materials in
            # one database transaction. Files are staged first and removed if
            # any validation/storage/DB step fails, so users never receive a
            # half-created topic after an invalid PowerPoint or article PDF.
            content_new_paths = []
            try:
                db.session.add(paper)
                try:
                    db.session.flush()
                except IntegrityError:
                    # A concurrent create may have claimed the preflighted slug.
                    # Retry the row inside the same all-or-nothing workflow.
                    db.session.rollback()
                    paper.slug = make_slug(f"{paper_data['title']}-{uuid.uuid4().hex[:6]}")
                    db.session.add(paper)
                    db.session.flush()
                _old_paths, article_new_paths = sync_project_articles(paper, request.form, request.files)
                content_new_paths.extend(article_new_paths)
                content_new_paths.extend(add_project_attachments(paper, request.form, request.files))
                first_article = next((article for article in paper.articles if article.title or article.authors or article.doi), None)
                if first_article:
                    # Keep old API/templates meaningful during the compatibility window.
                    paper.authors = first_article.authors
                    paper.year = first_article.year
                    paper.doi = first_article.doi
                    paper.pmid = first_article.pmid
                db.session.commit()
                for path in content_new_paths:
                    mirror_file(path, f"pdfs/{os.path.basename(path)}")
            except (StorageError, ValueError, SQLAlchemyError) as exc:
                db.session.rollback()
                cleanup_file(saved_pdf_path)
                for path in content_new_paths:
                    cleanup_file(path)
                logger.exception("Atomic project creation failed")
                flash(f"The project could not be saved: {exc}", "danger")
                return render_template("paper_new.html", form=request.form)

            # MVP §11 / §8: optional first model upload during paper creation.
            # The model upload must NOT roll back the paper on failure — the
            # user can retry from the paper detail page.
            track_event("project_created", owner_user_id=current_user.id, project_id=paper.id)
            first_model_file = request.files.get("model_file") or request.files.get("model")
            if not (first_model_file and first_model_file.filename) and (staged_model or staged_error):
                first_model_file = staged_model
            if staged_error:
                flash(f"Project saved, but the model could not be added: {staged_error}", "danger")
                return redirect(url_for("project_detail", slug=paper.slug, _anchor="add-model"))
            if first_model_file and first_model_file.filename:
                ok, message = _create_model_for_paper(
                    paper,
                    first_model_file,
                    request.files.getlist("model_companion_files"),
                    display_name=request.form.get("model_display_name"),
                    description=request.form.get("model_description"),
                    color=request.form.get("color") if request.form.get("color_enabled") == "yes" else None,
                    source_unit=request.form.get("source_unit"),
                    compliance_confirm=request.form.get("compliance_confirm"),
                    medical_preset=medical_presets_from_form(request.form),
                    medical_confirm=request.form.get("medical_confirm"),
                )
                if ok:
                    flash(message, "success")
                else:
                    # The project itself was saved; say so, so the author
                    # retries the upload instead of resubmitting the form and
                    # creating a duplicate project.
                    flash(f"Project saved, but the model could not be added: {message} Try another file below.", "danger")
                    return redirect(url_for("project_detail", slug=paper.slug, _anchor="add-model"))
            else:
                flash("Project created.", "success")
            return redirect(url_for("project_detail", slug=paper.slug))

        return render_template("paper_new.html", form={})

    @app.route("/papers/<slug>", endpoint="paper_detail")
    @app.route("/projects/<slug>", endpoint="project_detail")
    def project_detail(slug):
        paper = active_paper_query().filter_by(slug=slug).first_or_404()
        # /projects/<slug> is the editors' management page; the shareable
        # project page is /p/<slug>. Anyone else who follows a management link
        # lands on the public page (which handles private projects) instead of
        # a login wall or "Forbidden". Signed-out visitors of a project that
        # is not public still get the login page, since that may be the owner.
        if not current_user.is_authenticated:
            if project_visibility(paper) == "public":
                return redirect(url_for("paper_public", slug=paper.slug))
            return login_manager.unauthorized()
        if not can_edit_project(paper):
            return redirect(url_for("paper_public", slug=paper.slug))
        # After a paid upgrade the provider redirects here with ?upgraded=<model_id>.
        # Show a success banner; its wording is based on the model's ACTUAL access
        # state (not just the URL param) so a webhook that hasn't landed yet reads
        # as "activating" rather than a misleading hard "done".
        upgraded_model = None
        upgraded_active = False
        upgraded_id = request.args.get("upgraded")
        if upgraded_id:
            upgraded_model = next((m for m in paper.models if m.id == upgraded_id), None)
            if upgraded_model is not None:
                upgraded_active = model_access_status(upgraded_model) == "active"
                _queue_ga_purchase(upgraded_model)
        return render_template(
            "paper_detail.html",
            paper=paper,
            upgraded_model=upgraded_model,
            upgraded_active=upgraded_active,
            project_role=project_role(paper),
            talks_with_audience=heard_by_audience([a for a in paper.attachments if a.file_type == TALK_TYPE]),
        )

    @app.route("/projects/<slug>/collaborators", methods=["POST"])
    @login_required
    @require_paper_ownership
    @limiter.limit("30 per hour", methods=["POST"])
    def project_collaborator_add(slug):
        paper = active_paper_query().filter_by(slug=slug).first_or_404()
        email = (request.form.get("email") or "").strip().lower()
        target = url_for("project_detail", slug=paper.slug) + "#collaborators"
        from email_validator import EmailNotValidError, validate_email

        try:
            validate_email(email, check_deliverability=False)
        except EmailNotValidError:
            flash("Enter a valid email address.", "danger")
            return redirect(target)
        if len(email) > 120:
            flash("That email address is too long.", "danger")
            return redirect(target)
        row, outcome = add_collaborator(paper, email, current_user)
        if outcome == "self":
            flash("That is your own address; you already own this project.", "info")
        elif outcome == "exists":
            flash(f"{email} is already {'an editor' if row.user_id else 'invited'}.", "info")
        elif outcome == "limit":
            flash("This project already has the maximum number of collaborators.", "warning")
        else:
            delivered = send_collaborator_email(row, current_user)
            log_audit("project_collaborator_added", user_id=current_user.id, resource_id=str(paper.id),
                      details={"email": email, "pending": outcome == "pending"})
            if outcome == "added":
                flash(f"{email} can now edit this project.", "success")
            else:
                flash(
                    f"Invite {'emailed' if delivered else 'saved'}: {email} becomes an editor after signing up "
                    "with that address and confirming it.",
                    "success",
                )
        return redirect(target)

    @app.route("/projects/<slug>/collaborators/<int:collaborator_id>/remove", methods=["POST"])
    @login_required
    def project_collaborator_remove(slug, collaborator_id):
        """The owner removes anyone; an editor can remove themselves (leave)."""
        paper = active_paper_query().filter_by(slug=slug).first_or_404()
        row = ProjectCollaborator.query.filter_by(id=collaborator_id, paper_id=paper.id).first_or_404()
        is_owner = paper.user_id == current_user.id
        leaving = row.user_id is not None and row.user_id == current_user.id
        if not (is_owner or leaving):
            abort(403)
        email = row.email
        db.session.delete(row)
        db.session.commit()
        log_audit("project_collaborator_removed", user_id=current_user.id, resource_id=str(paper.id),
                  details={"email": email, "left": leaving})
        if leaving:
            flash(f"You left \"{paper.title}\".", "success")
            return redirect(url_for("dashboard"))
        flash(f"{email} can no longer edit this project.", "success")
        return redirect(url_for("project_detail", slug=paper.slug) + "#collaborators")

    @app.route("/projects/<slug>/models/order", methods=["POST"])
    @login_required
    def project_models_order(slug):
        """Save the editors' order of the project's models (owner or editor).
        The public /p/<slug> page and the management page list them in it."""
        paper = active_paper_query().filter_by(slug=slug).first_or_404()
        if not can_edit_project(paper):
            abort(403)
        payload = request.get_json(silent=True) or {}
        order = payload.get("order")
        if not isinstance(order, list) or not all(isinstance(i, str) for i in order):
            return jsonify({"ok": False, "error": "Send the model ids in their new order."}), 400
        models_by_id = {m.id: m for m in paper.models}
        if len(order) != len(set(order)) or set(order) - set(models_by_id):
            return jsonify({"ok": False, "error": "The list does not match this project's models."}), 400
        # Models missing from the list (e.g. uploaded meanwhile) keep their
        # current relative order after the listed ones.
        rest = [m.id for m in paper.models if m.id not in set(order)]
        for index, model_id in enumerate(order + rest):
            models_by_id[model_id].sort_index = index
        db.session.commit()
        return jsonify({"ok": True})

    @app.route("/projects/<slug>/visibility", methods=["POST"])
    @login_required
    @require_paper_ownership
    def project_visibility_update(slug):
        """One-click visibility switch from the project page's share panel."""
        paper = active_paper_query().filter_by(slug=slug).first_or_404()
        visibility = (request.form.get("visibility") or "").strip().lower()
        if visibility not in PROJECT_VISIBILITIES:
            flash("Invalid visibility option.", "danger")
            return redirect(url_for("project_detail", slug=paper.slug))
        previous_visibility = project_visibility(paper)
        paper.visibility = visibility
        paper.is_public = visibility == "public"
        if visibility == "unlisted" and not paper.share_token:
            paper.share_token = new_project_share_token()
        if visibility != previous_visibility:
            invalidate_paper_qr(paper)
        try:
            db.session.commit()
        except SQLAlchemyError:
            db.session.rollback()
            flash("Visibility could not be changed. Please try again.", "danger")
            return redirect(url_for("project_detail", slug=paper.slug))
        log_audit(
            "paper_visibility_changed",
            user_id=current_user.id,
            resource_id=str(paper.id),
            details={"from": previous_visibility, "to": visibility},
        )
        flash(
            {
                "private": "Project is private. Only you can open its links.",
                "unlisted": "Review link is on. Anyone with the link or QR can open the project.",
                "public": "Project is public. Anyone can open its links and QR codes.",
            }[visibility],
            "success",
        )
        return redirect(url_for("project_detail", slug=paper.slug))

    @app.route("/papers/<slug>/edit", methods=["GET", "POST"], endpoint="paper_edit")
    @app.route("/projects/<slug>/edit", methods=["GET", "POST"], endpoint="project_edit")
    @login_required
    @require_paper_editor
    def project_edit(slug):
        paper = active_paper_query().filter_by(slug=slug).first_or_404()

        if request.method == "POST":
            paper_data, paper_errors = validate_project_form(request.form)
            material_uploads = [
                item for item in request.files.getlist("materials[]")
                if item and item.filename
            ]
            if material_uploads and not project_supports_feature(paper, "presentation_library"):
                paper_errors.append(
                    "PDF / PowerPoint supporting materials are disabled for this project's plan."
                )
            if paper_errors:
                flash(" ".join(paper_errors), "danger")
                return render_template("paper_new.html", form=request.form, paper=paper, mode="edit")

            paper.title = paper_data["title"]
            paper.authors = paper_data["authors"]
            paper.year = paper_data["year"]
            paper.field = paper_data["field"]
            paper.abstract = paper_data["abstract"]
            paper.doi = paper_data["doi"]
            paper.institution = paper_data["institution"]
            paper.department = paper_data["department"]
            paper.pmid = paper_data["pmid"]
            paper.project_type = paper_data["project_type"]
            paper.workflow_stage = paper_data["workflow_stage"]
            previous_visibility = project_visibility(paper)
            if paper.user_id != current_user.id:
                # Visibility is the owner's call; editors keep it as is.
                paper_data["visibility"] = previous_visibility
                paper_data["is_public"] = previous_visibility == "public"
            paper.visibility = paper_data["visibility"]
            if paper.visibility == "unlisted" and not paper.share_token:
                paper.share_token = new_project_share_token()
            paper.is_public = paper_data["is_public"]
            if paper.visibility != previous_visibility:
                # The printed project QR encodes /p/<slug> or /share/<token>
                # depending on visibility; drop the cached image so it is
                # regenerated for the new URL instead of leading to a 404.
                invalidate_paper_qr(paper)

            saved_pdf_path = None
            old_pdf_path = None
            pdf_file = request.files.get("pdf")
            if pdf_file and pdf_file.filename:
                if not allowed_pdf(pdf_file.filename):
                    flash("Only .pdf files are accepted.", "danger")
                    return render_template("paper_new.html", form=request.form, paper=paper, mode="edit")
                pdf_filename = f"{uuid.uuid4()}_{secure_filename(pdf_file.filename)}"
                saved_pdf_path = os.path.join(app.config["PDF_FOLDER"], pdf_filename)
                try:
                    safe_save_file(pdf_file, saved_pdf_path)
                except StorageError as e:
                    flash(str(e), "danger")
                    return render_template("paper_new.html", form=request.form, paper=paper, mode="edit")
                pdf_errors = validate_pdf_file(saved_pdf_path)
                if pdf_errors:
                    cleanup_file(saved_pdf_path)
                    flash("Invalid PDF file: " + "; ".join(pdf_errors), "danger")
                    return render_template("paper_new.html", form=request.form, paper=paper, mode="edit")
                if paper.pdf_path:
                    old_pdf_path = os.path.join(app.config["PDF_FOLDER"], os.path.basename(paper.pdf_path))
                paper.pdf_path = pdf_filename
            elif request.form.get("delete_pdf") == "1":
                if paper.pdf_path:
                    old_pdf_path = os.path.join(app.config["PDF_FOLDER"], os.path.basename(paper.pdf_path))
                    paper.pdf_path = None

            content_old_paths, content_new_paths = [], []
            try:
                article_old, article_new = sync_project_articles(paper, request.form, request.files)
                content_old_paths.extend(article_old)
                content_new_paths.extend(article_new)
                content_new_paths.extend(add_project_attachments(paper, request.form, request.files))
                first_article = next((article for article in paper.articles if article.title or article.authors or article.doi), None)
                paper.authors = first_article.authors if first_article else None
                paper.year = first_article.year if first_article else None
                paper.doi = first_article.doi if first_article else None
                paper.pmid = first_article.pmid if first_article else None
                slug_changed = refresh_paper_slug(paper)
                db.session.commit()
                if slug_changed:
                    # The project QR encodes /p/<slug>; regenerate it for the
                    # new slug (the old one keeps redirecting).
                    invalidate_paper_qr(paper)
                log_audit("paper_updated", user_id=current_user.id, resource_id=str(paper.id))
                track_event("project_updated", owner_user_id=current_user.id, project_id=paper.id)
            except (StorageError, ValueError, SQLAlchemyError) as exc:
                db.session.rollback()
                cleanup_file(saved_pdf_path)
                for path in content_new_paths:
                    cleanup_file(path)
                logger.exception("Paper update failed")
                flash(f"The project could not be updated: {exc}", "danger")
                return render_template("paper_new.html", form=request.form, paper=paper, mode="edit")

            cleanup_file(old_pdf_path)
            for path in content_old_paths:
                cleanup_file(path)
            for path in content_new_paths:
                mirror_file(path, f"pdfs/{os.path.basename(path)}")
            flash("Project updated.", "success")
            return redirect(url_for("project_detail", slug=paper.slug))

        form = {
            "title": paper.title or "",
            "authors": paper.authors or "",
            "year": paper.year or "",
            "field": paper.field or "",
            "institution": paper.institution or "",
            "department": paper.department or "",
            "doi": paper.doi or "",
            "pmid": paper.pmid or "",
            "abstract": paper.abstract or "",
            "project_type": paper.project_type or "research_project",
            "workflow_stage": paper.workflow_stage or "in_progress",
            "visibility": paper.visibility or ("public" if paper.is_public else "private"),
        }
        return render_template("paper_new.html", form=form, paper=paper, mode="edit")

    @app.route("/papers/<slug>/upload-pdf", methods=["POST"])
    @login_required
    @require_paper_editor
    def paper_upload_pdf(slug):
        paper = active_paper_query().filter_by(slug=slug).first()
        if not paper:
            return jsonify({"success": False, "error": "Publication not found"}), 404
            
        pdf_file = request.files.get("pdf")
        if not pdf_file or not pdf_file.filename:
            return jsonify({"success": False, "error": "No file uploaded"}), 400
            
        if not allowed_pdf(pdf_file.filename):
            return jsonify({"success": False, "error": "Only .pdf files are accepted"}), 400
            
        pdf_filename = f"{uuid.uuid4()}_{secure_filename(pdf_file.filename)}"
        saved_pdf_path = os.path.join(app.config["PDF_FOLDER"], pdf_filename)
        
        try:
            safe_save_file(pdf_file, saved_pdf_path)
        except StorageError as e:
            return jsonify({"success": False, "error": str(e)}), 500
            
        pdf_errors = validate_pdf_file(saved_pdf_path)
        if pdf_errors:
            cleanup_file(saved_pdf_path)
            return jsonify({"success": False, "error": "Invalid PDF file: " + "; ".join(pdf_errors)}), 400
            
        old_pdf_path = None
        if paper.pdf_path:
            old_pdf_path = os.path.join(app.config["PDF_FOLDER"], os.path.basename(paper.pdf_path))
            
        try:
            paper.pdf_path = pdf_filename
            db.session.commit()
            log_audit("paper_pdf_uploaded", user_id=current_user.id, resource_id=str(paper.id))
            mirror_file(saved_pdf_path, f"pdfs/{pdf_filename}")
        except SQLAlchemyError:
            db.session.rollback()
            cleanup_file(saved_pdf_path)
            logger.exception("Ajax PDF upload failed")
            return jsonify({"success": False, "error": "Database error while updating publication"}), 500

        cleanup_file(old_pdf_path)
        return jsonify({"success": True, "pdf_url": url_for("paper_public_pdf", slug=paper.slug)})

    @app.route("/papers/<slug>/delete-pdf", methods=["POST"])
    @login_required
    @require_paper_ownership
    def paper_delete_pdf_ajax(slug):
        paper = active_paper_query().filter_by(slug=slug).first()
        if not paper:
            return jsonify({"success": False, "error": "Publication not found"}), 404

        if not paper.pdf_path:
            return jsonify({"success": False, "error": "No PDF attached to this publication"}), 400

        old_pdf_path = os.path.join(app.config["PDF_FOLDER"], os.path.basename(paper.pdf_path))
        try:
            paper.pdf_path = None
            db.session.commit()
            cleanup_file(old_pdf_path)
            log_audit("paper_pdf_deleted", user_id=current_user.id, resource_id=str(paper.id))
            return jsonify({"success": True})
        except Exception as e:
            db.session.rollback()
            logger.exception("Paper PDF deletion failed")
            return jsonify({"success": False, "error": "Could not delete PDF"}), 500

    @app.route("/projects/<slug>/attachments/<int:attachment_id>/delete", methods=["POST"])
    @login_required
    @require_paper_ownership
    def project_attachment_delete(slug, attachment_id):
        project = active_paper_query().filter_by(slug=slug).first_or_404()
        attachment = ProjectAttachment.query.filter_by(id=attachment_id, project_id=project.id).first_or_404()
        paths = talk_media_paths(attachment.id)
        is_talk = attachment.file_type == TALK_TYPE
        back = url_for("project_detail", slug=slug, _anchor="talks") if is_talk else url_for("project_edit", slug=slug)
        if attachment.source_path:  # a talk made from scratch has no file
            paths.append(os.path.join(app.config["PDF_FOLDER"], os.path.basename(attachment.source_path)))
        if attachment.preview_pdf_path and attachment.preview_pdf_path != attachment.source_path:
            paths.append(os.path.join(app.config["PDF_FOLDER"], os.path.basename(attachment.preview_pdf_path)))
        db.session.delete(attachment)
        try:
            db.session.commit()
        except SQLAlchemyError:
            db.session.rollback()
            flash("Could not remove the supporting material.", "danger")
            return redirect(back)
        for path in paths:
            cleanup_file(path)
            mirror_delete(f"pdfs/{os.path.basename(path)}")
        log_audit("project_attachment_deleted", user_id=current_user.id, resource_id=str(attachment_id))
        flash("Presentation deleted." if is_talk else "Supporting material removed.", "success")
        return redirect(back)

    @app.route("/papers/<slug>/delete", methods=["POST"])
    @login_required
    @require_paper_ownership
    def paper_delete(slug):
        paper = active_paper_query().filter_by(slug=slug).first_or_404()
        paper_id = paper.id
        previous_visibility = project_visibility(paper)
        try:
            paper.status = "deleted"
            # Deleted projects are private, like the admin delete; the previous
            # visibility is kept in the audit trail so admin_paper_restore can
            # bring it back.
            paper.is_public = False
            paper.visibility = "private"
            paper.deleted_at = datetime.now(UTC)
            paper.deleted_by_user_id = current_user.id
            db.session.commit()
            log_audit(
                "paper_deleted",
                user_id=current_user.id,
                resource_id=str(paper_id),
                details={"soft_deleted": True, "title": paper.title, "visibility": previous_visibility},
            )
        except SQLAlchemyError:
            db.session.rollback()
            logger.exception("Paper delete failed")
            flash("The project could not be deleted. Please try again.", "danger")
            return redirect(url_for("project_detail", slug=slug))
        flash("Project deleted.", "info")
        return redirect(url_for("dashboard"))

    @app.route("/papers/<slug>/upload-model", methods=["POST"])
    @login_required
    @limiter.limit(upload_rate_limit_value, methods=["POST"], exempt_when=upload_rate_limit_disabled)
    @require_paper_editor
    def upload_model(slug):
        from auth import EMAIL_VERIFICATION_REQUIRED_MESSAGE, email_verification_pending

        paper = active_paper_query().filter_by(slug=slug).first_or_404()
        if email_verification_pending():
            flash(EMAIL_VERIFICATION_REQUIRED_MESSAGE, "warning")
            return redirect(url_for("project_detail", slug=slug))
        file = request.files.get("file") or request.files.get("model_file")
        if not file or not file.filename:
            # Chunked upload (uploads.py): the file is already staged on the server.
            file, staged_error = resolve_staged_upload("paper", slug)
            if staged_error:
                flash(staged_error, "danger")
                return redirect(url_for("project_detail", slug=slug))
        if not file or not file.filename:
            flash("No file selected.", "danger")
            return redirect(url_for("project_detail", slug=slug))

        ok, message = _create_model_for_paper(
            paper,
            file,
            request.files.getlist("companion_files"),
            display_name=request.form.get("display_name"),
            description=request.form.get("description"),
            color=request.form.get("color") if request.form.get("color_enabled") == "yes" else None,
            source_unit=request.form.get("source_unit"),
            compliance_confirm=request.form.get("compliance_confirm"),
            medical_preset=medical_presets_from_form(request.form),
            medical_confirm=request.form.get("medical_confirm"),
        )
        flash(message, "success" if ok else "danger")
        return redirect(url_for("project_detail", slug=slug))

    # NOTE: there is intentionally no owner-facing "change my model's license"
    # route. Licenses are paid upgrades only (see upgrade_model_license ->
    # provider checkout); an admin can still override a model's tier for free via
    # admin_model_license_update (/admin/models/<id>/license). Re-adding a
    # self-serve free license change here would bypass the payment flow.

    @app.route("/models/<model_id>/replace", methods=["POST"])
    @login_required
    @limiter.limit(upload_rate_limit_value, methods=["POST"], exempt_when=upload_rate_limit_disabled)
    @require_model_editor
    def model_replace(model_id):
        """Replace the model's source file while preserving its model_id,
        public_id, QR code, and resolver URL. The previous working GLB is
        kept on disk until the new conversion succeeds (atomic swap)."""
        model = db.session.get(Model3D, model_id)
        if not model:
            abort(404)
        file = request.files.get("file") or request.files.get("model_file")
        if not file or not file.filename:
            # Chunked upload (uploads.py): the file is already staged on the server.
            file, staged_error = resolve_staged_upload("model", model_id)
            if staged_error:
                flash(staged_error, "danger")
                return redirect(url_for("model_edit", model_id=model.id))
        if not file or not file.filename:
            flash("No replacement file selected.", "danger")
            return redirect(url_for("project_detail", slug=model.paper.slug))
        if not allowed_model(file.filename):
            flash(ALLOWED_MODEL_FILES_MESSAGE, "danger")
            return redirect(url_for("project_detail", slug=model.paper.slug))
        is_medical_upload = model_upload_extension(file.filename) in MEDICAL_MODEL_EXTENSIONS
        if is_medical_upload:
            error = medical_upload_error(request.form.get("medical_confirm"))
            if error:
                flash(error, "danger")
                return redirect(url_for("model_edit", model_id=model.id))
        if request.form.get("compliance_confirm") != "yes":
            flash(
                "You must reconfirm anonymization, rights, and ethics responsibility before replacing the model.",
                "danger",
            )
            return redirect(url_for("project_detail", slug=model.paper.slug))

        original_name = secure_filename(file.filename)
        upload_ext = model_upload_extension(original_name)
        source_format = "step" if upload_ext in STEP_MODEL_EXTENSIONS else upload_ext
        if is_medical_upload:
            # The user's filename may carry patient data: never store or show it.
            original_name = medical_neutral_name(original_name)
        next_version = (model.version or 1) + 1

        # Stage upload in a temporary scratch dir so the previous source files
        # are kept intact until the new version is committed. Raw scans are
        # staged outside UPLOAD_FOLDER so backups never include them.
        upload_dir = os.path.join(
            app.config["MEDICAL_STAGING_FOLDER"] if is_medical_upload else app.config["UPLOAD_FOLDER"],
            f"_replace_{uuid.uuid4().hex}",
        )
        if _upload_space_is_short(
            os.path.dirname(upload_dir), medical=is_medical_upload, what="model replacement",
            staged_bytes=getattr(file, "staged_bytes", 0),
        ):
            flash(STORAGE_FULL_MESSAGE, "danger")
            return redirect(url_for("project_detail", slug=model.paper.slug))
        source_path = os.path.join(upload_dir, original_name)
        try:
            os.makedirs(upload_dir, exist_ok=True)
            safe_save_file(file, source_path)
        except (StorageError, OSError) as e:
            cleanup_dir(upload_dir)
            flash(_storage_failure_message(e), "danger")
            return redirect(url_for("project_detail", slug=model.paper.slug))

        # OBJ companions live alongside the source so the converter can resolve
        # MTL / texture references from the same directory.
        if source_format == "obj":
            try:
                save_companion_files(
                    request.files.getlist("companion_files"),
                    upload_dir,
                    COMPANION_FILE_EXTENSIONS,
                )
            except (StorageError, OSError) as e:
                cleanup_dir(upload_dir)
                flash(_storage_failure_message(e), "danger")
                return redirect(url_for("project_detail", slug=model.paper.slug))

        medical_preset = None
        if is_medical_upload:
            source_format, medical_preset, error = inspect_medical_upload(
                source_path, original_name, os.path.getsize(source_path), medical_presets_from_form(request.form)
            )
            size_error = error or custom_threshold_error(medical_preset, model.license_type)
        else:
            step_errors = validate_step_file(source_path) if source_format == "step" else []
            size_error = ("Invalid STEP file: " + "; ".join(step_errors)) if step_errors else (
                model_file_limit_error(os.path.getsize(source_path), model.license_type)
            )
        if size_error:
            cleanup_dir(upload_dir)
            flash(size_error, "danger")
            return redirect(url_for("project_detail", slug=model.paper.slug))

        # An institution-funded model may not grow past the contract's
        # storage quota by swapping in a larger file. Raw scans are skipped:
        # only the resulting GLB is stored and its size is not known yet.
        funding = model.institution if model.license_type == "institutional" else None
        if funding is not None and funding.quota_storage_bytes is not None and not is_medical_upload:
            _count, bytes_used = institution_usage(funding.id)
            growth = os.path.getsize(source_path) - (model.file_size or 0)
            if growth > 0 and bytes_used + growth > funding.quota_storage_bytes:
                cleanup_dir(upload_dir)
                flash(
                    f"This file would exceed {funding.name}'s storage quota. Ask your institution admin "
                    "to raise it, or upload a smaller file.",
                    "danger",
                )
                return redirect(url_for("model_edit", model_id=model.id))

        # Archive the new source under uploads/<model_id>/v<n>/ so we have a
        # tamper-evident trail of every replacement attempt. Raw medical scans
        # are not archived (or mirrored offsite): they are deleted once converted.
        if is_medical_upload:
            archived_source = source_path
        else:
            archive_dir = os.path.join(app.config["UPLOAD_FOLDER"], model.id, f"v{next_version}")
            archive_existed = os.path.isdir(archive_dir)
            try:
                archived_source = archive_source_file(model, source_path, next_version, app)
            except OSError as e:
                cleanup_dir(upload_dir)
                if not archive_existed:
                    cleanup_dir(archive_dir)
                flash(_storage_failure_message(e), "danger")
                return redirect(url_for("project_detail", slug=model.paper.slug))

        version_row = ModelVersion(
            model_id=model.id,
            version_number=next_version,
            source_path=archived_source,
            glb_path=model.glb_path,
            source_format=source_format,
            file_size=os.path.getsize(archived_source),
            material_color=model.appearance_color,
            storage_provider=model.storage_provider,
            storage_key=model.storage_key,
            status="queued",
        )
        db.session.add(version_row)
        # Optimistically update bookkeeping that survives a failed replace —
        # original_filename and version are about *which* source we tried, not
        # the currently-active GLB. process_model_upload_job() rolls these
        # back via mark_model_failed() if conversion fails (see test).
        model.original_filename = original_name
        if is_medical_upload and not model.display_name:
            model.display_name = MEDICAL_DEFAULT_NAMES[source_format]
        model.original_source_path = archived_source
        model.current_source_path = archived_source
        model.source_format = source_format
        if source_format in EMBEDDED_UNIT_FORMATS:
            model.source_unit = "embedded"
        model.version = next_version
        model.replaced_at = datetime.now(UTC)
        model.replacement_status = "replacement_processing"
        model.replacement_error = None
        model.processing_progress = 0
        model.processing_stage = QUEUED_STAGE
        db.session.commit()

        glb_path = model.glb_path
        usdz_path = os.path.join(os.path.dirname(glb_path), "model.usdz")
        job_kwargs = {
            "model_id": model.id,
            "upload_dir": upload_dir,
            "converted_dir": os.path.dirname(glb_path),
            "source_path": archived_source,
            "glb_path": glb_path,
            "usdz_path": usdz_path,
            "source_format": source_format,
            "color": model.appearance_color,
            "source_unit": model.source_unit or "embedded",
            "is_replacement": True,
            "version_id": version_row.id,
        }
        if medical_preset:
            job_kwargs["medical_preset"] = medical_preset
        enqueue_conversion_job(app, model=model, job_kwargs=job_kwargs, job_type="model_replace")

        # Reload after job (synchronous in TESTING) to surface its outcome.
        db.session.refresh(model)
        if model.processing_status == "replacement_failed":
            flash(
                f"Replacement failed: {model.replacement_error or 'conversion error'}. "
                "The previous model is still active.",
                "warning",
            )
        elif model.replacement_status == "replacement_processing":
            # Production: the worker has only queued it so far.
            flash(
                "Replacement uploaded and processing. The current version stays live until it is ready.",
                "info",
            )
        else:
            flash("Model file replaced.", "success")
        if not is_medical_upload:
            # A queued raw scan is still read by the worker, which deletes it.
            cleanup_dir(upload_dir)
        return redirect(url_for("project_detail", slug=model.paper.slug))

    @app.route("/models/<model_id>/appearance", methods=["POST"])
    @login_required
    @require_model_editor
    def model_appearance_update(model_id):
        """Update appearance (solid color) while preserving model_id, public_id,
        QR code, resolver URL, and the underlying GLB on failure."""
        model = db.session.get(Model3D, model_id)
        if not model:
            abort(404)
        # Return to wherever the form was submitted from (e.g. the paper's model
        # registry) when a safe same-site path is provided, else the model page.
        next_url = request.form.get("next") or ""
        dest = next_url if (next_url.startswith("/") and not next_url.startswith("//")) else url_for("model_edit", model_id=model.id)
        form_tracks_changes = "color_changed" in request.form or "finish_changed" in request.form
        if model_has_layers(model) and (not form_tracks_changes or request.form.get("color_changed") == "1"):
            # One colour on every material would wipe the per-layer colours.
            flash("Colours are set per layer. Use the Layers card to recolour this model.", "danger")
            return redirect(dest)
        ok, message, category, changes = _apply_model_appearance_change(model, request.form)
        if ok:
            log_audit("model_appearance_updated", user_id=current_user.id, resource_id=model_id, details=changes)
        flash(message, category)
        return redirect(dest)

    @app.route("/models/<model_id>/viewer-color", methods=["POST"])
    @login_required
    @require_model_editor
    def model_viewer_color(model_id):
        """Owner-only: bake a solid color chosen in the viewer into the model.

        Sets ``baseColorFactor`` on every material — the persistent twin of the
        viewer's live ``setBaseColorFactor`` preview — so the saved GLB matches
        what the owner previewed for textured and untextured models alike, then
        enqueues a worker job to regenerate the iOS USDZ from the recolored GLB
        so Quick Look matches. Returns JSON for the viewer's fetch() call."""
        model = db.session.get(Model3D, model_id)
        if not model:
            abort(404)
        if not plan_supports_feature(model.license_type, "medical_colors"):
            return jsonify({"ok": False, "error": "Medical colours are disabled for this plan."}), 403
        if model_has_layers(model):
            return jsonify({"ok": False, "error": "Colours are set per layer for this model."}), 400
        data = request.get_json(silent=True) or {}
        color = (data.get("color") or "").strip()
        if HEX_COLOR_PATTERN.fullmatch(color) is None:
            return jsonify({"ok": False, "error": "Provide a valid hex color (#RRGGBB)."}), 400
        ok, message = _bake_viewer_color(model, color)
        if not ok:
            return jsonify({"ok": False, "error": message}), 400
        log_audit("model_viewer_color_updated", user_id=current_user.id, resource_id=model_id, details={"color": color})
        # GLB now carries the color (web / desktop / Android AR). Regenerate the
        # iOS USDZ in the worker (Blender is heavy) so Quick Look matches too.
        usdz_path = os.path.join(app.config["CONVERTED_FOLDER"], model.id, "model.usdz")
        try:
            enqueue_conversion_job(
                app,
                model=model,
                job_kwargs={"model_id": model.id, "glb_path": model.glb_path, "usdz_path": usdz_path},
                job_type="usdz_regen",
            )
        except SQLAlchemyError:
            db.session.rollback()
            # The color is already saved to the GLB; a failed USDZ enqueue only
            # delays the iOS companion refresh, so don't fail the whole request.
            logger.exception("Could not enqueue USDZ regen after viewer recolor for %s", model_id)
        return jsonify({"ok": True, "message": "Color saved to the model. Updating the AR file…"})

    @app.route("/models/<model_id>/rescale", methods=["POST"])
    @login_required
    @require_model_editor
    def model_rescale(model_id):
        """Rescale the GLB so its longest dimension matches the user-specified cm value."""
        model = db.session.get(Model3D, model_id)
        if not model:
            abort(404)
        target_cm_raw = request.form.get("target_longest_cm", "").strip()
        try:
            target_cm = float(target_cm_raw)
        except (ValueError, TypeError):
            flash("Enter a valid number for the target dimension.", "danger")
            return redirect(url_for("model_edit", model_id=model.id))
        if target_cm <= 0:
            flash("Target dimension must be greater than 0 cm.", "danger")
            return redirect(url_for("model_edit", model_id=model.id))

        glb_path = model.glb_path
        ensure_local(glb_path, f"converted/{model_id}/model.glb")
        backup_path = glb_path + ".rescale.bak"
        try:
            if os.path.exists(glb_path):
                shutil.copy2(glb_path, backup_path)
            try:
                import re as _re

                from converters.glb_scale import apply_uniform_scale

                # The stored GLB is Draco-compressed (trimesh can't read its
                # geometry), so derive the current longest dimension from the
                # cached dimensions_cm — set at upload from the uncompressed mesh
                # and kept current after each rescale. Accessor min/max would
                # ignore the existing scale node, so it is only a last resort.
                current_vals = [float(v) for v in _re.findall(r"[\d.]+", model.dimensions_cm or "")]
                if not current_vals:
                    measured = compute_glb_dimensions_cm(glb_path)
                    current_vals = [float(v) for v in _re.findall(r"[\d.]+", measured or "")]
                current_longest_cm = max(current_vals) if current_vals else 0.0
                if current_longest_cm <= 0:
                    raise ValueError("Cannot determine current model size")
                scale_factor = target_cm / current_longest_cm
                if not apply_uniform_scale(glb_path, scale_factor):
                    raise ValueError("Could not apply scale to GLB")
                # Scale the cached dimensions to match (avoids re-measuring the
                # Draco geometry, which trimesh cannot read).
                model.dimensions_cm = (
                    " x ".join(f"{v * scale_factor:.1f}" for v in current_vals) + " cm"
                )
            except Exception:
                logger.exception("Rescale failed; restoring backup")
                if os.path.exists(backup_path):
                    shutil.copy2(backup_path, glb_path)
                flash("Rescale failed. The previous model is still active.", "warning")
                return redirect(url_for("model_edit", model_id=model.id))

            # Regenerate the iOS USDZ from the rescaled GLB so AR Quick Look
            # matches the new size — otherwise iOS keeps the old (giant) scale.
            usdz_path = os.path.join(os.path.dirname(glb_path), "model.usdz")
            usdz_ok = False
            try:
                usdz_ok = convert_glb_to_usdz(glb_path, usdz_path)
            except Exception:
                logger.exception("USDZ regeneration after rescale failed; iOS AR may keep old scale")

            poster_png = os.path.join(os.path.dirname(glb_path), "poster.png")
            if generate_poster(glb_path, poster_png):
                model.poster_path = poster_png
            db.session.commit()
            requeue_layer_metrics(app, model)
            requeue_scene_ar(app, model)
            # Re-mirror the rescaled GLB, USDZ, and refreshed poster to R2.
            mirror_file(glb_path, f"converted/{model_id}/model.glb")
            if usdz_ok and os.path.exists(usdz_path):
                mirror_file(usdz_path, f"converted/{model_id}/model.usdz")
            if model.poster_path:
                mirror_file(poster_png, f"converted/{model_id}/poster.png")
            log_audit(
                "model_rescaled",
                user_id=current_user.id,
                resource_id=model_id,
                details={"target_cm": target_cm},
            )
            flash(f"Model rescaled to {target_cm} cm (longest dimension).", "success")
        except SQLAlchemyError:
            db.session.rollback()
            if os.path.exists(backup_path):
                try:
                    shutil.copy2(backup_path, glb_path)
                except OSError:
                    logger.exception("Failed to restore rescale backup after DB error")
            flash("Rescale could not be saved.", "danger")
        finally:
            if os.path.exists(backup_path):
                cleanup_file(backup_path)
        return redirect(url_for("model_edit", model_id=model.id))

    @app.route("/models/<model_id>/change-unit", methods=["POST"])
    @login_required
    @require_model_editor
    def model_change_unit(model_id):
        """Re-interpret the model's source unit (mm/cm/m), rescaling the GLB by
        the ratio between the old and new unit. For STL/OBJ models that declared
        a unit at upload — the user can fix a wrong choice here."""
        model = db.session.get(Model3D, model_id)
        if not model:
            abort(404)
        units = {"mm": 0.001, "cm": 0.01, "m": 1.0}
        new_unit = (request.form.get("source_unit") or "").strip().lower()
        old_unit = (model.source_unit or "").strip().lower()
        if new_unit not in units:
            flash("Choose a valid unit (mm, cm, or m).", "danger")
            return redirect(url_for("model_edit", model_id=model.id))
        if old_unit not in units:
            flash("Unit change is only available for STL/OBJ models that declared a unit. Use “Resize model” to set the exact size instead.", "warning")
            return redirect(url_for("model_edit", model_id=model.id))
        if new_unit == old_unit:
            flash(f"The model is already in {new_unit}.", "info")
            return redirect(url_for("model_edit", model_id=model.id))

        factor = units[new_unit] / units[old_unit]
        glb_path = model.glb_path
        ensure_local(glb_path, f"converted/{model_id}/model.glb")
        backup_path = glb_path + ".unit.bak"
        try:
            if os.path.exists(glb_path):
                shutil.copy2(glb_path, backup_path)
            try:
                import re as _re

                from converters.glb_scale import apply_uniform_scale

                if not apply_uniform_scale(glb_path, factor):
                    raise ValueError("Could not apply scale to GLB")
                vals = [float(v) for v in _re.findall(r"[\d.]+", model.dimensions_cm or "")]
                if vals:
                    model.dimensions_cm = " x ".join(f"{v * factor:.1f}" for v in vals) + " cm"
                model.source_unit = new_unit
            except Exception:
                logger.exception("Unit change failed; restoring backup")
                if os.path.exists(backup_path):
                    shutil.copy2(backup_path, glb_path)
                flash("Unit change failed. The previous model is still active.", "warning")
                return redirect(url_for("model_edit", model_id=model.id))

            usdz_path = os.path.join(os.path.dirname(glb_path), "model.usdz")
            usdz_ok = False
            try:
                usdz_ok = convert_glb_to_usdz(glb_path, usdz_path)
            except Exception:
                logger.exception("USDZ regeneration after unit change failed")
            poster_png = os.path.join(os.path.dirname(glb_path), "poster.png")
            if generate_poster(glb_path, poster_png):
                model.poster_path = poster_png
            db.session.commit()
            requeue_layer_metrics(app, model)
            requeue_scene_ar(app, model)
            mirror_file(glb_path, f"converted/{model_id}/model.glb")
            if usdz_ok and os.path.exists(usdz_path):
                mirror_file(usdz_path, f"converted/{model_id}/model.usdz")
            if model.poster_path:
                mirror_file(poster_png, f"converted/{model_id}/poster.png")
            log_audit(
                "model_unit_changed",
                user_id=current_user.id,
                resource_id=model_id,
                details={"from": old_unit, "to": new_unit},
            )
            flash(f"Source unit changed to {new_unit}.", "success")
        except SQLAlchemyError:
            db.session.rollback()
            if os.path.exists(backup_path):
                try:
                    shutil.copy2(backup_path, glb_path)
                except OSError:
                    logger.exception("Failed to restore unit-change backup after DB error")
            flash("Could not change the unit.", "danger")
        finally:
            if os.path.exists(backup_path):
                cleanup_file(backup_path)
        return redirect(url_for("model_edit", model_id=model.id))

    @app.route("/models/<model_id>/annotations", methods=["GET"])
    def model_annotations_list(model_id):
        """Public JSON endpoint: returns annotations for a model."""
        if not is_uuid(model_id):
            abort(404)
        model = db.session.get(Model3D, model_id)
        if not model:
            abort(404)
        if not _paper_visible_to_request(model.paper) or not model_open_to_request(model):
            abort(404)
        if not plan_supports_feature(model.license_type, "annotations"):
            return jsonify([])
        annotations = ModelAnnotation.query.filter_by(model_id=model_id).order_by(ModelAnnotation.order_index).all()
        return jsonify([a.to_dict() for a in annotations])

    @app.route("/models/<model_id>/annotations", methods=["POST"])
    @login_required
    @require_model_editor
    def model_annotation_add(model_id):
        """Add a single annotation to the model."""
        model = db.session.get(Model3D, model_id)
        if not model:
            abort(404)
        if not plan_supports_feature(model.license_type, "annotations"):
            return jsonify({"error": "Annotations are disabled for this plan."}), 403
        data = request.get_json(silent=True) or {}
        label = (data.get("label") or "").strip()
        if not label or len(label) > 120:
            return jsonify({"error": "Label is required (max 120 chars)"}), 400
        position = data.get("position", [0, 0, 0])
        normal = data.get("normal", [0, 1, 0])
        if not (isinstance(position, list) and len(position) == 3):
            return jsonify({"error": "Position must be [x, y, z]"}), 400
        if not (isinstance(normal, list) and len(normal) == 3):
            return jsonify({"error": "Normal must be [x, y, z]"}), 400
        # Optional camera angle the note was placed from (model-viewer strings).
        camera = data.get("camera") or {}
        # Stored compactly (6 significant digits, units kept): the columns are
        # String(64)/(96)/(16) and slicing JavaScript's full-precision output cut
        # off the camera distance and units, so labels flew to the wrong view.
        camera_orbit = _compact_camera_value(camera.get("orbit"), parts=3)
        camera_target = _compact_camera_value(camera.get("target"), parts=3)
        camera_fov = _compact_camera_value(camera.get("fov"), parts=1, bare_unit="deg")
        max_order = db.session.query(func.max(ModelAnnotation.order_index)).filter_by(model_id=model_id).scalar() or 0
        try:
            annotation = ModelAnnotation(
                model_id=model_id,
                position_x=float(position[0]),
                position_y=float(position[1]),
                position_z=float(position[2]),
                normal_x=float(normal[0]),
                normal_y=float(normal[1]),
                normal_z=float(normal[2]),
                label=label,
                description=(data.get("description") or "").strip()[:2000] or None,
                order_index=max_order + 1,
                camera_orbit=camera_orbit,
                camera_target=camera_target,
                camera_fov=camera_fov,
            )
            db.session.add(annotation)
            db.session.commit()
            return jsonify(annotation.to_dict()), 201
        except SQLAlchemyError:
            db.session.rollback()
            return jsonify({"error": "Could not save annotation"}), 500

    @app.route("/models/<model_id>/annotations/<int:annotation_id>", methods=["DELETE"])
    @login_required
    @require_model_editor
    def model_annotation_delete(model_id, annotation_id):
        """Delete a single annotation."""
        annotation = db.session.get(ModelAnnotation, annotation_id)
        if not annotation or annotation.model_id != model_id:
            abort(404)
        model = db.session.get(Model3D, model_id)
        if not model or not plan_supports_feature(model.license_type, "annotations"):
            return jsonify({"error": "Annotations are disabled for this plan."}), 403
        try:
            db.session.delete(annotation)
            db.session.commit()
            return jsonify({"ok": True})
        except SQLAlchemyError:
            db.session.rollback()
            return jsonify({"error": "Could not delete annotation"}), 500

    @app.route("/models/<model_id>/status")
    @login_required
    def model_status(model_id):
        model = db.session.get(Model3D, model_id)
        if not model:
            abort(404)
        if not can_edit_project(model.paper):
            abort(403)
        status = model.processing_status or "ready"
        # A replacement keeps the old GLB live (status stays "ready") while its
        # own conversion runs; report that conversion's progress too.
        replacing = model.replacement_status == "replacement_processing"
        busy = status in {"queued", "processing"} or replacing
        payload = {
            "id": model.id,
            "status": status,
            "error": model.processing_error,
            "has_qr": bool(model.qr_code_path),
            "viewer_url": url_for("view_model", model_id=model.id),
            "replacing": replacing,
            "progress": model.processing_progress if busy else None,
            "stage": model.processing_stage if busy else None,
        }
        if busy:
            payload["queue_position"] = conversion_queue_position(model.id)
        return jsonify(payload)

    @app.route("/models/<model_id>/edit", methods=["GET", "POST"])
    @login_required
    @require_model_editor
    def model_edit(model_id):
        model = db.session.get(Model3D, model_id)
        if not model:
            abort(404)
        if request.method == "POST":
            model.display_name = (request.form.get("display_name") or "").strip()[:255] or None
            model.description = (request.form.get("description") or "").strip()[:5000] or None
            try:
                db.session.commit()
            except SQLAlchemyError:
                db.session.rollback()
                logger.exception("Model edit failed")
                flash("Model details could not be saved.", "danger")
                return render_template("model_edit.html", model=model, paper=model.paper)
            flash("Model details updated.", "success")
            # Stay on the edit page so the user can keep tweaking the model
            # instead of being bounced back to the publication page.
            return redirect(url_for("model_edit", model_id=model.id))
        return render_template("model_edit.html", model=model, paper=model.paper)

    @app.route("/models/<model_id>/delete", methods=["POST"])
    @login_required
    @require_model_ownership
    def model_delete(model_id):
        model = db.session.get(Model3D, model_id)
        if not model or not model.paper:
            abort(404)
        slug = model.paper.slug
        file_paths = collect_model_file_paths(app, model)
        r2_keys = model_r2_keys(model.id)
        try:
            db.session.delete(model)
            db.session.commit()
            log_audit("model_deleted", user_id=current_user.id, resource_id=model_id)
        except SQLAlchemyError:
            db.session.rollback()
            logger.exception("Model delete failed")
            flash("The model could not be deleted. Please try again.", "danger")
            return redirect(url_for("project_detail", slug=slug))
        cleanup_paths(file_paths)
        for key in r2_keys:
            mirror_delete(key)
        flash("Model deleted.", "info")
        return redirect(url_for("project_detail", slug=slug))


app = create_app()

if __name__ == "__main__":
    app.run(
        host="0.0.0.0",
        port=int(os.environ.get("PORT", 5000)),
        debug=app.config.get("DEBUG", False),
    )
