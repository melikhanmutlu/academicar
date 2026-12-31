"""Presentation as PowerPoint, the sample presentation and the usage counts."""
import io
import json

from pptx import Presentation

from models import ProjectAttachment, TalkUse, User, db
from presentation import clean_talk
from talk_use import talk_use_snapshot
from tests.test_presentation import _attachment, _login, _make_model, _new_talk, _png

WHITE = ["ffffff", 1]


def _run(text, **more):
    return {"text": text, "size": 40, "font": "Georgia", "color": ["112233", 0.5], "bold": True, **more}


def _line(*runs, **more):
    return {"runs": list(runs), "align": "center", "lh": 48, "before": 0, **more}


def _slides():
    box = {"x": 100, "y": 80, "w": 400, "h": 100}
    return [{
        "color": WHITE, "ground": 0, "transition": "push", "notes": "Say it\x07 slowly",
        "parts": [
            {"t": "text", "title": True, **box, "lines": [_line(_run("Başlık"))]},
            {"t": "text", **box, "lines": [_line(_run("one"), mark="•", hang=20), _line(_run("two"), mark="2.", hang=20)]},
            {"t": "shape", "kind": "hexagon", **box, "fill": ["ff682c", 1], "stroke": None, "lines": [_line(_run("in it"))], "pad": [1, 2, 3, 4], "r": 30},
            {"t": "line", "from": [500, 400], "to": [100, 100], "by": [50, 300], "stroke": ["000000", 1], "width": 3, "end": True},
            {"t": "picture", **box, "file": 0, "crop": [0.1, 0, 0.2, 0], "link": "https://evil.example/x"},
            {"t": "table", **box, "columns": [200, 200], "heights": [50, 50], "rows": [["A", "B"], ["1"]], "head": True, "size": 20, "color": ["000000", 1], "pad": [5, 5]},
            {"t": "chart", **box, "kind": "ring", "rows": [["", "n"], ["x", "1,5 %"], ["y", "2"]], "series": [["ff0000", 1]], "size": 20},
            {"t": "nonsense"}, "nonsense",
        ],
    }, {"parts": "nonsense"}]


def _make(client, slug, talk, slides, files=None):
    data = {"slides": (io.BytesIO(json.dumps(slides).encode()), "slides.json")}
    for number, body in enumerate(files if files is not None else [_png()]):
        data[f"f{number}"] = (io.BytesIO(body), f"f{number}")
    return client.post(f"/p/{slug}/materials/{talk}/present/pptx", data=data, content_type="multipart/form-data")


def test_powerpoint_file_keeps_words_tables_and_charts_editable(app, client):
    _, paper_id, slug = _make_model(app)
    talk = _attachment(app, paper_id)
    _login(client)
    response = _make(client, slug, talk, _slides())
    assert response.status_code == 200, response.get_data(as_text=True)
    made = Presentation(io.BytesIO(response.data))
    assert round(made.slide_width / made.slide_height, 3) == round(16 / 9, 3)
    first, second = made.slides
    assert first.shapes.title.text_frame.text == "Başlık"
    assert first.notes_slide.notes_text_frame.text == "Say it slowly"
    assert next(shape.table for shape in first.shapes if shape.has_table).cell(1, 0).text == "1"
    chart = next(shape.chart for shape in first.shapes if shape.has_chart)
    assert list(chart.plots[0].series[0].values) == [1.5, 2]
    picture = next(shape for shape in first.shapes if shape.shape_type == 13)
    assert round(picture.crop_left, 2) == 0.1 and picture.click_action.hyperlink.address is None  # only links to this site
    assert not second.shapes


def test_powerpoint_file_refuses_what_is_not_a_picture_and_who_may_not_edit(app, client):
    _, paper_id, slug = _make_model(app)
    talk = _attachment(app, paper_id)
    assert _make(client, slug, talk, _slides()).status_code in (302, 401)
    _login(client)
    assert _make(client, slug, talk, _slides(), [b"<svg/>"]).status_code == 400
    assert _make(client, slug, talk, _slides(), []).status_code == 400  # a picture that was not sent
    other = [{"parts": [{"t": "picture", "w": 9, "h": 9, "media": f"talk_{talk + 1}_{'a' * 32}.png"}]}]
    assert _make(client, slug, talk, other).status_code == 400
    assert _make(client, slug, talk, []).status_code == 400
    _make_model(app, email="stranger@example.com")
    stranger = app.test_client()
    _login(stranger, "stranger@example.com")
    assert _make(stranger, slug, talk, _slides()).status_code in (403, 404)


def _new_talk_in(client, prefix, slug):
    response = client.post(f"{prefix}/projects/{slug}/talks", data={"start": "sample"})
    return int(response.headers["Location"].split("/materials/")[1].split("/")[0])


def test_sample_presentation_uses_the_projects_own_model(app, client):
    model_id, _, slug = _make_model(app)
    _login(client)
    talk_id = _new_talk(client, slug, start="sample")
    with app.app_context():
        talk = db.session.get(ProjectAttachment, talk_id).model_slides
    assert [slide["layout"] for slide in talk["slides"]] == ["title", "text", "text", "blank", "text", "qr", "references"]
    assert talk["slides"][1]["model_id"] == model_id and talk["slides"][1]["steps"][0]["motion"] == "closer"
    assert [item["type"] for item in talk["slides"][3]["items"]] == ["text", "chart", "table", "text"]
    assert talk["slides"][4]["quiz"]["right"] == 1
    turkish = _new_talk_in(client, "/tr", slug)
    with app.app_context():
        assert db.session.get(ProjectAttachment, turkish).model_slides["slides"][4]["text"] == "Birinci yanıt\nİkinci yanıt\nÜçüncü yanıt"
    assert clean_talk(talk, 0, {model_id})["slides"] == talk["slides"]


def test_use_of_presentations_is_counted_without_admins(app, client):
    _, _, slug = _make_model(app)
    _login(client)
    talk = _new_talk(client, slug, start="sample")
    url = f"/p/{slug}/materials/{talk}/present/used"
    for event in ("edit", "present", "present", "pptx"):
        assert client.post(url, json={"event": event}).status_code == 204
    assert client.post(url, json={"event": "start:draft"}).status_code == 400
    with app.app_context():
        assert TalkUse.query.filter_by(event="present").one().count == 2
        seen = talk_use_snapshot(30)
        assert (seen["made"], seen["people"], seen["shown"], seen["shows"]) == (1, 1, 1, 2)
        assert [row["count"] for row in seen["way"]] == [1, 1, 1, 1]
        assert seen["starts"] == [{"label": "The sample presentation", "count": 1, "pct": 100}]
        assert {"A live 3D model", "A chart or a table"} <= {row["label"] for row in seen["contents"]}
        User.query.filter_by(email="owner@example.com").one().is_admin = True
        db.session.commit()
    assert client.post(url, json={"event": "speaker"}).status_code == 204
    page = client.get("/admin/presentations?days=7")
    assert page.status_code == 200 and "Presentations made" in page.get_data(as_text=True)
    with app.app_context():
        assert not TalkUse.query.filter_by(event="speaker").count()
        assert talk_use_snapshot(30)["talks"] == 0
