// "Save as PDF" (presenter mode): every slide as one page, the 3D views as
// pictures, through the browser's own print window. A slide that walks through
// several scenes gets a page for each.

const WIDTH = 1280;
const HEIGHT = 720;


const CSS = `
  #talk-print { position:fixed; left:0; top:0; width:${WIDTH}px; z-index:-5; visibility:hidden; pointer-events:none; }
  .t-page { position:relative; box-sizing:border-box; width:${WIDTH}px; height:${HEIGHT}px; overflow:hidden; background:#fff; display:flex; break-after:page; break-inside:avoid; }
  .t-page:last-child { break-after:auto; }
  .t-page > * { flex:1 1 0; min-width:0; height:100%; }
  .t-page canvas { object-fit:contain; }
  .t-page img { display:block; width:100%; height:100%; object-fit:cover; }
  .t-page .t-view { position:relative; background:#fff; overflow:hidden; }
  .t-page .t-view.is-placed { position:absolute; background:none; z-index:0; }
  .t-pin { position:absolute; width:0; height:0; font:600 15px/1.2 Inter, system-ui, sans-serif; }
  .t-pin i { position:absolute; width:12px; height:12px; margin:-6px; box-sizing:border-box; border:2.5px solid #fff; border-radius:50%; background:#ff682c; box-shadow:0 0 0 1px rgba(0,0,0,.35); }
  .t-pin span { position:absolute; left:13px; top:0; transform:translateY(-50%); width:max-content; max-width:220px; padding:4px 9px; border-radius:7px; background:#1e1e1e; color:#fff; }
  .t-pin.is-left span { left:auto; right:13px; }
  .t-page .p-slide { box-shadow:none; }
  .t-page .is-waiting { opacity:1 !important; visibility:visible !important; }
  @media print {
    @page { size:${WIDTH}px ${HEIGHT}px; margin:0; }
    html, body { height:auto !important; overflow:visible !important; background:#fff !important; }
    body > :not(#talk-print) { display:none !important; }
    #talk-print { position:static; visibility:visible; -webkit-print-color-adjust:exact; print-color-adjust:exact; }
  }`;

