"""Best-effort Cloudflare R2 mirror.

Uploads local files to an S3-compatible R2 bucket after each write.
If R2 env vars are not set, every call is a silent no-op.
Mirror failures never block the caller.
"""

import logging
import os
import threading
import time
from datetime import UTC, datetime, timedelta
from concurrent.futures import ThreadPoolExecutor
from functools import lru_cache

from utils.page_cache import drop_page_cache

logger = logging.getLogger(__name__)

# Bounded pool for async ("best-effort") mirrors so a many-file model can no
# longer spawn dozens of unbounded daemon threads against R2. The executor also
# joins its workers at interpreter exit, so a clean shutdown waits for in-flight
# uploads instead of silently dropping them the way bare daemon threads did.
_executor: ThreadPoolExecutor | None = None
_executor_lock = threading.Lock()


def _get_executor() -> ThreadPoolExecutor:
    global _executor
    if _executor is None:
        with _executor_lock:
            if _executor is None:
                _executor = ThreadPoolExecutor(max_workers=4, thread_name_prefix="r2-mirror")
    return _executor


@lru_cache(maxsize=1)
def _get_client():
    access_key = os.environ.get("R2_ACCESS_KEY_ID")
    secret_key = os.environ.get("R2_SECRET_ACCESS_KEY")
    if not all([access_key, secret_key]):
        return None
    # Endpoint override (Backblaze B2 or any S3-compatible provider). When unset,
    # fall back to the Cloudflare R2 endpoint derived from the account id.
    endpoint = os.environ.get("R2_ENDPOINT_URL")
    if not endpoint:
        account_id = os.environ.get("R2_ACCOUNT_ID")
        if not account_id:
            return None
        endpoint = f"https://{account_id}.r2.cloudflarestorage.com"
    region = os.environ.get("R2_REGION", "auto")
    import boto3
    from botocore.config import Config

    return boto3.client(
        "s3",
        endpoint_url=endpoint,
        aws_access_key_id=access_key,
        aws_secret_access_key=secret_key,
        region_name=region,
        # A stalled connection to the provider must fail, not hang the worker
        # (uploads run synchronously in its loop).
        config=Config(
            connect_timeout=20,
            read_timeout=120,
            retries={"max_attempts": 3, "mode": "standard"},
            tcp_keepalive=True,
        ),
    )


def _is_enabled() -> bool:
    return _get_client() is not None


def _bucket() -> str:
    return os.environ.get("R2_BUCKET_NAME", "academicar-backup")


_PROBE_KEY = "upload_probe"
_PROBE_INTERVAL_SECONDS = 15 * 60
_last_probe: list[float] = []


def _drop_expect_header(params, **_kwargs) -> None:
    params["headers"].pop("Expect", None)


def _log_refusal_reason() -> None:
    """Log why the provider refuses uploads (at most every 15 minutes).

    Backblaze answers a refused upload with "HTTP/1.1 403 " (no reason phrase).
    With the "Expect: 100-continue" header boto3 sends, botocore cannot parse
    that and reports ConnectionClosedError, hiding the message (for example
    which cap is exceeded). A one-byte upload without that header shows it."""
    now = time.monotonic()
    if _last_probe and now - _last_probe[0] < _PROBE_INTERVAL_SECONDS:
        return
    _last_probe[:] = [now]
    client = _get_client()
    events = client.meta.events
    events.register_last("before-call.s3", _drop_expect_header, unique_id="mirror-probe")
    try:
        client.put_object(Bucket=_bucket(), Key=_PROBE_KEY, Body=b"x")
        logger.warning("R2 mirror probe: a one-byte upload is accepted, so the provider does not refuse every upload")
        delete_all_versions(_PROBE_KEY)
    except Exception as error:
        logger.warning("R2 mirror probe: upload refused: %s", error)
    finally:
        events.unregister("before-call.s3", unique_id="mirror-probe")


