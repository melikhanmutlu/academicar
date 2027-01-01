// What slides can be made of (presenter mode), next to the plain parts that
// presenter.js draws: fonts, shapes, icons, charts and the ways one slide gives
// way to the next. presentation.py whitelists the names used here.

// ---- fonts ---------------------------------------------------------------
// Kept on the site (static/fonts, open licences), so they work offline and
// inside a downloaded presentation. Each is loaded when a slide first uses it.

const LATIN = 'U+D, U+20-7E, U+A0-FF, U+131, U+152-153, U+2BB-2BC, U+2C6, U+2DA, U+2DC, U+300-304, U+308-309, U+323, U+2013-2014, U+2018-201A, U+201C-201E, U+2022, U+2026, U+2032-2033, U+2039-203A, U+2044, U+20AC, U+2122, U+2212, U+2215';
const LATIN_EXT = 'U+100-130, U+132-151, U+154-24F, U+259, U+2C7, U+2C9, U+2D8-2D9, U+2DB, U+2DD, U+305-307, U+30A-30C, U+326-328, U+1E00-1E9F, U+1EF2-1EF9, U+2020-2021, U+2030, U+20AE, U+20BA, U+20BD, U+2113';
// name -> [shown as, family, what stands in for it, [weights, end of the file name]...]
const FONT = {
  sans: ['Inter', 'Inter', 'system-ui, sans-serif'],
  arimo: ['Arimo (Arial)', 'Talk Arimo', 'Arial, sans-serif', ['400 700', '']],
  carlito: ['Carlito (Calibri)', 'Talk Carlito', 'Calibri, sans-serif', ['400', '-400'], ['700', '-700']],
  'open-sans': ['Open Sans', 'Talk Open Sans', 'sans-serif', ['300 800', '']],
  nunito: ['Nunito', 'Talk Nunito', 'sans-serif', ['200 1000', '']],
  montserrat: ['Montserrat', 'Talk Montserrat', 'sans-serif', ['100 900', '']],
  oswald: ['Oswald', 'Talk Oswald', 'sans-serif', ['200 700', '']],
  serif: ['Georgia', 'Georgia', '"Times New Roman", serif'],
  tinos: ['Tinos (Times)', 'Talk Tinos', '"Times New Roman", serif', ['400', '-400'], ['700', '-700']],
  'source-serif-4': ['Source Serif', 'Talk Source Serif', 'serif', ['200 900', '']],
  lora: ['Lora', 'Talk Lora', 'serif', ['400 700', '']],
  'playfair-display': ['Playfair Display', 'Talk Playfair', 'serif', ['400 900', '']],
  'eb-garamond': ['EB Garamond', 'Talk Garamond', 'Garamond, serif', ['400 800', '']],
  'roboto-slab': ['Roboto Slab', 'Talk Roboto Slab', 'serif', ['100 900', '']],
  'jetbrains-mono': ['JetBrains Mono', 'Talk Mono', 'monospace', ['100 800', '']],
  caveat: ['Caveat', 'Talk Caveat', 'cursive', ['400 700', '']],
};
export const fontNames = Object.entries(FONT).map(([key, [name]]) => [key, name]);
// "heading": the font of the titles, whichever the presentation has.
export const familyOf = (name) => (name === 'heading' ? 'var(--s-heading)' : FONT[name] ? `"${FONT[name][1]}", ${FONT[name][2]}` : '');
const filesFor = (name) => (FONT[name] || []).slice(3).flatMap(([weight, end]) => [['latin', LATIN], ['latin-ext', LATIN_EXT]]
  .map(([part, range]) => ({ file: `${name}-${part}${end}.woff2`, weight, range })));
export const fontAddresses = (names, base) => names.flatMap((name) => filesFor(name).map(({ file }) => new URL(base + file, document.baseURI).href));

const bytes = new Map(); // address -> promise of the file
const loaded = new WeakMap(); // window -> names it has
// Into `win` (the page, or the speaker's window). True when something new came.
export async function loadFonts(names, base, win = window) {
  if (!loaded.has(win)) loaded.set(win, new Map());
  const here = loaded.get(win);
  const missing = names.filter((name) => FONT[name] && !here.has(name));
  missing.forEach((name) => here.set(name, Promise.all(filesFor(name).map(async ({ file, weight, range }) => {
    const url = new URL(base + file, document.baseURI).href;
    if (!bytes.has(url)) {
      bytes.set(url, fetch(url).then((response) => { if (!response.ok) throw new Error(url); return response.arrayBuffer(); }));
      bytes.get(url).catch(() => bytes.delete(url));
    }
    const face = new win.FontFace(FONT[name][1], (await bytes.get(url)).slice(0), { weight, unicodeRange: range });
    win.document.fonts.add(await face.load());
  })).catch((error) => { here.delete(name); console.warn('A font could not be loaded', name, error); })));
  await Promise.all(names.map((name) => here.get(name)));
  return missing.length > 0;
}

// ---- shapes and icons ----------------------------------------------------

const SVG = 'http://www.w3.org/2000/svg';
const node = (name, attributes = {}) => {
  const el = document.createElementNS(SVG, name);
  for (const [key, value] of Object.entries(attributes)) el.setAttribute(key, value);
  return el;
};
// In a square of 100 by 100, pulled to the size of the element.
const SHAPE = {
  triangle: ['Triangle', 'M50 0L100 100H0Z'],
  diamond: ['Diamond', 'M50 0L100 50L50 100L0 50Z'],
  pentagon: ['Pentagon', 'M50 0L100 38L81 100H19L0 38Z'],
  hexagon: ['Hexagon', 'M25 0H75L100 50L75 100H25L0 50Z'],
  octagon: ['Octagon', 'M29 0H71L100 29V71L71 100H29L0 71V29Z'],
  star: ['Star', 'M50 0L61.8 38.2H100L69.1 61.8L80.9 100L50 76.4L19.1 100L30.9 61.8L0 38.2H38.2Z'],
  chevron: ['Chevron', 'M0 0H75L100 50L75 100H0L25 50Z'],
  block: ['Block arrow', 'M0 25H60V0L100 50L60 100V75H0Z'],
  parallelogram: ['Parallelogram', 'M25 0H100L75 100H0Z'],
  cross: ['Plus', 'M33 0H67V33H100V67H67V100H33V67H0V33H33Z'],
  bubble: ['Speech bubble', 'M8 0H92Q100 0 100 10V68Q100 78 92 78H42L22 100L24 78H8Q0 78 0 68V10Q0 0 8 0Z'],
};
export const shapeNames = Object.entries(SHAPE).map(([key, [name]]) => [key, name]);
export function drawShape(name) {
  const svg = node('svg', { viewBox: '0 0 100 100', preserveAspectRatio: 'none', 'aria-hidden': 'true' });
  svg.append(node('path', { d: SHAPE[name]?.[1] || '', class: 'p-outline' }));
  return svg;
}

