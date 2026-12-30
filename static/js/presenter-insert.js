// Slides of a PowerPoint or PDF file for the open presentation, loaded when
// first asked for. A PowerPoint file is read by the worker (talk_import.py) and
// comes back as slides that can be edited; the pages of a PDF are drawn here
// and added as pictures. The person chooses which ones to add.

const $ = (id) => document.getElementById(id);
const POLL = 2000;
const PATIENCE = 15 * 60 * 1000;
const PAGE_WIDTH = 1920;

export function createInsert(p) {
  const { data } = p;
  const dialog = $('insert-dialog');
  const list = $('insert-list');
  const note = $('insert-note');
  const fileBox = $('insert-file');
  let run = 0; // a closed dialog, or another file, ends what is under way
  let found = null; // { slides } of a PowerPoint file, or { pdf } with its pages

  const say = (text, error = false) => { note.textContent = text; note.classList.toggle('is-error', error); };
  const boxes = () => [...list.querySelectorAll('input')];

  function state(name) {
    $('insert-drop').hidden = name !== 'start';
    $('insert-wait').hidden = name !== 'wait';
    $('insert-all').hidden = name !== 'choose';
    if (name !== 'choose') list.replaceChildren();
    count();
  }
  function count() {
    const chosen = boxes().filter((box) => box.checked).length;
    $('insert-add').disabled = !chosen;
    $('insert-add').textContent = chosen > 1 ? `Add ${chosen} slides` : chosen ? 'Add 1 slide' : 'Add';
    $('insert-all').textContent = chosen ? 'Choose none' : 'Choose all';
  }
  function start(message = 'The slides you choose are added after the current one.', error = false) {
    found = null;
    state('start');
    say(message, error);
  }

  function choose(pictures) {
    state('choose');
    say('Choose the slides to add. They go after the current one.');
    list.replaceChildren(...pictures.map((picture, n) => {
      const li = document.createElement('li');
      const label = document.createElement('label');
      const box = document.createElement('input');
      Object.assign(box, { type: 'checkbox', checked: true });
      box.setAttribute('aria-label', `Slide ${n + 1}`);
      const number = document.createElement('small');
      number.textContent = String(n + 1);
      label.append(box, picture, number);
      li.append(label);
      return li;
    }));
    count();
  }

  async function fromPowerPoint(file, mine) {
    const body = new FormData();
    body.append('file', file);
    const sent = await p.post(data.insert_url, { body });
    const answer = await sent.json().catch(() => ({}));
    if (!sent.ok) throw new Error(answer.error || 'The file could not be uploaded. Try again.');
    const until = Date.now() + PATIENCE;
    while (mine === run && Date.now() < until) {
      const response = await fetch(`${data.insert_url}/${answer.id}`, { credentials: 'same-origin' }).catch(() => null);
      const now = response?.ok ? await response.json().catch(() => ({})) : {}; // a lost connection: ask again
      if (now.state === 'failed') break;
      if (now.state === 'ready') {
        if (mine !== run) return;
        found = { slides: now.slides };
        choose(now.slides.map((slide) => p.thumbnail(slide)));
        return;
      }
      await new Promise((resolve) => setTimeout(resolve, POLL));
    }
    if (mine === run) throw new Error('This file could not be turned into slides. Save it as a PDF and add that instead.');
  }

  async function draw(pdf, number, width) {
    const page = await pdf.getPage(number);
    const viewport = page.getViewport({ scale: width / page.getViewport({ scale: 1 }).width });
    const canvas = document.createElement('canvas');
    canvas.width = Math.round(viewport.width);
    canvas.height = Math.round(viewport.height);
    await page.render({ canvasContext: canvas.getContext('2d'), viewport }).promise;
    return canvas;
  }

  async function fromPdf(file, mine) {
    const pdfjs = await import(data.pdfjs);
    pdfjs.GlobalWorkerOptions.workerSrc = data.pdfjs_worker;
    let pdf;
    try {
      pdf = await pdfjs.getDocument({ data: new Uint8Array(await file.arrayBuffer()), isEvalSupported: false }).promise;
    } catch { throw new Error('This PDF could not be opened. It may be damaged or locked with a password.'); }
    if (mine !== run) return;
    found = { pdf };
    const frames = Array.from({ length: pdf.numPages }, () => { const box = document.createElement('div'); box.className = 'p-thumb'; return box; });
    choose(frames);
    for (let n = 0; n < frames.length && mine === run; n += 1) frames[n].append(await draw(pdf, n + 1, 340));
  }

  async function read(file) {
    run += 1;
    const mine = run;
    state('wait');
    say('A long presentation can take a few minutes. Keep this window open.');
    try {
      await (/\.pdf$/i.test(file.name) ? fromPdf : fromPowerPoint)(file, mine);
    } catch (error) {
      if (mine === run) start(error instanceof TypeError ? 'This needs internet. Check the connection and try again.' : error.message, true);
    }
  }

  async function add() {
    const chosen = boxes().flatMap((box, n) => (box.checked ? [n] : []));
    if (found.slides) { p.add(chosen.map((n) => found.slides[n])); dialog.close(); return; }
    const { pdf } = found;
    const mine = run;
    const slides = [];
    dialog.classList.add('is-busy');
    try {
      for (const n of chosen) {
        say(`Adding page ${slides.length + 1} of ${chosen.length}…`);
        const canvas = await draw(pdf, n + 1, PAGE_WIDTH);
        const picture = await new Promise((resolve) => { canvas.toBlob(resolve, 'image/png'); });
        let refused = '';
        const name = await p.upload(new File([picture], 'page.png', { type: 'image/png' }), (text) => { refused = text || refused; });
        if (mine !== run) return;
        if (!name) { say(refused, true); return; }
        slides.push({ layout: 'blank', title: '', text: '', shape: canvas.width / canvas.height, bg: { color: '#ffffff', media: name } });
      }
    } finally {
      dialog.classList.remove('is-busy');
    }
    p.add(slides);
    dialog.close();
  }

  $('insert-choose').addEventListener('click', () => fileBox.click());
  fileBox.addEventListener('change', () => { const [file] = fileBox.files; fileBox.value = ''; if (file) read(file); });
  dialog.addEventListener('dragover', (event) => event.preventDefault());
  dialog.addEventListener('drop', (event) => {
    event.preventDefault();
    const file = [...event.dataTransfer.files].find((one) => /\.(pptx?|pdf)$/i.test(one.name));
    if (file) read(file); else start('Choose a PowerPoint (PPTX, PPT) or PDF file.', true);
  });
  list.addEventListener('change', count);
  $('insert-all').addEventListener('click', () => { const on = !boxes().some((box) => box.checked); boxes().forEach((box) => { box.checked = on; }); count(); });
  $('insert-add').addEventListener('click', add);
  $('insert-close').addEventListener('click', () => dialog.close());
  dialog.addEventListener('close', () => { run += 1; list.replaceChildren(); found = null; });

  return {
    open(file = null) {
      start();
      dialog.showModal();
      if (file) read(file);
    },
  };
}
