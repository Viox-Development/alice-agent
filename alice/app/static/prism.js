"use strict";
/* Prism, what the desktop (lumiere.js) and the phone (dm-create.js) share: the six kinds ALICE can make, their pictures,
   the types of the files she made, how a list of them is filtered and sorted, and a card's look into the file itself.

   A kind's picture is a pane of coloured glass. ALICE's light stands behind it, so the pane lies again on the floor, in its
   own colour: the same drawing, mirrored and slanted by the svg (<use>), fading out. prism.css colours them by data-tint. */

/* pure:start (tests run this part in node) */
// label, what the task is called, the line under the name (its tooltip), the box's example, its tint
const PR_KINDS = {
  doc: { label: () => _("Document"), ask: () => _("Make a document"), hint: () => _("A report, a letter or notes, ready to share"), eg: () => _("A letter to the landlord about the heating"), tint: "blue", icon: "file-text" },
  site: { label: () => _("Web page"), ask: () => _("Make a web page"), hint: () => _("One page that opens in any browser"), eg: () => _("A menu page for a small café"), tint: "orange", icon: "globe" },
  sheet: { label: () => _("Spreadsheet"), ask: () => _("Make a spreadsheet"), hint: () => _("Rows and sums, ready for Excel"), eg: () => _("December's invoices, added up by type"), tint: "aqua", icon: "table" },
  deck: { label: () => _("Presentation"), ask: () => _("Make a presentation"), hint: () => _("Slides that tell one story"), eg: () => _("Network security in five slides"), tint: "yellow", icon: "presentation" },
  data: { label: () => _("Chart"), ask: () => _("Make a data analysis"), hint: () => _("Charts and findings from your numbers"), eg: () => _("How the test times changed this month"), tint: "violet", icon: "chart-line" },
  design: { label: () => _("Design"), ask: () => _("Make a design"), hint: () => _("A poster, a logo or a mockup"), eg: () => _("A poster for the school club"), tint: "pink", icon: "palette" },
};
// what the box says: the kind's own example, or a whole sentence that shows what can be asked
function prExample(kind, short) {
  if (PR_KINDS[kind]) return PR_KINDS[kind].eg();
  return short ? _("Make me a spreadsheet…") : _("Make me a spreadsheet with December's invoices in it");
}
// a file's type, for its colour, its line and the type filter; the first match wins
// [key, name pattern, the filter's label, tint, one file's label]
const PR_TYPES = [
  ["image", /\.(png|jpe?g|gif|webp|bmp|svg|avif)$/i, () => _("Images"), "green", () => _("Image")],
  ["pdf", /\.pdf$/i, () => "PDF", "red", () => "PDF"],
  ["page", /\.(html?|xhtml)$/i, () => _("Web page"), "orange", () => _("Web page")],
  ["sheet", /\.(xlsx?|csv|tsv|ods)$/i, () => _("Spreadsheets"), "aqua", () => _("Spreadsheet")],
  ["deck", /\.(pptx?|odp|key)$/i, () => _("Presentation"), "yellow", () => _("Presentation")],
  ["doc", /\.(docx?|odt|rtf|md|markdown|txt)$/i, () => _("Documents"), "blue", () => _("Document")],
  ["media", /\.(mp3|wav|ogg|flac|m4a|mp4|mkv|webm|mov)$/i, () => _("Media"), "pink", () => _("Media")],
  ["archive", /\.(zip|7z|rar|tar|gz|tgz)$/i, () => _("Compressed file"), "gray", () => _("Compressed file")],
];
function prType(name) {
  for (const [key, rx] of PR_TYPES) if (rx.test(name || "")) return key;
  return "other";
}
function prTypeLabel(key) {
  const t = PR_TYPES.find((x) => x[0] === key);
  return t ? t[2]() : _("Other");
}
function prFileLabel(key) {
  const t = PR_TYPES.find((x) => x[0] === key);
  return t ? t[4]() : _("File");
}
function prTint(key) {
  const t = PR_TYPES.find((x) => x[0] === key);
  return t ? t[3] : "gray";
}
function prExt(name) {
  const i = String(name || "").lastIndexOf(".");
  return i > 0 ? name.slice(i + 1, i + 5).toUpperCase() : "";
}
// the files the list shows: filtered by type and by the search words, then sorted
function prView(rows, opts) {
  const o = opts || {};
  const words = String(o.q || "").toLowerCase().split(/\s+/).filter(Boolean);
  let out = (rows || []).filter((r) => (!o.type || o.type === "all" || prType(r.name) === o.type)
    && words.every((w) => String(r.name || "").toLowerCase().includes(w)));
  if (o.sort === "name") out = out.slice().sort((a, b) => String(a.name).localeCompare(String(b.name), undefined, { numeric: true, sensitivity: "base" }));
  else if (o.sort === "size") out = out.slice().sort((a, b) => (b.size || 0) - (a.size || 0));
  else out = out.slice().sort((a, b) => (b.ts || 0) - (a.ts || 0));
  return out;
}
// the types the filter offers: only the ones there are files of, in PR_TYPES order
function prTypesIn(rows) {
  const have = new Set((rows || []).map((r) => prType(r.name)));
  return [...PR_TYPES.map((t) => t[0]), "other"].filter((k) => have.has(k));
}
// a comma, semicolon or tab separated text as rows of cells: enough for a small look. A separator inside quotes is text.
function prCells(text, name, rows, cols) {
  const lines = String(text || "").split(/\r?\n/).filter((l) => l.trim()).slice(0, rows);
  const bare = (lines[0] || "").replace(/"[^"]*"/g, "");
  const sep = /\.tsv$/i.test(name || "") ? "\t" : bare.split(";").length > bare.split(",").length ? ";" : ",";
  return lines.map((l) => {
    const out = [""];
    let quoted = false;
    for (const c of l) {
      if (c === '"') quoted = !quoted;
      else if (c === sep && !quoted) out.push("");
      else out[out.length - 1] += c;
    }
    return out.slice(0, cols).map((c) => c.trim());
  });
}
/* pure:end */

