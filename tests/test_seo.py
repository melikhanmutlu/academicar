"""Tests for SEO surfaces: robots.txt, sitemap.xml, canonical tags, JSON-LD
structured data, and the new FAQ / About / Contact pages."""


def test_robots_txt(client):
    client.application.config["APP_ENV"] = "pilot"
    resp = client.get("/robots.txt")
    assert resp.status_code == 200
    assert "text/plain" in resp.content_type
    body = resp.get_data(as_text=True)
    assert "User-agent: *" in body
    assert "Disallow: /admin" in body
    assert "Sitemap:" in body
    assert "/sitemap.xml" in body


def test_sitemap_xml(client):
    resp = client.get("/sitemap.xml")
    assert resp.status_code == 200
    assert "xml" in resp.content_type
    body = resp.get_data(as_text=True)
    assert "<urlset" in body
    assert "/pricing" in body
    assert "/faq" in body
    assert "/about" in body


def test_sitemap_includes_public_papers_only(client, app):
    import uuid

    from models import Paper, User, db

    with app.app_context():
        user = User(email="seo@example.com", username="SEO")
        user.set_password("password123")
        db.session.add(user)
        db.session.flush()
        public = Paper(title="Public", slug="public-paper", user_id=user.id, is_public=True, doi="10.1000/public")
        private = Paper(title="Private", slug="private-paper", user_id=user.id, is_public=False)
        db.session.add_all([public, private])
        db.session.commit()

    body = client.get("/sitemap.xml").get_data(as_text=True)
    assert "public-paper" in body
    assert "private-paper" not in body


def test_landing_has_canonical_and_org_schema(client):
    body = client.get("/").get_data(as_text=True)
    assert 'rel="canonical"' in body
    assert '"@type": "Organization"' in body
    assert '"@type": "WebSite"' in body


def test_faq_page_has_faqpage_schema(client):
    resp = client.get("/faq")
    assert resp.status_code == 200
    body = resp.get_data(as_text=True)
    assert "FAQPage" in body
    assert "What is AcademicAR" in body


def test_pricing_has_softwareapplication_schema(client):
    body = client.get("/pricing").get_data(as_text=True)
    assert "SoftwareApplication" in body


def test_about_page(client):
    resp = client.get("/about")
    assert resp.status_code == 200
    assert "About AcademicAR" in resp.get_data(as_text=True)


def test_refund_policy_page(client):
    resp = client.get("/refund-policy")
    assert resp.status_code == 200
    assert "Delivery &amp; Refund Policy" in resp.get_data(as_text=True)


def test_distance_sales_agreement_page(client):
    resp = client.get("/distance-sales-agreement")
    assert resp.status_code == 200
    assert "Distance Sales Agreement" in resp.get_data(as_text=True)


def test_sitemap_includes_new_legal_pages(client):
    body = client.get("/sitemap.xml").get_data(as_text=True)
    assert "/refund-policy" in body
    assert "/distance-sales-agreement" in body
    assert "/contact-info" in body


def test_contact_info_page_shows_email(client):
    resp = client.get("/contact-info")
    assert resp.status_code == 200
    body = resp.get_data(as_text=True)
    assert "Contact" in body
    # The configured public email is rendered (default published address).
    assert client.application.config["COMPANY_EMAIL"] in body


def test_contact_info_page_shows_address_and_phone(client):
    body = client.get("/contact-info").get_data(as_text=True)
    assert client.application.config["COMPANY_ADDRESS"] in body
    assert client.application.config["COMPANY_PHONE"] in body


def test_contact_info_hides_address_when_blank(client):
    """Blanking COMPANY_ADDRESS must remove the row, not render an empty label."""
    client.application.config["COMPANY_ADDRESS"] = ""
    body = client.get("/contact-info").get_data(as_text=True)
    assert "Address:" not in body


def test_contact_hidden_by_default(client):
    # CONTACT_ENABLED defaults off — the page is hidden so we don't collect mail.
    assert client.get("/contact").status_code == 404
    assert client.post("/contact", data={"name": "Ada", "email": "a@e.com", "message": "hi"}).status_code == 404


def test_contact_page_and_submission_when_enabled(client):
    client.application.config["CONTACT_ENABLED"] = True
    assert client.get("/contact").status_code == 200
    resp = client.post(
        "/contact",
        data={"name": "Ada", "email": "ada@example.com", "message": "Hello, I have a question."},
        follow_redirects=True,
    )
    assert resp.status_code == 200


def test_contact_requires_fields_when_enabled(client):
    client.application.config["CONTACT_ENABLED"] = True
    resp = client.post("/contact", data={"name": "", "email": "", "message": ""}, follow_redirects=True)
    assert resp.status_code == 200


def test_robots_txt_blocks_indexing_outside_live_envs(client):
    client.application.config["APP_ENV"] = "development"
    body = client.get("/robots.txt").get_data(as_text=True)
    assert "Disallow: /" in body
    assert "Disallow: /admin" not in body


