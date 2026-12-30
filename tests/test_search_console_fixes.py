"""Search Console fixes (2026-12-30): merged near-duplicate posts redirect,
thin projects stay out of search, and the strengthened guides render."""
import os

from blog_content import MERGED_POSTS


def test_merged_posts_redirect_and_leave_every_list(client):
    for old, new in MERGED_POSTS.items():
        resp = client.get(f"/blog/{old}")
        assert resp.status_code == 301 and resp.headers["Location"].endswith(f"/blog/{new}")
        assert client.get(f"/blog/{new}").status_code == 200
    sitemap = client.get("/sitemap.xml").get_data(as_text=True)
    index = client.get("/blog").get_data(as_text=True)
    for old in MERGED_POSTS:
        assert f"/blog/{old}<" not in sitemap and f"/blog/{old}\"" not in index


def test_thin_projects_left_out_of_search(client, app):
    from models import Paper, User, db

    abstract = "We describe the natural history of bone metastases in 200 patients with soft tissue sarcoma."
    with app.app_context():
        user = User(email="thin-test@example.com", username="THIN")
        user.set_password("password123")
        db.session.add(user)
        db.session.flush()
        db.session.add_all([
            Paper(title="Jineskop", slug="jineskop", user_id=user.id, is_public=True),
            Paper(title="Sebnem 2", slug="sebnem-2", user_id=user.id, is_public=True,
                  abstract="aaaaaaaaaaaaasfasfsada asfasdasdsa asfasfasdassda asfasdasd asfasdasd asfasdasd"),
            Paper(title="Bone metastases", slug="bone-metastases", user_id=user.id, is_public=True,
                  abstract=abstract),
            Paper(title="Leaflet", slug="leaflet", user_id=user.id, is_public=True, doi="10.1000/xyz"),
        ])
        db.session.commit()

    sitemap = client.get("/sitemap.xml").get_data(as_text=True)
    assert "/p/jineskop<" not in sitemap and "/p/sebnem-2<" not in sitemap
    assert "/p/bone-metastases<" in sitemap and "/p/leaflet<" in sitemap
    assert 'content="noindex,follow"' in client.get("/p/jineskop").get_data(as_text=True)
    assert 'content="noindex' not in client.get("/p/bone-metastases").get_data(as_text=True)


def test_embed_post_has_code_platforms_and_real_screenshots(client):
    body = client.get("/blog/embed-3d-model-website").get_data(as_text=True)
    assert "Short answer:" in body and "touch-action" in body
    assert "Google Sites" in body and "trusted content" in body
    for name in ("embed-3d-model-website-lab-page.webp", "embed-3d-model-website-settings.webp"):
        assert f"/static/images/blog/inline/{name}" in body
        assert os.path.exists(f"static/images/blog/inline/{name}")


def test_dicom_and_format_guides_carry_their_tables(client):
    body = client.get("/blog/dicom-to-stl-3d-printing").get_data(as_text=True)
    assert "Short answer:" in body and "InVesalius" in body and "about 250 MB" in body
    body = client.get("/blog/glb-stl-gltf-obj-3d-format-guide").get_data(as_text=True)
    assert "73,068 triangles" in body and "0.15 MB" in body
