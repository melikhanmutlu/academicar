"""A presentation as a PowerPoint file (presenter mode, "Download as PowerPoint").

The browser draws the slides, so it also measures them: ``presenter-pptx.js``
sends every part with its place on a page of 1280 by 720, and the pictures it
took (3D views, a design's artwork, PDF pages). Here they become a .pptx whose
texts, shapes, lines, tables and charts can be edited. What was sent is only
trusted as numbers, words and pictures; pictures and videos of the slides are
read from the presentation's own files."""

from __future__ import annotations

import io
import json
import logging
import math
import os
import re
import tempfile
import threading

from flask import Blueprint, abort, current_app, jsonify, request, send_file
from flask_login import login_required
from lxml import etree
from PIL import Image
from pptx import Presentation
from pptx.chart.data import CategoryChartData
from pptx.dml.color import RGBColor
from pptx.enum.chart import XL_CHART_TYPE, XL_LABEL_POSITION, XL_LEGEND_POSITION
from pptx.enum.shapes import MSO_CONNECTOR, MSO_SHAPE
from pptx.enum.text import MSO_ANCHOR, PP_ALIGN
from pptx.oxml.ns import qn
from pptx.util import Emu, Pt

from extensions import limiter
from presentation import MAX_SLIDES, MEDIA_NAME, _presenter_material_or_abort
from services.r2_mirror import ensure_local

logger = logging.getLogger(__name__)
talk_export_bp = Blueprint("talk_export", __name__)

WIDTH, HEIGHT = 1280, 720
EMU = 9525  # one pixel: the page is 13.33 inches wide, PowerPoint's own 16:9
MAX_PARTS = 400  # on one slide
MAX_FILES = 1500
MAX_UPLOAD = 200 * 1024 * 1024
MAX_PIXELS = 40_000_000
MAX_VIDEOS = 60 * 1024 * 1024  # held in memory while the file is written
WAIT_SECONDS = 90
SHAPES = {
    "rect": MSO_SHAPE.RECTANGLE, "round": MSO_SHAPE.ROUNDED_RECTANGLE, "ellipse": MSO_SHAPE.OVAL, "triangle": MSO_SHAPE.ISOSCELES_TRIANGLE,
    "diamond": MSO_SHAPE.DIAMOND, "pentagon": MSO_SHAPE.REGULAR_PENTAGON, "hexagon": MSO_SHAPE.HEXAGON, "octagon": MSO_SHAPE.OCTAGON,
    "star": MSO_SHAPE.STAR_5_POINT, "chevron": MSO_SHAPE.CHEVRON, "block": MSO_SHAPE.RIGHT_ARROW, "parallelogram": MSO_SHAPE.PARALLELOGRAM,
    "cross": MSO_SHAPE.CROSS, "bubble": MSO_SHAPE.ROUNDED_RECTANGULAR_CALLOUT,
}
ALIGN = {"left": PP_ALIGN.LEFT, "center": PP_ALIGN.CENTER, "right": PP_ALIGN.RIGHT, "justify": PP_ALIGN.JUSTIFY}
CHARTS = {"bar": XL_CHART_TYPE.COLUMN_CLUSTERED, "line": XL_CHART_TYPE.LINE_MARKERS, "pie": XL_CHART_TYPE.PIE, "ring": XL_CHART_TYPE.DOUGHNUT}
TRANSITIONS = {
    "fade": "<p:fade/>", "flip": "<p:fade/>", "morph": "<p:fade/>", "push": '<p:push dir="l"/>', "cover": '<p:cover dir="l"/>',
    "wipe": '<p:wipe dir="r"/>', "circle": "<p:circle/>", "zoom": '<p:zoom dir="in"/>',
}
CONTROL = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\ufffe\uffff\ud800-\udfff]")
PML = "http://schemas.openxmlformats.org/presentationml/2006/main"
_one_at_a_time = threading.Lock()


class BadSlides(ValueError):
    pass


def _num(value, low=-20000.0, high=20000.0, default=0.0) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
        return default
    return min(high, max(low, float(value)))


def _emu(value) -> Emu:
    return Emu(round(_num(value) * EMU))