// Lucide icons (ISC licence, static/vendor/lucide.LICENSE); the tooth is our own.
const ICON = {
  heart: '<path d="M2 9.5a5.5 5.5 0 0 1 9.591-3.676.56.56 0 0 0 .818 0A5.49 5.49 0 0 1 22 9.5c0 2.29-1.5 4-3 5.5l-5.492 5.313a2 2 0 0 1-3 .019L5 15c-1.5-1.5-3-3.2-3-5.5"/>',
  'heart-pulse': '<path d="M2 9.5a5.5 5.5 0 0 1 9.591-3.676.56.56 0 0 0 .818 0A5.49 5.49 0 0 1 22 9.5c0 2.29-1.5 4-3 5.5l-5.492 5.313a2 2 0 0 1-3 .019L5 15c-1.5-1.5-3-3.2-3-5.5"/><path d="M3.22 13H9.5l.5-1 2 4.5 2-7 1.5 3.5h5.27"/>',
  activity: '<path d="M22 12h-2.48a2 2 0 0 0-1.93 1.46l-2.35 8.36a.25.25 0 0 1-.48 0L9.24 2.18a.25.25 0 0 0-.48 0l-2.35 8.36A2 2 0 0 1 4.49 12H2"/>',
  brain: '<path d="M12 18V5"/><path d="M15 13a4.17 4.17 0 0 1-3-4 4.17 4.17 0 0 1-3 4"/><path d="M17.707 6.294A3 3 0 1 0 12 5a3 3 0 1 0-5.707 1.294"/><path d="M17.996 5.125a4 4 0 0 1 2.526 5.77"/><path d="M18 18a4 4 0 0 0 2-7.465"/><path d="M19.967 17.482a4 4 0 1 1-7.967.517 4 4 0 1 1-7.967-.517"/><path d="M6 18a4 4 0 0 1-2-7.465"/><path d="M6.004 5.125a4 4 0 0 0-2.526 5.77"/>',
  bone: '<path d="M17 10c.7-.7 1.69 0 2.5 0a2.5 2.5 0 1 0 0-5 .5.5 0 0 1-.5-.5 2.5 2.5 0 1 0-5 0c0 .81.7 1.8 0 2.5l-7 7c-.7.7-1.69 0-2.5 0a2.5 2.5 0 0 0 0 5c.28 0 .5.22.5.5a2.5 2.5 0 1 0 5 0c0-.81-.7-1.8 0-2.5Z"/>',
  'bone-fracture': '<path d="M14 4.5a1 1 0 0 1 5 0 .5.5 0 0 0 .5.5 1 1 0 0 1 0 5c-.81 0-1.8-.7-2.5 0l-1.958 1.957a.15.15 0 0 1-.252-.072l-.493-2.07a.15.15 0 0 0-.111-.112l-2.072-.494a.15.15 0 0 1-.072-.252L14 7c.7-.7 0-1.69 0-2.5"/><path d="m16 20-1-2"/><path d="m20 16-2-1"/><path d="m4 8 2 1"/><path d="m8 4 1 2"/><path d="M9.698 14.19a.15.15 0 0 0 .112.112l2.074.489a.15.15 0 0 1 .072.252L10 17c-.7.7 0 1.69 0 2.5a1 1 0 0 1-5 0 .495.495 0 0 0-.5-.5 1 1 0 0 1 0-5c.81 0 1.8.7 2.5 0l1.956-1.957a.15.15 0 0 1 .252.072z"/>',
  bandage: '<path d="M10 10.01h.01"/><path d="M10 14.01h.01"/><path d="M14 10.01h.01"/><path d="M14 14.01h.01"/><path d="M18 6v12"/><path d="M6 6v12"/><rect x="2" y="6" width="20" height="12" rx="2"/>',
  ear: '<path d="M6 8.5a6.5 6.5 0 1 1 13 0c0 6-6 6-6 10a3.5 3.5 0 1 1-7 0"/><path d="M15 8.5a2.5 2.5 0 0 0-5 0v1a2 2 0 1 1 0 4"/>',
  eye: '<path d="M2.062 12.348a1 1 0 0 1 0-.696 10.75 10.75 0 0 1 19.876 0 1 1 0 0 1 0 .696 10.75 10.75 0 0 1-19.876 0"/><circle cx="12" cy="12" r="3"/>',
  hand: '<path d="M18 11V6a2 2 0 0 0-2-2 2 2 0 0 0-2 2"/><path d="M14 10V4a2 2 0 0 0-2-2 2 2 0 0 0-2 2v2"/><path d="M10 10.5V6a2 2 0 0 0-2-2 2 2 0 0 0-2 2v8"/><path d="M18 8a2 2 0 1 1 4 0v6a8 8 0 0 1-8 8h-2c-2.8 0-4.5-.86-5.99-2.34l-3.6-3.6a2 2 0 0 1 2.83-2.82L7 15"/>',
  footprints: '<path d="M4 16v-2.38C4 11.5 2.97 10.5 3 8c.03-2.72 1.49-6 4.5-6C9.37 2 10 3.8 10 5.5c0 3.11-2 5.66-2 8.68V16a2 2 0 1 1-4 0"/><path d="M20 20v-2.38c0-2.12 1.03-3.12 1-5.62-.03-2.72-1.49-6-4.5-6C14.63 6 14 7.8 14 9.5c0 3.11 2 5.66 2 8.68V20a2 2 0 1 0 4 0"/><path d="M16 17h4"/><path d="M4 13h4"/>',
  baby: '<path d="M10 16c.5.3 1.2.5 2 .5s1.5-.2 2-.5"/><path d="M15 12h.01"/><path d="M19.38 6.813A9 9 0 0 1 20.8 10.2a2 2 0 0 1 0 3.6 9 9 0 0 1-17.6 0 2 2 0 0 1 0-3.6A9 9 0 0 1 12 3c2 0 3.5 1.1 3.5 2.5s-.9 2.5-2 2.5c-.8 0-1.5-.4-1.5-1"/><path d="M9 12h.01"/>',
  user: '<path d="M19 21v-2a4 4 0 0 0-4-4H9a4 4 0 0 0-4 4v2"/><circle cx="12" cy="7" r="4"/>',
  users: '<path d="M14 22v-1a3 3 0 0 0-3-3H5a3 3 0 0 0-3 3v1"/><path d="M22 16v-1a3 3 0 0 0-3-3h-4"/><circle cx="16" cy="5" r="3"/><circle cx="8" cy="11" r="3"/>',
  stethoscope: '<path d="M11 2v2"/><path d="M5 2v2"/><path d="M5 3H4a2 2 0 0 0-2 2v4a6 6 0 0 0 12 0V5a2 2 0 0 0-2-2h-1"/><path d="M8 15a6 6 0 0 0 12 0v-3"/><circle cx="20" cy="10" r="2"/>',
  syringe: '<path d="m18 2 4 4"/><path d="m17 7 3-3"/><path d="M19 9 8.7 19.3c-1 1-2.5 1-3.4 0l-.6-.6c-1-1-1-2.5 0-3.4L15 5"/><path d="m9 11 4 4"/><path d="m5 19-3 3"/><path d="m14 4 6 6"/>',
  pill: '<path d="m10.5 20.5 10-10a4.95 4.95 0 1 0-7-7l-10 10a4.95 4.95 0 1 0 7 7"/><path d="m8.5 8.5 7 7"/>',
  microscope: '<path d="M6 18h8"/><path d="M3 22h18"/><path d="M14 22a7 7 0 1 0 0-14h-1"/><path d="M9 14h2"/><path d="M9 12a2 2 0 0 1-2-2V6h6v4a2 2 0 0 1-2 2Z"/><path d="M12 6V3a1 1 0 0 0-1-1H9a1 1 0 0 0-1 1v3"/>',
  'test-tube': '<path d="M14.5 2v17.5c0 1.4-1.1 2.5-2.5 2.5s-2.5-1.1-2.5-2.5V2"/><path d="M8.5 2h7"/><path d="M14.5 16h-5"/>',
  'flask-conical': '<path d="M14 2v6a2 2 0 0 0 .245.96l5.51 10.08A2 2 0 0 1 18 22H6a2 2 0 0 1-1.755-2.96l5.51-10.08A2 2 0 0 0 10 8V2"/><path d="M6.453 15h11.094"/><path d="M8.5 2h7"/>',
  dna: '<path d="m10 16 1.5 1.5"/><path d="m14 8-1.5-1.5"/><path d="M15 2c-1.798 1.998-2.518 3.995-2.807 5.993"/><path d="m16.5 10.5 1 1"/><path d="m17 6-2.891-2.891"/><path d="M2 15c6.667-6 13.333 0 20-6"/><path d="m20 9 .891.891"/><path d="M3.109 14.109 4 15"/><path d="m6.5 12.5 1 1"/><path d="m7 18 2.891 2.891"/><path d="M9 22c1.798-1.998 2.518-3.995 2.807-5.993"/>',
  thermometer: '<path d="M14 4v10.54a4 4 0 1 1-4 0V4a2 2 0 0 1 4 0"/>',
  scan: '<path d="M3 7V5a2 2 0 0 1 2-2h2"/><path d="M17 3h2a2 2 0 0 1 2 2v2"/><path d="M21 17v2a2 2 0 0 1-2 2h-2"/><path d="M7 21H5a2 2 0 0 1-2-2v-2"/>',
  scissors: '<circle cx="6" cy="6" r="3"/><path d="M8.12 8.12 12 12"/><path d="M20 4 8.12 15.88"/><circle cx="6" cy="18" r="3"/><path d="M14.8 14.8 20 20"/>',
  ambulance: '<path d="M10 10H6"/><path d="M14 18V6a2 2 0 0 0-2-2H4a2 2 0 0 0-2 2v11a1 1 0 0 0 1 1h2"/><path d="M19 18h2a1 1 0 0 0 1-1v-3.28a1 1 0 0 0-.684-.948l-1.923-.641a1 1 0 0 1-.578-.502l-1.539-3.076A1 1 0 0 0 16.382 8H14"/><path d="M8 8v4"/><path d="M9 18h6"/><circle cx="17" cy="18" r="2"/><circle cx="7" cy="18" r="2"/>',
  hospital: '<path d="M12 7v4"/><path d="M14 21v-3a2 2 0 0 0-4 0v3"/><path d="M14 9h-4"/><path d="M18 11h2a2 2 0 0 1 2 2v6a2 2 0 0 1-2 2H4a2 2 0 0 1-2-2v-9a2 2 0 0 1 2-2h2"/><path d="M18 21V5a2 2 0 0 0-2-2H8a2 2 0 0 0-2 2v16"/>',
  droplet: '<path d="M12 22a7 7 0 0 0 7-7c0-2-1-3.9-3-5.5s-3.5-4-4-6.5c-.5 2.5-2 4.9-4 6.5S5 13 5 15a7 7 0 0 0 7 7"/>',
  zap: '<path d="M15.914 4a1.5 1.5 0 0 0-2.474-1.561l-9 9A1.5 1.5 0 0 0 5.5 14h4.002a.5.5 0 0 1 .471.666L8.086 20a1.5 1.5 0 0 0 2.475 1.56l9-9A1.5 1.5 0 0 0 18.5 10h-3.997a.5.5 0 0 1-.472-.667z"/>',
  flame: '<path d="M12 3q1 4 4 6.5t3 5.5a1 1 0 0 1-14 0 5 5 0 0 1 1-3 1 1 0 0 0 5 0c0-2-1.5-3-1.5-5q0-2 2.5-4"/>',
  sun: '<circle cx="12" cy="12" r="4"/><path d="M12 2v2"/><path d="M12 20v2"/><path d="m4.93 4.93 1.41 1.41"/><path d="m17.66 17.66 1.41 1.41"/><path d="M2 12h2"/><path d="M20 12h2"/><path d="m6.34 17.66-1.41 1.41"/><path d="m19.07 4.93-1.41 1.41"/>',
  snowflake: '<path d="m10 20-1.25-2.5L6 18"/><path d="M10 4 8.75 6.5 6 6"/><path d="m14 20 1.25-2.5L18 18"/><path d="m14 4 1.25 2.5L18 6"/><path d="m17 21-3-6h-4"/><path d="m17 3-3 6 1.5 3"/><path d="M2 12h6.5L10 9"/><path d="m20 10-1.5 2 1.5 2"/><path d="M22 12h-6.5L14 15"/><path d="m4 10 1.5 2L4 14"/><path d="m7 21 3-6-1.5-3"/><path d="m7 3 3 6h4"/>',
  check: '<path d="M20 6 9 17l-5-5"/>',
  x: '<path d="M18 6 6 18"/><path d="m6 6 12 12"/>',
  plus: '<path d="M5 12h14"/><path d="M12 5v14"/>',
  minus: '<path d="M5 12h14"/>',
  'circle-check': '<circle cx="12" cy="12" r="10"/><path d="m16 9-5.5 5.5L8 12"/>',
  'circle-x': '<circle cx="12" cy="12" r="10"/><path d="m15 9-6 6"/><path d="m9 9 6 6"/>',
  info: '<circle cx="12" cy="12" r="10"/><path d="M12 16v-4"/><path d="M12 8h.01"/>',
  'alert-triangle': '<path d="m21.73 18-8-14a2 2 0 0 0-3.48 0l-8 14A2 2 0 0 0 4 21h16a2 2 0 0 0 1.73-3"/><path d="M12 9v4"/><path d="M12 17h.01"/>',
  'circle-question-mark': '<circle cx="12" cy="12" r="10"/><path d="M9 9.5a3 2.5 0 0 1 6 0c0 2-2 2-3 3.5"/><path d="M12 17h.01"/>',
  lightbulb: '<path d="M15 14c.2-1 .7-1.7 1.5-2.5 1-.9 1.5-2.2 1.5-3.5A6 6 0 0 0 6 8c0 1 .2 2.2 1.5 3.5.7.7 1.3 1.5 1.5 2.5"/><path d="M9 18h6"/><path d="M10 22h4"/>',
  star: '<path d="M11.525 2.295a.53.53 0 0 1 .95 0l2.31 4.679a2.12 2.12 0 0 0 1.595 1.16l5.166.756a.53.53 0 0 1 .294.904l-3.736 3.638a2.12 2.12 0 0 0-.611 1.878l.882 5.14a.53.53 0 0 1-.771.56l-4.618-2.428a2.12 2.12 0 0 0-1.973 0L6.396 21.01a.53.53 0 0 1-.77-.56l.881-5.139a2.12 2.12 0 0 0-.611-1.879L2.16 9.795a.53.53 0 0 1 .294-.906l5.165-.755a2.12 2.12 0 0 0 1.597-1.16z"/>',
  flag: '<path d="M4 22V4a1 1 0 0 1 .4-.8A6 6 0 0 1 8 2c3 0 5 2 7.333 2q2 0 3.067-.8A1 1 0 0 1 20 4v10a1 1 0 0 1-.4.8A6 6 0 0 1 16 16c-3 0-5-2-8-2a6 6 0 0 0-4 1.528"/>',
  target: '<circle cx="12" cy="12" r="10"/><circle cx="12" cy="12" r="6"/><circle cx="12" cy="12" r="2"/>',
  search: '<path d="m21 21-4.34-4.34"/><circle cx="11" cy="11" r="8"/>',
  clock: '<circle cx="12" cy="12" r="10"/><path d="M12 6v6l4 2"/>',
  calendar: '<path d="M8 2v3"/><path d="M16 2v3"/><rect x="3" y="3" width="18" height="18" rx="2"/><path d="M3 9h18"/>',
  'map-pin': '<path d="M20 10c0 4.993-5.539 10.193-7.399 11.799a1 1 0 0 1-1.202 0C9.539 20.193 4 14.993 4 10a8 8 0 0 1 16 0"/><circle cx="12" cy="10" r="3"/>',
  'book-open': '<path d="M12 5v16"/><path d="M20.001 19A2 2 0 0 0 22 17V5a2 2 0 0 0-1.999-2L16 3.002A5 5 0 0 0 12 5a5 5 0 0 0-4-2H4a2 2 0 0 0-2 2v12a2 2 0 0 0 1.999 2H8a5 5 0 0 1 4 2 5 5 0 0 1 4-2z"/>',
  'graduation-cap': '<path d="M21.42 10.922a1 1 0 0 0-.019-1.838L12.83 5.18a2 2 0 0 0-1.66 0L2.6 9.08a1 1 0 0 0 0 1.832l8.57 3.908a2 2 0 0 0 1.66 0z"/><path d="M22 10v6"/><path d="M6 12.5V16a6 3 0 0 0 12 0v-3.5"/>',
  'file-text': '<path d="M6 22a2 2 0 0 1-2-2V4a2 2 0 0 1 2-2h8a2.4 2.4 0 0 1 1.704.706l3.588 3.588A2.4 2.4 0 0 1 20 8v12a2 2 0 0 1-2 2z"/><path d="M14 2v5a1 1 0 0 0 1 1h5"/><path d="M10 9H8"/><path d="M16 13H8"/><path d="M16 17H8"/>',
  quote: '<path d="M16 3a2 2 0 0 0-2 2v6a2 2 0 0 0 2 2 1 1 0 0 1 1 1v1a2 2 0 0 1-2 2 1 1 0 0 0-1 1v2a1 1 0 0 0 1 1 6 6 0 0 0 6-6V5a2 2 0 0 0-2-2z"/><path d="M5 3a2 2 0 0 0-2 2v6a2 2 0 0 0 2 2 1 1 0 0 1 1 1v1a2 2 0 0 1-2 2 1 1 0 0 0-1 1v2a1 1 0 0 0 1 1 6 6 0 0 0 6-6V5a2 2 0 0 0-2-2z"/>',
  'message-circle': '<path d="M2.992 16.342a2 2 0 0 1 .094 1.167l-1.065 3.29a1 1 0 0 0 1.236 1.168l3.413-.998a2 2 0 0 1 1.099.092 10 10 0 1 0-4.777-4.719"/>',
  'chart-line': '<path d="M3 3v16a2 2 0 0 0 2 2h16"/><path d="m19 9-5 5-4-4-3 3"/>',
  'chart-column': '<path d="M3 3v16a2 2 0 0 0 2 2h16"/><path d="M18 17V9"/><path d="M13 17V5"/><path d="M8 17v-3"/>',
  'arrow-right': '<path d="M5 12h14"/><path d="m12 5 7 7-7 7"/>',
  'arrow-down': '<path d="M12 5v14"/><path d="m19 12-7 7-7-7"/>',
  'refresh-cw': '<path d="M3 12a9 9 0 0 1 9-9 9.75 9.75 0 0 1 6.74 2.74L21 8"/><path d="M21 3v5h-5"/><path d="M21 12a9 9 0 0 1-9 9 9.75 9.75 0 0 1-6.74-2.74L3 16"/><path d="M8 16H3v5"/>',
  link: '<path d="m11 6 1.5-1.5a5 5 0 0 1 8.415 3.51A5 5 0 0 1 19.5 11.5L18 13"/><path d="m13 18-1.5 1.5a5 5 0 0 1-8.415-3.51A5 5 0 0 1 4.5 12.5L6 11"/><path d="m9 15 6-6"/>',
  camera: '<path d="M13.997 4a2 2 0 0 1 1.76 1.05l.486.9A2 2 0 0 0 18.003 7H20a2 2 0 0 1 2 2v9a2 2 0 0 1-2 2H4a2 2 0 0 1-2-2V9a2 2 0 0 1 2-2h1.997a2 2 0 0 0 1.759-1.048l.489-.904A2 2 0 0 1 10.004 4z"/><circle cx="12" cy="13" r="3"/>',
  video: '<path d="m16 13 5.223 3.482a.5.5 0 0 0 .777-.416V7.87a.5.5 0 0 0-.752-.432L16 10.5"/><rect x="2" y="6" width="14" height="12" rx="2"/>',
  play: '<path d="M5 5a2 2 0 0 1 3.008-1.728l11.997 6.998a2 2 0 0 1 .003 3.458l-12 7A2 2 0 0 1 5 19z"/>',
  globe: '<circle cx="12" cy="12" r="10"/><path d="M12 2a14.5 14.5 0 0 0 0 20 14.5 14.5 0 0 0 0-20"/><path d="M2 12h20"/>',
  lock: '<rect width="18" height="11" x="3" y="11" rx="2" ry="2"/><path d="M7 11V7a5 5 0 0 1 10 0v4"/>',
  shield: '<path d="M20 13c0 5-3.5 7.5-7.66 8.95a1 1 0 0 1-.67-.01C7.5 20.5 4 18 4 13V6a1 1 0 0 1 1-1c2 0 4.5-1.2 6.24-2.72a1.17 1.17 0 0 1 1.52 0C14.51 3.81 17 5 19 5a1 1 0 0 1 1 1z"/>',
  trophy: '<path d="M10 14.66V17a1 1 0 0 1-1 1 2 2 0 0 0-2 2v2"/><path d="M14 14.66V17a1 1 0 0 0 1 1 2 2 0 0 1 2 2v2"/><path d="M17.916 10H19.5A2.5 2.5 0 0 0 22 7.5V5a1 1 0 0 0-1-1h-3"/><path d="M4 22h16"/><path d="M6 9a6 6 0 0 0 12 0V3a1 1 0 0 0-1-1H7a1 1 0 0 0-1 1z"/><path d="M6.084 10H4.5A2.5 2.5 0 0 1 2 7.5V5a1 1 0 0 1 1-1h3"/>',
  'thumbs-up': '<path d="M15 5.88 14 10h5.83a2 2 0 0 1 1.92 2.56l-2.33 8A2 2 0 0 1 17.5 22H4a2 2 0 0 1-2-2v-8a2 2 0 0 1 2-2h2.76a2 2 0 0 0 1.79-1.11L12 2a3.13 3.13 0 0 1 3 3.88"/><path d="M7 10v12"/>',
  box: '<path d="M21 8a2 2 0 0 0-1-1.73l-7-4a2 2 0 0 0-2 0l-7 4A2 2 0 0 0 3 8v8a2 2 0 0 0 1 1.73l7 4a2 2 0 0 0 2 0l7-4A2 2 0 0 0 21 16Z"/><path d="m3.3 7 8.7 5 8.7-5"/><path d="M12 22V12"/>',
  ruler: '<path d="M21.3 15.3a2.4 2.4 0 0 1 0 3.4l-2.6 2.6a2.4 2.4 0 0 1-3.4 0L2.7 8.7a2.41 2.41 0 0 1 0-3.4l2.6-2.6a2.41 2.41 0 0 1 3.4 0Z"/><path d="m14.5 12.5 2-2"/><path d="m11.5 9.5 2-2"/><path d="m8.5 6.5 2-2"/><path d="m17.5 15.5 2-2"/>',
  landmark: '<path d="M10 18v-7"/><path d="M11.119 2.205a2 2 0 0 1 1.762 0l7.84 3.846A.5.5 0 0 1 20.5 7h-17a.5.5 0 0 1-.22-.949z"/><path d="M14 18v-7"/><path d="M18 18v-7"/><path d="M3 22h18"/><path d="M6 18v-7"/>',
  leaf: '<path d="M11 20a10 10 0 0 0 10-10 25.9 25.9 0 0 0-1.04-7.281 1 1 0 0 0-1.755-.325C15.833 5.5 13 5.5 9.8 6.1A7 7 0 0 0 11 20"/><path d="M2 21a5 5 0 0 1 2.911-4.544C7.613 15.212 8.351 15.24 11 13"/>',
  bug: '<path d="M12 20v-9"/><path d="M14 7a4 4 0 0 1 4 4v3a6 6 0 0 1-12 0v-3a4 4 0 0 1 4-4z"/><path d="M14.12 3.88 16 2"/><path d="M21 21a4 4 0 0 0-3.81-4"/><path d="M21 5a4 4 0 0 1-3.55 3.97"/><path d="M22 13h-4"/><path d="M3 21a4 4 0 0 1 3.81-4"/><path d="M3 5a4 4 0 0 0 3.55 3.97"/><path d="M6 13H2"/><path d="m8 2 1.88 1.88"/><path d="M9 7.13V6a3 3 0 1 1 6 0v1.13"/>',
  atom: '<circle cx="12" cy="12" r="1"/><path d="M20.2 20.2c2.04-2.03.02-7.36-4.5-11.9-4.54-4.52-9.87-6.54-11.9-4.5-2.04 2.03-.02 7.36 4.5 11.9 4.54 4.52 9.87 6.54 11.9 4.5"/><path d="M15.7 15.7c4.52-4.54 6.54-9.87 4.5-11.9-2.03-2.04-7.36-.02-11.9 4.5-4.52 4.54-6.54 9.87-4.5 11.9 2.03 2.04 7.36.02 11.9-4.5"/>',
  skull: '<path d="m12.5 17-.5-1-.5 1z"/><path d="M15 22a1 1 0 0 0 1-1v-1a2 2 0 0 0 1.56-3.25 8 8 0 1 0-11.12 0A2 2 0 0 0 8 20v1a1 1 0 0 0 1 1z"/><circle cx="15" cy="12" r="1"/><circle cx="9" cy="12" r="1"/>',
  layers: '<path d="M12.83 2.18a2 2 0 0 0-1.66 0L2.6 6.08a1 1 0 0 0 0 1.83l8.58 3.91a2 2 0 0 0 1.66 0l8.58-3.9a1 1 0 0 0 0-1.83z"/><path d="M2 12a1 1 0 0 0 .58.91l8.6 3.91a2 2 0 0 0 1.65 0l8.58-3.9A1 1 0 0 0 22 12"/><path d="M2 17a1 1 0 0 0 .58.91l8.6 3.91a2 2 0 0 0 1.65 0l8.58-3.9A1 1 0 0 0 22 17"/>',
  'rotate-3d': '<path d="m15.194 13.707 3.814 1.86-1.86 3.814"/><path d="M16.472 7.528A5 10 0 1 0 13 21.798"/><path d="M21.798 11A10 5 0 1 0 19 15.57"/>',
  tooth: '<path d="M12 5.5c-1.6-1.6-3.3-2.5-5-2.3C4.3 3.5 3 5.8 3.2 8.6c.2 2.4 1.3 3.7 1.9 5.7.5 1.8.6 6.7 2.7 6.7 2.3 0 1.5-5.8 4.2-5.8s1.9 5.8 4.2 5.8c2.1 0 2.2-4.9 2.7-6.7.6-2 1.7-3.3 1.9-5.7.2-2.8-1.1-5.1-3.8-5.4-1.7-.2-3.4.7-5 2.3z"/>',
};
// In the order of ICON.
const ICON_LABELS = 'Heart|Heart pulse|Activity|Brain|Bone|Broken bone|Bandage|Ear|Eye|Hand|Footprints|Baby|User|Users|Stethoscope|Syringe|Pill|Microscope|Test tube|Flask|DNA|Thermometer|Scan|Scissors|Ambulance|Hospital|Droplet|Lightning|Flame|Sun|Snowflake|Check|Cross|Plus|Minus|Check in a circle|Cross in a circle|Information|Warning|Question|Lightbulb|Star|Flag|Aim|Search|Clock|Calendar|Place|Book|Graduation cap|Document|Quote|Speech bubble|Line chart|Bar chart|Arrow right|Arrow down|Refresh|Link|Camera|Video|Play|Globe|Lock|Shield|Trophy|Thumbs up|3D box|Ruler|Institution|Leaf|Bug|Atom|Skull|Layers|Turn in 3D|Tooth'.split('|');
export const iconNames = Object.keys(ICON).map((key, n) => [key, ICON_LABELS[n]]);
export function drawIcon(name) {
  const svg = node('svg', { viewBox: '0 0 24 24', 'aria-hidden': 'true', class: 'p-glyph' });
  svg.innerHTML = ICON[name] || '';
  return svg;
}

