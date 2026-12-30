"""First-run journey fixes: private-project sharing, visibility switch,
graceful private pages, the shorter new-project form and upload feedback."""
import re
import uuid

from models import Model3D, Paper, QRLink, User, db
from tests.conftest import register, upload_file_bytes


def _project(app, visibility="private", email="user@example.com", with_model=True):
    with app.app_context():
        user = User.query.filter_by(email=email).first()
        paper = Paper(title="Knee joint", slug=f"knee-{uuid.uuid4().hex[:6]}", user_id=user.id,
                      visibility=visibility, is_public=visibility == "public")
        if visibility == "unlisted":
            paper.share_token = uuid.uuid4().hex
        db.session.add(paper)
        db.session.flush()
        model_id = public_id = None
        if with_model:
            model = Model3D(id=str(uuid.uuid4()), paper_id=paper.id, user_id=user.id,
                            glb_path="converted/x/model.glb", processing_status="ready",
                            original_filename="knee_scan.stl", public_id=uuid.uuid4().hex[:16])
            db.session.add(model)
            model_id, public_id = model.id, model.public_id
        db.session.commit()
        return paper.slug, model_id, public_id


def test_expired_model_keeps_its_picture_on_the_project_page(client, app):
    from datetime import datetime, timedelta
    register(client)
    slug, model_id, _ = _project(app, visibility="public")
    with app.app_context():
        db.session.get(Model3D, model_id).access_expires_at = datetime.utcnow() - timedelta(days=1)
        db.session.commit()
    html = client.get(f"/projects/{slug}").data.decode()
    assert "model-preview-poster" in html
    assert f"/files/{model_id}/model.glb" not in html  # closed: it would leave an empty box


# --- Private projects -----------------------------------------------------------

def test_private_project_page_warns_and_hides_share_links(client, app):
    register(client)
    slug, _, _ = _project(app)
    html = client.get(f"/projects/{slug}").data.decode()
    assert "Not shared yet" in html and "Only you can open this project and its models." in html
    assert "View as a visitor" not in html
    assert "/qr-image/paper/" not in html  # no printable project QR while private


def test_visitor_of_private_project_gets_explanation_not_404(client, app):
    register(client)
    slug, model_id, public_id = _project(app)
    client.post("/auth/logout")
    for path in (f"/view/{model_id}", f"/m/{public_id}", f"/p/{slug}"):
        resp = client.get(path)
        assert resp.status_code == 403, path
        body = resp.data.decode()
        assert "This project is private." in body
        assert "Knee joint" not in body and "knee_scan" not in body


def test_deleted_project_still_404s(client, app):
    register(client)
    slug, model_id, _ = _project(app)
    with app.app_context():
        Paper.query.filter_by(slug=slug).one().status = "deleted"
        db.session.commit()
    client.post("/auth/logout")
    assert client.get(f"/view/{model_id}").status_code == 404


def test_qr_print_pages_warn_when_project_is_private(client, app):
    register(client)
    slug, model_id, _ = _project(app)
    with app.app_context():
        paper_id = Paper.query.filter_by(slug=slug).one().id
    assert "This project is private." in client.get(f"/qr-print/{model_id}").data.decode()
    assert "This project is private." in client.get(f"/qr-print/paper/{paper_id}").data.decode()


# --- Visibility switch -------------------------------------------------------------

def test_owner_switches_visibility_from_project_page(client, app):
    register(client)
    slug, _, _ = _project(app)
    resp = client.post(f"/projects/{slug}/visibility", data={"visibility": "unlisted"})
    assert resp.status_code in (302, 303)
    with app.app_context():
        paper = Paper.query.filter_by(slug=slug).one()
        assert paper.visibility == "unlisted" and paper.share_token and not paper.is_public
    html = client.get(f"/projects/{slug}").data.decode()
    # One name for the state everywhere ("Review link"), and the preview goes
    # to the share URL that visitors can actually open.
    assert "Unlisted" not in html
    # The selected option is marked as current in the "Who can open this
    # project" choice (no separate, duplicate "Visibility" stat).
    assert re.search(r'value="unlisted"\s+class="visibility-option is-selected"', html)
    assert "<span>Visibility</span>" not in html
    assert f'/share/{paper.share_token}' in html
    client.post(f"/projects/{slug}/visibility", data={"visibility": "public"})
    with app.app_context():
        paper = Paper.query.filter_by(slug=slug).one()
        assert paper.visibility == "public" and paper.is_public


