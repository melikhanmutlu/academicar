"""PowerPoint-ready GLB download and the offline presenter mode (presentation.py)."""
import io
import os
import re
import uuid
from datetime import UTC, datetime, timedelta
from pathlib import Path

import trimesh
from PIL import Image
from pypdf import PdfReader, PdfWriter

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
    match = re.search(r"/materials/(\d+)/present\?edit=1(?:&design=1)?$", response.headers["Location"])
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
    other, _, _ = _make_model(app, email="someone@example.com")  # another person's model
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


def test_outlines_start_with_the_projects_models_and_notes(app, client):
    mid, paper_id, slug = _make_model(app)
    _login(client)
    for kind, title in (("case", "Patient"), ("thesis", "Aim"), ("lecture", "Learning goals"),
                        ("research", "Research question"), ("engineering", "Requirements"), ("architecture", "Concept")):
        client.post(f"/projects/{slug}/talks", data={"start": kind})
        with app.app_context():
            talk = ProjectAttachment.query.filter_by(project_id=paper_id).order_by(ProjectAttachment.id.desc()).first()
            slides = talk.model_slides["slides"]
        slide = next(s for s in slides if s["title"] == title)
        assert slide["notes"] and not slide["text"]
        assert any(s.get("model_id") == mid for s in slides)
        assert next(s for s in slides if s["layout"] == "qr")["target"] == mid


def test_ready_designs_are_the_ones_the_page_can_draw(app, client):
    import presentation

    source = (Path(app.root_path) / "static/js/presenter-designs.js").read_text(encoding="utf-8")
    body = source[source.index("const DESIGN = {"):source.index("export const designs")]
    assert tuple(re.findall(r"^  (\w+): \{$", body, re.M)) == presentation.DESIGNS
    fields = set(re.findall(r"field: '(\w+)'", body))
    page = (Path(app.root_path) / "templates/presenter.html").read_text(encoding="utf-8")
    assert fields and all(f"('{field}', '" in page for field in fields)

    def clean(slides, deck):
        return presentation.clean_talk(_talk(slides, deck), None, set())

    assert clean([], {"design": "clinic", "accent": "blue"})["deck"] == {"design": "clinic", "accent": "blue"}
    assert clean([], {"design": "<b>"})["deck"] == {}
    slide = clean([{"layout": "section", "title": "Results", "items": [
        {"type": "text", "text": "A", "x": 1, "y": 1, "w": 20, "font": "heading", "color": "second"}]}], {})["slides"][0]
    assert slide["layout"] == "section" and slide["title"] == "Results"
    assert (slide["items"][0]["font"], slide["items"][0]["color"]) == ("heading", "second")

    # A new presentation opens with the choice of a design; a file keeps its own look.
    _, _, slug = _make_model(app)
    _login(client)
    assert client.post(f"/projects/{slug}/talks", data={"start": "research"}).headers["Location"].endswith("edit=1&design=1")


def test_a_talk_open_for_hours_gets_a_fresh_token(app, client):
    _, _, slug = _make_model(app)
    _login(client)
    base = f"/p/{slug}/materials/{_new_talk(client, slug, start='blank')}/present"
    body = {"deck": {}, "slides": [{"layout": "text", "title": "Late"}]}
    app.config["WTF_CSRF_ENABLED"] = True
    try:
        # What presenter.js post() goes by: this code, then this address.
        refused = client.post(f"{base}/slides", json=body, headers={"X-CSRFToken": "old"})
        assert (refused.status_code, refused.get_json()["code"]) == (400, "csrf_expired")
        answer = client.get(f"{base}/token")
        assert answer.headers["Cache-Control"] == "no-store"
        token = answer.get_json()["csrf"]
        assert client.post(f"{base}/slides", json=body, headers={"X-CSRFToken": token}).status_code == 200
        assert "csrf" not in (app.test_client().get(f"{base}/token").get_json(silent=True) or {})
    finally:
        app.config["WTF_CSRF_ENABLED"] = False
    # Nothing in presenter mode sends the page's own token past post().
    scripts = [path.read_text(encoding="utf-8") for path in (Path(app.root_path) / "static/js").glob("presenter*.js")]
    assert sum(script.count("X-CSRFToken") for script in scripts) == 1


def test_copied_talk_has_its_own_files_and_no_link(app, client):
    _, paper_id, slug = _make_model(app)
    _login(client)
    aid = _new_talk(client, slug, start="blank")
    base = f"/p/{slug}/materials/{aid}/present"
    name = client.post(f"{base}/media", data={"file": (io.BytesIO(_png()), "a.png", "image/png")}).get_json()["name"]
    client.post(f"{base}/slides", json={"slides": [{"layout": "media", "media": name}], "page_count": 0})
    assert client.post(f"{base}/share", json={"on": True}).get_json()["url"]
    assert client.post(f"/projects/{slug}/talks/{aid}/copy").status_code == 302
    with app.app_context():
        copy = ProjectAttachment.query.filter_by(project_id=paper_id).order_by(ProjectAttachment.id.desc()).first()
        assert copy.id != aid and copy.title.endswith("(copy)") and "share" not in copy.model_slides
        media = copy.model_slides["slides"][0]["media"]
        assert media.startswith(f"talk_{copy.id}_")
        assert os.path.exists(os.path.join(app.config["PDF_FOLDER"], media))