def _words(value, limit=4000) -> str:
    return CONTROL.sub("", value)[:limit] if isinstance(value, str) else ""


def _list(value, limit) -> list:
    return value[:limit] if isinstance(value, list) else []


def _color(value) -> tuple[str, float] | None:
    if isinstance(value, list) and len(value) == 2 and isinstance(value[0], str) and re.fullmatch(r"[0-9a-f]{6}", value[0]):
        return value[0].upper(), _num(value[1], 0, 1, 1)
    return None


def _paint(fill, color) -> None:
    """``fill`` (of a shape, a line or a letter) in the colour, see-through if it is."""
    if color is None:
        fill.background()
        return
    fill.solid()
    fill.fore_color.rgb = RGBColor.from_string(color[0])
    if color[1] < 0.995:
        node = fill._xPr.find(qn("a:solidFill"))[0]
        etree.SubElement(node, qn("a:alpha")).set("val", str(round(color[1] * 100000)))


class _Book:
    def __init__(self, files: dict, media_path):
        self.files, self.media_path = files, media_path
        self.pptx = Presentation()
        stretch = WIDTH * EMU / self.pptx.slide_width
        self.pptx.slide_width, self.pptx.slide_height = Emu(WIDTH * EMU), Emu(HEIGHT * EMU)
        tall = HEIGHT * EMU / 6858000
        # python-pptx starts from a 4:3 file: its layouts, for slides added later in PowerPoint, take the new shape.
        for page in (self.pptx.slide_master, *self.pptx.slide_layouts):
            for node in page._element.iter(qn("a:off"), qn("a:ext")):
                for key, by in (("x", stretch), ("cx", stretch), ("y", tall), ("cy", tall)):
                    if node.get(key):
                        node.set(key, str(round(int(node.get(key)) * by)))
        self.titled, self.plain = self.pptx.slide_layouts[5], self.pptx.slide_layouts[6]
        self.video_bytes = self.still_videos = 0
        self.ready: dict = {}  # picture -> what python-pptx can read

    # ---- pictures ----------------------------------------------------------
    def picture(self, part) -> io.BytesIO:
        """The picture a part names, in a kind PowerPoint knows."""
        media, file = part.get("media"), part.get("file")
        key = media if isinstance(media, str) else file if isinstance(file, int) and not isinstance(file, bool) else None
        if key not in self.ready:
            source = self.media_path(key) if isinstance(key, str) else self.files.get(key)
            if source is None:
                raise BadSlides("a picture is missing")
            self.ready[key] = _readable(source)
        return io.BytesIO(self.ready[key])

    # ---- one slide ---------------------------------------------------------
    def add(self, raw) -> None:
        raw = raw if isinstance(raw, dict) else {}
        parts = [part for part in _list(raw.get("parts"), MAX_PARTS) if isinstance(part, dict)]
        title = next((part for part in parts if part.get("title") is True and part.get("t") == "text"), None)
        slide = self.pptx.slides.add_slide(self.titled if title else self.plain)
        self.ground(slide, raw)
        for part in parts:
            draw = {
                "text": self.text, "shape": self.shape, "line": self.line, "picture": self.add_picture,
                "video": self.video, "table": self.table, "chart": self.chart,
            }.get(part.get("t"))
            if draw is None:
                continue
            made = draw(slide, part) if part is not title else self.title(slide, part)
            if made is not None and _num(part.get("r")):
                made.rotation = _num(part["r"], -360, 360)
        notes = _words(raw.get("notes"), 6000).strip()
        if notes:
            slide.notes_slide.notes_text_frame.text = notes
        kind = TRANSITIONS.get(raw.get("transition"))
        if kind:
            node = etree.fromstring(f'<p:transition xmlns:p="{PML}" spd="med">{kind}</p:transition>')
            slide._element.find(qn("p:clrMapOvr")).addnext(node)

    def ground(self, slide, raw) -> None:
        color = _color(raw.get("color")) or ("FFFFFF", 1)
        fill = slide.background.fill
        fill.solid()
        fill.fore_color.rgb = RGBColor.from_string(color[0])
        if isinstance(raw.get("ground"), int):
            _, relation = slide.part.get_or_add_image_part(self.picture({"file": raw["ground"]}))
            solid = slide._element.cSld.find(f".//{qn('p:bgPr')}/{qn('a:solidFill')}")
            blip = etree.fromstring(
                '<a:blipFill xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main" '
                'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships" rotWithShape="1">'
                f'<a:blip r:embed="{relation}"/><a:stretch><a:fillRect/></a:stretch></a:blipFill>')
            solid.getparent().replace(solid, blip)

    @staticmethod
    def place(part) -> tuple[Emu, Emu, Emu, Emu]:
        return _emu(part.get("x")), _emu(part.get("y")), Emu(max(1, _emu(part.get("w")))), Emu(max(1, _emu(part.get("h"))))

    # ---- words -------------------------------------------------------------
    def title(self, slide, part):
        shape = slide.shapes.title
        shape.left, shape.top, shape.width, shape.height = self.place(part)
        # Drawn where the text comes in its turn, not under everything.
        slide.shapes._spTree.append(shape._element)
        self.write(shape.text_frame, part)
        # With a wider font on another computer a title grows upwards, not over the text below it.
        shape.text_frame.vertical_anchor = MSO_ANCHOR.BOTTOM
        return shape

    def text(self, slide, part):
        shape = slide.shapes.add_textbox(*self.place(part))
        if _color(part.get("fill")):
            _paint(shape.fill, _color(part["fill"]))
        self.write(shape.text_frame, part)
        return shape

    def write(self, frame, part, middle=False) -> None:
        frame.word_wrap = part.get("free") is not True  # words on one line stay on it in any font
        frame.vertical_anchor = MSO_ANCHOR.MIDDLE if middle or part.get("middle") is True else MSO_ANCHOR.TOP
        pad = [_emu(side) for side in _list(part.get("pad"), 4)]
        frame.margin_left, frame.margin_top, frame.margin_right, frame.margin_bottom = pad if len(pad) == 4 else (Emu(0),) * 4
        # The words keep their size: PowerPoint would shrink a title that does not fit.
        properties = frame._txBody.bodyPr
        for node in properties.findall(qn("a:normAutofit")) + properties.findall(qn("a:spAutoFit")):
            properties.remove(node)
        if properties.find(qn("a:noAutofit")) is None:
            properties.insert(0, etree.Element(qn("a:noAutofit")))
        for n, line in enumerate(_list(part.get("lines"), 200)):
            line = line if isinstance(line, dict) else {}
            paragraph = frame.paragraphs[0] if not n else frame.add_paragraph()
            paragraph.alignment = ALIGN.get(line.get("align"), PP_ALIGN.LEFT)
            paragraph.space_before, paragraph.space_after = Pt(_num(line.get("before"), 0, 500) * 0.75), Pt(0)
            runs = [run for run in _list(line.get("runs"), 200) if isinstance(run, dict)]
            size = max([_num(run.get("size"), 1, 800, 18) for run in runs] or [18])
            if _num(line.get("lh"), 0, 1200):
                paragraph.line_spacing = Pt(round(_num(line["lh"], 0, 1200) * 0.75, 1))
            self.bullet(paragraph, line)
            for run in runs:
                words = _words(run.get("text"))
                if not words:
                    continue
                self.letters(paragraph, words, run)
            if not paragraph.runs:  # an empty line keeps its height
                etree.SubElement(paragraph._p, qn("a:endParaRPr")).set("sz", str(round(size * 75)))

    @staticmethod
    def letters(paragraph, words, style) -> None:
        run = paragraph.add_run()
        run.text = words.replace("\t", "    ")
        font = run.font
        font.size = Pt(round(_num(style.get("size"), 1, 800, 18) * 0.75, 1))
        font.bold, font.italic = style.get("bold") is True, style.get("italic") is True
        if style.get("underline") is True:
            font.underline = True
        name = _words(style.get("font"), 60).strip() or "Arial"
        properties = run._r.get_or_add_rPr()
        _paint(font.fill, _color(style.get("color")) or ("202020", 1))
        for tag in ("a:latin", "a:ea", "a:cs"):
            etree.SubElement(properties, qn(tag)).set("typeface", name)
        if _num(style.get("gap"), -40, 40):
            properties.set("spc", str(round(_num(style["gap"], -40, 40) * 75)))

    @staticmethod
    def bullet(paragraph, line) -> None:
        properties = paragraph._p.get_or_add_pPr()
        hang, indent = _num(line.get("hang"), 0, 600), _num(line.get("indent"), 0, 1200)
        mark = _words(line.get("mark"), 5)
        if not mark:
            properties.set("marL", str(round(indent * EMU)))
            properties.set("indent", "0")
            etree.SubElement(properties, qn("a:buNone"))
            return
        properties.set("marL", str(round((indent + hang) * EMU)))
        properties.set("indent", str(-round(hang * EMU)))
        color = _color(line.get("markColor"))
        if color:
            etree.SubElement(etree.SubElement(properties, qn("a:buClr")), qn("a:srgbClr")).set("val", color[0])
        etree.SubElement(properties, qn("a:buFont")).set("typeface", "Arial" if not mark[0].isdigit() else "+mj-lt")
        if mark[0].isdigit():
            node = etree.SubElement(properties, qn("a:buAutoNum"))
            node.set("type", "arabicPeriod")
            number = int(re.match(r"\d+", mark).group())
            if number > 1:
                node.set("startAt", str(min(number, 32767)))
        else:
            etree.SubElement(properties, qn("a:buChar")).set("char", mark[0])

    # ---- shapes and lines --------------------------------------------------
    def shape(self, slide, part):
        kind = part.get("kind") if part.get("kind") in SHAPES else "rect"
        shape = slide.shapes.add_shape(SHAPES[kind], *self.place(part))
        self.no_theme(shape)
        if kind == "round":
            side = max(1.0, min(_num(part.get("w")), _num(part.get("h"))))
            shape.adjustments[0] = min(0.5, _num(part.get("radius"), 0, 2000) / side)
        elif kind == "bubble":
            shape.adjustments[0], shape.adjustments[1] = -0.3, 0.7
            shape.height = Emu(round(shape.height * 0.78))  # the tip hangs below the box
        _paint(shape.fill, _color(part.get("fill")))
        if part.get("fade") is True and _color(part.get("fill")):
            self.fade(shape, _color(part["fill"]))
        self.stroke(shape.line, part)
        if part.get("lines"):
            self.write(shape.text_frame, part, middle=True)
        return shape

    @staticmethod
    def fade(shape, color) -> None:
        """Clear at the top, the colour at the bottom: behind words on a picture."""
        solid = shape._element.spPr.find(qn("a:solidFill"))
        stops = "".join(f'<a:gs pos="{at}"><a:srgbClr val="{color[0]}"><a:alpha val="{round(seen * 100000)}"/></a:srgbClr></a:gs>' for at, seen in ((0, 0), (100000, color[1])))
        solid.getparent().replace(solid, etree.fromstring(
            f'<a:gradFill xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main" rotWithShape="1"><a:gsLst>{stops}</a:gsLst><a:lin ang="5400000" scaled="0"/></a:gradFill>'))

    @staticmethod
    def no_theme(shape) -> None:
        style = shape._element.find(qn("p:style"))
        if style is not None:
            shape._element.remove(style)

    @staticmethod
    def stroke(line, part) -> None:
        color, width = _color(part.get("stroke")), _num(part.get("width"), 0, 200)
        if not color or not width:
            line.fill.background()
            return
        line.width = Pt(round(width * 0.75, 2))
        _paint(line.fill, color)
        if part.get("dash") is True:
            etree.SubElement(line._get_or_add_ln(), qn("a:prstDash")).set("val", "dash")

    def line(self, slide, part):
        ends = [[_num(value) for value in _list(part.get(key), 2)] for key in ("from", "to", "by")]
        if any(len(spot) != 2 for spot in ends[:2]):
            return None
        (x1, y1), (x2, y2) = ends[:2]
        if len(ends[2]) == 2:
            made = self.bent(slide, ends)
        else:
            made = slide.shapes.add_connector(MSO_CONNECTOR.STRAIGHT, _emu(x1), _emu(y1), _emu(x2), _emu(y2))
            self.no_theme(made)
        self.stroke(made.line, part)
        ln = made.line._get_or_add_ln()
        for key, tag in (("start", "a:headEnd"), ("end", "a:tailEnd")):
            if part.get(key) is True:
                etree.SubElement(ln, qn(tag)).set("type", "triangle")

    def bent(self, slide, ends):
        left, top = (min(spot[axis] for spot in ends) for axis in (0, 1))
        wide, tall = (max(1.0, max(spot[axis] for spot in ends) - low) for axis, low in ((0, left), (1, top)))
        at = [f'<a:pt x="{round((x - left) * EMU)}" y="{round((y - top) * EMU)}"/>' for x, y in ends]
        made = slide.shapes.add_shape(MSO_SHAPE.RECTANGLE, *(Emu(round(value * EMU)) for value in (left, top, wide, tall)))
        self.no_theme(made)
        made.fill.background()
        properties = made._element.spPr
        properties.replace(properties.find(qn("a:prstGeom")), etree.fromstring(
            '<a:custGeom xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main"><a:avLst/><a:gdLst/><a:ahLst/><a:cxnLst/>'
            f'<a:rect l="0" t="0" r="r" b="b"/><a:pathLst><a:path w="{round(wide * EMU)}" h="{round(tall * EMU)}" fill="none">'
            f'<a:moveTo>{at[0]}</a:moveTo><a:quadBezTo>{at[2]}{at[1]}</a:quadBezTo></a:path></a:pathLst></a:custGeom>'))
        return made

    # ---- pictures and videos -----------------------------------------------
    def add_picture(self, slide, part):
        made = slide.shapes.add_picture(self.picture(part), *self.place(part))
        crop = [_num(cut, 0, 0.98) for cut in _list(part.get("crop"), 4)]
        if len(crop) == 4 and crop[0] + crop[2] < 0.99 and crop[1] + crop[3] < 0.99:
            made.crop_left, made.crop_top, made.crop_right, made.crop_bottom = crop
        made._element.nvPicPr.cNvPr.set("descr", _words(part.get("alt"), 300))
        seen = _num(part.get("o"), 0, 1, 1)
        if seen < 0.995:
            etree.SubElement(made._element.blipFill.find(qn("a:blip")), qn("a:alphaModFix")).set("amt", str(round(seen * 100000)))
        link = _words(part.get("link"), 500)
        if link and link.startswith((current_app.config.get("SITE_URL") or "\0", request.host_url)):
            made.click_action.hyperlink.address = link
        return made

    def video(self, slide, part):
        path = self.media_path(part.get("media"))
        size = os.path.getsize(path) if path else 0
        if not path or not path.endswith(".mp4") or self.video_bytes + size > MAX_VIDEOS:
            self.still_videos += 1
            return self.add_picture(slide, {**part, "media": None})
        self.video_bytes += size
        return slide.shapes.add_movie(path, *self.place(part), poster_frame_image=self.picture({"file": part.get("file")}), mime_type="video/mp4")

    # ---- tables and charts -------------------------------------------------
    def table(self, slide, part):
        rows = [[_words(cell, 400) for cell in _list(row, 20)] for row in _list(part.get("rows"), 40)]
        wide = max((len(row) for row in rows), default=0)
        if not wide:
            return None
        made = slide.shapes.add_table(len(rows), wide, *self.place(part))
        table = made.table
        properties = table._tbl.tblPr
        for name in list(properties.attrib):
            del properties.attrib[name]
        properties.find(qn("a:tableStyleId")).text = "{2D5ABB26-0587-4C30-8999-92F81FD0307C}"  # no style, no grid
        head = part.get("head") is True
        if head:
            properties.set("firstRow", "1")
        for column, width in zip(table.columns, _list(part.get("columns"), wide)):
            column.width = _emu(max(1, _num(width)))
        for row, height in zip(table.rows, _list(part.get("heights"), len(rows))):
            row.height = _emu(max(1, _num(height)))
        pad = [_emu(side) for side in _list(part.get("pad"), 2)]
        rule, accent, fill = (_color(part.get(key)) for key in ("rule", "accent", "fill"))
        for r, row in enumerate(rows):
            for c in range(wide):
                cell = table.cell(r, c)
                if len(pad) == 2:
                    cell.margin_left = cell.margin_right = pad[0]
                    cell.margin_top = cell.margin_bottom = pad[1]
                top = head and not r
                for n, words in enumerate((row[c] if c < len(row) else "").split("\n")):
                    paragraph = cell.text_frame.paragraphs[0] if not n else cell.text_frame.add_paragraph()
                    self.letters(paragraph, words, {"size": part.get("size"), "font": part.get("font"), "color": part.get("color"), "bold": top})
                self.cell_look(cell, accent if top else rule, 2.0 if top else 0.75, fill)
        return None  # a table cannot be turned in PowerPoint

    @staticmethod
    def cell_look(cell, color, width, fill) -> None:
        properties = cell._tc.get_or_add_tcPr()
        if color:
            line = etree.SubElement(properties, qn("a:lnB"))
            line.set("w", str(round(width * 12700)))
            etree.SubElement(etree.SubElement(line, qn("a:solidFill")), qn("a:srgbClr")).set("val", color[0])
        _paint(cell.fill, fill)

    def chart(self, slide, part):
        rows = [[_words(cell, 200) for cell in _list(row, 20)] for row in _list(part.get("rows"), 40)]
        rows = [row for n, row in enumerate(rows) if not n or any(row)]
        if len(rows) < 2 or len(rows[0]) < 2:
            return None
        kind = part.get("kind") if part.get("kind") in CHARTS else "bar"
        round_one = kind in ("pie", "ring")
        names = rows[0][1:2] if round_one else rows[0][1:]
        percent = any("%" in cell for row in rows for cell in row)
        shown = '0.##"%"' if percent else "General"
        data = CategoryChartData(number_format=shown)
        data.categories = [row[0] if row else "" for row in rows[1:]]
        for n, name in enumerate(names, 1):
            data.add_series(name or str(n), [_value(row[n]) if n < len(row) else None for row in rows[1:]])
        made = slide.shapes.add_chart(CHARTS[kind], *self.place(part), data)
        chart = made.chart
        size = Pt(round(_num(part.get("size"), 4, 200, 16) * 0.75, 1))
        ink, soft, rule = (_color(part.get(key)) or default for key, default in (("color", ("202020", 1)), ("soft", ("4A4A4A", 1)), ("rule", ("E8E8E8", 1))))
        colors = [_color(value) or ("888888", 1) for value in _list(part.get("series"), 8)] or [("FF682C", 1)]
        chart.font.size, chart.font.name = size, _words(part.get("font"), 60) or "Arial"
        chart.font.color.rgb = RGBColor.from_string(ink[0])
        chart.has_title = False
        chart.has_legend = round_one or len(names) > 1
        if chart.has_legend:
            chart.legend.position = XL_LEGEND_POSITION.RIGHT if round_one else XL_LEGEND_POSITION.TOP
            chart.legend.include_in_layout = False
        plot = chart.plots[0]
        if round_one:
            plot.vary_by_categories = True
            series = plot.series[0]
            for n in range(len(rows) - 1):
                _paint(series.points[n].format.fill, colors[n % len(colors)])
        else:
            for n, series in enumerate(plot.series):
                color = colors[n % len(colors)]
                if kind == "line":
                    series.smooth = False
                    _paint(series.format.line.fill, color)
                    _paint(series.marker.format.fill, color)
                    _paint(series.marker.format.line.fill, color)
                else:
                    _paint(series.format.fill, color)
            value, category = chart.value_axis, chart.category_axis
            value.major_gridlines.format.line.color.rgb = RGBColor.from_string(rule[0])
            value.format.line.fill.background()
            category.format.line.color.rgb = RGBColor.from_string(soft[0])
            for axis in (value, category):
                axis.tick_labels.font.size = size
                axis.tick_labels.font.color.rgb = RGBColor.from_string(soft[0])
            if kind == "bar":
                plot.gap_width, plot.overlap = 40, 0
        if kind != "line":
            plot.has_data_labels = True
            labels = plot.data_labels
            labels.show_value, labels.number_format, labels.number_format_is_linked = True, shown, False
            labels.font.size = size
            if kind == "bar":
                labels.position = XL_LABEL_POSITION.OUTSIDE_END
            else:
                labels.font.color.rgb = RGBColor(255, 255, 255)
        return None


