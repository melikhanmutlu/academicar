"""Permanent deletes take every file along: originals, results, documents and
their offsite copies."""
import io
import os
import time
import uuid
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


def _leftover(app, model_id, days=2):
    """What a delete left behind before it took every file along."""
    for key, name in (("UPLOAD_FOLDER", f"{model_id}/v1/old bone.stl"), ("CONVERTED_FOLDER", f"{model_id}/model.glb"),
                      ("QR_FOLDER", f"qr_{model_id}.png")):
        path = Path(app.config[key]) / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"x" * 100)
        when = time.time() - days * 86400
        for item in (path, *path.parents):
            if model_id in str(item):
                os.utime(item, (when, when))


def _admin(app):
    with app.app_context():
        create_user("boss@example.com").is_admin = True
        db.session.commit()
    admin = app.test_client()
    login(admin, "boss@example.com")
    return admin


def test_admin_lists_and_deletes_leftovers_only(app, client, offsite):
    paper_id, slug, live, pdf = _project_with_model(app, client)
    client.post(f"/papers/{slug}/delete")  # can be restored, so its files are not leftovers
    for folder in (Path(app.config["UPLOAD_FOLDER"]) / live, Path(app.config["CONVERTED_FOLDER"]) / live):
        for item in (folder, *folder.rglob("*")):
            os.utime(item, (1, 1))
    gone, fresh = str(uuid.uuid4()), str(uuid.uuid4())
    _leftover(app, gone)
    _leftover(app, fresh, days=0)  # may be an upload whose row is not saved yet
    other = Path(app.config["UPLOAD_FOLDER"]) / "_replace_running"
    other.mkdir()
    with app.app_context():
        found = app_module.find_leftover_models(app)
    assert [(item["id"], item["name"], item["files"], item["size"]) for item in found] == [(gone, "old bone.stl", 3, 300)]
    admin = _admin(app)
    html = admin.get("/admin/storage").get_data(as_text=True)
    assert "old bone.stl" in html and "Orphan files" in html and fresh not in html and live not in html

    kept = _files(app, live), _files(app, fresh)
    admin.post("/admin/delete/leftovers", data={"ids": [gone, fresh, live, "../pdfs", "_replace_running"]})
    _assert_gone(app, offsite, gone)
    assert (_files(app, live), _files(app, fresh)) == kept and all(kept) and other.exists()
    assert (Path(app.config["PDF_FOLDER"]) / pdf).exists()
    assert all(gone in key for key in offsite)
    assert "Orphan files" not in admin.get("/admin/storage").get_data(as_text=True)


def test_only_admins_delete_leftovers(app, client, offsite):
    gone = str(uuid.uuid4())
    _leftover(app, gone)
    with app.app_context():
        create_user()
    login(client)
    assert client.post("/admin/delete/leftovers", data={"ids": [gone]}).status_code == 403
    assert len(_files(app, gone)) == 3 and offsite == []
