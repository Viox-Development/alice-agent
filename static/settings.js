/* ALICE Atelier: the desktop Settings window, in the design language (atelier.css, docs/DESIGN.md).
   ui.js builds every settings page with setRow() and segmented() into a ".set-pane"; this file gives those two their
   Atelier form (a row in a rounded group, a segmented control with a sliding thumb, an on/off pair as a switch), puts
   the page into the window with a tinted head, and draws the window's own list of pages and its search. What a page
   reads and saves is ui.js's; nothing here changes a setting's value. */

// The window's list: four groups, each page with its own tint and icon.
const ST_GROUPS = [
  ["ALICE", ["general", "models", "voice", "tools", "assistant", "keys"]],
  [_("Automations"), ["auto", "notes", "logs"]],
  [_("Connections"), ["connect", "apikeys", "account"]],
  [_("System"), ["health", "system", "setup", "usage"]],
];
const ST_TINT = {
  general: "blue", models: "violet", voice: "pink", tools: "orange", assistant: "green", keys: "gray",
  auto: "yellow", notes: "yellow", logs: "gray", connect: "blue", apikeys: "yellow", account: "aqua",
  health: "green", system: "gray", setup: "blue", usage: "aqua",
};
// Pages whose icon in SETTINGS_TABS is another page's too get one of their own here.
const ST_ICON = { account: IC.unlock, usage: IC.clock };
const ST = { tab: "general" };

function stIcon(paths, tint) {
  const ic = el("span", "at-ic");
  if (tint) ic.dataset.tint = tint;
  ic.appendChild(svg(paths, "at-i"));
  return ic;
}

/* ================================================================== controls */
function stSwitch(on, onPick) {
  const sw = el("button", "at-switch");
  sw.type = "button";
  sw.setAttribute("role", "switch");
  sw.setAttribute("aria-checked", String(!!on));
  sw.addEventListener("click", () => {
    const v = sw.getAttribute("aria-checked") !== "true";
    sw.setAttribute("aria-checked", String(v));
    onPick(v);
  });
  return sw;
}
function stThumb(seg) {
  const th = seg.querySelector(".at-seg-th");
  const on = seg.querySelector('[aria-checked="true"]');
  if (!th) return;
  if (!on || !on.offsetWidth) { th.style.visibility = "hidden"; return; }
  th.style.width = on.offsetWidth + "px";
  th.style.transform = `translateX(${on.offsetLeft}px)`;
  th.style.visibility = "";
}
// Two choices that are On and Off ("1"/"0" or true/false) are a switch; anything else is a segmented control.
function segmented(options, value, onPick) {
  const keys = options.map(([k]) => String(k)).sort().join(",");
  if (options.length === 2 && (keys === "0,1" || keys === "false,true")) {
    const yes = options.find(([k]) => String(k) === "1" || k === true)[0];
    const no = options.find(([k]) => k !== yes)[0];
    return stSwitch(String(value) === String(yes), (v) => onPick(v ? yes : no));
  }
  const seg = el("div", "at-seg has-thumb");
  seg.setAttribute("role", "radiogroup");
  seg.appendChild(el("span", "at-seg-th"));
  const opts = [];
  const pick = (o, k, focus) => {
    for (const x of opts) { x.setAttribute("aria-checked", String(x === o)); x.tabIndex = x === o ? 0 : -1; }
    if (focus) o.focus();
    stThumb(seg);
    onPick(k);
  };
  for (const [k, label] of options) {
    const o = el("button", "at-seg-o", label);
    o.type = "button";
    o.setAttribute("role", "radio");
    const on = String(k) === String(value);
    o.setAttribute("aria-checked", String(on));
    o.tabIndex = on ? 0 : -1;
    o.addEventListener("click", () => { if (o.getAttribute("aria-checked") !== "true") pick(o, k); });
    o.addEventListener("keydown", (e) => {
      const step = { ArrowRight: 1, ArrowDown: 1, ArrowLeft: -1, ArrowUp: -1 }[e.key];
      if (!step) return;
      e.preventDefault();
      const i = (opts.indexOf(o) + step + opts.length) % opts.length;
      pick(opts[i], options[i][0], true);
    });
    opts.push(o);
    seg.appendChild(o);
  }
  if (!opts.some((o) => o.tabIndex === 0) && opts[0]) opts[0].tabIndex = 0;
  requestAnimationFrame(() => stThumb(seg));
  return seg;
}
/* A choice of round numbers with room for one of your own (#1095): the presets as a segmented control, a last
   "Custom" option, and a number field that shows beside it while the value is not one of the presets. A number
   outside min..max is not saved; the field says why. */
