"""PowerPoint-ready GLB download and the offline presenter mode (presentation.py)."""
import io
import os
import re
import uuid
from datetime import UTC, datetime, timedelta

import trimesh
from PIL import Image

from converters.glb_optimize import glb_has_draco, optimize_glb
from converters.powerpoint_export import build_powerpoint_glb, count_triangles
from models import ConversionJob, Model3D, Paper, ProjectAttachment, User, db
from presentation import clean_talk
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


def _talk(slides, deck=None):
    return {"v": 2, "deck": deck or {}, "slides": slides}


def test_clean_talk_pages_and_unknown_things():
    cleaned = clean_talk(_talk([
        {"layout": "page", "page": 2, "model_id": "m", "scene_id": 7, "skip": True, "junk": 1},
        {"layout": "page", "page": 9}, {"layout": "page", "page": True}, {"layout": "nope"}, "x",
        {"layout": "page", "page": 1, "model_id": "gone", "scene_id": 7, "motion": "turn"},
        {"layout": "page", "page": 1, "model_id": "m", "scene_id": 8},
    ]), 4, {"m"}, {"m": {7}})
    assert cleaned["slides"] == [
        {"layout": "page", "page": 2, "skip": True, "model_id": "m", "scene_id": 7},
        {"layout": "page", "page": 1, "model_id": None, "scene_id": None},
        {"layout": "page", "page": 1, "model_id": "m", "scene_id": None},
    ]
    assert clean_talk([], 4, {"m"}) is None and clean_talk({"slides": "x"}, 4, {"m"}) is None


def test_clean_talk_made_slides():
    name, other = f"talk_5_{'a' * 32}.mp4", f"talk_6_{'a' * 32}.png"
    cleaned = clean_talk(_talk([
        {"layout": "text", "title": "T" * 500, "text": 3, "reveal": True, "media": name},
        {"layout": "text_media", "title": "", "text": "x", "media": name, "loop": True},
        {"layout": "media", "title": "", "text": "", "media": other},
        {"layout": "media", "title": "", "text": "", "media": "../../etc/passwd"},
        {"layout": "compare", "title": "", "text": "", "model_id": "m", "scene_id": 7, "motion": "turn",
         "b": {"model_id": "m", "scene_id": 8}},
        {"layout": "compare", "model_id": None},
    ], {"theme": "navy", "accent": "blue", "font": "comic", "logo": name}), 0, {"m"}, {"m": {7}}, 5)
    text, half, media, bad, compare, empty = cleaned["slides"]
    assert text == {"layout": "text", "title": "T" * 200, "text": "", "reveal": True, "model_id": None, "scene_id": None}
    assert half["media"] == name and half["loop"] is True
    assert media["media"] is None and bad["media"] is None  # another talk's file, a path
    assert compare["b"] == {"model_id": "m", "scene_id": None} and "motion" not in compare
    assert empty["b"] == {"model_id": None, "scene_id": None}
    assert cleaned["deck"] == {"theme": "navy", "accent": "blue", "logo": name}


def test_clean_talk_motion_and_clicks():
    slide = {"layout": "model", "model_id": "m", "scene_id": 7, "motion": "sweep",
             "steps": [{"scene_id": 7, "motion": "bad"}, {"scene_id": 99, "motion": "explode"}, "x"] + [{}] * 20}
    cleaned = clean_talk(_talk([slide, {**slide, "model_id": "gone"}, {**slide, "motion": [], "steps": {}}]), 0, {"m"}, {"m": {7}})
    first, gone, odd = cleaned["slides"]
    assert first["motion"] == "sweep" and first["steps"][:2] == [
        {"scene_id": 7, "motion": None}, {"scene_id": None, "motion": "explode"},
    ] and len(first["steps"]) <= 12
    assert "steps" not in gone and "motion" not in gone
    assert "steps" not in odd and "motion" not in odd


def test_clean_talk_keeps_a_model_open_over_slides():
    slides = clean_talk(_talk([
        {"layout": "page", "page": 1, "hold": True}, {"layout": "text", "hold": True, "model_id": "m"},
        {"layout": "title", "hold": True}, {"layout": "text", "hold": "yes"},
    ]), 4, {"m"})["slides"]
    assert [slide.get("hold") for slide in slides] == [True, None, None, None]


def test_clean_talk_speaker_notes_and_length():
    def clean(slides, deck):
        return clean_talk(_talk(slides, deck), None, set())

    talk = clean([{"layout": "text", "title": "A", "notes": "Say this. " * 900}, {"layout": "title", "notes": "  "}], {"minutes": 12})
    assert len(talk["slides"][0]["notes"]) == 4000
    assert "notes" not in talk["slides"][1]
    assert talk["deck"]["minutes"] == 12
    assert "minutes" not in clean([], {"minutes": 0})["deck"]
    assert "minutes" not in clean([], {"minutes": True})["deck"]


def _png(size=(40, 20)):
    out = io.BytesIO()
    Image.new("RGB", size, "red").save(out, "PNG")
    return out.getvalue()


def _new_talk(client, slug, **form):
    response = client.post(f"/projects/{slug}/talks", data=form, content_type="multipart/form-data")
    assert response.status_code == 302, response.get_data(as_text=True)
    match = re.search(r"/materials/(\d+)/present\?edit=1$", response.headers["Location"])
    return int(match.group(1)) if match else None


