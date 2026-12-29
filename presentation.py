"""Presenting 3D models at a talk without switching windows or needing the internet.

Two routes, both for project editors:

* PowerPoint-ready GLB (``/models/<id>/powerpoint``): the worker (job
  ``powerpoint_glb``) writes ``converted/<id>/powerpoint.glb`` with
  ``converters.powerpoint_export``; PowerPoint embeds it via Insert > 3D Models,
  so the deck works offline on any congress computer. ``powerpoint.json`` next
  to it records which GLB / default layer view it was built from.
* Presenter mode (``/p/<slug>/materials/<id>/present``): a talk, as full-screen
  slides: a material's PDF pages and slides made here from ready layouts (text,
  images, videos, live 3D), stored in ``ProjectAttachment.model_slides`` (see
  ``clean_talk``). "New talk" (``create_talk``) adds an attachment with
  ``file_type`` "talk", which visitors never see; one started from a PDF or
  PowerPoint keeps that file, the others have none. A service worker (``/present-sw.js``)
  keeps the page, the PDF and the models so it also runs offline. "Download
  talk" (``static/js/present-package.js``) builds one HTML file in the browser
  that opens on another computer without internet.
"""

from __future__ import annotations

import glob
import io
import json
import logging
import os
import re
import time
import uuid
from datetime import UTC, datetime

from flask import (
    Blueprint, abort, current_app, flash, jsonify, redirect, render_template, request, send_from_directory, url_for,
)
from flask_login import current_user, login_required
from sqlalchemy.exc import SQLAlchemyError

from collaborators import can_edit_project
from converters.powerpoint_export import POWERPOINT_MAX_TRIANGLES, build_powerpoint_glb
from layer_editor import default_ar_materials
from licensing import model_access_status, project_supports_feature
from models import ConversionJob, Model3D, Paper, ProjectAttachment, db
from services.r2_mirror import ensure_local, mirror_delete, mirror_file
from utils.security import require_model_editor

logger = logging.getLogger(__name__)

presentation_bp = Blueprint("presentation", __name__)

POWERPOINT_JOB = "powerpoint_glb"
# The viewer's font stylesheet (templates/viewer.html), so both share one saved copy.
FONTS_URL = "https://fonts.googleapis.com/css2?family=Inter:opsz,wght@14..32,400;14..32,500;14..32,600;14..32,700;14..32,800&display=swap"
TALK_TYPE = "talk"  # ProjectAttachment.file_type of a "New talk": seen by editors only, with or without a file
MAX_SLIDES = 400
MAX_SLIDE_TITLE = 200
MAX_SLIDE_TEXT = 2000
MAX_CLICK_STEPS = 12
MAX_NOTES = 4000
LAYOUTS = ("page", "title", "text", "text_media", "media", "model", "compare", "references")
VIEWER_LAYOUTS = ("page", "text", "model")  # may carry the viewer; "compare" carries two
MOTIONS = ("turn", "closer", "sweep", "explode")
TRANSITIONS = ("none", "fade", "push")
MOVE_SPEEDS = ("none", "fast", "normal", "slow")
DECK_CHOICES = {
    "transition": TRANSITIONS,
    "speed": MOVE_SPEEDS,
    "theme": ("light", "paper", "dark", "navy"),
    "accent": ("orange", "blue", "green", "crimson", "violet", "gold"),
    "font": ("sans", "serif"),
}
# Pictures and videos on slides: PDF_FOLDER/talk_<attachment>_<uuid>.<ext>, so
# backups and the off-site mirror already cover them.
MEDIA_NAME = re.compile(r"talk_(\d+)_[0-9a-f]{32}\.(png|jpg|webp|gif|mp4|webm)")
MEDIA_TYPES = {
    "image/png": "png", "image/jpeg": "jpg", "image/webp": "webp", "image/gif": "gif",
    "video/mp4": "mp4", "video/webm": "webm",
}
MAX_IMAGE_BYTES = 15 * 1024 * 1024
MAX_VIDEO_BYTES = 100 * 1024 * 1024
MAX_TALK_MEDIA_BYTES = 500 * 1024 * 1024
MAX_IMAGE_EDGE = 2560
UNUSED_MEDIA_SECONDS = 24 * 3600  # undo can still bring a removed picture back meanwhile