def _value(text: str) -> float | None:
    """As presenter-kit.js reads a cell: "1,5 %" is 1.5."""
    match = re.match(r"[+-]?(\d+\.?\d*|\.\d+)", re.sub(r"[\s%]", "", text).replace(",", ".", 1))
    return float(match.group()) if match else None


def _readable(source) -> bytes:
    """A picture's bytes as PNG, JPEG or GIF, checked to be one."""
    try:
        with Image.open(source) as image:
            if image.width * image.height > MAX_PIXELS:
                raise BadSlides("a picture is too large")
            if image.format in ("PNG", "JPEG", "GIF"):
                image.verify()
            else:
                out = io.BytesIO()
                clear = image.mode in ("RGBA", "LA", "P")
                image.convert("RGBA" if clear else "RGB").save(out, "PNG" if clear else "JPEG", quality=90)
                return out.getvalue()
    except (OSError, SyntaxError, ValueError, Image.DecompressionBombError) as error:
        raise BadSlides("a picture cannot be read") from error
    if isinstance(source, str):
        with open(source, "rb") as handle:
            return handle.read()
    source.seek(0)
    return source.read()


def build(slides, files: dict, media_path, title: str, out) -> int:
    """Writes the file to ``out``; returns how many videos are pictures in it."""
    book = _Book(files, media_path)
    for raw in _list(slides, MAX_SLIDES * 2):
        book.add(raw)
    if not len(book.pptx.slides):
        raise BadSlides("no slides")
    book.pptx.core_properties.title = title
    book.pptx.core_properties.author = ""
    book.pptx.save(out)
    return book.still_videos


