"""Turkish version of the site under /tr.

Templates and scripts stay English; the Turkish text lives in ``translations/tr``:

- ``text.json``    {English: Turkish} for visible text, labels and server messages.
  Inline tags and expressions are numbered: ``Open <1>pricing</1> for {0}``.
- ``code.json``    {file: {English literal: Turkish}} for strings inside scripts.
- ``source.json``  {file: [[English source, Turkish source], ...]} for the few
  places where the sentence itself has to be built differently.

``/tr/...`` is served by the same routes: the prefix moves to SCRIPT_NAME, so
``url_for`` keeps people in Turkish. ``tools/i18n_tr.py`` lists missing text.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
from contextlib import contextmanager
from contextvars import ContextVar
from functools import lru_cache
from urllib.parse import urlsplit

from flask import (
    Flask, Response, current_app, get_flashed_messages, has_request_context, redirect, request,
)
from flask.templating import Environment
from jinja2 import BaseLoader

from blog_content_tr import english_slug, turkish_posts, turkish_slug

ROOT = os.path.dirname(os.path.abspath(__file__))
CATALOG_DIR = os.path.join(ROOT, "translations", "tr")
COOKIE = "site_lang"
PREFIX = "/tr"

# Never carry the prefix: files, callbacks registered elsewhere, printed links.
NEUTRAL_ENDPOINTS = {
    "auth.google_callback", "payment_webhook", "robots_txt", "sitemap_xml", "health", "health_worker",
    "model_resolver", "scenes.scene_resolver", "comparisons.view", "project_share", "presentation.shared_talk",
    "talk_live.remote_page", "talk_live.audience_view", "talk_audience.join_page", "talk_follow.follow_page",
    "serve_glb", "serve_poster", "serve_collage", "serve_blog_image", "serve_institution_logo",
    "qr_image", "qr_image_paper", "presentation.presenter_service_worker",
}
# Links people share: one address for everyone, in the visitor's language.
VISITOR_ENDPOINTS = {
    "model_resolver", "view_model", "paper_public", "project_share", "scenes.scene_resolver",
    "comparisons.view", "institution_showcase", "presentation.shared_talk", "presentation.shared_talk_viewer",
    "talk_live.remote_page", "talk_live.audience_view", "talk_audience.join_page", "talk_follow.follow_page",
}
# Pages search engines should list in both languages.
INDEXED_ENDPOINTS = {
    "landing", "pricing", "faq", "about", "ar_for_index", "ar_for", "institutional_inquiry",
    "contact", "contact_info", "demo_mitochondria_ar", "demo_dashboard", "demo_institution",
}
LEGAL_ENDPOINTS = {
    "terms", "privacy", "data_protection", "content_policy", "refund_policy", "distance_sales_agreement",
}
# English only for now: /tr sends people to the English page.
ENGLISH_ENDPOINTS = {"home_design", "promo_contents", "medical_tr"}
# The blog has only the posts in blog_content_tr.py, each under its own Turkish slug.
BLOG_ENDPOINTS = {"blog_index", "blog_post"}

_override: ContextVar[str | None] = ContextVar("site_language", default=None)


# --- Which language -------------------------------------------------------

def _path_language(path: str) -> str:
    return "tr" if path == PREFIX or path.startswith(PREFIX + "/") else "en"


def _request_language() -> str:
    if request.environ.get("academicar.lang") == "tr":
        return "tr"
    endpoint = request.endpoint
    is_page = request.method in {"GET", "HEAD"} and not request.headers.get("X-CSRFToken")
    if is_page and endpoint not in VISITOR_ENDPOINTS and endpoint != "auth.google_callback":
        if request.headers.get("Sec-Fetch-Dest") != "empty":
            return "en"
    # Script calls and form posts answer in the language of the page they come from.
    referrer = urlsplit(request.referrer or "")
    if referrer.netloc == request.host and endpoint != "auth.google_callback":
        if _path_language(referrer.path) == "tr":
            return "tr"
        if endpoint not in VISITOR_ENDPOINTS and not _is_visitor_path(referrer.path):
            return "en"
        if endpoint in VISITOR_ENDPOINTS and not _is_visitor_path(referrer.path):
            return "en"
    from flask_login import current_user

    saved = current_user.locale if current_user.is_authenticated else None
    saved = saved or request.cookies.get(COOKIE)
    if saved in {"tr", "en"}:
        return saved
    if endpoint == "auth.google_callback":
        return "en"
    return "tr" if request.accept_languages.best_match(["en", "tr"], default="en") == "tr" else "en"


def _is_visitor_path(path: str) -> bool:
    if path.startswith("/p/") and path.endswith("/present"):
        return False  # presenter mode has its own /tr address; what it saves offline must match the open page
    return path.startswith(("/m/", "/s/", "/c/", "/t/", "/r/", "/l/", "/j/", "/view/", "/p/", "/i/", "/share/"))


def language() -> str:
    """"tr" or "en" for the current request (or the ``use_language`` block)."""
    forced = _override.get()
    if forced:
        return forced
    if not has_request_context():
        return "en"
    chosen = request.environ.get("academicar.chosen")
    if chosen is None:
        chosen = _request_language()
        request.environ["academicar.chosen"] = chosen
    return chosen


@contextmanager
def use_language(value: str | None):
    """Render in a given language, e.g. an email in its reader's language."""
    token = _override.set("tr" if value == "tr" else "en")
    try:
        yield
    finally:
        _override.reset(token)


