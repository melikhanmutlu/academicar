"""How presentations are used, for the admin Presentations page.

One row per presentation, thing done and day (``TalkUse``): that it was made
and from what, changed, shown, taken along. Never what is in it, nor who did
it. Admins are not counted: they try things out."""

from __future__ import annotations

import logging
from collections import Counter, defaultdict
from datetime import UTC, datetime, timedelta

from flask import Blueprint, abort, request
from flask_login import current_user, login_required
from sqlalchemy import func
from sqlalchemy.exc import SQLAlchemyError

from extensions import limiter
from models import Paper, ProjectAttachment, TalkGuest, TalkSession, TalkUse, User, db

logger = logging.getLogger(__name__)
talk_use_bp = Blueprint("talk_use", __name__)

STARTS = {
    "draft": "A draft from the project", "sample": "The sample presentation", "blank": "An empty presentation", "upload": "A PowerPoint or PDF file",
    "copy": "A copy of a presentation", "case": "A case presentation", "thesis": "A thesis defence", "lecture": "A lecture", "research": "A research talk",
    "engineering": "An engineering project", "architecture": "An architecture project",
}
# What the presenter page reports (``data-use`` on its buttons, ``used()`` in presenter.js).
TOOLS = {
    "check": "Check before the talk", "offline": "Made available offline", "file": "Downloaded as one file", "pptx": "Downloaded as PowerPoint",
    "pdf": "Saved as PDF", "speaker": "Speaker view", "remote": "Phone remote", "audience": "Code of the model for the audience",
    "laser": "Laser pointer", "draw": "Drawing",
}
REPORTED = {"edit", "present", *TOOLS}
TAKEN = ("offline", "file", "pptx", "pdf")


def note_talk_use(attachment_id: int, event: str) -> None:
    """Adds one to today's count. Statistics must never get in the way: every
    failure is only logged. Commits, so call it when the work itself is saved."""
    if current_user.is_admin:
        return
    today = datetime.now(UTC).date()
    try:
        row = TalkUse.query.filter_by(attachment_id=attachment_id, event=event, day=today)
        if not row.update({TalkUse.count: TalkUse.count + 1}):
            db.session.add(TalkUse(attachment_id=attachment_id, event=event, day=today, count=1))
        db.session.commit()
    except SQLAlchemyError:  # also two first reports at the same moment
        db.session.rollback()
        logger.info("A use of talk %s was not counted", attachment_id)


@talk_use_bp.route("/p/<slug>/materials/<int:attachment_id>/present/used", methods=["POST"])
@login_required
@limiter.limit("120 per hour")
def report_use(slug, attachment_id):
    from presentation import _presenter_material_or_abort

    event = (request.get_json(silent=True) or {}).get("event")
    if event not in REPORTED:
        abort(400)
    _, attachment = _presenter_material_or_abort(slug, attachment_id)
    note_talk_use(attachment.id, event)
    return "", 204


def _contents(talk) -> set[str]:
    """What kinds of things a presentation holds."""
    slides = talk.get("slides") if isinstance(talk, dict) else None
    slides = [slide for slide in slides or [] if isinstance(slide, dict)]
    items = [item for slide in slides for item in slide.get("items") or [] if isinstance(item, dict)]
    kinds = {item.get("type") for item in items}
    found = {
        "A live 3D model": any(slide.get("model_id") for slide in slides),
        "Several views of the model on one slide": any(slide.get("steps") for slide in slides),
        "Labels on the model": any(slide.get("pins") for slide in slides),
        "A ready design": bool((talk.get("deck") or {}).get("design")) if isinstance(talk, dict) else False,
        "Elements placed by hand": bool(items),
        "A chart or a table": bool(kinds & {"chart", "table"}),
        "A picture or a video": any(slide.get("media") for slide in slides) or "media" in kinds,
        "Speaker notes": any(slide.get("notes") for slide in slides),
        "A question for the audience": any(slide.get("quiz") for slide in slides),
        "The viewer link": bool(talk.get("share")) if isinstance(talk, dict) else False,
    }
    return {name for name, there in found.items() if there}


def _rows(counts: dict, total: int) -> list[dict]:
    return [
        {"label": label, "count": count, "pct": round(count / total * 100) if total else 0}
        for label, count in sorted(counts.items(), key=lambda pair: -pair[1]) if count
    ]


def talk_use_snapshot(days: int) -> dict:
    days = days if days in (7, 30, 90, 365) else 30
    today = datetime.now(UTC).date()
    since = today - timedelta(days=days - 1)
    done: dict[int, set[str]] = defaultdict(set)  # presentation -> what was done with it in the period
    shows = 0
    for talk_id, event, count in db.session.query(TalkUse.attachment_id, TalkUse.event, func.sum(TalkUse.count)).filter(
        TalkUse.day >= since).group_by(TalkUse.attachment_id, TalkUse.event):
        done[talk_id].add(event)
        shows += count if event == "present" else 0
    starts = {talk: next(event[6:] for event in events if event.startswith("start:")) for talk, events in done.items() if any(e.startswith("start:") for e in events)}
    made = len(starts)

    # The way of the presentations made in the period, in the order people go it.
    way = [
        ("Made", made),
        ("Slides changed", sum("edit" in done[talk] for talk in starts)),
        ("Shown full screen", sum("present" in done[talk] for talk in starts)),
        ("Saved for the talk", sum(bool(done[talk] & set(TAKEN)) for talk in starts)),
    ]
    tools = Counter({TOOLS[name]: sum(name in events for events in done.values()) for name in TOOLS})

    talks = (
        db.session.query(ProjectAttachment.id, ProjectAttachment.model_slides, Paper.user_id)
        .join(Paper, Paper.id == ProjectAttachment.project_id).join(User, User.id == Paper.user_id)
        .filter(ProjectAttachment.file_type == "talk", Paper.deleted_at.is_(None), User.is_admin.is_(False)).all()
    )
    contents = Counter(name for _, slides, _ in talks for name in _contents(slides))
    owners = {talk: owner for talk, _, owner in talks}
    rooms = db.session.query(TalkSession.id, func.count(TalkGuest.id)).join(TalkGuest, TalkGuest.session_id == TalkSession.id).filter(
        TalkSession.started_at >= datetime.combine(since, datetime.min.time()), TalkSession.attachment_id.in_(list(owners) or [0])).group_by(TalkSession.id).all()
    return {
        "days": days,
        "first_day": db.session.query(func.min(TalkUse.day)).scalar(),
        "made": made,
        "people": len({owners[talk] for talk in done if talk in owners}),
        "shown": sum("present" in events for events in done.values()),
        "shows": shows,
        "way": [{"label": label, "count": count, "pct": round(count / made * 100) if made else 0} for label, count in way],
        "starts": _rows(Counter(STARTS.get(start, start) for start in starts.values()), made),
        "tools": _rows(tools, sum(bool(events & (REPORTED - {"edit"})) for events in done.values())),
        "contents": _rows(contents, len(talks)),
        "talks": len(talks),
        "makers": len(set(owners.values())),
        "rooms": len(rooms),
        "guests": sum(count for _, count in rooms),
    }
