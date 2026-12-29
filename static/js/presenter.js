// Presenter mode (templates/presenter.html): a material's PDF pages as slides,
// with live <model-viewer> slides placed between them. A service worker
// (/present-sw.js) keeps everything the page loads, so after
// "Make available offline" the talk runs without internet.
// A page can also carry the real viewer beside it (split view): the embed in
// its full layout in an iframe, on the page's model and scene, with a
// draggable divider and Slide / Split / 3D layouts.
const data = JSON.parse(document.getElementById('presenter-data').textContent);
const shell = document.getElementById('presenter');
const stage = document.getElementById('stage');
const split = document.getElementById('split');
const slidePane = document.getElementById('slide-pane');
const viewerPane = document.getElementById('viewer-pane');
const divider = document.getElementById('divider');
const viewsEl = document.getElementById('views');
const countEl = document.getElementById('count');
const blackEl = document.getElementById('black');
const modelsById = Object.fromEntries((data.models || []).map((m) => [m.id, m]));

let pdf = null;
let pageCount = 0;
// One list holds full-slide 3D models ({after, model_id}), title / text slides
// ({after, title, text, model_id?, scene_id?}) and the viewer beside a page
// ({page, model_id, scene_id}). A slide with a viewer may add "motion" and
// "steps" (more scenes, one per click), a text slide "reveal" (one line per
// click); one {deck} entry holds the talk's transition and movement speed.
const isText = (s) => 'title' in s;
let slides = (data.slides || []).filter((s) => !('page' in s) && (isText(s) || modelsById[s.model_id]));
const beside = new Map((data.slides || []).filter((s) => modelsById[s.model_id] && 'page' in s).map((s) => [s.page, s]));
const deck = { transition: 'fade', speed: 'normal', ...(data.slides || []).find((s) => s.deck)?.deck };
const MOVE_MS = { none: 0, fast: 800, normal: 1600, slow: 3000 };
const entries = () => [...slides, ...beside.values(), { deck }];
let sequence = [];
let index = 0;
let step = 0; // clicks taken on the current slide
let slideEl = null;
let shownKey = null;
const viewers = new Map(); // sequence key -> <model-viewer>
const thumbs = new Map();  // page number -> data URL
let renderToken = 0;

// ---- sequence ------------------------------------------------------------

function buildSequence() {
  const seq = [];
  for (let after = 0; after <= pageCount; after += 1) {
    if (after > 0) seq.push({ type: 'page', page: after, key: `p${after}` });
    slides.forEach((s, i) => {
      if (s.after !== after) return;
      if (isText(s)) seq.push({ type: 'text', slide: i, key: `t${i}` });
      else seq.push({ type: 'model', model: modelsById[s.model_id], slide: i, key: `m${i}-${s.model_id}` });
    });
  }
  sequence = seq;
  index = Math.min(index, Math.max(0, sequence.length - 1));
}

// ---- click steps ---------------------------------------------------------

const linesOf = (slide) => slide.text.split('\n').map((line) => line.trim()).filter(Boolean);
const viewsOf = (binding) => (binding ? [binding, ...(binding.steps || [])] : []);

// Line n of a text slide and scene n of its viewer arrive on the same click.
function stepCount(item) {
  const lines = item?.type === 'text' && slides[item.slide].reveal ? linesOf(slides[item.slide]).length : 1;
  return Math.max(1, lines, viewsOf(bindingOf(item)).length);
}

function showCount() {
  const total = stepCount(sequence[index]);
  countEl.textContent = `${index + 1} / ${sequence.length}`;
  countEl.title = total > 1 ? `Click ${step + 1} of ${total} on this slide` : '';
  countEl.style.setProperty('--steps', total > 1 ? `${((step + 1) / total) * 100}%` : '0%');
}

function goToStep(n) {
  const item = sequence[index];
  step = Math.max(0, Math.min(stepCount(item) - 1, n));
  revealLines(item);
  const binding = bindingOf(item);
  if (binding && layoutMode !== 'slide') showViewer(item, binding);
  showCount();
  markStep();
}

// ---- layout --------------------------------------------------------------

let aspect = 16 / 9;
// Shape of the slide on screen: a page keeps its own shape (photos combined
// into one PDF mix portrait and landscape), 3D slides use the deck's.
let slideAspect = null;
let slideFills = false; // a text slide beside the viewer reflows to its whole pane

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
  fitText();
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

// ---- rendering -----------------------------------------------------------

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

