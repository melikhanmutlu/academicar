"""A PowerPoint file as slides that can be edited in presenter mode.

Texts, pictures, videos, simple shapes, lines, tables and charts become elements
(``presentation._clean_item``), speaker notes stay notes. What cannot be rebuilt
(SmartArt, drawings, patterns, the master's artwork) stays where it was, as the
slide's background picture: a copy of the file without the rebuilt parts, drawn
by LibreOffice. PowerPoint's own animations are not read.

Pure conversion: files in, a list of slides out. No Flask, no database."""

import colorsys
import hashlib
import io
import json
import logging
import math
import os
import pathlib
import re
import shutil
import subprocess
import sys
import uuid
import zipfile

from lxml import etree
from PIL import Image, ImageFont

logger = logging.getLogger(__name__)

NS = {
    "a": "http://schemas.openxmlformats.org/drawingml/2006/main",
    "p": "http://schemas.openxmlformats.org/presentationml/2006/main",
    "r": "http://schemas.openxmlformats.org/officeDocument/2006/relationships",
    "p14": "http://schemas.microsoft.com/office/powerpoint/2010/main",
}
A, P, R = (f"{{{NS[key]}}}" for key in ("a", "p", "r"))
EMU_PER_PT = 12700
MAX_UNPACKED = 700 * 1024 * 1024
MAX_XML_PART = 40 * 1024 * 1024
MAX_PARTS = 20000
MAX_SLIDES = 300
MAX_ITEMS = 60
MAX_ROWS, MAX_COLUMNS, MAX_CELL = 12, 8, 200
MAX_VIDEO_BYTES = 100 * 1024 * 1024
PAGE_WIDTH = 1920  # of a background picture
PICTURE_EDGE = 2560
FONT_FOLDER = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "static", "fonts")

SHAPES = {
    "triangle": "triangle", "diamond": "diamond", "pentagon": "pentagon", "hexagon": "hexagon", "octagon": "octagon",
    "star5": "star", "chevron": "chevron", "rightArrow": "block", "leftArrow": "block", "parallelogram": "parallelogram",
    "mathPlus": "cross", "plus": "cross",
}
# PowerPoint's font -> the nearest one the presenter has.
FONTS = {
    "calibri": "carlito", "carlito": "carlito", "aptos": "carlito", "candara": "carlito", "corbel": "carlito",
    "arial": "arimo", "helvetica": "arimo", "helvetica neue": "arimo", "liberation sans": "arimo", "verdana": "open-sans",
    "tahoma": "open-sans", "segoe ui": "open-sans", "open sans": "open-sans", "trebuchet ms": "open-sans", "lucida sans": "open-sans",
    "times new roman": "tinos", "times": "tinos", "liberation serif": "tinos", "cambria": "source-serif-4", "georgia": "serif",
    "garamond": "eb-garamond", "eb garamond": "eb-garamond", "book antiqua": "eb-garamond", "palatino linotype": "eb-garamond",
    "century gothic": "montserrat", "gill sans mt": "carlito", "montserrat": "montserrat", "poppins": "montserrat", "raleway": "montserrat",
    "lato": "carlito", "roboto": "arimo", "inter": "sans", "nunito": "nunito", "oswald": "oswald", "impact": "oswald", "bahnschrift": "oswald",
    "rockwell": "roboto-slab", "roboto slab": "roboto-slab", "lora": "lora", "playfair display": "playfair-display", "didot": "playfair-display",
    "bodoni mt": "playfair-display", "consolas": "jetbrains-mono", "courier new": "jetbrains-mono", "cascadia code": "jetbrains-mono",
    "comic sans ms": "nunito", "segoe print": "caveat", "segoe script": "caveat", "ink free": "caveat", "caveat": "caveat",
}
ACCENTS = {"orange": "#ff682c", "blue": "#2f6fed", "green": "#1f9254", "crimson": "#d32f4f", "violet": "#7c4ddb", "gold": "#b98a1c"}
MEASURE = {"sans": "open-sans", "serif": "tinos"}  # fonts without a file of ours
RAISED = str.maketrans("0123456789+-−=()n", "⁰¹²³⁴⁵⁶⁷⁸⁹⁺⁻⁻⁼⁽⁾ⁿ")
LOWERED = str.maketrans("0123456789+-−=()", "₀₁₂₃₄₅₆₇₈₉₊₋₋₌₍₎")
PRESET_COLORS = {"black": "000000", "white": "ffffff", "red": "ff0000", "green": "008000", "blue": "0000ff", "yellow": "ffff00", "gray": "808080", "orange": "ffa500"}


class Unreadable(ValueError):
    """The file cannot be turned into editable slides."""


def check_package(path: str) -> None:
    """Refuses a file that would unpack into far more than it seems."""
    try:
        with zipfile.ZipFile(path) as archive:
            parts = archive.infolist()
    except (OSError, zipfile.BadZipFile) as exc:
        raise Unreadable("not a PPTX file") from exc
    if len(parts) > MAX_PARTS or sum(part.file_size for part in parts) > MAX_UNPACKED:
        raise Unreadable("the file unpacks too large")
    if any(part.file_size > MAX_XML_PART for part in parts if part.filename.endswith((".xml", ".rels"))):
        raise Unreadable("a part of the file is too large")


# ---- colours ----------------------------------------------------------------

