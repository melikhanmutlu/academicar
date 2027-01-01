// Ready designs for slides made in presenter mode: colours, a pair of fonts,
// how the opening slide is set, and artwork drawn here (no picture files), so
// a design stays sharp on any screen and works without internet.
// presentation.py whitelists the names (DESIGNS).

// ---- drawing -------------------------------------------------------------
const TAU = Math.PI * 2;
const f = (value) => Math.round(value * 10) / 10;
const range = (count) => Array.from({ length: count }, (_, n) => n);
// The same numbers every time: a slide looks alike on every computer.
function random(seed) {
  let a = seed;
  return () => {
    a = (a + 0x6d2b79f5) | 0;
    let t = Math.imul(a ^ (a >>> 15), 1 | a);
    t = (t + Math.imul(t ^ (t >>> 7), 61 | t)) ^ t;
    return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
  };
}
const along = (points, closed = false) => `M${points.map(([x, y]) => `${f(x)} ${f(y)}`).join('L')}${closed ? 'Z' : ''}`;
// A soft curve through the points.
function smooth(points, closed = false) {
  const at = (n) => (closed ? points[(n + points.length) % points.length] : points[Math.max(0, Math.min(points.length - 1, n))]);
  let d = `M${f(points[0][0])} ${f(points[0][1])}`;
  for (let n = 0; n < points.length - (closed ? 0 : 1); n += 1) {
    const [a, b, c, e] = [at(n - 1), at(n), at(n + 1), at(n + 2)];
    d += `C${f(b[0] + (c[0] - a[0]) / 6)} ${f(b[1] + (c[1] - a[1]) / 6)} ${f(c[0] - (e[0] - b[0]) / 6)} ${f(c[1] - (e[1] - b[1]) / 6)} ${f(c[0])} ${f(c[1])}`;
  }
  return d + (closed ? 'Z' : '');
}
const stroke = (d, width = 1, more = '') => `<path d="${d}" fill="none" stroke="currentColor" stroke-width="${width}" stroke-linecap="round" stroke-linejoin="round" ${more}/>`;
const area = (d, more = '') => `<path d="${d}" fill="currentColor" ${more}/>`;
const ring = (x, y, r) => `M${f(x - r)} ${f(y)}a${f(r)} ${f(r)} 0 1 0 ${f(2 * r)} 0a${f(r)} ${f(r)} 0 1 0 ${f(-2 * r)} 0Z`;
// A drawing in a box of the slide. `style`: where; `size`: its own units; `fit`: what stays when the slide has another shape.
const art = (style, [w, h], inner, { fit = 'xMaxYMid slice', wide = false } = {}) => `<svg class="${wide ? 'is-wide' : ''}" style="${style}" viewBox="0 0 ${w} ${h}" preserveAspectRatio="${fit}">${inner}</svg>`;
const fill = (style, wide = false) => `<i class="${wide ? 'is-wide' : ''}" style="${style}"></i>`;
const FULL = 'inset:0;width:100%;height:100%;';
// The left edge of a drawing fades into the slide.
const FADE = 'mask-image:linear-gradient(90deg, transparent, #000 45%);-webkit-mask-image:linear-gradient(90deg, transparent, #000 45%);';
const RIGHT = (width) => `right:0;top:0;width:${width}cqw;height:100%;`;

// Closed outline with a hand-drawn unevenness.
const blob = (x, y, rx, ry, uneven, turn, count = 26) => smooth(range(count).map((n) => {
  const a = (n / count) * TAU;
  const r = 1 + uneven * (Math.sin(a * 2 + turn) * 0.6 + Math.sin(a * 3 - turn * 1.7) * 0.4 + Math.sin(a * 5 + turn * 2.3) * 0.18);
  return [x + Math.cos(a) * rx * r, y + Math.sin(a) * ry * r];
}), true);

// Slices of a scan, one above the other.
const slices = () => range(17).map((n) => {
  const t = n / 16;
  const wide = 150 * (0.42 + 0.58 * Math.sin(Math.PI * (0.16 + t * 0.72)));
  const y = 70 + n * 23;
  return `<g opacity="${f(0.35 + t * 0.6)}">${area(blob(200, y, wide, wide * 0.34, 0.1, 0.5 + t * 2.4), 'fill-opacity=".07"')}${stroke(blob(200, y, wide, wide * 0.34, 0.1, 0.5 + t * 2.4), 1.2)}${stroke(blob(200 + Math.sin(t * 5) * 16, y, wide * 0.36, wide * 0.13, 0.16, t * 3), 1)}</g>`;
}).join('');

// One axial slice, seen from below.
const axial = () => {
  const ribs = range(18).map((n) => {
    const a = (n / 18) * TAU + 0.17;
    return Math.abs(Math.sin(a)) > 0.95 ? '' : `<ellipse cx="${f(250 + Math.cos(a) * 192)}" cy="${f(200 + Math.sin(a) * 138)}" rx="17" ry="6.5" transform="rotate(${f((a * 180) / Math.PI + 78)} ${f(250 + Math.cos(a) * 192)} ${f(200 + Math.sin(a) * 138)})" fill="currentColor" fill-opacity=".5"/>`;
  }).join('');
  return `${area(blob(250, 200, 226, 168, 0.03, 1), 'fill-opacity=".1"')}${stroke(blob(250, 200, 226, 168, 0.03, 1), 1.5)}${stroke(blob(250, 200, 208, 152, 0.03, 1), 0.7)}${ribs}`
    + `${area(blob(158, 190, 72, 100, 0.09, 2.2), 'fill-opacity=".09"')}${stroke(blob(158, 190, 72, 100, 0.09, 2.2), 1)}${area(blob(344, 192, 66, 98, 0.1, 0.4), 'fill-opacity=".09"')}${stroke(blob(344, 192, 66, 98, 0.1, 0.4), 1)}`
    + `${area(blob(262, 158, 48, 52, 0.08, 1.4), 'fill-opacity=".3"')}${area(blob(250, 284, 27, 21, 0.05, 1), 'fill-opacity=".75"')}${area('M243 300L250 338L257 300Z', 'fill-opacity=".75"')}${stroke('M226 292L196 304M274 292L304 304', 5, 'stroke-opacity=".7"')}${area(ring(224, 250, 13), 'fill-opacity=".45"')}`;
};

// The bellies of a muscle, as an engraver would draw them.
const muscle = () => {
  const belly = (x0, y0, x1, y1, wide, lines, lean) => range(lines).map((n) => {
    const side = (n / (lines - 1)) * 2 - 1;
    return stroke(smooth(range(15).map((k) => {
      const t = k / 14;
      const out = Math.sin(Math.PI * t ** (0.86 + lean * 0.2)) ** 1.35;
      return [x0 + (x1 - x0) * t + side * (wide * out + 5) + Math.sin(t * 9 + n) * 0.7 * out, y0 + (y1 - y0) * t];
    })), f(0.55 + 0.75 * Math.abs(side) ** 3));
  }).join('');
  return belly(150, -20, 210, 470, 74, 27, 0.5) + belly(292, -20, 226, 470, 60, 23, -0.4) + stroke('M196 470L204 560M206 470L212 560M216 470L217 560M226 470L224 560M234 470L230 560', 1.1);
};