# --------------------------------------------------------------------------
# PowerPoint-ready GLB
# --------------------------------------------------------------------------

def powerpoint_paths(model: Model3D) -> tuple[str, str]:
    folder = os.path.join(current_app.config["CONVERTED_FOLDER"], model.id)
    return os.path.join(folder, "powerpoint.glb"), os.path.join(folder, "powerpoint.json")


def powerpoint_signature(model: Model3D) -> str:
    """What the PowerPoint file depends on: the GLB (version, size, mtime, so a
    recolour or replacement counts) and the saved default layer view."""
    hidden, faded = default_ar_materials(model)
    stat = None
    if model.glb_path and os.path.exists(model.glb_path):
        st = os.stat(model.glb_path)
        stat = [st.st_size, st.st_mtime_ns]
    return json.dumps(
        [model.version or 1, stat, sorted(hidden), sorted(faded.items()), POWERPOINT_MAX_TRIANGLES],
        separators=(",", ":"),
    )


def _built_signature(sidecar: str) -> str | None:
    try:
        with open(sidecar, encoding="utf-8") as fh:
            return json.load(fh).get("signature")
    except (OSError, ValueError, AttributeError):
        return None


def _latest_job(model: Model3D) -> ConversionJob | None:
    return (
        ConversionJob.query.filter_by(model_id=model.id, job_type=POWERPOINT_JOB)
        .order_by(ConversionJob.id.desc())
        .first()
    )


def powerpoint_state(model: Model3D) -> dict:
    """{"status": ready | preparing | failed | missing, ...} for the button."""
    glb, sidecar = powerpoint_paths(model)
    signature = powerpoint_signature(model)
    if os.path.exists(glb) and _built_signature(sidecar) == signature:
        return {
            "status": "ready",
            "download_url": url_for("presentation.powerpoint_download", model_id=model.id),
            "size_bytes": os.path.getsize(glb),
        }
    job = _latest_job(model)
    if job is not None and job.status in {"pending", "processing"}:
        return {"status": "preparing"}
    if job is not None and job.status == "failed" and (job.payload or {}).get("signature") == signature:
        return {"status": "failed", "error": "The PowerPoint file could not be prepared for this model."}
    return {"status": "missing"}


def process_powerpoint_glb_job(app, *, model_id: str, job_id: int | None = None, signature: str | None = None) -> None:
    """Worker step for the ``powerpoint_glb`` job (optional: a failure is
    recorded on the job only, never on the model)."""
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
            if model is None or not model.glb_path:
                error = "Model or its GLB path is missing."
            else:
                ensure_local(model.glb_path, f"converted/{model_id}/model.glb")
                if not os.path.exists(model.glb_path):
                    error = "The converted GLB file is missing."
                else:
                    glb, sidecar = powerpoint_paths(model)
                    current = powerpoint_signature(model)
                    hidden, faded = default_ar_materials(model)
                    if build_powerpoint_glb(model.glb_path, glb, hidden, faded):
                        with open(sidecar, "w", encoding="utf-8") as fh:
                            json.dump({"signature": current, "built_at": datetime.now(UTC).isoformat()}, fh)
                    else:
                        error = "The PowerPoint GLB could not be built."
                    if job is not None:
                        job.payload = {**(job.payload or {}), "signature": current}
        except Exception as exc:
            db.session.rollback()
            logger.exception("PowerPoint GLB job failed for model %s", model_id)
            error = f"{type(exc).__name__}: {exc}"[:500]
        if job is not None:
            job.status = "failed" if error else "completed"
            job.error = error
            job.finished_at = datetime.now(UTC)
        try:
            db.session.commit()
        except SQLAlchemyError:
            db.session.rollback()


def _powerpoint_model_or_abort(model_id: str) -> Model3D:
    model = db.session.get(Model3D, model_id)
    if model is None:
        abort(404)
    if model_access_status(model) != "active":
        abort(409)
    return model