def _upload_sync(local_path: str, r2_key: str) -> bool:
    """Upload one file. Returns True on success, False if disabled or it failed."""
    try:
        client = _get_client()
        if client is None:
            return False
        client.upload_file(local_path, _bucket(), r2_key)
        drop_page_cache(local_path)
        logger.info("R2 mirror: %s -> %s", r2_key, _bucket())
        return True
    except Exception:
        logger.warning("R2 mirror failed: %s", r2_key, exc_info=True)
        try:
            _log_refusal_reason()
        except Exception:
            logger.warning("R2 mirror probe failed", exc_info=True)
        return False


def mirror_file(local_path: str, r2_key: str) -> None:
    """Async best-effort mirror for request paths (never blocks the caller)."""
    if not _is_enabled() or not os.path.isfile(local_path):
        return
    _get_executor().submit(_upload_sync, local_path, r2_key)


def mirror_file_sync(local_path: str, r2_key: str) -> bool:
    """Synchronous mirror for batch jobs / scripts that exit right after.

    Returns True when the file is on R2 (or there is nothing to do because the
    mirror is disabled or the file is absent), False only when an enabled mirror
    failed to upload an existing file. Use this instead of ``mirror_file`` when
    the process may terminate before a daemon upload thread finishes."""
    if not _is_enabled() or not os.path.isfile(local_path):
        return True
    return _upload_sync(local_path, r2_key)


def mirror_directory(local_dir: str, r2_prefix: str) -> None:
    if not _is_enabled() or not os.path.isdir(local_dir):
        return
    for root, _, files in os.walk(local_dir):
        for fname in files:
            file_path = os.path.join(root, fname)
            rel = os.path.relpath(file_path, local_dir)
            r2_key = f"{r2_prefix}/{rel}".replace("\\", "/")
            mirror_file(file_path, r2_key)


def mirror_directory_sync(local_dir: str, r2_prefix: str) -> bool:
    """Synchronous directory mirror for batch/worker contexts that must not
    leave uploads in flight when the process exits. Returns True when every file
    reached R2 (or the mirror is disabled), False if an enabled upload failed."""
    if not _is_enabled() or not os.path.isdir(local_dir):
        return True
    ok = True
    for root, _, files in os.walk(local_dir):
        for fname in files:
            file_path = os.path.join(root, fname)
            rel = os.path.relpath(file_path, local_dir)
            r2_key = f"{r2_prefix}/{rel}".replace("\\", "/")
            if not _upload_sync(file_path, r2_key):
                ok = False
    return ok


def _delete_versions(client, rows: list[dict]) -> None:
    """Delete exact object versions (and delete markers), 1000 per request."""
    for start in range(0, len(rows), 1000):
        batch = [{"Key": row["Key"], "VersionId": row["VersionId"]} for row in rows[start : start + 1000]]
        client.delete_objects(Bucket=_bucket(), Delete={"Objects": batch, "Quiet": True})


def delete_all_versions(r2_key: str) -> None:
    """Really delete ``r2_key``. Backblaze B2 keeps every version, and a plain
    DeleteObject only hides the file (it keeps taking up, and being billed
    for, space), so each version and hide marker is deleted by its id. A key
    ending in "/" deletes everything in that folder."""
    is_folder = r2_key.endswith("/")
    client = _get_client()
    if client is None:
        return
    rows = []
    for page in client.get_paginator("list_object_versions").paginate(Bucket=_bucket(), Prefix=r2_key):
        rows += [row for row in page.get("Versions", []) + page.get("DeleteMarkers", []) if is_folder or row["Key"] == r2_key]
    if rows:
        _delete_versions(client, rows)
    elif not is_folder:
        client.delete_object(Bucket=_bucket(), Key=r2_key)


def list_offsite_objects(prefix: str) -> list[dict]:
    """Live objects under ``prefix`` (Key, LastModified, Size). Raises when
    the provider cannot be reached, so callers can tell that apart from an
    empty bucket."""
    client = _get_client()
    if client is None:
        return []
    rows = []
    for page in client.get_paginator("list_objects_v2").paginate(Bucket=_bucket(), Prefix=prefix):
        rows += [{k: row.get(k) for k in ("Key", "LastModified", "Size")} for row in page.get("Contents", [])]
    return rows