function stChoice(options, value, onPick, o) {
  const wrap = el("div", "st-choice");
  let current = String(value);
  const field = el("input", "at-field st-num");
  field.type = "number";
  field.inputMode = "numeric";
  field.min = String(o.min);
  field.max = String(o.max);
  field.step = "1";
  field.placeholder = _("{min} to {max}", { min: o.min, max: o.max });
  field.setAttribute("aria-label", _("{name}: your own value", { name: o.label }));
  const preset = (v) => options.some(([k]) => String(k) === v);
  const draw = () => {
    const custom = !preset(current);
    const seg = segmented([...options, ["custom", _("Custom")]], custom ? "custom" : current, (k) => {
      if (k === "custom") { field.hidden = false; field.value = preset(current) ? "" : current; return; }
      field.hidden = true;
      field.removeAttribute("aria-invalid");
      current = String(k);
      onPick(current);
    });
    seg.setAttribute("aria-label", o.label);
    field.hidden = !custom;
    field.value = custom ? current : "";
    wrap.replaceChildren(seg, field);
  };
  const commit = () => {
    const raw = field.value.trim();
    if (!raw) { field.removeAttribute("aria-invalid"); if (preset(current)) draw(); return; }
    const n = Number(raw);
    if (!Number.isInteger(n) || n < o.min || n > o.max) {
      field.setAttribute("aria-invalid", "true");
      field.title = _("Enter a whole number from {min} to {max}", { min: o.min, max: o.max });
      return;
    }
    field.removeAttribute("aria-invalid");
    field.title = "";
    if (String(n) === current) return;
    current = String(n);
    onPick(current);
    if (preset(current)) draw();
  };
  field.addEventListener("change", commit);
  field.addEventListener("keydown", (e) => { if (e.key === "Enter") { e.preventDefault(); commit(); } });
  draw();
  return wrap;
}
function setRow(title, sub, control) {
  const r = el("div", "at-row");
  r.dataset.settingsRow = "";
  const t = el("div", "at-row-t");
  t.appendChild(el("b", "", title));
  if (sub) t.appendChild(el("small", "", sub));
  r.appendChild(t);
  if (control) {
    // A switch or field whose only label is the row's title: screen readers read it as just "switch" (#548).
    if (!control.hasAttribute("aria-label") && !control.hasAttribute("aria-labelledby")
        && control.matches('[role="switch"], [role="radiogroup"], input, select, textarea')) control.setAttribute("aria-label", title);
    const c = el("div", "at-row-c");
    c.appendChild(control);
    // a text field or a long list of choices goes under the title instead of beside it
    if (control.matches('textarea, input:not([type="checkbox"]):not([type="radio"])')) r.classList.add("is-stack");
    r.appendChild(c);
  }
  return r;
}

/* ================================================================== a page in the window */
// Rows that follow one another share one rounded group; the page's heading and first line become its tinted head.
function stShape(pane, tab, title) {
  let group = null;
  for (const n of [...pane.children]) {
    if (n.matches("[data-settings-row]")) {
      if (!group) { group = el("div", "at-group"); n.before(group); }
      group.appendChild(n);
    } else group = null;
  }
  const head = el("header", "at-hero st-head");
  head.dataset.tint = ST_TINT[tab] || "gray";
  const labels = Object.fromEntries(SETTINGS_TABS.map(([k, , i]) => [k, i]));
  const h = el("h2", "at-display", title);
  h.id = "setTitle";
  const words = el("div", "st-head-t");
  words.appendChild(h);
  const lead = pane.firstElementChild;
  if (lead && lead.tagName === "P" && !lead.className) { lead.classList.add("at-hero-p"); words.appendChild(lead); }
  head.append(stIcon(ST_ICON[tab] || labels[tab] || IC.gear), words);
  pane.prepend(head);
}
function stNav(tab) {
  const labels = Object.fromEntries(SETTINGS_TABS.map(([k, l, i]) => [k, [l, ST_ICON[k] || i]]));
  const nav = $("#setNav");
  nav.replaceChildren();
  for (const [name, tabs] of ST_GROUPS) {
    const list = tabs.filter((k) => labels[k]);
    if (!list.length) continue;
    const box = el("div", "st-navg");
    box.setAttribute("role", "group");
    const h = el("div", "st-navh", name);
    h.id = "stNav-" + list[0];
    box.setAttribute("aria-labelledby", h.id);
    box.appendChild(h);
    for (const k of list) {
      const b = el("button", "st-nav");
      b.type = "button";
      b.dataset.tab = k;
      if (k === tab) b.setAttribute("aria-current", "page");
      b.append(stIcon(labels[k][1], ST_TINT[k]), el("span", "st-nav-l", labels[k][0]));
      b.addEventListener("click", () => { if (k !== ST.tab) showSettings(k); });
      box.appendChild(b);
    }
    nav.appendChild(box);
  }
}

