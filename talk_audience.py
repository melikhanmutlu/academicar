"""The audience takes part in a talk (presenter mode, presentation.py).

A slide with ``quiz`` asks a question with answers to choose from, or an open
one. While the talk is given with internet the presenter page keeps a
``TalkSession`` open: listeners scan the code of ``/j/<key>`` (one address for
each presentation, so it can be printed), answer the question on the screen,
send questions of their own, open the 3D models and, if the speaker allows it,
follow the slides (talk_follow.py). Afterwards
``.../present/summary`` shows the editors what came in.

Listeners are anonymous: no name, no address, no account. A random cookie tells
one phone from another; only its hash is stored, made anew for every session, so
nobody can be followed from one talk to the next. A whole lecture hall shares
one internet address, so what a phone may send is counted per phone.

None of this is needed to give the talk: without internet a question is an
ordinary slide whose answer shows on the next click.
"""

from __future__ import annotations

import csv
import hashlib
import io
import logging
import secrets
import time
from datetime import timedelta

from flask import Blueprint, Response, abort, current_app, flash, jsonify, redirect, render_template, request, url_for
from flask_login import login_required
from sqlalchemy import func
from sqlalchemy.exc import IntegrityError, SQLAlchemyError

from extensions import csrf, limiter
from localization import language, translate
from models import Model3D, ProjectAttachment, TalkGuest, TalkLive, TalkReply, TalkSession, db
from talk_follow import clean_show, shown_show, view_missing
from talk_live import _live, _now, _qr, _save, _text

logger = logging.getLogger(__name__)
talk_audience_bp = Blueprint("talk_audience", __name__)

COOKIE = "talk_guest"
KEY_LETTERS = "ABCDEFGHJKMNPQRSTUVWXYZ23456789"  # none that look alike: people type it
KEY_LENGTH = 6
AWAY_MINUTES = 15  # without a word from the presenter page the phones are told to wait
MAX_HOURS = 12
MAX_GUESTS = 3000
MAX_ANSWER = 300
MAX_ASKS = 20  # questions from one phone
MAX_QUESTIONS = 200
SHOWN_REPLIES = 60
STATE_SECONDS = 1.0  # hundreds of phones ask the same thing: one look at the database a second is enough
_states: dict[str, tuple[float, dict]] = {}


def _attachment(slug: str, attachment_id: int) -> ProjectAttachment:
    from presentation import _presenter_material_or_abort

    return _presenter_material_or_abort(slug, attachment_id)[1]


def join_url(attachment) -> str | None:
    from url_helpers import public_url

    key = _join_key(attachment)
    return public_url("talk_audience.join_page", key=key) if key else None


def _join_key(attachment) -> str | None:
    row = _live(attachment)
    for _ in range(5):
        if row.join_key:
            break
        row.join_key = "".join(secrets.choice(KEY_LETTERS) for _ in range(KEY_LENGTH))
        try:
            db.session.commit()
        except IntegrityError:  # taken by another talk, or given in another tab
            db.session.rollback()
            row = _live(attachment)
    return row.join_key


def _on(session: TalkSession | None) -> bool:
    return bool(session and session.ended_at is None and _now() - session.seen_at < timedelta(minutes=AWAY_MINUTES))


def _latest(attachment_id: int) -> TalkSession | None:
    return TalkSession.query.filter_by(attachment_id=attachment_id).order_by(TalkSession.id.desc()).first()


def _guests(session: TalkSession) -> int:
    return TalkGuest.query.filter_by(session_id=session.id).count()


def _finish(session: TalkSession) -> bool:
    """Closes it; one nobody joined (a rehearsal) leaves nothing behind."""
    if not _guests(session):
        db.session.delete(session)
        return False
    session.ended_at = session.ended_at or _now()
    session.now = None
    return True


def _counts(session: TalkSession, qid: str, size: int) -> list[int]:
    rows = db.session.query(TalkReply.choice, func.count()).filter_by(session_id=session.id, qid=qid).group_by(TalkReply.choice)
    counts = [0] * size
    for choice, number in rows:
        if choice is not None and 0 <= choice < size:
            counts[choice] = number
    return counts


