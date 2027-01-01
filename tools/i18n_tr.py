"""Turkish catalog helper (see localization.py).

  python tools/i18n_tr.py missing [file ...]   list text without a translation
  python tools/i18n_tr.py dump work.json [file ...]   the same list, numbered, for translating
  python tools/i18n_tr.py merge work.json answers     add the answers, one "number|Turkish" per line
                                               ("+English|Turkish" adds text the scan misses)
  python tools/i18n_tr.py unused               translations whose English text is gone

Script strings left out of the answers (class names, URLs, event names) are
remembered in tools/i18n_tr_ignored.json and not listed again.
"""
from __future__ import annotations

import ast
import json
import os
import re
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from localization import CATALOG_DIR, Translator, _has_words, catalog  # noqa: E402

SKIP = ("home_designs/b", "home_designs/c", "home_designs/d", "home_designs/e", "home_designs/index",
        "landing.html", "tanitim.html", "icerikler.html", "demo_dashboard_admin")
SCRIPTS = ("js/chunked-upload.js", "js/powerpoint-download.js", "js/present-package.js", "js/presenter-check.js",
           "js/presenter-designs.js", "js/presenter-edit.js", "js/presenter-insert.js", "js/presenter-items.js",
           "js/presenter-kit.js", "js/presenter-library.js", "js/presenter-live.js", "js/presenter-pdf.js", "js/presenter-pptx.js", "js/presenter-templates.js", "js/presenter-tour.js", "js/presenter-room.js", "js/presenter-stage.js", "js/presenter-versions.js", "js/presenter.js")
# Modules whose messages reach visitors (flashes, JSON errors, emails, job errors).
MESSAGE_FILES = (
    "app.py", "auth.py", "collaborators.py", "comparisons.py", "embed_config.py", "example_projects.py", "institution_panel.py",
    "institutions.py", "layer_editor.py", "licensing.py", "lifecycle.py", "model_media.py", "payments.py",
    "presentation.py", "scenes.py", "signup_guard.py", "talk_audience.py", "talk_export.py", "talk_import.py", "talk_library.py", "talk_templates.py", "talk_use.py", "talk_versions.py", "uploads.py", "viewer_lighting.py", "worker.py",
    "services/storage_service.py", "services/qr_assets.py",
    "analytics.py", "converters/base_converter.py", "converters/stl_converter.py", "converters/external_converter.py",
    "converters/step_converter.py", "converters/medical/converter.py", "converters/medical/cli.py",
    "converters/medical/dicom_series.py", "converters/medical/segmentation.py", "converters/medical/meshing.py",
    "converters/medical/detect.py", "converters/medical/common.py",
)
MARK = {"text": "", "jinja": "j", "code": "c"}
IGNORED = os.path.join(ROOT, "tools", "i18n_tr_ignored.json")


def sources(names=()):
    """Every template and script a Turkish visitor can meet: (name, path)."""
    found = []
    base = os.path.join(ROOT, "templates")
    for folder, _, files in os.walk(base):
        for file in sorted(files):
            name = os.path.relpath(os.path.join(folder, file), base)
            if file.endswith(".html") and not name.startswith(SKIP):
                found.append((name, os.path.join(folder, file)))
    found += [(name, os.path.join(ROOT, "static", name)) for name in SCRIPTS]
    return [row for row in sorted(found) if not names or row[0] in names]


def seen_in(name, path):
    text, code, rewrites = catalog()
    with open(path, encoding="utf-8") as handle:
        source = handle.read()
    for english, turkish in rewrites.get(name, []):
        source = source.replace(english, turkish)
    walker = Translator(name, text, code.get(name, {}))
    (walker.script if name.endswith(".js") else walker.html)(source)
    # String literals inside Jinja (labels handed to macros, "Yes"/"No" choices).
    literals = []
    for block in re.findall(r"\{\{.*?\}\}|\{%.*?%\}", re.sub(r"\{#.*?#\}", "", source, flags=re.S), re.S):
        for match in re.finditer(r"'((?:[^'\\]|\\.)*)'|\"((?:[^\"\\]|\\.)*)\"", block):
            value = match[1] if match[1] is not None else match[2]
            if re.match(r"[A-Z][a-z]", value) or re.search(r"[a-z] [a-z]", value):
                literals.append(("jinja", " ".join(value.split())))
    return walker.seen + literals


def content_strings() -> list[str]:
    """Page content and labels kept in Python."""
    import app
    import discipline_content
    import licensing

    found = []

    def walk(value, key=""):
        if isinstance(value, dict):
            for name, item in value.items():
                walk(item, name)
        elif isinstance(value, (list, tuple, set)):
            for item in value:
                walk(item, key)
        elif isinstance(value, str) and key not in {"slug", "image", "thumb", "guide_slugs", "icon", "key"} and (" " in value or value[:1].isupper()):
            found.append(" ".join(value.split()))

    for data in (
        app.FAQ_ITEMS, licensing.PLAN_FEATURES, app.ACADEMIC_FIELDS, app.INSTITUTION_DEPARTMENTS,
        app.PROJECT_TYPES, app.PROJECT_WORKFLOW_STAGES, app.VISIBILITY_LABELS, discipline_content.all_disciplines(),
    ):
        walk(data)
    for plan in licensing.LICENSE_PLANS.values():
        walk([plan.label, list(plan.features)])
    return found