// A closed wound: one line and its stitches.
const suture = () => {
  const y = (x) => 90 + Math.sin(x / 150) * 26;
  return stroke(smooth(range(26).map((n) => [n * 40, y(n * 40)])), 2) + range(29).map((n) => {
    const x = 20 + n * 34;
    const lean = Math.cos(x / 150) * 0.17;
    return stroke(`M${f(x - lean * 24)} ${f(y(x) - 24)}L${f(x + lean * 24)} ${f(y(x) + 24)}`, 2.6) + area(ring(x - lean * 24, y(x) - 24, 3.4)) + area(ring(x + lean * 24, y(x) + 24, 3.4));
  }).join('');
};

// A heart's trace, beat after beat.
const beat = [[0, 0], [22, 0], [29, -9], [37, 0], [48, 0], [52, 8], [60, -92], [68, 34], [74, 0], [92, 0], [106, -20], [121, 0], [160, 0]];
const heartbeat = (beats, y) => along(range(beats).flatMap((n) => beat.map(([x, dy]) => [n * 160 + x, y + dy])));

// Nerve cells and their branches.
const neurons = () => {
  const next = random(11);
  const lines = [[], [], [], []];
  const grow = (x, y, a, length, depth) => {
    if (depth > 3) return;
    const points = [[x, y]];
    let [px, py, pa] = [x, y, a];
    for (let n = 0; n < 4; n += 1) { pa += (next() - 0.5) * 0.6; px += (Math.cos(pa) * length) / 4; py += (Math.sin(pa) * length) / 4; points.push([px, py]); }
    lines[depth].push(smooth(points));
    for (let n = 0; n < 2; n += 1) grow(px, py, pa + (n ? 0.5 : -0.5) + (next() - 0.5) * 0.5, length * (0.62 + next() * 0.2), depth + 1);
  };
  const cells = [[250, 190, 17], [420, 420, 12], [96, 440, 9], [452, 88, 8]];
  cells.forEach(([x, y, r]) => range(r > 12 ? 7 : 5).forEach((n) => grow(x, y, (n / (r > 12 ? 7 : 5)) * TAU + next(), r * 7, 0)));
  return lines.map((group, n) => stroke(group.join(''), [3, 1.8, 1.1, 0.7][n], `stroke-opacity="${[0.9, 0.75, 0.6, 0.5][n]}"`)).join('')
    + cells.map(([x, y, r]) => `<path d="${blob(x, y, r, r, 0.16, r)}" fill="var(--s-second)"/>`).join('');
};

// A flange on a drawing sheet: bolt holes, centre lines, sizes.
const flange = () => {
  const dash = 'stroke-dasharray="18 5 4 5"';
  return [150, 142, 96, 62, 54].map((r, n) => stroke(ring(260, 230, r), n === 1 || n === 4 ? 0.8 : 1.8)).join('')
    + range(8).map((n) => { const a = (n / 8) * TAU + TAU / 16; return stroke(ring(260 + Math.cos(a) * 119, 230 + Math.sin(a) * 119, 12), 1.5) + stroke(`M${f(260 + Math.cos(a) * 100)} ${f(230 + Math.sin(a) * 100)}L${f(260 + Math.cos(a) * 138)} ${f(230 + Math.sin(a) * 138)}`, 0.6); }).join('')
    + stroke('M78 230H442M260 48V412', 0.8, dash) + stroke(ring(260, 230, 119), 0.8, dash)
    + stroke('M110 240V462M410 240V462M110 450H410', 0.8) + area('M110 450l13-4v8zM410 450l-13-4v8z') + stroke('M366 124L424 66H480', 0.8) + area('M366 124l6-12 6 6z')
    + '<text x="260" y="443" text-anchor="middle" font-size="16" fill="currentColor">Ø 300</text><text x="430" y="59" font-size="16" fill="currentColor">8 × Ø 24</text>';
};
const squares = (step, w, h) => range(Math.floor(w / step) + 1).map((n) => `M${n * step} 0V${h}`).join('') + range(Math.floor(h / step) + 1).map((n) => `M0 ${n * step}H${w}`).join('');

// Two wheels in mesh.
const gear = (x, y, r, teeth, turn = 0) => along(range(teeth).flatMap((n) => [[-0.27, 0.9], [-0.15, 1.08], [0.15, 1.08], [0.27, 0.9]].map(([at, out]) => {
  const a = ((n + at) / teeth) * TAU + turn;
  return [x + Math.cos(a) * r * out, y + Math.sin(a) * r * out];
})), true);
const wheels = () => {
  const holes = (x, y, r, n, size) => range(n).map((k) => ring(x + Math.cos((k / n) * TAU) * r, y + Math.sin((k / n) * TAU) * r, size)).join('');
  return `${area(`${gear(395, 207, 205, 32)}${ring(395, 207, 52)}${holes(395, 207, 116, 6, 34)}`, 'fill-rule="evenodd"')}<path d="${gear(150, 430, 126, 20, 0.12)}${ring(150, 430, 30)}${holes(150, 430, 72, 5, 20)}" fill="var(--s-accent)" fill-rule="evenodd"/>`
    + `<path d="M395 -40V480M150 207H660M150 280V600" stroke="var(--s-bg)" stroke-width="1.2" stroke-dasharray="20 5 4 5" fill="none"/>`;
};

// A plate with a hole, pulled at both ends: the mesh coloured by the stress
// around the hole (Kirsch's solution).
const HEAT = ['#2b4fb3', '#2f86c9', '#35b5a6', '#7cc65a', '#e3cf3f', '#ee9434', '#dc4431'];
const mesh = () => {
  const rows = 11;
  const parts = 40;
  const [cx, cy, hole] = [250, 225, 62];
  const at = (k, n) => {
    const a = (n / parts) * TAU;
    const edge = Math.min(270 / Math.max(1e-6, Math.abs(Math.cos(a))), 245 / Math.max(1e-6, Math.abs(Math.sin(a))));
    const r = hole + (edge - hole) * (k / rows) ** 1.7;
    return [cx + Math.cos(a) * r, cy + Math.sin(a) * r];
  };
  const groups = HEAT.map(() => '');
  range(rows).forEach((k) => range(parts).forEach((n) => {
    const [a, b, c, d] = [at(k, n), at(k + 1, n), at(k + 1, n + 1), at(k, n + 1)];
    for (const tri of (n + k) % 2 ? [[a, b, c], [a, c, d]] : [[a, b, d], [b, c, d]]) {
      const [x, y] = [0, 1].map((i) => (tri[0][i] + tri[1][i] + tri[2][i]) / 3);
      const q = (hole / Math.max(hole, Math.hypot(x - cx, y - cy))) ** 2;
      const turn = 2 * Math.atan2(y - cy, x - cx);
      const hoop = 0.5 * (1 + q) - 0.5 * (1 + 3 * q * q) * Math.cos(turn);
      const radial = 0.5 * (1 - q) + 0.5 * (1 - 4 * q + 3 * q * q) * Math.cos(turn);
      const stress = Math.sqrt(hoop * hoop - hoop * radial + radial * radial);
      groups[Math.max(0, Math.min(6, Math.floor(stress * 2.55)))] += along(tri, true);
    }
  }));
  return groups.map((d, n) => (d ? `<path d="${d}" fill="${HEAT[n]}" stroke="#fff" stroke-width=".7"/>` : '')).join('');
};

