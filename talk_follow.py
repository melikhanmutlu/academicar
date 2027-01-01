"""Listeners follow the talk on their own phone or tablet (presenter mode).

An option of the presentation (``deck.follow``, off until the speaker turns it
on). While the slides are on the screen the presenter page tells, along with
the question (``talk_audience.room_sync``), which slide that is, and sends a
picture of the 3D view whenever the model has come to rest. The page of
``/j/<key>`` shows both. Nothing but the slide on the screen can be fetched:
no notes, no slides before or after it, not the right answer before it is
shown, and nothing at all once the speaker stops presenting.

The pictures and the prepared pages live in this process only (the web runs as
one process): they are of use for seconds, and nothing has to be tidied up. If
they are gone after a restart, the next sync asks the presenter page again.
"""

from __future__ import annotations

import hashlib
import io
import json
import logging
import os
import threading
from collections import OrderedDict
from datetime import timedelta

from flask import Blueprint, abort, current_app, jsonify, render_template, request, url_for
from flask_login import login_required

from models import ProjectAttachment, TalkSession, db

logger = logging.getLogger(__name__)
talk_follow_bp = Blueprint("talk_follow", __name__)

LOST_SECONDS = 90  # the presenter page speaks every few seconds, seen_at is written every 30
MAX_VIEW_BYTES = 1_500_000
KEPT_VIEWS = 50
KEPT_FILES = 60
WIDE = 1600  # pixels: enough for a tablet, and a whole hall fetches it at once
SMALL_ENOUGH = 300_000
MODES = ("slide", "split", "model", "compare", "over")
PICTURES = ((b"RIFF", "image/webp"), (b"\xff\xd8\xff", "image/jpeg"), (b"\x89PNG\r\n\x1a\n", "image/png"))

_views: OrderedDict[int, dict] = OrderedDict()  # session id -> {"at", "name", "data", "type"}
_files: OrderedDict[tuple, tuple[bytes, str]] = OrderedDict()
_making = threading.Lock()


def _mark(value) -> str:
    return hashlib.sha256(value if isinstance(value, bytes) else json.dumps(value, sort_keys=True).encode()).hexdigest()[:16]


# ---- what the presenter page tells ----

def clean_show(raw, attachment: ProjectAttachment) -> dict | None:
    """The slide on the screen, whitelisted like a saved one."""
    from presentation import _clean_for, _number, _qr_target, _talk_models

    if not isinstance(raw, dict) or not isinstance(raw.get("slide"), dict):
        return None
    given = {"v": 2, "deck": raw.get("deck"), "slides": [raw["slide"]]}
    usable, known = _talk_models(attachment.project, attachment, given)
    talk = _clean_for(attachment, given, None, usable)
    if not talk or not talk["slides"]:
        return None
    [slide] = talk["slides"]
    for key in ("notes", "skip", "hold"):
        slide.pop(key, None)
    deck = {key: value for key, value in talk["deck"].items() if key not in ("minutes", "follow")}
    show = {
        "slide": slide, "deck": deck,
        "at": str(raw.get("at") or "")[:80],
        "step": int(_number(raw.get("step"), 0, 200) or 0),
        "nth": int(_number(raw.get("nth"), 0, 200) or 0),
        "mode": raw.get("mode") if raw.get("mode") in MODES else "slide",
        "told": raw.get("told") is True,
        "black": raw.get("black") is True,
    }
    if slide["layout"] == "qr":
        show["link"] = _qr_target(attachment.project, attachment, slide["target"], known)
    return show


def view_missing(session: TalkSession) -> bool:
    """The picture of the 3D view is not here (any more)."""
    show = (session.now or {}).get("show")
    return bool(show) and show["mode"] != "slide" and (_views.get(session.id) or {}).get("at") != show["at"]


@talk_follow_bp.route("/p/<slug>/materials/<int:attachment_id>/present/room/view", methods=["POST"])
@login_required
def room_view(slug, attachment_id):
    """A picture of the 3D view on the screen (``at``: on which slide)."""
    from talk_audience import _attachment, forget_state

    attachment = _attachment(slug, attachment_id)
    session = db.session.get(TalkSession, request.args.get("session", 0, int))
    if session is None or session.attachment_id != attachment.id or session.ended_at is not None:
        abort(409)
    if (request.content_length or 0) > MAX_VIEW_BYTES:
        abort(413)
    data = request.get_data(cache=False)
    kind = next((kind for start, kind in PICTURES if data.startswith(start)), None)
    if kind is None or len(data) > MAX_VIEW_BYTES or (kind == "image/webp" and data[8:12] != b"WEBP"):
        abort(400)
    _views[session.id] = {"at": (request.args.get("at") or "")[:80], "name": _mark(data), "data": data, "type": kind}
    _views.move_to_end(session.id)
    while len(_views) > KEPT_VIEWS:
        _views.popitem(last=False)
    forget_state(attachment.id)
    return jsonify({"ok": True})


# ---- what the listeners get ----

def _showing(session: TalkSession | None) -> dict | None:
    from talk_audience import _now

    show = (session.now or {}).get("show") if session else None
    return show if show and _now() - session.seen_at < timedelta(seconds=LOST_SECONDS) else None


