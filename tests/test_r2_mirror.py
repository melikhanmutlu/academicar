"""Tests for the Cloudflare R2 durable mirror: restore-on-miss logic and the
serve route restoring a file from R2 after the local (ephemeral) copy is gone."""
import os
from datetime import UTC, datetime
import uuid

from services import r2_mirror


class _FakeR2Client:
    """Minimal stand-in for the boto3 S3 client used by r2_mirror."""

    def __init__(self, store: dict[str, bytes]):
        self.store = store

    def download_file(self, bucket, key, dest):
        if key not in self.store:
            raise FileNotFoundError(key)
        with open(dest, "wb") as fh:
            fh.write(self.store[key])


def test_ensure_local_true_when_file_present(tmp_path):
    p = tmp_path / "present.bin"
    p.write_bytes(b"hi")
    assert r2_mirror.ensure_local(str(p), "converted/x/model.glb") is True


def test_ensure_local_noop_when_r2_disabled(tmp_path, monkeypatch):
    monkeypatch.setattr(r2_mirror, "_get_client", lambda: None)
    p = tmp_path / "missing.bin"
    assert r2_mirror.ensure_local(str(p), "converted/x/model.glb") is False
    assert not p.exists()


def test_ensure_local_restores_from_r2(tmp_path, monkeypatch):
    store = {"converted/abc/model.glb": b"GLBDATA"}
    monkeypatch.setattr(r2_mirror, "_get_client", lambda: _FakeR2Client(store))
    monkeypatch.setattr(r2_mirror, "_bucket", lambda: "test-bucket")
    dest = tmp_path / "nested" / "model.glb"  # parent dir intentionally absent
    assert not dest.exists()
    assert r2_mirror.ensure_local(str(dest), "converted/abc/model.glb") is True
    assert dest.read_bytes() == b"GLBDATA"


def test_get_client_uses_endpoint_override(monkeypatch):
    """An explicit R2_ENDPOINT_URL (e.g. Backblaze B2) is used verbatim."""
    for var in ("R2_ACCOUNT_ID", "R2_ENDPOINT_URL", "R2_REGION"):
        monkeypatch.delenv(var, raising=False)
    monkeypatch.setenv("R2_ACCESS_KEY_ID", "key")
    monkeypatch.setenv("R2_SECRET_ACCESS_KEY", "secret")
    monkeypatch.setenv("R2_ENDPOINT_URL", "https://s3.us-west-004.backblazeb2.com")
    monkeypatch.setenv("R2_REGION", "us-west-004")
    r2_mirror._get_client.cache_clear()
    try:
        client = r2_mirror._get_client()
        assert client is not None
        assert client.meta.endpoint_url == "https://s3.us-west-004.backblazeb2.com"
        assert client.meta.region_name == "us-west-004"
    finally:
        r2_mirror._get_client.cache_clear()


def test_get_client_falls_back_to_r2_endpoint(monkeypatch):
    """Without an endpoint override, the R2 endpoint is derived from the account id."""
    for var in ("R2_ENDPOINT_URL", "R2_REGION"):
        monkeypatch.delenv(var, raising=False)
    monkeypatch.setenv("R2_ACCOUNT_ID", "acct123")
    monkeypatch.setenv("R2_ACCESS_KEY_ID", "key")
    monkeypatch.setenv("R2_SECRET_ACCESS_KEY", "secret")
    r2_mirror._get_client.cache_clear()
    try:
        client = r2_mirror._get_client()
        assert client is not None
        assert client.meta.endpoint_url == "https://acct123.r2.cloudflarestorage.com"
    finally:
        r2_mirror._get_client.cache_clear()


def test_restore_file_missing_object_cleans_up(tmp_path, monkeypatch):
    monkeypatch.setattr(r2_mirror, "_get_client", lambda: _FakeR2Client({}))
    monkeypatch.setattr(r2_mirror, "_bucket", lambda: "b")
    dest = tmp_path / "x.glb"
    assert r2_mirror.restore_file(str(dest), "converted/none/model.glb") is False
    assert not dest.exists()
    assert not (tmp_path / "x.glb.r2restore").exists()  # no leftover temp