// A line that bends to one side: `shape` is the slide's width by its height.
export const curveOf = ({ x, y, x2, y2, bend }, shape) => {
  const [ax, bx] = [x * shape, x2 * shape];
  const [dx, dy] = [bx - ax, y2 - y];
  return `M${ax} ${y}Q${(ax + bx) / 2 + dy * 0.35 * bend} ${(y + y2) / 2 - dx * 0.35 * bend} ${bx} ${y2}`;
};

// ---- charts --------------------------------------------------------------
// rows: a first line of series names, then a label and its numbers on each line.

const SERIES = ['var(--s-accent, #ff682c)', 'var(--s-series, #2f6fed)', '#1f9254', '#b98a1c', '#7c4ddb', '#d32f4f', '#5b8c9e', '#8a8a8a'];
const numberOf = (text) => {
  const value = parseFloat(String(text).replace(/\s|%/g, '').replace(',', '.'));
  return Number.isFinite(value) ? value : null;
};
const nice = (top) => {
  const power = 10 ** Math.floor(Math.log10(top || 1));
  return [1, 2, 2.5, 5, 10].map((n) => n * power).find((n) => n >= top - 1e-9);
};

export const seriesOf = (item) => SERIES.map((own, n) => item.colors?.[n] || own);
export function drawChart(item, shape) {
  const series = seriesOf(item);
  const wide = Math.max(20, ((item.w * shape) / item.h) * 100);
  const size = (item.size / item.h) * 100;
  const svg = node('svg', { viewBox: `0 0 ${wide} 100`, class: 'p-chart', role: 'img' });
  const [head = [], ...lines] = item.rows;
  const names = head.slice(1);
  const data = lines.map(([label, ...cells]) => ({ label: label || '', values: names.map((_, n) => numberOf(cells[n] ?? '')) }))
    .filter((row) => row.label || row.values.some((value) => value !== null));
  const words = (x, y, text, anchor = 'middle', soft = false) => {
    const el = node('text', { x, y, 'text-anchor': anchor, 'font-size': size, class: soft ? 'is-soft' : '' });
    el.textContent = text;
    svg.append(el);
    return el;
  };
  const show = (value) => value.toLocaleString(document.documentElement.lang || undefined, { maximumFractionDigits: 2 });
  svg.setAttribute('aria-label', data.map((row) => `${row.label}: ${row.values.filter((v) => v !== null).join(', ')}`).join('; '));
  if (!data.length || !names.length) return svg;
  const legend = (entries, x, y, down) => {
    let at = x;
    entries.forEach(([text, colour], n) => {
      const top = down ? y + n * size * 1.5 : y;
      svg.append(node('rect', { x: at, y: top - size * 0.72, width: size * 0.72, height: size * 0.72, rx: size * 0.14, style: `fill:${colour}` }));
      words(at + size * 1.05, top, text, 'start');
      if (!down) at += size * (1.9 + text.length * 0.54);
    });
  };

  if (item.kind === 'pie' || item.kind === 'ring') {
    const parts = data.map((row) => Math.max(0, row.values[0] || 0));
    const total = parts.reduce((sum, value) => sum + value, 0) || 1;
    const r = Math.min(48, wide * 0.27);
    const cx = r + 2;
    let from = -Math.PI / 2;
    parts.forEach((value, n) => {
      const to = from + (value / total) * Math.PI * 2;
      const colour = series[n % SERIES.length];
      const at = (angle, by = r) => `${cx + Math.cos(angle) * by} ${50 + Math.sin(angle) * by}`;
      if (value === total) svg.append(node('circle', { cx, cy: 50, r, style: `fill:${colour}` }));
      else if (value) svg.append(node('path', { d: `M${cx} 50L${at(from)}A${r} ${r} 0 ${to - from > Math.PI ? 1 : 0} 1 ${at(to)}Z`, style: `fill:${colour}`, class: 'p-slice' }));
      from = to;
    });
    if (item.kind === 'ring') svg.append(node('circle', { cx, cy: 50, r: r * 0.58, class: 'p-hole' }));
    legend(data.map((row, n) => [`${row.label}  ${show(parts[n])}${item.rows.flat().some((cell) => String(cell).includes('%')) ? '%' : ''}`, series[n % SERIES.length]]), cx + r + size * 1.4, 50 - ((data.length - 1) * size * 1.5) / 2 + size * 0.35, true);
    return svg;
  }

  const all = data.flatMap((row) => row.values).filter((value) => value !== null);
  const span = Math.max(0, ...all) - Math.min(0, ...all) || 1;
  const tick = nice(span / 5);
  const top = Math.ceil(Math.max(0, ...all) / tick - 1e-9) * tick || (Math.min(0, ...all) < 0 ? 0 : tick);
  const low = Math.floor(Math.min(0, ...all) / tick + 1e-9) * tick;
  const several = names.length > 1;
  const area = { x: size * Math.max(...[top, low].map((value) => show(value).length)) * 0.62 + size * 0.6, y: several ? size * 2.2 : size * 1.2, bottom: 100 - size * 1.9 };
  const place = (value) => area.bottom - ((value - low) / (top - low)) * (area.bottom - area.y);
  if (several) legend(names.map((name, n) => [name || String(n + 1), series[n % SERIES.length]]), area.x, size * 0.95, false);
  for (let n = 0; n <= Math.round((top - low) / tick); n += 1) {
    const value = Math.round((low + tick * n) * 1e6) / 1e6;
    svg.append(node('line', { x1: area.x, x2: wide, y1: place(value), y2: place(value), class: Math.abs(value) < 1e-9 ? 'p-axis' : 'p-rule' }));
    words(area.x - size * 0.4, place(value) + size * 0.34, show(value), 'end', true);
  }
  const step = (wide - area.x) / data.length;
  const every = Math.ceil((Math.max(...data.map((row) => row.label.length)) * size * 0.55) / step) || 1;
  data.forEach((row, n) => { if (every < 3 && data.length < 9 ? true : n % every === 0) words(area.x + step * (n + 0.5), 100 - size * 0.5, row.label, 'middle', true); });
  if (item.kind === 'line') {
    names.forEach((_, s) => {
      const colour = series[s % SERIES.length];
      const spots = data.map((row, n) => (row.values[s] === null ? null : [area.x + step * (n + 0.5), place(row.values[s])])).filter(Boolean);
      svg.append(node('polyline', { points: spots.map((spot) => spot.join(',')).join(' '), style: `stroke:${colour}`, class: 'p-trend', 'stroke-width': Math.max(0.6, size * 0.14) }));
      spots.forEach(([cx, cy]) => svg.append(node('circle', { cx, cy, r: Math.max(0.9, size * 0.2), style: `fill:${colour}` })));
    });
    return svg;
  }
  const bar = Math.min((step * 0.72) / names.length, 26);
  data.forEach((row, n) => row.values.forEach((value, s) => {
    if (value === null) return;
    const x = area.x + step * (n + 0.5) + (s - names.length / 2) * bar;
    const y = Math.min(place(value), place(0));
    svg.append(node('rect', { x: x + bar * 0.04, y, width: bar * 0.92, height: Math.max(0.2, Math.abs(place(value) - place(0))), rx: Math.min(1, bar * 0.08), style: `fill:${series[s % SERIES.length]}` }));
    if (show(value).length * size * 0.52 < bar * 1.05) words(x + bar / 2, value < 0 ? y + Math.abs(place(value) - place(0)) + size : y - size * 0.3, show(value));
  }));
  return svg;
}