class Theme:
    """Colours and fonts of the master a slide stands on."""

    def __init__(self, slide):
        master = slide.slide_layout.slide_master
        self.master = master._element
        theme = next((rel.target_part for rel in master.part.rels.values() if rel.reltype.endswith("/theme")), None)
        root = etree.fromstring(theme.blob, etree.XMLParser(resolve_entities=False, no_network=True)) if theme is not None else None
        scheme = root.find(".//a:clrScheme", NS) if root is not None else None
        self.colors = {}
        for entry in scheme if scheme is not None else []:
            value = next(iter(entry), None)
            if value is not None:
                self.colors[etree.QName(entry).localname] = value.get("lastClr") or value.get("val")
        names = self.master.find("p:clrMap", NS)
        self.names = dict(names.attrib) if names is not None else {}
        over = slide._element.find("p:clrMapOvr/a:overrideClrMapping", NS)
        if over is not None:
            self.names.update(over.attrib)
        self.fonts = {}
        self.fills = []
        if root is not None:
            for key, tag in (("+mj-lt", "majorFont"), ("+mn-lt", "minorFont")):
                latin = root.find(f".//a:{tag}/a:latin", NS)
                self.fonts[key] = latin.get("typeface") if latin is not None else ""
            styles = root.find(".//a:fillStyleLst", NS)
            self.fills = [etree.QName(fill).localname for fill in styles] if styles is not None else []

    def color(self, parent, inherited=None) -> tuple[str, float] | None:
        """``#rrggbb`` and how opaque, of the colour inside ``parent``."""
        node = next((n for n in parent if isinstance(n.tag, str)), None) if parent is not None else None
        if node is None:
            return None
        kind = etree.QName(node).localname
        if kind == "srgbClr":
            value = node.get("val")
        elif kind == "sysClr":
            value = node.get("lastClr")
        elif kind == "prstClr":
            value = PRESET_COLORS.get(node.get("val"))
        elif kind == "schemeClr":
            name = node.get("val")
            if name == "phClr":
                value = (inherited or "").lstrip("#") or None
            else:
                value = self.colors.get(self.names.get(name, name))
        else:
            value = None
        if not value or not re.fullmatch(r"[0-9a-fA-F]{6}", value):
            return None
        rgb = [int(value[i:i + 2], 16) / 255 for i in (0, 2, 4)]
        opaque = 1.0
        for change in node:
            if not isinstance(change.tag, str):
                continue
            how = etree.QName(change).localname
            by = _int(change.get("val"), 0) / 100000
            if how == "alpha":
                opaque = by
            elif how in ("lumMod", "lumOff"):
                h, l, s = colorsys.rgb_to_hls(*rgb)
                l = min(1, max(0, l * by if how == "lumMod" else l + by))
                rgb = list(colorsys.hls_to_rgb(h, l, s))
            elif how == "shade":
                rgb = [_drawn(_light(c) * by) for c in rgb]
            elif how == "tint":
                rgb = [_drawn(_light(c) * by + 1 - by) for c in rgb]
        return "#" + "".join(f"{round(min(1, max(0, c)) * 255):02x}" for c in rgb), opaque

    @property
    def accents(self) -> list[str]:
        return [f"#{value.lower()}" for n in range(1, 7) if re.fullmatch(r"[0-9a-fA-F]{6}", value := self.colors.get(f"accent{n}") or "")]

    @property
    def ink(self) -> str:
        value = self.colors.get(self.names.get("tx1", "dk1")) or "000000"
        return f"#{value.lower()}"

    def font(self, typeface: str | None) -> str | None:
        name = (self.fonts.get(typeface, typeface) or "").strip().lower()
        if not name:
            return None
        plain = re.sub(r"\s+(light|semibold|semilight|medium|black|display|narrow|condensed|bold)$", "", name)
        serif = re.search(r"serif|roman|garamond|bodoni|baskerville|century(?! gothic)|minion|palat", plain) and "sans" not in plain
        return FONTS.get(name) or FONTS.get(plain) or ("tinos" if serif else "arimo")


def _light(c: float) -> float:
    return c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4


def _drawn(c: float) -> float:
    return c * 12.92 if c <= 0.0031308 else 1.055 * c ** (1 / 2.4) - 0.055


def _int(value, default=None):
    try:
        return int(float(value))
    except (TypeError, ValueError):
        return default


# ---- text -------------------------------------------------------------------

def _placeholder_chain(shape, slide):
    """The text styles a shape inherits: its own, its layout's, its master's."""
    bodies = [shape._element.find("p:txBody", NS)]
    kind = "otherStyle"
    ph = shape._element.find(".//p:nvPr/p:ph", NS)
    if ph is not None:
        name, idx = ph.get("type", "obj"), ph.get("idx")
        kind = "titleStyle" if name in ("title", "ctrTitle") else "bodyStyle"
        if name in ("dt", "ftr", "sldNum"):
            kind = "otherStyle"
        layout = slide.slide_layout._element
        near = next((el for el in layout.iterfind(".//p:sp", NS) if _same_place(el, name, idx)), None)
        if near is not None:
            bodies.append(near.find("p:txBody", NS))
            name = near.find(".//p:nvPr/p:ph", NS).get("type", name)
        master_kind = "title" if kind == "titleStyle" else "body" if kind == "bodyStyle" else name
        far = next((el for el in slide.slide_layout.slide_master._element.iterfind(".//p:sp", NS)
                    if (lambda one: one is not None and one.get("type", "obj") == master_kind)(el.find(".//p:nvPr/p:ph", NS))), None)
        if far is not None:
            bodies.append(far.find("p:txBody", NS))
    return [body for body in bodies if body is not None], kind


def _same_place(el, name, idx) -> bool:
    ph = el.find(".//p:nvPr/p:ph", NS)
    if ph is None:
        return False
    if idx is not None and ph.get("idx") == idx:
        return True
    return idx is None and ph.get("type", "obj") == name


