"""Presenting 3D models at a talk without switching windows or needing the internet.

Two routes, both for project editors:

* PowerPoint-ready GLB (``/models/<id>/powerpoint``): the worker (job
  ``powerpoint_glb``) writes ``converted/<id>/powerpoint.glb`` with
  ``converters.powerpoint_export``; PowerPoint embeds it via Insert > 3D Models,
  so the deck works offline on any congress computer. ``powerpoint.json`` next
  to it records which GLB / default layer view it was built from.
* Presenter mode (``/p/<slug>/materials/<id>/present``): a material's PDF pages
  as full-screen slides with live 3D model slides
  and title / text slides between them (``ProjectAttachment.model_slides``),
  and optionally the full viewer beside a slide. A service worker (``/present-sw.js``)
  keeps the page, the PDF and the models so it also runs offline. "Download
  talk" (``static/js/present-package.js``) builds one HTML file in the browser
  that opens on another computer without internet.
"""

from __future__ import annotations

import json
import logging
import os
from datetime import UTC, datetime

from flask import (
    Blueprint, abort, current_app, jsonify, render_template, request, send_from_directory, url_for,
)
from flask_login import current_user, login_required
from sqlalchemy.exc import SQLAlchemyError

from collaborators import can_edit_project
from converters.powerpoint_export import POWERPOINT_MAX_TRIANGLES, build_powerpoint_glb
from layer_editor import default_ar_materials
from licensing import model_access_status, project_supports_feature
from models import ConversionJob, Model3D, Paper, ProjectAttachment, db
from services.r2_mirror import ensure_local
from utils.security import require_model_editor

logger = logging.getLogger(__name__)

presentation_bp = Blueprint("presentation", __name__)

POWERPOINT_JOB = "powerpoint_glb"
# The viewer's font stylesheet (templates/viewer.html), so both share one saved copy.
FONTS_URL = "https://fonts.googleapis.com/css2?family=Inter:opsz,wght@14..32,400;14..32,500;14..32,600;14..32,700;14..32,800&display=swap"
MAX_MODEL_SLIDES = 40
MAX_SPLIT_PAGES = 300
MAX_TEXT_SLIDES = 100
MAX_SLIDE_TITLE = 200
MAX_SLIDE_TEXT = 2000
MAX_CLICK_STEPS = 12
MOTIONS = ("turn", "closer", "sweep", "explode")
TRANSITIONS = ("none", "fade", "push")
MOVE_SPEEDS = ("none", "fast", "normal", "slow")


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