def test_new_talk_from_scratch_and_as_a_draft(app, client):
    from models import ModelScene

    mid, paper_id, slug = _make_model(app)
    with app.app_context():
        db.session.add(ModelScene(model_id=mid, title="Front", description="The valve", state={"v": 1}, public_id=uuid.uuid4().hex[:20]))
        db.session.get(Paper, paper_id).abstract = "First point. Second point."
        db.session.commit()
    _login(client)
    blank = _new_talk(client, slug, start="blank", title="My talk")
    draft = _new_talk(client, slug, start="draft")
    with app.app_context():
        talk = db.session.get(ProjectAttachment, blank)
        assert (talk.title, talk.file_type) == ("My talk", "talk")
        assert [s["layout"] for s in talk.model_slides["slides"]] == ["title"]
        talk = db.session.get(ProjectAttachment, draft)
        title, overview, scene = talk.model_slides["slides"]
        assert talk.title == title["title"] == "Heart"
        assert overview["text"] == "First point.\nSecond point."
        assert (scene["title"], scene["text"], scene["model_id"]) == ("Front", "The valve", mid) and scene["scene_id"]
    html = client.get(f"/p/{slug}/materials/{blank}/present").get_data(as_text=True)
    assert 'id="edit-panel"' in html and '"pdf_url": null' in html
    page = client.get(f"/projects/{slug}").get_data(as_text=True)
    assert "My talk" in page and f"/p/{slug}/materials/{blank}/present?edit=1" in page
    assert "My talk" not in client.get(f"/projects/{slug}/edit").get_data(as_text=True)


def test_new_talk_from_a_pdf_is_only_for_editors(app, client):
    _, paper_id, slug = _make_model(app)
    _login(client)
    pdf = io.BytesIO()
    Image.new("RGB", (160, 90), "white").save(pdf, "PDF")
    aid = _new_talk(client, slug, start="upload", **{"materials[]": (io.BytesIO(pdf.getvalue()), "congress.pdf")})
    assert _new_talk(client, slug, start="upload") is None  # no file chosen
    assert client.get(f"/p/{slug}/materials/{aid}/preview").status_code == 200
    assert "/preview" in client.get(f"/p/{slug}/materials/{aid}/present").get_data(as_text=True)
    client.get("/logout")
    visitor = app.test_client()
    assert "congress" not in visitor.get(f"/p/{slug}").get_data(as_text=True)
    assert visitor.get(f"/p/{slug}/materials/{aid}/preview").status_code == 404
    assert visitor.get(f"/p/{slug}/materials/{aid}/file").status_code == 404
    assert visitor.get(f"/p/{slug}/materials/{aid}").status_code == 302
    assert visitor.post(f"/projects/{slug}/talks", data={"start": "blank"}).status_code in (302, 401)
    with app.app_context():
        assert ProjectAttachment.query.filter_by(project_id=paper_id).count() == 1


def test_talk_pictures_are_checked_served_and_deleted_with_the_talk(app, client):
    _, _, slug = _make_model(app)
    _login(client)
    aid, other = _new_talk(client, slug, start="blank"), _new_talk(client, slug, start="blank")
    url = f"/p/{slug}/materials/{aid}/present/media"

    def send(data, name, mime):
        return client.post(url, data={"file": (io.BytesIO(data), name, mime)}, content_type="multipart/form-data")

    assert send(b"<svg/>", "a.svg", "image/svg+xml").status_code == 400
    assert send(b"not a picture", "a.png", "image/png").status_code == 400
    assert send(b"not a video", "a.mp4", "video/mp4").status_code == 400
    saved = send(_png((4000, 1000)), "a.png", "image/png")
    assert saved.status_code == 201
    name = saved.get_json()["name"]
    served = client.get(f"{url}/{name}")
    assert served.status_code == 200 and "private" in served.headers["Cache-Control"]
    assert Image.open(io.BytesIO(served.data)).size == (2560, 640)
    assert client.get(f"/p/{slug}/materials/{other}/present/media/{name}").status_code == 404
    assert app.test_client().get(f"{url}/{name}").status_code in (302, 401)
    policy = next(v for k, v in client.get(f"/p/{slug}/materials/{aid}/present").headers if k.lower().startswith("content-security-policy"))
    assert "media-src 'self' blob:" in policy
    path = os.path.join(app.config["PDF_FOLDER"], name)
    assert os.path.exists(path)
    assert client.post(f"/projects/{slug}/attachments/{aid}/delete").status_code == 302
    assert not os.path.exists(path)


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
        json={"page_count": 4, "slides": [{"layout": "page", "page": 2, "model_id": mid, "scene_id": scene_id}]},
    ).get_json()
    assert saved["slides"] == [{"layout": "page", "page": 2, "model_id": mid, "scene_id": scene_id}]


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
        json={"page_count": 4, "title": "Renamed", "slides": [{"layout": "page", "page": 1}, {"layout": "page", "page": 7}]},
    ).get_json()
    assert saved == {"ok": True, "v": 2, "deck": {}, "slides": [{"layout": "page", "page": 1, "model_id": None, "scene_id": None}]}
    with app.app_context():
        attachment = db.session.get(ProjectAttachment, aid)
        assert len(attachment.model_slides["slides"]) == 1 and attachment.title == "Renamed"

    reader = client.get(f"/p/{slug}/materials/{aid}").get_data(as_text=True)
    assert f"/p/{slug}/materials/{aid}/present" in reader


def test_talk_saved_before_layouts_still_opens(app, client):
    mid, paper_id, slug = _make_model(app)
    aid = _attachment(app, paper_id, [{"after": 2, "model_id": mid}, {"after": 1, "model_id": "gone"}])
    _login(client)
    html = client.get(f"/p/{slug}/materials/{aid}/present").get_data(as_text=True)
    assert re.search(r'"legacy": ?\[\{"after": ?2, ?"model_id": ?"%s"\}\]' % mid, html)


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