def test_talk_can_use_models_of_the_persons_other_projects_only(app, client):
    mid, paper_id, slug = _make_model(app)
    other, _, _ = _make_model(app)
    stranger, _, _ = _make_model(app, email="stranger@example.com")
    aid = _attachment(app, paper_id)
    _login(client)
    base = f"/p/{slug}/materials/{aid}/present"
    listed = client.get(f"{base}/models").get_json()["projects"]
    assert [m["id"] for p in listed for m in p["models"]] == [other]
    saved = client.post(f"{base}/slides", json={"page_count": 4, "slides": [
        {"layout": "page", "page": n + 1, "model_id": m} for n, m in enumerate((mid, other, stranger))]}).get_json()
    assert [s["model_id"] for s in saved["slides"]] == [mid, other, None]
    assert client.get(f"{base}/viewer/{other}?embed=1&presenter=1").status_code == 200
    assert client.get(f"{base}/viewer/{stranger}?embed=1&presenter=1").status_code == 404
    # A model that cannot be shown for now keeps its place in the talk.
    with app.app_context():
        db.session.get(Model3D, other).access_expires_at = datetime.now(UTC) - timedelta(days=1)
        db.session.commit()
    again = client.post(f"{base}/slides", json={"page_count": 4, "slides": saved["slides"]}).get_json()
    assert again["slides"][1]["model_id"] == other


def test_slide_keeps_its_own_view(app, client):
    mid, paper_id, slug = _make_model(app)
    aid = _attachment(app, paper_id)
    _login(client)
    view = {"camera": {"orbit": "10deg 70deg 2m"}, "junk": 1}
    slide = client.post(f"/p/{slug}/materials/{aid}/present/slides", json={"page_count": 4, "slides": [
        {"layout": "page", "page": 1, "model_id": mid, "view": view, "steps": [{"view": view}]}]}).get_json()["slides"][0]
    assert slide["view"] == slide["steps"][0]["view"] and slide["scene_id"] is None
    assert slide["view"]["camera"] == {"orbit": "10deg 70deg 2m"} and "junk" not in slide["view"]


def _pdf_with_text(path, words):
    from pypdf import PdfWriter
    from pypdf.generic import DecodedStreamObject, DictionaryObject, NameObject

    writer = PdfWriter()
    for word in words:
        page = writer.add_blank_page(width=400, height=225)
        stream = DecodedStreamObject()
        stream.set_data(f"BT /F1 20 Tf 20 100 Td ({word}) Tj ET".encode())
        page[NameObject("/Contents")] = writer._add_object(stream)
        font = DictionaryObject({NameObject("/Type"): NameObject("/Font"), NameObject("/Subtype"): NameObject("/Type1"),
                                 NameObject("/BaseFont"): NameObject("/Helvetica")})
        page[NameObject("/Resources")] = DictionaryObject({NameObject("/Font"): DictionaryObject({NameObject("/F1"): font})})
    writer.write(path)


def test_viewer_link_is_the_owners_choice_and_hides_what_is_private(app, client):
    mid, paper_id, slug = _make_model(app)
    aid = _attachment(app, paper_id)
    with app.app_context():
        attachment = db.session.get(ProjectAttachment, aid)
        _pdf_with_text(os.path.join(app.config["PDF_FOLDER"], attachment.preview_pdf_path), ["Shown", "Secretpage"])
        db.session.get(Paper, paper_id).visibility = "public"
        db.session.commit()
    _login(client)
    base = f"/p/{slug}/materials/{aid}/present"
    visitor = app.test_client()
    slides = [
        {"layout": "page", "page": 1, "model_id": mid, "notes": "Whisper"}, {"layout": "page", "page": 2, "skip": True},
        {"layout": "text", "title": "Hiddentitle", "skip": True}, {"layout": "qr", "title": "Scan", "target": "talk"},
    ]
    client.post(f"{base}/slides", json={"page_count": 2, "slides": slides})
    assert "/t/" not in client.get(base).get_data(as_text=True).split('"links"')[1][:300]
    link = client.post(f"{base}/share", json={"on": True}).get_json()["url"]
    path = "/t/" + link.split("/t/")[1]
    client.post(f"{base}/slides", json={"page_count": 2, "slides": slides})  # saving keeps the link

    page = visitor.get(path)
    html = page.get_data(as_text=True)
    assert page.status_code == 200 and "noindex" in page.headers["X-Robots-Tag"]
    assert "Scan" in html and mid in html
    for private in ("Whisper", "Hiddentitle", 'id="edit-btn"', 'id="share-dialog"', "csrf_token", f"/materials/{aid}"):
        assert private not in html
    from pypdf import PdfReader, PdfWriter

    raw = visitor.get(f"{path}/slides.pdf").data
    text = [p.extract_text() for p in PdfReader(io.BytesIO(raw)).pages]
    assert text == ["Shown", ""] and b"Secretpage" not in raw
    viewer = visitor.get(f"{path}/viewer/{mid}?embed=1&presenter=1")
    assert viewer.status_code == 200 and viewer.headers["X-Frame-Options"] == "SAMEORIGIN"
    assert "window.viewerMotion = {" in viewer.get_data(as_text=True)
    assert visitor.get(f"{path}/media/qr-talk.png").mimetype == "image/png"
    assert visitor.get(f"{path}/media/talk_{aid}_{'a' * 32}.png").status_code == 404

    for wrong in (path + "x", path[:-1], f"/t/{aid}", f"/t/{aid}-", "/t/abc-def"):
        assert visitor.get(wrong).status_code == 404
    with app.app_context():
        db.session.get(Paper, paper_id).visibility = "private"
        db.session.commit()
    assert mid not in visitor.get(path).get_data(as_text=True)
    assert visitor.get(f"{path}/viewer/{mid}?embed=1&presenter=1").status_code == 404
    client.post(f"{base}/share", json={"on": False})
    assert visitor.get(path).status_code == 404


