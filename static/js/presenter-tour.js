// The first visit to the editor: five places, one short card for each. Opens by
// itself once in a browser, and from the list of keyboard shortcuts.

const KEY = 'academicar-presenter-tour';
const $ = (id) => document.getElementById(id);

const STOPS = [
  { at: () => $('slide-list').parentElement, title: 'Your slides', text: 'Add one with “+ Slide”, drag to reorder. A right click, or “…”, copies, hides or deletes a slide.' },
  { at: () => $('form-add'), title: 'Add to the slide', text: 'Text, pictures, videos, shapes, charts and tables. Drag them into place; double-click a text to write.' },
  { at: () => $('panel-tabs'), tab: 'model', title: 'The live 3D model', text: 'Choose a model for the slide, turn it the way you want and press “Use the view on screen”. Each further view is one click in the talk.' },
  { at: () => $('panel-tabs'), tab: 'deck', title: 'One look for all slides', text: 'Designs, fonts and slide changes for the whole presentation.' },
  { at: () => $('share-menu'), title: 'Before the talk', text: 'Save it for use without internet, as one file, as PowerPoint or as PDF. “Check” opens everything once, then press “Start presenting”.' },
];

export const tourSeen = () => { try { return Boolean(localStorage.getItem(KEY)); } catch { return true; } };

export function showTour() {
  if (document.getElementById('tour')) return;
  try { localStorage.setItem(KEY, '1'); } catch { /* private mode */ }
  const returnTo = document.activeElement;
  const tab = document.querySelector('#panel-tabs [aria-selected="true"]');
  const ring = document.createElement('div');
  ring.className = 'p-tour-ring';
  const card = document.createElement('div');
  card.className = 'p-tour';
  card.id = 'tour';
  card.setAttribute('role', 'dialog');
  card.setAttribute('aria-labelledby', 'tour-title');
  const [count, title, text, row] = ['small', 'h2', 'p', 'div'].map((name) => document.createElement(name));
  title.id = 'tour-title';
  title.tabIndex = -1;
  const button = (label, run, main) => {
    const el = document.createElement('button');
    el.type = 'button';
    el.className = `p-btn${main ? ' is-primary' : ''}`;
    el.textContent = label;
    el.addEventListener('click', run);
    row.append(el);
    return el;
  };
  let n = 0;
  button('Skip', close);
  const back = button('Back', () => go(n - 1));
  const next = button('Next', () => (n + 1 < STOPS.length ? go(n + 1) : close()), true);
  card.append(count, title, text, row);
  document.body.append(ring, card);

  function place() {
    const el = STOPS[n].at();
    const box = el.getBoundingClientRect();
    const edge = { left: Math.max(4, box.left), top: Math.max(4, box.top), right: Math.min(innerWidth - 4, box.right), bottom: Math.min(innerHeight - 4, box.bottom) };
    Object.assign(ring.style, { left: `${edge.left}px`, top: `${edge.top}px`, width: `${edge.right - edge.left}px`, height: `${edge.bottom - edge.top}px` });
    const [w, h] = [card.offsetWidth, card.offsetHeight];
    // Below it when there is room, else beside it, else above.
    const below = edge.bottom + 12 + h < innerHeight - 8;
    const beside = !below && edge.right + 12 + w < innerWidth - 8;
    const left = beside ? edge.right + 12 : edge.left;
    const top = below ? edge.bottom + 12 : beside ? edge.top : edge.top - h - 12;
    Object.assign(card.style, { left: `${Math.max(8, Math.min(left, innerWidth - w - 8))}px`, top: `${Math.max(8, Math.min(top, innerHeight - h - 8))}px` });
  }
  function go(to) {
    n = to;
    const stop = STOPS[n];
    if (stop.tab) document.querySelector(`#panel-tabs [data-tab="${stop.tab}"]`)?.click();
    count.textContent = `${n + 1} / ${STOPS.length}`;
    title.textContent = stop.title;
    text.textContent = stop.text;
    back.hidden = !n;
    next.textContent = n + 1 < STOPS.length ? 'Next' : 'Done';
    place();
    title.focus({ preventScroll: true });
  }
  function close() {
    removeEventListener('resize', place);
    removeEventListener('keydown', keys, true);
    ring.remove();
    card.remove();
    tab?.click();
    returnTo?.focus?.({ preventScroll: true });
  }
  function keys(event) {
    if (event.code === 'Escape') close();
    else if (event.code === 'ArrowRight') next.click();
    else if (event.code === 'ArrowLeft') { if (n) go(n - 1); } else if (event.code === 'Tab' || event.code === 'Enter' || event.code === 'Space') { event.stopPropagation(); return; } else return;
    event.preventDefault();
    event.stopPropagation();
  }
  addEventListener('resize', place);
  addEventListener('keydown', keys, true);
  go(0);
}
