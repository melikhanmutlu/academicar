// Presenter mode (templates/presenter.html): a talk as slides. A slide is a
// page of a PDF, or one made here from a ready layout: text, pictures, videos
// and the real 3D viewer, full screen, beside a text or page (split view, with
// a draggable divider and Slide / Split / 3D layouts) or two side by side.
// Viewers glide from scene to scene; a slide can take several clicks.
// A service worker (/present-sw.js) keeps everything the page loads, so after
// "Make available offline" the talk runs without internet; "Download talk"
// (present-package.js) writes it to one file. Editing: presenter-edit.js.

const data = JSON.parse(document.getElementById('presenter-data').textContent);
const shell = document.getElementById('presenter');
const split = document.getElementById('split');
const slidePane = document.getElementById('slide-pane');
const viewerPane = document.getElementById('viewer-pane');
const backs = document.getElementById('backs'); // behind a model that stands on its slide
const divider = document.getElementById('divider');
const viewsEl = document.getElementById('views');
const countEl = document.getElementById('count');
const blackEl = document.getElementById('black');
const modelsById = Object.fromEntries((data.models || []).map((m) => [m.id, m]));

const DECK = { transition: 'fade', speed: 'normal', theme: 'light', accent: 'orange', font: 'sans', logo: null };
const MOVE_MS = { none: 0, fast: 800, normal: 1600, slow: 3000 };
// A ready design brings its own colours and fonts; what the person chose besides it is kept.
const deckOf = (saved) => ({ ...DECK, ...(saved?.design ? { theme: null, accent: null, font: null, heading: null } : {}), ...saved });
let deck = deckOf(data.talk?.deck);
let slides = []; // the whole talk in order; `_k` names a slide while the page is open
let pdf = null;
let pageCount = 0;
let sequence = []; // the slides being shown: all of them while editing
let index = 0;
let step = 0;      // clicks taken on the current slide
let slideEl = null;
let shownKey = null;
let editor = null; // presenter-edit.js, once opened
let renderToken = 0;
let stageTools = null; // presenter-stage.js: laser, drawing, speaker window
let kit = null; // presenter-kit.js: fonts, shapes, icons, charts, slide changes
let designs = null; // presenter-designs.js: the ready designs
let room = null; // presenter-room.js: the audience's answers and questions (internet only)
let live = null; // presenter-live.js: phone remote and the audience's code (internet only)
let follow = null; // on a listener's phone: what the speaker shows now (followSlide)

let lastKey = 0;
const withKey = (slide) => { lastKey += 1; slide._k = lastKey; return slide; };
// What is saved, packed and undone: the talk without its page-only names.
const talkJson = () => JSON.stringify({ v: 2, deck, slides }, (key, value) => (key === '_k' ? undefined : value));
// Full screen, or filling the window where a browser has no full screen (iPhone).
let presenting = false;
const isEditing = () => Boolean(editor?.open) && !presenting;

function openingSlides() {
  if (data.talk?.slides) return data.talk.slides.filter((s) => s.layout !== 'page' || s.page <= pageCount);
  // Nothing saved yet, or a talk from before slides had layouts: every page,
  // with its 3D slides after the page they were placed on.
  const list = [];
  for (let page = 0; page <= pageCount; page += 1) {
    if (page) list.push({ layout: 'page', page });
    for (const item of data.talk?.legacy || []) {
      if (item.after === page) list.push({ layout: 'model', title: '', text: '', model_id: item.model_id, scene_id: null });
    }
  }
  return list;
}

const ownModel = (slide) => [slide?.model_id, slide?.b?.model_id].find((id) => modelsById[id]);
// A slide with `hold` keeps the model of the nearest slide before it that has one.
const heldFrom = (slide) => (slide?.hold && !ownModel(slide)
  ? slides.slice(0, Math.max(0, slides.indexOf(slide))).reverse().find(ownModel) : null);
const has3D = (slide) => Boolean(ownModel(slide) || heldFrom(slide));
// A QR slide's code comes from the site like a picture; the viewer link may be off.
const qrName = (slide) => (slide.layout === 'qr' && (!['talk', 'audience'].includes(slide.target) || data.links[slide.target]) ? `qr-${slide.target}.png` : null);
const qrLink = (slide) => data.links[slide.target] || modelsById[slide.target]?.link || '';
const itemsOf = (slide) => slide?.items || [];
// The model stands on the slide itself, in slide.box, instead of beside it.
const onSlide = (slide) => Boolean(slide?.box) && ['page', 'text', 'blank'].includes(slide.layout) && has3D(slide);
// A picture still to be chosen is only there for the editor.
const seenItems = (slide) => itemsOf(slide).filter((item) => item.type !== 'media' || item.media);
const hasNothing = (slide) => !seenItems(slide).some((item) => item.type !== 'text' || item.text.trim()) && !slide.bg?.media && (slide.layout === 'qr' ? !qrName(slide) : slide.layout === 'blank' ? !has3D(slide) : slide.layout === 'references' ? !slide.text?.trim() : slide.layout === 'model' || slide.layout === 'compare' ? !has3D(slide)
  : slide.layout === 'media' ? !slide.media && !slide.title && !slide.text
    : slide.layout !== 'page' && !slide.title?.trim() && !slide.text?.trim() && !slide.media && !has3D(slide));

function buildSequence(keep) {
  const editing = isEditing();
  sequence = slides.filter((slide) => editing || (!slide.skip && !hasNothing(slide)));
  const at = sequence.findIndex((slide) => slide._k === (keep ?? shownKey));
  index = at >= 0 ? at : Math.max(0, Math.min(index, sequence.length - 1));
}

// ---- click steps ---------------------------------------------------------

const linesOf = (slide) => (slide.text || '').split('\n').map((line) => line.trim()).filter(Boolean);
// A question for the audience (`quiz`): its lines are the answers to choose from.
const MAX_OPTIONS = 6;
const optionsOf = (slide) => (slide?.quiz?.kind === 'choice' ? linesOf(slide).slice(0, MAX_OPTIONS) : []);
const rightOf = (slide) => (Number.isInteger(slide?.quiz?.right) && slide.quiz.right < optionsOf(slide).length ? slide.quiz.right : null);
// The last click shows the correct answer, and what the audience chose or wrote.
const tells = (slide) => (follow ? follow.told : Boolean(slide?.quiz) && (rightOf(slide) !== null || Boolean(room?.on)));
const isTold = (slide) => tells(slide) && step === stepCount(slide) - 1;
const viewsOf = (slide) => (modelsById[slide?.model_id] && slide.layout !== 'compare' ? [slide, ...(slide.steps || [])] : []);

// Line n of a slide and scene n of its viewer arrive on the same click.
// An element with `at` arrives on that click, and leaves on the one in `out`; with `tap` every line is a click of its own.
const stepCount = (slide) => Math.max(1, slide?.reveal || slide?.tap ? linesOf(slide).length : 1, viewsOf(slide).length,
  ...itemsOf(slide).map((item) => Math.max(item.at || 0, item.out || 0) + 1)) + (tells(slide) ? 1 : 0);

function showCount() {
  const total = stepCount(sequence[index]);
  countEl.textContent = `${index + 1} / ${sequence.length}`;
  countEl.title = total > 1 ? `Click ${step + 1} of ${total} on this slide` : '';
  countEl.style.setProperty('--steps', total > 1 ? `${((step + 1) / total) * 100}%` : '0%');
}

function goToStep(n) {
  const slide = sequence[index];
  step = Math.max(0, Math.min(stepCount(slide) - 1, n));
  if (viewsOf(slide).length > 1) picked = null; // the slide's own scenes go on
  revealLines(slide);
  if (split.dataset.mode !== 'slide') showViewers(slide);
  showCount();
  editor?.stepped(step);
  stageTools?.changed();
  live?.changed();
  room?.changed();
}

// ---- layout --------------------------------------------------------------

let aspect = 16 / 9;
let slideAspect = null; // a page keeps its own shape (photos combined into one PDF mix shapes)
let slideFills = false; // slides made here reflow: beside the viewer and full screen they fill their space

function fitSlide() {
  if (!slideEl) return;
  const box = slidePane;
  const pad = parseFloat(getComputedStyle(box).paddingLeft) * 2;
  const w = box.clientWidth - pad;
  const h = box.clientHeight - pad;
  let sw = w;
  const shape = slideFills ? w / h : slideAspect || aspect;
  let sh = w / shape;
  if (sh > h) { sh = h; sw = h * shape; }
  slideEl.style.width = `${Math.floor(sw)}px`;
  slideEl.style.height = `${Math.floor(sh)}px`;
  fitText(slideEl);
  placeModel();
}

// Puts the viewer where the slide wants its model, and the slide's ground
// behind it. `box` while it is being dragged.
function placeModel(box = null) {
  const on = split.dataset.mode === 'over';
  const slide = sequence[index];
  const sheet = on && slideEl?.querySelector('.p-canvas:not(.p-bg)');
  if (!on) { viewerPane.removeAttribute('style'); return; }
  const all = split.getBoundingClientRect();
  // Every ground: the new one lies under the one that is still fading out.
  const ground = slideEl?.getBoundingClientRect();
  if (ground) for (const back of backs.children) {
    Object.assign(back.style, { left: `${ground.left - all.left}px`, top: `${ground.top - all.top}px`, width: `${ground.width}px`, height: `${ground.height}px` });
  }
  if (!sheet || !slide?.box) return;
  const { left, top, width, height } = sheet.getBoundingClientRect();
  const { x, y, w, h } = box || slide.box;
  Object.assign(viewerPane.style, {
    left: `${left - all.left + (width * x) / 100}px`, top: `${top - all.top + (height * y) / 100}px`,
    width: `${(width * w) / 100}px`, height: `${(height * h) / 100}px`,
  });
}

// The ground of the slide now shown; the one before fades out above it.
function layGround(slide, el, again, passes) {
  const before = [...backs.children];
  if (!onSlide(slide) || split.dataset.mode !== 'over') { backs.replaceChildren(); return; }
  el.classList.add('is-over');
  const back = document.createElement('div');
  back.className = 'p-ground is-made';
  dressTalk(back, slide);
  const page = el.querySelector(':scope > canvas');
  if (page) back.append(page);
  paintGround(slide, back);
  back.append(...el.querySelectorAll('.p-bg, .p-decor'));
  backs.append(back);
  before.forEach((old) => {
    if (again || passes === 'none') { old.remove(); return; }
    backs.append(old); // above the new one while it fades
    const fade = old.animate([{ opacity: 1 }, { opacity: 0 }], { duration: 420, easing: 'ease', fill: 'both' });
    fade.onfinish = () => old.remove();
    backs.prepend(back);
  });
}

// The same model on the next slide glides from its old place to the new one.
function glideModel(from) {
  const to = viewerPane.getBoundingClientRect();
  if (!from?.width || !to.width || (Math.abs(from.left - to.left) < 2 && Math.abs(from.top - to.top) < 2 && Math.abs(from.width - to.width) < 2)) return;
  const scale = Math.sqrt((from.width * from.height) / (to.width * to.height));
  const dx = from.left + from.width / 2 - (to.left + to.width / 2);
  const dy = from.top + from.height / 2 - (to.top + to.height / 2);
  viewerPane.animate([{ transform: `translate(${dx}px, ${dy}px) scale(${scale})` }, { transform: 'none' }], { duration: 700, easing: 'cubic-bezier(.4,0,.2,1)' });
}

function ensureSlideEl() {
  if (slideEl) return slideEl;
  slidePane.querySelector('#loading-msg')?.remove();
  slideEl = document.createElement('div');
  slideEl.className = 'p-slide';
  slidePane.appendChild(slideEl);
  fitSlide();
  return slideEl;
}

// ---- drawing -------------------------------------------------------------

async function renderPage(pageNumber, target, cssWidth, cssHeight) {
  const page = await pdf.getPage(pageNumber);
  const base = page.getViewport({ scale: 1 });
  // Pages need not share the first page's shape (e.g. photos combined into a
  // PDF): fit inside the slide box; the canvas is letterboxed by object-fit.
  const fit = cssHeight ? Math.min(cssWidth / base.width, cssHeight / base.height) : cssWidth / base.width;
  const scale = fit * Math.min(window.devicePixelRatio || 1, 2.5);
  const viewport = page.getViewport({ scale });
  target.width = Math.round(viewport.width);
  target.height = Math.round(viewport.height);
  await page.render({ canvasContext: target.getContext('2d'), viewport }).promise;
}

