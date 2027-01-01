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
import hmac
import io
import json
import logging
import math
import os
import re
import secrets
import shutil
import time
import uuid
from datetime import UTC, datetime

from flask import (
    Blueprint, abort, current_app, flash, g, jsonify, redirect, render_template, request, send_from_directory, url_for,
)
from flask_login import current_user, login_required
from flask_wtf.csrf import generate_csrf
from sqlalchemy.exc import SQLAlchemyError

from collaborators import can_edit_project
from converters.powerpoint_export import POWERPOINT_MAX_TRIANGLES, build_powerpoint_glb
from layer_editor import default_ar_materials
from licensing import model_access_status, project_supports_feature
from localization import translate, translate_shown
from models import ConversionJob, Model3D, Paper, ProjectAttachment, TalkVersion, db
from services.r2_mirror import ensure_local, mirror_delete, mirror_file
from talk_audience import join_url
from talk_import import ask_for_slides, is_powerpoint, make_slides, waiting
from talk_versions import keep_before_editing
from talk_use import STARTS, note_talk_use
from utils.security import require_model_editor

logger = logging.getLogger(__name__)

presentation_bp = Blueprint("presentation", __name__)

POWERPOINT_JOB = "powerpoint_glb"
# The viewer's font stylesheet (templates/viewer.html), so both share one saved copy.
FONTS_URL = "https://fonts.googleapis.com/css2?family=Inter:opsz,wght@14..32,400;14..32,500;14..32,600;14..32,700;14..32,800&display=swap"
OUTLINES = ("case", "thesis", "lecture", "research", "engineering", "architecture")
TALK_TYPE = "talk"  # ProjectAttachment.file_type of a "New talk": seen by editors only, with or without a file
MAX_SLIDES = 400
MAX_SLIDE_TITLE = 200
MAX_SLIDE_TEXT = 2000
MAX_CLICK_STEPS = 12
MAX_NOTES = 4000
LAYOUTS = ("page", "title", "section", "text", "text_media", "media", "blank", "model", "compare", "references", "qr")
VIEWER_LAYOUTS = ("page", "text", "blank", "model")  # may carry the viewer; "compare" carries two
QR_TARGETS = ("project", "talk", "audience")
# Elements placed on a slide by hand, and where the layout's own parts were moved to.
ITEM_TYPES = ("text", "media", "rect", "ellipse", "shape", "icon", "line", "arrow", "table", "chart", "layer")
ITEM_ENTRANCES = ("fade", "rise", "zoom", "drop", "left", "right", "wipe", "pop", "blur")
# What presenter-kit.js can draw; tests/test_presentation.py keeps the two in step.
SHAPES = ("triangle", "diamond", "pentagon", "hexagon", "octagon", "star", "chevron", "block", "parallelogram", "cross", "bubble")
ICON_NAME = re.compile(r"[a-z0-9-]{1,40}")
CHARTS = ("bar", "line", "pie", "ring")
FONTS = (
    "sans", "serif", "arimo", "carlito", "tinos", "open-sans", "nunito", "montserrat", "oswald",
    "source-serif-4", "lora", "playfair-display", "eb-garamond", "roboto-slab", "jetbrains-mono", "caveat",
)
HEX_COLOR = re.compile(r"#[0-9a-f]{6}")
# The ready designs of presenter-designs.js; the same test keeps these in step.
DESIGNS = (
    "clinic", "radiology", "anatomy", "surgery", "cardiology", "neuro", "blueprint", "machine", "simulation", "circuit",
    "materials", "genetics", "chemistry", "journal", "data", "terrain", "floorplan", "concrete", "massing", "auditorium",
)
ITEM_COLORS = ("ink", "soft", "accent", "second", "panel", "white", "black", "red", "yellow", "green", "blue")
ITEM_ALIGNS = ("center", "right", "justify")
MOVABLE_PARTS = ("title", "text", "media", "qr")
MAX_ITEMS = 60
MAX_ITEM_TEXT = 2000
MAX_LINES = 60  # of a text whose lines differ
MAX_ITEM_CLICK = 30
MAX_TABLE = (12, 8)  # rows, columns
MAX_CELL_TEXT = 200
MAX_PINS = 12
MAX_PIN_TEXT = 80
QUIZ_KINDS = ("choice", "open")
QUIZ_ID = re.compile(r"[0-9a-z]{6,16}")
MAX_OPTIONS = 6
MOTIONS = ("turn", "closer", "sweep", "explode")
TRANSITIONS = ("none", "fade", "push", "cover", "wipe", "circle", "zoom", "flip", "morph")
MOVE_SPEEDS = ("none", "fast", "normal", "slow")
DECK_CHOICES = {
    "transition": TRANSITIONS,
    "speed": MOVE_SPEEDS,
    "theme": ("light", "paper", "dark", "navy"),
    "accent": ("orange", "blue", "green", "crimson", "violet", "gold"),
    "design": (*DESIGNS, "own"),  # "own": an institution's template, kept in ``brand`` (talk_templates.py); brings colours and fonts; theme, accent, font and heading then only hold what was changed
    "font": FONTS,
    "heading": FONTS,  # titles, when they have a font of their own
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
               attachment_id: int | None = None, clean_view=None) -> dict | None:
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
    Instead of a saved scene a slide, a step or ``b`` can hold its own ``view``,
    set with "Use the view on screen" (``clean_view(model_id, state)`` whitelists
    it). ``qr`` shows the code of its ``target``: "project", "talk" (the viewer
    link), "audience" (where listeners join, talk_audience.py) or a model id.
    ``items`` (any layout with a slide of its own) are elements placed by hand
    (``_clean_item``), ``place`` the boxes of the layout's own parts once they
    were moved; both in percent of the slide.
    ``box``: the model stands on the slide itself, in that box, instead of
    beside it. ``pins``: labels on the model, ``[{"p", "n", "text"}]`` with the
    point and its normal in the viewer's space. ``tap``: a click on text line n
    goes to click n.
    ``quiz`` (text): a question for the audience (``clean_quiz``).
    ``section``: the opening of a part, numbered by itself.
    ``blank``: only elements; one made from a PowerPoint slide keeps that
    slide's ``shape`` (width by height) and the page it was (``from``).
    ``bg``: the slide's own ground, a ``color`` and / or a picture.
    ``transition``: how this slide arrives, when not like the others.
    ``deck`` holds the talk-wide choices (DECK_CHOICES) and the ``logo`` file.
    Unknown models, scenes and files are dropped, the slide stays."""
    if not isinstance(raw, dict) or not isinstance(raw.get("slides"), list):
        return None

    def viewer(item):
        model_id = item.get("model_id")
        if not isinstance(model_id, str) or model_id not in model_ids:
            return {"model_id": None, "scene_id": None}
        return {"model_id": model_id, **shown(model_id, item)}

    def shown(model_id, item):
        view = clean_view(model_id, item["view"]) if clean_view and isinstance(item.get("view"), dict) else None
        return {"scene_id": None, "view": view} if view else {"scene_id": scene(model_id, item.get("scene_id"))}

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
        if item.get("transition") in TRANSITIONS:
            slide["transition"] = item["transition"]
        if layout not in ("page", "model", "compare") and isinstance(item.get("bg"), dict):
            ground = {"color": _color(item["bg"].get("color"), ()), "media": media(item["bg"].get("media"))}
            ground = {key: value for key, value in ground.items() if value}
            if ground:
                slide["bg"] = ground
        if layout == "blank":
            shape, page = _number(item.get("shape"), 0.4, 3), item.get("from")
            if shape:
                slide["shape"] = round(item["shape"], 4) if 0.4 <= item["shape"] <= 3 else shape
            if isinstance(page, int) and not isinstance(page, bool) and page >= 1:
                slide["from"] = page
        if layout in ("text_media", "media"):
            slide["media"] = media(item.get("media"))
            if item.get("loop") is True:
                slide["loop"] = True
        if layout == "qr":
            target = item.get("target")
            slide["target"] = target if isinstance(target, str) and (target in QR_TARGETS or target in model_ids) else "project"
        if layout in VIEWER_LAYOUTS or layout == "compare":
            slide.update(viewer(item))
        if layout == "compare":
            slide["b"] = viewer(item["b"] if isinstance(item.get("b"), dict) else {})
        elif item.get("hold") is True and layout in ("page", "text", "blank") and not slide["model_id"]:
            slide["hold"] = True
        elif slide.get("model_id"):
            if motion(item):
                slide["motion"] = motion(item)
            steps = item.get("steps") if isinstance(item.get("steps"), list) else []
            steps = [
                {**shown(slide["model_id"], step), "motion": motion(step)}
                for step in steps[:MAX_CLICK_STEPS] if isinstance(step, dict)
            ]
            if steps:
                slide["steps"] = steps
        if layout in ("page", "text", "blank") and (slide["model_id"] or slide.get("hold")):
            box = _numbers(item.get("box"), "xywh")
            if box:  # never beyond the slide
                box["w"], box["h"] = min(100, max(10, box["w"])), min(100, max(10, box["h"]))
                slide["box"] = {**box, "x": min(100 - box["w"], max(0, box["x"])), "y": min(100 - box["h"], max(0, box["y"]))}
        if layout in VIEWER_LAYOUTS and (slide["model_id"] or slide.get("hold")):
            given = item.get("pins") if isinstance(item.get("pins"), list) else []
            pins = [pin for pin in map(_clean_pin, given[:MAX_PINS]) if pin]
            if pins:
                slide["pins"] = pins
            if item.get("tap") is True and layout == "text":
                slide["tap"] = True
        if layout == "text":
            quiz = clean_quiz(item.get("quiz"), len([line for line in slide["text"].split("\n") if line.strip()]))
            if quiz:
                slide["quiz"] = quiz
                slide.pop("reveal", None)
                slide.pop("tap", None)
        if layout not in ("model", "compare"):
            given = item.get("items") if isinstance(item.get("items"), list) else []
            items = [i for i in (_clean_item(i, media) for i in given[:MAX_ITEMS]) if i]
            if items:
                slide["items"] = items
            if layout not in ("page", "blank") and isinstance(item.get("place"), dict):
                place = {part: _numbers(item["place"].get(part), "xywh") for part in MOVABLE_PARTS}
                place = {part: box for part, box in place.items() if box}
                for part in ("title", "text"):  # its own text size, 1 = the layout's
                    size = _number(item["place"][part].get("s"), 0.3, 3) if part in place else None
                    if size:
                        place[part]["s"] = size
                if place:
                    slide["place"] = place
        slides.append(slide)

    given = raw.get("deck") if isinstance(raw.get("deck"), dict) else {}
    deck = {key: given[key] for key, allowed in DECK_CHOICES.items() if given.get(key) in allowed}
    minutes = given.get("minutes")
    if isinstance(minutes, int) and not isinstance(minutes, bool) and 1 <= minutes <= 600:
        deck["minutes"] = minutes  # length of the talk, for the speaker's clock
    if given.get("follow") is True:
        deck["follow"] = True  # listeners may follow on their phones (talk_follow.py)
    if media(given.get("logo")):
        deck["logo"] = given["logo"]
    brand = clean_brand(given.get("brand"), media) if deck.get("design") == "own" else None
    if brand:
        deck["brand"] = brand
    elif deck.get("design") == "own":
        del deck["design"]
    return {"v": 2, "deck": deck, "slides": slides}


def clean_brand(raw, media) -> dict | None:
    """Whitelist a design made from a PowerPoint template: for every kind of
    slide its colours, its background picture and the boxes of title and text
    (percent of the slide; ``s`` text size, 1 = the layout's own)."""
    kinds = raw.get("kinds") if isinstance(raw, dict) else None
    if not isinstance(kinds, dict):
        return None
    brand = {"kinds": {}, "shape": _number(raw.get("shape"), 0.4, 3) or 1.7778}
    for kind in ("title", "section", "plain"):
        given = kinds.get(kind)
        if not isinstance(given, dict):
            continue
        colors = given.get("colors") if isinstance(given.get("colors"), dict) else {}
        colors = {name: _color(colors.get(name), ()) for name in ("bg", "ink", "soft", "line", "panel", "accent", "second")}
        if not all(colors.values()):
            continue
        made = {"colors": colors, "boxes": {}}
        if media(given.get("media")):
            made["media"] = given["media"]
        boxes = given.get("boxes") if isinstance(given.get("boxes"), dict) else {}
        for name in ("title", "text"):
            own = boxes.get(name) if isinstance(boxes.get(name), dict) else {}
            box = _numbers(own, "xywh")
            if box:
                made["boxes"][name] = {
                    **box, "s": _number(own.get("s"), 0.3, 3) or 1,
                    **{key: own[key] for key, allowed in (("align", ("center", "right")), ("v", ("center", "bottom")), ("caps", (True,))) if own.get(key) in allowed},
                }
        brand["kinds"][kind] = made
    if "plain" not in brand["kinds"]:
        return None
    for key in ("font", "heading"):
        if raw.get(key) in FONTS:
            brand[key] = raw[key]
    if raw.get("side") == "right":
        brand["side"] = "right"  # the half of it seen beside a 3D view
    if isinstance(raw.get("name"), str):
        brand["name"] = raw["name"][:120]
    if isinstance(raw.get("id"), int) and not isinstance(raw["id"], bool):
        brand["id"] = raw["id"]
    return brand


def clean_quiz(raw, options: int) -> dict | None:
    """``quiz`` of a slide that asks the audience something (talk_audience.py):
    the title is the question. ``choice``: every line of the text is an answer to
    choose, ``right`` the number of the correct one (without it: a poll).
    ``open``: the audience writes. ``id`` ties the answers to the question."""
    if not isinstance(raw, dict) or raw.get("kind") not in QUIZ_KINDS:
        return None
    if not isinstance(raw.get("id"), str) or not QUIZ_ID.fullmatch(raw["id"]):
        return None
    quiz = {"id": raw["id"], "kind": raw["kind"]}
    right = raw.get("right")
    if raw["kind"] == "choice" and isinstance(right, int) and not isinstance(right, bool) and 0 <= right < min(options, MAX_OPTIONS):
        quiz["right"] = right
    return quiz


def _color(value, names=ITEM_COLORS) -> str | None:
    """A colour of the presentation by name, or one of its own (``#rrggbb``)."""
    if not isinstance(value, str):
        return None
    return value if value in names or HEX_COLOR.fullmatch(value) else None


def _number(value, low, high) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
        return None
    return round(min(high, max(low, value)), 2)


def _numbers(raw, keys) -> dict | None:
    """The named numbers of a box or a line, in percent of the slide."""
    if not isinstance(raw, dict):
        return None
    box = {}
    for key in keys:
        box[key] = _number(raw.get(key), *((1, 200) if key in ("w", "h") else (-100, 200)))
        if box[key] is None:
            return None
    return box


def _clean_pin(raw) -> dict | None:
    """A label on the model: a point ``p`` and its normal ``n``, in metres."""
    if not isinstance(raw, dict):
        return None
    pin = {}
    for key in ("p", "n"):
        point = raw.get(key)
        if not isinstance(point, list) or len(point) != 3:
            return None
        if not all(isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v) and abs(v) < 1e5 for v in point):
            return None
        pin[key] = [round(v, 6) for v in point]
    pin["text"] = raw["text"][:MAX_PIN_TEXT] if isinstance(raw.get("text"), str) else ""
    return pin


