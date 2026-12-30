// Elements on a slide (presenter mode's editor): adding them, choosing, dragging
// and resizing them on the slide itself, and the form of the chosen one. The
// layout's own title, text and picture can be dragged the same way; their places
// go to slide.place. Every number is in percent of the slide's own sheet.

const $ = (id) => document.getElementById(id);
const SNAP = 1.2; // percent: how near an edge has to come before it sticks
const MAX_ITEMS = 40;
const PARTS = { title: 'Title', text: 'Text', media: 'Picture or video', qr: 'QR code' };
const FREE = { ...PARTS, model: '3D model' }; // the model has its place in slide.box
const NAMES = { text: 'Text', media: 'Picture or video', rect: 'Box', ellipse: 'Circle', line: 'Line', arrow: 'Arrow' };
const round = (value) => Math.round(value * 100) / 100;
const isLine = (item) => item?.type === 'line' || item?.type === 'arrow';
const clone = (value) => JSON.parse(JSON.stringify(value));

export function createItems(p, change, upload) {
  const pane = $('slide-pane');
  const file = $('item-file');
  let chosen = null; // { key: the slide, item: its number } or { key, part: a name in PARTS }
  let typing = false; // the chosen text is being typed on the slide
  let copied = null;
  const items = { shown, key, drop: (files, event) => addFiles(files, pointAt(event)) };

  const slide = () => p.current;
  const sheet = () => pane.querySelector('.p-slide:not(.is-leaving) .p-canvas');
  const holds = (s) => Boolean(s) && !['model', 'compare'].includes(s.layout);
  const chosenItem = () => (chosen?.item !== undefined ? slide()?.items?.[chosen.item] : null);

  // ---- measuring ----
  const partNodes = (name) => {
    const root = sheet();
    if (!root) return [];
    if (name === 'model') return [...root.querySelectorAll('.p-model')];
    const own = root.querySelector(`[data-part="${name}"]`);
    if (own) return [own];
    if (name === 'media') return [...root.querySelectorAll('.p-media:not(.p-item)')];
    if (name === 'qr') return [...root.querySelectorAll('.p-qr')];
    return [...root.querySelectorAll(name === 'title' ? '.p-text h2' : '.p-text > :not(h2)')];
  };
  const nodesOf = (what) => (what?.part ? partNodes(what.part)
    : [sheet()?.querySelector(`[data-item="${what?.item}"]`)].filter(Boolean));

  // A picture is as large as what is seen of it, without the room beside it.
  function seen(node) {
    const box = node.getBoundingClientRect();
    const media = node.classList.contains('p-media') && node.querySelector('img, video');
    const [w, h] = media ? [media.naturalWidth || media.videoWidth, media.naturalHeight || media.videoHeight] : [];
    if (!w || !h) return box;
    const by = Math.min(box.width / w, box.height / h);
    return new DOMRect(box.x + (box.width - w * by) / 2, box.y + (box.height - h * by) / 2, w * by, h * by);
  }

  function boxOf(nodes) {
    const rects = nodes.map(seen);
    const all = sheet().getBoundingClientRect();
    const left = Math.min(...rects.map((r) => r.left));
    const top = Math.min(...rects.map((r) => r.top));
    return {
      x: ((left - all.left) / all.width) * 100, y: ((top - all.top) / all.height) * 100,
      w: ((Math.max(...rects.map((r) => r.right)) - left) / all.width) * 100,
      h: ((Math.max(...rects.map((r) => r.bottom)) - top) / all.height) * 100,
    };
  }
  const pointAt = (event) => {
    const all = sheet()?.getBoundingClientRect();
    return all ? { x: ((event.clientX - all.left) / all.width) * 100, y: ((event.clientY - all.top) / all.height) * 100 } : null;
  };

  // The layout's own parts keep where they stand once one of them is moved.
  function freeze(s) {
    if (s.place) return;
    const place = {};
    for (const name of Object.keys(PARTS)) {
      const nodes = partNodes(name);
      if (!nodes.length) continue;
      const box = boxOf(nodes);
      if (name === 'title' || name === 'text') {
        // As tall as its lines, so that the text keeps its size.
        const mark = name === 'title' && s.layout === 'title' ? 6 : 0; // the accent bar above it
        box.y -= mark;
        box.h += mark + 1.5;
        const fit = parseFloat(nodes[0].closest('.p-text').style.getPropertyValue('--fit')) || 1;
        if (fit < 1) box.s = fit;
        if (s.layout === 'media') { // a caption's dark ground ends with its words
          const words = document.createRange();
          words.setStartBefore(nodes[0]);
          words.setEndAfter(nodes[nodes.length - 1]);
          const all = sheet().getBoundingClientRect();
          const wide = Math.max(...[...words.getClientRects()].filter((r) => r.width < all.width * 0.88).map((r) => (r.width / all.width) * 100), 10);
          Object.assign(box, { x: box.x - 1.5, y: box.y - 1.5, w: Math.min(box.w, wide + 4), h: box.h + 4 });
        }
      }
      place[name] = Object.fromEntries(Object.entries(box).map(([side, value]) => [side, round(value)]));
    }
    // A line written later needs its place too.
    if (!place.text) {
      const above = place.title || { x: 7, y: 6, w: 86, h: 14 };
      const y = Math.min(80, above.y + above.h + 3);
      place.text = { x: above.x, y, w: above.w, h: round(Math.max(15, Math.min(45, 94 - y))) };
    }
    if (!place.title) place.title = { x: place.text.x, y: round(Math.max(2, place.text.y - 17)), w: place.text.w, h: 14 };
    s.place = place;
  }

  // ---- choosing ----
  function hit(target) {
    if (!sheet()?.contains(target)) return null;
    const { _k } = slide();
    const item = target.closest('[data-item]');
    if (item) return { key: _k, item: Number(item.dataset.item) };
    const part = target.closest('[data-part]')?.dataset.part || (target.closest('.p-qr') ? 'qr'
      : target.closest('.p-media:not(.is-3d)') ? 'media' : target.closest('[data-field="title"]') ? 'title'
        : target.closest('.p-text > :not(h2)') ? 'text' : null);
    return part ? { key: _k, part } : null;
  }
  const same = (a, b) => a && b && a.key === b.key && a.item === b.item && a.part === b.part;
  function choose(what) {
    if (typing) stopTyping();
    chosen = what;
    draw();
  }

  // The frame around the chosen element, with its handles.
  function frame() {
    pane.querySelectorAll('.p-select').forEach((el) => el.remove());
    const nodes = p.editing ? nodesOf(chosen) : [];
    if (!nodes.length) return;
    const item = chosenItem();
    const box = document.createElement('div');
    box.className = 'p-select';
    const handle = (name, x, y) => {
      const dot = document.createElement('i');
      dot.dataset.handle = name;
      dot.style.left = `${x}%`;
      dot.style.top = `${y}%`;
      box.append(dot);
    };
    if (isLine(item)) {
      box.classList.add('is-line');
      handle('start', item.x, item.y);
      handle('end', item.x2, item.y2);
    } else {
      p.percent(box, boxOf(nodes));
      if (typing) box.classList.add('is-typing');
      else {
        const picture = ['qr', 'media'].includes(chosen.part || item?.type);
        // A low frame shows fewer handles, so that there is room left to take hold of it.
        const low = nodes[0].getBoundingClientRect().height < 44;
        box.classList.toggle('is-low', low);
        [['nw', 0, 0], ['se', 100, 100]].forEach((h) => handle(...h));
        if (!low) [['ne', 100, 0], ['sw', 0, 100]].forEach((h) => handle(...h));
        if (!picture) [['w', 0, 50], ['e', 100, 50]].forEach((h) => handle(...h));
        if (!picture && !low && item?.type !== 'text') [['n', 50, 0], ['s', 50, 100]].forEach((h) => handle(...h));
      }
    }
    sheet().append(box);
  }

  // ---- dragging ----
  const clamp = (value, low, high) => Math.min(high, Math.max(low, value));

  // Edges and middles of the slide and of everything else on it.
  function edges(but) {
    const lines = { x: [0, 5, 50, 95, 100], y: [0, 5, 50, 95, 100] };
    const others = [
      ...(slide().items || []).map((item, n) => (isLine(item) ? null : { key: slide()._k, item: n })),
      ...Object.keys(FREE).map((part) => ({ key: slide()._k, part })),
    ].filter((what) => what && !same(what, but));
    for (const what of others) {
      const nodes = nodesOf(what);
      if (!nodes.length) continue;
      const box = boxOf(nodes);
      lines.x.push(box.x, box.x + box.w / 2, box.x + box.w);
      lines.y.push(box.y, box.y + box.h / 2, box.y + box.h);
    }
    return lines;
  }
  // How far to go so that one of `values` meets a line, and that line.
  function stick(values, lines) {
    let best = null;
    for (const value of values) for (const line of lines) if (Math.abs(line - value) <= SNAP && (!best || Math.abs(line - value) < Math.abs(best.by))) best = { by: line - value, line };
    return best || { by: 0 };
  }
  function guides(x, y) {
    pane.querySelectorAll('.p-guide').forEach((el) => el.remove());
    for (const [side, line] of [['left', x], ['top', y]]) {
      if (line === undefined) continue;
      const el = document.createElement('div');
      el.className = `p-guide is-${side}`;
      el.style[side] = `${line}%`;
      sheet()?.append(el);
    }
  }

  // The chosen element with `now` as its box, on the slide only: change() keeps it.
  function preview(now) {
    const [node] = nodesOf(chosen);
    if (!node) return;
    if (chosen.part === 'model') p.placeModel(now);
    if (now.x2 !== undefined) {
      node.querySelectorAll('.p-stroke, .p-grab').forEach((line) => {
        for (const [name, value] of [['x1', now.x], ['y1', now.y], ['x2', now.x2], ['y2', now.y2]]) line.setAttribute(name, `${value}%`);
      });
    } else {
      p.percent(node, now);
      if (now.size) node.style.setProperty('--size', now.size);
      if (chosen.part) { if (now.s) node.dataset.scale = now.s; p.fitText(sheet()); }
    }
  }

  function moved(from, dx, dy, event, lines) {
    if (from.x2 !== undefined) return { box: { ...from, x: from.x + dx, y: from.y + dy, x2: from.x2 + dx, y2: from.y2 + dy } };
    if (event.shiftKey) { if (Math.abs(dx) > Math.abs(dy)) dy = 0; else dx = 0; }
    const inside = chosen.part === 'model'; // the model cannot leave its slide
    const x = clamp(from.x + dx, inside ? 0 : 4 - from.w, inside ? 100 - from.w : 96);
    const y = clamp(from.y + dy, inside ? 0 : 4 - from.h, inside ? 100 - from.h : 96);
    const free = event.altKey;
    const sx = free ? { by: 0 } : stick([x, x + from.w / 2, x + from.w], lines.x);
    const sy = free ? { by: 0 } : stick([y, y + from.h / 2, y + from.h], lines.y);
    return { box: { ...from, x: x + sx.by, y: y + sy.by }, gx: sx.line, gy: sy.line };
  }

  function sized(from, handle, dx, dy, event, lines) {
    if (from.x2 !== undefined) {
      const [ex, ey] = handle === 'start' ? ['x', 'y'] : ['x2', 'y2'];
      const box = { ...from, [ex]: from[ex] + dx, [ey]: from[ey] + dy };
      if (!event.altKey) { // level or upright when nearly so
        const [ox, oy] = handle === 'start' ? ['x2', 'y2'] : ['x', 'y'];
        if (Math.abs(box[ex] - box[ox]) < SNAP) box[ex] = box[ox];
        if (Math.abs(box[ey] - box[oy]) < SNAP) box[ey] = box[oy];
      }
      return { box };
    }
    const item = chosenItem();
    const west = handle.includes('w');
    const north = handle.includes('n');
    const corner = handle.length === 2;
    const shape = chosen.part === 'model' || (item && ['rect', 'ellipse'].includes(item.type));
    if (corner && (!shape || event.shiftKey)) {
      // One scale for both sides; text grows with its frame.
      const by = Math.max(0.1, 2 / from.w, 1 + (Math.abs(dx / from.w) > Math.abs(dy / from.h) ? (west ? -dx : dx) / from.w : (north ? -dy : dy) / from.h));
      const box = { ...from, w: from.w * by, h: from.h * by };
      box.x = west ? from.x + from.w - box.w : from.x;
      box.y = north ? from.y + from.h - box.h : from.y;
      if (from.size) box.size = clamp(from.size * by, 1, 40);
      if (chosen.part === 'title' || chosen.part === 'text') box.s = clamp((from.s || 1) * by, 0.3, 3);
      return { box };
    }
    const box = { ...from };
    let gx;
    let gy;
    const pull = (value, along) => {
      const s = event.altKey ? { by: 0 } : stick([value], along === 'x' ? lines.x : lines.y);
      if (along === 'x') gx = s.line; else gy = s.line;
      return value + s.by;
    };
    if (west) { box.x = Math.min(pull(from.x + dx, 'x'), from.x + from.w - 2); box.w = from.x + from.w - box.x; }
    if (handle.includes('e')) box.w = Math.max(2, pull(from.x + from.w + dx, 'x') - from.x);
    if (north) { box.y = Math.min(pull(from.y + dy, 'y'), from.y + from.h - 2); box.h = from.y + from.h - box.y; }
    if (handle.includes('s')) box.h = Math.max(2, pull(from.y + from.h + dy, 'y') - from.y);
    return { box, gx, gy };
  }

  // Keeps a box on the chosen element of slide `s`.
  function keep(s, box) {
    const fields = Object.fromEntries(Object.entries(box).map(([side, value]) => [side, typeof value === 'number' ? round(value) : value]));
    if (chosen.part === 'model') { s.box = within(fields); return; }
    if (chosen.part) { freeze(s); s.place[chosen.part] = fields; return; }
    const item = s.items[chosen.item];
    if (item.type === 'text') delete fields.h; // as tall as its lines
    Object.assign(item, fields);
  }
  const within = ({ x, y, w, h }) => {
    const wide = clamp(w, 10, 100);
    const high = clamp(h, 10, 100);
    return { x: round(clamp(x, 0, 100 - wide)), y: round(clamp(y, 0, 100 - high)), w: round(wide), h: round(high) };
  };
  // Where the chosen element stands now.
  function current() {
    if (chosen.part === 'model') return { ...slide().box };
    const item = chosenItem();
    if (isLine(item)) return { x: item.x, y: item.y, x2: item.x2, y2: item.y2 };
    if (chosen.part) return { ...slide().place[chosen.part] };
    const box = boxOf(nodesOf(chosen));
    return item.type === 'text' ? { x: item.x, y: item.y, w: item.w, h: box.h, size: item.size } : { x: item.x, y: item.y, w: item.w, h: item.h };
  }

  let drag = null;
  let justDragged = false;
  pane.addEventListener('pointerdown', (event) => {
    justDragged = false;
    if (!p.editing || event.button || drag || !holds(slide())) return;
    if (typing && event.target.closest('[contenteditable]')) return;
    let { target } = event;
    if (typing) { stopTyping(); target = document.elementFromPoint(event.clientX, event.clientY) || target; }
    const handle = target.dataset?.handle;
    const what = handle ? chosen : hit(target);
    if (!what) { if (chosen) choose(null); return; }
    const was = same(what, chosen);
    if (!was) choose(what);
    // The arrow keys now move what was chosen, not the cursor of a form.
    if (!['title', 'text'].includes(what.part) || handle) document.activeElement?.blur?.();
    drag = { id: event.pointerId, handle, x: event.clientX, y: event.clientY, was, from: null };
    if (event.pointerType !== 'mouse') target.releasePointerCapture?.(event.pointerId);
    $('split').classList.add('is-holding'); // the viewer must not take the pointer over
    event.preventDefault();
  });
  $('split').addEventListener('pointerdown', (event) => { if (p.editing && chosen && !pane.contains(event.target)) choose(null); });
  window.addEventListener('pointermove', (event) => {
    if (!drag || event.pointerId !== drag.id) return;
    const dx = event.clientX - drag.x;
    const dy = event.clientY - drag.y;
    if (!drag.from) {
      if (Math.hypot(dx, dy) < 4) return;
      if (chosen.part && chosen.part !== 'model' && !slide().place) { freeze(slide()); p.redraw(); }
      if (!nodesOf(chosen).length) { drag = null; $('split').classList.remove('is-holding'); return; }
      drag.from = current();
      drag.lines = edges(chosen);
      pane.classList.add('is-dragging');
    }
    const all = sheet().getBoundingClientRect();
    const x = (dx / all.width) * 100;
    const y = (dy / all.height) * 100;
    const next = drag.handle ? sized(drag.from, drag.handle, x, y, event, drag.lines) : moved(drag.from, x, y, event, drag.lines);
    if (chosen.part === 'model') next.box = within(next.box);
    drag.box = next.box;
    preview(next.box);
    frameAt(next.box);
    guides(next.gx, next.gy);
  });
  function frameAt(box) {
    const el = pane.querySelector('.p-select');
    if (!el) return;
    if (box.x2 === undefined) { p.percent(el, boxOf(nodesOf(chosen))); return; }
    const [start, end] = el.children;
    Object.assign(start.style, { left: `${box.x}%`, top: `${box.y}%` });
    Object.assign(end.style, { left: `${box.x2}%`, top: `${box.y2}%` });
  }
  function release(event) {
    if (!drag || event.pointerId !== drag.id) return;
    const { box, was, handle } = drag;
    drag = null;
    pane.classList.remove('is-dragging');
    $('split').classList.remove('is-holding');
    guides();
    if (box) {
      justDragged = true;
      change((s) => keep(s, box));
    } else if (was && !handle && chosenItem()?.type === 'text' && event.type === 'pointerup') type();
  }
  window.addEventListener('pointerup', release);
  window.addEventListener('pointercancel', release);

  // A click leads to the field behind a part; a drag does not.
  pane.addEventListener('click', (event) => {
    if (!p.editing || event.target.dataset?.handle) return;
    const part = !justDragged && hit(event.target)?.part;
    if (part === 'title' || part === 'text') $(`slide-${part}`).focus();
    else if (part === 'media' && !slide().media) $('media-file').click();
  });
  pane.addEventListener('dblclick', (event) => {
    if (!p.editing) return;
    const what = hit(event.target);
    if (what?.part === 'media' && slide().media) $('media-file').click();
  });

  // ---- typing on the slide ----
  function type() {
    const [node] = nodesOf(chosen);
    const item = chosenItem();
    if (!node || item?.type !== 'text') return;
    typing = true;
    if (!item.text) node.textContent = '';
    node.classList.remove('is-empty');
    try { node.contentEditable = 'plaintext-only'; } catch { node.contentEditable = 'true'; }
    node.addEventListener('input', () => {
      item.text = node.innerText.replace(/\n$/, '').slice(0, 1000);
      $('item-text').value = item.text;
      p.saveSoon();
      frameAt(item);
    });
    node.addEventListener('blur', () => { if (typing && node.isConnected) stopTyping(); });
    node.addEventListener('keydown', (event) => {
      event.stopPropagation();
      if (event.key === 'Escape') { event.preventDefault(); stopTyping(); }
    });
    frame();
    node.focus();
    const range = document.createRange();
    range.selectNodeContents(node);
    range.collapse(false);
    getSelection().removeAllRanges();
    getSelection().addRange(range);
  }
  function stopTyping() {
    const at = chosen;
    typing = false;
    const owner = p.slides.find((s) => s._k === at?.key);
    const item = owner?.items?.[at.item];
    if (!item) return;
    if (!item.text.trim()) { // a text without words is not kept
      chosen = null;
      change(() => { drop(owner, at.item); });
    } else change(() => {});
  }

  // ---- adding and removing ----
  function drop(s, n) {
    s.items.splice(n, 1);
    if (!s.items.length) delete s.items;
  }
  function insert(item) {
    if (!holds(slide())) return false;
    if ((slide().items || []).length >= MAX_ITEMS) { p.notify('A slide holds up to 40 elements.'); return false; }
    if (typing) stopTyping();
    change((s) => {
      s.items = [...(s.items || []), item];
      chosen = { key: s._k, item: s.items.length - 1 };
    });
    return true;
  }
  const fresh = {
    text: () => ({ type: 'text', x: 20, y: 42, w: 60, text: '', size: 6, color: 'ink' }),
    rect: () => ({ type: 'rect', x: 30, y: 35, w: 40, h: 30, color: 'accent', weight: 2 }),
    ellipse: () => {
      const all = sheet().getBoundingClientRect(); // a true circle to start with
      const w = (all.height / all.width) * 36;
      return { type: 'ellipse', x: round(50 - w / 2), y: 32, w: round(w), h: 36, color: 'accent', weight: 2 };
    },
    line: () => ({ type: 'line', x: 30, y: 50, x2: 70, y2: 50, color: 'accent', weight: 2 }),
    arrow: () => ({ type: 'arrow', x: 30, y: 60, x2: 60, y2: 42, color: 'accent', weight: 2 }),
  };
  $('form-add').addEventListener('click', (event) => {
    const kind = event.target.closest('button[data-add]')?.dataset.add;
    if (!kind || !sheet()) return;
    if (kind === 'media') { file.click(); return; }
    const item = fresh[kind]();
    // A second one of its kind does not hide the first.
    const twins = (slide().items || []).filter((other) => other.type === kind).length % 6;
    for (const side of ['x', 'y', 'x2', 'y2']) if (item[side] !== undefined) item[side] = round(item[side] + twins * 3);
    if (insert(item) && kind === 'text') { typing = true; type(); } // a PDF page is drawn a moment later: shown() goes on
  });

  // Width by height of a picture or a video.
  const ratioOf = (media) => new Promise((resolve) => {
    const url = URL.createObjectURL(media);
    const film = /^video\//.test(media.type);
    const el = document.createElement(film ? 'video' : 'img');
    const done = (ratio) => { URL.revokeObjectURL(url); resolve(ratio || 4 / 3); };
    el.addEventListener(film ? 'loadedmetadata' : 'load', () => done(film ? el.videoWidth / el.videoHeight : el.naturalWidth / el.naturalHeight), { once: true });
    el.addEventListener('error', () => done(0), { once: true });
    setTimeout(() => done(0), 8000);
    el.src = url;
  });
  const status = (text, error = false) => { $('item-status').textContent = text; $('item-status').classList.toggle('is-error', error); };

  async function addFiles(files, at = null) {
    const started = slide()?._k;
    let shift = 0;
    for (const media of files) {
      const [name, ratio] = await Promise.all([upload(media, status), ratioOf(media)]);
      if (!name) return;
      const all = sheet()?.getBoundingClientRect();
      if (slide()?._k !== started || !all) { p.notify('The file was not added: another slide was opened. Add it again on this slide.'); return; }
      let w = 42;
      let h = (w * (all.width / all.height)) / ratio;
      if (h > 66) { w *= 66 / h; h = 66; }
      const middle = at || { x: 50, y: 50 };
      if (!insert({ type: 'media', media: name, x: round(clamp(middle.x - w / 2, 0, 100 - w) + shift), y: round(clamp(middle.y - h / 2, 0, 100 - h) + shift), w: round(w), h: round(h) })) return;
      shift += 4;
    }
  }
  file.addEventListener('change', () => { const files = [...file.files]; file.value = ''; if (files.length) addFiles(files); });

  const remove = () => {
    if (!chosenItem()) return;
    const n = chosen.item;
    chosen = null;
    change((s) => drop(s, n));
  };
  const duplicate = (source = chosenItem(), by = 3) => {
    if (!source) return;
    const copy = clone(source);
    for (const side of ['x', 'y', 'x2', 'y2']) if (copy[side] !== undefined) copy[side] = round(copy[side] + by);
    insert(copy);
  };
  const raise = (by) => change((s) => {
    const to = chosen.item + by;
    if (!s.items[to]) return;
    const [item] = s.items.splice(chosen.item, 1);
    s.items.splice(to, 0, item);
    chosen.item = to;
  });

  // ---- keys ----
  const writing = (event) => event.target.closest?.('input, textarea, select, [contenteditable], dialog');
  function key(event) {
    if (!chosen || typing || !holds(slide())) return false;
    const way = { ArrowLeft: [-1, 0], ArrowRight: [1, 0], ArrowUp: [0, -1], ArrowDown: [0, 1] }[event.key];
    if (way) {
      const by = event.shiftKey ? 2.5 : 0.5;
      change((s) => {
        if (chosen.part && chosen.part !== 'model') freeze(s);
        const box = current();
        for (const [side, n] of [['x', 0], ['y', 1], ['x2', 0], ['y2', 1]]) if (box[side] !== undefined) box[side] = clamp(box[side] + way[n] * by, -95, 98);
        keep(s, box);
      }, { field: `nudge${chosen.part || chosen.item}` });
    } else if (event.key === 'Delete' || event.key === 'Backspace') remove();
    else if (event.key === 'Escape') choose(null);
    else if (event.key === 'Enter' && chosenItem()?.type === 'text') type();
    else return false;
    return true;
  }
  window.addEventListener('keydown', (event) => {
    if (!p.editing || writing(event) || !(event.ctrlKey || event.metaKey) || event.key.toLowerCase() !== 'd' || !chosenItem()) return;
    event.preventDefault();
    duplicate();
  });
  for (const name of ['copy', 'cut']) {
    document.addEventListener(name, (event) => {
      const item = p.editing && !writing(event) && !typing && chosenItem();
      if (!item || !getSelection().isCollapsed) return;
      event.preventDefault();
      event.clipboardData.setData('text/plain', item.text || ' ');
      copied = { item: clone(item), key: slide()._k };
      if (name === 'cut') { copied.key = null; remove(); }
    });
  }
  // A picture copied elsewhere, or an element copied here.
  document.addEventListener('paste', (event) => {
    if (!p.editing || writing(event) || typing || !holds(slide())) return;
    const files = [...event.clipboardData.files].filter((f) => /^(image|video)\//.test(f.type));
    if (!files.length && !copied) return;
    event.preventDefault();
    if (files.length) addFiles(files);
    else duplicate(copied.item, copied.key === slide()._k ? 3 : 0);
  });

  // ---- the form of the chosen element ----
  const edit = (id, event, set, field = null) => $(id).addEventListener(event, () => {
    if (!chosen) return;
    change((s) => {
      if (chosen.part) { freeze(s); set(s.place[chosen.part], $(id), true); } else set(s.items[chosen.item], $(id), false);
    }, field ? { field: `${field}${chosen.part || chosen.item}` } : {});
  });
  const choice = (name, none) => (target, el) => { if (el.value === none) delete target[name]; else target[name] = el.value; };
  edit('item-text', 'input', (item, el) => { item.text = el.value; }, 'words');
  edit('item-size', 'input', (item, el, part) => {
    const size = Number(el.value);
    if (!(size > 0)) return;
    if (part) item.s = clamp(size / 100, 0.3, 3); else item.size = clamp(size, 1, 40);
  }, 'size');
  edit('item-align', 'change', choice('align', 'left'));
  edit('item-weight', 'change', (item, el) => { item.weight = Number(el.value); });
  edit('item-bold', 'change', (item, el) => { if (el.checked) item.bold = true; else delete item.bold; });
  edit('item-loop', 'change', (item, el) => { if (el.checked) item.loop = true; else delete item.loop; });
  for (const name of ['color', 'fill']) {
    $(`item-${name}`).addEventListener('click', (event) => {
      const value = event.target.closest('button')?.dataset.value;
      if (value === undefined || !chosenItem()) return;
      change((s) => { if (value) s.items[chosen.item][name] = value; else delete s.items[chosen.item][name]; });
    });
  }
  $('item-front').addEventListener('click', () => raise(1));
  $('item-back').addEventListener('click', () => raise(-1));
  $('item-copy').addEventListener('click', () => duplicate());
  $('item-remove').addEventListener('click', remove);
  $('place-reset').addEventListener('click', () => { chosen = null; change((s) => { delete s.place; }); });

  function form() {
    const s = slide();
    $('form-add').hidden = !holds(s);
    const item = chosenItem();
    const part = chosen?.part;
    $('place-row').hidden = !s?.place;
    $('form-item').hidden = !item && !part;
    if (!item && !part) return;
    const text = item?.type === 'text';
    const words = text || part === 'title' || part === 'text';
    const line = isLine(item);
    if (part === 'model') { $('form-item').hidden = true; return; } // it has a form of its own
    $('item-heading').textContent = part ? PARTS[part] : NAMES[item.type];
    const on = (id, yes) => { $(id).hidden = !yes; };
    on('item-text-row', text);
    on('item-type-row', words);
    on('item-align-row', text);
    on('item-bold-row', text);
    on('item-color-row', item && item.type !== 'media');
    on('item-fill-row', item && item.type !== 'media' && !line);
    on('item-weight-row', item && !text && item.type !== 'media');
    on('item-loop-row', item?.type === 'media' && p.isVideo(item.media));
    on('item-tools', item);
    if (text && $('item-text').value !== item.text) $('item-text').value = item.text;
    if (words) {
      $('item-size-label').textContent = part ? 'Text size (%)' : 'Text size';
      const size = String(part ? Math.round((s.place?.[part]?.s || 1) * 100) : round(item.size));
      if (document.activeElement !== $('item-size')) $('item-size').value = size;
    }
    if (!item) return;
    $('item-align').value = item.align || 'left';
    $('item-bold').checked = Boolean(item.bold);
    $('item-loop').checked = Boolean(item.loop);
    $('item-weight').value = String(item.weight ?? 2);
    $('item-weight').options[0].hidden = line;
    for (const name of ['color', 'fill']) {
      Object.assign($(`item-${name}`).dataset, { theme: p.deck.theme, accent: p.deck.accent });
      $(`item-${name}`).querySelectorAll('button').forEach((button) => button.setAttribute('aria-pressed', String(button.dataset.value === (item[name] || ''))));
    }
    $('item-front').disabled = chosen.item >= s.items.length - 1;
    $('item-back').disabled = chosen.item === 0;
  }

  const draw = () => { frame(); form(); };

  // The model on the slide is taken by its label: inside its frame it turns.
  function grip(s) {
    pane.querySelectorAll('.p-model').forEach((el) => el.remove());
    if (!p.editing || !p.onSlide(s) || !sheet() || $('split').dataset.mode !== 'over') return;
    const box = document.createElement('div');
    box.className = 'p-model';
    p.percent(box, s.box);
    const hold = document.createElement('button');
    Object.assign(hold, { type: 'button', textContent: 'Move the model' });
    hold.dataset.part = 'model';
    box.append(hold);
    sheet().append(box);
  }

  // The slide was drawn anew: the frame belongs around its new elements.
  function shown(s) {
    if (chosen && (chosen.key !== s?._k || (chosen.item !== undefined && !s.items?.[chosen.item]))) { chosen = null; typing = false; }
    if (chosen?.part === 'model' && !p.onSlide(s)) chosen = null;
    grip(s);
    draw();
    if (typing) type();
  }

  return items;
}