// ---- from one slide to the next --------------------------------------------

const EASE = 'cubic-bezier(.4,0,.2,1)';
const run = (el, frames, more = {}) => el.animate(frames, { duration: 520, easing: EASE, fill: 'both', ...more });

// `old` stands under `el` until it is done. Returns what `el` does last.
export function passSlide(kind, el, old, direction, width) {
  const leaves = (...args) => { const leave = run(old, ...args); leave.onfinish = () => old.remove(); return leave; };
  const stays = (enter) => { enter.finished.then(() => old.remove()).catch(() => old.remove()); return enter; };
  const side = direction * width;
  if (kind === 'push') {
    leaves([{ transform: 'none' }, { transform: `translateX(${-side}px)` }]);
    return run(el, [{ transform: `translateX(${side}px)` }, { transform: 'none' }]);
  }
  if (kind === 'cover') return stays(run(el, [{ transform: `translateX(${side}px)` }, { transform: 'none' }], { duration: 600 }));
  if (kind === 'wipe') {
    const hidden = direction > 0 ? 'inset(0 100% 0 0)' : 'inset(0 0 0 100%)';
    return stays(run(el, [{ clipPath: hidden }, { clipPath: 'inset(0 0 0 0)' }], { duration: 700 }));
  }
  if (kind === 'circle') return stays(run(el, [{ clipPath: 'circle(0% at 50% 50%)' }, { clipPath: 'circle(75% at 50% 50%)' }], { duration: 750 }));
  if (kind === 'zoom') {
    const [near, far] = direction > 0 ? [0.82, 1.18] : [1.18, 0.82];
    leaves([{ transform: 'none', opacity: 1 }, { transform: `scale(${far})`, opacity: 0 }]);
    return run(el, [{ transform: `scale(${near})`, opacity: 0 }, { transform: 'none', opacity: 1 }]);
  }
  if (kind === 'flip') {
    const turn = (degrees) => `perspective(${width * 1.6}px) rotateY(${degrees * direction}deg)`;
    leaves([{ transform: turn(0), offset: 0 }, { transform: turn(-90), offset: 0.5 }, { transform: turn(-90), offset: 1 }], { duration: 800, easing: 'linear' });
    return run(el, [{ transform: turn(90), offset: 0 }, { transform: turn(90), offset: 0.5 }, { transform: turn(0), offset: 1 }], { duration: 800, easing: 'linear' });
  }
  if (kind === 'morph') return morph(el, old);
  leaves([{ opacity: 1 }, { opacity: 1, offset: 0.4 }, { opacity: 0 }], { duration: 420 });
  return run(el, [{ opacity: 0 }, { opacity: 1 }], { duration: 420 });
}

