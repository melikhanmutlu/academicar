"""The Turkish site under /tr (localization.py): same routes, English files, Turkish text."""
import re
import uuid

import pytest

import localization
from localization import Translator, translate, translate_email, use_language
from models import Model3D, Paper, User, db
from tests.conftest import create_user, login, register
from tools import i18n_tr

TR = {"Accept-Language": "tr-TR,tr;q=0.9"}


@pytest.fixture()
def model(app):
    with app.app_context():
        user = create_user(email="owner@example.com")
        paper = Paper(title="Kalp", slug="kalp", user_id=user.id, is_public=True, visibility="public")
        db.session.add(paper)
        db.session.flush()
        row = Model3D(
            id=str(uuid.uuid4()), paper_id=paper.id, user_id=user.id, glb_path="x.glb", processing_status="ready",
            license_type="free", source_format="glb", file_size=10, original_filename="kalp.glb", public_id="kalp-qr",
        )
        db.session.add(row)
        db.session.commit()
        return row.id


def test_nothing_on_the_site_is_left_untranslated():
    assert i18n_tr.missing() == []


def test_the_same_page_in_both_languages(client):
    english = client.get("/pricing").get_data(as_text=True)
    turkish = client.get("/tr/pricing").get_data(as_text=True)
    assert '<html lang="en">' in english and "Fiyatlar" not in english
    assert '<html lang="tr">' in turkish and "Fiyatlar" in turkish
    for page in (english, turkish):
        assert re.search(r'hreflang="en" href="[^"]*[^r]/pricing"', page)
        assert re.search(r'hreflang="tr" href="[^"]*/tr/pricing"', page)
    assert re.search(r'rel="canonical" href="[^"]*/tr/pricing"', turkish)
    assert not re.search(r'rel="canonical" href="[^"]*/tr/pricing"', english)


def test_language_menu_is_not_one_of_the_nav_links(client):
    header = client.get("/tr/pricing").get_data(as_text=True).split("<header", 1)[1].split("</header>", 1)[0]
    menu = header.split('id="nav-lang-menu"', 1)[1].split("</div>", 1)[0]
    assert re.search(r'href="/pricing"[^>]*data-site-language="en">', menu)
    assert re.search(r'href="/tr/pricing"[^>]*data-site-language="tr" aria-current="true"', menu)
    assert "data-site-language" not in header.split('class="site-nav-actions', 1)[1]


def test_links_stay_in_turkish_but_files_and_qr_links_do_not(app):
    with app.test_request_context("/tr/pricing"):
        app.preprocess_request()
    client = app.test_client()
    page = client.get("/tr/").get_data(as_text=True)
    assert 'href="/tr/pricing"' in page and 'href="/pricing"' not in page
    assert 'href="/static/' in page and 'href="/tr/static/' not in page


def test_address_without_a_slash_and_unknown_pages(client):
    assert client.get("/tr").headers["Location"].endswith("/tr/")
    missing = client.get("/tr/nope")
    assert missing.status_code == 404 and '<html lang="tr">' in missing.get_data(as_text=True)


@pytest.mark.parametrize("path", ["/terms", "/privacy", "/distance-sales-agreement", "/blog", "/tanitim", "/icerikler"])
def test_english_only_pages_leave_the_prefix(client, path):
    response = client.get(f"/tr{path}")
    assert response.status_code == 302 and response.headers["Location"].endswith(path)
    assert "/tr" not in response.headers["Location"]


def test_turkish_legal_pages_wait_for_approval(app, client):
    app.config["TR_LEGAL_PAGES"] = True
    page = client.get("/tr/terms")
    assert page.status_code == 200 and "Kullanım Koşulları" in page.get_data(as_text=True)


def test_sitemap_lists_both_languages(client):
    sitemap = client.get("/sitemap.xml").get_data(as_text=True)
    assert "/tr/pricing</loc>" in sitemap and 'hreflang="tr"' in sitemap
    assert "/tr/blog" not in sitemap and "/tr/terms" not in sitemap


