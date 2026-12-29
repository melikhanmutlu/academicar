"""PowerPoint-ready GLB download and the offline presenter mode (presentation.py)."""
import os
import re
import uuid
from datetime import UTC, datetime, timedelta

import trimesh

from converters.glb_optimize import glb_has_draco, optimize_glb
from converters.powerpoint_export import build_powerpoint_glb, count_triangles
from models import ConversionJob, Model3D, Paper, ProjectAttachment, User, db
from presentation import clean_model_slides
from tests.conftest import create_user, login

PASSWORD = "password123"


def _layered_glb(path, subdivisions=4):
    scene = trimesh.Scene()
    for i, name in enumerate(["bone", "skin"]):
        mesh = trimesh.creation.icosphere(subdivisions=subdivisions, radius=1 + i)
        mesh.visual = trimesh.visual.TextureVisuals(
            material=trimesh.visual.material.PBRMaterial(name=name, baseColorFactor=[200, 100, 50, 255])
        )
        scene.add_geometry(mesh, node_name=name, geom_name=name)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    scene.export(path)
    return path


def _make_model(app, *, email="owner@example.com", hidden_layer=False, with_glb=True, expires=None):
    with app.app_context():
        user = User.query.filter_by(email=email).first() or create_user(email=email, username="Owner")
        paper = Paper(title="Heart", slug=f"p-{uuid.uuid4().hex[:6]}", user_id=user.id, is_public=True, visibility="public")
        db.session.add(paper)
        db.session.flush()
        model_id = str(uuid.uuid4())
        glb = os.path.join(app.config["CONVERTED_FOLDER"], model_id, "model.glb")
        if with_glb:
            _layered_glb(glb)
            optimize_glb(glb, keep_layers=True)
        layers = [
            {"name": "Bone", "materials": ["bone"], "color": "#eeeeee"},
            {"name": "Skin", "materials": ["skin"], "color": "#aa0000", **({"visible": False} if hidden_layer else {})},
        ]
        model = Model3D(
            id=model_id, paper_id=paper.id, user_id=user.id, glb_path=glb,
            processing_status="ready", license_type="academic", source_format="glb", file_size=10,
            original_filename="heart.glb", display_name="Heart", public_id=uuid.uuid4().hex[:20],
            access_starts_at=datetime.now(UTC),
            access_expires_at=expires or datetime.now(UTC) + timedelta(days=365),
            layer_info={"layers": layers, "notes": []},
        )
        db.session.add(model)
        db.session.commit()
        return model_id, paper.id, paper.slug


def _login(client, email="owner@example.com"):
    login(client, email=email, password=PASSWORD)


# --- converter ------------------------------------------------------------

def test_powerpoint_glb_is_draco_free_applies_default_view_and_simplifies(tmp_path):
    src = _layered_glb(str(tmp_path / "model.glb"), subdivisions=5)
    assert optimize_glb(src, keep_layers=True) and glb_has_draco(src)
    out = str(tmp_path / "powerpoint.glb")

    assert build_powerpoint_glb(src, out, {"skin"}, {}, max_triangles=5000)
    assert not glb_has_draco(out)
    assert 0 < count_triangles(out) <= 5000
    from pygltflib import GLTF2

    assert [m.name for m in GLTF2.load(out).materials] == ["bone"]


def test_powerpoint_glb_keeps_full_detail_under_the_limit(tmp_path):
    src = _layered_glb(str(tmp_path / "model.glb"))
    out = str(tmp_path / "powerpoint.glb")
    assert build_powerpoint_glb(src, out, max_triangles=10**6)
    assert count_triangles(out) == count_triangles(src)


def test_powerpoint_glb_missing_source_returns_false(tmp_path):
    assert build_powerpoint_glb(str(tmp_path / "nope.glb"), str(tmp_path / "out.glb")) is False


# --- PowerPoint download flow ---------------------------------------------

def test_prepare_builds_and_downloads(app, client):
    mid, _, _ = _make_model(app, hidden_layer=True)
    _login(client)
    assert client.get(f"/models/{mid}/powerpoint").get_json()["status"] == "missing"

    state = client.post(f"/models/{mid}/powerpoint").get_json()  # tests run jobs inline
    assert state["status"] == "ready"
    response = client.get(state["download_url"])
    assert response.status_code == 200
    assert "Heart (PowerPoint).glb" in response.headers["Content-Disposition"]
    assert response.data[:4] == b"glTF"
    with app.app_context():
        job = ConversionJob.query.filter_by(model_id=mid, job_type="powerpoint_glb").one()
        assert job.status == "completed"