// What both slides show glides from its old place to its new one; the rest of
// the new slide comes in, and the old one goes, meanwhile.
const LEAVES = '.p-item, .p-text h2, .p-text > p, .p-text li, .p-media:not(.p-item), .p-qr, .p-logo, .p-bg, :scope > canvas';
function morph(el, old) {
  const list = (root) => [...root.querySelectorAll(LEAVES)].filter((one) => !one.classList.contains('is-waiting'));
  const kindOf = (one) => (one.matches('h2') ? 'title' : one.matches('.p-bg, canvas') ? 'ground' : one.dataset.kind || (one.matches('.p-media') ? 'media' : one.matches('.p-logo') ? 'logo' : 'words'));
  const signOf = (one) => `${kindOf(one)}|${one.dataset.sign || one.textContent.trim()}`;
  const before = list(old);
  const now = list(el);
  const taken = new Set();
  const twins = new Map();
  for (const same of [(a, b) => signOf(a) === signOf(b), (a, b) => ['rect', 'ellipse', 'shape', 'icon', 'title', 'media'].includes(kindOf(a)) && kindOf(a) === kindOf(b)]) {
    for (const one of now) {
      if (twins.has(one)) continue;
      const twin = before.find((other) => !taken.has(other) && same(one, other));
      if (twin) { taken.add(twin); twins.set(one, twin); }
    }
  }
  const time = { duration: 850 };
  const still = '.p-bg, canvas, svg'; // these fade instead of gliding
  el.classList.add('is-morphing');
  const places = new Map([...twins].map(([one, twin]) => [one, [twin.getBoundingClientRect(), one.getBoundingClientRect()]]));
  now.forEach((one) => {
    const [from, to] = places.get(one) || [];
    if (!from?.width || !to.width || one.matches(still)) {
      if (!twins.has(one) || !one.matches(still) || signOf(one) !== signOf(twins.get(one))) run(one, [{ opacity: 0 }, {}], { ...time, fill: 'backwards' });
      else twins.get(one).style.visibility = 'hidden';
      return;
    }
    twins.get(one).style.visibility = 'hidden';
    const text = ['title', 'words', 'text'].includes(kindOf(one));
    const [sx, sy] = text ? [from.height / to.height, from.height / to.height] : [from.width / to.width, from.height / to.height];
    const dx = from.left - to.left;
    const dy = from.top - to.top;
    if (one.style.rotate) { // turned: about its middle
      run(one, [{ translate: `${dx + (from.width - to.width) / 2}px ${dy + (from.height - to.height) / 2}px`, rotate: twins.get(one).style.rotate || '0deg', scale: `${sx} ${sy}` }, {}], { ...time, fill: 'backwards' });
      return;
    }
    run(one, [{ transformOrigin: '0 0', transform: `translate(${dx}px, ${dy}px) scale(${sx}, ${sy})` }, { transformOrigin: '0 0', transform: 'none' }], { ...time, fill: 'backwards' });
  });
  const enter = run(el, [{ backgroundColor: 'transparent', boxShadow: 'none' }, {}], time);
  const done = () => { old.remove(); el.classList.remove('is-morphing'); };
  enter.finished.then(done).catch(done);
  return enter;
}