def test_serve_glb_restores_from_r2_after_volume_wipe(client, app, monkeypatch):
    """End-to-end: a public model whose local GLB is gone is restored from the
    R2 mirror on request, so Railway keeps serving after a volume recycle."""
    from licensing import apply_model_license_defaults
    from models import Model3D, Paper, User, db

    model_id = str(uuid.uuid4())
    with app.app_context():
        user = User(email="r2serve@example.com", username="R2")
        user.set_password("password123")
        db.session.add(user)
        db.session.flush()
        paper = Paper(title="T", slug=f"r2-{uuid.uuid4().hex[:6]}", user_id=user.id, is_public=True)
        db.session.add(paper)
        db.session.flush()
        glb_local = os.path.join(app.config["CONVERTED_FOLDER"], model_id, "model.glb")
        model = Model3D(
            id=model_id,
            paper_id=paper.id,
            user_id=user.id,
            glb_path=glb_local,
            processing_status="ready",
        )
        apply_model_license_defaults(model, "academic")  # active, far-future expiry
        db.session.add(model)
        db.session.commit()

    store = {f"converted/{model_id}/model.glb": b"glTF-bytes-from-r2"}
    monkeypatch.setattr(r2_mirror, "_get_client", lambda: _FakeR2Client(store))
    monkeypatch.setattr(r2_mirror, "_bucket", lambda: "test-bucket")

    # Local copy is absent (as after a volume wipe) but present in the mirror.
    assert not os.path.exists(glb_local)
    resp = client.get(f"/files/{model_id}/model.glb")
    assert resp.status_code == 200
    assert resp.data == b"glTF-bytes-from-r2"
    assert os.path.exists(glb_local)  # restored to the local volume


def test_viewer_restores_usdz_from_r2_before_rendering_ios_ar(client, app, monkeypatch):
    """The viewer must know about mirrored USDZ before rendering iOS AR links."""
    from licensing import apply_model_license_defaults
    from models import Model3D, Paper, User, db

    model_id = str(uuid.uuid4())
    with app.app_context():
        user = User(email="r2usdz@example.com", username="R2 USDZ")
        user.set_password("password123")
        db.session.add(user)
        db.session.flush()
        paper = Paper(title="T", slug=f"r2u-{uuid.uuid4().hex[:6]}", user_id=user.id, is_public=True)
        db.session.add(paper)
        db.session.flush()
        model_dir = os.path.join(app.config["CONVERTED_FOLDER"], model_id)
        os.makedirs(model_dir, exist_ok=True)
        glb_local = os.path.join(model_dir, "model.glb")
        with open(glb_local, "wb") as fh:
            fh.write(b"glTF-local")
        usdz_local = os.path.join(model_dir, "model.usdz")
        model = Model3D(
            id=model_id,
            paper_id=paper.id,
            user_id=user.id,
            glb_path=glb_local,
            processing_status="ready",
        )
        apply_model_license_defaults(model, "academic")
        db.session.add(model)
        db.session.commit()

    store = {f"converted/{model_id}/model.usdz": b"USDZ-from-r2"}
    monkeypatch.setattr(r2_mirror, "_get_client", lambda: _FakeR2Client(store))
    monkeypatch.setattr(r2_mirror, "_bucket", lambda: "test-bucket")

    assert not os.path.exists(usdz_local)
    resp = client.get(f"/view/{model_id}")
    html = resp.get_data(as_text=True)
    assert resp.status_code == 200
    assert os.path.exists(usdz_local)
    assert "ios-src=" in html
    assert "data-ios-ar-btn" in html
    assert "model.usdz" in html