const stShowPage = showSettings;
showSettings = async function (tab) {  // eslint-disable-line no-func-assign
  tab = tab || "general";
  ST.tab = tab;
  const back = DUET.lastSec || "chat";
  const layer = $("#setLayer");
  // opened again while it was still closing: it stays, and counts as just opened
  const wasOpen = !layer.hidden && !layer.classList.contains("is-leaving");
  atStay(layer);
  if (!wasOpen) ST.shown = "";
  // The window and the page's place in the list show at once; the page itself follows once its data has come (a slow
  // page used to keep the whole window from opening). A click on another page meanwhile wins over this one.
  stNav(tab);
  if (!wasOpen) {
    const wait = el("div", "st-page st-wait");
    wait.setAttribute("aria-busy", "true");
    for (const h of [64, 56, 56, 56]) { const b = el("div", "at-skel"); b.style.height = h + "px"; wait.appendChild(b); }
    $("#setRows").replaceChildren(wait);
    $("#setLayer").hidden = false;
    $("#setDlg").focus({ preventScroll: true });
  }
  await stShowPage(tab);
  if (ST.tab !== tab) { goSection(back); return; }
  const pane = $("#pageView .set-pane");
  const rows = $("#setRows");
  rows.replaceChildren();
  if (pane) {
    const tabs = pane.querySelector(".page-tabs");
    if (tabs) tabs.remove();
    const h2 = pane.querySelector(":scope > h2");
    const title = h2 ? h2.textContent : "";
    if (h2) h2.remove();
    pane.classList.add("st-page");
    stShape(pane, tab, title);
    rows.appendChild(pane);
    // a page that wasn't on screen comes in with its head first and its groups after it; the same page redrawn
    // (after a change in it) stays still
    if (ST.shown !== tab) { pane.classList.add("at-stagger"); atEnter(pane); }
    ST.shown = tab;
  }
  rows.scrollTop = 0;
  // the page under the window stays what it was
  goSection(back);
  stNav(tab);
  stFilter();
  $("#setLayer").hidden = false;
  requestAnimationFrame(() => rows.querySelectorAll(".at-seg").forEach(stThumb));
};
// The search narrows the list of pages and the open page's rows.
function stFilter() {
  const q = ($("#setSearch").value || "").trim().toLocaleLowerCase(ALICE_LOCALE);
  const has = (n) => !q || n.textContent.toLocaleLowerCase(ALICE_LOCALE).includes(q);
  for (const g of $("#setNav").children) {
    let any = false;
    for (const b of g.querySelectorAll(".st-nav")) { b.hidden = !has(b); any = any || !b.hidden; }
    g.hidden = !any;
  }
  for (const r of $("#setRows").querySelectorAll("[data-settings-row]")) r.hidden = !has(r);
  for (const g of $("#setRows").querySelectorAll(".at-group")) g.hidden = !!q && !g.querySelector("[data-settings-row]:not([hidden])");
}
// the window settles away (settings.css, is-leaving) rather than vanishing
function closeSettingsWindow() {
  const layer = $("#setLayer");
  atLeave(layer, () => { layer.hidden = true; });
}

(() => {
  // ✕, Escape and a click on the dimmed page close the window.
  $("#setClose").addEventListener("click", closeSettingsWindow);
  $("#setSearch").addEventListener("input", stFilter);
  $("#setLayer").addEventListener("mousedown", (e) => { if (!e.target.closest("#setDlg")) closeSettingsWindow(); });
  document.addEventListener("keydown", (e) => {
    if (e.key === "Escape" && !$("#setLayer").hidden && !$("#setLayer").classList.contains("is-leaving") && $("#overlay").hidden && $("#menu").hidden) { e.stopPropagation(); closeSettingsWindow(); }
  }, true);
  addEventListener("resize", () => { if (!$("#setLayer").hidden) $("#setRows").querySelectorAll(".at-seg").forEach(stThumb); });
})();