def _clean_item(raw, media) -> dict | None:
    """One element on a slide, with what every kind may have: ``r`` (turned, in
    degrees), ``at`` and ``enter`` (it arrives on that click, and how), ``out``
    (it leaves on that click), ``pulse`` (it keeps drawing the eye), ``o`` (how
    much it covers, in percent) and ``go`` (a click on it goes to that click's
    view of the model)."""
    item = _clean_kind(raw, media)
    if item is None:
        return None
    if item["type"] not in ("line", "arrow"):
        turned = _number(raw.get("r"), -180, 180)
        if turned:
            item["r"] = turned
    for key, limit in (("at", MAX_ITEM_CLICK), ("go", MAX_CLICK_STEPS + 1)):
        value = raw.get(key)
        if isinstance(value, int) and not isinstance(value, bool) and 1 <= value <= limit:
            item[key] = value
    if "at" in item and raw.get("enter") in ITEM_ENTRANCES:
        item["enter"] = raw["enter"]
    out = raw.get("out")
    if isinstance(out, int) and not isinstance(out, bool) and item.get("at", 0) < out <= MAX_ITEM_CLICK:
        item["out"] = out
    if raw.get("pulse") is True:
        item["pulse"] = True
    covers = _number(raw.get("o"), 5, 100)
    if covers and covers < 100:
        item["o"] = covers
    return item


