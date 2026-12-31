"""What a talk can do while the room has internet (presenter mode, presentation.py).

* Phone remote: the presenter page shows a QR code of ``/r/<key>``. That page
  needs no sign-in (the key is the pass), shows the notes, the next slide and
  the clock, and leaves its taps in ``TalkLive.commands``; the presenter page
  asks for them (``remote_sync``). ``REMOTE_HOURS`` after it was turned on, or
  when it is turned off, the address stops working.
* Audience view: ``/l/<key>`` opens the model on the listener's own phone from
  the angle that was on the screen when the presenter showed the code. It obeys
  the viewer's own access rules: a private project stays closed.

Nothing here is needed to give the talk itself, which also runs offline.
"""

from __future__ import annotations

import base64
import io
import logging
import secrets
from datetime import UTC, datetime, timedelta

from flask import Blueprint, abort, jsonify, redirect, render_template, request, url_for
from flask_login import login_required
from sqlalchemy.exc import IntegrityError, SQLAlchemyError

from extensions import csrf, limiter
from models import Model3D, TalkLive, db

logger = logging.getLogger(__name__)
talk_live_bp = Blueprint("talk_live", __name__)

REMOTE_HOURS = 12
COMMANDS = ("next", "prev", "black", "view", "audience")
COMMAND_SECONDS = 8  # an older tap is dropped: the talk must not jump after a lost connection
PHONE_SECONDS = 12  # a phone that asked this recently counts as connected


def _now() -> datetime:
    return datetime.now(UTC).replace(tzinfo=None)


def _live(attachment) -> TalkLive:
    row = TalkLive.query.filter_by(attachment_id=attachment.id).first()
    if row is None:
        row = TalkLive(attachment_id=attachment.id)
        db.session.add(row)
        try:
            db.session.commit()
        except IntegrityError:  # two tabs at once
            db.session.rollback()
            row = TalkLive.query.filter_by(attachment_id=attachment.id).one()
    return row


def _save() -> bool:
    try:
        db.session.commit()
        return True
    except SQLAlchemyError:
        db.session.rollback()
        logger.exception("Talk live state could not be saved")
        return False


def _qr(url: str) -> str:
    import qrcode

    code = qrcode.QRCode(error_correction=qrcode.constants.ERROR_CORRECT_M, box_size=14, border=2)
    code.add_data(url)
    code.make(fit=True)
    out = io.BytesIO()
    code.make_image(fill_color="black", back_color="white").save(out, format="PNG")
    return "data:image/png;base64," + base64.b64encode(out.getvalue()).decode()


def _remote_on(row: TalkLive | None) -> bool:
    return bool(row and row.remote_key and row.remote_since and _now() - row.remote_since < timedelta(hours=REMOTE_HOURS))


def _phone_on(row: TalkLive) -> bool:
    return bool(row.phone_at and _now() - row.phone_at < timedelta(seconds=PHONE_SECONDS))


def _text(value, limit: int) -> str:
    return value.strip()[:limit] if isinstance(value, str) else ""


def _whole(value, high: int) -> int:
    return min(high, max(0, int(value))) if isinstance(value, (int, float)) and not isinstance(value, bool) and value == value else 0


def _clean_screen(raw) -> dict:
    raw = raw if isinstance(raw, dict) else {}
    return {
        "title": _text(raw.get("title"), 300), "next": _text(raw.get("next"), 300), "notes": _text(raw.get("notes"), 8000),
        **{key: _whole(raw.get(key), 9999) for key in ("index", "count", "step", "steps", "minutes")},
        "elapsed": _whole(raw.get("elapsed"), 86_400_000),
        **{key: raw.get(key) is True for key in ("running", "black", "model", "audience", "presenting")},
    }


# ---- the presenter's side ----

@talk_live_bp.route("/p/<slug>/materials/<int:attachment_id>/present/remote", methods=["POST"])
@login_required
def remote_switch(slug, attachment_id):
    from presentation import _presenter_material_or_abort
    from url_helpers import public_url

    _, attachment = _presenter_material_or_abort(slug, attachment_id)
    row = _live(attachment)
    if (request.get_json(silent=True) or {}).get("on") is not True:
        row.remote_key = row.remote_since = row.screen = row.commands = row.phone_at = None
        return (jsonify({"ok": True}), 200) if _save() else (jsonify({"ok": False}), 503)
    if not _remote_on(row):
        row.remote_key = secrets.token_urlsafe(18)
        row.commands = row.phone_at = None
    row.remote_since = _now()
    if not _save():
        return jsonify({"ok": False}), 503
    url = public_url("talk_live.remote_page", key=row.remote_key)
    return jsonify({"ok": True, "url": url, "qr": _qr(url), "seen": (row.commands or {}).get("n", 0)})


