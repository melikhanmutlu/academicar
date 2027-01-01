"""An institution's PowerPoint template as a design for presentations.

From a PPT, PPTX or POTX file: one background picture each for the opening
slide, a section's opening and the other slides (drawn by LibreOffice, without
any words of the file), the boxes its title and text stand in, its colours and
its fonts. Many "templates" are ordinary presentations with the logo pasted on
every slide, so what repeats on the file's own slides belongs to the design too.

Pure conversion, like ``pptx_slides``: a file in, a dict out."""

import hashlib
import json
import logging
import os
import re
import subprocess
import sys
import uuid
import zipfile
from types import SimpleNamespace

from lxml import etree
from PIL import Image

from converters.pptx_slides import (
    NS, PAGE_WIDTH, R, Text, Theme, Unreadable, SlideReader, _box_of, _encode, _placeholder_chain, _soffice, check_package,
)

logger = logging.getLogger(__name__)
KINDS = ("title", "section", "plain")
LAYOUT_TYPES = {"title": ("title",), "section": ("secHead",), "plain": ("obj", "tx", "titleOnly", "twoObj", "objTx", "txAndObj")}
LAYOUT_NAMES = {
    "title": r"title slide|ba[sş]l[ıi]k slayd|kapak|cover|opening",
    "section": r"section|b[oö]l[uü]m|divider|ara slayt",
    "plain": r"content|i[cç]erik|title and|text",
}
TITLES, BODIES = ("title", "ctrTitle"), ("body", "obj", "subTitle")
# The presenter's own text sizes (presenter.html), title and text: percent of the
# slide's width, and of its shorter side; the larger of the two counts.
SIZES = {"title": ((6.4, 9), (2.7, 4)), "section": ((6, 8.6), (2.5, 3.9)), "plain": ((5, 7), (2.5, 3.9))}
# What PowerPoint starts with: a file with these says nothing by its theme.
OFFICE_ACCENTS = ("#4f81bd", "#4472c4", "#5b9bd5", "#156082")
MAX_LAYOUTS = 400


def _ph(element):
    return element.find(".//p:nvPr/p:ph", NS)


def _type(element) -> str | None:
    ph = _ph(element)
    return None if ph is None else ph.get("type", "obj")


# ---- which slides to look at -------------------------------------------------

def _layout_for(kind, layouts, area):
    """The file's own layout for this kind of slide."""
    def holds(layout, wanted):
        return any(_type(shape._element) in wanted for shape in layout.placeholders)

    usable = [layout for layout in layouts if holds(layout, TITLES)]
    found = [layout for wanted in LAYOUT_TYPES[kind] for layout in usable if layout._element.get("type") == wanted]
    found += [layout for layout in usable if layout not in found and re.search(LAYOUT_NAMES[kind], layout.name or "", re.I)
              and layout._element.get("type") not in LAYOUT_TYPES["title"] + LAYOUT_TYPES["section"]]
    if kind != "plain":
        return found[0] if found else layouts[0] if kind == "title" and layouts else None
    found = [layout for layout in found if holds(layout, BODIES)] or [layout for layout in usable[1:] if holds(layout, BODIES)]

    def roomy(layout):
        boxes = [_box_of(shape._element, lambda *values: values) for shape in layout.placeholders if _type(shape._element) in BODIES]
        return max(box[2] * box[3] for box in boxes) > 0.3 * area if boxes else False

    # A column beside a picture, or a line of text, is a layout of its own.
    return next((layout for layout in found if roomy(layout)), found[0] if found else layouts[min(1, len(layouts) - 1)] if layouts else None)