def test_serve_glb_404_when_missing_and_no_r2(client, app, monkeypatch):
    """With R2 disabled and no local file, the route still 404s cleanly."""
    from licensing import apply_model_license_defaults
    from models import Model3D, Paper, User, db

    monkeypatch.setattr(r2_mirror, "_get_client", lambda: None)
    model_id = str(uuid.uuid4())
    with app.app_context():
        user = User(email="r2none@example.com", username="R2")
        user.set_password("password123")
        db.session.add(user)
        db.session.flush()
        paper = Paper(title="T", slug=f"r2n-{uuid.uuid4().hex[:6]}", user_id=user.id, is_public=True)
        db.session.add(paper)
        db.session.flush()
        glb_local = os.path.join(app.config["CONVERTED_FOLDER"], model_id, "model.glb")
        model = Model3D(id=model_id, paper_id=paper.id, user_id=user.id, glb_path=glb_local, processing_status="ready")
        apply_model_license_defaults(model, "academic")
        db.session.add(model)
        db.session.commit()

    assert client.get(f"/files/{model_id}/model.glb").status_code == 404


def test_r2_mirror_failure_alert_emails_admins_and_dedupes(app, monkeypatch):
    """When models are left un-mirrored, admins get one push alert per day."""
    import uuid as _uuid
    from datetime import UTC, datetime, timedelta

    import ops_alerts
    from models import AuditLog, Model3D, Paper, User, db

    sent: list[tuple[str, str]] = []
    monkeypatch.setattr(ops_alerts, "send_email", lambda to, subject, body: sent.append((to, subject)) or True, raising=False)
    # send_email is imported lazily inside the function, so patch the source too.
    from utils import email as email_mod
    monkeypatch.setattr(email_mod, "send_email", lambda to, subject, body: sent.append((to, subject)) or True)

    with app.app_context():
        admin = User(email="ops-admin@example.com", username="Ops", is_admin=True)
        admin.set_password("password123")
        db.session.add(admin)
        db.session.flush()
        paper = Paper(title="T", slug=f"r2f-{_uuid.uuid4().hex[:6]}", user_id=admin.id, is_public=True)
        db.session.add(paper)
        db.session.flush()
        model = Model3D(
            id=str(_uuid.uuid4()), paper_id=paper.id, user_id=admin.id,
            glb_path="x.glb", processing_status="ready",
            r2_mirror_failed_at=datetime.now(UTC).replace(tzinfo=None),
        )
        db.session.add(model)
        db.session.commit()

        # First call: detects the failure, emails the admin, stamps an audit row.
        failed = ops_alerts.send_r2_mirror_failure_alert()
        assert failed == 1
        assert any(to == "ops-admin@example.com" for to, _ in sent)
        assert AuditLog.query.filter_by(event_type=ops_alerts.R2_ALERT_EVENT).count() == 1

        # Second call within 24h: deduped, no new email or stamp.
        sent.clear()
        assert ops_alerts.send_r2_mirror_failure_alert() == 0
        assert sent == []
        assert AuditLog.query.filter_by(event_type=ops_alerts.R2_ALERT_EVENT).count() == 1

        # A day later the alert re-arms.
        later = datetime.now(UTC) + timedelta(hours=25)
        assert ops_alerts.send_r2_mirror_failure_alert(now=later) == 1
        assert AuditLog.query.filter_by(event_type=ops_alerts.R2_ALERT_EVENT).count() == 2


def test_r2_mirror_failure_alert_noop_when_all_mirrored(app):
    import ops_alerts

    with app.app_context():
        # No models with r2_mirror_failed_at set -> nothing to alert on.
        assert ops_alerts.send_r2_mirror_failure_alert() == 0


def _flagged_model(app_obj, local_files: bool):
    import uuid as _uuid
    from models import Model3D, Paper, User, db

    user = User(email=f"r2retry-{_uuid.uuid4().hex[:6]}@example.com", username="R")
    user.set_password("password123")
    db.session.add(user)
    db.session.flush()
    paper = Paper(title="T", slug=f"r2r-{_uuid.uuid4().hex[:6]}", user_id=user.id, is_public=True)
    db.session.add(paper)
    db.session.flush()
    model = Model3D(
        id=str(_uuid.uuid4()), paper_id=paper.id, user_id=user.id,
        glb_path="x.glb", processing_status="ready",
        r2_mirror_failed_at=datetime.now(UTC).replace(tzinfo=None),
    )
    db.session.add(model)
    db.session.commit()
    if local_files:
        folder = os.path.join(app_obj.config["CONVERTED_FOLDER"], model.id)
        os.makedirs(folder, exist_ok=True)
        with open(os.path.join(folder, "model.glb"), "wb") as fh:
            fh.write(b"glb")
    return model