def test_viewer_link_is_not_for_other_editors(app, client):
    from models import ProjectCollaborator, User

    _, paper_id, slug = _make_model(app)
    _make_model(app, email="editor@example.com")
    aid = _attachment(app, paper_id)
    with app.app_context():
        editor = User.query.filter_by(email="editor@example.com").one()
        db.session.add(ProjectCollaborator(paper_id=paper_id, user_id=editor.id, email=editor.email))
        db.session.commit()
    _login(client, "editor@example.com")
    assert client.get(f"/p/{slug}/materials/{aid}/present").status_code == 200
    assert client.post(f"/p/{slug}/materials/{aid}/present/share", json={"on": True}).status_code == 403


def test_dashboard_lists_talks(app, client):
    _, _, slug = _make_model(app)
    _login(client)
    _new_talk(client, slug, start="blank", title="Congress 2027")
    html = client.get("/dashboard").get_data(as_text=True)
    assert "data-dashboard-talks" in html and "Congress 2027" in html


def test_elements_placed_on_a_slide_are_kept_and_cleaned(app, client):
    from presentation import clean_talk

    png, other = f"talk_1_{'a' * 32}.png", f"talk_2_{'b' * 32}.png"
    box = {"x": 10.123456, "y": 20, "w": 30, "h": 40}
    items = [
        {"type": "text", **box, "text": "Facet", "size": 7, "bold": True, "align": "center", "color": "red", "fill": "nope", "onclick": "x"},
        {"type": "media", **box, "media": png, "loop": True}, {"type": "media", **box, "media": other},
        {"type": "ellipse", **box, "color": "url(x)", "fill": "yellow", "weight": 0},
        {"type": "arrow", "x": 1, "y": 2, "x2": 9999, "y2": 4, "weight": 9}, {"type": "line", "x": 1, "y": 2},
        {"type": "rect", **box, "w": float("nan")}, {"type": "script", **box}, "junk",
    ]
    place = {"title": {**box, "s": 9}, "text": {"x": "1"}, "logo": box}
    slides = [
        {"layout": "text", "title": "A", "text": "", "items": items, "place": place},
        {"layout": "page", "page": 1, "items": items[:1], "place": place},
        {"layout": "model", "model_id": "m", "items": items, "place": place},
        {"layout": "text", "title": "B", "text": "", "items": [items[0]] * 70},
    ]
    made, page, model, many = clean_talk({"slides": slides}, 1, {"m"}, attachment_id=1)["slides"]
    assert [i["type"] for i in made["items"]] == ["text", "media", "ellipse", "arrow"]
    text, media, ellipse, arrow = made["items"]
    assert text == {"type": "text", "x": 10.12, "y": 20, "w": 30, "color": "red", "text": "Facet", "size": 7, "bold": True, "align": "center"}
    assert media["media"] == png and media["loop"] is True
    assert ellipse["color"] == "ink" and ellipse["fill"] == "yellow" and ellipse["weight"] == 0
    assert arrow["x2"] == 200 and arrow["weight"] == 2
    assert made["place"] == {"title": {"x": 10.12, "y": 20, "w": 30, "h": 40, "s": 3}}
    assert len(page["items"]) == 1 and "place" not in page
    assert "items" not in model and "place" not in model
    assert len(many["items"]) == 60


def test_viewer_link_serves_pictures_placed_on_a_slide(app, client):
    _, paper_id, slug = _make_model(app)
    aid = _attachment(app, paper_id)
    _login(client)
    base = f"/p/{slug}/materials/{aid}/present"
    names = [client.post(f"{base}/media", data={"file": (io.BytesIO(_png()), "a.png", "image/png")}).get_json()["name"] for _ in range(2)]
    item = {"type": "media", "x": 5, "y": 5, "w": 20, "h": 20}
    slides = [
        {"layout": "text", "title": "Shown", "text": "", "items": [{**item, "media": names[0]}]},
        {"layout": "text", "title": "Kept back", "text": "", "skip": True, "items": [{**item, "media": names[1]}]},
    ]
    client.post(f"{base}/slides", json={"page_count": 2, "slides": slides})
    path = "/t/" + client.post(f"{base}/share", json={"on": True}).get_json()["url"].split("/t/")[1]
    visitor = app.test_client()
    assert [visitor.get(f"{path}/media/{name}").status_code for name in names] == [200, 404]


def test_model_on_the_slide_with_labels_and_tied_lines():
    spot = {"p": [0.1, 0.2, 0.3], "n": [0, 1, 0], "text": "Posterior facet"}
    talk = clean_talk({"deck": {}, "slides": [
        {"layout": "text", "title": "A", "text": "one\ntwo", "model_id": "m1", "tap": True,
         "box": {"x": 80, "y": 10, "w": 50, "h": 60}, "pins": [spot, {"p": ["x", 0, 0], "n": [0, 1, 0], "text": "bad"}, "bad"]},
        {"layout": "text", "title": "No model", "box": {"x": 0, "y": 0, "w": 50, "h": 50}},
        {"layout": "model", "model_id": "m1", "box": {"x": 0, "y": 0, "w": 50, "h": 50}},
    ]}, None, {"m1"})
    placed, bare, only = talk["slides"]
    assert placed["tap"] is True and [pin["text"] for pin in placed["pins"]] == ["Posterior facet"]
    assert placed["box"]["x"] + placed["box"]["w"] <= 100  # kept inside the slide
    assert "box" not in bare and "box" not in only