class Text:
    """What a shape says and how it looks, with everything it inherits."""

    def __init__(self, shape, slide, theme, styles, scale):
        self.theme = theme
        self.scale = scale  # percent of the slide's height for one point
        self.ok = True
        self.lines = []
        body = shape._element.find("p:txBody", NS)
        bodies, kind = _placeholder_chain(shape, slide)
        props = [node.find("a:bodyPr", NS) for node in bodies]
        self.props = [node for node in props if node is not None]
        fit = self.props[0].find("a:normAutofit", NS) if self.props else None
        self.shrink = _int(fit.get("fontScale"), 100000) / 100000 if fit is not None else 1
        self.tighter = _int(fit.get("lnSpcReduction"), 0) / 100000 if fit is not None else 0
        master = theme.master.find(f"p:txStyles/p:{kind}", NS)
        lists = [node.find("a:lstStyle", NS) for node in bodies] + [master] + ([styles] if styles is not None else [])
        font_ref = shape._element.find("p:style/a:fontRef", NS)
        self.style_color = theme.color(font_ref) if font_ref is not None else None
        if self.get("vert", "horz") != "horz" or _int(self.get("numCol"), 1) > 1 or _int(self.get("rot"), 0):
            self.ok = False
        warp = next((node.find("a:prstTxWarp", NS) for node in self.props if node.find("a:prstTxWarp", NS) is not None), None)
        if warp is not None and warp.get("prst") != "textNoShape":
            self.ok = False
        if any(etree.QName(node).localname in ("oMath", "oMathPara", "AlternateContent") for node in body.iter() if isinstance(node.tag, str)):
            self.ok = False
        for paragraph in body.iterfind("a:p", NS):
            self.read(paragraph, [one for one in lists if one is not None])

    def get(self, name, default=None):
        return next((node.get(name) for node in self.props if node.get(name) is not None), default)

    def read(self, paragraph, lists) -> None:
        own = paragraph.find("a:pPr", NS)
        level = _int(own.get("lvl"), 0) if own is not None else 0
        inherited = [style.find(f"a:lvl{level + 1}pPr", NS) for style in lists]
        chain = [node for node in [own, *inherited] if node is not None]

        def attribute(name, default=None):
            return next((node.get(name) for node in chain if node.get(name) is not None), default)

        def child(*names):
            for node in chain:
                for name in names:
                    found = node.find(f"a:{name}", NS)
                    if found is not None:
                        return found
            return None

        defaults = [node.find("a:defRPr", NS) for node in chain]
        defaults = [node for node in defaults if node is not None]
        runs = []
        for run in paragraph:
            if not isinstance(run.tag, str):
                continue
            kind = etree.QName(run).localname
            if kind == "br":
                runs.append(("\n", self.look(run.find("a:rPr", NS), defaults)))
            elif kind in ("r", "fld"):
                text = "".join(node.text or "" for node in run.iterfind("a:t", NS))
                if text:
                    look = self.look(run.find("a:rPr", NS), defaults)
                    if look["caps"]:
                        text = (text.replace("i", "İ").replace("ı", "I") if look["turkish"] else text).upper()
                    if look["raised"]:
                        table = RAISED if look["raised"] > 0 else LOWERED
                        text = text.translate(table) if all(ord(c) in table for c in text) else text
                    runs.append((text.replace("\t", "  ").replace("\v", "\n"), look))
        words = "".join(text for text, _ in runs)
        if runs:  # the line looks like most of its letters
            weights = {}
            for text, look in runs:
                key = tuple(sorted(look.items(), key=lambda pair: pair[0]))
                weights[key] = weights.get(key, 0) + len(text.strip())
            look = dict(max(weights, key=weights.get))
        else:
            look = self.look(paragraph.find("a:endParaRPr", NS), defaults)
        bullet = child("buNone", "buChar", "buAutoNum", "buBlip")
        kind = etree.QName(bullet).localname if bullet is not None else "buNone"
        size = look["size"]
        tint = child("buClr", "buClrTx")
        tint = self.theme.color(tint) if tint is not None else None
        before, after = (self.gap(child(name), size) for name in ("spcBef", "spcAft"))
        spacing = child("lnSpc")
        line = 1.0
        if spacing is not None and spacing.find("a:spcPct", NS) is not None:
            line = _int(spacing.find("a:spcPct", NS).get("val"), 100000) / 100000
        elif spacing is not None and spacing.find("a:spcPts", NS) is not None and size:
            line = _int(spacing.find("a:spcPts", NS).get("val"), 0) / 100 / size / 1.2 or 1.0
        marked = kind != "buNone" and words.strip() != ""
        letters = [own for text, own in runs for _ in text]  # how each letter looks
        at = 0
        for n, part in enumerate(words.split("\n")):
            text = part.strip() if marked else part.rstrip()
            first = at + (len(part) - len(part.lstrip()) if marked else 0)
            at += len(part) + 1
            self.lines.append({
                "text": text, "letters": letters[first:first + len(text)], **look,
                "align": {"ctr": "center", "r": "right", "just": "justify"}.get(attribute("algn"), "left"),
                "list": "none" if n or not marked else "number" if kind == "buAutoNum" else "bullet",
                "level": level if marked else 0, "before": 0 if n else before, "after": after if n == words.count("\n") else 0,
                "mark": tint[0] if tint else None, "line": max(0.7, line - self.tighter),
            })

    @staticmethod
    def gap(node, size) -> float:
        """Room before or after a paragraph, in points."""
        if node is None:
            return 0
        points, percent = node.find("a:spcPts", NS), node.find("a:spcPct", NS)
        if points is not None:
            return _int(points.get("val"), 0) / 100
        return _int(percent.get("val"), 0) / 100000 * size if percent is not None else 0

    def look(self, own, defaults) -> dict:
        chain = [node for node in [own, *defaults] if node is not None]

        def attribute(name, default=None):
            return next((node.get(name) for node in chain if node.get(name) is not None), default)

        color = None
        for node in chain:
            fill = next((node.find(f"a:{name}", NS) for name in ("solidFill", "gradFill", "blipFill", "pattFill", "noFill") if node.find(f"a:{name}", NS) is not None), None)
            if fill is None:
                continue
            name = etree.QName(fill).localname
            if name == "solidFill":
                color = self.theme.color(fill)
            elif name == "gradFill":
                stop = fill.find(".//a:gs", NS)
                color = self.theme.color(stop) if stop is not None else None
            else:
                self.ok = False
            if node is not own and self.style_color:  # a shape's style goes before what the master says
                color = self.style_color
            break
        else:
            color = self.style_color
        latin = next((node.find("a:latin", NS) for node in chain if node.find("a:latin", NS) is not None), None)
        return {
            "size": _int(attribute("sz"), 1800) / 100 * self.shrink,
            "bold": attribute("b") in ("1", "true"), "italic": attribute("i") in ("1", "true"),
            "underline": attribute("u", "none") != "none",
            "caps": attribute("cap") == "all", "raised": _int(attribute("baseline"), 0),
            "turkish": attribute("lang", "").lower().startswith("tr"),
            "color": color[0] if color else self.theme.ink,
            "font": self.theme.font(latin.get("typeface") if latin is not None else "+mn-lt"),
        }

    @property
    def empty(self) -> bool:
        return not any(line["text"].strip() for line in self.lines)

    def item(self, x, y, w, h, deck_font) -> dict | None:
        """The text as an element, given its shape's box in percent."""
        while self.lines and not self.lines[-1]["text"].strip():
            self.lines.pop()
        while self.lines and not self.lines[0]["text"].strip() and self.get("anchor", "t") != "t":
            self.lines.pop(0)
        if not self.lines:
            return None
        said = [line for line in self.lines if line["text"].strip()]

        def most(name):
            values = {}
            for line in said:
                values[line[name]] = values.get(line[name], 0) + len(line["text"])
            return max(values, key=values.get)

        base = {name: most(name) for name in ("size", "bold", "italic", "underline", "color", "font", "align", "list")}
        gaps = [(b["before"] + a["after"]) for a, b in zip(self.lines, self.lines[1:])]
        gap = sum(gaps) / len(gaps) / base["size"] if gaps else 0
        spacing = sum(line["line"] for line in said) / len(said) * 1.2
        item = {
            "type": "text", "text": "\n".join("\t" * line["level"] + line["text"] for line in self.lines),
            "size": round(base["size"] * self.scale, 2), "color": base["color"], "lh": round(spacing, 2),
        }
        for name in ("bold", "italic", "underline"):
            if base[name]:
                item[name] = True
        if base["align"] != "left":
            item["align"] = base["align"]
        if base["list"] != "none":
            item["list"] = base["list"]
            item["mark"] = next((line["mark"] for line in said if line["list"] != "none" and line["mark"]), base["color"])
        if gap > 0.02:
            item["ps"] = round(min(4, gap), 2)
        if base["font"] and base["font"] != deck_font:
            item["font"] = base["font"]
        own = []
        for line in self.lines:
            differs = {name: line[name] for name in ("bold", "italic", "color", "align", "list") if line[name] != base[name]}
            if abs(line["size"] / base["size"] - 1) > 0.02:
                differs["s"] = round(line["size"] / base["size"] * 100, 1)
            runs = []
            for letter in line["letters"]:  # words that look unlike the rest of their line
                looks = {name: letter[name] for name in ("bold", "italic", "color") if letter[name] != line[name]}
                if runs and runs[-1][1] == looks:
                    runs[-1][0] += 1
                else:
                    runs.append([1, looks])
            if any(looks for _, looks in runs):
                differs["runs"] = [{"n": count, **looks} for count, looks in runs]
            own.append(differs if line["text"].strip() else {key: value for key, value in differs.items() if key == "s"})
        if any(own):
            item["lines"] = own
        # Where the first line starts: the box says top, middle or bottom.
        wrap = self.get("wrap", "square") != "none"
        ratio = self.ratio
        tall, wide = self.measure(item, w * ratio if wrap else None)
        if not wrap:
            wide = (wide / ratio) * 1.03 + 0.4
            x += {"center": (w - wide) / 2, "right": w - wide}.get(base["align"], 0)
            if self.get("anchorCtr") == "1" or base["align"] == "justify":
                x += (w - wide) / 2
            w = wide
        anchor = self.get("anchor", "t")
        if anchor in ("ctr", "b"):
            y += (h - tall) / (2 if anchor == "ctr" else 1)
        elif anchor == "t":
            # The browser puts the same room above and below a line, PowerPoint above.
            y += max(0, (spacing - 1.2) * base["size"] * self.scale / 2)
        # What the words cover: often far less than their box.
        shift = {"center": (w - wide / ratio) / 2, "right": w - wide / ratio}.get(base["align"], 0) if wrap else 0
        self.covers = (x + shift, y, wide / ratio if wrap else w, tall)
        return {**item, "x": x, "y": y, "w": max(2, w)}

    ratio = 16 / 9

    def measure(self, item, width) -> tuple[float, float]:
        """Height and width of the text in percent of the slide's height."""
        tall = wide = 0.0
        for n, line in enumerate(self.lines):
            size = line["size"] * self.scale
            room = width - (1.15 if line["list"] != "none" else 0) * size - line["level"] * 1.4 * size if width else None
            rows, longest = _wrap(line["text"], line["font"], line["bold"], size, room)
            tall += rows * size * item["lh"] + (item.get("ps", 0) * size if n else 0)
            wide = max(wide, longest + (width - room if width else 0))
        return tall, wide