function hideLayers(viewer, model) {
  const hidden = new Set(model.hidden || []);
  const faded = model.faded || {};
  for (const material of viewer.model?.materials || []) {
    const alpha = hidden.has(material.name) ? 0 : faded[material.name];
    if (alpha === undefined) continue;
    const pbr = material.pbrMetallicRoughness;
    const [r, g, b] = pbr.baseColorFactor;
    material.setAlphaMode('BLEND');
    pbr.setBaseColorFactor([r, g, b, alpha]);
  }
}

function modelViewerFor(item) {
  let viewer = viewers.get(item.key);
  if (viewer) return viewer;
  const m = item.model;
  viewer = document.createElement('model-viewer');
  viewer.setAttribute('src', m.src);
  if (m.poster) viewer.setAttribute('poster', m.poster);
  viewer.setAttribute('alt', `3D model: ${m.name}`);
  viewer.setAttribute('camera-controls', '');
  viewer.setAttribute('touch-action', 'none');
  viewer.setAttribute('interaction-prompt', 'none');
  viewer.setAttribute('tone-mapping', 'neutral');
  viewer.setAttribute('camera-orbit', '0deg 90deg auto');
  viewer.setAttribute('field-of-view', '28deg');
  viewer.setAttribute('exposure', String(m.exposure ?? 1));
  viewer.setAttribute('shadow-intensity', String(m.shadow_intensity ?? 1));
  viewer.setAttribute('shadow-softness', String(m.shadow_softness ?? 1));
  if (m.environment) viewer.setAttribute('environment-image', m.environment);
  viewer.setAttribute('loading', 'eager');
  viewer.addEventListener('load', () => hideLayers(viewer, m));
  viewers.set(item.key, viewer);
  return viewer;
}

// The slide on screen steps aside for the next one: it stays where it is until
// the new one is drawn, then they fade or push past each other.
function leaveSlide() {
  slidePane.querySelectorAll('.is-leaving').forEach((el) => el.remove());
  if (!slideEl || !slideEl.childElementCount || !slideEl.offsetWidth) return null;
  const old = slideEl;
  Object.assign(old.style, { position: 'absolute', left: `${old.offsetLeft}px`, top: `${old.offsetTop}px` });
  old.classList.add('is-leaving');
  slideEl = null;
  return old;
}

function enterSlide(el, old, direction) {
  el.style.visibility = '';
  if (!old) return;
  const push = deck.transition === 'push';
  const timing = { duration: push ? 520 : 420, easing: 'cubic-bezier(.4,0,.2,1)', fill: 'both' };
  const width = slidePane.clientWidth;
  const enter = el.animate(push
    ? [{ transform: `translateX(${width * direction}px)` }, { transform: 'none' }]
    : [{ opacity: 0 }, { opacity: 1 }], timing);
  enter.onfinish = () => enter.cancel();
  const leave = old.animate(push
    ? [{ transform: 'none' }, { transform: `translateX(${-width * direction}px)` }]
    : [{ opacity: 1 }, { opacity: 1, offset: 0.4 }, { opacity: 0 }], timing);
  leave.onfinish = () => old.remove();
}

async function show(i, atStep) {
  if (!sequence.length) return;
  const target = Math.max(0, Math.min(sequence.length - 1, i));
  const item = sequence[target];
  const direction = target < index ? -1 : 1;
  const again = item.key === shownKey; // drawn anew: resized, edited, full screen
  index = target;
  step = Math.min(atStep ?? (again ? step : 0), stepCount(item) - 1);
  const token = ++renderToken;
  const old = shownKey && !again && deck.transition !== 'none' ? leaveSlide() : null;
  shownKey = item.key;
  const el = ensureSlideEl();
  if (old) el.style.visibility = 'hidden';
  showCount();
  updateList();

  slideFills = item.type === 'text' && Boolean(bindingOf(item));
  el.classList.toggle('is-text', item.type === 'text');
  if (item.type !== 'page') slideAspect = null;
  setLayout(item);
  if (item.type === 'text') {
    renderText(slides[item.slide], el);
  } else if (item.type === 'page') {
    const pageBox = (await pdf.getPage(item.page)).getViewport({ scale: 1 });
    if (token !== renderToken) return;
    slideAspect = pageBox.width / pageBox.height;
    fitSlide();
    const canvas = document.createElement('canvas');
    canvas.setAttribute('role', 'img');
    canvas.setAttribute('aria-label', `Slide ${item.page}`);
    await renderPage(item.page, canvas, el.clientWidth || 1280, el.clientHeight);
    if (token !== renderToken) return;
    el.replaceChildren(canvas);
  } else {
    const viewer = modelViewerFor(item);
    const label = document.createElement('div');
    label.className = 'p-model-label';
    label.innerHTML = '<b>3D</b>';
    label.append(document.createTextNode(item.model.name));
    const hint = document.createElement('div');
    hint.className = 'p-model-hint';
    hint.textContent = 'Drag to rotate · scroll to zoom';
    el.replaceChildren(viewer, label, hint);
  }
  enterSlide(el, old, direction);
  preloadAround(index);
}