def test_elements_that_appear_turn_and_hold_tables_or_layers():
    talk = clean_talk({"deck": {}, "slides": [{"layout": "text", "title": "A", "items": [
        {"type": "text", "x": 5, "y": 5, "w": 30, "text": "Hi", "size": 5, "at": 2, "enter": "rise", "go": 1, "r": 30},
        {"type": "text", "x": 5, "y": 5, "w": 30, "text": "Hi", "size": 5, "at": 9999, "enter": "<b>", "r": "x"},
        {"type": "table", "x": 5, "y": 5, "w": 60, "size": 4, "head": True, "rows": [["a", "b"], ["c", 5]] + [["x"] * 40] * 40},
        {"type": "layer", "x": 5, "y": 80, "layer": "Bone", "text": "Kemik", "size": 4},
        {"type": "layer", "x": 5, "y": 80, "text": "no layer"},
        {"type": "media", "media": None, "x": 5, "y": 20, "w": 40, "h": 40},
    ]}]}, None, set())
    items = talk["slides"][0]["items"]
    assert (items[0]["at"], items[0]["enter"], items[0]["go"], items[0]["r"]) == (2, "rise", 1, 30)
    assert "enter" not in items[1] and "r" not in items[1] and items[1].get("at", 0) <= 30
    table = next(item for item in items if item["type"] == "table")
    assert len(table["rows"]) <= 12 and all(len(row) <= 8 and all(isinstance(cell, str) for cell in row) for row in table["rows"])
    assert [item["layer"] for item in items if item["type"] == "layer"] == ["Bone"]
    assert any(item["type"] == "media" and item["media"] is None for item in items)  # a frame waiting for its picture


# --- phone remote and the audience's view (talk_live.py) ---------------------

def test_phone_remote_shows_the_notes_and_moves_the_talk(app, client):
    _, paper_id, slug = _make_model(app, with_glb=False)
    attachment = _attachment(app, paper_id)
    base = f"/p/{slug}/materials/{attachment}/present"
    _login(client)
    data = client.post(f"{base}/remote", json={"on": True}).get_json()
    path = "/r/" + data["url"].rsplit("/r/", 1)[1]
    assert data["qr"].startswith("data:image/png")
    first = client.post(f"{base}/remote/sync", json={"seen": 0, "screen": {"title": "Heart", "notes": "Say hello", "index": 1, "count": 3, "secret": "x"}}).get_json()
    assert first["on"] and not first["phone"] and first["do"] == []

    phone = app.test_client()  # not signed in
    page = phone.get(path)
    assert page.status_code == 200 and "noindex" in page.headers["X-Robots-Tag"]
    screen = phone.get(f"{path}/state").get_json()["screen"]
    assert screen["title"] == "Heart" and screen["notes"] == "Say hello" and "secret" not in screen
    assert phone.post(f"{path}/do", json={"do": "next"}).status_code == 200
    assert phone.post(f"{path}/do", json={"do": "prev"}).status_code == 200
    assert phone.post(f"{path}/do", json={"do": "delete"}).status_code == 400

    got = client.post(f"{base}/remote/sync", json={"seen": 0}).get_json()
    assert got["phone"] and got["do"] == ["next", "prev"]
    assert client.post(f"{base}/remote/sync", json={"seen": got["seen"]}).get_json()["do"] == []  # each tap once

    # A tap from before a lost connection does not move the talk later.
    from models import TalkLive

    phone.post(f"{path}/do", json={"do": "next"})
    with app.app_context():
        row = TalkLive.query.one()
        row.commands = {**row.commands, "list": [{**item, "t": item["t"] - 60} for item in row.commands["list"]]}
        db.session.commit()
    assert client.post(f"{base}/remote/sync", json={"seen": got["seen"]}).get_json()["do"] == []

    client.post(f"{base}/remote", json={"on": False})
    assert phone.get(f"{path}/state").status_code == 404 and phone.post(f"{path}/do", json={"do": "next"}).status_code == 404
    assert "The remote was turned off" in phone.get(path).get_data(as_text=True)


def test_phone_remote_ends_by_itself_and_is_for_editors(app, client):
    from models import TalkLive

    _, paper_id, slug = _make_model(app, with_glb=False)
    base = f"/p/{slug}/materials/{_attachment(app, paper_id)}/present"
    with app.app_context():
        create_user(email="other@example.com", username="Other")
    stranger = app.test_client()
    _login(stranger, "other@example.com")
    assert stranger.post(f"{base}/remote", json={"on": True}).status_code in {403, 404}
    assert stranger.post(f"{base}/audience", json={"views": []}).status_code in {403, 404}
    _login(client)
    path = "/r/" + client.post(f"{base}/remote", json={"on": True}).get_json()["url"].rsplit("/r/", 1)[1]
    with app.app_context():
        TalkLive.query.one().remote_since -= timedelta(hours=13)
        db.session.commit()
    assert app.test_client().get(f"{path}/state").status_code == 404
    assert client.post(f"{base}/remote/sync", json={"seen": 0}).get_json()["on"] is False


