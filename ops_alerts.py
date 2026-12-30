"""Operational alerts emailed from the worker loop (never a web request).

The admin storage page already *surfaces* durable-storage (R2) mirror failures,
but that is pull-only: someone has to open the page. This module makes the
signal push: when models are left un-mirrored, admins are emailed once per day
so a silent, compounding data-durability problem cannot hide behind an
unvisited dashboard.
"""
from __future__ import annotations

import logging
import os
from datetime import UTC, datetime, timedelta

from flask import current_app
from sqlalchemy import or_

from models import AuditLog, Model3D, Paper, User, db

logger = logging.getLogger(__name__)

R2_ALERT_EVENT = "r2_mirror_alert_sent"
BACKUP_MIRROR_ALERT_EVENT = "backup_mirror_alert_sent"


def _admin_recipients() -> list[str]:
    """Configured admin emails (ADMIN_EMAILS) plus every is_admin user."""
    emails: set[str] = set()
    source = current_app.config.get("ADMIN_EMAILS", [])
    if isinstance(source, str):
        source = source.split(",")
    for entry in source:
        cleaned = str(entry).strip().lower()
        if cleaned:
            emails.add(cleaned)
    for user in User.query.filter(User.is_admin.is_(True)).all():
        if user.email:
            emails.add(user.email.strip().lower())
    return sorted(emails)


def _alerted_within(now: datetime, hours: int = 24, event_type: str = R2_ALERT_EVENT) -> bool:
    cutoff = (now - timedelta(hours=hours)).replace(tzinfo=None)
    return (
        AuditLog.query.filter(
            AuditLog.event_type == event_type,
            AuditLog.timestamp >= cutoff,
        ).first()
        is not None
    )


def _live_model_filter():
    """Same scope as the admin storage page: models whose project isn't deleted."""
    return Model3D.paper.has(or_(Paper.status.is_(None), Paper.status != "deleted"))


def retry_failed_r2_mirrors(limit: int = 5) -> int:
    """Re-upload flagged models whose files are still on the local volume.

    A mirror can fail during a short storage-provider outage; without a retry
    the flag (and the daily alert) stays forever even after R2 recovers.
    Returns the number of models whose flag was cleared.
    """
    from services.r2_mirror import _is_enabled, mirror_directory_sync

    if not _is_enabled():
        return 0
    converted = current_app.config["CONVERTED_FOLDER"]
    flagged = (
        Model3D.query.filter(Model3D.r2_mirror_failed_at.isnot(None), _live_model_filter())
        .order_by(Model3D.r2_mirror_failed_at.asc())
        .limit(limit)
        .all()
    )
    cleared = 0
    for model in flagged:
        local_dir = os.path.join(converted, model.id)
        if not os.path.isdir(local_dir):
            continue
        if mirror_directory_sync(local_dir, f"converted/{model.id}"):
            model.r2_mirror_failed_at = None
            db.session.add(AuditLog(event_type="r2_mirror_auto_retried", resource_id=model.id))
            cleared += 1
        else:
            model.r2_mirror_failed_at = datetime.now(UTC)
    db.session.commit()
    return cleared


def send_r2_mirror_failure_alert(now: datetime | None = None, min_failures: int = 1) -> int:
    """Email admins when models have unresolved R2 mirror failures.

    At most one alert per 24 hours (deduped via an AuditLog stamp). Returns the
    number of failed models that triggered an alert, or 0 when nothing was sent
    (below threshold or already alerted). The stamp is written before mail is
    attempted so a mail-backend outage cannot re-alert every poll cycle.
    """
    from utils.email import send_email

    now = now or datetime.now(UTC)
    failed = Model3D.query.filter(
        Model3D.r2_mirror_failed_at.isnot(None), _live_model_filter()
    ).count()
    if failed < max(1, min_failures):
        return 0
    if _alerted_within(now):
        return 0

    recipients = _admin_recipients()
    db.session.add(
        AuditLog(
            event_type=R2_ALERT_EVENT,
            details={"failed": failed, "recipients": len(recipients)},
        )
    )
    db.session.commit()

    if not recipients:
        logger.warning("R2 mirror alert: %d failed model(s) but no admin recipients configured", failed)
        return failed

    subject = f"AcademicAR: {failed} model(s) failed to mirror to durable storage"
    body = (
        f"{failed} model file set(s) could not be mirrored to durable object "
        "storage (R2) and currently exist only on the ephemeral local volume.\n\n"
        "If the local volume is recycled before these are re-mirrored, the files "
        "are lost. Review them under Admin → Storage and re-run the mirror.\n\n"
        "This is an automated once-daily alert from the AcademicAR worker."
    )
    for recipient in recipients:
        try:
            send_email(recipient, subject, body)
        except Exception:
            logger.exception("R2 mirror alert email failed for %s", recipient)
    return failed