def shown_show(session: TalkSession) -> dict | None:
    """The slide as a phone may know it: the right answer only once it shows."""
    show = _showing(session)
    if show is None:
        return None
    show = {**show, "slide": dict(show["slide"])}
    if show["slide"].get("quiz") and not show["told"]:
        show["slide"]["quiz"] = {key: value for key, value in show["slide"]["quiz"].items() if key != "right"}
    view = _views.get(session.id)
    return {**show, "id": _mark(show), "view": view["name"] if view and view["at"] == show["at"] and show["mode"] != "slide" else None}


def _showing_or_404(key: str) -> tuple[TalkSession, dict, ProjectAttachment]:
    from talk_audience import _room_or_404

    session = _room_or_404(key)
    show = _showing(session)
    if show is None:
        abort(404)
    return session, show, db.session.get(ProjectAttachment, session.attachment_id)


def _private(response):
    response.headers["X-Robots-Tag"] = "noindex, nofollow"
    response.headers["Referrer-Policy"] = "same-origin"
    response.headers["X-Content-Type-Options"] = "nosniff"
    return response


def _send(data: bytes, kind: str):
    response = current_app.response_class(data, mimetype=kind)
    response.headers["Cache-Control"] = "private, max-age=3600"
    return _private(response)


@talk_follow_bp.route("/j/<key>/slide")
def follow_page(key):
    """The page inside ``/j/<key>`` that draws the slide: the presenter page
    without its tools. It knows nothing until the page around it tells."""
    from presentation import FONTS_URL
    from talk_audience import _room_or_404

    _room_or_404(key)
    response = current_app.make_response(render_template(
        "presenter.html", paper=None, attachment=None, ready=True, pdf_url=None, preview_pending=False, models=[],
        talk={"v": 2, "deck": {}, "slides": []}, other_models_url=None, save_url="", links={}, private=False,
        media_url=url_for("talk_follow.follow_media", key=key, name="x")[:-2], share_url=None, public=True, follow=True,
        fonts_url=FONTS_URL, back_url=None,
    ))
    response.headers["Cache-Control"] = "no-store"
    return _private(response)


def _kept(name: tuple, make):
    """Made once, however many phones ask for it at the same moment."""
    with _making:
        if name not in _files:
            _files[name] = make()
            while len(_files) > KEPT_FILES:
                _files.popitem(last=False)
        _files.move_to_end(name)
        return _files[name]


def _local(attachment: ProjectAttachment, name: str) -> str:
    from services.r2_mirror import ensure_local

    path = os.path.join(current_app.config["PDF_FOLDER"], name)
    ensure_local(path, f"pdfs/{name}")
    if not os.path.isfile(path):
        abort(404)
    return path


@talk_follow_bp.route("/j/<key>/page/<int:number>.pdf")
def follow_pdf_page(key, number):
    """The one PDF page that is on the screen, as a file of its own."""
    from pypdf import PdfReader, PdfWriter
    from pypdf.errors import PyPdfError

    _, show, attachment = _showing_or_404(key)
    if show["slide"].get("page") != number or not attachment.preview_pdf_path:
        abort(404)
    path = _local(attachment, os.path.basename(attachment.preview_pdf_path))

    def make():
        page = PdfReader(path).pages[number - 1]
        for entry in ("/Annots", "/B", "/AA"):  # links can point at, and so carry, other pages
            page.pop(entry, None)
        writer = PdfWriter()
        writer.add_page(page)
        out = io.BytesIO()
        writer.write(out)
        return out.getvalue(), "application/pdf"

    try:
        return _send(*_kept((path, os.path.getmtime(path), number), make))
    except (PyPdfError, OSError, ValueError, KeyError, TypeError, IndexError):
        logger.exception("Could not prepare a page of talk %s for the listeners", attachment.id)
        abort(404)


@talk_follow_bp.route("/j/<key>/media/<name>")
def follow_media(key, name):
    """A picture or video of the slide on the screen; large pictures smaller."""
    from presentation import _media_file, _qr_png, talk_files

    _, show, attachment = _showing_or_404(key)
    if name == f"qr-{show['slide'].get('target')}.png" and show.get("link"):
        return _private(_qr_png(show["link"]))
    if name not in talk_files({"deck": show["deck"], "slides": [show["slide"]]}):
        abort(404)
    if name.lower().endswith((".png", ".jpg", ".jpeg", ".webp")):
        path = _local(attachment, name)
        if os.path.getsize(path) > SMALL_ENOUGH:
            try:
                return _send(*_kept((path, os.path.getmtime(path)), lambda: _smaller(path)))
            except (OSError, ValueError):
                logger.warning("A picture of talk %s could not be made smaller", attachment.id)
    return _private(_media_file(attachment, name))


def _smaller(path: str) -> tuple[bytes, str]:
    from PIL import Image, ImageOps

    with Image.open(path) as picture:
        picture = ImageOps.exif_transpose(picture)
        picture.thumbnail((WIDE, WIDE))
        if picture.mode not in ("RGB", "RGBA"):
            picture = picture.convert("RGBA" if "transparency" in picture.info else "RGB")
        out = io.BytesIO()
        picture.save(out, "WEBP", quality=82)
    return out.getvalue(), "image/webp"


@talk_follow_bp.route("/j/<key>/view/<name>")
def follow_view(key, name):
    """The picture of the 3D view on the screen."""
    session, _, _ = _showing_or_404(key)
    view = _views.get(session.id)
    if view is None or view["name"] != name:
        abort(404)
    return _send(view["data"], view["type"])