def test_audience_opens_the_view_on_the_screen(app, client):
    model_id, paper_id, slug = _make_model(app)
    base = f"/p/{slug}/materials/{_attachment(app, paper_id)}/present"
    _login(client)
    state = {"camera": {"orbit": "12deg 70deg 3m"}, "layers": {"Bone": {"visible": False}, "Nope": {}}, "evil": "</script>"}
    data = client.post(f"{base}/audience", json={"views": [{"model_id": model_id, "state": state}, {"model_id": "unknown"}]}).get_json()
    assert len(data["codes"]) == 1 and data["codes"][0]["private"] is False
    path = "/l/" + data["codes"][0]["url"].rsplit("/l/", 1)[1]
    phone = app.test_client()
    opened = phone.get(path, follow_redirects=True)
    html = opened.get_data(as_text=True)
    opening = re.search(r"const openingView = (.*);", html).group(1)
    assert opened.status_code == 200 and "12deg 70deg 3m" in opening and "Nope" not in opening and "evil" not in opening
    assert phone.get("/l/nothing").status_code == 404 and phone.get(f"{path}/5").status_code == 404
    assert "const openingView = null;" in phone.get(f"/view/{model_id}?live=nothing.0").get_data(as_text=True)

    # The code does not open a private project.
    with app.app_context():
        paper = db.session.get(Paper, paper_id)
        paper.visibility, paper.is_public = "private", False
        db.session.commit()
    assert "openingView" not in phone.get(path, follow_redirects=True).get_data(as_text=True)


def test_saved_copy_of_the_presenter_keeps_the_language_of_the_open_page(app, client):
    """An account set to Turkish on the English page: the script's own request
    for that page must bring the English one, whose files were saved."""
    _, paper_id, slug = _make_model(app, with_glb=False)
    base = f"/p/{slug}/materials/{_attachment(app, paper_id)}/present"
    _login(client)
    with app.app_context():
        User.query.filter_by(email="owner@example.com").one().locale = "tr"
        db.session.commit()
    html = client.get(base, headers={"Sec-Fetch-Dest": "empty", "Referer": f"http://localhost{base}"}).get_data(as_text=True)
    assert '"/static/js/presenter.js' in html and "/tr/static" not in html


# --- drafts and versions (talk_versions.py) ----------------------------------

def _slides_of(app, attachment_id):
    with app.app_context():
        return db.session.get(ProjectAttachment, attachment_id).model_slides


def test_drafts_are_saved_opened_and_never_lose_work(app, client):
    from models import TalkVersion

    _, paper_id, slug = _make_model(app, with_glb=False)
    attachment = _attachment(app, paper_id)
    base = f"/p/{slug}/materials/{attachment}/present"
    _login(client)

    def save(title):
        assert client.post(f"{base}/slides", json={"deck": {}, "slides": [{"layout": "text", "title": title}]}).status_code == 200

    assert client.post(f"{base}/versions", json={"name": "Empty"}).status_code == 400  # nothing on the slides yet
    save("Short")
    client.post(f"{base}/share", json={"on": True})
    data = client.post(f"{base}/versions", json={"name": "  Short   talk "}).get_json()
    short = data["versions"][0]
    assert short["name"] == "Short talk" and short["open"] and not data["changed"]
    share = _slides_of(app, attachment)["share"]

    save("Long")
    data = client.get(f"{base}/versions").get_json()
    assert data["changed"] is True  # the draft itself did not change
    data = client.post(f"{base}/versions/{short['id']}", json={"do": "open"}).get_json()
    raw = _slides_of(app, attachment)
    assert raw["slides"][0]["title"] == "Short" and raw["share"] == share and data["changed"] is False
    kept = next(v for v in data["versions"] if v["auto"])  # "Long" was not saved anywhere: it was kept
    with app.app_context():
        assert db.session.get(TalkVersion, kept["id"]).talk["slides"][0]["title"] == "Long"
        assert "share" not in db.session.get(TalkVersion, short["id"]).talk

    data = client.post(f"{base}/versions/{kept['id']}", json={"do": "open"}).get_json()
    assert _slides_of(app, attachment)["slides"][0]["title"] == "Long" and "draft" not in _slides_of(app, attachment)
    assert len(data["versions"]) == 2  # "Short" is a draft already: no second copy
    data = client.post(f"{base}/versions/{short['id']}", json={"do": "save"}).get_json()
    assert next(v for v in data["versions"] if v["id"] == short["id"])["open"]
    data = client.post(f"{base}/versions/{kept['id']}", json={"do": "rename", "name": "Long talk"}).get_json()
    assert next(v for v in data["versions"] if v["id"] == kept["id"])["auto"] is False
    data = client.post(f"{base}/versions/{short['id']}", json={"do": "delete"}).get_json()
    assert [v["name"] for v in data["versions"]] == ["Long talk"] and _slides_of(app, attachment)["slides"]
    assert client.post(f"{base}/versions/{kept['id']}", json={"do": "x"}).status_code == 400


def test_a_new_round_of_editing_keeps_how_it_was(app, client):
    from models import TalkVersion

    _, paper_id, slug = _make_model(app, with_glb=False)
    attachment = _attachment(app, paper_id, _talk([{"layout": "text", "title": "Yesterday"}]))
    base = f"/p/{slug}/materials/{attachment}/present"
    _login(client)
    for title in ("One", "Two", "Three"):  # one round
        client.post(f"{base}/slides", json={"deck": {}, "slides": [{"layout": "text", "title": title}]})
    with app.app_context():
        only = TalkVersion.query.one()
        assert only.auto and only.talk["slides"][0]["title"] == "Yesterday"
    for n in range(14):
        with app.app_context():
            for version in TalkVersion.query:
                version.saved_at -= timedelta(hours=1)
            db.session.commit()
        client.post(f"{base}/slides", json={"deck": {}, "slides": [{"layout": "text", "title": f"Round {n}"}]})
    with app.app_context():
        titles = [v.talk["slides"][0]["title"] for v in TalkVersion.query.order_by(TalkVersion.saved_at.desc())]
    assert len(titles) == 10 and titles[0] == "Round 12"