_measuring = {}


def _length(text, font, bold, size) -> float:
    name = MEASURE.get(font, font) or "arimo"
    key = (name, bold)
    if key not in _measuring:
        path = os.path.join(FONT_FOLDER, f"{name}-latin{('-700' if bold else '-400') if name in ('carlito', 'tinos') else ''}.woff2")
        try:
            face = ImageFont.truetype(path, 100)
            if name not in ("carlito", "tinos"):
                face.set_variation_by_axes([700 if bold else 400])
            _measuring[key] = face
        except OSError:
            _measuring[key] = None
    face = _measuring[key]
    # Letters outside the basic file (ğ, ş, İ) are as wide as the ones they come from.
    plain = text.translate(str.maketrans("ğşİıĞŞ", "gsIiGS"))
    return (face.getlength(plain) if face else len(text) * 52) / 100 * size


def _wrap(text, font, bold, size, room) -> tuple[int, float]:
    if not room or room <= 0:
        return 1, _length(text, font, bold, size)
    rows, line, longest = 1, "", 0.0
    for word in text.split(" "):
        longer = f"{line} {word}" if line else word
        if line and _length(longer, font, bold, size) > room:
            rows += 1
            line = word
        else:
            line = longer
        longest = max(longest, _length(line, font, bold, size))
    return rows, min(longest, room)


# ---- the parts of a slide ---------------------------------------------------

class Part:
    """One thing on the slide: its XML, where it stands and, when it could be
    rebuilt, its elements."""

    def __init__(self, element, box, items=None):
        self.element = element
        self.box = box  # x, y, w, h in percent
        self.items = items


def _box_of(element, frame):
    """The outer box of any drawing, from the first ``xfrm`` in it."""
    xfrm = next((node for node in element.iter(f"{A}xfrm", f"{P}xfrm")), None)
    if xfrm is None or xfrm.find("a:off", NS) is None or xfrm.find("a:ext", NS) is None:
        return (-1000, -1000, 3000, 3000)
    off, ext = xfrm.find("a:off", NS), xfrm.find("a:ext", NS)
    return frame(_int(off.get("x"), 0), _int(off.get("y"), 0), _int(ext.get("cx"), 0), _int(ext.get("cy"), 0))


def _meet(one, two) -> bool:
    return one[0] < two[0] + two[2] and two[0] < one[0] + one[2] and one[1] < two[1] + two[3] and two[1] < one[1] + one[3]