def clean_question(raw) -> dict | None:
    """The question on the screen, as the presenter page tells it."""
    from presentation import MAX_OPTIONS, MAX_SLIDE_TITLE, clean_quiz

    if not isinstance(raw, dict):
        return None
    options = raw.get("options") if isinstance(raw.get("options"), list) else []
    options = [_text(option, 300) for option in options[:MAX_OPTIONS]]
    quiz = clean_quiz(raw, len(options))
    if quiz is None or (quiz["kind"] == "choice" and len(options) < 2):
        return None
    return {**quiz, "title": _text(raw.get("title"), MAX_SLIDE_TITLE), "options": options if quiz["kind"] == "choice" else []}


# ---- the presenter's side ----

@talk_audience_bp.route("/p/<slug>/materials/<int:attachment_id>/present/room", methods=["POST"])
@login_required
def room_switch(slug, attachment_id):
    """Opens the talk to the audience, or goes on with the session of a page
    that was reloaded; ``on: false`` ends it."""
    attachment = _attachment(slug, attachment_id)
    session = _latest(attachment.id)
    if (request.get_json(silent=True) or {}).get("on") is not True:
        kept = bool(session and session.ended_at is None and _finish(session))
        return (jsonify({"ok": True, "kept": kept}), 200) if _save() else (jsonify({"ok": False}), 503)
    key = _join_key(attachment)
    if key is None:
        return jsonify({"ok": False}), 503
    if not _on(session):
        if session and session.ended_at is None:
            session.ended_at = session.seen_at
            _finish(session)
        session = TalkSession(attachment_id=attachment.id, started_at=_now(), seen_at=_now(), questions=[])
        db.session.add(session)
    if not _save():
        return jsonify({"ok": False}), 503
    _states.pop(key, None)
    url = join_url(attachment)
    return jsonify({"ok": True, "session": session.id, "url": url, "qr": _qr(url)})


@talk_audience_bp.route("/p/<slug>/materials/<int:attachment_id>/present/room/sync", methods=["POST"])
@login_required
def room_sync(slug, attachment_id):
    """Takes the question on the screen (only when it changed) and gives back
    what the audience sent."""
    attachment = _attachment(slug, attachment_id)
    body = request.get_json(silent=True) or {}
    wanted = body.get("session")
    session = db.session.get(TalkSession, wanted) if isinstance(wanted, int) and not isinstance(wanted, bool) else None
    if session is None or session.attachment_id != attachment.id or session.ended_at is not None:
        return jsonify({"ok": True, "on": False})
    if _now() - session.started_at > timedelta(hours=MAX_HOURS):  # a page left open is not tomorrow's talk
        _finish(session)
        _save()
        return jsonify({"ok": True, "on": False})
    if _now() - session.seen_at > timedelta(seconds=30):
        session.seen_at = _now()
    if isinstance(body.get("now"), dict):
        question = clean_question(body["now"].get("question"))
        session.now = {"question": question, "told": body["now"].get("told") is True, "model": _model_id(body["now"].get("model"), attachment),
                       "follow": body["now"].get("follow") is True, "show": clean_show(body["now"].get("show"), attachment)}
        if question:
            kept = [q for q in session.questions or [] if q["id"] != question["id"]]
            before = next((q for q in session.questions or [] if q["id"] == question["id"]), None)
            if before is None and len(kept) < MAX_QUESTIONS:
                session.questions = [*kept, question]
            elif before is not None and before != question:
                session.questions = [question if q["id"] == question["id"] else q for q in session.questions]
        forget_state(attachment.id)
    if not _save():
        return jsonify({"ok": False}), 503
    return jsonify({"ok": True, "on": True, "view_missing": view_missing(session), **_room(session)})


def forget_state(attachment_id: int) -> None:
    """Something on the screen changed: the phones hear of it at once."""
    live = TalkLive.query.filter_by(attachment_id=attachment_id).first()
    _states.pop(live.join_key if live else None, None)