def _clean_kind(raw, media) -> dict | None:
    """The part of an element that depends on its kind. ``text``: ``x y w`` (as
    tall as its text) and its ``size`` in percent of the slide's height.
    ``media``, ``rect``, ``ellipse``, ``shape`` (one of SHAPES), ``icon`` and
    ``chart`` (a table's ``rows``, drawn as ``kind`` in ``colors`` of its own):
    ``x y w h``; boxes and
    shapes can hold ``text`` in the colour ``ink``; a picture can be cropped
    (``crop``, percent of the picture) and, without a file, waits for one.
    ``line`` and ``arrow``: from ``x y`` to ``x2 y2``, ``dash``, ``bend`` (to
    which side) and ``both`` (a head at each end). ``table``: ``x y w`` and
    ``rows`` of words, ``head`` for a heading row. ``layer``: ``x y`` of a button
    that shows or hides the model's ``layer`` of that name."""
    kind = raw.get("type") if isinstance(raw, dict) else None
    if kind not in ITEM_TYPES:
        return None
    line = kind in ("line", "arrow")
    box = _numbers(raw, ("x", "y", "x2", "y2") if line else ("x", "y") if kind == "layer" else ("x", "y", "w") if kind in ("text", "table") else ("x", "y", "w", "h"))
    if not box:
        return None
    item = {"type": kind, **box}
    if kind == "media":
        item["media"] = media(raw.get("media"))
        if raw.get("media") and not item["media"]:
            return None
        if raw.get("loop") is True:
            item["loop"] = True
        crop = _numbers(raw.get("crop"), "xywh")
        if crop and min(crop["x"], crop["y"]) >= 0 and min(crop["w"], crop["h"]) >= 5 and crop["x"] + crop["w"] <= 100.1 and crop["y"] + crop["h"] <= 100.1:
            item["crop"] = crop
        return item
    item["color"] = _color(raw.get("color")) or "ink"
    if not line and _color(raw.get("fill")):
        item["fill"] = raw["fill"]
    if not line and (raw.get("font") in FONTS or raw.get("font") == "heading"):  # "heading": as the titles
        item["font"] = raw["font"]
    if kind == "icon":
        if not isinstance(raw.get("icon"), str) or not ICON_NAME.fullmatch(raw["icon"]):
            return None
        item["icon"] = raw["icon"]
        return item
    if kind == "shape":
        if raw.get("shape") not in SHAPES:
            return None
        item["shape"] = raw["shape"]
    if kind == "layer":
        if not isinstance(raw.get("layer"), str) or not raw["layer"]:
            return None
        item["layer"] = raw["layer"][:255]
    if kind in ("table", "chart"):
        rows = [row[:MAX_TABLE[1]] for row in raw["rows"][:MAX_TABLE[0]] if isinstance(row, list)] if isinstance(raw.get("rows"), list) else []
        wide = max((len(row) for row in rows), default=0)
        if not wide:
            return None
        item["rows"] = [[c[:MAX_CELL_TEXT] if isinstance(c, str) else "" for c in row] + [""] * (wide - len(row)) for row in rows]
        item["size"] = _number(raw.get("size"), 1, 40) or 3.4
        if kind == "chart":
            item["kind"] = raw["kind"] if raw.get("kind") in CHARTS else "bar"
            colors = [c for c in raw["colors"][:MAX_TABLE[0]] if _color(c, ())] if isinstance(raw.get("colors"), list) else []
            if colors:
                item["colors"] = colors
        elif raw.get("head") is True:
            item["head"] = True
    elif kind in ("text", "layer"):
        item["text"] = raw["text"][:MAX_ITEM_TEXT] if isinstance(raw.get("text"), str) else ""
        item["size"] = _number(raw.get("size"), 1, 40) or 5
        _clean_words(raw, item, ITEM_ALIGNS)
        if raw.get("list") in ("bullet", "number"):
            item["list"] = raw["list"]
            if _color(raw.get("mark")):
                item["mark"] = raw["mark"]
        for key, low, high in (("lh", 0.7, 3), ("ps", 0, 4)):  # line height, and room between lines, in letters
            value = _number(raw.get(key), low, high)
            if value:
                item[key] = value
        if kind == "text" and isinstance(raw.get("lines"), list):
            lines = [_clean_line(line) for line in raw["lines"][:MAX_LINES]]
            if any(lines):
                item["lines"] = lines
    else:
        item["weight"] = raw["weight"] if raw.get("weight") in (0, 1, 2, 3) and not isinstance(raw["weight"], bool) else 2
        if raw.get("dash") is True:
            item["dash"] = True
        if line:
            if raw.get("bend") in (-1, 1) and not isinstance(raw["bend"], bool):
                item["bend"] = raw["bend"]
            if kind == "arrow" and raw.get("both") is True:
                item["both"] = True
            return item
        if kind == "rect" and raw.get("round") is True:
            item["round"] = True
        if isinstance(raw.get("text"), str) and raw["text"]:
            item["text"] = raw["text"][:MAX_ITEM_TEXT]
            item["size"] = _number(raw.get("size"), 1, 40) or 4
            if _color(raw.get("ink")):
                item["ink"] = raw["ink"]
            _clean_words(raw, item, ("left", "right"))
    return item


