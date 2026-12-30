// "Drafts and versions" (presenter mode): keeps the slides as they are now
// under a name and goes back to one kept before (talk_versions.py).
// presenter.js loads this when the window is first opened.

const $ = (id) => document.getElementById(id);

export function createVersions(p) {
  const dialog = $('versions-dialog');
  const form = $('versions-form');
  const input = $('versions-name');
  const list = $('versions-list');
  const note = $('versions-note');
  const date = new Intl.DateTimeFormat(document.documentElement.lang, { dateStyle: 'medium', timeStyle: 'short' });

  const says = (text, bad = false) => { note.textContent = text; note.classList.toggle('is-error', bad); };
  async function ask(path, body) {
    const response = await fetch(p.url + path, body
      ? { method: 'POST', headers: { 'Content-Type': 'application/json', 'X-CSRFToken': p.csrf }, body: JSON.stringify(body) }
      : { cache: 'no-store' });
    const data = await response.json().catch(() => ({}));
    if (!response.ok || !data.ok) throw new Error(data.error || '');
    return data;
  }
  // One thing at a time; what is on the slides now is saved first.
  let busy = false;
  async function act(path, body, then) {
    if (busy) return;
    busy = true;
    dialog.classList.add('is-busy');
    try {
      await p.saveNow();
      const data = await ask(path, body);
      says('');
      if (then) then(data); else draw(data);
    } catch (error) {
      says(error.message && !(error instanceof TypeError) ? error.message : 'This needs internet. Check the connection and try again.', true);
    } finally {
      busy = false;
      dialog.classList.remove('is-busy');
    }
  }

  const button = (text, run, title = '') => {
    const el = document.createElement('button');
    Object.assign(el, { type: 'button', className: 'p-btn', textContent: text, title });
    el.addEventListener('click', () => run(el));
    return el;
  };

  function rename(row, version) {
    const box = document.createElement('input');
    Object.assign(box, { type: 'text', maxLength: 120, value: version.name });
    box.setAttribute('aria-label', 'Name of the draft');
    let done = false;
    const end = (save) => {
      if (done) return;
      done = true;
      const name = box.value.trim();
      if (save && name && name !== version.name) act(`/${version.id}`, { do: 'rename', name });
      else load();
    };
    box.addEventListener('keydown', (event) => {
      if (event.key === 'Enter') { event.preventDefault(); end(true); }
      if (event.key === 'Escape') { event.preventDefault(); event.stopPropagation(); end(false); }
    });
    box.addEventListener('blur', () => end(true));
    row.querySelector('strong').replaceWith(box);
    box.focus();
    box.select();
  }

  function rowOf(version, changed) {
    const row = document.createElement('li');
    row.classList.toggle('is-open', version.open);
    const text = document.createElement('div');
    const name = document.createElement('strong');
    name.textContent = version.name || 'Automatic copy';
    const about = document.createElement('small');
    about.textContent = [date.format(new Date(version.at)), version.slides === 1 ? '1 slide' : `${version.slides} slides`,
      version.open ? (changed ? 'Open now, changed since' : 'Open now') : ''].filter(Boolean).join(' · ');
    text.append(name, about);
    const tools = document.createElement('span');
    if (version.open && changed) tools.append(button('Save changes', () => act(`/${version.id}`, { do: 'save' }), 'Saves the slides as they are now to this draft'));
    if (!version.open || changed) tools.append(button(version.open ? 'Undo changes' : 'Open', () => act(`/${version.id}`, { do: 'open' }, p.reload), version.open ? 'Goes back to the draft as it was saved' : ''));
    tools.append(
      button(version.auto ? 'Name it' : 'Rename', () => rename(row, version), version.auto ? 'Keeps this copy as a draft' : ''),
      button('Delete', (el) => { // asks once more, in place
        if (el.dataset.sure) { act(`/${version.id}`, { do: 'delete' }); return; }
        el.dataset.sure = '1';
        el.textContent = 'Delete for good';
        el.classList.add('is-danger');
      }),
    );
    row.append(text, tools);
    return row;
  }

  function draw({ versions, changed }) {
    const drafts = versions.filter((version) => !version.auto);
    const kept = versions.filter((version) => version.auto);
    list.replaceChildren();
    const part = (title, rows) => {
      if (!rows.length) return;
      const head = document.createElement('h3');
      head.textContent = title;
      const items = document.createElement('ul');
      items.append(...rows.map((version) => rowOf(version, changed)));
      list.append(head, items);
    };
    part('Drafts', drafts);
    part('Kept automatically', kept);
    $('versions-empty').hidden = versions.length > 0;
    let n = drafts.length + 1;
    while (drafts.some((version) => version.name === `Draft ${n}`)) n += 1;
    input.value = `Draft ${n}`;
  }
  const load = () => act('', null);

  form.addEventListener('submit', (event) => {
    event.preventDefault();
    const name = input.value.trim();
    if (!name) { input.focus(); return; }
    act('', { name }, (data) => { draw(data); says('Saved as a draft.'); });
  });
  $('versions-close').addEventListener('click', () => dialog.close());

  return {
    async open() {
      list.replaceChildren();
      $('versions-empty').hidden = true;
      says('');
      dialog.showModal();
      await load();
      input.focus();
      input.select();
    },
  };
}
