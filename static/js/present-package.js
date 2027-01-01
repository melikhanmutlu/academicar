// "Download talk" (presenter mode): the whole talk as one HTML file that opens
// with a double click on another computer, without AcademicAR or internet.
//
// A page opened from disk has no service worker and may not fetch its
// neighbours, so every file the talk loads (pages, viewer, models, scripts,
// fonts, the Draco decoder) travels inside it as base64. A small boot script
// hands them out as blob: URLs and answers fetch() from them. The file's own
// Content-Security-Policy blocks the network, so it never calls home.

const POLICY = "default-src 'none'; script-src 'unsafe-inline' 'unsafe-eval' blob:; style-src 'unsafe-inline' blob:; " +
  "img-src blob: data:; font-src data:; connect-src blob: data:; worker-src blob:; frame-src 'self' blob:; media-src blob:";

// Runs inside the downloaded file (stringified below), before anything else.
function boot() {
  const index = JSON.parse(document.getElementById('pkg-index').textContent);
  const urls = {};
  const blobs = {};
  const blob = (i) => {
    if (!blobs[i]) {
      const node = document.getElementById(`pkg-${i}`);
      const raw = atob(node.textContent);
      const bytes = new Uint8Array(raw.length);
      for (let n = 0; n < raw.length; n += 1) bytes[n] = raw.charCodeAt(n);
      blobs[i] = new Blob([bytes], { type: index[i].type });
      node.remove(); // the text is no longer needed: free the memory
    }
    return blobs[i];
  };
  const urlOf = (i) => { urls[i] = urls[i] || URL.createObjectURL(blob(i)); return urls[i]; };
  const find = (url) => index.findIndex((asset) => asset.url === url);
  const install = (win) => {
    const native = win.fetch.bind(win);
    win.fetch = (input, init) => {
      const url = new URL(input instanceof win.Request ? input.url : String(input), win.document.baseURI).href;
      if (/^(blob|data):/.test(url)) return native(input, init);
      const i = find(url);
      if (i < 0) return win.Promise.reject(new win.TypeError(`Not in this file: ${url}`));
      const body = blob(i);
      return win.Promise.resolve(new win.Response(body, {
        status: 200, headers: { 'Content-Type': index[i].type, 'Content-Length': String(body.size) },
      }));
    };
    // Neither this file's address nor the viewer frame's (about:srcdoc) is the
    // site's: relative addresses resolve against <base>, as they do online.
    const NativeURL = win.URL;
    win.URL = class extends NativeURL {
      constructor(url, from) {
        if (from === undefined) super(url);
        else super(url, /^(about|file):/.test(String(from)) ? win.document.baseURI : from);
      }
    };
    try { win.navigator.sendBeacon = () => false; } catch (error) { /* read-only */ }
  };
  const fill = (text) => text.replace(/pkg:(\d+):/g, (_, i) => urlOf(Number(i)));
  window.__talk = {
    install,
    viewer: async (url) => fill(await blob(find(new URL(url, document.baseURI).href)).text()),
  };
  install(window);
  const dataEl = document.getElementById('presenter-data');
  dataEl.textContent = fill(dataEl.textContent);
  document.querySelectorAll('link[data-pkg-href]').forEach((el) => { el.href = fill(el.dataset.pkgHref); });
  document.querySelectorAll('script[data-pkg-src]').forEach((el) => {
    const script = document.createElement('script');
    script.type = 'module';
    script.async = false;
    script.src = fill(el.dataset.pkgSrc);
    el.replaceWith(script);
  });
}

const jsonForScript = (value) => JSON.stringify(value).replace(/</g, '\\u003c');

function base64(blob) {
  return new Promise((resolve, reject) => {
    const reader = new FileReader();
    reader.onload = () => resolve(String(reader.result).split(',', 2)[1] || '');
    reader.onerror = () => reject(reader.error);
    reader.readAsDataURL(blob);
  });
}

