"""Renaming a project renames its /p/<slug>; old slugs keep redirecting."""
import uuid

from models import Paper, PaperSlugAlias, User, db
from tests.conftest import register


def _paper(app, title="CK deneme", slug="ck-deneme", visibility="public"):
    with app.app_context():
        user = User.query.filter_by(email="user@example.com").one()
        paper = Paper(title=title, slug=slug, user_id=user.id, visibility=visibility,
                      is_public=visibility == "public",
                      share_token=uuid.uuid4().hex if visibility == "unlisted" else None)
        db.session.add(paper)
        db.session.commit()
        return paper.id


def _rename(client, slug, title, visibility="public"):
    return client.post(f"/projects/{slug}/edit", data={
        "project_type": "research_project", "workflow_stage": "in_progress",
        "title": title, "visibility": visibility,
    })


def _slug(app, paper_id):
    with app.app_context():
        return db.session.get(Paper, paper_id).slug


def test_rename_updates_slug_and_old_links_redirect(client, app):
    register(client)
    paper_id = _paper(app)
    assert _rename(client, "ck-deneme", "Flexible Leaflet Model").status_code in (302, 303)
    assert _slug(app, paper_id) == "flexible-leaflet-model"

    resp = client.get("/p/ck-deneme?utm=qr")
    assert resp.status_code == 301
    assert resp.headers["Location"].endswith("/p/flexible-leaflet-model?utm=qr")
    assert client.get("/projects/ck-deneme").headers["Location"].endswith("/projects/flexible-leaflet-model")
    client.post("/auth/logout")
    assert client.get("/p/ck-deneme").status_code == 301
    assert client.get("/p/ck-deneme", follow_redirects=True).status_code == 200


def test_old_slug_is_never_given_to_another_project(client, app):
    register(client)
    paper_id = _paper(app)
    _rename(client, "ck-deneme", "Flexible Leaflet Model")
    other_id = _paper(app, title="Other", slug="other")
    _rename(client, "other", "CK deneme")
    assert _slug(app, other_id) == "ck-deneme-2"
    assert client.get("/p/ck-deneme").headers["Location"].endswith("/p/flexible-leaflet-model")
    # Renaming back reclaims the old slug for the same project.
    _rename(client, "flexible-leaflet-model", "CK deneme")
    assert _slug(app, paper_id) == "ck-deneme"
    assert client.get("/p/flexible-leaflet-model").headers["Location"].endswith("/p/ck-deneme")
    with app.app_context():
        assert db.session.get(PaperSlugAlias, "ck-deneme") is None


def test_unchanged_title_keeps_slug(client, app):
    register(client)
    paper_id = _paper(app, title="Spine atlas", slug="spine-atlas-3")
    _rename(client, "spine-atlas-3", "Spine atlas")
    assert _slug(app, paper_id) == "spine-atlas-3"


def test_private_project_rename_is_not_revealed_by_old_link(client, app):
    register(client)
    _paper(app, visibility="private")
    _rename(client, "ck-deneme", "Secret Name", visibility="private")
    client.post("/auth/logout")
    resp = client.get("/p/ck-deneme")
    assert resp.status_code == 403
    assert "secret-name" not in (resp.headers.get("Location") or "")


def test_management_link_sends_visitors_to_public_page(client, app):
    register(client)
    _paper(app)
    client.post("/auth/logout")
    assert client.get("/projects/ck-deneme").headers["Location"].endswith("/p/ck-deneme")
