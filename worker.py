"""AcademicAR conversion worker entry point.

Production web services only enqueue ConversionJob rows. This process polls
the database and performs CPU/RAM-heavy 3D conversion work in an isolated
Railway/VPS service.
"""

from __future__ import annotations

import os
import time

from app import (
    create_app,
    process_next_attachment_preview,
    run_next_conversion_job,
    run_scheduled_backups,
    sweep_orphaned_temp_artifacts,
    warn_if_storage_low,
)
from geoip import refresh_geoip_databases
from search_console import refresh_search_console
from talk_import import read_next_insert
from talk_templates import read_next_template


def main() -> None:
    app = create_app()
    interval = float(os.environ.get("WORKER_POLL_INTERVAL", "2"))
    # Monthly institution usage reports piggyback on the worker (email +
    # aggregate queries stay out of web requests). The check itself is cheap
    # and internally once-per-calendar-month, so a coarse timer suffices.
    report_check_interval = float(os.environ.get("INSTITUTION_REPORT_CHECK_INTERVAL", "900"))
    last_report_check = 0.0
    backup_check_interval = float(app.config.get("BACKUP_CHECK_INTERVAL_SECONDS", 60))
    last_backup_check = 0.0
    # Hourly housekeeping (also at startup): sweep scratch files a dead worker
    # left behind and warn when the storage volume is nearly full.
    maintenance_interval = float(os.environ.get("WORKER_MAINTENANCE_INTERVAL", "3600"))
    last_maintenance = float("-inf")
    # Automatic views/videos are no longer generated; remove the ones already made.
    try:
        with app.app_context():
            from model_media import purge_auto_media

            purged = purge_auto_media()
        if purged:
            app.logger.info("Removed %d automatic media files.", purged)
    except Exception:
        app.logger.exception("Could not purge the automatic media")
    app.logger.info("AcademicAR worker booted. Polling conversion_jobs every %.1fs.", interval)
    while True:
        try:
            processed = run_next_conversion_job(app)
        except Exception:
            app.logger.exception("Unexpected error in conversion job processing")
            processed = False
        if not processed:
            # PowerPoint -> PDF previews for project materials (LibreOffice can
            # take minutes, so it never runs inside a web request).
            try:
                processed = process_next_attachment_preview(app)
            except Exception:
                app.logger.exception("Unexpected error in presentation preview processing")
                processed = False
        if not processed:
            try:
                processed = read_next_insert(app) or read_next_template(app)
            except Exception:
                app.logger.exception("Unexpected error in reading slides for a presentation")
                processed = False
        if time.monotonic() - last_report_check >= report_check_interval:
            last_report_check = time.monotonic()
            try:
                with app.app_context():
                    from institutions import (
                        send_contract_renewal_reminders,
                        send_monthly_institution_reports,
                    )

                    count = send_monthly_institution_reports()
                    if count:
                        app.logger.info("Sent monthly usage reports for %d institution(s).", count)
                    reminded = send_contract_renewal_reminders()
                    if reminded:
                        app.logger.info("Sent renewal reminders for %d institution(s).", reminded)
            except Exception:
                app.logger.exception("Unexpected error in institution usage reports")
            try:
                with app.app_context():
                    from ops_alerts import retry_failed_r2_mirrors, send_r2_mirror_failure_alert

                    try:
                        from app import purge_offsite_space

                        purge_offsite_space()
                    except Exception:
                        app.logger.exception("Offsite bucket purge failed")
                    recovered = retry_failed_r2_mirrors()
                    if recovered:
                        app.logger.info("R2 mirror retry recovered %d model(s).", recovered)
                    failed = send_r2_mirror_failure_alert()
                    if failed:
                        app.logger.warning("R2 mirror failure alert sent for %d model(s).", failed)
                    from app import retry_unmirrored_backups
                    from ops_alerts import send_backup_mirror_failure_alert

                    uploaded = retry_unmirrored_backups(app)
                    if uploaded:
                        app.logger.info("Backup mirror retry uploaded %d archive(s).", uploaded)
                    pending = send_backup_mirror_failure_alert()
                    if pending:
                        app.logger.warning("Backup mirror failure alert sent for %d archive(s).", pending)
            except Exception:
                app.logger.exception("Unexpected error in R2 mirror failure alert")
            try:
                with app.app_context():
                    from ops_alerts import send_admin_activity_digest

                    digest = send_admin_activity_digest()
                    if digest:
                        app.logger.info("Admin activity digest sent for %d new item(s).", digest)
            except Exception:
                app.logger.exception("Unexpected error in admin activity digest")
            try:
                with app.app_context():
                    from lifecycle import send_monthly_impact_reports

                    impact = send_monthly_impact_reports()
                    if impact:
                        app.logger.info("Sent %d monthly impact report(s).", impact)
            except Exception:
                app.logger.exception("Unexpected error in monthly impact reports")
            try:
                with app.app_context():
                    from lifecycle import send_model_renewal_reminders

                    reminders = send_model_renewal_reminders()
                    if reminders:
                        app.logger.info("Sent %d model renewal reminder(s).", reminders)
            except Exception:
                app.logger.exception("Unexpected error in model renewal reminders")
        if time.monotonic() - last_maintenance >= maintenance_interval:
            last_maintenance = time.monotonic()
            try:
                with app.app_context():
                    sweep_orphaned_temp_artifacts(app)
            except Exception:
                app.logger.exception("Unexpected error sweeping temp artifacts")
            try:
                with app.app_context():
                    warn_if_storage_low(app)
            except Exception:
                app.logger.exception("Unexpected error checking storage space")
            try:
                with app.app_context():
                    refresh_geoip_databases()
            except Exception:
                app.logger.exception("Unexpected error updating the GeoIP databases")
            try:
                with app.app_context():
                    refresh_search_console()
            except Exception:
                app.logger.exception("Unexpected error fetching Search Console totals")
        if not processed and time.monotonic() - last_backup_check >= backup_check_interval:
            # Daily archive + manual "Create backup now" requests (zipping the
            # database and every stored file must stay out of web requests).
            last_backup_check = time.monotonic()
            try:
                with app.app_context():
                    created = run_scheduled_backups(app)
                if created:
                    app.logger.info("Backup archive created: %s", created)
            except Exception:
                app.logger.exception("Unexpected error in scheduled backups")
        if processed:
            continue
        time.sleep(interval)


if __name__ == "__main__":
    main()
