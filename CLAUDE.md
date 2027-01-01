# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## Behavioral Guidelines

Karpathy's coding guardrails (github.com/multica-ai/andrej-karpathy-skills), adapted to
this repo. They bias toward caution over speed; use judgment on trivial tasks. The
project-specific rules in the rest of this file always take precedence.

### 1. Think Before Coding
State assumptions explicitly; if uncertain, ask. Surface tradeoffs and simpler
alternatives instead of silently picking one. For anything touching auth, payments/
webhooks, the conversion pipeline, licensing/QR, or compliance, confirm intent first —
these carry non-obvious invariants documented below.

### 2. Simplicity First
Write the minimum code that solves the task; nothing speculative (no unrequested
features, abstractions, or config). Reuse what exists before adding new code:
`url_helpers.public_url()`, `licensing.py` helpers (`model_access_status`,
`apply_model_license_defaults`), `services/r2_mirror`, the existing converters. If a
senior engineer would call it overcomplicated, rewrite it smaller.

### 3. Surgical Changes
Every changed line should trace to the request. Don't refactor or restyle adjacent
code, and match the surrounding style. NEVER redesign screens into a different visual
system — preserve the AcademicAR/Ventriloc language in `DESIGN.md` — and don't break
working flows (auth, publication management, PDF/model upload, processing states,
public viewer, QR pages, screenshot capture, consent). Remove only the orphans YOUR
change creates; flag pre-existing dead code rather than deleting it.

### 4. Goal-Driven Execution
Turn tasks into verifiable goals and loop until met. For a bugfix, first write a
regression test that reproduces it, then make it pass. Keep CPU/RAM-heavy work in the
worker, never inline in a web request. Before claiming work is done, run the
verification commands and read the output — evidence before claims:
- `python -m pytest tests -p no:cacheprovider`
- `python -m py_compile app.py auth.py models.py config.py licensing.py worker.py converters/*.py`

## Current Production Boundary