// Pictures and videos come through fetch into memory: a video element's own
// range requests would miss the offline copy and the downloaded file.
const mediaUrls = new Map(); // file name -> promise of a blob: URL
// "slide_…": a file of the person's slide library, seen in its window only.
const mediaAddress = (name) => new URL(`${name.startsWith('slide_') ? data.library_media : name.startsWith('design_') ? data.template_media : data.media_url}/${name}`, document.baseURI).href;
const isVideo = (name) => /\.(mp4|webm)$/.test(name || '');
function mediaUrl(name) {
  if (!mediaUrls.has(name)) {
    const url = fetch(mediaAddress(name), { credentials: 'same-origin' }).then(async (response) => {
      if (!response.ok) throw new Error(`${response.status} ${name}`);
      return URL.createObjectURL(await response.blob());
    });
    url.catch(() => mediaUrls.delete(name));
    mediaUrls.set(name, url);
  }
  return mediaUrls.get(name);
}

function mediaElement(slide, thumb) {
  const box = document.createElement('div');
  box.className = 'p-media';
  if (!slide.media) {
    box.classList.add('is-empty');
    box.textContent = thumb ? '' : 'Picture or video';
    box.dataset.field = 'media';
    return box;
  }
  if (data.follow && isVideo(slide.media) && !thumb) { box.append(videoOnAsking(slide)); return box; }
  const el = document.createElement(isVideo(slide.media) ? 'video' : 'img');
  if (el.localName === 'video') {
    Object.assign(el, { muted: true, playsInline: true, loop: Boolean(slide.loop), autoplay: !thumb, preload: 'auto', controls: !thumb });
  } else el.alt = slide.title || '';
  mediaUrl(slide.media).then((url) => { el.src = url; }).catch(() => {
    box.classList.add('is-empty');
    box.textContent = thumb ? '' : 'This file could not be loaded.';
  });
  box.append(el);
  return box;
}

// A whole hall on phones does not load a video nobody asked for.
function videoOnAsking(slide) {
  const button = document.createElement('button');
  button.type = 'button';
  button.className = 'p-play';
  button.textContent = 'Play the video';
  button.addEventListener('click', () => {
    button.disabled = true;
    mediaUrl(slide.media).then((url) => {
      const video = Object.assign(document.createElement('video'), { src: url, controls: true, playsInline: true, loop: Boolean(slide.loop), autoplay: true });
      button.replaceWith(video);
    }).catch(() => { button.disabled = false; });
  });
  return button;
}

// ---- elements placed by hand ----
// Everything on such a slide keeps its place inside one fixed shape: 16:9, or
// half of it where the viewer stands beside the slide.
const placed = (slide) => Boolean(itemsOf(slide).length || slide.place || onSlide(slide));
const halved = (slide) => has3D(slide) && !onSlide(slide);
// The shape a slide keeps on every screen: its own, or its template's.
const ownShape = (slide, set = deck) => slide.shape || (!halved(slide) && designs.brandOf(designs.designFor(set), slide) ? set.brand.shape : null);
const canvasShape = (slide, set = deck) => ownShape(slide, set) || (halved(slide) ? 8 / 9 : 16 / 9);
// Only a part of the picture, filling its frame.
function cropped(box, crop) {
  const el = box.querySelector('img, video');
  box.classList.toggle('is-cropped', Boolean(crop && el));
  if (!el) return;
  Object.assign(el.style, crop ? { width: `${10000 / crop.w}%`, height: `${10000 / crop.h}%`, left: `${(-100 * crop.x) / crop.w}%`, top: `${(-100 * crop.y) / crop.h}%` } : { width: '', height: '', left: '', top: '' });
}
// Colours: names of the presentation's own (the CSS knows them), or #rrggbb.
const COLORS = { ink: 'var(--s-ink)', soft: 'var(--s-soft)', accent: 'var(--s-accent)', second: 'var(--s-second)', panel: 'var(--s-panel)', white: '#fff', black: '#111', red: '#d92d20', yellow: '#f5c518', green: '#1f9254', blue: '#2f6fed' };
const colorOf = (value) => COLORS[value] || value;
function paint(el, name, value) {
  if (!value) return;
  el.dataset[name] = COLORS[value] ? value : 'own';
  if (!COLORS[value]) el.style.setProperty(`--i-${name}`, value);
}
// The slide's own colour; its words turn light on a dark one.
function paintGround(slide, el) {
  const { color, media } = slide.bg || {};
  if (!color) return;
  el.style.setProperty('--s-bg', color);
  if (media) return;
  const [r, g, b] = [1, 3, 5].map((n) => parseInt(color.slice(n, n + 2), 16) / 255);
  const dark = 0.299 * r + 0.587 * g + 0.114 * b < 0.55;
  for (const [name, value] of dark ? [['ink', '#fff'], ['soft', '#d8d8d8'], ['line', 'rgba(255,255,255,.28)']] : [['ink', '#202020'], ['soft', '#4a4a4a'], ['line', '#dcdcdc']]) el.style.setProperty(`--s-${name}`, value);
}
// Its picture. A slide that came with a shape of its own keeps the picture inside it.
function groundPicture(slide) {
  const box = document.createElement('div');
  box.className = `p-bg${slide.shape ? ' p-canvas is-fixed' : ''}`;
  box.dataset.sign = slide.bg.media;
  if (slide.shape) box.style.setProperty('--shape', slide.shape);
  const picture = new Image();
  picture.alt = '';
  mediaUrl(slide.bg.media).then((url) => { picture.src = url; }).catch(() => picture.remove());
  box.append(picture);
  return box;
}

// The fonts a slide needs; the page, or the speaker's window, gets them once.
const fontOf = (set) => set.font || designs.designFor(set)?.font || 'sans';
const headingOf = (set) => set.heading || designs.designFor(set)?.heading || fontOf(set);
const fontsOf = (slide, set = deck) => [...new Set([fontOf(set), headingOf(set), ...itemsOf(slide).map((item) => item.font)].filter(Boolean))];
const readyFonts = (slide, el, set) => kit.loadFonts(fontsOf(slide, set), data.font_files, el.ownerDocument.defaultView || window);
// The presentation's colours and fonts. `set`: its choices, or others to try on.
function dressTalk(el, slide, set = deck) {
  const design = designs.designFor(set);
  Object.assign(el.dataset, { theme: design ? '' : set.theme, accent: set.accent || '' });
  const colors = design ? designs.colorsOf(design, slide) : {};
  if (design && set.accent) delete colors.accent; // the person's own choice
  for (const name of ['bg', 'ink', 'soft', 'line', 'accent', 'second', 'panel']) {
    if (colors[name]) el.style.setProperty(`--s-${name}`, colors[name]); else el.style.removeProperty(`--s-${name}`);
  }
  // The second row of a chart: an institution's own second colour.
  if (set.design === 'own') el.style.setProperty('--s-series', colors.second || ''); else el.style.removeProperty('--s-series');
  el.style.fontFamily = kit.familyOf(fontOf(set));
  el.style.setProperty('--s-heading', kit.familyOf(headingOf(set)));
  el.style.setProperty('--s-head', design?.scale || 1);
}
// The colour behind a slide, for what is shown beside it.
const groundOf = (slide) => slide.bg?.color || (designs.designFor(deck) ? designs.colorsOf(designs.designFor(deck), slide).bg : { light: '#fff', paper: '#f7f3ea', dark: '#141414', navy: '#10203c' }[deck.theme]);

// Lines of a text: bullets or numbers, deeper with each tab they start with.
// `item.lines` keeps what single lines have of their own.
function writeLines(el, item) {
  if (!item.list && !item.ps && !item.lines) { el.textContent = item.text; return; }
  const counts = [];
  el.append(...item.text.split('\n').map((line, n) => {
    const row = document.createElement('div');
    const [tabs] = line.match(/^\t*/);
    const own = item.lines?.[n] || {};
    row.className = 'p-line';
    const words = line.slice(tabs.length);
    if (own.runs && own.runs.reduce((sum, run) => sum + run.n, 0) === words.length) { // not once the line was rewritten
      let at = 0;
      row.append(...own.runs.map((run) => {
        const part = document.createElement('span');
        part.textContent = words.slice(at, at += run.n);
        if (run.bold !== undefined) part.style.fontWeight = run.bold ? 700 : 400;
        if (run.italic !== undefined) part.style.fontStyle = run.italic ? 'italic' : 'normal';
        if (run.color) part.style.color = colorOf(run.color);
        return part;
      }));
    } else row.textContent = words || '\u200b';
    if (n && item.ps) row.style.marginTop = `${item.ps}em`;
    if (own.s) row.style.fontSize = `${own.s}%`;
    if (own.bold !== undefined) row.style.fontWeight = own.bold ? 700 : 400;
    if (own.italic !== undefined) row.style.fontStyle = own.italic ? 'italic' : 'normal';
    if (own.color) row.style.color = colorOf(own.color);
    if (own.align) row.style.textAlign = own.align;
    const kind = own.list || item.list;
    if (kind && kind !== 'none' && line.trim()) {
      counts.length = tabs.length + 1;
      counts[tabs.length] = (counts[tabs.length] || 0) + 1;
      row.classList.add('is-listed');
      row.dataset.mark = kind === 'number' ? `${counts[tabs.length]}.` : tabs.length % 2 ? '–' : '•';
    } else if (!kind || kind === 'none') counts.length = 0;
    if (tabs) row.style.marginLeft = `${tabs.length * 1.4}em`;
    return row;
  }));
}

let heads = 0; // every arrow head needs a name of its own
const SVG = 'http://www.w3.org/2000/svg';
const percent = (el, box) => {
  for (const [key, side] of [['x', 'left'], ['y', 'top'], ['w', 'width'], ['h', 'height']]) if (box[key] !== undefined) el.style[side] = `${box[key]}%`;
};

function itemElement(item, n, thumb, shape) {
  let el = document.createElement('div');
  if (item.type === 'media') {
    el = mediaElement(item, thumb);
    cropped(el, item.crop);
  } else if (item.type === 'table') {
    const table = document.createElement('table');
    table.append(...item.rows.map((row, r) => {
      const tr = document.createElement('tr');
      tr.append(...row.map((words) => {
        const cell = document.createElement(item.head && !r ? 'th' : 'td');
        cell.textContent = words;
        return cell;
      }));
      return tr;
    }));
    el.append(table);
    el.style.setProperty('--size', item.size);
  }
  else if (item.type === 'line' || item.type === 'arrow') {
    // Drawn over the whole slide: only the stroke itself takes the pointer.
    el = document.createElementNS(SVG, 'svg');
    const line = (name) => {
      if (item.bend) { // in the slide's own percent, which is also what the line's width counts in
        const curve = document.createElementNS(SVG, 'path');
        curve.setAttribute('class', name);
        curve.setAttribute('d', kit.curveOf(item, shape));
        return curve;
      }
      const stroke = document.createElementNS(SVG, 'line');
      stroke.setAttribute('class', name);
      for (const [key, value] of [['x1', item.x], ['y1', item.y], ['x2', item.x2], ['y2', item.y2]]) stroke.setAttribute(key, `${value}%`);
      return stroke;
    };
    if (item.bend) { el.setAttribute('viewBox', `0 0 ${100 * shape} 100`); el.classList.add('is-bent'); }
    const stroke = line('p-stroke');
    if (item.type === 'arrow') {
      const head = document.createElementNS(SVG, 'marker');
      const tip = document.createElementNS(SVG, 'path');
      heads += 1;
      head.id = `p-head-${heads}`;
      for (const [key, value] of [['orient', 'auto-start-reverse'], ['markerWidth', 5], ['markerHeight', 5], ['refX', 1], ['refY', 2.5], ['viewBox', '0 0 5 5']]) head.setAttribute(key, value);
      tip.setAttribute('d', 'M0 0L5 2.5L0 5Z');
      head.append(tip);
      el.append(head);
      stroke.setAttribute('marker-end', `url(#${head.id})`);
      if (item.both) stroke.setAttribute('marker-start', `url(#${head.id})`);
    }
    el.append(stroke, line('p-grab'));
  } else if (item.type === 'layer') {
    const words = document.createElement('span');
    words.textContent = item.text || item.layer;
    el.append(document.createElement('i'), words);
    el.dataset.layer = item.layer;
    el.style.setProperty('--size', item.size);
  } else if (item.type === 'icon') el.append(kit.drawIcon(item.icon));
  else if (item.type === 'chart') el.append(kit.drawChart(item, shape));
  else if (item.type === 'text') {
    if (item.text) writeLines(el, item); else el.textContent = isEditing() && !thumb ? 'Text' : '';
    el.classList.toggle('is-empty', !item.text);
    el.style.setProperty('--size', item.size);
  }
  if (item.type === 'shape') el.append(kit.drawShape(item.shape));
  if (['rect', 'ellipse', 'shape'].includes(item.type) && item.text) {
    const words = document.createElement('div');
    words.className = 'p-words';
    words.textContent = item.text;
    el.append(words);
    el.style.setProperty('--size', item.size);
    if (item.ink) el.style.setProperty('--i-ink', colorOf(item.ink));
  }
  el.classList.add('p-item', `is-${item.type}-item`);
  el.dataset.kind = item.type;
  el.dataset.sign = [item.media, item.icon, item.shape, item.kind, item.text, item.rows].filter(Boolean).join('|');
  el.dataset.item = n;
  paint(el, 'color', item.color);
  paint(el, 'fill', item.fill);
  if (item.shape) el.dataset.shape = item.shape;
  if (item.weight !== undefined) el.dataset.weight = item.weight;
  if (item.r) el.style.rotate = `${item.r}deg`;
  if (item.go && item.type !== 'layer') el.classList.add('is-link');
  if (item.enter) el.dataset.enter = item.enter;
  for (const style of ['bold', 'italic', 'underline', 'dash', 'round', 'pulse']) if (item[style]) el.classList.add(`is-${style}`);
  if (item.align) el.dataset.align = item.align;
  if (item.font) el.style.fontFamily = kit.familyOf(item.font);
  if (item.mark) el.style.setProperty('--mark', colorOf(item.mark));
  if (item.lh) el.style.lineHeight = item.lh;
  if (item.o) el.style.setProperty('--o', item.o / 100);
  if (!item.type.match(/line|arrow/)) percent(el, item);
  return el;
}

