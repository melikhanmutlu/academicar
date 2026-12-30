"""Bulk and single deletes on the admin lists (/admin/delete/<kind>)."""
from datetime import UTC, datetime

import pytest

from models import (
    AuditLog, BlogPost, ConversionJob, Coupon, Institution, Model3D, ModelAnnotation, Paper, Payment, db,
)
from tests.conftest import create_user, login
from tests.test_admin_enrichment import _make_admin, _seed_annotation, _seed_model


def _delete(client, kind, *ids, **data):
    return client.post(f"/admin/delete/{kind}", data={"ids": [str(i) for i in ids], **data}, follow_redirects=False)


def _add(client, *rows):
    with client.application.app_context():
        db.session.add_all(rows)
        db.session.commit()
        return [row.id for row in rows]


def test_delete_needs_an_admin_and_a_known_kind(client):
    with client.application.app_context():
        create_user(email="member@example.com")
    row = _add(client, AuditLog(event_type="institution_inquiry_submitted", details={}))[0]
    login(client, email="member@example.com")
    assert _delete(client, "inquiries", row).status_code == 403
    with client.application.app_context():
        assert db.session.get(AuditLog, row) is not None


def test_unknown_kind_and_empty_selection(client):
    _make_admin(client)
    assert _delete(client, "users", 1).status_code == 404
    response = client.post("/admin/delete/payments", data={}, follow_redirects=True)
    assert "Select at least one row to delete." in response.get_data(as_text=True)


def test_inquiries_delete_only_removes_inquiries(client):
    _make_admin(client)
    ids = _add(
        client,
        AuditLog(event_type="institution_inquiry_submitted", details={"institution_name": "Alfa"}),
        AuditLog(event_type="institution_inquiry_submitted", details={"institution_name": "Beta"}),
        AuditLog(event_type="user_login_failed", details={}),
    )
    html = client.get("/admin/inquiries").get_data(as_text=True)
    assert "Alfa" in html and 'data-bulk-item' in html
    response = _delete(client, "inquiries", ids[0], ids[2], next="/admin/inquiries?page=1")
    assert response.location.endswith("/admin/inquiries?page=1")
    with client.application.app_context():
        assert db.session.get(AuditLog, ids[0]) is None
        assert db.session.get(AuditLog, ids[1]) is not None
        assert db.session.get(AuditLog, ids[2]) is not None  # the audit trail stays
        assert AuditLog.query.filter_by(event_type="admin_rows_deleted").count() == 1


def test_payments_release_coupon_slots(client):
    _make_admin(client)
    coupon = _add(client, Coupon(code="TEST10", percent_off=10, reservation_count=1))[0]
    ids = _add(
        client,
        Payment(provider="manual", amount_kurus=100, currency="TRY", status="pending", coupon_id=coupon, coupon_reservation_active=True),
        Payment(provider="manual", amount_kurus=100, currency="TRY", status="paid"),
        Payment(provider="manual", amount_kurus=100, currency="TRY", status="failed"),
    )
    _delete(client, "coupons", coupon)
    with client.application.app_context():
        assert db.session.get(Coupon, coupon) is not None  # held by an open checkout
    _delete(client, "payments", *ids[:2])
    with client.application.app_context():
        assert [p.id for p in Payment.query.all()] == [ids[2]]
        assert db.session.get(Coupon, coupon).reservation_count == 0
    _delete(client, "coupons", coupon)
    with client.application.app_context():
        assert db.session.get(Coupon, coupon) is None


def test_annotations_and_posts(client):
    _make_admin(client)
    model_id = _seed_model(client)
    _seed_annotation(client, model_id, label="One")
    post = _add(client, BlogPost(slug="silinecek-yazi", title="T", body="b"))[0]
    with client.application.app_context():
        annotation = ModelAnnotation.query.one().id
    _delete(client, "annotations", annotation)
    _delete(client, "posts", post)
    with client.application.app_context():
        assert ModelAnnotation.query.count() == 0
        assert db.session.get(BlogPost, post) is None
        event = AuditLog.query.filter_by(event_type="blog_post_deleted").one()
        assert event.details["slug"] == "silinecek-yazi"  # keeps built-in posts from coming back


def test_jobs_keep_live_ones_and_drop_stale_attempts(client):
    _make_admin(client)
    model_id = _seed_model(client)
    ids = _add(
        client,
        ConversionJob(model_id=model_id, job_type="model_upload", status="failed", payload={}),
        ConversionJob(model_id=model_id, job_type="model_upload", status="completed", payload={}),
        ConversionJob(model_id=model_id, job_type="poster", status="pending", payload={}),
    )
    page = client.post("/admin/delete/jobs", data={"ids": [ids[1], ids[2]]}, follow_redirects=True)
    assert "Queued and running jobs stay." in page.get_data(as_text=True)
    with client.application.app_context():
        # The older failed attempt could otherwise be retried over the live model.
        assert [job.id for job in ConversionJob.query.all()] == [ids[2]]