def _model_id(value, attachment) -> str | None:
    """A model listeners can open themselves: a private project stays closed."""
    from app import paper_is_deleted, project_visibility
    from licensing import model_access_status
    from presentation import _can_borrow

    model = db.session.get(Model3D, value) if isinstance(value, str) else None
    if model is None or not _can_borrow(model) or paper_is_deleted(model.paper):
        return None
    return model.id if project_visibility(model.paper) != "private" and model_access_status(model) == "active" else None


def _asks(session: TalkSession) -> list[dict]:
    rows = TalkReply.query.filter_by(session_id=session.id, qid=None, state="new").order_by(TalkReply.id.desc()).limit(SHOWN_REPLIES)
    return [{"id": row.id, "text": row.text} for row in rows]


def _room(session: TalkSession) -> dict:
    """What the speaker sees: who joined, the answers so far, the questions."""
    room = {"guests": _guests(session), "asks": _asks(session), "question": None}
    question = (session.now or {}).get("question")
    if question:
        replies = TalkReply.query.filter_by(session_id=session.id, qid=question["id"])
        room["question"] = {"id": question["id"], "answers": replies.count()}
        if question["kind"] == "choice":
            room["question"]["counts"] = _counts(session, question["id"], len(question["options"]))
        else:
            shown = replies.filter(TalkReply.state != "hidden").order_by(TalkReply.id.desc()).limit(SHOWN_REPLIES)
            room["question"]["texts"] = [{"id": row.id, "text": row.text} for row in shown]
    return room


def room_for_remote(attachment_id: int) -> dict | None:
    """The same for the phone remote (talk_live.remote_state)."""
    session = _latest(attachment_id)
    if not _on(session):
        return None
    room = _room(session)
    return {"guests": room["guests"], "answers": room["question"]["answers"] if room["question"] else None, "asks": [ask["text"] for ask in room["asks"]]}


@talk_audience_bp.route("/p/<slug>/materials/<int:attachment_id>/present/room/reply", methods=["POST"])
@login_required
def room_reply(slug, attachment_id):
    """The speaker answered a question from the audience, or takes something
    that was sent off the screen."""
    attachment = _attachment(slug, attachment_id)
    body = request.get_json(silent=True) or {}
    reply = db.session.get(TalkReply, body["id"]) if isinstance(body.get("id"), int) else None
    session = db.session.get(TalkSession, reply.session_id) if reply else None
    if session is None or session.attachment_id != attachment.id:
        abort(404)
    if body.get("state") not in ("done", "hidden"):
        abort(400)
    reply.state = body["state"]
    return (jsonify({"ok": True}), 200) if _save() else (jsonify({"ok": False}), 503)


# ---- the listeners' phones ----

def _room_or_404(key: str) -> TalkSession | None:
    live = TalkLive.query.filter_by(join_key=key.upper()).first() if len(key) == KEY_LENGTH else None
    if live is None:
        abort(404)
    session = _latest(live.attachment_id)
    return session if _on(session) else None


def _token_hash(session: TalkSession, token: str) -> str:
    return hashlib.sha256(f"{session.id}:{token}".encode()).hexdigest()


def _guest(session: TalkSession) -> TalkGuest | None:
    token = request.cookies.get(COOKIE) or ""
    return TalkGuest.query.filter_by(session_id=session.id, token=_token_hash(session, token)).first() if token else None


def _no_store(response):
    response.headers["Cache-Control"] = "no-store"
    response.headers["X-Robots-Tag"] = "noindex, nofollow"
    response.headers["Referrer-Policy"] = "same-origin"
    return response


@talk_audience_bp.route("/j/<key>")
@limiter.limit("600 per minute")
def join_page(key):
    _room_or_404(key)
    return _no_store(Response(render_template("talk_join.html", key=key.upper(), max_answer=MAX_ANSWER)))