// Numbered by their place in slide.items, whatever is left out.
const drawnItems = (slide, thumb, final = false, shape = canvasShape(slide)) => itemsOf(slide)
  .map((item, n) => ((isEditing() && !final) || thumb || item.type !== 'media' || item.media ? itemElement(item, n, thumb, shape) : null)).filter(Boolean);

// In a thumbnail the model on the slide is a picture: how it looked there last, or its poster.
const looks = new Map(); // what is shown -> data URL
const lookKey = (slide) => {
  const source = ownModel(slide) ? slide : heldFrom(slide);
  return JSON.stringify([ownModel(source), source?.scene_id, source?.view]);
};
function modelPicture(slide) {
  const box = document.createElement('div');
  box.className = 'p-media is-boxed';
  percent(box, slide.box);
  const src = looks.get(lookKey(slide)) || modelsById[ownModel(slide) || ownModel(heldFrom(slide))]?.poster;
  if (src) { const img = new Image(); img.alt = ''; img.src = src; box.append(img); } else box.textContent = '3D';
  return box;
}

// The elements on a PDF page, over its picture.
function pageOver(slide, canvas, thumb = false) {
  const over = document.createElement('div');
  over.className = 'p-over is-made';
  dressTalk(over, slide);
  readyFonts(slide, canvas);
  const box = document.createElement('div');
  box.className = 'p-canvas is-fixed';
  box.style.setProperty('--shape', canvas.width / canvas.height);
  if (thumb && onSlide(slide)) box.append(modelPicture(slide));
  box.append(...drawnItems(slide, thumb, false, canvas.width / canvas.height));
  over.append(box);
  return over;
}

