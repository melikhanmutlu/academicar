// The slide editor of presenter mode (templates/presenter.html), loaded when it
// is first opened: the slide rail (order, thumbnails, its menu), the panel of the
// current slide, the talk-wide design, undo, shortcuts and file uploads. presenter.js owns the
// talk and draws it; every change here goes through change().

const MAX_STEPS = 12;
const HISTORY = 100;
const MAX_SLIDES = 400; // presentation.MAX_SLIDES
const PLAIN = ['title', 'section', 'text', 'question', 'text_media', 'media', 'blank', 'model', 'compare', 'qr', 'references'];
const NAMES = {
  page: 'PDF page', title: 'Title', section: 'Section title', text: 'Text', text_media: 'Text + picture', media: 'Picture or video',
  blank: 'Empty slide', model: '3D model', compare: 'Two models', qr: 'QR code', references: 'References',
  question: 'Question for the audience',
};
const lookOf = (slide) => (slide.quiz ? 'question' : slide.layout); // a question is a text slide with `quiz`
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
  const editor = { open: false, toggle, shown, stepped, looked: () => drawRail(), key: (event) => items.key(event) || railKey(event), shortcut };

  // ---- undo ----
  let past = [p.talkJson()];
  let at = 0;
  let typing = null; // typing in one field undoes as one step

  let undoable = false; // the message with "Undo" is about the last change only
  const settle = () => { if (undoable) p.notify(''); undoable = false; };

  function change(edit, { field = null } = {}) {
    settle();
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
    settle();
    const position = p.index;
    at += by;
    typing = null;
    p.replace(past[at]);
    p.update(p.slides[Math.min(position, p.slides.length - 1)]?._k);
    drawRail();
  }
  $('undo-btn').addEventListener('click', () => travel(-1));
  $('redo-btn').addEventListener('click', () => travel(1));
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

  const MARKS = {
    remove: '<path d="M2.5 4.5h11M6 4.5v-2h4v2M4 4.5l.6 9h6.8l.6-9"/>',
    menu: '<path d="M3.5 8h.01M8 8h.01M12.5 8h.01" stroke-width="2.4"/>',
  };
  function acts() {
    const box = document.createElement('span');
    box.className = 'p-acts';
    for (const [name, label] of [['remove', 'Delete'], ['menu', 'More']]) {
      const button = document.createElement('button');
      Object.assign(button, { type: 'button', title: label });
      button.dataset.do = name;
      button.setAttribute('aria-label', label);
      button.innerHTML = `<svg viewBox="0 0 16 16" aria-hidden="true">${MARKS[name]}</svg>`;
      box.append(button);
    }
    return box;
  }

  function drawRail() {
    const current = p.current?._k;
    const known = new Map([...list.children].map((li) => [li.dataset.sign, li]));
    const { scrollTop, scrollLeft } = list;
    list.replaceChildren(...p.slides.map((slide, n) => {
      // Only what changed is drawn again.
      const sign = JSON.stringify([slide, p.ownModel(p.heldFrom(slide)), slide.layout === 'page' && pageThumbs.get(slide.page)?.dataset.ready, p.deck.design, p.deck.brand?.kinds, slide.layout === 'section' && p.slides.filter((s) => s.layout === 'section').indexOf(slide), p.deck.theme, p.deck.accent, p.deck.font, p.deck.heading, p.deck.logo, p.onSlide(slide) && (p.looks.get(p.lookKey(slide)) || '').length]);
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
        li.append(button, acts());
      }
      li.dataset.key = slide._k;
      li.classList.toggle('is-current', slide._k === current);
      li.classList.toggle('is-picked', picked.size > 1 && picked.has(slide._k));
      li.classList.toggle('is-cut', Boolean(taken?.cut?.includes(slide._k)));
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

  // ---- choosing slides ----
  // The slide on screen, or several of the list: with Shift up to it, with Ctrl one by one.
  let picked = new Set();
  let anchor = null;
  let inRail = true; // the last click was in the list: Delete and the arrows mean slides
  let taken = null; // copied or cut: { slides, text, cut: their keys }
  const chosenSlides = () => (picked.size > 1 && picked.has(p.current?._k) ? p.slides.filter((slide) => picked.has(slide._k)) : [p.current].filter(Boolean));
  function pickUpTo(index) {
    const from = Math.max(0, indexOfKey(anchor ?? p.current?._k));
    picked = new Set(p.slides.slice(Math.min(from, index), Math.max(from, index) + 1).map((slide) => slide._k));
  }
  function goTo(index, { extend = false } = {}) {
    const slide = p.slides[index];
    if (!slide) return;
    items.clear();
    if (extend) pickUpTo(index); else { picked.clear(); anchor = slide._k; }
    p.show(index, 0);
    drawRail();
  }
  list.addEventListener('click', (event) => {
    const li = event.target.closest('li');
    if (!li) return;
    const index = indexOfKey(li.dataset.key);
    const act = event.target.closest('[data-do]')?.dataset.do;
    if (act) {
      if (!chosenSlides().includes(p.slides[index])) goTo(index);
      if (act === 'remove') removeSlides();
      else { const box = event.target.closest('button').getBoundingClientRect(); openMenu(slideMenu, box.left, box.bottom + 4); }
      return;
    }
    if (event.shiftKey) { goTo(index, { extend: true }); return; }
    if (event.ctrlKey || event.metaKey) {
      const key = p.slides[index]._k;
      if (picked.size < 2) picked = new Set([p.current._k]);
      if (picked.has(key) && picked.size > 1) picked.delete(key); else picked.add(key);
      anchor = key;
      items.clear();
      p.show(indexOfKey(picked.has(key) ? key : p.slides.find((slide) => picked.has(slide._k))._k), 0);
      drawRail();
      return;
    }
    goTo(index);
  });
  window.addEventListener('pointerdown', (event) => {
    if (event.target.closest?.('.p-rail')) inRail = true;
    else if (event.target.closest?.('.p-stage, .p-edit, .p-bench')) inRail = false;
  }, true);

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
    const slide = p.slides[indexOfKey(dragged)];
    const moved = chosenSlides().includes(slide) ? chosenSlides() : [slide];
    // It lands before the first slide after the line that stays where it is.
    const next = p.slides.slice(indexOfKey(landing.key) + (landing.after ? 1 : 0)).find((one) => !moved.includes(one));
    change(() => {
      moved.forEach((one) => p.slides.splice(p.slides.indexOf(one), 1));
      p.slides.splice(next ? p.slides.indexOf(next) : p.slides.length, 0, ...moved);
      return slide._k;
    });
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
      const response = await p.post(data.editable_url);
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
    ...(layout === 'question' ? { layout: 'text', quiz: { id: questionId(), kind: 'choice' } } : {}),
  });
  // Ties the answers to their question: every copy of a slide gets its own.
  const questionId = () => Array.from(crypto.getRandomValues(new Uint8Array(12)), (n) => (n % 36).toString(36)).join('');

  // Ready slides made of ordinary elements: everything on them can be moved,
  // written over or removed. Empty picture frames never reach the audience.
  const words = (text, x, y, w, size, more = {}) => ({ type: 'text', x, y, w, text, size, color: 'ink', ...more });
  const frame = (x, y, w, h) => ({ type: 'media', media: null, x, y, w, h });
  const heading = { title: { x: 5, y: 7, w: 90, h: 13 } };
  const small = { align: 'center', color: 'soft' };
  const numeral = (text, x, y, w, size, more = {}) => words(text, x, y, w, size, { font: 'heading', color: 'accent', bold: true, ...more });
  const ready = {
    question: () => ({ ...fresh('question'), title: 'Write your question here', text: 'First answer\nSecond answer\nThird answer' }),
    open_question: () => ({ ...fresh('question'), title: 'Write your question here', quiz: { id: questionId(), kind: 'open' } }),
    join: () => ({ ...fresh('qr'), title: 'Join with your phone', text: 'Answer the questions and send your own, without a name.', target: 'audience' }),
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

  // New slides stand after the current one; the last of them is shown.
  function put(added, { first = false } = {}) {
    if (!added.length) return;
    if (p.slides.length + added.length > MAX_SLIDES) { p.notify(`A presentation holds at most ${MAX_SLIDES} slides.`); return; }
    const own = added.map((slide) => p.withKey(slide.quiz ? { ...slide, quiz: { ...slide.quiz, id: questionId() } } : slide));
    picked.clear();
    change(() => {
      if (own.some((slide) => slide.box)) p.ensureSplit();
      const after = Math.max(-1, ...chosenAt());
      p.slides.splice(p.current ? after + 1 : p.slides.length, 0, ...own);
      return own[first ? 0 : own.length - 1]._k;
    });
    if (own.length > 1) { picked = new Set(own.map((slide) => slide._k)); anchor = own[0]._k; drawRail(); }
  }
  const chosenAt = () => chosenSlides().map((slide) => p.slides.indexOf(slide));
  const setMenu = (open) => {
    menu.hidden = !open;
    $('add-slide').setAttribute('aria-expanded', String(open));
    if (!open) return;
    $('from-pages').hidden = !lostPages().length;
    menu.querySelector('button[data-layout]').focus();
  };

  function add(layout) {
    setMenu(false);
    put([ready[layout] ? JSON.parse(JSON.stringify(ready[layout]())) : fresh(layout)]);
    tab(['model', 'compare', 'ct_model'].includes(layout) ? 'model' : 'slide');
    if (['title', 'section', 'closing', 'text', 'text_media', 'qr', 'question', 'open_question', 'join'].includes(layout)) $('slide-title').focus();
  }
  $('add-slide').addEventListener('click', () => setMenu(menu.hidden));
  document.addEventListener('pointerdown', (event) => {
    if (!menu.hidden && !event.target.closest('#layout-menu, #add-slide')) setMenu(false);
  });
  menu.addEventListener('click', (event) => {
    const button = event.target.closest('button[data-layout]');
    if (button) add(button.dataset.layout);
  });
  menu.addEventListener('keydown', (event) => {
    if (event.key !== 'Escape') return;
    setMenu(false);
    $('add-slide').focus();
  });

  // ---- the person's slide library ----
  let library = null;
  async function openLibrary() {
    if (!library) {
      const { createLibrary } = await import(data.library_js);
      library = createLibrary({
        data, thumbnail, postJson: p.postJson,
        insert(slide, needed) {
          needed.forEach((model) => { modelsById[model.id] ||= model; });
          models = Object.values(modelsById);
          put([slide]);
        },
      });
    }
    return library;
  }
  const offline = () => p.notify('This needs internet. Check the connection and try again.');
  $('from-library').addEventListener('click', () => {
    setMenu(false);
    openLibrary().then((tools) => tools.open(), offline);
  });
  // ---- slides of a PowerPoint or PDF file ----
  let inserter = null;
  async function openInsert(file = null) {
    setMenu(false);
    try {
      if (!inserter) {
        const { createInsert } = await import(data.insert_js);
        inserter = createInsert({ data, thumbnail, post: p.post, upload, add: (slides) => put(slides, { first: true }) });
      }
    } catch { offline(); return; }
    inserter.open(file);
  }
  $('from-file').addEventListener('click', () => openInsert());
  const isDeck = (file) => /\.(pptx?|pdf)$/i.test(file.name);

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
  async function keep() {
    const slide = p.current;
    if (!slide) return;
    let tools = null;
    try {
      tools = await openLibrary();
      const words = [slide.title, ...(slide.items || []).map((item) => item.text)].find((text) => text?.trim());
      await tools.keep(await forLibrary(slide), (words || (slide.layout === 'page' ? `${$('talk-title').value} · ${slide.page}` : nameOf(slide))).trim().split('\n')[0]);
      p.notify('Kept in your library. Add it to any presentation from + Slide.');
    } catch (error) {
      if (tools) p.notify(tools.reason(error)); else offline();
    }
  }

  // ---- what can be done with slides ----
  const move = (by) => {
    const at = chosenAt();
    if (by < 0 ? at[0] === 0 : at[at.length - 1] >= p.slides.length - 1) return;
    const { _k } = p.current;
    change(() => {
      for (const from of by < 0 ? at : at.reverse()) { const [slide] = p.slides.splice(from, 1); p.slides.splice(from + by, 0, slide); }
      return _k;
    });
  };
  const copyOf = (slide) => { const { _k, ...rest } = JSON.parse(JSON.stringify(slide)); return rest; }; // eslint-disable-line no-unused-vars
  const double = () => put(chosenSlides().map(copyOf));
  function removeSlides(gone = chosenSlides()) {
    if (!gone.length) return;
    const first = p.slides.indexOf(gone[0]);
    picked.clear();
    change(() => {
      gone.forEach((slide) => p.slides.splice(p.slides.indexOf(slide), 1));
      if (!p.slides.length) p.slides.push(p.withKey(fresh('title'))); // there is always one to write on
      return p.slides[Math.min(first, p.slides.length - 1)]?._k;
    });
    p.notify(gone.length > 1 ? `${gone.length} slides deleted` : 'Slide deleted', { label: 'Undo', run: () => travel(-1) });
    undoable = true;
  }
  const hide = () => {
    const all = chosenSlides();
    const on = all.some((slide) => !slide.skip);
    change((slide) => { all.forEach((one) => { if (on) one.skip = true; else delete one.skip; }); return slide._k; });
  };
  // Copied slides stay here; the clipboard gets their titles, so that what was copied last is pasted.
  function take(cut) {
    const all = chosenSlides();
    items.forget();
    taken = { slides: all.map(copyOf), text: all.map(nameOf).join('\n') || ' ', cut: cut ? all.map((slide) => slide._k) : null };
    drawRail();
    return taken.text;
  }
  function paste() {
    if (!taken) return;
    const { slides, cut } = taken;
    const gone = p.slides.filter((slide) => cut?.includes(slide._k));
    if (!gone.length) { put(slides.map(copyOf)); return; }
    // Cut slides move, once; after that they are copied.
    taken.cut = null;
    const after = p.slides.slice(0, Math.max(...chosenAt()) + 1).reverse().find((slide) => !gone.includes(slide));
    const { _k } = gone[gone.length - 1];
    change(() => {
      gone.forEach((slide) => p.slides.splice(p.slides.indexOf(slide), 1));
      p.slides.splice(after ? p.slides.indexOf(after) + 1 : 0, 0, ...gone);
      return _k;
    });
  }
  // Pages of the file that are no longer among the slides.
  const lostPages = () => Array.from({ length: p.pageCount }, (_, n) => n + 1)
    .filter((page) => !p.slides.some((slide) => slide.page === page || slide.from === page));
  $('from-pages').addEventListener('click', () => { setMenu(false); put(lostPages().map((page) => ({ layout: 'page', page }))); });

  // ---- the menus of a right click ----
  const slideMenu = $('slide-menu');
  const itemMenu = $('item-menu');
  let opener = null;
  const closeMenus = () => { slideMenu.hidden = true; itemMenu.hidden = true; };
  function openMenu(box, x, y) {
    closeMenus();
    opener = document.activeElement;
    if (box === slideMenu) {
      const all = chosenSlides();
      const at = chosenAt();
      $('paste-slide').disabled = !taken;
      $('move-up').disabled = at[0] === 0;
      $('move-down').disabled = at[at.length - 1] >= p.slides.length - 1;
      $('keep-slide').disabled = all.length > 1;
      $('hide-slide').querySelector('span').textContent = all.some((slide) => !slide.skip) ? 'Hide when presenting' : 'Show when presenting';
    } else items.menu();
    box.hidden = false;
    const { offsetWidth: w, offsetHeight: h } = box;
    box.style.left = `${Math.max(8, Math.min(x, window.innerWidth - w - 8))}px`;
    box.style.top = `${Math.max(8, Math.min(y, window.innerHeight - h - 8))}px`;
    box.querySelector('button:not(:disabled)').focus({ preventScroll: true });
  }
  list.addEventListener('contextmenu', (event) => {
    const li = event.target.closest('li');
    if (!li) return;
    event.preventDefault();
    const index = indexOfKey(li.dataset.key);
    if (!chosenSlides().includes(p.slides[index])) goTo(index);
    openMenu(slideMenu, event.clientX, event.clientY);
  });
  $('split').addEventListener('contextmenu', (event) => {
    if (!editor.open || event.target.closest('[contenteditable="true"]') || !items.point(event)) return;
    event.preventDefault();
    openMenu(itemMenu, event.clientX, event.clientY);
  });
  document.addEventListener('pointerdown', (event) => { if (!event.target.closest('.p-ctx')) closeMenus(); }, true);
  window.addEventListener('blur', closeMenus);
  window.addEventListener('resize', closeMenus);
  for (const box of [slideMenu, itemMenu]) {
    box.addEventListener('keydown', (event) => {
      event.stopPropagation();
      const all = [...box.querySelectorAll('button:not(:disabled)')];
      const now = all.indexOf(document.activeElement);
      const to = { ArrowDown: now + 1, ArrowUp: now - 1, Home: 0, End: all.length - 1 }[event.key];
      if (to !== undefined) { event.preventDefault(); all.at(to % all.length).focus(); }
      if (event.key === 'Escape' || event.key === 'Tab') { event.preventDefault(); closeMenus(); opener?.focus?.(); }
    });
    box.addEventListener('click', (event) => { if (event.target.closest('button')) closeMenus(); });
    box.addEventListener('contextmenu', (event) => event.preventDefault());
  }
  const toClipboard = (text) => { navigator.clipboard?.writeText(text).catch(() => {}); };
  const does = {
    'new-slide': () => another(), 'cut-slide': () => toClipboard(take(true)), 'take-slide': () => toClipboard(take(false)), 'paste-slide': paste,
    'copy-slide': double, 'hide-slide': hide, 'move-up': () => move(-1), 'move-down': () => move(1), 'keep-slide': keep, 'remove-slide': () => removeSlides(),
    'menu-cut': () => toClipboard(items.take(true)), 'menu-copy': () => toClipboard(items.take(false)), 'menu-paste': () => items.paste(),
    'menu-double': () => items.duplicate(), 'menu-front': () => items.raise(1), 'menu-back': () => items.raise(-1), 'menu-remove': () => items.remove(),
  };
  Object.entries(does).forEach(([id, run]) => $(id).addEventListener('click', run));
  // The next slide, with the layout of this one where that makes sense.
  const another = () => add(['section', 'text', 'text_media', 'media', 'blank', 'model', 'compare', 'references'].includes(p.current?.layout) ? lookOf(p.current) : 'text');

  // ---- the keyboard ----
  const mac = /Mac|iP(hone|ad)/.test(navigator.platform);
  if (mac) document.querySelectorAll('.p-ctx kbd, .p-keys kbd').forEach((el) => { el.textContent = el.textContent.replace('Ctrl+', '⌘').replace('Alt+', '⌥'); });
  // Plain keys while the list has the attention; true when one was used.
  function railKey(event) {
    if (!editor.open || !p.current) return false;
    if (event.key === '?') { $('keys-dialog').showModal(); return true; }
    const erases = /^(Delete|Backspace)$/.test(event.key); // not a string: "Delete" is translated
    if (!inRail) return erases; // nothing is chosen: not the slide by mistake
    const by = { ArrowUp: -1, ArrowLeft: -1, ArrowDown: 1, ArrowRight: 1 }[event.key];
    if (by) {
      if (p.slides[p.index + by]) goTo(p.index + by, { extend: event.shiftKey });
    } else if (erases) removeSlides();
    else if (event.key === 'Escape' && picked.size > 1) { picked.clear(); drawRail(); } else return false;
    return true;
  }
  const writing = (event) => event.target.closest?.('input, textarea, select, [contenteditable], dialog');
  // Keys with Ctrl (Cmd on a Mac) or Alt, also from the viewer's own window.
  function shortcut(event) {
    if (!editor.open || p.presenting || event.defaultPrevented) return;
    const key = event.key.toLowerCase();
    const command = (event.ctrlKey || event.metaKey) && !event.altKey;
    let run = null;
    if (command && key === 's') run = () => { p.saveNow().catch(() => {}); };
    else if (writing(event)) return;
    else if (command && (key === 'z' || key === 'y')) run = () => travel(key === 'y' || event.shiftKey ? 1 : -1);
    else if (command && key === 'm') run = another;
    else if (command && key === 'd' && !items.any) run = double;
    else if (command && key === 'a' && inRail) run = () => { items.clear(); picked = new Set(p.slides.map((slide) => slide._k)); drawRail(); };
    else if (event.altKey && !event.ctrlKey && !event.metaKey && ['arrowup', 'arrowdown'].includes(key)) run = () => move(key === 'arrowup' ? -1 : 1);
    if (!run) return;
    event.preventDefault();
    event.stopImmediatePropagation();
    run();
  }
  window.addEventListener('keydown', shortcut, true);
  // On the window: after presenter-items.js, which answers for elements.
  for (const name of ['copy', 'cut']) {
    window.addEventListener(name, (event) => {
      if (!editor.open || p.presenting) return;
      if (event.defaultPrevented) { taken = null; drawRail(); return; } // elements were taken
      if (writing(event) || !getSelection().isCollapsed || !p.current) return;
      event.preventDefault();
      event.clipboardData.setData('text/plain', take(name === 'cut'));
    });
  }
  window.addEventListener('paste', (event) => {
    if (!editor.open || p.presenting || event.defaultPrevented || writing(event) || !taken) return;
    if (event.clipboardData.getData('text/plain').trim() !== taken.text.trim()) return; // something else was copied since
    event.preventDefault();
    paste();
  });
  $('tour-open').addEventListener('click', async () => { $('keys-dialog').close(); (await import(p.tourJs)).showTour(); });
  $('keys-btn').addEventListener('click', () => $('keys-dialog').showModal());
  $('keys-close').addEventListener('click', () => $('keys-dialog').close());

  // ---- the panel: this slide, its 3D model, the whole presentation ----
  function tab(name) {
    panel.dataset.tab = name;
    $('panel-tabs').querySelectorAll('button').forEach((button) => button.setAttribute('aria-selected', String(button.dataset.tab === name)));
    panel.querySelectorAll('[data-pane]').forEach((pane) => { pane.hidden = pane.dataset.pane !== name; });
    if (name === 'deck') drawWorn();
  }
  $('panel-tabs').addEventListener('click', (event) => {
    const button = event.target.closest('button');
    if (button) tab(button.dataset.tab);
  });
  $('panel-tabs').addEventListener('keydown', (event) => {
    const by = { ArrowLeft: -1, ArrowRight: 1 }[event.key];
    if (!by) return;
    event.preventDefault();
    event.stopPropagation();
    const all = [...$('panel-tabs').children];
    const to = all.at((all.findIndex((one) => one.dataset.tab === panel.dataset.tab) + by) % all.length);
    tab(to.dataset.tab);
    to.focus();
  });
  $('add-viewer').addEventListener('click', () => add('model'));
  // The first slide as it looks in this presentation.
  function drawWorn() {
    const own = p.slides.find((slide) => slide.layout === 'title');
    p.drawMade({ layout: 'title', title: own?.title?.trim() || $('talk-title').value.trim(), text: own?.text || '' }, $('design-thumb').firstElementChild, { thumb: true });
  }

  $('skip-slide').addEventListener('change', (event) => change((slide) => {
    if (event.target.checked) slide.skip = true; else delete slide.skip;
  }));

  // ---- the current slide's form ----
  const layoutSelect = $('slide-layout');
  layoutSelect.append(...PLAIN.map((layout) => new Option(NAMES[layout], layout)));
  layoutSelect.addEventListener('change', () => change((slide) => {
    // Text, pictures and models stay with the slide where the new layout has them.
    const start = fresh(layoutSelect.value);
    const kept = { ...start, ...slide, layout: start.layout };
    if (!start.quiz) delete kept.quiz;
    else { delete kept.reveal; delete kept.tap; }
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
  $('quiz-kind').addEventListener('change', (event) => change((slide) => {
    slide.quiz.kind = event.target.value;
    delete slide.quiz.right;
  }));
  $('quiz-right').addEventListener('change', (event) => change((slide) => {
    if (event.target.value) slide.quiz.right = Number(event.target.value); else delete slide.quiz.right;
  }));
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
      const response = await p.post(data.media_url, { body });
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
    const deck = files.find(isDeck);
    if (deck) { openInsert(deck); return; }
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
  const designName = (key) => (key === 'own' ? p.deck.brand?.name || 'My template' : p.designs.designs.find((one) => one.key === key)?.name || '');
  let field = '';
  const wear = (key) => change(() => {
    if ((p.deck.design || '') === key) return;
    delete p.deck.brand;
    Object.assign(p.deck, key ? { design: key, theme: null, accent: null, font: null, heading: null } : { design: null, theme: 'light', accent: 'orange', font: 'sans', heading: null });
  });
  const drawCards = new IntersectionObserver((entries) => entries.forEach(({ isIntersecting, target }) => {
    if (!isIntersecting) return;
    drawCards.unobserve(target);
    target.draw();
  }), { rootMargin: '200px' });
  let templates = null; // presenter-templates.js: the person's own
  const wearOwn = (brand) => {
    change(() => Object.assign(p.deck, { design: 'own', brand, theme: null, accent: null, font: null, heading: null }));
    drawDesigns(true);
  };
  function designCard(name, set, worn, wearIt) {
    const card = document.createElement('li');
    const pick = document.createElement('button');
    Object.assign(pick, { type: 'button', className: 'p-design' });
    pick.setAttribute('aria-label', name);
    pick.setAttribute('aria-pressed', String(worn));
    const own = p.slides.find((slide) => slide.layout === 'title' && !slide.bg && !slide.items);
    const first = { layout: 'title', title: own?.title?.trim() || $('talk-title').value.trim(), text: own?.text || '' };
    const examples = [first, { layout: 'section', title: 'Results', text: '' }, { layout: 'text', title: 'Findings', text: 'First finding\nSecond finding\nThird finding' }, ready.figures()];
    const boxes = examples.map(() => { const box = document.createElement('div'); box.className = 'p-thumb'; box.append(document.createElement('div')); return box; });
    pick.append(...boxes);
    pick.draw = () => examples.forEach((slide, n) => p.drawMade(slide, boxes[n].firstChild, { thumb: true, set }));
    pick.addEventListener('click', () => {
      wearIt();
      $('design-list').querySelectorAll('.p-design').forEach((one) => one.setAttribute('aria-pressed', String(one === pick)));
    });
    const label = document.createElement('strong');
    label.textContent = name;
    card.append(pick, label);
    return card;
  }
  const readyCard = ({ key, name }) => designCard(name, key ? { design: key } : { theme: 'light', accent: 'orange', font: 'sans' }, (p.deck.design || '') === key, () => wear(key));
  function drawDesigns(stay = false) {
    const at = stay ? $('design-list').scrollTop : 0;
    $('design-fields').querySelectorAll('button').forEach((button) => button.setAttribute('aria-pressed', String(button.dataset.value === field)));
    const cards = p.designs.designs.filter((one) => !field || one.field === field).map(readyCard);
    $('design-list').replaceChildren(...(!field || field === 'own' ? templates?.cards() || [] : []), ...(field ? [] : [readyCard({ key: '', name: 'Plain' })]), ...cards);
    $('design-list').scrollTop = at;
    $('design-list').querySelectorAll('.p-design').forEach((pick) => drawCards.observe(pick));
  }
  function chooseDesign() {
    $('design-dialog').showModal();
    drawDesigns();
    if (!templates) {
      import(data.templates_js).then(({ createTemplates }) => {
        templates = createTemplates({
          data, post: p.post, postJson: p.postJson, draw: () => { if (!$('design-list').querySelector('input')) drawDesigns(true); }, wear: wearOwn,
          card: (set, name, worn, wearIt) => designCard(name, set, worn, wearIt), worn: () => (p.deck.design === 'own' ? p.deck.brand?.id : null),
        });
        templates.open();
      }).catch(() => {}); // without internet the ready designs are there
    } else templates.open();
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
    $('skip-slide').checked = Boolean(slide.skip);
    show('form-layout', !page);
    show('editable-row', page && Boolean(data.editable_url));
    show('from-row', layout === 'blank' && slide.from >= 1 && slide.from <= p.pageCount);
    if (!page) layoutSelect.value = lookOf(slide);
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
      $('text-label').textContent = slide.quiz ? (slide.quiz.kind === 'choice' ? 'Answers (one per line, up to 6)' : 'Note under the question') : TEXT_LABEL[layout] || 'Text (one line per bullet)';
      $('title-label').textContent = slide.quiz ? 'Question' : 'Title';
      show('reveal-row', !slide.quiz && ['text', 'text_media', 'references'].includes(layout));
      $('text-reveal').checked = Boolean(slide.reveal);
      show('tap-row', !slide.quiz && layout === 'text' && Boolean(modelsById[slide.model_id]));
      $('text-tap').checked = Boolean(slide.tap);
      show('text-from-scene', layout === 'text' && Boolean(modelsById[slide.model_id]?.scenes.some((s) => s.id === slide.scene_id)));
    }
    setValue($('slide-notes'), slide.notes || '');
    show('form-quiz', Boolean(slide.quiz));
    if (slide.quiz) {
      $('quiz-kind').value = slide.quiz.kind;
      show('quiz-right-row', slide.quiz.kind === 'choice');
      const right = p.rightOf(slide);
      fill($('quiz-right'), [new Option('None (a poll)', ''), ...p.optionsOf(slide).map((line, n) => new Option(`${'ABCDEF'[n]}) ${line}`, String(n)))], right === null ? '' : String(right));
    }
    show('form-qr', layout === 'qr');
    if (layout === 'qr') {
      const own = modelsById[slide.target];
      fill($('qr-target'), [
        ...models.map((model) => new Option(model.name, model.id)), new Option('The project page', 'project'), new Option('Where the audience joins', 'audience'),
        ...(data.links.talk || slide.target === 'talk' ? [new Option('This presentation (viewer link)', 'talk')] : []),
      ], slide.target);
      $('qr-note').textContent = slide.target === 'talk' && !data.links.talk ? 'The viewer link is off, so this slide is left out. Turn it on under Save and share.'
        : slide.target === 'audience' ? 'Phones that scan it answer your questions and send their own. The address stays the same, so you can also print it.'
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
    show('no-viewer', !viewer && layout !== 'compare');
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
    $('design-name').textContent = designed || 'Plain';
    if (panel.dataset.tab === 'deck') drawWorn();
    $('design-open').textContent = 'Choose a design';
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
    $('form-add').hidden = !open;
    $('saved-msg').hidden = !open;
    menu.hidden = true;
    closeMenus();
    $('talk-name').hidden = open;
    $('talk-title').hidden = !open;
    tab(panel.dataset.tab);
    $('talk-name').textContent = $('talk-title').value.trim() || $('talk-name').textContent;
    if (open) requestAnimationFrame(drawRail); // once the rail has its size
  }

  return editor;
}
