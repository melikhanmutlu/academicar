// The slide editor of presenter mode (templates/presenter.html), loaded when it
// is first opened: the slide rail (order, thumbnails), the form of the current
// slide, the talk-wide design, undo and file uploads. presenter.js owns the
// talk and draws it; every change here goes through change().

const MAX_STEPS = 12;
const HISTORY = 100;
const PLAIN = ['title', 'section', 'text', 'text_media', 'media', 'blank', 'model', 'compare', 'qr', 'references'];
const NAMES = {
  page: 'PDF page', title: 'Title', section: 'Section title', text: 'Text', text_media: 'Text + picture', media: 'Picture or video',
  blank: 'Empty slide', model: '3D model', compare: 'Two models', qr: 'QR code', references: 'References',
};
const TEXT_LABEL = { title: 'Subtitle', section: 'Subtitle', media: 'Caption', references: 'References (one per line)' };
const $ = (id) => document.getElementById(id);

export function createEditor(p) {
  const { data, modelsById } = p;
  let models = Object.values(modelsById); // grows with models from other projects
  const rail = $('rail');
  const list = $('slide-list');
  const panel = $('edit-panel');
  const menu = $('layout-menu');
  const pageThumbs = new Map(); // page -> canvas
  const editor = { open: false, toggle, shown, stepped, looked: () => drawRail(), key: (event) => items.key(event) };

  // ---- undo ----
  let past = [p.talkJson()];
  let at = 0;
  let typing = null; // typing in one field undoes as one step

  function change(edit, { field = null } = {}) {
    const slide = p.current;
    const key = edit(slide) ?? p.current?._k;
    const now = p.talkJson();
    if (now !== past[at]) {
      past.length = at + 1;
      const merge = field && typing?.field === `${key}:${field}` && Date.now() - typing.time < 2000 && at > 0;
      if (merge) past[at] = now;
      else { past.push(now); at += 1; }
      if (past.length > HISTORY) { past.shift(); at -= 1; }
      typing = field ? { field: `${key}:${field}`, time: Date.now() } : null;
    }
    p.update(key);
    drawRail();
  }

  function travel(by) {
    if (!past[at + by]) return;
    const position = p.index;
    at += by;
    typing = null;
    p.replace(past[at]);
    p.update(p.slides[Math.min(position, p.slides.length - 1)]?._k);
    drawRail();
  }
  $('undo-btn').addEventListener('click', () => travel(-1));
  $('redo-btn').addEventListener('click', () => travel(1));
  window.addEventListener('keydown', (event) => {
    if (!editor.open || !(event.ctrlKey || event.metaKey) || event.target.closest?.('input, textarea, [contenteditable]')) return;
    const key = event.key.toLowerCase();
    if (key !== 'z' && key !== 'y') return;
    event.preventDefault();
    travel(key === 'y' || event.shiftKey ? 1 : -1);
  });

  // ---- the rail ----
  function thumbnail(slide) {
    const box = document.createElement('div');
    box.className = 'p-thumb';
    if (slide.layout === 'page') {
      const drawn = pageThumbs.get(slide.page) || document.createElement('canvas');
      if (!pageThumbs.has(slide.page)) {
        pageThumbs.set(slide.page, drawn);
        p.renderPage(slide.page, drawn, 180).then(() => { drawn.dataset.ready = '1'; drawRail(); }).catch(() => {});
      }
      const copy = document.createElement('canvas');
      copy.width = drawn.width;
      copy.height = drawn.height;
      copy.getContext('2d').drawImage(drawn, 0, 0);
      box.append(copy, p.pageOver(slide, copy, true));
    } else {
      const el = document.createElement('div');
      box.append(el);
      requestAnimationFrame(() => p.drawMade(slide, el, { thumb: true })); // measured once it is in the page
    }
    if (slide.layout === 'page' && (slide.model_id || p.heldFrom(slide))) {
      const tag = document.createElement('span');
      tag.className = 'p-tag';
      tag.textContent = '3D';
      box.append(tag);
    }
    return box;
  }

  const nameOf = (slide) => (slide.layout === 'page' ? `Page ${slide.page}`
    : slide.title?.trim() || modelsById[slide.model_id]?.name || NAMES[slide.layout]);

  function drawRail() {
    const current = p.current?._k;
    const known = new Map([...list.children].map((li) => [li.dataset.sign, li]));
    const { scrollTop, scrollLeft } = list;
    list.replaceChildren(...p.slides.map((slide, n) => {
      // Only what changed is drawn again.
      const sign = JSON.stringify([slide, p.ownModel(p.heldFrom(slide)), slide.layout === 'page' && pageThumbs.get(slide.page)?.dataset.ready, p.deck.design, slide.layout === 'section' && p.slides.filter((s) => s.layout === 'section').indexOf(slide), p.deck.theme, p.deck.accent, p.deck.font, p.deck.heading, p.deck.logo, p.onSlide(slide) && (p.looks.get(p.lookKey(slide)) || '').length]);
      let li = known.get(sign);
      if (!li) {
        li = document.createElement('li');
        li.dataset.sign = sign;
        li.draggable = true;
        const button = document.createElement('button');
        button.type = 'button';
        button.className = 'p-pick';
        const number = document.createElement('span');
        number.className = 'p-number';
        button.append(number, thumbnail(slide));
        li.append(button);
      }
      li.dataset.key = slide._k;
      li.classList.toggle('is-current', slide._k === current);
      li.classList.toggle('is-skipped', Boolean(slide.skip));
      li.querySelector('.p-number').textContent = String(n + 1);
      const pick = li.querySelector('.p-pick');
      pick.setAttribute('aria-label', `Slide ${n + 1}: ${nameOf(slide)}${slide.skip ? ' (hidden)' : ''}`);
      pick.setAttribute('aria-current', String(slide._k === current));
      return li;
    }));
    Object.assign(list, { scrollTop, scrollLeft });
    $('undo-btn').disabled = at === 0;
    $('redo-btn').disabled = at === past.length - 1;
  }

  const indexOfKey = (key) => p.slides.findIndex((slide) => slide._k === Number(key));
  list.addEventListener('click', (event) => {
    const li = event.target.closest('li');
    if (li) p.show(indexOfKey(li.dataset.key), 0);
  });

  // Drag to reorder: a line shows where the slide will land.
  let dragged = null;
  let landing = null;
  const across = () => getComputedStyle(list).flexDirection === 'row'; // a strip on phones
  const clearLanding = () => { list.querySelectorAll('.is-before, .is-after').forEach((li) => li.classList.remove('is-before', 'is-after')); };
  list.addEventListener('dragstart', (event) => {
    dragged = event.target.closest('li')?.dataset.key;
    event.dataTransfer.effectAllowed = 'move';
    event.dataTransfer.setData('text/plain', '');
  });
  list.addEventListener('dragover', (event) => {
    if (!dragged) return;
    event.preventDefault();
    const li = event.target.closest('li');
    if (!li) return;
    const box = li.getBoundingClientRect();
    const after = across() ? event.clientX > box.left + box.width / 2 : event.clientY > box.top + box.height / 2;
    landing = { key: li.dataset.key, after };
    clearLanding();
    li.classList.add(after ? 'is-after' : 'is-before');
  });
  list.addEventListener('drop', (event) => {
    if (!dragged || !landing) return;
    event.preventDefault();
    const from = indexOfKey(dragged);
    let to = indexOfKey(landing.key) + (landing.after ? 1 : 0);
    if (from < to) to -= 1;
    if (from !== to) change(() => { const [slide] = p.slides.splice(from, 1); p.slides.splice(to, 0, slide); return slide._k; });
  });
  list.addEventListener('dragend', () => { dragged = null; landing = null; clearLanding(); });

  // ---- a PowerPoint file: its pages, or slides to edit ----
  if (data.not_editable) {
    $('editable-note').textContent = 'This file could not be turned into editable slides, so its pages are shown.';
    $('make-editable').textContent = 'Try again';
  }
  $('make-editable').addEventListener('click', async (event) => {
    event.currentTarget.disabled = true;
    try {
      await p.saveNow();
      const response = await fetch(data.editable_url, { method: 'POST', headers: { 'X-CSRFToken': data.csrf } });
      if (!response.ok) throw new Error('');
      p.reload();
    } catch {
      $('make-editable').disabled = false;
      $('editable-note').textContent = 'This needs internet. Check the connection and try again.';
    }
  });
  $('use-page').addEventListener('click', () => change((slide) => {
    const { from, model_id, scene_id, view, motion, steps, hold, box, pins, notes, skip, transition } = slide; // eslint-disable-line camelcase
    const page = { layout: 'page', page: from, model_id: model_id || null, scene_id: scene_id || null, view, motion, steps, hold, box, pins, notes, skip, transition };
    for (const key of Object.keys(slide)) if (key !== '_k') delete slide[key];
    Object.entries(page).forEach(([key, value]) => { if (value !== undefined) slide[key] = value; });
  }));

  // ---- adding, copying, removing ----
  const fresh = (layout) => ({
    layout, title: '', text: '',
    ...(['text_media', 'media'].includes(layout) ? { media: null } : {}),
    ...(layout === 'model' ? { model_id: models[0]?.id || null, scene_id: null } : {}),
    ...(layout === 'compare' ? {
      model_id: models[0]?.id || null, scene_id: null,
      b: { model_id: (models[1] || models[0])?.id || null, scene_id: null },
    } : {}),
    ...(layout === 'references' ? { title: 'References' } : {}),
    ...(layout === 'qr' ? { title: 'Open it on your phone', target: models[0]?.id || 'project' } : {}),
  });

  // Ready slides made of ordinary elements: everything on them can be moved,
  // written over or removed. Empty picture frames never reach the audience.
  const words = (text, x, y, w, size, more = {}) => ({ type: 'text', x, y, w, text, size, color: 'ink', ...more });
  const frame = (x, y, w, h) => ({ type: 'media', media: null, x, y, w, h });
  const heading = { title: { x: 5, y: 7, w: 90, h: 13 } };
  const small = { align: 'center', color: 'soft' };
  const numeral = (text, x, y, w, size, more = {}) => words(text, x, y, w, size, { font: 'heading', color: 'accent', bold: true, ...more });
  const ready = {
    agenda: () => ({
      ...fresh('text'), title: 'Contents', place: heading,
      items: ['First topic', 'Second topic', 'Third topic', 'Fourth topic'].flatMap((topic, n) => [
        numeral(`0${n + 1}`, 5, 25 + n * 16, 10, 7),
        words(topic, 16, 26.2 + n * 16, 76, 5.2),
        ...(n < 3 ? [{ type: 'line', x: 5, y: 38 + n * 16, x2: 93, y2: 38 + n * 16, color: 'soft', weight: 1, o: 30 }] : []),
      ]),
    }),
    figures: () => ({
      ...fresh('text'), title: 'Key figures', place: heading,
      items: [['128', 'patients in the study'], ['12', 'centres taking part'], ['0.6 mm', 'mean difference']].flatMap(([value, about], n) => [
        { type: 'rect', x: 5 + n * 30.7, y: 28, w: 28.6, h: 46, color: 'accent', fill: 'panel', weight: 0 },
        { type: 'rect', x: 5 + n * 30.7, y: 28, w: 28.6, h: 1, color: 'accent', fill: 'accent', weight: 0 },
        numeral(value, 7 + n * 30.7, 37, 26, 10),
        words(about, 7 + n * 30.7, 57, 24.6, 4.2, { color: 'soft' }),
      ]),
    }),
    columns: () => ({
      ...fresh('text'), title: 'Three points', place: heading,
      items: [['microscope', 'First point'], ['scan', 'Second point'], ['target', 'Third point']].flatMap(([icon, name], n) => [
        { type: 'icon', icon, x: 5 + n * 31.5, y: 27, w: 6.2, h: 11, color: 'accent' },
        words(name, 5 + n * 31.5, 43, 27, 5.4, { bold: true, font: 'heading' }),
        words('Explain it in one or two short sentences.', 5 + n * 31.5, 52, 27, 4, { color: 'soft', lh: 1.45 }),
      ]),
    }),
    steps: () => ({
      ...fresh('text'), title: 'How it was done', place: heading,
      items: ['Imaging', 'Segmentation', '3D model', 'Measurement'].flatMap((name, n) => [
        ...(n < 3 ? [{ type: 'arrow', x: 17.5 + n * 23.3, y: 44, x2: 25.3 + n * 23.3, y2: 44, color: 'soft', weight: 1 }] : []),
        { type: 'ellipse', x: 5 + n * 23.3, y: 34, w: 11.25, h: 20, color: 'accent', fill: n ? 'panel' : 'accent', weight: n ? 1 : 0, text: String(n + 1), ink: n ? 'accent' : 'white', size: 7, bold: true, font: 'heading' },
        words(name, 5 + n * 23.3, 60, 20, 4.8, { bold: true }),
        words('What was done, in a few words.', 5 + n * 23.3, 68, 19, 3.6, { color: 'soft' }),
      ]),
    }),
    quote: () => ({
      ...fresh('blank'),
      items: [
        numeral('“', 9, 12, 12, 26, { lh: 1 }),
        words('Write the sentence your audience should remember here.', 9, 34, 78, 8.4, { font: 'heading', lh: 1.25 }),
        { type: 'rect', x: 9, y: 74, w: 5, h: 0.8, color: 'accent', fill: 'accent', weight: 0 },
        words('Name, source, year', 9, 78, 70, 4, { color: 'soft' }),
      ],
    }),
    closing: () => ({ ...fresh('title'), title: 'Thank you', text: 'Name\nInstitution · e-mail' }),
    before_after: () => ({
      ...fresh('text'), title: 'Before and after surgery', place: heading,
      items: [frame(5, 22, 44, 62), frame(51, 22, 44, 62), words('Before', 5, 87, 44, 4.4, small), words('After', 51, 87, 44, 4.4, small)],
    }),
    ct_model: () => ({
      ...fresh('text'), title: 'CT and 3D model', place: heading, ...(models[0] ? { model_id: models[0].id, scene_id: null, box: { x: 51, y: 20, w: 44, h: 65 } } : {}),
      items: [frame(5, 20, 44, 65), words('CT', 5, 87, 44, 4.4, small), words('3D model', 51, 87, 44, 4.4, small)],
    }),
    timeline: () => ({
      ...fresh('text'), title: 'Course of the case', place: heading,
      items: [
        { type: 'line', x: 8, y: 48, x2: 92, y2: 48, color: 'soft', weight: 1 },
        ...['Injury', 'First visit', 'Surgery', 'Follow-up'].flatMap((stage, n) => {
          const x = 5 + n * 23.33;
          const at = n ? { at: n } : {};
          return [
            { type: 'ellipse', x: x + 9.2, y: 46, w: 1.6, h: 2.84, color: 'accent', fill: 'accent', weight: 0, ...at },
            words('Date', x, 37, 20, 3.6, { ...small, ...at }),
            words(stage, x, 54, 20, 4.4, { align: 'center', bold: true, ...at }),
          ];
        }),
      ],
    }),
    findings: () => ({
      ...fresh('text'), title: 'Findings', place: heading,
      items: [{ type: 'table', x: 5, y: 24, w: 90, rows: [['Measurement', 'Before', 'After'], ['', '', ''], ['', '', ''], ['', '', '']], head: true, size: 4.2, color: 'ink' }],
    }),
  };

  function add(layout) {
    change(() => {
      const slide = p.withKey(ready[layout] ? JSON.parse(JSON.stringify(ready[layout]())) : fresh(layout));
      if (slide.box) p.ensureSplit();
      p.slides.splice(p.current ? p.index + 1 : p.slides.length, 0, slide);
      return slide._k;
    });
    menu.hidden = true;
    $('add-slide').setAttribute('aria-expanded', 'false');
    if (['title', 'section', 'closing', 'text', 'text_media', 'qr'].includes(layout)) $('slide-title').focus();
  }
  $('add-slide').addEventListener('click', () => {
    menu.hidden = !menu.hidden;
    $('add-slide').setAttribute('aria-expanded', String(!menu.hidden));
    if (!menu.hidden) menu.querySelector('button').focus();
  });
  menu.addEventListener('click', (event) => {
    const button = event.target.closest('button[data-layout]');
    if (button) add(button.dataset.layout);
  });
  menu.addEventListener('keydown', (event) => {
    if (event.key !== 'Escape') return;
    menu.hidden = true;
    $('add-slide').setAttribute('aria-expanded', 'false');
    $('add-slide').focus();
  });

  // ---- the person's slide library ----
  let library = null;
  async function openLibrary() {
    if (!library) {
      const { createLibrary } = await import(data.library_js);
      library = createLibrary({
        data, thumbnail,
        insert(slide, needed) {
          needed.forEach((model) => { modelsById[model.id] ||= model; });
          models = Object.values(modelsById);
          change(() => {
            const copy = p.withKey(slide);
            if (copy.box) p.ensureSplit();
            p.slides.splice(p.current ? p.index + 1 : p.slides.length, 0, copy);
            return copy._k;
          });
        },
      });
    }
    return library;
  }
  const offline = () => p.notify('This needs internet. Check the connection and try again.');
  $('from-library').addEventListener('click', () => {
    menu.hidden = true;
    $('add-slide').setAttribute('aria-expanded', 'false');
    openLibrary().then((tools) => tools.open(), offline);
  });
  // What the slide looks like in a presentation with other choices. A page of
  // the file goes along as a picture.
  async function forLibrary(slide) {
    const { _k, page, ...kept } = JSON.parse(JSON.stringify(slide)); // eslint-disable-line no-unused-vars
    if (slide.layout === 'blank') kept.items?.forEach((item) => { if (item.text && !item.font && p.deck.font && !p.deck.design) item.font = p.deck.font; });
    if (slide.layout !== 'page') return kept;
    const canvas = document.createElement('canvas');
    await p.renderPage(slide.page, canvas, 1920 / Math.min(window.devicePixelRatio || 1, 2.5));
    const picture = await new Promise((resolve) => { canvas.toBlob(resolve, 'image/png'); });
    let refused = '';
    const name = await upload(new File([picture], 'page.png', { type: 'image/png' }), (text) => { refused = text; });
    if (!name) throw new Error(refused);
    return { ...kept, layout: 'blank', title: '', text: '', shape: canvas.width / canvas.height, bg: { color: '#ffffff', media: name } };
  }
  $('keep-slide').addEventListener('click', async (event) => {
    const el = event.currentTarget;
    const slide = p.current;
    el.disabled = true;
    let tools = null;
    try {
      tools = await openLibrary();
      const words = [slide.title, ...(slide.items || []).map((item) => item.text)].find((text) => text?.trim());
      await tools.keep(await forLibrary(slide), (words || (slide.layout === 'page' ? `${$('talk-title').value} · ${slide.page}` : nameOf(slide))).trim().split('\n')[0]);
      p.notify('Kept in your library. Add it to any presentation from + Slide.');
    } catch (error) {
      if (tools) p.notify(tools.reason(error)); else offline();
    }
    el.disabled = false;
  });

  const move = (by) => {
    const from = p.index;
    if (!p.slides[from + by]) return;
    change(() => { const [slide] = p.slides.splice(from, 1); p.slides.splice(from + by, 0, slide); return slide._k; });
  };
  $('move-up').addEventListener('click', () => move(-1));
  $('move-down').addEventListener('click', () => move(1));
  $('copy-slide').addEventListener('click', () => change((slide) => {
    const copy = p.withKey(JSON.parse(JSON.stringify(slide)));
    p.slides.splice(p.index + 1, 0, copy);
    return copy._k;
  }));
  // A PDF page is hidden, not lost; an extra copy of it can go.
  const removable = (slide) => slide.layout !== 'page' || p.slides.some((s) => s !== slide && s.page === slide.page);
  $('remove-slide').addEventListener('click', () => {
    if (!removable(p.current)) return;
    const { index } = p;
    change(() => { p.slides.splice(index, 1); return p.slides[Math.min(index, p.slides.length - 1)]?._k; });
  });
  $('skip-slide').addEventListener('change', (event) => change((slide) => {
    if (event.target.checked) slide.skip = true; else delete slide.skip;
  }));

  // ---- the current slide's form ----
  const layoutSelect = $('slide-layout');
  layoutSelect.append(...PLAIN.map((layout) => new Option(NAMES[layout], layout)));
  layoutSelect.addEventListener('change', () => change((slide) => {
    // Text, pictures and models stay with the slide where the new layout has them.
    const kept = { ...fresh(layoutSelect.value), ...slide, layout: layoutSelect.value };
    if (!['text', 'blank', 'model', 'compare'].includes(kept.layout)) ['model_id', 'scene_id', 'view', 'motion', 'steps', 'b'].forEach((key) => delete kept[key]);
    if (!['text', 'blank'].includes(kept.layout)) ['hold', 'box'].forEach((key) => delete kept[key]);
    if (kept.layout !== 'text') delete kept.tap;
    if (kept.layout !== 'blank') { delete kept.shape; delete kept.from; }
    if (!['text', 'blank', 'model'].includes(kept.layout)) delete kept.pins;
    if (kept.layout !== 'compare') delete kept.b;
    else { delete kept.steps; delete kept.motion; }
    if (['model', 'compare'].includes(kept.layout) && !kept.model_id) Object.assign(kept, { model_id: models[0]?.id || null, scene_id: null });
    if (kept.layout !== 'qr') delete kept.target;
    if (kept.layout !== slide.layout) delete kept.place; // the new layout brings its own places
    if (['model', 'compare'].includes(kept.layout)) { delete kept.items; delete kept.bg; }
    if (!['text_media', 'media'].includes(kept.layout)) { delete kept.media; delete kept.loop; }
    Object.keys(slide).forEach((key) => delete slide[key]);
    Object.assign(slide, kept);
  }));

  for (const [id, key] of [['slide-title', 'title'], ['slide-text', 'text']]) {
    $(id).addEventListener('input', () => change((slide) => { slide[key] = $(id).value; }, { field: key }));
  }
  $('text-reveal').addEventListener('change', (event) => {
    change((slide) => { if (event.target.checked) slide.reveal = true; else delete slide.reveal; });
    p.goToStep(0);
  });
  $('slide-notes').addEventListener('input', () => change((slide) => {
    if ($('slide-notes').value) slide.notes = $('slide-notes').value; else delete slide.notes;
  }, { field: 'notes' }));

  // ---- pictures and videos ----
  const mediaStatus = $('media-status');
  const say = (text, error = false) => { mediaStatus.textContent = text; mediaStatus.classList.toggle('is-error', error); };

  // An MP4 can hold a format browsers do not play (many phone recordings).
  const plays = (file) => new Promise((resolve) => {
    const video = document.createElement('video');
    const url = URL.createObjectURL(file);
    const done = (ok) => { URL.revokeObjectURL(url); resolve(ok); };
    video.muted = true;
    video.addEventListener('loadeddata', () => done(video.videoWidth > 0), { once: true });
    video.addEventListener('error', () => done(false), { once: true });
    setTimeout(() => done(true), 8000); // slow to answer: let the server decide
    video.src = url;
  });

  async function upload(file, status = say) {
    if (/^video\//.test(file.type) && !(await plays(file))) {
      status('This browser cannot play this video. Save it as an MP4 with H.264 video and try again.', true);
      return null;
    }
    status('Uploading…');
    const body = new FormData();
    body.append('file', file);
    try {
      const response = await fetch(data.media_url, { method: 'POST', body, headers: { 'X-CSRFToken': data.csrf }, credentials: 'same-origin' });
      const answer = await response.json().catch(() => ({}));
      if (!response.ok) throw new Error(answer.error || 'The file could not be uploaded. Try again.');
      status('');
      return answer.name;
    } catch (error) {
      status(error instanceof TypeError ? 'No connection. The file was not uploaded.' : error.message, true);
      return null;
    }
  }

  const items = p.createItems(p, change, upload);

  async function place(file) {
    const target = p.current; // the person may move on while it uploads
    const wants = target && ['text_media', 'media'].includes(target.layout);
    const name = await upload(file);
    if (!name) return;
    change(() => {
      if (wants && p.slides.includes(target)) { target.media = name; if (!p.isVideo(name)) delete target.loop; return p.current._k; }
      const slide = p.withKey({ ...fresh('media'), media: name });
      p.slides.splice(p.current ? p.index + 1 : p.slides.length, 0, slide);
      return slide._k;
    });
  }
  $('media-file').addEventListener('change', (event) => {
    const [file] = event.target.files;
    event.target.value = '';
    if (file) place(file);
  });
  $('media-choose').addEventListener('click', () => $('media-file').click());
  $('media-remove').addEventListener('click', () => change((slide) => { slide.media = null; delete slide.loop; }));
  $('media-loop').addEventListener('change', (event) => change((slide) => { if (event.target.checked) slide.loop = true; else delete slide.loop; }));
  const stage = $('stage');
  stage.addEventListener('dragover', (event) => {
    if (!editor.open || dragged || !event.dataTransfer.types.includes('Files')) return;
    event.preventDefault();
    stage.classList.add('is-dropping');
  });
  stage.addEventListener('dragleave', (event) => { if (!stage.contains(event.relatedTarget)) stage.classList.remove('is-dropping'); });
  stage.addEventListener('drop', async (event) => {
    stage.classList.remove('is-dropping');
    if (!editor.open || !event.dataTransfer.files.length) return;
    event.preventDefault();
    const files = [...event.dataTransfer.files];
    // On a slide's empty picture: into it. Elsewhere on a slide: an element where it was
    // dropped. Beside the slide, or on one without room: a slide for each file, in order.
    const sheet = event.target.closest('.p-slide .p-canvas');
    const waits = ['text_media', 'media'].includes(p.current?.layout) && !p.current.media;
    if (sheet && !waits && !['model', 'compare'].includes(p.current?.layout)) await items.drop(files, event);
    else for (const file of files) await place(file);
  });

  // ---- the 3D viewer ----
  const sceneOptions = (model, view) => [
    new Option('Opening view', ''),
    ...(view?.view ? [new Option('The view you set', 'view')] : []),
    ...(model?.scenes || []).map((scene) => new Option(scene.title, String(scene.id))),
  ];
  const fillScene = (select, model, view) => fill(select, sceneOptions(model, view), view.view ? 'view' : view.scene_id ? String(view.scene_id) : '');
  const setScene = (view, select) => {
    if (select.value === 'view') return;
    view.scene_id = select.value ? Number(select.value) : null;
    delete view.view;
  };
  const modelOptions = (none) => [
    ...(none ? [new Option('None', '')] : []), ...models.map((model) => new Option(model.name, model.id)),
    new Option('From another project…', 'other'),
  ];
  const motionOptions = (model) => [
    new Option('No movement', ''), new Option('Slow turn', 'turn'), new Option('Move closer', 'closer'),
    new Option('Section sweep', 'sweep'), ...(model?.parts > 1 ? [new Option('Separate the parts', 'explode')] : []),
  ];
  const fill = (select, options, value) => { select.replaceChildren(...options); select.value = value ?? ''; };

  // Models of the person's other projects, fetched when first asked for.
  let others = null;
  const borrow = $('models-dialog');
  $('models-close').addEventListener('click', () => borrow.close());
  function pickOther(done) {
    const listEl = $('models-list');
    const search = $('models-search');
    search.value = '';
    const draw = () => {
      const wanted = search.value.trim().toLowerCase();
      listEl.replaceChildren();
      for (const project of others) {
        const found = project.models.filter((model) => `${model.name} ${project.title}`.toLowerCase().includes(wanted));
        if (!found.length) continue;
        const heading = document.createElement('h3');
        heading.textContent = project.title;
        listEl.append(heading, ...found.map((model) => {
          const button = document.createElement('button');
          button.type = 'button';
          const picture = document.createElement('span');
          if (model.poster) { const img = new Image(); img.alt = ''; img.loading = 'lazy'; img.src = model.poster; picture.append(img); }
          button.append(picture, model.name);
          button.addEventListener('click', () => {
            if (!modelsById[model.id]) { modelsById[model.id] = model; models = Object.values(modelsById); }
            borrow.close();
            done(model.id);
          });
          return button;
        }));
      }
      if (!listEl.childElementCount) listEl.textContent = others.length ? 'No model with this name.' : 'Your other projects have no 3D model that can be shown.';
    };
    search.oninput = draw;
    borrow.showModal();
    if (others) { draw(); return; }
    listEl.textContent = 'Loading…';
    fetch(data.other_models_url, { credentials: 'same-origin' }).then((response) => {
      if (!response.ok) throw new Error(String(response.status));
      return response.json();
    }).then((answer) => { others = answer.projects; draw(); }).catch(() => { listEl.textContent = 'The models could not be loaded. Check the connection and try again.'; });
  }
  // A model select, with "From another project…" at its end.
  const onModel = (id, set) => $(id).addEventListener('change', () => {
    if ($(id).value !== 'other') { set($(id).value); return; }
    const slide = p.current;
    shown(slide); // the select shows the current model until another is chosen
    pickOther((modelId) => { if (p.current === slide) set(modelId); });
  });

  const pickModel = (id, side) => onModel(id, (value) => change((slide) => {
    const view = side ? slide.b : slide;
    Object.assign(view, { model_id: value || null, scene_id: null });
    ['view', 'motion', 'steps'].forEach((key) => delete view[key]);
    p.ensureSplit();
  }));
  const pickScene = (id, side) => $(id).addEventListener('change', () => {
    change((slide) => setScene(side ? slide.b : slide, $(id)));
    p.goToStep(0);
  });
  onModel('view-model', (value) => change((slide) => {
    ['view', 'motion', 'steps', 'hold', 'pins'].forEach((key) => delete slide[key]);
    if (!value) delete slide.box;
    Object.assign(slide, { model_id: value === 'hold' ? null : value || null, scene_id: null }, value === 'hold' ? { hold: true } : {});
    p.ensureSplit();
  }));
  // Beside the slide, or on the slide's own ground. What was placed by hand
  // keeps its size: the slide beside a model is half as wide.
  const reshape = (slide, by) => {
    const boxes = [...(slide.items || []), ...Object.values(slide.place || {})];
    if (by > 1 && boxes.some((box) => Math.max(box.x + (box.w || 0), box.x2 || 0) > 52)) return;
    boxes.forEach((box) => ['x', 'w', 'x2'].forEach((side) => { if (box[side] !== undefined) box[side] = Math.round(box[side] * by * 100) / 100; }));
  };
  $('view-place').addEventListener('change', (event) => change((slide) => {
    if (event.target.value === 'on') {
      slide.box = { x: 50, y: 6, w: 47, h: 88 };
      if (slide.layout !== 'page') reshape(slide, 0.5);
    } else {
      delete slide.box;
      if (slide.layout !== 'page') reshape(slide, 2);
      p.ensureSplit();
    }
  }));
  // The viewer as it stands now (camera, layers, cut, colours, light) becomes the slide's own view.
  const keepView = (view, side) => {
    const state = p.viewNow(side);
    if (!state) return false;
    view.view = state;
    view.scene_id = null;
    return true;
  };
  const viewKept = (ok) => p.notify(ok ? 'The slide now opens with this view.' : 'Open the 3D viewer beside the slide first (Split or 3D).');
  $('use-view').addEventListener('click', () => {
    let ok = false;
    const at = p.step;
    change((slide) => { ok = keepView(p.viewsOf(slide)[Math.min(at, p.viewsOf(slide).length - 1)], 0); });
    viewKept(ok);
  });
  $('use-views').addEventListener('click', () => {
    let ok = false;
    change((slide) => { ok = keepView(slide, 0) && keepView(slide.b, 1); });
    viewKept(ok);
  });
  $('qr-target').addEventListener('change', () => change((slide) => { slide.target = $('qr-target').value; }));
  // The slides after this one that can keep its model: up to the next slide with a model.
  const followers = () => {
    const rest = p.slides.slice(p.index + 1);
    const end = rest.findIndex(p.ownModel);
    return (end < 0 ? rest : rest.slice(0, end)).filter((slide) => ['page', 'text', 'blank'].includes(slide.layout));
  };
  $('hold-model').addEventListener('click', () => change(() => {
    const all = followers();
    const on = all.some((slide) => !slide.hold);
    all.forEach((slide) => {
      delete slide.box;
      if (!on) { delete slide.hold; return; }
      slide.hold = true;
      if (p.current.box) slide.box = { ...p.current.box }; // on these slides too
    });
  }));
  pickScene('view-scene');
  pickModel('left-model');
  pickScene('left-scene');
  pickModel('right-model', 'b');
  pickScene('right-scene', 'b');
  $('view-motion').addEventListener('change', (event) => {
    change((slide) => { if (event.target.value) slide.motion = event.target.value; else delete slide.motion; });
    p.goToStep(0);
  });
  $('add-step').addEventListener('click', () => {
    change((slide) => {
      // The next saved scene is the likely one: a talk usually walks through them in order.
      const views = p.viewsOf(slide);
      const ids = modelsById[slide.model_id].scenes.map((scene) => scene.id);
      const following = ids[ids.indexOf(views[views.length - 1].scene_id) + 1];
      slide.steps = [...(slide.steps || []), { scene_id: following ?? null, motion: null }];
    });
    p.goToStep((p.current.steps || []).length);
  });
  $('replay').addEventListener('click', () => { p.ensureSplit(); p.show(p.index); p.showViewers(p.current, true); });
  $('text-from-scene').addEventListener('click', () => change((slide) => {
    const scene = modelsById[slide.model_id]?.scenes.find((s) => s.id === slide.scene_id);
    if (scene) Object.assign(slide, { title: scene.title, text: scene.description });
  }));

  // Labels on the model: a click on it says where, the form says what.
  const waitForSpot = (on) => {
    $('add-pin').setAttribute('aria-pressed', String(on));
    $('pin-note').textContent = on ? 'Now click the spot on the model.' : '';
  };
  $('add-pin').addEventListener('click', () => {
    if ($('add-pin').getAttribute('aria-pressed') === 'true') { p.pick(null); waitForSpot(false); return; }
    const slide = p.current;
    const ok = p.pick((spot) => {
      waitForSpot(false);
      if (p.current !== slide) return;
      change(() => { slide.pins = [...(slide.pins || []), { ...spot, text: '' }]; });
      $('pin-list').lastElementChild?.querySelector('input').focus();
    });
    if (ok) waitForSpot(true);
    else p.notify('Open the 3D viewer beside the slide first (Split or 3D).');
  });
  function drawPins(slide) {
    const pins = slide.pins || [];
    const lines = [...$('pin-list').children];
    if (lines.length !== pins.length || $('pin-list').dataset.key !== String(slide._k)) {
      $('pin-list').dataset.key = slide._k;
      $('pin-list').replaceChildren(...pins.map((pin, n) => {
        const li = document.createElement('li');
        const words = document.createElement('input');
        Object.assign(words, { type: 'text', maxLength: 80, placeholder: 'What is here?' });
        words.setAttribute('aria-label', `Label ${n + 1}`);
        words.addEventListener('input', () => change((s) => { s.pins[n].text = words.value; }, { field: `pin${n}` }));
        const remove = document.createElement('button');
        Object.assign(remove, { type: 'button', className: 'p-remove', textContent: '✕' });
        remove.setAttribute('aria-label', `Remove label ${n + 1}`);
        remove.addEventListener('click', () => change((s) => { s.pins.splice(n, 1); if (!s.pins.length) delete s.pins; }));
        li.append(words, remove);
        return li;
      }));
    }
    [...$('pin-list').children].forEach((li, n) => setValue(li.firstElementChild, pins[n].text));
    $('add-pin').disabled = pins.length >= 12;
  }
  $('text-tap').addEventListener('change', (event) => change((slide) => { if (event.target.checked) slide.tap = true; else delete slide.tap; }));

  function drawSteps(slide) {
    const model = modelsById[slide.model_id];
    $('view-steps').replaceChildren(...(slide.steps || []).map((entry, n) => {
      const li = document.createElement('li');
      const go = document.createElement('button');
      Object.assign(go, { type: 'button', className: 'p-step', textContent: String(n + 1), title: 'Show this click' });
      go.setAttribute('aria-label', `Show click ${n + 1}`);
      go.addEventListener('click', () => p.goToStep(n + 1));
      const scene = document.createElement('select');
      scene.setAttribute('aria-label', `Scene on click ${n + 1}`);
      fillScene(scene, model, entry);
      scene.addEventListener('change', () => { change(() => setScene(entry, scene)); p.goToStep(n + 1); });
      const motion = document.createElement('select');
      motion.setAttribute('aria-label', `Movement on click ${n + 1}`);
      fill(motion, motionOptions(model), entry.motion || '');
      motion.addEventListener('change', () => { change(() => { entry.motion = motion.value || null; }); p.goToStep(n + 1); });
      const remove = document.createElement('button');
      Object.assign(remove, { type: 'button', className: 'p-remove', textContent: '✕' });
      remove.setAttribute('aria-label', `Remove click ${n + 1}`);
      remove.addEventListener('click', () => {
        change(() => { slide.steps.splice(n, 1); if (!slide.steps.length) delete slide.steps; });
        p.goToStep(Math.min(p.step, n));
      });
      li.append(go, scene, motion, remove);
      return li;
    }));
    stepped(p.step);
  }

  // ---- the whole talk ----
  // Ready designs: every card shows this presentation's own first slide in it.
  const designName = (key) => p.designs.designs.find((one) => one.key === key)?.name || '';
  let field = '';
  const wear = (key) => change(() => {
    if ((p.deck.design || '') === key) return;
    Object.assign(p.deck, key ? { design: key, theme: null, accent: null, font: null, heading: null } : { design: null, theme: 'light', accent: 'orange', font: 'sans', heading: null });
  });
  const drawCards = new IntersectionObserver((entries) => entries.forEach(({ isIntersecting, target }) => {
    if (!isIntersecting) return;
    drawCards.unobserve(target);
    target.draw();
  }), { rootMargin: '200px' });
  function designCard(key, name) {
    const card = document.createElement('li');
    const pick = document.createElement('button');
    Object.assign(pick, { type: 'button', className: 'p-design' });
    pick.dataset.value = key;
    pick.setAttribute('aria-label', name);
    pick.setAttribute('aria-pressed', String((p.deck.design || '') === key));
    const set = key ? { design: key } : { theme: 'light', accent: 'orange', font: 'sans' };
    const own = p.slides.find((slide) => slide.layout === 'title' && !slide.bg && !slide.items);
    const first = { layout: 'title', title: own?.title?.trim() || $('talk-title').value.trim(), text: own?.text || '' };
    const examples = [first, { layout: 'section', title: 'Results', text: '' }, { layout: 'text', title: 'Findings', text: 'First finding\nSecond finding\nThird finding' }, ready.figures()];
    const boxes = examples.map(() => { const box = document.createElement('div'); box.className = 'p-thumb'; box.append(document.createElement('div')); return box; });
    pick.append(...boxes);
    pick.draw = () => examples.forEach((slide, n) => p.drawMade(slide, boxes[n].firstChild, { thumb: true, set }));
    pick.addEventListener('click', () => {
      wear(key);
      $('design-list').querySelectorAll('.p-design').forEach((one) => one.setAttribute('aria-pressed', String(one === pick)));
    });
    const label = document.createElement('strong');
    label.textContent = name;
    card.append(pick, label);
    return card;
  }
  function drawDesigns() {
    $('design-fields').querySelectorAll('button').forEach((button) => button.setAttribute('aria-pressed', String(button.dataset.value === field)));
    const cards = p.designs.designs.filter((one) => !field || one.field === field).map((one) => designCard(one.key, one.name));
    $('design-list').replaceChildren(...(field ? [] : [designCard('', 'Plain')]), ...cards);
    $('design-list').scrollTop = 0;
    $('design-list').querySelectorAll('.p-design').forEach((pick) => drawCards.observe(pick));
  }
  function chooseDesign() {
    $('design-dialog').showModal();
    drawDesigns();
    $('design-list').querySelector('[aria-pressed="true"]')?.scrollIntoView({ block: 'nearest' });
  }
  editor.chooseDesign = chooseDesign;
  $('design-open').addEventListener('click', chooseDesign);
  $('design-close').addEventListener('click', () => $('design-dialog').close());
  $('design-fields').addEventListener('click', (event) => {
    const button = event.target.closest('button');
    if (button) { field = button.dataset.value; drawDesigns(); }
  });

  const fonts = () => p.kit.fontNames.map(([value, label]) => new Option(label, value));
  $('deck-font').append(new Option('As the design', ''), ...fonts());
  $('deck-heading').append(new Option('The same', ''), ...fonts());
  for (const key of ['transition', 'speed', 'font', 'heading']) {
    $(`deck-${key}`).addEventListener('change', (event) => {
      change(() => { if (event.target.value) p.deck[key] = event.target.value; else delete p.deck[key]; });
      if (key === 'transition') p.play();
    });
  }
  $('slide-transition').addEventListener('change', (event) => {
    change((slide) => { if (event.target.value) slide.transition = event.target.value; else delete slide.transition; });
    p.play();
  });
  // This slide's own background: a colour, a picture or both.
  const setGround = (slide, part) => {
    const ground = { ...slide.bg, ...part };
    Object.keys(ground).forEach((key) => { if (!ground[key]) delete ground[key]; });
    if (Object.keys(ground).length) slide.bg = ground; else delete slide.bg;
  };
  $('ground-color').addEventListener('input', (event) => change((slide) => setGround(slide, { color: event.target.value }), { field: 'ground' }));
  $('ground-choose').addEventListener('click', () => $('ground-file').click());
  $('ground-reset').addEventListener('click', () => change((slide) => { delete slide.bg; }));
  $('ground-file').addEventListener('change', async (event) => {
    const [file] = event.target.files;
    event.target.value = '';
    const slide = p.current;
    if (!file) return;
    const name = await upload(file, (text, error = false) => { $('ground-status').textContent = text; $('ground-status').classList.toggle('is-error', error); });
    if (name && p.slides.includes(slide)) change(() => { setGround(slide, { media: name }); });
  });
  for (const key of ['theme', 'accent']) {
    $(`deck-${key}`).addEventListener('click', (event) => {
      const button = event.target.closest('button[data-value]');
      if (button) change(() => { p.deck[key] = button.dataset.value || null; });
    });
  }
  $('deck-minutes').addEventListener('input', (event) => change(() => {
    const minutes = Math.round(Number(event.target.value));
    if (minutes > 0) p.deck.minutes = Math.min(600, minutes); else delete p.deck.minutes;
  }, { field: 'minutes' }));
  $('logo-file').addEventListener('change', async (event) => {
    const [file] = event.target.files;
    event.target.value = '';
    if (!file) return;
    const status = $('logo-status');
    const name = await upload(file, (text) => { status.textContent = text; });
    if (name) change(() => { p.deck.logo = name; });
  });
  $('logo-choose').addEventListener('click', () => $('logo-file').click());
  $('logo-remove').addEventListener('click', () => change(() => { p.deck.logo = null; }));
  $('talk-title').addEventListener('input', () => p.saveSoon());

  // ---- keeping the form in step with the slide ----
  const show = (id, on) => { $(id).hidden = !on; };
  const setValue = (el, value) => { if (el.value !== value) el.value = value; };

  function shown(slide) {
    if (!editor.open) return;
    [...list.children].forEach((li) => {
      const on = Number(li.dataset.key) === slide._k;
      if (on && !li.classList.contains('is-current')) requestAnimationFrame(() => li.scrollIntoView({ block: 'nearest', inline: 'nearest' }));
      li.classList.toggle('is-current', on);
      li.querySelector('.p-pick').setAttribute('aria-current', String(on));
    });
    const { layout } = slide;
    const page = layout === 'page';
    $('slide-heading').textContent = `Slide ${p.index + 1} of ${p.slides.length}`;
    $('move-up').disabled = p.index === 0;
    $('move-down').disabled = p.index >= p.slides.length - 1;
    $('remove-slide').disabled = !removable(slide);
    $('remove-slide').title = removable(slide) ? 'Delete this slide' : 'A page of the file cannot be deleted. Hide it instead.';
    $('skip-slide').checked = Boolean(slide.skip);
    show('form-layout', !page);
    show('editable-row', page && Boolean(data.editable_url));
    show('from-row', layout === 'blank' && slide.from >= 1 && slide.from <= p.pageCount);
    if (!page) layoutSelect.value = layout;
    show('form-text', !page && !['blank', 'model', 'compare'].includes(layout));
    $('slide-transition').value = slide.transition || '';
    show('form-ground', !page && !['model', 'compare'].includes(layout));
    $('ground-own').classList.toggle('is-on', Boolean(slide.bg?.color));
    $('ground-own').style.setProperty('--own', slide.bg?.color || '');
    if (slide.bg?.color) $('ground-color').value = slide.bg.color;
    $('ground-choose').textContent = slide.bg?.media ? 'Other picture' : 'Picture';
    $('ground-reset').disabled = !slide.bg;
    if (!page) {
      setValue($('slide-title'), slide.title);
      setValue($('slide-text'), slide.text);
      $('text-label').textContent = TEXT_LABEL[layout] || 'Text (one line per bullet)';
      show('reveal-row', ['text', 'text_media', 'references'].includes(layout));
      $('text-reveal').checked = Boolean(slide.reveal);
      show('tap-row', layout === 'text' && Boolean(modelsById[slide.model_id]));
      $('text-tap').checked = Boolean(slide.tap);
      show('text-from-scene', layout === 'text' && Boolean(modelsById[slide.model_id]?.scenes.some((s) => s.id === slide.scene_id)));
    }
    setValue($('slide-notes'), slide.notes || '');
    show('form-qr', layout === 'qr');
    if (layout === 'qr') {
      const own = modelsById[slide.target];
      fill($('qr-target'), [
        ...models.map((model) => new Option(model.name, model.id)), new Option('The project page', 'project'),
        ...(data.links.talk || slide.target === 'talk' ? [new Option('This presentation (viewer link)', 'talk')] : []),
      ], slide.target);
      $('qr-note').textContent = slide.target === 'talk' && !data.links.talk ? 'The viewer link is off, so this slide is left out. Turn it on under Save and share.'
        : slide.target !== 'talk' && (own ? own.private : data.private) ? 'This project is private: phones that scan the code cannot open it. Change its visibility before the presentation.' : '';
    }
    const media = ['text_media', 'media'].includes(layout);
    show('form-media', media);
    if (media) {
      $('media-choose').textContent = slide.media ? 'Replace' : 'Choose a file';
      show('media-remove', Boolean(slide.media));
      show('loop-row', p.isVideo(slide.media));
      $('media-loop').checked = Boolean(slide.loop);
    }
    const viewer = ['page', 'text', 'blank', 'model'].includes(layout);
    show('form-viewer', viewer);
    if (viewer) {
      const model = modelsById[slide.model_id];
      $('viewer-heading').textContent = layout === 'model' || slide.box ? '3D model' : '3D model beside it';
      const before = p.slides.slice(0, p.index).reverse().find(p.ownModel);
      const options = modelOptions(layout !== 'model' || !model);
      if (layout !== 'model' && before) options.splice(1, 0, new Option('Keep the model from before', 'hold'));
      fill($('view-model'), options, model ? model.id : slide.hold && before ? 'hold' : '');
      const held = p.heldFrom(slide);
      show('held-note', Boolean(held));
      if (held) $('held-note').textContent = `${modelsById[p.ownModel(held)].name} stays open, just as you left it on the slide before.`;
      const after = followers();
      show('hold-row', Boolean(model) && after.length > 0);
      $('hold-model').textContent = after.some((s) => !s.hold)
        ? `Keep open on the next ${after.length === 1 ? 'slide' : `${after.length} slides`}` : 'Close it on the next slides';
      show('view-place-row', layout !== 'model' && Boolean(model || held));
      $('view-place').value = slide.box ? 'on' : 'beside';
      show('view-options', Boolean(model));
      show('form-pins', Boolean(model || held));
      if (model || held) drawPins(slide);
      show('no-models', !models.length);
      if (model) {
        fillScene($('view-scene'), model, slide);
        fill($('view-motion'), motionOptions(model), slide.motion || '');
        $('add-step').disabled = (slide.steps || []).length >= MAX_STEPS;
        drawSteps(slide);
      }
    }
    else show('form-pins', false);
    show('form-compare', layout === 'compare');
    if (layout === 'compare') {
      for (const [side, view] of [['left', slide], ['right', slide.b || {}]]) {
        const model = modelsById[view.model_id];
        fill($(`${side}-model`), modelOptions(!model), model ? model.id : '');
        fillScene($(`${side}-scene`), model, view);
      }
    }
    for (const key of ['transition', 'speed', 'font', 'heading']) $(`deck-${key}`).value = p.deck[key] || '';
    setValue($('deck-minutes'), p.deck.minutes ? String(p.deck.minutes) : '');
    for (const key of ['theme', 'accent']) {
      $(`deck-${key}`).querySelectorAll('button').forEach((button) => button.setAttribute('aria-pressed', String(button.dataset.value === (p.deck[key] || ''))));
    }
    const designed = designName(p.deck.design);
    $('design-name').textContent = designed;
    $('design-open').textContent = designed ? 'Change the design' : 'Choose a design';
    show('deck-theme-row', !designed);
    show('accent-own', Boolean(designed));
    $('deck-font').options[0].hidden = !designed;
    $('deck-heading').options[0].textContent = designed ? 'As the design' : 'The same';
    $('logo-choose').textContent = p.deck.logo ? 'Replace logo' : 'Add a logo';
    show('logo-remove', Boolean(p.deck.logo));
    items.shown(slide);
  }

  function stepped(step) {
    $('view-steps').querySelectorAll('.p-step').forEach((button, n) => button.setAttribute('aria-current', String(n + 1 === step)));
  }

  function toggle(open) {
    editor.open = open;
    rail.hidden = !open;
    panel.hidden = !open;
    menu.hidden = true;
    $('talk-name').hidden = open;
    $('talk-title').hidden = !open;
    $('talk-name').textContent = $('talk-title').value.trim() || $('talk-name').textContent;
    if (open) requestAnimationFrame(drawRail); // once the rail has its size
  }

  return editor;
}