/* ------------------------------------------------------------------ the pictures */
const prBar = (x, y, w, h, o) => `<rect x="${x}" y="${y}" width="${w}" height="${h}" rx="${h / 2}"${o ? ` opacity="${o}"` : ""}/>`;
const PR_GLASS = {
  doc: `<rect x="38" y="8" width="46" height="60" rx="6" opacity=".26"/>${prBar(46, 18, 20, 5)}${prBar(46, 30, 30, 3.5, .6)}${prBar(46, 38, 30, 3.5, .6)}${prBar(46, 46, 24, 3.5, .6)}${prBar(46, 54, 28, 3.5, .6)}`,
  site: `<path d="M24 26v36a6 6 0 0 0 6 6h60a6 6 0 0 0 6-6V26z" opacity=".26"/><path d="M30 14h60a6 6 0 0 1 6 6v4H24v-4a6 6 0 0 1 6-6z"/><rect x="32" y="33" width="26" height="27" rx="4" opacity=".6"/>${prBar(65, 35, 23, 4, .6)}${prBar(65, 44, 18, 4, .6)}${prBar(65, 53, 13, 7)}`,
  sheet: [0, 1, 2, 3].map((r) => [0, 1, 2].map((c) => `<rect x="${24 + c * 25}" y="${12 + r * 14.5}" width="22" height="12" rx="3" opacity="${r === 0 ? 1 : r === 3 && c === 2 ? .8 : c === 0 ? .5 : .26}"/>`).join("")).join(""),
  deck: `<rect x="22" y="12" width="76" height="44" rx="6" opacity=".26"/>${prBar(31, 22, 30, 5)}${prBar(31, 33, 22, 3.5, .6)}${prBar(31, 41, 26, 3.5, .6)}<circle cx="79" cy="34" r="10" opacity=".6"/><path d="M58 56h4v9h-4z" opacity=".6"/>${prBar(44, 65, 32, 3.5)}`,
  data: `<rect x="26" y="42" width="14" height="26" rx="4" opacity=".3"/><rect x="44" y="30" width="14" height="38" rx="4" opacity=".5"/><rect x="62" y="36" width="14" height="32" rx="4" opacity=".7"/><rect x="80" y="12" width="14" height="56" rx="4"/>`,
  design: '<circle cx="49" cy="33" r="21" opacity=".45"/><path d="M72 18 97 64a3 3 0 0 1-2.6 4H49.6A3 3 0 0 1 47 64z" opacity=".6"/>',
};
let prArtN = 0;
function prArt(kind) {
  const id = "pr" + ++prArtN;  // each picture has its own names: a hidden page's gradient would leave another without light
  const box = el("span", "pr-art");
  box.setAttribute("aria-hidden", "true");
  box.innerHTML = `<svg viewBox="0 0 120 104"><defs><linearGradient id="${id}f" x1="0" y1="70" x2="0" y2="102" gradientUnits="userSpaceOnUse"><stop stop-color="#fff" stop-opacity=".62"/><stop offset="1" stop-color="#fff" stop-opacity="0"/></linearGradient>`
    + `<mask id="${id}m" maskUnits="userSpaceOnUse" x="-60" y="68" width="240" height="40"><rect x="-60" y="68" width="240" height="40" fill="url(#${id}f)"/></mask></defs>`
    + `<g class="pr-floor" mask="url(#${id}m)"><use href="#${id}g" transform="matrix(1 0 -.62 -.56 43 107)"/></g><g class="pr-pane" id="${id}g">${PR_GLASS[kind] || ""}</g></svg>`;
  return box;
}
// the six, as buttons that put their kind in the box; pick(kind) says what a press does
function prKindsRow(row, pick) {
  Object.entries(PR_KINDS).forEach(([key, k], i) => {
    const b = el("button", "pr-kind");
    b.type = "button";
    b.dataset.kind = key;
    b.dataset.tint = k.tint;
    b.style.setProperty("--i", i);
    b.title = k.hint();
    b.setAttribute("aria-pressed", "false");
    b.append(prArt(key), el("span", "pr-kind-t", k.label()));
    b.addEventListener("click", () => pick(key));
    row.appendChild(b);
  });
}
function prMarkKind(row, kind) {
  for (const b of row.querySelectorAll("[data-kind]")) b.setAttribute("aria-pressed", String(b.dataset.kind === kind));
  row.classList.toggle("has-pick", !!kind);
}