def test_visibility_switch_is_owner_only_and_validated(client, app):
    register(client)
    slug, _, _ = _project(app)
    assert client.post(f"/projects/{slug}/visibility", data={"visibility": "everyone"}).status_code in (302, 303)
    with app.app_context():
        assert Paper.query.filter_by(slug=slug).one().visibility == "private"
    client.post("/auth/logout")
    register(client, email="other@example.com")
    assert client.post(f"/projects/{slug}/visibility", data={"visibility": "public"}).status_code == 403


# --- Project page actions ---------------------------------------------------------

def test_project_without_models_offers_add_first_model(client, app):
    register(client)
    slug, _, _ = _project(app, with_model=False)
    html = client.get(f"/projects/{slug}").data.decode()
    # The upload form itself is open on the page, no link has to lead to it.
    assert "Add the first model" in html
    assert "Add another model" not in html
    assert 'name="model_file"' in html


def test_free_project_with_a_model_still_offers_another_upload(client, app):
    # Licensing is per model, so a project never caps how many models it holds.
    register(client)
    slug, _, _ = _project(app)
    html = client.get(f"/projects/{slug}").data.decode()
    assert "Plan capacity reached" not in html
    assert "Add another model" in html


# --- New project form ---------------------------------------------------------------

def test_new_project_form_puts_model_before_optional_sections(client):
    register(client)
    html = client.get("/projects/new").data.decode()
    title_at = html.index('name="title"')
    model_at = html.index('name="model_file"')
    details_at = html.index("form-optional-section")
    assert title_at < model_at < details_at
    # Optional sections start collapsed for a new project.
    assert not re.search(r'class="form-optional-section"\s+open', html)
    assert '<label class="field-label" for="model_display_name">Model name</label>' in html


def test_edit_form_opens_optional_sections(client, app):
    register(client)
    slug, _, _ = _project(app)
    html = client.get(f"/projects/{slug}/edit").data.decode()
    assert len(re.findall(r'class="form-optional-section"\s+open', html)) == 2


def test_failed_first_upload_says_project_was_saved(client, app):
    register(client)
    resp = client.post(
        "/projects/new",
        data={
            "title": "Broken upload",
            "visibility": "private",
            "model_file": upload_file_bytes(b"not a glb", "broken.glb"),
            "source_unit": "embedded",
            "compliance_confirm": "yes",
        },
        content_type="multipart/form-data",
    )
    assert resp.status_code in (302, 303)
    assert resp.headers["Location"].endswith("#add-model")
    page = client.get(resp.headers["Location"].split("#")[0]).data.decode()
    assert "Project saved, but the model could not be added" in page
    with app.app_context():
        assert Paper.query.filter_by(title="Broken upload").count() == 1


def test_narrowing_visibility_asks_for_confirmation(client, app):
    register(client)
    slug, _, _ = _project(app, visibility="public")
    html = client.get(f"/projects/{slug}").data.decode()
    option = lambda value: re.search(rf'<button type="(\w+)" name="visibility" value="{value}"[^>]*>', html).group(0)
    assert "data-confirm" in option("private")      # public -> private
    assert "data-confirm" in option("unlisted")     # public -> review link
    assert option("public").startswith('<button type="button"')  # current: no resubmit
    assert "Who can open this project" in html


def test_project_page_puts_models_beside_the_share_panel(client, app):
    """The project card and library sit beside the share panel, which holds only
    sharing; the model registry follows at full width in the same layout, and
    "Add article or material" lives in the card toolbar."""
    register(client)
    slug, _, _ = _project(app, visibility="public")
    html = client.get(f"/projects/{slug}").data.decode()
    layout_start = html.index('class="paper-detail-layout')
    layout_end = html.index("/.paper-detail-layout")
    assert layout_start < html.index("data-model-registry") < layout_end
    assert layout_start < html.index('id="add-model"') < layout_end
    assert "share-stats" not in html
    toolbar = html[html.index('class="paper-actions"'):html.index('class="paper-actions"') + 600]
    assert "Add article or material" in toolbar
    assert 'class="section-heading-count">1 model<' in html
    assert "project-detail-page" in html  # body class the page's layout hangs on


def test_project_page_lists_models_in_rows_with_their_media_beside_them(client, app):
    register(client)
    slug, _, _ = _project(app)
    html = client.get(f"/projects/{slug}").data.decode()
    # A model without saved media says so instead of leaving a hole.
    assert "model-media-empty" in html
    # Sharing sits above the models, presentations and the team below.
    assert html.index("project-share-title") < html.index("data-model-registry>") < html.index('id="collaborators"')
