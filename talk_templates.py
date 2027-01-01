"""An institution's own PowerPoint template as a design (presenter mode, presentation.py).

A ``TalkTemplate`` belongs to one person: the worker reads the PPT, PPTX or POTX
file once (``converters/pptx_template.py``) and the row keeps the result with its
pictures (``PDF_FOLDER/design_<id>_<hex>.<ext>``). "Use" gives a presentation its
own copy, ``deck.design`` "own" with ``deck.brand`` (``presentation.clean_brand``),
so a presentation stays as it is when the template is changed or deleted.
"""

from __future__ import annotations

import glob
import logging
import os
import re
import shutil
import tempfile
import uuid
from datetime import timedelta

from flask import Blueprint, abort, current_app, jsonify, request, send_from_directory
from flask_login import current_user, login_required
from sqlalchemy.exc import SQLAlchemyError

from converters.pptx_template import convert_apart
from models import TalkTemplate, db, utc_now
from services.r2_mirror import ensure_local, mirror_file
from talk_library import _refused, _remove, _size, _with_copies
from talk_versions import _name

logger = logging.getLogger(__name__)
talk_templates_bp = Blueprint("talk_templates", __name__)

MAX_TEMPLATES = 20
MEDIA_NAME = re.compile(r"design_(\d+)_[0-9a-f]{32}\.(png|jpg|webp)")


def template_media_paths(template_id: int) -> list[str]:
    pattern = os.path.join(glob.escape(current_app.config["PDF_FOLDER"]), f"design_{int(template_id)}_*")
    return [path for path in glob.glob(pattern) if MEDIA_NAME.fullmatch(os.path.basename(path))]


def read_template_row(row: TalkTemplate) -> None:
    """Reads the row's file (the worker's job). The caller commits."""
    from presentation import clean_brand

    folder = current_app.config["PDF_FOLDER"]
    source = os.path.join(folder, os.path.basename(row.file))
    prefix = f"design_{row.id}_"
    row.state = "failed"
    try:
        with tempfile.TemporaryDirectory(prefix="academicar-template-") as workdir:
            made = convert_apart(source, workdir, prefix)
            brand = clean_brand(made, lambda name: name if isinstance(name, str) and MEDIA_NAME.fullmatch(name) else None)
            if not brand:
                return
            for name in os.listdir(workdir):
                if MEDIA_NAME.fullmatch(name):
                    shutil.move(os.path.join(workdir, name), os.path.join(folder, name))
                    mirror_file(os.path.join(folder, name), f"pdfs/{name}")
            row.brand = brand
            row.state = "ready"
    finally:
        _remove([source])
        row.file = ""


def read_next_template(app) -> bool:
    """Worker step: reads one waiting template. True when there was one."""
    with app.app_context():
        # A worker killed in the middle leaves a row "working".
        TalkTemplate.query.filter(
            TalkTemplate.state == "working", TalkTemplate.created_at < utc_now() - timedelta(minutes=30),
        ).update({"state": "failed"}, synchronize_session=False)
        row = TalkTemplate.query.filter_by(state="waiting").order_by(TalkTemplate.id).first()
        if row is None:
            db.session.commit()
            return False
        row.state = "working"
        db.session.commit()
        row_id = row.id
        try:
            read_template_row(row)
            db.session.commit()
        except Exception:
            logger.exception("A PowerPoint template could not be read")
            db.session.rollback()
            TalkTemplate.query.filter_by(id=row_id).update({"state": "failed"})
            db.session.commit()
        return True


def _mine() -> list[TalkTemplate]:
    return TalkTemplate.query.filter_by(user_id=current_user.id).order_by(TalkTemplate.id.desc()).all()


def _answer(**more):
    response = jsonify({"ok": True, **more, "templates": [
        {"id": row.id, "name": row.name, "state": row.state, "brand": row.brand} for row in _mine()
    ]})
    response.headers["Cache-Control"] = "no-store"
    return response


