"""A person's own slide library (presenter mode, presentation.py): slides kept
from one presentation to be used in others.

A ``LibrarySlide`` holds the slide as JSON, with its own copies of the pictures
and videos (``PDF_FOLDER/slide_<id>_<hex>.<ext>``), so it stays when the
presentation it came from changes or goes. Only its owner sees it. Its models
are the ones the person may use anyway; one that is gone leaves its slide.
"""

from __future__ import annotations

import glob
import json
import logging
import os
import re
import shutil
import uuid

from flask import Blueprint, abort, current_app, jsonify, request, send_from_directory
from flask_login import current_user, login_required
from sqlalchemy.exc import SQLAlchemyError

from models import LibrarySlide, db
from services.r2_mirror import ensure_local, mirror_delete, mirror_file
from talk_versions import _name

logger = logging.getLogger(__name__)
talk_library_bp = Blueprint("talk_library", __name__)

MAX_SLIDES = 200
MAX_BYTES = 500 * 1024 * 1024
MEDIA_NAME = re.compile(r"slide_(\d+)_[0-9a-f]{32}\.(png|jpg|webp|gif|mp4|webm)")


def library_media_paths(slide_id: int) -> list[str]:
    pattern = os.path.join(glob.escape(current_app.config["PDF_FOLDER"]), f"slide_{int(slide_id)}_*")
    return [path for path in glob.glob(pattern) if MEDIA_NAME.fullmatch(os.path.basename(path))]


def _mine() -> list[LibrarySlide]:
    return LibrarySlide.query.filter_by(user_id=current_user.id).order_by(LibrarySlide.created_at.desc(), LibrarySlide.id.desc()).all()


def _size(paths: list[str]) -> int:
    return sum(os.path.getsize(path) for path in paths if os.path.exists(path))


def _with_copies(slide: dict, old: str, new: str) -> tuple[dict, list[str]]:
    """The slide with its files copied from names that start with ``old`` to
    ones that start with ``new``; also the new paths."""
    folder = current_app.config["PDF_FOLDER"]
    text, paths = json.dumps(slide), []
    try:
        for name in sorted(set(re.findall(rf'"({re.escape(old)}[0-9a-f]{{32}}\.\w+)"', text))):
            source = os.path.join(folder, name)
            ensure_local(source, f"pdfs/{name}")
            if not os.path.isfile(source):
                continue
            copy = f"{new}{uuid.uuid4().hex}{os.path.splitext(name)[1]}"
            shutil.copyfile(source, os.path.join(folder, copy))
            paths.append(os.path.join(folder, copy))
            text = text.replace(f'"{name}"', f'"{copy}"')
    except OSError:
        _remove(paths)
        raise
    return json.loads(text), paths


def _remove(paths: list[str]) -> None:
    for path in paths:
        try:
            os.remove(path)
        except OSError:
            continue
        mirror_delete(f"pdfs/{os.path.basename(path)}")


def _answer():
    return jsonify({"ok": True, "slides": [
        {"id": row.id, "name": row.name, "slide": row.slide, "at": row.created_at.isoformat() + "Z"} for row in _mine()
    ]})


def _refused(message: str, status: int = 400):
    db.session.rollback()
    return jsonify({"ok": False, "error": message}), status