def send_backup_mirror_failure_alert(now: datetime | None = None) -> int:
    """Email admins when backup archives are still missing from the offsite
    mirror after the worker's retry. At most one alert per 24 hours. Returns
    the number of archives alerted about (0 when nothing was sent)."""
    from app import unmirrored_backup_archives
    from utils.email import send_email

    now = now or datetime.now(UTC)
    pending = unmirrored_backup_archives(current_app)
    if not pending or _alerted_within(now, event_type=BACKUP_MIRROR_ALERT_EVENT):
        return 0
    recipients = _admin_recipients()
    db.session.add(
        AuditLog(
            event_type=BACKUP_MIRROR_ALERT_EVENT,
            details={"pending": len(pending), "recipients": len(recipients)},
        )
    )
    db.session.commit()
    subject = f"AcademicAR: {len(pending)} backup archive(s) not in offsite storage"
    body = (
        f"{len(pending)} backup archive(s) could not be uploaded to the offsite "
        "mirror and exist only on the server volume:\n\n"
        + "\n".join(f"  - {name}" for name in pending)
        + "\n\nThe worker keeps them on the volume and retries the upload every "
        "15 minutes. If this alert repeats, check the storage provider.\n\n"
        "This is an automated once-daily alert from the AcademicAR worker."
    )
    for recipient in recipients:
        try:
            send_email(recipient, subject, body)
        except Exception:
            logger.exception("Backup mirror alert email failed for %s", recipient)
    return len(pending)


ADMIN_DIGEST_EVENT = "admin_activity_digest_sent"
_DIGEST_LIST_LIMIT = 25


def _digest_disabled() -> bool:
    return os.environ.get("ADMIN_ACTIVITY_EMAILS", "1").strip().lower() in {"0", "false", "no", "off"}


def send_admin_activity_digest(now: datetime | None = None) -> int:
    """Email admins a summary of new sign-ups and model uploads.

    Bundled into one mail at most every ``ADMIN_DIGEST_INTERVAL_MINUTES``
    (default 60) so a bot sign-up wave cannot flood the inbox. The first run
    only sets the starting point (no mail about older history). Uploads by
    admins are left out. Returns the number of new items mailed, else 0.
    """
    from url_helpers import public_url
    from utils.email import send_email

    if _digest_disabled():
        return 0
    now_naive = (now or datetime.now(UTC)).replace(tzinfo=None)
    interval = max(1, int(os.environ.get("ADMIN_DIGEST_INTERVAL_MINUTES", "60") or 60))

    last = (
        AuditLog.query.filter(AuditLog.event_type == ADMIN_DIGEST_EVENT)
        .order_by(AuditLog.timestamp.desc())
        .first()
    )
    if last is None:
        db.session.add(AuditLog(event_type=ADMIN_DIGEST_EVENT, details={"until": now_naive.isoformat(), "items": 0}))
        db.session.commit()
        return 0
    if last.timestamp and now_naive - last.timestamp < timedelta(minutes=interval):
        return 0
    try:
        since = datetime.fromisoformat((last.details or {}).get("until") or "")
    except ValueError:
        since = last.timestamp

    users = (
        User.query.filter(User.created_at > since, User.created_at <= now_naive)
        .order_by(User.created_at.asc())
        .all()
    )
    models = (
        db.session.query(Model3D, User.email)
        .join(User, Model3D.user_id == User.id)
        .filter(
            Model3D.created_at > since,
            Model3D.created_at <= now_naive,
            User.is_admin.isnot(True),
        )
        .order_by(Model3D.created_at.asc())
        .all()
    )
    if not users and not models:
        return 0

    recipients = _admin_recipients()
    db.session.add(
        AuditLog(
            event_type=ADMIN_DIGEST_EVENT,
            details={"until": now_naive.isoformat(), "users": len(users), "models": len(models), "recipients": len(recipients)},
        )
    )
    db.session.commit()
    if not recipients:
        logger.warning("Admin activity digest: no admin recipients configured")
        return len(users) + len(models)

    unverified = sum(1 for u in users if not u.email_verified_at)
    parts = []
    if users:
        parts.append(f"{len(users)} yeni üye")
    if models:
        parts.append(f"{len(models)} yeni model")
    subject = "AcademicAR: " + ", ".join(parts)

    lines: list[str] = []
    if users:
        lines.append(f"YENİ ÜYELER ({len(users)}, {unverified} tanesi e-postasını henüz onaylamadı)")
        for u in users[:_DIGEST_LIST_LIMIT]:
            mark = "" if u.email_verified_at else "  [onaysız]"
            lines.append(f"- {u.created_at:%d.%m %H:%M} UTC  {u.email}  ({u.username}){mark}")
        if len(users) > _DIGEST_LIST_LIMIT:
            lines.append(f"... ve {len(users) - _DIGEST_LIST_LIMIT} üye daha")
        lines.append(f"Üyeler: {public_url('admin_dashboard', admin_page='users')}")
        lines.append("")
    if models:
        lines.append(f"YENİ MODELLER ({len(models)})")
        for m, owner in models[:_DIGEST_LIST_LIMIT]:
            name = m.display_name or m.original_filename or m.id
            fmt = (m.source_format or "").upper()
            lines.append(f"- {m.created_at:%d.%m %H:%M} UTC  {name} [{fmt}]  {owner}  ({m.processing_status})")
        if len(models) > _DIGEST_LIST_LIMIT:
            lines.append(f"... ve {len(models) - _DIGEST_LIST_LIMIT} model daha")
        lines.append(f"Modeller: {public_url('admin_dashboard', admin_page='models')}")
        lines.append("")
    lines.append(
        f"Bu özet en fazla {interval} dakikada bir gönderilir. "
        "Kapatmak için Railway'de ADMIN_ACTIVITY_EMAILS=0 ayarlayın."
    )
    body = "\n".join(lines)
    for recipient in recipients:
        try:
            send_email(recipient, subject, body)
        except Exception:
            logger.exception("Admin activity digest email failed for %s", recipient)
    return len(users) + len(models)
