// Elements on a slide (presenter mode's editor): adding them, choosing, dragging
// and resizing them on the slide itself, and the form of the chosen one. The
// layout's own title, text and picture can be dragged the same way; their places
// go to slide.place. Every number is in percent of the slide's own sheet.

const $ = (id) => document.getElementById(id);
const SNAP = 1.2; // percent: how near an edge has to come before it sticks
const MAX_ITEMS = 60;
const PARTS = { title: 'Title', text: 'Text', media: 'Picture or video', qr: 'QR code' };
const FREE = { ...PARTS, model: '3D model' }; // the model has its place in slide.box
const NAMES = { text: 'Text', media: 'Picture or video', rect: 'Box', ellipse: 'Circle', shape: 'Shape', icon: 'Icon', chart: 'Chart', line: 'Line', arrow: 'Arrow', table: 'Table', layer: 'Layer button' };
const round = (value) => Math.round(value * 100) / 100;
const isLine = (item) => item?.type === 'line' || item?.type === 'arrow';
const isBox = (item) => ['rect', 'ellipse', 'shape'].includes(item?.type); // it can hold words
const clone = (value) => JSON.parse(JSON.stringify(value));

// New words for a text whose lines look different: every line keeps its own
// look, a new line looks like the one before it, and words marked inside a
// line stay marked while that line is being written.
function rewrite(item, text) {
  const before = (item.text || '').split('\n');
  const after = text.split('\n');
  item.text = text;
  if (!item.lines) return;
  const own = before.map((_, n) => item.lines[n] || {});
  const most = Math.min(before.length, after.length);
  let top = 0;
  while (top < most && before[top] === after[top]) top += 1;
  let end = 0;
  while (end < most - top && before[before.length - 1 - end] === after[after.length - 1 - end]) end += 1;
  const middle = after.slice(top, after.length - end).map((line, k) => {
    const n = top + k;
    if (n >= before.length - end) { const { runs, ...look } = own[Math.max(0, before.length - end - 1)] || {}; return look; } // eslint-disable-line no-unused-vars
    const look = { ...own[n] };
    if (look.runs) {
      const [was, is] = [before[n].replace(/^\t*/, ''), line.replace(/^\t*/, '')];
      let at = 0;
      while (at < was.length && was[at] === is[at]) at += 1;
      let left = at;
      const runs = look.runs.map((run) => ({ ...run }));
      const hit = runs.find((run) => { if (left <= run.n) return true; left -= run.n; return false; });
      if (hit) hit.n += is.length - was.length;
      if (hit && runs.every((run) => run.n > 0)) look.runs = runs; else delete look.runs;
    }
    return look;
  });
  item.lines = [...own.slice(0, top), ...middle, ...own.slice(before.length - end)];
}

