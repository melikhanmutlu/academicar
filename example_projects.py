"""Ready-made public projects (``examples/``): a layered model, its source and a
presentation, so visitors can try the product. An admin adds them from
Admin > Projects; they go through the normal upload and conversion."""

from __future__ import annotations

import json
import os
import secrets

from flask import Blueprint, abort, flash, redirect, request, url_for
from flask_login import current_user, login_required
from sqlalchemy.exc import SQLAlchemyError
from werkzeug.datastructures import FileStorage

from licensing import apply_model_license_defaults
from models import Model3D, Paper, ProjectArticle, ProjectAttachment, db
from viewer_lighting import clean_lighting

example_projects_bp = Blueprint("example_projects", __name__)
FOLDER = os.path.join(os.path.dirname(os.path.abspath(__file__)), "examples")
EXAMPLE_PLAN = "extended_archive"


def _with_model(value, model_id: str):
    """The stored slides, with "@model" as this project's own model."""
    if isinstance(value, dict):
        return {key: _with_model(item, model_id) for key, item in value.items()}
    if isinstance(value, list):
        return [_with_model(item, model_id) for item in value]
    return model_id if value == "@model" else value


def _add_example(entry: dict) -> str | None:
    """Adds one project; returns why it could not, else None."""
    from app import _create_model_for_paper, make_slug
    from presentation import TALK_TYPE

    project = Paper(
        title=entry["title"], abstract=entry["abstract"], field=entry["field"], department=entry.get("department"),
        project_type="teaching_training", workflow_stage="published", visibility="public", is_public=True,
        slug=make_slug(entry["title"]), user_id=current_user.id,
    )
    db.session.add(project)
    db.session.flush()
    db.session.add(ProjectArticle(project_id=project.id, **entry["source"]))
    db.session.commit()
    with open(os.path.join(FOLDER, entry["file"]), "rb") as handle:
        ok, message = _create_model_for_paper(
            project, FileStorage(handle, filename=entry["file"]), [],
            display_name=entry["model_name"], description=entry["model_description"],
            color=None, source_unit=None, compliance_confirm=request.form.get("compliance_confirm"),
        )
    if not ok:
        db.session.delete(project)
        db.session.commit()
        return message
    model = Model3D.query.filter_by(paper_id=project.id).one()
    model.viewer_lighting = clean_lighting(entry["lighting"])
    if not model.institution_id:  # one covered by a contract keeps its own window
        apply_model_license_defaults(model, EXAMPLE_PLAN)
    talk = _with_model(entry["talk"], model.id)
    db.session.add(ProjectAttachment(
        project_id=project.id, title=talk.pop("title"), original_filename=TALK_TYPE, file_type=TALK_TYPE, source_path="",
        # Views are checked against the model's layers each time the talk is opened (stored_talk).
        model_slides={**talk, "share": secrets.token_urlsafe(18), "listed": True},
    ))
    db.session.commit()
    return None


@example_projects_bp.route("/admin/example-projects", methods=["POST"])
@login_required
def add_example_projects():
    from app import log_audit

    if not current_user.is_admin:
        abort(403)
    back = redirect(url_for("admin_dashboard", admin_page="content"))
    if request.form.get("compliance_confirm") != "yes":
        flash("Confirm the rights statement first.", "danger")
        return back
    with open(os.path.join(FOLDER, "projects.json"), encoding="utf-8") as handle:
        entries = json.load(handle)
    added = 0
    for entry in entries:
        if Paper.query.filter(Paper.user_id == current_user.id, Paper.title == entry["title"], Paper.deleted_at.is_(None)).first():
            continue
        try:
            error = _add_example(entry)
        except (OSError, SQLAlchemyError):
            db.session.rollback()
            error = "It could not be saved. Please try again."
        if error:
            flash(f"{entry['title']}: {error}", "danger")
            return back
        added += 1
    log_audit("example_projects_added", user_id=current_user.id, details={"added": added})
    flash(f"{added} example projects added. Their models are being prepared." if added else "The example projects are already here.", "success")
    return back