// A slide made here, drawn in its box: the same for the stage and a thumbnail
// (every size in it follows the box).
function drawMade(slide, el, { thumb = false, final = false, set = deck } = {}) {
  const placeholders = !final && (isEditing() || thumb);
  // The audience never sees an empty picture frame: the text takes its place.
  if (!placeholders && !slide.media && ['text_media', 'media'].includes(slide.layout)) slide = { ...slide, layout: 'text' };
  el.className = `p-slide is-made is-${slide.layout.replace('_', '-')}`;
  el.removeAttribute('data-font');
  const design = designs.designFor(set);
  const own = designs.brandOf(design, slide);
  el.classList.toggle('is-own', Boolean(own));
  if (design) {
    el.classList.add('is-designed');
    if (slide.layout === 'title') el.classList.add(`is-at-${design.at}`);
    if (design.bar === false) el.classList.add('has-no-bar');
  }
  dressTalk(el, slide, set);
  paintGround(slide, el);
  const parts = [];
  const sheet = document.createElement('div'); // what the slide's own parts and elements stand on
  sheet.className = 'p-canvas';
  if (placed(slide) || ownShape(slide, set) || (thumb && own) || (isEditing() && !thumb && !final && !['model', 'compare'].includes(slide.layout))) {
    sheet.classList.add('is-fixed');
    sheet.style.setProperty('--shape', canvasShape(slide, set));
  }
  const text = document.createElement('div');
  text.className = 'p-text';
  const lines = linesOf(slide);
  const addText = (tag, value, field, hint) => {
    if (!value && !(placeholders && hint)) return null;
    const node = document.createElement(tag);
    node.textContent = value || hint;
    node.dataset.field = field;
    node.classList.toggle('is-empty', !value);
    text.append(node);
    return node;
  };
  const wantsText = slide.layout !== 'blank' && (slide.layout !== 'media' || slide.title || slide.text);
  if (wantsText) {
    addText('h2', slide.title.trim(), 'title', lines.length ? '' : 'Title');
    if (['title', 'section', 'media'].includes(slide.layout)) lines.forEach((line) => addText('p', line, 'text'));
    else if (slide.quiz?.kind === 'choice') {
      const list = document.createElement('ol');
      list.className = 'p-options';
      list.dataset.field = 'text';
      list.append(...optionsOf(slide).map((line, n) => {
        const li = document.createElement('li');
        const [letter, words, count] = ['b', 'span', 'em'].map((tag) => document.createElement(tag));
        letter.textContent = 'ABCDEF'[n];
        words.textContent = line;
        li.append(letter, words, count);
        return li;
      }));
      text.append(list);
      el.classList.add('is-quiz');
    } else if (slide.layout === 'references' ? lines.length : lines.length > 1) {
      const list = document.createElement(slide.layout === 'references' ? 'ol' : 'ul');
      list.dataset.field = 'text';
      list.append(...lines.map((line) => { const li = document.createElement('li'); li.textContent = line; return li; }));
      text.append(list);
    } else addText('p', lines[0], 'text');
    parts.push(text);
  }
  if (slide.layout === 'section' && !own) {
    const count = document.createElement('div');
    count.className = 'p-nth';
    count.textContent = String(follow?.nth || nthOf(slide)).padStart(2, '0');
    parts.push(count);
  }
  if (slide.layout === 'media' || slide.layout === 'text_media') parts.push(mediaElement(slide, thumb));
  if (slide.layout === 'qr') {
    const card = document.createElement('div');
    card.className = 'p-qr';
    const name = qrName(slide);
    if (name) {
      const code = new Image();
      code.alt = `QR code for ${qrLink(slide)}`;
      mediaUrl(name).then((url) => { code.src = url; }).catch(() => { card.textContent = 'The QR code could not be loaded.'; });
      card.append(code);
      const address = document.createElement('p');
      address.className = 'p-address';
      address.textContent = qrLink(slide).replace(/^https?:\/\//, '');
      text.append(address);
    } else card.textContent = 'Turn on the viewer link first (Save and share).';
    parts.push(card);
  }
  if (thumb && onSlide(slide)) sheet.append(modelPicture(slide));
  else if (thumb && has3D(slide)) {
    for (const id of slide.layout === 'compare' ? [slide.model_id, slide.b?.model_id] : [ownModel(slide) || ownModel(heldFrom(slide))]) {
      const box = document.createElement('div');
      box.className = 'p-media is-3d';
      const poster = modelsById[id]?.poster;
      if (poster) { const img = new Image(); img.alt = ''; img.src = poster; box.append(img); } else box.textContent = '3D';
      parts.push(box);
    }
    if (['model', 'compare'].includes(slide.layout)) parts.shift();
    el.classList.add('has-3d');
  }
  if (onSlide(slide)) keepClear(text, slide.box);
  movePlaced(slide.place || designs.brandPlace(design, slide, halved(slide)), text, parts, own && { ...own.boxes, settle: !slide.place });
  parts.push(...drawnItems(slide, thumb, final));
  if (deck.logo && set === deck) {
    const logo = new Image();
    logo.className = 'p-logo';
    logo.alt = '';
    mediaUrl(deck.logo).then((url) => { logo.src = url; }).catch(() => logo.remove());
    parts.push(logo);
  }
  sheet.append(...parts.filter((part) => !part.classList.contains('is-3d')));
  const decor = own?.media ? groundPicture({ bg: { media: own.media }, shape: ownShape(slide, set) }) : design && designs.artwork(set.design, slide, el.ownerDocument);
  if (own?.media) { decor.classList.toggle('is-right', Boolean(set.brand.side)); decor.classList.toggle('is-half', thumb && halved(slide)); }
  el.replaceChildren(...(decor ? [decor] : []), ...(slide.bg?.media ? [groundPicture(slide)] : []), sheet, ...parts.filter((part) => part.classList.contains('is-3d')));
  fitText(el);
  readyFonts(slide, el, set).then((news) => { if (news) fitText(el); });
}

// Which part a section slide opens.
const nthOf = (slide) => Math.max(0, slides.filter((one) => one.layout === 'section').findIndex((one) => one._k === slide._k)) + 1;

// The text of a slide with the model on it takes the wider side of the model.
function keepClear(text, box) {
  const right = 100 - box.x - box.w;
  if (Math.max(box.x, right) < 25) return;
  if (box.x >= right) Object.assign(text.style, { right: `${100 - box.x}%`, paddingRight: '2cqw' });
  else Object.assign(text.style, { left: `${box.x + box.w}%`, paddingLeft: '2cqw' });
}

// The layout's own parts, where they were dragged to: title and text each get
// a box of their own instead of sharing one.
// `own`: how a template sets them.
function movePlaced(place, text, parts, own) {
  if (!place) return;
  const { title, text: body, ...boxes } = place;
  for (const [box, nodes] of [[title, [...text.children].filter((node) => node.localName === 'h2')], [body, [...text.children].filter((node) => node.localName !== 'h2')]]) {
    if (!box || !nodes.length) continue;
    const part = document.createElement('div');
    part.className = `p-text is-placed${box === title ? ' is-heading' : ''}`;
    part.dataset.part = box === title ? 'title' : 'text';
    part.append(...nodes);
    if (box.s) part.dataset.scale = box.s; // its own text size
    const look = own?.[part.dataset.part];
    if (look?.align) part.dataset.align = look.align;
    if (look?.caps) part.style.textTransform = 'uppercase';
    if (look?.v && own.settle) part.style.justifyContent = { center: 'safe center', bottom: 'safe flex-end' }[look.v];
    percent(part, box);
    parts.push(part);
  }
  if (!text.childElementCount && parts.includes(text)) parts.splice(parts.indexOf(text), 1);
  for (const [name, box] of Object.entries(boxes)) {
    const part = parts.find((node) => node.classList.contains(name === 'qr' ? 'p-qr' : 'p-media') && !node.classList.contains('is-3d'));
    if (!part) continue;
    part.classList.add('is-placed');
    part.dataset.part = name;
    percent(part, box);
  }
}

function fitText(el) {
  el?.querySelectorAll('.p-text').forEach(fitBox);
}

function fitBox(box) {
  // Long text shrinks until it fits its box.
  if (!box.clientHeight) return;
  for (let fit = Number(box.dataset.scale) || 1; fit >= 0.25; fit -= 0.05) {
    box.style.setProperty('--fit', fit.toFixed(2));
    if (box.scrollHeight <= box.clientHeight + 1 && box.scrollWidth <= box.clientWidth + 1) break;
  }
}

function revealLines(slide) {
  if (!slide) return;
  slideEl?.querySelectorAll('.p-text li, .p-text p:not(.p-address)').forEach((line, n) => {
    line.classList.toggle('is-waiting', Boolean(slide.reveal && !slide.quiz) && n > step);
    line.classList.toggle('is-now', n === step);
  });
  slideEl?.querySelectorAll('[data-item]').forEach((el) => {
    const { at = 0, out } = itemsOf(slide)[el.dataset.item] || {};
    el.classList.toggle('is-waiting', at > step);
    el.classList.toggle('is-gone', Boolean(out) && step >= out);
  });
  const told = isTold(slide);
  slideEl?.classList.toggle('is-told', told);
  slideEl?.querySelectorAll('.p-options li').forEach((li, n) => li.classList.toggle('is-right', told && n === rightOf(slide)));
  slideEl?.classList.toggle('is-tap', Boolean(slide.tap) && linesOf(slide).length > 1);
  showLayers();
  slideEl?.classList.toggle('is-editing', isEditing()); // lines still to come stay readable while editing
}

// The slide on screen steps aside for the next one: it stays where it is until
// the new one is drawn, then one gives way to the other (presenter-kit.js).
function leaveSlide() {
  slidePane.querySelectorAll('.is-leaving').forEach((el) => el.remove());
  if (!slideEl || !slideEl.childElementCount || !slideEl.offsetWidth) return null;
  const old = slideEl;
  Object.assign(old.style, { position: 'absolute', left: `${old.offsetLeft}px`, top: `${old.offsetTop}px` });
  old.classList.add('is-leaving');
  slideEl = null;
  return old;
}

function enterSlide(el, old, direction, passes) {
  el.style.visibility = '';
  if (!old) return;
  // A model on the slide does not travel with it.
  const kind = split.dataset.mode === 'over' && passes !== 'morph' ? 'fade' : passes;
  const enter = kit.passSlide(kind, el, old, direction, slidePane.clientWidth);
  enter.onfinish = () => enter.cancel();
}

async function show(i, atStep) {
  if (!sequence.length) {
    slidePane.querySelector('.p-slide')?.remove();
    slideEl = null;
    shownKey = null;
    split.dataset.mode = 'slide';
    countEl.textContent = '0 / 0';
    return;
  }
  const target = Math.max(0, Math.min(sequence.length - 1, i));
  const slide = sequence[target];
  const direction = target < index ? -1 : 1;
  const again = slide._k === shownKey; // drawn anew: resized, edited, full screen
  const stood = !again && split.dataset.mode === 'over' && active.length ? { id: active[0].id, box: viewerPane.getBoundingClientRect() } : null;
  const passes = sequence[Math.max(target, Math.min(index, sequence.length - 1))].transition || deck.transition; // going back, the way it came
  index = target;
  step = Math.min(atStep ?? (again ? step : 0), stepCount(slide) - 1);
  renderToken += 1;
  const token = renderToken;
  const old = shownKey && !again && passes !== 'none' ? leaveSlide() : null;
  shownKey = slide._k;
  const el = ensureSlideEl();
  if (old) el.style.visibility = 'hidden';
  el.removeAttribute('data-sign');
  showCount();

  const page = slide.layout === 'page';
  const shape = ownShape(slide);
  slideFills = !page && !(shape && (slide.bg?.media || shape !== slide.shape)) && (presenting || (!onSlide(slide) && (modeOf(slide) !== 'slide' || has3D(slide))));
  slideAspect = shape;
  setLayout(slide);
  if (page) {
    el.className = 'p-slide';
    const pageBox = (await pdf.getPage(slide.page)).getViewport({ scale: 1 });
    if (token !== renderToken) return;
    slideAspect = pageBox.width / pageBox.height;
    fitSlide();
    const canvas = document.createElement('canvas');
    canvas.dataset.sign = `page ${slide.page}`;
    canvas.setAttribute('role', 'img');
    canvas.setAttribute('aria-label', `Page ${slide.page}`);
    await renderPage(slide.page, canvas, el.clientWidth || 1280, el.clientHeight);
    if (token !== renderToken) return;
    el.replaceChildren(canvas, pageOver(slide, canvas));
    el.classList.toggle('is-editing', isEditing());
  } else drawMade(slide, el);
  layGround(slide, el, again, passes);
  placeModel();
  if (stood && split.dataset.mode === 'over' && active[0]?.id === stood.id && passes !== 'none') glideModel(stood.box);
  revealLines(slide);
  enterSlide(el, old, direction, passes);
  preloadAround(index);
  editor?.shown(slide);
  stageTools?.changed();
  live?.changed();
  joinIn(slide);
}

const filesOf = (slide) => [slide.media || qrName(slide), slide.bg?.media, ...itemsOf(slide).map((item) => item.media)].filter(Boolean);
let preloadTimer = null;
function preloadAround(i) {
  // The next pictures at once; the next model's viewer once this slide has
  // settled, but not on phones, where another 3D view costs too much memory.
  for (const slide of sequence.slice(i + 1, i + 3)) { filesOf(slide).forEach((name) => mediaUrl(name).catch(() => {})); readyFonts(slide, slidePane); }
  clearTimeout(preloadTimer);
  if (layoutMode === 'slide' || matchMedia('(pointer: coarse)').matches) return;
  preloadTimer = setTimeout(() => {
    const ahead = sequence.slice(i + 1, i + 3).find((slide) => modelsById[slide.model_id] && !frames.has(slide.model_id));
    if (ahead) frameFor(ahead.model_id);
  }, 2500);
}

// ---- 3D viewers ------------------------------------------------------------

const SPLIT_KEY = 'academicar-present:split';
let layoutMode = 'split'; // slide | split | model, for slides that carry a viewer beside them
let freeMode = 'slide';  // the same for slides without a model: the talk's model opens when asked for
let splitShare = 0.5;     // the viewer's share of the stage
let shareChosen = false;  // until the divider is moved, a phone gives the viewer more room
try {
  const savedSplit = JSON.parse(localStorage.getItem(SPLIT_KEY) || 'null');
  if (savedSplit && ['slide', 'split', 'model'].includes(savedSplit.mode)) layoutMode = savedSplit.mode;
  if (savedSplit && savedSplit.share >= 0.2 && savedSplit.share <= 0.8) { splitShare = savedSplit.share; shareChosen = true; }
} catch { /* ignore */ }
const rememberSplit = () => {
  try { localStorage.setItem(SPLIT_KEY, JSON.stringify({ mode: layoutMode, share: shareChosen ? splitShare : null })); } catch { /* private mode */ }
};

// One viewer per model (two when a slide compares a model with itself), kept
// while moving between slides, stacked in the pane with only the current one
// visible.
const MAX_FRAMES = matchMedia('(pointer: coarse)').matches ? 2 : 3;
const frames = new Map(); // model id, or "<id>:b" -> { id, model, el, loaded, opening, view }
let active = [];          // the frames on screen

// One URL per model (the scene is applied once it has loaded), so the
// offline copy of the viewer serves every slide that shows that model.
const frameUrl = (modelId) => modelsById[modelId].viewer_url;

async function viewerReady(win) {
  // The model is loaded and the viewer is ready to take a scene.
  for (let i = 0; i < 1200 && !win.viewerScenes && !win.document.querySelector('model-viewer')?.loaded; i += 1) {
    await new Promise((resolve) => setTimeout(resolve, 50));
  }
  await win.viewerScenes?.ready?.();
}

function forwardKeys(win) {
  // A clicker keeps working after a click in the viewer moved the focus there.
  win.addEventListener('keydown', (event) => {
    if (isEditing()) editor.shortcut(event);
    if (event.defaultPrevented) return;
    if (event.target.closest?.('select, input, textarea, [contenteditable]')) return;
    const onButton = event.target.closest?.('button, a, [role="button"]');
    if (onButton && [' ', 'Enter'].includes(event.key)) return;
    if (handleKey(event.key)) {
      event.preventDefault();
      event.stopPropagation();
    }
  }, true);
}

function frameFor(modelId, id = modelId, keep = []) {
  let frame = frames.get(id);
  if (frame) {
    frames.delete(id); // most recently used last
    frames.set(id, frame);
    return frame;
  }
  for (const [other, unused] of [...frames]) {
    if (frames.size < MAX_FRAMES) break;
    if (keep.includes(other) || (!keep.length && active.includes(unused))) continue;
    unused.el.remove();
    frames.delete(other);
  }
  const el = document.createElement('iframe');
  frame = { id, model: modelId, el, loaded: false, opening: null, view: null };
  frames.set(id, frame);
  el.setAttribute('allow', 'fullscreen; xr-spatial-tracking');
  el.title = `3D viewer: ${modelsById[modelId].name}`;
  el.addEventListener('load', () => {
    try { forwardKeys(el.contentWindow); stageTools?.watch(el); placeNav(); } catch { /* not same-origin */ }
    frame.loaded = true;
    dress(frame);
    playView(frame, false).catch(() => {});
  });
  if (data.package) {
    // A downloaded talk carries the viewer inside itself.
    window.__talk.viewer(frameUrl(modelId)).then((html) => { el.srcdoc = html; });
  } else {
    el.src = frameUrl(modelId);
  }
  viewerPane.appendChild(el);
  return frame;
}

// How the viewer looks: only the model where it stands on the slide; while
// presenting its tools stay out of sight until the pointer moves over it.
function dress(frame) {
  const over = split.dataset.mode === 'over';
  try {
    const motion = frame.el.contentWindow.viewerMotion;
    if (!motion) return;
    motion.stage({ onSlide: over, quiet: presenting && !over });
    const labels = JSON.stringify(active[0] === frame ? pinsOf(sequence[index], frame.model) : []);
    if (frame.labels !== labels) motion.pins(JSON.parse(labels));
    frame.labels = labels;
  } catch { /* not loaded yet */ }
}
// The slide's labels on its model; one kept open from an earlier slide keeps that slide's.
function pinsOf(slide, modelId) {
  const source = heldFrom(slide);
  return (ownModel(source || slide) === modelId && (slide.pins || source?.pins)) || [];
}

// Brings the viewer to its slide's scene: gliding there when it was already on
// screen, at once when it has just appeared.
async function playView(frame, glide) {
  const { view } = frame;
  const win = frame.el.contentWindow;
  await viewerReady(win);
  if (!win.viewerScenes && !win.viewerMotion) return;
  frame.opening = frame.opening || win.viewerView.getState(); // for "Opening view"
  frame.el.classList.add('is-ready');
  if (!view || frame.view !== view) return; // moved on meanwhile
  // Its own view (set with "Use the view on screen"), a saved scene, or how it opened.
  const scene = view.state ? { id: null, state: view.state } : win.viewerScenes?.list().find((s) => s.id === view.scene_id);
  win.viewerScenes?.markActive(scene ? scene.id : null);
  if (view.replay) await win.viewerMotion.go(frame.opening, { duration: 0 });
  await win.viewerMotion.go(scene ? scene.state : frame.opening, {
    duration: glide || view.replay ? MOVE_MS[deck.speed] : 0,
    motion: view.motion || null,
  });
  showLayers();
  if (isEditing() && split.dataset.mode === 'over' && step === 0 && frame.view === view && !picked) keepLook(sequence[index], win);
}

// The slide's own buttons for the model's layers follow what the viewer shows.
const motionNow = () => { try { return active[0]?.el.contentWindow?.viewerMotion || null; } catch { return null; } };
function showLayers() {
  const layers = motionNow()?.layers?.() || {};
  slideEl?.querySelectorAll('[data-layer]').forEach((el) => {
    const layer = layers[el.dataset.layer];
    el.classList.toggle('is-off', Boolean(layer) && (layer.visible === false || !layer.opacity));
  });
}

// Back to the view the slide asks for, after the speaker turned the model.
function resetView() {
  active.forEach((frame) => { if (frame.loaded && frame.view) playView(frame, true).catch(() => {}); });
}

// What the slide's thumbnail shows of its model.
async function keepLook(slide, win) {
  const key = lookKey(slide);
  if (looks.has(key)) return;
  const url = await win.viewerMotion.picture();
  if (!url || sequence[index] !== slide || lookKey(slide) !== key || split.dataset.mode !== 'over') return;
  looks.set(key, url);
  editor?.looked();
}

function showViewers(slide, replay = false) {
  if (data.follow) { showPicture(); return; }
  const shown = slide;
  const free = !has3D(slide); // opened by the speaker: it stays as they leave it
  if (free) slide = { layout: slide.layout, model_id: talkModel(slide), scene_id: null };
  const source = heldFrom(slide);
  // Held: the last view of the slide it comes from, so on the way from there
  // nothing moves and the model stays as the speaker left it.
  if (source) slide = { ...source, layout: slide.layout, model_id: ownModel(source), scene_id: (modelsById[source.model_id] ? source : source.b).scene_id, view: (modelsById[source.model_id] ? source : source.b).view };
  // Another model picked by the speaker, until they leave this slide.
  const swapped = picked && picked.k === viewKey(shown) && picked.id !== slide.model_id;
  if (swapped) slide = { layout: slide.layout, model_id: picked.id, scene_id: null };
  const views = viewsOf(slide);
  const at = source && !swapped ? views.length - 1 : Math.min(step, Math.max(0, views.length - 1));
  const wanted = slide.layout === 'compare'
    ? [slide, slide.b].map((view, side) => ({ ...view, side: side ? 'b' : 'a' })).filter((view) => modelsById[view.model_id])
    : [{ ...views[at], model_id: slide.model_id, side: '' }];
  wanted.forEach((view, n) => { view.id = n && wanted[0].model_id === view.model_id ? `${view.model_id}:b` : view.model_id; });
  const before = split.dataset.mode === 'slide' ? [] : active;
  const next = wanted.map((view) => frameFor(view.model_id, view.id, wanted.map((v) => v.id)));
  active.filter((frame) => !next.includes(frame)).forEach((frame) => frame.el.contentWindow?.viewerMotion?.stop());
  active = next;
  frames.forEach((frame) => {
    const at = next.indexOf(frame);
    frame.el.classList.toggle('is-on', at >= 0);
    if (at >= 0) frame.el.dataset.side = wanted[at].side;
  });
  viewerPane.querySelectorAll('.p-side').forEach((label) => label.remove());
  next.forEach((frame, n) => {
    const { side, model_id: modelId, scene_id: sceneId, view: state, motion } = wanted[n];
    const scene = side && modelsById[modelId].scenes.find((item) => item.id === sceneId);
    if (scene) { // the viewer itself shows the model's name
      const label = document.createElement('span');
      label.className = 'p-side';
      label.dataset.side = side;
      label.textContent = scene.title;
      viewerPane.append(label);
    }
    const key = JSON.stringify([slide._k, sceneId, motion || null, at, state || null]);
    if (!replay && frame.view && (free || swapped || frame.view.key === key)) return; // only redrawn: the speaker's view stays
    frame.view = { key, scene_id: sceneId, state, motion, replay };
    if (frame.loaded) playView(frame, before.includes(frame)).catch(() => {});
  });
}

function applyShare() {
  const share = !shareChosen && stacked() ? 0.6 : splitShare;
  split.style.setProperty('--split-3d', `${(share * 100).toFixed(2)}%`);
}

// The model a slide without one of its own can bring up: the last one shown
// before it in the talk, else the next one, else the project's first.
function talkModel(slide) {
  const at = Math.max(0, slides.indexOf(slide));
  const nearest = [...slides.slice(0, at).reverse(), ...slides.slice(at)].find(ownModel);
  return nearest ? ownModel(nearest) : data.models?.[0]?.id;
}

// Slides that are only 3D have no slide to put beside it.
const isOnly3D = (slide) => has3D(slide) && ['model', 'compare'].includes(slide.layout);

let turned = null; // { k, mode }: beside or full size for a model that stands on its slide, until the slide is left

function modeOf(slide) { // slide | split | model | compare | over
  if (follow) return follow.mode;
  if (isOnly3D(slide)) return slide.layout;
  if (onSlide(slide)) return turned?.k === slide._k ? turned.mode : 'over';
  if (has3D(slide)) return layoutMode;
  return talkModel(slide) ? freeMode : 'slide';
}

// The speaker can bring up another of the talk's models: { k: viewKey, id }.
let picked = null;
const viewBtn = document.getElementById('view-btn');
viewBtn.addEventListener('click', () => resetView());
const modelPick = document.getElementById('model-pick');
const viewKey = (slide) => (has3D(slide) ? (heldFrom(slide) || slide)._k : 'free');

function drawModelPick(slide, mode) {
  // Without internet only the models saved with the talk can open.
  const list = navigator.onLine || data.package ? Object.values(modelsById) : viewerModels();
  modelPick.hidden = isEditing() || list.length < 2 || !['split', 'model', 'over'].includes(mode);
  if (modelPick.hidden) return;
  modelPick.replaceChildren(...list.map((model) => new Option(model.name, model.id)));
  modelPick.value = picked?.id || ownModel(slide) || ownModel(heldFrom(slide)) || talkModel(slide);
}
modelPick.addEventListener('change', () => {
  picked = { k: viewKey(sequence[index]), id: modelPick.value };
  modelPick.blur(); // the clicker's keys change slides again
  show(index);
});

// Where the slide and its viewer go.
function setLayout(slide) {
  const mode = modeOf(slide);
  if (picked && picked.k !== viewKey(slide)) picked = null;
  if (turned && turned.k !== slide._k) turned = null;
  if (mode !== 'slide') showViewers(slide);
  else active.forEach((frame) => frame.el.contentWindow?.viewerMotion?.stop());
  split.dataset.mode = mode;
  frames.forEach(dress);
  viewsEl.classList.toggle('is-on', Boolean(talkModel(slide)));
  viewBtn.hidden = mode === 'slide';
  for (const button of viewsEl.querySelectorAll('button')) {
    button.setAttribute('aria-pressed', String(button.dataset.mode === ({ compare: 'model', over: 'slide' }[mode] || mode)));
    button.disabled = isOnly3D(slide) && button.dataset.mode !== 'model';
  }
  drawModelPick(slide, mode);
  applyShare();
  fitSlide();
  placeNav();
}

// Full screen, the controls float over the bottom edge, always in one place.
// A viewer that reaches down there lifts its own buttons above them.
function placeNav() {
  const bar = presenting ? window.innerHeight - document.getElementById('nav').offsetTop : 0;
  for (const { el } of active) {
    const under = bar && el.getBoundingClientRect().bottom > window.innerHeight - bar;
    try { el.contentDocument.documentElement.style.setProperty('--present-bar', `${under ? bar : 0}px`); } catch { /* not loaded yet */ }
  }
}

function setMode(mode) {
  const slide = sequence[index];
  if (!slide || isOnly3D(slide) || !talkModel(slide)) return false;
  if (onSlide(slide)) turned = mode === 'slide' ? null : { k: slide._k, mode };
  else if (has3D(slide)) {
    layoutMode = mode;
    rememberSplit();
  } else freeMode = mode;
  show(index);
  return true;
}

viewsEl.addEventListener('click', (event) => {
  const button = event.target.closest('button[data-mode]');
  if (button) setMode(button.dataset.mode);
});

const stacked = () => getComputedStyle(split).flexDirection === 'column';

function shareAt(event) {
  const rect = split.getBoundingClientRect();
  const share = stacked() ? (rect.bottom - event.clientY) / rect.height : (rect.right - event.clientX) / rect.width;
  return Math.min(0.8, Math.max(0.2, share));
}

divider.addEventListener('pointerdown', (event) => {
  event.preventDefault(); // no focus: a clicker's arrow keys must still change slides
  divider.setPointerCapture(event.pointerId);
  divider.classList.add('is-dragging');
  split.classList.add('is-dragging');
});
divider.addEventListener('pointermove', (event) => {
  if (!divider.hasPointerCapture(event.pointerId)) return;
  splitShare = shareAt(event);
  shareChosen = true;
  applyShare();
  fitSlide();
  placeNav();
});
const endDrag = (event) => {
  if (!divider.hasPointerCapture?.(event.pointerId)) return;
  divider.releasePointerCapture(event.pointerId);
  divider.classList.remove('is-dragging');
  split.classList.remove('is-dragging');
  rememberSplit();
  show(index); // re-render the page sharp at its new size
};
divider.addEventListener('pointerup', endDrag);
divider.addEventListener('pointercancel', endDrag);
divider.addEventListener('dblclick', () => { splitShare = 0.5; shareChosen = true; rememberSplit(); show(index); });
divider.addEventListener('keydown', (event) => {
  const step = { ArrowLeft: 0.05, ArrowUp: 0.05, ArrowRight: -0.05, ArrowDown: -0.05 }[event.key];
  if (step === undefined) return;
  event.preventDefault();
  event.stopPropagation();
  splitShare = Math.min(0.8, Math.max(0.2, splitShare + step));
  shareChosen = true;
  rememberSplit();
  show(index);
}, true);

// ---- navigation ----------------------------------------------------------

function next() {
  if (step < stepCount(sequence[index]) - 1) goToStep(step + 1);
  else if (index < sequence.length - 1) show(index + 1, 0);
}
function prev() {
  if (step > 0) goToStep(step - 1);
  else if (index > 0) show(index - 1, stepCount(sequence[index - 1]) - 1);
}

document.getElementById('next-btn').addEventListener('click', next);
document.getElementById('prev-btn').addEventListener('click', prev);
const presentBtn = document.getElementById('present-btn');
function setPresenting(on) {
  if (presenting === on) return;
  presenting = on;
  shell.classList.toggle('is-presenting', on);
  buildSequence(); // hidden and empty slides leave the talk while presenting
  stageTools?.presenting(on);
  roomEnded = false;
  if (!on) room?.left();
  live?.refresh();
  requestAnimationFrame(() => { fitSlide(); show(index); });
}
function togglePresenting() {
  if (!presenting) {
    setPresenting(true);
    shell.requestFullscreen?.().catch(() => {});
  } else if (document.fullscreenElement) document.exitFullscreen();
  else setPresenting(false);
}
presentBtn.addEventListener('click', togglePresenting);
document.getElementById('exit-btn').addEventListener('click', togglePresenting);
document.addEventListener('fullscreenchange', () => setPresenting(Boolean(document.fullscreenElement)));

// Presenting: a line or an element can lead to its own view of the model, a
// layer button shows or hides that layer.
slidePane.addEventListener('click', (event) => {
  const slide = sequence[index];
  if (isEditing() || !slide) return;
  const item = itemsOf(slide)[event.target.closest('[data-item]')?.dataset.item];
  if (item?.type === 'layer') {
    const motion = motionNow();
    const layer = motion?.layers()[item.layer];
    if (layer) motion.layer(item.layer, layer.visible === false || !layer.opacity).then(showLayers);
  } else if (item?.go) goToStep(item.go - 1);
  else if (slide.tap) {
    const n = [...slideEl.querySelectorAll('.p-text li, .p-text p:not(.p-address)')].indexOf(event.target.closest('li, p'));
    if (n >= 0) goToStep(n);
  }
});

const toggleBlack = () => { blackEl.classList.toggle('is-on'); live?.refresh(); room?.changed(); };
blackEl.addEventListener('click', toggleBlack);

// A finger swipes to the next slide; the 3D viewer keeps its own gestures.
let touch = null;
split.addEventListener('touchstart', (event) => {
  const [finger] = event.touches;
  touch = event.touches.length === 1 && !event.target.closest('video, .p-divider') ? { x: finger.clientX, y: finger.clientY } : null;
}, { passive: true });
split.addEventListener('touchend', (event) => {
  if (!touch || isEditing() || stageTools?.busy) return;
  const [finger] = event.changedTouches;
  const dx = finger.clientX - touch.x;
  const dy = finger.clientY - touch.y;
  touch = null;
  if (Math.abs(dx) < 50 || Math.abs(dx) < Math.abs(dy) * 1.5) return;
  if (dx < 0) next(); else prev();
}, { passive: true });

function handleKey(key) {
  if (data.follow) return false;
  if (['ArrowRight', 'ArrowDown', 'PageDown', ' ', 'Enter', 'n', 'N'].includes(key)) next();
  else if (['ArrowLeft', 'ArrowUp', 'PageUp', 'Backspace', 'p', 'P'].includes(key)) prev();
  else if (key === 'Home') show(0, 0);
  else if (key === 'End') show(sequence.length - 1);
  else if (key === 'f' || key === 'F') togglePresenting();
  else if (key === 'Escape' && room?.showing) room.hideCode();
  else if (key === 'Escape' && live?.showing) live.hideCodes();
  else if ((key === 'a' || key === 'A') && data.live_url) withRoom((tools) => tools.toggleCode());
  else if ((key === 'q' || key === 'Q') && audienceBtn) withLive((tools) => tools.toggleCodes());
  else if (key === 'Escape' && presenting && !document.fullscreenElement) togglePresenting();
  else if (key === 'b' || key === 'B' || key === '.') toggleBlack();
  else if (key === 'r' || key === 'R') resetView();
  else if (['1', '2', '3'].includes(key)) return setMode(['slide', 'split', 'model'][Number(key) - 1]);
  else return Boolean(stageTools?.key(key));
  return true;
}

window.addEventListener('keydown', (event) => {
  if (event.ctrlKey || event.metaKey || event.altKey) return;
  if (event.target.closest?.('select, input, textarea, [contenteditable]')) return;
  if (event.target.closest?.('dialog, .p-share')) return;
  if (event.target.closest?.('.p-edit, .p-rail') && [' ', 'Enter'].includes(event.key)) return;
  if (event.target === divider && event.key.startsWith('Arrow')) return;
  if (isEditing() && editor.key(event)) { event.preventDefault(); return; } // moves the chosen element
  if (handleKey(event.key)) {
    event.preventDefault();
    event.stopPropagation();
  }
}, true);

const toast = document.getElementById('toast');
let toastTimer = null;
// `action`: { label, run } for a button beside the words, such as Undo.
function notify(text, action = null) {
  toast.textContent = text;
  if (action) {
    const button = document.createElement('button');
    Object.assign(button, { type: 'button', textContent: action.label });
    button.addEventListener('click', () => { toast.hidden = true; action.run(); });
    toast.append(button);
  }
  toast.hidden = !text;
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => { toast.hidden = true; }, 6000);
}

