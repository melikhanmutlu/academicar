import json

import trimesh

import example_projects
from models import Model3D, Paper, ProjectAttachment, User, db
from tests.conftest import register


def _login(app, client, admin):
    register(client)
    with app.app_context():
        user = User.query.one()
        user.is_admin = admin
        db.session.commit()


def _small_set(tmp_path, monkeypatch):
    trimesh.Scene(trimesh.creation.box((0.1, 0.1, 0.1))).export(str(tmp_path / "kalp.glb"))
    with open(f"{example_projects.FOLDER}/projects.json", encoding="utf-8") as handle:
        entry = json.load(handle)[2]
    (tmp_path / "projects.json").write_text(json.dumps([entry]), encoding="utf-8")
    monkeypatch.setattr(example_projects, "FOLDER", str(tmp_path))
    return entry


def test_only_admins_who_confirm_add_the_examples(app, client):
    _login(app, client, admin=False)
    assert client.post("/admin/example-projects", data={"compliance_confirm": "yes"}).status_code == 403
    with app.app_context():
        User.query.one().is_admin = True
        db.session.commit()
    client.post("/admin/example-projects")
    with app.app_context():
        assert Paper.query.count() == 0


def test_example_project_shows_its_presentation_to_visitors(app, client, tmp_path, monkeypatch):
    entry = _small_set(tmp_path, monkeypatch)
    _login(app, client, admin=True)
    client.post("/admin/example-projects", data={"compliance_confirm": "yes"})
    client.post("/admin/example-projects", data={"compliance_confirm": "yes"})  # a second press adds nothing
    with app.app_context():
        project, model, talk = Paper.query.one(), Model3D.query.one(), ProjectAttachment.query.one()
        assert model.license_type == "extended_archive" and model.anonymization_confirmed
        assert talk.model_slides["slides"][1]["model_id"] == model.id
        page, link = f"/p/{project.slug}", f"/t/{talk.id}-{talk.model_slides['share']}"
        base = f"{page}/materials/{talk.id}/present"
        slides = {key: talk.model_slides[key] for key in ("v", "deck", "slides")}
        model.processing_status = "ready"
        db.session.commit()
    assert client.post(f"{base}/slides", json=slides).get_json()["ok"]  # editing keeps it on the page
    visitor = app.test_client()
    assert link in visitor.get(page).get_data(as_text=True)
    shown = visitor.get(link)
    assert shown.status_code == 200 and json.dumps(entry["talk"]["slides"][1]["title"])[1:-1] in shown.get_data(as_text=True)
    client.post(f"{base}/share", json={"on": False})
    assert "/t/" not in visitor.get(page).get_data(as_text=True)