def _sign(shape, slide):
    """What says that two slides carry the same thing: its place and its picture."""
    element = shape._element
    kind = etree.QName(element).localname
    box = _box_of(element, lambda *values: values)
    look = ""
    blip = element.find(".//a:blip", NS)
    if blip is not None and blip.get(f"{R}embed"):
        try:
            look = hashlib.sha256(slide.part.related_part(blip.get(f"{R}embed")).blob).hexdigest()
        except KeyError:
            look = ""
    elif kind in ("sp", "grpSp"):
        look = re.sub(r"\s+", " ", "".join(element.itertext())).strip()[:200]
    # Pasted again on every slide, a logo is never in exactly the same place.
    return (kind, *(round(value / 250000) for value in box), look)


def _repeated(slides) -> set:
    counts = {}
    for slide in slides:
        for sign in {_sign(shape, slide) for shape in slide.shapes if _ph(shape._element) is None}:
            counts[sign] = counts.get(sign, 0) + 1
    return {sign for sign, count in counts.items() if count >= max(2, len(slides) * 0.5)}


def _choose(presentation):
    """{kind: (slide, kept signs or None for everything without words)}"""
    layouts = [layout for master in presentation.slide_masters for layout in master.slide_layouts][:MAX_LAYOUTS]
    slides = [slide for slide in presentation.slides if slide._element.get("show") not in ("0", "false")][:300]
    inner = slides[1:]
    used = {}
    for slide in inner:
        used.setdefault(slide.slide_layout.part.partname, []).append(slide)
    # The layouts of the master the slides really use come first.
    if slides:
        own = [layout for layout in slides[-1].slide_layout.slide_master.slide_layouts]
        names = {layout.part.partname for layout in own}
        layouts = own + [layout for layout in layouts if layout.part.partname not in names]
    repeated = _repeated(inner)
    chosen = {}
    for kind in KINDS:
        layout = _layout_for(kind, layouts, presentation.slide_width * presentation.slide_height)
        if kind == "title" and slides and (len(slides) > 1 or slides[0].slide_layout._element.get("type") == "title"):
            first = slides[0]
            # The first slide as it is: its pictures are the cover's, but a
            # cover drawn by the layout says more than a slide of another kind.
            if first.slide_layout._element.get("type") in (None, "title", "blank", "titleOnly", "cust") or layout is None:
                chosen[kind] = (first, None)
                continue
        mine = used.get(layout.part.partname, []) if layout is not None else []
        if kind == "plain" and not mine and repeated and inner:
            # No slide uses the layout: the one with most of what repeats.
            mine = [max(inner, key=lambda slide: len({_sign(shape, slide) for shape in slide.shapes} & repeated))]
        if mine:
            chosen[kind] = (mine[0], repeated)
        elif layout is not None:
            chosen[kind] = (presentation.slides.add_slide(layout), set())
    return chosen


# ---- what a slide of each kind looks like ------------------------------------

def _place_of(shape, slide, size):
    """x, y, w, h in percent, from the slide, its layout or its master."""
    def frame(x, y, w, h):
        return (x / size[0] * 100, y / size[1] * 100, w / size[0] * 100, h / size[1] * 100)

    reader = SimpleNamespace(slide=slide)
    return SlideReader.inherited_box(reader, shape._element, frame) or _box_of(shape._element, frame)


def _words(shape, slide, theme, size):
    """Size, colour and setting of what is written in a placeholder."""
    body = shape._element.find("p:txBody", NS)
    empty = not "".join(body.itertext()).strip()
    if empty:  # its layout's prompt text would be read instead: write a letter
        paragraph = body.find("a:p", NS)
        if paragraph is None:
            paragraph = etree.SubElement(body, f"{{{NS['a']}}}p")
        run = etree.SubElement(paragraph, f"{{{NS['a']}}}r")
        etree.SubElement(run, f"{{{NS['a']}}}t").text = "x"
        end = paragraph.find("a:endParaRPr", NS)
        if end is not None:
            paragraph.remove(end)
            paragraph.append(end)
    text = Text(shape, slide, theme, None, 1)
    line = next((line for line in text.lines if line["text"].strip()), None)
    if line is None:
        return None
    anchors = [node.find("a:bodyPr", NS) for node in _placeholder_chain(shape, slide)[0]]
    anchor = next((node.get("anchor") for node in anchors if node is not None and node.get("anchor")), "t")
    return {
        "size": line["size"] / (text.shrink or 1), "color": line.get("color"), "font": line.get("font"), "align": line["align"],
        "v": {"ctr": "center", "b": "bottom"}.get(anchor, "top"), "caps": bool(line.get("caps")),
    }


