// "Download as PowerPoint" (presenter mode): the same pages as "Save as PDF",
// read back from the page part by part. Words, shapes, lines, tables and charts
// are sent as such, so they stay editable; a design's artwork, a PDF page and
// each 3D view go as pictures. talk_export.py writes the file.

const WIDTH = 1280;
const HEIGHT = 720;

// The page's fonts -> the nearest one a computer with PowerPoint already has:
// the file is opened on machines where nobody will install a font.
const FONTS = {
  Inter: 'Arial', Arimo: 'Arial', Carlito: 'Calibri', Tinos: 'Times New Roman', 'Open Sans': 'Segoe UI', Nunito: 'Segoe UI', Montserrat: 'Century Gothic', Oswald: 'Arial Narrow',
  'Source Serif': 'Georgia', Lora: 'Georgia', Playfair: 'Georgia', Garamond: 'Garamond', 'Roboto Slab': 'Rockwell', Mono: 'Consolas', Caveat: 'Ink Free',
};
const fontName = (family) => {
  const name = family.split(',')[0].replace(/["']/g, '').replace(/^Talk /, '').trim();
  return FONTS[name] || name;
};
// The other font may be wider: then the words get a little smaller, so they
// break as on the slide. Measured when this computer has the font, else guessed.
const ruler = document.createElement('canvas').getContext('2d');
const widthIn = (style, family) => {
  ruler.font = `${style.fontStyle} ${style.fontWeight} 100px ${family}`;
  return ruler.measureText('The quick brown fox jumps over 1234 LAZY DOGS').width;
};
function shrinkOf(style) {
  const name = fontName(style.fontFamily);
  const own = widthIn(style, style.fontFamily);
  const [a, b] = ['monospace', 'sans-serif'].map((other) => widthIn(style, `"${name}", ${other}`));
  const wide = a === b ? a / own : ['Georgia', 'Rockwell', 'Century Gothic'].includes(name) ? 1.08 : 1;
  return Math.min(1, Math.max(0.8, 1 / wide));
}
const px = (value) => parseFloat(value) || 0;
const round = (value) => Math.round(value * 100) / 100;

const probe = document.createElement('canvas').getContext('2d', { willReadFrequently: true });
// [rrggbb, how much it covers] or null when nothing is seen of it.
function colorOf(value, seen = 1) {
  probe.canvas.width = 1; // clears it
  probe.fillStyle = value;
  probe.fillRect(0, 0, 1, 1);
  const [r, g, b, a] = probe.getImageData(0, 0, 1, 1).data;
  if (!a) return null;
  return [[r, g, b].map((part) => part.toString(16).padStart(2, '0')).join(''), round((a / 255) * seen)];
}

const loadImage = async (src) => { const image = new Image(); image.src = src; await image.decode(); return image; };
const toBlob = (canvas, type, quality) => new Promise((resolve, reject) => { canvas.toBlob((blob) => (blob ? resolve(blob) : reject(new Error('No picture'))), type, quality); });
// A 3D view arrives as a data address, which the page may show but not fetch.
const pictureOf = (address) => {
  const [head, body] = address.split(',');
  return new Blob([Uint8Array.from(atob(body), (letter) => letter.charCodeAt(0))], { type: head.slice(5).split(';')[0] });
};
const canvasOf = (width, height) => Object.assign(document.createElement('canvas'), { width: Math.max(1, Math.round(width)), height: Math.max(1, Math.round(height)) });

export async function makePptx(p, lay) {
  const files = []; // pictures, each once
  const known = new Map();
  const keep = (key, make) => {
    if (!known.has(key)) known.set(key, Promise.resolve(make()).then((blob) => files.push(blob) - 1));
    return known.get(key);
  };
  // Drawn at once for the picture `el` shows, at most as large as it is.
  const still = (el, large = 1920) => {
    const [w, h] = [el.naturalWidth || el.width, el.naturalHeight || el.height];
    const scale = Math.min(1, large / Math.max(w, h));
    const canvas = canvasOf(w * scale, h * scale);
    canvas.getContext('2d').drawImage(el, 0, 0, canvas.width, canvas.height);
    return canvas;
  };
  // Lines and flat colours as PNG; a photograph would be too heavy.
  const drawn = async (canvas) => {
    const png = await toBlob(canvas, 'image/png');
    return png.size < 1500000 ? png : toBlob(canvas, 'image/jpeg', 0.9);
  };

  const { root, laid } = await lay(p, Math.max(1, 2 / (window.devicePixelRatio || 1)));
  try {
    const slides = [];
    for (const [n, { slide, page, shots }] of laid.entries()) {
      p.progress(`Preparing slide ${n + 1} of ${laid.length}…`);
      slides.push(await readPage(slide, page, shots));
    }
    return { slides, files, stills: slides.reduce((sum, slide) => sum + slide.stills, 0) };
  } finally {
    root.remove();
  }

  async function readPage(slide, page, shots) {
    const origin = page.getBoundingClientRect();
    const out = [];
    let stills = 0;
    // A turned element's box as it was before it was turned: about its middle.
    const boxOf = (el) => {
      const seen = el.getBoundingClientRect();
      const [w, h] = el.offsetWidth ? [el.offsetWidth, el.offsetHeight] : [seen.width, seen.height];
      return { x: round(seen.left + seen.width / 2 - w / 2 - origin.left), y: round(seen.top + seen.height / 2 - h / 2 - origin.top), w: round(w), h: round(h) };
    };
    const seenOf = (el) => {
      let seen = 1;
      for (let one = el; one && one !== page; one = one.parentElement) seen *= Number(getComputedStyle(one).opacity);
      return seen;
    };
    const run = (text, el, seen) => {
      const style = getComputedStyle(el);
      return {
        text, size: round(px(style.fontSize) * shrinkOf(style)), font: fontName(style.fontFamily), color: colorOf(style.color, seen),
        bold: Number(style.fontWeight) >= 600, italic: style.fontStyle === 'italic', underline: Boolean(el.closest('.is-underline')),
        gap: round(px(style.letterSpacing)),
      };
    };
    const align = (el) => ({ center: 'center', right: 'right', end: 'right', justify: 'justify' }[getComputedStyle(el).textAlign] || 'left');
    // One block of the page as one paragraph.
    const line = (el, seen, more = {}) => ({
      runs: (el.childElementCount ? [...el.childNodes] : [el]).filter((node) => node.textContent)
        .map((node) => run(node.textContent.replace(/\u200b/g, ''), node.nodeType === 1 ? node : el, seen)),
      align: align(el), lh: round(px(getComputedStyle(el).lineHeight)), before: 0, ...more,
    });
    const between = (rows) => rows.map((row, n) => (n ? Math.max(0, round(row.getBoundingClientRect().top - rows[n - 1].getBoundingClientRect().bottom)) : 0));
    const words = (box, lines, more = {}) => { if (lines.some((one) => one.runs.length)) out.push({ t: 'text', ...box, lines, ...more }); };
    const oneLine = (el) => {
      const range = document.createRange();
      range.selectNodeContents(el);
      return range.getBoundingClientRect().height < px(getComputedStyle(el).lineHeight) * 1.6;
    };
    // Another font takes more or less room: a text on one line gets some to spare,
    // so it stays on one line. `rows` lie in `box` and share its alignment.
    const roomy = (box, rows) => {
      const single = rows.every(oneLine);
      const holder = rows[0].closest('.p-text:not(.is-placed)');
      let [low, high] = [0, WIDTH];
      if (holder && !rows[0].classList.contains('is-placed')) {
        const [place, style] = [boxOf(holder), getComputedStyle(holder)];
        [low, high] = [place.x + px(style.paddingLeft), place.x + place.w - px(style.paddingRight)];
      }
      const side = align(rows[0]);
      const more = single ? Math.max(24, box.w * 0.3) : 12;
      const left = side === 'left' || side === 'justify' ? 0 : Math.min(more / (side === 'center' ? 2 : 1), Math.max(0, box.x - low));
      const right = side === 'right' ? 0 : Math.min(more / (side === 'center' ? 2 : 1), Math.max(0, high - box.x - box.w));
      const both = Math.min(left, right); // a centred text keeps its middle
      const [x, w] = side === 'center' ? [box.x - both, box.w + 2 * both] : [box.x - left, box.w + left + right];
      return { ...box, x: round(x), w: round(w) };
    };
    // Lines of a text written as such ("\n"), or drawn as rows.
    const linesOf = (el, seen) => {
      const rows = [...el.querySelectorAll(':scope > .p-line')];
      if (!rows.length) return el.textContent.split('\n').map((text) => ({ ...line(el, seen), runs: [run(text, el, seen)] }));
      const gaps = between(rows);
      return rows.map((row, n) => {
        const listed = row.classList.contains('is-listed');
        const style = getComputedStyle(row);
        return line(row, seen, {
          before: gaps[n], indent: round(px(style.marginLeft)),
          ...(listed ? { mark: row.dataset.mark, markColor: colorOf(getComputedStyle(row, '::before').color, seen), hang: round(px(style.fontSize) * 1.15) } : {}),
        });
      });
    };

    function readText(box) {
      const seen = seenOf(box);
      if (box.closest('.is-media')) { // the band behind the words of a full picture
        const place = boxOf(box);
        out.push({ t: 'shape', kind: 'rect', ...place, fill: ['000000', box.classList.contains('is-placed') ? 0.62 : 0.72], fade: !box.classList.contains('is-placed') });
      }
      let body = [];
      const flush = () => {
        if (!body.length) return;
        const boxes = body.map(boxOf);
        const x = Math.min(...boxes.map((one) => one.x));
        const [first, last] = [boxes[0], boxes.at(-1)];
        const gaps = between(body);
        words(roomy({ x, y: first.y, w: round(Math.max(...boxes.map((one) => one.x + one.w)) - x), h: round(last.y + last.h - first.y) }, body), body.map((row, n) => line(row, seen, { before: gaps[n] })));
        body = [];
      };
      for (const el of box.children) {
        if (el.localName === 'h2') { flush(); words(roomy(boxOf(el), [el]), [line(el, seen)], { title: true }); continue; }
        if (el.classList.contains('p-options')) { flush(); [...el.children].forEach((li) => readOption(li, seen)); continue; }
        if (el.localName === 'ul' || el.localName === 'ol') {
          flush();
          const rows = [...el.children];
          const gaps = between(rows);
          const place = boxOf(el);
          words(roomy(place, rows), rows.map((row, n) => line(row, seen, {
            before: gaps[n], mark: el.localName === 'ol' ? `${n + 1}.` : '•', markColor: colorOf(getComputedStyle(row, '::marker').color, seen), hang: round(px(getComputedStyle(el).paddingLeft)),
          })));
        } else body.push(el);
      }
      flush();
    }
    // An answer of a question: its card, its letter and its words.
    function readOption(li, seen) {
      const style = getComputedStyle(li);
      const [letter, text] = li.children;
      out.push({ t: 'shape', kind: 'round', ...boxOf(li), radius: px(style.borderTopLeftRadius), fill: colorOf(style.backgroundColor, seen) });
      const card = getComputedStyle(letter);
      out.push({ t: 'shape', kind: 'round', ...boxOf(letter), radius: px(card.borderTopLeftRadius), fill: colorOf(card.backgroundColor, seen), lines: [{ ...line(letter, seen), align: 'center' }], free: true, pad: [0, 0, 0, 0] });
      words(boxOf(text), [line(text, seen)], { middle: true });
    }

    // The part of a picture its frame shows: where that is, and what is cut off.
    const partOf = (el, frame) => {
      const style = getComputedStyle(el);
      const [nw, nh] = [el.naturalWidth || el.width, el.naturalHeight || el.height];
      let { x, y, w, h } = boxOf(frame);
      const inner = { x: x + el.offsetLeft, y: y + el.offsetTop, w: el.offsetWidth, h: el.offsetHeight };
      if (style.objectFit !== 'fill' && nw && nh) {
        const scale = Math[style.objectFit === 'cover' ? 'max' : 'min'](inner.w / nw, inner.h / nh);
        Object.assign(inner, { x: inner.x + (inner.w - nw * scale) / 2, y: inner.y + (inner.h - nh * scale) / 2, w: nw * scale, h: nh * scale });
      }
      const [left, top] = [Math.max(x, inner.x), Math.max(y, inner.y)];
      const [right, bottom] = [Math.min(x + w, inner.x + inner.w), Math.min(y + h, inner.y + inner.h)];
      return {
        x: round(left), y: round(top), w: round(right - left), h: round(bottom - top),
        crop: [(left - inner.x) / inner.w, (top - inner.y) / inner.h, 1 - (right - inner.x) / inner.w, 1 - (bottom - inner.y) / inner.h].map((cut) => Math.max(0, Math.round(cut * 10000) / 10000)),
      };
    };
    async function readMedia(box, item, more) {
      const el = box.querySelector('img, canvas');
      if (!el || !(el.naturalWidth || el.width)) return;
      const part = { ...partOf(el, box), ...more, alt: item.title || '' };
      if (part.w <= 0 || part.h <= 0) return;
      if (el.localName === 'canvas') { // a video, as the picture it starts with
        const file = await keep(`video ${item.media}`, () => toBlob(still(el), 'image/jpeg', 0.88));
        const plays = item.media.endsWith('.mp4') && !part.crop.some((cut) => cut > 0.002);
        if (!plays) stills += 1;
        out.push(plays ? { t: 'video', ...part, media: item.media, file } : { t: 'picture', ...part, file });
      } else out.push({ t: 'picture', ...part, media: item.media });
    }

    async function readItem(el) {
      const item = slide.items[el.dataset.item];
      const seen = seenOf(el);
      const style = getComputedStyle(el);
      const more = { r: item.r || 0, o: seen };
      const fill = colorOf(style.backgroundColor, seen);
      if (item.type === 'media') return readMedia(el, item, more);
      if (item.type === 'line' || item.type === 'arrow') {
        const sheet = boxOf(el.parentElement);
        const stroke = getComputedStyle(el.querySelector('.p-stroke'));
        const at = (x, y) => [round(sheet.x + (sheet.w * x) / 100), round(sheet.y + (sheet.h * y) / 100)];
        const [from, to] = [at(item.x, item.y), at(item.x2, item.y2)];
        const [dx, dy] = [to[0] - from[0], to[1] - from[1]];
        return out.push({
          t: 'line', from, to, ...(item.bend ? { by: [round((from[0] + to[0]) / 2 + dy * 0.35 * item.bend), round((from[1] + to[1]) / 2 - dx * 0.35 * item.bend)] } : {}),
          stroke: colorOf(stroke.stroke, seen), width: item.bend ? (px(stroke.strokeWidth) * sheet.h) / 100 : px(stroke.strokeWidth), dash: Boolean(item.dash), end: item.type === 'arrow', start: Boolean(item.both),
        });
      }
      const box = boxOf(el);
      if (item.type === 'text') {
        const pad = [style.paddingLeft, style.paddingTop, style.paddingRight, style.paddingBottom].map(px);
        return words(fill || item.r ? box : roomy(box, [...el.querySelectorAll(':scope > .p-line')].length ? [...el.querySelectorAll(':scope > .p-line')] : [el]), linesOf(el, seen), { ...more, fill, pad });
      }
      if (item.type === 'icon') {
        if (fill) out.push({ t: 'shape', kind: 'ellipse', ...box, ...more, fill });
        const glyph = el.querySelector('svg');
        const place = glyph.getBoundingClientRect();
        const side = Math.min(place.width, place.height);
        const [w, h] = item.r ? [box.w, box.h].map((edge) => edge * (fill ? 0.62 : 1)) : [place.width, place.height];
        const edge = item.r ? Math.min(w, h) : side; // the drawing itself is square
        const color = getComputedStyle(glyph).color;
        const file = await keep(`icon ${item.icon} ${color}`, async () => {
          const copy = glyph.cloneNode(true);
          for (const [name, value] of [['xmlns', 'http://www.w3.org/2000/svg'], ['width', 384], ['height', 384], ['fill', 'none'], ['stroke', color], ['color', color], ['stroke-width', 1.6], ['stroke-linecap', 'round'], ['stroke-linejoin', 'round']]) copy.setAttribute(name, value);
          return toBlob(still(await loadImage(`data:image/svg+xml;charset=utf-8,${encodeURIComponent(new XMLSerializer().serializeToString(copy))}`)), 'image/png');
        });
        return out.push({ t: 'picture', x: round(box.x + (box.w - edge) / 2), y: round(box.y + (box.h - edge) / 2), w: round(edge), h: round(edge), ...more, file, alt: '' });
      }
      if (item.type === 'chart') {
        const svg = el.querySelector('svg');
        const ink = (name) => colorOf(getComputedStyle(el).getPropertyValue(name).trim() || '#888');
        return out.push({
          t: 'chart', ...box, kind: item.kind, rows: item.rows, size: round((item.size * boxOf(el.parentElement).h) / 100), font: fontName(style.fontFamily), fill,
          color: colorOf(getComputedStyle(svg).color), soft: ink('--s-soft'), rule: ink('--s-line'),
          series: p.seriesOf(item).map((value) => colorOf(value.replace(/^var\((--[\w-]+), (#\w+)\)$/, (_, name, own) => getComputedStyle(el).getPropertyValue(name).trim() || own))),
        });
      }
      if (item.type === 'table') {
        const rows = [...el.querySelectorAll('tr')];
        const cell = el.querySelector('td, th');
        const own = getComputedStyle(cell);
        return out.push({
          t: 'table', ...box, columns: [...rows[0].children].map((one) => round(one.getBoundingClientRect().width)), heights: rows.map((row) => round(row.getBoundingClientRect().height)),
          rows: rows.map((row) => [...row.children].map((one) => one.textContent)), head: Boolean(item.head), size: px(style.fontSize), font: fontName(style.fontFamily),
          color: colorOf(style.color, seen), fill: colorOf(getComputedStyle(el.querySelector('table')).backgroundColor, seen), pad: [px(own.paddingLeft), px(own.paddingTop)],
          rule: colorOf(getComputedStyle(rows.at(-1).firstElementChild).borderBottomColor), accent: colorOf(getComputedStyle(el).getPropertyValue('--s-accent').trim() || '#ff682c'),
        });
      }
      if (!['rect', 'ellipse', 'shape'].includes(item.type)) return undefined; // a layer's button has nothing to switch here
      const outline = el.querySelector('.p-outline');
      const drawnBy = outline ? getComputedStyle(outline) : null;
      const width = outline ? (drawnBy.stroke === 'none' ? 0 : px(drawnBy.strokeWidth)) : px(style.borderTopWidth);
      const inset = outline ? 0 : width / 2; // a CSS border lies inside its box
      const text = el.querySelector('.p-words');
      const pad = text ? ['paddingLeft', 'paddingTop', 'paddingRight', 'paddingBottom'].map((side) => px(getComputedStyle(text)[side])) : null;
      return out.push({
        t: 'shape', kind: item.type === 'shape' ? item.shape : item.round ? 'round' : item.type, x: box.x + inset, y: box.y + inset, w: box.w - 2 * inset, h: box.h - 2 * inset, ...more,
        radius: px(style.borderTopLeftRadius), fill: outline ? (drawnBy.fill === 'none' ? null : colorOf(drawnBy.fill, seen)) : fill,
        stroke: width ? colorOf(outline ? drawnBy.stroke : style.borderTopColor, seen) : null, width, dash: Boolean(item.dash), ...(text ? { lines: linesOf(text, seen), pad, free: oneLine(text) } : {}),
      });
    }

    // A 3D view: its picture, which opens the live model, the labels, and a code for phones.
    async function readView(view, shot) {
      const model = p.modelsById[shot.model];
      const link = model.private ? null : model.link;
      const box = boxOf(view);
      const image = view.querySelector('img');
      const file = await keep(shot.url, () => pictureOf(shot.url));
      out.push({ t: 'picture', ...partOf(image, view), file, alt: model.name, link });
      for (const pin of view.querySelectorAll('.t-pin')) {
        const [dot, label] = pin.children;
        const style = getComputedStyle(label);
        out.push({ t: 'shape', kind: 'ellipse', ...boxOf(dot), fill: colorOf(getComputedStyle(dot).backgroundColor), stroke: ['ffffff', 1], width: 2 });
        const place = label.getBoundingClientRect();
        out.push({ t: 'shape', kind: 'round', x: round(place.left - origin.left), y: round(place.top - origin.top), w: round(place.width + 4), h: round(place.height), radius: px(style.borderTopLeftRadius), fill: colorOf(style.backgroundColor), lines: [{ ...line(label, 1), align: 'center' }], free: true, pad: [2, 0, 2, 0] });
      }
      const side = Math.min(92, Math.min(box.w, box.h) * 0.2);
      if (!link || side < 56) return;
      const code = await keep(`qr ${shot.model}`, async () => (await fetch(await p.mediaUrl(`qr-${shot.model}.png`))).blob());
      const corner = { x: round(box.x + box.w - side - 18), y: round(box.y + box.h - side - 18), w: side, h: side };
      out.push({ t: 'picture', ...corner, file: code, alt: `QR code for ${link}`, link });
    }

    const sheet = page.querySelector(':scope > .p-slide .p-canvas:not(.p-bg)');
    const views = [...page.querySelectorAll('.t-view')];
    if (views[0]?.classList.contains('is-placed')) await readView(views[0], shots[0]);
    if (sheet) {
      const parts = [...sheet.children];
      const media = parts.filter((el) => el.matches('.p-media:not(.p-item)'));
      for (const el of media) await readMedia(el, slide, {});
      for (const el of parts.filter((one) => one.matches('.p-qr'))) {
        const image = el.querySelector('img');
        if (!image?.naturalWidth) continue;
        out.push({ t: 'shape', kind: 'round', ...boxOf(el), radius: px(getComputedStyle(el).borderTopLeftRadius), fill: ['ffffff', 1] });
        out.push({ t: 'picture', ...partOf(image, el), file: await keep(image.src, () => toBlob(still(image), 'image/png')), alt: image.alt });
      }
      parts.filter((el) => el.matches('.p-text')).forEach(readText);
      parts.filter((el) => el.matches('.p-nth')).forEach((el) => words(roomy(boxOf(el), [el]), [line(el, 1)]));
      for (const el of parts.filter((one) => one.matches('.p-item'))) await readItem(el);
      const logo = sheet.querySelector(':scope > .p-logo');
      if (logo?.naturalWidth) out.push({ t: 'picture', ...partOf(logo, logo), x: boxOf(logo).x, y: boxOf(logo).y, w: boxOf(logo).w, h: boxOf(logo).h, crop: [0, 0, 0, 0], file: await keep(logo.src, () => toBlob(still(logo, 800), 'image/png')), alt: '' });
    }
    for (const [n, view] of views.entries()) if (!view.classList.contains('is-placed')) await readView(view, shots[n]);

    const answer = slide.quiz?.kind === 'choice' && p.rightOf(slide) !== null ? `✓ ${'ABCDEF'[p.rightOf(slide)]}. ${p.optionsOf(slide)[p.rightOf(slide)]}` : '';
    return {
      parts: out, stills, transition: slide.transition || p.deck.transition, notes: [slide.notes?.trim(), answer].filter(Boolean).join('\n\n'),
      color: slide.layout === 'page' ? ['ffffff', 1] : colorOf(p.groundOf(slide)), ground: await groundOf(slide, page),
    };
  }

  // What lies under everything else and cannot be taken apart: a PDF page, a
  // design's artwork, a background picture. null: the colour is all there is.
  async function groundOf(slide, page) {
    if (slide.layout === 'page') {
      const source = page.querySelector('.p-slide > canvas');
      const place = source.getBoundingClientRect();
      const origin = page.getBoundingClientRect();
      const canvas = canvasOf(WIDTH * 1.5, HEIGHT * 1.5);
      const pen = canvas.getContext('2d');
      pen.fillStyle = '#fff';
      pen.fillRect(0, 0, canvas.width, canvas.height);
      const scale = Math.min(place.width / source.width, place.height / source.height);
      const [w, h] = [source.width * scale, source.height * scale];
      pen.drawImage(source, (place.left - origin.left + (place.width - w) / 2) * 1.5, (place.top - origin.top + (place.height - h) / 2) * 1.5, w * 1.5, h * 1.5);
      return keep(`page ${slide.page} ${place.width}`, () => drawn(canvas));
    }
    const text = page.querySelector('.p-text');
    const bar = text && !['none', 'normal'].includes(getComputedStyle(text, '::before').content);
    if (!bar && !page.querySelector('.p-decor, .p-bg')) return null;
    const copy = page.cloneNode(true);
    const pictures = [...page.querySelectorAll('.p-bg img')];
    copy.querySelectorAll('.t-view').forEach((view) => { if (view.classList.contains('is-placed')) view.remove(); else view.replaceChildren(); });
    copy.querySelectorAll('.p-canvas:not(.p-bg) > *').forEach((part) => {
      if (!part.matches('.p-text') || part.closest('.is-media')) part.remove();
      else [...part.children].forEach((child) => { child.style.visibility = 'hidden'; });
    });
    copy.querySelectorAll('.p-bg img').forEach((image, n) => { image.src = pictures[n].naturalWidth ? still(pictures[n]).toDataURL('image/jpeg', 0.9) : ''; });
    copy.setAttribute('xmlns', 'http://www.w3.org/1999/xhtml');
    const face = copy.querySelector('.p-decor text') ? await monoFace() : '';
    const css = [...document.querySelectorAll('style')].map((style) => style.textContent).join('\n');
    const markup = new XMLSerializer().serializeToString(copy);
    // Slides that share a design share its picture.
    return keep(`ground ${markup}`, async () => {
      const holder = document.createElement('style');
      holder.textContent = `*, ::before, ::after { box-sizing:border-box; } ${css} ${face}`;
      const image = await loadImage(`data:image/svg+xml;charset=utf-8,${encodeURIComponent(`<svg xmlns="http://www.w3.org/2000/svg" width="${WIDTH}" height="${HEIGHT}"><foreignObject width="100%" height="100%"><div xmlns="http://www.w3.org/1999/xhtml">${new XMLSerializer().serializeToString(holder)}${markup}</div></foreignObject></svg>`)}`);
      const canvas = canvasOf(WIDTH * 1.5, HEIGHT * 1.5);
      canvas.getContext('2d').drawImage(image, 0, 0, canvas.width, canvas.height);
      return drawn(canvas);
    }).catch((error) => { console.warn('The artwork of a slide could not be drawn', error); return null; });
  }

  // The letters on a drawing: a picture has no way to load a font by itself.
  async function monoFace() {
    monoFace.css ||= fetch(new URL('jetbrains-mono-latin.woff2', new URL(p.fontFiles, document.baseURI))).then((response) => response.blob()).then((blob) => new Promise((resolve) => {
      const reader = new FileReader();
      reader.onload = () => resolve(`@font-face { font-family:"Talk Mono"; font-weight:100 800; src:url(${reader.result}); }`);
      reader.readAsDataURL(blob);
    })).catch(() => '');
    return monoFace.css;
  }
}