@talk_templates_bp.route("/p/<slug>/materials/<int:attachment_id>/present/templates", methods=["GET", "POST"])
@login_required
def templates(slug, attachment_id):
    """GET: the person's templates. POST: a new one from a ``file``."""
    from app import _run_jobs_inline, validate_presentation_file
    from presentation import _presenter_material_or_abort
    from services.storage_service import StorageError, safe_save_file

    _presenter_material_or_abort(slug, attachment_id)
    if request.method == "GET":
        return _answer()
    upload = request.files.get("file")
    title, extension = os.path.splitext(upload.filename or "") if upload else ("", "")
    extension = extension.lower().lstrip(".")
    if extension not in ("ppt", "pptx", "potx"):
        return _refused("Choose a PowerPoint file (PPTX, POTX or PPT).")
    kept = _mine()
    if len(kept) >= MAX_TEMPLATES:
        return _refused(f"You can keep at most {MAX_TEMPLATES} templates. Delete one to add another.")
    if sum(row.state in ("waiting", "working") for row in kept) >= 3:
        return _refused("Other files are still being read. Try again in a minute.", 429)
    file = f"template_{uuid.uuid4().hex}.{extension}"
    path = os.path.join(current_app.config["PDF_FOLDER"], file)
    try:
        safe_save_file(upload, path)
        if validate_presentation_file(path, "ppt" if extension == "ppt" else "pptx"):
            _remove([path])
            return _refused("This file is not a PowerPoint presentation.")
        row = TalkTemplate(user_id=current_user.id, name=re.sub(r"[_\s]+", " ", os.path.basename(title)).strip()[:120] or "Template", file=file)
        db.session.add(row)
        db.session.flush()
        if _run_jobs_inline(current_app):
            read_template_row(row)
        db.session.commit()
    except (StorageError, SQLAlchemyError):
        _remove([path])
        logger.exception("A PowerPoint template could not be kept")
        return _refused("The file could not be saved. Please try again.", 503)
    return _answer(id=row.id), 201


@talk_templates_bp.route("/p/<slug>/materials/<int:attachment_id>/present/templates/<int:template_id>", methods=["POST"])
@login_required
def template(slug, attachment_id, template_id):
    """``do``: use (the design with pictures of this presentation's own), rename or delete."""
    from presentation import MAX_TALK_MEDIA_BYTES, _presenter_material_or_abort, talk_media_paths

    _, attachment = _presenter_material_or_abort(slug, attachment_id)
    row = TalkTemplate.query.filter_by(id=template_id, user_id=current_user.id).first_or_404()
    payload = request.get_json(silent=True) or {}
    do = payload.get("do")
    paths = []
    try:
        if do == "use" and row.state == "ready":
            brand, paths = _with_copies(row.brand, f"design_{row.id}_", f"talk_{attachment.id}_")
            if _size(talk_media_paths(attachment.id)) > MAX_TALK_MEDIA_BYTES:
                _remove(paths)
                return _refused(f"A presentation holds at most {MAX_TALK_MEDIA_BYTES // (1024 * 1024)} MB of pictures and videos.")
            for path in paths:
                mirror_file(path, f"pdfs/{os.path.basename(path)}")
            return jsonify({"ok": True, "brand": {**brand, "id": row.id, "name": row.name}})
        if do == "rename" and _name(payload):
            row.name = _name(payload)
        elif do == "delete":
            paths = template_media_paths(row.id)
            db.session.delete(row)
        else:
            abort(400)
        db.session.commit()
    except (OSError, SQLAlchemyError):
        if do == "use":
            _remove(paths)
        logger.exception("The templates could not be changed")
        return _refused("This could not be saved. Please try again.", 503)
    if do == "delete":
        _remove(paths)
    return _answer()


@talk_templates_bp.route("/present/templates/media/<name>")
@login_required
def template_media(name):
    match = MEDIA_NAME.fullmatch(name)
    if not match or TalkTemplate.query.filter_by(id=int(match.group(1)), user_id=current_user.id).first() is None:
        abort(404)
    folder = current_app.config["PDF_FOLDER"]
    ensure_local(os.path.join(folder, name), f"pdfs/{name}")
    if not os.path.isfile(os.path.join(folder, name)):
        abort(404)
    response = send_from_directory(folder, name, max_age=86400)
    response.headers["Cache-Control"] = "private, max-age=86400"
    response.headers["X-Content-Type-Options"] = "nosniff"
    return response