@talk_audience_bp.route("/j/<key>/join", methods=["POST"])
@csrf.exempt  # no account is involved: the cookie only tells one phone from another
@limiter.limit("600 per minute")
def join(key):
    """Counts this phone in, and tells it what it already sent."""
    session = _room_or_404(key)
    if session is None:
        return _no_store(jsonify({"ok": True, "on": False}))
    token = request.cookies.get(COOKIE) or ""
    if not 20 <= len(token) <= 80:
        token = secrets.token_urlsafe(24)
    hashed = _token_hash(session, token)
    guest = TalkGuest.query.filter_by(session_id=session.id, token=hashed).first()
    if guest is None:
        if _guests(session) >= MAX_GUESTS:
            return jsonify({"ok": False, "error": "This presentation is full."}), 429
        guest = TalkGuest(session_id=session.id, token=hashed, joined_at=_now(), models=[])
        db.session.add(guest)
        try:
            db.session.commit()
        except IntegrityError:  # the same phone twice at once
            db.session.rollback()
            guest = TalkGuest.query.filter_by(session_id=session.id, token=hashed).one()
        except SQLAlchemyError:
            db.session.rollback()
            logger.exception("A listener could not be counted in")
            return jsonify({"ok": False}), 503
    mine = {row.qid: row.text if row.choice is None else row.choice for row in TalkReply.query.filter_by(guest_id=guest.id) if row.qid}
    response = _no_store(jsonify({"ok": True, "on": True, "session": session.id, "mine": mine}))
    response.set_cookie(COOKIE, token, max_age=30 * 86400, httponly=True, samesite="Lax", secure=bool(current_app.config.get("SESSION_COOKIE_SECURE")))
    return response


@talk_audience_bp.route("/j/<key>/state")
def join_state(key):
    key = key.upper()
    kept = _states.get(key)
    if kept is None or time.monotonic() - kept[0] > STATE_SECONDS:
        if len(_states) > 500:
            _states.clear()
        kept = _states[key] = (time.monotonic(), _shown_state(_room_or_404(key)))
    state = kept[1]
    show = state.get("show")
    if show and show["id"] == request.args.get("v"):  # this phone has the slide already
        state = {**state, "show": {"id": show["id"], "view": show["view"]}}
    return _no_store(jsonify(state))


def _shown_state(session: TalkSession | None) -> dict:
    """What a phone may know: the right answer and the numbers only once they
    are on the screen."""
    if session is None:
        return {"ok": True, "on": False}
    now = session.now or {}
    question, told = now.get("question"), bool(now.get("told"))
    if question:
        question = {key: value for key, value in question.items() if key != "right" or told}
        if told and question["kind"] == "choice":
            question["counts"] = _counts(session, question["id"], len(question["options"]))
    model = db.session.get(Model3D, now["model"]) if now.get("model") else None
    return {
        "ok": True, "on": True, "session": session.id, "question": question, "told": told,
        "model": {"id": model.id, "name": model.display_name or model.original_filename or "3D model"} if model else None,
        "follow": bool(now.get("follow")), "show": shown_show(session),
    }


def _guest_or_stop(key: str) -> tuple[TalkSession, TalkGuest]:
    session = _room_or_404(key)
    guest = _guest(session) if session else None
    if guest is None:
        abort(409)
    return session, guest


@talk_audience_bp.route("/j/<key>/answer", methods=["POST"])
@csrf.exempt
def join_answer(key):
    """One answer from each phone; it can be changed until the results show."""
    session, guest = _guest_or_stop(key)
    body = request.get_json(silent=True) or {}
    now = session.now or {}
    question = now.get("question")
    if not question or now.get("told") or body.get("question") != question["id"]:
        return jsonify({"ok": False, "closed": True}), 409
    choice, text = None, None
    if question["kind"] == "choice":
        choice = body.get("choice")
        if isinstance(choice, bool) or not isinstance(choice, int) or not 0 <= choice < len(question["options"]):
            abort(400)
    else:
        text = _text(body.get("text"), MAX_ANSWER)
        if not text:
            abort(400)
    guest_id, session_id = guest.id, session.id
    for _ in range(2):
        reply = TalkReply.query.filter_by(guest_id=guest_id, qid=question["id"]).first()
        if reply is None:
            reply = TalkReply(session_id=session_id, guest_id=guest_id, qid=question["id"], created_at=_now())
            db.session.add(reply)
        reply.choice, reply.text = choice, text
        if reply.state != "hidden":  # what the speaker took off the screen does not come back
            reply.state = "new"
        try:
            db.session.commit()
            return jsonify({"ok": True})
        except IntegrityError:  # two taps at once
            db.session.rollback()
    return jsonify({"ok": False}), 503


