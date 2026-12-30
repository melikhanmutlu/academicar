"""PowerPoint files as editable slides (converters/pptx_slides.py, talk_import.py)
and the slide library (talk_library.py)."""
import io
import json
import os
import re
import shutil

import pytest
from PIL import Image
from pptx import Presentation
from pptx.dml.color import RGBColor
from pptx.enum.shapes import MSO_SHAPE
from pptx.util import Inches, Pt

import talk_import
from converters.pptx_slides import Unreadable, check_package, read_presentation
from models import LibrarySlide, ProjectAttachment, TalkVersion, User, db
from presentation import FONTS, ICON_NAME, SHAPES, clean_talk
from tests.conftest import create_user
from tests.test_presentation import _attachment, _login, _make_model, _png

KIT = os.path.join(os.path.dirname(os.path.dirname(__file__)), "static", "js", "presenter-kit.js")


def _deck(path):
    deck = Presentation()
    slide = deck.slides.add_slide(deck.slide_layouts[1])
    slide.shapes.title.text = "Bulgular"
    body = slide.placeholders[1].text_frame
    body.text = "Kırık tipi "
    body.paragraphs[0].add_run().text = "Sanders II"
    body.paragraphs[0].runs[1].font.bold = True
    line = body.add_paragraph()
    line.text, line.level = "alt madde", 1
    slide.shapes.add_picture(io.BytesIO(_png((400, 200))), Inches(5), Inches(5), width=Inches(2))
    box = slide.shapes.add_shape(MSO_SHAPE.ROUNDED_RECTANGLE, Inches(1), Inches(6), Inches(2), Inches(1))
    box.fill.solid()
    box.fill.fore_color.rgb = RGBColor(0x1F, 0x92, 0x54)
    box.text_frame.text = "Karar"
    slide.shapes.add_shape(MSO_SHAPE.CLOUD, Inches(8), Inches(6), Inches(1), Inches(1))
    slide.notes_slide.notes_text_frame.text = "Önce BT"
    hidden = deck.slides.add_slide(deck.slide_layouts[6])
    hidden._element.set("show", "0")
    hidden.shapes.add_textbox(Inches(1), Inches(1), Inches(4), Inches(1)).text_frame.text = "Yedek"
    last = deck.slides.add_slide(deck.slide_layouts[5])
    last.shapes.title.text = "Tablo"
    table = last.shapes.add_table(2, 2, Inches(1), Inches(2), Inches(4), Inches(1)).table
    for n, words in enumerate(["Açı", "Değer", "Böhler", "27°"]):
        table.cell(n // 2, n % 2).text = words
    deck.save(path)
    return path


def _plain_pdf(pages):
    """Stands in for LibreOffice: empty pages, the first with something on it."""
    def draw(path):
        out = os.path.join(os.path.dirname(path), "rest.pdf")
        first = Image.new("RGB", (960, 720), "white")
        first.paste((40, 60, 160), (760, 560, 860, 660))
        first.save(out, save_all=True, append_images=[Image.new("RGB", (960, 720), (16, 32, 60)) for _ in range(pages - 1)])
        return out
    return draw


def _read(tmp_path, pages=3):
    files = {}

    def store(blob, ext):
        name = f"talk_7_{len(files):032x}.{ext}"
        files[name] = blob
        return name

    source = _deck(str(tmp_path / "deck.pptx"))
    return read_presentation(source, str(tmp_path), store, _plain_pdf(pages)), files


def test_powerpoint_becomes_elements_with_notes_and_what_is_left_as_a_picture(tmp_path):
    made, files = _read(tmp_path)
    first, hidden, last = made["slides"]
    title, body, picture, box = first["items"]

    assert first["title"] == "Bulgular" and first["notes"] == "Önce BT" and first["from"] == 1
    assert title["text"] == "Bulgular" and title["align"] == "center"
    assert body["text"] == "Kırık tipi Sanders II\n\talt madde" and body["list"] == "bullet"
    assert body["lines"][0]["runs"] == [{"n": 11}, {"n": 10, "bold": True}]
    assert body["lines"][1]["s"] < 100  # the second level is smaller
    assert picture["media"] in files and picture["w"] == 20
    assert box["type"] == "rect" and box["round"] and box["fill"] == "#1f9254" and box["text"] == "Karar"
    assert first["bg"]["media"] in files  # the cloud cannot be rebuilt
    assert hidden["skip"] and "from" not in hidden and hidden["items"][0]["text"] == "Yedek"
    assert last["from"] == 2 and set(last["bg"]) == {"color"} and last["bg"]["color"].startswith("#10")  # a plain page
    assert last["items"][1]["rows"] == [["Açı", "Değer"], ["Böhler", "27°"]] and last["items"][1]["head"]
    # Everything the reader writes is something a presentation may hold.
    kept = clean_talk(made, None, set(), attachment_id=7)
    for before, after in zip(made["slides"], kept["slides"]):
        assert [set(item) for item in after["items"]] == [set(item) for item in before["items"]]
    assert kept["deck"] == made["deck"]


def test_a_part_under_a_drawing_stays_in_the_picture_with_it(tmp_path):
    deck = Presentation()
    slide = deck.slides.add_slide(deck.slide_layouts[6])
    slide.shapes.add_textbox(Inches(1), Inches(1), Inches(3), Inches(1)).text_frame.text = "altta"
    slide.shapes.add_shape(MSO_SHAPE.CLOUD, Inches(1), Inches(1), Inches(2), Inches(1))
    slide.shapes.add_textbox(Inches(1), Inches(1), Inches(3), Inches(1)).text_frame.text = "üstte"
    path = str(tmp_path / "over.pptx")
    deck.save(path)
    made = read_presentation(path, str(tmp_path), lambda blob, ext: f"x.{ext}", _plain_pdf(1))
    assert [item["text"] for item in made["slides"][0]["items"]] == ["üstte"]


def test_files_that_are_no_presentation_are_refused(tmp_path):
    bad = tmp_path / "bad.pptx"
    bad.write_bytes(b"not a zip")
    with pytest.raises(Unreadable):
        check_package(str(bad))


def test_shapes_icons_and_fonts_of_the_page_and_the_server_agree():
    with open(KIT, encoding="utf-8") as handle:
        kit = handle.read()
    shapes = kit[kit.index("const SHAPE = {"):kit.index("export const shapeNames")]
    assert set(re.findall(r"^  '?([\w-]+)'?: \[", shapes, re.M)) == set(SHAPES)
    fonts = kit[kit.index("const FONT = {"):kit.index("export const fontNames")]
    assert set(re.findall(r"^  '?([\w-]+)'?: \[", fonts, re.M)) == set(FONTS)
    icons = kit[kit.index("const ICON = {"):kit.index("const ICON_LABELS")]
    names = re.findall(r"^  '?([\w-]+)'?: '", icons, re.M)
    labels = re.search(r"const ICON_LABELS = '([^']+)'", kit).group(1).split("|")
    assert len(names) == len(labels) > 70 and all(ICON_NAME.fullmatch(name) for name in names)


def test_new_elements_and_slide_settings_are_cleaned():
    talk = clean_talk({"deck": {"font": "lora", "heading": "nope", "transition": "morph"}, "slides": [{
        "layout": "blank", "title": "", "text": "", "transition": "circle", "bg": {"color": "red; x", "media": "../x.png"}, "shape": 1.3333,
        "items": [
            {"type": "shape", "shape": "star", "x": 1, "y": 1, "w": 10, "h": 10, "fill": "#abcdef", "color": "ink"},
            {"type": "shape", "shape": "cloud", "x": 1, "y": 1, "w": 10, "h": 10},
            {"type": "icon", "icon": "bone", "x": 1, "y": 1, "w": 10, "h": 10, "color": "url(x)"},
            {"type": "icon", "icon": "<svg>", "x": 1, "y": 1, "w": 10, "h": 10},
            {"type": "chart", "kind": "pie", "x": 1, "y": 1, "w": 30, "h": 30, "rows": [["", "n"], ["A", "1"]], "colors": ["#112233", "expression(1)"]},
            {"type": "text", "x": 1, "y": 1, "w": 30, "text": "ab", "list": "bullet", "mark": "#112233", "at": 1, "out": 2,
             "lines": [{"runs": [{"n": 1, "bold": True, "x": 1}, {"n": 1}]}]},
            {"type": "text", "x": 1, "y": 1, "w": 30, "text": "ab", "lines": [{"runs": [{"n": -1}], "bold": True}]},
        ]}]}, None, set())
    slide = talk["slides"][0]
    star, icon, chart, text, other = slide["items"]
    assert talk["deck"] == {"font": "lora", "transition": "morph"}
    assert slide["transition"] == "circle" and "bg" not in slide and slide["shape"] == 1.3333
    assert star["fill"] == "#abcdef" and icon["color"] == "ink"
    assert chart["colors"] == ["#112233"]
    assert text["mark"] == "#112233" and text["out"] == 2 and text["lines"] == [{"runs": [{"n": 1, "bold": True}, {"n": 1}]}]
    assert other["lines"] == [{"bold": True}]


# --- in a presentation ----------------------------------------------------

def _fake_reader(monkeypatch, tmp_path):
    def read(source, workdir, prefix, timeout=0):
        def store(blob, ext, n=[0]):
            n[0] += 1
            name = f"{prefix}{n[0]:032x}.{ext}"
            with open(os.path.join(workdir, name), "wb") as handle:
                handle.write(blob)
            return name
        return json.loads(json.dumps(read_presentation(source, workdir, store, _plain_pdf(3))))
    monkeypatch.setattr(talk_import, "convert_apart", read)


def test_new_presentation_from_powerpoint_can_be_edited(app, client, monkeypatch, tmp_path):
    _, _, slug = _make_model(app)
    _login(client)
    _fake_reader(monkeypatch, tmp_path)
    monkeypatch.setattr("app.convert_presentation_to_pdf", lambda source, name: _pages(app, name))
    with open(_deck(str(tmp_path / "deck.pptx")), "rb") as handle:
        client.post(f"/projects/{slug}/talks", data={"start": "upload", "editable": "1", "materials[]": (io.BytesIO(handle.read()), "deck.pptx")},
                    content_type="multipart/form-data")
    with app.app_context():
        talk = ProjectAttachment.query.filter_by(file_type="talk").one()
        slides = talk.model_slides["slides"]
        assert [slide["layout"] for slide in slides] == ["blank"] * 3 and "editable" not in talk.model_slides
        picture = slides[0]["items"][2]["media"]
        assert os.path.exists(os.path.join(app.config["PDF_FOLDER"], picture))
        url = f"/p/{slug}/materials/{talk.id}/present"
    assert client.get(f"{url}/media/{picture}").status_code == 200
    assert b"/present/editable" in client.get(url).data


def _pages(app, name):
    path = _plain_pdf(2)(os.path.join(app.config["PDF_FOLDER"], "x"))
    shutil.move(path, os.path.join(app.config["PDF_FOLDER"], name))
    return name


def test_pages_become_editable_in_place_and_the_slides_before_are_kept(app, client, monkeypatch, tmp_path):
    model_id, paper_id, slug = _make_model(app)
    _login(client)
    _fake_reader(monkeypatch, tmp_path)
    attachment_id = _attachment(app, paper_id)
    url = f"/p/{slug}/materials/{attachment_id}/present"
    with app.app_context():
        row = db.session.get(ProjectAttachment, attachment_id)
        row.source_path = "lecture.pdf"
        db.session.commit()
    assert client.post(f"{url}/editable").status_code == 404
    with app.app_context():
        row = db.session.get(ProjectAttachment, attachment_id)
        row.source_path = "material_deck.pptx"
        _deck(os.path.join(app.config["PDF_FOLDER"], row.source_path))
        row.model_slides = {"v": 2, "deck": {"accent": "gold"}, "share": "tok", "slides": [
            {"layout": "page", "page": 2, "model_id": None, "scene_id": None},
            {"layout": "page", "page": 1, "model_id": model_id, "scene_id": None, "notes": "kendi notum",
             "items": [{"type": "text", "x": 1, "y": 1, "w": 20, "text": "ek", "size": 5, "color": "ink"}]},
            {"layout": "text", "title": "Benim slaydım", "text": "", "model_id": None, "scene_id": None}]}
        db.session.commit()
    assert client.post(f"{url}/editable").status_code == 200
    with app.app_context():
        row = db.session.get(ProjectAttachment, attachment_id)
        second, first, own = row.model_slides["slides"]
        assert (second["from"], first["from"], own["title"]) == (2, 1, "Benim slaydım")
        assert first["layout"] == "blank" and first["model_id"] == model_id and first["notes"] == "kendi notum"
        assert first["items"][-1]["text"] == "ek" and first["items"][0]["text"] == "Bulgular"
        assert row.model_slides["deck"]["accent"] == "gold" and row.model_slides["share"] == "tok"
        assert TalkVersion.query.one().talk["slides"][0]["layout"] == "page"


def test_a_file_that_cannot_be_read_keeps_its_pages(app, client, monkeypatch):
    from app import process_next_attachment_preview

    _, paper_id, slug = _make_model(app)
    _login(client)
    monkeypatch.setattr(talk_import, "convert_apart", lambda *args, **kwargs: None)
    attachment_id = _attachment(app, paper_id)
    with app.app_context():
        row = db.session.get(ProjectAttachment, attachment_id)
        row.source_path, row.preview_status, row.model_slides = "material_deck.pptx", "pending", {"editable": True}
        db.session.commit()
    page = client.get(f"/p/{slug}/materials/{attachment_id}/present").get_data(as_text=True)
    assert 'http-equiv="refresh"' in page
    assert process_next_attachment_preview(app)
    page = client.get(f"/p/{slug}/materials/{attachment_id}/present").get_data(as_text=True)
    assert 'http-equiv="refresh"' not in page and '"not_editable": true' in page
    with app.app_context():
        assert db.session.get(ProjectAttachment, attachment_id).preview_status == "ready"


# --- slide library --------------------------------------------------------

def test_library_slide_has_its_own_files_and_goes_into_other_presentations(app, client):
    model_id, paper_id, slug = _make_model(app)
    _login(client)
    one, two = _attachment(app, paper_id), _attachment(app, paper_id)
    url = f"/p/{slug}/materials/{one}/present"
    name = client.post(f"{url}/media", data={"file": (io.BytesIO(_png()), "a.png")}, content_type="multipart/form-data").get_json()["name"]
    slide = {"layout": "text", "title": "Teşekkürler", "text": "", "model_id": model_id, "scene_id": None, "skip": True,
             "items": [{"type": "media", "media": name, "x": 1, "y": 1, "w": 20, "h": 20}]}
    kept = client.post(f"{url}/library", json={"slide": slide, "name": " Kapanış "}).get_json()["slides"][0]
    own = kept["slide"]["items"][0]["media"]
    assert kept["name"] == "Kapanış" and "skip" not in kept["slide"] and own.startswith(f"slide_{kept['id']}_")
    assert client.post(f"{url}/library", json={"slide": {"layout": "page", "page": 1}}).status_code == 400

    other = f"/p/{slug}/materials/{two}/present"
    added = client.post(f"{other}/library/{kept['id']}", json={"do": "add"}).get_json()
    copy = added["slide"]["items"][0]["media"]
    assert copy.startswith(f"talk_{two}_") and added["slide"]["model_id"] == model_id
    assert client.get(f"{other}/media/{copy}").status_code == 200
    assert client.get(f"/present/library/media/{own}").status_code == 200

    renamed = client.post(f"{other}/library/{kept['id']}", json={"do": "rename", "name": "Son"}).get_json()
    assert renamed["slides"][0]["name"] == "Son"
    assert client.post(f"{other}/library/{kept['id']}", json={"do": "delete"}).get_json()["slides"] == []
    with app.app_context():
        assert not os.path.exists(os.path.join(app.config["PDF_FOLDER"], own))
        assert os.path.exists(os.path.join(app.config["PDF_FOLDER"], copy))


def test_library_is_private(app, client):
    _, paper_id, slug = _make_model(app)
    _login(client)
    url = f"/p/{slug}/materials/{_attachment(app, paper_id)}/present"
    name = client.post(f"{url}/media", data={"file": (io.BytesIO(_png()), "a.png")}, content_type="multipart/form-data").get_json()["name"]
    kept = client.post(f"{url}/library", json={"slide": {"layout": "media", "title": "", "text": "", "media": name}}).get_json()["slides"][0]
    client.post("/auth/logout")
    with app.app_context():
        create_user(email="other@example.com", password="password123")
    _login(client, email="other@example.com")
    assert client.get(f"/present/library/media/{kept['slide']['media']}").status_code == 404
    _, other_paper, other_slug = _make_model(app, email="third@example.com")
    client.post("/auth/logout")
    _login(client, email="third@example.com")
    theirs = f"/p/{other_slug}/materials/{_attachment(app, other_paper)}/present/library"
    assert client.get(theirs).get_json()["slides"] == []
    assert client.post(f"{theirs}/{kept['id']}", json={"do": "add"}).status_code == 404
    with app.app_context():
        assert LibrarySlide.query.count() == 1 and User.query.count() == 3


# --- slides of a file for a presentation that exists ------------------------

def test_slides_of_a_file_go_into_an_open_presentation(app, client, monkeypatch, tmp_path):
    _, paper_id, slug = _make_model(app)
    _login(client)
    _fake_reader(monkeypatch, tmp_path)
    url = f"/p/{slug}/materials/{_attachment(app, paper_id)}/present"
    assert f'"insert_url": "{url}/insert"' in client.get(url).get_data(as_text=True)

    def send(content, name="deck.pptx"):
        return client.post(f"{url}/insert", data={"file": (io.BytesIO(content), name)}, content_type="multipart/form-data")

    assert send(b"no presentation").status_code == 400 and send(b"%PDF-1.4", "a.pdf").status_code == 400
    with open(_deck(str(tmp_path / "deck.pptx")), "rb") as handle:
        content = handle.read()
    sent = send(content)
    assert sent.status_code == 201
    answer = client.get(f"{url}/insert/{sent.get_json()['id']}").get_json()
    assert answer["state"] == "ready" and [slide["layout"] for slide in answer["slides"]] == ["blank"] * 3
    assert not any("from" in slide for slide in answer["slides"])
    texts = [item for slide in answer["slides"] for item in slide["items"] if item["type"] == "text"]
    assert texts and all(item.get("font") for item in texts)
    picture = answer["slides"][0]["items"][2]["media"]
    assert client.get(f"{url}/media/{picture}").status_code == 200
    # The presentation itself changes only when the person adds the slides.
    with app.app_context():
        assert ProjectAttachment.query.one().model_slides is None
        assert not [name for name in os.listdir(app.config["PDF_FOLDER"]) if name.startswith("insert_")]
    client.post("/auth/logout")
    with app.app_context():
        create_user(email="other@example.com", password="password123")
    _login(client, email="other@example.com")
    assert client.get(f"{url}/insert/{sent.get_json()['id']}").status_code in (403, 404)
    assert send(content).status_code in (403, 404)


def test_the_worker_reads_a_file_sent_for_its_slides(app, client, monkeypatch, tmp_path):
    _, paper_id, slug = _make_model(app)
    _login(client)
    monkeypatch.setattr("app._run_jobs_inline", lambda _: False)
    monkeypatch.setattr(talk_import, "convert_apart", lambda *_: None)
    url = f"/p/{slug}/materials/{_attachment(app, paper_id)}/present/insert"
    with open(_deck(str(tmp_path / "deck.pptx")), "rb") as handle:
        row = client.post(url, data={"file": (handle, "deck.pptx")}, content_type="multipart/form-data").get_json()["id"]
    assert client.get(f"{url}/{row}").get_json()["state"] == "waiting"
    assert talk_import.read_next_insert(app) and not talk_import.read_next_insert(app)
    assert client.get(f"{url}/{row}").get_json()["state"] == "failed"
    with app.app_context():
        assert not [name for name in os.listdir(app.config["PDF_FOLDER"]) if name.startswith("insert_")]
