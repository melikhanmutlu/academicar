"""A PowerPoint file as slides that can be edited (presenter mode, presentation.py).

``model_slides["editable"]`` True marks a file waiting for the worker, "failed"
one that could not be read; its slides are then the pages of its PDF preview, as
without this. The reading itself is ``converters/pptx_slides.py``. Slides made
before are not thrown away: every slide that showed a page of the file becomes
that page's editable version, and the slides as they were are kept as a version
(talk_versions.py).

``TalkInsert`` rows are files whose slides go into a presentation that exists:
the editor sends the file, the worker reads it (``read_next_insert``), and the
person chooses from its slides. Media of slides left out is removed with the
presentation's other unused files.
"""

from __future__ import annotations

import glob
import logging
import os
import shutil
import tempfile
import time
import uuid
from datetime import timedelta

from flask import Blueprint, abort, current_app, jsonify, request
from flask_login import login_required
from sqlalchemy.exc import SQLAlchemyError

from converters.pptx_slides import convert_apart
from models import Model3D, ProjectAttachment, TalkInsert, db, utc_now
from services.r2_mirror import ensure_local, mirror_file
from talk_versions import _keep, content

logger = logging.getLogger(__name__)
talk_import_bp = Blueprint("talk_import", __name__)
INSERT_DAYS = 1  # a file sent for its slides, and what was read from it, are kept this long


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


# --- slides of a file for a presentation that exists ------------------------

def _remove_file(path: str) -> None:
    try:
        os.remove(path)
    except OSError:
        pass


def _drop_old_inserts() -> None:
    TalkInsert.query.filter(TalkInsert.created_at < utc_now() - timedelta(days=INSERT_DAYS)).delete(synchronize_session=False)
    for path in glob.glob(os.path.join(glob.escape(current_app.config["PDF_FOLDER"]), "insert_*")):
        try:
            if os.path.getmtime(path) < time.time() - INSERT_DAYS * 24 * 3600:
                os.remove(path)
        except OSError:
            continue


def read_insert(row: TalkInsert) -> None:
    """Reads the row's file (the worker's job). The caller commits."""
    from presentation import MAX_TALK_MEDIA_BYTES, _clean_for, talk_media_paths

    folder = current_app.config["PDF_FOLDER"]
    source = os.path.join(folder, os.path.basename(row.file))
    prefix = f"talk_{row.attachment_id}_"
    row.state = "failed"
    try:
        with tempfile.TemporaryDirectory(prefix="academicar-slides-") as workdir:
            made = convert_apart(source, workdir, prefix)
            if not made:
                return
            files = [name for name in os.listdir(workdir) if name.startswith(prefix)]
            size = sum(os.path.getsize(path) for path in talk_media_paths(row.attachment_id))
            if size + sum(os.path.getsize(os.path.join(workdir, name)) for name in files) > MAX_TALK_MEDIA_BYTES:
                return
            for slide in made["slides"]:
                slide.pop("from", None)  # a page of the other file
                for item in slide.get("items", []):  # texts in the file's own font say nothing about it
                    if item.get("type") in ("text", "table", "chart", "rect", "ellipse", "shape"):
                        item.setdefault("font", made["deck"].get("font"))
            attachment = db.session.get(ProjectAttachment, row.attachment_id)
            row.slides = _clean_for(attachment, {**made, "v": 2}, None, [])["slides"]
            for name in files:
                shutil.move(os.path.join(workdir, name), os.path.join(folder, name))
                mirror_file(os.path.join(folder, name), f"pdfs/{name}")
            row.state = "ready"
    finally:
        _remove_file(source)


def read_next_insert(app) -> bool:
    """Worker step: reads one waiting file. True when there was one."""
    with app.app_context():
        # A worker killed in the middle leaves a row "working".
        TalkInsert.query.filter(
            TalkInsert.state == "working", TalkInsert.created_at < utc_now() - timedelta(minutes=30),
        ).update({"state": "failed"}, synchronize_session=False)
        row = TalkInsert.query.filter_by(state="waiting").order_by(TalkInsert.id).first()
        if row is None:
            db.session.commit()
            return False
        row.state = "working"
        db.session.commit()
        row_id = row.id
        try:
            read_insert(row)
            db.session.commit()
        except Exception:
            logger.exception("Slides could not be read for a presentation")
            db.session.rollback()
            TalkInsert.query.filter_by(id=row_id).update({"state": "failed"})
            db.session.commit()
        return True


@talk_import_bp.route("/p/<slug>/materials/<int:attachment_id>/present/insert", methods=["POST"])
@login_required
def insert_file(slug, attachment_id):
    """A PPT or PPTX file whose slides are wanted in this presentation."""
    from app import _run_jobs_inline, validate_presentation_file
    from presentation import _presenter_material_or_abort
    from services.storage_service import StorageError, safe_save_file

    _, attachment = _presenter_material_or_abort(slug, attachment_id)
    upload = request.files.get("file")
    extension = os.path.splitext(upload.filename or "")[1].lower().lstrip(".") if upload else ""
    if extension not in ("ppt", "pptx"):
        return jsonify({"ok": False, "error": "Choose a PowerPoint (PPTX, PPT) or PDF file."}), 400
    if TalkInsert.query.filter(TalkInsert.attachment_id == attachment.id, TalkInsert.state.in_(("waiting", "working"))).count() >= 3:
        return jsonify({"ok": False, "error": "Other files are still being read. Try again in a minute."}), 429
    name = f"insert_{uuid.uuid4().hex}.{extension}"
    path = os.path.join(current_app.config["PDF_FOLDER"], name)
    try:
        safe_save_file(upload, path)
        if validate_presentation_file(path, extension):
            _remove_file(path)
            return jsonify({"ok": False, "error": "This file is not a PowerPoint presentation."}), 400
        _drop_old_inserts()
        row = TalkInsert(attachment_id=attachment.id, file=name)
        db.session.add(row)
        db.session.flush()
        if _run_jobs_inline(current_app):
            read_insert(row)
        db.session.commit()
    except (StorageError, SQLAlchemyError):
        db.session.rollback()
        _remove_file(path)
        logger.exception("A file for its slides could not be kept")
        return jsonify({"ok": False, "error": "The file could not be saved. Please try again."}), 503
    return jsonify({"ok": True, "id": row.id}), 201


@talk_import_bp.route("/p/<slug>/materials/<int:attachment_id>/present/insert/<int:insert_id>")
@login_required
def inserted_slides(slug, attachment_id, insert_id):
    from presentation import _presenter_material_or_abort

    _, attachment = _presenter_material_or_abort(slug, attachment_id)
    row = TalkInsert.query.filter_by(id=insert_id, attachment_id=attachment.id).first_or_404()
    response = jsonify({"ok": True, "state": row.state, "slides": row.slides or []})
    response.headers["Cache-Control"] = "no-store"
    return response