// Copper lines between two parts of a board.
const traces = () => {
  const next = random(5);
  let lines = '';
  let ends = '';
  range(15).forEach((n) => {
    const y = 30 + n * 15;
    const bend = 150 + n * 11 + (n % 3) * 6;
    const drop = 120 + (n > 7 ? 60 : 0);
    const stop = 380 + Math.floor(next() * 7) * 20;
    lines += `M-10 ${y}H${bend}L${bend + drop} ${y + drop}H${stop}`;
    ends += ring(Math.max(stop, bend + drop) + 6, y + drop, 6);
  });
  range(9).forEach((n) => {
    const x = 330 + n * 17;
    lines += `M${x} -10V${50 + n * 9}L${x + 60} ${110 + n * 9}V${150 + (n % 4) * 14}`;
    ends += ring(x + 60, 156 + (n % 4) * 14, 6);
  });
  const chip = `${range(10).map((n) => `M${196 + n * 14} 398v-16M${196 + n * 14} 492v16`).join('')}`;
  return stroke(lines, 2.4) + stroke(ends, 2.6) + stroke(chip, 5) + `<rect x="184" y="398" width="150" height="94" rx="6" fill="currentColor"/><circle cx="198" cy="412" r="4" fill="var(--s-bg)"/>`;
};

// The grains of a polished metal: each keeps the points nearest its own.
const grains = () => {
  const next = random(23);
  const [w, h] = [480, 480];
  const seeds = range(64).map((n) => [((n % 8) + 0.5 + (next() - 0.5) * 0.95) * 60, (Math.floor(n / 8) + 0.5 + (next() - 0.5) * 0.95) * 60]);
  return seeds.map(([x, y]) => {
    let cell = [[0, 0], [w, 0], [w, h], [0, h]];
    for (const [ox, oy] of seeds) {
      if (ox === x && oy === y) continue;
      const [mx, my, dx, dy] = [(x + ox) / 2, (y + oy) / 2, ox - x, oy - y];
      const side = ([px, py]) => (px - mx) * dx + (py - my) * dy;
      cell = cell.flatMap((a, n) => {
        const b = cell[(n + 1) % cell.length];
        const [sa, sb] = [side(a), side(b)];
        const cut = [a[0] + ((b[0] - a[0]) * sa) / (sa - sb), a[1] + ((b[1] - a[1]) * sa) / (sa - sb)];
        return sa <= 0 ? (sb <= 0 ? [a] : [a, cut]) : sb <= 0 ? [cut] : [];
      });
      if (!cell.length) break;
    }
    const shade = next();
    const colour = shade > 0.93 ? 'var(--s-accent)' : 'currentColor';
    return `<path d="${along(cell, true)}" fill="${colour}" fill-opacity="${shade > 0.93 ? 1 : f(0.1 + shade * 0.75)}" stroke="var(--s-bg)" stroke-width="2.6"/>`;
  }).join('');
};

// A double helix.
const helix = () => {
  const x = (y, turn) => 130 + Math.sin(y / 62 + turn) * 78;
  const strand = (turn) => smooth(range(38).map((n) => [x(n * 16 - 20, turn), n * 16 - 20]));
  return range(36).map((n) => {
    const y = n * 15.6 - 8;
    const [a, b] = [x(y, 0), x(y, 2.5)];
    if (Math.abs(a - b) < 14) return '';
    return `<path d="M${f(a)} ${f(y)}H${f((a + b) / 2)}" stroke="var(--s-second)" stroke-width="5"/><path d="M${f((a + b) / 2)} ${f(y)}H${f(b)}" stroke="currentColor" stroke-width="5" stroke-opacity=".35"/>`;
  }).join('') + stroke(strand(0), 11) + `<path d="${strand(2.5)}" fill="none" stroke="var(--s-second)" stroke-width="11" stroke-linecap="round"/>`;
};

// Rings of a large molecule.
const molecule = () => {
  const [r, next] = [46, random(8)];
  const kept = [[0, 1], [0, 2], [1, 1], [1, 2], [1, 3], [2, 0], [2, 1], [2, 3], [3, 1], [3, 2], [3, 3], [4, 0], [4, 1], [4, 2], [5, 2], [5, 3]];
  const atoms = new Map();
  const bonds = new Set();
  let twice = '';
  kept.forEach(([col, row]) => {
    const [cx, cy] = [70 + col * r * 1.5, 70 + (row + (col % 2) / 2) * r * Math.sqrt(3)];
    const corner = range(6).map((n) => [cx + Math.cos((n / 6) * TAU) * r, cy + Math.sin((n / 6) * TAU) * r]);
    corner.forEach((a, n) => {
      const b = corner[(n + 1) % 6];
      atoms.set(a.map((v) => Math.round(v)).join(), a);
      bonds.add([a, b].map((p) => p.map((v) => Math.round(v)).join(' ')).sort().join('L'));
      if (n % 2 === (col + row) % 2) twice += along([a, b].map(([x, y]) => [cx + (x - cx) * 0.82, cy + (y - cy) * 0.82]));
    });
  });
  return stroke([...bonds].map((bond) => `M${bond}`).join(''), 2.4) + stroke(twice, 1.6) + [...atoms.values()].map(([x, y]) => {
    const pick = next();
    return pick > 0.86 ? `<circle cx="${f(x)}" cy="${f(y)}" r="11" fill="var(--s-second)"/>` : pick > 0.45 ? area(ring(x, y, 5.5)) : '';
  }).join('');
};

// Many measurements, one behind the other.
const ridges = () => {
  const next = random(31);
  return range(26).map((n) => {
    const y = 90 + n * 16;
    const peaks = range(4).map(() => [170 + next() * 220, 14 + next() * 26, 14 + next() * 66]);
    const points = range(91).map((k) => {
      const x = k * 6;
      const lift = peaks.reduce((sum, [at, wide, tall]) => sum + tall * Math.exp(-(((x - at) / wide) ** 2)), 0);
      return [x, y - lift * Math.exp(-(((x - 280) / 150) ** 2)) - next() * 1.6];
    });
    return `<path d="${along(points)}L540 ${y + 30}L0 ${y + 30}Z" fill="var(--s-bg)"/><path d="${along(points)}" fill="none" stroke="${n === 11 ? 'var(--s-accent)' : 'currentColor'}" stroke-width="${n === 11 ? 3 : 1.5}" stroke-linejoin="round"/>`;
  }).join('');
};

