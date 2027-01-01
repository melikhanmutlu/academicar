// "My templates" in the design dialog: a PowerPoint template of the person's
// institution, read by the worker into a design (talk_templates.py).
// presenter-edit.js loads this when the dialog is first opened.

const $ = (id) => document.getElementById(id);
const POLL = 2000;
const PATIENCE = 15 * 60 * 1000;

export function createTemplates(p) {
  const { data } = p;
  const dialog = $('design-dialog');
  const fileBox = $('template-file');
  let templates = [];
  let note = '';
  let bad = false;
  let wanted = null; // the one just sent: worn as soon as it is read
  let asking = false;

  const reason = (error) => (error.message && !(error instanceof TypeError) ? error.message : 'This needs internet. Check the connection and try again.');
  const say = (text, error = false) => { note = text; bad = error; p.draw(); };
  async function answerOf(response) {
    const answer = await response.json().catch(() => ({}));
    if (!response.ok || !answer.ok) throw new Error(answer.error || '');
    return answer;
  }
  const load = async () => { ({ templates } = await answerOf(await fetch(data.templates_url, { cache: 'no-store' }))); };

  // Asks again while a file is being read.
  async function watch() {
    if (asking) return;
    asking = true;
    const until = Date.now() + PATIENCE;
    try {
      while (dialog.open && Date.now() < until && templates.some((one) => ['waiting', 'working'].includes(one.state))) {
        await new Promise((resolve) => { setTimeout(resolve, POLL); });
        const before = JSON.stringify(templates);
        await load().catch(() => {}); // a lost connection: ask again
        if (JSON.stringify(templates) !== before) { await wearNew(); p.draw(); }
      }
    } finally { asking = false; }
  }
  async function wearNew() {
    const mine = templates.find((one) => one.id === wanted);
    if (!mine || ['waiting', 'working'].includes(mine.state)) return;
    wanted = null;
    if (mine.state === 'ready' && dialog.open) await use(mine);
  }

  const act = (one, body) => p.postJson(`${data.templates_url}/${one.id}`, body).then(answerOf);
  async function use(one) {
    try {
      const { brand } = await act(one, { do: 'use' });
      note = '';
      p.wear(brand);
    } catch (error) { say(reason(error), true); }
  }
  async function change(one, body) {
    try { ({ templates } = await act(one, body)); say(''); } catch (error) { say(reason(error), true); }
  }

  async function send(file) {
    if (!/\.(pptx?|potx)$/i.test(file.name)) { say('Choose a PowerPoint file (PPTX, POTX or PPT).', true); return; }
    say('Uploading the file…');
    try {
      const body = new FormData();
      body.append('file', file);
      const answer = await answerOf(await p.post(data.templates_url, { body }));
      templates = answer.templates;
      wanted = answer.id;
      note = '';
      await wearNew();
      p.draw();
      watch();
    } catch (error) { say(error instanceof TypeError ? reason(error) : error.message || 'The file could not be uploaded. Try again.', true); }
  }
  fileBox.addEventListener('change', () => { const [file] = fileBox.files; fileBox.value = ''; if (file) send(file); });
  dialog.addEventListener('dragover', (event) => event.preventDefault());
  dialog.addEventListener('drop', (event) => { event.preventDefault(); const [file] = event.dataTransfer.files; if (file) send(file); });

  const button = (text, run) => {
    const el = document.createElement('button');
    Object.assign(el, { type: 'button', className: 'p-btn', textContent: text });
    el.addEventListener('click', () => run(el));
    return el;
  };
  function rename(label, one) {
    const box = document.createElement('input');
    Object.assign(box, { type: 'text', maxLength: 120, value: one.name });
    box.setAttribute('aria-label', 'Name of the template');
    let done = false;
    const end = (save) => {
      if (done) return;
      done = true;
      const name = box.value.trim();
      if (save && name && name !== one.name) change(one, { do: 'rename', name }); else p.draw();
    };
    box.addEventListener('keydown', (event) => {
      if (event.key === 'Enter') { event.preventDefault(); end(true); }
      if (event.key === 'Escape') { event.preventDefault(); event.stopPropagation(); end(false); }
    });
    box.addEventListener('blur', () => end(true));
    label.replaceWith(box);
    box.focus();
    box.select();
  }

  function cardOf(one) {
    let card;
    if (one.state === 'ready') {
      card = p.card({ design: 'own', brand: one.brand }, one.name, p.worn() === one.id, () => use(one));
    } else {
      card = document.createElement('li');
      const box = document.createElement('div');
      box.className = `p-template-wait${one.state === 'failed' ? ' is-error' : ''}`;
      box.textContent = one.state === 'failed' ? 'This file could not be used as a template. Save it again in PowerPoint as PPTX and try once more.' : 'Reading the file… This usually takes less than a minute.';
      const name = document.createElement('strong');
      name.textContent = one.name;
      card.append(box, name);
    }
    const tools = document.createElement('span');
    if (one.state === 'ready') tools.append(button('Rename', () => rename(card.querySelector('strong'), one)));
    if (['ready', 'failed'].includes(one.state)) {
      tools.append(button('Delete', (el) => { // asks once more, in place
        if (el.dataset.sure) { change(one, { do: 'delete' }); return; }
        el.dataset.sure = '1';
        el.textContent = 'Delete for good';
        el.classList.add('is-danger');
      }));
    }
    card.append(tools);
    return card;
  }
  function addCard() {
    const card = document.createElement('li');
    const box = document.createElement('button');
    Object.assign(box, { type: 'button', className: 'p-template-add' });
    const [title, text, state] = ['b', 'span', 'em'].map((tag) => document.createElement(tag));
    title.textContent = 'Add your institution’s template';
    text.textContent = 'Choose its PowerPoint file (PPTX or POTX). Colours, fonts, logo and backgrounds come from it.';
    state.textContent = note;
    state.classList.toggle('is-error', bad);
    state.setAttribute('role', 'status');
    box.append(title, text, state);
    box.addEventListener('click', () => fileBox.click());
    card.append(box);
    return card;
  }

  return {
    cards: () => [addCard(), ...templates.map(cardOf)],
    async open() {
      note = '';
      await load().catch(() => {}); // without internet the ready designs are there
      if (dialog.open) p.draw();
      watch();
    },
  };
}