@talk_audience_bp.route("/j/<key>/ask", methods=["POST"])
@csrf.exempt
def join_ask(key):
    session, guest = _guest_or_stop(key)
    text = _text((request.get_json(silent=True) or {}).get("text"), MAX_ANSWER)
    if not text:
        abort(400)
    if TalkReply.query.filter_by(guest_id=guest.id, qid=None).count() >= MAX_ASKS:
        return jsonify({"ok": False, "error": "You have sent many questions. Leave room for others."}), 429
    db.session.add(TalkReply(session_id=session.id, guest_id=guest.id, text=text, state="new", created_at=_now()))
    return (jsonify({"ok": True}), 200) if _save() else (jsonify({"ok": False}), 503)


@talk_audience_bp.route("/j/<key>/model/<model_id>")
def join_model(key, model_id):
    """The model on the screen, on the listener's phone."""
    session = _room_or_404(key)
    if session:
        saw_model(session, model_id)
    return redirect(url_for("view_model", model_id=model_id))


def saw_model(session: TalkSession | None, model_id: str) -> None:
    guest = _guest(session) if _on(session) else None
    if guest is None or model_id in (guest.models or []) or len(guest.models or []) >= 100 or db.session.get(Model3D, model_id) is None:
        return
    guest.models = [*(guest.models or []), model_id]
    _save()


# ---- afterwards ----

def _one_decimal(value: float) -> str:
    text = f"{value:.1f}".removesuffix(".0")
    return text.replace(".", ",") if language() == "tr" else text


def summary(session: TalkSession) -> dict:
    """Everything that came in during one session."""
    guests = TalkGuest.query.filter_by(session_id=session.id).all()
    replies = TalkReply.query.filter_by(session_id=session.id).order_by(TalkReply.id).all()
    questions, right_of = [], {}
    for question in session.questions or []:
        own = [row for row in replies if row.qid == question["id"]]
        entry = {**question, "answers": len(own), "right": question.get("right")}
        if question["kind"] == "choice":
            counts = [sum(row.choice == n for row in own) for n in range(len(question["options"]))]
            entry["rows"] = [
                {"letter": "ABCDEF"[n], "text": option, "count": counts[n], "share": round(100 * counts[n] / len(own)) if own else 0,
                 "right": question.get("right") == n}
                for n, option in enumerate(question["options"])
            ]
            if question.get("right") is not None:
                right_of[question["id"]] = question["right"]
                entry["correct"] = entry["rows"][question["right"]]["share"] if own else None
        else:
            entry["texts"] = [row.text for row in own if row.state != "hidden"]
        questions.append(entry)
    scores: dict[int, int] = {}
    for row in replies:
        if row.qid in right_of and row.choice is not None:
            scores[row.guest_id] = scores.get(row.guest_id, 0) + (row.choice == right_of[row.qid])
    opened: dict[str, int] = {}
    for guest in guests:
        for model_id in guest.models or []:
            opened[model_id] = opened.get(model_id, 0) + 1
    names = {m.id: m.display_name or m.original_filename or "3D model" for m in Model3D.query.filter(Model3D.id.in_(opened))} if opened else {}
    end = session.ended_at or session.seen_at
    return {
        "guests": len(guests), "answers": sum(row.qid is not None for row in replies),
        "took_part": len({row.guest_id for row in replies}),
        "minutes": max(1, round((end - session.started_at).total_seconds() / 60)),
        "questions": questions,
        "test": {"size": len(right_of), "people": len(scores), "average": _one_decimal(sum(scores.values()) / len(scores))} if right_of and scores else None,
        "asks": [{"text": row.text, "answered": row.state == "done"} for row in replies if row.qid is None and row.state != "hidden"],
        "models": sorted(((names[i], n) for i, n in opened.items() if i in names), key=lambda pair: (-pair[1], pair[0])),
        "opened": sum(bool(guest.models) for guest in guests),
    }