// Heights of a landscape as contour lines (marching squares).
const contours = () => {
  const [cols, rows, step] = [64, 48, 10];
  const hills = [[430, 150, 120, 1], [250, 330, 150, 0.8], [560, 400, 110, 0.75], [120, 90, 130, 0.45], [330, 60, 70, 0.4]];
  const height = (x, y) => hills.reduce((sum, [hx, hy, r, tall]) => sum + tall * Math.exp(-(((x - hx) / r) ** 2) - (((y - hy) / (r * 0.8)) ** 2)), 0) + Math.sin(x / 47) * Math.cos(y / 39) * 0.055 + Math.sin(x / 21 + y / 27) * 0.018;
  const field = range(rows + 1).map((r) => range(cols + 1).map((c) => height(c * step, r * step)));
  return range(17).map((n) => {
    const level = 0.09 + n * 0.057;
    const segments = [];
    for (let r = 0; r < rows; r += 1) for (let c = 0; c < cols; c += 1) {
      const corner = [[c, r], [c + 1, r], [c + 1, r + 1], [c, r + 1]];
      const cuts = corner.flatMap(([x, y], k) => {
        const [x2, y2] = corner[(k + 1) % 4];
        const [a, b] = [field[y][x], field[y2][x2]];
        if (a > level === b > level) return [];
        const t = (level - a) / (b - a);
        return [`${f((x + (x2 - x) * t) * step)} ${f((y + (y2 - y) * t) * step)}`];
      });
      for (let k = 0; k + 1 < cuts.length; k += 2) segments.push([cuts[k], cuts[k + 1]]);
    }
    // Joined end to end, so the lines stay whole.
    const ends = new Map();
    segments.forEach((segment) => segment.forEach((end) => ends.set(end, [...(ends.get(end) || []), segment])));
    const used = new Set();
    let d = '';
    for (const segment of segments) {
      if (used.has(segment)) continue;
      used.add(segment);
      const line = [...segment];
      for (const back of [false, true]) {
        for (;;) {
          const end = back ? line[0] : line[line.length - 1];
          const more = ends.get(end).find((one) => !used.has(one));
          if (!more) break;
          used.add(more);
          line[back ? 'unshift' : 'push'](more[0] === end ? more[1] : more[0]);
        }
      }
      d += `M${line.join('L')}`;
    }
    return stroke(d, n % 4 === 2 ? 2 : 0.9);
  }).join('');
};

// A house on one floor: walls, doors, stairs, a grid.
const plan = () => `${stroke('M60 -20V520M210 -20V520M380 -20V520M500 -20V520M20 60H560M20 210H560M20 330H560M20 440H560', 0.6, 'stroke-dasharray="16 5 3 5" stroke-opacity=".5"')}`
  + `${area('M54 54H506V66H386V150H374V66H216V120H204V66H66V204H120V216H66V434H150V446H54ZM230 434H506V446H230ZM494 66H506V130H494ZM494 210H506V446H494ZM204 180H216V204H300V216H204ZM360 204H494V216H386V300H374V216H360ZM204 260H216V434H204ZM374 380H386V434H374Z')}`
  + `${stroke('M120 210V156A54 54 0 0 1 174 210M174 210H204M300 210V150A60 60 0 0 1 360 210M380 300H460A80 80 0 0 1 380 380M150 440V360A80 80 0 0 1 230 440M500 130V210M497 130V210M503 130V210M210 120H170A40 40 0 0 0 210 180', 1.2)}`
  + `${stroke(range(9).map((n) => `M${400 + n * 10} 66V122`).join('') + 'M400 94H484l-7-4m7 4l-7 4', 0.9)}${stroke('M88 90h70v44h-70zM96 98h54v28h-54zM250 92h90v52h-90zM262 80h20M308 80h20M262 156h20M308 156h20M92 262h40v120h-40zM112 262v120M420 252h50v90h-50zM420 270h50', 1)}`
  + `<circle cx="60" cy="482" r="13" fill="var(--s-bg)" stroke="currentColor"/><circle cx="210" cy="482" r="13" fill="var(--s-bg)" stroke="currentColor"/><circle cx="380" cy="482" r="13" fill="var(--s-bg)" stroke="currentColor"/><circle cx="500" cy="482" r="13" fill="var(--s-bg)" stroke="currentColor"/><g font-size="13" text-anchor="middle" fill="currentColor"><text x="60" y="487">A</text><text x="210" y="487">B</text><text x="380" y="487">C</text><text x="500" y="487">D</text></g><path d="M240 250H350V400H240Z" fill="var(--s-accent)"/>`;

// Bare concrete: slabs, a stair and their shadows.
const slabs = () => `<path d="M0 0H560V540H0Z" fill="#b9b5ae"/><path d="M150 0H560V170H150Z" fill="#8f8b84"/><path d="M150 170H560L470 260H60Z" fill="#6c6862"/><path d="M60 260H470V330H60Z" fill="#a7a39b"/><path d="M470 260L560 170V240L470 330Z" fill="#54504b"/>`
  + `${range(9).map((n) => `<path d="M${120 + n * 48} ${540 - n * 23}V${517 - n * 23}H560V${540 - n * 23}Z" fill="${n % 2 ? '#d2cec7' : '#dedad3'}"/><path d="M${120 + n * 48} ${540 - n * 23}V${517 - n * 23}H${126 + n * 48}V${540 - n * 23}Z" fill="#7b7770"/>`).join('')}`
  + `<path d="M330 0H392V170H330Z" fill="#c9c5be"/><path d="M392 0H430V170H392Z" fill="#5f5b55"/>${range(4).map((n) => `<circle cx="${190 + (n % 2) * 90}" cy="${50 + Math.floor(n / 2) * 76}" r="3.4" fill="#5f5b55"/>`).join('')}`;

// A small town of blocks, drawn from above at an angle.
const blocks = () => {
  const [a, b] = [34, 19.6];
  const tall = [[1, 1, 3, 1, 0, 1], [1, 4, 2, 0, 2, 1], [2, 2, 0, 5, 1, 0], [0, 1, 3, 2, 1, 2], [1, 0, 1, 1, 3, 1], [0, 1, 2, 0, 1, 1]];
  let out = '';
  tall.forEach((line, r) => line.forEach((up, c) => {
    const x = 260 + (c - r) * a;
    const y = 150 + (c + r) * b;
    const h = up * 27 + 5;
    const body = `M${f(x)} ${f(y - h)}l${a} ${b}v${h}l${-a} ${b}l${-a} ${-b}v${-h}Z`;
    out += `<path d="${body}" fill="var(--s-bg)"/><path d="M${f(x)} ${f(y - h)}l${a} ${b}l${-a} ${b}l${-a} ${-b}Z" fill="${up === 5 ? 'var(--s-second)' : 'currentColor'}" fill-opacity="${up === 5 ? 1 : 0.95}"/><path d="M${f(x - a)} ${f(y - h + b)}l${a} ${b}v${h}l${-a} ${-b}Z" fill="#000" fill-opacity=".2"/><path d="M${f(x - a)} ${f(y - h + b)}l${a} ${b}v${h}l${-a} ${-b}Z" fill="currentColor" fill-opacity=".55"/><path d="M${f(x + a)} ${f(y - h + b)}l${-a} ${b}v${h}l${a} ${-b}Z" fill="#000" fill-opacity=".5"/>`;
  }));
  return out;
};