@presentation_bp.route("/models/<model_id>/powerpoint", methods=["GET", "POST"])
@login_required
@require_model_editor
def powerpoint_prepare(model_id):
    """GET: the PowerPoint file's state. POST: queue it when it is missing or stale."""
    model = _powerpoint_model_or_abort(model_id)
    state = powerpoint_state(model)
    if request.method == "POST" and state["status"] in {"missing", "failed"}:
        from app import enqueue_conversion_job, log_audit

        try:
            enqueue_conversion_job(
                current_app._get_current_object(), model=model, job_type=POWERPOINT_JOB,
                job_kwargs={"model_id": model.id, "signature": powerpoint_signature(model)},
            )
        except SQLAlchemyError:
            db.session.rollback()
            logger.exception("Could not queue the PowerPoint GLB for model %s", model.id)
            return jsonify({"status": "failed", "error": "Could not start preparing the file. Try again."}), 503
        log_audit("model_powerpoint_requested", user_id=current_user.id, resource_id=model.id)
        state = powerpoint_state(model)
    return jsonify(state)


@presentation_bp.route("/models/<model_id>/powerpoint.glb")
@login_required
@require_model_editor
def powerpoint_download(model_id):
    model = _powerpoint_model_or_abort(model_id)
    if powerpoint_state(model)["status"] != "ready":
        abort(404)
    glb, _ = powerpoint_paths(model)
    base = os.path.splitext(model.display_name or model.original_filename or "model")[0]
    safe = "".join(ch if ch.isalnum() or ch in "-_ " else "_" for ch in base).strip() or "model"
    response = send_from_directory(
        os.path.dirname(glb), os.path.basename(glb), mimetype="model/gltf-binary",
        as_attachment=True, download_name=f"{safe[:80]} (PowerPoint).glb",
    )
    response.headers["Cache-Control"] = "private, no-store"
    return response


# --------------------------------------------------------------------------
# Presenter mode
# --------------------------------------------------------------------------

def _presentable_models(project: Paper) -> list[Model3D]:
    return [m for m in project.models if model_access_status(m) == "active"]


def clean_talk(raw, page_count: int | None, model_ids: set[str], scene_ids: dict | None = None,
               attachment_id: int | None = None) -> dict | None:
    """Whitelist a talk: ``{"v": 2, "deck": {...}, "slides": [...]}``, slides in order.

    Every slide has a ``layout``. A ``page`` shows PDF page ``page`` (``skip``
    leaves it out when presenting); the others hold ``title`` / ``text`` and,
    by layout, ``media`` (a file of this talk; ``loop`` for videos) or models.
    A slide with the viewer (VIEWER_LAYOUTS) holds ``model_id`` / ``scene_id``,
    an optional ``motion`` (MOTIONS, played once the scene has arrived) and
    ``steps`` (more scenes, one per click, ``[{"scene_id", "motion"}]``);
    ``hold`` (page, text) keeps the model of the slide before it open instead;
    ``compare`` holds a second one in ``b``. ``reveal``: one text line per click.
    ``notes``: for the speaker only.
    ``deck`` holds the talk-wide choices (DECK_CHOICES) and the ``logo`` file.
    Unknown models, scenes and files are dropped, the slide stays."""
    if not isinstance(raw, dict) or not isinstance(raw.get("slides"), list):
        return None

    def viewer(item):
        model_id = item.get("model_id")
        if not isinstance(model_id, str) or model_id not in model_ids:
            return {"model_id": None, "scene_id": None}
        return {"model_id": model_id, "scene_id": scene(model_id, item.get("scene_id"))}

    def scene(model_id, scene_id):
        if isinstance(scene_id, bool) or not isinstance(scene_id, int):
            return None
        return scene_id if scene_id in (scene_ids or {}).get(model_id, set()) else None

    def motion(item):
        return item["motion"] if item.get("motion") in MOTIONS else None

    def media(name):
        match = MEDIA_NAME.fullmatch(name) if isinstance(name, str) else None
        return name if match and int(match.group(1)) == attachment_id else None

    slides = []
    for item in raw["slides"][:MAX_SLIDES]:
        if not isinstance(item, dict) or item.get("layout") not in LAYOUTS:
            continue
        layout = item["layout"]
        slide = {"layout": layout}
        if layout == "page":
            page = item.get("page")
            if isinstance(page, bool) or not isinstance(page, int) or page < 1 or (page_count is not None and page > page_count):
                continue
            slide["page"] = page
        else:
            for key, limit in (("title", MAX_SLIDE_TITLE), ("text", MAX_SLIDE_TEXT)):
                slide[key] = item[key][:limit] if isinstance(item.get(key), str) else ""
            if item.get("reveal") is True:
                slide["reveal"] = True
        if isinstance(item.get("notes"), str) and item["notes"].strip():
            slide["notes"] = item["notes"][:MAX_NOTES]
        if item.get("skip") is True:
            slide["skip"] = True
        if layout in ("text_media", "media"):
            slide["media"] = media(item.get("media"))
            if item.get("loop") is True:
                slide["loop"] = True
        if layout in VIEWER_LAYOUTS or layout == "compare":
            slide.update(viewer(item))
        if layout == "compare":
            slide["b"] = viewer(item["b"] if isinstance(item.get("b"), dict) else {})
        elif item.get("hold") is True and layout in ("page", "text") and not slide["model_id"]:
            slide["hold"] = True
        elif slide.get("model_id"):
            if motion(item):
                slide["motion"] = motion(item)
            steps = item.get("steps") if isinstance(item.get("steps"), list) else []
            steps = [
                {"scene_id": scene(slide["model_id"], step.get("scene_id")), "motion": motion(step)}
                for step in steps[:MAX_CLICK_STEPS] if isinstance(step, dict)
            ]
            if steps:
                slide["steps"] = steps
        slides.append(slide)

    given = raw.get("deck") if isinstance(raw.get("deck"), dict) else {}
    deck = {key: given[key] for key, allowed in DECK_CHOICES.items() if given.get(key) in allowed}
    minutes = given.get("minutes")
    if isinstance(minutes, int) and not isinstance(minutes, bool) and 1 <= minutes <= 600:
        deck["minutes"] = minutes  # length of the talk, for the speaker's clock
    if media(given.get("logo")):
        deck["logo"] = given["logo"]
    return {"v": 2, "deck": deck, "slides": slides}


