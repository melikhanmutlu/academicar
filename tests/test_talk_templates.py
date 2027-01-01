"""An institution's PowerPoint template as a design (converters/pptx_template.py, talk_templates.py)."""
import io
import os
import zipfile

import pytest
from PIL import Image
from pptx import Presentation
from pptx.dml.color import RGBColor
from pptx.util import Inches

import talk_templates
from converters.pptx_slides import Unreadable
from converters.pptx_template import read_template
from models import TalkTemplate, User, db
from presentation import clean_brand, clean_talk
from tests.conftest import create_user
from tests.test_presentation import _attachment, _login, _make_model, _png

COLORS = {"bg": "#ffffff", "ink": "#123456", "soft": "#333333", "line": "#dddddd", "panel": "#eeeeee", "accent": "#aa1122", "second": "#225588"}
BOX = {"x": 5, "y": 5, "w": 80, "h": 15}


def _template(path):
    deck = Presentation()
    for n, layout in enumerate((0, 1, 1, 1)):
        slide = deck.slides.add_slide(deck.slide_layouts[layout])
        slide.shapes.title.text = f"Başlık {n}"
        slide.shapes.title.text_frame.paragraphs[0].runs[0].font.color.rgb = RGBColor(0x12, 0x34, 0x56)
        slide.placeholders[1].text = "Metin"
        slide.shapes.add_picture(io.BytesIO(_png((80, 80))), Inches(8.8), Inches(6.5), width=Inches(0.9))  # a logo pasted on every slide
    deck.save(path)
    return path


def _drawn(path):
    """Stands in for LibreOffice; keeps what is left on the slides."""
    _drawn.left = [[shape.shape_type for shape in slide.shapes] for slide in Presentation(path).slides]
    out = f"{path}.pdf"
    pages = [Image.new("RGB", (960, 720), "white") for _ in _drawn.left]
    for page, left in zip(pages, _drawn.left):
        if left:
            page.paste((170, 17, 34), (845, 624, 931, 710))
    pages[0].save(out, save_all=True, append_images=pages[1:])
    return out


def _read(source, workdir):
    files = {}

    def store(blob, ext):
        files[name := f"design_1_{len(files):032x}.{ext}"] = blob
        return name

    return read_template(source, str(workdir), store, _drawn), files


def test_template_gives_colours_logo_and_places(tmp_path):
    made, files = _read(_template(str(tmp_path / "kurum.pptx")), tmp_path)
    plain = made["kinds"]["plain"]
    assert made["shape"] == pytest.approx(4 / 3, abs=0.001)
    assert plain["colors"]["bg"] == "#ffffff" and plain["colors"]["ink"] == "#123456"
    assert plain["media"] in files and plain["boxes"]["title"]["y"] < plain["boxes"]["text"]["y"]
    # The words are gone, the logo that stands on every slide stays.
    assert sorted(map(len, _drawn.left)) == [0, 1, 1] and "section" not in made["kinds"]
    assert made["side"] == "right"
    assert clean_brand(made, lambda name: name)["kinds"].keys() == made["kinds"].keys()


def test_potx_reads_like_a_presentation(tmp_path):
    source, potx = _template(str(tmp_path / "a.pptx")), str(tmp_path / "a.potx")
    with zipfile.ZipFile(source) as old, zipfile.ZipFile(potx, "w") as new:
        for name in old.namelist():
            new.writestr(name, old.read(name).replace(b"presentationml.presentation.main+xml", b"presentationml.template.main+xml"))
    assert "plain" in _read(potx, tmp_path)[0]["kinds"]


def test_template_that_cannot_be_drawn_is_refused(tmp_path):
    with pytest.raises(Unreadable):
        read_template(_template(str(tmp_path / "a.pptx")), str(tmp_path), lambda blob, ext: "", lambda path: None)


def test_clean_brand_keeps_only_what_is_known():
    raw = {"kinds": {"plain": {"colors": COLORS, "media": "x.png", "boxes": {"title": {**BOX, "s": "big", "align": "evil", "v": "bottom"}, "no": BOX}},
                     "title": {"colors": {**COLORS, "bg": "url(x)"}}}, "font": "nope", "shape": "99", "id": True, "side": "left", "html": "<b>"}
    brand = clean_brand(raw, lambda name: False)
    assert brand == {"shape": 1.7778, "kinds": {"plain": {"colors": COLORS, "boxes": {"title": {**BOX, "s": 1, "v": "bottom"}}}}}
    assert clean_brand({"kinds": {"title": {"colors": COLORS}}}, lambda name: False) is None
    assert clean_brand("x", lambda name: True) is None
    assert "brand" not in clean_talk({"v": 2, "deck": {"design": "own", "brand": {}}, "slides": []}, {}, set(), 1)["deck"]