@talk_audience_bp.route("/p/<slug>/materials/<int:attachment_id>/present/summary")
@login_required
def summary_page(slug, attachment_id):
    from presentation import _presenter_material_or_abort

    project, attachment = _presenter_material_or_abort(slug, attachment_id)
    sessions = [s for s in TalkSession.query.filter_by(attachment_id=attachment.id).order_by(TalkSession.id.desc()) if _guests(s)]
    wanted = request.args.get("session", type=int)
    chosen = next((s for s in sessions if s.id == wanted), sessions[0] if sessions else None)
    if wanted and (chosen is None or chosen.id != wanted):
        abort(404)
    return render_template(
        "talk_summary.html", paper=project, attachment=attachment, sessions=sessions, chosen=chosen,
        result=summary(chosen) if chosen else None, running=_on(chosen),
    )


def heard_by_audience(talks) -> set[int]:
    """Ids of the talks that have a summary, for the project page."""
    rows = db.session.query(TalkSession.attachment_id).join(TalkGuest, TalkGuest.session_id == TalkSession.id)
    return {row[0] for row in rows.filter(TalkSession.attachment_id.in_([talk.id for talk in talks])).distinct()} if talks else set()


def _own_session(attachment, session_id: int) -> TalkSession:
    return TalkSession.query.filter_by(id=session_id, attachment_id=attachment.id).first_or_404()


@talk_audience_bp.route("/p/<slug>/materials/<int:attachment_id>/present/summary/<int:session_id>.csv")
@login_required
def summary_csv(slug, attachment_id, session_id):
    attachment = _attachment(slug, attachment_id)
    session = _own_session(attachment, session_id)
    result = summary(session)
    out = io.StringIO()
    table = csv.writer(out, delimiter=";")  # what a Turkish Excel opens in columns; others ask

    def safe(value):  # a spreadsheet must not run what a listener typed
        return f"'{value}" if isinstance(value, str) and value[:1] in "=+-@\t\r" else value

    def row(*cells):
        table.writerow([safe(cell) for cell in cells])

    row(translate("Presentation"), attachment.title)
    row(translate("Date"), session.started_at.strftime("%Y-%m-%d %H:%M UTC"))
    row(translate("Participants"), result["guests"])
    for number, question in enumerate(result["questions"], 1):
        row()
        row(f"{translate('Question')} {number}", question["title"])
        if question["kind"] == "choice":
            row(translate("Answer"), translate("Votes"), "%", translate("Correct answer"))
            for option in question["rows"]:
                row(f"{option['letter']}) {option['text']}", option["count"], option["share"], "x" if option["right"] else "")
        else:
            for text in question["texts"]:
                row("", text)
    if result["asks"]:
        row()
        row(translate("Questions from the audience"))
        for ask in result["asks"]:
            row("", ask["text"], translate("Answered") if ask["answered"] else "")
    if result["models"]:
        row()
        row(translate("3D models opened on phones"), translate("People"))
        for name, number in result["models"]:
            row(name, number)
    response = Response("\ufeff" + out.getvalue(), mimetype="text/csv")
    response.headers["Content-Disposition"] = f'attachment; filename="audience-{session.started_at:%Y-%m-%d}-{session.id}.csv"'
    return _no_store(response)


@talk_audience_bp.route("/p/<slug>/materials/<int:attachment_id>/present/summary/<int:session_id>/delete", methods=["POST"])
@login_required
def summary_delete(slug, attachment_id, session_id):
    attachment = _attachment(slug, attachment_id)
    session = _own_session(attachment, session_id)
    TalkReply.query.filter_by(session_id=session.id).delete()
    TalkGuest.query.filter_by(session_id=session.id).delete()
    db.session.delete(session)
    flash("The summary was deleted." if _save() else "The summary could not be deleted. Please try again.", "success")
    return redirect(url_for("talk_audience.summary_page", slug=slug, attachment_id=attachment_id))