def _clean_line(raw) -> dict:
    """What one line of a text has of its own: ``s`` (its size in percent of the
    others), ``bold``, ``italic``, ``color``, ``align``, ``list`` and ``runs``:
    stretches of ``n`` letters that look unlike the rest of the line."""
    raw = raw if isinstance(raw, dict) else {}
    line = {key: raw[key] for key in ("bold", "italic") if isinstance(raw.get(key), bool)}
    size = _number(raw.get("s"), 10, 900)
    if size:
        line["s"] = size
    if _color(raw.get("color")):
        line["color"] = raw["color"]
    if raw.get("align") in ("left", *ITEM_ALIGNS):
        line["align"] = raw["align"]
    if raw.get("list") in ("bullet", "number", "none"):
        line["list"] = raw["list"]
    runs = []
    for run in raw["runs"][:MAX_LINES] if isinstance(raw.get("runs"), list) else []:
        if not isinstance(run, dict) or not isinstance(run.get("n"), int) or isinstance(run["n"], bool) or not 0 < run["n"] <= MAX_ITEM_TEXT:
            return line
        runs.append({"n": run["n"], **{key: run[key] for key in ("bold", "italic") if isinstance(run.get(key), bool)},
                     **({"color": run["color"]} if _color(run.get("color")) else {})})
    if runs:
        line["runs"] = runs
    return line


def _clean_words(raw: dict, item: dict, aligns: tuple) -> None:
    for key in ("bold", "italic", "underline"):
        if raw.get(key) is True:
            item[key] = True
    if raw.get("align") in aligns:
        item["align"] = raw["align"]


def talk_files(talk: dict | None) -> set[str]:
    """The pictures and videos a talk shows."""
    talk = talk or {}
    slides = talk.get("slides", [])
    return {name for name in (
        talk.get("deck", {}).get("logo"), *(k.get("media") for k in talk.get("deck", {}).get("brand", {}).get("kinds", {}).values()), *(s.get("media") for s in slides), *(s.get("bg", {}).get("media") for s in slides),
        *(i.get("media") for s in slides for i in s.get("items", [])),
    ) if name}


def _talk_models(project: Paper, attachment: ProjectAttachment, raw=None) -> tuple[list[Model3D], list[Model3D]]:
    """The models a talk can show, and those it may name. It can show the
    project's own and the ones it uses from other projects this person edits.
    One saved in the talk that cannot be shown now (its access ended, or a
    co-author added it from a project this person cannot open) keeps its place."""
    own = _presentable_models(project)
    saved = _named_models(attachment.model_slides)
    ids = (saved | _named_models(raw)) - {m.id for m in own}
    others = Model3D.query.filter(Model3D.id.in_(ids)).all() if ids else []
    usable = own + [m for m in others if _can_borrow(m)]
    return usable, usable + [m for m in others if m.id in saved and m not in usable]


def _named_models(raw) -> set[str]:
    slides = raw.get("slides") if isinstance(raw, dict) else None
    slides = [s for s in slides if isinstance(s, dict)] if isinstance(slides, list) else []
    names = [value for s in slides for value in (
        s.get("model_id"), s.get("target"), s["b"].get("model_id") if isinstance(s.get("b"), dict) else None)]
    return {value for value in names if isinstance(value, str) and len(value) == 36}


def _can_borrow(model: Model3D) -> bool:
    from app import paper_is_deleted

    return not paper_is_deleted(model.paper) and can_edit_project(model.paper) and model_access_status(model) == "active"


def _clean_for(attachment: ProjectAttachment, raw, page_count: int | None, models: list[Model3D]) -> dict | None:
    from scenes import clean_scene_state

    rows = {m.id: m for m in models}

    def clean_view(model_id, state):
        try:
            return clean_scene_state(state, rows[model_id])
        except ValueError:
            return None

    return clean_talk(raw, page_count, set(rows), _scene_ids(models), attachment.id, clean_view)


def stored_talk(attachment: ProjectAttachment, models: list[Model3D]) -> dict | None:
    """The saved talk, or None when nothing was saved yet. Talks saved before
    slides had layouts are a list of 3D slides placed after PDF pages
    (``[{"after", "model_id"}]``): the browser, which knows the page count,
    turns ``{"legacy": [...]}`` into the pages with those slides between them."""
    model_ids = {m.id for m in models}
    raw = attachment.model_slides
    if isinstance(raw, dict) and "legacy" in raw:
        raw = raw["legacy"]
    if isinstance(raw, list):
        legacy = [
            {"after": item["after"], "model_id": item["model_id"]} for item in raw
            if isinstance(item, dict) and isinstance(item.get("after"), int) and item.get("model_id") in model_ids
        ]
        return {"legacy": legacy} if legacy else None
    return _clean_for(attachment, raw, None, models)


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
    drafts = [version.talk for version in TalkVersion.query.filter_by(attachment_id=attachment.id)]
    used = json.dumps([attachment.model_slides, drafts])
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


def _model_payload(model: Model3D, viewer_endpoint: str, **route) -> dict:
    from app import model_asset_token, model_resolver_url, project_visibility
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
            viewer_endpoint, **route, model_id=model.id, embed=1, presenter=1,
        ),
        "link": model_resolver_url(model),  # what its QR code opens
        "private": project_visibility(model.paper) == "private",
        "scenes": [
            {"id": scene.id, "title": scene.title, "description": scene.description or ""} for scene in model.scenes
        ] if scenes_enabled(model) else [],
    }