def stored_talk(attachment: ProjectAttachment, models: list[Model3D]) -> dict | None:
    """The saved talk, or None when nothing was saved yet. Talks saved before
    slides had layouts are a list of 3D slides placed after PDF pages
    (``[{"after", "model_id"}]``): the browser, which knows the page count,
    turns ``{"legacy": [...]}`` into the pages with those slides between them."""
    model_ids = {m.id for m in models}
    raw = attachment.model_slides
    if isinstance(raw, list):
        legacy = [
            {"after": item["after"], "model_id": item["model_id"]} for item in raw
            if isinstance(item, dict) and isinstance(item.get("after"), int) and item.get("model_id") in model_ids
        ]
        return {"legacy": legacy} if legacy else None
    return clean_talk(raw, None, model_ids, _scene_ids(models), attachment.id)


def talk_media_paths(attachment_id: int) -> list[str]:
    pattern = os.path.join(glob.escape(current_app.config["PDF_FOLDER"]), f"talk_{int(attachment_id)}_*")
    return [path for path in glob.glob(pattern) if MEDIA_NAME.fullmatch(os.path.basename(path))]


def delete_talk_media(paths: list[str]) -> None:
    for path in paths:
        try:
            os.remove(path)
        except FileNotFoundError:
            pass
        except OSError:
            logger.warning("Could not remove talk media %s", os.path.basename(path), exc_info=True)
            continue
        mirror_delete(f"pdfs/{os.path.basename(path)}")


def _drop_unused_media(attachment: ProjectAttachment) -> None:
    used = json.dumps(attachment.model_slides or {})
    old = time.time() - UNUSED_MEDIA_SECONDS
    unused = []
    for path in talk_media_paths(attachment.id):
        try:
            if os.path.basename(path) not in used and os.path.getmtime(path) < old:
                unused.append(path)
        except OSError:
            continue
    delete_talk_media(unused)


def _scene_ids(models: list[Model3D]) -> dict[str, set[int]]:
    from scenes import scenes_enabled

    return {m.id: {scene.id for scene in m.scenes} if scenes_enabled(m) else set() for m in models}


def _presenter_material_or_abort(slug: str, attachment_id: int) -> tuple[Paper, ProjectAttachment]:
    from app import active_paper_query

    project = active_paper_query().filter_by(slug=slug).first_or_404()
    if not can_edit_project(project):
        abort(403)
    if not project_supports_feature(project, "presentation_library"):
        abort(403)
    attachment = ProjectAttachment.query.filter_by(id=attachment_id, project_id=project.id).first_or_404()
    return project, attachment


