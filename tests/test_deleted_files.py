"""Permanent deletes take every file along: originals, results, documents and
their offsite copies."""
import io
import os
from pathlib import Path

import pytest

import app as app_module
from models import Model3D, Paper, User, db
from services import r2_mirror
from tests.conftest import create_user, login, valid_ascii_stl_bytes


@pytest.fixture()
def offsite(monkeypatch):
    deleted = []
    monkeypatch.setattr(app_module, "mirror_delete", deleted.append)
    return deleted


def _project_with_model(app, client, email="user@example.com"):
    """A project with one uploaded model and a PDF; returns their ids."""
    with app.app_context():
        owner = User.query.filter_by(email=email).first() or create_user(email)
        paper = Paper(user_id=owner.id, title="Bones", slug=f"bones-{owner.id}", authors="A", year=2026,
                      pdf_path=f"p{owner.id}.pdf")
        db.session.add(paper)
        db.session.commit()
        paper_id, slug, pdf = paper.id, paper.slug, paper.pdf_path
    Path(app.config["PDF_FOLDER"]).mkdir(parents=True, exist_ok=True)
    (Path(app.config["PDF_FOLDER"]) / pdf).write_bytes(b"%PDF-1.4")
    login(client, email)
    client.post(
        f"/papers/{slug}/upload-model",
        data={"file": (io.BytesIO(valid_ascii_stl_bytes()), "bone.stl"), "source_unit": "mm", "compliance_confirm": "yes"},
        content_type="multipart/form-data",
    )
    with app.app_context():
        model_id = Model3D.query.filter_by(paper_id=paper_id).one().id
    assert _files(app, model_id), "the upload keeps the original"
    return paper_id, slug, model_id, pdf


def _files(app, model_id):
    return [
        os.path.join(root, name)
        for key in ("UPLOAD_FOLDER", "CONVERTED_FOLDER", "QR_FOLDER", "MEDICAL_STAGING_FOLDER")
        for root, _, names in os.walk(app.config[key])
        for name in names
        if model_id in os.path.join(root, name)
    ]


def _assert_gone(app, offsite, model_id, pdf=None):
    assert _files(app, model_id) == []
    assert not (Path(app.config["UPLOAD_FOLDER"]) / model_id).exists()
    assert {f"uploads/{model_id}/", f"converted/{model_id}/", f"qr_codes/qr_{model_id}.png"} <= set(offsite)
    if pdf:
        assert not (Path(app.config["PDF_FOLDER"]) / pdf).exists()
        assert f"pdfs/{pdf}" in offsite


def test_model_delete_removes_originals_and_leaves_other_models(app, client, offsite):
    _, slug, model_id, _ = _project_with_model(app, client)
    client.post(
        f"/papers/{slug}/upload-model",
        data={"file": (io.BytesIO(valid_ascii_stl_bytes()), "b.stl"), "source_unit": "mm", "compliance_confirm": "yes"},
        content_type="multipart/form-data",
    )
    with app.app_context():
        other = Model3D.query.filter(Model3D.id != model_id).one().id
    kept = _files(app, other)
    # A raw scan still waiting for the worker belongs to the model too.
    staged = Path(app.config["MEDICAL_STAGING_FOLDER"]) / model_id
    staged.mkdir(parents=True)
    (staged / "scan.zip").write_bytes(b"x")
    client.post(f"/models/{model_id}/delete")
    _assert_gone(app, offsite, model_id)
    assert kept and _files(app, other) == kept
    assert not any(other in key for key in offsite)


def test_account_delete_removes_originals_and_documents(app, client, offsite):
    _, _, model_id, pdf = _project_with_model(app, client)
    client.post("/account/delete", data={"confirm": "DELETE", "current_password": "password123"})
    with app.app_context():
        assert User.query.count() == 0
    _assert_gone(app, offsite, model_id, pdf)


def test_admin_user_delete_removes_originals_and_documents(app, client, offsite):
    _, _, model_id, pdf = _project_with_model(app, client)
    with app.app_context():
        user_id = User.query.one().id
        create_user("boss@example.com").is_admin = True
        db.session.commit()
    admin = app.test_client()
    login(admin, "boss@example.com")
    admin.post(f"/admin/users/{user_id}/delete")
    _assert_gone(app, offsite, model_id, pdf)


def test_project_delete_keeps_files_until_removed_for_good(app, client, offsite):
    paper_id, slug, model_id, pdf = _project_with_model(app, client)
    client.post(f"/papers/{slug}/delete")
    assert _files(app, model_id) and offsite == []  # an admin can still restore it
    assert client.get(f"/pdfs/{paper_id}").status_code == 404
    with app.app_context():
        create_user("boss@example.com").is_admin = True
        db.session.commit()
    admin = app.test_client()
    login(admin, "boss@example.com")
    admin.post("/admin/delete/projects-permanent", data={"ids": [paper_id]})
    _assert_gone(app, offsite, model_id, pdf)


def test_offsite_folder_delete_stays_inside_the_folder(monkeypatch):
    rows = [{"Key": key, "VersionId": key} for key in
            ("uploads/ab/v1/a.stl", "uploads/ab/v2/b.stl", "uploads/abc/v1/c.stl")]
    deleted = []

    class Client:
        def get_paginator(self, _name):
            return self

        def paginate(self, Bucket, Prefix):
            return [{"Versions": [row for row in rows if row["Key"].startswith(Prefix)]}]

        def delete_objects(self, Bucket, Delete):
            deleted.extend(item["Key"] for item in Delete["Objects"])

        def delete_object(self, **_kwargs):
            raise AssertionError("a folder is not an object")

    monkeypatch.setattr(r2_mirror, "_get_client", Client)
    monkeypatch.setattr(r2_mirror, "_bucket", lambda: "b")
    r2_mirror.delete_all_versions("uploads/ab/")
    assert deleted == ["uploads/ab/v1/a.stl", "uploads/ab/v2/b.stl"]
    r2_mirror.delete_all_versions("uploads/none/")



def test_storage_page_counts_leftover_originals(app, client):
    _, _, model_id, _ = _project_with_model(app, client)
    uploads = Path(app.config["UPLOAD_FOLDER"])
    for folder in ("gone-model/v1", "_replace_running"):
        (uploads / folder).mkdir(parents=True)
        (uploads / folder / "x.stl").write_bytes(b"x")
    with app.app_context():
        known = {model_id}
        total, files, leftovers = app_module.scan_converted_folder(str(uploads), known)
    assert files > 2 and leftovers == 1  # not the live model, nor a running replacement
    with app.app_context():
        create_user("boss@example.com").is_admin = True
        db.session.commit()
    admin = app.test_client()
    login(admin, "boss@example.com")
    assert "1 model / " in admin.get("/admin/storage").get_data(as_text=True)