let navTimer = null;
// The mouse shows the controls as it moves, a finger with a tap.
function wakeNav(event) {
  if (event.pointerType === 'touch' && event.type === 'pointermove') return;
  shell.classList.add('show-nav');
  clearTimeout(navTimer);
  navTimer = setTimeout(() => shell.classList.remove('show-nav'), event.pointerType === 'touch' ? 4000 : 2000);
}
shell.addEventListener('pointermove', wakeNav);
shell.addEventListener('click', wakeNav);
let resizeTimer = null;
window.addEventListener('resize', () => {
  fitSlide();
  clearTimeout(resizeTimer);
  resizeTimer = setTimeout(() => show(index), 150);
});

// ---- saving --------------------------------------------------------------

const savedMsg = document.getElementById('saved-msg');

let saveTimer = null;
let saving = Promise.resolve();
let saveFailed = false;
function saveSoon() {
  clearTimeout(saveTimer);
  savedMsg.textContent = 'Saving…';
  saveTimer = setTimeout(save, 600);
}
window.addEventListener('pagehide', () => { if (saveTimer) sendSlides(); });

// One save at a time, so an older one cannot land last.
function save() {
  clearTimeout(saveTimer);
  saveTimer = null;
  saving = saving.then(sendSlides);
  return saving;
}

