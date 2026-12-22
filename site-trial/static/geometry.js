// How light falls through a standing pane onto a floor. Plain functions: nothing in here draws.
//
// The camera looks straight at panes that stand on the line `base` of a floor whose horizon lies `phi` px above that line.
// The sun hangs at (x, e): e px above the horizon. For a point of a pane at height y over the floor, k = y / e, and its light
// lands at   X = (x - k * sun.x) / (1 - k),   Y = base + phi * k / (1 - k).
// That is the real thing (a point, a plane, a floor, one eye), with the eye's distance cancelled out: the line from the sun
// through the point meets the line from the sun's foot on the horizon through the point's own foot.
(() => {
  const G = {};
  // a light for one stage: sun x and height e in the stage's px, `reach`: how far down the floor is drawn
  G.light = (x, e, stage) => ({ x, e, base: stage.base, phi: stage.phi, cap: 1 - 1 / Math.max(14, 1 + 2 * stage.reach / stage.phi) });
  G.fall = (L, x, y) => {
    const k = y <= 0 ? 0 : L.e <= 0 ? L.cap : Math.min(L.cap, y / L.e), s = 1 / (1 - k);
    return [(x - k * L.x) * s, L.base + L.phi * (s - 1)];
  };
  // the other way round: how high on the pane a point has to be so that it lands `a` px below the base line when the sun is at e
  G.height = (a, e, phi) => e * a / (phi + a);
  const f = (v) => (Math.round(v * 10) / 10).toString();
  G.poly = (L, pts) => "M" + pts.map(([x, y]) => { const p = G.fall(L, x, y); return f(p[0]) + " " + f(p[1]); }).join("L") + "Z";
  G.strip = (L, x, w, y1, y0 = 0) => { const y = L.e > 0 ? Math.min(y1, L.e * L.cap) : y1; return G.poly(L, [[x, y0], [x + w, y0], [x + w, y], [x, y]]); };
  // "M282 710L483 710..." -> [["M", 282, 710], ...]
  G.parse = (d) => (d.match(/[MLQCZ][^MLQCZ]*/g) || []).map((c) => [c[0], ...(c.slice(1).match(/-?[\d.]+/g) || []).map(Number)]);
  G.map = (cmds, fn) => cmds.map((c) => { const o = [c[0]]; for (let i = 1; i < c.length; i += 2) o.push(...fn(c[i], c[i + 1])); return o; });
  G.cast = (L, cmds) => { let s = ""; for (const c of cmds) { s += c[0]; for (let i = 1; i < c.length; i += 2) { const p = G.fall(L, c[i], c[i + 1]); s += (i > 1 ? " " : "") + f(p[0]) + " " + f(p[1]); } } return s; };
  G.path = (cmds) => cmds.map((c) => c[0] + c.slice(1).map(f).join(" ")).join("");
  // the other way round: where on the glass (x, height) a point has to be printed so that it lands at (X, base + a) when the sun rests at `R`
  G.print = (R, X, a) => { const k = a / (R.phi + a); return [X * (1 - k) + k * R.x, R.e * k]; };
  // A word as it is printed on the pane that stands from x to x + w. It is an anamorphosis: nobody could read it on the glass,
  // but with the sun at rest it lies on the floor in clean letters. It starts a1 below the pane, runs down the middle of the strip of
  // light and may not pass `right` or `low`; its letters grow with the strip. `fill`: the share of the strip they may take, `wide`: widest to tallest.
  G.word = (g, R, { x, w, a1, low, right, fill = .5, wide = 1.12, cap = 1e9 }) => {
    const [bx0, , bx1] = g.b, gw = bx1 - bx0, cx = x + w / 2, dx = (cx - R.x) / R.phi, ray = Math.hypot(1, dx);
    let m1 = 1, c = 0, size = 0;
    const m2 = Math.min(1 + low / R.phi, (right - R.x) / (cx - R.x || 1e-6) > 0 ? (right - R.x) / (cx - R.x) : 99), cos = 1 / ray;   // cos: of the strip against straight down
    // the size a letter has at m, for a word that ends at m2: d(m)/d(u) = m * c
    // size: px per unit across the strip, at m = 1. In a flat strip the first letter's upper side must not climb the pane, so m1 waits for it
    for (let i = 0; i < 6; i++) {
      m1 = 1 + Math.max(a1, 375 * size * m1 * Math.abs(dx) * cos + 5) / R.phi;
      c = Math.log(m2 / m1) / gw; size = Math.min(c * R.phi * ray / wide, Math.min(cap, fill * w * cos) / 710); c = size * wide / (R.phi * ray);
    }
    return G.map(G.parse(g.d), (u, v) => {
      const m = m1 * Math.exp(c * (u - bx0)), a = R.phi * (m - 1), q = (v - 355) * size * m;   // q: across the strip, to its upper right side
      return G.print(R, R.x + (cx - R.x) * m + q * cos, a - q * dx * cos);
    });
  };

  // a word that lies straight on the floor, between a1 and a2 px below the pane, in the middle of the light of a pane (or a part of one) from x to x + w
  G.sign = (g, R, { x, w, a1, a2, wide = 1, fill = .9, left = -1e9, right = 1e9 }) => {
    const [bx0, , bx1] = g.b, mid = 1 + (a1 + a2) / 2 / R.phi, k = Math.min((a2 - a1) / 710 * wide, Math.min(w * mid * fill, right - left) / (bx1 - bx0)), half = (bx1 - bx0) / 2 * k;
    const at = Math.max(left + half, Math.min(R.x + (x + w / 2 - R.x) * mid, right - half));
    return G.map(G.parse(g.d), (u, v) => G.print(R, at + (u - (bx0 + bx1) / 2) * k, a2 - v / 710 * (a2 - a1)));
  };
  // a pane as it stands: round at the top, straight on the floor
  G.pane = ({ x, w, h }, base, r = 8) => `M${f(x)} ${f(base)}v${f(r - h)}a${r} ${r} 0 0 1 ${r} ${-r}h${f(w - 2 * r)}a${r} ${r} 0 0 1 ${r} ${r}v${f(h - r)}z`;
  // how far down the floor the light of a point y px up a pane falls
  G.reach = (R, y) => { const k = Math.min(.97, y / R.e); return R.phi * k / (1 - k); };

  // a word or a single big letter as one outline: {d, b: [x0, y0, x1, y1]}
  const made = {};
  G.text = (text, big) => made[(big ? "!" : "") + text] ||= (() => {
    const from = big ? LETTERS.big : LETTERS; let x = 0, d = "", x0 = 1e9, x1 = 0;
    for (const ch of text) {
      const [adv, one] = from[ch] || LETTERS[" "];
      for (const c of G.parse(one)) { d += c[0]; for (let i = 1; i < c.length; i += 2) { const u = c[i] + x; x0 = Math.min(x0, u); x1 = Math.max(x1, u); d += (i > 1 ? " " : "") + u + " " + c[i + 1]; } }
      x += adv;
    }
    return { d, b: [x0, 0, x1, 710] };
  })();

  // the opening: five panes, their words, the sun's resting place
  const NAME = [["A", "Artificial", "blue"], ["L", "Logic and", "orange"], ["I", "Intelligence", "aqua"], ["C", "Computation", "yellow"], ["E", "Engine", "violet"]];
  G.hero = (W, H) => {
    const S = W < 900
      ? { base: H * .555, phi: H * .4, sunX: W < 700 ? W * .14 : W * .08, sunY: H * .1, x: 20, row: W * .72, gap: .1, tall: 1.75, a1: 14, low: H * .36, right: W - 12, fill: .64 }
      : { base: H * .54, phi: H * .34, sunX: Math.max(58, W * .045), sunY: H * .1, x: W * .045, row: W * .555, gap: .07, tall: Math.min(1.62, H * .36 / (W * .555 / 5.28)), a1: H * .03, low: H * .4, right: W - 40, fill: .74 };
    if (W < 900) S.tall = Math.min(S.tall, Math.max(1.1, (S.base - (W < 700 ? 300 : 370)) / (S.row / 5.4)));    // never up to the button above
    S.base = Math.round(S.base); S.phi = Math.round(S.phi);
    const w = S.row / (5 + 4 * S.gap), pitch = w * (1 + S.gap), h = w * S.tall, e = S.base - S.phi - S.sunY, R = { x: S.sunX, e, phi: S.phi };
    const panes = NAME.map(([l, word, tint], i) => {
      const x = S.x + i * pitch, g = G.text(l, true), k = Math.min(w * .8 / 713, h * .8 / 742), gw = (g.b[2] - g.b[0]) * k, ox = x + (w - gw) / 2 - g.b[0] * k, oy = S.base - h * .5 + 355 * k;
      return { x, w, h, tint, letter: G.path(G.map(G.parse(g.d), (u, v) => [ox + u * k, oy - v * k])), word: G.word(G.text(word), R, { x, w, a1: S.a1, low: S.low, right: S.right, fill: S.fill }) };
    });
    return { ...S, W, H, w, h, panes, sun: { x: S.sunX, y: S.sunY, e }, horizon: S.base - S.phi };
  };
  window.Geometry = G;
})();