def clean_model_slides(raw, page_count: int | None, model_ids: set[str], scene_ids: dict | None = None) -> list[dict]:
    """Whitelist the slides added to a material's pages. Three kinds share the list:

    * ``{"after": int, "model_id": str}``: a full-slide 3D model after page
      ``after`` (0..page_count), sorted, capped at MAX_MODEL_SLIDES;
    * ``{"after": int, "title": str, "text": str, "model_id": str | None,
      "scene_id": int | None}``: a title / text slide, optionally with the real
      viewer beside it, sorted in with the 3D slides, capped at MAX_TEXT_SLIDES;
    * ``{"page": int, "model_id": str, "scene_id": int | None}``: the real
      viewer beside page ``page`` (split view), one per page, capped at
      MAX_SPLIT_PAGES. ``scene_id`` must be one of that model's scenes
      (``scene_ids`` maps model id to its scene ids), otherwise it is dropped.

    A slide with a viewer may also hold ``"motion"`` (one of MOTIONS, played
    once its scene has arrived) and ``"steps"`` (more scenes, one per click,
    ``[{"scene_id", "motion"}]``); a text slide may hold ``"reveal": True``
    (one line per click). One ``{"deck": {"transition", "speed"}}`` entry, kept
    last, carries the talk-wide choices.

    Known models only (a text slide outlives its model); slides with ``after``
    come first, then the split pages in page order."""
    slides, split, deck = [], {}, {}

    def known_scene(model_id, scene_id):
        if isinstance(scene_id, bool) or not isinstance(scene_id, int):
            return None
        return scene_id if scene_id in (scene_ids or {}).get(model_id, set()) else None

    def animation(model_id, item):
        kept = {}
        if model_id and item.get("motion") in MOTIONS:
            kept["motion"] = item["motion"]
        steps = item.get("steps")
        steps = [
            {"scene_id": known_scene(model_id, s.get("scene_id")), "motion": s["motion"] if s.get("motion") in MOTIONS else None}
            for s in (steps if model_id and isinstance(steps, list) else [])[:MAX_CLICK_STEPS] if isinstance(s, dict)
        ]
        if steps:
            kept["steps"] = steps
        return kept

    for item in raw if isinstance(raw, list) else []:
        if not isinstance(item, dict):
            continue
        if isinstance(item.get("deck"), dict):
            for key, allowed in (("transition", TRANSITIONS), ("speed", MOVE_SPEEDS)):
                if item["deck"].get(key) in allowed:
                    deck[key] = item["deck"][key]
            continue
        model_id = item.get("model_id")
        is_text = "title" in item and "page" not in item
        if not isinstance(model_id, str) or model_id not in model_ids:
            if not is_text:
                continue
            model_id = None
        if "page" in item:
            page = item.get("page")
            if isinstance(page, bool) or not isinstance(page, int) or page < 1:
                continue
            if (page_count is not None and page > page_count) or page in split or len(split) >= MAX_SPLIT_PAGES:
                continue
            split[page] = {
                "page": page, "model_id": model_id, "scene_id": known_scene(model_id, item.get("scene_id")),
                **animation(model_id, item),
            }
            continue
        after = item.get("after")
        if isinstance(after, bool) or not isinstance(after, int):
            continue
        if after < 0 or (page_count is not None and after > page_count):
            continue
        if is_text:
            title, text = item.get("title"), item.get("text", "")
            if not isinstance(title, str) or not isinstance(text, str):
                continue
            if sum("title" in s for s in slides) >= MAX_TEXT_SLIDES:
                continue
            slides.append({
                "after": after, "title": title[:MAX_SLIDE_TITLE], "text": text[:MAX_SLIDE_TEXT],
                "model_id": model_id, "scene_id": known_scene(model_id, item.get("scene_id")),
                **animation(model_id, item), **({"reveal": True} if item.get("reveal") is True else {}),
            })
            continue
        if sum("title" not in s for s in slides) >= MAX_MODEL_SLIDES:
            continue
        slides.append({"after": after, "model_id": model_id})
    slides.sort(key=lambda s: s["after"])  # stable: keeps the order within a gap
    return slides + [split[page] for page in sorted(split)] + ([{"deck": deck}] if deck else [])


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


@presentation_bp.route("/p/<slug>/materials/<int:attachment_id>/present")
@login_required
def present_material(slug, attachment_id):
    project, attachment = _presenter_material_or_abort(slug, attachment_id)
    models = _presentable_models(project)
    slides = clean_model_slides(attachment.model_slides, None, {m.id for m in models}, _scene_ids(models))
    return render_template(
        "presenter.html",
        paper=project,
        attachment=attachment,
        pdf_url=(
            url_for("project_attachment_preview", slug=slug, attachment_id=attachment.id)
            if attachment.preview_pdf_path else None
        ),
        preview_pending=(not attachment.preview_pdf_path and attachment.preview_status in {"pending", "processing"}),
        models=[_model_payload(m, slug, attachment.id) for m in models],
        model_slides=slides,
        save_url=url_for("presentation.save_model_slides", slug=slug, attachment_id=attachment.id),
        fonts_url=FONTS_URL,
        reader_url=url_for("project_attachment_reader", slug=slug, attachment_id=attachment.id),
    )


@presentation_bp.route("/p/<slug>/materials/<int:attachment_id>/present/slides", methods=["POST"])
@login_required
def save_model_slides(slug, attachment_id):
    project, attachment = _presenter_material_or_abort(slug, attachment_id)
    payload = request.get_json(silent=True) or {}
    page_count = payload.get("page_count")
    page_count = page_count if isinstance(page_count, int) and not isinstance(page_count, bool) and page_count >= 0 else None
    models = _presentable_models(project)
    slides = clean_model_slides(payload.get("slides"), page_count, {m.id for m in models}, _scene_ids(models))
    attachment.model_slides = slides or None
    try:
        db.session.commit()
    except SQLAlchemyError:
        db.session.rollback()
        return jsonify({"ok": False, "error": "Could not save the slides."}), 503
    return jsonify({"ok": True, "slides": slides})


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