def _boxes(slide, kind, theme, size, keep) -> dict:
    """``{"title": {...}, "text": {...}}``: where the words of this kind of slide go."""
    found = {}
    shapes = [(shape, _type(shape._element)) for shape in slide.placeholders if shape._element.find("p:txBody", NS) is not None]
    title = next((shape for shape, name in shapes if name in TITLES), None)
    others = [(shape, _place_of(shape, slide, size)) for shape, name in shapes if name in BODIES and shape is not title]
    wanted = {"title": title}
    if title is None and not others:  # written in text boxes: the largest letters are the title
        written = []
        for shape in slide.shapes:
            if _type(shape._element) is None and getattr(shape, "has_text_frame", False) and shape.text_frame.text.strip() and not (keep and _sign(shape, slide) in keep):
                look = _words(shape, slide, theme, size)
                if look:
                    written.append((look["size"], shape))
        written.sort(key=lambda pair: -pair[0])
        if written:
            wanted["title"] = written[0][1]
        if len(written) > 1:
            areas = [(shape, _place_of(shape, slide, size)) for _, shape in written[1:]]
            wanted["text"] = max(areas, key=lambda pair: pair[1][2] * pair[1][3])[0]
    elif others:
        # The largest text box; on an opening slide the one nearest below the title.
        if kind == "plain" or title is None:
            wanted["text"] = max(others, key=lambda pair: pair[1][2] * pair[1][3])[0]
        else:
            x, y, w, h = _place_of(title, slide, size)
            wanted["text"] = min(others, key=lambda pair: abs(pair[1][1] - y - h) + abs(pair[1][0] - x) * 0.5)[0]
    for name, shape in wanted.items():
        if shape is None:
            continue
        x, y, w, h = _place_of(shape, slide, size)
        x, y = max(0, x), max(0, y)
        w, h = min(w, 100 - x), min(h, 100 - y)
        look = _words(shape, slide, theme, size)
        if look is None or w < 10 or h < 2:
            continue
        found[name] = {"x": x, "y": y, "w": w, "h": h, **look}
    return found


def _strip(slide, keep) -> None:
    """Leaves only what belongs to the design."""
    for shape in list(slide.shapes):
        element = shape._element
        kind = etree.QName(element).localname
        if keep is None:  # a cover: everything but words, tables and charts
            stays = _ph(element) is None and kind != "graphicFrame" and not (kind in ("sp", "grpSp") and "".join(
                node.text or "" for node in element.iter(f"{{{NS['a']}}}t")).strip())
        else:
            stays = _ph(element) is None and _sign(shape, slide) in keep
        if not stays:
            element.getparent().remove(element)
    for timing in slide._element.findall("p:timing", NS):
        slide._element.remove(timing)


def _only(presentation, slides) -> None:
    """The presentation with these slides alone, in this order."""
    ids = presentation.slides._sldIdLst
    by_part = {presentation.part.related_part(node.rId).partname: node for node in ids}
    wanted = [by_part[slide.part.partname] for slide in slides]
    for node in list(ids):
        ids.remove(node)
        if node not in wanted:
            presentation.part.drop_rel(node.rId)
    for node in wanted:
        ids.append(node)
    for extra in presentation.element.findall("p:extLst", NS):  # sections name slides that are gone
        presentation.element.remove(extra)


# ---- colours -----------------------------------------------------------------