def _model_payload(model: Model3D, slug: str, attachment_id: int) -> dict:
    from app import model_asset_token
    from viewer_lighting import model_lighting

    from layer_editor import model_layers
    from scenes import scenes_enabled

    hidden, faded = default_ar_materials(model)
    lighting = model_lighting(model)
    environment = lighting.get("environment")
    return {
        "id": model.id,
        "name": model.display_name or model.original_filename or "3D model",
        "src": url_for("serve_glb", unique_id=model.id, filename="model.glb") + f"?v={model_asset_token(model)}",
        "expires": model.access_expires_at.isoformat() if model.access_expires_at else None,
        "poster": url_for("serve_poster", unique_id=model.id) if model.poster_path else None,
        "parts": len(model_layers(model)),
        "hidden": sorted(hidden),
        "faded": faded,
        "exposure": lighting.get("exposure", 1),
        "shadow_intensity": lighting.get("shadow_intensity", 1),
        "shadow_softness": lighting.get("shadow_softness", 1),
        "environment": url_for("static", filename="environments/studio.webp") if environment == "studio" else environment,
        # The real viewer for the split view: the embed in its full layout,
        # with every visitor tool (see view_model's ``presenter`` flag), served
        # under the presenter page so its service worker keeps it offline.
        "viewer_url": url_for(
            "presentation.present_viewer", slug=slug, attachment_id=attachment_id, model_id=model.id,
            embed=1, presenter=1,
        ),
        "scenes": [
            {"id": scene.id, "title": scene.title, "description": scene.description or ""} for scene in model.scenes
        ] if scenes_enabled(model) else [],
    }


def draft_slides(project: Paper, models: list[Model3D]) -> list[dict]:
    """A first version of a talk from what the project already holds: a title
    slide, the abstract, one slide per saved scene (or per model) with the
    scene's own title and text, and the project's articles as references."""
    from scenes import scenes_enabled

    byline = " · ".join(str(part) for part in (project.authors, project.institution, project.year) if part)
    slides = [{"layout": "title", "title": project.title or "", "text": byline}]
    article = next((a for a in project.articles if (a.abstract or "").strip()), None)
    abstract = " ".join((project.abstract or (article.abstract if article else "") or "").split())
    if abstract:
        sentences = re.split(r"(?<=[.!?])\s+(?=[A-ZÀ-ÖØ-ÞĀ-Ž0-9])", abstract)
        slides.append({"layout": "text", "title": "Overview", "text": "\n".join(sentences[:4]), "reveal": True})
    for model in models:
        name = model.display_name or os.path.splitext(model.original_filename or "")[0] or "3D model"
        scenes = list(model.scenes) if scenes_enabled(model) else []
        if not scenes:
            slides.append({"layout": "text", "title": name, "text": model.description or "", "model_id": model.id})
        for scene in scenes:
            slides.append({
                "layout": "text", "title": scene.title, "text": scene.description or "",
                "model_id": model.id, "scene_id": scene.id,
            })
    references = []
    for item in project.articles:
        year = f"({item.year})" if item.year else None
        parts = [part for part in (item.authors, year, item.title) if part]
        if item.doi:
            parts.append(f"https://doi.org/{item.doi}")
        if parts:
            references.append(" ".join(parts))
    if references:
        slides.append({"layout": "references", "title": "References", "text": "\n".join(references)})
    return slides


