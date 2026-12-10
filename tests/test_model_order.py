"""Editors save a project's model order; the public page lists models in it."""
import os
import uuid
from datetime import UTC, datetime, timedelta

from models import Model3D, Paper, ProjectCollaborator, User, db
from tests.conftest import create_user, login

OWNER = "owner@example.com"


def _setup(app, names=("Alpha", "Bravo", "Charlie")):
    with app.app_context():
        owner = create_user(email=OWNER, username="owner")
        create_user(email="stranger@example.com", username="stranger")
        paper = Paper(title="Order test", slug=f"order-{uuid.uuid4().hex[:8]}", user_id=owner.id,
                      visibility="public", is_public=True)
        db.session.add(paper)
        db.session.flush()
        start = datetime.now(UTC) - timedelta(days=1)
        ids = []
        for i, name in enumerate(names):
            model = Model3D(id=str(uuid.uuid4()), paper_id=paper.id, user_id=owner.id, display_name=name,
                            glb_path="converted/x/model.glb", license_type="academic", processing_status="ready",
                            created_at=start + timedelta(minutes=i))
            folder = os.path.join(app.config["CONVERTED_FOLDER"], model.id)
            os.makedirs(folder, exist_ok=True)
            with open(os.path.join(folder, "model.glb"), "wb") as fh:
                fh.write(b"glTF")
            db.session.add(model)
            ids.append(model.id)
        db.session.commit()
        return paper.slug, ids


def _names_in_order(html, names):
    return sorted(names, key=lambda n: html.index(f'title="{n}"'))


def test_owner_saves_order_and_public_page_follows_it(app, client):
    slug, ids = _setup(app)
    login(client, email=OWNER)
    new_order = [ids[2], ids[0], ids[1]]
    response = client.post(f"/projects/{slug}/models/order", json={"order": new_order})
    assert response.status_code == 200 and response.get_json()["ok"] is True

    with app.app_context():
        paper = Paper.query.filter_by(slug=slug).one()
        assert [m.id for m in paper.models] == new_order

    public = client.get(f"/p/{slug}").get_data(as_text=True)
    assert _names_in_order(public, ["Alpha", "Bravo", "Charlie"]) == ["Charlie", "Alpha", "Bravo"]
    assert "data-public-sort" in public
    manage = client.get(f"/projects/{slug}").get_data(as_text=True)
    assert _names_in_order(manage, ["Alpha", "Bravo", "Charlie"]) == ["Charlie", "Alpha", "Bravo"]
    assert "data-reorder-start" in manage
    assert "Uploaded" in manage


def test_models_added_after_saving_go_last(app, client):
    slug, ids = _setup(app)
    login(client, email=OWNER)
    client.post(f"/projects/{slug}/models/order", json={"order": [ids[1], ids[0], ids[2]]})
    with app.app_context():
        paper = Paper.query.filter_by(slug=slug).one()
        late = Model3D(id=str(uuid.uuid4()), paper_id=paper.id, user_id=paper.user_id, display_name="Delta",
                       glb_path="converted/x/model.glb", license_type="academic", processing_status="ready",
                       created_at=datetime.now(UTC) - timedelta(days=3))
        db.session.add(late)
        db.session.commit()
        db.session.expire_all()
        assert [m.display_name for m in Paper.query.filter_by(slug=slug).one().models] == [
            "Bravo", "Alpha", "Charlie", "Delta"
        ]


def test_partial_list_keeps_the_rest_after_it(app, client):
    slug, ids = _setup(app)
    login(client, email=OWNER)
    assert client.post(f"/projects/{slug}/models/order", json={"order": [ids[2]]}).status_code == 200
    with app.app_context():
        names = [m.display_name for m in Paper.query.filter_by(slug=slug).one().models]
    assert names == ["Charlie", "Alpha", "Bravo"]


def test_editor_can_reorder(app, client):
    slug, ids = _setup(app)
    with app.app_context():
        editor = create_user(email="editor@example.com", username="editor")
        paper = Paper.query.filter_by(slug=slug).one()
        db.session.add(ProjectCollaborator(paper_id=paper.id, user_id=editor.id, email=editor.email))
        db.session.commit()
    login(client, email="editor@example.com")
    response = client.post(f"/projects/{slug}/models/order", json={"order": list(reversed(ids))})
    assert response.status_code == 200


def test_non_editors_cannot_reorder(app, client):
    slug, ids = _setup(app)
    response = client.post(f"/projects/{slug}/models/order", json={"order": ids})
    assert response.status_code in (302, 401)
    login(client, email="stranger@example.com")
    assert client.post(f"/projects/{slug}/models/order", json={"order": ids}).status_code == 403
    with app.app_context():
        assert all(m.sort_index is None for m in Model3D.query.all())


def test_rejects_foreign_duplicate_or_malformed_ids(app, client):
    slug, ids = _setup(app)
    _, other_ids = _setup_other(app)
    login(client, email=OWNER)
    url = f"/projects/{slug}/models/order"
    assert client.post(url, json={"order": [ids[0], other_ids[0]]}).status_code == 400
    assert client.post(url, json={"order": [ids[0], ids[0]]}).status_code == 400
    assert client.post(url, json={"order": "nope"}).status_code == 400
    assert client.post(url, data="x").status_code == 400


def _setup_other(app):
    with app.app_context():
        owner = User.query.filter_by(email=OWNER).one()
        paper = Paper(title="Other", slug=f"other-{uuid.uuid4().hex[:8]}", user_id=owner.id)
        db.session.add(paper)
        db.session.flush()
        model = Model3D(id=str(uuid.uuid4()), paper_id=paper.id, user_id=owner.id, display_name="Elsewhere",
                        glb_path="converted/x/model.glb", license_type="academic", processing_status="ready")
        db.session.add(model)
        db.session.commit()
        return paper.slug, [model.id]
