"""/tanitim: Turkish page for physicians, sharing the institutional enquiry form."""
import utils.email
from models import AuditLog


def test_tanitim_page_is_turkish_and_in_sitemap(client):
    html = client.get("/tanitim").get_data(as_text=True)
    assert '<html lang="tr">' in html
    assert "9,90 dolar" in html and "3 yıl açık kalır" in html and "10 yıl açık kalır" in html
    assert "tanı için değildir" in html and "CC BY 4.0" in html
    assert "/tanitim</loc>" in client.get("/sitemap.xml").get_data(as_text=True)
    assert '<html lang="en">' in client.get("/institutional").get_data(as_text=True)


def test_tip_form_sends_and_stays_on_the_turkish_page(client, app, monkeypatch):
    sent = []
    monkeypatch.setattr(utils.email, "send_email", lambda *a, **k: sent.append(a) or True)
    data = {"contact_name": "Ada", "institution_name": "Ortopedi", "email": "ada@uni.edu", "message": "Kongre"}
    resp = client.post("/tanitim", data=data)
    assert resp.status_code == 302 and resp.headers["Location"].endswith("/tanitim")
    assert "talebinizi aldık" in client.get("/tanitim").get_data(as_text=True)
    assert "/tanitim" in sent[0][1]
    with app.app_context():
        assert AuditLog.query.filter_by(event_type="institution_inquiry_submitted").count() == 1


def test_tip_form_keeps_typed_values_on_error(client):
    html = client.post(
        "/tanitim", data={"contact_name": "Ada", "institution_name": "Ortopedi", "email": "yok"}
    ).get_data(as_text=True)
    assert "geçerli görünmüyor" in html and 'value="Ortopedi"' in html