// data: the presenter data; talk: its deck and slides; models: the ones it shows;
// media: addresses of its pictures and videos; openViewer(model, fn): runs
// fn(window) on a loaded viewer.
export async function buildTalk({ data, talk, models, media, fetchFile, fontFiles, openViewer, progress }) {
  const assets = new Map(); // absolute URL -> { i, blob }
  const add = (url, blob) => {
    if (!assets.has(url)) assets.set(url, { i: assets.size, blob });
    return `pkg:${assets.get(url).i}:`;
  };
  const absolute = (url) => new URL(url, location.href).href;
  const download = async (url) => {
    const href = absolute(url);
    if (assets.has(href)) return `pkg:${assets.get(href).i}:`;
    return add(href, await (await fetchFile(href)).blob());
  };
  const isFonts = (url) => new URL(url).hostname === 'fonts.googleapis.com';
  const stylesheet = async (url) => {
    const href = absolute(url);
    if (!isFonts(href)) return download(href);
    if (assets.has(href)) return `pkg:${assets.get(href).i}:`;
    let css = '';
    for (const face of await fontFiles(href)) {
      const font = await base64(await (await fetchFile(face.url)).blob());
      css += `${face.css.replace(/url\([^)]*\)/, `url(data:font/woff2;base64,${font})`)}\n`;
    }
    return add(href, new Blob([css], { type: 'text/css' }));
  };
  const page = async (url) => new DOMParser().parseFromString(await (await fetchFile(absolute(url))).text(), 'text/html');
  const rebase = (doc, url) => {
    const base = doc.createElement('base');
    base.href = absolute(url);
    doc.head.prepend(base);
  };
  const assetsIn = async (doc) => {
    for (const link of doc.querySelectorAll('link')) {
      if (link.rel === 'stylesheet') link.setAttribute('href', await stylesheet(link.getAttribute('href')));
      else if (link.rel === 'icon') link.setAttribute('href', await download(link.getAttribute('href')));
      else link.remove();
    }
  };

  // The viewers: what one loads while it opens is what it needs.
  for (const [n, model] of models.entries()) {
    progress(`Packing the 3D viewer… ${n + 1}/${models.length}`);
    const loaded = await openViewer(model, (win) => win.performance.getEntriesByType('resource').map((entry) => entry.name));
    const doc = await page(model.viewer_url);
    await assetsIn(doc);
    for (const script of doc.querySelectorAll('script[src]')) {
      script.setAttribute('src', await download(script.getAttribute('src')));
      script.removeAttribute('crossorigin');
      script.removeAttribute('integrity');
    }
    for (const el of doc.querySelectorAll('img[src], model-viewer[poster]')) {
      const name = el.localName === 'img' ? 'src' : 'poster';
      const value = el.getAttribute(name);
      if (value && !value.startsWith('data:')) el.setAttribute(name, await download(value).catch(() => 'data:,'));
    }
    for (const url of loaded) {
      const { protocol, hostname } = new URL(url);
      if (!protocol.startsWith('http') || hostname.startsWith('fonts.')) continue;
      await download(url).catch((error) => console.warn('Left out of the talk file', url, error));
    }
    await download(model.src);
    await download(data.studio_environment);
    const shim = doc.createElement('script');
    shim.textContent = 'parent.__talk.install(window);';
    doc.head.prepend(shim);
    // The viewer's save actions need the site; its token stays home.
    let html = `<!doctype html>\n${doc.documentElement.outerHTML}`;
    const token = html.match(/csrfToken = '([^']+)'/)?.[1];
    if (token) html = html.split(token).join('');
    add(absolute(model.viewer_url), new Blob([html], { type: 'text/html' }));
  }

  progress('Packing the slides…');
  const doc = await page(location.pathname);
  rebase(doc, location.pathname);
  const policy = doc.createElement('meta');
  policy.httpEquiv = 'Content-Security-Policy';
  policy.content = POLICY;
  doc.head.querySelector('meta[charset]').after(policy);
  await assetsIn(doc);
  doc.querySelectorAll('.p-back, .p-offline, #share-menu, #check-btn, #check-dialog, #share-dialog, #models-dialog, #versions-dialog, #library-dialog, #remote-dialog, #audience, #room-dialog, #room-board, #room-btn, #edit-btn, #edit-panel, #rail, #form-add, #slide-menu, #item-menu, #keys-dialog, #insert-dialog, #saved-msg, #talk-title').forEach((el) => el.remove());
  if (models.length) for (const url of data.draco) await download(url);
  for (const model of models) if (model.environment?.startsWith('/')) await download(model.environment);
  for (const [n, url] of media.entries()) {
    progress(`Packing pictures and videos… ${n + 1}/${media.length}`);
    await download(url);
  }
  if (data.pdf_url) await download(data.pdf_url);
  for (const link of doc.querySelectorAll('link[href]')) { // filled in by the boot script
    link.dataset.pkgHref = link.getAttribute('href');
    link.removeAttribute('href');
  }
  for (const script of doc.querySelectorAll('script[src]')) {
    const later = doc.createElement('script');
    later.type = 'text/plain';
    later.dataset.pkgSrc = await download(script.getAttribute('src'));
    script.remove();
    doc.body.append(later);
  }
  doc.getElementById('presenter-data').textContent = jsonForScript({
    ...data,
    models: models.map((model) => ({ ...model, poster: null })), // only the editor shows posters
    talk,
    package: true,
    csrf: '',
    token_url: '',
    save_url: '',
    check_js: '',
    pdf_js: '',
    pptx_js: '',
    pptx_url: '',
    use_url: '',
    tour_js: '',
    versions_url: '',
    versions_js: '',
    editable_url: '',
    library_url: '',
    library_media: '',
    library_js: '',
    templates_url: '',
    template_media: '',
    templates_js: '',
    live_url: '',
    live_js: '',
    room_js: '',
    share_url: null,
    other_models_url: null,
    kit_js: await download(data.kit_js),
    designs_js: await download(data.designs_js),
    stage_js: await download(data.stage_js),
    pdfjs: data.pdf_url ? await download(data.pdfjs) : '',
    pdfjs_worker: data.pdf_url ? await download(data.pdfjs_worker) : '',
  });

  // Written in pieces, so a large model never has to fit in one string twice.
  const html = `<!doctype html>\n${doc.documentElement.outerHTML}`;
  const end = html.lastIndexOf('</body>');
  const list = [...assets].map(([url, asset]) => ({ url, type: asset.blob.type || 'application/octet-stream' }));
  const parts = [html.slice(0, end), `<script type="application/json" id="pkg-index">${jsonForScript(list)}</script>\n`];
  let n = 0;
  for (const { i, blob } of assets.values()) {
    progress(`Writing the file… ${n += 1}/${assets.size}`);
    parts.push(`<script type="text/plain" id="pkg-${i}">`, new Blob([await base64(blob)]), '</script>\n');
  }
  parts.push(`<script>(${boot.toString()})();</script>\n`, html.slice(end));
  return new Blob(parts, { type: 'text/html' });
}
