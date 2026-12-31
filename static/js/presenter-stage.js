// What the speaker uses while presenting (static/js/presenter.js loads this with
// the talk, so it also runs offline and inside a downloaded talk): the laser
// pointer, drawing over the slide or the 3D model, and the speaker window with
// the notes, the next slide and the clock.

const SVG = 'http://www.w3.org/2000/svg';
const MARGIN_KEY = 'academicar-present:notes-size';

export function createStage(p) {
  const { stage } = p;
  const $ = (id) => document.getElementById(id);
  const laserBtn = $('laser-btn');
  const drawBtn = $('draw-btn');
  const nav = $('nav');
  const inks = $('inks');

  // ---- laser pointer ----
  // The dot follows the pointer and takes no clicks: the model under it still turns.
  const dot = document.createElement('div');
  dot.className = 'p-laser';
  dot.hidden = true;
  stage.append(dot);
  let laser = false;
  function moveDot(x, y) {
    if (!laser) return;
    const box = stage.getBoundingClientRect();
    dot.hidden = x < box.left || y < box.top || x > box.right || y > box.bottom;
    dot.style.transform = `translate(${x - box.left}px, ${y - box.top}px)`;
  }
  window.addEventListener('pointermove', (event) => moveDot(event.clientX, event.clientY));

  // ---- drawing ----
  // Strokes are kept per slide until cleared or the page closes: one that starts
  // on the model is drawn on its surface and turns with it; the others belong to
  // the view they were made in (a slide redrawn beside the model has another
  // shape), in thousandths of the stage.
  const paper = document.createElementNS(SVG, 'svg');
  paper.setAttribute('class', 'p-ink');
  paper.setAttribute('viewBox', '0 0 1000 1000');
  paper.setAttribute('preserveAspectRatio', 'none');
  stage.append(paper);
  const drawn = new Map();
  let drawing = false;
  let ink = '#ff3b30';
  let stroke = null;
  const here = () => p.current?._k;
  const strokes = () => { if (!drawn.has(here())) drawn.set(here(), []); return drawn.get(here()); };
  const seen = () => (drawn.get(here()) || []).filter((entry) => entry.model || entry.mode === p.mode);
  const onModels = () => p.viewers.forEach(({ model, motion }) => motion.ink((drawn.get(here()) || []).filter((entry) => entry.model === model)));
  // The spot of the model under the pointer: { p, n } or null.
  function spotOf(event, only = null) {
    for (const viewer of p.viewers) {
      if (only && viewer.model !== only) continue;
      const box = viewer.el.getBoundingClientRect();
      if (event.clientX < box.left || event.clientX > box.right || event.clientY < box.top || event.clientY > box.bottom) continue;
      const spot = viewer.motion.surface(event.clientX - box.left, event.clientY - box.top);
      if (spot) return { spot, model: viewer.model };
    }
    return null;
  }

  function line(entry) {
    const el = document.createElementNS(SVG, 'polyline');
    el.setAttribute('points', entry.points.join(' '));
    el.setAttribute('stroke', entry.ink);
    el.setAttribute('vector-effect', 'non-scaling-stroke');
    return el;
  }
  function drawInk() {
    paper.replaceChildren(...seen().filter((entry) => !entry.model).map(line));
    onModels();
    $('ink-undo').disabled = $('ink-clear').disabled = !seen().length;
  }
  const pointOf = (event) => {
    const box = paper.getBoundingClientRect();
    return `${(((event.clientX - box.left) / box.width) * 1000).toFixed(1)},${(((event.clientY - box.top) / box.height) * 1000).toFixed(1)}`;
  };
  paper.addEventListener('pointerdown', (event) => {
    if (!drawing || (event.pointerType === 'mouse' && event.button !== 0)) return;
    event.preventDefault();
    paper.setPointerCapture(event.pointerId);
    const on = spotOf(event);
    if (on) {
      stroke = { ink, model: on.model, points: [on.spot], id: event.pointerId };
      strokes().push(stroke);
      onModels();
      return;
    }
    stroke = { ink, mode: p.mode, points: [pointOf(event)], id: event.pointerId };
    stroke.points.push(stroke.points[0]); // a tap leaves a dot
    strokes().push(stroke);
    stroke.el = line(stroke);
    paper.append(stroke.el);
  });
  paper.addEventListener('pointermove', (event) => {
    if (stroke?.id !== event.pointerId) return;
    if (stroke.model) { // finding the surface takes a moment on a large model: once per event
      stroke.points.push(spotOf(event, stroke.model)?.spot || null);
      onModels();
      return;
    }
    for (const part of event.getCoalescedEvents?.() || [event]) stroke.points.push(pointOf(part));
    stroke.el.setAttribute('points', stroke.points.join(' '));
  });
  const endStroke = (event) => { if (stroke?.id === event.pointerId) { stroke = null; drawInk(); } };
  paper.addEventListener('pointerup', endStroke);
  paper.addEventListener('pointercancel', endStroke);

  const drop = (gone) => { drawn.set(here(), strokes().filter((entry) => !gone.includes(entry))); drawInk(); };
  const clearInk = () => drop(seen());
  $('ink-undo').addEventListener('click', () => drop(seen().slice(-1)));
  $('ink-clear').addEventListener('click', clearInk);
  inks.addEventListener('click', (event) => {
    const button = event.target.closest('button[data-ink]');
    if (!button) return;
    ink = button.dataset.ink;
    inks.querySelectorAll('[data-ink]').forEach((el) => el.setAttribute('aria-pressed', String(el === button)));
  });

  function setTool(tool) { // one at a time: null | 'laser' | 'draw'
    laser = tool === 'laser';
    drawing = tool === 'draw';
    if (!laser) dot.hidden = true;
    stage.classList.toggle('is-laser', laser);
    paper.classList.toggle('is-drawing', drawing);
    inks.hidden = !drawing;
    nav.classList.toggle('is-drawing', drawing);
    laserBtn.setAttribute('aria-pressed', String(laser));
    drawBtn.setAttribute('aria-pressed', String(drawing));
    if (drawing) drawInk();
    p.placeNav();
  }
  laserBtn.addEventListener('click', () => setTool(laser ? null : 'laser'));
  drawBtn.addEventListener('click', () => setTool(drawing ? null : 'draw'));

  // ---- speaker window ----
  let desk = null; // the window, while it is open
  let began = 0;   // when the clock was started; 0 = not yet
  let paused = 0;  // ms already counted when it was stopped
  const elapsed = () => paused + (began ? Date.now() - began : 0);
  const clock = (ms) => {
    const s = Math.floor(Math.abs(ms) / 1000);
    const two = (n) => String(n).padStart(2, '0');
    return `${s >= 3600 ? `${Math.floor(s / 3600)}:` : ''}${two(Math.floor(s / 60) % 60)}:${two(s % 60)}`;
  };
  const startClock = () => { if (!began) began = Date.now(); tick(); };

  function tick() {
    if (!desk || desk.closed) return;
    const doc = desk.document;
    const total = (p.deck.minutes || 0) * 60000;
    doc.getElementById('elapsed').textContent = clock(elapsed());
    doc.getElementById('toggle').textContent = began ? 'Pause' : 'Start';
    const left = doc.getElementById('left');
    left.textContent = total ? `${elapsed() > total ? '+' : ''}${clock(total - elapsed())}${elapsed() > total ? ' over' : ' left'}` : '';
    left.className = total && elapsed() > total ? 'is-over' : total && elapsed() > total * 0.9 ? 'is-late' : '';
    doc.getElementById('now').textContent = new Date().toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' });
  }
  setInterval(tick, 500);

  const DESK_CSS = `
    body { overflow:hidden; background:#181818; color:#f4f4f4; }
    .d { height:100vh; box-sizing:border-box; padding:16px; display:grid; gap:14px; grid-template:auto minmax(0,3fr) minmax(0,2fr) auto / minmax(0,1fr) minmax(0,1fr); }
    .d-top { grid-column:1/-1; display:flex; flex-wrap:wrap; align-items:center; gap:8px 18px; }
    #elapsed { font-size:34px; font-weight:600; font-variant-numeric:tabular-nums; }
    #left { color:#bdbdbd; font-variant-numeric:tabular-nums; font-size:16px; }
    #left.is-late { color:#ffb347; } #left.is-over { color:#ff7b6b; }
    #now { margin-left:auto; color:#bdbdbd; font-size:18px; font-variant-numeric:tabular-nums; }
    .d button { appearance:none; background:transparent; color:#fff; border:1px solid #555; border-radius:999px; min-height:40px; padding:6px 16px; font:inherit; cursor:pointer; }
    .d button:hover, .d button:focus-visible { border-color:#fff; }
    .d button:disabled { opacity:.4; cursor:default; }
    .d figure { margin:0; min-height:0; display:flex; flex-direction:column; gap:6px; }
    .d figcaption { color:#a8a8a8; font-size:13px; }
    .d-view { flex:1; min-height:0; container-type:size; display:flex; align-items:flex-start; justify-content:flex-start; }
    .d-view .p-thumb { width:min(100cqw, 177.78cqh); border-color:#333; }
    #d-now { grid-area:2/1; } #d-next { grid-area:3/1; }
    .d-notes { grid-area:2/2/4/3; min-height:0; display:flex; flex-direction:column; gap:6px; }
    .d-notes > div { display:flex; align-items:center; gap:8px; }
    .d-notes figcaption { margin-right:auto; }
    .d-notes button { min-height:32px; padding:2px 12px; }
    #notes { flex:1; min-height:0; overflow:auto; white-space:pre-wrap; overflow-wrap:anywhere; line-height:1.5; margin:0; }
    #notes.is-empty { color:#8a8a8a; }
    .d-notes > #d-room { display:block; flex:none; max-height:45%; overflow:auto; border-top:1px solid #3a3a3a; padding-top:10px; }
    .d-notes > #d-room[hidden] { display:none; }
    #d-room ul { list-style:none; margin:8px 0 0; padding:0; display:grid; gap:8px; }
    #d-room li { display:flex; align-items:flex-start; gap:8px; }
    #d-room li span { flex:1; overflow-wrap:anywhere; line-height:1.4; font-size:17px; }
    .d-bottom { grid-column:1/-1; display:flex; flex-wrap:wrap; align-items:center; gap:10px 12px; }
    .d-bottom .is-next { background:#fff; color:#202020; min-width:160px; }
    #tip { color:#a8a8a8; font-size:13px; }
    @media (max-width:640px), (orientation:portrait) {
      body { overflow:auto; }
      .d { height:auto; min-height:100vh; display:flex; flex-direction:column; }
      .d-view { flex:none; container-type:inline-size; } .d-view .p-thumb { width:100cqw; }
      #d-next .d-view { max-width:50%; } #notes { min-height:30vh; }
    }`;

  function openDesk() {
    if (desk && !desk.closed) { desk.focus(); return; }
    // An empty window of this page, filled from here: it needs no address, so it
    // opens without internet and from a downloaded talk too.
    desk = window.open('', 'academicar-speaker', 'popup,width=1100,height=720');
    if (!desk) {
      p.notify('Your browser blocked the speaker window. Allow pop-ups for this page and try again.');
      return;
    }
    const doc = desk.document;
    doc.title = 'Speaker view';
    doc.documentElement.lang = 'en';
    doc.head.querySelectorAll('style, link').forEach((el) => el.remove());
    document.querySelectorAll('head style, head link[rel="stylesheet"]').forEach((el) => doc.head.append(doc.importNode(el, true)));
    const css = doc.createElement('style');
    css.textContent = DESK_CSS;
    doc.head.append(css);
    doc.body.innerHTML = `<div class="d">
      <div class="d-top"><span id="elapsed"></span><span id="left"></span>
        <button id="toggle">Start</button><button id="reset">Reset</button><span id="now"></span></div>
      <figure id="d-now"><figcaption id="d-count"></figcaption><div class="d-view"><div class="p-thumb"></div></div></figure>
      <figure id="d-next"><figcaption>Next</figcaption><div class="d-view"><div class="p-thumb"></div></div></figure>
      <div class="d-notes"><div><figcaption>Notes</figcaption><button id="smaller" aria-label="Smaller notes">A−</button><button id="larger" aria-label="Larger notes">A+</button></div><p id="notes"></p><div id="d-room" hidden><figcaption></figcaption><ul></ul></div></div>
      <div class="d-bottom"><button id="d-prev">Previous</button><button id="d-go" class="is-next">Next</button><button id="d-black">Black screen</button><span id="tip"></span></div>
    </div>`;
    const on = (id, fn) => doc.getElementById(id).addEventListener('click', fn);
    on('toggle', () => { if (began) { paused = elapsed(); began = 0; } else began = Date.now(); tick(); });
    on('reset', () => { paused = 0; if (began) began = Date.now(); tick(); });
    on('d-prev', () => p.prev());
    on('d-go', () => { startClock(); p.next(); });
    on('d-black', () => p.black());
    let size = 20;
    try { size = Number(localStorage.getItem(MARGIN_KEY)) || size; } catch { /* private mode */ }
    const resize = (by) => {
      size = Math.min(44, Math.max(14, size + by));
      doc.getElementById('notes').style.fontSize = `${size}px`;
      try { localStorage.setItem(MARGIN_KEY, String(size)); } catch { /* private mode */ }
    };
    on('smaller', () => resize(-2));
    on('larger', () => resize(2));
    resize(0);
    p.forwardKeys(desk);
    let timer = null;
    desk.addEventListener('resize', () => { clearTimeout(timer); timer = setTimeout(drawDesk, 150); });
    drawDesk();
  }

  let deskToken = 0;
  async function thumb(box, slide, token) {
    const doc = desk.document;
    if (!slide) { box.replaceChildren(); box.style.visibility = 'hidden'; return; }
    box.style.visibility = '';
    const parts = [];
    if (slide.layout === 'page') {
      const canvas = doc.createElement('canvas');
      await p.renderPage(slide.page, canvas, 900).catch(() => {});
      if (token !== deskToken) return;
      parts.push(canvas, p.pageOver(slide, canvas, true));
      if (p.has3D(slide)) {
        const tag = doc.createElement('span');
        tag.className = 'p-tag';
        tag.textContent = '3D';
        parts.push(tag);
      }
      box.replaceChildren(...parts);
      return;
    }
    const el = doc.createElement('div');
    box.replaceChildren(el);
    p.drawMade(slide, el, { thumb: true });
  }

  function drawDesk() {
    if (!desk || desk.closed) return;
    const doc = desk.document;
    deskToken += 1;
    const slide = p.current;
    const clicks = p.stepCount(slide);
    doc.getElementById('d-count').textContent = slide
      ? `Slide ${p.index + 1} of ${p.sequence.length}${clicks > 1 ? ` · click ${p.step + 1} of ${clicks}` : ''}` : 'No slides';
    thumb(doc.querySelector('#d-now .p-thumb'), slide, deskToken);
    thumb(doc.querySelector('#d-next .p-thumb'), p.sequence[p.index + 1], deskToken);
    const notes = doc.getElementById('notes');
    const text = slide?.notes?.trim();
    if (notes.textContent !== text) { notes.textContent = text || 'No notes for this slide.'; notes.scrollTop = 0; }
    notes.classList.toggle('is-empty', !text);
    drawRoom();
    doc.getElementById('tip').textContent = p.presenting ? '' : 'Move the other window to the projector and press Start presenting there.';
    tick();
  }

  // What the audience sent, for the speaker alone.
  function drawRoom() {
    if (!desk || desk.closed) return;
    const box = desk.document.getElementById('d-room');
    box.hidden = !p.room?.on;
    if (box.hidden) return;
    box.querySelector('figcaption').textContent = p.room.line();
    box.querySelector('ul').replaceChildren(...p.room.askRows(desk.document));
  }

  $('speaker-btn')?.addEventListener('click', openDesk);
  window.addEventListener('pagehide', () => desk?.close());

  return {
    changed() { drawInk(); drawDesk(); },
    roomChanged: drawRoom,
    presenting(on) { if (on) startClock(); else setTool(null); drawDesk(); },
    // The pointer over a 3D viewer: its own window sees it, not this one.
    watch(frame) {
      frame.contentWindow.addEventListener('pointermove', (event) => {
        const box = frame.getBoundingClientRect();
        moveDot(box.left + event.clientX, box.top + event.clientY);
        p.wakeNav(event);
      }, true);
      frame.contentWindow.addEventListener('click', p.wakeNav, true);
    },
    get busy() { return drawing || laser; },
    get clock() { return { elapsed: elapsed(), running: Boolean(began) }; },
    key(key) {
      if (key === 'l' || key === 'L') setTool(laser ? null : 'laser');
      else if (key === 'd' || key === 'D') setTool(drawing ? null : 'draw');
      else if (key === 'c' || key === 'C') clearInk();
      else if ((key === 's' || key === 'S') && $('speaker-btn')) openDesk();
      else return false;
      return true;
    },
  };
}