/* ------------------------------------------------------------------ a look into the file */
// Read once per file version (path + time), and only when its card is seen: a long list costs nothing until it is scrolled.
const PR_LOOKS = new Map();
const PR_LOOK_INTO = /\.(png|jpe?g|gif|webp|bmp|svg|md|markdown|txt|log|csv|tsv|html?|docx|xlsx|pptx)$/i;
const PR_TAGS = { ALLOWED_TAGS: ["h1", "h2", "h3", "h4", "p", "strong", "em", "ul", "ol", "li", "table", "thead", "tbody", "tr", "td", "th", "section", "code", "pre", "blockquote", "hr", "br"], ALLOWED_ATTR: [] };
function prSheet(r, name) {
  const s = el("span", "pr-sheet");
  s.inert = true;
  if (r.kind === "office") s.innerHTML = DOMPurify.sanitize(r.html || "", PR_TAGS);
  else if (r.kind === "markdown") s.innerHTML = DOMPurify.sanitize(marked.parse((r.text || "").slice(0, 1500)), PR_TAGS);
  else if (/\.[ct]sv$/i.test(name)) {
    const t = el("table");
    for (const row of prCells(r.text, name, 9, 4)) { const tr = el("tr"); for (const c of row) tr.appendChild(el("td", "", c)); t.appendChild(tr); }
    s.appendChild(t);
  } else if (r.kind === "html") {
    // the page itself, small: no scripts run in it and it can't reach ALICE
    const f = el("iframe");
    f.setAttribute("sandbox", "");
    f.tabIndex = -1;
    f.setAttribute("aria-hidden", "true");
    f.srcdoc = r.text || "";
    s.classList.add("is-page");
    s.appendChild(f);
  } else { s.classList.add("is-plain"); s.textContent = (r.text || "").slice(0, 900); }
  return s;
}
// what stands there until the look has come, and for a file there is no look into: what kind of thing it is, drawn
const PR_TYPE_ART = { image: "design", pdf: "doc", page: "site", sheet: "sheet", deck: "deck", doc: "doc" };
function prLook(f) {
  const box = el("span", "pr-look"), type = prType(f.name), mark = el("span", "pr-mark");
  box.dataset.tint = prTint(type);
  if (PR_TYPE_ART[type]) mark.appendChild(prArt(PR_TYPE_ART[type]));
  mark.appendChild(el("span", "pr-ext", prExt(f.name) || "·"));
  box.appendChild(mark);
  box._file = f;
  return box;
}
function prFill(box) {
  const f = box._file;
  if (!f || box.dataset.seen || !PR_LOOK_INTO.test(f.name)) return;
  box.dataset.seen = "1";
  const key = `${f.path}|${f.ts}`;
  if (!PR_LOOKS.has(key)) {
    const p = Promise.resolve(api("/api/file_preview?path=" + encodeURIComponent(f.path))).catch(() => null).then((r) => {
      if (!r || !r.ok) PR_LOOKS.delete(key);  // not reachable now: the next opening asks again
      return r;
    });
    PR_LOOKS.set(key, p);
    if (PR_LOOKS.size > 60) PR_LOOKS.delete(PR_LOOKS.keys().next().value);  // a picture is kept whole: only the newest few dozen
  }
  PR_LOOKS.get(key).then((r) => {
    if (!r || !r.ok) return;
    if (r.kind === "image") {
      const i = el("img");
      i.alt = "";
      i.src = `data:${r.mime};base64,${r.b64}`;
      box.replaceChildren(i);
    } else if (r.kind === "pdf") return;
    else box.replaceChildren(prSheet(r, f.name));
    box.classList.add("is-in");
  });
}
let prSeen = null;
function prWatch(list, root) {
  if (prSeen) prSeen.disconnect();
  const all = list.querySelectorAll(".pr-look");
  if (!("IntersectionObserver" in window)) { all.forEach(prFill); return; }
  prSeen = new IntersectionObserver((es) => {
    for (const e of es) if (e.isIntersecting) { prSeen.unobserve(e.target); prFill(e.target); }
  }, { root, rootMargin: "240px 0px" });
  all.forEach((b) => prSeen.observe(b));
}
// "Spreadsheet · 2 min ago · 8.2 KB"; the time is its own piece, so that it can be brought up to date
function prLine(f, ago, size) {
  const line = el("small", "lu-cut");
  line.append(document.createTextNode(prFileLabel(prType(f.name))));
  if (f.ts) {
    const t = el("span", "pr-ago", ago(f.ts));
    t.dataset.ts = f.ts;
    line.append(document.createTextNode(" · "), t);
  }
  line.append(el("span", "pr-size", " · " + size(f.size || 0)));
  return line;
}
// how the user last looked at the files; the desktop and the phone page keep it each in its own browser
const PR_VIEW = { sort: "recent", view: "grid" };
try {
  const saved = JSON.parse(localStorage.getItem("alice-create-view") || "{}");
  if (["recent", "name", "size"].includes(saved.sort)) PR_VIEW.sort = saved.sort;
  if (["list", "grid"].includes(saved.view)) PR_VIEW.view = saved.view;
} catch (e) { /* a private window or an old value */ }
function prKeepView() {
  try { localStorage.setItem("alice-create-view", JSON.stringify(PR_VIEW)); } catch (e) { /* a private window */ }
}