@talk_export_bp.route("/p/<slug>/materials/<int:attachment_id>/present/pptx", methods=["POST"])
@login_required
@limiter.limit("20 per hour")
def make_pptx(slug, attachment_id):
    _, attachment = _presenter_material_or_abort(slug, attachment_id)
    if (request.content_length or 0) > MAX_UPLOAD:
        return jsonify({"ok": False, "error": "The presentation is too large for one PowerPoint file. Hide some slides and try again."}), 413
    folder = current_app.config["PDF_FOLDER"]

    def media_path(name):
        match = MEDIA_NAME.fullmatch(name) if isinstance(name, str) else None
        if not match or int(match.group(1)) != attachment.id:
            return None
        path = os.path.join(folder, name)
        ensure_local(path, f"pdfs/{name}")
        return path if os.path.isfile(path) else None

    if "slides" not in request.files or len(request.files) > MAX_FILES:
        abort(400)
    try:
        slides = json.load(request.files["slides"].stream)
    except (ValueError, RecursionError):
        abort(400)
    files = {int(name[1:]): file.stream for name, file in request.files.items() if re.fullmatch(r"f\d{1,5}", name)}
    if not _one_at_a_time.acquire(timeout=WAIT_SECONDS):
        return jsonify({"ok": False, "error": "Another PowerPoint file is being made. Try again in a minute."}), 503
    out = tempfile.TemporaryFile()
    try:
        stills = build(slides, files, media_path, (attachment.title or "")[:250], out)
    except BadSlides as error:
        out.close()
        logger.warning("PowerPoint file of talk %s refused: %s", attachment.id, error)
        return jsonify({"ok": False, "error": "The PowerPoint file could not be prepared. Check the connection and try again."}), 400
    finally:
        _one_at_a_time.release()
    out.seek(0)
    response = send_file(out, mimetype="application/vnd.openxmlformats-officedocument.presentationml.presentation", as_attachment=True, download_name="presentation.pptx")
    response.headers["X-Still-Videos"] = str(stills)
    response.headers["Cache-Control"] = "no-store"
    return response
