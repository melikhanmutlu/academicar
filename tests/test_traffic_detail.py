"""Traffic page detail: data-centre and stale-browser bots, city lookup,
shares that add up, and Search Console totals beside the recorded visits."""
import json
from datetime import UTC, date, datetime, timedelta
from unittest import mock

import geoip
import search_console
from models import PageView, SearchConsoleDay, db
from tests.test_admin_page_analytics import _admin
from tests.test_analytics import _public_model
from tests.test_traffic import UA, _beacon
from traffic import is_bot, traffic_snapshot


def _place(country="", city="", hosting=False):
    return {"country": country, "city": city, "hosting": hosting}


def test_stale_chrome_and_ai_agents_are_bots_current_browsers_are_not():
    today = date(2026, 12, 31)
    assert is_bot("Mozilla/5.0 (Linux; Android 11; Pixel 5) Chrome/113.0.5672.53 Mobile Safari/537.36", today)
    assert is_bot("Mozilla/5.0 (X11; Linux x86_64) (KHTML, like Gecko; compatible; Claude-Agent/1.0) Chrome/159.0.0.0", today)
    assert not is_bot("Mozilla/5.0 (Windows NT 10.0) Chrome/159.0.0.0 Safari/537.36 Edg/159.0.0.0", today)
    assert not is_bot("Mozilla/5.0 (Linux; Android 10; K) SamsungBrowser/31.0 Chrome/148.0.0.0 Mobile Safari/537.36", today)
    assert not is_bot(UA, today)


def test_hosting_networks_are_bots_but_relays_keep_phones_and_safari():
    assert geoip.is_hosting_network("Amazon.com, Inc.")
    assert geoip.is_hosting_network("Shenzhen Tencent Computer Systems Company Limited")
    assert geoip.is_hosting_network("Cloudflare, Inc.", "Mozilla/5.0 (X11; Linux x86_64) Chrome/156.0.0.0")
    assert not geoip.is_hosting_network("Cloudflare, Inc.", UA)
    assert not geoip.is_hosting_network("Akamai Technologies, Inc.", "Mozilla/5.0 (Macintosh) Version/27.2 Safari/605.1.15")
    assert not geoip.is_hosting_network("TurkNet Iletisim Hizmetleri A.S.")
    assert not geoip.is_hosting_network(None)


def test_lookup_without_databases_returns_nothing(app):
    with app.app_context():
        assert geoip.lookup("8.8.8.8") == _place()


def test_beacon_stores_city_and_skips_data_centres(client, app):
    with mock.patch("geoip.lookup", return_value=_place("BO", "Cochabamba")):
        assert _beacon(client, "/", referrer="https://www.google.com/").status_code == 204
    with mock.patch("geoip.lookup", return_value=_place("US", "Ashburn", hosting=True)):
        assert _beacon(client, "/pricing", ip="198.51.100.9").get_json() == {"ignored": "hosting"}
    with app.app_context():
        row = PageView.query.one()
        # Cloudflare's header still wins when the site is behind it.
        assert (row.country_code, row.city) == ("DE", "Cochabamba")


def _view(visitor, channel, source, country=None, city=None, when=None, entry=True):
    db.session.add(PageView(
        occurred_at=when or datetime.now(UTC).replace(tzinfo=None), path="/", section="home",
        visitor_hash=visitor * 64, is_entry=entry, channel=channel, source=source,
        country_code=country, city=city, device_type="desktop",
    ))


def test_channel_and_source_shares_add_up_to_100(app):
    with app.app_context():
        # One person arrives twice the same day, from two channels.
        _view("a", "Direct", "Direct", "TR", "Istanbul")
        _view("a", "Search", "Google", "TR", "Istanbul")
        _view("b", "Direct", "Direct")
        _view("c", "QR code", "QR code", "BO", "La Paz")
        db.session.commit()
        t = traffic_snapshot(days=7)
    assert t["visits"] == 4
    assert sum(r["pct"] for r in t["channels"]) == 100
    assert sum(r["pct"] for r in t["sources"]) == 100
    assert {r["label"]: r["count"] for r in t["channels"]} == {"Direct": 2, "Search": 1, "QR code": 1}
    assert {(r["label"], r["country"]) for r in t["cities"]} == {("Istanbul", "TR"), ("La Paz", "BO")}
    assert t["unlocated_visitors"] == 1