def test_failed_mirror_is_retried_and_alert_stops_after_recovery(app, monkeypatch):
    """A mirror that failed during a storage outage must not alert forever."""
    import ops_alerts
    from models import Model3D, db
    from services import r2_mirror

    uploads: list[str] = []
    monkeypatch.setattr(r2_mirror, "_is_enabled", lambda: True)
    monkeypatch.setattr(r2_mirror, "_upload_sync", lambda path, key: uploads.append(key) or True)

    with app.app_context():
        model = _flagged_model(app, local_files=True)
        assert ops_alerts.retry_failed_r2_mirrors() == 1
        assert uploads == [f"converted/{model.id}/model.glb"]
        assert db.session.get(Model3D, model.id).r2_mirror_failed_at is None
        assert ops_alerts.send_r2_mirror_failure_alert() == 0


def test_failed_mirror_retry_keeps_flag_when_upload_still_fails(app, monkeypatch):
    import ops_alerts
    from models import Model3D, db
    from services import r2_mirror

    monkeypatch.setattr(r2_mirror, "_is_enabled", lambda: True)
    monkeypatch.setattr(r2_mirror, "_upload_sync", lambda path, key: False)

    with app.app_context():
        model = _flagged_model(app, local_files=True)
        missing = _flagged_model(app, local_files=False)
        assert ops_alerts.retry_failed_r2_mirrors() == 0
        assert db.session.get(Model3D, model.id).r2_mirror_failed_at is not None
        assert db.session.get(Model3D, missing.id).r2_mirror_failed_at is not None


class _VersionedFakeClient:
    """B2-like bucket: every object key keeps all versions, and a plain
    DeleteObject only adds a hide (delete) marker, so space is not freed."""

    def __init__(self):
        self.versions = []  # dicts: Key, VersionId, IsLatest, Size, marker
        self.uploads = []
        self.aborted = []
        self._n = 0

    def put(self, key, size, marker=False):
        for v in self.versions:
            if v["Key"] == key:
                v["IsLatest"] = False
        self._n += 1
        self.versions.append({"Key": key, "VersionId": f"v{self._n}", "IsLatest": True, "Size": size, "marker": marker})

    def delete_object(self, Bucket, Key, VersionId=None):
        if VersionId is None:
            self.put(Key, 0, marker=True)
        else:
            self.versions = [v for v in self.versions if not (v["Key"] == Key and v["VersionId"] == VersionId)]

    def delete_objects(self, Bucket, Delete):
        for item in Delete["Objects"]:
            self.delete_object(Bucket, item["Key"], item.get("VersionId"))
        return {}

    def get_paginator(self, name):
        client = self

        class _P:
            def paginate(self, Bucket, Prefix=""):
                if name == "list_object_versions":
                    rows = [v for v in client.versions if v["Key"].startswith(Prefix)]
                    yield {
                        "Versions": [{k: v[k] for k in ("Key", "VersionId", "IsLatest", "Size")} for v in rows if not v["marker"]],
                        "DeleteMarkers": [{k: v[k] for k in ("Key", "VersionId", "IsLatest")} for v in rows if v["marker"]],
                    }
                else:
                    yield {"Uploads": [u for u in client.uploads if u["Key"].startswith(Prefix)]}

        return _P()

    def abort_multipart_upload(self, Bucket, Key, UploadId):
        self.aborted.append(UploadId)

    def keys(self):
        return sorted({v["Key"] for v in self.versions})


def test_mirror_delete_now_removes_every_version(monkeypatch):
    """B2 only hides a file on a plain DeleteObject: rotation must delete each
    version, or old backups keep filling the bucket."""
    fake = _VersionedFakeClient()
    fake.put("admin_backups/old.zip", 100)
    fake.put("admin_backups/old.zip", 120)
    fake.put("admin_backups/old.zip.keep", 5)
    monkeypatch.setattr(r2_mirror, "_get_client", lambda: fake)
    monkeypatch.setattr(r2_mirror, "_bucket", lambda: "b")
    r2_mirror.delete_all_versions("admin_backups/old.zip")
    assert fake.keys() == ["admin_backups/old.zip.keep"]