def sample_slides(project: Paper, models: list[Model3D]) -> list[dict]:
    """A finished little presentation about nothing, with the project's own first
    model in it: every slide says what it shows off and how to change it."""
    byline = " · ".join(str(part) for part in (project.authors, project.institution, project.year) if part)
    model = {"model_id": models[0].id} if models else {}
    box = {"x": 46, "y": 6, "w": 52, "h": 88}
    word = {"type": "text", "size": 3.6}
    return [
        {"layout": "title", "title": project.title or "", "text": byline, "notes": "A sample presentation with your own model. Change the words, delete the slides you do not need."},
        {
            "layout": "text", "title": "The model stands on the slide", "text": "It is live: turn it with the mouse or a finger\nEach click can show another view\nThe next click comes closer",
            **model, "box": box, "motion": "turn", "steps": [{"motion": "closer"}],
            "notes": "To set a view of your own: open the 3D model tab, turn the model and press “Use the view on screen”.",
        },
        {
            "layout": "text", "title": "Or beside the slide", "text": "The model gets half of the screen\nIts tools stay at hand: layers, section, measuring",
            **model, "notes": "On the 3D model tab you choose whether the model stands on the slide or beside it.",
        },
        {
            "layout": "blank", "title": "", "text": "", "notes": "Sample numbers. Click the chart or the table and write your own; cells copied from Excel can be pasted.",
            "items": [
                {**word, "x": 6, "y": 7, "w": 88, "size": 7, "bold": True, "font": "heading", "text": "Results as a chart and a table"},
                {"type": "chart", "kind": "bar", "x": 6, "y": 26, "w": 46, "h": 60, "size": 3.4, "rows": [["", "Before", "After"], ["Group 1", "42", "68"], ["Group 2", "38", "73"], ["Group 3", "45", "81"]]},
                {"type": "table", "x": 58, "y": 30, "w": 36, "size": 3.4, "head": True, "rows": [["Group", "Before", "After"], ["Group 1", "42", "68"], ["Group 2", "38", "73"], ["Group 3", "45", "81"]]},
                {**word, "x": 58, "y": 78, "w": 36, "size": 2.8, "color": "soft", "text": "Sample numbers"},
            ],
        },
        {
            "layout": "text", "title": "A question for the audience", "text": "First answer\nSecond answer\nThird answer", "quiz": {"id": uuid.uuid4().hex[:12], "kind": "choice", "right": 1},
            "notes": "With internet, listeners answer on their phones without a name. The next click closes the question and shows the results.",
        },
        {"layout": "qr", "title": "Open the model on your phone", "text": "", "target": models[0].id if models else "project"},
        {"layout": "references", "title": "References", "text": _reference_lines(project), "notes": "One reference per line."},
    ]


def draft_slides(project: Paper, models: list[Model3D]) -> list[dict]:
    """A first version of a talk from what the project already holds: a title
    slide, the abstract, one slide per saved scene (or per model) with the
    scene's own title and text, and the project's articles as references."""
    byline = " · ".join(str(part) for part in (project.authors, project.institution, project.year) if part)
    slides = [{"layout": "title", "title": project.title or "", "text": byline}]
    article = next((a for a in project.articles if (a.abstract or "").strip()), None)
    abstract = " ".join((project.abstract or (article.abstract if article else "") or "").split())
    if abstract:
        sentences = re.split(r"(?<=[.!?])\s+(?=[A-ZÀ-ÖØ-ÞĀ-Ž0-9])", abstract)
        slides.append({"layout": "text", "title": "Overview", "text": "\n".join(sentences[:4]), "reveal": True})
    slides += model_slides(models)
    references = _reference_lines(project)
    if references:
        slides.append({"layout": "references", "title": "References", "text": references})
    return slides


def model_slides(models: list[Model3D]) -> list[dict]:
    """One slide per saved scene, or per model without scenes."""
    from scenes import scenes_enabled

    slides = []
    for model in models:
        name = _model_name(model)
        scenes = list(model.scenes) if scenes_enabled(model) else []
        if not scenes:
            slides.append({"layout": "text", "title": name, "text": model.description or "", "model_id": model.id})
        for scene in scenes:
            slides.append({
                "layout": "text", "title": scene.title, "text": scene.description or "",
                "model_id": model.id, "scene_id": scene.id,
            })
    return slides


def _shown(value):
    if isinstance(value, dict):
        return {key: _shown(item) for key, item in value.items()}
    return [_shown(item) for item in value] if isinstance(value, list) else "\n".join(translate_shown(line) for line in value.split("\n")) if isinstance(value, str) else value


def _model_name(model: Model3D) -> str:
    return model.display_name or os.path.splitext(model.original_filename or "")[0] or "3D model"


def _reference_lines(project: Paper) -> str:
    references = []
    for item in project.articles:
        year = f"({item.year})" if item.year else None
        parts = [part for part in (item.authors, year, item.title) if part]
        if item.doi:
            parts.append(f"https://doi.org/{item.doi}")
        if parts:
            references.append(" ".join(parts))
    return "\n".join(references)