def test_a_printed_qr_code_keeps_its_address_and_follows_the_reader(client, model):
    viewer = client.get("/m/kalp-qr", follow_redirects=False)
    assert "/tr" not in viewer.headers.get("Location", "")
    english = client.get(f"/view/{model}", headers={"Accept-Language": "en"})
    turkish = client.get(f"/view/{model}", headers=TR)
    assert '<html lang="en">' in english.get_data(as_text=True)
    assert '<html lang="tr">' in turkish.get_data(as_text=True)
    assert "Accept-Language" in turkish.headers["Vary"]


def test_a_chosen_language_wins_over_the_browser(client, model):
    client.set_cookie("site_lang", "en")
    assert '<html lang="en">' in client.get(f"/view/{model}", headers=TR).get_data(as_text=True)


def test_other_addresses_ignore_the_browser_language(client):
    assert '<html lang="en">' in client.get("/pricing", headers=TR).get_data(as_text=True)


def test_sign_up_in_turkish_is_remembered(app, client):
    client.post("/tr/auth/register", data={
        "username": "Ayşe", "email": "ayse@example.com", "password": "password123", "confirm": "password123", "accept_terms": "y",
    })
    page = client.get("/tr/dashboard").get_data(as_text=True)
    assert '<html lang="tr">' in page
    with app.app_context():
        assert User.query.one().locale == "tr"


def test_form_errors_and_messages_are_turkish(client):
    page = client.post("/tr/auth/login", data={"email": "a@example.com", "password": "wrong-one"}).get_data(as_text=True)
    assert "Invalid email or password" not in page and '<html lang="tr">' in page


def test_script_calls_answer_in_the_language_of_their_page(client, model):
    login(client, email="owner@example.com")
    call = dict(json={"title": ""}, headers={"Referer": "http://localhost/tr/dashboard", "X-CSRFToken": "x"})
    english = client.post(f"/models/{model}/scenes", json={"title": ""}, headers={"Referer": "http://localhost/dashboard"})
    turkish = client.post(f"/models/{model}/scenes", **call)
    assert english.status_code == turkish.status_code
    assert english.get_json()["error"] != turkish.get_json()["error"]


def test_emails_follow_the_reader(app):
    with app.app_context():
        app.config["SITE_URL"] = "https://example.org"
        subject, body = translate_email("Welcome", "Start here: https://example.org/dashboard\nhttps://example.org/m/abc")
    assert "https://example.org/tr/dashboard" in body and "https://example.org/m/abc" in body


def test_quotes_in_a_translation_do_not_end_a_script_string():
    script = Translator("x.js", {}, {"The file": "Ali'nin dosyası", "Hi {0}": "Selam {0}"}).script
    assert script("a('The file')") == "a('Ali\\'nin dosyası')"
    assert script("a(`Hi ${name.replace(/[`']/g, '')}`)") == "a(`Selam ${name.replace(/[`']/g, '')}`)"


def test_several_messages_in_one_line():
    with use_language("tr"):
        joined = translate("Title is required. Invalid project type.")
    assert "required" not in joined and "Invalid" not in joined


def test_placeholders_match_in_every_translation():
    text, code, _ = localization.catalog()
    for table in (text, *code.values()):
        for english, turkish in table.items():
            wanted, given = (set(re.findall(r"\{\d+\}", value)) for value in (english, turkish))
            assert given <= wanted, english
            assert sorted(re.findall(r"</?\d+/?>", english)) == sorted(re.findall(r"</?\d+/?>", turkish)), english


def test_admin_panel_has_a_turkish_version(client, app):
    register(client)
    with app.app_context():
        user = User.query.first()
        user.is_admin = True
        db.session.commit()
    assert client.get("/admin").status_code == 200
    page = client.get("/tr/admin").get_data(as_text=True)
    assert "Genel durum" in page and 'href="/admin" lang="en"' in page
    assert 'href="/tr/admin/users"' in page


def test_institutional_page_shows_turkish_screenshots(client):
    assert "images/institutional/tr/panel-overview.webp" in client.get("/tr/institutional").get_data(as_text=True)
    assert "institutional/tr/" not in client.get("/institutional").get_data(as_text=True)


@pytest.mark.parametrize("path", ["/privacy", "/data-protection", "/institutional", "/tanitim", "/icerikler"])
def test_pages_show_the_working_address(client, path):
    page = client.get(path).get_data(as_text=True)
    assert "info.yolmed@gmail.com" in page
    assert "@academicar.com" not in page.lower() and "@yolmed.com" not in page