def legal_pages_ready() -> bool:
    return bool(current_app.config.get("TR_LEGAL_PAGES"))


def has_turkish(endpoint: str | None) -> bool:
    """Whether a public page is listed in both languages (hreflang, sitemap)."""
    if endpoint == "blog_post" and has_request_context():
        slug = (request.view_args or {}).get("slug", "")
        return bool(turkish_slug(slug) or english_slug(slug))
    if endpoint == "blog_index":
        return bool(turkish_posts())
    return endpoint in INDEXED_ENDPOINTS or (endpoint in LEGAL_ENDPOINTS and legal_pages_ready())


# --- Catalog --------------------------------------------------------------

def _load(name: str) -> dict:
    path = os.path.join(CATALOG_DIR, name)
    if not os.path.exists(path):
        return {}
    with open(path, encoding="utf-8") as handle:
        return json.load(handle)


@lru_cache(maxsize=1)
def catalog() -> tuple[dict, dict, dict]:
    return _load("text.json"), _load("code.json"), _load("source.json")


_REGEX = re.compile(r"/(?:\\.|\[(?:\\.|[^\]\\\n])*\]|[^/\\\n\[])+/[a-z]*")  # a JavaScript one
_PLACEHOLDER = re.compile(r"\{(\d+)\}")


@lru_cache(maxsize=1)
def _patterns() -> dict[str, list]:
    """Messages with values in them, grouped by their first word."""
    groups: dict[str, list] = {}
    for english, turkish in catalog()[0].items():
        if not _PLACEHOLDER.search(english) or "<" in english:
            continue
        parts = _PLACEHOLDER.split(english)
        if len("".join(parts[::2]).strip()) < 3:
            continue
        regex, seen = "", set()
        for index, part in enumerate(parts):
            if index % 2 == 0:
                regex += re.escape(part)
            elif part in seen:
                regex += f"(?P=v{part})"
            else:
                seen.add(part)
                regex += f"(?P<v{part}>.+?)"
        word = parts[0].split(" ")[0] if " " in parts[0] else ""
        groups.setdefault(word, []).append((len(english), re.compile(regex, re.S), turkish))
    for rows in groups.values():
        rows.sort(key=lambda row: -row[0])
    return groups


_MONTHS = dict(zip(
    "Jan Feb Mar Apr May Jun Jul Aug Sep Oct Nov Dec".split(),
    "Oca Şub Mar Nis May Haz Tem Ağu Eyl Eki Kas Ara".split(),
))
_FULL_MONTHS = dict(zip(
    "January February March April May June July August September October November December".split(),
    "Ocak Şubat Mart Nisan Mayıs Haziran Temmuz Ağustos Eylül Ekim Kasım Aralık".split(),
))
_DATE_MDY = re.compile(r"([A-Z][a-z]{2}) (\d{1,2}), (\d{4})(.*)", re.S)
_DATE_DMY = re.compile(r"(\d{1,2}) ([A-Z][a-z]{2}) (\d{4})(.*)", re.S)
_DATE_MD = re.compile(r"([A-Z][a-z]{2}) (\d{2})")
_DATE_MY = re.compile(r"([A-Z][a-z]+) (\d{4})")