def outline_slides(kind: str, project: Paper, models: list[Model3D]) -> list[dict]:
    """A ready outline (OUTLINES): slide titles in their
    usual order with the project's own models in place. What belongs on a slide
    is said in its speaker notes, so nothing unfinished can reach the audience."""
    byline = " · ".join(str(part) for part in (project.authors, project.institution, project.year) if part)

    def text(title, notes, layout="text", **more):
        return {"layout": layout, "title": title, "text": "", "notes": notes, **more}

    title = {"layout": "title", "title": project.title or "", "text": byline}
    views = model_slides(models) or [text("The 3D model", "Upload a 3D model to this project and choose it here.")]
    references = {
        "layout": "references", "title": "References", "text": _reference_lines(project),
        "notes": "One reference per line.",
    }
    first = next(iter(models), None)
    code = {
        "layout": "qr", "title": "Open the model on your phone", "text": "", "target": first.id if first else "project",
    }
    if kind == "case":
        return [
            title,
            text("Patient", "Age, sex, complaint and history. Nothing that identifies the patient.", reveal=True),
            text("Imaging", "Add one CT, MR or X-ray picture. Remove names and dates from it first.", "text_media"),
            *views,
            text("Findings", "What the imaging and the model show, one finding per line.", reveal=True),
            text("Management", "What was decided and why. What else was considered?", reveal=True),
            text("Outcome", "Follow-up, with a picture if you have one.", "text_media"),
            text("Take-home messages", "Three lines at most.", reveal=True),
            code, references,
        ]
    if kind == "thesis":
        return [
            title,
            text("Background", "The problem and what is already known, in three or four lines."),
            text("Aim", "The question, and your hypothesis."),
            text("Materials and methods", "Sample, imaging, segmentation and analysis. Add a flow chart if you have one.", "text_media"),
            *views,
            text("Results", "Add your main figure. One message per slide: duplicate this slide for the next result.", "text_media"),
            text("Discussion", "How your results compare with earlier work."),
            text("Limitations", "Name them before the jury does."),
            text("Conclusion", "Answer the question from the Aim slide."),
            code, references,
            text("Thank you", "Leave this slide on screen for the questions.", "title"),
        ]
    if kind == "research":
        return [
            title,
            text("Background", "The problem and what is already known, in three or four lines."),
            text("Research question", "One sentence. Add your hypothesis below it."),
            text("Methods", "Samples, measurements and analysis. Add a flow chart if you have one.", "text_media"),
            *views,
            text("Results", "Add your main figure. One message per slide: duplicate this slide for the next result.", "text_media"),
            text("Discussion", "How your results compare with earlier work, and their limits."),
            text("Conclusion", "Answer the research question.", reveal=True),
            code, references,
        ]
    if kind == "engineering":
        return [
            title,
            text("Problem", "What has to work better, for whom, and how it is measured."),
            text("Requirements", "Loads, sizes, materials, standards and cost, one per line.", reveal=True),
            text("Concepts", "The options you compared, and why this one was chosen.", "text_media"),
            *views,
            text("Analysis", "Simulation or calculation: load case, mesh and result. Add the main figure.", "text_media"),
            text("Prototype and tests", "What was built and how it was tested.", "text_media"),
            text("Results", "Measured against each requirement.", reveal=True),
            text("Next steps", "Three lines at most."),
            code, references,
        ]
    if kind == "architecture":
        return [
            title,
            text("Site", "Where it is, what surrounds it, and what the place asks for. Add a site plan or a photograph.", "text_media"),
            text("Concept", "The idea in one sentence, with one sketch.", "text_media"),
            text("Programme", "The spaces and their areas, one per line."),
            text("Plans and sections", "One drawing for each slide: duplicate this slide for the next one.", "media"),
            *views,
            text("Structure and materials", "What holds it up and what it is made of.", "text_media"),
            text("Impressions", "One large picture.", "media"),
            code, references,
        ]
    return [
        title,
        text("Learning goals", "What students can do after this lecture, one goal per line.", reveal=True),
        *views,
        text("Question for the class", "Ask it, wait, then open the model and let a student show the answer."),
        text("Summary", "One line for each learning goal.", reveal=True),
        code, references,
    ]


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
            if request.form.get("editable") and is_powerpoint(talk) and talk.preview_status in ("pending", "ready"):
                ask_for_slides(talk)
                if talk.preview_status == "ready":  # converted in this request (tests, DEV_INLINE_JOBS)
                    make_slides(talk)
        else:
            models = _presentable_models(project)
            slides = (
                draft_slides(project, models) if start == "draft"
                else sample_slides(project, models) if start == "sample"
                else outline_slides(start, project, models) if start in OUTLINES
                else [{"layout": "title", "title": "", "text": ""}]
            )
            # The outline's own words, in the editor's language.
            slides = [_shown(slide) for slide in slides]
            untitled = translate("Untitled presentation")
            title = title or (untitled if start == "blank" else project.title or untitled)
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
        flash(str(exc) if isinstance(exc, ValueError) else "The presentation could not be created. Please try again.", "danger")
        return back
    for path in new_paths:
        mirror_file(path, f"pdfs/{os.path.basename(path)}")
    note_talk_use(talk.id, f"start:{start if start in STARTS else 'blank'}")
    return redirect(url_for("presentation.present_material", slug=slug, attachment_id=talk.id, edit=1, **({} if start == "upload" else {"design": 1})))


@presentation_bp.route("/projects/<slug>/talks/<int:attachment_id>/copy", methods=["POST"])
@login_required
def copy_talk(slug, attachment_id):
    """A second version of a talk, with its own files: last year's lecture
    stays as it was. The copy has no viewer link."""
    from app import cleanup_file, log_audit

    project, talk = _presenter_material_or_abort(slug, attachment_id)
    back = redirect(url_for("project_detail", slug=slug, _anchor="talks"))
    if talk.file_type != TALK_TYPE:
        abort(404)
    if talk.source_path and not talk.preview_pdf_path:
        flash("The slides are still being prepared. Copy the presentation when they are ready.", "danger")
        return back
    folder = current_app.config["PDF_FOLDER"]
    new_paths = []

    def duplicate(name, new_name):
        source, target = os.path.join(folder, os.path.basename(name)), os.path.join(folder, new_name)
        ensure_local(source, f"pdfs/{os.path.basename(name)}")
        shutil.copyfile(source, target)
        new_paths.append(target)
        return new_name

    try:
        copy = ProjectAttachment(
            project_id=project.id, title=f"{(talk.title or 'Presentation')[:290]} (copy)", original_filename=talk.original_filename,
            file_type=TALK_TYPE, source_path="", preview_status=talk.preview_status, order_index=len(project.attachments),
        )
        if talk.source_path:
            ext = os.path.splitext(talk.source_path)[1]
            copy.source_path = duplicate(talk.source_path, f"material_{uuid.uuid4().hex}{ext}")
        if talk.preview_pdf_path:
            copy.preview_pdf_path = (
                copy.source_path if talk.preview_pdf_path == talk.source_path
                else duplicate(talk.preview_pdf_path, f"preview_{uuid.uuid4().hex}.pdf")
            )
        db.session.add(copy)
        db.session.flush()
        used = json.dumps(talk.model_slides or {})
        for path in talk_media_paths(talk.id):
            name = os.path.basename(path)
            if name in used:
                duplicate(name, name.replace(f"talk_{talk.id}_", f"talk_{copy.id}_", 1))
        slides = json.loads(used.replace(f'"talk_{talk.id}_', f'"talk_{copy.id}_'))
        if isinstance(slides, dict):
            slides.pop("share", None)
            slides.pop("listed", None)
            slides.pop("draft", None)  # drafts stay with the presentation they were made in
        copy.model_slides = slides or None
        db.session.commit()
    except (OSError, SQLAlchemyError):
        db.session.rollback()
        for path in new_paths:
            cleanup_file(path)
        logger.exception("Could not copy talk %s", attachment_id)
        flash("The presentation could not be copied. Please try again.", "danger")
        return back
    for path in new_paths:
        mirror_file(path, f"pdfs/{os.path.basename(path)}")
    note_talk_use(copy.id, "start:copy")
    log_audit("talk_copied", user_id=current_user.id, resource_id=str(copy.id))
    return redirect(url_for("presentation.present_material", slug=slug, attachment_id=copy.id, edit=1))