@presentation_bp.route("/projects/<slug>/talks", methods=["POST"])
@login_required
def create_talk(slug):
    """"New talk": from scratch, drafted from the project, or from a PDF or
    PowerPoint file (the worker turns PowerPoint into PDF pages)."""
    from app import active_paper_query, add_project_attachments, cleanup_file

    project = active_paper_query().filter_by(slug=slug).first_or_404()
    if not can_edit_project(project) or not project_supports_feature(project, "presentation_library"):
        abort(403)
    start = request.form.get("start")
    back = redirect(url_for("project_detail", slug=slug, _anchor="talks"))
    title = (request.form.get("title") or "").strip()
    new_paths = []
    try:
        if start == "upload":
            if not any(item and item.filename for item in request.files.getlist("materials[]")):
                flash("Choose a PDF or PowerPoint file.", "danger")
                return back
            new_paths = add_project_attachments(project, request.form, request.files)
            db.session.flush()
            talk = ProjectAttachment.query.filter_by(project_id=project.id).order_by(ProjectAttachment.id.desc()).first()
            talk.file_type = TALK_TYPE
            talk.title = title[:300] or talk.title
        else:
            models = _presentable_models(project)
            slides = draft_slides(project, models) if start == "draft" else [{"layout": "title", "title": "", "text": ""}]
            title = title or (project.title if start == "draft" else "Untitled talk")
            talk = ProjectAttachment(
                project_id=project.id, title=title[:300], original_filename=TALK_TYPE, file_type=TALK_TYPE, source_path="",
                model_slides=clean_talk({"slides": slides}, 0, {m.id for m in models}, _scene_ids(models)),
                order_index=len(project.attachments),
            )
            db.session.add(talk)
        db.session.commit()
    except (OSError, ValueError, SQLAlchemyError) as exc:
        db.session.rollback()
        for path in new_paths:
            cleanup_file(path)
        if not isinstance(exc, ValueError):
            logger.exception("Could not create a talk")
        flash(str(exc) if isinstance(exc, ValueError) else "The talk could not be created. Please try again.", "danger")
        return back
    for path in new_paths:
        mirror_file(path, f"pdfs/{os.path.basename(path)}")
    return redirect(url_for("presentation.present_material", slug=slug, attachment_id=talk.id, edit=1))


@presentation_bp.route("/p/<slug>/materials/<int:attachment_id>/present")
@login_required
def present_material(slug, attachment_id):
    project, attachment = _presenter_material_or_abort(slug, attachment_id)
    models = _presentable_models(project)
    _drop_unused_media(attachment)
    base = {"slug": slug, "attachment_id": attachment.id}
    return render_template(
        "presenter.html",
        paper=project,
        attachment=attachment,
        ready=bool(attachment.preview_pdf_path) or not attachment.source_path,
        pdf_url=url_for("project_attachment_preview", **base) if attachment.preview_pdf_path else None,
        preview_pending=(not attachment.preview_pdf_path and attachment.preview_status in {"pending", "processing"}),
        models=[_model_payload(m, slug, attachment.id) for m in models],
        talk=stored_talk(attachment, models),
        save_url=url_for("presentation.save_talk", **base),
        media_url=url_for("presentation.upload_talk_media", **base),
        fonts_url=FONTS_URL,
        back_url=(
            url_for("project_detail", slug=slug, _anchor="talks") if attachment.file_type == TALK_TYPE
            else url_for("project_attachment_reader", **base)
        ),
    )


@presentation_bp.route("/p/<slug>/materials/<int:attachment_id>/present/slides", methods=["POST"])
@login_required
def save_talk(slug, attachment_id):
    project, attachment = _presenter_material_or_abort(slug, attachment_id)
    payload = request.get_json(silent=True) or {}
    page_count = payload.get("page_count")
    page_count = page_count if isinstance(page_count, int) and not isinstance(page_count, bool) and page_count >= 0 else None
    models = _presentable_models(project)
    talk = clean_talk(payload, page_count, {m.id for m in models}, _scene_ids(models), attachment.id)
    if talk is None:
        return jsonify({"ok": False, "error": "The slides are invalid."}), 400
    attachment.model_slides = talk
    title = payload.get("title")
    if isinstance(title, str) and title.strip():
        attachment.title = title.strip()[:300]
    try:
        db.session.commit()
    except SQLAlchemyError:
        db.session.rollback()
        return jsonify({"ok": False, "error": "Could not save the slides."}), 503
    return jsonify({"ok": True, **talk})


