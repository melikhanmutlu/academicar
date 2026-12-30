"""/icerikler: unlisted gallery of promo videos and brochures."""
import os
import re

from promo_contents import SECTIONS


def test_every_listed_file_exists_and_is_on_the_page(client, app):
    html = client.get("/icerikler").get_data(as_text=True)
    assert '<html lang="tr">' in html
    folder = os.path.join(app.static_folder, "icerikler")
    for item in (item for section in SECTIONS for item in section["items"]):
        if item["kind"] == "video":
            names = [f"{item['slug']}.mp4", f"{item['slug']}.webp"]
        else:
            names = [f"{item['slug']}.pdf"] + [f"{item['slug']}-{n}.webp" for n in range(1, item["pages"] + 1)]
            if item["print_slug"]:
                names.append(f"{item['print_slug']}.pdf")
        for name in names:
            assert os.path.isfile(os.path.join(folder, name)), name
        assert names[0] in html and item["title"] in html
    assert "0 KB" not in re.findall(r"İndir<span>([^<]*)<", html)


def test_page_is_unlisted(client):
    resp = client.get("/icerikler")
    assert resp.headers["X-Robots-Tag"] == "noindex, nofollow"
    assert 'content="noindex, nofollow"' in resp.get_data(as_text=True)
    assert "icerikler" not in client.get("/sitemap.xml").get_data(as_text=True)
    assert "icerikler" not in client.get("/robots.txt").get_data(as_text=True)
    assert "/icerikler" not in client.get("/").get_data(as_text=True)