def test_file_goes_stale_when_the_default_view_changes(app, client):
    mid, _, _ = _make_model(app)
    _login(client)
    assert client.post(f"/models/{mid}/powerpoint").get_json()["status"] == "ready"
    with app.app_context():
        model = db.session.get(Model3D, mid)
        info = dict(model.layer_info)
        info["layers"] = [dict(info["layers"][0]), {**info["layers"][1], "visible": False}]
        model.layer_info = info
        db.session.commit()
    assert client.get(f"/models/{mid}/powerpoint").get_json()["status"] == "missing"
    assert client.get(f"/models/{mid}/powerpoint.glb").status_code == 404


def test_failed_build_is_reported_and_can_be_retried(app, client):
    mid, _, _ = _make_model(app, with_glb=False)
    _login(client)
    state = client.post(f"/models/{mid}/powerpoint").get_json()
    assert state["status"] == "failed"
    with app.app_context():
        assert db.session.get(Model3D, mid).processing_status == "ready"  # optional job: model untouched
    client.post(f"/models/{mid}/powerpoint")
    with app.app_context():
        assert ConversionJob.query.filter_by(model_id=mid, job_type="powerpoint_glb").count() == 2


def test_powerpoint_needs_an_editor_and_an_active_model(app, client):
    mid, _, _ = _make_model(app)
    assert client.post(f"/models/{mid}/powerpoint").status_code in (302, 401)
    with app.app_context():
        create_user(email="stranger@example.com", username="Stranger")
    _login(client, "stranger@example.com")
    assert client.post(f"/models/{mid}/powerpoint").status_code == 403

    expired, _, _ = _make_model(app, email="owner@example.com", expires=datetime.now(UTC) - timedelta(days=1))
    client.post("/auth/logout")
    _login(client)
    assert client.post(f"/models/{expired}/powerpoint").status_code == 409


def test_project_page_shows_the_powerpoint_button(app, client):
    mid, _, slug = _make_model(app)
    _login(client)
    html = client.get(f"/projects/{slug}").get_data(as_text=True)
    assert f"/models/{mid}/powerpoint" in html


# --- presenter mode -------------------------------------------------------

def _attachment(app, paper_id, slides=None):
    with app.app_context():
        attachment = ProjectAttachment(
            project_id=paper_id, original_filename="talk.pptx", file_type="pptx",
            source_path="talk.pptx", preview_pdf_path="talk.pdf", preview_status="ready", model_slides=slides,
        )
        db.session.add(attachment)
        db.session.commit()
        return attachment.id


def test_clean_model_slides():
    ids = {"a", "b"}
    raw = [
        {"after": 3, "model_id": "b"}, {"after": 0, "model_id": "a"}, {"after": 9, "model_id": "a"},
        {"after": 1, "model_id": "zzz"}, {"after": True, "model_id": "a"}, {"after": -1, "model_id": "a"}, "junk",
    ]
    assert clean_model_slides(raw, 5, ids) == [{"after": 0, "model_id": "a"}, {"after": 3, "model_id": "b"}]
    assert clean_model_slides(raw, None, ids)[-1] == {"after": 9, "model_id": "a"}
    assert clean_model_slides("nope", 5, ids) == []


def test_clean_model_slides_keeps_one_viewer_per_page():
    ids = {"a", "b"}
    raw = [
        {"page": 2, "model_id": "a", "scene_id": 7}, {"page": 2, "model_id": "b"},  # second for page 2: dropped
        {"page": 1, "model_id": "b", "scene_id": 7},  # scene 7 is not b's: kept without it
        {"page": 9, "model_id": "a"}, {"page": 0, "model_id": "a"}, {"page": True, "model_id": "a"},
        {"page": 3, "model_id": "zzz"}, {"after": 1, "model_id": "a"},
    ]
    assert clean_model_slides(raw, 5, ids, {"a": {7}, "b": set()}) == [
        {"after": 1, "model_id": "a"},
        {"page": 1, "model_id": "b", "scene_id": None},
        {"page": 2, "model_id": "a", "scene_id": 7},
    ]