@presentation_bp.route("/p/<slug>/materials/<int:attachment_id>/present/media", methods=["POST"])
@login_required
def upload_talk_media(slug, attachment_id):
    """A picture or video for a slide. Pictures are turned upright, shrunk to
    MAX_IMAGE_EDGE and re-encoded, which drops their EXIF / GPS data."""
    from PIL import Image, ImageOps

    from model_media import _sniff

    _, attachment = _presenter_material_or_abort(slug, attachment_id)
    upload = request.files.get("file")
    ext = MEDIA_TYPES.get((upload.mimetype or "").split(";")[0].strip().lower()) if upload else None
    if not ext:
        return jsonify({"ok": False, "error": "Choose a PNG, JPEG, WebP or GIF picture, or an MP4 or WebM video."}), 400
    video = ext in ("mp4", "webm")
    limit = MAX_VIDEO_BYTES if video else MAX_IMAGE_BYTES
    data = upload.read(limit + 1)
    if len(data) > limit:
        return jsonify({"ok": False, "error": f"This {'video' if video else 'picture'} is larger than {limit // (1024 * 1024)} MB."}), 400
    if not _sniff(data, "video" if video else "image", ext):
        return jsonify({"ok": False, "error": "This file could not be read."}), 400
    if not video and ext != "gif":  # re-encoding a GIF would stop its animation
        try:
            with Image.open(io.BytesIO(data)) as image:
                image = ImageOps.exif_transpose(image)
                image.thumbnail((MAX_IMAGE_EDGE, MAX_IMAGE_EDGE), Image.LANCZOS)
                if ext == "jpg" and image.mode != "RGB":
                    image = image.convert("RGB")
                out = io.BytesIO()
                image.save(out, {"jpg": "JPEG", "png": "PNG", "webp": "WEBP"}[ext], **({} if ext == "png" else {"quality": 90}))
                data = out.getvalue()
        except (OSError, ValueError, SyntaxError, Image.DecompressionBombError):
            return jsonify({"ok": False, "error": "This picture could not be read."}), 400
    if sum(os.path.getsize(path) for path in talk_media_paths(attachment.id)) + len(data) > MAX_TALK_MEDIA_BYTES:
        return jsonify({"ok": False, "error": f"A talk holds at most {MAX_TALK_MEDIA_BYTES // (1024 * 1024)} MB of pictures and videos."}), 400
    name = f"talk_{attachment.id}_{uuid.uuid4().hex}.{ext}"
    path = os.path.join(current_app.config["PDF_FOLDER"], name)
    try:
        with open(path, "wb") as handle:
            handle.write(data)
    except OSError:
        logger.exception("Could not store talk media")
        return jsonify({"ok": False, "error": "The file could not be saved. Please try again."}), 500
    mirror_file(path, f"pdfs/{name}")
    return jsonify({"ok": True, "name": name}), 201


@presentation_bp.route("/p/<slug>/materials/<int:attachment_id>/present/media/<name>")
@login_required
def talk_media(slug, attachment_id, name):
    _, attachment = _presenter_material_or_abort(slug, attachment_id)
    match = MEDIA_NAME.fullmatch(name)
    if not match or int(match.group(1)) != attachment.id:
        abort(404)
    folder = current_app.config["PDF_FOLDER"]
    ensure_local(os.path.join(folder, name), f"pdfs/{name}")
    if not os.path.isfile(os.path.join(folder, name)):
        abort(404)
    response = send_from_directory(folder, name, max_age=86400)
    response.headers["Cache-Control"] = "private, max-age=86400"
    response.headers["X-Content-Type-Options"] = "nosniff"
    return response


@presentation_bp.route("/p/<slug>/materials/<int:attachment_id>/present/viewer/<model_id>")
@login_required
def present_viewer(slug, attachment_id, model_id):
    """The viewer beside a slide (split view). The same page as
    ``/view/<id>?embed=1&presenter=1``, but under the presenter page's path:
    the presenter's service worker only controls that path, so this is what
    lets the full viewer, with its tools, run offline."""
    project, _ = _presenter_material_or_abort(slug, attachment_id)
    if model_id not in {m.id for m in _presentable_models(project)}:
        abort(404)
    return current_app.view_functions["view_model"](model_id)


@presentation_bp.route("/present-sw.js")
def presenter_service_worker():
    """Served from the site root so it may control the presenter pages
    (a worker under /static/js/ could only control /static/js/)."""
    response = send_from_directory(
        os.path.join(current_app.root_path, "static", "js"), "present-sw.js", mimetype="text/javascript",
    )
    response.headers["Cache-Control"] = "no-cache"
    # The worker's own fetches follow its own policy: it re-fetches what the
    # pages load (fonts, images, CDN scripts), which the pages' policies allow.
    response.headers["Content-Security-Policy"] = "default-src 'none'; connect-src 'self' https:"
    return response
