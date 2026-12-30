// What needs internet while presenting (talk_live.py): the phone remote and
// the code that opens the 3D view on the screen on the listeners' own phones.
// presenter.js loads this when one of them is first used; the talk itself
// never waits for it.

const RESUME_KEY = `academicar-remote:${location.pathname}`;
const $ = (id) => document.getElementById(id);

export function createLive(p) {
  const base = p.liveUrl;
  const ask = async (path, body) => {
    const response = await fetch(`${base}/${path}`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json', 'X-CSRFToken': p.csrf },
      body: JSON.stringify(body),
      signal: AbortSignal.timeout?.(12000),
    });
    if (!response.ok) throw new Error(`${path} ${response.status}`);
    return response.json();
  };
  const remember = (on) => { try { if (on) sessionStorage.setItem(RESUME_KEY, '1'); else sessionStorage.removeItem(RESUME_KEY); } catch { /* private mode */ } };

  // ---- phone remote ----
  const dialog = $('remote-dialog');
  const remoteBtn = $('remote-btn');
  let on = false;
  let phone = false;
  let seen = 0;
  let sent = '';
  let timer = null;
  let misses = 0;

  const nameOf = (slide) => (!slide ? '' : slide.title?.trim() || slide.text?.trim().split('\n')[0]
    || slide.items?.find((item) => item.text?.trim())?.text.trim().split('\n')[0] || (slide.layout === 'page' ? `Page ${slide.page}` : p.modelsById[slide.model_id]?.name) || 'Slide without a title');
  function screen() {
    const slide = p.current;
    return {
      title: nameOf(slide), next: nameOf(p.sequence[p.index + 1]), notes: slide?.notes || '',
      index: p.index + 1, count: p.sequence.length, step: p.step + 1, steps: p.stepCount(slide),
      minutes: p.deck.minutes || 0, running: p.clock.running, black: p.isBlack, presenting: p.presenting,
      model: p.has3D(slide), audience: !$('audience').hidden,
    };
  }
  const says = (state, text) => {
    $('remote-state').textContent = text;
    $('remote-state').dataset.state = state;
    remoteBtn.dataset.state = on ? state : '';
  };

  async function sync() {
    clearTimeout(timer);
    if (!on) return;
    const now = screen();
    const mark = JSON.stringify(now);
    try {
      const data = await ask('remote/sync', { seen, ...(mark === sent ? {} : { screen: { ...now, elapsed: p.clock.elapsed } }) });
      if (!on) return;
      if (!data.on) { // turned off in another window, or too old
        stopped();
        return;
      }
      sent = mark;
      misses = 0;
      seen = data.seen;
      phone = data.phone;
      says(phone ? 'on' : 'wait', phone ? 'Your phone is connected.' : 'Waiting for your phone…');
      data.do.forEach(obey);
    } catch (error) {
      misses += 1;
      if (misses > 1) says('lost', 'No connection. The presentation goes on, the remote returns with the internet.');
    }
    if (on) timer = setTimeout(sync, misses ? Math.min(10000, 1000 * 2 ** misses) : phone ? 500 : 2500);
  }
  const soon = () => { if (on && !misses) { clearTimeout(timer); timer = setTimeout(sync, 60); } };

  function obey(what) {
    if (what === 'next' || what === 'prev') {
      if (!$('audience').hidden) hideCodes();
      else if (p.isBlack) p.black();
      else p[what]();
    } else if (what === 'black') p.black();
    else if (what === 'view') p.resetView();
    else if (what === 'audience') toggleCodes();
    soon();
  }

  function stopped() {
    on = phone = false;
    sent = '';
    clearTimeout(timer);
    remember(false);
    says('', '');
    remoteBtn.setAttribute('aria-pressed', 'false');
    $('remote-qr').hidden = true;
    $('remote-stop').hidden = true;
    if (dialog.open) dialog.close();
  }

  async function startRemote() {
    if (on) return;
    says('wait', 'Preparing the code…');
    const data = await ask('remote', { on: true });
    on = true;
    seen = data.seen;
    misses = 0;
    sent = '';
    remember(true);
    $('remote-qr').src = data.qr;
    $('remote-qr').hidden = false;
    $('remote-stop').hidden = false;
    remoteBtn.setAttribute('aria-pressed', 'true');
    sync();
  }
  async function openRemote() {
    dialog.showModal();
    try {
      await startRemote();
    } catch {
      says('lost', 'The remote needs internet. Check the connection and try again.');
    }
  }
  $('remote-close').addEventListener('click', () => dialog.close());
  $('remote-stop').addEventListener('click', async () => {
    stopped();
    await ask('remote', { on: false }).catch(() => p.notify('The remote could not be turned off on the site. Its address ends by itself within 12 hours.'));
  });

  // ---- the audience's own view ----
  const codes = $('audience');
  function hideCodes() { codes.hidden = true; soon(); }
  let asked = 0;
  async function toggleCodes() {
    if (!codes.hidden) { hideCodes(); return; }
    const views = p.viewers.map((viewer) => ({ model_id: viewer.model, state: viewer.win.viewerView.getState() }));
    if (!views.length) { p.notify('Show a 3D model first. The code opens the view on the screen.'); return; }
    asked += 1;
    const mine = asked;
    try {
      const data = await ask('audience', { views });
      if (mine !== asked) return;
      $('audience-codes').replaceChildren(...data.codes.map((code) => {
        const figure = document.createElement('figure');
        const image = new Image();
        image.src = code.qr;
        image.alt = 'QR code';
        const name = document.createElement('figcaption');
        name.textContent = code.name;
        const address = document.createElement('small');
        address.textContent = code.url.replace(/^https?:\/\//, '');
        figure.append(image, name, address);
        return figure;
      }));
      $('audience-private').hidden = !data.codes.some((code) => code.private);
      codes.hidden = false;
      soon();
    } catch {
      p.notify('The code needs internet. Check the connection and try again.');
    }
  }
  codes.addEventListener('click', hideCodes);

  return {
    openRemote, toggleCodes,
    changed() { asked += 1; if (!codes.hidden) codes.hidden = true; soon(); },
    refresh: soon,
    get showing() { return !codes.hidden; },
    hideCodes,
    resume: () => startRemote().catch(() => { remember(false); says('', ''); }),
  };
}