def test_clean_model_slides_text_slides():
    raw = [
        {"after": 2, "model_id": "a"},
        {"after": 0, "title": "Welcome", "text": "One\nTwo"},
        {"after": 2, "title": "", "text": "With 3D", "model_id": "a", "scene_id": 7, "junk": 1},
        {"after": 1, "title": "Model is gone", "text": "", "model_id": "zzz", "scene_id": 7},
        {"after": 9, "title": "Past the end"}, {"after": 1, "title": 5}, {"after": 1, "title": "x", "text": []},
        {"after": 3, "title": "t" * 500, "text": "b" * 5000}, {"after": 1, "model_id": ["a"]},
    ]
    cleaned = clean_model_slides(raw, 5, {"a"}, {"a": {7}})
    assert cleaned[:4] == [
        {"after": 0, "title": "Welcome", "text": "One\nTwo", "model_id": None, "scene_id": None},
        {"after": 1, "title": "Model is gone", "text": "", "model_id": None, "scene_id": None},
        {"after": 2, "model_id": "a"},
        {"after": 2, "title": "", "text": "With 3D", "model_id": "a", "scene_id": 7},
    ]
    assert len(cleaned) == 5 and (len(cleaned[4]["title"]), len(cleaned[4]["text"])) == (200, 2000)
    assert clean_model_slides(cleaned, 5, {"a"}, {"a": {7}}) == cleaned
    assert len(clean_model_slides([{"after": 0, "title": "x"}] * 500, 5, set())) == 100


def test_clean_model_slides_motion_clicks_and_deck():
    slides = clean_model_slides(
        [
            {"deck": {"transition": "push", "speed": "warp", "x": 1}},
            {"page": 1, "model_id": "a", "scene_id": 7, "motion": "turn",
             "steps": [{"scene_id": 8, "motion": "sweep"}, {"scene_id": 99, "motion": ["x"]}, "junk"]},
            {"after": 0, "title": "T", "text": "one\ntwo", "reveal": True, "model_id": None, "motion": "turn", "steps": [{"scene_id": 7}]},
            {"page": 2, "model_id": "a", "scene_id": None, "motion": "spin", "steps": [], "reveal": True},
        ],
        3, {"a"}, {"a": {7, 8}},
    )
    assert slides == [
        {"after": 0, "title": "T", "text": "one\ntwo", "model_id": None, "scene_id": None, "reveal": True},
        {"page": 1, "model_id": "a", "scene_id": 7, "motion": "turn",
         "steps": [{"scene_id": 8, "motion": "sweep"}, {"scene_id": None, "motion": None}]},
        {"page": 2, "model_id": "a", "scene_id": None},
        {"deck": {"transition": "push"}},
    ]
    many = [{"page": 1, "model_id": "a", "steps": [{"scene_id": 7}] * 40}]
    assert len(clean_model_slides(many, 1, {"a"}, {"a": {7}})[0]["steps"]) == 12


def test_presenter_saves_the_viewer_beside_a_page(app, client):
    from models import ModelScene

    mid, paper_id, slug = _make_model(app)
    aid = _attachment(app, paper_id)
    with app.app_context():
        scene = ModelScene(model_id=mid, title="Front", state={"v": 1}, public_id=uuid.uuid4().hex[:20])
        db.session.add(scene)
        db.session.commit()
        scene_id = scene.id
    _login(client)

    html = client.get(f"/p/{slug}/materials/{aid}/present").get_data(as_text=True)
    assert f"/present/viewer/{mid}?embed=1" in html and "presenter=1" in html
    assert '"title": "Front"' in html or '"title":"Front"' in html

    saved = client.post(
        f"/p/{slug}/materials/{aid}/present/slides",
        json={"page_count": 4, "slides": [{"page": 2, "model_id": mid, "scene_id": scene_id}]},
    ).get_json()
    assert saved["slides"] == [{"page": 2, "model_id": mid, "scene_id": scene_id}]


def test_presenter_viewer_embed_uses_the_full_layout_for_editors(app, client):
    mid, _, _ = _make_model(app)
    # A visitor's ?presenter=1 changes nothing: the compact embed.
    visitor = client.get(f"/view/{mid}?embed=1&presenter=1")
    assert visitor.status_code == 200
    assert "data-embed', '1'" in visitor.get_data(as_text=True)
    _login(client)
    editor = client.get(f"/view/{mid}?embed=1&presenter=1")
    assert editor.status_code == 200
    assert "X-Frame-Options" not in editor.headers
    assert "data-embed', '1'" not in editor.get_data(as_text=True)