def test_search_console_totals_sit_beside_recorded_google_visits(app):
    today = datetime.now(UTC).date()
    with app.app_context():
        for back, clicks in ((5, 3), (4, 1), (3, 0)):
            day = today - timedelta(days=back)
            db.session.add(SearchConsoleDay(day=day, clicks=clicks, impressions=100, position=12.0 + back))
            _view(str(back), "Search", "Google", when=datetime(day.year, day.month, day.day, 12))
        # Google has not reported today yet, so today's Google visit is left out.
        _view("t", "Search", "Google")
        db.session.commit()
        sc = traffic_snapshot(days=7)["search_console"]
    assert (sc["clicks"], sc["impressions"], sc["google_visits"]) == (4, 300, 3)
    assert sc["position"] == 16.0 and sc["ctr"] == 1.3
    assert sc["last_day"] == today - timedelta(days=3)


def test_search_console_is_not_fetched_without_a_key(app):
    with app.app_context(), mock.patch("search_console.requests.post") as post:
        assert search_console.refresh_search_console() == 0
        assert traffic_snapshot(days=7)["search_console"] is None
    post.assert_not_called()


def test_refresh_search_console_stores_daily_rows(app):
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric import rsa

    key = rsa.generate_private_key(public_exponent=65537, key_size=2048).private_bytes(
        serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()
    ).decode()
    app.config["GSC_SERVICE_ACCOUNT_JSON"] = json.dumps({"client_email": "sa@example.iam.gserviceaccount.com", "private_key": key})
    token = mock.Mock(status_code=200, json=lambda: {"access_token": "t"})
    data = mock.Mock(status_code=200, json=lambda: {"rows": [
        {"keys": ["2026-12-28"], "clicks": 2, "impressions": 150, "position": 21.43},
        {"keys": ["2026-12-29"], "clicks": 1, "impressions": 90, "position": 18.0},
    ]})
    now = datetime(2026, 12, 31, 9, tzinfo=UTC)
    with app.app_context(), mock.patch("search_console.requests.post", side_effect=[token, data]) as post:
        assert search_console.refresh_search_console(now) == 2
        assert SearchConsoleDay.query.count() == 2
        assert db.session.get(SearchConsoleDay, date(2026, 12, 28)).position == 21.4
        body = post.call_args_list[1].kwargs["json"]
        assert body["dimensions"] == ["date"] and body["endDate"] == "2026-12-30"
        # Asked again within six hours: nothing is fetched.
        assert search_console.refresh_search_console(now + timedelta(hours=1)) == 0
    assert post.call_count == 2


def test_traffic_page_shows_turkish_labels_cities_and_search_console(client, app):
    owner_id, _ = _public_model(app)
    with app.app_context():
        _view("a", "Direct", "Direct", "TR", "Istanbul")
        db.session.add(PageView(occurred_at=datetime.now(UTC).replace(tzinfo=None), path="/login", section="auth",
                                visitor_hash="a" * 64, is_entry=False, device_type="mobile"))
        db.session.add(SearchConsoleDay(day=datetime.now(UTC).date() - timedelta(days=3), clicks=2, impressions=50, position=9.5))
        db.session.commit()
    _admin(client, app, owner_id)
    html = client.get("/tr/admin/traffic").get_data(as_text=True)
    for text in ("Kayıt / giriş", "Doğrudan", "Şehirler", "Istanbul", "tıklama", "IP konumu: DB-IP"):
        assert text in html, text
    assert "Sign up / sign in" not in html