@presentation_bp.route("/p/<slug>/materials/<int:attachment_id>/present/models")
@login_required
def other_models(slug, attachment_id):
    """Models of the person's other projects, to bring into this talk."""
    from sqlalchemy.orm import selectinload

    from app import active_paper_query
    from collaborators import shared_projects_for

    project, _ = _presenter_material_or_abort(slug, attachment_id)
    projects = active_paper_query().options(selectinload(Paper.models)).filter_by(user_id=current_user.id).order_by(Paper.created_at.desc()).all()
    projects += shared_projects_for(current_user)
    return jsonify({"projects": [
        {"title": other.title, "models": [
            _model_payload(m, "presentation.present_viewer", slug=slug, attachment_id=attachment_id) for m in _presentable_models(other)
        ]}
        for other in projects if other.id != project.id and _presentable_models(other)
    ]})


@presentation_bp.route("/p/<slug>/materials/<int:attachment_id>/present/token")
@login_required
def presenter_token(slug, attachment_id):
    """A fresh CSRF token: a talk stays open longer than one lives, and the
    page may be a copy saved for offline use days ago."""
    _presenter_material_or_abort(slug, attachment_id)
    response = jsonify({"csrf": generate_csrf()})
    response.headers["Cache-Control"] = "no-store"
    return response