- Web requests must enqueue `ConversionJob` rows only; production conversion work belongs to `worker.py`, not the Flask web process.
- Upload rate limiting uses `Flask-Limiter`. In Railway/production, point `RATELIMIT_STORAGE_URI` at `REDIS_URL`; local dev and tests can use `memory://`.
- The model upload surface accepts GLB, STL, OBJ, FBX, STEP/STP, and medical inputs. OBJ/FBX conversion is handled by external converter wrappers; STEP/STP by `converters/step_converter.py` (cascadio/OpenCascade, run in a child process); medical inputs by `converters/medical/` (child process): a DICOM series as ZIP — uncompressed or JPEG Lossless/JPEG-LS/JPEG 2000/RLE via python-gdcm — thresholded with presets or a custom HU range (`custom:<min>[:<max>]`, plan key `custom_threshold`) (`source_format` "dicom") or a segmentation — NIfTI, NRRD/.seg.nrrd, DICOM-SEG, ZIP of masks (`source_format` "segmentation").
- Medical uploads need `medical_confirm` on top of the compliance checkbox, are capped by `MEDICAL_UPLOAD_MAX_BYTES` (not the plan's model limit), are never archived or mirrored, and the raw scan is deleted after conversion (success or failure). Never log patient identifiers.
- Viewer layers: the worker calls `converters.layers.normalize_layers()` (one named material per part/structure, 2–64 layers) and stores `Model3D.layer_info`; layered GLBs are optimized with Draco only (`optimize_glb(keep_layers=True)`), because `gltf-transform optimize` merges same-coloured parts.
- GLB output is optimized via `gltf-transform` (Draco geometry compression + webp textures) in `finalize_converted_glb()`. The optimizer is best-effort: if `gltf-transform` is unavailable the original GLB passes through unchanged.
- `fbx2gltf` is pinned to 0.9.7-p1 (the project is effectively unmaintained upstream). Do not upgrade without testing.
- Backups (database dump + stored files zip) are built by the worker (`run_scheduled_backups`): an archive every `BACKUP_INTERVAL_DAYS` (default 7) plus admin "Create backup now" requests, keeping the newest `BACKUP_RETENTION_COUNT`. Before an offsite (B2) upload the oldest offsite archives are deleted until the bucket fits `BACKUP_OFFSITE_CAPACITY_BYTES` (default 10 GB; the newest 2 always stay); deletes remove every B2 version. The web request only records the request.
- Error monitoring: Sentry when `SENTRY_DSN` is set (web + worker). Uptime: `/health` (web + DB) and `/health/worker` (503 when queued jobs wait longer than `WORKER_STALL_MINUTES`).
- Password sign-ups confirm their email (`User.email_verified_at`); domain-restricted institution invites require a confirmed address.

## Quick Commands

**Setup & Run**
```bash
python -m venv venv
venv\Scripts\activate  # Windows
source venv/bin/activate  # macOS/Linux
pip install -r requirements.txt
npm install  # Node converter tools (obj2gltf, fbx2gltf, gltf-transform)

# Development server
python app.py

# Or use the local server runner
python run_local_server.py
```

**Testing**
```bash
# Run all tests
python -m pytest tests -p no:cacheprovider

# Single test file
python -m pytest tests/test_auth.py -p no:cacheprovider

# Single test
python -m pytest tests/test_auth.py::test_register -p no:cacheprovider
```

**Validation**
```bash
# Syntax check
python -m py_compile app.py auth.py models.py config.py licensing.py worker.py converters/base_converter.py converters/stl_converter.py converters/external_converter.py
```

**Database**
```bash
# Create migration (after model changes)
flask db migrate -m "description"

# Apply migrations
flask db upgrade

# Reset schema (development only)
flask db downgrade base
```

> **Migration architecture (deliberate design):** The initial migration
> (`669b2de1fcd7`) only creates indexes — it does **not** contain `CREATE TABLE`
> statements. The table schema is materialized at app startup via
> `db.create_all()`, after which `stamp_alembic_version_if_needed()` stamps the
> Alembic version to head. Fresh deployments therefore get their tables from
> `create_all()` (not from migration replay), then subsequent incremental
> migrations apply column/index changes idempotently. Do **not** rewrite the
> initial migration to add `CREATE TABLE` statements — doing so risks breaking
> the existing stamp logic and production schema.

## Architecture Overview

**Core Stack**: Flask (Python 3.12) + SQLAlchemy ORM + Jinja2 templates + Tailwind CSS + PostgreSQL/SQLite

## Current State & Implemented Features

- **Model-based licensing** (`licensing.py`): per-model plan (free/academic/extended_archive/institutional) with `LicensePlan` dataclass, access start/expiry dates, storage limits. Licensing is per-model ONLY — there is no account-level user plan and papers never expire (both were removed; do not reintroduce).
- **Institutional (B2B) module** (`institutions.py`, `institution_panel.py`): Institution contracts with quotas (model count + storage), invite-link membership (optional edu email-domain restriction, one institution per user), quota-funded "institutional" licensing on member uploads with expiry bound to `contract_ends_at`, an institution-admin panel at `/institution`, a public showcase at `/i/<slug>`, "Supported by" viewer attribution, offline contract payments (`Payment.institution_id`), and worker-driven monthly usage reports + 30-day renewal reminders.
- **Stable QR resolver** (`/m/<public_id>`): QRLink model maps public_id to model_id. QR codes survive replacements, upgrades, and color changes.
- **Model versioning**: ModelVersion table tracks replacement history per model. Replace-model flow preserves model ID, QR public ID, and resolver URL.
- **Converter pipeline**: GLB direct upload + STL/OBJ/FBX to GLB conversion via STLConverter (trimesh) and ExternalConverter (Node CLI wrappers), STEP/STP via STEPConverter, CT/MR and segmentations via MedicalConverter. USDZ companion generated for iOS AR. Multi-part models get a Layers panel in the viewer.
- **Viewer tools (plan keys `scenes`, `scene_ar`, `section_plane`, `slice_view`, `layer_metrics`, `figure_export`, `comparison`; admins toggle them per plan on `/admin/pricing`. Only `layer_metrics`, `figure_export`, `comparison` are paid-only by default (`licensing.PAID_ONLY_FEATURES`); migration `c7d8e9f0a1b2` opened the rest to Free)**:
  - `window.viewerView` (`templates/viewer.html`) gets/applies the view state (labels, layers by name, camera, background, section, orientation, lighting); `viewerInternals` reaches model-viewer's three.js scene/renderer.
  - Scenes (`scenes.py`, `ModelScene`): up to 12 saved views per model, `/s/<public_id>` link + QR, tour plays them; `clean_scene_state` whitelists the state. Layer renames rename scene keys.
  - Scene AR (`converters/scene_variant.py`, job `scene_ar`): per-scene GLB/USDZ with only the visible layers, the scene's layer colours and its section cut (uncapped, double-sided, like the viewer) in `converted/<id>/scenes/`, counted in institution quota, re-queued on replace/rescale/recolour.
  - Layer measurements (`converters/layer_metrics.py`, computed before Draco; backfill job `layer_metrics` from the admin storage page) live in `layer_info["metrics"]`; `metrics_public` lets the owner hide them.
  - Section plane (with plane/axis guides), the 2D slice view (cross-section contours of the meshes + a snapping two-point measure) and figure export are client-side only. Comparisons (`comparisons.py`, `ModelComparison`, `/c/<public_id>`) pair two models from projects the user can edit.
- **Viewer appearance & media**: lighting presets saved per model (`viewer_lighting.py`, `Model3D.viewer_lighting`); Layers panel finish presets + a saved default layer view (`layer_info.layers[].visible/opacity/metallic/roughness`, `layer_editor.default_ar_materials`), whose AR files the `usdz_regen` job builds (`converted/<id>/ar.glb` for Android, `model.usdz` from the same view). Saved media (`model_media.py`, `ModelMedia`, `converted/<id>/media/`, editors only; 24 images / 8 videos / 60 MB per video): captures are uploaded from the viewer, and the owner's browser auto-generates 8 views + 3 showcase videos (source "auto") in a hidden model-viewer — no server-side rendering.
- **Talks without internet** (`presentation.py`): editors download a PowerPoint-ready GLB (job `powerpoint_glb`, `converters/powerpoint_export.py`: Draco-free, default layer view applied, simplified above `POWERPOINT_MAX_TRIANGLES`; cached as `converted/<id>/powerpoint.glb` + `powerpoint.json`). Presenter mode `/p/<slug>/materials/<id>/present` (`static/js/presenter.js`; the editor `presenter-edit.js` loads on demand) shows a talk as slides: PDF pages (vendored pdf.js) and slides made from ready layouts (title, text, picture/video, live 3D, two models, references), plus elements placed by hand (`static/js/presenter-items.js`, editor only: `items` = text, media, shapes, arrows; `place` = where the layout's own parts were dragged; both in percent of a sheet with a fixed shape, drawn by `drawMade`/`pageOver` for every output), stored as `ProjectAttachment.model_slides` `{"v":2,"deck","slides"}` and whitelisted by `presentation.clean_talk` (older list-shaped data still opens). "New Presentation" on the project page (the interface says "presentation", the code "talk") (`create_talk`: draft from the project, empty, or PPT/PPTX/PDF) adds an attachment with `file_type` "talk", which must never reach visitors. Slide media live in `PDF_FOLDER` as `talk_<attachment>_<hex>.<ext>`. Viewers are framed from `…/present/viewer/<model_id>` so `/present-sw.js`, which caches the talk for offline use, covers them; `window.viewerMotion` (scene glides, turn/closer/sweep/explode) exists only there. `static/js/presenter-stage.js` holds the laser, drawing and the speaker window (notes, next slide, clock); "Check" (`presenter-check.js`) opens everything once; "Save as PDF" (`presenter-pdf.js`) prints pages with pictures of the 3D views. A slide may use models of the person's other projects (`_talk_models`; one that cannot be shown keeps its place) and its own `view` (cleaned with `clean_scene_state`). The viewer link `/t/<id>-<token>` is off until the owner turns it on; its token lives in `model_slides["share"]` and only `share_talk` may set it. Everything visitors get goes through `_public_talk` (no notes, no hidden slides, only models of non-private projects; hidden PDF pages are blanked). The model stands beside the slide or, with `slide.box`, on the slide itself (transparent viewer, mode "over"); `pins` are labels on the model, `tap` ties text lines to clicks, items may have `at`/`enter`/`go`/`r`/`crop` and be a `table` or a `layer` button. Drafts and versions (`talk_versions.py`, `TalkVersion`, `static/js/presenter-versions.js`): copies of the slides saved by name or kept automatically; the attachment itself always holds the open one, `model_slides["draft"]` says which, and media used by any copy must survive the clean-up. The phone remote (`/r/<key>`) and the audience's view (`/l/<key>`, opens the model from the angle on the screen) live in `talk_live.py` + `static/js/presenter-live.js` (`TalkLive`, polling); they need internet, are loaded on first use and must never be needed to give the talk. The audience can take part (`talk_audience.py` + `static/js/presenter-room.js`, tables `talk_sessions/guests/replies`): a text slide with `quiz` `{id, kind: choice|open, right?}` asks a question (every copy of a slide needs a new `id`), phones join at `/j/<key>` (one stable address per talk), answer and send questions; the last click closes the question and shows the results; `…/present/summary` keeps what came in. It is anonymous by design: only a per-session hash of a random cookie is stored, never a name, account or IP. The right answer must not reach a phone before it is on the screen (`_shown_state`). Without internet a question is an ordinary slide whose answer shows on a click. Listeners may follow the slides at the same address (`talk_follow.py`, `deck.follow`, off by default, only while presenting): the presenter page sends the slide on the screen with `room/sync` (`onScreen()`) and a picture of the 3D view when it rests (`room/view`, kept in memory: the web is one process); `/j/<key>/slide` draws it with the presenter page's own code (`data.follow`, `followSlide`). Listeners can fetch nothing but what is on the screen. "Download presentation" (`static/js/present-package.js`) builds one self-contained HTML file in the browser that opens from disk; anything the viewer or a slide loads must stay reachable by plain `fetch`/`src`/`href` for it to be packed. A PPT/PPTX can come in as editable slides (`talk_import.py`; the worker runs `converters/pptx_slides.py` in a child process): texts, pictures, shapes, tables, charts and notes become `items`, whatever cannot be rebuilt stays in a background picture, and `model_slides["editable"]` is True while waiting, "failed" when it could not be read. The slide library (`talk_library.py`, `LibrarySlide`, `static/js/presenter-library.js`) belongs to one person and holds its own media copies (`slide_<id>_<hex>.<ext>`). Fonts (`static/fonts/`), icons, shapes and charts are drawn by `static/js/presenter-kit.js`. The editor screen: slides on the left (right-click menu, multi-select, `presenter-edit.js`), a toolbar for elements above the stage, and one panel with the tabs This slide / 3D model / Presentation, which shows the chosen element's settings instead while one is chosen. Keyboard shortcuts live in `shortcut()`/`railKey()`; compare `event.key` with a regex, never with a string literal that has a Turkish translation ('Delete' becomes 'Sil' in the whole script). "From a PowerPoint or PDF file" (`static/js/presenter-insert.js`, `TalkInsert`, routes `…/present/insert`) adds chosen slides of another file to the open presentation: the worker reads PPT/PPTX, PDF pages are drawn in the browser. "Download as PowerPoint" (`static/js/presenter-pptx.js` measures the pages `layTalk` lays out for the PDF, `talk_export.py` writes them with python-pptx): words, shapes, tables and charts stay editable, a design's artwork is the slide's background picture, a 3D view is a picture with a QR code; element animations are not exported. After changing it, open the file in LibreOffice and look at it beside the PDF. `sample_slides` is the "sample presentation" start; `presenter-tour.js` is the first-visit introduction. `talk_use.py` (`TalkUse`, admin page `presentations`) counts what is done with presentations, per presentation and day, never per person and never for admins; a button reports itself with `data-use`. Ready designs (`static/js/presenter-designs.js`, key in `deck.design`, list kept in step with `presentation.DESIGNS`) bring colours, fonts and artwork drawn as SVG/CSS; `deck.theme/accent/font/heading` then hold only what the person changed, and layout "section" opens a numbered part. An institution's own PowerPoint template (`talk_templates.py`, `TalkTemplate`, `converters/pptx_template.py`, `static/js/presenter-templates.js`) is read once by the worker into colours, fonts, logo/ground pictures and the boxes of title and text, and belongs to one person; using it copies all of that into the presentation (`deck.design` "own" + `deck.brand`, whitelisted by `clean_brand`), so presentations never depend on the template row. Such a slide has the template's shape and its ground is a `.p-bg.p-canvas`: select the slide's sheet with `.p-canvas:not(.p-bg)`.
- **Turkish site (`/tr`)** (`localization.py`, `translations/tr/`): templates and scripts stay English; a Jinja loader applies the Turkish catalog when it compiles them, and a WSGI middleware moves the `/tr` prefix to `SCRIPT_NAME`. English URLs never change. Viewer, QR and `/m/` links have no `/tr` form and pick the language from the referrer, `User.locale`, the `site_lang` cookie, then the browser. After changing visitor-facing text run `python tools/i18n_tr.py missing` and translate what it lists (a test fails otherwise). The Turkish blog (`/tr/blog`) shows only the posts in `blog_content_tr.py`, rewritten for Turkish readers a few at a time (never a bulk translation), each with its own slug and an `english` pair. `/tanitim` and `/icerikler` are not translated. The Turkish legal pages are drafts, shown only with `TR_LEGAL_PAGES=1`.
- **Background worker** (`worker.py`): polls ConversionJob rows. Production web processes only enqueue work. Optional job types (`layer_metrics`, `scene_ar`) fail without failing the model.
- **Railway deployment**: web + worker in single container via `railway.json`, PostgreSQL, Redis for rate limits, persistent volume for files.

### Non-Negotiable Preservation Rules

- Preserve the existing AcademicAR / Ventriloc design language in `DESIGN.md`: white canvas, graphite text, thin borders, restrained gray surfaces, and sparing sunset-orange accents.
- Do not redesign screens into a different visual system while implementing infrastructure or product changes.
- Do not break current working flows unless the active task explicitly replaces them: auth, publication management, optional PDF upload, STL/GLB upload, model processing states, public viewer, QR pages, screenshot capture, and upload consent.
- Keep compliance confirmation mandatory for model upload and replacement.
- Public QR and viewer access must fail gracefully; avoid dead links when an upgrade/renew/unavailable state can be shown.

### Data Flow

1. **User Authentication** (`auth.py`, `models.User`)
   - Email/password or Google OAuth via Authlib
   - Session managed by Flask-Login
   - User can own multiple Papers

2. **Publication Creation** (Paper model)
   - User creates a Paper (thesis/article) with metadata (title, authors, year, DOI, PMID, abstract)
   - Papers carry no plan/package and never expire; access windows live on each
     model's license (`Model3D.license_type` + `access_expires_at`, checked at
     view time via `licensing.model_access_status`)
   - Optional PDF upload (user-only access)

3. **Model Upload & Conversion** (Model3D model + `converters/`)
   - User uploads GLB, STL, OBJ, or FBX file to a Paper
   - **STLConverter** validates and converts STL → GLB (via `trimesh` + `pygltflib`)
   - Files stored locally in `converted/`, `uploads/`, `qr_codes/`, `pdfs/` (ephemeral; move to S3/R2 for production)
   - Model gets UUID, QR code generated with `qrcode` package

4. **Public Viewing** (`/view/<model_id>`)
   - No login required
   - Checks the model's access window; expired models render the graceful
     `model_access_unavailable.html` state (HTTP 410), never a dead link
   - Serves GLB from `/files/<model_id>/model.glb`
   - Google `<model-viewer>` renders 3D + AR
   - Screenshot capture via `.toDataURL()` from model-viewer

5. **Compliance & Consent**
   - Upload requires explicit checkbox: anonymization + rights + ethics responsibility confirmed
   - Stored in `Model3D.anonymization_confirmed`, `rights_confirmed`, `ethics_responsibility_confirmed`, `consent_ip`, `consent_confirmed_at`
   - Must stay mandatory; compliance is core, not optional

### Key Classes & Relationships

- **User** → owns many **Papers** (cascade delete)
- **Paper** → owns many **Model3D** (cascade delete)
- **Model3D** → single GLB file + QR code + consent audit fields (+ optional funding `institution_id`)
- **Institution** → **InstitutionMember** rows (one institution per user; role member/admin) + **InstitutionInvite** join tokens; funds members' models within contract quota
- **Payment** → order/invoice record for per-model checkouts and manual institution contract payments
- **AuditLog** → optional, for compliance logging

### Important Implementation Details

- **URL generation**: `url_helpers.public_url()` builds public link URLs
- **Rate limiting**: Upload limits use `Flask-Limiter`; production should point `RATELIMIT_STORAGE_URI` at `REDIS_URL`, local dev can use `memory://`
- **Background worker**: `ConversionJob` rows are picked up by `worker.py`; production web containers must not run conversion inline
- **Slug generation**: `slugify()` creates unique Paper slugs (indexed for fast lookup)
- **CSRF protection**: Flask-WTF on all forms
- **Expiration check**: Happens at request time in routes like `/view/<model_id>` (no background cleanup job yet)
- **File security**: `secure_filename()` on all uploads; `send_from_directory()` for serving static files

### Configuration

Environment variables in `.env` (see `.env.example`):
- `APP_ENV`: `development` (default), `pilot`, or `production`
- `SECRET_KEY`: Must be set for non-dev modes
- `DATABASE_URL`: PostgreSQL connection string (optional; defaults to SQLite)
- `SITE_URL`: Public domain for QR codes and links
- `GOOGLE_CLIENT_ID`, `GOOGLE_CLIENT_SECRET`: OAuth setup

## Common Tasks

**Add a new model field**
1. Edit `models.py` (add column to a `db.Model` class)
2. Run `flask db migrate`
3. Review the migration file (check it looks correct)
4. Run `flask db upgrade`

**Change conversion logic**
- Edit `converters/stl_converter.py` (STLConverter class)
- Mesh validation, color handling, and trimesh configuration live here
- Tests in `tests/test_converters.py`

**Add a new route**
- Register in `app.py` or create a Blueprint in a separate file
- Use `@app.route()`, `@login_required`, `@csrf.exempt` (if needed) decorators
- Return `render_template()` or `jsonify()`

**Template changes**
- Templates in `templates/` (Jinja2)
- Static CSS in `static/css/style.css` (custom) + compiled Tailwind `static/css/tailwind.css`
  (linked last in `<head>`, where the old Play CDN injected it). After adding Tailwind
  classes to a template, run `npm run build:css` and commit the CSS (CI only runs by hand, so check this yourself).
- Use `{{ public_url(model.id) }}` to generate public viewer links in templates

## Deployment Notes

**Railway**
- Uses `Procfile` and `railway.json`
- Must set `SECRET_KEY` in environment
- Sets `APP_ENV=production`
- File storage is ephemeral; data persists in PostgreSQL only
- For production, move files to S3, Cloudflare R2, or Supabase Storage

**File Storage**
- Currently writes to local directories (`uploads/`, `converted/`, `qr_codes/`, `pdfs/`, `blog_images/`, `institution_logos/`)
- For production: implement an S3 backend in converters and file-serving routes
- Consider adding cleanup for files of models whose access window expired

## Testing Strategy

- Unit tests for converters (STL validation, GLB validation, format checks)
- Integration tests for auth (register, login, logout, Google callback)
- Functional tests for upload/model flow (model creation, expiration, public access)
- Use `tests_runtime/` for test artifacts (pytest temp files)
- `.pytest_cache` is gitignored on Windows due to file locking; expected behavior