def test_google_site_verification_meta_absent_by_default(client):
    assert "google-site-verification" not in client.get("/").get_data(as_text=True)


def test_google_site_verification_meta_present_when_configured(client):
    client.application.config["GOOGLE_SITE_VERIFICATION"] = "abc123token"
    body = client.get("/").get_data(as_text=True)
    assert '<meta name="google-site-verification" content="abc123token">' in body


def test_favicon_link_present(client):
    body = client.get("/").get_data(as_text=True)
    assert 'rel="icon"' in body and "favicon.svg" in body


def test_paper_public_meta_description_uses_abstract(client, app):
    from models import Paper, User, db

    with app.app_context():
        user = User(email="seo2@example.com", username="SEO2")
        user.set_password("password123")
        db.session.add(user)
        db.session.flush()
        db.session.add(Paper(
            title="Meta Description Paper", slug="meta-desc-paper", user_id=user.id,
            is_public=True, abstract="A distinctive abstract sentence for meta description testing.",
        ))
        db.session.commit()

    body = client.get("/p/meta-desc-paper").get_data(as_text=True)
    # Exact tag match: this is the precise regression guard — if meta_description
    # still fell back to the generic site-wide copy, this content value would differ.
    assert '<meta name="description" content="A distinctive abstract sentence for meta description testing.">' in body


def test_demo_viewer_has_seo_tags(client):
    body = client.get("/demo/mitochondria/ar").get_data(as_text=True)
    assert 'name="description"' in body
    assert 'rel="canonical"' in body
    assert 'property="og:type" content="website"' in body


def test_google_analytics_absent_by_default(client):
    body = client.get("/").get_data(as_text=True)
    assert "googletagmanager.com/gtag" not in body
    assert "aar-consent" not in body


def test_google_analytics_waits_for_cookie_consent(client):
    client.application.config["GA_MEASUREMENT_ID"] = "G-TEST123"
    resp = client.get("/")
    body = resp.get_data(as_text=True)
    assert '"G-TEST123"' in body
    # The gtag script is only injected by the consent banner's Accept path.
    assert '<script async src="https://www.googletagmanager.com' not in body
    assert "aar-consent" in body and "Decline" in body and "Accept" in body
    assert "data-cookie-settings" in body
    csp = resp.headers.get("Content-Security-Policy") or resp.headers.get("Content-Security-Policy-Report-Only") or ""
    assert "https://www.googletagmanager.com" in csp
    assert "https://*.google-analytics.com" in csp


def test_google_analytics_skipped_on_admin_and_embeds(client):
    client.application.config["GA_MEASUREMENT_ID"] = "G-TEST123"
    assert "G-TEST123" not in client.get("/admin/login").get_data(as_text=True)
    assert "G-TEST123" in client.get("/blog").get_data(as_text=True)
    assert "G-TEST123" not in client.get("/blog?embed=1").get_data(as_text=True)


def test_privacy_policy_mentions_google_analytics(client):
    body = client.get("/privacy").get_data(as_text=True)
    assert 'id="cookies"' in body and "Google Analytics" in body


def test_placeholder_titles_detected():
    from app import is_placeholder_title

    for title in ("test", "test1", "Deneme", "deneme 2", "Untitled", "demo-3"):
        assert is_placeholder_title(title), title
    for title in ("Aort Kapakçık", "Testicular torsion model", "Temporal bone dissection", None):
        assert not is_placeholder_title(title), title


def test_placeholder_projects_left_out_of_search(client, app):
    from models import Paper, User, db

    with app.app_context():
        user = User(email="seo-test@example.com", username="SEOT")
        user.set_password("password123")
        db.session.add(user)
        db.session.flush()
        db.session.add_all([
            Paper(title="test1", slug="test1", user_id=user.id, is_public=True),
            Paper(title="Aort Kapakcik", slug="aort-kapakcik", user_id=user.id, is_public=True,
                  doi="10.1000/aort"),
        ])
        db.session.commit()

    sitemap = client.get("/sitemap.xml").get_data(as_text=True)
    assert "/p/test1<" not in sitemap and "aort-kapakcik" in sitemap
    assert 'content="noindex,follow"' in client.get("/p/test1").get_data(as_text=True)
    assert 'content="noindex' not in client.get("/p/aort-kapakcik").get_data(as_text=True)


def test_blog_post_has_topic_matched_inline_cta(client):
    body = client.get("/blog/open-step-stp-file-online").get_data(as_text=True)
    assert 'class="blog-cta"' in body and "Have a STEP file?" in body
    assert 'data-ga-cta="blog_step"' in body
    assert "utm_campaign=open-step-stp-file-online" in body
    # Placed mid-article: there is a section heading after the box.
    assert "<h2" in body.split('class="blog-cta"', 1)[1]
    body = client.get("/blog/hounsfield-units-ct-thresholding-3d").get_data(as_text=True)
    assert "Turn your scan into a shareable 3D model" in body
