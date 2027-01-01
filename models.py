"""
SQLAlchemy database models: User, Paper, Model3D.
"""
import hashlib
from datetime import UTC, datetime

from flask_login import UserMixin
from flask_sqlalchemy import SQLAlchemy
from werkzeug.security import check_password_hash, generate_password_hash

db = SQLAlchemy()


def utc_now():
    return datetime.now(UTC)


class User(UserMixin, db.Model):
    __tablename__ = "users"

    id = db.Column(db.Integer, primary_key=True)
    email = db.Column(db.String(120), unique=True, nullable=False, index=True)
    username = db.Column(db.String(80), nullable=False)
    password_hash = db.Column(db.String(256), nullable=True)  # NULL for Google-only users
    google_id = db.Column(db.String(100), unique=True, nullable=True, index=True)
    avatar_url = db.Column(db.String(500), nullable=True)
    is_admin = db.Column(db.Boolean, nullable=False, default=False)
    # Set when an admin deactivates the account. A deactivated user cannot log in
    # and existing sessions are invalidated (see load_user). NULL means active.
    deactivated_at = db.Column(db.DateTime, nullable=True)
    # When the user proved they own ``email`` (verification link, Google,
    # password-reset link or email-change link). NULL = not verified yet.
    email_verified_at = db.Column(db.DateTime, nullable=True)
    # The monthly "your models' impact" email (views, QR scans, AR); on by default.
    impact_report_opt_out = db.Column(db.Boolean, nullable=False, default=False, server_default=db.false())
    # Language of the site version last used ("tr"/"en"); emails follow it.
    locale = db.Column(db.String(5), nullable=True)
    created_at = db.Column(db.DateTime, default=utc_now)

    # ``papers`` is the historical storage-facing name. New product surfaces
    # call these records projects; keeping this relationship preserves existing
    # integrations and makes the v26 schema migration non-destructive.
    papers = db.relationship(
        "Paper",
        backref="author",
        lazy=True,
        cascade="all, delete-orphan",
        foreign_keys="Paper.user_id",
    )

    @property
    def is_email_verified(self) -> bool:
        return self.email_verified_at is not None

    @property
    def is_active(self) -> bool:
        """Flask-Login gate: deactivated accounts are treated as inactive so
        they cannot authenticate. Overrides UserMixin's always-True default."""
        return self.deactivated_at is None

    def get_id(self) -> str:
        """Session id for Flask-Login: the account plus a digest of its password
        hash, so a new password ends every session and remember-me cookie made
        with the old one (see load_user)."""
        digest = hashlib.sha256(f"session|{self.id}|{self.password_hash or ''}".encode()).hexdigest()[:32]
        return f"{self.id}.{digest}"

    def set_password(self, password: str) -> None:
        self.password_hash = generate_password_hash(password)

    def check_password(self, password: str) -> bool:
        if not self.password_hash:
            return False
        return check_password_hash(self.password_hash, password)

    def __repr__(self) -> str:
        return f"<User {self.email}>"