def missing(names=()):
    text, code, _ = catalog()
    rows, known, skipped = [], set(), ignored()
    for name, path in sources(names):
        for table, key in seen_in(name, path):
            if key in skipped.get(name, []):
                continue
            if table == "code":
                looks_shown = " " in key or re.match(r"[A-Z][a-z]+", key)
                if key in code.get(name, {}) or not looks_shown or (name, key) in known:
                    continue
                known.add((name, key))
                rows.append((name, "code", key))
            elif key not in text and f"{name}::{key}" not in text and key not in known and _has_words(key):
                known.add(key)
                rows.append((name, table, key))
    if not names or "content" in names:
        for key in content_strings():
            if key not in text and key not in known and key not in skipped.get("content", []):
                known.add(key)
                rows.append(("content", "jinja", key))
    if not names or "messages" in names:
        for file in MESSAGE_FILES:
            for _, key in python_strings(os.path.join(ROOT, file)):
                key = " ".join(key.split())
                if key not in text and key not in known and key not in skipped.get("messages", []):
                    known.add(key)
                    rows.append(("messages", "jinja", key))
    return rows


def _template_of(node) -> str | None:
    """"Hi {0}" for a constant or an f-string."""
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return node.value
    if isinstance(node, ast.JoinedStr):
        out, count = "", 0
        for part in node.values:
            if isinstance(part, ast.Constant):
                out += part.value
            else:
                out += f"{{{count}}}"
                count += 1
        return out
    return None


def python_strings(path):
    """Sentence-like strings of a Python module, without docstrings and logs."""
    with open(path, encoding="utf-8") as handle:
        tree = ast.parse(handle.read())
    skipped, found = set(), []
    for node in ast.walk(tree):
        body = getattr(node, "body", None)
        if isinstance(body, list) and body and isinstance(body[0], ast.Expr) and isinstance(body[0].value, ast.Constant):
            skipped.add(id(body[0].value))
        if isinstance(node, ast.Call):
            called = ast.unparse(node.func)
            if re.search(r"logger|log_audit|update_status|limiter|track_event|text$|execute|re\.|\.get$|getattr|add_argument|RuntimeError|_ga_event", called):
                skipped.update(id(child) for child in ast.walk(node))
        if isinstance(node, ast.FunctionDef) and re.match(r"ensure_sqlite|run_scheduled|init_error", node.name):
            skipped.update(id(child) for child in ast.walk(node))
        if isinstance(node, ast.JoinedStr):
            skipped.update(id(child) for child in ast.walk(node) if child is not node)
    for node in ast.walk(tree):
        value = None if id(node) in skipped else _template_of(node)
        if value:
            found += [
                (node.lineno, line) for line in value.split("\n")
                if _has_words(line) and (re.search(r"[a-z,}] [a-zA-Z{(]", line) or re.fullmatch(r"[A-Z][a-z]{2,}[.!]?", line))
                and not re.match(r"[A-Z ]+[A-Z] |[a-z_]+=|%\(", line)
            ]
    return sorted(found)


def ignored() -> dict:
    if not os.path.exists(IGNORED):
        return {}
    with open(IGNORED, encoding="utf-8") as handle:
        return json.load(handle)


def dump(path, names):
    rows = missing(names)
    with open(path, "w", encoding="utf-8") as handle:
        json.dump(rows, handle, ensure_ascii=False)
    previous = None
    for number, (name, table, key) in enumerate(rows):
        if name != previous:
            print(f"## {name}")
            previous = name
        print(f"{number}{MARK[table]}|{key}")


def merge(path, answers):
    with open(path, encoding="utf-8") as handle:
        rows = json.load(handle)
    text, code, _ = catalog()
    answered = set()
    with open(answers, encoding="utf-8") as handle:
        for line in handle:
            number, bar, turkish = line.rstrip("\n").partition("|")
            if line.startswith("+") and bar:  # text the scan cannot see, spelled out
                text[number[1:]] = turkish.strip()
                continue
            if not bar or not number.isdigit():
                continue
            name, table, key = rows[int(number)]
            answered.add(int(number))
            turkish = turkish.strip()
            if sorted(re.findall(r"</?\d+/?>", key)) != sorted(re.findall(r"</?\d+/?>", turkish)) or \
                    not set(re.findall(r"\{\d+\}", turkish)) <= set(re.findall(r"\{\d+\}", key)):
                print("CHECK", number, key, "=>", turkish)
            if table == "code":
                code.setdefault(name, {})[key] = turkish
            else:
                text[key] = turkish
    skipped = ignored()
    for number, (name, table, key) in enumerate(rows):
        if number not in answered:
            if table == "text":
                print("LEFT OUT", number, key)
            else:
                skipped[name] = sorted({*skipped.get(name, []), key})
    save(text, code)
    with open(IGNORED, "w", encoding="utf-8") as handle:
        json.dump(dict(sorted(skipped.items())), handle, ensure_ascii=False, indent=1)
        handle.write("\n")


def save(text, code):
    os.makedirs(CATALOG_DIR, exist_ok=True)
    code = {name: dict(sorted(rows.items())) for name, rows in sorted(code.items()) if rows}
    for file, data in (("text.json", dict(sorted(text.items()))), ("code.json", code)):
        with open(os.path.join(CATALOG_DIR, file), "w", encoding="utf-8") as handle:
            json.dump(data, handle, ensure_ascii=False, indent=1)
            handle.write("\n")


if __name__ == "__main__":
    command = sys.argv[1] if len(sys.argv) > 1 else "missing"
    if command == "merge":
        merge(sys.argv[2], sys.argv[3])
    elif command == "dump":
        dump(sys.argv[2], sys.argv[3:])
    elif command == "unused":
        used = {key for name, path in sources() for _, key in seen_in(name, path)}
        print("\n".join(key for key in catalog()[0] if key.split("::")[-1] not in used))
    else:
        for row in missing(sys.argv[2:]):
            print("\t".join(row))