STALE_MULTIPART_SECONDS = 24 * 3600


def purge_hidden_versions(prefix: str = "") -> dict:
    """Free the space that hidden files, older versions of overwritten files
    and abandoned multipart uploads still take up in the bucket (B2 keeps them
    all by default). Only the latest version of each live file stays. Returns
    counts and the bytes freed / still live."""
    client = _get_client()
    if client is None:
        return {"deleted": 0, "freed_bytes": 0, "live_bytes": 0, "aborted_uploads": 0}
    doomed, freed, live = [], 0, 0
    for page in client.get_paginator("list_object_versions").paginate(Bucket=_bucket(), Prefix=prefix):
        hidden = {row["Key"] for row in page.get("DeleteMarkers", []) if row.get("IsLatest")}
        doomed += page.get("DeleteMarkers", [])
        for row in page.get("Versions", []):
            if row.get("IsLatest") and row["Key"] not in hidden:
                live += int(row.get("Size") or 0)
            else:
                doomed.append(row)
                freed += int(row.get("Size") or 0)
    if doomed:
        _delete_versions(client, doomed)
    aborted = 0
    cutoff = datetime.now(UTC) - timedelta(seconds=STALE_MULTIPART_SECONDS)
    for page in client.get_paginator("list_multipart_uploads").paginate(Bucket=_bucket(), Prefix=prefix):
        for upload in page.get("Uploads", []):
            if upload.get("Initiated") and upload["Initiated"] < cutoff:
                client.abort_multipart_upload(Bucket=_bucket(), Key=upload["Key"], UploadId=upload["UploadId"])
                aborted += 1
    logger.info(
        "R2 mirror purge: %d hidden/old version(s) deleted (%.1f MB freed), %d stale upload(s) aborted; %.1f MB live",
        len(doomed), freed / 1e6, aborted, live / 1e6,
    )
    return {"deleted": len(doomed), "freed_bytes": freed, "live_bytes": live, "aborted_uploads": aborted}


def mirror_delete(r2_key: str) -> None:
    if not _is_enabled():
        return

    def _delete():
        try:
            delete_all_versions(r2_key)
            logger.info("R2 mirror deleted: %s", r2_key)
        except Exception:
            logger.warning("R2 mirror delete failed: %s", r2_key, exc_info=True)

    t = threading.Thread(target=_delete, daemon=True)
    t.start()


def restore_file(local_path: str, r2_key: str) -> bool:
    """Download ``r2_key`` from R2 to ``local_path`` (atomic via a temp file).

    Synchronous on purpose: callers need the bytes present before serving.
    Returns True on success, False if R2 is disabled or the object is missing.
    """
    if not _is_enabled():
        return False
    client = _get_client()
    if client is None:
        return False
    # Per-process+thread temp name so concurrent restores of the same key never
    # download into a shared file and corrupt/truncate each other before os.replace.
    tmp = f"{local_path}.r2restore.{os.getpid()}.{threading.get_ident()}"
    try:
        os.makedirs(os.path.dirname(local_path) or ".", exist_ok=True)
        client.download_file(_bucket(), r2_key, tmp)
        os.replace(tmp, local_path)
        logger.info("R2 restore: %s <- %s", local_path, r2_key)
        return True
    except Exception:
        logger.warning("R2 restore failed: %s", r2_key, exc_info=True)
        try:
            if os.path.exists(tmp):
                os.remove(tmp)
        except OSError:
            pass
        return False


def ensure_local(local_path: str, r2_key: str) -> bool:
    """Make sure ``local_path`` exists, restoring it from the R2 mirror when the
    local copy is missing (e.g. after an ephemeral Railway volume is recycled).

    Returns True if the file is present locally afterwards. A no-op that returns
    True when the file already exists, and False when R2 is unavailable.
    """
    if os.path.isfile(local_path):
        return True
    return restore_file(local_path, r2_key)