def _rgb(color) -> tuple:
    return tuple(int(color[n:n + 2], 16) for n in (1, 3, 5))


def _hex(rgb) -> str:
    return "#" + "".join(f"{round(min(255, max(0, value))):02x}" for value in rgb)


def _bright(rgb) -> float:
    parts = [value / 255 for value in rgb]
    parts = [value / 12.92 if value <= 0.04045 else ((value + 0.055) / 1.055) ** 2.4 for value in parts]
    return 0.2126 * parts[0] + 0.7152 * parts[1] + 0.0722 * parts[2]


def contrast(one: str, two: str) -> float:
    low, high = sorted((_bright(_rgb(one)), _bright(_rgb(two))))
    return (high + 0.05) / (low + 0.05)


def _mix(one: str, two: str, part: float) -> str:
    return _hex(a + (b - a) * part for a, b in zip(_rgb(one), _rgb(two)))


def _usual(image, box=None) -> str:
    wide, tall = image.size
    if box:
        image = image.crop((int(wide * box["x"] / 100), int(tall * box["y"] / 100),
                            max(int(wide * box["x"] / 100) + 1, int(wide * (box["x"] + box["w"]) / 100)),
                            max(int(tall * box["y"] / 100) + 1, int(tall * (box["y"] + box["h"]) / 100))))
    small = image.resize((40, 24), Image.BOX)
    data = list(small.getdata())
    return _hex(sorted(pixel[channel] for pixel in data)[len(data) // 2] for channel in range(3))


def _even(image, x, y, w, h) -> bool:
    """Nothing drawn in this part of the picture (percent)."""
    wide, tall = image.size
    part = image.crop((int(wide * x / 100), int(tall * y / 100), int(wide * (x + w) / 100), int(tall * (y + h) / 100)))
    if not part.width or not part.height:
        return False
    return max(high - low for low, high in part.resize((60, 60), Image.BOX).getextrema()) < 40


def _grow(image, boxes) -> None:
    """Room for a second line where the template left some: its own words are short."""
    title, text = boxes.get("title"), boxes.get("text")
    for box, least, top, end in ((title, 20, 4, text["y"] if text and title and text["y"] > title["y"] else 92), (text, 15, 4, 92)):
        if not box:
            continue
        up = box["v"] == "bottom"
        while box["h"] < least and (box["y"] - 1 >= top if up else box["y"] + box["h"] + 1 <= end):
            if not _even(image, box["x"], box["y"] - 1 if up else box["y"] + box["h"], box["w"], 1):
                break
            box["h"] += 1
            box["y"] -= up
    if title and not text:  # no place for a line under the title: the first free one, or the title's last lines
        x, w, low = title["x"], title["w"], title["y"] + title["h"]
        y = next((low + n for n in range(1, 30) if low + n + 13 <= 92 and _even(image, x, low + n, w, 13)), None)
        if y is None:
            title["h"] = max(title["h"] - 14, title["h"] * 0.6)
            y = title["y"] + title["h"] + 1
        boxes["text"] = {**title, "y": y, "h": 13, "size": None, "v": "top", "caps": False, "color": None}


def _settle(image, boxes) -> None:
    """The text of an ordinary slide uses the free room beside it, and ends
    above a logo that reaches into its box."""
    for name in ("title", "text"):
        box = boxes.get(name)
        if not box:
            continue
        end = 100 - min(box["x"], 8)
        more = end - box["x"] - box["w"]
        if more > 4 and box["align"] == "left" and _even(image, box["x"] + box["w"], box["y"], more, box["h"]):
            box["w"] += more
    box = boxes.get("text")
    if box:
        full = box["h"]
        while box["h"] > full * 0.7 and not _even(image, box["x"], box["y"] + box["h"] - 2, box["w"], 2):
            box["h"] -= 2
        if not _even(image, box["x"], box["y"], box["w"], box["h"]):
            box["h"] = full  # drawn all over: nothing to go round


def _readable(color, ground, least) -> str:
    if color and contrast(color, ground) >= least:
        return color
    return max(("#ffffff", "#202020"), key=lambda one: contrast(one, ground))


def _vivid(image, ground) -> list[str]:
    """The strong colours of the artwork, the most used first."""
    small = image.resize((160, 90), Image.BOX).quantize(12).convert("RGB")
    found = [_hex(rgb) for _, rgb in sorted(small.getcolors(160 * 90) or [], reverse=True)]
    return [color for color in found if max(_rgb(color)) - min(_rgb(color)) > 60 and contrast(color, ground) >= 1.6]


def _side(image) -> str:
    """The half of an ordinary slide that says whose it is: beside a 3D view only one is seen."""
    small = image.resize((64, 36), Image.BOX).convert("L")
    rows = [[small.getpixel((x, y)) for x in range(64)] for y in range(36)]
    left = right = 0
    for row in rows:
        usual = sorted(row)[32]
        odd = [abs(value - usual) > 24 for value in row]
        left, right = left + sum(odd[:32]), right + sum(odd[32:])
    return "right" if right > left * 1.3 else "left"


def _colors(theme, image, boxes) -> dict:
    title, text = boxes.get("title"), boxes.get("text")
    ground = _usual(image, text or title)
    accents = [color for color in theme.accents if contrast(color, ground) >= 1.6]
    if theme.accents and theme.accents[0] in OFFICE_ACCENTS:
        accents = _vivid(image, ground) or accents
    ink = _readable((title or {}).get("color") or theme.ink, _usual(image, title), 2.6)
    soft = _readable((text or {}).get("color") or theme.ink, ground, 4)
    plain = _readable(theme.ink, ground, 4)  # lines and panels follow the letters, not a coloured title
    accent = accents[0] if accents else ink
    second = next((color for color in [*accents, *theme.accents] if contrast(color, ground) >= 1.35 and max(abs(a - b) for a, b in zip(_rgb(color), _rgb(accent))) > 40), soft)
    return {"bg": ground, "ink": ink, "soft": soft, "line": _mix(ground, plain, 0.18), "panel": _mix(ground, plain, 0.07),
            "accent": accent, "second": second}


# ---- the whole file ----------------------------------------------------------

def _as_presentation(source: str, workdir: str) -> str:
    """A .potx is the same file under another content type; python-pptx only
    opens presentations."""
    if not zipfile.is_zipfile(source):
        made = _soffice(source, "pptx", workdir)
        if not made:
            raise Unreadable("the old PowerPoint file could not be opened")
        return made
    check_package(source)
    copy = os.path.join(workdir, "template.pptx")
    with zipfile.ZipFile(source) as old, zipfile.ZipFile(copy, "w", zipfile.ZIP_DEFLATED) as new:
        for part in old.infolist():
            blob = old.read(part)
            if part.filename == "[Content_Types].xml":
                blob = blob.replace(b"presentationml.template.main+xml", b"presentationml.presentation.main+xml")
            new.writestr(part, blob)
    return copy


def read_template(source: str, workdir: str, store, to_pdf) -> dict:
    """``{"shape", "font", "heading", "kinds": {kind: {"media", "colors", "boxes"}}}``"""
    import pypdfium2
    from pptx import Presentation

    presentation = Presentation(_as_presentation(source, workdir))
    size = (presentation.slide_width, presentation.slide_height)
    if not size[0] or not size[1]:
        raise Unreadable("no slide size")
    chosen = _choose(presentation)
    if "plain" not in chosen:
        raise Unreadable("no layout to use")
    themes = {kind: Theme(slide) for kind, (slide, _) in chosen.items()}
    boxes = {kind: _boxes(slide, kind, themes[kind], size, keep) for kind, (slide, keep) in chosen.items()}
    for slide, keep in chosen.values():
        _strip(slide, keep)
    _only(presentation, [slide for slide, _ in chosen.values()])
    rest = os.path.join(workdir, "rest.pptx")
    presentation.save(rest)
    pdf = to_pdf(rest)
    if not pdf:
        raise Unreadable("the backgrounds could not be drawn")
    kinds = {}
    document = pypdfium2.PdfDocument(pdf)
    try:
        for kind, page in zip(chosen, document):
            image = page.render(scale=PAGE_WIDTH / page.get_width()).to_pil().convert("RGB")
            page.close()
            if kind == "plain":
                side = _side(image)
                _settle(image, boxes[kind])
            _grow(image, boxes[kind])
            made = {"colors": _colors(themes[kind], image, boxes[kind]), "boxes": {}}
            spread = max(high - low for low, high in image.resize((480, 270), Image.BOX).getextrema())
            if spread > 5:
                few = len(image.resize((480, 270), Image.NEAREST).getcolors(480 * 270) or []) < 3000
                made["media"] = store(*_encode(image, not few))
            points = 540 / (size[1] / 12700)  # a point of this file on a slide 7.5 inches high
            for name, box in boxes[kind].items():
                by_width, by_side = SIZES[kind][0 if name == "title" else 1]
                wide = 540 * size[0] / size[1]
                usual = max(by_width * wide, by_side * min(wide, 540)) / 100
                scale = (box["size"] or usual) * points / usual
                made["boxes"][name] = {
                    **{side: round(box[side], 2) for side in "xywh"}, "s": round(min(1.5, max(0.8, scale)), 2),
                    **({"align": box["align"]} if box["align"] in ("center", "right") else {}),
                    **({"v": box["v"]} if box["v"] != "top" else {}), **({"caps": True} if box["caps"] else {}),
                }
            kinds[kind] = made
    finally:
        document.close()
    # A section opening nobody drew: the presenter opens sections like the presentation then.
    if "media" in kinds["plain"] and kinds.get("section") and "media" not in kinds["section"] and kinds["section"]["colors"]["bg"] == kinds["plain"]["colors"]["bg"]:
        del kinds["section"]
    first = themes["plain"]
    words = boxes["plain"]
    font = (words.get("text") or {}).get("font") or first.font("+mn-lt") or "arimo"
    heading = (words.get("title") or {}).get("font") or first.font("+mj-lt") or font
    return {"shape": round(size[0] / size[1], 4), "font": font, "heading": heading, "side": side, "kinds": kinds}


# ---- as a program of its own -------------------------------------------------

def convert(source: str, workdir: str, prefix: str) -> dict:
    def store(blob, ext):
        name = f"{prefix}{uuid.uuid4().hex}.{ext}"
        with open(os.path.join(workdir, name), "wb") as handle:
            handle.write(blob)
        return name

    return read_template(source, workdir, store, lambda path: _soffice(path, "pdf", workdir))


def convert_apart(source: str, workdir: str, prefix: str, timeout: int = 300) -> dict | None:
    """``convert`` in a process of its own (as in pptx_slides). None when the
    file cannot be used."""
    out = os.path.join(workdir, "template.json")
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    try:
        done = subprocess.run(
            [sys.executable, "-m", "converters.pptx_template", source, workdir, prefix, out],
            cwd=root, capture_output=True, text=True, timeout=timeout, check=False,
        )
    except (OSError, subprocess.TimeoutExpired):
        logger.exception("A PowerPoint template could not be read")
        return None
    if done.returncode != 0 or not os.path.isfile(out):
        logger.warning("A PowerPoint template could not be read: %s", done.stderr[-500:])
        return None
    with open(out, encoding="utf-8") as handle:
        return json.load(handle)


if __name__ == "__main__":
    _made = convert(*sys.argv[1:4])
    with open(sys.argv[4], "w", encoding="utf-8") as _handle:
        json.dump(_made, _handle)