@lru_cache(maxsize=4096)
def _translate(text: str, strict: bool = False) -> str:
    """``strict`` keeps user text that only resembles a short message as it is."""
    table = catalog()[0]
    core = " ".join(text.split())
    if core in table:
        head = text[: len(text) - len(text.lstrip())]
        return head + table[core] + text[len(text.rstrip()):]
    if match := _DATE_MDY.fullmatch(text):
        if match[1] in _MONTHS:
            return f"{int(match[2])} {_MONTHS[match[1]]} {match[3]}{match[4]}"
    if match := _DATE_DMY.fullmatch(text):
        if match[2] in _MONTHS:
            return f"{int(match[1])} {_MONTHS[match[2]]} {match[3]}{match[4]}"
    if match := _DATE_MD.fullmatch(text):
        if match[1] in _MONTHS:
            return f"{int(match[2])} {_MONTHS[match[1]]}"
    if match := _DATE_MY.fullmatch(text):
        month = _FULL_MONTHS.get(match[1]) or _MONTHS.get(match[1])
        if month:
            return f"{month} {match[2]}"
    groups = _patterns()
    head, tail = text[: len(text) - len(text.lstrip())], text[len(text.rstrip()):]
    text = text.strip()
    for word in (text.split(" ")[0], ""):
        for _, regex, turkish in groups.get(word, ()):
            match = regex.fullmatch(text)
            if match and not strict and any(re.search(r"[.!?] [A-Z]", value) for value in match.groups()):
                continue  # two sentences joined; ``translate`` takes them one by one
            if match and strict and len(_LETTER.findall(_PLACEHOLDER.sub("", turkish))) < 20:
                if not all(re.fullmatch(r"[\d.,]+", value) for value in match.groups()):
                    continue
            if match:
                values = {key[1:]: value for key, value in match.groupdict().items()}
                return head + _PLACEHOLDER.sub(lambda m: _translate(values.get(m[1], m[0])), turkish) + tail
    return head + text + tail


def translate(value):
    """Turkish for a server message when the page is Turkish; anything else unchanged."""
    if type(value) is not str or len(value) > 2000 or language() != "tr":
        return value
    turkish = _translate(value)
    if turkish == value:  # several messages joined into one, such as form errors
        turkish = " ".join(_translate(part) for part in re.split(r"(?<=[.!?]) (?=[A-Z])", value))
    return turkish


def translate_shown(value):
    """The ``tr`` filter around every value a Turkish template prints."""
    if type(value) is not str or len(value) > 2000 or language() != "tr":
        return value
    return _translate(value, True)


def translate_email(subject: str, body: str) -> tuple[str, str]:
    """An email in Turkish, line by line, with its links leading to Turkish pages."""
    with use_language("tr"):
        body = "\n".join(translate(line) for line in body.split("\n"))
        subject = translate(subject)
    site = (current_app.config.get("SITE_URL") or "").strip().rstrip("/")
    if site:
        pages = "dashboard|auth|projects|models|insights|profile|account|institution|pricing"
        body = re.sub(rf"{re.escape(site)}/(?=(?:{pages})\b)", f"{site}{PREFIX}/", body)
    return subject, body