def test_models_delete_removes_files(client):
    import os

    _make_admin(client)
    model_id = _seed_model(client)
    app = client.application
    folder = os.path.join(app.config["CONVERTED_FOLDER"], model_id)
    os.makedirs(folder, exist_ok=True)
    with open(os.path.join(folder, "model.glb"), "wb") as handle:
        handle.write(b"glTF")
    with app.app_context():
        db.session.get(Model3D, model_id).glb_path = os.path.join(folder, "model.glb")
        db.session.commit()
    _delete(client, "models", model_id)
    with app.app_context():
        assert db.session.get(Model3D, model_id) is None
    assert not os.path.exists(os.path.join(folder, "model.glb"))


def test_projects_go_offline_first_then_for_good(client):
    _make_admin(client)
    model_id = _seed_model(client)
    with client.application.app_context():
        paper = db.session.get(Model3D, model_id).paper
        paper_id = paper.id
        paper.visibility, paper.is_public = "public", True
        db.session.commit()
    _delete(client, "projects-permanent", paper_id)
    with client.application.app_context():
        assert db.session.get(Paper, paper_id) is not None  # live projects are safe from the purge
    _delete(client, "projects", paper_id)
    with client.application.app_context():
        assert db.session.get(Paper, paper_id).status == "deleted"
    client.post(f"/admin/papers/{paper_id}/restore")
    with client.application.app_context():
        assert db.session.get(Paper, paper_id).visibility == "public"
    _delete(client, "projects", paper_id)
    assert "projects-permanent" in client.get("/admin/content?paper_status=deleted").get_data(as_text=True)
    _delete(client, "projects-permanent", paper_id)
    with client.application.app_context():
        assert db.session.get(Paper, paper_id) is None
        assert db.session.get(Model3D, model_id) is None


@pytest.mark.parametrize("name", ["../../app.py", "yok.zip"])
def test_backups_reject_other_paths(client, name):
    _make_admin(client)
    page = client.post("/admin/delete/backups", data={"ids": name}, follow_redirects=True)
    assert "Not deleted: 1." in page.get_data(as_text=True)


def test_institution_delete_is_refused_while_it_funds_models(client):
    _make_admin(client)
    model_id = _seed_model(client)
    inst = _add(client, Institution(name="Deneme", slug="deneme", contract_starts_at=datetime.now(UTC)))[0]
    pay = _add(client, Payment(provider="manual", amount_kurus=1, currency="TRY", status="paid", institution_id=inst))[0]
    with client.application.app_context():
        db.session.get(Model3D, model_id).institution_id = inst
        db.session.commit()
    client.post(f"/admin/institutions/{inst}/delete")
    with client.application.app_context():
        assert db.session.get(Institution, inst) is not None
        db.session.get(Model3D, model_id).institution_id = None
        db.session.commit()
    client.post(f"/admin/institutions/{inst}/delete")
    with client.application.app_context():
        assert db.session.get(Institution, inst) is None
        assert db.session.get(Payment, pay).institution_id is None  # the record stays


def test_failed_model_shows_its_error_in_a_popup_not_in_the_row(client):
    _make_admin(client)
    model_id = _seed_model(client)
    with client.application.app_context():
        model = db.session.get(Model3D, model_id)
        model.processing_status, model.processing_error = "failed", 'no <b>triangles</b> "left"'
        db.session.commit()
    html = client.get("/admin/models").get_data(as_text=True)
    assert 'data-error="no &lt;b&gt;triangles&lt;/b&gt; &#34;left&#34;"' in html
    assert html.count("triangles") == 1
    assert 'id="adminErrorDialog"' in html


def test_turkish_panel_asks_and_answers_in_turkish(client):
    _make_admin(client)
    row = _add(client, AuditLog(event_type="institution_inquiry_submitted", details={"institution_name": "Alfa"}))[0]
    html = client.get("/tr/admin/inquiries").get_data(as_text=True)
    assert "Seçilen talepler kalıcı olarak silinsin mi?" in html
    response = client.post("/tr/admin/delete/inquiries", data={"ids": row, "next": "/admin/inquiries?"})
    assert response.location.startswith("/tr/admin/inquiries")
    assert "Silinen: 1." in client.get(response.location).get_data(as_text=True)