class Paper(db.Model):
    __tablename__ = "papers"

    id = db.Column(db.Integer, primary_key=True)
    title = db.Column(db.String(500), nullable=False)
    authors = db.Column(db.String(500), nullable=True)
    year = db.Column(db.Integer, nullable=True)
    field = db.Column(db.String(100), nullable=True)
    abstract = db.Column(db.Text, nullable=True)
    doi = db.Column(db.String(200), nullable=True)
    institution = db.Column(db.String(300), nullable=True)
    pdf_path = db.Column(db.String(500), nullable=True)
    slug = db.Column(db.String(250), unique=True, nullable=False, index=True)
    user_id = db.Column(db.Integer, db.ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    status = db.Column(db.String(30), nullable=False, default="active")
    is_public = db.Column(db.Boolean, nullable=False, default=False)
    # v26: a Paper is now the backwards-compatible persistence record for a
    # Project. Scholarly fields above remain optional reference metadata.
    project_type = db.Column(db.String(40), nullable=False, default="research_project", index=True)
    workflow_stage = db.Column(db.String(30), nullable=False, default="in_progress", index=True)
    # ``is_public`` remains populated for legacy routes and integrations. New
    # authorization decisions must use this three-level visibility field.
    # Nullable at the ORM layer so rows created by legacy integrations retain
    # their ``is_public`` semantics until the migration/backfill has run.
    visibility = db.Column(db.String(20), nullable=True, index=True)
    share_token = db.Column(db.String(64), unique=True, nullable=True, index=True)
    pmid = db.Column(db.String(100), nullable=True)
    # Optional institutional showcase grouping. ``field`` remains the broad
    # academic taxonomy; department is the more specific unit visible on an
    # institution page (Orthopaedics, Mechanical Engineering, Architecture…).
    department = db.Column(db.String(120), nullable=True, index=True)
    deleted_at = db.Column(db.DateTime, nullable=True)
    deleted_by_user_id = db.Column(db.Integer, db.ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    created_at = db.Column(db.DateTime, default=utc_now)
    deleted_by = db.relationship("User", foreign_keys=[deleted_by_user_id])

    models = db.relationship(
        "Model3D",
        backref="paper",
        lazy=True,
        cascade="all, delete-orphan",
        # The editors' saved order first (models added later have no
        # position yet and follow it), then upload order.
        order_by="[Model3D.sort_index.is_(None), Model3D.sort_index, Model3D.created_at]",
    )
    articles = db.relationship(
        "ProjectArticle",
        backref="project",
        lazy=True,
        cascade="all, delete-orphan",
        order_by="ProjectArticle.order_index",
    )
    attachments = db.relationship(
        "ProjectAttachment",
        backref="project",
        lazy=True,
        cascade="all, delete-orphan",
        order_by="ProjectAttachment.order_index",
    )
    slug_aliases = db.relationship(
        "PaperSlugAlias",
        backref="paper",
        lazy=True,
        cascade="all, delete-orphan",
    )

    def __repr__(self) -> str:
        return f"<Project {self.title[:40]}>"

    @property
    def is_unlisted(self) -> bool:
        return self.visibility == "unlisted"


class PaperSlugAlias(db.Model):
    """A slug a project used before it was renamed. Printed QR codes and
    shared links keep /p/<old-slug> working: requests are redirected to the
    current slug, and the old slug is never handed to another project."""

    __tablename__ = "paper_slug_aliases"

    slug = db.Column(db.String(250), primary_key=True)
    paper_id = db.Column(db.Integer, db.ForeignKey("papers.id", ondelete="CASCADE"), nullable=False, index=True)
    created_at = db.Column(db.DateTime, default=utc_now)


# Product-facing name. ``Paper`` deliberately remains available as an alias
# until a later major-version storage migration, so existing jobs, payments,
# audit records and third-party links continue to work unchanged.
Project = Paper


class ProjectArticle(db.Model):
    """A scholarly work related to a project/topic.

    Projects used to expose one set of scholarly metadata directly on
    ``Paper``. Those legacy columns remain readable, while this child table
    allows any number of independently authored/identified PDF articles.
    """

    __tablename__ = "project_articles"

    id = db.Column(db.Integer, primary_key=True)
    project_id = db.Column(db.Integer, db.ForeignKey("papers.id", ondelete="CASCADE"), nullable=False, index=True)
    title = db.Column(db.String(500), nullable=True)
    authors = db.Column(db.String(500), nullable=True)
    year = db.Column(db.Integer, nullable=True)
    doi = db.Column(db.String(200), nullable=True)
    pmid = db.Column(db.String(100), nullable=True)
    abstract = db.Column(db.Text, nullable=True)
    pdf_path = db.Column(db.String(500), nullable=True)
    order_index = db.Column(db.Integer, nullable=False, default=0)
    created_at = db.Column(db.DateTime, default=utc_now)
    updated_at = db.Column(db.DateTime, default=utc_now, onupdate=utc_now)


class ProjectAttachment(db.Model):
    """Teaching/presentation material attached to a project.

    PowerPoint sources are retained for download. When LibreOffice is
    available a PDF preview is generated and rendered in the same reader used
    by native PDFs.
    """

    __tablename__ = "project_attachments"

    id = db.Column(db.Integer, primary_key=True)
    project_id = db.Column(db.Integer, db.ForeignKey("papers.id", ondelete="CASCADE"), nullable=False, index=True)
    title = db.Column(db.String(300), nullable=True)
    original_filename = db.Column(db.String(255), nullable=False)
    file_type = db.Column(db.String(12), nullable=False)
    source_path = db.Column(db.String(500), nullable=False)
    preview_pdf_path = db.Column(db.String(500), nullable=True)
    # PowerPoint -> PDF preview runs in the worker (never in the web request).
    # None = legacy row / PDF upload (preview_pdf_path tells the story),
    # "pending" / "processing" = queued for the worker, "ready", "failed",
    # "unavailable" = no converter installed on the worker host.
    preview_status = db.Column(db.String(20), nullable=True, index=True)
    # Presenter mode: live 3D model slides placed between the pages,
    # [{"after": page (0 = before the first), "model_id": ...}] (presentation.py).
    model_slides = db.Column(db.JSON, nullable=True)
    order_index = db.Column(db.Integer, nullable=False, default=0)
    created_at = db.Column(db.DateTime, default=utc_now)


class TalkVersion(db.Model):
    """A copy of a presentation's slides (talk_versions.py): a draft saved
    under a name, or one kept automatically (``auto``)."""

    __tablename__ = "talk_versions"

    id = db.Column(db.Integer, primary_key=True)
    attachment_id = db.Column(db.Integer, db.ForeignKey("project_attachments.id", ondelete="CASCADE"), nullable=False, index=True)
    name = db.Column(db.String(120), nullable=False, default="")
    auto = db.Column(db.Boolean, nullable=False, default=False)
    talk = db.Column(db.JSON, nullable=False)
    saved_at = db.Column(db.DateTime, nullable=False, default=utc_now)


class TalkInsert(db.Model):
    """A PowerPoint file whose slides go into a presentation that exists
    (talk_import.py): read by the worker, then chosen from in the editor."""

    __tablename__ = "talk_inserts"

    id = db.Column(db.Integer, primary_key=True)
    attachment_id = db.Column(db.Integer, db.ForeignKey("project_attachments.id", ondelete="CASCADE"), nullable=False, index=True)
    file = db.Column(db.String(120), nullable=False)
    state = db.Column(db.String(12), nullable=False, default="waiting", index=True)  # waiting, working, ready, failed
    slides = db.Column(db.JSON, nullable=True)
    created_at = db.Column(db.DateTime, nullable=False, default=utc_now)


class LibrarySlide(db.Model):
    """A slide a person kept to use in other presentations (talk_library.py)."""

    __tablename__ = "library_slides"

    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    name = db.Column(db.String(120), nullable=False, default="")
    slide = db.Column(db.JSON, nullable=False)
    created_at = db.Column(db.DateTime, nullable=False, default=utc_now)


class TalkTemplate(db.Model):
    """A PowerPoint template a person brought as a design (talk_templates.py)."""

    __tablename__ = "talk_templates"

    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    name = db.Column(db.String(120), nullable=False, default="")
    file = db.Column(db.String(120), nullable=False, default="")  # only until it is read
    state = db.Column(db.String(12), nullable=False, default="waiting", index=True)  # waiting, working, ready, failed
    brand = db.Column(db.JSON, nullable=True)
    created_at = db.Column(db.DateTime, nullable=False, default=utc_now)


class TalkLive(db.Model):
    """One talk while it is given with internet (talk_live.py): the phone
    remote's key, screen and taps, and the 3D views behind the audience's QR code."""

    __tablename__ = "talk_live"

    id = db.Column(db.Integer, primary_key=True)
    attachment_id = db.Column(db.Integer, db.ForeignKey("project_attachments.id", ondelete="CASCADE"), nullable=False, unique=True, index=True)
    remote_key = db.Column(db.String(40), nullable=True, unique=True, index=True)
    remote_since = db.Column(db.DateTime, nullable=True)
    phone_at = db.Column(db.DateTime, nullable=True)
    screen = db.Column(db.JSON, nullable=True)
    commands = db.Column(db.JSON, nullable=True)
    view_key = db.Column(db.String(40), nullable=True, unique=True, index=True)
    views = db.Column(db.JSON, nullable=True)
    join_key = db.Column(db.String(12), nullable=True, unique=True, index=True)


class TalkSession(db.Model):
    """One time a talk was given to an audience that took part (talk_audience.py)."""

    __tablename__ = "talk_sessions"

    id = db.Column(db.Integer, primary_key=True)
    attachment_id = db.Column(db.Integer, db.ForeignKey("project_attachments.id", ondelete="CASCADE"), nullable=False, index=True)
    started_at = db.Column(db.DateTime, nullable=False)
    seen_at = db.Column(db.DateTime, nullable=False)  # when the presenter page was last there
    ended_at = db.Column(db.DateTime, nullable=True)
    now = db.Column(db.JSON, nullable=True)  # the question and the model on the screen
    questions = db.Column(db.JSON, nullable=True)  # every question that was shown, as it was asked


class TalkUse(db.Model):
    """How often something was done with a talk on one day (talk_use.py). Kept
    when the talk is deleted, so ``attachment_id`` is only a number."""

    __tablename__ = "talk_uses"
    __table_args__ = (db.UniqueConstraint("attachment_id", "event", "day", name="uq_talk_uses_attachment_event_day"),)

    id = db.Column(db.Integer, primary_key=True)
    attachment_id = db.Column(db.Integer, nullable=False)
    event = db.Column(db.String(24), nullable=False)
    day = db.Column(db.Date, nullable=False, index=True)
    count = db.Column(db.Integer, nullable=False, default=1)


class TalkGuest(db.Model):
    """One phone in the audience, without a name: ``token`` is a hash of its
    random cookie and of the session."""

    __tablename__ = "talk_guests"
    __table_args__ = (db.UniqueConstraint("session_id", "token", name="uq_talk_guests_session_token"),)

    id = db.Column(db.Integer, primary_key=True)
    session_id = db.Column(db.Integer, db.ForeignKey("talk_sessions.id", ondelete="CASCADE"), nullable=False, index=True)
    token = db.Column(db.String(64), nullable=False)
    joined_at = db.Column(db.DateTime, nullable=False)
    models = db.Column(db.JSON, nullable=True)  # ids of the models it opened


class TalkReply(db.Model):
    """What a phone sent: the answer to question ``qid`` (a choice or words), or,
    without one, a question to the speaker."""

    __tablename__ = "talk_replies"
    __table_args__ = (db.UniqueConstraint("guest_id", "qid", name="uq_talk_replies_guest_qid"),)

    id = db.Column(db.Integer, primary_key=True)
    session_id = db.Column(db.Integer, db.ForeignKey("talk_sessions.id", ondelete="CASCADE"), nullable=False, index=True)
    guest_id = db.Column(db.Integer, db.ForeignKey("talk_guests.id", ondelete="CASCADE"), nullable=False)
    qid = db.Column(db.String(16), nullable=True)
    choice = db.Column(db.Integer, nullable=True)
    text = db.Column(db.String(300), nullable=True)
    state = db.Column(db.String(8), nullable=False, default="new")  # new | done | hidden
    created_at = db.Column(db.DateTime, nullable=False)


class Model3D(db.Model):
    __tablename__ = "models"

    id = db.Column(db.String(36), primary_key=True)  # UUID
    paper_id = db.Column(db.Integer, db.ForeignKey("papers.id", ondelete="CASCADE"), nullable=False, index=True)
    user_id = db.Column(db.Integer, db.ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    display_name = db.Column(db.String(255), nullable=True)
    description = db.Column(db.Text, nullable=True)
    # Position in the project's model list, set when an editor saves an order.
    sort_index = db.Column(db.Integer, nullable=True)
    original_filename = db.Column(db.String(255), nullable=True)
    original_source_path = db.Column(db.String(500), nullable=True)
    current_source_path = db.Column(db.String(500), nullable=True)
    glb_path = db.Column(db.String(500), nullable=False)
    storage_provider = db.Column(db.String(40), nullable=False, default="railway_volume")
    storage_key = db.Column(db.String(500), nullable=True)
    qr_code_path = db.Column(db.String(500), nullable=True)
    file_size = db.Column(db.Integer, nullable=True)
    # Precomputed bounding-box dimensions (e.g. "12.3 x 4.5 x 6.7 cm"), measured
    # once during conversion so listing/detail pages never have to re-parse the
    # GLB with trimesh on every request.
    dimensions_cm = db.Column(db.String(50), nullable=True)
    poster_path = db.Column(db.String(500), nullable=True)
    # User-composed figure combining several viewer screenshots (optionally with
    # a QR badge) into one image, built client-side in the viewer and saved via
    # model_collage_save(). Shown next to the poster on the publication pages.
    collage_path = db.Column(db.String(500), nullable=True)
    public_id = db.Column(db.String(40), unique=True, nullable=True, index=True)
    license_type = db.Column(db.String(30), nullable=False, default="free", index=True)
    license_status = db.Column(db.String(30), nullable=False, default="active", index=True)
    access_starts_at = db.Column(db.DateTime, nullable=True, default=utc_now)
    access_expires_at = db.Column(db.DateTime, nullable=True)
    storage_limit_bytes = db.Column(db.Integer, nullable=True)
    # Set when an institution's contract funded this model's "institutional"
    # license at upload time. Kept (SET NULL only on institution delete) even if
    # the member later leaves, so the model keeps counting against the
    # institution's quota — the institution paid for the storage.
    institution_id = db.Column(db.Integer, db.ForeignKey("institutions.id", ondelete="SET NULL"), nullable=True, index=True)
    institution = db.relationship("Institution", backref=db.backref("funded_models", lazy=True))
    appearance_color = db.Column(db.String(20), nullable=True)
    appearance_roughness = db.Column(db.Float, nullable=True, default=0.35)
    appearance_metallic = db.Column(db.Float, nullable=True, default=0.05)
    ar_placement = db.Column(db.String(10), nullable=True, default="floor")
    # Viewer lighting saved by the owner: {"preset", "exposure", "shadow_intensity",
    # "shadow_softness"} (viewer_lighting.py); None = the default Studio preset.
    viewer_lighting = db.Column(db.JSON, nullable=True)
    # Embed settings saved by the owner (embed_config.py): layout, tools, theme,
    # title/brand and the iframe size; None = the default compact embed.
    embed_config = db.Column(db.JSON, nullable=True)
    replaced_at = db.Column(db.DateTime, nullable=True)
    version = db.Column(db.Integer, nullable=False, default=1)
    replacement_status = db.Column(db.String(30), nullable=True)
    replacement_error = db.Column(db.Text, nullable=True)
    source_format = db.Column(db.String(20), nullable=False, default="stl")
    # Declared source unit for unitless formats (mm/cm/m), or "embedded" for
    # FBX/GLB. Stored so the edit page can re-interpret the unit (rescale by ratio).
    source_unit = db.Column(db.String(12), nullable=True)
    # Who uploaded it. Models always belong to the project owner (user_id);
    # this records a collaborator's upload for the audit trail.
    uploaded_by_user_id = db.Column(db.Integer, db.ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    processing_status = db.Column(db.String(30), nullable=False, default="ready")
    processing_error = db.Column(db.Text, nullable=True)
    # Live worker progress (0-100) and a short stage label, written by the
    # worker while a conversion runs so the UI can show real progress.
    processing_progress = db.Column(db.Integer, nullable=True)
    processing_stage = db.Column(db.String(120), nullable=True)
    anonymization_confirmed = db.Column(db.Boolean, nullable=False, default=False)
    rights_confirmed = db.Column(db.Boolean, nullable=False, default=False)
    ethics_responsibility_confirmed = db.Column(db.Boolean, nullable=False, default=False)
    consent_confirmed_at = db.Column(db.DateTime, nullable=True)
    consent_ip = db.Column(db.String(100), nullable=True)
    terms_version = db.Column(db.String(20), nullable=False, default="1.0")
    # Set when the worker's synchronous R2 mirror of this model's converted
    # files fails (e.g. bad credentials, bucket unreachable); cleared on the
    # next successful mirror. NULL means "no known failure" — the async
    # (web-request) mirror path does not set this column (see services/r2_mirror.py).
    r2_mirror_failed_at = db.Column(db.DateTime, nullable=True)
    # Viewer layers set by the worker: {"layers": [{"name", "materials",
    # "color", "volume_ml"?}], "notes": [...]} — one named material per part
    # (STEP assembly part, segmented structure, multi-part mesh). NULL = none.
    layer_info = db.Column(db.JSON, nullable=True)
    created_at = db.Column(db.DateTime, default=utc_now)

    # Uploader. ORM-only relationship (user_id column already exists) — used to
    # show the contributor on institution activity feeds. Explicit
    # foreign_keys because Model3D also references users via other columns.
    user = db.relationship("User", foreign_keys=[user_id])

    def __repr__(self) -> str:
        return f"<Model3D {self.id}>"


class ProjectCollaborator(db.Model):
    """A co-author/lab member who can edit a project's content.

    Editors edit metadata, upload/replace models, change appearance and
    labels and add PDFs/materials. Deleting, visibility, collaborators and
    payments stay with the owner, and every model belongs to the owner.
    ``user_id`` is NULL while an emailed invite waits for that address to
    sign up and confirm it.
    """
    __tablename__ = "project_collaborators"
    __table_args__ = (db.UniqueConstraint("paper_id", "email", name="uq_project_collaborator_email"),)

    id = db.Column(db.Integer, primary_key=True)
    paper_id = db.Column(db.Integer, db.ForeignKey("papers.id", ondelete="CASCADE"), nullable=False, index=True)
    user_id = db.Column(db.Integer, db.ForeignKey("users.id", ondelete="CASCADE"), nullable=True, index=True)
    email = db.Column(db.String(120), nullable=False, index=True)
    invited_by_user_id = db.Column(db.Integer, db.ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    created_at = db.Column(db.DateTime, default=utc_now)
    accepted_at = db.Column(db.DateTime, nullable=True)

    paper = db.relationship(
        "Paper",
        backref=db.backref("collaborators", lazy=True, cascade="all, delete-orphan"),
    )
    user = db.relationship("User", foreign_keys=[user_id])


class ModelAnnotation(db.Model):
    __tablename__ = "model_annotations"

    id = db.Column(db.Integer, primary_key=True)
    model_id = db.Column(db.String(36), db.ForeignKey("models.id", ondelete="CASCADE"), nullable=False, index=True)
    position_x = db.Column(db.Float, nullable=False)
    position_y = db.Column(db.Float, nullable=False)
    position_z = db.Column(db.Float, nullable=False)
    normal_x = db.Column(db.Float, nullable=False, default=0.0)
    normal_y = db.Column(db.Float, nullable=False, default=1.0)
    normal_z = db.Column(db.Float, nullable=False, default=0.0)
    label = db.Column(db.String(120), nullable=False)
    description = db.Column(db.Text, nullable=True)
    order_index = db.Column(db.Integer, nullable=False, default=0)
    # Optional camera angle the owner was viewing from when the note was placed, so a
    # click can fly the camera back to it. model-viewer camera strings (orbit/target)
    # and field-of-view; null for annotations created before this feature.
    camera_orbit = db.Column(db.String(64), nullable=True)
    camera_target = db.Column(db.String(96), nullable=True)
    camera_fov = db.Column(db.String(16), nullable=True)
    created_at = db.Column(db.DateTime, default=utc_now)

    model = db.relationship("Model3D", backref=db.backref("annotations", lazy=True, cascade="all, delete-orphan"))

    def __repr__(self) -> str:
        return f"<ModelAnnotation {self.id} '{self.label}'>"

    def to_dict(self):
        return {
            "id": self.id,
            "model_id": self.model_id,
            "position": [self.position_x, self.position_y, self.position_z],
            "normal": [self.normal_x, self.normal_y, self.normal_z],
            "label": self.label,
            "description": self.description,
            "order_index": self.order_index,
            "camera": {
                "orbit": self.camera_orbit,
                "target": self.camera_target,
                "fov": self.camera_fov,
            } if self.camera_orbit else None,
        }


class ModelMedia(db.Model):
    """An image or video of a model kept for its owner: captured in the viewer
    (source "user") or generated automatically by the owner's browser after
    processing (source "auto", replaced when regenerated). Files live in
    converted/<model_id>/media/ and are mirrored to R2 (model_media.py)."""

    __tablename__ = "model_media"

    id = db.Column(db.Integer, primary_key=True)
    model_id = db.Column(db.String(36), db.ForeignKey("models.id", ondelete="CASCADE"), nullable=False, index=True)
    kind = db.Column(db.String(10), nullable=False)  # "image" | "video"
    source = db.Column(db.String(10), nullable=False, default="user")  # "user" | "auto"
    label = db.Column(db.String(120), nullable=True)
    filename = db.Column(db.String(120), nullable=False)
    mimetype = db.Column(db.String(60), nullable=False)
    file_size = db.Column(db.Integer, nullable=False, default=0)
    created_at = db.Column(db.DateTime, default=utc_now, nullable=False)

    model = db.relationship(
        "Model3D",
        backref=db.backref("media", lazy=True, cascade="all, delete-orphan", order_by="ModelMedia.created_at.desc()"),
    )


class ModelScene(db.Model):
    """A saved view of a model (layers, camera, labels, section) with its own link.

    ``state`` is a versioned JSON object ({"v": 1, ...}) filtered by
    scenes.clean_scene_state before it is stored. ``ar_*`` hold the optional
    per-scene AR variant (only the scene's visible layers) built by the worker.
    """
    __tablename__ = "model_scenes"

    id = db.Column(db.Integer, primary_key=True)
    model_id = db.Column(db.String(36), db.ForeignKey("models.id", ondelete="CASCADE"), nullable=False, index=True)
    public_id = db.Column(db.String(40), unique=True, nullable=False, index=True)
    title = db.Column(db.String(120), nullable=False)
    description = db.Column(db.String(500), nullable=True)
    order_index = db.Column(db.Integer, nullable=False, default=0)
    state = db.Column(db.JSON, nullable=False)
    ar_status = db.Column(db.String(20), nullable=False, default="none")  # none/queued/ready/failed
    ar_glb_path = db.Column(db.String(500), nullable=True)
    ar_usdz_path = db.Column(db.String(500), nullable=True)
    ar_file_size = db.Column(db.Integer, nullable=True)
    created_by_user_id = db.Column(db.Integer, db.ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    created_at = db.Column(db.DateTime, default=utc_now)
    updated_at = db.Column(db.DateTime, default=utc_now, onupdate=utc_now)

    model = db.relationship(
        "Model3D",
        backref=db.backref("scenes", lazy=True, cascade="all, delete-orphan", order_by="ModelScene.order_index"),
    )

    def __repr__(self) -> str:
        return f"<ModelScene {self.public_id} -> {self.model_id}>"


class ModelComparison(db.Model):
    """Two models side by side (before/after) behind one public link.

    Both models come from projects the owner can edit; each half still obeys
    its own model's access rules when the link is opened.
    """
    __tablename__ = "model_comparisons"

    id = db.Column(db.Integer, primary_key=True)
    public_id = db.Column(db.String(40), unique=True, nullable=False, index=True)
    owner_user_id = db.Column(db.Integer, db.ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    title = db.Column(db.String(120), nullable=False)
    left_model_id = db.Column(db.String(36), db.ForeignKey("models.id", ondelete="CASCADE"), nullable=False, index=True)
    right_model_id = db.Column(db.String(36), db.ForeignKey("models.id", ondelete="CASCADE"), nullable=False, index=True)
    left_label = db.Column(db.String(60), nullable=True)
    right_label = db.Column(db.String(60), nullable=True)
    sync_camera = db.Column(db.Boolean, nullable=False, default=True)
    created_at = db.Column(db.DateTime, default=utc_now)

    owner = db.relationship("User", foreign_keys=[owner_user_id])
    left_model = db.relationship(
        "Model3D", foreign_keys=[left_model_id],
        backref=db.backref("comparisons_as_left", lazy=True, cascade="all, delete-orphan"),
    )
    right_model = db.relationship(
        "Model3D", foreign_keys=[right_model_id],
        backref=db.backref("comparisons_as_right", lazy=True, cascade="all, delete-orphan"),
    )

    def __repr__(self) -> str:
        return f"<ModelComparison {self.public_id}>"


class QRLink(db.Model):
    __tablename__ = "qr_links"

    id = db.Column(db.Integer, primary_key=True)
    public_id = db.Column(db.String(40), unique=True, nullable=False, index=True)
    model_id = db.Column(db.String(36), db.ForeignKey("models.id", ondelete="CASCADE"), nullable=False, index=True)
    status = db.Column(db.String(30), nullable=False, default="active", index=True)
    target_type = db.Column(db.String(30), nullable=False, default="model_viewer")
    created_at = db.Column(db.DateTime, default=utc_now)
    last_resolved_at = db.Column(db.DateTime, nullable=True)

    model = db.relationship("Model3D", backref=db.backref("qr_links", lazy=True, cascade="all, delete-orphan"))

    def __repr__(self) -> str:
        return f"<QRLink {self.public_id} -> {self.model_id}>"


class ModelVersion(db.Model):
    __tablename__ = "model_versions"

    id = db.Column(db.Integer, primary_key=True)
    model_id = db.Column(db.String(36), db.ForeignKey("models.id", ondelete="CASCADE"), nullable=False, index=True)
    version_number = db.Column(db.Integer, nullable=False)
    source_path = db.Column(db.String(500), nullable=True)
    glb_path = db.Column(db.String(500), nullable=True)
    source_format = db.Column(db.String(20), nullable=True)
    file_size = db.Column(db.Integer, nullable=True)
    material_color = db.Column(db.String(20), nullable=True)
    storage_provider = db.Column(db.String(40), nullable=False, default="railway_volume")
    storage_key = db.Column(db.String(500), nullable=True)
    status = db.Column(db.String(30), nullable=False, default="queued", index=True)
    error = db.Column(db.Text, nullable=True)
    created_at = db.Column(db.DateTime, default=utc_now)

    model = db.relationship("Model3D", backref=db.backref("versions", lazy=True, cascade="all, delete-orphan"))

    def __repr__(self) -> str:
        return f"<ModelVersion {self.model_id} v{self.version_number} {self.status}>"


class ConversionJob(db.Model):
    __tablename__ = "conversion_jobs"

    id = db.Column(db.Integer, primary_key=True)
    job_type = db.Column(db.String(40), nullable=False, default="model_upload", index=True)
    status = db.Column(db.String(30), nullable=False, default="pending", index=True)
    model_id = db.Column(db.String(36), db.ForeignKey("models.id", ondelete="CASCADE"), nullable=False, index=True)
    user_id = db.Column(db.Integer, db.ForeignKey("users.id", ondelete="SET NULL"), nullable=True, index=True)
    payload = db.Column(db.JSON, nullable=False, default=dict)
    attempts = db.Column(db.Integer, nullable=False, default=0)
    max_attempts = db.Column(db.Integer, nullable=False, default=3)
    error = db.Column(db.Text, nullable=True)
    created_at = db.Column(db.DateTime, default=utc_now, index=True)
    started_at = db.Column(db.DateTime, nullable=True)
    finished_at = db.Column(db.DateTime, nullable=True)

    model = db.relationship("Model3D", backref=db.backref("conversion_jobs", lazy=True, cascade="all, delete-orphan"))
    user = db.relationship("User", backref=db.backref("conversion_jobs", lazy=True))

    def __repr__(self) -> str:
        return f"<ConversionJob {self.job_type} {self.status} model={self.model_id}>"


class Payment(db.Model):
    __tablename__ = "payments"

    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey("users.id", ondelete="SET NULL"), nullable=True, index=True)
    paper_id = db.Column(db.Integer, db.ForeignKey("papers.id", ondelete="SET NULL"), nullable=True, index=True)
    # A payment buys a license window for a single Model3D. Kept nullable +
    # ondelete=SET NULL so the payment/invoice record survives if the model is
    # later deleted (financial audit trail must outlive the asset).
    model_id = db.Column(db.String(36), db.ForeignKey("models.id", ondelete="SET NULL"), nullable=True, index=True)
    # B2B: an institution's offline contract payment (invoice/bank transfer),
    # recorded manually by the platform admin. Same survival rationale as
    # model_id — the financial record must outlive the institution row.
    institution_id = db.Column(db.Integer, db.ForeignKey("institutions.id", ondelete="SET NULL"), nullable=True, index=True)
    # The license plan this payment grants (academic / extended_archive). Needed
    # because some gateways (e.g. PayTR) don't echo custom data in the callback,
    # so the plan is recovered from this row by merchant_oid (provider_reference).
    plan_key = db.Column(db.String(30), nullable=True)
    # Amount in the smallest currency unit (kurus for TRY, cents for USD/EUR).
    # The column name is historical; treat it as generic minor units.
    amount_kurus = db.Column(db.Integer, nullable=False)
    amount_before_discount = db.Column(db.Integer, nullable=True)
    discount_amount = db.Column(db.Integer, nullable=False, default=0)
    coupon_id = db.Column(db.Integer, db.ForeignKey("coupons.id", ondelete="SET NULL"), nullable=True, index=True)
    coupon_code = db.Column(db.String(64), nullable=True)
    # True while this pending checkout holds one slot from
    # Coupon.reservation_count. Paid/failed webhook handling clears it exactly
    # once, making concurrent max-redemption enforcement deterministic.
    coupon_reservation_active = db.Column(db.Boolean, nullable=False, default=False)
    currency = db.Column(db.String(3), nullable=False, default="TRY")
    provider = db.Column(db.String(50), nullable=False, default="manual")
    provider_reference = db.Column(db.String(200), nullable=True)
    status = db.Column(db.String(30), nullable=False, default="pending")
    invoice_number = db.Column(db.String(80), nullable=True, unique=True)
    created_at = db.Column(db.DateTime, default=utc_now)
    paid_at = db.Column(db.DateTime, nullable=True)

    user = db.relationship("User", backref=db.backref("payments", lazy=True))
    paper = db.relationship("Paper", backref=db.backref("payments", lazy=True))
    model = db.relationship("Model3D", backref=db.backref("payments", lazy=True))
    institution = db.relationship("Institution", backref=db.backref("payments", lazy=True))
    coupon = db.relationship("Coupon", backref=db.backref("payments", lazy=True))

    def __repr__(self) -> str:
        return f"<Payment {self.status} {self.amount_kurus} {self.currency}>"


class AuditLog(db.Model):
    __tablename__ = "audit_logs"

    id = db.Column(db.Integer, primary_key=True)
    event_type = db.Column(db.String(50), nullable=False, index=True)
    user_id = db.Column(db.Integer, db.ForeignKey("users.id", ondelete="SET NULL"), nullable=True, index=True)
    resource_id = db.Column(db.String(255), nullable=True, index=True)
    details = db.Column(db.JSON, nullable=True)
    ip_address = db.Column(db.String(45), nullable=True)
    timestamp = db.Column(db.DateTime, default=utc_now, index=True)

    # Admin log/security pages filter by (event_type, timestamp) and user_id;
    # migration a1d2e3f4b5c6 backfills these on existing databases.
    __table_args__ = (db.Index("ix_audit_logs_event_type_timestamp", "event_type", "timestamp"),)

    def __repr__(self) -> str:
        return f"<AuditLog {self.event_type} @ {self.timestamp}>"


class AnalyticsEvent(db.Model):
    """Privacy-minimised product analytics event.

    ``owner_user_id`` identifies the content owner, while ``actor_user_id`` is
    set only for an authenticated actor. Visitors are represented by a random,
    first-party pseudonymous id â€” never a stored raw IP address.
    """
    __tablename__ = "analytics_events"

    id = db.Column(db.Integer, primary_key=True)
    event_name = db.Column(db.String(64), nullable=False, index=True)
    owner_user_id = db.Column(db.Integer, db.ForeignKey("users.id", ondelete="SET NULL"), nullable=True, index=True)
    actor_user_id = db.Column(db.Integer, db.ForeignKey("users.id", ondelete="SET NULL"), nullable=True, index=True)
    project_id = db.Column(db.Integer, db.ForeignKey("papers.id", ondelete="SET NULL"), nullable=True, index=True)
    model_id = db.Column(db.String(36), db.ForeignKey("models.id", ondelete="SET NULL"), nullable=True, index=True)
    visitor_hash = db.Column(db.String(64), nullable=True, index=True)
    session_hash = db.Column(db.String(64), nullable=True, index=True)
    country_code = db.Column(db.String(2), nullable=True, index=True)
    device_type = db.Column(db.String(16), nullable=True)
    referrer_domain = db.Column(db.String(255), nullable=True)
    utm_source = db.Column(db.String(120), nullable=True)
    utm_medium = db.Column(db.String(120), nullable=True)
    utm_campaign = db.Column(db.String(120), nullable=True)
    properties = db.Column(db.JSON, nullable=True)
    occurred_at = db.Column(db.DateTime, default=utc_now, nullable=False, index=True)

    __table_args__ = (db.Index("ix_analytics_events_event_name_occurred_at", "event_name", "occurred_at"),)


class PageView(db.Model):
    """One page view on the public site, for the admin Traffic page (``traffic.py``).

    Cookieless: ``visitor_hash`` is a hash of IP + user agent with a salt that
    changes every day, so it counts a person once per day and cannot follow
    them across days. No raw IP or user agent is stored.
    """
    __tablename__ = "page_views"

    id = db.Column(db.Integer, primary_key=True)
    occurred_at = db.Column(db.DateTime, default=utc_now, nullable=False, index=True)
    path = db.Column(db.String(255), nullable=False, index=True)
    section = db.Column(db.String(32), nullable=True)
    visitor_hash = db.Column(db.String(64), nullable=False, index=True)
    # The first page of a visit (arrived from outside the site, not a click between pages).
    is_entry = db.Column(db.Boolean, nullable=False, default=False)
    channel = db.Column(db.String(24), nullable=True)
    source = db.Column(db.String(120), nullable=True)
    referrer_domain = db.Column(db.String(255), nullable=True)
    utm_source = db.Column(db.String(120), nullable=True)
    utm_medium = db.Column(db.String(120), nullable=True)
    utm_campaign = db.Column(db.String(120), nullable=True)
    country_code = db.Column(db.String(2), nullable=True)
    city = db.Column(db.String(80), nullable=True)
    device_type = db.Column(db.String(16), nullable=True)
    signed_in = db.Column(db.Boolean, nullable=False, default=False)


class SearchConsoleDay(db.Model):
    """Google Search Console totals for one day (``search_console.py``)."""
    __tablename__ = "search_console_days"

    day = db.Column(db.Date, primary_key=True)
    clicks = db.Column(db.Integer, nullable=False, default=0)
    impressions = db.Column(db.Integer, nullable=False, default=0)
    position = db.Column(db.Float, nullable=True)
    fetched_at = db.Column(db.DateTime, nullable=True)


class BlogPost(db.Model):
    """Admin-authored blog post (Markdown body), managed from the admin panel.

    The built-in launch articles are defined in ``blog_content.py`` and seeded
    into this table on startup (``app.seed_builtin_blog_posts``, self-healing
    like ``seed_license_plans``) so they show up and are editable in the admin
    panel too. The public blog merges DB rows (which take precedence by slug)
    with any not-yet-seeded code posts.
    """
    __tablename__ = "blog_posts"

    id = db.Column(db.Integer, primary_key=True)
    slug = db.Column(db.String(250), unique=True, nullable=False, index=True)
    title = db.Column(db.String(300), nullable=False)
    description = db.Column(db.String(500), nullable=True)
    body = db.Column(db.Text, nullable=False)  # Markdown source
    tags = db.Column(db.String(300), nullable=True)  # comma-separated
    persona = db.Column(db.String(120), nullable=True)
    author = db.Column(db.String(120), nullable=True, default="AcademicAR Team")
    read_minutes = db.Column(db.Integer, nullable=True)
    is_published = db.Column(db.Boolean, nullable=False, default=True, index=True)
    created_at = db.Column(db.DateTime, default=utc_now, index=True)
    updated_at = db.Column(db.DateTime, default=utc_now, onupdate=utc_now)

    def __repr__(self) -> str:
        return f"<BlogPost {self.slug}>"


class LicensePlanConfig(db.Model):
    """Admin-editable price/duration/storage facts for a license plan key.

    Rows are seeded at startup (app.seed_license_plans) from licensing.py's
    Python-side defaults, mirroring sync_configured_admins. Read through
    licensing.get_license_plan()/get_license_plans(), which cache-aside this
    table — application code should not query this model directly except in
    the admin pricing routes and the seed/cache-refresh functions.
    """
    __tablename__ = "license_plans"

    id = db.Column(db.Integer, primary_key=True)
    key = db.Column(db.String(30), unique=True, nullable=False, index=True)
    label = db.Column(db.String(80), nullable=False)
    # Minor units (cents) — matches Payment.amount_kurus's convention; avoids
    # float rounding drift across repeated admin edits.
    price_usd_cents = db.Column(db.Integer, nullable=False, default=0)
    duration_days = db.Column(db.Integer, nullable=True)  # NULL = unlimited
    storage_limit_bytes = db.Column(db.Integer, nullable=False)
    is_purchasable = db.Column(db.Boolean, nullable=False, default=True)
    # NULL means unlimited. The cap is evaluated at project/topic level using
    # the strongest active model license already present in that project.
    max_models_per_project = db.Column(db.Integer, nullable=True)
    # Admin-managed capability allowlist. Stored as JSON so new viewer features
    # can be introduced without another schema change; licensing.py supplies
    # safe defaults for rows created by older releases.
    features = db.Column(db.JSON, nullable=True)
    created_at = db.Column(db.DateTime, default=utc_now)
    updated_at = db.Column(db.DateTime, default=utc_now, onupdate=utc_now)

    def __repr__(self) -> str:
        return f"<LicensePlanConfig {self.key}>"


class Coupon(db.Model):
    """Admin-created coupon applied before a hosted checkout is requested."""

    __tablename__ = "coupons"

    id = db.Column(db.Integer, primary_key=True)
    code = db.Column(db.String(64), unique=True, nullable=False, index=True)
    percent_off = db.Column(db.Integer, nullable=True)
    fixed_discount_usd_cents = db.Column(db.Integer, nullable=True)
    applicable_plan_keys = db.Column(db.JSON, nullable=True)
    max_redemptions = db.Column(db.Integer, nullable=True)
    redemption_count = db.Column(db.Integer, nullable=False, default=0)
    reservation_count = db.Column(db.Integer, nullable=False, default=0)
    is_active = db.Column(db.Boolean, nullable=False, default=True, index=True)
    starts_at = db.Column(db.DateTime, nullable=True)
    expires_at = db.Column(db.DateTime, nullable=True)
    created_at = db.Column(db.DateTime, default=utc_now)
    updated_at = db.Column(db.DateTime, default=utc_now, onupdate=utc_now)

    def __repr__(self) -> str:
        return f"<Coupon {self.code}>"


class Institution(db.Model):
    """A university/lab/institute on a B2B contract.

    Created and priced manually by the platform admin (offline invoicing —
    there is no self-serve institutional checkout). Members join via invite
    links; their uploads get the "institutional" license plan while the
    contract is current and the quota below is not exhausted (see
    institutions.py helpers).
    """
    __tablename__ = "institutions"

    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(200), unique=True, nullable=False, index=True)
    # Public showcase slug for /i/<slug>. Generated from the name on create
    # (kept stable on rename, like Paper.slug); nullable only for rows that
    # predate the column — the admin update route self-heals those.
    slug = db.Column(db.String(220), unique=True, nullable=True, index=True)
    # Showcase branding: uploaded raster logo (served via /institution-logos/)
    # and a short blurb the institution admin edits from their panel.
    logo_path = db.Column(db.String(500), nullable=True)
    public_description = db.Column(db.Text, nullable=True)
    # Comma-separated lowercase email domains without "@" (e.g.
    # "boun.edu.tr, metu.edu.tr"). When set, invite acceptance requires the
    # joining user's email to match one of them; empty = any email may join.
    email_domains = db.Column(db.String(500), nullable=True)
    status = db.Column(db.String(20), nullable=False, default="active", index=True)  # active | suspended
    contract_starts_at = db.Column(db.DateTime, nullable=True)
    contract_ends_at = db.Column(db.DateTime, nullable=True)  # NULL = open-ended
    # Contract price in minor units (kurus for TRY, cents for USD) — same
    # convention as Payment.amount_kurus. Informational; actual money is
    # tracked via Payment rows with institution_id set.
    annual_price_cents = db.Column(db.Integer, nullable=True)
    currency = db.Column(db.String(3), nullable=False, default="TRY")
    # Contract quota across ALL models the institution has funded. NULL means
    # unlimited. BigInteger: storage contracts exceed the 2 GB int32 range.
    quota_storage_bytes = db.Column(db.BigInteger, nullable=True)
    quota_model_count = db.Column(db.Integer, nullable=True)
    notes = db.Column(db.Text, nullable=True)
    # When the last monthly usage report email went out to the institution's
    # admins (institutions.send_monthly_institution_reports, called from the
    # worker loop). NULL = never sent. Stamped even when no mail backend is
    # configured so an unconfigured deployment doesn't retry every poll.
    last_usage_report_at = db.Column(db.DateTime, nullable=True)
    # The contract_ends_at value a 30-day renewal reminder was sent for.
    # Comparing against the CURRENT contract_ends_at re-arms the reminder
    # automatically whenever the contract is renewed to a later date.
    renewal_reminder_sent_for = db.Column(db.DateTime, nullable=True)
    created_at = db.Column(db.DateTime, default=utc_now)
    updated_at = db.Column(db.DateTime, default=utc_now, onupdate=utc_now)

    def domain_list(self) -> list[str]:
        if not self.email_domains:
            return []
        return [d.strip().lower().lstrip("@") for d in self.email_domains.split(",") if d.strip()]

    def email_matches_domains(self, email: str | None) -> bool:
        """True when the email's domain is allowed. No domains configured = allow any."""
        domains = self.domain_list()
        if not domains:
            return True
        domain = (email or "").rsplit("@", 1)[-1].strip().lower()
        return bool(domain) and domain in domains

    def contract_is_current(self) -> bool:
        """True when today falls inside the contract window (NULL bounds are
        open). Mirrors licensing.is_access_expired's naive-UTC convention."""
        now = datetime.now(UTC)
        starts = self.contract_starts_at
        if starts is not None:
            if starts.tzinfo is None:
                starts = starts.replace(tzinfo=UTC)
            if starts > now:
                return False
        ends = self.contract_ends_at
        if ends is not None:
            if ends.tzinfo is None:
                ends = ends.replace(tzinfo=UTC)
            if ends < now:
                return False
        return True

    def __repr__(self) -> str:
        return f"<Institution {self.name}>"


class InstitutionInvite(db.Model):
    """A shareable join link for an institution, created from the institution
    panel. Stored as a row (not a signed token) because invites need
    revocation, max-use counting, and listing."""
    __tablename__ = "institution_invites"

    id = db.Column(db.Integer, primary_key=True)
    institution_id = db.Column(db.Integer, db.ForeignKey("institutions.id", ondelete="CASCADE"), nullable=False, index=True)
    token = db.Column(db.String(64), unique=True, nullable=False, index=True)
    created_by_user_id = db.Column(db.Integer, db.ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    expires_at = db.Column(db.DateTime, nullable=True)  # NULL = no expiry
    max_uses = db.Column(db.Integer, nullable=True)  # NULL = unlimited
    use_count = db.Column(db.Integer, nullable=False, default=0)
    revoked_at = db.Column(db.DateTime, nullable=True)
    created_at = db.Column(db.DateTime, default=utc_now)

    institution = db.relationship(
        "Institution",
        backref=db.backref("invites", lazy=True, cascade="all, delete-orphan"),
    )
    created_by = db.relationship("User", foreign_keys=[created_by_user_id])

    def __repr__(self) -> str:
        return f"<InstitutionInvite {self.id} inst={self.institution_id}>"


class InstitutionMember(db.Model):
    """Membership of a user in an institution.

    v1: one institution per user (UNIQUE on user_id) so exactly one
    institution can fund an upload; relaxing to multi-institution later is
    just dropping that constraint. role is "member" or "admin" — institution
    admins manage the /institution panel and are unrelated to User.is_admin.
    """
    __tablename__ = "institution_members"

    id = db.Column(db.Integer, primary_key=True)
    institution_id = db.Column(db.Integer, db.ForeignKey("institutions.id", ondelete="CASCADE"), nullable=False, index=True)
    user_id = db.Column(db.Integer, db.ForeignKey("users.id", ondelete="CASCADE"), nullable=False, unique=True, index=True)
    role = db.Column(db.String(20), nullable=False, default="member")  # member | admin
    joined_at = db.Column(db.DateTime, default=utc_now)
    invite_id = db.Column(db.Integer, db.ForeignKey("institution_invites.id", ondelete="SET NULL"), nullable=True)

    institution = db.relationship(
        "Institution",
        backref=db.backref("members", lazy=True, cascade="all, delete-orphan"),
    )
    user = db.relationship("User", backref=db.backref("institution_membership", uselist=False))
    invite = db.relationship("InstitutionInvite", foreign_keys=[invite_id])

    def __repr__(self) -> str:
        return f"<InstitutionMember user={self.user_id} inst={self.institution_id} {self.role}>"

