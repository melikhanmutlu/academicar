"""A PowerPoint file as slides that can be edited (presenter mode, presentation.py).

``model_slides["editable"]`` True marks a file waiting for the worker, "failed"
one that could not be read; its slides are then the pages of its PDF preview, as
without this. The reading itself is ``converters/pptx_slides.py``. Slides made
before are not thrown away: every slide that showed a page of the file becomes
that page's editable version, and the slides as they were are kept as a version
(talk_versions.py).
"""

from __future__ import annotations

import logging
import os
import shutil
import tempfile

from flask import Blueprint, abort, current_app, jsonify
from flask_login import login_required
from sqlalchemy.exc import SQLAlchemyError

from converters.pptx_slides import convert_apart
from models import Model3D, ProjectAttachment, db
from services.r2_mirror import ensure_local, mirror_file
from talk_versions import _keep, content

logger = logging.getLogger(__name__)
talk_import_bp = Blueprint("talk_import", __name__)


def is_powerpoint(attachment: ProjectAttachment) -> bool:
    return (attachment.source_path or "").lower().endswith((".ppt", ".pptx"))


def waiting(attachment: ProjectAttachment) -> bool:
    raw = attachment.model_slides
    return isinstance(raw, dict) and raw.get("editable") is True


def ask_for_slides(attachment: ProjectAttachment) -> None:
    raw = attachment.model_slides
    raw = raw if isinstance(raw, dict) else {"legacy": raw} if raw else {}
    attachment.model_slides = {**raw, "editable": True}


def _together(old: list[dict], made: list[dict]) -> list[dict]:
    """The slides of before, with the file's pages replaced by their editable
    versions; a model beside a page, notes and elements put on it stay."""
    by_page = {slide["from"]: slide for slide in made if slide.get("from")}
    slides = []
    for slide in old:
        new = by_page.get(slide.get("page")) if slide.get("layout") == "page" else None
        if new:
            own = {key: value for key, value in slide.items() if key not in ("layout", "page", "items")}
            slide = {**new, **own, "items": [*new.get("items", []), *slide.get("items", [])]}
        slides.append(slide)
    return slides


def make_slides(attachment: ProjectAttachment) -> bool:
    """Reads the attachment's file (minutes for a long one: the worker's job).
    The caller commits."""
    from presentation import MAX_TALK_MEDIA_BYTES, _clean_for, _named_models, talk_media_paths

    raw = dict(attachment.model_slides or {})
    raw.pop("editable", None)
    folder = current_app.config["PDF_FOLDER"]
    source = os.path.join(folder, os.path.basename(attachment.source_path))
    prefix = f"talk_{attachment.id}_"
    with tempfile.TemporaryDirectory(prefix="academicar-slides-") as workdir:
        ensure_local(source, f"pdfs/{os.path.basename(source)}")
        made = convert_apart(source, workdir, prefix)
        files = [name for name in os.listdir(workdir) if name.startswith(prefix)] if made else []
        size = sum(os.path.getsize(path) for path in talk_media_paths(attachment.id))
        size += sum(os.path.getsize(os.path.join(workdir, name)) for name in files)
        if not made or size > MAX_TALK_MEDIA_BYTES:
            attachment.model_slides = {**raw, "editable": "failed"}
            return False
        before = content(raw)
        talk = {"deck": {**made["deck"], **(raw.get("deck") or {})}, "slides": _together(raw["slides"], made["slides"])} if before else made
        for old in reversed(raw.get("legacy") or []):  # 3D slides from before slides had layouts
            at = next((n + 1 for n, slide in enumerate(made["slides"]) if slide.get("from") == old.get("after")), 0)
            made["slides"].insert(at, {"layout": "model", "model_id": old.get("model_id")})
        models = Model3D.query.filter(Model3D.id.in_(_named_models(talk))).all()
        clean = _clean_for(attachment, {**talk, "v": 2}, None, models)
        for name in files:
            shutil.move(os.path.join(workdir, name), os.path.join(folder, name))
            mirror_file(os.path.join(folder, name), f"pdfs/{name}")
        if before:
            _keep(attachment, before)
        attachment.model_slides = {**clean, **{key: raw[key] for key in ("share", "draft") if raw.get(key)}}
    return True


@talk_import_bp.route("/p/<slug>/materials/<int:attachment_id>/present/editable", methods=["POST"])
@login_required
def make_editable(slug, attachment_id):
    """"Make the slides editable" for a PowerPoint file taken in as pages."""
    from app import _run_jobs_inline
    from presentation import _presenter_material_or_abort

    _, attachment = _presenter_material_or_abort(slug, attachment_id)
    if not is_powerpoint(attachment):
        abort(404)
    if attachment.preview_status not in ("pending", "processing"):
        ask_for_slides(attachment)
        attachment.preview_status = "pending"
        if _run_jobs_inline(current_app):
            make_slides(attachment)
            attachment.preview_status = "ready"
    try:
        db.session.commit()
    except SQLAlchemyError:
        db.session.rollback()
        return jsonify({"ok": False, "error": "This could not be saved. Please try again."}), 503
    return jsonify({"ok": True})