def test_drafts_keep_their_pictures_and_are_for_editors(app, client):
    _, paper_id, slug = _make_model(app, with_glb=False)
    attachment = _attachment(app, paper_id)
    base = f"/p/{slug}/materials/{attachment}/present"
    _login(client)
    name = client.post(f"{base}/media", data={"file": (io.BytesIO(_png()), "a.png", "image/png")}).get_json()["name"]
    client.post(f"{base}/slides", json={"deck": {}, "slides": [{"layout": "media", "title": "A", "media": name}]})
    draft = client.post(f"{base}/versions", json={"name": "With picture"}).get_json()["versions"][0]
    client.post(f"{base}/slides", json={"deck": {}, "slides": [{"layout": "text", "title": "No picture"}]})
    path = os.path.join(app.config["PDF_FOLDER"], name)
    os.utime(path, (1, 1))
    client.get(base)
    assert os.path.exists(path)  # only the draft uses it
    with app.app_context():
        create_user(email="other@example.com", username="Other")
    stranger = app.test_client()
    _login(stranger, "other@example.com")
    assert stranger.get(f"{base}/versions").status_code in {403, 404}
    assert stranger.post(f"{base}/versions/{draft['id']}", json={"do": "open"}).status_code in {403, 404}


# --- the audience answers and asks (talk_audience.py) ------------------------

QUESTION = {"id": "abc123def456", "kind": "choice", "right": 1, "title": "Which bone?", "options": ["Tibia", "Talus", "Ulna"]}


def _room(app, client, with_glb=False):
    model_id, paper_id, slug = _make_model(app, with_glb=with_glb)
    base = f"/p/{slug}/materials/{_attachment(app, paper_id)}/present"
    _login(client)
    data = client.post(f"{base}/room", json={"on": True}).get_json()
    return base, "/j/" + data["url"].rsplit("/j/", 1)[1], data["session"], model_id, paper_id


def _phone(app, path):
    phone = app.test_client()
    assert phone.post(f"{path}/join", json={}).get_json()["on"]
    return phone


def test_question_slides_are_cleaned():
    slides = [
        {"layout": "text", "title": "Q", "text": "A\nB", "reveal": True, "quiz": {"id": "abc123", "kind": "choice", "right": 1, "x": 1}},
        {"layout": "text", "title": "Q", "text": "A\nB", "quiz": {"id": "abc124", "kind": "choice", "right": 5}},
        {"layout": "text", "title": "Q", "quiz": {"id": "abc125", "kind": "open", "right": 0}},
        {"layout": "text", "title": "Q", "quiz": {"id": "<b>", "kind": "open"}},
        {"layout": "title", "title": "Q", "quiz": {"id": "abc126", "kind": "open"}},
        {"layout": "qr", "target": "audience"},
    ]
    cleaned = clean_talk({"v": 2, "slides": slides}, None, set())["slides"]
    assert cleaned[0]["quiz"] == {"id": "abc123", "kind": "choice", "right": 1} and "reveal" not in cleaned[0]
    assert cleaned[1]["quiz"] == {"id": "abc124", "kind": "choice"} and cleaned[2]["quiz"] == {"id": "abc125", "kind": "open"}
    assert "quiz" not in cleaned[3] and "quiz" not in cleaned[4] and cleaned[5]["target"] == "audience"


def test_audience_answers_a_question_without_a_name(app, client):
    from models import TalkGuest

    base, path, session, _, _ = _room(app, client)
    page = app.test_client().get(path)
    assert page.status_code == 200 and "noindex" in page.headers["X-Robots-Tag"]
    one, two = _phone(app, path), _phone(app, path)
    assert one.post(f"{path}/answer", json={"question": QUESTION["id"], "choice": 1}).status_code == 409  # nothing is asked yet

    synced = client.post(f"{base}/room/sync", json={"session": session, "now": {"question": QUESTION, "told": False}}).get_json()
    assert synced["guests"] == 2 and synced["question"]["answers"] == 0
    state = one.get(f"{path}/state").get_json()
    assert state["question"]["options"] == QUESTION["options"] and "right" not in state["question"] and "counts" not in state["question"]
    assert one.post(f"{path}/answer", json={"question": QUESTION["id"], "choice": 0}).status_code == 200
    assert one.post(f"{path}/answer", json={"question": QUESTION["id"], "choice": 1}).status_code == 200  # changed
    assert two.post(f"{path}/answer", json={"question": QUESTION["id"], "choice": 2}).status_code == 200
    for bad in (7, -1, True, "1", None):
        assert two.post(f"{path}/answer", json={"question": QUESTION["id"], "choice": bad}).status_code == 400
    assert app.test_client().post(f"{path}/answer", json={"question": QUESTION["id"], "choice": 1}).status_code == 409  # never joined

    told = client.post(f"{base}/room/sync", json={"session": session, "now": {"question": QUESTION, "told": True}}).get_json()
    assert told["question"]["counts"] == [0, 1, 1]
    state = two.get(f"{path}/state").get_json()
    assert state["question"]["right"] == 1 and state["question"]["counts"] == [0, 1, 1]
    assert two.post(f"{path}/answer", json={"question": QUESTION["id"], "choice": 1}).status_code == 409  # too late
    assert one.post(f"{path}/join", json={}).get_json()["mine"] == {QUESTION["id"]: 1}  # the page was reloaded

    with app.app_context():
        cookie = one.get_cookie("talk_guest").value
        assert TalkGuest.query.count() == 2 and all(cookie not in guest.token for guest in TalkGuest.query)


