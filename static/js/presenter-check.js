// "Check" (presenter mode): opens everything the talk shows once, on this
// computer and in this browser, and says what would go wrong on stage.

const $ = (id) => document.getElementById(id);
const DAY = 86400000;

export function createCheck(p) {
  const dialog = $('check-dialog');
  const list = $('check-list');
  let run = 0;

  function row(title) {
    const li = document.createElement('li');
    const text = document.createElement('div');
    const name = document.createElement('strong');
    const detail = document.createElement('small');
    name.textContent = title;
    text.append(name, detail);
    li.append(document.createElement('i'), text);
    li.dataset.state = 'busy';
    list.append(li);
    return (state, says = '', action = null) => {
      li.dataset.state = state; // busy | ok | warn | bad
      detail.textContent = says;
      li.querySelector('button')?.remove();
      if (!action) return;
      const button = document.createElement('button');
      Object.assign(button, { type: 'button', className: 'p-btn', textContent: action.label });
      button.addEventListener('click', action.run);
      li.append(button);
    };
  }

  const numbers = (slides) => slides.map((slide) => p.slides.indexOf(slide) + 1).join(', ');
  const plural = (n, word) => `${n} ${word}${n === 1 ? '' : 's'}`;
  const goTo = (slide) => ({ label: 'Show', run: () => { dialog.close(); p.edit(slide); } });

  const playsVideo = (url) => new Promise((resolve) => {
    const video = document.createElement('video');
    video.muted = true;
    video.preload = 'auto';
    video.addEventListener('loadeddata', () => resolve(video.videoWidth > 0), { once: true });
    video.addEventListener('error', () => resolve(false), { once: true });
    setTimeout(() => resolve(false), 15000);
    video.src = url;
  });
  const opensPicture = async (url) => {
    const image = new Image();
    image.src = url;
    await image.decode();
    return true;
  };

  async function check() {
    run += 1;
    const mine = run;
    const old = () => mine !== run || !dialog.open;
    const found = { bad: 0, warn: 0 };
    list.replaceChildren();
    $('check-again').disabled = true;
    $('check-result').textContent = 'Checking… Keep this window open.';
    const settle = (set, state, says, action) => { if (found[state] !== undefined) found[state] += 1; set(state, says, action); };

    // The slides themselves.
    const slidesRow = row('Slides');
    const shown = p.slides.filter((slide) => !slide.skip);
    const empty = shown.filter(p.hasNothing);
    const bare = shown.filter((slide) => ['text', 'text_media'].includes(slide.layout) && !slide.text?.trim() && !slide.media && !p.itemsOf(slide).length && !p.has3D(slide));
    const open = shown.filter((slide) => p.itemsOf(slide).some((item) => item.type === 'media' && !item.media));
    const lost = shown.filter((slide) => p.lostModel(slide));
    if (shown.length === empty.length) settle(slidesRow, 'bad', 'There is nothing to show yet.');
    else if (lost.length) settle(slidesRow, 'bad', `A model is missing on slide ${numbers(lost)}. It was deleted, or its access has ended.`, goTo(lost[0]));
    else if (empty.length) settle(slidesRow, 'warn', `Slide ${numbers(empty)} is empty and will be left out.`, goTo(empty[0]));
    else if (open.length) settle(slidesRow, 'warn', `Slide ${numbers(open)} has an empty picture frame. The audience does not see the frame.`, goTo(open[0]));
    else if (bare.length) settle(slidesRow, 'warn', `Slide ${numbers(bare)} has only a title.`, goTo(bare[0]));
    else {
      const hidden = p.slides.length - shown.length;
      settle(slidesRow, 'ok', `${plural(shown.length, 'slide')}${hidden ? `, ${hidden} hidden` : ''}`);
    }

    // Codes that lead the audience to a closed door.
    const closed = shown.filter((slide) => p.qrProblem(slide));
    if (shown.some((slide) => slide.layout === 'qr')) {
      const set = row('QR code');
      if (closed.length) settle(set, 'bad', p.qrProblem(closed[0]), goTo(closed[0]));
      else settle(set, 'ok', 'Phones can open the address. They need internet.');
    }

    const asking = shown.filter((slide) => slide.quiz);
    if (asking.length) {
      const set = row('Questions for the audience');
      const short = asking.filter((slide) => !slide.title?.trim() || (slide.quiz.kind === 'choice' && p.optionsOf(slide).length < 2));
      if (short.length) settle(set, 'warn', `Slide ${numbers(short)} needs a question and at least two answers.`, goTo(short[0]));
      else if (p.packaged) settle(set, 'ok', 'In the downloaded file the audience cannot answer. The correct answer shows on a click.');
      else settle(set, 'ok', 'Phones answer over the internet. Without it, the correct answer still shows on a click.');
    }

    // Pictures and videos, played in this browser.
    const names = p.mediaNames();
    if (names.length) {
      const set = row('Pictures and videos');
      const broken = [];
      for (const [n, name] of names.entries()) {
        set('busy', `${n + 1} of ${names.length}`);
        const ok = await p.mediaUrl(name).then((url) => (p.isVideo(name) ? playsVideo(url) : opensPicture(url))).catch(() => false);
        if (old()) return;
        if (!ok) broken.push(name);
      }
      const slides = p.slides.filter((slide) => p.filesOf(slide).some((name) => broken.includes(name)));
      if (!broken.length) settle(set, 'ok', `${plural(names.length, 'file')} open in this browser`);
      else settle(set, 'bad', slides.length ? `The file on slide ${numbers(slides)} does not open in this browser.` : 'The logo does not open.', slides[0] && goTo(slides[0]));
    }

    // The graphics of this computer, then every model in the real viewer.
    const models = p.shownModels();
    if (models.length) {
      const set = row('3D graphics');
      const gl = document.createElement('canvas').getContext('webgl2');
      const info = gl?.getExtension('WEBGL_debug_renderer_info');
      const card = gl ? String(gl.getParameter(info ? info.UNMASKED_RENDERER_WEBGL : gl.RENDERER)) : '';
      gl?.getExtension('WEBGL_lose_context')?.loseContext();
      if (!gl) settle(set, 'bad', 'This browser cannot show 3D. Turn on graphics acceleration in its settings, or use Chrome or Edge.');
      else if (/swiftshader|llvmpipe|software|basic render/i.test(card)) settle(set, 'warn', 'This browser draws 3D without the graphics card, so models may move slowly. Turn on graphics acceleration in its settings.');
      else settle(set, 'ok', 'Uses the graphics card');
      if (gl) {
        for (const model of models) {
          const line = row(model.name);
          line('busy', 'Opening the viewer…');
          const ok = await p.openViewer(model).then(() => true, () => false);
          if (old()) return;
          const left = model.expires ? Math.floor((new Date(model.expires) - Date.now()) / DAY) : null;
          if (!ok) settle(line, 'bad', 'The 3D model did not open. Check the connection and try again.');
          else if (left !== null && left < 30) settle(line, 'warn', `Opens. Access to this model ends in ${plural(Math.max(0, left), 'day')}.`);
          else settle(line, 'ok', 'Opens in the viewer');
        }
      }
    }

    // The copy that runs without internet.
    if (!p.packaged) {
      const set = row('Without internet');
      const saved = await p.offlineReady().catch(() => false);
      if (old()) return;
      if (saved) settle(set, 'ok', 'This browser holds a current copy of the presentation');
      else {
        settle(set, 'warn', 'The current presentation is not saved on this computer.', {
          label: 'Save now',
          run: async () => {
            set('busy', 'Saving…');
            const done = await p.makeOffline().then(p.offlineReady).catch(() => false);
            set(done ? 'ok' : 'bad', done ? 'This browser holds a current copy of the presentation' : 'The presentation could not be saved. Check the connection and try again.');
          },
        });
      }
    }

    $('check-again').disabled = false;
    $('check-result').textContent = found.bad ? `${plural(found.bad, 'problem')} to fix before the presentation.`
      : found.warn ? `Everything opens. ${plural(found.warn, 'thing')} to look at.` : 'Ready to present on this computer.';
  }

  $('check-again').addEventListener('click', check);
  $('check-close').addEventListener('click', () => dialog.close());
  return { open() { dialog.showModal(); check(); } };
}
