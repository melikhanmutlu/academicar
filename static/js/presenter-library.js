// "My slide library" (presenter mode): slides kept from one presentation to be
// used in others (talk_library.py). presenter-edit.js loads this when a slide
// is first kept or the library is first opened.

const $ = (id) => document.getElementById(id);

export function createLibrary(p) {
  const dialog = $('library-dialog');
  const list = $('library-list');
  const search = $('library-search');
  const note = $('library-note');
  let slides = [];

  const says = (text, bad = false) => { note.textContent = text; note.classList.toggle('is-error', bad); };
  const reason = (error) => (error.message && !(error instanceof TypeError) ? error.message : 'This needs internet. Check the connection and try again.');
  async function ask(path, body) {
    const response = await fetch(p.data.library_url + path, body
      ? { method: 'POST', headers: { 'Content-Type': 'application/json', 'X-CSRFToken': p.data.csrf }, body: JSON.stringify(body) }
      : { cache: 'no-store' });
    const answer = await response.json().catch(() => ({}));
    if (!response.ok || !answer.ok) throw new Error(answer.error || '');
    return answer;
  }
  let busy = false;
  async function act(path, body, then = (answer) => { slides = answer.slides; draw(); }) {
    if (busy) return;
    busy = true;
    dialog.classList.add('is-busy');
    try {
      const answer = await ask(path, body);
      says('');
      then(answer);
    } catch (error) {
      says(reason(error), true);
    } finally {
      busy = false;
      dialog.classList.remove('is-busy');
    }
  }

  const button = (text, run) => {
    const el = document.createElement('button');
    Object.assign(el, { type: 'button', className: 'p-btn', textContent: text });
    el.addEventListener('click', () => run(el));
    return el;
  };

  function rename(name, item) {
    const box = document.createElement('input');
    Object.assign(box, { type: 'text', maxLength: 120, value: item.name });
    box.setAttribute('aria-label', 'Name of the slide');
    let done = false;
    const end = (save) => {
      if (done) return;
      done = true;
      const value = box.value.trim();
      if (save && value && value !== item.name) act(`/${item.id}`, { do: 'rename', name: value });
      else draw();
    };
    box.addEventListener('keydown', (event) => {
      if (event.key === 'Enter') { event.preventDefault(); end(true); }
      if (event.key === 'Escape') { event.preventDefault(); event.stopPropagation(); end(false); }
    });
    box.addEventListener('blur', () => end(true));
    name.replaceWith(box);
    box.focus();
    box.select();
  }

  function cardOf(item) {
    const card = document.createElement('li');
    const pick = document.createElement('button');
    Object.assign(pick, { type: 'button', className: 'p-library-pick', title: 'Add to this presentation' });
    pick.setAttribute('aria-label', `Add to this presentation: ${item.name}`);
    pick.append(p.thumbnail(item.slide));
    pick.addEventListener('click', () => act(`/${item.id}`, { do: 'add' }, (answer) => { dialog.close(); p.insert(answer.slide, answer.models); }));
    const name = document.createElement('strong');
    name.textContent = item.name;
    const tools = document.createElement('span');
    tools.append(
      button('Rename', () => rename(name, item)),
      button('Delete', (el) => { // asks once more, in place
        if (el.dataset.sure) { act(`/${item.id}`, { do: 'delete' }); return; }
        el.dataset.sure = '1';
        el.textContent = 'Delete for good';
        el.classList.add('is-danger');
      }),
    );
    card.append(pick, name, tools);
    return card;
  }

  function draw() {
    const wanted = search.value.trim().toLocaleLowerCase();
    const found = slides.filter((item) => `${item.name} ${item.slide.title || ''}`.toLocaleLowerCase().includes(wanted));
    list.replaceChildren(...found.map(cardOf));
    search.hidden = slides.length < 7;
    $('library-empty').hidden = slides.length > 0;
    if (slides.length && !found.length) says('No slide with this name.');
    else if (!note.classList.contains('is-error')) says('');
  }

  search.addEventListener('input', draw);
  $('library-close').addEventListener('click', () => dialog.close());

  return {
    async keep(slide, name) { await ask('', { slide, name }); },
    reason,
    open() {
      list.replaceChildren();
      search.value = '';
      $('library-empty').hidden = true;
      says('');
      dialog.showModal();
      act('', null);
    },
  };
}
