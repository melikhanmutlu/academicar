"""Drafts and versions of a presentation (presenter mode, presentation.py).

The presentation itself keeps saving as it is edited; it is what the person
presents and what the viewer link shows. A ``TalkVersion`` is a copy of its
slides: a draft saved under a name, or one kept automatically (``auto``) before
a new round of editing and before another draft replaces unsaved work. Opening
a draft makes it the presentation; ``model_slides["draft"]`` remembers which
one is being worked on. Pictures and videos stay shared by all of them
(``presentation._drop_unused_media``).
"""

from __future__ import annotations

import logging
from datetime import UTC, datetime, timedelta

from flask import Blueprint, abort, jsonify, request
from flask_login import login_required
from sqlalchemy.exc import SQLAlchemyError

from models import ProjectAttachment, TalkVersion, db

logger = logging.getLogger(__name__)
talk_versions_bp = Blueprint("talk_versions", __name__)

MAX_DRAFTS = 30
MAX_AUTO = 10
AUTO_MINUTES = 30  # editing within this time of the last kept copy is one round


def _now() -> datetime:
    return datetime.now(UTC).replace(tzinfo=None)


def content(raw) -> dict | None:
    """The slides alone, without what belongs to the presentation itself."""
    if not isinstance(raw, dict) or not raw.get("slides"):
        return None
    return {key: value for key, value in raw.items() if key not in ("share", "draft", "editable", "listed")}


def _versions(attachment: ProjectAttachment) -> list[TalkVersion]:
    return TalkVersion.query.filter_by(attachment_id=attachment.id).order_by(TalkVersion.saved_at.desc(), TalkVersion.id.desc()).all()


def _keep(attachment: ProjectAttachment, talk: dict, name: str = "") -> None:
    db.session.add(TalkVersion(attachment_id=attachment.id, name=name, auto=True, talk=talk, saved_at=_now()))
    for old in [v for v in _versions(attachment) if v.auto][MAX_AUTO:]:  # the query above sees the new one
        db.session.delete(old)


def keep_before_editing(attachment: ProjectAttachment, new: dict) -> None:
    """Called by every save: the first one of a round keeps how it was."""
    old = content(attachment.model_slides)
    if old is None or old == content(new):
        return
    kept = _versions(attachment)
    if kept and (_now() - kept[0].saved_at < timedelta(minutes=AUTO_MINUTES) or any(v.talk == old for v in kept)):
        return
    _keep(attachment, old)


def _open_draft(attachment: ProjectAttachment, versions: list[TalkVersion]) -> TalkVersion | None:
    raw = attachment.model_slides
    wanted = raw.get("draft") if isinstance(raw, dict) else None
    return next((v for v in versions if v.id == wanted and not v.auto), None)


def _answer(attachment: ProjectAttachment):
    versions = _versions(attachment)
    current = _open_draft(attachment, versions)
    return jsonify({
        "ok": True,
        "changed": bool(current and current.talk != content(attachment.model_slides)),
        "versions": [{
            "id": v.id, "name": v.name, "auto": v.auto, "slides": len(v.talk.get("slides") or []),
            "at": v.saved_at.isoformat() + "Z", "open": v is current,
        } for v in versions],
    })


def _finish(attachment: ProjectAttachment):
    try:
        db.session.commit()
    except SQLAlchemyError:
        db.session.rollback()
        logger.exception("Talk versions could not be saved")
        return jsonify({"ok": False, "error": "This could not be saved. Please try again."}), 503
    return _answer(attachment)


def _name(payload: dict) -> str:
    name = payload.get("name")
    return " ".join(name.split())[:120] if isinstance(name, str) else ""


@talk_versions_bp.route("/p/<slug>/materials/<int:attachment_id>/present/versions", methods=["GET", "POST"])
@login_required
def versions(slug, attachment_id):
    from presentation import _presenter_material_or_abort

    _, attachment = _presenter_material_or_abort(slug, attachment_id)
    if request.method == "GET":
        return _answer(attachment)
    talk, name = content(attachment.model_slides), _name(request.get_json(silent=True) or {})
    if talk is None:
        return jsonify({"ok": False, "error": "Add a slide first."}), 400
    if not name:
        return jsonify({"ok": False, "error": "Give the draft a name."}), 400
    if TalkVersion.query.filter_by(attachment_id=attachment.id, auto=False).count() >= MAX_DRAFTS:
        return jsonify({"ok": False, "error": f"A presentation holds at most {MAX_DRAFTS} drafts. Delete one to save another."}), 400
    draft = TalkVersion(attachment_id=attachment.id, name=name, auto=False, talk=talk, saved_at=_now())
    db.session.add(draft)
    db.session.flush()
    attachment.model_slides = {**attachment.model_slides, "draft": draft.id}
    return _finish(attachment)


@talk_versions_bp.route("/p/<slug>/materials/<int:attachment_id>/present/versions/<int:version_id>", methods=["POST"])
@login_required
def version(slug, attachment_id, version_id):
    """``do``: open, save (the slides as they are now), rename or delete."""
    from presentation import _presenter_material_or_abort

    _, attachment = _presenter_material_or_abort(slug, attachment_id)
    chosen = TalkVersion.query.filter_by(id=version_id, attachment_id=attachment.id).first_or_404()
    payload = request.get_json(silent=True) or {}
    raw = attachment.model_slides if isinstance(attachment.model_slides, dict) else {}
    now, do = content(raw), payload.get("do")
    if do == "open":
        every = _versions(attachment)
        if now and not any(v.talk == now for v in every):  # nothing is lost by looking at another draft
            current = _open_draft(attachment, every)
            _keep(attachment, now, current.name if current else "")
        attachment.model_slides = {
            **chosen.talk, **{key: raw[key] for key in ("share", "listed") if raw.get(key)}, **({} if chosen.auto else {"draft": chosen.id}),
        }
    elif do == "save" and now and not chosen.auto:
        chosen.talk, chosen.saved_at = now, _now()
        attachment.model_slides = {**raw, "draft": chosen.id}
    elif do == "rename" and _name(payload):  # one kept automatically becomes a draft of its own
        chosen.name, chosen.auto = _name(payload), False
    elif do == "delete":
        db.session.delete(chosen)
    else:
        abort(400)
    return _finish(attachment)