@talk_library_bp.route("/p/<slug>/materials/<int:attachment_id>/present/library", methods=["GET", "POST"])
@login_required
def library(slug, attachment_id):
    """GET: the person's slides. POST: keep a ``slide`` of this presentation."""
    from presentation import _clean_for, _presenter_material_or_abort, _talk_models

    project, attachment = _presenter_material_or_abort(slug, attachment_id)
    if request.method == "GET":
        return _answer()
    payload = request.get_json(silent=True) or {}
    raw = {"slides": [payload.get("slide")]}
    _, named = _talk_models(project, attachment, raw)
    slides = _clean_for(attachment, raw, None, named)["slides"]
    if not slides or slides[0]["layout"] == "page":
        return _refused("The slides are invalid.")
    slide = {key: value for key, value in slides[0].items() if key not in ("from", "hold", "skip")}
    kept = _mine()
    if len(kept) >= MAX_SLIDES:
        return _refused(f"Your library holds at most {MAX_SLIDES} slides. Delete one to keep another.")
    row = LibrarySlide(user_id=current_user.id, name=_name(payload) or "Slide", slide=slide)
    paths = []
    try:
        db.session.add(row)
        db.session.flush()
        row.slide, paths = _with_copies(slide, f"talk_{attachment.id}_", f"slide_{row.id}_")
        if _size(paths) + sum(_size(library_media_paths(old.id)) for old in kept) > MAX_BYTES:
            _remove(paths)
            return _refused(f"Your library holds at most {MAX_BYTES // (1024 * 1024)} MB of pictures and videos.")
        db.session.commit()
    except (OSError, SQLAlchemyError):
        _remove(paths)
        logger.exception("A slide could not be kept in the library")
        return _refused("This could not be saved. Please try again.", 503)
    for path in paths:
        mirror_file(path, f"pdfs/{os.path.basename(path)}")
    return _answer()


@talk_library_bp.route("/p/<slug>/materials/<int:attachment_id>/present/library/<int:slide_id>", methods=["POST"])
@login_required
def library_slide(slug, attachment_id, slide_id):
    """``do``: add (the slide with files of its own for this presentation, and
    the models it needs), rename or delete."""
    from presentation import MAX_TALK_MEDIA_BYTES, _clean_for, _model_payload, _presenter_material_or_abort, _talk_models, talk_media_paths

    project, attachment = _presenter_material_or_abort(slug, attachment_id)
    row = LibrarySlide.query.filter_by(id=slide_id, user_id=current_user.id).first_or_404()
    payload = request.get_json(silent=True) or {}
    do = payload.get("do")
    paths = []
    try:
        if do == "add":
            slide, paths = _with_copies(row.slide, f"slide_{row.id}_", f"talk_{attachment.id}_")
            if _size(talk_media_paths(attachment.id)) > MAX_TALK_MEDIA_BYTES:
                _remove(paths)
                return _refused(f"A presentation holds at most {MAX_TALK_MEDIA_BYTES // (1024 * 1024)} MB of pictures and videos.")
            usable, _ = _talk_models(project, attachment, {"slides": [slide]})
            slides = _clean_for(attachment, {"slides": [slide]}, None, usable)["slides"]
            for path in paths:
                mirror_file(path, f"pdfs/{os.path.basename(path)}")
            return jsonify({"ok": True, "slide": slides[0], "models": [
                _model_payload(m, "presentation.present_viewer", slug=slug, attachment_id=attachment.id) for m in usable
            ]})
        if do == "rename" and _name(payload):
            row.name = _name(payload)
        elif do == "delete":
            paths = library_media_paths(row.id)
            db.session.delete(row)
        else:
            abort(400)
        db.session.commit()
    except (OSError, SQLAlchemyError):
        if do == "add":
            _remove(paths)
        logger.exception("The slide library could not be changed")
        return _refused("This could not be saved. Please try again.", 503)
    if do == "delete":
        _remove(paths)
    return _answer()


@talk_library_bp.route("/present/library/media/<name>")
@login_required
def library_media(name):
    match = MEDIA_NAME.fullmatch(name)
    if not match or LibrarySlide.query.filter_by(id=int(match.group(1)), user_id=current_user.id).first() is None:
        abort(404)
    folder = current_app.config["PDF_FOLDER"]
    ensure_local(os.path.join(folder, name), f"pdfs/{name}")
    if not os.path.isfile(os.path.join(folder, name)):
        abort(404)
    response = send_from_directory(folder, name, max_age=86400)
    response.headers["Cache-Control"] = "private, max-age=86400"
    response.headers["X-Content-Type-Options"] = "nosniff"
    return response
