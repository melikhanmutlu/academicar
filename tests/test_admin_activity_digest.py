"""Admin e-mail digest of new sign-ups and model uploads (worker, rate-limited)."""
import uuid
from datetime import UTC, datetime, timedelta

import ops_alerts
from models import AuditLog, Model3D, Paper, User, db


def _patch_mail(monkeypatch):
    sent = []
    from utils import email as email_mod

    monkeypatch.setattr(email_mod, "send_email", lambda to, subject, body: sent.append((to, subject, body)) or True)
    return sent


def _user(email, admin=False, verified=False):
    u = User(email=email, username=email.split("@")[0], is_admin=admin)
    u.set_password("password123")
    if verified:
        u.email_verified_at = datetime.now(UTC).replace(tzinfo=None)
    db.session.add(u)
    db.session.flush()
    return u


def _model(owner, name):
    paper = Paper(title="P", slug=f"dg-{uuid.uuid4().hex[:8]}", user_id=owner.id)
    db.session.add(paper)
    db.session.flush()
    m = Model3D(id=str(uuid.uuid4()), paper_id=paper.id, user_id=owner.id, glb_path="x.glb",
                display_name=name, source_format="stl", processing_status="queued")
    db.session.add(m)
    return m


def test_digest_baseline_then_batches_and_rate_limits(app, monkeypatch):
    sent = _patch_mail(monkeypatch)
    with app.app_context():
        admin = _user("boss@example.com", admin=True, verified=True)
        _model(admin, "Admin own upload (old)")
        db.session.commit()
        start = datetime.now(UTC)

        # First run only records the starting point: no mail about history.
        assert ops_alerts.send_admin_activity_digest(now=start) == 0
        assert sent == []

        member = _user("new@example.com", verified=True)
        _user("bot@example.com")
        _model(member, "Femur scan")
        _model(admin, "Admin upload")  # admins' own uploads are skipped
        db.session.commit()

        # Within the interval: nothing is sent yet, items wait for the next mail.
        assert ops_alerts.send_admin_activity_digest(now=start + timedelta(minutes=10)) == 0
        assert sent == []

        later = datetime.now(UTC) + timedelta(minutes=61)
        assert ops_alerts.send_admin_activity_digest(now=later) == 3
        recipients = {to for to, _, _ in sent}
        assert "boss@example.com" in recipients
        _, subject, body = sent[0]
        assert "2 yeni üye" in subject and "1 yeni model" in subject
        assert "bot@example.com" in body and "[onaysız]" in body
        assert "Femur scan" in body and "Admin upload" not in body

        # Nothing new since the last mail -> no mail.
        sent.clear()
        assert ops_alerts.send_admin_activity_digest(now=later + timedelta(minutes=120)) == 0
        assert sent == []
        assert AuditLog.query.filter_by(event_type=ops_alerts.ADMIN_DIGEST_EVENT).count() == 2


def test_digest_can_be_disabled(app, monkeypatch):
    sent = _patch_mail(monkeypatch)
    monkeypatch.setenv("ADMIN_ACTIVITY_EMAILS", "0")
    with app.app_context():
        assert ops_alerts.send_admin_activity_digest() == 0
        assert AuditLog.query.filter_by(event_type=ops_alerts.ADMIN_DIGEST_EVENT).count() == 0
    assert sent == []
