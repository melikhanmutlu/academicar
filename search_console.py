"""Daily Google Search Console totals for the admin Traffic page.

The worker (``refresh_search_console``) asks the Search Analytics API for the
site's daily clicks, impressions and average position and keeps them in
``SearchConsoleDay``, so the Traffic page can set Google's own numbers beside
the page views it records. Needs a service account with access to the
property: its JSON key in ``GSC_SERVICE_ACCOUNT_JSON`` (raw or base64) and the
property in ``GSC_SITE_URL``. Without them nothing is fetched.
"""

from __future__ import annotations

import base64
import json
import time
from datetime import UTC, date, datetime, timedelta
from urllib.parse import quote

import requests
from flask import current_app
from sqlalchemy import func

from models import SearchConsoleDay, db

SCOPE = "https://www.googleapis.com/auth/webmasters.readonly"
TOKEN_URL = "https://oauth2.googleapis.com/token"
QUERY_URL = "https://searchconsole.googleapis.com/webmasters/v3/sites/{site}/searchAnalytics/query"
FIRST_FETCH_DAYS = 400  # the API keeps 16 months
REFETCH_DAYS = 5  # Google revises the last few days
MIN_INTERVAL = timedelta(hours=6)


def _credentials() -> dict | None:
    raw = (current_app.config.get("GSC_SERVICE_ACCOUNT_JSON") or "").strip()
    if not raw:
        return None
    try:
        info = json.loads(raw if raw.startswith("{") else base64.b64decode(raw).decode())
    except (ValueError, UnicodeDecodeError):
        current_app.logger.error("GSC_SERVICE_ACCOUNT_JSON is not a service-account JSON key")
        return None
    return info if info.get("client_email") and info.get("private_key") else None


def is_configured() -> bool:
    return _credentials() is not None


def _access_token(info: dict) -> str:
    from authlib.jose import jwt

    now = int(time.time())
    assertion = jwt.encode(
        {"alg": "RS256", "typ": "JWT"},
        {"iss": info["client_email"], "scope": SCOPE, "aud": TOKEN_URL, "iat": now, "exp": now + 3600},
        info["private_key"],
    )
    response = requests.post(
        TOKEN_URL,
        data={"grant_type": "urn:ietf:params:oauth:grant-type:jwt-bearer", "assertion": assertion},
        timeout=20,
    )
    response.raise_for_status()
    return response.json()["access_token"]


def refresh_search_console(now: datetime | None = None) -> int:
    """Store the missing and the last few days (worker only). Returns rows written."""
    info = _credentials()
    if info is None:
        return 0
    now = now or datetime.now(UTC)
    last_fetch = db.session.query(func.max(SearchConsoleDay.fetched_at)).scalar()
    if last_fetch and now.replace(tzinfo=None) - last_fetch < MIN_INTERVAL:
        return 0
    newest = db.session.query(func.max(SearchConsoleDay.day)).scalar()
    end = now.date() - timedelta(days=1)
    start = (newest - timedelta(days=REFETCH_DAYS)) if newest else end - timedelta(days=FIRST_FETCH_DAYS)
    site = current_app.config.get("GSC_SITE_URL") or "https://academicar.com/"
    response = requests.post(
        QUERY_URL.format(site=quote(site, safe="")),
        headers={"Authorization": f"Bearer {_access_token(info)}"},
        json={"startDate": start.isoformat(), "endDate": end.isoformat(), "dimensions": ["date"], "rowLimit": 1000},
        timeout=30,
    )
    response.raise_for_status()
    fetched_at = now.replace(tzinfo=None)
    written = 0
    for row in response.json().get("rows", []):
        day = date.fromisoformat(row["keys"][0])
        record = db.session.get(SearchConsoleDay, day) or SearchConsoleDay(day=day)
        record.clicks = int(row.get("clicks") or 0)
        record.impressions = int(row.get("impressions") or 0)
        record.position = round(float(row.get("position") or 0), 1)
        record.fetched_at = fetched_at
        db.session.add(record)
        written += 1
    if not written:  # remember the attempt, so an empty answer is not asked again every hour
        record = db.session.get(SearchConsoleDay, end) or SearchConsoleDay(day=end, clicks=0, impressions=0)
        record.fetched_at = fetched_at
        db.session.add(record)
    db.session.commit()
    return written


def search_console_summary(first_day: date, last_day: date, google_visits_by_day: dict) -> dict | None:
    """Google's totals for the period, beside the Google visits the site recorded on the same days."""
    rows = (
        SearchConsoleDay.query.filter(SearchConsoleDay.day >= first_day, SearchConsoleDay.day <= last_day)
        .order_by(SearchConsoleDay.day)
        .all()
    )
    if not rows and not is_configured():
        return None
    clicks = sum(r.clicks for r in rows)
    impressions = sum(r.impressions for r in rows)
    weighted = sum((r.position or 0) * r.impressions for r in rows)
    covered = [r.day for r in rows if r.impressions or r.clicks]
    last = max(covered) if covered else None
    # Compare only days Google has reported, since its data arrives 2-3 days late.
    google_visits = sum(v for d, v in google_visits_by_day.items() if last and first_day <= d <= last)
    return {
        "configured": is_configured(),
        "clicks": clicks,
        "impressions": impressions,
        "ctr": round(clicks / impressions * 100, 1) if impressions else None,
        "position": round(weighted / impressions, 1) if impressions else None,
        "last_day": last,
        "google_visits": google_visits,
        "fetched_at": max((r.fetched_at for r in rows if r.fetched_at), default=None),
    }