def test_purge_hidden_versions_frees_space(monkeypatch):
    from datetime import timedelta

    fake = _VersionedFakeClient()
    fake.put("admin_backups/a.zip", 1000)
    fake.delete_object("b", "admin_backups/a.zip")  # hidden: still billed
    fake.put("converted/m/model.glb", 300)
    fake.put("converted/m/model.glb", 200)  # replaced: v1 noncurrent
    now = datetime.now(UTC)
    fake.uploads = [
        {"Key": "admin_backups/b.zip", "UploadId": "stale", "Initiated": now - timedelta(days=2)},
        {"Key": "admin_backups/c.zip", "UploadId": "fresh", "Initiated": now},
    ]
    monkeypatch.setattr(r2_mirror, "_get_client", lambda: fake)
    monkeypatch.setattr(r2_mirror, "_bucket", lambda: "b")
    result = r2_mirror.purge_hidden_versions()
    assert result["deleted"] == 3
    assert result["freed_bytes"] == 1300
    assert result["live_bytes"] == 200
    assert fake.keys() == ["converted/m/model.glb"]
    assert fake.aborted == ["stale"]


def test_list_offsite_objects_returns_live_keys(monkeypatch):
    fake = _VersionedFakeClient()

    def paginator(name):
        class _P:
            def paginate(self, Bucket, Prefix=""):
                yield {"Contents": [{"Key": "admin_backups/a.zip", "LastModified": 1, "Size": 5}]}

        return _P()

    fake.get_paginator = paginator
    monkeypatch.setattr(r2_mirror, "_get_client", lambda: fake)
    monkeypatch.setattr(r2_mirror, "_bucket", lambda: "b")
    assert r2_mirror.list_offsite_objects("admin_backups/") == [
        {"Key": "admin_backups/a.zip", "LastModified": 1, "Size": 5}
    ]


def test_refused_upload_logs_the_providers_reason(tmp_path, monkeypatch, caplog):
    """Backblaze's 403 has no reason phrase; boto3 turns it into a closed connection."""
    import socketserver
    import threading

    from services import r2_mirror

    xml = b"<Error><Code>AccessDenied</Code><Message>storage cap exceeded</Message></Error>"

    class Refuse(socketserver.BaseRequestHandler):
        def handle(self):
            data = b""
            while b"\r\n\r\n" not in data:
                data += self.request.recv(65536)
            self.request.sendall(
                b"HTTP/1.1 403 \r\nStrict-Transport-Security: max-age=1\r\nContent-Type: application/xml\r\n"
                b"Content-Length: %d\r\nConnection: close\r\n\r\n" % len(xml) + xml
            )

    server = socketserver.ThreadingTCPServer(("127.0.0.1", 0), Refuse)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    monkeypatch.setenv("NO_PROXY", "127.0.0.1")
    monkeypatch.setenv("no_proxy", "127.0.0.1")
    monkeypatch.setenv("R2_ACCESS_KEY_ID", "a")
    monkeypatch.setenv("R2_SECRET_ACCESS_KEY", "b")
    monkeypatch.setenv("R2_ENDPOINT_URL", f"http://127.0.0.1:{server.server_address[1]}")
    r2_mirror._get_client.cache_clear()
    monkeypatch.setattr(r2_mirror, "_last_probe", [])
    source = tmp_path / "model.glb"
    source.write_bytes(b"glb")
    try:
        assert r2_mirror._upload_sync(str(source), "converted/m/model.glb") is False
        assert "storage cap exceeded" in caplog.text
        caplog.clear()
        assert r2_mirror._upload_sync(str(source), "converted/m/model.glb") is False
        assert "probe" not in caplog.text
    finally:
        r2_mirror._get_client.cache_clear()
        server.shutdown()
        server.server_close()