@presentation_bp.route("/p/<slug>/materials/<int:attachment_id>/present")
@login_required
def present_material(slug, attachment_id):
    from app import project_landing_url, project_visibility

    project, attachment = _presenter_material_or_abort(slug, attachment_id)
    models, named = _talk_models(project, attachment)
    _drop_unused_media(attachment)
    being_made = waiting(attachment) and attachment.preview_status in {"pending", "processing"}
    base = {"slug": slug, "attachment_id": attachment.id}
    return render_template(
        "presenter.html",
        paper=project,
        attachment=attachment,
        ready=not being_made and (bool(attachment.preview_pdf_path) or not attachment.source_path),
        pdf_url=url_for("project_attachment_preview", **base) if attachment.preview_pdf_path else None,
        preview_pending=being_made or (not attachment.preview_pdf_path and attachment.preview_status in {"pending", "processing"}),
        editable_url=url_for("talk_import.make_editable", **base) if is_powerpoint(attachment) else None,
        not_editable=isinstance(attachment.model_slides, dict) and attachment.model_slides.get("editable") == "failed",
        models=[_model_payload(m, "presentation.present_viewer", **base) for m in models],
        talk=stored_talk(attachment, named),
        other_models_url=url_for("presentation.other_models", **base),
        save_url=url_for("presentation.save_talk", **base),
        media_url=url_for("presentation.upload_talk_media", **base),
        insert_url=url_for("talk_import.insert_file", **base),
        links={"project": project_landing_url(project, absolute=True), "talk": _share_url(attachment), "audience": join_url(attachment)},
        private=project_visibility(project) == "private",
        share_url=url_for("presentation.share_talk", **base) if project.user_id == current_user.id else None,
        public=False,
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
    _, named = _talk_models(project, attachment, payload)
    talk = _clean_for(attachment, payload, page_count, named)
    if talk is None:
        return jsonify({"ok": False, "error": "The slides are invalid."}), 400
    keep_before_editing(attachment, talk)
    raw = attachment.model_slides if isinstance(attachment.model_slides, dict) else {}
    attachment.model_slides = {**talk, **{key: raw[key] for key in ("share", "draft", "listed") if raw.get(key)}}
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
        return jsonify({"ok": False, "error": f"A presentation holds at most {MAX_TALK_MEDIA_BYTES // (1024 * 1024)} MB of pictures and videos."}), 400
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
    project, attachment = _presenter_material_or_abort(slug, attachment_id)
    if name.startswith("qr-"):
        return _qr_image(project, attachment, name, _talk_models(project, attachment)[1])
    return _media_file(attachment, name)


def _media_file(attachment: ProjectAttachment, name: str):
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
    model = db.session.get(Model3D, model_id)
    if model is None or model_access_status(model) != "active" or not (model.paper_id == project.id or _can_borrow(model)):
        abort(404)
    return current_app.view_functions["view_model"](model_id)


# --------------------------------------------------------------------------
# QR codes on slides, and the talk's viewer link
# --------------------------------------------------------------------------

def _qr_image(project: Paper, attachment: ProjectAttachment, name: str, models: list[Model3D]):
    """``qr-project.png``, ``qr-talk.png`` or ``qr-<model id>.png``: served
    like the talk's pictures, so it is saved offline and packed the same way."""
    target = name[3:].removesuffix(".png")
    if target not in QR_TARGETS and not any(m.id == target for m in models) and current_user.is_authenticated and len(target) == 36:
        model = db.session.get(Model3D, target)  # one just chosen is not in the saved talk yet
        models = [model] if model is not None and _can_borrow(model) else []
    url = _qr_target(project, attachment, target, models)
    if not url:
        abort(404)
    return _qr_png(url)


def _qr_target(project: Paper, attachment: ProjectAttachment, target: str, models: list[Model3D]) -> str | None:
    """The address in a QR slide's code."""
    from app import model_resolver_url, project_landing_url

    if target == "project":
        return project_landing_url(project, absolute=True)
    if target == "talk":
        return _share_url(attachment)
    if target == "audience":
        return join_url(attachment)
    model = next((m for m in models if m.id == target), None)
    return model_resolver_url(model) if model else None


def _qr_png(url: str):
    import qrcode

    code = qrcode.QRCode(error_correction=qrcode.constants.ERROR_CORRECT_M, box_size=16, border=2)
    code.add_data(url)
    code.make(fit=True)
    out = io.BytesIO()
    code.make_image(fill_color="black", back_color="white").save(out, format="PNG")
    response = current_app.response_class(out.getvalue(), mimetype="image/png")
    response.headers["Cache-Control"] = "private, max-age=300"
    return response


def _share_token(attachment: ProjectAttachment) -> str | None:
    raw = attachment.model_slides
    token = raw.get("share") if isinstance(raw, dict) else None
    return token if isinstance(token, str) and token else None


def _share_url(attachment: ProjectAttachment) -> str | None:
    from url_helpers import public_url

    token = _share_token(attachment)
    return public_url("presentation.shared_talk", key=f"{attachment.id}-{token}") if token else None


@presentation_bp.app_template_global()
def listed_talks(project: Paper) -> list[dict]:
    """The presentations a public project shows its visitors: only those of the
    example projects (example_projects.py), and only while their viewer link is on."""
    return [
        {"title": talk.title, "url": _share_url(talk)} for talk in project.attachments
        if talk.file_type == TALK_TYPE and isinstance(talk.model_slides, dict) and talk.model_slides.get("listed") and _share_token(talk)
    ]


@presentation_bp.route("/p/<slug>/materials/<int:attachment_id>/present/share", methods=["POST"])
@login_required
def share_talk(slug, attachment_id):
    """Turns the talk's viewer link on or off: off until the project's owner
    asks for it. Turning it off ends the old address for good."""
    from app import log_audit

    project, attachment = _presenter_material_or_abort(slug, attachment_id)
    if project.user_id != current_user.id:
        abort(403)
    on = (request.get_json(silent=True) or {}).get("on") is True
    raw = attachment.model_slides
    talk = dict(raw) if isinstance(raw, dict) else {"legacy": raw} if raw else {}
    if on:
        talk.setdefault("share", secrets.token_urlsafe(18))
    else:
        talk.pop("share", None)
    attachment.model_slides = talk or None
    try:
        db.session.commit()
    except SQLAlchemyError:
        db.session.rollback()
        return jsonify({"ok": False, "error": "The link could not be changed. Try again."}), 503
    log_audit("talk_shared" if on else "talk_unshared", user_id=current_user.id, resource_id=str(attachment.id))
    return jsonify({"ok": True, "url": _share_url(attachment)})


def _shared_or_404(key: str) -> tuple[Paper, ProjectAttachment]:
    from app import active_paper_query

    number, _, token = key.partition("-")
    attachment = db.session.get(ProjectAttachment, int(number)) if number.isascii() and number.isdigit() and len(number) < 10 else None
    saved = _share_token(attachment) if attachment else None
    if not saved or not hmac.compare_digest(saved.encode(), token.encode()):
        abort(404)
    project = active_paper_query().filter_by(id=attachment.project_id).first_or_404()
    if not project_supports_feature(project, "presentation_library"):
        abort(404)
    return project, attachment


def _public_talk(attachment: ProjectAttachment) -> tuple[dict | None, list[Model3D]]:
    """What a visitor gets: no speaker notes, no hidden slides, and only models
    whose project visitors can open."""
    from app import paper_is_deleted, project_visibility

    raw = attachment.model_slides
    if isinstance(raw, dict) and isinstance(raw.get("slides"), list):
        raw = {**raw, "slides": [s for s in raw["slides"] if isinstance(s, dict) and not s.get("skip")]}
        ids = _named_models(raw)
    else:
        legacy = raw.get("legacy") if isinstance(raw, dict) else raw
        ids = {item.get("model_id") for item in legacy or [] if isinstance(item, dict)}
    models = [
        m for m in (Model3D.query.filter(Model3D.id.in_(ids)).all() if ids else [])
        if not paper_is_deleted(m.paper) and project_visibility(m.paper) != "private" and model_access_status(m) == "active"
    ]
    if not (isinstance(raw, dict) and isinstance(raw.get("slides"), list)):
        return stored_talk(attachment, models), models
    talk = _clean_for(attachment, raw, None, models)
    for slide in talk["slides"]:
        slide.pop("notes", None)
    return talk, models


def _shared_response(response):
    response.headers["X-Robots-Tag"] = "noindex, nofollow"
    response.headers["Referrer-Policy"] = "same-origin"  # the address is the key
    return response


@presentation_bp.route("/t/<key>")
def shared_talk(key):
    from app import project_landing_url, project_visibility

    project, attachment = _shared_or_404(key)
    talk, models = _public_talk(attachment)
    private = project_visibility(project) == "private"
    return _shared_response(current_app.make_response(render_template(
        "presenter.html",
        paper=project,
        attachment=attachment,
        ready=bool(attachment.preview_pdf_path) or not attachment.source_path,
        pdf_url=url_for("presentation.shared_talk_pdf", key=key) if attachment.preview_pdf_path else None,
        preview_pending=(not attachment.preview_pdf_path and attachment.preview_status in {"pending", "processing"}),
        models=[_model_payload(m, "presentation.shared_talk_viewer", key=key) for m in models],
        talk=talk,
        other_models_url=None,
        save_url="",
        media_url=url_for("presentation.shared_talk", key=key) + "/media",
        links={"project": project_landing_url(project, absolute=True), "talk": _share_url(attachment)},
        private=private,
        share_url=None,
        public=True,
        fonts_url=FONTS_URL,
        back_url=None if private else project_landing_url(project),
    )))


@presentation_bp.route("/t/<key>/slides.pdf")
def shared_talk_pdf(key):
    """The talk's file with its hidden pages left blank, so what the speaker
    hid is not in what visitors download."""
    from pypdf import PdfReader, PdfWriter
    from pypdf.errors import PyPdfError

    _, attachment = _shared_or_404(key)
    if not attachment.preview_pdf_path:
        abort(404)
    folder, name = current_app.config["PDF_FOLDER"], os.path.basename(attachment.preview_pdf_path)
    path = os.path.join(folder, name)
    ensure_local(path, f"pdfs/{name}")
    if not os.path.isfile(path):
        abort(404)
    raw = attachment.model_slides
    slides = raw.get("slides") if isinstance(raw, dict) else None
    shown = {s.get("page") for s in slides if isinstance(s, dict) and not s.get("skip")} if isinstance(slides, list) else None
    if shown is None:
        return _shared_response(send_from_directory(folder, name, mimetype="application/pdf", max_age=300))
    try:
        reader = PdfReader(path)
        if all(n in shown for n in range(1, len(reader.pages) + 1)):
            return _shared_response(send_from_directory(folder, name, mimetype="application/pdf", max_age=300))
        writer = PdfWriter()
        for n, page in enumerate(reader.pages, 1):
            if n in shown:
                # Links and bookmarks can point at, and so carry, a hidden page.
                for entry in ("/Annots", "/B", "/AA"):
                    page.pop(entry, None)
                writer.add_page(page)
            else:
                writer.add_blank_page(width=page.mediabox.width, height=page.mediabox.height)
        out = io.BytesIO()
        writer.write(out)
    except (PyPdfError, OSError, ValueError, KeyError, TypeError):
        logger.exception("Could not prepare the shared pages of talk %s", attachment.id)
        abort(404)
    response = current_app.response_class(out.getvalue(), mimetype="application/pdf")
    response.headers["Cache-Control"] = "private, max-age=300"
    return _shared_response(response)


@presentation_bp.route("/t/<key>/media/<name>")
def shared_talk_media(key, name):
    project, attachment = _shared_or_404(key)
    talk, models = _public_talk(attachment)
    if name.startswith("qr-"):
        return _shared_response(_qr_image(project, attachment, name, models))
    if name not in talk_files(talk):
        abort(404)
    return _shared_response(_media_file(attachment, name))


@presentation_bp.route("/t/<key>/viewer/<model_id>")
def shared_talk_viewer(key, model_id):
    _, attachment = _shared_or_404(key)
    if model_id not in {m.id for m in _public_talk(attachment)[1]}:
        abort(404)
    g.talk_viewer = True  # view_model: the full layout with the talk's movements
    return _shared_response(current_app.make_response(current_app.view_functions["view_model"](model_id)))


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