def test_audience_writes_and_the_speaker_moderates(app, client):
    base, path, session, model_id, paper_id = _room(app, client, with_glb=True)
    phone = _phone(app, path)
    opened = {"id": "open12345678", "kind": "open", "title": "Why?", "options": []}
    client.post(f"{base}/room/sync", json={"session": session, "now": {"question": opened, "told": False, "model": model_id}})
    assert phone.get(f"{path}/state").get_json()["model"]["id"] == model_id
    assert phone.post(f"{path}/answer", json={"question": opened["id"], "text": "  "}).status_code == 400
    assert phone.post(f"{path}/answer", json={"question": opened["id"], "text": "=1+1"}).status_code == 200
    assert phone.post(f"{path}/ask", json={"text": "How long is the recovery?"}).status_code == 200
    got = client.post(f"{base}/room/sync", json={"session": session}).get_json()
    assert [a["text"] for a in got["asks"]] == ["How long is the recovery?"] and [a["text"] for a in got["question"]["texts"]] == ["=1+1"]
    assert phone.get(f"{path}/model/{model_id}").status_code == 302

    stranger = app.test_client()
    assert stranger.post(f"{base}/room/reply", json={"id": got["asks"][0]["id"], "state": "done"}).status_code in {302, 401, 403, 404}
    assert client.post(f"{base}/room/reply", json={"id": got["asks"][0]["id"], "state": "done"}).status_code == 200
    page = client.get(f"{base}/summary").get_data(as_text=True)
    assert "How long is the recovery?" in page and "=1+1" in page
    table = client.get(f"{base}/summary/{session}.csv").get_data(as_text=True)
    assert "'=1+1" in table and ";=1+1" not in table

    for _ in range(19):
        assert phone.post(f"{path}/ask", json={"text": "Again"}).status_code == 200
    assert phone.post(f"{path}/ask", json={"text": "Again"}).status_code == 429

    # The model of a private project is not offered.
    with app.app_context():
        paper = db.session.get(Paper, paper_id)
        paper.visibility, paper.is_public = "private", False
        db.session.commit()
    client.post(f"{base}/room/sync", json={"session": session, "now": {"question": None, "told": False, "model": model_id}})
    assert phone.get(f"{path}/state").get_json()["model"] is None


def test_audience_summary_counts_and_is_for_editors(app, client):
    from models import TalkGuest, TalkReply, TalkSession

    base, path, session, _, _ = _room(app, client)
    assert client.post(f"{base}/room", json={"on": True}).get_json()["session"] == session  # a reloaded page goes on
    phones = [_phone(app, path) for _ in range(4)]
    client.post(f"{base}/room/sync", json={"session": session, "now": {"question": QUESTION, "told": False}})
    for phone, choice in zip(phones, (1, 1, 0)):
        phone.post(f"{path}/answer", json={"question": QUESTION["id"], "choice": choice})
    assert client.post(f"{base}/room", json={"on": False}).get_json()["kept"] is True
    assert phones[0].post(f"{path}/ask", json={"text": "Late"}).status_code == 409
    assert client.post(f"{base}/room/sync", json={"session": session}).get_json()["on"] is False

    with app.app_context():
        from talk_audience import summary

        result = summary(db.session.get(TalkSession, session))
    assert result["guests"] == 4 and result["took_part"] == 3 and result["questions"][0]["correct"] == 67
    assert result["test"] == {"size": 1, "people": 3, "average": "0.7"}
    page = client.get(f"{base}/summary").get_data(as_text=True)
    assert "Which bone?" in page and "67% correct" in page
    with app.app_context():
        create_user(email="other@example.com", username="Other")
    stranger = app.test_client()
    _login(stranger, "other@example.com")
    for address in ("summary", f"summary/{session}.csv"):
        assert stranger.get(f"{base}/{address}").status_code in {403, 404}
    assert stranger.post(f"{base}/room", json={"on": True}).status_code in {403, 404}

    # A rehearsal nobody joined leaves nothing; deleting takes everything.
    again = client.post(f"{base}/room", json={"on": True}).get_json()["session"]
    assert again != session and client.post(f"{base}/room", json={"on": False}).get_json()["kept"] is False
    client.post(f"{base}/summary/{session}/delete")
    with app.app_context():
        assert TalkSession.query.count() == TalkGuest.query.count() == TalkReply.query.count() == 0
    assert "No summary yet" in client.get(f"{base}/summary").get_data(as_text=True)
    assert app.test_client().get("/j/ZZZZZZ").status_code == 404


def _view_picture():
    out = io.BytesIO()
    Image.new("RGB", (8, 8), "red").save(out, "WEBP")
    return out.getvalue()