export function createItems(p, change, upload) {
  const pane = $('slide-pane');
  const file = $('item-file');
  // { key: the slide, item: its number }, { key, many: [numbers] } or { key, part: a name in FREE }
  let chosen = null;
  let cropping = false; // the chosen picture's frame now chooses what is seen of it
  let typing = false; // the chosen text is being typed on the slide
  let copied = null;
  const items = {
    shown, key, remove: () => remove(), duplicate: () => duplicate(), raise: (by) => raise(by),
    drop: (files, event) => addFiles(files, pointAt(event)),
    get any() { return numbers().length > 0; },
    clear() { if (chosen) choose(null); },
    forget() { copied = null; },
    take, paste: () => { if (copied) duplicate(copied.items, copied.key === slide()._k ? 3 : 0); },
    // A right click: on an element of the slide, chosen from then on.
    point(event) {
      const what = holds(slide()) && !typing ? hit(event.target) : null;
      if (what?.item === undefined) return false;
      if (!numbers().includes(what.item)) choose(what);
      return true;
    },
    menu() {
      $('menu-paste').disabled = !copied;
      $('menu-front').disabled = !chosenItem() || chosen.item >= slide().items.length - 1;
      $('menu-back').disabled = !chosen?.item;
    },
  };

  const slide = () => p.current;
  const sheet = () => pane.querySelector('.p-slide:not(.is-leaving) .p-canvas:not(.p-bg)');
  const holds = (s) => Boolean(s) && !['model', 'compare'].includes(s.layout);
  const numbers = () => chosen?.many || (chosen?.item !== undefined ? [chosen.item] : []);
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
  // The room one element takes up, a turned one with its corners.
  function areaOf(n) {
    const item = slide().items[n];
    if (isLine(item)) return { x: Math.min(item.x, item.x2), y: Math.min(item.y, item.y2), w: Math.abs(item.x2 - item.x), h: Math.abs(item.y2 - item.y) };
    const nodes = nodesOf({ item: n });
    return nodes.length ? boxOf(nodes) : null;
  }
  // Its own box, as if it were not turned.
  function plain(item, node) {
    if (!item.r) return boxOf([node]);
    const all = sheet();
    return { x: item.x, y: item.y, w: item.w ?? (node.offsetWidth / all.offsetWidth) * 100, h: item.h ?? (node.offsetHeight / all.offsetHeight) * 100 };
  }
  const shift = (item, dx, dy) => { for (const [side, by] of [['x', dx], ['y', dy], ['x2', dx], ['y2', dy]]) if (item[side] !== undefined) item[side] = round(item[side] + by); };

  // A picture is as large as what is seen of it, without the room beside it.
  function seen(node) {
    const box = node.getBoundingClientRect();
    const media = node.classList.contains('p-media') && !node.classList.contains('is-cropped') && node.querySelector('img, video');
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
        if (fit !== 1) box.s = fit;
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
    if (cropping) crop(false);
    chosen = what;
    draw();
  }
  // Shift and a click: one more, or one less.
  function add(n) {
    const now = numbers();
    const many = now.includes(n) ? now.filter((other) => other !== n) : [...now, n].sort((a, b) => a - b);
    const { _k: key } = slide();
    choose(many.length > 1 ? { key, many } : many.length ? { key, item: many[0] } : null);
  }

  // The frame around the chosen element, with its handles.
  function frame() {
    pane.querySelectorAll('.p-select').forEach((el) => el.remove());
    if (p.editing && chosen?.many) {
      chosen.many.forEach((n) => {
        const area = areaOf(n);
        if (!area) return;
        const box = document.createElement('div');
        box.className = 'p-select is-many';
        p.percent(box, area);
        sheet().append(box);
      });
      return;
    }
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
      p.percent(box, item ? plain(item, nodes[0]) : boxOf(nodes));
      if (item?.r && !cropping) box.style.rotate = `${item.r}deg`;
      box.classList.toggle('is-crop', cropping);
      if (typing) box.classList.add('is-typing');
      else {
        const picture = ['qr', 'media', 'icon'].includes(chosen.part || item?.type);
        // A low frame shows fewer handles, so that there is room left to take hold of it.
        const low = nodes[0].getBoundingClientRect().height < 44;
        box.classList.toggle('is-low', low);
        [['nw', 0, 0], ['se', 100, 100]].forEach((h) => handle(...h));
        if (!low) [['ne', 100, 0], ['sw', 0, 100]].forEach((h) => handle(...h));
        if (!picture && item?.type !== 'layer' || cropping) [['w', 0, 50], ['e', 100, 50]].forEach((h) => handle(...h));
        if ((!picture && !low && !['text', 'table', 'layer'].includes(item?.type)) || cropping) [['n', 50, 0], ['s', 50, 100]].forEach((h) => handle(...h));
        if (item && !cropping) {
          const turn = document.createElement('i');
          turn.dataset.handle = 'turn';
          const { y } = plain(item, nodes[0]);
          turn.className = y < 9 && !item.r ? 'is-under' : '';
          turn.title = 'Turn';
          box.append(turn);
        }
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
    const mine = new Set(but.many || []);
    for (const what of others) {
      if (mine.has(what.item)) continue;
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

  const shapeNow = () => { const all = sheet().getBoundingClientRect(); return all.width / all.height; };
  // An element moved as a whole, on the slide only.
  function place(node, now) {
    if (now.x2 !== undefined) {
      node.querySelectorAll('.p-stroke, .p-grab').forEach((line) => {
        if (now.bend) { line.setAttribute('d', p.kit.curveOf(now, shapeNow())); return; }
        for (const [name, value] of [['x1', now.x], ['y1', now.y], ['x2', now.x2], ['y2', now.y2]]) line.setAttribute(name, `${value}%`);
      });
    } else p.percent(node, { x: now.x, y: now.y });
  }

  // The chosen element with `now` as its box, on the slide only: change() keeps it.
  function preview(now) {
    const [node] = nodesOf(chosen);
    if (!node) return;
    if (chosen.part === 'model') p.placeModel(now);
    if (now.x2 !== undefined) {
      place(node, now);
    } else {
      p.percent(node, chosenItem()?.type === 'layer' ? { x: now.x, y: now.y } : now);
      if (now.r !== undefined) node.style.rotate = `${now.r}deg`;
      if (now.crop) p.cropped(node, now.crop);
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

  // A turned element is pulled along its own sides; the side across stays put.
  function sizedTurned(from, handle, dx, dy, event) {
    const { width, height } = sheet().getBoundingClientRect();
    const angle = (from.r * Math.PI) / 180;
    const [cos, sin] = [Math.cos(angle), Math.sin(angle)];
    const px = (dx / 100) * width;
    const py = (dy / 100) * height;
    const { box } = sized({ ...from, r: 0 }, handle, ((px * cos + py * sin) / width) * 100, ((-px * sin + py * cos) / height) * 100, { ...event, shiftKey: event.shiftKey, altKey: true }, null);
    const mx = ((box.x + box.w / 2 - from.x - from.w / 2) / 100) * width;
    const my = ((box.y + box.h / 2 - from.y - from.h / 2) / 100) * height;
    box.x = from.x + from.w / 2 + ((mx * cos - my * sin) / width) * 100 - box.w / 2;
    box.y = from.y + from.h / 2 + ((mx * sin + my * cos) / height) * 100 - box.h / 2;
    return { box: { ...box, r: from.r } };
  }

  // The angle from the middle of the element to the pointer; steady at every 15 degrees.
  function turnedTo(from, event) {
    const all = sheet().getBoundingClientRect();
    const mx = all.left + ((from.x + from.w / 2) / 100) * all.width;
    const my = all.top + ((from.y + from.h / 2) / 100) * all.height;
    let r = (Math.atan2(event.clientY - my, event.clientX - mx) * 180) / Math.PI + (drag.under ? -90 : 90);
    r = ((((r + 180) % 360) + 360) % 360) - 180;
    const near = Math.round(r / 15) * 15;
    if (!event.altKey && Math.abs(r - near) < 4) r = near;
    return { box: { ...from, r: Math.round(r) } };
  }

  function sized(from, handle, dx, dy, event, lines) {
    if (from.r) return sizedTurned(from, handle, dx, dy, event);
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
    const shape = chosen.part === 'model' || isBox(item) || item?.type === 'chart';
    if (corner && (!shape || event.shiftKey)) {
      // One scale for both sides; text grows with its frame.
      const by = Math.max(0.1, 2 / from.w, 1 + (Math.abs(dx / from.w) > Math.abs(dy / from.h) ? (west ? -dx : dx) / from.w : (north ? -dy : dy) / from.h));
      const box = { ...from, w: from.w * by, h: from.h * by };
      box.x = west ? from.x + from.w - box.w : from.x;
      box.y = north ? from.y + from.h - box.h : from.y;
      if (from.size && !isBox(item)) box.size = clamp(from.size * by, 1, 40);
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
    if (chosen.many) { chosen.many.forEach((n) => shift(s.items[n], box.dx, box.dy)); return; }
    const fields = Object.fromEntries(Object.entries(box).map(([side, value]) => [side, typeof value === 'number' ? round(value) : value]));
    if (chosen.part === 'model') { s.box = within(fields); return; }
    if (chosen.part) { freeze(s); s.place[chosen.part] = fields; return; }
    const item = s.items[chosen.item];
    if (['text', 'table', 'layer'].includes(item.type)) delete fields.h; // as tall as its lines
    if (item.type === 'layer') delete fields.w;
    Object.assign(item, fields);
    if (!item.r) delete item.r;
    if (item.crop && item.crop.w > 99.5 && item.crop.h > 99.5) delete item.crop;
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
    if (isLine(item)) return { x: item.x, y: item.y, x2: item.x2, y2: item.y2, ...(item.bend ? { bend: item.bend } : {}) };
    if (chosen.part) return { ...slide().place[chosen.part] };
    const [node] = nodesOf(chosen);
    const box = plain(item, node);
    return { x: item.x, y: item.y, w: item.w ?? box.w, h: item.h ?? box.h, ...(item.size && !isBox(item) ? { size: item.size } : {}), r: item.r || 0 };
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
    if (!what) { if (chosen && !event.shiftKey) choose(null); sweep(event); return; }
    if (event.shiftKey && what.item !== undefined && !handle && numbers().length) { add(what.item); event.preventDefault(); return; }
    const group = chosen?.many?.includes(what.item);
    const was = same(what, chosen) && !group;
    if (!was && !group) choose(what);
    // The arrow keys now move what was chosen, not the cursor of a form.
    if (!['title', 'text'].includes(what.part) || handle) document.activeElement?.blur?.();
    drag = { id: event.pointerId, group: group ? what : null, under: target.classList?.contains('is-under'), handle, x: event.clientX, y: event.clientY, was, from: null };
    if (event.pointerType !== 'mouse') target.releasePointerCapture?.(event.pointerId);
    $('split').classList.add('is-holding'); // the viewer must not take the pointer over
    event.preventDefault();
  });
  $('split').addEventListener('pointerdown', (event) => {
    if (!p.editing || event.button || pane.contains(event.target) || event.target.closest('.p-divider') || !holds(slide())) return;
    if (chosen && !event.shiftKey) choose(null);
    sweep(event);
  });

  // Dragging over the empty slide chooses what the frame touches.
  let swept = null;
  function sweep(event) {
    if (event.pointerType === 'touch' || !sheet()) return;
    const el = document.createElement('div');
    el.className = 'p-sweep';
    swept = { id: event.pointerId, from: pointAt(event), el, before: numbers() };
    $('split').classList.add('is-holding');
    event.preventDefault();
    document.activeElement?.blur?.();
  }
  window.addEventListener('pointermove', (event) => {
    if (!swept || event.pointerId !== swept.id || !sheet()) return;
    const { x, y } = pointAt(event);
    const { from, el } = swept;
    if (!el.isConnected && Math.hypot(x - from.x, y - from.y) < 1) return;
    swept.box = { x: Math.min(x, from.x), y: Math.min(y, from.y), w: Math.abs(x - from.x), h: Math.abs(y - from.y) };
    p.percent(el, swept.box);
    if (!el.isConnected) sheet().append(el);
  });
  function sweepEnd(event) {
    if (!swept || event.pointerId !== swept.id) return;
    const { box, el, before } = swept;
    swept = null;
    el.remove();
    $('split').classList.remove('is-holding');
    if (!box) return;
    const found = (slide().items || []).map((_, n) => n).filter((n) => {
      const area = areaOf(n);
      return before.includes(n) || (area && area.x < box.x + box.w && area.x + area.w > box.x && area.y < box.y + box.h && area.y + area.h > box.y);
    });
    const { _k: key } = slide();
    if (found.length) choose(found.length > 1 ? { key, many: found } : { key, item: found[0] });
  }
  window.addEventListener('pointerup', sweepEnd);
  window.addEventListener('pointercancel', sweepEnd);
  window.addEventListener('pointermove', (event) => {
    if (!drag || event.pointerId !== drag.id) return;
    const dx = event.clientX - drag.x;
    const dy = event.clientY - drag.y;
    if (!drag.from) {
      if (Math.hypot(dx, dy) < 4) return;
      if (chosen.part && chosen.part !== 'model' && !slide().place) { freeze(slide()); p.redraw(); }
      if (chosen.many) {
        const areas = chosen.many.map(areaOf).filter(Boolean);
        const x = Math.min(...areas.map((a) => a.x));
        const y = Math.min(...areas.map((a) => a.y));
        drag.from = { x, y, w: Math.max(...areas.map((a) => a.x + a.w)) - x, h: Math.max(...areas.map((a) => a.y + a.h)) - y };
        drag.start = chosen.many.map((n) => clone(slide().items[n]));
        drag.lines = edges(chosen);
        pane.classList.add('is-dragging');
      } else if (!nodesOf(chosen).length) { drag = null; $('split').classList.remove('is-holding'); return; }
      if (!chosen.many) {
        drag.from = cropping ? plain({ ...chosenItem(), r: 0 }, nodesOf(chosen)[0]) : current();
        drag.lines = edges(chosen);
        pane.classList.add('is-dragging');
      }
    }
    const all = sheet().getBoundingClientRect();
    const x = (dx / all.width) * 100;
    const y = (dy / all.height) * 100;
    if (chosen.many) {
      const { box, gx, gy } = moved(drag.from, x, y, event, drag.lines);
      drag.box = { dx: box.x - drag.from.x, dy: box.y - drag.from.y };
      chosen.many.forEach((n, i) => {
        const now = clone(drag.start[i]);
        shift(now, drag.box.dx, drag.box.dy);
        place(nodesOf({ item: n })[0], now);
      });
      frame();
      guides(gx, gy);
      return;
    }
    const next = cropping ? cropped(drag.handle, x, y) : drag.handle === 'turn' ? turnedTo(drag.from, event) : drag.handle ? sized(drag.from, drag.handle, x, y, event, drag.lines) : moved(drag.from, x, y, event, drag.lines);
    if (chosen.part === 'model') next.box = within(next.box);
    drag.box = next.box;
    preview(next.box);
    frameAt(next.box);
    guides(next.gx, next.gy);
  });
  function frameAt(box) {
    const el = pane.querySelector('.p-select');
    if (!el) return;
    if (box.x2 === undefined) {
      const [node] = nodesOf(chosen);
      p.percent(el, box.r ? { x: box.x, y: box.y, w: box.w, h: (node.offsetHeight / sheet().offsetHeight) * 100 } : boxOf([node]));
      el.style.rotate = cropping ? '' : `${box.r || 0}deg`;
      return;
    }
    const [start, end] = el.children;
    Object.assign(start.style, { left: `${box.x}%`, top: `${box.y}%` });
    Object.assign(end.style, { left: `${box.x2}%`, top: `${box.y2}%` });
  }
  function release(event) {
    if (!drag || event.pointerId !== drag.id) return;
    const { box, was, handle, group } = drag;
    drag = null;
    pane.classList.remove('is-dragging');
    $('split').classList.remove('is-holding');
    guides();
    if (box) {
      justDragged = true;
      change((s) => keep(s, box));
    } else if (group) choose(group); // a click on one of several chooses it alone
    else if (was && !handle && event.type === 'pointerup') {
      if (['text', 'table'].includes(chosenItem()?.type) || isBox(chosenItem())) type(event);
      else if (chosenItem()?.type === 'media' && !chosenItem().media) $('item-media').click();
    }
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
  // Cells copied in a spreadsheet, from the cell at `top`, `left` on.
  function pasteRows(item, text, top, left) {
    const rows = text.replace(/\r/g, '').replace(/\n$/, '').split('\n').map((row) => row.split('\t'));
    const width = Math.min(8, Math.max(item.rows[0].length, left + Math.max(...rows.map((row) => row.length))));
    while (item.rows.length < Math.min(12, top + rows.length)) item.rows.push([]);
    item.rows.forEach((row) => { while (row.length < width) row.push(''); });
    rows.forEach((row, r) => row.forEach((words, c) => { if (item.rows[top + r]?.[left + c] !== undefined) item.rows[top + r][left + c] = words.trim().slice(0, 200); }));
  }
  function typeCells(node, item, event) {
    const cells = [...node.querySelectorAll('td, th')];
    const wide = item.rows[0].length;
    cells.forEach((cell, n) => {
      try { cell.contentEditable = 'plaintext-only'; } catch { cell.contentEditable = 'true'; }
      cell.addEventListener('input', () => {
        item.rows[Math.floor(n / wide)][n % wide] = cell.innerText.replace(/\n$/, '').slice(0, 200);
        p.saveSoon();
        frameAt(item);
      });
      cell.addEventListener('keydown', (key) => {
        key.stopPropagation();
        if (key.key === 'Escape') { key.preventDefault(); stopTyping(); } else if (key.key === 'Tab') {
          key.preventDefault();
          const to = n + (key.shiftKey ? -1 : 1);
          if (cells[to]) into(cells[to]);
          else if (to > 0 && item.rows.length < 12) { typing = false; change(() => { item.rows.push(item.rows[0].map(() => '')); }); again(to); }
        }
      });
      // Cells copied in a spreadsheet land in as many cells here.
      cell.addEventListener('paste', (paste) => {
        const text = paste.clipboardData.getData('text/plain');
        if (!/[\t\n]/.test(text.trim())) return;
        paste.preventDefault();
        const [top, left] = [Math.floor(n / wide), n % wide];
        typing = false;
        change(() => pasteRows(item, text, top, left));
        again(top * item.rows[0].length + left);
      });
    });
    node.addEventListener('focusout', (left) => { if (typing && node.isConnected && !node.contains(left.relatedTarget)) stopTyping(); });
    frame();
    const at = event?.clientX !== undefined && document.elementFromPoint(event.clientX, event.clientY)?.closest('td, th');
    into(at && node.contains(at) ? at : cells[Math.min(startCell, cells.length - 1)]);
    startCell = 0;
  }
  let startCell = 0;
  const again = (cell) => { startCell = cell; type(); };
  function into(node) {
    node.focus();
    const range = document.createRange();
    range.selectNodeContents(node);
    range.collapse(false);
    getSelection().removeAllRanges();
    getSelection().addRange(range);
  }
  function type(event = null) {
    const [frameNode] = nodesOf(chosen);
    const item = chosenItem();
    if (!frameNode || !(['text', 'table'].includes(item?.type) || isBox(item))) return;
    typing = true;
    let node = frameNode;
    if (item.type === 'table') { typeCells(node, item, event); return; }
    if (isBox(item)) {
      node = frameNode.querySelector('.p-words') || document.createElement('div');
      if (!node.isConnected) {
        node.className = 'p-words';
        frameNode.style.setProperty('--size', item.size || 4);
        frameNode.append(node);
      }
      if (!item.size) Object.assign(item, { size: 4, text: '' });
    } else {
      node.classList.remove('is-empty');
      node.textContent = item.text; // without its bullets while it is written
    }
    try { node.contentEditable = 'plaintext-only'; } catch { node.contentEditable = 'true'; }
    node.addEventListener('input', () => {
      rewrite(item, node.innerText.replace(/\n$/, '').slice(0, 2000));
      $('item-text').value = item.text;
      p.saveSoon();
      if (!isBox(item)) frameAt(item);
    });
    node.addEventListener('blur', () => { if (typing && node.isConnected) stopTyping(); });
    node.addEventListener('keydown', (event) => {
      event.stopPropagation();
      if (event.key === 'Escape') { event.preventDefault(); stopTyping(); }
    });
    frame();
    into(node);
  }
  function stopTyping() {
    const at = chosen;
    typing = false;
    const owner = p.slides.find((s) => s._k === at?.key);
    const item = owner?.items?.[at.item];
    if (!item) return;
    if (item.type === 'text' && !item.text.trim()) { // a text without words is not kept
      chosen = null;
      change(() => { drop(owner, at.item); });
    } else change(() => { if (isBox(item) && !item.text?.trim()) ['text', 'size', 'ink', 'align', 'font', 'bold', 'italic', 'underline'].forEach((name) => delete item[name]); });
  }

  // ---- adding and removing ----
  function drop(s, n) {
    s.items.splice(n, 1);
    if (!s.items.length) delete s.items;
  }
  function insert(item) {
    if (!holds(slide())) return false;
    if ((slide().items || []).length >= MAX_ITEMS) { p.notify('A slide holds up to 60 elements.'); return false; }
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
    shape: (shape) => {
      const h = shape === 'block' ? 20 : 30;
      const w = round((h / shapeNow()) * (['block', 'parallelogram', 'bubble', 'chevron'].includes(shape) ? 1.8 : 1.05));
      return { type: 'shape', shape, x: round(50 - w / 2), y: 35, w, h, color: 'accent', fill: 'accent', ink: 'white', weight: 0 };
    },
    icon: (icon) => ({ type: 'icon', icon, x: round(50 - 9 / shapeNow()), y: 41, w: round(18 / shapeNow()), h: 18, color: 'accent' }),
    chart: () => ({ type: 'chart', kind: 'bar', x: 15, y: 24, w: 70, h: 62, rows: [['', 'Before', 'After'], ...[[42, 18], [35, 21], [28, 12]].map((pair, n) => [`Group ${n + 1}`, ...pair.map(String)])], size: 3.8, color: 'ink' }),
    arrow: () => ({ type: 'arrow', x: 30, y: 60, x2: 60, y2: 42, color: 'accent', weight: 2 }),
    table: () => ({ type: 'table', x: 10, y: 34, w: 80, rows: Array.from({ length: 4 }, () => ['', '', '']), head: true, size: 3.6, color: 'ink' }),
    layer: () => {
      const used = (slide().items || []).map((item) => item.layer);
      const names = p.layerNames();
      const layer = names.find((name) => !used.includes(name)) || names[0];
      return { type: 'layer', x: 6, y: 80, layer, text: '', size: 3.4, color: 'ink' };
    },
  };
  $('form-add').addEventListener('click', (event) => {
    const kind = event.target.closest('button[data-add]')?.dataset.add;
    if (!kind || !sheet()) return;
    if (kind === 'media') { file.click(); return; }
    if (kind === 'shape' || kind === 'icon') { openPicks($(`${kind}-pop`).hidden ? kind : null); return; }
    openPicks(null);
    addNew(kind);
  });
  // The shapes and icons to choose from, opened under their button.
  function openPicks(kind) {
    for (const name of ['shape', 'icon']) {
      const box = $(`${name}-picks`);
      const pop = $(`${name}-pop`);
      const button = $('form-add').querySelector(`:scope > [data-add="${name}"]`);
      if (name === kind && !box.childElementCount) box.append(...picks(name, (value) => { addNew(name, value); openPicks(null); }));
      pop.hidden = name !== kind;
      button.setAttribute('aria-expanded', String(name === kind));
      if (name !== kind) continue;
      const at = button.getBoundingClientRect();
      pop.style.top = `${at.bottom + 8}px`;
      pop.style.left = `${Math.max(8, Math.min(at.left, window.innerWidth - pop.offsetWidth - 8))}px`;
    }
  }
  document.addEventListener('pointerdown', (event) => { if (!event.target.closest('.p-pop, [aria-controls$="-pop"]')) openPicks(null); }, true);
  $('form-add').addEventListener('keydown', (event) => {
    if (event.key !== 'Escape' || !document.querySelector('.p-pop:not([hidden])')) return;
    event.stopPropagation();
    openPicks(null);
  });
  function picks(kind, done) {
    const all = kind === 'shape' ? p.kit.shapeNames : p.kit.iconNames;
    return all.map(([value, label]) => {
      const button = document.createElement('button');
      Object.assign(button, { type: 'button', title: label });
      button.dataset.value = value;
      button.setAttribute('aria-label', label);
      button.append(kind === 'shape' ? p.kit.drawShape(value) : p.kit.drawIcon(value));
      button.addEventListener('click', () => done(value));
      return button;
    });
  }
  function addNew(kind, value) {
    const item = fresh[kind](value);
    // A second one of its kind does not hide the first.
    const twins = (slide().items || []).filter((other) => other.type === kind).length % 6;
    if (kind === 'layer') {
      const last = (slide().items || []).map((other, n) => (other.type === 'layer' ? areaOf(n) : null)).filter(Boolean).pop();
      if (last) Object.assign(item, last.x + last.w < 80 ? { x: round(last.x + last.w + 1.5), y: round(last.y) } : { x: 6, y: round(last.y - last.h - 2) });
    } else for (const side of ['x', 'y', 'x2', 'y2']) if (item[side] !== undefined) item[side] = round(item[side] + twins * 3);
    if (insert(item) && ['text', 'table'].includes(kind)) { typing = true; type(); } // a PDF page is drawn a moment later: shown() goes on
  }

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
    const gone = numbers();
    if (!gone.length) return;
    if (cropping) crop(false);
    chosen = null;
    change((s) => [...gone].reverse().forEach((n) => drop(s, n)));
  };
  const chosenItems = () => numbers().map((n) => slide().items[n]).filter(Boolean);
  const duplicate = (sources = chosenItems(), by = 3) => {
    if (!sources.length) return;
    if ((slide().items || []).length + sources.length > MAX_ITEMS) { p.notify('A slide holds up to 60 elements.'); return; }
    const copies = clone(sources);
    copies.forEach((copy) => shift(copy, by, by));
    if (copies.length === 1) { insert(copies[0]); return; }
    change((s) => {
      s.items = [...(s.items || []), ...copies];
      chosen = { key: s._k, many: copies.map((_, n) => s.items.length - copies.length + n) };
    });
  };

  // ---- in line with each other, or with the slide ----
  function align(where) {
    const all = numbers().map((n) => ({ n, area: areaOf(n) })).filter((one) => one.area);
    if (!all.length) return;
    const along = ['left', 'centre', 'right', 'across'].includes(where) ? 'x' : 'y';
    const size = along === 'x' ? 'w' : 'h';
    const alone = all.length === 1; // one alone goes to the slide's margin
    const low = alone ? 5 : Math.min(...all.map(({ area }) => area[along]));
    const high = alone ? 95 : Math.max(...all.map(({ area }) => area[along] + area[size]));
    let by;
    if (where === 'across' || where === 'down') { // equal gaps
      if (all.length < 3) return;
      const order = [...all].sort((a, b) => a.area[along] + a.area[size] / 2 - b.area[along] - b.area[size] / 2);
      const gap = (high - low - order.reduce((sum, { area }) => sum + area[size], 0)) / (order.length - 1);
      let at = low;
      by = new Map(order.map(({ n, area }) => { const move = at - area[along]; at += area[size] + gap; return [n, move]; }));
    } else {
      by = new Map(all.map(({ n, area }) => [n, ['left', 'top'].includes(where) ? low - area[along]
        : ['right', 'bottom'].includes(where) ? high - area[along] - area[size] : (low + high) / 2 - area[along] - area[size] / 2]));
    }
    change((s) => by.forEach((move, n) => shift(s.items[n], along === 'x' ? move : 0, along === 'y' ? move : 0)));
  }
  $('item-align-tools').addEventListener('click', (event) => {
    const where = event.target.closest('button')?.dataset.where;
    if (where) align(where);
  });
  // One click each, from the top down.
  $('item-in-turn').addEventListener('click', () => {
    const order = numbers().map((n) => ({ n, area: areaOf(n) })).sort((a, b) => (Math.abs(a.area.y - b.area.y) > 4 ? a.area.y - b.area.y : a.area.x - b.area.x));
    const first = Math.max(1, Math.min(...order.map(({ n }) => slide().items[n].at || 1)));
    change((s) => order.forEach(({ n }, i) => { s.items[n].at = Math.min(30, first + i); }));
  });

  // ---- choosing what is seen of a picture ----
  let whole = null; // the box of the whole picture while cropping
  function crop(on) {
    const item = chosenItem();
    const [node] = nodesOf(chosen);
    pane.querySelectorAll('.p-ghost').forEach((el) => el.remove());
    cropping = Boolean(on && node && item?.media);
    if (node) node.style.rotate = !cropping && item?.r ? `${item.r}deg` : '';
    if (cropping) {
      const box = item.crop ? { x: item.x, y: item.y, w: item.w, h: item.h } : plain({ ...item, r: 0 }, node);
      const part = item.crop || { x: 0, y: 0, w: 100, h: 100 };
      const w = (box.w * 100) / part.w;
      const h = (box.h * 100) / part.h;
      whole = { x: box.x - (part.x / 100) * w, y: box.y - (part.y / 100) * h, w, h };
      const ghost = node.querySelector('img, video').cloneNode();
      ghost.removeAttribute('style');
      ghost.className = 'p-ghost';
      p.percent(ghost, whole);
      node.before(ghost);
      node.style.zIndex = 2;
    }
    $('item-crop').setAttribute('aria-pressed', String(cropping));
    $('item-crop').textContent = cropping ? 'Done' : 'Crop';
    frame();
  }
  $('item-crop').addEventListener('click', () => {
    const was = cropping;
    crop(!was);
    if (was) p.redraw();
  });
  function cropped(handle, dx, dy) {
    const { from } = drag;
    const right = whole.x + whole.w;
    const bottom = whole.y + whole.h;
    let { x, y, w, h } = from;
    if (!handle) {
      x = clamp(x + dx, whole.x, right - w);
      y = clamp(y + dy, whole.y, bottom - h);
    } else {
      if (handle.includes('w')) { x = clamp(from.x + dx, whole.x, from.x + from.w - 3); w = from.x + from.w - x; }
      if (handle.includes('e')) w = clamp(from.w + dx, 3, right - from.x);
      if (handle.includes('n')) { y = clamp(from.y + dy, whole.y, from.y + from.h - 3); h = from.y + from.h - y; }
      if (handle.includes('s')) h = clamp(from.h + dy, 3, bottom - from.y);
    }
    const part = { x: ((x - whole.x) / whole.w) * 100, y: ((y - whole.y) / whole.h) * 100, w: (w / whole.w) * 100, h: (h / whole.h) * 100 };
    Object.keys(part).forEach((side) => { part[side] = round(part[side]); });
    const { w: pw, h: ph } = part;
    if (pw < 5 || ph < 5) return { box: drag.box || { ...from } };
    return { box: { ...from, x, y, w, h, crop: part } };
  }
  $('item-uncrop').addEventListener('click', () => {
    if (cropping) crop(false);
    change((s) => {
      const item = s.items[chosen.item];
      const { crop: part } = item;
      if (!part) return;
      const w = (item.w * 100) / part.w;
      const h = (item.h * 100) / part.h;
      Object.assign(item, { x: round(item.x - (part.x / 100) * w), y: round(item.y - (part.y / 100) * h), w: round(w), h: round(h) });
      delete item.crop;
    });
  });
  // Another file in the same frame, or the first one in a frame that waits for it.
  const swap = $('item-swap');
  $('item-media').addEventListener('click', () => swap.click());
  swap.addEventListener('change', async () => {
    const [media] = swap.files;
    swap.value = '';
    const item = chosenItem();
    const owner = slide();
    if (!media || item?.type !== 'media') return;
    const name = await upload(media, status);
    if (!name || !owner.items?.includes(item)) return;
    change(() => { item.media = name; delete item.crop; if (!p.isVideo(name)) delete item.loop; });
  });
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
    if (cropping && ['Escape', 'Enter'].includes(event.key)) { $('item-crop').click(); return true; }
    if (chosen.many && event.key.startsWith('Arrow')) {
      const by = event.shiftKey ? 2.5 : 0.5;
      const [x, y] = { ArrowLeft: [-by, 0], ArrowRight: [by, 0], ArrowUp: [0, -by], ArrowDown: [0, by] }[event.key];
      change((s) => chosen.many.forEach((n) => shift(s.items[n], x, y)), { field: `nudge${chosen.many}` });
      return true;
    }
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
    else if (event.key === 'Enter' && (['text', 'table'].includes(chosenItem()?.type) || isBox(chosenItem()))) type();
    else return false;
    return true;
  }
  window.addEventListener('keydown', (event) => {
    if (!p.editing || writing(event) || !(event.ctrlKey || event.metaKey) || !['d', 'a'].includes(event.key.toLowerCase()) || !holds(slide())) return;
    if (event.key.toLowerCase() === 'a') {
      const all = (slide().items || []).map((_, n) => n);
      if (!all.length) return;
      event.preventDefault();
      choose(all.length > 1 ? { key: slide()._k, many: all } : { key: slide()._k, item: 0 });
      return;
    }
    if (!numbers().length) return;
    event.preventDefault();
    duplicate();
  });
  for (const name of ['copy', 'cut']) {
    document.addEventListener(name, (event) => {
      const taken = p.editing && !writing(event) && !typing ? chosenItems() : [];
      if (!taken.length || !getSelection().isCollapsed) return;
      event.preventDefault();
      event.clipboardData.setData('text/plain', take(name === 'cut'));
    });
  }
  function take(cut) {
    const taken = chosenItems();
    copied = { items: clone(taken), key: slide()._k };
    if (cut) { copied.key = null; remove(); }
    return taken.map((item) => item.text || '').join('\n') || ' ';
  }
  // A picture copied elsewhere, or an element copied here.
  document.addEventListener('paste', (event) => {
    if (!p.editing || writing(event) || typing || !holds(slide())) return;
    const files = [...event.clipboardData.files].filter((f) => /^(image|video)\//.test(f.type));
    if (!files.length && !copied) return;
    event.preventDefault();
    if (files.length) addFiles(files);
    else duplicate(copied.items, copied.key === slide()._k ? 3 : 0);
  });

  // ---- the form of the chosen element ----
  const edit = (id, event, set, field = null) => $(id).addEventListener(event, () => {
    if (!chosen) return;
    change((s) => {
      if (chosen.part) { freeze(s); set(s.place[chosen.part], $(id), true); } else set(s.items[chosen.item], $(id), false);
    }, field ? { field: `${field}${chosen.part || chosen.item}` } : {});
  });
  const choice = (name, none) => (target, el) => { if (el.value === none) delete target[name]; else target[name] = el.value; };
  edit('item-text', 'input', (item, el) => {
    rewrite(item, el.value);
    if (isBox(item) && !item.size) item.size = 4;
    if (isBox(item) && !item.text) { delete item.text; delete item.size; }
  }, 'words');
  edit('item-size', 'input', (item, el, part) => {
    const size = Number(el.value);
    if (!(size > 0)) return;
    if (part) item.s = clamp(size / 100, 0.3, 3); else item.size = clamp(size, 1, 40);
  }, 'size');
  edit('item-align', 'change', (item, el) => {
    if (el.value === (isBox(item) ? 'center' : 'left')) delete item.align; else item.align = el.value;
    ownLines(item, 'align');
  });
  // What is chosen for the whole text replaces what single lines had of it.
  const ownLines = (item, name) => {
    item.lines?.forEach((line) => {
      delete line[name];
      line.runs?.forEach((run) => delete run[name]);
      if (line.runs?.every((run) => Object.keys(run).length === 1)) delete line.runs;
    });
    if (item.lines?.every((line) => !Object.keys(line).length)) delete item.lines;
  };
  edit('item-font', 'change', choice('font', ''));
  edit('item-list', 'change', (item, el) => { choice('list', '')(item, el); ownLines(item, 'list'); });
  edit('item-kind', 'change', (item, el) => { item.kind = el.value; });
  edit('item-shape', 'change', (item, el) => { item.shape = el.value; });
  edit('item-bend', 'change', (item, el) => { if (Number(el.value)) item.bend = Number(el.value); else delete item.bend; });
  edit('item-out', 'change', (item, el) => { if (Number(el.value)) item.out = Number(el.value); else delete item.out; });
  edit('item-opacity', 'change', (item, el) => { const o = clamp(Math.round(Number(el.value) || 100), 5, 100); if (o < 100) item.o = o; else delete item.o; });
  for (const name of ['dash', 'both', 'round', 'pulse']) edit(`item-${name}`, 'change', (item, el) => { if (el.checked) item[name] = true; else delete item[name]; });
  $('item-styles').addEventListener('click', (event) => {
    const name = event.target.closest('button')?.dataset.style;
    if (!name || !chosenItem()) return;
    change((s) => { const item = s.items[chosen.item]; if (item[name]) delete item[name]; else item[name] = true; ownLines(item, name); });
  });
  $('item-font').append(new Option('As the presentation', ''), new Option('As the titles', 'heading'), ...p.kit.fontNames.map(([value, label]) => new Option(label, value)));
  $('item-shape').append(...p.kit.shapeNames.map(([value, label]) => new Option(label, value)));
  edit('item-weight', 'change', (item, el) => { item.weight = Number(el.value); });
  edit('item-loop', 'change', (item, el) => { if (el.checked) item.loop = true; else delete item.loop; });
  for (const name of ['color', 'fill', 'ink']) {
    const own = $(`item-${name}`).querySelector('input');
    own.addEventListener('input', () => { if (chosenItem()) change((s) => { s.items[chosen.item][name] = own.value; if (name === 'color') ownLines(s.items[chosen.item], 'color'); }, { field: `own-${name}` }); });
    $(`item-${name}`).addEventListener('click', (event) => {
      const value = event.target.closest('button')?.dataset.value;
      if (value === undefined || !chosenItem()) return;
      change((s) => { if (value) s.items[chosen.item][name] = value; else delete s.items[chosen.item][name]; if (name === 'color') ownLines(s.items[chosen.item], 'color'); });
    });
  }
  edit('item-turn', 'change', (item, el) => { const r = clamp(Math.round(Number(el.value) || 0), -180, 180); if (r) item.r = r; else delete item.r; });
  edit('item-layer', 'change', (item, el) => { item.layer = el.value; });
  edit('item-head', 'change', (item, el) => { if (el.checked) item.head = true; else delete item.head; });
  edit('item-go', 'change', (item, el) => { if (Number(el.value)) item.go = Number(el.value); else delete item.go; });
  edit('item-enter', 'change', choice('enter', 'fade'));
  $('item-at').addEventListener('change', () => {
    const at = Number($('item-at').value);
    change((s) => numbers().forEach((n) => { if (at) s.items[n].at = at; else { delete s.items[n].at; delete s.items[n].enter; } }));
  });
  // A chart's numbers are written in the form.
  const dataBox = $('item-data');
  function drawData(item) {
    const wide = item.rows[0].length;
    const cells = item.rows.flat();
    if (dataBox.childElementCount !== cells.length || dataBox.dataset.wide !== String(wide)) {
      dataBox.dataset.wide = wide;
      dataBox.style.gridTemplateColumns = `repeat(${wide}, minmax(52px, 1fr))`;
      dataBox.replaceChildren(...cells.map((_, n) => {
        const cell = document.createElement('input');
        const [row, column] = [Math.floor(n / wide), n % wide];
        Object.assign(cell, { type: 'text', maxLength: 200, autocomplete: 'off', disabled: !n });
        cell.setAttribute('aria-label', `Row ${row + 1}, column ${column + 1}`);
        cell.addEventListener('input', () => change((s) => { s.items[chosen.item].rows[row][column] = cell.value; }, { field: `cell${n}` }));
        cell.addEventListener('paste', (event) => {
          const text = event.clipboardData.getData('text/plain');
          if (!/[\t\n]/.test(text.trim())) return;
          event.preventDefault();
          change((s) => pasteRows(s.items[chosen.item], text, row, column));
        });
        return cell;
      }));
    }
    [...dataBox.children].forEach((cell, n) => { if (cell.value !== cells[n]) cell.value = cells[n]; });
  }
  $('item-table-tools').addEventListener('click', (event) => {
    const what = event.target.closest('button')?.dataset.table;
    if (!what) return;
    change((s) => {
      const { rows } = s.items[chosen.item];
      if (what === 'row' && rows.length < 12) rows.push(rows[0].map(() => ''));
      else if (what === 'column' && rows[0].length < 8) rows.forEach((row) => row.push(''));
      else if (what === '-row' && rows.length > 1) rows.pop();
      else if (what === '-column' && rows[0].length > 1) rows.forEach((row) => row.pop());
    });
  });
  $('item-front').addEventListener('click', () => raise(1));
  $('item-back').addEventListener('click', () => raise(-1));
  $('item-copy').addEventListener('click', () => duplicate());
  $('item-remove').addEventListener('click', remove);
  $('item-close').addEventListener('click', () => choose(null));
  $('place-reset').addEventListener('click', () => { chosen = null; change((s) => { delete s.place; }); });

  function form() {
    const s = slide();
    $('form-add').querySelectorAll('[data-add]').forEach((button) => { button.disabled = !holds(s); });
    const item = chosenItem();
    const part = chosen?.part;
    const many = chosen?.many;
    $('add-layer').hidden = !p.ownModel(s) && !p.heldFrom(s) ? true : p.layerNames().length < 2;
    $('place-row').hidden = !s?.place;
    const own = Boolean(item || many || (part && part !== 'model')); // the model has a form of its own
    $('edit-panel').classList.toggle('has-item', own);
    if (!own) return;
    const text = item?.type === 'text';
    const words = text || part === 'title' || part === 'text';
    const line = isLine(item);
    $('item-heading').textContent = many ? `${many.length} elements` : part ? PARTS[part] : NAMES[item.type];
    const on = (id, yes) => { $(id).hidden = !yes; };
    const layer = item?.type === 'layer';
    const table = item?.type === 'table';
    const box = isBox(item);
    const chart = item?.type === 'chart';
    const icon = item?.type === 'icon';
    on('item-text-row', text || layer || box);
    on('item-type-row', words || layer || table || chart || (box && item.text));
    on('item-font-row', text || table || chart || layer || (box && item.text));
    on('item-list-row', text);
    on('item-styles', text || (box && item.text));
    on('item-kind-row', chart);
    on('item-icons', icon);
    on('item-shape-row', item?.type === 'shape');
    on('item-ink-row', box && item.text);
    on('item-bend-row', line);
    on('item-both-row', item?.type === 'arrow');
    on('item-dash-row', (line || box) && item.weight !== 0);
    on('item-round-row', item?.type === 'rect');
    on('item-more', item);
    on('item-data', chart);
    on('item-head-row', table);
    on('chart-note', chart);
    on('table-note', table);
    on('item-align-tools', item || many);
    for (const where of ['across', 'down']) $('item-align-tools').querySelector(`[data-where="${where}"]`).disabled = !(many?.length > 2);
    on('item-in-turn-row', many);
    on('item-click-row', item || many);
    on('item-turn-row', item && !line);
    on('item-media-row', item?.type === 'media');
    on('item-layer-row', layer);
    on('item-table-row', table || chart);
    on('item-align-row', text || (box && item.text));
    on('item-color-row', item && item.type !== 'media');
    on('item-fill-row', item && item.type !== 'media' && !line);
    on('item-weight-row', item && (box || line));
    on('item-loop-row', item?.type === 'media' && p.isVideo(item.media));
    on('item-copy', item || many);
    on('item-remove', item || many);
    on('item-order', item);
    const first = item || (many && s.items[many[0]]);
    if (first) {
      const clicks = Math.max(p.stepCount(s) + 1, 4);
      const select = $('item-at');
      select.replaceChildren(new Option('With the slide', '0'), ...Array.from({ length: Math.min(30, clicks) }, (_, n) => new Option(`On click ${n + 1}`, String(n + 1))));
      select.value = String(first.at || 0);
      on('item-enter-row', item?.at);
      $('item-enter').value = first.enter || 'fade';
    }
    const views = p.viewsOf(s).length;
    on('item-go-row', item && !line && !layer && !table && views > 1);
    if (item && views > 1) {
      $('item-go').replaceChildren(new Option('Nothing', '0'), ...Array.from({ length: views }, (_, n) => new Option(n ? `The view of click ${n}` : "The slide's view", String(n + 1))));
      $('item-go').value = String(item.go || 0);
    }
    if (item && document.activeElement !== $('item-turn')) $('item-turn').value = String(item.r || 0);
    if (item?.type === 'media') {
      $('item-media').textContent = item.media ? 'Replace' : 'Choose a file';
      on('item-crop', item.media);
      on('item-uncrop', item.crop);
    }
    if (chart) { drawData(item); $('item-kind').value = item.kind; }
    if (icon) {
      if (!$('item-icons').childElementCount) $('item-icons').append(...picks('icon', (value) => change((s) => { s.items[chosen.item].icon = value; })));
      $('item-icons').querySelectorAll('button').forEach((button) => button.setAttribute('aria-pressed', String(button.dataset.value === item.icon)));
    }
    if (table) $('item-head').checked = Boolean(item.head);
    if (layer) {
      const names = p.layerNames();
      $('item-layer').replaceChildren(...[...new Set([...names, item.layer])].map((name) => new Option(name, name)));
      $('item-layer').value = item.layer;
      $('item-text').placeholder = item.layer;
    } else $('item-text').placeholder = '';
    if ((text || layer || box) && $('item-text').value !== (item.text || '')) $('item-text').value = item.text || '';
    if (words || layer || table || chart || (box && item.text)) {
      $('item-size-label').textContent = part ? 'Text size (%)' : 'Text size';
      const size = String(part ? Math.round((s.place?.[part]?.s || Number(partNodes(part)[0]?.closest('.p-text')?.dataset.scale) || 1) * 100) : round(item.size));
      if (document.activeElement !== $('item-size')) $('item-size').value = size;
    }
    if (!item) return;
    $('item-align').value = item.align || (box ? 'center' : 'left');
    $('item-align').options[3].hidden = box;
    $('item-font').value = item.font || '';
    $('item-list').value = item.list || '';
    $('item-shape').value = item.shape || '';
    $('item-bend').value = String(item.bend || 0);
    const leaves = Math.min(30, Math.max(p.stepCount(s) + 1, (item.at || 0) + 2));
    $('item-out').replaceChildren(new Option('Stays', '0'), ...Array.from({ length: leaves }, (_, n) => n + 1).filter((n) => n > (item.at || 0)).map((n) => new Option(`On click ${n}`, String(n))));
    $('item-out').value = String(item.out || 0);
    if (document.activeElement !== $('item-opacity')) $('item-opacity').value = String(item.o || 100);
    for (const name of ['dash', 'both', 'round', 'pulse']) $(`item-${name}`).checked = Boolean(item[name]);
    $('item-styles').querySelectorAll('button').forEach((button) => button.setAttribute('aria-pressed', String(Boolean(item[button.dataset.style]))));
    $('item-loop').checked = Boolean(item.loop);
    $('item-weight').value = String(item.weight ?? 2);
    $('item-weight').options[0].hidden = line;
    for (const name of ['color', 'fill', 'ink']) {
      const own = String(item[name] || '').startsWith('#') ? item[name] : '';
      const mixer = $(`item-${name}`).querySelector('.p-own');
      mixer.classList.toggle('is-on', Boolean(own));
      mixer.style.setProperty('--own', own);
      if (own) mixer.firstElementChild.value = own;
      p.dressTalk($(`item-${name}`), s);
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
    if (chosen && (chosen.key !== s?._k || numbers().some((n) => !s.items?.[n]))) { chosen = null; typing = false; cropping = false; }
    if (chosen?.part === 'model' && !p.onSlide(s)) chosen = null;
    grip(s);
    draw();
    if (cropping) crop(true);
    if (typing) type();
  }

  return items;
}
