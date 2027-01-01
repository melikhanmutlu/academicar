// The audience takes part (talk_audience.py): phones scan one code, answer the
// question on the slide and send questions of their own, without a name.
// presenter.js loads this when the talk reaches a question or the speaker opens
// it; without internet a question is an ordinary slide.

const RESUME_KEY = `academicar-room:${location.pathname}`;
const WALL = 12; // answers on the slide at once; the rest are counted
const $ = (id) => document.getElementById(id);

export function createRoom(p) {
  const base = `${p.liveUrl}/room`;
  const ask = async (path, body) => {
    const response = await p.postJson(`${base}${path}`, body, { signal: AbortSignal.timeout?.(12000) });
    if (!response.ok) throw new Error(`room${path} ${response.status}`);
    return response.json();
  };
  const remember = (on) => { try { if (on) sessionStorage.setItem(RESUME_KEY, '1'); else sessionStorage.removeItem(RESUME_KEY); } catch { /* private mode */ } };

  const dialog = $('room-dialog');
  const board = $('room-board');
  const button = $('room-btn');
  let on = false;
  let session = null;
  let url = '';
  let qr = '';
  let sent = '';
  let timer = null;
  let misses = 0;
  let guests = 0;
  let asks = [];
  let answers = {}; // by question id: { answers, counts | texts }
  let starting = null;

  const shortUrl = () => url.replace(/^https?:\/\//, '');
  const asking = () => (p.presenting && p.current?.quiz && (p.current.quiz.kind === 'open' || p.optionsOf(p.current).length > 1) ? p.current : null);
  const people = (n) => (n === 1 ? '1 person joined' : `${n} people joined`);
  const answered = (n) => (n === 1 ? '1 answer' : `${n} answers`);
  const questions = (n) => (n === 1 ? '1 question' : `${n} questions`);
  const line = () => [people(guests), asking() && answered(answers[asking().quiz.id]?.answers || 0), questions(asks.length)].filter(Boolean).join(' · ');

  // ---- what the phones are told, and what they sent ----
  function now() {
    const slide = asking();
    return {
      question: slide ? { ...slide.quiz, title: slide.title || '', options: p.optionsOf(slide) } : null,
      told: Boolean(slide) && p.isTold(slide),
      model: p.presenting ? p.modelOf(p.current) : null,
      follow: Boolean(p.deck.follow),
      show: p.deck.follow ? p.onScreen() : null,
    };
  }

  // Listeners who follow see the 3D view as a picture, taken when it has come
  // to rest (a first one at once), or every five seconds while it keeps turning.
  // None while nobody is there.
  const view = { at: '', last: '', sent: '', since: 0, busy: false };
  async function lookAtView() {
    if (!on || !p.deck.follow || !p.presenting || !guests || misses || view.busy) return;
    const mark = p.viewMark();
    if (!mark) return;
    const { at } = p.onScreen();
    const now = at + mark;
    if (now !== view.last) {
      view.last = now;
      view.since ||= Date.now();
      if (at === view.at && Date.now() - view.since < 5000) return;
    }
    view.since = 0;
    if (now === view.sent) return;
    view.busy = true;
    try {
      const picture = await p.viewPicture();
      if (picture && p.onScreen()?.at === at) {
        const response = await p.post(`${base}/view?session=${session}&at=${encodeURIComponent(at)}`, { headers: { 'Content-Type': picture.type }, body: picture });
        if (response.ok) { view.sent = now; view.at = at; }
      }
    } catch { /* the next look tries again */ }
    view.busy = false;
  }
  setInterval(lookAtView, 1000);
  async function sync() {
    clearTimeout(timer);
    if (!on) return;
    const state = now();
    const mark = JSON.stringify(state);
    try {
      const data = await ask('/sync', { session, ...(mark === sent ? {} : { now: state }) });
      if (!on) return;
      if (!data.on) { stopped(); return; } // ended in another window
      sent = mark;
      misses = 0;
      ({ guests, asks } = data);
      if (data.view_missing && !view.busy) view.sent = view.at = '';
      if (data.question) answers[data.question.id] = data.question;
    } catch (error) {
      misses += 1;
    }
    draw();
    if (on) timer = setTimeout(sync, misses ? Math.min(15000, 1000 * 2 ** misses) : JSON.stringify(now()) !== sent ? 60 : asking() ? 1200 : 3000);
  }
  const soon = () => { if (on && !misses) { clearTimeout(timer); timer = setTimeout(sync, 60); } };

  // ---- on the slide ----
  const make = (tag, className, text = '', doc = document) => {
    const el = doc.createElement(tag);
    if (className) el.className = className;
    el.textContent = text;
    return el;
  };
  function drawSlide() {
    const slide = p.slideEl;
    const current = asking();
    const own = current?.quiz;
    const show = Boolean(on && own && slide && !p.editing);
    slide?.classList.toggle('is-live', show);
    if (!show) { slide?.querySelectorAll('.p-join, .p-wall').forEach((el) => el.remove()); return; }
    const got = answers[own.id] || { answers: 0 };
    const told = p.isTold(current);
    const host = slide.querySelector('.p-options')?.parentElement || [...slide.querySelectorAll('.p-text')].at(-1);
    let changed = false;

    slide.querySelectorAll('.p-options li').forEach((li, n) => {
      const count = got.counts?.[n] || 0;
      const share = got.answers ? Math.round((100 * count) / got.answers) : 0;
      li.style.setProperty('--share', told ? `${share}%` : '0%');
      li.querySelector('em').textContent = told && got.counts ? `${share}% · ${count}` : '';
    });

    let wall = host.querySelector('.p-wall');
    if (own.kind === 'open' && told) {
      const texts = got.texts || [];
      const mark = JSON.stringify([texts.slice(0, WALL), got.answers]);
      if (!wall) { wall = make('div', 'p-wall'); host.append(wall); }
      if (wall.dataset.mark !== mark) {
        wall.dataset.mark = mark;
        wall.replaceChildren(...texts.slice(0, WALL).map((reply) => make('span', '', reply.text)));
        if (!texts.length) wall.append(make('i', '', 'No answers yet'));
        else if (got.answers > WALL) wall.append(make('i', '', `+${got.answers - Math.min(WALL, texts.length)} more`));
        changed = true;
      }
    } else if (wall) { wall.remove(); changed = true; }

    let strip = host.querySelector('.p-join');
    if (!strip) {
      strip = make('div', `p-join${own.kind === 'open' ? ' is-large' : ''}`);
      const image = new Image();
      image.src = qr;
      image.alt = 'QR code';
      const words = make('div');
      words.append(make('strong', '', own.kind === 'open' ? 'Write your answer on your phone' : 'Answer on your phone'), make('b', '', shortUrl()), make('small'));
      strip.append(image, words);
      changed = true;
    }
    if (host.lastElementChild !== strip) host.append(strip);
    strip.querySelector('small').textContent = `${people(guests)} · ${answered(got.answers)}`;
    if (changed) p.refit();
  }

  // ---- what the speaker sees ----
  async function moderate(reply, state) {
    asks = asks.filter((item) => item !== reply);
    Object.values(answers).forEach((got) => { if (got.texts) got.texts = got.texts.filter((item) => item !== reply); });
    draw();
    try {
      await ask('/reply', { id: reply.id, state });
    } catch {
      p.notify('This could not be saved. Check the connection.');
    }
    soon();
  }
  // Also for the speaker window, which is a document of its own.
  function rows(items, isAsk, doc = document) {
    return items.map((reply) => {
      const li = doc.createElement('li');
      const act = (label, state) => {
        const el = make('button', doc === document ? 'p-btn' : '', label, doc);
        el.type = 'button';
        el.addEventListener('click', () => moderate(reply, state));
        return el;
      };
      li.append(make('span', '', reply.text, doc), ...(isAsk ? [act('Answered', 'done')] : []), act('Hide', 'hidden'));
      return li;
    });
  }
  const written = () => (asking()?.quiz.kind === 'open' ? answers[asking().quiz.id]?.texts || [] : []);
  const askRows = (doc) => [...rows(written(), false, doc), ...rows(asks, true, doc)];

  const follows = $('room-follow');
  follows.addEventListener('change', () => {
    if (follows.checked) p.deck.follow = true; else delete p.deck.follow;
    p.saveSoon();
    draw();
    soon();
  });
  function drawDialog() {
    follows.checked = Boolean(p.deck.follow);
    $('room-off').hidden = on;
    $('room-on').hidden = !on;
    $('room-end').hidden = !on;
    if (!on) return;
    $('room-line').textContent = misses > 1 ? 'No connection. The presentation goes on, answers return with the internet.' : line();
    $('room-line').dataset.state = misses > 1 ? 'lost' : 'on';
    if (!dialog.open) return;
    const list = $('room-asks');
    if (!list.contains(document.activeElement)) list.replaceChildren(...rows(asks, true));
    $('room-none').hidden = asks.length > 0;
    const texts = written();
    $('room-written').hidden = !texts.length;
    $('room-texts').replaceChildren(...rows(texts, false));
  }
  function draw() {
    button.setAttribute('aria-pressed', String(on));
    button.dataset.state = !on ? '' : misses > 1 ? 'lost' : 'on';
    button.dataset.count = on && asks.length ? String(Math.min(99, asks.length)) : '';
    document.querySelectorAll('[data-follow]').forEach((el) => { el.hidden = (el.dataset.follow === 'on') !== Boolean(p.deck.follow); });
    if (!board.hidden) $('room-board-count').textContent = people(guests);
    drawSlide();
    drawDialog();
    p.roomChanged();
  }

  // ---- opening and ending it ----
  function start() {
    if (on) return Promise.resolve();
    starting ||= ask('', { on: true }).then((data) => {
      if (session !== data.session) { answers = {}; asks = []; guests = 0; }
      ({ session, url, qr } = data);
      on = true;
      sent = '';
      misses = 0;
      remember(true);
      showAddress();
      p.recount();
      draw();
      sync();
    }).finally(() => { starting = null; });
    return starting;
  }
  function stopped() {
    on = false;
    clearTimeout(timer);
    remember(false);
    board.hidden = true;
    p.recount();
    draw();
  }
  async function end() {
    p.ended();
    try {
      const data = await ask('', { on: false });
      stopped();
      $('room-off-note').textContent = data.kept ? 'The audience can no longer send anything. The summary is ready.' : 'Ended. Nobody had joined, so there is no summary.';
      if (!dialog.open && data.kept) p.notify('The summary of the audience is ready.', { label: 'Open', run: openSummary });
    } catch {
      p.notify('It could not be ended. Check the connection and try again.');
    }
  }
  const openSummary = () => window.open(`${p.liveUrl}/summary`, '_blank', 'noopener');

  async function begin() {
    $('room-start').disabled = true;
    $('room-off-note').textContent = 'Preparing the code…';
    try {
      await start();
      $('room-off-note').textContent = '';
    } catch {
      $('room-off-note').textContent = 'This needs internet. Check the connection and try again.';
    }
    $('room-start').disabled = false;
  }
  // The address is always the same one: it can be shared before the talk.
  function showAddress() {
    document.querySelectorAll('[data-room-url]').forEach((el) => { el.textContent = shortUrl(); });
    document.querySelectorAll('[data-room-qr]').forEach((image) => { image.src = qr; });
  }
  $('room-copy').addEventListener('click', async (event) => {
    const button = event.currentTarget;
    try { await navigator.clipboard.writeText(url); button.textContent = 'Copied'; } catch { button.textContent = 'Press Ctrl+C'; }
    setTimeout(() => { button.textContent = 'Copy the link'; }, 2000);
  });
  function open() {
    if (!url && p.links.audience) {
      url = p.links.audience;
      p.mediaUrl('qr-audience.png').then((image) => { qr ||= image; showAddress(); }).catch(() => {});
      showAddress();
    }
    $('room-off-note').textContent = '';
    dialog.showModal();
    draw();
  }
  const hideCode = () => { board.hidden = true; };
  async function toggleCode() {
    if (!board.hidden) { hideCode(); return; }
    try {
      await start();
      board.hidden = false;
      draw();
    } catch {
      p.notify('This needs internet. Check the connection and try again.');
    }
  }
  $('room-start').addEventListener('click', begin);
  $('room-end').addEventListener('click', end);
  $('room-show').addEventListener('click', () => { dialog.close(); if (board.hidden) toggleCode(); });
  $('room-close').addEventListener('click', () => dialog.close());
  board.addEventListener('click', hideCode);

  let shown = null;
  return {
    start, open, toggleCode, hideCode, line, askRows,
    get on() { return on; },
    get showing() { return !board.hidden; },
    changed() {
      if (shown !== p.current) { shown = p.current; board.hidden = true; }
      if (!on) return;
      drawSlide();
      if (JSON.stringify(now()) !== sent) soon();
    },
    // The talk was closed while phones can still write.
    left() { if (on && guests) p.notify('The audience can still send questions.', { label: 'End and see the summary', run: () => end().then(() => { if (!on) openSummary(); }) }); },
  };
}