def test_listeners_follow_only_the_slide_on_the_screen(app, client):
    import talk_audience
    from models import TalkSession

    base, path, session, model_id, paper_id = _room(app, client, with_glb=True)
    attachment_id = int(re.search(r"/materials/(\d+)/", base)[1])
    folder = app.config["PDF_FOLDER"]
    os.makedirs(folder, exist_ok=True)
    writer = PdfWriter()
    for _ in range(2):
        writer.add_blank_page(width=320, height=180)
    writer.write(os.path.join(folder, "talk.pdf"))
    for letter in "ab":
        Image.effect_noise((2000, 1500), 90).save(os.path.join(folder, f"talk_{attachment_id}_{letter * 32}.png"))
    shown, other = f"talk_{attachment_id}_{'a' * 32}.png", f"talk_{attachment_id}_{'b' * 32}.png"
    phone = _phone(app, path)

    def tell(show, **now):
        return client.post(f"{base}/room/sync", json={"session": session, "now": {"follow": True, "show": show, **now}}).get_json()

    def heard(v=""):
        return phone.get(f"{path}/state?v={v}").get_json()["show"]

    assert heard() is None and phone.get(f"{path}/media/{shown}").status_code == 404  # off until the speaker wants it
    frame = phone.get(f"{path}/slide")
    assert frame.status_code == 200 and frame.headers["X-Frame-Options"] == "SAMEORIGIN" and "noindex" in frame.headers["X-Robots-Tag"]
    assert '"follow": true' in frame.get_data(as_text=True)

    slide = {"layout": "media", "title": "One", "text": "", "media": shown, "notes": "Secret", "skip": True, "evil": 1}
    assert tell({"at": "1", "slide": slide, "deck": {"theme": "dark", "minutes": 20}, "step": 0, "mode": "slide"})["view_missing"] is False
    got = heard()
    assert got["slide"] == {"layout": "media", "title": "One", "text": "", "media": shown} and got["deck"] == {"theme": "dark"}
    assert heard(got["id"]) == {"id": got["id"], "view": None}  # nothing twice
    small = phone.get(f"{path}/media/{shown}")
    assert small.status_code == 200 and small.mimetype == "image/webp" and len(small.data) < 2_000_000
    assert phone.get(f"{path}/media/{other}").status_code == 404 and phone.get(f"{path}/media/qr-project.png").status_code == 404

    tell({"at": "2", "slide": {"layout": "page", "page": 1}, "deck": {}, "mode": "slide"})
    page = phone.get(f"{path}/page/1.pdf")
    assert page.status_code == 200 and len(PdfReader(io.BytesIO(page.data)).pages) == 1
    assert phone.get(f"{path}/page/2.pdf").status_code == 404
    assert phone.get(f"{path}/media/{shown}").status_code == 404  # no longer on the screen

    tell({"at": "3", "slide": {"layout": "qr", "title": "", "text": "", "target": "project"}, "deck": {}, "mode": "slide"})
    assert heard()["link"] and phone.get(f"{path}/media/qr-project.png").mimetype == "image/png"

    quiz = {"layout": "text", "title": "Which?", "text": "A\nB", "quiz": {"id": "abc123", "kind": "choice", "right": 1}}
    tell({"at": "4", "slide": quiz, "deck": {}, "mode": "slide", "told": False})
    assert "right" not in heard()["slide"]["quiz"]
    tell({"at": "4", "slide": quiz, "deck": {}, "mode": "slide", "told": True})
    assert heard()["slide"]["quiz"]["right"] == 1

    # The 3D view goes as a picture, and only with the slide it was taken on.
    model = {"layout": "model", "title": "", "text": "", "model_id": model_id, "scene_id": None}
    assert tell({"at": "5", "slide": model, "deck": {}, "mode": "model"})["view_missing"] is True
    send = f"{base}/room/view?session={session}"
    assert client.post(f"{send}&at=5", data=b"<svg>").status_code == 400
    assert phone.post(f"{send}&at=5", data=_view_picture()).status_code in {302, 401}
    assert client.post(f"{send}&at=5", data=_view_picture()).status_code == 200
    view = heard()["view"]
    assert phone.get(f"{path}/view/{view}").mimetype == "image/webp" and phone.get(f"{path}/view/0").status_code == 404
    assert tell({"at": "6", "slide": model, "deck": {}, "mode": "model"})["view_missing"] is True and heard()["view"] is None

    # Nothing once the speaker stopped, or was not heard of for a while.
    with app.app_context():
        row = db.session.get(TalkSession, session)
        row.seen_at = row.seen_at - timedelta(seconds=200)
        db.session.commit()
    talk_audience._states.clear()
    assert heard() is None and phone.get(f"{path}/view/{view}").status_code == 404
    tell({"at": "3", "slide": {"layout": "qr", "title": "", "text": "", "target": "project"}, "deck": {}, "mode": "slide"})
    assert heard()
    tell(None)
    state = phone.get(f"{path}/state").get_json()
    assert state["show"] is None and state["follow"] is True and phone.get(f"{path}/media/qr-project.png").status_code == 404


def test_following_is_saved_with_the_talk():
    talk = {"v": 2, "slides": [{"layout": "title", "title": "A", "text": ""}]}
    assert clean_talk({**talk, "deck": {"follow": True}}, None, set())["deck"] == {"follow": True}
    assert clean_talk({**talk, "deck": {"follow": "yes"}}, None, set())["deck"] == {}


def test_audience_pages_stay_in_the_language_of_the_phone(app, client):
    base, path, session, model_id, _ = _room(app, client, with_glb=True)
    phone = app.test_client()
    turkish = {"Accept-Language": "tr-TR,tr;q=0.9"}
    assert "Sunuma katılın" in phone.get(path, headers=turkish).get_data(as_text=True)
    page = phone.get(f"/view/{model_id}", headers={**turkish, "Referer": f"http://localhost{path}"})
    assert '<html lang="tr"' in page.get_data(as_text=True)
    assert '<html lang="en"' in phone.get(path).get_data(as_text=True)