@talk_live_bp.route("/p/<slug>/materials/<int:attachment_id>/present/remote/sync", methods=["POST"])
@login_required
def remote_sync(slug, attachment_id):
    """Takes what is on the screen (only when it changed) and gives back the
    phone's taps since ``seen``."""
    from presentation import _presenter_material_or_abort

    _, attachment = _presenter_material_or_abort(slug, attachment_id)
    row = TalkLive.query.filter_by(attachment_id=attachment.id).first()
    if not _remote_on(row):
        return jsonify({"ok": True, "on": False})
    body = request.get_json(silent=True) or {}
    if isinstance(body.get("screen"), dict):
        row.screen = {**_clean_screen(body["screen"]), "at": _now().timestamp()}
        if not _save():
            return jsonify({"ok": False}), 503
    seen = _whole(body.get("seen"), 10**9)
    sent = row.commands or {}
    fresh = _now().timestamp() - COMMAND_SECONDS
    return jsonify({
        "ok": True, "on": True, "phone": _phone_on(row), "seen": sent.get("n", 0),
        "do": [item["do"] for item in sent.get("list", []) if item["n"] > seen and item["t"] > fresh],
    })


@talk_live_bp.route("/p/<slug>/materials/<int:attachment_id>/present/audience", methods=["POST"])
@login_required
def audience_show(slug, attachment_id):
    """Keeps the views on the screen and answers with their QR codes."""
    from app import project_visibility
    from presentation import _can_borrow, _presenter_material_or_abort
    from scenes import clean_scene_state
    from url_helpers import public_url

    _, attachment = _presenter_material_or_abort(slug, attachment_id)
    raw = (request.get_json(silent=True) or {}).get("views")
    views, shown = [], []
    for item in raw[:2] if isinstance(raw, list) else []:
        model = db.session.get(Model3D, item["model_id"]) if isinstance(item, dict) and isinstance(item.get("model_id"), str) else None
        if model is None or not _can_borrow(model):
            continue
        try:
            state = clean_scene_state(item.get("state"), model)
        except ValueError:
            state = None
        views.append({"model_id": model.id, "state": state})
        shown.append(model)
    if not views:
        return jsonify({"ok": False}), 400
    row = _live(attachment)
    row.view_key = row.view_key or secrets.token_urlsafe(9)
    row.views = views
    if not _save():
        return jsonify({"ok": False}), 503
    codes = []
    for n, model in enumerate(shown):
        url = public_url("talk_live.audience_view", key=row.view_key, n=n or None)
        codes.append({
            "name": model.display_name or model.original_filename or "3D model", "url": url, "qr": _qr(url),
            "private": project_visibility(model.paper) == "private",
        })
    return jsonify({"ok": True, "codes": codes})


# ---- the phones ----

def _remote_or_404(key: str) -> TalkLive:
    row = TalkLive.query.filter_by(remote_key=key).first() if key else None
    if not _remote_on(row):
        abort(404)
    return row


@talk_live_bp.route("/r/<key>")
@limiter.limit("60 per minute")
def remote_page(key):
    row = TalkLive.query.filter_by(remote_key=key).first()
    on = _remote_on(row)
    response = render_template("talk_remote.html", key=key if on else None)
    return response, 200 if on else 404, {
        "X-Robots-Tag": "noindex, nofollow", "Referrer-Policy": "no-referrer", "Cache-Control": "no-store",
    }


@talk_live_bp.route("/r/<key>/state")
def remote_state(key):
    from talk_audience import room_for_remote

    row = _remote_or_404(key)
    if not row.phone_at or _now() - row.phone_at > timedelta(seconds=PHONE_SECONDS / 3):
        row.phone_at = _now()
        _save()
    screen = dict(row.screen or {})
    if screen.get("running"):
        screen["elapsed"] += max(0, int((_now().timestamp() - screen["at"]) * 1000))
    screen.pop("at", None)
    response = jsonify({"ok": True, "screen": screen or None, "room": room_for_remote(row.attachment_id)})
    response.headers["Cache-Control"] = "no-store"
    return response


@talk_live_bp.route("/r/<key>/do", methods=["POST"])
@csrf.exempt  # no session is used: the key in the address is the pass
def remote_do(key):
    _remote_or_404(key)
    wanted = (request.get_json(silent=True) or {}).get("do")
    if wanted not in COMMANDS:
        abort(400)
    row = TalkLive.query.filter_by(remote_key=key).populate_existing().with_for_update().first()
    if row is None:
        abort(404)
    sent = row.commands or {}
    number = sent.get("n", 0) + 1
    row.commands = {"n": number, "list": [*sent.get("list", [])[-19:], {"n": number, "do": wanted, "t": _now().timestamp()}]}
    return (jsonify({"ok": True}), 200) if _save() else (jsonify({"ok": False}), 503)


@talk_live_bp.route("/l/<key>")
@talk_live_bp.route("/l/<key>/<int:n>")
def audience_view(key, n=0):
    from talk_audience import _latest, saw_model

    row = TalkLive.query.filter_by(view_key=key).first()
    views = row.views if row else None
    if not views or n >= len(views):
        abort(404)
    saw_model(_latest(row.attachment_id), views[n]["model_id"])
    return redirect(url_for("view_model", model_id=views[n]["model_id"], live=f"{key}.{n}"))


def opening_view(model_id: str) -> dict | None:
    """The state behind ``?live=<key>.<n>`` for ``view_model``."""
    key, _, number = (request.args.get("live") or "").partition(".")
    if not key or not number.isascii() or not number.isdigit():
        return None
    row = TalkLive.query.filter_by(view_key=key).first()
    views = (row.views if row else None) or []
    view = views[int(number)] if len(number) < 3 and int(number) < len(views) else None
    return view["state"] if view and view["model_id"] == model_id else None