// What people use, for the admin page (talk_use.py): each thing once a visit.
const reported = new Set();
function used(event) {
  if (!data.use_url || reported.has(event) || !navigator.onLine) return;
  reported.add(event);
  postJson(data.use_url, { event }).catch(() => {});
}
document.addEventListener('click', (event) => {
  const button = event.target.closest('[data-use]');
  if (button) used(button.dataset.use);
}, true);

// Everything typed so far is on the server.
const savesDone = () => (saveTimer ? save() : saving);

// Everything this page sends to the server. Its token runs out after an hour,
// sooner than many talks: a refused request gets a fresh one and goes again.
let newToken = null;
async function post(url, { headers, ...options } = {}) {
  const send = () => fetch(url, { method: 'POST', credentials: 'same-origin', ...options, headers: { ...headers, 'X-CSRFToken': data.csrf } });
  const used = data.csrf;
  const response = await send();
  if (response.status !== 400 || (await response.clone().json().catch(() => ({}))).code !== 'csrf_expired') return response;
  if (used === data.csrf) {
    // 'reload': past the service worker's saved copies.
    newToken ||= fetch(data.token_url, { cache: 'reload', credentials: 'same-origin' }).then((answer) => answer.json())
      .then(({ csrf }) => { data.csrf = csrf; }).finally(() => { newToken = null; });
    try { await newToken; } catch { return response; }
  }
  return send();
}
const postJson = (url, body, options) => post(url, { ...options, headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) });

async function sendSlides() {
  const title = document.getElementById('talk-title')?.value;
  const body = JSON.stringify({ ...JSON.parse(talkJson()), page_count: pageCount, title });
  savedMsg.textContent = 'Saving…';
  try {
    const response = await post(data.save_url, {
      // Typed text still saves when the page closes (browsers cap this at 64 KB).
      keepalive: body.length < 20000,
      headers: { 'Content-Type': 'application/json' },
      body,
    });
    if (!response.ok) throw new Error(String(response.status));
    savedMsg.textContent = 'Saved.';
    saveFailed = false;
    used('edit');
    checkOffline();
  } catch {
    saveFailed = true;
    savedMsg.textContent = navigator.onLine ? 'Could not save. Try again.' : 'Offline: this change is kept until you reload.';
  }
}

async function saveNow() {
  if (!data.ready) return;
  await save();
  if (saveFailed) throw new Error('');
}
function reload() { location.href = location.pathname + (editor?.open ? '?edit=1' : ''); }

// Drafts and versions: presenter-versions.js, loaded when first opened.
let versions = null;
async function openVersions() {
  try {
    if (!versions) {
      const { createVersions } = await import(data.versions_js);
      versions = createVersions({
        url: data.versions_url,
        postJson, saveNow, reload, tourJs: data.tour_js,
      });
    }
  } catch {
    notify('This needs internet. Check the connection and try again.');
    return;
  }
  versions.open();
}
document.querySelectorAll('[data-versions]').forEach((el) => el.addEventListener('click', openVersions));

// ---- editing -------------------------------------------------------------

const editBtn = document.getElementById('edit-btn');

// The model a slide asks for can be gone: deleted, or its access has ended.
const lostModel = (slide) => [slide.model_id, slide.b?.model_id].some((id) => id && !modelsById[id]);

async function toggleEditor(open = !editor?.open) {
  if (!editor) {
    const [{ createEditor }, { createItems }] = await Promise.all([import(data.editor_js), import(data.items_js)]);
    editor = createEditor({
      post, postJson,
      kit, colorOf, canvasShape, createItems, pageOver, itemsOf, percent, fitText, cropped, stepCount, optionsOf, rightOf, onSlide, placeModel, looks, lookKey,
      get editing() { return isEditing(); },
      redraw() { show(index); },
      // The change to this slide, once, to see how it looks.
      play() { if (index < 1) return; const at = index; shownKey = sequence[at - 1]._k; index = at - 1; show(at, 0); },
      data, modelsById, withKey, saveSoon, saveNow, reload, dressTalk, designs, show, goToStep, drawMade, renderPage, showViewers, mediaUrl, isVideo, linesOf, viewsOf, ownModel, heldFrom, talkJson, stacked,
      qrLink, notify,
      // What the viewer on screen shows now: side 0, or 1 for the second of two.
      // The next click on the model: where it was. null: stop waiting for it.
      pick(done) { const motion = motionNow(); motion?.pick(done); return Boolean(motion); },
      layerNames: () => Object.keys(motionNow()?.layers() || {}),
      viewNow(side = 0) { return active[side]?.el.contentWindow?.viewerView?.getState() || null; },
      get slides() { return slides; },
      get deck() { return deck; },
      get step() { return step; },
      get pageCount() { return pageCount; },
      get current() { return sequence[index]; },
      get index() { return index; },
      get presenting() { return presenting; },
      // The talk changed: redraw it on the slide named by `key` and save.
      update(key, { save: later = true } = {}) {
        buildSequence(key);
        show(index);
        if (later) saveSoon();
      },
      replace(json) {
        const talk = JSON.parse(json);
        deck = deckOf(talk.deck);
        slides = talk.slides.map(withKey);
        // The slide on screen stays the same one: it changes in place, without a slide change.
        const here = slides[Math.min(index, slides.length - 1)];
        if (here) here._k = shownKey;
      },
      ensureSplit() {
        if (layoutMode === 'slide') { layoutMode = 'split'; rememberSplit(); }
      },
    });
  }
  editor.toggle(open);
  shell.classList.toggle('is-editing', open);
  editBtn.setAttribute('aria-pressed', String(open));
  editBtn.textContent = open ? 'Done' : 'Edit slides';
  buildSequence();
  requestAnimationFrame(() => { fitSlide(); show(index); });
}
editBtn?.addEventListener('click', () => toggleEditor());

// ---- offline -------------------------------------------------------------

const offlineBtn = document.getElementById('offline-btn');
const offlineStatus = document.getElementById('offline-status');
const OFFLINE_KEY = `academicar-present:${location.pathname}`;

function setOffline(state, text) {
  offlineStatus.className = `p-offline ${state ? `is-${state}` : ''}`;
  offlineStatus.querySelector('span').textContent = text;
}

const fontUrls = () => kit.fontAddresses([...new Set(slides.flatMap((slide) => fontsOf(slide)))], data.font_files);
const mediaNames = () => [...new Set([deck.logo, ...Object.values(deck.brand?.kinds || {}).map((kind) => kind.media), ...slides.flatMap(filesOf)].filter(Boolean))];

function viewerModels() {
  const bound = slides.flatMap((s) => [s.model_id, s.b?.model_id]);
  const own = [...new Set(bound)].map((id) => modelsById[id]).filter(Boolean);
  return own.length ? own : (data.models || []).slice(0, 1); // what Split and 3D open (talkModel)
}

function offlineUrls() {
  const urls = [location.href, data.presenter_js, data.kit_js, data.designs_js, data.stage_js, data.check_js, data.fonts, ...fontUrls(), ...mediaNames().map(mediaAddress)];
  if (data.pdf_url) urls.push(data.pdf_url, data.pdfjs, data.pdfjs_worker);
  for (const m of viewerModels()) {
    // The viewer's page, its model and the studio lighting preset; its scripts,
    // styles and fonts are saved while it loads (openViewer).
    urls.push(new URL(m.viewer_url, location.href).href, m.src, data.model_viewer, ...data.draco, data.studio_environment);
    if (m.poster) urls.push(m.poster);
    if (m.environment && m.environment.startsWith('/')) urls.push(m.environment);
  }
  return [...new Set(urls)];
}

async function openViewer(model, whenLoaded = () => {}) {
  // Open the viewer once, unseen but inside the window (model-viewer loads its
  // model only when on screen). Under the service worker everything it loads
  // (model-viewer, styles, fonts, the Draco decoder, the model) is kept, so it
  // opens without internet. Its page is saved by offlineUrls.
  const probe = document.createElement('iframe');
  probe.setAttribute('aria-hidden', 'true');
  probe.tabIndex = -1;
  probe.style.cssText = 'position:fixed;left:0;top:0;width:100vw;height:100vh;border:0;opacity:0;z-index:-1;pointer-events:none';
  const loaded = new Promise((resolve) => probe.addEventListener('load', resolve, { once: true }));
  probe.src = model.viewer_url;
  document.body.appendChild(probe);
  try {
    await loaded;
    await Promise.race([viewerReady(probe.contentWindow), new Promise((resolve) => setTimeout(resolve, 60000))]);
    if (!probe.contentDocument?.querySelector('model-viewer')?.loaded) throw new Error(`The viewer did not load: ${model.name}`);
    await new Promise((resolve) => setTimeout(resolve, 1500)); // late requests (fonts, panels)
    return await whenLoaded(probe.contentWindow);
  } finally {
    probe.remove();
  }
}

// The current file from the site, past every cache.
async function fetchFile(url) {
  const cross = new URL(url, location.href).origin !== location.origin;
  const response = await fetch(url, { cache: 'reload', mode: cross ? 'cors' : 'same-origin', credentials: cross ? 'omit' : 'same-origin' });
  // A signed-out session answers with the login page: never save that.
  if (!response.ok || new URL(response.url).pathname.startsWith('/auth/')) throw new Error(`${response.status} ${url}`);
  return response;
}

