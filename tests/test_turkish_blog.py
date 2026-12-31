"""Turkish blog: only posts written in Turkish appear, each paired with its English post."""
import os
import re

from blog_content import POSTS, faq_items
from blog_content_tr import POSTS_TR


def test_posts_are_paired_and_complete():
    english = {post["slug"] for post in POSTS}
    for post in POSTS_TR:
        assert post["english"] in english and post["slug"] not in english
        assert len(faq_items(post["body"])) >= 3
        for path in re.findall(r"\((/static/[^)]+)\)", post["body"]):
            assert os.path.exists(path.lstrip("/")), path
        slugs = {p["slug"] for p in POSTS_TR}
        assert set(re.findall(r"\(/tr/blog/([\w-]+)", post["body"])) <= slugs
        assert "(/blog/" not in post["body"]


def test_turkish_list_shows_only_turkish_posts(client):
    page = client.get("/tr/blog").get_data(as_text=True)
    assert '<html lang="tr">' in page
    assert set(re.findall(r'href="(?:/tr)?/blog/([\w-]+)"', page)) == {post["slug"] for post in POSTS_TR}
    assert POSTS_TR[0]["slug"] not in client.get("/blog").get_data(as_text=True)


def test_post_and_its_english_version_point_at_each_other(client):
    post = POSTS_TR[0]
    turkish, english = f"/tr/blog/{post['slug']}", f"/blog/{post['english']}"
    for path in (turkish, english):
        response = client.get(path)
        page = response.get_data(as_text=True)
        assert response.status_code == 200
        assert re.search(rf'rel="canonical" href="[^"]*{re.escape(path)}"', page)
        assert re.search(rf'hreflang="tr" href="[^"]*{re.escape(turkish)}"', page)
        assert re.search(rf'hreflang="en" href="[^"/]*//[^/"]+{re.escape(english)}"', page)
    assert '"inLanguage": "tr"' in client.get(turkish).get_data(as_text=True)


def test_other_addresses_lead_to_the_right_page(client):
    post = POSTS_TR[0]
    wanted = f"/tr/blog/{post['slug']}"
    for path in (f"/tr/blog/{post['english']}", f"/blog/{post['slug']}"):
        response = client.get(path)
        assert response.status_code == 301 and response.headers["Location"].endswith(wanted)
    untranslated = next(p["slug"] for p in POSTS if p["slug"] not in {t["english"] for t in POSTS_TR})
    response = client.get(f"/tr/blog/{untranslated}")
    assert response.status_code == 302 and response.headers["Location"].endswith(f"/blog/{untranslated}")
    page = client.get(f"/blog/{untranslated}").get_data(as_text=True)
    assert 'rel="alternate"' not in page


def test_sitemap_lists_the_turkish_posts_only(client):
    sitemap = client.get("/sitemap.xml").get_data(as_text=True)
    assert set(re.findall(r"<loc>[^<]*/tr/blog/([\w-]+)</loc>", sitemap)) == {post["slug"] for post in POSTS_TR}
    assert "/tr/blog</loc>" in sitemap