function renderText(slide, el) {
  const box = document.createElement('div');
  box.className = 'p-text';
  const lines = linesOf(slide);
  const editing = isEditing();
  if (slide.title.trim() || (editing && !lines.length)) {
    const title = document.createElement('h2');
    title.textContent = slide.title.trim() || 'Title';
    title.classList.toggle('is-empty', !slide.title.trim());
    box.append(title);
  }
  if (lines.length === 1) {
    const p = document.createElement('p');
    p.textContent = lines[0];
    box.append(p);
  } else if (lines.length) {
    const ul = document.createElement('ul');
    ul.append(...lines.map((line) => {
      const li = document.createElement('li');
      li.textContent = line;
      return li;
    }));
    box.append(ul);
  }
  el.replaceChildren(box);
  fitText();
  revealLines(sequence[index]);
}

const isEditing = () => !document.fullscreenElement && Boolean(editPanel) && !editPanel.hidden;

function revealLines(item) {
  if (item?.type !== 'text') return;
  const { reveal } = slides[item.slide];
  const lines = slideEl?.querySelectorAll('.p-text li, .p-text p') || [];
  lines.forEach((line, n) => line.classList.toggle('is-waiting', Boolean(reveal) && n > step));
  slideEl?.classList.toggle('is-editing', isEditing()); // lines still to come stay readable while editing
}

function fitText() {
  // Long text shrinks until it fits its slide.
  const box = slideEl?.querySelector('.p-text');
  if (!box) return;
  for (let fit = 1; fit >= 0.25; fit -= 0.05) {
    box.style.setProperty('--fit', fit.toFixed(2));
    if (box.scrollHeight <= box.clientHeight) break;
  }
}

function resetViewers() {
  viewers.forEach((viewer) => viewer.remove());
  viewers.clear();
}

function preloadAround(i) {
  // Start loading the next 3D model before it is shown, so it appears at once.
  for (const j of [i + 1, i + 2]) {
    const item = sequence[j];
    if (item?.type === 'model' && !viewers.has(item.key)) {
      const viewer = modelViewerFor(item);
      viewer.style.cssText = 'position:fixed;left:-10000px;top:0;width:320px;height:180px';
      document.body.appendChild(viewer);
      viewer.addEventListener('load', () => { viewer.style.cssText = ''; }, { once: true });
    }
  }
  // The same for the viewer beside a slide, once this slide has settled. Not on
  // phones, where a second 3D view costs too much memory.
  clearTimeout(preloadTimer);
  if (layoutMode === 'slide' || matchMedia('(pointer: coarse)').matches) return;
  preloadTimer = setTimeout(() => {
    const ahead = [i + 1, i + 2].map((j) => bindingOf(sequence[j])).find((binding) => binding && !frames.has(binding.model_id));
    if (ahead) frameFor(ahead.model_id);
  }, 2500);
}
let preloadTimer = null;

// ---- split view (the real viewer beside a page) ---------------------------

const SPLIT_KEY = 'academicar-present:split';
let layoutMode = 'split'; // slide | split | model, for pages that carry a viewer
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

// The viewers beside the slides: one per model, kept while moving between
// slides, stacked in the pane with only the current one visible.
const MAX_FRAMES = matchMedia('(pointer: coarse)').matches ? 1 : 3;
const frames = new Map(); // model id -> { model, el, loaded, opening, view }
let activeFrame = null;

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
    if (event.target.closest?.('select, input, textarea, [contenteditable]')) return;
    const onButton = event.target.closest?.('button, a, [role="button"]');
    if (onButton && [' ', 'Enter'].includes(event.key)) return;
    if (handleKey(event.key)) {
      event.preventDefault();
      event.stopPropagation();
    }
  }, true);
}