// The Latin faces (basic and extended, e.g. Turkish) of a Google Fonts stylesheet.
async function fontFiles(url) {
  const css = await (await fetchFile(url)).text();
  return [...css.matchAll(/\/\* (latin|latin-ext) \*\/\s*(@font-face\s*{[^}]*})/g)]
    .map(([, , face]) => ({ css: face, url: face.match(/url\(([^)]+)\)/)[1] }));
}

async function cachedBytes(cache) {
  let total = 0;
  for (const request of await cache.keys()) {
    const response = await cache.match(request);
    if (response) total += (await response.blob()).size;
  }
  return total;
}

async function makeOffline() {
  if (!('serviceWorker' in navigator) || !window.caches) {
    setOffline('', 'This browser cannot save the presentation offline');
    return;
  }
  offlineBtn.disabled = true;
  setOffline('busy', 'Saving for offline…');
  try {
    await navigator.serviceWorker.register(data.sw_url, { scope: location.pathname });
    await navigator.serviceWorker.ready;
    await savesDone();
    const urls = [...new Set([...offlineUrls(), ...(await fontFiles(data.fonts)).map((face) => face.url)])];
    const cache = await caches.open('academicar-present-v1');
    if (!navigator.serviceWorker.controller) {
      // The first save: the worker only controls frames opened after it took over.
      await new Promise((resolve) => {
        navigator.serviceWorker.addEventListener('controllerchange', resolve, { once: true });
        setTimeout(resolve, 3000);
      });
    }
    const viewersToSave = viewerModels();
    for (const [n, model] of viewersToSave.entries()) {
      setOffline('busy', `Saving the 3D viewer… ${n + 1}/${viewersToSave.length}`);
      await openViewer(model);
    }
    for (const [n, url] of urls.entries()) {
      setOffline('busy', `Saving for offline… ${n + 1}/${urls.length}`);
      await cache.put(url, await fetchFile(url));
    }
    const bytes = await cachedBytes(cache);
    await navigator.storage?.persist?.();
    const mb = (bytes / 1048576).toFixed(bytes > 10485760 ? 0 : 1);
    try { localStorage.setItem(OFFLINE_KEY, JSON.stringify({ at: Date.now(), mb, talk: talkJson() })); } catch { /* private mode */ }
    setOffline('ready', `Ready offline · ${mb} MB`);
  } catch (error) {
    console.warn('Offline save failed', error);
    setOffline('', navigator.onLine ? 'Offline save failed. Try again.' : 'Connect to the internet to save offline');
  } finally {
    offlineBtn.disabled = false;
  }
}

offlineBtn?.addEventListener('click', makeOffline);

// ---- the talk as one file ------------------------------------------------

const packageBtn = document.getElementById('package-btn');

async function downloadTalk() {
  packageBtn.disabled = true;
  offlineBtn.disabled = true;
  try {
    await savesDone();
    const { buildTalk } = await import(data.package_js);
    const title = document.getElementById('talk-title')?.value.trim() || data.title;
    const file = await buildTalk({
      data,
      models: viewerModels(),
      media: [...fontUrls(), ...mediaNames().map(mediaAddress)],
      talk: JSON.parse(talkJson()),
      fetchFile,
      fontFiles,
      openViewer,
      progress: (text) => setOffline('busy', text),
    });
    const link = document.createElement('a');
    link.href = URL.createObjectURL(file);
    link.download = `${title.replace(/[\\/:*?"<>|]+/g, ' ').trim().slice(0, 80) || 'Presentation'}.html`;
    link.click();
    setTimeout(() => URL.revokeObjectURL(link.href), 60000);
    setOffline('ready', `Presentation downloaded · ${(file.size / 1048576).toFixed(0)} MB`);
  } catch (error) {
    console.warn('Talk download failed', error);
    setOffline('', navigator.onLine ? 'The presentation could not be downloaded. Try again.' : 'Connect to the internet to download the presentation');
  } finally {
    packageBtn.disabled = false;
    offlineBtn.disabled = false;
  }
}
packageBtn?.addEventListener('click', downloadTalk);

// Whether this browser holds the talk exactly as it is now.
async function checkOffline() {
  if (data.package || data.public) return false;
  let saved = null;
  try { saved = JSON.parse(localStorage.getItem(OFFLINE_KEY) || 'null'); } catch { /* ignore */ }
  if (!saved || !window.caches) return false;
  const cache = await caches.open('academicar-present-v1');
  const missing = [];
  for (const url of offlineUrls()) if (!(await cache.match(url, { ignoreVary: true }))) missing.push(url);
  // Online, the page itself is always fresh: what was saved must be this very talk.
  const current = !missing.length && (!navigator.onLine || saved.talk === talkJson());
  if (current) setOffline('ready', `Ready offline · ${saved.mb} MB`);
  else setOffline('', 'Changed since last offline save');
  return current;
}

// ---- before the talk -----------------------------------------------------

let checker = null;
document.getElementById('check-btn')?.addEventListener('click', async () => {
  if (!checker) {
    const { createCheck } = await import(data.check_js);
    checker = createCheck({
      filesOf, itemsOf, mediaNames, mediaUrl, isVideo, hasNothing, has3D, lostModel, openViewer, makeOffline, offlineReady: checkOffline,
      packaged: Boolean(data.package), qrName, optionsOf,
      qrProblem: (slide) => (slide.layout !== 'qr' ? '' : slide.target === 'talk' && !data.links.talk ? 'The viewer link is off, so the QR slide is left out.'
        : !['talk', 'audience'].includes(slide.target) && (modelsById[slide.target] ? modelsById[slide.target].private : data.private) ? 'The project is private: phones that scan the code cannot open it.' : ''),
      // Only what the talk shows: a talk without 3D needs no graphics.
      shownModels: () => (slides.some(ownModel) ? viewerModels() : []),
      get slides() { return slides; },
      async edit(slide) {
        if (!editor?.open) await toggleEditor(true);
        show(slides.indexOf(slide), 0);
      },
    });
  }
  checker.open();
});

// ---- listeners following on their phones (talk_follow.py) -----------------

// The speaker's side: what is on the screen now. A model held from an earlier slide goes along as its own.
function onScreen() {
  const slide = sequence[index];
  if (!presenting || !slide) return null;
  const { _k, notes, skip, hold, ...rest } = slide;
  const held = heldFrom(slide);
  return {
    deck, slide: { ...rest, ...(held ? { model_id: ownModel(held) } : {}) },
    at: [_k, ...(split.dataset.mode === 'slide' ? [] : active.map((frame) => frame.id.slice(0, 8)))].join(' '),
    step, told: isTold(slide), nth: slide.layout === 'section' ? nthOf(slide) : 0,
    mode: split.dataset.mode, black: blackEl.classList.contains('is-on'),
  };
}

// The 3D view as it stands on the screen: a mark to see whether it moves, and a picture of it.
function viewMark() {
  if (split.dataset.mode === 'slide' || !active.length || !active.every((frame) => frame.loaded && frame.el.classList.contains('is-ready'))) return null;
  try { return JSON.stringify(active.map((frame) => [frame.id, frame.labels, frame.el.clientWidth, frame.el.contentWindow.viewerView.getState()])); } catch { return null; }
}
async function viewPicture() {
  const frameBox = viewerPane.getBoundingClientRect();
  const over = split.dataset.mode === 'over';
  const scale = Math.min(1.5, 1280 / Math.max(frameBox.width, frameBox.height));
  const canvas = Object.assign(document.createElement('canvas'), { width: Math.round(frameBox.width * scale), height: Math.round(frameBox.height * scale) });
  const pen = canvas.getContext('2d');
  pen.scale(scale, scale);
  for (const frame of [...active]) {
    const win = frame.el.contentWindow;
    const box = frame.el.getBoundingClientRect();
    const url = await win.viewerMotion.picture();
    if (!url) return null;
    const image = new Image();
    image.src = url;
    await image.decode();
    pen.save();
    pen.translate(box.left - frameBox.left, box.top - frameBox.top);
    if (!over) { pen.fillStyle = viewGround(win, pen, box); pen.fillRect(0, 0, box.width, box.height); }
    pen.drawImage(image, 0, 0, box.width, box.height);
    drawLabels(pen, win.viewerMotion.spots(JSON.parse(frame.labels || '[]')), box);
    pen.restore();
  }
  const type = over ? 'image/png' : 'image/jpeg';
  const blob = (kind) => new Promise((resolve) => { canvas.toBlob(resolve, kind, 0.82); });
  const small = await blob('image/webp');
  return small?.type === 'image/webp' ? small : blob(type); // Safari writes no WebP
}
// What the viewer stands on: a colour, or its studio light from the middle outwards.
function viewGround(win, pen, { width, height }) {
  for (let el = win.document.querySelector('model-viewer'); el; el = el.parentElement) {
    const { backgroundColor: color, backgroundImage: image } = win.getComputedStyle(el);
    const colors = image.startsWith('radial-gradient') ? image.match(/rgba?\([^)]*\)/g) : null;
    if (colors?.length > 1) {
      const light = pen.createRadialGradient(width / 2, height / 2, 0, width / 2, height / 2, Math.hypot(width, height) / 2);
      colors.forEach((stop, n) => light.addColorStop(n / (colors.length - 1), stop));
      return light;
    }
    if (!/, 0\)$|^transparent$/.test(color)) return color;
  }
  return '#fff';
}
function drawLabels(pen, spots, box) {
  pen.font = '600 15px Inter, system-ui, sans-serif';
  pen.textBaseline = 'middle';
  for (const spot of spots.filter((one) => one.facing && one.x > 0 && one.x < 100 && one.y > 0 && one.y < 100)) {
    const [x, y, wide] = [(spot.x * box.width) / 100, (spot.y * box.height) / 100, pen.measureText(spot.text).width + 18];
    const left = x + 13 + wide > box.width ? x - 13 - wide : x + 13;
    pen.fillStyle = '#1e1e1e';
    pen.beginPath();
    pen.roundRect(left, y - 13, wide, 26, 7);
    pen.fill();
    pen.fillStyle = '#fff';
    pen.fillText(spot.text, left + 9, y + 1);
    pen.beginPath(); pen.arc(x, y, 6, 0, 7); pen.fill();
    pen.fillStyle = '#ff682c';
    pen.beginPath(); pen.arc(x, y, 3.8, 0, 7); pen.fill();
  }
}

// The listener's side: this page without its tools, inside /j/<key>. It draws
// the one slide it is told, and the picture of the 3D view beside or on it.
let pdfFrom = '';
async function followSlide(told) {
  const { slide, deck: itsDeck } = told;
  if (slide.layout === 'page' && pdfFrom !== told.page) {
    data.pdf_url = told.page;
    await openPdf();
    pdfFrom = told.page;
  }
  const { quiz, ...drawn } = slide;
  const key = JSON.stringify([told.at, drawn, itsDeck]);
  const same = key === follow?.key && follow.mode === told.mode;
  const moved = same && follow.step !== told.step;
  const toldNow = same && follow.told !== told.told;
  follow = { ...told, key };
  deck = deckOf(itsDeck);
  if (slide.target) data.links[slide.target] = told.link;
  for (const id of [slide.model_id, slide.b?.model_id]) if (id) modelsById[id] ||= { id, name: '3D model', scenes: [] };
  blackEl.classList.toggle('is-on', told.black);
  if (same) {
    slides[0].quiz = quiz;
    if (moved || toldNow) goToStep(told.step); else if (told.mode !== 'slide') showPicture();
  } else {
    slides = sequence = [withKey({ ...slide, ...(slide.layout === 'page' ? { page: 1 } : {}) })];
    document.getElementById('stage').style.background = slide.layout === 'page' ? '' : groundOf(slide);
    await show(0, told.step);
  }
  return told.mode === 'split' || told.mode === 'model' || told.mode === 'compare' || !slideEl ? 16 / 9 : slideAspect || 16 / 9;
}
function showPicture() {
  const before = viewerPane.querySelector('img:last-of-type');
  if (!follow.view) {
    if (before?.dataset.at !== follow.at) viewerPane.replaceChildren();
    return;
  }
  if (before?.dataset.src === follow.view) return;
  const picture = new Image();
  picture.alt = '3D model on the screen';
  Object.assign(picture.dataset, { src: follow.view, at: follow.at });
  picture.src = follow.view;
  viewerPane.append(picture);
  const settle = () => { while (viewerPane.firstElementChild && viewerPane.firstElementChild !== picture && picture.isConnected) viewerPane.firstElementChild.remove(); matchPane(picture); };
  picture.decode().then(settle, () => picture.remove());
}
// The room a picture leaves beside it takes the colour of its edge.
function matchPane(picture) {
  const pen = Object.assign(document.createElement('canvas'), { width: 1, height: 1 }).getContext('2d');
  pen.drawImage(picture, 0, 0, 2, 2, 0, 0, 1, 1);
  const [r, g, b, a] = pen.getImageData(0, 0, 1, 1).data;
  split.style.setProperty('--pane', follow.mode !== 'over' && a === 255 ? `rgb(${r} ${g} ${b})` : '');
}
async function startFollowing() {
  presenting = true;
  shell.classList.add('is-presenting', 'is-following');
  [kit, designs] = await Promise.all([import(data.kit_js), import(data.designs_js)]);
  let turn = Promise.resolve(); // one slide after the other
  window.talkFollow = (told) => { turn = turn.catch(() => {}).then(() => followSlide(told)); return turn; };
  window.parent.postMessage('talk-follow-ready', location.origin);
}