// The seats of a lecture theatre, row behind row.
const seats = () => range(13).map((n) => {
  const r = 120 + n * 34;
  const count = Math.round((r * 2.3) / 17);
  return range(count).map((k) => {
    const a = Math.PI + 0.42 + (k / (count - 1)) * (Math.PI - 0.84);
    if (Math.abs(a - Math.PI * 1.5) < 14 / r || Math.abs(Math.abs(a - Math.PI * 1.5) - 0.52) < 12 / r) return '';
    return `<rect x="-5" y="-4" width="10" height="8" rx="2.4" transform="translate(${f(400 + Math.cos(a) * r)} ${f(600 + Math.sin(a) * r)}) rotate(${f((a * 180) / Math.PI + 90)})" fill="currentColor" fill-opacity="${f(1 - n * 0.055)}"/>`;
  }).join('');
}).join('') + stroke('M340 600A60 60 0 0 1 460 600Z', 1.6);

// ---- the designs ---------------------------------------------------------
// `title` and `section`: colours of their own for those slides. `at`: how the
// opening slide is set: left, split (words left, artwork right), low, center.
// `draw(kind)`: the artwork behind a "title", a "section" or any other slide.
const rule = (style) => fill(`background:var(--s-line);${style}`);
const DESIGN = {
  clinic: {
    name: 'Clinic', field: 'medicine', font: 'open-sans', heading: 'montserrat', at: 'split',
    colors: { bg: '#ffffff', ink: '#12312f', soft: '#48615f', line: '#d5e3e1', accent: '#0f7c74', second: '#e08a4c', panel: '#eaf3f1' },
    section: { bg: '#0b4f4b', ink: '#ffffff', soft: '#c4deda', line: '#2d6f6a', accent: '#7fd6ca' },
    draw: (kind) => (kind === 'title' ? fill(`${RIGHT(42)}background:#0b4f4b;`, true) + art(`${RIGHT(42)}color:#9fe3d8;`, [400, 500], slices(), { fit: 'xMidYMid slice', wide: true })
      : kind === 'section' ? art(`${RIGHT(50)}color:#7fd6ca;opacity:.5;`, [400, 500], slices(), { fit: 'xMidYMid slice', wide: true })
        : fill('left:0;top:0;width:100%;height:1.6cqh;background:var(--s-accent);')),
  },
  radiology: {
    name: 'Radiology', field: 'medicine', dark: true, font: 'sans', heading: 'sans', at: 'split', bar: false,
    colors: { bg: '#0a0c0f', ink: '#f1f3f5', soft: '#a9b1ba', line: '#262c33', accent: '#f0b13c', second: '#6fa8d6', panel: '#161a1f' },
    draw(kind) {
      const mark = (x, y) => `${x}:2.6cqmin;${y}:2.6cqmin;width:4cqmin;height:4cqmin;border:solid var(--s-accent);border-width:${y === 'top' ? '.3cqmin' : 0} ${x === 'right' ? '.3cqmin' : 0} ${y === 'bottom' ? '.3cqmin' : 0} ${x === 'left' ? '.3cqmin' : 0};`;
      const marks = [['left', 'top'], ['right', 'top'], ['left', 'bottom'], ['right', 'bottom']].map(([x, y]) => fill(mark(x, y))).join('');
      if (kind === 'plain') return marks;
      const scale = art('right:3cqw;top:25cqh;width:2.4cqw;height:50cqh;color:var(--s-accent);', [20, 400], stroke(`M18 1V399${range(11).map((n) => `M18 ${1 + n * 39.8}H${n % 5 ? 10 : 2}`).join('')}`, 2), { fit: 'xMaxYMid meet', wide: true });
      return art(`right:6cqw;top:6cqh;width:44cqw;height:88cqh;color:#c9d2db;opacity:${kind === 'title' ? 1 : 0.35};`, [500, 400], axial(), { fit: 'xMaxYMid meet', wide: true }) + scale + marks;
    },
  },
  anatomy: {
    name: 'Anatomy atlas', field: 'medicine', font: 'eb-garamond', heading: 'eb-garamond', at: 'split', scale: 1.1,
    colors: { bg: '#f4ecdc', ink: '#2c1f16', soft: '#5f4b3b', line: '#d9c9ad', accent: '#8f2f23', second: '#3f5e5a', panel: '#ebdfc8' },
    draw: (kind) => fill('inset:2.4cqmin;border:.16cqmin solid #a88d68;outline:.5cqmin solid #a88d68;outline-offset:-1.6cqmin;')
      + (kind === 'plain' ? '' : art(`right:7cqw;top:3.4cqmin;width:36cqw;height:calc(100% - 6.8cqmin);color:#8f2f23;opacity:${kind === 'title' ? 0.92 : 0.4};`, [420, 560], muscle(), { fit: 'xMidYMid slice', wide: true })),
  },
  surgery: {
    name: 'Surgery', field: 'medicine', font: 'nunito', heading: 'nunito', at: 'low', bar: false,
    colors: { bg: '#f7faf9', ink: '#0e2b2a', soft: '#47605e', line: '#d3dfdc', accent: '#1c8a7c', second: '#e3b23c', panel: '#e3efec' },
    title: { bg: '#0c3b3a', ink: '#ffffff', soft: '#b7d4cf', line: '#2a5a57', accent: '#e3b23c' },
    section: { bg: '#1c8a7c', ink: '#ffffff', soft: '#dcf1ed', line: '#4aa599', accent: '#ffffff' },
    draw: (kind) => (kind === 'title' ? art('left:0;top:9cqh;width:100%;height:34cqh;color:#e3b23c;', [1000, 180], suture(), { fit: 'xMidYMid slice' })
      : kind === 'section' ? art('left:0;top:34cqh;width:100%;height:24cqh;color:#ffffff;opacity:.55;', [1000, 180], suture(), { fit: 'xMidYMid slice' })
        : art('left:7cqw;bottom:3.4cqh;width:20cqw;height:4.4cqh;color:var(--s-accent);opacity:.6;', [500, 180], suture(), { fit: 'xMinYMid slice' })),
  },
  cardiology: {
    name: 'Cardiology', field: 'medicine', font: 'open-sans', heading: 'lora', at: 'top', bar: false,
    colors: { bg: '#fffaf8', ink: '#2e0f16', soft: '#6a4a4f', line: '#eedbd8', accent: '#c8283c', second: '#2f5d7c', panel: '#fbece8' },
    title: { bg: '#4a0f1c', ink: '#fff6f2', soft: '#e6bfc0', line: '#6f2a37', accent: '#ff7a6b' },
    section: { bg: '#c8283c', ink: '#ffffff', soft: '#ffdcd9', line: '#dc5c69', accent: '#ffffff' },
    draw(kind) {
      const paper = (color, opacity) => art(`${FULL}color:${color};opacity:${opacity};`, [1600, 900], stroke(squares(20, 1600, 900), 0.7) + stroke(squares(100, 1600, 900), 1.6), { fit: 'xMidYMid slice' });
      if (kind === 'plain') return art('right:0;top:3cqh;width:30cqw;height:9cqh;color:var(--s-accent);opacity:.7;', [640, 150], stroke(heartbeat(4, 104), 2.6), { fit: 'xMaxYMid meet', wide: true });
      return paper(kind === 'title' ? '#ff9c8f' : '#ffffff', 0.13) + art(`left:0;bottom:${kind === 'title' ? 8 : 32}cqh;width:100%;height:${kind === 'title' ? 42 : 34}cqh;color:${kind === 'title' ? '#ff7a6b' : '#ffffff'};${kind === 'title' ? '' : 'opacity:.7;'}`, [1120, 260], stroke(heartbeat(7, 170), 4), { fit: 'xMidYMid slice' });
    },
  },
  neuro: {
    name: 'Neuroscience', field: 'medicine', dark: true, font: 'nunito', heading: 'nunito', at: 'split',
    colors: { bg: '#15122e', ink: '#f5f3ff', soft: '#bdb6dc', line: '#332d5c', accent: '#a996ff', second: '#4fd6c4', panel: '#221d45' },
    section: { bg: '#2c2560', ink: '#ffffff', soft: '#cfc8f0', line: '#4a4190', accent: '#4fd6c4' },
    draw: (kind) => (kind === 'plain' ? art('right:0;top:0;width:24cqw;height:30cqh;color:var(--s-accent);opacity:.22;', [500, 500], neurons(), { fit: 'xMidYMid slice', wide: true })
      : art(`${RIGHT(56)}${FADE}color:#a996ff;opacity:${kind === 'title' ? 1 : 0.55};`, [500, 500], neurons(), { fit: 'xMidYMid slice', wide: true })),
  },
  blueprint: {
    name: 'Blueprint', field: 'engineering', dark: true, font: 'jetbrains-mono', heading: 'jetbrains-mono', at: 'split', bar: false, scale: 0.84,
    colors: { bg: '#12427f', ink: '#ffffff', soft: '#c8dbf3', line: '#3c69a5', accent: '#ffd34d', second: '#8fc4ff', panel: '#1d5196' },
    draw: (kind) => art(`${FULL}color:#fff;opacity:.11;`, [1600, 900], stroke(squares(25, 1600, 900), 0.8) + stroke(squares(125, 1600, 900), 1.8), { fit: 'xMidYMid slice' })
      + fill('inset:2.2cqmin;border:.22cqmin solid rgba(255,255,255,.6);')
      + (kind === 'plain' ? '' : art(`right:5cqw;top:6cqh;width:44cqw;height:88cqh;color:#fff;opacity:${kind === 'title' ? 0.95 : 0.35};`, [520, 480], flange(), { fit: 'xMaxYMid meet', wide: true })),
  },
  machine: {
    name: 'Machine shop', field: 'engineering', font: 'roboto-slab', heading: 'oswald', at: 'split', scale: 1.08,
    colors: { bg: '#eceef0', ink: '#17191c', soft: '#4c5259', line: '#cfd4d9', accent: '#e0a100', second: '#3f6f9b', panel: '#dde1e5' },
    section: { bg: '#17191c', ink: '#ffffff', soft: '#c2c8ce', line: '#3a3f45', accent: '#f4b400' },
    draw: (kind) => (kind === 'plain' ? fill('left:0;bottom:0;width:100%;height:2.2cqh;background:repeating-linear-gradient(-45deg, #17191c 0 2.2cqh, #f4b400 2.2cqh 4.4cqh);')
      : art(`${RIGHT(50)}color:${kind === 'title' ? '#2a2e33' : '#30353b'};`, [500, 500], wheels(), { fit: 'xMinYMid slice', wide: true })),
  },
  simulation: {
    name: 'Simulation', field: 'engineering', font: 'sans', heading: 'sans', at: 'split',
    colors: { bg: '#ffffff', ink: '#14213d', soft: '#4c5872', line: '#dde2ec', accent: '#2b4fb3', second: '#dc4431', panel: '#eef1f8' },
    section: { bg: '#14213d', ink: '#ffffff', soft: '#c3cbdf', line: '#33415f', accent: '#e3cf3f' },
    draw: (kind) => (kind === 'plain' ? fill(`left:7cqw;bottom:3.6cqh;width:22cqw;height:.9cqh;background:linear-gradient(90deg, ${HEAT.join(',')});`)
      : art(RIGHT(kind === 'title' ? 46 : 34), [500, 450], mesh(), { fit: 'xMidYMid slice', wide: true })),
  },
  circuit: {
    name: 'Circuit', field: 'engineering', dark: true, font: 'open-sans', heading: 'jetbrains-mono', at: 'split', scale: 0.9,
    colors: { bg: '#07231d', ink: '#f0f7f3', soft: '#a9c6ba', line: '#1f4a3d', accent: '#e8a25a', second: '#6fd3a6', panel: '#0e332a' },
    section: { bg: '#0d4436', ink: '#ffffff', soft: '#c2e0d4', line: '#2a6a57', accent: '#e8a25a' },
    draw: (kind) => (kind === 'plain' ? art('right:0;top:0;width:26cqw;height:16cqh;color:var(--s-accent);opacity:.4;', [540, 200], stroke(range(6).map((n) => `M560 ${14 + n * 15}H${250 + n * 15}l-30 30H${140 + n * 24}`).join(''), 3), { fit: 'xMaxYMin meet', wide: true })
      : art(`${RIGHT(52)}${FADE}color:#e8a25a;opacity:${kind === 'title' ? 0.95 : 0.4};`, [560, 520], traces(), { fit: 'xMinYMid slice', wide: true })),
  },
  materials: {
    name: 'Materials', field: 'engineering', font: 'carlito', heading: 'montserrat', at: 'split',
    colors: { bg: '#f8f6f3', ink: '#26282b', soft: '#5b5e62', line: '#dedad4', accent: '#b4552d', second: '#44677d', panel: '#ece8e2' },
    section: { bg: '#3a4853', ink: '#ffffff', soft: '#cbd3d9', line: '#5b6a76', accent: '#e58a5e' },
    draw: (kind) => (kind === 'plain' ? art('right:0;top:0;width:2.6cqw;height:100%;color:#44677d;', [40, 480], grains(), { fit: 'xMidYMid slice' })
      : art(`${RIGHT(kind === 'title' ? 46 : 30)}color:${kind === 'title' ? '#44677d' : '#9fb4c2'};`, [480, 480], grains(), { fit: 'xMidYMid slice', wide: true })),
  },
  genetics: {
    name: 'Life science', field: 'science', font: 'nunito', heading: 'nunito', at: 'split',
    colors: { bg: '#fbfdf8', ink: '#16311f', soft: '#4d6554', line: '#dbe7da', accent: '#2c8a4b', second: '#f07a5a', panel: '#ebf4e8' },
    section: { bg: '#16503a', ink: '#ffffff', soft: '#c5dfd1', line: '#33705a', accent: '#a5dc7e' },
    draw: (kind) => (kind === 'plain' ? art('right:1.4cqw;top:0;width:4.4cqw;height:100%;color:var(--s-accent);opacity:.55;', [260, 560], helix(), { fit: 'xMidYMid slice' })
      : art(`right:6cqw;top:0;width:32cqw;height:100%;color:${kind === 'title' ? '#2c8a4b' : '#7cc99a'};`, [260, 560], helix(), { fit: 'xMidYMid slice', wide: true })),
  },
  chemistry: {
    name: 'Chemistry', field: 'science', font: 'open-sans', heading: 'montserrat', at: 'split',
    colors: { bg: '#ffffff', ink: '#101c4d', soft: '#4b5579', line: '#dfe3f1', accent: '#2742c9', second: '#f2a516', panel: '#eef1fb' },
    section: { bg: '#2742c9', ink: '#ffffff', soft: '#d3dbff', line: '#566cdc', accent: '#ffc64d' },
    draw: (kind) => art(kind === 'plain' ? 'right:-2cqw;top:-7cqh;width:17cqw;height:28cqh;color:var(--s-accent);opacity:.25;' : `right:-1cqw;top:4cqh;width:48cqw;height:92cqh;color:${kind === 'title' ? '#2742c9' : '#ffffff'};opacity:${kind === 'title' ? 1 : 0.5};`, [470, 400], molecule(), { fit: 'xMaxYMid meet', wide: true }),
  },
  journal: {
    name: 'Journal', field: 'science', font: 'source-serif-4', heading: 'source-serif-4', at: 'center', bar: false,
    colors: { bg: '#fffefb', ink: '#181818', soft: '#4d4a46', line: '#dcd8cf', accent: '#a3202c', second: '#2d4f6c', panel: '#f3f0e8' },
    draw: (kind) => (kind === 'plain' ? fill('left:0;right:0;top:2.6cqh;height:.5cqh;border:solid var(--s-ink);border-width:.35cqh 0 .12cqh;') + rule('left:0;right:0;bottom:4.6cqh;height:.12cqh;')
      : kind === 'section' ? fill('left:7cqw;right:7cqw;bottom:6cqh;height:.8cqh;border:solid var(--s-ink);border-width:.16cqh 0 .7cqh;')
      : ['top', 'bottom'].map((side) => fill(`left:7cqw;right:7cqw;${side}:9cqh;height:.8cqh;border:solid var(--s-ink);border-width:${side === 'top' ? '.7cqh 0 .16cqh' : '.16cqh 0 .7cqh'};`)).join('') + fill('left:calc(50% - 4cqw);top:16cqh;width:8cqw;height:.7cqh;background:var(--s-accent);')),
  },
  data: {
    name: 'Data', field: 'science', dark: true, font: 'sans', heading: 'sans', at: 'split',
    colors: { bg: '#0c1a2b', ink: '#f2f6fa', soft: '#a7b8c9', line: '#23374d', accent: '#ffce54', second: '#4fb3d9', panel: '#152a42' },
    section: { bg: '#ffce54', ink: '#0c1a2b', soft: '#3f4a55', line: '#d9ab36', accent: '#0c1a2b' },
    draw: (kind) => (kind === 'title' ? art(`${RIGHT(56)}${FADE}color:#c5d6e6;`, [540, 520], ridges(), { fit: 'xMidYMid slice', wide: true })
      : kind === 'section' ? '' : art('left:0;bottom:0;width:100%;height:3.6cqh;color:var(--s-line);', [1600, 32], stroke(range(81).map((n) => `M${n * 20} 32V${n % 5 ? 20 : 6}`).join(''), 2), { fit: 'xMidYMax slice' })),
  },
  terrain: {
    name: 'Earth science', field: 'science', font: 'open-sans', heading: 'source-serif-4', at: 'low',
    colors: { bg: '#eff0e4', ink: '#22301f', soft: '#51604c', line: '#d2d6c0', accent: '#b5502a', second: '#37737a', panel: '#e2e5d2' },
    section: { bg: '#2f4a35', ink: '#ffffff', soft: '#cfdcca', line: '#50705a', accent: '#e9b872' },
    draw: (kind) => (kind === 'plain' ? art('right:0;top:0;width:22cqw;height:24cqh;color:#7f936b;opacity:.45;', [640, 480], contours(), { fit: 'xMaxYMin slice', wide: true })
      : art(`${FULL}mask-image:linear-gradient(40deg, transparent 34%, #000 66%);-webkit-mask-image:linear-gradient(40deg, transparent 34%, #000 66%);color:${kind === 'title' ? '#7f936b' : '#8fb39a'};opacity:${kind === 'title' ? 0.85 : 0.35};`, [640, 480], contours(), { fit: 'xMidYMid slice' })),
  },
  floorplan: {
    name: 'Floor plan', field: 'architecture', font: 'arimo', heading: 'arimo', at: 'split', bar: false,
    colors: { bg: '#ffffff', ink: '#111111', soft: '#555555', line: '#dedede', accent: '#e0301e', second: '#8a8a8a', panel: '#f2f2f2' },
    section: { bg: '#e0301e', ink: '#ffffff', soft: '#ffd9d4', line: '#ee6a5c', accent: '#ffffff' },
    draw: (kind) => (kind === 'plain' ? fill('left:0;top:0;width:12cqw;height:1.6cqh;background:var(--s-accent);')
      : art(`right:3cqw;top:5cqh;width:50cqw;height:90cqh;color:${kind === 'title' ? '#111' : '#fff'};opacity:${kind === 'title' ? 1 : 0.35};${kind === 'title' ? '' : '--s-accent:#fff;'}`, [580, 520], plan(), { fit: 'xMaxYMid meet', wide: true })),
  },
  concrete: {
    name: 'Concrete', field: 'architecture', font: 'open-sans', heading: 'oswald', at: 'split', scale: 1.08,
    colors: { bg: '#dedad3', ink: '#1c1a18', soft: '#4e4a45', line: '#bdb8af', accent: '#1c1a18', second: '#a4502f', panel: '#cfcac1' },
    section: { bg: '#1c1a18', ink: '#f1eee8', soft: '#bdb8af', line: '#45413c', accent: '#d6875f' },
    draw: (kind) => (kind === 'plain' ? fill('left:0;top:0;width:3cqw;height:100%;background:#8f8b84;') + fill('left:0;top:0;width:3cqw;height:34%;background:#1c1a18;')
      : kind === 'title' ? art(RIGHT(48), [560, 540], slabs(), { fit: 'xMidYMid slice', wide: true }) : art(`${RIGHT(26)}opacity:.55;`, [560, 540], slabs(), { fit: 'xMidYMid slice', wide: true })),
  },
  massing: {
    name: 'City blocks', field: 'architecture', font: 'lora', heading: 'playfair-display', at: 'split',
    colors: { bg: '#faf4ec', ink: '#33201a', soft: '#6d564c', line: '#eadccc', accent: '#c4573a', second: '#e2a93b', panel: '#f3e6d6' },
    title: { bg: '#c4573a', ink: '#fffaf3', soft: '#fbe0d2', line: '#d67f66', accent: '#ffe0b0' },
    section: { bg: '#33201a', ink: '#fffaf3', soft: '#dac7ba', line: '#5a4138', accent: '#e2a93b' },
    draw: (kind) => (kind === 'plain' ? fill('right:0;bottom:0;width:100%;height:1.6cqh;background:linear-gradient(90deg, var(--s-accent) 0 70%, var(--s-second) 70%);')
      : art(`right:2cqw;top:3cqh;width:50cqw;height:94cqh;color:${kind === 'title' ? '#fbeadb' : '#c4573a'};--s-second:#e2a93b;opacity:${kind === 'title' ? 1 : 0.8};`, [520, 460], blocks(), { fit: 'xMaxYMid meet', wide: true })),
  },
  auditorium: {
    name: 'Auditorium', field: 'general', font: 'source-serif-4', heading: 'playfair-display', at: 'top',
    colors: { bg: '#fdfbf6', ink: '#12233f', soft: '#4c5a72', line: '#e2dccd', accent: '#b08a3c', second: '#7a2f3a', panel: '#f3eee1' },
    title: { bg: '#12233f', ink: '#fbf6ea', soft: '#c6cddb', line: '#33456a', accent: '#d4af61' },
    section: { bg: '#7a2f3a', ink: '#fff8ee', soft: '#ecd0cf', line: '#985360', accent: '#e3c079' },
    draw: (kind) => (kind === 'plain' ? fill('left:0;right:0;bottom:4.2cqh;height:.2cqh;background:var(--s-accent);')
      : art(kind === 'title' ? 'left:0;bottom:0;width:100%;height:41cqh;color:var(--s-accent);opacity:.9;' : `${RIGHT(66)}top:auto;bottom:0;height:62cqh;${FADE}color:var(--s-accent);opacity:.6;`, [1040, 330], `<g transform="translate(120 -270)">${seats()}</g>`, { fit: 'xMidYMax slice' })),
  },
};