function frameFor(modelId) {
  let frame = frames.get(modelId);
  if (frame) {
    frames.delete(modelId); // most recently used last
    frames.set(modelId, frame);
    return frame;
  }
  for (const [id, other] of frames) {
    if (frames.size < MAX_FRAMES) break;
    if (other === activeFrame && MAX_FRAMES > 1) continue;
    other.el.remove();
    frames.delete(id);
  }
  const el = document.createElement('iframe');
  frame = { model: modelId, el, loaded: false, opening: null, view: null };
  frames.set(modelId, frame);
  el.setAttribute('allow', 'fullscreen; xr-spatial-tracking');
  el.title = `3D viewer: ${modelsById[modelId].name}`;
  el.addEventListener('load', () => {
    try { forwardKeys(el.contentWindow); } catch { /* not same-origin */ }
    frame.loaded = true;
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

// Brings the viewer to its slide's scene: gliding there when it was already on
// screen, at once when it has just appeared.
async function playView(frame, glide) {
  const { view } = frame;
  const win = frame.el.contentWindow;
  await viewerReady(win);
  if (!win.viewerScenes && !win.viewerMotion) return;
  frame.opening = frame.opening || win.viewerView.getState(); // for "Opening view"
  if (!view || frame.view !== view) return; // moved on meanwhile
  const scene = win.viewerScenes?.list().find((s) => s.id === view.scene_id);
  win.viewerScenes?.markActive(scene ? scene.id : null);
  if (view.replay) await win.viewerMotion.go(frame.opening, { duration: 0 });
  await win.viewerMotion.go(scene ? scene.state : frame.opening, {
    duration: glide || view.replay ? MOVE_MS[deck.speed] : 0,
    motion: view.motion || null,
  });
}

function showViewer(item, binding, replay = false) {
  const frame = frameFor(binding.model_id);
  const wasOn = frame === activeFrame && split.dataset.mode !== 'slide';
  if (frame !== activeFrame) {
    activeFrame?.el.contentWindow?.viewerMotion?.stop();
    activeFrame = frame;
    frames.forEach((other) => other.el.classList.toggle('is-on', other === frame));
  }
  const views = viewsOf(binding);
  const { scene_id: sceneId, motion } = views[Math.min(step, views.length - 1)];
  const key = JSON.stringify([item.key, sceneId, motion || null, Math.min(step, views.length - 1)]);
  if (!replay && frame.view?.key === key) return; // only redrawn: the speaker's view stays
  frame.view = { key, scene_id: sceneId, motion, replay };
  if (frame.loaded) playView(frame, wasOn).catch(() => {});
}

// The viewer bound to a page or a text slide, if any.
function bindingOf(item) {
  if (item?.type === 'page') return beside.get(item.page) || null;
  if (item?.type === 'text' && modelsById[slides[item.slide].model_id]) return slides[item.slide];
  return null;
}

function applyShare() {
  const share = !shareChosen && stacked() ? 0.6 : splitShare;
  split.style.setProperty('--split-3d', `${(share * 100).toFixed(2)}%`);
}

function setLayout(item) {
  const binding = bindingOf(item);
  const mode = binding ? layoutMode : 'slide';
  if (binding && mode !== 'slide') showViewer(item, binding);
  else activeFrame?.el.contentWindow?.viewerMotion?.stop();
  split.dataset.mode = mode;
  viewsEl.classList.toggle('is-on', Boolean(binding));
  for (const button of viewsEl.querySelectorAll('button')) {
    button.setAttribute('aria-pressed', String(button.dataset.mode === mode));
  }
  applyShare();
  fitSlide();
}

function setMode(mode) {
  if (!bindingOf(sequence[index])) return false;
  layoutMode = mode;
  rememberSplit();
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
document.getElementById('present-btn').addEventListener('click', () => {
  if (document.fullscreenElement) document.exitFullscreen();
  else shell.requestFullscreen?.().catch(() => {});
});

function handleKey(key) {
  if (['ArrowRight', 'ArrowDown', 'PageDown', ' ', 'Enter', 'n', 'N'].includes(key)) next();
  else if (['ArrowLeft', 'ArrowUp', 'PageUp', 'Backspace', 'p', 'P'].includes(key)) prev();
  else if (key === 'Home') show(0, 0);
  else if (key === 'End') show(sequence.length - 1);
  else if (key === 'f' || key === 'F') document.getElementById('present-btn').click();
  else if (key === 'b' || key === 'B' || key === '.') blackEl.classList.toggle('is-on');
  else if (['1', '2', '3'].includes(key)) return setMode(['slide', 'split', 'model'][Number(key) - 1]);
  else return false;
  return true;
}

window.addEventListener('keydown', (event) => {
  if (event.target.closest?.('select, input, textarea')) return;
  if (event.target === divider && event.key.startsWith('Arrow')) return;
  if (handleKey(event.key)) {
    // Capture phase: keep model-viewer from also turning the model on arrow keys.
    event.preventDefault();
    event.stopPropagation();
  }
}, true);

let navTimer = null;
shell.addEventListener('pointermove', () => {
  shell.classList.add('show-nav');
  clearTimeout(navTimer);
  navTimer = setTimeout(() => shell.classList.remove('show-nav'), 2000);
});
document.addEventListener('fullscreenchange', () => {
  document.getElementById('present-btn').textContent = document.fullscreenElement ? 'Exit full screen' : 'Start presenting';
  requestAnimationFrame(() => { fitSlide(); show(index); });
});
let resizeTimer = null;
window.addEventListener('resize', () => {
  fitSlide();
  clearTimeout(resizeTimer);
  resizeTimer = setTimeout(() => { if (sequence[index] && sequence[index].type !== 'model') show(index); }, 150);
});

// ---- slide editing ----------------------------------------------------

const editBtn = document.getElementById('edit-btn');
const editPanel = document.getElementById('edit-panel');
const list = document.getElementById('slide-list');
const savedMsg = document.getElementById('saved-msg');

editBtn?.addEventListener('click', () => {
  const open = editPanel.hidden;
  editPanel.hidden = !open;
  editBtn.setAttribute('aria-pressed', String(open));
  requestAnimationFrame(() => { fitSlide(); show(index); });
});

async function thumbFor(pageNumber) {
  if (thumbs.has(pageNumber)) return thumbs.get(pageNumber);
  const canvas = document.createElement('canvas');
  await renderPage(pageNumber, canvas, 64);
  const url = canvas.toDataURL('image/png');
  thumbs.set(pageNumber, url);
  return url;
}

const besideEl = document.getElementById('beside');
const besideModel = document.getElementById('beside-model');
const besideScene = document.getElementById('beside-scene');

const textEdit = document.getElementById('text-edit');
const textTitle = document.getElementById('text-title');
const textBody = document.getElementById('text-body');
const textFromScene = document.getElementById('text-from-scene');

const boundScene = (binding) => modelsById[binding?.model_id]?.scenes.find((sc) => sc.id === binding.scene_id);

function updateBeside() {
  const item = sequence[index];
  const binding = bindingOf(item);
  textEdit.hidden = item?.type !== 'text';
  if (!textEdit.hidden) {
    const slide = slides[item.slide];
    if (textTitle.value !== slide.title) textTitle.value = slide.title;
    if (textBody.value !== slide.text) textBody.value = slide.text;
    if (textFromScene) textFromScene.hidden = !boundScene(binding);
    textReveal.checked = Boolean(slide.reveal);
  }
  if (!besideEl) return;
  besideEl.hidden = !['page', 'text'].includes(item?.type);
  if (besideEl.hidden) return;
  document.getElementById('beside-title').textContent = item.type === 'page' ? `Beside slide ${item.page}` : 'Beside this text';
  besideModel.value = binding?.model_id || '';
  const scenes = binding ? modelsById[binding.model_id].scenes || [] : [];
  const opening = new Option('Opening view', '');
  besideScene.replaceChildren(opening, ...scenes.map((sc) => new Option(sc.title, String(sc.id))));
  besideScene.value = binding?.scene_id ? String(binding.scene_id) : '';
  besideScene.disabled = !scenes.length;
  updateMoves(binding);
}

function setBeside(binding) {
  const item = sequence[index];
  if (item?.type === 'text') {
    const { motion, steps, ...slide } = slides[item.slide];
    slides[item.slide] = { ...slide, model_id: null, scene_id: null, ...binding };
  }
  else if (item?.type !== 'page') return;
  else if (binding) beside.set(item.page, { page: item.page, ...binding });
  else beside.delete(item.page);
  if (binding && layoutMode === 'slide') layoutMode = 'split';
  save();
  show(index);
}

besideModel?.addEventListener('change', () => {
  setBeside(besideModel.value ? { model_id: besideModel.value, scene_id: null } : null);
});
besideScene?.addEventListener('change', () => {
  const binding = bindingOf(sequence[index]);
  if (!binding) return;
  binding.scene_id = besideScene.value ? Number(besideScene.value) : null;
  save();
  goToStep(0);
});

// ---- motion and click steps of the viewer beside a slide ---

const besideMotion = document.getElementById('beside-motion');
const stepList = document.getElementById('beside-steps');
const addStep = document.getElementById('add-step-btn');
const MAX_STEPS = 12;

const motionOptions = (model) => [
  new Option('No movement', ''), new Option('Slow turn', 'turn'), new Option('Move closer', 'closer'),
  new Option('Section sweep', 'sweep'), ...(model.parts > 1 ? [new Option('Separate the parts', 'explode')] : []),
];

function updateMoves(binding) {
  document.getElementById('beside-moves').hidden = !binding;
  if (!binding) return;
  const model = modelsById[binding.model_id];
  besideMotion.replaceChildren(...motionOptions(model));
  besideMotion.value = binding.motion || '';
  addStep.disabled = (binding.steps || []).length >= MAX_STEPS;
  stepList.replaceChildren(...(binding.steps || []).map((entry, n) => {
    const li = document.createElement('li');
    const go = document.createElement('button');
    go.type = 'button';
    go.className = 'p-step';
    go.textContent = String(n + 1);
    go.title = 'Show this click';
    go.setAttribute('aria-label', `Show click ${n + 1}`);
    go.addEventListener('click', () => goToStep(n + 1));
    const scene = document.createElement('select');
    scene.setAttribute('aria-label', `Scene on click ${n + 1}`);
    scene.append(new Option('Opening view', ''), ...model.scenes.map((sc) => new Option(sc.title, String(sc.id))));
    scene.value = entry.scene_id ? String(entry.scene_id) : '';
    scene.addEventListener('change', () => { entry.scene_id = scene.value ? Number(scene.value) : null; save(); goToStep(n + 1); });
    const motion = document.createElement('select');
    motion.setAttribute('aria-label', `Movement on click ${n + 1}`);
    motion.append(...motionOptions(model));
    motion.value = entry.motion || '';
    motion.addEventListener('change', () => { entry.motion = motion.value || null; save(); goToStep(n + 1); });
    const remove = document.createElement('button');
    remove.type = 'button';
    remove.className = 'p-remove';
    remove.textContent = '✕';
    remove.setAttribute('aria-label', `Remove click ${n + 1}`);
    remove.addEventListener('click', () => {
      binding.steps.splice(n, 1);
      save();
      updateBeside();
      goToStep(Math.min(step, n));
    });
    li.append(go, scene, motion, remove);
    return li;
  }));
  markStep();
}

function markStep() {
  stepList?.querySelectorAll('.p-step').forEach((button, n) => button.setAttribute('aria-current', String(n + 1 === step)));
}

besideMotion?.addEventListener('change', () => {
  const binding = bindingOf(sequence[index]);
  if (!binding) return;
  if (besideMotion.value) binding.motion = besideMotion.value;
  else delete binding.motion;
  save();
  goToStep(0);
});
addStep?.addEventListener('click', () => {
  const binding = bindingOf(sequence[index]);
  if (!binding) return;
  // The next saved scene is the likely one: a talk usually walks through them in order.
  const views = viewsOf(binding);
  const ids = modelsById[binding.model_id].scenes.map((sc) => sc.id);
  const following = ids[ids.indexOf(views[views.length - 1].scene_id) + 1];
  binding.steps = [...(binding.steps || []), { scene_id: following ?? null, motion: null }];
  save();
  updateBeside();
  goToStep(binding.steps.length);
});
document.getElementById('replay-btn')?.addEventListener('click', () => {
  const item = sequence[index];
  const binding = bindingOf(item);
  if (!binding) return;
  if (layoutMode === 'slide') setMode('split');
  showViewer(item, binding, true);
});

const textReveal = document.getElementById('text-reveal');
textReveal?.addEventListener('change', () => {
  const slide = slides[sequence[index]?.slide];
  if (!slide) return;
  if (textReveal.checked) slide.reveal = true;
  else delete slide.reveal;
  save();
  goToStep(0);
});

for (const name of ['transition', 'speed']) {
  const select = document.getElementById(`deck-${name}`);
  if (!select) continue;
  select.value = deck[name];
  select.addEventListener('change', () => { deck[name] = select.value; save(); });
}

function editText() {
  const item = sequence[index];
  if (item?.type !== 'text') return;
  Object.assign(slides[item.slide], { title: textTitle.value, text: textBody.value });
  renderText(slides[item.slide], slideEl);
  const label = list.querySelector('.is-current .p-name');
  if (label) label.textContent = textTitle.value.trim() || 'Text slide';
  saveSoon();
}
textTitle?.addEventListener('input', editText);
textBody?.addEventListener('input', editText);
textFromScene?.addEventListener('click', () => {
  const scene = boundScene(bindingOf(sequence[index]));
  if (!scene) return;
  textTitle.value = scene.title;
  textBody.value = scene.description;
  editText();
});

function slidesChanged(at) {
  resetViewers();
  buildSequence();
  save();
  show(at === undefined ? index : sequence.findIndex((s) => s.slide === at));
}

// One step up or down: past a page it joins the next gap (the list is sorted
// by gap, so it keeps its place), past another added slide they swap.
function moveSlide(i, step) {
  const at = sequence[i].slide;
  const neighbour = sequence[i + step];
  if (!neighbour) return;
  if (neighbour.type === 'page') {
    slides[at].after += step;
    slidesChanged(at);
  } else {
    [slides[at], slides[neighbour.slide]] = [slides[neighbour.slide], slides[at]];
    slidesChanged(neighbour.slide);
  }
}

function updateList() {
  if (!list || editPanel.hidden) return;
  updateBeside();
  list.replaceChildren(...sequence.map((item, i) => {
    const li = document.createElement('li');
    li.className = `${item.type === 'model' ? 'is-model' : ''} ${i === index ? 'is-current' : ''}`;
    const thumb = document.createElement('span');
    thumb.className = 'p-thumb';
    const name = document.createElement('span');
    name.className = 'p-name';
    li.append(thumb, name);
    const bound = bindingOf(item);
    if (bound) {
      const tag = document.createElement('span');
      tag.className = 'p-tag';
      tag.textContent = '+ 3D';
      tag.title = `${modelsById[bound.model_id].name} beside this slide`;
      li.append(tag);
    }
    if (item.type === 'page') {
      name.textContent = `Slide ${item.page}`;
      thumbFor(item.page).then((url) => {
        const img = new Image();
        img.alt = '';
        img.src = url;
        thumb.replaceChildren(img);
      });
    } else if (item.type === 'text') {
      thumb.textContent = 'Text';
      name.textContent = slides[item.slide].title.trim() || 'Text slide';
    } else {
      thumb.textContent = '3D';
      name.textContent = item.model.name;
    }
    if (item.type !== 'page') {
      for (const [step, arrow, label] of [[-1, '↑', 'up'], [1, '↓', 'down']]) {
        const move = document.createElement('button');
        move.type = 'button';
        move.className = 'p-move';
        move.textContent = arrow;
        move.setAttribute('aria-label', `Move ${name.textContent} ${label}`);
        move.disabled = !sequence[i + step];
        move.addEventListener('click', (event) => { event.stopPropagation(); moveSlide(i, step); });
        li.append(move);
      }
      const remove = document.createElement('button');
      remove.type = 'button';
      remove.className = 'p-remove';
      remove.setAttribute('aria-label', `Remove the slide ${name.textContent}`);
      remove.textContent = '✕';
      remove.addEventListener('click', (event) => {
        event.stopPropagation();
        slides.splice(item.slide, 1);
        slidesChanged();
      });
      li.append(remove);
    }
    li.addEventListener('click', () => show(i, 0));
    // On a phone the whole panel scrolls: leave it where the person is editing.
    if (i === index && !stacked()) requestAnimationFrame(() => li.scrollIntoView({ block: 'nearest' }));
    return li;
  }));
}

function addSlide(entry) {
  const current = sequence[index];
  // After the current page; after an added slide, in the same gap.
  const after = current ? (current.type === 'page' ? current.page : slides[current.slide].after) : 0;
  const insertAt = current && current.type !== 'page'
    ? current.slide + 1 : slides.filter((s) => s.after < after).length;
  slides.splice(insertAt, 0, { after, ...entry });
  slidesChanged(insertAt);
}

document.getElementById('add-btn')?.addEventListener('click', () => {
  addSlide({ model_id: document.getElementById('add-model').value });
});
document.getElementById('add-text-btn')?.addEventListener('click', () => {
  addSlide({ title: '', text: '', model_id: null, scene_id: null });
  textTitle.focus();
});

let saveTimer = null;
let saving = Promise.resolve();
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

// Everything typed so far is on the server.
const savesDone = () => (saveTimer ? save() : saving);

async function sendSlides() {
  const body = JSON.stringify({ page_count: pageCount, slides: entries() });
  savedMsg.textContent = 'Saving…';
  try {
    const response = await fetch(data.save_url, {
      method: 'POST',
      // Typed text still saves when the page closes (browsers cap this at 64 KB).
      keepalive: body.length < 20000,
      credentials: 'same-origin',
      headers: { 'Content-Type': 'application/json', 'X-CSRFToken': data.csrf },
      body,
    });
    if (!response.ok) throw new Error(String(response.status));
    savedMsg.textContent = 'Saved. Make the talk available offline again to keep the change.';
  } catch {
    savedMsg.textContent = navigator.onLine ? 'Could not save. Try again.' : 'Offline: this change is kept until you reload.';
  }
}

// ---- offline -------------------------------------------------------------

const offlineBtn = document.getElementById('offline-btn');
const offlineStatus = document.getElementById('offline-status');
const OFFLINE_KEY = `academicar-present:${location.pathname}`;

function setOffline(state, text) {
  offlineStatus.className = `p-offline ${state ? `is-${state}` : ''}`;
  offlineStatus.querySelector('span').textContent = text;
}

function offlineUrls() {
  const urls = [location.href, data.pdfjs, data.pdfjs_worker, data.model_viewer, data.presenter_js, data.fonts, ...data.draco];
  if (data.pdf_url) urls.push(data.pdf_url);
  for (const m of data.models) {
    const inViewer = viewerModels().includes(m);
    if (!inViewer && !slides.some((s) => s.model_id === m.id)) continue;
    urls.push(m.src);
    if (m.poster) urls.push(m.poster);
    if (m.environment && m.environment.startsWith('/')) urls.push(m.environment);
    // The viewer beside a slide: its page (its scripts, styles and fonts are
    // saved while it loads, see saveViewer) and the studio lighting preset.
    if (inViewer) urls.push(new URL(m.viewer_url, location.href).href, data.studio_environment);
  }
  return [...new Set(urls)];
}

function viewerModels() {
  const bound = [...beside.values(), ...slides.filter(isText)].map((b) => b.model_id);
  return [...new Set(bound)].map((id) => modelsById[id]).filter(Boolean);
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
    return whenLoaded(probe.contentWindow);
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
    setOffline('', 'This browser cannot save the talk offline');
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
    try { localStorage.setItem(OFFLINE_KEY, JSON.stringify({ at: Date.now(), mb, slides })); } catch { /* private mode */ }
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
    const viewers = viewerModels();
    const file = await buildTalk({
      data,
      models: data.models.filter((m) => viewers.includes(m) || slides.some((s) => s.model_id === m.id)),
      viewers,
      slides: entries(),
      fetchFile,
      fontFiles,
      openViewer,
      progress: (text) => setOffline('busy', text),
    });
    const link = document.createElement('a');
    link.href = URL.createObjectURL(file);
    link.download = `${data.title.replace(/[\\/:*?"<>|]+/g, ' ').trim().slice(0, 80) || 'Talk'}.html`;
    link.click();
    setTimeout(() => URL.revokeObjectURL(link.href), 60000);
    setOffline('ready', `Talk downloaded · ${(file.size / 1048576).toFixed(0)} MB`);
  } catch (error) {
    console.warn('Talk download failed', error);
    setOffline('', navigator.onLine ? 'The talk could not be downloaded. Try again.' : 'Connect to the internet to download the talk');
  } finally {
    packageBtn.disabled = false;
    offlineBtn.disabled = false;
  }
}
packageBtn?.addEventListener('click', downloadTalk);

async function checkOffline() {
  if (data.package) return;
  let saved = null;
  try { saved = JSON.parse(localStorage.getItem(OFFLINE_KEY) || 'null'); } catch { /* ignore */ }
  if (!saved || !window.caches) return;
  const cache = await caches.open('academicar-present-v1');
  const missing = [];
  for (const url of offlineUrls()) if (!(await cache.match(url, { ignoreVary: true }))) missing.push(url);
  if (missing.length) setOffline('', 'Changed since last offline save');
  else setOffline('ready', `Ready offline · ${saved.mb} MB`);
}

// ---- start ---------------------------------------------------------------

async function start() {
  if (!data.pdf_url) return;
  try {
    const pdfjs = await import(data.pdfjs);
    pdfjs.GlobalWorkerOptions.workerSrc = data.pdfjs_worker;
    const response = await fetch(data.pdf_url, { credentials: 'same-origin' });
    if (!response.ok) throw new Error(String(response.status));
    const bytes = new Uint8Array(await response.arrayBuffer());
    pdf = await pdfjs.getDocument({ data: bytes, isEvalSupported: false }).promise;
    pageCount = pdf.numPages;
    const first = (await pdf.getPage(1)).getViewport({ scale: 1 });
    aspect = first.width / first.height;
    slides = slides.filter((s) => s.after <= pageCount);
    for (const page of [...beside.keys()]) if (page > pageCount) beside.delete(page);
    buildSequence();
    await show(0);
  } catch (error) {
    console.error(error);
    const msg = slidePane.querySelector('#loading-msg');
    if (msg) msg.innerHTML = '<strong>The slides could not be loaded.</strong>' +
      (navigator.onLine ? 'Reload the page to try again.' : 'You are offline and this talk was not saved for offline use.');
  }
  checkOffline();
}

start();