def translate_data(value):
    """``translate`` through lists and dicts (page content kept in Python)."""
    if language() != "tr":
        return value
    if isinstance(value, dict):
        return {key: translate_data(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return type(value)(translate_data(item) for item in value)
    return translate(value)


# --- Turning an English source into a Turkish one -------------------------

_JINJA = r"\{\{.*?\}\}|\{%.*?%\}"
_TOKEN = re.compile(
    r"(?P<comment>\{\#.*?\#\}|<!--.*?-->|<![A-Za-z][^>]*>)"
    r"|(?P<stmt>\{%.*?%\})"
    r"|(?P<expr>\{\{.*?\}\})"
    rf"|(?P<raw><(?P<rawname>script|style|textarea|svg)\b(?:\"(?:{_JINJA}|[^\"])*\"|'(?:{_JINJA}|[^'])*'|{_JINJA}|[^>\"'])*>.*?</(?P=rawname)\s*>)"
    rf"|(?P<tag></?(?P<name>[a-zA-Z][\w-]*)(?:\"(?:{_JINJA}|[^\"])*\"|'(?:{_JINJA}|[^'])*'|{_JINJA}|[^>\"'])*>)"
    r"|(?P<text>[^<{]+|[<{])",
    re.S,
)
INLINE = {"a", "strong", "em", "b", "i", "span", "br", "code", "sup", "sub", "small", "abbr", "kbd", "mark", "u", "time", "wbr", "output"}
VOID = {"br", "wbr"}
TEXT_ATTRIBUTES = {"title", "alt", "placeholder", "aria-label", "aria-description", "aria-valuetext", "label", "data-label", "data-mobile-label", "data-confirm"}
_ATTRIBUTE = re.compile(rf"(?P<pre>[\s\"'](?P<name>[a-zA-Z][\w:.-]*)=)(?P<q>[\"'])(?P<value>(?:{_JINJA}|(?!(?P=q)).)*)(?P=q)", re.S)
_LETTER = re.compile(r"[A-Za-zÀ-ž]")
_ENTITY = re.compile(r"&[a-zA-Z]+;|&#\d+;")


def _has_words(text: str) -> bool:
    text = _PLACEHOLDER.sub("", re.sub(r"</?\d+/?>", "", _ENTITY.sub("", text)))
    return len(_LETTER.findall(text)) > 1


class Translator:
    """Walks one source file; ``seen`` collects the English text it met."""

    def __init__(self, name: str, text: dict, code: dict):
        self.name = name
        self.text = text
        self.code = code
        self.seen: list[tuple[str, str]] = []

    # A "table" is either the shared text catalog or this file's script strings.
    def _lookup(self, key: str, table: str) -> str | None:
        self.seen.append((table, key))
        if table == "code":
            return self.code.get(key)
        return self.text.get(f"{self.name}::{key}") or self.text.get(key)

    # -- HTML --
    def html(self, source: str, table: str = "text", wrap: bool = True) -> str:
        tokens = []
        for match in _TOKEN.finditer(source):
            kind = match.lastgroup if match.lastgroup not in {"rawname", "name"} else ("raw" if match["raw"] else "tag")
            tokens.append((kind, match.group(0), (match["name"] or match["rawname"] or "").lower()))
        return self._sequence(tokens, table, wrap)

    def _sequence(self, tokens, table, wrap) -> str:
        out, run = [], []
        for token in tokens:
            kind, value, name = token
            inline = (
                kind in {"text", "expr"}
                or (kind == "tag" and name in INLINE)
                or (kind == "raw" and name == "svg")
            )
            if inline:
                run.append(token)
                continue
            out.append(self._run(run, table, wrap))
            run = []
            out.append(self._single(token, table, wrap))
        out.append(self._run(run, table, wrap))
        return "".join(out)

    def _single(self, token, table, wrap) -> str:
        kind, value, name = token
        if kind == "expr":
            return self._expr(value, wrap)
        if kind == "tag":
            return self._tag(value, name, table, wrap)
        if kind == "raw":
            head = re.match(rf"<\w+(?:\"(?:{_JINJA}|[^\"])*\"|'(?:{_JINJA}|[^'])*'|{_JINJA}|[^>\"'])*>", value, re.S).group(0)
            body = value[len(head):]
            head = self._tag(head, name, table, wrap)
            if name == "script":
                return head + self.script(body)
            if name == "svg" and "<" in body:
                return head + self.html(body, table, wrap)
            return head + body
        return value

    @staticmethod
    def _expr(value: str, wrap: bool) -> str:
        if not wrap or not value.startswith("{{"):
            return value
        inner = value[2:-2]
        left = "-" if inner.startswith("-") else ""
        right = "-" if inner.endswith("-") else ""
        inner = inner[len(left): len(inner) - len(right)]
        return f"{{{{{left} ({inner.strip()})|tr {right}}}}}"

    def _tag(self, value: str, name: str, table: str, wrap: bool) -> str:
        if value.startswith("</"):
            return value

        def attribute(match):
            key = match["name"].lower()
            translatable = key in TEXT_ATTRIBUTES or key.startswith("data-tr-")
            if key == "content":
                translatable = bool(re.search(r"(name|property)=[\"'](description|og:title|og:description|og:image:alt|twitter:title|twitter:description)[\"']", value))
            if key == "value":
                translatable = name == "input" and bool(re.search(r"type=[\"'](submit|button)[\"']", value))
            if key.startswith("on"):  # onsubmit="return confirm('…')"
                code = re.sub(r"\|\s*tojson\b", "|tr|tojson", self.script(match["value"]))
                return f"{match['pre']}{match['q']}{code}{match['q']}"
            if not translatable:
                return match[0]
            return f"{match['pre']}{match['q']}{self._value(match['value'], match['q'], table, wrap)}{match['q']}"

        return _ATTRIBUTE.sub(attribute, value)

    def _value(self, value: str, quote: str, table: str, wrap: bool) -> str:
        """An attribute value: text with expressions, cut at Jinja statements."""
        out = []
        for part in re.split(r"(\{%.*?%\})", value, flags=re.S):
            if part.startswith("{%"):
                out.append(part)
                continue
            tokens = [("expr" if p.startswith("{{") else "text", p, "") for p in re.split(r"(\{\{.*?\}\})", part, flags=re.S) if p]
            text = self._run(tokens, table, wrap)
            out.append(text)
        return "".join(out)

    def _run(self, run, table, wrap) -> str:
        """Translate one run of text and inline tags as a single sentence."""
        if not run:
            return ""
        start, end = 0, len(run)
        # Peel what surrounds the sentence: spaces, icons and tags that wrap all of it.
        while start < end:
            kind, value, name = run[start]
            last = run[end - 1]
            if (kind == "text" and not value.strip()) or kind == "raw" or (kind == "tag" and (name in VOID or value.startswith("</"))):
                start += 1
            elif (last[0] == "text" and not last[1].strip()) or last[0] == "raw" or (last[0] == "tag" and (last[2] in VOID or not last[1].startswith("</"))):
                end -= 1
            elif kind == "tag" and self._closing(run, start, end) == end - 1:
                start, end = start + 1, end - 1
            elif kind == "tag" and self._closing(run, start, end) is None:
                start += 1
            elif last[0] == "tag" and self._opening(run, start, end) is None:
                end -= 1
            else:
                break
        before = "".join(self._single(token, table, wrap) for token in run[:start])
        after = "".join(self._single(token, table, wrap) for token in run[end:])
        core = run[start:end]
        if not core:
            return before + after
        # Side-by-side elements without text between them are separate labels.
        pieces = self._pieces(core)
        if len(pieces) > 1 and not any(len(p) == 1 and p[0][0] == "text" and _has_words(p[0][1]) for p in pieces) \
                and sum(1 for p in pieces if p[0][0] == "tag") > 0 \
                and not any(p[0][0] == "expr" for p in pieces) \
                and not any(p[0][0] == "text" and p[0][1].strip() for p in pieces):
            return before + "".join(self._run(piece, table, wrap) for piece in pieces) + after

        key, tags, exprs, numbers = [], {}, [], []
        counter = 0
        for kind, value, name in core:
            if kind == "text":
                key.append(value)
            elif kind == "expr":
                key.append(f"{{{len(exprs)}}}")
                exprs.append(self._expr(value, wrap))
            elif kind == "raw" or name in VOID:
                counter += 1
                key.append(f"<{counter}/>")
                tags[f"<{counter}/>"] = self._single((kind, value, name), table, wrap)
            elif value.startswith("</"):
                number = numbers.pop() if numbers else 0
                key.append(f"</{number}>")
                tags[f"</{number}>"] = value
            else:
                counter += 1
                numbers.append(counter)
                key.append(f"<{counter}>")
                tags[f"<{counter}>"] = self._single((kind, value, name), table, wrap)
        joined = "".join(key)
        lead = joined[: len(joined) - len(joined.lstrip())]
        tail = joined[len(joined.rstrip()):]
        joined = " ".join(joined.split())
        turkish = self._lookup(joined, table) if _has_words(joined) else None
        if turkish is None:
            return before + "".join(self._single(token, table, wrap) for token in core) + after
        turkish = re.sub(r"</?\d+/?>", lambda m: tags.get(m[0], ""), turkish)
        turkish = _PLACEHOLDER.sub(lambda m: exprs[int(m[1])] if int(m[1]) < len(exprs) else m[0], turkish)
        return before + lead + turkish + tail + after

    @staticmethod
    def _closing(run, start, end) -> int | None:
        name, depth = run[start][2], 0
        for index in range(start, end):
            kind, value, current = run[index]
            if kind == "tag" and current == name:
                depth += -1 if value.startswith("</") else 1
                if depth == 0:
                    return index
        return None

    @staticmethod
    def _opening(run, start, end) -> int | None:
        name, depth = run[end - 1][2], 0
        for index in range(end - 1, start - 1, -1):
            kind, value, current = run[index]
            if kind == "tag" and current == name:
                depth += 1 if value.startswith("</") else -1
                if depth == 0:
                    return index
        return None

    def _pieces(self, core):
        pieces, index = [], 0
        while index < len(core):
            if core[index][0] == "tag" and core[index][2] not in VOID and not core[index][1].startswith("</"):
                close = self._closing(core, index, len(core))
                if close is not None:
                    pieces.append(core[index:close + 1])
                    index = close + 1
                    continue
            pieces.append([core[index]])
            index += 1
        return pieces

    # -- Scripts --
    def script(self, source: str) -> str:
        out, index, size = [], 0, len(source)
        previous = ""  # last significant character, to tell a regex from a division
        while index < size:
            char = source[index]
            if source.startswith("//", index):
                stop = source.find("\n", index)
                stop = size if stop < 0 else stop
                out.append(source[index:stop])
                index = stop
            elif source.startswith("/*", index):
                stop = source.find("*/", index)
                stop = size if stop < 0 else stop + 2
                out.append(source[index:stop])
                index = stop
            elif source.startswith("{#", index):
                stop = source.find("#}", index)
                stop = size if stop < 0 else stop + 2
                out.append(source[index:stop])
                index = stop
            elif char in "\"'":
                stop = index + 1
                while stop < size and source[stop] != char and source[stop] != "\n":
                    if source.startswith("{{", stop) and source.find("}}", stop) > 0:
                        stop = source.find("}}", stop) + 2
                        continue
                    stop += 2 if source[stop] == "\\" else 1
                out.append(char + self._literal(source[index + 1:stop], char) + source[stop:stop + 1])
                index = stop + 1
                previous = char
            elif char == "`":
                stop, parts, chunk = index + 1, [], index + 1
                while stop < size and source[stop] != "`":
                    if source[stop] == "\\":
                        stop += 2
                    elif source.startswith("${", stop):
                        close = self._brace_end(source, stop + 2)
                        parts.append(("text", source[chunk:stop]))
                        parts.append(("expr", "${" + self.script(source[stop + 2:close]) + "}"))
                        stop = chunk = close + 1
                    else:
                        stop += 1
                parts.append(("text", source[chunk:stop]))
                out.append("`" + self._template(parts) + "`")
                index = stop + 1
                previous = "`"
            elif char == "/" and (not previous or previous in "(,=:[!&|?{};+\n" or re.search(r"\breturn\s*$", source[max(0, index - 12):index])):
                match = _REGEX.match(source, index)
                stop = match.end() if match else index + 1
                out.append(source[index:stop])
                index = stop
                previous = "/"
            else:
                out.append(char)
                if not char.isspace():
                    previous = char
                index += 1
        return "".join(out)

    def _brace_end(self, source: str, index: int) -> int:
        depth = 1
        while index < len(source):
            char = source[index]
            if char in "\"'":
                index += 1
                while index < len(source) and source[index] != char:
                    index += 2 if source[index] == "\\" else 1
            elif char == "`":
                index += 1
                while index < len(source) and source[index] != "`":
                    if source[index] == "\\":
                        index += 1
                    elif source.startswith("${", index):
                        index = self._brace_end(source, index + 2)
                    index += 1
            elif char == "/" and source[max(0, index - 40):index].rstrip()[-1:] in tuple("(,=:[!&|?{;"):
                match = _REGEX.match(source, index)
                index = match.end() - 1 if match else index
            elif char == "{":
                depth += 1
            elif char == "}":
                depth -= 1
                if depth == 0:
                    return index
            index += 1
        return index

    def _literal(self, raw: str, quote: str) -> str:
        if "<" in raw and re.search(r"</?[a-z]", raw):
            return _escape(self.html(raw, "code", False), quote) if '\\"' not in raw else raw
        if not _LETTER.search(raw):
            return raw
        plain = raw.replace("\\" + quote, quote)
        core = " ".join(plain.split())
        turkish = self._lookup(core, "code")
        if turkish is None:
            return raw
        lead = plain[: len(plain) - len(plain.lstrip())]
        tail = plain[len(plain.rstrip()):]
        return _escape(lead + turkish + tail, quote)

    def _template(self, parts) -> str:
        exprs = [value for kind, value in parts if kind == "expr"]
        source, number = "", 0
        for kind, value in parts:
            if kind == "text":
                source += value
            else:
                source += f"{{{{§{number}}}}}"
                number += 1
        if re.search(r"</?[a-z]", source):
            source = self.html(source, "code", False)
        else:
            tokens = [("expr" if p.startswith("{{§") else "text", p, "") for p in re.split(r"(\{\{§\d+\}\})", source) if p]
            source = self._run(tokens, "code", False)
        return re.sub(r"\{\{§(\d+)\}\}", lambda m: exprs[int(m[1])], source)


def _escape(text: str, quote: str) -> str:
    """Quotes the translation brought into a script string; ``{{ }}`` keeps its own."""
    parts = re.split(r"(\{\{.*?\}\})", text)
    return "".join(p if p.startswith("{{") else re.sub(rf"(?<!\\){quote}", "\\" + quote, p) for p in parts)


def turkish_source(name: str, source: str) -> str:
    """The Turkish version of one template or script."""
    text, code, rewrites = catalog()
    for english, turkish in rewrites.get(name, []):
        source = source.replace(english, turkish)
    translator = Translator(name, text, code.get(name, {}))
    return translator.script(source) if name.endswith(".js") else translator.html(source)


# --- Flask wiring ---------------------------------------------------------

class _TurkishLoader(BaseLoader):
    def __init__(self, loader):
        self.loader = loader

    def get_source(self, environment, template):
        source, filename, uptodate = self.loader.get_source(environment, template)
        return turkish_source(template, source), filename, uptodate


class LocalizedEnvironment(Environment):
    """Picks the Turkish copy of a template when the page is Turkish."""

    turkish = None

    def _load_template(self, name, globals):
        if isinstance(self.loader, _TurkishLoader) or language() != "tr":
            return super()._load_template(name, globals)
        if self.turkish is None:
            self.turkish = self.overlay(loader=_TurkishLoader(self.loader))
        return self.turkish._load_template(name, globals)


class LocalizedFlask(Flask):
    jinja_environment = LocalizedEnvironment

    def url_for(self, endpoint, **values):
        url = super().url_for(endpoint, **values)
        if endpoint.startswith(".") and has_request_context() and request.blueprint:
            endpoint = request.blueprint + endpoint
        return _with_language(url, endpoint, values)


def _with_language(url: str, endpoint: str, values: dict) -> str:
    match = re.match(r"((?:https?:)?//[^/]+)?(/.*|$)", url, re.S)
    if not match:
        return url
    if endpoint == "blog_post" and language() == "tr" and (slug := turkish_slug(values.get("slug", ""))):
        # A link to an English post leads to its Turkish version.
        values = {**values, "slug": slug}
        url = url.replace(f"/blog/{english_slug(slug)}", f"/blog/{slug}", 1)
        match = re.match(r"((?:https?:)?//[^/]+)?(/.*|$)", url, re.S)
    host, path = match[1] or "", match[2]
    if _path_language(path.split("?")[0].split("#")[0]) == "tr":
        path = path[len(PREFIX):] or "/"
    if language() == "tr" and _takes_prefix(endpoint, values):
        path = PREFIX + path
    return host + path


def _takes_prefix(endpoint: str, values: dict) -> bool:
    if endpoint == "static":
        filename = values.get("filename") or ""
        return filename.endswith(".js") and filename in catalog()[1]
    if endpoint in NEUTRAL_ENDPOINTS or endpoint in ENGLISH_ENDPOINTS:
        return False
    if endpoint in LEGAL_ENDPOINTS:
        return legal_pages_ready()
    if endpoint == "blog_index":
        return bool(turkish_posts())
    if endpoint == "blog_post":
        return english_slug(values.get("slug", "")) is not None
    return True


def _prefix_middleware(wsgi_app):
    def middleware(environ, start_response):
        path = environ.get("PATH_INFO", "")
        if path == PREFIX:
            query = environ.get("QUERY_STRING")
            response = Response(status=301, headers={"Location": f"{PREFIX}/" + (f"?{query}" if query else "")})
            return response(environ, start_response)
        if path.startswith(PREFIX + "/"):
            environ["academicar.lang"] = "tr"
            environ["SCRIPT_NAME"] = environ.get("SCRIPT_NAME", "") + PREFIX
            environ["PATH_INFO"] = path[len(PREFIX):]
        return wsgi_app(environ, start_response)

    return middleware


@lru_cache(maxsize=64)
def _turkish_script(path: str, modified: float, filename: str) -> tuple[str, str]:
    with open(path, encoding="utf-8") as handle:
        body = turkish_source(filename, handle.read())
    return body, hashlib.md5(body.encode()).hexdigest()


def _page_path(target: str) -> str:
    """This page's path in a language, without the prefix (a blog post has a slug in each)."""
    if request.endpoint == "blog_post":
        slug = (request.view_args or {}).get("slug", "")
        slug = (turkish_slug if target == "tr" else english_slug)(slug) or slug
        return f"/blog/{slug}"
    return request.path or "/"


def language_links() -> dict[str, str]:
    """Absolute English and Turkish addresses of the current page."""
    site = (current_app.config.get("SITE_URL") or request.host_url).strip().rstrip("/")
    return {"en": f"{site}{_page_path('en')}", "tr": f"{site}{PREFIX}{_page_path('tr')}"}


def switch_url(target: str) -> str:
    """The same page in the other language."""
    query = f"?{request.query_string.decode('utf-8', 'replace')}" if request.query_string else ""
    path = _page_path(target)
    if request.method != "GET" or request.endpoint is None:
        path, query = "/", ""
    if target == "tr" and request.endpoint in LEGAL_ENDPOINTS | ENGLISH_ENDPOINTS and not has_turkish(request.endpoint):
        path, query = "/", ""
    if target == "tr" and request.endpoint in BLOG_ENDPOINTS and not has_turkish(request.endpoint):
        path, query = ("/blog" if turkish_posts() else "/"), ""
    return (PREFIX if target == "tr" else "") + path + query


def init_localization(app: Flask) -> None:
    app.wsgi_app = _prefix_middleware(app.wsgi_app)
    app.jinja_env.filters["tr"] = translate_shown

    def translated_flashes(with_categories=False, category_filter=()):
        messages = get_flashed_messages(with_categories, category_filter)
        if with_categories:
            return [(category, translate(message)) for category, message in messages]
        return [translate(message) for message in messages]

    app.jinja_env.globals["get_flashed_messages"] = translated_flashes
    static_view = app.view_functions["static"]

    def static_file(filename):
        if language() == "tr" and filename in catalog()[1]:
            path = os.path.join(app.static_folder, *filename.split("/"))
            if os.path.isfile(path):
                body, etag = _turkish_script(path, os.path.getmtime(path), filename)
                response = Response(body, mimetype="text/javascript")
                response.set_etag(etag)
                response.cache_control.no_cache = True
                return response.make_conditional(request)
        return static_view(filename=filename)

    app.view_functions["static"] = static_file

    @app.context_processor
    def inject_language():
        return {
            "site_language": language(),
            "language_links": language_links,
            "switch_url": switch_url,
            "has_turkish": has_turkish,
        }

    @app.before_request
    def english_only_pages():
        if request.method != "GET" or not request.endpoint:
            return None
        turkish = request.environ.get("academicar.lang") == "tr"
        if request.endpoint == "blog_post":
            slug = request.view_args.get("slug", "")
            if (turkish and turkish_slug(slug)) or (not turkish and english_slug(slug)):
                return redirect(switch_url("tr"), 301)  # the post's Turkish address
        if not turkish:
            return None
        if request.endpoint in LEGAL_ENDPOINTS and not legal_pages_ready() or (
            request.endpoint in ENGLISH_ENDPOINTS
        ) or (request.endpoint in BLOG_ENDPOINTS and not has_turkish(request.endpoint)):
            return redirect(switch_url("en"))
        return None

    @app.before_request
    def remember_reader_language():
        from flask_login import current_user

        if request.endpoint == "static" or request.method != "GET" or not current_user.is_authenticated:
            return
        wanted = "tr" if request.environ.get("academicar.lang") == "tr" else request.cookies.get(COOKIE)
        if wanted in {"tr", "en"} and (current_user.locale or "en") != wanted:
            from models import db

            current_user.locale = wanted
            db.session.commit()

    @app.after_request
    def localize_response(response):
        if request.endpoint in VISITOR_ENDPOINTS:
            response.vary.add("Accept-Language")
            response.vary.add("Cookie")
        if language() != "tr":
            return response
        if response.is_json and not response.direct_passthrough:
            data = response.get_json(silent=True)
            if isinstance(data, dict):
                changed = {k: translate(v) for k, v in data.items() if k in {"error", "message", "warning", "notice", "detail"}}
                if any(data[k] != v for k, v in changed.items()):
                    response.set_data(app.json.dumps({**data, **changed}))
        elif response.mimetype == "text/html" and request.environ.get("academicar.lang") == "tr":
            response.headers.setdefault("Content-Language", "tr")
            if request.cookies.get(COOKIE) != "tr":
                response.set_cookie(COOKIE, "tr", max_age=31536000, samesite="Lax", secure=request.is_secure)
        return response