// ---- the viewer link and the PDF -----------------------------------------

const shareDialog = document.getElementById('share-dialog');
if (shareDialog) {
  const field = document.getElementById('share-url');
  const toggle = document.getElementById('share-toggle');
  const state = document.getElementById('share-state');
  const draw = () => {
    const on = Boolean(data.links.talk);
    state.textContent = on ? 'The link is on. Anyone who has it can go through the slides and turn the 3D models.'
      : data.share_url ? 'The link is off. Turn it on to give your audience the presentation.'
        : 'The link is off. Only the owner of the project can turn it on.';
    document.getElementById('share-row').hidden = !on;
    field.value = data.links.talk || '';
    if (toggle) toggle.textContent = on ? 'Turn the link off' : 'Turn the link on';
  };
  document.getElementById('share-btn').addEventListener('click', () => { draw(); shareDialog.showModal(); });
  document.getElementById('share-close').addEventListener('click', () => shareDialog.close());
  document.getElementById('share-copy').addEventListener('click', async (event) => {
    const button = event.currentTarget;
    field.select();
    try { await navigator.clipboard.writeText(field.value); button.textContent = 'Copied'; } catch { button.textContent = 'Press Ctrl+C'; }
    setTimeout(() => { button.textContent = 'Copy'; }, 2000);
  });
  toggle?.addEventListener('click', async () => {
    toggle.disabled = true;
    try {
      await savesDone(); // an older save must not land after the link
      const response = await postJson(data.share_url, { on: !data.links.talk });
      const answer = await response.json().catch(() => ({}));
      if (!response.ok) throw new Error(answer.error);
      data.links.talk = answer.url;
      mediaUrls.delete('qr-talk.png');
      draw();
      buildSequence();
      show(index);
    } catch (error) {
      state.textContent = error.message || 'The link could not be changed. Try again.';
    } finally {
      toggle.disabled = false;
    }
  });
}

const pdfBtn = document.getElementById('pdf-btn');
const pptxBtn = document.getElementById('pptx-btn');
// Both are made from the same pages, one at a time.
async function takeOut(work, failed) {
  pdfBtn.disabled = pptxBtn.disabled = true;
  const before = offlineStatus.cloneNode(true);
  try {
    await work({
      slides: slides.filter((slide) => !slide.skip && !hasNothing(slide)), deck, fontFiles: data.font_files,
      modelsById, ownModel, ownShape, heldFrom, viewsOf, isOnly3D, drawMade, renderPage, pageOver, openViewer, isVideo, onSlide, pinsOf, aspect, groundOf, mediaUrl, optionsOf, rightOf, seriesOf: kit.seriesOf,
      progress: (text) => setOffline('busy', text),
    });
  } catch (error) {
    console.warn('Not saved', error);
    notify(error.shown || failed);
  } finally {
    offlineStatus.className = before.className;
    offlineStatus.querySelector('span').textContent = before.querySelector('span').textContent;
    pdfBtn.disabled = pptxBtn.disabled = false;
  }
}
pdfBtn?.addEventListener('click', () => takeOut(async (p) => (await import(data.pdf_js)).printTalk(p), 'The PDF could not be prepared. Check the connection and try again.'));
pptxBtn?.addEventListener('click', () => takeOut(async (p) => {
  const [{ layTalk }, { makePptx }] = await Promise.all([import(data.pdf_js), import(data.pptx_js)]);
  await savesDone(); // the pictures and videos of the slides must be known to the site
  const { slides: pages, files, stills } = await makePptx(p, layTalk);
  p.progress('Making the PowerPoint file…');
  const form = new FormData();
  form.append('slides', new Blob([JSON.stringify(pages)], { type: 'application/json' }), 'slides.json');
  files.forEach((file, n) => form.append(`f${n}`, file, `f${n}`));
  const response = await post(data.pptx_url, { body: form });
  if (!response.ok) throw Object.assign(new Error(String(response.status)), { shown: (await response.json().catch(() => ({}))).error });
  const link = document.createElement('a');
  link.href = URL.createObjectURL(await response.blob());
  link.download = `${(document.getElementById('talk-title')?.value || document.getElementById('talk-name').textContent).trim().replace(/[\\/:*?"<>|]+/g, ' ').slice(0, 80) || 'presentation'}.pptx`;
  link.click();
  setTimeout(() => URL.revokeObjectURL(link.href), 60000);
  if (stills + Number(response.headers.get('X-Still-Videos') || 0)) notify('The file is ready. Some videos are pictures in it: PowerPoint plays only MP4 files, up to 60 MB together.');
}, 'The PowerPoint file could not be prepared. Check the connection and try again.'));

// "Save and share": closes on a choice, a click elsewhere or Esc.
const shareMenu = document.getElementById('share-menu');
if (shareMenu) {
  document.addEventListener('click', (event) => {
    if (!event.target.closest('#share-menu > summary') && shareMenu.open) shareMenu.open = false;
  });
  shareMenu.addEventListener('keydown', (event) => {
    if (event.key !== 'Escape') return;
    shareMenu.open = false;
    shareMenu.querySelector('summary').focus();
  });
}

// ---- start ---------------------------------------------------------------

async function openPdf() {
  const pdfjs = await import(data.pdfjs);
  pdfjs.GlobalWorkerOptions.workerSrc = data.pdfjs_worker;
  const response = await fetch(data.pdf_url, { credentials: 'same-origin' });
  if (!response.ok) throw new Error(String(response.status));
  const bytes = new Uint8Array(await response.arrayBuffer());
  pdf = await pdfjs.getDocument({ data: bytes, isEvalSupported: false }).promise;
  pageCount = pdf.numPages;
  const first = (await pdf.getPage(1)).getViewport({ scale: 1 });
  aspect = first.width / first.height;
}

// The phone remote and the audience's code need the site: a downloaded talk and
// a visitor's page do not have them.
let stageKit = null;
let loadingLive = null;
const remoteBtn = document.getElementById('remote-btn');
const audienceBtn = data.live_url ? document.getElementById('audience-btn') : null;
async function withLive(then) {
  try {
    loadingLive ||= import(data.live_js).then(({ createLive }) => createLive(stageKit));
    live = await loadingLive;
  } catch {
    loadingLive = null;
    notify('This needs internet. Check the connection and try again.');
    return;
  }
  then(live);
}
// Answers and questions from the audience, the same way.
let loadingRoom = null;
let roomEnded = false; // the speaker ended it: it does not begin again by itself
async function withRoom(then, quiet = false) {
  try {
    loadingRoom ||= import(data.room_js).then(({ createRoom }) => createRoom(stageKit));
    room = await loadingRoom;
  } catch {
    loadingRoom = null;
    if (!quiet) notify('This needs internet. Check the connection and try again.');
    return;
  }
  then(room);
}
// A question on the screen, or slides that may be followed, open the talk to the audience's phones by themselves.
function joinIn(slide) {
  if (room?.on || !data.live_url || !presenting || !(slide.quiz || deck.follow) || roomEnded || !navigator.onLine) room?.changed();
  else withRoom((tools) => tools.start().catch(() => {}), true);
}
document.getElementById('room-btn')?.addEventListener('click', () => withRoom((tools) => tools.open()));

if (data.live_url) {
  remoteBtn?.addEventListener('click', () => withLive((tools) => tools.openRemote()));
  audienceBtn?.addEventListener('click', () => withLive((tools) => tools.toggleCodes()));
} else [remoteBtn, document.getElementById('audience-btn')].forEach((el) => el?.remove());

async function start() {
  if (!data.ready) return;
  if (data.follow) { startFollowing(); return; }
  const asked = new URLSearchParams(location.search);
  const wantsEditor = asked.get('edit') === '1' && Boolean(editBtn);
  // The address without ?edit=1 is the one saved offline.
  if (location.search && !data.package) history.replaceState(null, '', location.pathname);
  try {
    [kit, designs] = await Promise.all([import(data.kit_js), import(data.designs_js)]);
    const { createStage } = await import(data.stage_js);
    stageTools = createStage(stageKit = {
      stage: document.getElementById('stage'), forwardKeys, placeNav, wakeNav, renderPage, pageOver, drawMade, has3D, stepCount, next, prev, black: toggleBlack, notify, resetView,
      modelsById, liveUrl: data.live_url, postJson, optionsOf, rightOf, isTold,
      modelOf: (slide) => ownModel(slide) || ownModel(heldFrom(slide)) || null,
      refit: () => fitText(slideEl),
      // The number of clicks on a question changes with the room.
      recount() { step = Math.min(step, stepCount(sequence[index]) - 1); revealLines(sequence[index]); showCount(); stageTools.changed(); },
      ended() { roomEnded = true; },
      onScreen, viewMark, viewPicture, saveSoon, mediaUrl, post,
      get slideEl() { return slideEl; },
      get editing() { return isEditing(); },
      get room() { return room; },
      get links() { return data.links; },
      roomChanged() { stageTools.roomChanged(); },
      get isBlack() { return blackEl.classList.contains('is-on'); },
      get clock() { return stageTools.clock; },
      get deck() { return deck; },
      get sequence() { return sequence; },
      get current() { return sequence[index]; },
      get index() { return index; },
      get step() { return step; },
      get mode() { return split.dataset.mode; },
      // The viewers on screen, for drawing on the model itself.
      get viewers() { return split.dataset.mode === 'slide' ? [] : active.map((frame) => ({ el: frame.el, model: frame.id, win: frame.el.contentWindow, motion: frame.loaded ? frame.el.contentWindow.viewerMotion : null })).filter((viewer) => viewer.motion?.surface); },
      get presenting() { return presenting; },
    });
    if (data.pdf_url) await openPdf();
    slides = openingSlides().map(withKey);
    buildSequence();
    // The first slide opens in its own font; a slow connection does not hold it back.
    await Promise.race([kit.loadFonts([...new Set([deck.font, deck.heading, ...fontsOf(slides[0])])].filter(Boolean), data.font_files), new Promise((resolve) => setTimeout(resolve, 2000))]);
    if (!sequence.length && !data.package) await toggleEditor(true);
    else await show(0);
    if (wantsEditor && !editor?.open) await toggleEditor(true);
    if (wantsEditor && asked.get('design')) editor?.chooseDesign();
    if (editor?.open) import(data.tour_js).then(({ tourSeen, showTour }) => {
      if (tourSeen()) return;
      const dialog = document.querySelector('dialog[open]');
      if (dialog) dialog.addEventListener('close', () => { if (editor.open) showTour(); }, { once: true });
      else showTour();
    }).catch(() => {});
    // The page was reloaded in the middle of a talk: the phone stays connected.
    let resume = false;
    try { resume = Boolean(data.live_url && sessionStorage.getItem(`academicar-remote:${location.pathname}`)); } catch { /* private mode */ }
    if (resume) withLive((tools) => tools.resume());
    let joined = false;
    try { joined = Boolean(data.live_url && sessionStorage.getItem(`academicar-room:${location.pathname}`)); } catch { /* private mode */ }
    if (joined) withRoom((tools) => tools.start().catch(() => {}), true);
  } catch (error) {
    console.error(error);
    const msg = slidePane.querySelector('#loading-msg');
    if (msg) msg.innerHTML = '<strong>The slides could not be loaded.</strong>' +
      (navigator.onLine ? 'Reload the page to try again.' : 'You are offline and this presentation was not saved for offline use.');
  }
  checkOffline();
}

start();
