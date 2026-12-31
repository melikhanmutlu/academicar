"""Country, city and network type of a visitor's IP, for the admin Traffic page.

Uses DB-IP's free "IP to City Lite" and "IP to ASN Lite" databases (CC BY 4.0,
https://db-ip.com), which the worker downloads once a month into
``GEOIP_FOLDER`` (``refresh_geoip_databases``). The IP is only looked up, never
stored. Without the files every lookup returns nothing and page views are
recorded without a location, as before.
"""

from __future__ import annotations

import gzip
import os
import shutil
from datetime import UTC, date, datetime, timedelta

import requests
from flask import current_app

DATABASES = ("city", "asn")
DOWNLOAD_URL = "https://download.db-ip.com/free/dbip-{name}-lite-{month}.mmdb.gz"
MAX_AGE = timedelta(days=35)

# Networks of hosting and cloud companies. People browse from homes, phones and
# offices; a "browser" on one of these is a script, a crawler or a preview bot.
_HOSTING_WORDS = (
    "amazon", "aws", "google llc", "google cloud", "microsoft", "azure", "tencent", "alibaba",
    "huawei cloud", "digitalocean", "ovh", "hetzner", "linode", "akamai", "oracle", "vultr",
    "choopa", "contabo", "leaseweb", "scaleway", "online s.a.s", "m247", "datacamp", "hostinger",
    "ionos", "1&1", "kamatera", "cherry servers", "hostwinds", "colocrossing", "quadranet",
    "psychz", "zenlayer", "g-core", "gcore", "fastly", "upcloud", "netcup", "servers.com",
    "buyvm", "frantech", "hivelocity", "ucloud", "kingsoft", "baidu", "byteplus", "bytedance",
    "facebook", "meta platforms", "cloudflare", "apple inc", "yandex", "censys", "shodan",
    "buddy software", "data center", "datacenter", "hosting", "vps", "server",
)
# Cloudflare (WARP, iCloud Private Relay), Akamai and Fastly (Private Relay)
# also carry real people: keep their visitors on Safari or a phone.
_RELAY_WORDS = ("cloudflare", "akamai", "fastly")
_PEOPLE_UA_WORDS = ("iphone", "ipad", "android", "mobile")

_readers: dict[str, tuple[float, object]] = {}


def geoip_folder() -> str:
    return current_app.config["GEOIP_FOLDER"]


def _path(name: str) -> str:
    return os.path.join(geoip_folder(), f"dbip-{name}-lite.mmdb")


def _reader(name: str):
    """An open reader, reopened when the worker has replaced the file."""
    path = _path(name)
    try:
        mtime = os.path.getmtime(path)
    except OSError:
        return None
    cached = _readers.get(path)
    if cached and cached[0] == mtime:
        return cached[1]
    try:
        import maxminddb

        reader = maxminddb.open_database(path, maxminddb.MODE_MMAP)
    except Exception:
        current_app.logger.exception("Could not open GeoIP database %s", path)
        return None
    _readers[path] = (mtime, reader)
    return reader


def is_hosting_network(organization: str | None, user_agent: str | None = None) -> bool:
    org = (organization or "").lower()
    if not org or not any(word in org for word in _HOSTING_WORDS):
        return False
    if any(word in org for word in _RELAY_WORDS):
        ua = (user_agent or "").lower()
        if any(word in ua for word in _PEOPLE_UA_WORDS) or ("safari" in ua and "chrome" not in ua):
            return False
    return True


def lookup(ip: str | None, user_agent: str | None = None) -> dict:
    """``{"country": "TR", "city": "Istanbul", "hosting": False}``; empty values when unknown."""
    result = {"country": "", "city": "", "hosting": False}
    if not ip:
        return result
    city_db = _reader("city")
    if city_db is not None:
        try:
            record = city_db.get(ip) or {}
            result["country"] = ((record.get("country") or {}).get("iso_code") or "").upper()
            result["city"] = (((record.get("city") or {}).get("names") or {}).get("en") or "")[:80]
        except (ValueError, TypeError):
            pass
    asn_db = _reader("asn")
    if asn_db is not None:
        try:
            record = asn_db.get(ip) or {}
            result["hosting"] = is_hosting_network(record.get("autonomous_system_organization"), user_agent)
        except (ValueError, TypeError):
            pass
    return result


def _needs_refresh(path: str, now: datetime) -> bool:
    try:
        modified = datetime.fromtimestamp(os.path.getmtime(path), UTC)
    except OSError:
        return True
    return now - modified > MAX_AGE


def refresh_geoip_databases(now: datetime | None = None) -> list[str]:
    """Download this month's DB-IP files when missing or older than 35 days
    (worker only). Falls back to last month's file early in a month."""
    now = now or datetime.now(UTC)
    folder = geoip_folder()
    os.makedirs(folder, exist_ok=True)
    updated = []
    for name in DATABASES:
        path = _path(name)
        if not _needs_refresh(path, now):
            continue
        this_month = date(now.year, now.month, 1)
        last_month = (this_month - timedelta(days=1)).replace(day=1)
        for month in (this_month, last_month):
            url = DOWNLOAD_URL.format(name=name, month=month.strftime("%Y-%m"))
            if _download(url, path):
                updated.append(name)
                break
    return updated


def _download(url: str, path: str) -> bool:
    gz_path, tmp_path = f"{path}.gz.part", f"{path}.part"
    try:
        with requests.get(url, stream=True, timeout=(10, 120)) as response:
            if response.status_code != 200:
                return False
            with open(gz_path, "wb") as handle:
                for chunk in response.iter_content(1024 * 1024):
                    handle.write(chunk)
        with gzip.open(gz_path, "rb") as source, open(tmp_path, "wb") as target:
            shutil.copyfileobj(source, target)
        import maxminddb

        maxminddb.open_database(tmp_path).close()  # refuse a broken file
        os.replace(tmp_path, path)
        current_app.logger.info("GeoIP database updated from %s", url)
        return True
    except Exception:
        current_app.logger.exception("Could not download GeoIP database %s", url)
        return False
    finally:
        for leftover in (gz_path, tmp_path):
            if os.path.exists(leftover):
                os.remove(leftover)
