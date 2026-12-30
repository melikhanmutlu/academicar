"""Public wording and sitemap entries a prospective buyer runs into: the free
window follows the admin-edited plan, expired projects leave the sitemap."""

from dataclasses import replace
from datetime import UTC, datetime, timedelta

import licensing
from models import Model3D, Paper, User, db
from tests.conftest import register


def test_free_window_wording_follows_the_plan(client, monkeypatch):
    register(client)
    monkeypatch.setattr(licensing, "_ensure_cache_fresh", lambda: None)
    monkeypatch.setitem(licensing.LICENSE_PLANS, "free", replace(licensing.LICENSE_PLANS["free"], duration_days=7))
    for path in ("/faq", "/pricing", "/profile"):
        body = client.get(path).get_data(as_text=True)
        assert "3 days" not in body and "3-day" not in body, path
    assert "Free access lasts 7 days" in client.get("/faq").get_data(as_text=True)
    assert "Free for 7 days" in client.get("/pricing").get_data(as_text=True)
    assert "Free (7 days)" in client.get("/profile").get_data(as_text=True)


def test_sitemap_skips_projects_whose_models_all_expired(client):
    register(client)
    past = datetime.now(UTC) - timedelta(days=1)
    with client.application.app_context():
        user = User.query.one()
        for slug, expiries in {"all-expired": [past, past], "one-live": [past, None], "no-models": []}.items():
            paper = Paper(user_id=user.id, title=f"Femur {slug}", slug=slug, is_public=True, doi="10.1000/femur")
            db.session.add(paper)
            db.session.flush()
            for n, expiry in enumerate(expiries):
                db.session.add(Model3D(id=f"{slug}-{n}", paper_id=paper.id, user_id=user.id, glb_path="x.glb", display_name="Femur", access_expires_at=expiry))
        db.session.commit()
    body = client.get("/sitemap.xml").get_data(as_text=True)
    assert "/p/all-expired" not in body
    assert "/p/one-live" in body
    assert "/p/no-models" in body


def test_medical_wording_and_sales_address(client):
    for path in ("/", "/institutional"):
        assert "surgical planning" not in client.get(path).get_data(as_text=True).lower(), path
    assert "info.yolmed@gmail.com" in client.get("/institutional").get_data(as_text=True)
