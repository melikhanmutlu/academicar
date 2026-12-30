// "Save as PDF" (presenter mode): every slide as one page, the 3D views as
// pictures, through the browser's own print window. A slide that walks through
// several scenes gets a page for each.

const WIDTH = 1280;
const HEIGHT = 720;

const BACKGROUNDS = { light: '#fff', paper: '#f7f3ea', dark: '#141414', navy: '#10203c' };

const CSS = `
  #talk-print { position:fixed; left:0; top:0; width:${WIDTH}px; z-index:-5; visibility:hidden; pointer-events:none; }
  .t-page { position:relative; box-sizing:border-box; width:${WIDTH}px; height:${HEIGHT}px; overflow:hidden; background:#fff; display:flex; break-after:page; break-inside:avoid; }
  .t-page:last-child { break-after:auto; }
  .t-page > * { flex:1 1 0; min-width:0; height:100%; }
  .t-page canvas { object-fit:contain; }
  .t-page img.t-view { object-fit:cover; background:#fff; }
  .t-page .p-slide { box-shadow:none; }
  .t-page .is-waiting { opacity:1 !important; visibility:visible !important; }
  @media print {
    @page { size:${WIDTH}px ${HEIGHT}px; margin:0; }
    html, body { height:auto !important; overflow:visible !important; background:#fff !important; }
    body > :not(#talk-print) { display:none !important; }
    #talk-print { position:static; visibility:visible; -webkit-print-color-adjust:exact; print-color-adjust:exact; }
  }`;

export async function printTalk(p) {
  // Which pictures of which model: the pages in order, then grouped by model
  // so each viewer opens once.
  const pages = [];
  for (const slide of p.slides) {
    if (slide.layout === 'compare') {
      pages.push({ slide, shots: [slide, slide.b].filter((view) => p.modelsById[view?.model_id]).map((view) => ({ model: view.model_id, view })) });
      continue;
    }
    const views = p.viewsOf(slide);
    const source = p.heldFrom(slide);
    if (views.length) views.forEach((view) => pages.push({ slide, shots: [{ model: slide.model_id, view }] }));
    else if (source) pages.push({ slide, shots: [{ model: p.ownModel(source), view: p.viewsOf(source).at(-1) || source.b || {} }] });
    else pages.push({ slide, shots: [] });
  }
  pages.forEach(({ slide, shots: views }) => {
    const width = WIDTH / (views.length + (p.isOnly3D(slide) ? 0 : 1));
    views.forEach((shot) => { shot.width = width; });
  });
  const shots = pages.flatMap((page) => page.shots);
  const wanted = [...new Set(shots.map((shot) => shot.model))];
  for (const [n, id] of wanted.entries()) {
    p.progress(`Taking pictures of the 3D models… ${n + 1}/${wanted.length}`);
    await p.openViewer(p.modelsById[id], async (win) => {
      const opening = win.viewerView.getState();
      for (const shot of shots.filter((item) => item.model === id)) {
        // The window takes the shape the picture has on its page.
        const scale = Math.min(window.innerWidth / shot.width, window.innerHeight / HEIGHT);
        Object.assign(win.frameElement.style, { width: `${Math.floor(shot.width * scale)}px`, height: `${Math.floor(HEIGHT * scale)}px` });
        const scene = win.viewerScenes?.list().find((item) => item.id === shot.view.scene_id);
        await win.viewerMotion.go(shot.view.view || scene?.state || opening, { duration: 0 });
        await new Promise((resolve) => setTimeout(resolve, 400));
        shot.url = await win.viewerMotion.picture();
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
  for (const { slide, shots: views } of pages) {
    const page = document.createElement('section');
    page.className = 't-page';
    root.append(page);
    if (!p.isOnly3D(slide)) {
      if (slide.layout === 'page') {
        const el = document.createElement('div');
        el.className = 'p-slide';
        const canvas = document.createElement('canvas');
        el.append(canvas);
        page.append(el);
        ready.push(p.renderPage(slide.page, canvas, views.length ? WIDTH / 2 : WIDTH, HEIGHT).then(() => {
          const over = p.pageOver(slide, canvas);
          el.append(over);
          return stillPictures(over);
        }));
      } else {
        const el = document.createElement('div');
        page.append(el);
        p.drawMade(slide, el, { final: true });
        ready.push(stillPictures(el));
      }
    }
    for (const shot of views) {
      const image = new Image();
      image.className = 't-view';
      image.alt = p.modelsById[shot.model].name;
      image.src = shot.url;
      // The model stands on the slide's own background, which also prints well.
      if (slide.layout !== 'page') image.style.backgroundColor = BACKGROUNDS[p.theme];
      page.append(image);
      ready.push(image.decode().catch(() => {}));
    }
  }
  await Promise.all(ready);
  await document.fonts?.ready;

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