// The pages with everything on them, out of sight; also what the PowerPoint
// file is made from (presenter-pptx.js). `sharp`: how much finer PDF pages are drawn.
export async function layTalk(p, sharp = 1) {
  // Which pictures of which model: the pages in order, then grouped by model
  // so each viewer opens once.
  const pages = [];
  for (const slide of p.slides) {
    if (slide.layout === 'compare') {
      pages.push({ slide, shots: [slide, slide.b].filter((view) => p.modelsById[view?.model_id]).map((view) => ({ model: view.model_id, view })) });
      continue;
    }
    const views = p.viewsOf(slide).filter((view, n) => !n || view.view || view.scene_id); // a click that only moves the model looks the same
    const source = p.heldFrom(slide);
    if (views.length) views.forEach((view) => pages.push({ slide, shots: [{ model: slide.model_id, view }] }));
    else if (source) pages.push({ slide, shots: [{ model: p.ownModel(source), view: p.viewsOf(source).at(-1) || source.b || {} }] });
    else pages.push({ slide, shots: [] });
  }
  // A model on the slide itself: its picture has the shape of its box there.
  const shapeOf = (slide) => (slide.layout === 'page' ? p.aspect : p.ownShape(slide) || WIDTH / HEIGHT);
  const sheetOf = (slide) => Math.min(WIDTH, HEIGHT * shapeOf(slide));
  pages.forEach(({ slide, shots: views }) => {
    const width = WIDTH / (views.length + (p.isOnly3D(slide) ? 0 : 1));
    const sheet = p.onSlide(slide) ? sheetOf(slide) : 0;
    views.forEach((shot, n) => {
      shot.width = sheet ? (sheet * slide.box.w) / 100 : width;
      shot.height = sheet ? ((sheet / shapeOf(slide)) * slide.box.h) / 100 : HEIGHT;
      shot.pins = n ? [] : p.pinsOf(slide, shot.model);
    });
  });
  const shots = pages.flatMap((page) => page.shots);
  const wanted = [...new Set(shots.map((shot) => shot.model))];
  for (const [n, id] of wanted.entries()) {
    p.progress(`Taking pictures of the 3D models… ${n + 1}/${wanted.length}`);
    await p.openViewer(p.modelsById[id], async (win) => {
      const opening = win.viewerView.getState();
      for (const shot of shots.filter((item) => item.model === id)) {
        // The window takes the shape the picture has on its page.
        const scale = Math.min(window.innerWidth / shot.width, window.innerHeight / shot.height);
        Object.assign(win.frameElement.style, { width: `${Math.floor(shot.width * scale)}px`, height: `${Math.floor(shot.height * scale)}px` });
        const scene = win.viewerScenes?.list().find((item) => item.id === shot.view.scene_id);
        await win.viewerMotion.go(shot.view.view || scene?.state || opening, { duration: 0 });
        await new Promise((resolve) => setTimeout(resolve, 400));
        shot.url = await win.viewerMotion.picture();
        shot.spots = win.viewerMotion.spots(shot.pins).filter((spot) => spot.facing && spot.x > 0 && spot.x < 100 && spot.y > 0 && spot.y < 100);
        if (!shot.url) throw new Error('No picture of the 3D view');
      }
    });
  }

  p.progress('Preparing the pages…');
  document.getElementById('talk-print')?.remove();
  const root = document.createElement('div');
  root.id = 'talk-print';
  const style = document.createElement('style');
  style.textContent = CSS;
  root.append(style);
  document.body.append(root);
  const ready = [];
  const laid = [];
  function pictureOf(shot, slide = null) {
    const picture = document.createElement('div');
    picture.className = `t-view${slide ? ' is-placed' : ''}`;
    picture.dataset.model = shot.model;
    if (slide) Object.assign(picture.style, { left: `${slide.box.x}%`, top: `${slide.box.y}%`, width: `${slide.box.w}%`, height: `${slide.box.h}%` });
    const image = new Image();
    image.alt = p.modelsById[shot.model].name;
    image.src = shot.url;
    ready.push(image.decode().catch(() => {}));
    picture.append(image, ...shot.spots.map((spot) => {
      const pin = document.createElement('div');
      pin.className = `t-pin${spot.x > 60 ? ' is-left' : ''}`;
      Object.assign(pin.style, { left: `${spot.x}%`, top: `${spot.y}%` });
      const words = document.createElement('span');
      words.textContent = spot.text;
      pin.append(document.createElement('i'), words);
      return pin;
    }));
    return picture;
  }
  for (const { slide, shots: views } of pages) {
    const page = document.createElement('section');
    page.className = 't-page';
    laid.push({ slide, page, shots: views });
    root.append(page);
    const placed = p.onSlide(slide) && views.length > 0;
    if (!p.isOnly3D(slide)) {
      if (slide.layout === 'page') {
        const el = document.createElement('div');
        el.className = 'p-slide';
        const canvas = document.createElement('canvas');
        el.append(canvas);
        page.append(el);
        ready.push(p.renderPage(slide.page, canvas, (views.length && !placed ? WIDTH / 2 : WIDTH) * sharp, HEIGHT * sharp).then(() => {
          const over = p.pageOver(slide, canvas);
          if (placed) over.firstElementChild.prepend(pictureOf(views[0], slide));
          el.append(over);
          return stillPictures(over);
        }));
      } else {
        const el = document.createElement('div');
        page.append(el);
        p.drawMade(slide, el, { final: true });
        if (placed) el.querySelector('.p-canvas:not(.p-bg)').prepend(pictureOf(views[0], slide));
        ready.push(stillPictures(el));
      }
    }
    for (const shot of placed ? [] : views) {
      const picture = pictureOf(shot);
      // The model stands on the slide's own background, which also prints well.
      if (slide.layout !== 'page') picture.style.backgroundColor = p.groundOf(slide);
      page.append(picture);
    }
  }
  await Promise.all(ready);
  await document.fonts?.ready;
  return { root, laid };
}

export async function printTalk(p) {
  const { root } = await layTalk(p);
  const clean = () => root.remove();
  // Some browsers return from print() at once, others when its window closes.
  window.addEventListener('afterprint', () => setTimeout(clean, 1000), { once: true });
  window.print();
}

// Pictures loaded, and videos as the picture they start with.
async function stillPictures(el) {
  const until = (item, event) => new Promise((resolve) => {
    item.addEventListener(event, resolve, { once: true });
    item.addEventListener('error', resolve, { once: true });
    setTimeout(resolve, 8000);
  });
  await Promise.all([...el.querySelectorAll('img')].map((img) => (img.complete && img.src ? null : until(img, 'load'))));
  await Promise.all([...el.querySelectorAll('video')].map(async (video) => {
    if (video.readyState < 2) await until(video, 'loadeddata');
    const canvas = document.createElement('canvas');
    canvas.width = video.videoWidth || 16;
    canvas.height = video.videoHeight || 9;
    canvas.getContext('2d').drawImage(video, 0, 0);
    canvas.style.cssText = 'width:100%;height:100%';
    video.pause();
    video.replaceWith(canvas);
  }));
}