export const fields = ['medicine', 'engineering', 'science', 'architecture', 'general'];
export const designs = Object.entries(DESIGN).map(([key, { name, field }]) => ({ key, name, field }));
export const designOf = (key) => (Object.hasOwn(DESIGN, key || '') ? DESIGN[key] : null);

const kindOf = (slide) => (['title', 'section'].includes(slide?.layout) ? slide.layout : 'plain');
export const colorsOf = (design, slide) => ({ ...design.colors, ...(design[kindOf(slide)] || {}) });

// ---- an institution's own template (deck.brand, made by pptx_template.py) ----
const made = new WeakMap();
function ownDesign(brand) {
  if (!made.has(brand)) {
    const { title, section, plain } = brand.kinds;
    made.set(brand, {
      brand, font: brand.font, heading: brand.heading || brand.font, at: 'own', bar: false,
      colors: plain.colors, title: title?.colors, section: (section || title)?.colors,
    });
  }
  return made.get(brand);
}
// The design of a presentation, or of other choices to try on.
export const designFor = (set) => (set.design === 'own' ? set.brand && ownDesign(set.brand) : designOf(set.design)) || null;

// What the template says about a slide: its picture, and where title and text
// stand. null for slides that are all picture, page or 3D, or have a ground of their own.
export function brandOf(design, slide) {
  if (!design?.brand || ['page', 'media', 'model', 'compare'].includes(slide.layout) || slide.bg || slide.shape) return null;
  const { kinds } = design.brand;
  const kind = kindOf(slide);
  return kinds[kind] || (kind === 'section' && kinds.title) || kinds.plain;
}
// A box that gives way to the model on the slide, to its wider side.
function beside(box, other) {
  if (!other || box.x >= other.x + other.w || other.x >= box.x + box.w || box.y >= other.y + other.h || other.y >= box.y + box.h) return box;
  const left = other.x - box.x - 2;
  const right = box.x + box.w - other.x - other.w - 2;
  if (Math.max(left, right) < 20) return box;
  return left >= right ? { ...box, w: left } : { ...box, x: other.x + other.w + 2, w: right };
}
// Boxes of the slide's own parts as the template has them, like slide.place.
// half: only one side of the template is seen, beside the 3D view.
export function brandPlace(design, slide, half) {
  const kind = brandOf(design, slide);
  if (!kind) return null;
  const { shape, side } = design.brand;
  let title = kind.boxes.title || { x: 7, y: 7, w: 86, h: 14 };
  const top = title.y + title.h + (kind === design.brand.kinds.plain ? 3 : 7);
  let text = kind.boxes.text || { x: title.x, y: Math.min(top, 80), w: title.w, h: Math.max(12, (kind === design.brand.kinds.plain ? 90 : Math.min(90, top + 20)) - top), align: title.align };
  if (half) {
    const seen = Math.min(100, ((8 / 9) / shape) * 100);
    const from = side === 'right' ? 100 - seen : 0;
    const fit = (box) => {
      const start = Math.max(6, ((box.x - from) / seen) * 100);
      const end = Math.min(94, ((box.x + box.w - from) / seen) * 100);
      return end - start < 45 ? { ...box, x: 6, w: 88 } : { ...box, x: start, w: end - start };
    };
    [title, text] = [fit(title), fit(text)];
  }
  [title, text] = [title, text].map((box) => beside(box, slide.box));
  const place = { title, text };
  if (slide.layout === 'text_media') {
    place.text = { ...text, w: text.w / 2 - 2 };
    place.media = { x: text.x + text.w / 2 + 1, y: text.y, w: text.w / 2 - 1, h: text.h };
  } else if (slide.layout === 'qr') {
    const tall = Math.min(text.h, text.w * 0.42 * shape);
    place.text = { ...text, w: text.w - tall / shape - 4 };
    place.qr = { x: text.x + text.w - tall / shape, y: text.y + (text.h - tall) / 2, w: tall / shape, h: tall };
  }
  return place;
}

// The artwork behind a slide, or null. Drawn once, then copied.
const drawn = new Map();
export function artwork(key, slide, doc = document) {
  // A picture, a model or a slide from a file with its own look fills its ground itself.
  if (['page', 'media', 'model', 'compare'].includes(slide.layout) || slide.bg || slide.shape) return null;
  const kind = kindOf(slide);
  const name = `${key} ${kind}`;
  if (!drawn.has(name)) {
    const box = document.createElement('div');
    box.className = 'p-decor';
    box.setAttribute('aria-hidden', 'true');
    box.innerHTML = DESIGN[key].draw(kind);
    drawn.set(name, box);
  }
  const box = drawn.get(name);
  return box.childElementCount ? doc.importNode(box, true) : null;
}