class SlideReader:
    def __init__(self, slide, size, deck_font, store, styles):
        self.slide = slide
        self.width, self.height = size
        self.deck_font = deck_font
        self.store = store
        self.theme = Theme(slide)
        self.styles = styles
        self.scale = EMU_PER_PT / self.height * 100
        self.covers = None  # of the text just read
        self.title = ""

    def read(self) -> list[Part]:
        return self.walk(self.slide.shapes, self.slide._element.cSld.spTree, lambda x, y, w, h: (
            x / self.width * 100, y / self.height * 100, w / self.width * 100, h / self.height * 100))

    def walk(self, shapes, tree, frame) -> list[Part]:
        known = {shape._element: shape for shape in shapes}
        parts = []
        for element in tree:
            if not isinstance(element.tag, str):
                continue
            kind = etree.QName(element).localname
            if kind in ("nvGrpSpPr", "grpSpPr", "extLst"):
                continue
            shape = known.get(element)
            if kind == "grpSp" and shape is not None:
                inner = self.group(shape, element, frame)
                if inner is not None:
                    parts.extend(inner)
                    continue
            items = None
            hidden = element.find(".//p:cNvPr", NS)
            if hidden is not None and hidden.get("hidden") in ("1", "true"):
                continue
            box = _box_of(element, frame)
            if shape is not None and kind != "grpSp":
                try:
                    box = self.inherited_box(element, frame) or box
                    self.covers = None
                    items = self.items(shape, element, kind, box)
                except Exception:  # an odd part stays in the background picture
                    logger.debug("A part of a slide stays a picture", exc_info=True)
                    items = None
            if items == []:
                continue  # an empty placeholder: never seen
            parts.append(Part(element, self.covers if items and self.covers else box, items))
        return parts

    def inherited_box(self, element, frame):
        """Where the layout or the master puts a placeholder without its own place."""
        ph = element.find(".//p:nvPr/p:ph", NS)
        if ph is None or element.find("p:spPr/a:xfrm", NS) is not None or element.find("p:xfrm", NS) is not None:
            return None
        name = ph.get("type", "obj")
        layout = self.slide.slide_layout
        near = next((el for el in layout._element.iterfind(".//p:sp", NS) if _same_place(el, name, ph.get("idx"))), None)
        if near is not None and near.find("p:spPr/a:xfrm", NS) is not None:
            return _box_of(near, frame)
        if near is not None:
            name = near.find(".//p:nvPr/p:ph", NS).get("type", name)
        name = {"ctrTitle": "title", "title": "title", "dt": "dt", "ftr": "ftr", "sldNum": "sldNum"}.get(name, "body")
        far = next((el for el in layout.slide_master._element.iterfind(".//p:sp", NS)
                    if el.find(f".//p:nvPr/p:ph[@type='{name}']", NS) is not None), None)
        return _box_of(far, frame) if far is not None else None

    def group(self, shape, element, frame):
        xfrm = element.find("p:grpSpPr/a:xfrm", NS)
        if xfrm is None or _int(xfrm.get("rot"), 0) or xfrm.get("flipH") == "1" or xfrm.get("flipV") == "1":
            return None
        inner, room = xfrm.find("a:chOff", NS), xfrm.find("a:chExt", NS)
        off, ext = xfrm.find("a:off", NS), xfrm.find("a:ext", NS)
        if None in (inner, room, off, ext) or not _int(room.get("cx")) or not _int(room.get("cy")):
            return None
        sx, sy = _int(ext.get("cx")) / _int(room.get("cx")), _int(ext.get("cy")) / _int(room.get("cy"))
        ix, iy, ox, oy = _int(inner.get("x")), _int(inner.get("y")), _int(off.get("x")), _int(off.get("y"))
        return self.walk(shape.shapes, element, lambda x, y, w, h: frame(ox + (x - ix) * sx, oy + (y - iy) * sy, w * sx, h * sy))

    def items(self, shape, element, kind, box):
        """The shape as elements; ``[]`` for nothing to see, None to stay a picture."""
        rotation = round(getattr(shape, "rotation", 0) or 0) if kind != "graphicFrame" else 0
        turned = {"r": rotation - 360 if rotation > 180 else rotation} if rotation else {}
        place = dict(zip("xywh", (round(value, 2) for value in box)))
        if kind == "cxnSp":
            return self.line(shape, element, box)
        if kind == "pic":
            return self.picture(shape, element, place, turned)
        if kind == "graphicFrame":
            if getattr(shape, "has_table", False) and shape.has_table:
                return self.table(shape, place)
            if getattr(shape, "has_chart", False) and shape.has_chart:
                return self.chart(shape, place)
            return None
        if kind != "sp":
            return None
        return self.shape(shape, element, box, place, turned)

    # ---- fills and outlines ----
    def fill(self, element):
        """(colour, opacity), None for no fill, or False when it has to stay a picture."""
        props = element.find("p:spPr", NS)
        for node in props:
            name = etree.QName(node).localname if isinstance(node.tag, str) else ""
            if name == "noFill":
                return None
            if name == "solidFill":
                return self.theme.color(node) or False
            if name in ("gradFill", "blipFill", "pattFill", "grpFill"):
                return False
        ref = element.find("p:style/a:fillRef", NS)
        if ref is not None and _int(ref.get("idx"), 0):
            at = _int(ref.get("idx")) - 1
            if at >= len(self.theme.fills) or self.theme.fills[at] != "solidFill":
                return False
            return self.theme.color(ref) or False
        return None

    def outline(self, element):
        """(colour, points, dashed), None for no line, False when it has to stay a picture."""
        ln = element.find("p:spPr/a:ln", NS)
        ref = element.find("p:style/a:lnRef", NS)
        color = self.theme.color(ref) if ref is not None and _int(ref.get("idx"), 0) else None
        width = 0.75 if color else 0
        dashed = False
        if ln is not None:
            if ln.find("a:noFill", NS) is not None:
                return None
            if ln.find("a:gradFill", NS) is not None or ln.find("a:pattFill", NS) is not None:
                return False
            if ln.find("a:solidFill", NS) is not None:
                color = self.theme.color(ln.find("a:solidFill", NS))
            if ln.get("w"):
                width = _int(ln.get("w"), 0) / EMU_PER_PT
            elif color:
                width = 0.75
            dash = ln.find("a:prstDash", NS)
            dashed = dash is not None and dash.get("val") != "solid" or ln.find("a:custDash", NS) is not None
        return (color[0], width, dashed) if color and width else None

    @staticmethod
    def weight(points) -> int:
        return 1 if points < 2.6 else 2 if points < 5.5 else 3

    # ---- kinds ----
    def shape(self, shape, element, box, place, turned):
        ph = element.find(".//p:nvPr/p:ph", NS)
        if ph is not None and ph.get("type") in ("dt", "ftr", "sldNum"):
            return None
        geometry = element.find("p:spPr/a:prstGeom", NS)
        kind = geometry.get("prst") if geometry is not None else "rect" if element.find("p:spPr/a:custGeom", NS) is None else None
        words = element.find("p:txBody", NS)
        text = None
        if words is not None:
            Text.ratio = self.width / self.height
            text = Text(shape, self.slide, self.theme, self.styles, self.scale)
            if text.empty:
                text = None
        fill, outline = self.fill(element), self.outline(element)
        if ph is not None and text is None and not fill and not outline:
            return []
        if ph is not None and ph.get("type") in ("title", "ctrTitle") and text and not self.title:
            self.title = " ".join(line["text"].strip() for line in text.lines if line["text"].strip())
        if fill is False or outline is False or (text and not text.ok) or kind is None:
            return None
        xfrm = element.find("p:spPr/a:xfrm", NS)
        flipped = {side for side in ("flipH", "flipV") if xfrm is not None and xfrm.get(side) in ("1", "true")}
        if element.find("p:spPr/a:scene3d", NS) is not None or element.find("p:spPr/a:sp3d", NS) is not None or "flipV" in flipped and text:
            return None
        if kind in ("line", "straightConnector1"):
            return self.stroke(element, box, flipped)
        items = []
        if fill or outline:
            item = self.figure(kind, geometry, flipped, place, turned, bool(text))
            if item is None:
                return None
            item["weight"] = self.weight(outline[1]) if outline else 0
            item["color"] = outline[0] if outline else fill[0]
            if outline and outline[2]:
                item["dash"] = True
            if fill:
                item["fill"] = fill[0]
                if fill[1] < 0.98:
                    item["o"] = max(5, round(fill[1] * 100))
            items.append(item)
        if text is None:
            return items or ([] if ph is not None else None)
        inset = [_int(text.get(name), default) for name, default in (("lIns", 91440), ("tIns", 45720), ("rIns", 91440), ("bIns", 45720))]
        across, down = 100 / self.width, 100 / self.height
        written = text.item(
            box[0] + inset[0] * across, box[1] + inset[1] * down,
            box[2] - (inset[0] + inset[2]) * across, box[3] - (inset[1] + inset[3]) * down, self.deck_font)
        if written is None:
            return items
        simple = items and text.get("anchor", "t") == "ctr" and "o" not in items[0] and not any(
            key in written for key in ("lines", "list", "ps")) and written.get("align") != "justify" and "\t" not in written["text"]
        if simple:  # words in the middle of a box belong to it
            align = written.pop("align", "left")
            items[0].update({key: written[key] for key in ("text", "size", "bold", "italic", "underline", "font") if key in written})
            items[0]["ink"] = written["color"]
            if align != "center":
                items[0]["align"] = align
            return items
        written.update({key: round(written[key], 2) for key in "xyw"})
        if not items and not turned:
            self.covers = text.covers
        if turned:  # about the middle of its shape
            tall, _ = text.measure(written, written["w"] * Text.ratio)
            angle = math.radians(turned["r"])
            cx, cy = (box[0] + box[2] / 2) * Text.ratio, box[1] + box[3] / 2
            mx, my = (written["x"] + written["w"] / 2) * Text.ratio - cx, written["y"] + tall / 2 - cy
            nx, ny = mx * math.cos(angle) - my * math.sin(angle), mx * math.sin(angle) + my * math.cos(angle)
            written.update(x=round((cx + nx) / Text.ratio - written["w"] / 2, 2), y=round(cy + ny - tall / 2, 2), **turned)
        return [*items, written]

    @staticmethod
    def figure(kind, geometry, flipped, place, turned, text):
        """The outline as one of the presenter's own shapes."""
        changed = geometry is not None and len(geometry.findall("a:avLst/a:gd", NS)) > 0
        if kind in ("rect", "flowChartProcess"):
            return {"type": "rect", **place, **turned}
        if kind == "ellipse":
            return {"type": "ellipse", **place, **turned}
        if kind == "roundRect":
            return {"type": "rect", "round": True, **place, **turned}
        name = SHAPES.get(kind)
        if name is None or (changed and name not in ("triangle", "diamond", "star")) or (changed and name == "triangle"):
            return None
        over = ("flipV" in flipped and name in ("triangle", "pentagon", "star")) or (name in ("chevron", "block") and ("flipH" in flipped) != (kind == "leftArrow"))
        if name == "parallelogram" and flipped:
            return None
        if over:
            if text:
                return None
            angle = turned.get("r", 0) + 180
            turned = {"r": angle - 360 if angle > 180 else angle}
        return {"type": "shape", "shape": name, **place, **turned}

    def stroke(self, element, box, flipped):
        outline = self.outline(element)
        if not outline:
            return None
        x, y, w, h = box
        start, end = [x, y], [x + w, y + h]
        if "flipH" in flipped:
            start[0], end[0] = end[0], start[0]
        if "flipV" in flipped:
            start[1], end[1] = end[1], start[1]
        ln = element.find("p:spPr/a:ln", NS)

        def head(name):
            node = ln.find(f"a:{name}", NS) if ln is not None else None
            return node is not None and node.get("type", "none") != "none"

        first, last = head("headEnd"), head("tailEnd")
        if first and not last:
            start, end = end, start
        item = {"type": "arrow" if first or last else "line", "color": outline[0], "weight": self.weight(outline[1])}
        # The presenter draws a head past the end of its line, PowerPoint up to it.
        ratio = self.width / self.height
        length = math.hypot((end[0] - start[0]) * ratio, end[1] - start[1])
        head_room = min(4 * {1: 0.3, 2: 0.7, 3: 1.4}[item["weight"]], length / 3)
        if length:
            back = [(end[n] - start[n]) * head_room / length for n in (0, 1)]
            if first or last:
                end = [end[n] - back[n] for n in (0, 1)]
            if first and last:
                start = [start[n] + back[n] for n in (0, 1)]
        item.update(zip(("x", "y", "x2", "y2"), (round(value, 2) for value in (*start, *end))))
        if first and last:
            item["both"] = True
        if outline[2]:
            item["dash"] = True
        return [item]

    def line(self, shape, element, box):
        geometry = element.find("p:spPr/a:prstGeom", NS)
        xfrm = element.find("p:spPr/a:xfrm", NS)
        if geometry is None or geometry.get("prst") not in ("line", "straightConnector1") or xfrm is None or _int(xfrm.get("rot"), 0):
            return None
        return self.stroke(element, box, {side for side in ("flipH", "flipV") if xfrm.get(side) in ("1", "true")})

    def picture(self, shape, element, place, turned):
        geometry = element.find("p:spPr/a:prstGeom", NS)
        xfrm = element.find("p:spPr/a:xfrm", NS)
        blip = element.find("p:blipFill/a:blip", NS)
        if geometry is not None and geometry.get("prst") != "rect" or blip is None or element.find("p:spPr/a:custGeom", NS) is not None:
            return None
        if xfrm is not None and (xfrm.get("flipH") == "1" or xfrm.get("flipV") == "1"):
            return None
        film = element.find(".//p14:media", NS)
        if film is not None:
            name = self.film(film.get(f"{R}embed"))
            return [{"type": "media", "media": name, **place, **turned}] if name else None
        if any(etree.QName(node).localname != "extLst" for node in blip if isinstance(node.tag, str)) or self.outline(element):
            return None  # recoloured, transparent or framed
        crop = (shape.crop_left, shape.crop_top, shape.crop_right, shape.crop_bottom)
        if min(crop) < -0.001 or crop[0] + crop[2] > 0.95 or crop[1] + crop[3] > 0.95:
            return None
        name, ratio = self.image(shape.image.blob)
        item = {"type": "media", "media": name, **place, **turned}
        seen = ratio * (1 - crop[0] - crop[2]) / (1 - crop[1] - crop[3])
        drawn = place["w"] * self.width / (place["h"] * self.height)
        if max(crop) > 0.002 or abs(seen / drawn - 1) > 0.015:  # cropped, or pulled out of shape
            item["crop"] = {
                "x": round(max(0, crop[0]) * 100, 2), "y": round(max(0, crop[1]) * 100, 2),
                "w": round((1 - crop[0] - crop[2]) * 100, 2), "h": round((1 - crop[1] - crop[3]) * 100, 2),
            }
        return [item]

    def image(self, blob) -> tuple[str, float]:
        with Image.open(io.BytesIO(blob)) as image:
            if image.format in ("WMF", "EMF"):
                raise ValueError("a drawing")
            ratio = image.width / image.height
            if image.format == "GIF" and getattr(image, "is_animated", False):
                return self.store(blob, "gif"), ratio
            image.load()
            image.thumbnail((PICTURE_EDGE, PICTURE_EDGE), Image.LANCZOS)
            return self.store(*_encode(image, image.format == "JPEG")), ratio

    def film(self, rel) -> str | None:
        part = self.slide.part.rels[rel].target_part if rel and rel in self.slide.part.rels else None
        blob = part.blob if part is not None else b""
        if blob[4:8] == b"ftyp" and len(blob) <= MAX_VIDEO_BYTES:
            return self.store(blob, "mp4")
        if blob[:4] == b"\x1aE\xdf\xa3" and len(blob) <= MAX_VIDEO_BYTES:
            return self.store(blob, "webm")
        return None

    def table(self, shape, place):
        table = shape.table
        rows = [[cell for cell in row.cells] for row in table.rows]
        if len(rows) > MAX_ROWS or len(rows[0]) > MAX_COLUMNS or any(cell.is_merge_origin or cell.is_spanned for row in rows for cell in row):
            return None
        cells = [[cell.text_frame.text.replace("\v", "\n").strip() for cell in row] for row in rows]
        if any(len(text) > MAX_CELL for row in cells for text in row):
            return None
        sizes = [_int(node.get("sz")) / 100 for node in shape._element.iter(f"{A}rPr") if node.get("sz")]
        size = sorted(sizes)[len(sizes) // 2] if sizes else 18
        colors = {}
        fills = set()
        for tc in shape._element.iter(f"{A}tc"):
            solid = tc.find("a:tcPr/a:solidFill", NS)
            if solid is not None and self.theme.color(solid):
                fills.add(self.theme.color(solid)[0])
            for run in tc.iter(f"{A}rPr"):
                color = self.theme.color(run.find("a:solidFill", NS))
                if color:
                    colors[color[0]] = colors.get(color[0], 0) + 1
        if len(fills) > 1:  # its colours mean something
            return None
        rowed = place["h"] / len(rows)  # not taller than it was
        item = {"type": "table", "x": place["x"], "y": place["y"], "w": place["w"], "rows": cells,
                "size": round(min(size * self.scale, rowed / 2.3), 2), "color": max(colors, key=colors.get) if colors else self.theme.ink}
        if table.first_row:
            item["head"] = True
        if fills:
            item["fill"] = fills.pop()
        return [item]

    def chart(self, shape, place):
        from pptx.enum.chart import XL_CHART_TYPE as kinds

        chart = shape.chart
        kind = {
            kinds.COLUMN_CLUSTERED: "bar", kinds.LINE: "line", kinds.LINE_MARKERS: "line", kinds.PIE: "pie",
            kinds.DOUGHNUT: "ring",
        }.get(chart.chart_type)
        plots = list(chart.plots)
        if not kind or len(plots) != 1:
            return None
        labels = [str(label) for label in plots[0].categories]
        series = list(plots[0].series)
        if not labels or not series or len(labels) >= MAX_ROWS or len(series) >= MAX_COLUMNS or max(map(len, labels)) > 60:
            return None
        values = [[value for value in one.values] for one in series]

        def shown(value):
            return "" if value is None else str(round(value, 4)).rstrip("0").rstrip(".") if isinstance(value, float) else str(value)

        rows = [["", *(one.name or "" for one in series)]]
        rows += [[label, *(shown(value[n]) if n < len(value) else "" for value in values)] for n, label in enumerate(labels)]
        return [{"type": "chart", "kind": kind, **place, "rows": rows, "colors": self.theme.accents, "size": round(12 * self.scale, 2), "color": self.theme.ink}]


def _encode(image, photo) -> tuple[bytes, str]:
    out = io.BytesIO()
    if photo:
        image.convert("RGB").save(out, "JPEG", quality=88)
        return out.getvalue(), "jpg"
    image = image if image.mode in ("RGB", "RGBA", "L", "P") else image.convert("RGBA")
    image.save(out, "PNG", optimize=True)
    if out.tell() > 1_500_000:  # a photo saved as PNG
        out = io.BytesIO()
        image.convert("RGBA").save(out, "WEBP", quality=88)
        return out.getvalue(), "webp"
    return out.getvalue(), "png"


# ---- the whole file ---------------------------------------------------------

def _rebuilt(parts: list[Part]) -> list[Part]:
    """The parts that become elements. One that lies under a picture-only part
    stays in the picture with it: elements always stand above the background."""
    above, chosen = [], []
    count = 0
    for part in reversed(parts):
        if part.items is None or count + len(part.items) > MAX_ITEMS or any(_meet(part.box, other) for other in above):
            above.append(part.box)
        else:
            count += len(part.items)
            chosen.insert(0, part)
    return chosen


def read_presentation(path: str, workdir: str, store, to_pdf) -> dict:
    """``{"deck", "slides"}`` of the file at ``path``. ``store(bytes, ext)``
    keeps a file and returns its name; ``to_pdf(pptx)`` returns the path of the
    file as PDF, or None."""
    from pptx import Presentation

    check_package(path)
    presentation = Presentation(path)
    size = (presentation.slide_width, presentation.slide_height)
    if not size[0] or not size[1]:
        raise Unreadable("no slide size")
    slides = list(presentation.slides)[:MAX_SLIDES]
    if not slides:
        raise Unreadable("no slides")
    stored = {}

    def keep(blob, ext):
        key = hashlib.sha256(blob).hexdigest()
        if key not in stored:
            stored[key] = store(blob, ext)
        return stored[key]

    first = Theme(slides[0])
    deck_font = first.font("+mn-lt") or "arimo"
    styles = presentation.element.find("p:defaultTextStyle", NS)
    made, page = [], 0
    for slide in slides:
        reader = SlideReader(slide, size, deck_font, keep, styles)
        parts = _rebuilt(reader.read())
        made_slide = {"layout": "blank", "title": reader.title[:200], "text": "", "shape": round(size[0] / size[1], 4),
                      "items": [item for part in parts for item in part.items]}
        if slide._element.get("show") in ("0", "false"):
            made_slide["skip"] = True
            slide._element.attrib.pop("show")  # drawn with the others below
        else:
            page += 1
            made_slide["from"] = page  # LibreOffice leaves hidden slides out of the PDF
        if slide.has_notes_slide and slide.notes_slide.notes_text_frame is not None:
            notes = slide.notes_slide.notes_text_frame.text.replace("\v", "\n").strip()
            if notes:
                made_slide["notes"] = notes
        for part in parts:
            part.element.getparent().remove(part.element)
        for timing in slide._element.findall("p:timing", NS):  # its targets may be gone
            slide._element.remove(timing)
        made.append(made_slide)
    rest = os.path.join(workdir, "rest.pptx")
    presentation.save(rest)
    pdf = to_pdf(rest)
    if not pdf:
        raise Unreadable("the backgrounds could not be drawn")
    _add_grounds(made, pdf, keep)
    heading = first.font("+mj-lt")
    deck = {"font": deck_font, "accent": _nearest_accent(first.accents), **({"heading": heading} if heading and heading != deck_font else {})}
    return {"deck": deck, "slides": made}


def _nearest_accent(colors) -> str:
    """The presenter's accent closest to the file's first colour."""
    def tone(value):
        return colorsys.rgb_to_hls(*(int(value[i:i + 2], 16) / 255 for i in (1, 3, 5)))

    lively = next((one for one in map(tone, colors) if one[2] > 0.15), None)
    if lively is None:
        return "blue"
    return min(ACCENTS, key=lambda name: min(abs(tone(ACCENTS[name])[0] - lively[0]), 1 - abs(tone(ACCENTS[name])[0] - lively[0])))


def _add_grounds(slides, pdf, keep) -> None:
    """What is left of each slide as its background: a plain colour, or a picture."""
    import pypdfium2

    document = pypdfium2.PdfDocument(pdf)
    try:
        for slide, page in zip(slides, document):
            image = page.render(scale=PAGE_WIDTH / page.get_width()).to_pil().convert("RGB")
            page.close()
            low = image.resize((160, 90), Image.BOX)
            spread = max(high - least for least, high in image.resize((480, 270), Image.BOX).crop((2, 2, 478, 268)).getextrema())
            edge = [low.getpixel((x, y)) for x in range(160) for y in (0, 89)] + [low.getpixel((x, y)) for y in range(90) for x in (0, 159)]
            tone = tuple(sorted(pixel[channel] for pixel in edge)[len(edge) // 2] for channel in range(3))
            slide["bg"] = {"color": "#%02x%02x%02x" % tone}
            if spread > 5:
                few = len(image.resize((480, 270), Image.NEAREST).getcolors(480 * 270) or []) < 3000  # drawn, not photographed
                slide["bg"]["media"] = keep(*_encode(image, not few))
    finally:
        document.close()


# ---- as a program of its own ------------------------------------------------

def _soffice(path: str, target: str, folder: str) -> str | None:
    program = shutil.which("soffice") or shutil.which("libreoffice")
    if not program:
        return None
    try:
        profile = f"-env:UserInstallation={pathlib.Path(folder, 'office').as_uri()}"  # two at once would refuse each other
        subprocess.run([program, profile, "--headless", "--convert-to", target, "--outdir", folder, path], capture_output=True, timeout=170, check=False)
    except (OSError, subprocess.TimeoutExpired):
        logger.warning("LibreOffice did not finish")
        return None
    made = os.path.join(folder, f"{os.path.splitext(os.path.basename(path))[0]}.{target}")
    return made if os.path.isfile(made) else None


def convert(source: str, workdir: str, prefix: str) -> dict:
    """The slides of a PPT or PPTX file. Their pictures and videos are left in
    ``workdir`` as ``<prefix><hex>.<ext>``."""
    if source.lower().endswith(".ppt"):
        source = _soffice(source, "pptx", workdir)
        if not source:
            raise Unreadable("the old PowerPoint file could not be opened")

    def store(blob, ext):
        name = f"{prefix}{uuid.uuid4().hex}.{ext}"
        with open(os.path.join(workdir, name), "wb") as handle:
            handle.write(blob)
        return name

    return read_presentation(source, workdir, store, lambda path: _soffice(path, "pdf", workdir))


def convert_apart(source: str, workdir: str, prefix: str, timeout: int = 600) -> dict | None:
    """``convert`` in a process of its own: a large file or a crash stays out of
    the worker. None when the file cannot be turned into slides."""
    out = os.path.join(workdir, "slides.json")
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    try:
        done = subprocess.run(
            [sys.executable, "-m", "converters.pptx_slides", source, workdir, prefix, out],
            cwd=root, capture_output=True, text=True, timeout=timeout, check=False,
        )
    except (OSError, subprocess.TimeoutExpired):
        logger.exception("A PowerPoint file could not be read")
        return None
    if done.returncode != 0 or not os.path.isfile(out):
        logger.warning("A PowerPoint file could not be turned into slides: %s", done.stderr[-500:])
        return None
    with open(out, encoding="utf-8") as handle:
        return json.load(handle)


if __name__ == "__main__":
    _made = convert(*sys.argv[1:4])
    with open(sys.argv[4], "w", encoding="utf-8") as _handle:
        json.dump(_made, _handle)