def test_motion_engine_is_only_in_the_presenter_viewer(app, client):
    model_id, _, _ = _make_model(app)
    _login(client)
    assert "window.viewerMotion = {" in client.get(f"/view/{model_id}?embed=1&presenter=1").get_data(as_text=True)
    assert "window.viewerMotion = {" not in client.get(f"/view/{model_id}").get_data(as_text=True)


def test_presenter_viewer_is_served_under_the_presenter_page(app, client):
    mid, paper_id, slug = _make_model(app)
    other, _, _ = _make_model(app)  # another project's model
    aid = _attachment(app, paper_id)
    url = f"/p/{slug}/materials/{aid}/present/viewer/{mid}?embed=1&presenter=1"
    assert client.get(url).status_code in (302, 401)
    _login(client)
    response = client.get(url)
    assert response.status_code == 200
    assert response.headers["X-Frame-Options"] == "SAMEORIGIN"
    assert "frame-ancestors 'self'" in response.headers.get("Content-Security-Policy", "frame-ancestors 'self'")
    html = response.get_data(as_text=True)
    assert f"/files/{mid}/model.glb" in html and "Publish your own 3D model" not in html
    assert client.get(f"/p/{slug}/materials/{aid}/present/viewer/{other}?embed=1&presenter=1").status_code == 404
    page = client.get(f"/p/{slug}/materials/{aid}/present").get_data(as_text=True)
    assert f"/p/{slug}/materials/{aid}/present/viewer/{mid}" in page


def test_presenter_can_save_its_fonts_with_the_talk(app, client):
    mid, paper_id, slug = _make_model(app)
    aid = _attachment(app, paper_id)
    _login(client)
    response = client.get(f"/p/{slug}/materials/{aid}/present")
    html = response.get_data(as_text=True)
    assert 'id="package-btn"' in html and "present-package.js" in html
    policy = next(v for k, v in response.headers if k.lower().startswith("content-security-policy"))
    connect = next(part for part in policy.split(";") if part.strip().startswith("connect-src"))
    assert "https://fonts.googleapis.com" in connect and "https://fonts.gstatic.com" in connect
    # One stylesheet for the presenter and its viewer: saved once.
    viewer = client.get(f"/view/{mid}?embed=1").get_data(as_text=True)
    fonts = re.search(r'href="(https://fonts.googleapis.com/css2[^"]+)"', html).group(1)
    assert fonts.replace("&amp;", "&") in viewer.replace("&amp;", "&")


def test_presenter_page_and_saving_slides(app, client):
    mid, paper_id, slug = _make_model(app)
    aid = _attachment(app, paper_id)
    _login(client)

    html = client.get(f"/p/{slug}/materials/{aid}/present").get_data(as_text=True)
    assert f"/p/{slug}/materials/{aid}/preview" in html
    assert f"/files/{mid}/model.glb" in html
    assert "present-sw.js" in html

    saved = client.post(
        f"/p/{slug}/materials/{aid}/present/slides",
        json={"page_count": 4, "slides": [{"after": 2, "model_id": mid}, {"after": 7, "model_id": mid}]},
    ).get_json()
    assert saved == {"ok": True, "slides": [{"after": 2, "model_id": mid}]}
    with app.app_context():
        assert db.session.get(ProjectAttachment, aid).model_slides == [{"after": 2, "model_id": mid}]

    reader = client.get(f"/p/{slug}/materials/{aid}").get_data(as_text=True)
    assert f"/p/{slug}/materials/{aid}/present" in reader


def test_presenter_is_for_project_editors_only(app, client):
    _, paper_id, slug = _make_model(app)
    aid = _attachment(app, paper_id)
    assert client.get(f"/p/{slug}/materials/{aid}/present").status_code in (302, 401)
    with app.app_context():
        create_user(email="stranger@example.com", username="Stranger")
    _login(client, "stranger@example.com")
    assert client.get(f"/p/{slug}/materials/{aid}/present").status_code == 403
    assert client.post(f"/p/{slug}/materials/{aid}/present/slides", json={"slides": []}).status_code == 403
    reader = client.get(f"/p/{slug}/materials/{aid}").get_data(as_text=True)
    assert "/present\"" not in reader


def test_service_worker_is_served_from_the_root(client):
    response = client.get("/present-sw.js")
    assert response.status_code == 200
    assert "javascript" in response.headers["Content-Type"]
    # Otherwise the worker's fetch of the viewer's font stylesheet is refused.
    assert "connect-src 'self' https:" in response.headers["Content-Security-Policy"]