@pytest.fixture
def shop(app, client, monkeypatch):
    """A person with two presentations; files are read without LibreOffice."""
    def convert(source, workdir, prefix):
        name = f"{prefix}{'a' * 32}.png"
        with open(os.path.join(workdir, name), "wb") as handle:
            handle.write(_png())
        return {"shape": 1.3333, "font": "arimo", "kinds": {"plain": {"colors": COLORS, "media": name, "boxes": {"title": BOX}}}}

    monkeypatch.setattr("app._run_jobs_inline", lambda _: False)
    monkeypatch.setattr(talk_templates, "convert_apart", convert)
    _, paper_id, slug = _make_model(app)
    _login(client)
    ids = [_attachment(app, paper_id), _attachment(app, paper_id)]
    return [(one, f"/p/{slug}/materials/{one}/present") for one in ids]


def _send(client, url, tmp_path, name="Tip_Fakultesi.pptx"):
    with open(_template(str(tmp_path / "t.pptx")), "rb") as handle:
        return client.post(f"{url}/templates", data={"file": (io.BytesIO(handle.read()), name)}, content_type="multipart/form-data")


def _stored(app, start):
    return [name for name in os.listdir(app.config["PDF_FOLDER"]) if name.startswith(start)]


def test_template_is_read_by_the_worker_used_and_deleted(app, client, shop, tmp_path):
    (one, url), _ = shop
    answer = _send(client, url, tmp_path)
    assert answer.status_code == 201
    (row,) = answer.get_json()["templates"]
    assert (row["name"], row["state"], row["id"]) == ("Tip Fakultesi", "waiting", answer.get_json()["id"])
    assert client.post(f"{url}/templates/{row['id']}", json={"do": "use"}).status_code == 400
    assert talk_templates.read_next_template(app) and not talk_templates.read_next_template(app)
    (row,) = client.get(f"{url}/templates").get_json()["templates"]
    picture = row["brand"]["kinds"]["plain"]["media"]
    assert row["state"] == "ready" and client.get(f"/present/templates/media/{picture}").status_code == 200
    assert not _stored(app, "template_")

    brand = client.post(f"{url}/templates/{row['id']}", json={"do": "use"}).get_json()["brand"]
    copy = brand["kinds"]["plain"]["media"]
    assert copy.startswith(f"talk_{one}_") and brand["name"] == "Tip Fakultesi"
    talk = {"v": 2, "deck": {"design": "own", "brand": brand}, "slides": [{"layout": "text", "title": "A", "text": "b"}]}
    assert client.post(f"{url}/slides", json=talk).status_code == 200
    page = client.get(url).get_data(as_text=True)
    assert copy in page and '"design": "own"' in page

    renamed = client.post(f"{url}/templates/{row['id']}", json={"do": "rename", "name": " Hastane "}).get_json()
    assert renamed["templates"][0]["name"] == "Hastane"
    assert client.post(f"{url}/templates/{row['id']}", json={"do": "delete"}).get_json()["templates"] == []
    # The presentation keeps its own pictures.
    assert not _stored(app, "design_") and client.get(f"{url}/media/{copy}").status_code == 200


def test_unreadable_template_says_so(app, client, shop, tmp_path, monkeypatch):
    url = shop[0][1]
    assert client.post(f"{url}/templates", data={"file": (io.BytesIO(b"PK no"), "a.pptx")}, content_type="multipart/form-data").status_code == 400
    assert client.post(f"{url}/templates", data={"file": (io.BytesIO(b"x"), "a.key")}, content_type="multipart/form-data").status_code == 400
    monkeypatch.setattr(talk_templates, "convert_apart", lambda *args: None)
    _send(client, url, tmp_path)
    assert talk_templates.read_next_template(app)
    assert client.get(f"{url}/templates").get_json()["templates"][0]["state"] == "failed"
    assert not _stored(app, "template_")


@pytest.mark.parametrize("by_admin", [False, True])
def test_templates_are_private_and_go_with_the_account(app, client, shop, tmp_path, by_admin):
    url = shop[0][1]
    _send(client, url, tmp_path)
    talk_templates.read_next_template(app)
    (row,) = client.get(f"{url}/templates").get_json()["templates"]
    picture = row["brand"]["kinds"]["plain"]["media"]
    client.post("/auth/logout")
    _, paper_id, slug = _make_model(app, email="third@example.com")
    _login(client, email="third@example.com")
    theirs = f"/p/{slug}/materials/{_attachment(app, paper_id)}/present/templates"
    assert client.get(theirs).get_json()["templates"] == []
    assert client.post(f"{theirs}/{row['id']}", json={"do": "use"}).status_code == 404
    assert client.get(f"/present/templates/media/{picture}").status_code == 404
    client.post("/auth/logout")
    if by_admin:
        with app.app_context():
            create_user(email="admin@example.com").is_admin = True
            db.session.commit()
            owner = User.query.filter_by(email="owner@example.com").one().id
        _login(client, email="admin@example.com")
        assert client.post(f"/admin/users/{owner}/delete").status_code == 302
    else:
        _login(client)
        assert client.post("/account/delete", data={"confirm": "DELETE", "current_password": "password123"}).status_code == 302
    with app.app_context():
        assert TalkTemplate.query.count() == 0
    assert not _stored(app, "design_")
