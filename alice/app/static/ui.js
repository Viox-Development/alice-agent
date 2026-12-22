"use strict";

/* ALICE — menus, windows, side panel, command palette, settings and the input box.
   Plain (non-module) scripts: they all share one scope and load in index.html's order
   (app.js → projects.js → ui.js → main.js). Code that runs at load time uses only the earlier files. */

/* ==================================================================== menus */
function openMenu(anchor, build, align, below) {
  const m = $("#menu"), wasOpen = !m.hidden;
  m.replaceChildren();
  build(m);
  m.style.maxHeight = "";
  m.hidden = false;
  const scale = uiZoom();
  // A command (/model) or a redraw can open a menu whose button isn't on screen: it opens at the composer then, not in
  // the window's corner. An open menu that is drawn again stays where it is.
  let box = anchor.getBoundingClientRect();
  if (box.left === box.right && box.top === box.bottom) box = (wasOpen && m._box) || $("#composer").getBoundingClientRect();
  m._box = box;
  // getBoundingClientRect gives screen (scaled) pixels; the menu is in zoomLayer's logical coordinates.
  const r = { top: box.top / scale, bottom: box.bottom / scale, left: box.left / scale, right: box.right / scale };
  const vh = window.innerHeight / scale, vw = window.innerWidth / scale;
  // A list too long for either side takes the side with more room and scrolls there, next to what opened it,
  // instead of covering it from the window's top edge to its bottom one.
  const up = r.top - 14, down = vh - r.bottom - 14, room = Math.max(up, down);
  const long = m.offsetHeight > room && room >= 200;
  if (long) m.style.maxHeight = room + "px";
  const mh = m.offsetHeight, mw = m.offsetWidth;
  let top = below ? r.bottom + 4 : r.top - mh - 6;
  if (below && top + mh > vh - 8) top = r.top - mh - 4;
  if (top < 8) top = r.bottom + 6;
  if (top + mh > vh - 8) top = Math.max(8, vh - mh - 8);
  if (long) top = down >= up ? r.bottom + 6 : r.top - mh - 6;
  let left = align === "right" ? r.right - mw : r.left;
  left = Math.max(8, Math.min(left, vw - mw - 8));
  m.style.top = top + "px";
  m.style.left = left + "px";
}
function closeMenu() { $("#menu").hidden = true; }
function menuItem(m, icon, title, sub, onClick, checked) {
  const b = el("button", "mi");
  if (icon) b.appendChild(svg(icon));
  const t = el("span", "mt");
  t.appendChild(el("b", "", title));
  if (sub) t.appendChild(el("small", "", sub));
  b.appendChild(t);
  if (checked) b.appendChild(svg(IC.check, "check"));
  b.addEventListener("click", () => { closeMenu(); onClick(); });
  m.appendChild(b);
}
document.addEventListener("mousedown", (e) => {
  if (!$("#menu").hidden && !e.target.closest("#menu") && !e.target.closest(".c-btn") && !e.target.closest(".user-chip")) closeMenu();
});

function modeMenu() {
  openMenu($("#modeBtn"), (m) => {
    m.appendChild(el("div", "menu-title", _("Permission mode")));
    for (const [k, [label, sub, icon]] of Object.entries(MODES)) {
      menuItem(m, icon, label, sub, () => setMode(k), S.status.mode === k);
    }
  });
}
async function setMode(mode) { applyStatus(await api("/api/mode", { mode })); }
function cycleMode() {
  const keys = Object.keys(MODES);
  setMode(keys[(keys.indexOf(S.status.mode) + 1) % keys.length]);
}

const THINK = {
  off: [_("Off"), _("Answers right away without thinking")],
  low: [_("Low"), _("Quick, for simple tasks")],
  medium: [_("Medium"), _("Balanced: for everyday work")],
  high: [_("High"), _("Thinks through hard tasks")],
  xhigh: [_("Extra high"), _("For long, difficult work")],
  max: [_("Max"), _("No limit: the slowest, for the hardest problems")],
  default: [_("Auto"), _("The model's own setting")],
};
// Models that only support on/off (Qwen, GLM, Kimi...): off/on is shown instead of levels.
const THINK_BINARY = { off: [_("Off"), _("Answers right away without thinking")], high: [_("On"), _("Thinks before answering")],
  default: [_("Auto"), _("The model's own setting")] };
// Levels the selected model supports (the server gives them per model); all of them if unknown.
function thinkOptions(st) {
  st = st || S.status;
  const table = st.thinking_kind === "binary" ? THINK_BINARY : THINK;
  const levels = st.thinking_levels || Object.keys(THINK);
  return levels.filter((k) => table[k]).map((k) => [k, table[k]]);
}
function thinkLabel(st) {
  st = st || S.status;
  if (st.thinking_modes) return thinkSummary(st);
  const k = st.thinking_effective || st.thinking;
  const table = st.thinking_kind === "binary" ? THINK_BINARY : THINK;
  return table[k] || THINK[k] || null;
}
// Thinking and effort are two settings: whether the model thinks, and how much it spends.
const THINK_MODE = {
  off: [_("Off"), _("Answers right away without thinking")],
  auto: [_("Adaptive"), _("The model decides when to think")],
  on: [_("On"), _("Thinks before answering")],
  default: [_("Auto"), _("The model's own setting")],
};
// Is an effort sent with this mode? (On Claude effort also counts with thinking off.)
function effortApplies(st) {
  return (st.effort_levels || []).length > 0 && (st.thinking_mode !== "off" || !!st.effort_when_off);
}
// [label, description] of what the selected model really gets, e.g. "On · High".
function thinkSummary(st) {
  st = st || S.status;
  const modes = st.thinking_modes || [], efforts = st.effort_levels || [];
  if (!modes.length && !efforts.length) return [_("no thinking setting"), _("This model has no thinking setting")];
  const parts = [], subs = [];
  if (modes.length) {
    const m = THINK_MODE[st.thinking_mode] || THINK_MODE.default;
    parts.push(m[0]); subs.push(m[1]);
  }
  if (effortApplies(st) && st.effort && st.effort !== "default") {
    const e = THINK[st.effort] || [st.effort, ""];
    parts.push(e[0]); subs.push(e[1]);
  }
  if (!parts.length) parts.push(THINK.default[0]);
  return [parts.join(" · "), subs.join(" · ") || THINK.default[1]];
}
const ULTRA_TEXT = _("For big jobs ALICE writes workflows: many agents work in parallel and check each other, at any effort. Uses a lot of quota; on until ALICE restarts");
async function setUltracode(on) {
  applyStatus(await api("/api/ultracode", { on }));
  toast("Ultracode: " + (on ? _("On") : _("Off")));
}
function ultraRow(m) {
  m.appendChild(el("div", "menu-sep"));
  const row = el("div", "ultra-row" + (S.status.ultracode ? " on" : ""));
  const t = el("span", "mt");
  t.append(el("b", "", "Ultracode"), el("small", "", ULTRA_TEXT));
  row.append(t, switchEl(!!S.status.ultracode, "Ultracode", (on) => {
    row.classList.toggle("on", on);
    const sw = $(".switch", row);
    sw.classList.toggle("on", on); sw.setAttribute("aria-checked", on ? "true" : "false");
    setUltracode(on).then(() => { if (!$("#menu").hidden) thinkMenu(); });
  }));
  m.appendChild(row);
}
async function setThinking(level) {
  applyStatus(await api("/api/thinking", { level }));
  toast(_("Effort: {level}", { level: (thinkLabel() || THINK[level] || [level])[0] }));
}
// One axis at a time: { mode } or { effort }; the server keeps the other one.
async function setThinkAxis(body) {
  applyStatus(await api("/api/thinking", body));
  toast(_("Thinking: {level}", { level: thinkSummary()[0] }));
}

// Where the thinking setting shown comes from (reasoning_caps.py source values), and how it can be set by hand (#1227).
const THINK_SOURCE = {
  "probe": _("found with a few test requests"), "seen in answer": _("seen in its answers"),
  "server": _("read from the server"), "llama.cpp /props": _("read from the server"),
  "ollama /api/show": _("read from the server"), "openrouter catalog": _("read from the server"),
  "database": _("from ALICE's model table"), "manual": _("set by you"), "table": _("built in"),
};
const THINK_STYLES = [
  ["", _("Automatic"), _("What ALICE detected")],
  ["effort_none", _("Effort, none turns it off"), "reasoning_effort"],
  ["template_toggle", _("Chat template switch"), "chat_template_kwargs.enable_thinking"],
  ["thinking_type", _("Thinking type (DeepSeek, GLM)"), "thinking.type"],
  ["effort_low", _("Effort only, always thinks"), "reasoning_effort"],
  ["none", _("No thinking setting"), _("Send nothing")],
];
// Under the thinking menu: why it looks this way, where it comes from, and Detect again / Set by hand.
function thinkInfo(m, st) {
  if (st.thinking_checking) m.appendChild(el("div", "menu-note", _("Checking what this model supports…")));
  if (st.thinking_note) m.appendChild(el("div", "menu-note", st.thinking_note));
  const from = THINK_SOURCE[st.thinking_source];
  if (from) m.appendChild(el("div", "menu-note", _("Thinking setting: {source}", { source: from })));
  m.appendChild(el("div", "menu-sep"));
  menuItem(m, null, _("Detect again"), _("Look at this model's thinking setting again"), async () => {
    applyStatus(await api("/api/thinking/detect", {}));
    toast(_("Checking what this model supports…"));
  });
  menuItem(m, null, _("Set by hand"), _("When ALICE got this model wrong"), () => setTimeout(modelSettingsDialog, 0));
}
// Where a model's context window, tools and vision come from (reasoning_caps.info sources, #1227).
const INFO_SOURCE = {
  "manual": _("set by you"), "server": _("read from the server"), "database": _("from ALICE's model table"),
  "": _("the server's setting"),
};
/* "Set by hand" (#1227): everything ALICE detects about the chat's model, for when it got it wrong. Each field left on
   Automatic goes back to what is detected; what is set is written to config.toml as [models."provider:model"]. */
function modelSettingsDialog() {
  const st = S.status, info = st.model_info || {}, own = info.set || {};
  showDialog((d) => {
    const field = (label, node, hint) => {
      const w = el("label", "agp-field");
      w.append(el("span", "", label), node);
      if (hint) w.appendChild(el("small", "", hint));
      return w;
    };
    const select = (options, value) => {
      const s = el("select", "at-field");
      for (const [v, t] of options) { const o = el("option", "", t); o.value = v; s.appendChild(o); }
      s.value = value;
      return s;
    };
    const yesNo = (k) => select([["", _("Automatic ({value})", { value: info[k] ? _("yes") : _("no") })],
      ["true", _("Yes")], ["false", _("No")]], k in own ? String(own[k]) : "");
    const style = select(THINK_STYLES.map(([k, label]) => [k, label]), st.thinking_style || "");
    const ctx = el("input", "at-field");
    ctx.type = "number"; ctx.min = 1024; ctx.step = 1024; ctx.value = own.context || "";
    ctx.placeholder = _("Automatic ({n} tokens)", { n: (info.context || 0).toLocaleString(ALICE_LOCALE) });
    ctx.setAttribute("aria-label", _("Context window"));
    const tools = yesNo("tools"), vision = yesNo("vision");
    const from = (k) => _("Now: {source}", { source: INFO_SOURCE[info[k + "_source"] || ""] || info[k + "_source"] });
    const err = el("div", "note err");
    const row = el("div", "row");
    const no = el("button", "btn", _("Cancel"));
    const yes = el("button", "btn accent", _("Save"));
    no.addEventListener("click", closeDialog);
    yes.addEventListener("click", async () => {
      const bool = (s) => (s.value === "" ? null : s.value === "true");
      const settings = { thinking_style: style.value, context: ctx.value.trim() ? Number(ctx.value) : null,
        tools: bool(tools), vision: bool(vision) };
      yes.disabled = true;
      const r = await api("/api/model/settings", { settings });
      yes.disabled = false;
      if (!r || r.ok === false) { err.textContent = (r && r.error) || _("could not save"); return; }
      closeDialog();
      applyStatus(r);
      toast(_("Saved for {model}", { model: shortModel(st.model || "") }));
    });
    row.append(no, yes);
    d.append(el("h2", "", _("Set by hand")),
      el("p", "", _("For when ALICE got this model wrong. Automatic goes back to what ALICE detects.")),
      field(_("Thinking"), style, _("How the model takes its thinking setting")),
      field(_("Context window"), ctx, from("context")),
      field(_("Tools"), tools, from("tools")),
      field(_("Vision"), vision, from("vision")), err, row);
  });
}

/* Thinking menu: whether the model thinks (only the modes it supports), then the effort (a slider from fast to
   smart, only the levels it accepts). A part the model has no choice for is not shown. */
function thinkMenu() {
  openMenu($("#thinkBtn"), (m) => {
    const st = S.status;
    const modes = st.thinking_modes || [];
    const steps = (st.effort_levels || []).filter((k) => k !== "default" && THINK[k]).map((k) => [k, THINK[k]]);
    if (!modes.length && !steps.length) {
      m.appendChild(el("div", "menu-title", _("Effort")));
      m.appendChild(el("div", "menu-note", _("This model has no thinking setting; it works its own way.")));
      thinkInfo(m, st);
      return ultraRow(m);
    }
    const stored = String(st.thinking || "default");
    const [chosenMode, chosenEffort] = stored.includes("+") ? stored.split("+")
      : (THINK_MODE[stored] && stored !== "default" ? [stored, "default"] : ["default", THINK[stored] ? stored : "default"]);
    if (modes.length) {
      m.appendChild(el("div", "menu-title", _("Thinking mode")));
      for (const k of modes) {
        const [label, sub] = THINK_MODE[k] || [k, ""];
        const shown = k === "default" && THINK_MODE[st.thinking_mode] && st.thinking_mode !== "default"
          ? _("Default ({value})", { value: THINK_MODE[st.thinking_mode][0] }) : label;
        menuItem(m, null, shown, sub, () => setThinkAxis({ mode: k }), chosenMode === k);
      }
    }
    if (steps.length && effortApplies(st)) {
      if (modes.length) m.appendChild(el("div", "menu-sep"));
      const cur = st.effort || "default";
      if (steps.length < 3) {
        m.appendChild(el("div", "menu-title", _("Effort")));
        for (const [k, [label, sub]] of steps) menuItem(m, null, label, sub, () => setThinkAxis({ effort: k }), cur === k);
      } else {
        const at = steps.findIndex(([k]) => k === cur);
        const box = el("div", "effort");
        const head = el("div", "ef-head"), name = el("b"), desc = el("small", "ef-desc");
        head.append(el("span", "", _("Effort")), name);
        const track = el("div", "ef-track"), input = el("input");
        input.type = "range"; input.min = 0; input.max = steps.length - 1; input.step = 1;
        input.value = at < 0 ? Math.min(1, steps.length - 1) : at;
        input.setAttribute("aria-label", _("Effort"));
        const dots = el("div", "ef-dots");
        steps.forEach(() => dots.appendChild(el("i")));
        const show = (auto) => {
          const [, [label, sub]] = steps[+input.value];
          name.textContent = auto ? THINK.default[0] : label;
          desc.textContent = auto ? THINK.default[1] : sub;
          input.setAttribute("aria-valuetext", name.textContent);
          box.style.setProperty("--at", (+input.value / (steps.length - 1)) * 100 + "%");
          $$("i", dots).forEach((d, i) => d.classList.toggle("on", i <= +input.value));
        };
        input.addEventListener("input", () => show(false));
        input.addEventListener("change", () => setThinkAxis({ effort: steps[+input.value][0] }));
        track.append(dots, input);
        const ends = el("div", "ef-ends");
        ends.append(el("span", "", _("Faster")), el("span", "", _("Smarter")));
        box.append(head, track, ends, desc);
        m.appendChild(box);
        show(at < 0);
      }
      menuItem(m, null, THINK.default[0], THINK.default[1], () => setThinkAxis({ effort: "default" }), chosenEffort === "default");
    } else if (steps.length) {
      m.appendChild(el("div", "menu-note", _("Turn thinking on to choose an effort.")));
    }
    thinkInfo(m, st);
    ultraRow(m);
  }, "right");
}
let _modelsMenuCache = null;
async function modelMenu(anchor, full) {
  // If the model list is cached, open the menu at once (0ms).
  // Fetch fresh data with /api/models/all in the background.
  const render = (all) => {
    const provs = (all && all.providers) || [];
    const pinned = all ? all.pinned : (S.status.brain_pinned ? S.status.brain_chain[0] : null);
    openMenu(anchor instanceof Element ? anchor : $("#modelBtn"), (m) => {
      const all_ = full === true;
      let rest = 0;
      let find = null;
      if (all_) {
        find = el("input", "menu-find"); find.type = "search"; find.placeholder = _("Search models");
        find.setAttribute("aria-label", find.placeholder);
        m.appendChild(find);
      } else m.appendChild(el("div", "menu-title", _("Main model")));
      menuItem(m, IC.spark, _("Automatic"), _("The first suitable model in the chain; moves to the next at its limit"),
        () => pinModel("reset"), !pinned);
      // Grouped by provider; hidden providers/models and ones without a key don't show in the menu.
      for (const p of provs) {
        const open = p.enabled && !p.hidden ? p.models.filter((x) => !x.hidden && !x.twin && x.chat !== false) : [];
        const rows = all_ ? open : open.filter((x) => x.main !== false);
        rest += open.length - rows.length;
        if (open.length && !rows.length) continue;
        if (p.name === "chatgpt" && p.enabled && !p.hidden && !rows.length) {
          // signed in but no list yet: don't leave it blank, say why
          m.appendChild(el("div", "menu-title", "chatgpt"));
          menuItem(m, null, p.loading ? _("Reading the model list…") : _("Could not get the model list"),
            p.loading ? _("open the menu again in a few seconds") : (p.error || "").slice(0, 120) + _(" · you can add them by hand in Model keys and accounts"),
            () => showSettings("apikeys"));
          continue;
        }
        if (!rows.length && p.enabled && !p.hidden && p.error) {
          // Added but none of its models answer (quota, balance, permission): don't let it vanish silently, say why.
          m.appendChild(el("div", "menu-title", provLabel(p)));
          menuItem(m, null, _("The models aren't working"), p.error.slice(0, 160), () => showSettings("models"));
          continue;
        }
        if (!rows.length) continue;
        m.appendChild(el("div", "menu-title", provLabel(p) + (p.note ? _(" · limit {note}", { note: p.note }) : "")));
        for (const x of rows) {
          menuItem(m, null, all_ ? x.model : prettyModel(x.ref), x.ok ? "" : x.status, () => pinModel(x.ref), pinned === x.ref);
        }
      }
      if (find) {
        find.addEventListener("input", () => {
          const q = find.value.trim().toLowerCase();
          $$(".mi", m).forEach((b) => { b.hidden = !!q && !b.textContent.toLowerCase().includes(q); });
          $$(".menu-title", m).forEach((t) => { t.hidden = !!q; });
        });
        setTimeout(() => find.focus(), 0);
      }
      m.appendChild(el("div", "menu-sep"));
      if (rest) menuItem(m, null, _("More models ({n})", { n: rest }), "", () => modelMenu(anchor, true));
      menuItem(m, IC.list, _("Manage models"), _("Hide/show providers or models, see their status"), () => showSettings("models"));
    }, "right", anchor instanceof Element);
  };

  if (_modelsMenuCache) {
    render(_modelsMenuCache);
    api("/api/models/all").then((data) => { if (data) _modelsMenuCache = data; });
  } else {
    const all = await api("/api/models/all");
    if (all) _modelsMenuCache = all;
    render(all);
  }
}
async function hideModel(name, hidden, label) {
  const r = await api("/api/models/hide", { name, hidden });
  if (!r.ok) return toast(r.error || _("Could not save"));
  applyStatus(r);
  toast((hidden ? _("Hidden: {name}", { name: label || name }) : _("Shown: {name}", { name: label || name })));
}
// Settings → Models itself lives in settings-alice.js.
async function pinModel(ref, role = "brain") {
  await api("/api/model", { role, ref });
  await refreshStatus();
  toast(ref === "reset" ? _("Automatic model choice") : _("Model pinned: {model}", { model: shortModel(ref) }));
}

/* =================================================================== dialoglar */
let onDialogClose = null;
function showDialog(build) {
  if (onDialogClose) closeDialog();
  const d = $("#dialog");
  d.className = "dialog";
  d.replaceChildren();
  build(d);
  $("#overlay").hidden = false;
}
// Esc or a click outside also counts as _("Cancel"), so code waiting for the confirmation isn't left hanging.
function closeDialog() {
  $("#overlay").hidden = true;
  const f = onDialogClose;
  onDialogClose = null;
  if (f) f();
}
$("#overlay").addEventListener("mousedown", (e) => { if (e.target.id === "overlay") closeDialog(); });
function dialogClose(d, label) {
  const row = el("div", "row");
  const b = el("button", "btn primary", label || _("Close"));
  b.addEventListener("click", closeDialog);
  row.appendChild(b);
  d.appendChild(row);
}
function confirmDialog(title, text, okLabel) {
  return new Promise((resolve) => {
    showDialog((d) => {
      onDialogClose = () => resolve(false);
      d.append(el("h2", "", title), el("p", "", text));
      const row = el("div", "row");
      const no = el("button", "btn", _("Cancel"));
      const yes = el("button", "btn accent", okLabel || _("OK"));
      no.addEventListener("click", closeDialog);
      yes.addEventListener("click", () => { onDialogClose = null; closeDialog(); resolve(true); });
      row.append(no, yes);
      d.appendChild(row);
      setTimeout(() => yes.focus(), 0);
    });
  });
}
function showImage(src) {
  showDialog((d) => { const i = el("img", "full"); i.src = src; d.appendChild(i); dialogClose(d); });
}
/* Folder picker: browse and pick without typing a path. Quick places and recent ones on the left, the folder's
   subfolders on the right; a clickable path on top. Opening from GitHub is on the second tab. pickFolder only returns
   the path (the project window uses it too); askCwd makes the picked one the working folder. */
function pickFolder(opts) {
  opts = opts || {};
  return new Promise((resolve) => {
    showDialog((d) => {
      d.classList.add("fp");
      onDialogClose = () => resolve(null);
      const head = el("div", "fp-head");
      head.append(el("h2", "", opts.title || _("Choose a folder")));
      const tabs = el("div", "seg fp-tabs");
      const tFs = el("button", "on", _("Computer")), tGh = el("button", "", "GitHub");
      if (opts.github) tabs.append(tFs, tGh);
      head.append(el("span", "grow"), tabs);
      const body = el("div", "fp-body");
      const side = el("nav", "fp-side");
      const main = el("div", "fp-main");
      const crumbs = el("div", "fp-crumbs");
      const tools = el("div", "fp-tools");
      const filter = el("input"); filter.type = "text"; filter.placeholder = _("Search this folder");
      filter.setAttribute("aria-label", filter.placeholder);
      const hidden = el("label", "chk"); const hcb = el("input"); hcb.type = "checkbox";
      hidden.append(hcb, document.createTextNode(" " + _("Show hidden")));
      tools.append(filter, hidden);
      const list = el("div", "fp-list");
      const err = el("div", "note err");
      main.append(crumbs, tools, list, err);
      body.append(side, main);
      const foot = el("div", "fp-foot");
      const cur = el("div", "fp-cur");
      const mk = el("button", "btn"); mk.append(svg(IC.plus), document.createTextNode(_("New folder")));
      const no = el("button", "btn", _("Cancel"));
      const ok = el("button", "btn primary", opts.okLabel || _("Choose this folder"));
      foot.append(cur, el("span", "grow"), mk, no, ok);
      const gh = el("div", "fp-gh"); gh.hidden = true;
      d.append(head, body, gh, foot);
      let state = null;
      const go = async (path) => {
        err.textContent = "";
        const r = await api("/api/dirs?path=" + encodeURIComponent(path || "") + (hcb.checked ? "&hidden=1" : ""));
        if (!r || !r.ok) { err.textContent = (r && r.error) || _("could not open"); return; }
        state = r; filter.value = ""; draw();
      };
      const place = (icon, label, path, sub) => {
        const b = el("button", "fp-place" + (state && state.path === path ? " on" : ""));
        b.title = path;
        b.append(svg(icon), el("span", "t", label));
        if (sub) b.appendChild(el("small", "", sub));
        b.addEventListener("click", () => go(path));
        return b;
      };
      const short = (p) => p.replace(/[\\/]+$/, "").split(/[\\/]/).pop() || p;
      const draw = () => {
        side.replaceChildren(el("div", "fp-sec", _("Places")));
        for (const pl of state.places || []) side.appendChild(place(IC[pl.icon] || IC.folder, pl.label, pl.path));
        if ((state.recent || []).length) {
          side.appendChild(el("div", "fp-sec", _("Recent")));
          for (const r of state.recent) side.appendChild(place(IC.clock, short(r), r));
        }
        crumbs.replaceChildren();
        const up = el("button", "icon-btn"); up.title = _("Parent folder"); up.setAttribute("aria-label", up.title); up.appendChild(svg(IC.up));
        up.disabled = !state.parent; up.addEventListener("click", () => go(state.parent));
        crumbs.appendChild(up);
        state.crumbs.forEach((c, i) => {
          const prevName = i ? state.crumbs[i - 1].name.replace(/[\\/]+$/, "") : "x";
          if (i && prevName) crumbs.appendChild(el("span", "sep", "/"));
          const b = el("button", "crumb" + (i === state.crumbs.length - 1 ? " on" : ""), c.name.replace(/[\\/]+$/, "") || "/");
          b.addEventListener("click", () => go(c.path));
          crumbs.appendChild(b);
        });
        cur.replaceChildren(svg(state.git ? IC.branch : IC.folder), el("span", "", state.path));
        drawList();
      };
      const drawList = () => {
        const f = filter.value.trim().toLocaleLowerCase(ALICE_LOCALE);
        const rows = state.dirs.filter((x) => !f || x.name.toLocaleLowerCase(ALICE_LOCALE).includes(f));
        list.replaceChildren();
        if (!rows.length) list.appendChild(el("div", "fp-empty", f ? _("No matching folders") : _("No subfolders. You can choose this folder or create a new one.")));
        for (const x of rows) {
          const b = el("button", "fp-row");
          b.append(svg(IC.folder), el("span", "t", x.name));
          if (x.git) b.appendChild(el("span", "tag", "git"));
          b.appendChild(svg(IC.chev, "chev"));
          b.title = _("Open (double-click: choose)");
          b.addEventListener("click", () => go(x.path));
          b.addEventListener("dblclick", (e) => { e.preventDefault(); finish(x.path); });
          list.appendChild(b);
        }
      };
      const finish = (path) => { onDialogClose = null; closeDialog(); resolve(path); };
      filter.addEventListener("input", drawList);
      filter.addEventListener("keydown", (e) => {
        if (e.key === "Enter") { const first = list.querySelector(".fp-row"); if (first) first.click(); }
        if (e.key === "Backspace" && !filter.value && state.parent) go(state.parent);
      });
      hcb.addEventListener("change", () => go(state.path));
      no.addEventListener("click", closeDialog);
      ok.addEventListener("click", () => state && finish(state.path));
      mk.addEventListener("click", () => {
        const row = el("div", "fp-new");
        const inp = el("input"); inp.type = "text"; inp.placeholder = _("Name of the new folder");
        inp.setAttribute("aria-label", inp.placeholder);
        const save = el("button", "btn primary", _("Create"));
        const create = async () => {
          const r = await api("/api/dirs/mkdir", { parent: state.path, name: inp.value });
          if (!r || !r.ok) { err.textContent = (r && r.error) || _("didn't work"); return; }
          go(r.path);
        };
        save.addEventListener("click", create);
        inp.addEventListener("keydown", (e) => { if (e.key === "Enter") create(); if (e.key === "Escape") { e.stopPropagation(); row.remove(); } });
        row.append(inp, save);
        list.prepend(row);
        setTimeout(() => inp.focus(), 0);
      });
      if (opts.github) {
        const show = (g) => {
          tFs.classList.toggle("on", !g); tGh.classList.toggle("on", g);
          body.hidden = g; gh.hidden = !g; ok.hidden = g; mk.hidden = g; cur.hidden = g;
          if (g && !gh.childElementCount) gh.appendChild(githubPicker(err));
        };
        tFs.addEventListener("click", () => show(false));
        tGh.addEventListener("click", () => show(true));
      }
      go(opts.start || S.status.cwd || "");
      setTimeout(() => filter.focus(), 50);
    });
  });
}
async function askCwd() {
  const path = await pickFolder({ title: _("Working folder"), github: true, okLabel: _("Work here") });
  if (!path) return;
  const r = await api("/api/cwd", { path });
  if (!r.ok) return toast(r.error || _("The folder didn't change"));
  applyStatus(r); toast(_("Folder: {path}", { path }));
}
// Repositories on GitHub: a click clones it under ~/GitHub (or updates it if there) and makes it the working folder.
function githubPicker(err) {
  const box = el("div", "gh-pick");
  const q = el("input"); q.type = "text"; q.placeholder = _("Search GitHub repositories…");
  q.setAttribute("aria-label", q.placeholder);
  const list = el("div", "gh-list");
  const note = el("div", "note d-loading", _("Loading repositories…"));
  box.append(el("h3", "", _("Open from GitHub")), q, note, list);
  let repos = [];
  const draw = () => {
    const f = q.value.trim().toLocaleLowerCase(ALICE_LOCALE);
    const rows = repos.filter((r) => !f || (r.full_name + " " + r.description).toLocaleLowerCase(ALICE_LOCALE).includes(f));
    list.replaceChildren(...rows.slice(0, 50).map((r) => {
      const b = el("button", "list-row gh-row");
      const l = el("span", "l", r.full_name);
      if (r.description) l.title = r.description;
      b.append(l, el("span", "r" + (r.local ? " ok" : ""), r.local ? _("on this computer") : r.private ? _("private") : ""));
      b.addEventListener("click", async () => {
        list.querySelectorAll("button").forEach((x) => (x.disabled = true));
        note.classList.add("d-loading");
        note.textContent = r.local ? _("Updating {repo}…", { repo: r.full_name }) : _("Cloning {repo}…", { repo: r.full_name });
        const res = await api("/api/github/open", { repo: r.full_name });
        if (!res.ok) {
          err.textContent = res.error; note.textContent = "";
          list.querySelectorAll("button").forEach((x) => (x.disabled = false));
          return;
        }
        applyStatus(res); closeDialog(); toast(`${r.full_name} ${res.note}`);
      });
      return b;
    }));
    if (repos.length) note.classList.remove("d-loading");
    note.textContent = rows.length ? "" : (repos.length ? _("No matching repositories") : note.textContent);
  };
  q.addEventListener("input", draw);
  api("/api/github/repos").then((r) => {
    note.classList.remove("d-loading");
    if (!r.ok) { note.textContent = r.error; note.classList.add("warn"); return; }
    repos = r.repos || [];
    note.textContent = repos.length ? "" : _("No repositories");
    draw();
  });
  return box;
}
const showModels = () => showSettings("models");
const showTools = () => showSettings("tools");
const showMemory = () => goSection("kasa");  // the memory is the beyin vault now: the Memory page (kasa.js)
const showUsage = () => showSettings("usage");
const showHelp = () => showSettings("keys");

/* ================================================================ plan bar */
function setTodo(text) {
  S.todo = text || "";
  const items = parseTodo(S.todo);
  const done = items.filter((i) => i.state === "done").length;
  const bar = $("#planbar");
  // The plan bar shows only while work is running; afterwards the plan stays in the side panel.
  const open = S.busy && items.length && done < items.length;
  bar.hidden = !open;
  if (open) {
    const cur = items.find((i) => i.state === "doing") || items.find((i) => i.state !== "done");
    const next = items.find((i) => i !== cur && i.state === "");
    // the same count as the Plan heading and the chat's sentence: the step being worked on (wvPlanAt)
    $("#pbCount").textContent = `${cur ? items.indexOf(cur) + 1 : items.length}/${items.length}`;
    $("#pbText").textContent = cur ? cur.text : "";
    $("#pbNext").textContent = next ? _("Next: {step}", { step: next.text }) : "";
    const arc = $("#pbArc");
    const len = 2 * Math.PI * 15;
    arc.style.strokeDasharray = `${(len * done) / items.length} ${len}`;
  }
  if (PREFS.panel && PREFS.tab === "plan") renderPanel();
}
$("#planbar").addEventListener("click", () => openPanel("plan"));

/* ============================================================ changes */
let changesSeq = 0;
async function refreshChanges() {
  const seq = ++changesSeq;
  const rows = await api("/api/changes");
  if (seq !== changesSeq || !Array.isArray(rows)) return;
  S.changes = rows;
  drawChangesChip();
  if (PREFS.panel && PREFS.tab === "changes") renderPanel();
}
function changeTotals() {
  let a = 0, d = 0;
  for (const c of S.changes) { a += c.added; d += c.removed; }
  return { a, d, n: S.changes.length };
}
function drawChangesChip() {
  const { a, d, n } = changeTotals();
  $("#changesBtn").hidden = !n;
  $("#chA").textContent = `+${a}`;
  $("#chD").textContent = `−${d}`;
  $("#changesBtn").title = _("{n} files changed in this session", { n });
  $("#chCount").textContent = n ? String(n) : "";
}
async function revertFile(c) {
  const ok = await confirmDialog(_("Undo the change?"),
    (c.status === "added" ? _("{path} goes back to how it was at the start of this session (deleted, since ALICE created it).", { path: c.path })
      : _("{path} goes back to how it was at the start of this session.", { path: c.path })), _("Undo"));
  if (!ok) return;
  const r = await api("/api/changes/revert", { path: c.abs });
  if (!r.ok) return toast(r.error || _("Could not undo"));
  S.changes = r.changes || [];
  drawChangesChip();
  renderPanel();
  toast(_("{path} undone", { path: c.path }));
}

/* ================================================================= yan panel */
function openPanel(tab) {
  // The side panel belongs to the chat: on a section page, go back to the chat first.
  if (app.classList.contains("in-page") && app.dataset.sec !== "projects") showChat();
  if (tab) PREFS.tab = tab;
  PREFS.panel = true;
  savePrefs();
  app.classList.add("panel-open");
  renderPanel();
  if (PREFS.tab === "changes") refreshChanges();
  browserLoop();
}
function closePanel() { PREFS.panel = false; savePrefs(); app.classList.remove("panel-open"); }
function togglePanel() { if (PREFS.panel) closePanel(); else openPanel(); }
$("#panelBtn").addEventListener("click", togglePanel);
$("#panelClose").addEventListener("click", closePanel);
$("#changesBtn").addEventListener("click", () => openPanel("changes"));
$$("#panel .tab").forEach((b) => b.addEventListener("click", () => openPanel(b.dataset.tab)));

function emptyState(icon, title, text) {
  const e = el("div", "p-empty");
  e.append(svg(icon), el("b", "", title), el("p", "", text));
  return e;
}
function renderPanel() {
  if (!PREFS.panel) return;
  $$("#panel .tab").forEach((b) => {
    const on = b.dataset.tab === PREFS.tab;
    b.classList.toggle("on", on);
    b.setAttribute("aria-selected", String(on));  // screen readers announce the open tab
  });
  app.classList.toggle("panel-browser", PREFS.tab === "browser");
  if (PREFS.tab === "browser") { renderBrowserPane(); return; }
  if (PREFS.tab === "prs") { renderPrPane(); return; }
  if (PREFS.tab === "agents") { loadWorkflows(); renderAgentsPane(); return; }
  const body = $("#panelBody");
  const keep = body.scrollTop;
  body.replaceChildren();
  if (PREFS.tab === "plan") {
    if (!parseTodo(S.todo).length) {
      body.appendChild(emptyState(IC.list, _("No plan yet"),
        _("When ALICE starts a multi-step task it lists the steps here and checks them off as it goes.")));
    } else body.appendChild(renderTodo(S.todo, true));
  } else if (PREFS.tab === "changes") {
    if (!S.changes.length) {
      body.appendChild(emptyState(IC.diff, _("No changes"),
        _("When ALICE changes a file with the file tools in this session, the diff shows here. You can undo it file by file.")));
    } else {
      const { a, d, n } = changeTotals();
      const head = el("div", "ch-sum");
      head.append(el("b", "", _("{n} files changed", { n })), el("span", "a", `+${a}`), el("span", "d", `−${d}`));
      const fold = el("button", "act", _("Collapse all"));
      fold.addEventListener("click", () => $$(".ch-file", body).forEach((f) => f.classList.remove("open")));
      head.append(el("span", "grow"), fold);
      body.appendChild(head);
      S.changes.forEach((c, i) => {
        const f = el("div", "ch-file" + (i < 3 ? " open" : ""));
        const row = el("div", "ch-row");
        const stLabel = { added: _("added"), deleted: _("deleted"), modified: _("modified") }[c.status] || c.status;
        const badge = el("span", "ch-st " + c.status, stLabel[0].toUpperCase());
        badge.title = stLabel;
        row.append(svg(IC.chev, "tchev"), badge);
        const name = el("span", "ch-name");
        const slash = c.path.lastIndexOf("/");
        if (slash >= 0) name.appendChild(el("small", "", c.path.slice(0, slash + 1)));
        name.appendChild(document.createTextNode(c.path.slice(slash + 1)));
        row.append(name, el("span", "a", `+${c.added}`), el("span", "d", `−${c.removed}`));
        const rv = el("button", "act ch-revert");
        rv.title = _("Undo this file");
        rv.append(svg(IC.rewind), document.createTextNode(_("Undo")));
        rv.addEventListener("click", (e) => { e.stopPropagation(); revertFile(c); });
        row.appendChild(rv);
        row.addEventListener("click", () => f.classList.toggle("open"));
        const inner = el("div", "ch-body");
        if (c.binary) inner.appendChild(el("div", "note", _("Binary file, no diff to show")));
        else if (c.diff) inner.appendChild(renderDiff(c.diff, c.path).box);
        f.append(row, inner);
        body.appendChild(f);
      });
    }
  } else {
    const st = S.status;
    const win = st.ctx_window || st.ctx_limit || 0;
    const pct = win ? Math.min(100, (100 * st.ctx_tokens) / win) : 0;
    const ctx = el("div", "ctx-card");
    const big = el("div", "ctx-big");
    big.append(el("b", "", `${Math.round(pct)}%`), el("span", "", `${fmtTok(st.ctx_tokens || 0)} / ${fmtTok(win)} token`));
    const meter = el("i", "ctx-meter" + (pct > 75 ? " hot" : ""));
    const fill = el("i");
    fill.style.width = pct + "%";
    meter.appendChild(fill);
    const cp = el("button", "btn", _("Summarize now"));
    cp.addEventListener("click", () => runCommand("/compact"));
    ctx.append(el("div", "sec", _("Context usage")), big, meter,
      el("p", "", _("The model's window is {win} tokens. At {limit} tokens the older conversation is summarized automatically. The number is the tokens the provider counted on the last request (tool definitions included).",
        { win: fmtTok(win), limit: fmtTok(st.ctx_limit || 0) })), cp);
    body.appendChild(ctx);
    const kv = el("dl", "kv");
    const mins = Math.floor((Date.now() - S.started) / 60000);
    const { a, d, n } = changeTotals();
    for (const [k, v] of [[_("Model"), st.model || _("none")], [_("Effort"), (thinkLabel(st) || [st.thinking || "?"])[0]],
      [_("Permission mode"), (MODES[st.mode] || [st.mode])[0]], [_("Decider"), st.decider || "-"], [_("Folder"), st.cwd || ""],
      [_("Git branch"), st.branch || "-"], [_("Session"), st.session || ""], [_("Open for"), mins < 1 ? _("under 1 min") : _("{m} min", { m: mins })],
      [_("Today"), _("{n} requests", { n: st.today_requests || 0 })], [_("Changes"), n ? _("{n} files", { n }) + ` +${a} −${d}` : _("none")]]) {
      kv.append(el("dt", "", k), el("dd", "", v));
    }
    const sec = el("div", "sec", _("Session"));
    body.append(sec, kv);
  }
  body.scrollTop = keep;
}

/* ============================================================ komut paleti */
function paletteItems() {
  const items = [];
  const act = (group, icon, label, hint, run, key) => items.push({ group, icon, label, hint, run, key });
  act(_("Actions"), IC.chat, _("New chat"), "", newChat, "Ctrl+Shift+O");
  act(_("Actions"), IC.panel, PREFS.panel ? _("Close the side panel") : _("Open the side panel"), "", togglePanel, "Ctrl+J");
  act(_("Actions"), IC.list, _("Show the plan"), _("To-do list"), () => openPanel("plan"));
  act(_("Actions"), IC.diff, _("Show changes"), _("Files changed in this session"), () => openPanel("changes"));
  act(_("Actions"), IC.gauge, _("Context and session info"), "", () => openPanel("context"));
  act(_("Actions"), IC.expand, PREFS.verbose ? _("Hide tool details") : _("Show tool details"), _("Expand/collapse all tool output"), toggleVerbose, "Ctrl+O");
  act(_("Actions"), IC.folder, _("Change the working folder"), S.status.cwd || "", askCwd);
  act(_("Actions"), IC.spark, _("Summarize the conversation"), "/compact", () => runCommand("/compact"));
  act(_("Actions"), IC.rewind, _("Rewind to the last message"), "/rewind", () => runCommand("/rewind"));
  act(_("Actions"), IC.update, _("Check for updates"), _("The latest version on GitHub"), checkUpdate);
  act(_("Actions"), IC.gear, _("Settings"), "", () => showSettings("general"), "Ctrl+,");
  act(_("Go to"), IC.list, _("Projects"), _("Agent teams"), () => goSection("projects"));
  act(_("Go to"), IC.check, _("Tasks"), _("Duties it runs in the background, and the approval box"), () => goSection("tasks"));
  act(_("Go to"), IC.bolt, _("Automations"), _("Rules, scheduled tasks, notifications"), () => goSection("auto"));
  act(_("Go to"), IC.term, _("System"), _("Health, core, usage, activity"), () => goSection("system"));
  act(_("Go to"), IC.plug, _("Connections"), _("Services, model keys, phone and devices"), () => goSection("connect"));
  act(_("Actions"), IC.keyboard, _("Keyboard shortcuts"), "", () => showSettings("keys"));
  for (const [k, label] of [["system", _("System")], ["light", _("Light")], ["dark", _("Dark")]]) {
    act(_("Theme"), k === "dark" ? IC.moon : IC.sun, _("Theme: {name}", { name: label }), "", () => setPref("theme", k));
  }
  for (const [k, [label, sub, icon]] of Object.entries(MODES)) act(_("Permission mode"), icon, _("Mode: {name}", { name: label }), sub, () => setMode(k));
  for (const [k, [label, sub]] of thinkOptions()) act(_("Thinking level"), IC.brain, _("Thinking: {level}", { level: label }), sub, () => setThinking(k));
  act(_("Model"), IC.spark, _("Model: Automatic"), _("The first suitable model in the chain"), () => pinModel("reset"));
  for (const ref of S.status.brain_chain || []) act(_("Model"), IC.spark, _("Model: {name}", { name: shortModel(ref) }), ref, () => pinModel(ref));
  for (const c of S.commands) {
    act(_("Commands"), IC.term, "/" + c.name, c.description, () => {
      input.value = "/" + c.name + " "; autosize(); input.focus();
    });
  }
  for (const s of S.sessions || []) act(_("Chats"), IC.chat, s.title || _("(empty)"), relTime(s.updated), () => resume(s.id));
  return items;
}
// Letters matched in order; consecutive letters and word starts score higher.
function fuzzy(q, text) {
  if (!q) return 1;
  const t = text.toLocaleLowerCase(ALICE_LOCALE);
  const idx = t.indexOf(q);
  if (idx >= 0) return 100 - idx + (idx === 0 || /\s|\/|:/.test(t[idx - 1]) ? 50 : 0);
  let score = 0, j = 0, run = 0;
  for (let i = 0; i < t.length && j < q.length; i++) {
    if (t[i] === q[j]) { j++; run++; score += run * 2 + (i === 0 || /\s|\/|:/.test(t[i - 1]) ? 5 : 0); }
    else run = 0;
  }
  return j === q.length ? score : 0;
}
const PAL = { items: [], shown: [], sel: 0 };
function openPalette(prefill) {
  closeMenu();
  PAL.items = paletteItems();
  $("#palette").hidden = false;
  const inp = $("#palInput");
  inp.value = prefill || "";
  drawPalette();
  setTimeout(() => inp.focus(), 0);
}
function closePalette() { $("#palette").hidden = true; }
function drawPalette() {
  const q = $("#palInput").value.trim().toLocaleLowerCase(ALICE_LOCALE);
  const scored = PAL.items.map((it) => ({ it, sc: Math.max(fuzzy(q, it.label), fuzzy(q, it.group + " " + it.label) * 0.6, fuzzy(q, it.hint || "") * 0.4) }))
    .filter((x) => x.sc > 0);
  if (q) scored.sort((x, y) => y.sc - x.sc);
  PAL.shown = scored.slice(0, 60).map((x) => x.it);
  PAL.sel = Math.min(PAL.sel, Math.max(0, PAL.shown.length - 1));
  const box = $("#palList");
  box.replaceChildren();
  if (!PAL.shown.length) { box.appendChild(el("div", "pal-empty", _("No results"))); return; }
  let group = null;
  PAL.shown.forEach((it, i) => {
    if (!q && it.group !== group) { group = it.group; box.appendChild(el("div", "pal-group", group)); }
    const row = el("div", "pal-item" + (i === PAL.sel ? " sel" : ""));
    row.appendChild(svg(it.icon));
    const t = el("span", "pal-t");
    t.appendChild(el("b", "", it.label));
    if (it.hint) t.appendChild(el("small", "", it.hint));
    row.appendChild(t);
    if (q) row.appendChild(el("span", "pal-g", it.group));
    if (it.key) row.appendChild(el("kbd", "", it.key));
    row.addEventListener("mousemove", () => { if (PAL.sel !== i) { PAL.sel = i; markPalSel(); } });
    row.addEventListener("click", () => runPalette(i));
    box.appendChild(row);
  });
  markPalSel();
}
function markPalSel() {
  $$("#palList .pal-item").forEach((r, i) => r.classList.toggle("sel", i === PAL.sel));
  $("#palList .pal-item.sel")?.scrollIntoView({ block: "nearest" });
}
function runPalette(i) {
  const it = PAL.shown[i];
  closePalette();
  if (it) it.run();
}
$("#palInput").addEventListener("input", () => { PAL.sel = 0; drawPalette(); });
$("#palInput").addEventListener("keydown", (e) => {
  if (e.key === "ArrowDown") { e.preventDefault(); PAL.sel = Math.min(PAL.shown.length - 1, PAL.sel + 1); markPalSel(); }
  else if (e.key === "ArrowUp") { e.preventDefault(); PAL.sel = Math.max(0, PAL.sel - 1); markPalSel(); }
  else if (e.key === "Enter") { e.preventDefault(); runPalette(PAL.sel); }
  else if (e.key === "Escape") { e.preventDefault(); e.stopPropagation(); closePalette(); }
});
$("#palette").addEventListener("mousedown", (e) => { if (e.target.id === "palette") closePalette(); });
$("#paletteBtn").addEventListener("click", () => openPalette());

/* ================================================================== ayarlar */
function setPref(k, v) {
  PREFS[k] = v;
  savePrefs();
  applyPrefs();
}
function toggleVerbose() {
  setPref("verbose", !PREFS.verbose);
  $$(".tool").forEach((t) => t.classList.toggle("open", PREFS.verbose || !!t.querySelector(".diff")));
  $$(".tool-group").forEach((g) => g.classList.toggle("open", PREFS.verbose));
  toast(PREFS.verbose ? _("Tool details shown") : _("Tool details hidden"));
}
// A row of the design language (atelier.css .at-row), used by the Tasks page's options. Settings has its own (sxLine).
function setRow(title, sub, control) {
  const r = el("div", "at-row");
  const t = el("div", "at-row-t");
  t.appendChild(el("b", "", title));
  if (sub) t.appendChild(el("small", "", sub));
  r.appendChild(t);
  if (control) {
    // a switch or field whose only label is the row's title (#548)
    if (!control.hasAttribute("aria-label") && !control.hasAttribute("aria-labelledby")
        && control.matches('[role="switch"], [role="radiogroup"], input, select, textarea')) control.setAttribute("aria-label", title);
    const c = el("div", "at-row-c");
    c.appendChild(control);
    r.appendChild(c);
  }
  return r;
}
function switchEl(on, title, onChange) {
  const b = el("button", "switch" + (on ? " on" : ""));
  b.setAttribute("role", "switch");
  b.setAttribute("aria-checked", on ? "true" : "false");
  b.title = title || (on ? _("On") : _("Off"));
  b.setAttribute("aria-label", b.title);
  b.addEventListener("click", () => onChange(!on));
  return b;
}
function iconAct(icon, title, fn, cls) {
  const b = el("button", "icon-btn" + (cls ? " " + cls : ""));
  b.title = title;
  b.setAttribute("aria-label", title);
  b.appendChild(svg(icon));
  b.addEventListener("click", fn);
  return b;
}
const SECTIONS = {
  auto: [_("Automations"), ["auto", "notify"]],
  system: [_("System"), ["health", "system", "usage", "activity"]],
  connect: [_("Connections"), ["connect", "apikeys", "account"]],
  settings: [_("Settings"), ["general", "models", "voice", "permissions", "kairos", "tools", "keys"]],
};
const secOf = (tab) => Object.keys(SECTIONS).find((k) => SECTIONS[k][1].includes(tab)) || "settings";
function markSection(sec) {
  app.dataset.sec = sec;
  for (const b of document.querySelectorAll("#sidebar [data-sec]")) b.classList.toggle("on", b.dataset.sec === sec && b.classList.contains("rbtn"));
  $("#sideTitle").textContent = sec === "chat" ? _("Chats") : sec === "projects" ? _("Projects") : sec === "tasks" ? _("Tasks")
    : sec === "kasa" ? _("Memory") : SECTIONS[sec][0];
  const inPage = sec in SECTIONS || sec === "tasks" || sec === "kasa" || (sec === "projects" && !S.proj);
  if (!(sec in SECTIONS)) $("#sideNav").replaceChildren();
  app.classList.toggle("in-page", inPage);
  $("#pageView").hidden = !inPage;
  if (!inPage) $("#pageView").replaceChildren();
}
// Back to the chat: the open project or page closes, and the last chat stays as it was.
function showChat() {
  markSection("chat");
  if (S.proj) closeProject();
}
function showProjects() {
  if (S.proj) { markSection("projects"); return; }
  markSection("projects");
  const page = el("div", "page");
  const head = el("div", "page-head");
  const t = el("div");
  t.append(el("h1", "", _("Projects")),
    el("p", "", _("Big jobs are run by agent teams working in parallel, led by ALICE. Choose a project on the left or start a new one.")));
  const nb = el("button", "btn primary");
  nb.append(svg(IC.plus), document.createTextNode(_("New project")));
  nb.addEventListener("click", () => projectDialog(null));
  head.append(t, el("span", "grow"), nb);
  page.appendChild(head);
  const rows = S.projects || [];
  if (!rows.length) {
    page.appendChild(emptyState(IC.list, _("No projects yet"), _("Write a goal; ALICE splits the work between agents, reviews what they finish and writes you a summary at the end.")));
  } else {
    const list = el("div", "card-list");
    for (const p of rows.slice(0, 30)) {
      const r = el("button", "card-row");
      const l = el("span", "l");
      l.append(el("b", "", p.title || _("(untitled)")), el("small", "", p.goal || ""));
      r.append(el("i", "dot st-" + p.status), l, el("span", "r", `${PROJ_ST[p.status] || p.status} · ${wvTeamLine(p.members) || _("no agents yet")} · ${relTime(p.updated || p.created)}`));
      r.addEventListener("click", () => openProject(p.id));
      list.appendChild(r);
    }
    page.appendChild(list);
  }
  $("#pageView").replaceChildren(page);
}
/* Getting started: 3 steps in an empty chat while setup isn't finished. Each step is read from the real state (is there a key/model,
   were the models measured, is the core running); hidden when all are done or when dismissed. */
async function drawOnboarding() {
  const box = $("#onboard");
  if (!box) return;
  let hidden = false;
  try { hidden = localStorage.getItem("alice.onboard") === "0"; } catch { /* yok */ }
  if (hidden) { box.hidden = true; return; }
  const [all, setup, sys] = await Promise.all([api("/api/models/all"), api("/api/setup"), api("/api/system")]);
  const hasModel = !!(all && (all.providers || []).some((p) => p.enabled && !p.hidden && (p.models || []).length));
  const probed = !!(setup && setup.models && (setup.models.probed_at || setup.models.state === "running"));
  const core = !!(sys && sys.core && sys.core.running);
  const steps = [
    [hasModel, IC.key, _("Connect a model"), _("Paste a free API key (Gemini recommended) or sign in with your ChatGPT account."),
      _("Add a key"), () => showSettings("apikeys")],
    [probed, IC.gauge, _("Measure the models"), _("Measures once which models are fast and accurate and builds the order from that (~1-2 min)."),
      _("Measure"), () => api("/api/setup/action", { action: "models_refresh" }).then(() => { toast(_("Measuring started")); drawOnboarding(); })],
    [core, IC.term, _("Start the core"), _("Runs in the background for notifications, scheduled tasks and \"Hey Alice\"."),
      _("Start"), () => api("/api/system/action", { action: "start" }).then(() => { toast(_("Starting the core")); setTimeout(drawOnboarding, 2500); })],
  ];
  const done = steps.filter((x) => x[0]).length;
  if (done === steps.length) { box.hidden = true; return; }
  box.replaceChildren();
  const head = el("div", "ob-head");
  const t = el("div");
  t.append(el("b", "", _("Getting started")), el("small", "", _("{done}/{total} done", { done, total: steps.length })));
  const bar = el("i", "ob-bar"); const fill = el("i"); fill.style.width = (100 * done / steps.length) + "%"; bar.appendChild(fill);
  const x = iconAct(IC.x, _("Hide"), () => { try { localStorage.setItem("alice.onboard", "0"); } catch { /* yok */ } box.hidden = true; });
  head.append(t, bar, x);
  box.appendChild(head);
  let nextGiven = false;
  for (const [ok, icon, title, text, label, run] of steps) {
    const row = el("div", "ob-step" + (ok ? " done" : ""));
    const ic = el("span", "ob-ic"); ic.appendChild(svg(ok ? IC.check : icon));
    const l = el("span", "l"); l.append(el("b", "", title), el("small", "", text));
    row.append(ic, l);
    if (!ok) {
      const b = el("button", nextGiven ? "btn" : "btn primary", label);
      nextGiven = true;
      b.addEventListener("click", run);
      row.appendChild(b);
    }
    box.appendChild(row);
  }
  box.hidden = false;
}
function goSection(sec) {
  if (sec === "chat") showChat();
  else if (sec === "projects") showProjects();
  else if (sec === "tasks") showTasks();
  else if (sec === "kasa") showKasa();
  else showSettings(SECTIONS[sec][1][0]);
  closeSideOnMobile();
}
for (const b of document.querySelectorAll("#sidebar [data-sec]")) b.addEventListener("click", () => goSection(b.dataset.sec));
markSection("chat");

async function runCommand(text) {
  const [cmd, ...rest] = text.slice(1).split(" ");
  const arg = rest.join(" ").trim();
  switch (cmd.toLowerCase()) {
    case "help": showHelp(); return true;
    // /clear empties the chat it is typed in (same chat, same place in the list); /new opens another one.
    case "clear":
      if (await clearChat_()) toast(_("Conversation cleared"));
      return true;
    case "new":
      if (await newChat()) toast(_("New chat"));
      return true;
    case "compact": {
      if (S.busy) { toast(_("Stop the current job first")); return true; }
      toast(_("Summarizing…"));
      const r = await api("/api/compact", {});
      applyStatus(r); toast(r.ok ? _("Context summarized") : _("Nothing to summarize"));
      loadHistory();
      return true;
    }
    case "mode":
      if (MODES[arg]) setMode(arg); else modeMenu();
      return true;
    case "plan": setMode("plan"); toast(_("Plan mode: only reads and writes a plan")); return true;
    case "model":
      if (arg) pinModel(arg.includes(":") ? arg : "reset"); else modelMenu();
      return true;
    case "think": case "effort":
      if (arg === "ultracode") setUltracode(!S.status.ultracode);
      else if (THINK[arg]) setThinking(arg); else thinkMenu();
      return true;
    case "rewind": case "undo": case "checkpoint": {
      const users = $$(".turn-user").filter((u) => u.dataset.mi !== "");
      const last = users[users.length - 1];
      if (!last) { toast(_("No message to rewind to")); return true; }
      rewindTo(Number(last.dataset.mi), false);
      return true;
    }
    case "usage": case "cost": case "stats": showUsage(); return true;
    case "cwd": case "cd":
      if (arg) { const r = await api("/api/cwd", { path: arg }); r.ok ? applyStatus(r) : toast(r.error); }
      else askCwd();
      return true;
    case "tools": case "mcp": showTools(); return true;
    case "memory": showMemory(); return true;
    default: return moreCommand(cmd.toLowerCase(), arg); // false: /init, /simplify and custom commands go to the server
  }
}
// Commands taken from Claude Code's list (code.claude.com/docs/en/commands) where the window has the same thing:
// most open a panel or a page that was already here. false: not one of them.
async function moreCommand(cmd, arg) {
  switch (cmd) {
    case "copy": {  // /copy [N]: ALICE's last reply, or the Nth from the end
      const n = Math.max(1, parseInt(arg, 10) || 1);
      const h = await api("/api/history?brief=1");
      const replies = replyTexts(Array.isArray(h) ? h : (h && h.messages) || []);
      if (replies.length < n) toast(_("No reply to copy")); else copyText(replies[replies.length - n]);
      return true;
    }
    case "export": exportSession({ id: S.status.session, title: "" }); return true;
    case "rename": {
      const s = (S.sessions || []).find((x) => x.id === S.status.session);
      if (!arg) { if (s) renameSession(s, $("#chatTitle")); else toast(_("This chat is not saved yet")); return true; }
      const r = await api("/api/session/rename", { id: S.status.session, title: arg });
      if (!r || r.ok === false) { toast((r && r.error) || _("Could not rename")); return true; }
      toast(_("Chat name: {title}", { title: arg }));
      loadSessions();
      return true;
    }
    case "resume": case "sessions": openPalette(arg); return true;  // the palette lists the chats; arg filters them
    case "status": case "context": openPanel("context"); return true;
    case "diff": openPanel("changes"); return true;
    case "recap": {
      const r = await api("/api/recap");
      if (!r || !r.text) { toast(_("Nothing to sum up yet")); return true; }
      const card = el("div", "btw-card recap");  // the "While you were away" card, asked for
      card.append(el("div", "btw-q", _("Recap")), el("div", "btw-a", r.text));
      add(card);
      toBottom(true);
      return true;
    }
    case "stop":
      if (S.busy) stop(); else toast(_("Nothing is running"));
      return true;
    case "doctor": showSettings("health"); return true;
    case "config": case "settings": showSettings("general"); return true;
    case "permissions": showSettings("permissions"); return true;
    case "tasks": goSection("tasks"); return true;
    case "theme": {
      const order = ["system", "light", "dark"];
      const k = order.includes(arg.toLowerCase()) ? arg.toLowerCase()
        : order[(order.indexOf(PREFS.theme || "system") + 1) % order.length];
      setPref("theme", k);
      toast(_("Theme: {name}", { name: { system: _("System"), light: _("Light"), dark: _("Dark") }[k] }));
      return true;
    }
    case "update": checkUpdate(); return true;
    default: return false;
  }
}
// ALICE's replies from /api/history items, oldest first: one turn's assistant texts (the words between its tool calls
// too) joined, one string per turn. /copy 1 is the last one.
function replyTexts(items) {
  const out = [];
  let cur = [];
  for (const it of items) {
    if (it.type === "user") { if (cur.length) out.push(cur.join("\n\n")); cur = []; }
    else if (it.type === "assistant" && (it.text || "").trim()) cur.push(it.text.trim());
  }
  if (cur.length) out.push(cur.join("\n\n"));
  return out;
}

/* ===================================================================== popup */
function caretToken() {
  const pos = input.selectionStart;
  const before = input.value.slice(0, pos);
  if (/^\/[\w-]*$/.test(before)) return { kind: "cmd", q: before.slice(1), start: 0 };
  const m = before.match(/(^|\s)@([^\s@]*)$/);
  if (m) return { kind: "file", q: m[2], start: pos - m[2].length - 1 };
  return null;
}
let popupSeq = 0;
async function updatePopup() {
  const tok = caretToken();
  if (!tok) return hidePopup();
  const seq = ++popupSeq;
  let items;
  if (tok.kind === "cmd") {
    items = S.commands.filter((c) => c.name.startsWith(tok.q.toLowerCase()))
      .map((c) => ({ label: "/" + c.name, desc: c.description, tag: c.kind === "custom" ? _("custom") : "", value: "/" + c.name + " " }));
  } else {
    const files = await api("/api/files?q=" + encodeURIComponent(tok.q));
    if (seq !== popupSeq) return;
    items = (Array.isArray(files) ? files : []).map((f) => ({ label: f, desc: "", tag: f.endsWith("/") ? _("folder") : "", value: "@" + f + " " }));
  }
  if (!items.length) return hidePopup();
  S.popup = { ...tok, items, sel: 0 };
  drawPopup();
}
function drawPopup() {
  const p = $("#popup");
  p.replaceChildren();
  S.popup.items.forEach((it, i) => {
    const row = el("div", "pi" + (i === S.popup.sel ? " sel" : ""));
    row.append(el("b", "", it.label));
    if (it.desc) row.appendChild(el("span", "", it.desc));
    if (it.tag) row.appendChild(el("span", "tag", it.tag));
    row.addEventListener("mousedown", (e) => { e.preventDefault(); choosePopup(i); });
    p.appendChild(row);
  });
  p.hidden = false;
  besideComposer(p, 300);
  p.querySelector(".sel")?.scrollIntoView({ block: "nearest" });
}
// A list at the composer opens above it. In an empty chat the composer stands high, and the list's top went under the
// top bar and out of the window: it opens below then, where the room is. Never taller than its side.
const BAR_FADE = 100;  // what scrolls up fades out under the top bar down to here
function besideComposer(p, tall) {
  p.style.top = p.style.bottom = "";
  p.style.maxHeight = tall + "px";
  const c = $("#composer").getBoundingClientRect(), r = p.getBoundingClientRect();
  const up = r.bottom - BAR_FADE, down = window.innerHeight - c.bottom - 14, below = r.top < BAR_FADE && down > up;
  p.style.maxHeight = Math.max(80, Math.min(tall, below ? down : up)) + "px";
  if (below) { p.style.top = c.bottom + 6 - p.offsetParent.getBoundingClientRect().top + "px"; p.style.bottom = "auto"; }
}
window.addEventListener("resize", () => { if (S.popup) drawPopup(); });
function hidePopup() { S.popup = null; $("#popup").hidden = true; }
function choosePopup(i) {
  const it = S.popup.items[i];
  const pos = input.selectionStart;
  const v = input.value;
  input.value = v.slice(0, S.popup.start) + it.value + v.slice(pos);
  const caret = S.popup.start + it.value.length;
  input.setSelectionRange(caret, caret);
  hidePopup();
  autosize();
  input.focus();
  if (it.value.endsWith("/ ")) { // folder: keep going into it
    input.value = input.value.slice(0, caret - 1) + input.value.slice(caret);
    input.setSelectionRange(caret - 1, caret - 1);
    updatePopup();
  }
}

/* ================================================================== composer */
function autosize() {
  input.style.height = "auto";
  input.style.height = Math.min(input.scrollHeight, 300) + "px";
  updateSend();
}
function updateSend() {
  $("#sendBtn").disabled = !S.busy && !input.value.trim() && !S.attachments.length && !S.textFiles.length;
}
function drawAttachments() {
  const box = $("#attachments");
  box.replaceChildren();
  S.attachments.forEach((b64, i) => {
    const a = el("div", "att");
    const img = el("img"); img.src = "data:image/png;base64," + b64;
    const x = el("button"); x.title = _("Remove"); x.setAttribute("aria-label", x.title); x.appendChild(svg(IC.x));
    x.addEventListener("click", () => { S.attachments.splice(i, 1); drawAttachments(); });
    a.append(img, x);
    box.appendChild(a);
  });
  S.textFiles.forEach((f, i) => {
    const a = el("div", "att att-file");
    a.title = f.name;
    const x = el("button"); x.title = _("Remove"); x.setAttribute("aria-label", x.title); x.appendChild(svg(IC.x));
    x.addEventListener("click", () => { S.textFiles.splice(i, 1); drawAttachments(); });
    a.append(el("span", "att-name", f.name), x);
    box.appendChild(a);
  });
  box.classList.toggle("has", S.attachments.length + S.textFiles.length > 0);
  updateSend();
}
// Picked, dropped or pasted files: images and text files both; anything else gets a message, not silence.
function addFiles(files) {
  return attachFiles(files, addImageFile, (f) => { S.textFiles.push(f); drawAttachments(); }, (msg) => toast(msg),
    S.textFiles.length);
}
function addImageFile(file) {
  if (!attachIsImage(file)) return;
  const reader = new FileReader();
  reader.onload = () => {
    const img = new Image();
    img.onload = () => {
      // Convert to PNG and scale down to 1600 px: every provider gets the same format, and no tokens are wasted.
      const scale = Math.min(1, 1600 / Math.max(img.width, img.height));
      const c = document.createElement("canvas");
      c.width = Math.round(img.width * scale); c.height = Math.round(img.height * scale);
      c.getContext("2d").drawImage(img, 0, 0, c.width, c.height);
      S.attachments.push(c.toDataURL("image/png").split(",")[1]);
      drawAttachments();
    };
    img.src = reader.result;
  };
  reader.readAsDataURL(file);
}

async function submit(textArg) {
  const text = (textArg ?? input.value).trim();
  const images = textArg === undefined ? S.attachments.slice() : [];
  const files = textArg === undefined ? S.textFiles.slice() : [];
  if (!text && !images.length && !files.length) return;
  hidePopup();
  if (typeof isCloud === "function" && isCloud()) {  // a cloud chat (cloud.js): no commands, files or queue; the cloud runs messages in order itself
    if (await cloudSubmit(text, images, files) && textArg === undefined) {
      remember(text);
      input.value = ""; S.attachments = []; S.textFiles = []; drawAttachments(); autosize();
    }
    return;
  }
  if (text.startsWith("/") && !images.length && !files.length && (await runCommand(text))) {
    if (textArg === undefined) { input.value = ""; autosize(); }
    return;
  }
  if (textArg === undefined) remember(text);
  if (/^\/btw(\s|$)/i.test(text)) {
    // A side question doesn't wait for or interrupt the work: it goes at once and the answer comes as a card.
    if (textArg === undefined) { input.value = ""; autosize(); }
    const r = await api("/api/send", { text });
    if (!r || !r.ok) toast((r && r.error) || _("could not send the side question"));
    return;
  }
  if (S.busy && (text.startsWith("/") || files.length)) {
    // commands need a new turn, and files don't go into running work: they run when the work is done
    S.queue.push({ text, images, files });
    drawQueue();
  } else if (S.busy) {
    // Pass it to the running work (steer): ALICE sees it at the next step, without waiting for the work to end. If the turn ended
    // right then, the server says _("working") or starts a new turn; otherwise it is queued as before.
    const r = await api("/api/send", { text, images });
    if (!r || !r.ok) { S.queue.push({ text, images }); drawQueue(); }
  } else {
    const r = await api("/api/send", { text, images, files });
    if (!r.ok) {
      // The voice assistant may have started work at the same moment: don't lose the message, queue it.
      if (/çalışıyor|busy|already running|running right now/i.test(r.error || "")) {
        S.queue.push({ text, images, files }); drawQueue();
        await refreshStatus();
        if (!S.busy) flushQueue();
      }
      else { toast(r.error || _("Could not send")); return; }
    }
  }
  if (textArg === undefined) {
    input.value = ""; S.attachments = []; S.textFiles = []; drawAttachments(); autosize();
  }
}
// While the box is empty (or a recalled message is unchanged), the arrows move through earlier messages.
function recallSent(dir) {
  const cur = S.sentIdx >= 0 ? S.sent[S.sent.length - 1 - S.sentIdx] : "";
  if (input.value !== cur || !S.sent.length) return false;
  const i = S.sentIdx + dir;
  if (i < -1 || i >= S.sent.length) return true;
  S.sentIdx = i;
  input.value = i < 0 ? "" : S.sent[S.sent.length - 1 - i];
  autosize();
  input.setSelectionRange(input.value.length, input.value.length);
  return true;
}
function remember(text) {
  if (!text || text.startsWith("/")) return;
  S.sent = S.sent.filter((t) => t !== text).concat(text).slice(-50);
  S.sentIdx = -1;
}
function drawQueue() {
  const q = $("#queue");
  q.replaceChildren();
  S.queue.forEach((item, i) => {
    const row = el("div", "queued");
    row.append(el("small", "", _("Queued")), el("span", "", item.text || (item.files || []).map((f) => f.name).join(", ")));
    const x = el("button", "act"); x.title = _("Remove from the queue"); x.setAttribute("aria-label", x.title); x.appendChild(svg(IC.x));
    x.addEventListener("click", () => { S.queue.splice(i, 1); drawQueue(); });
    row.appendChild(x);
    q.appendChild(row);
  });
}
async function flushQueue() {
  if (S.busy || !S.queue.length || (typeof isCloud === "function" && isCloud())) return;
  const item = S.queue.shift();
  drawQueue();
  const r = await api("/api/send", item);
  if (!r.ok) toast(r.error || _("Could not send the queued message"));
}
function stop() { if (typeof isCloud === "function" && isCloud()) return cloudStop(); api("/api/stop", {}); S.queue = []; drawQueue(); }

input.addEventListener("input", () => { autosize(); updatePopup(); });
input.addEventListener("click", updatePopup);
input.addEventListener("keydown", (e) => {
  if (S.popup) {
    if (e.key === "ArrowDown") { e.preventDefault(); S.popup.sel = (S.popup.sel + 1) % S.popup.items.length; drawPopup(); return; }
    if (e.key === "ArrowUp") { e.preventDefault(); S.popup.sel = (S.popup.sel - 1 + S.popup.items.length) % S.popup.items.length; drawPopup(); return; }
    if (e.key === "Enter" && !e.shiftKey && S.popup.kind === "cmd"
        && input.value.trim().toLowerCase() === S.popup.items[S.popup.sel].value.trim()) {
      // The whole name is typed: Enter runs it. Before, Enter only completed it ("/clear" became "/clear "), so every
      // command took a second Enter and seemed to do nothing.
      e.preventDefault(); hidePopup(); submit(); return;
    }
    if (e.key === "Tab" || (e.key === "Enter" && !e.shiftKey)) { e.preventDefault(); choosePopup(S.popup.sel); return; }
    if (e.key === "Escape") { e.preventDefault(); e.stopPropagation(); hidePopup(); return; }
  }
  if (e.key === "Enter" && !e.shiftKey && !e.isComposing) { e.preventDefault(); submit(); }
  if ((e.key === "ArrowUp" || e.key === "ArrowDown") && !e.shiftKey && recallSent(e.key === "ArrowUp" ? 1 : -1)) e.preventDefault();
  if (e.key === "Tab" && e.shiftKey) { e.preventDefault(); cycleMode(); }
});
input.addEventListener("paste", (e) => {
  // Copied text arrives as text; only copied files (an image, a file from the file manager) are attached.
  const files = Array.from(e.clipboardData?.files || []);
  if (files.length) { e.preventDefault(); addFiles(files); }
});
$("#attachBtn").addEventListener("click", () => $("#fileInput").click());
$("#fileInput").addEventListener("change", (e) => { const fs = Array.from(e.target.files); e.target.value = ""; addFiles(fs); });
let dragDepth = 0;
window.addEventListener("dragenter", (e) => { if (e.dataTransfer?.types.includes("Files")) { dragDepth++; $("#dropzone").hidden = false; } });
window.addEventListener("dragleave", () => { dragDepth = Math.max(0, dragDepth - 1); if (!dragDepth) $("#dropzone").hidden = true; });
window.addEventListener("dragover", (e) => e.preventDefault());
window.addEventListener("drop", (e) => {
  e.preventDefault(); dragDepth = 0; $("#dropzone").hidden = true;
  addFiles(Array.from(e.dataTransfer?.files || []));
});

$("#sendBtn").addEventListener("click", () => (S.busy && !input.value.trim() ? stop() : submit()));
$("#modeBtn").addEventListener("click", modeMenu);
$("#modelBtn").addEventListener("click", () => modelMenu());
$("#thinkBtn").addEventListener("click", thinkMenu);
$("#cwdBtn").addEventListener("click", askCwd);
/* Branch menu: clicking the branch label in the top bar lists local and remote branches; picking one switches to it, and a
   remote branch with no local copy is opened as a tracking branch. _("New branch") makes a new branch from the current one. */
async function branchMenu() {
  const r = await api("/api/git/branches", {});
  if (!r || !r.ok) return toast((r && r.error) || _("could not read the branches"));
  const go = async (name, create) => {
    toast(create ? _("Creating '{name}'…", { name }) : _("Switching to '{name}'…", { name }));
    const x = await api("/api/git/switch", { branch: name, create: !!create });
    if (!x || !x.ok) return toast((x && x.error) || _("could not switch the branch"));
    applyStatus(x);
    toast(_("Branch: {name}", { name }));
    refreshChanges();
  };
  openMenu($("#branchChip"), (m) => {
    m.appendChild(el("div", "menu-title", _("Switch branch")));
    for (const b of r.branches || []) {
      const when = b.ts ? new Date(b.ts * 1000).toLocaleDateString(ALICE_LOCALE) : "";
      menuItem(m, IC.branch, b.name, (b.remote ? _("only on GitHub · ") : "") + [when, b.subject].filter(Boolean).join(" · "),
        () => { if (!b.current) go(b.name); }, b.current);
    }
    menuItem(m, IC.plus || IC.branch, _("New branch…"), _("Open a new branch from the current one"), async () => {
      showDialog((d) => {
        const inp = el("input", "text");
        inp.placeholder = _("e.g. feature/new-setting");
        inp.setAttribute("aria-label", inp.placeholder);
        const row = el("div", "row");
        const no = el("button", "btn", _("Cancel"));
        const yes = el("button", "btn accent", _("Create and switch"));
        const ok = () => { const name = inp.value.trim(); if (!name) return; closeDialog(); go(name, true); };
        no.addEventListener("click", closeDialog);
        yes.addEventListener("click", ok);
        inp.addEventListener("keydown", (e) => { if (e.key === "Enter") ok(); });
        row.append(no, yes);
        d.append(el("h2", "", _("New branch")), inp, row);
        setTimeout(() => inp.focus(), 0);
      });
    });
  }, "left", true);
}
$("#branchChip").addEventListener("click", branchMenu);
$("#newChat").addEventListener("click", newChat);
$("#chatTitle").addEventListener("click", () => {
  const s = (S.sessions || []).find((x) => x.id === S.status.session);
  if (s && s.host !== "cloud") renameSession(s, $("#chatTitle"));  // a cloud chat keeps its title for now
});
$$(".sg").forEach((b) => b.addEventListener("click", () => {
  input.value = b.dataset.text; autosize(); input.focus();
  input.setSelectionRange(input.value.length, input.value.length);
  if (!b.dataset.text.endsWith(": ")) submit();
}));
function toggleSide() {
  if (window.innerWidth <= 760) app.classList.toggle("side-open");
  else app.classList.toggle("side-hidden");
  try { localStorage.setItem("alice.side", app.classList.contains("side-hidden") ? "0" : "1"); } catch { /* yok */ }
}
function closeSideOnMobile() { if (window.innerWidth <= 760) app.classList.remove("side-open"); }
$("#collapseSide").addEventListener("click", toggleSide);
$("#openSide").addEventListener("click", toggleSide);
try { if (localStorage.getItem("alice.side") === "0") app.classList.add("side-hidden"); } catch { /* yok */ }

// Wide chat: messages and the input box spread to the window width; the choice is remembered in the browser.
function toggleWide() {
  app.classList.toggle("wide");
  try { localStorage.setItem("alice.wide", app.classList.contains("wide") ? "1" : "0"); } catch { /* yok */ }
}
$("#wideBtn").addEventListener("click", toggleWide);
try { if (localStorage.getItem("alice.wide") === "1") app.classList.add("wide"); } catch { /* yok */ }

// Zoom: Ctrl +, Ctrl -, Ctrl 0 scale the whole interface by the same ratio (#zoomLayer is scaled, see app.css).
// The choice is remembered in the browser. Code that uses screen coordinates converts them to the layer's with uiZoom().
const ZOOM_MIN = 0.6, ZOOM_MAX = 2, ZOOM_MIN_WIDTH = 780;
function cleanZoom(val) {
  const z = Math.round(parseFloat(val) * 20) / 20;  // 0.05 steps: so 1.1 + 0.1 = 1.2000000000000002 doesn't pile up
  return Number.isFinite(z) ? Math.min(ZOOM_MAX, Math.max(ZOOM_MIN, z)) : 1;
}
// The largest ratio the window can take: the @media rules that switch to the narrow layout look at the window's real
// width, not the scaled layer's. If the layer drops below 780px the desktop layout doesn't fit (the input box's
// buttons overflow); so the ratio is capped by the window, and it returns to the chosen ratio when the window grows.
function zoomLimit() {
  const w = window.innerWidth || 0;
  return w ? Math.max(1, Math.min(ZOOM_MAX, Math.floor(w / ZOOM_MIN_WIDTH * 20) / 20)) : ZOOM_MAX;
}
let zoomPref = 1;  // the user's choice
try { zoomPref = cleanZoom(localStorage.getItem("alice.zoom") || 1); } catch { /* yok */ }
let zoom = 1;      // applied (smaller than the choice in a narrow window)
function applyZoom() {
  const z = Math.min(zoomPref, zoomLimit());
  if (z === zoom) return false;
  zoom = z;
  document.documentElement.style.setProperty("--zoom", zoom);
  closeMenu();  // an open menu was placed for the old scale
  return true;
}
applyZoom();
window.addEventListener("resize", () => { applyZoom(); closeMenu(); });  // an open menu was placed for the old size
// How much larger the layer is drawn than laid out, read from the screen: the choice alone put menus in the wrong place
// whenever the layer wasn't really scaled by it.
function uiZoom() { const n = $("#zoomLayer"); return (n.offsetWidth && n.getBoundingClientRect().width / n.offsetWidth) || 1; }

function setZoom(val) {
  const want = cleanZoom(val), limit = zoomLimit();
  zoomPref = Math.min(want, Math.max(limit, zoom));  // don't pile up over the cap: the first Ctrl - press zooms out
  try { localStorage.setItem("alice.zoom", String(zoomPref)); } catch { /* yok */ }
  if (applyZoom()) window.dispatchEvent(new Event("resize"));  // size-dependent layouts (site preview) are refreshed
  const pct = _("Zoom {pct}%", { pct: Math.round(zoom * 100) });
  toast(want > zoom && zoom >= limit ? pct + _(" · the most this window width allows")
    : pct + (zoom === 1 ? "" : _(" · Ctrl+0 to reset")));
}
// Ctrl+wheel: the window's own zoom must not kick in on top of ours; it changes the same setting.
let wheelZoomAt = 0;
window.addEventListener("wheel", (e) => {
  if (!e.ctrlKey) return;
  e.preventDefault();
  if (e.timeStamp - wheelZoomAt < 140) return;  // a touchpad pinch sends dozens of events a second
  wheelZoomAt = e.timeStamp;
  setZoom(zoom + (e.deltaY < 0 ? 0.1 : -0.1));
}, { passive: false });

// Something is open over the chat: a dialog, a menu, the search, Settings, the setup. What is typed then is not for the
// chat behind it (#1610).
const chatCovered = () => ["#palette", "#overlay", "#menu", "#findLayer", "#setLayer"].some((id) => !$(id).hidden) ||
  Boolean($("#wizard:not([hidden])"));
document.addEventListener("keydown", (e) => {
  const mod = e.ctrlKey || e.metaKey;
  if (mod && e.shiftKey && e.key.toLowerCase() === "e") { e.preventDefault(); toggleWide(); return; }
  // The character the key produces is checked, not the key's position (e.code): on a Turkish Q keyboard the "-" key sits where
  // the US layout's "=" is, so Ctrl+- zoomed in. AltGr (Ctrl+Alt on Windows) is excluded: otherwise } \ | typed with AltGr+0,
  // AltGr+* and AltGr+- went to the zoom and couldn't be typed.
  if (mod && !e.altKey) {
    const isPlus = e.key === "+" || e.key === "=" || e.code === "NumpadAdd";
    const isMinus = e.key === "-" || e.key === "_" || e.code === "NumpadSubtract";
    const isZero = e.key === "0" || e.code === "Numpad0";
    if (isPlus) { e.preventDefault(); setZoom(zoom + 0.1); return; }
    if (isMinus) { e.preventDefault(); setZoom(zoom - 0.1); return; }
    if (isZero) { e.preventDefault(); setZoom(1); return; }
  }
  if (mod && !e.shiftKey && e.key.toLowerCase() === "k") { e.preventDefault(); $("#palette").hidden ? openPalette() : closePalette(); return; }
  if (mod && e.shiftKey && e.key.toLowerCase() === "p") { e.preventDefault(); openPalette(); return; }
  if (mod && e.key.toLowerCase() === "j") { e.preventDefault(); togglePanel(); return; }
  if (mod && e.key.toLowerCase() === "o" && !e.shiftKey) { e.preventDefault(); toggleVerbose(); return; }
  // not from under a dialog: opening Settings closes it, with what was typed in it
  if (mod && e.key === ",") { e.preventDefault(); if ($("#overlay").hidden) showSettings("general"); return; }
  // The permission card is answered with 1-4; while typing a message the digits go into the text.
  const typing = (document.activeElement === input && input.value) ||
    (document.activeElement && document.activeElement !== input && /INPUT|TEXTAREA/.test(document.activeElement.tagName));
  if (!mod && !e.altKey && !typing && /^[1-6]$/.test(e.key) && !chatCovered()) {
    const card = pendingPerm();
    if (card && card._choice) {  // multiple-choice question: a digit clicks that option
      const btn = card._acts.querySelectorAll("button")[Number(e.key) - 1];
      if (btn) { e.preventDefault(); btn.click(); return; }
    } else if (card && /^[1234]$/.test(e.key)) {  // in the order shown on the card (without a permanent option, 3 = deny)
      const btn = card._acts.querySelectorAll("button")[Number(e.key) - 1];
      if (btn) { e.preventDefault(); btn.click(); }
      return;
    }
  }
  if (e.key === "Escape") {
    if (!$("#palette").hidden) closePalette();
    else if (!$("#findLayer").hidden) closeFind();
    else if (!$("#menu").hidden) closeMenu();
    else if (!$("#overlay").hidden) closeDialog();
    else if (S.busy) stop();
  }
  if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "b") { e.preventDefault(); toggleSide(); }
  if ((e.ctrlKey || e.metaKey) && e.shiftKey && e.key.toLowerCase() === "o") { e.preventDefault(); if (!chatCovered()) newChat(); }
  // If input is not focused and user starts typing a character, focus input without losing the keystroke
  if (!mod && !e.altKey && e.key.length === 1 && !chatCovered()) {
    const active = document.activeElement;
    if (!active || (!/^(INPUT|TEXTAREA|SELECT)$/.test(active.tagName) && !active.isContentEditable)) {
      input.focus();
    }
  }
});

// Auto-focus input when the window receives focus or is activated
window.addEventListener("focus", () => {
  if (!chatCovered() &&
      !document.querySelector("input:focus, textarea:focus, select:focus, [contenteditable]:focus")) {
    input.focus();
  }
});

document.addEventListener("pointerdown", (e) => {
  // Clicking anywhere inside the composer (except buttons/inputs) immediately focuses the textarea
  if (e.target.closest("#composer") && !e.target.closest("button, select, input")) {
    input.focus();
    return;
  }
  // Clicking empty chat background or scroller area focuses input (unless selecting text or clicking controls)
  if (e.target.closest("#scroller") &&
      !e.target.closest("button, a, input, textarea, select, pre, code, .dialog, #menu, .st-chip, .sess, .tab, [contenteditable]")) {
    setTimeout(() => {
      const sel = window.getSelection();
      if ((!sel || sel.isCollapsed) && $("#palette").hidden && $("#overlay").hidden && $("#menu").hidden &&
          !document.querySelector("input:focus, textarea:focus, select:focus")) {
        input.focus();
      }
    }, 0);
  }
});

// Copy buttons and links (model output must not navigate inside the app). A link in a reply opens in the system
// browser. A click another handler already took (a task's label over an answer opens the task in the app) and a link
// to "#" are not links to anywhere: sent to the browser they opened the app's own address there (#1092).
function chatClick(e) {
  const cp = e.target.closest("[data-copy='code']");
  if (cp) {
    const code = cp.closest(".codeblock").querySelector("code, pre");
    copyText(code.textContent, cp);
    return;
  }
  const a = e.target.closest("a[href]");
  if (!a || e.defaultPrevented) return;
  e.preventDefault();
  if ((a.getAttribute("href") || "").startsWith("#")) return;
  api("/api/open", { url: a.href });
}
list.addEventListener("click", chatClick);

/* ============================================================= built-in browser panel
   ALICE's own browser (alice/app/builtin_browser.py): it shows live here while the agent drives the page. Clicking,
   typing or scrolling on the image takes over control; address bar, back/forward/reload and tabs. */
const BB = { timer: null, busy: false, frame: null, tabs: [], cur: "" };
function renderBrowserPane() {
  const body = $("#panelBody");
  if (body.querySelector(".bb")) return;  // already drawn: only the frame is updated
  body.replaceChildren();
  const wrap = el("div", "bb");
  const bar = el("div", "bb-bar");
  const mk = (icon, title, fn) => { const b = iconAct(icon, title, fn); b.classList.add("bb-btn"); return b; };
  bar.append(mk(IC.back, _("Back"), () => bbSend({ type: "back" })),
    mk(IC.fwd, _("Forward"), () => bbSend({ type: "forward" })),
    mk(IC.reload, _("Reload"), () => bbSend({ type: "reload" })));
  const url = el("input", "bb-url");
  url.placeholder = _("Address or search");
  url.setAttribute("aria-label", url.placeholder);
  url.addEventListener("keydown", (e) => {
    if (e.key === "Enter") { bbSend({ type: "navigate", url: url.value }); url.blur(); }
  });
  url.addEventListener("focus", () => url.select());
  bar.appendChild(url);
  const tabsBtn = mk(IC.list, _("Tabs"), () => bbTabsMenu(tabsBtn));
  bar.appendChild(tabsBtn);
  const view = el("div", "bb-view");
  view.tabIndex = 0;
  const img = el("img", "bb-img");
  img.alt = "";
  img.draggable = false;
  const idle = el("div", "bb-idle");
  const start = el("button", "btn accent", _("Start the browser"));
  start.addEventListener("click", async () => {
    start.disabled = true; start.textContent = _("Opening…");
    const r = await api("/api/browser/input", { type: "start" });
    if (!r.ok) { toast(r.error || _("could not open")); start.disabled = false; start.textContent = _("Start the browser"); }
  });
  idle.append(el("b", "", _("ALICE's browser")),
    el("p", "", _("When ALICE works on the web you see it live here; you can take over at any time by clicking and typing. Sites you sign in to stay signed in next time.")), start);
  view.append(img, idle);
  const pos = (e) => {
    const f = BB.frame, r = img.getBoundingClientRect();
    return f ? { x: ((e.clientX - r.left) / r.width) * f.w, y: ((e.clientY - r.top) / r.height) * f.h } : null;
  };
  img.addEventListener("click", (e) => { const p = pos(e); if (p) { view.focus(); bbSend({ type: "click", ...p }); } });
  img.addEventListener("dblclick", (e) => { const p = pos(e); if (p) bbSend({ type: "click", ...p, count: 2 }); });
  img.addEventListener("contextmenu", (e) => { e.preventDefault(); const p = pos(e); if (p) bbSend({ type: "click", ...p, button: "right" }); });
  view.addEventListener("wheel", (e) => {
    e.preventDefault();
    const p = pos(e) || { x: 0, y: 0 };
    bbSend({ type: "scroll", ...p, dy: e.deltaY });
  }, { passive: false });
  const SPECIAL = new Set(["Enter", "Backspace", "Tab", "Escape", "Delete", "ArrowLeft", "ArrowUp", "ArrowRight",
    "ArrowDown", "Home", "End", "PageUp", "PageDown"]);
  view.addEventListener("keydown", (e) => {
    if (e.ctrlKey || e.metaKey || e.altKey) return;  // shortcuts stay in the app (paste arrives as a paste event)
    if (SPECIAL.has(e.key)) { e.preventDefault(); bbSend({ type: "key", key: e.key }); }
    else if (e.key.length === 1) { e.preventDefault(); bbSend({ type: "text", text: e.key }); }
  });
  view.addEventListener("paste", (e) => {
    const t = e.clipboardData && e.clipboardData.getData("text");
    if (t) { e.preventDefault(); bbSend({ type: "text", text: t }); }
  });
  const foot = el("div", "bb-foot");
  wrap.append(bar, view, foot);
  body.appendChild(wrap);
  BB.url = url; BB.img = img; BB.idle = idle; BB.foot = foot;
  browserLoop();
}
async function bbSend(cmd) {
  const r = await api("/api/browser/input", cmd);
  if (r && !r.ok && r.error) toast(r.error);
  bbTick(true);
}
async function bbTabsMenu(anchor) {
  const r = await api("/api/browser/tabs");
  if (!r || !r.ok) return toast((r && r.error) || _("the browser is closed"));
  openMenu(anchor, (m) => {
    m.appendChild(el("div", "menu-title", _("Tabs")));
    for (const t of r.tabs) {
      menuItem(m, IC.globe || IC.file, (t.title || t.url || _("new tab")).slice(0, 60), t.url.slice(0, 80),
        () => bbSend({ type: "tab", id: t.id }), t.id === r.current);
    }
    menuItem(m, IC.plus, _("New tab"), "", () => bbSend({ type: "new_tab" }));
    if (r.tabs.length > 1) menuItem(m, IC.x, _("Close this tab"), "", () => bbSend({ type: "close_tab", id: r.current }));
  }, "right", true);
}
async function bbTick(force) {
  if (BB.busy || !BB.img || !BB.img.isConnected) return;
  if (!force && document.hidden) return;
  BB.busy = true;
  try {
    // The viewport is emulated at the view's own pixel size: the shot then fills the panel exactly instead of being
    // a 1280x800 picture squeezed into a ~760px column with blank space underneath.
    const box = BB.img.parentElement ? BB.img.parentElement.getBoundingClientRect() : { width: 0, height: 0 };
    const w = Math.max(320, Math.round(box.width)), h = Math.max(240, Math.round(box.height));
    const f = await api(`/api/browser/frame?q=55&w=${w}&h=${h}`);
    if (f && f.ok) {
      BB.frame = f;
      BB.img.src = "data:image/jpeg;base64," + f.b64;
      BB.img.hidden = false;
      BB.idle.hidden = true;
      if (document.activeElement !== BB.url) BB.url.value = f.url === "about:blank" ? "" : f.url;
      BB.foot.textContent = f.title || "";
    } else {
      BB.img.hidden = true;
      BB.idle.hidden = false;
      BB.foot.textContent = f && !f.idle ? (f.error || "") : "";
    }
  } finally { BB.busy = false; }
}
// About 3 frames a second while the panel is open on the Browser tab; otherwise it stops.
function browserLoop() {
  clearInterval(BB.timer);
  if (!(PREFS.panel && PREFS.tab === "browser")) return;
  bbTick(true);
  BB.timer = setInterval(() => {
    if (!(PREFS.panel && PREFS.tab === "browser")) { clearInterval(BB.timer); return; }
    bbTick(false);
  }, 330);
}

/* ============================================================= PR panel
   Watched PRs (alice/prwatch.py): CI state, open review threads, conflicts and behavior switches. If the current branch's
   open PR isn't watched, one click starts watching it. Refreshed every 30 sec while the tab is open. */
const PRP = { timer: null, busy: false };
const PR_FLAGS = [
  ["auto_fix", _("Fix when CI is red")],
  ["address_comments", _("Apply review comments")],
  ["auto_review", _("Review every commit independently")],
  ["auto_merge", _("Merge when everything is green")],
];
async function prAct(path, body) {
  const r = await api("/api/prs/" + path, body);
  if (!r || !r.ok) toast((r && r.error) || _("didn't work"));
  else if (r.note && path !== "flag") toast(r.note);
  renderPrPane(true);
}
async function renderPrPane(force) {
  const body = $("#panelBody");
  clearInterval(PRP.timer);
  PRP.timer = setInterval(() => {
    if (!(PREFS.panel && PREFS.tab === "prs")) { clearInterval(PRP.timer); return; }
    if (!document.hidden) renderPrPane(false);
  }, 30000);
  if (PRP.busy) return;
  if (!body.querySelector(".prp")) body.replaceChildren(el("div", "prp note", _("Loading PRs…")));
  PRP.busy = true;
  let r;
  try { r = await api("/api/prs" + (force ? "?force=1" : "")); } finally { PRP.busy = false; }
  if (!(PREFS.panel && PREFS.tab === "prs")) return;
  const wrap = el("div", "prp");
  const head = el("div", "prp-head");
  head.append(el("b", "", _("Watched PRs")), el("span", "grow"),
    iconAct(IC.rewind, _("Refresh"), () => renderPrPane(true)));
  wrap.appendChild(head);
  if (!r || (!r.ok && !r.watching.length)) {
    wrap.appendChild(el("div", "note", (r && r.error) || _("Could not reach GitHub")));
  }
  if (r && r.suggest) {
    const s = r.suggest, card = el("div", "prp-suggest");
    card.append(el("div", "", _("The open PR of this branch ({branch}) isn't watched:", { branch: s.head })),
      el("b", "", `#${s.number} ${s.title}`));
    const b = el("button", "btn accent", _("Watch it"));
    b.addEventListener("click", () => { b.disabled = true; prAct("watch", { repo: s.repo, number: s.number }); });
    card.appendChild(b);
    wrap.appendChild(card);
  }
  const rows = (r && r.watching) || [];
  if (!rows.length && !(r && r.suggest)) {
    wrap.appendChild(emptyState(IC.branch, _("No watched PRs"),
      _("Shows up here when ALICE opens a PR or you say \"follow this PR\" in a chat: when CI turns red, or a review comment or conflict arrives, it fixes it itself.")));
  }
  for (const w of rows) wrap.appendChild(prCard(w));
  if (rows.length) wrap.appendChild(el("div", "prp-foot",
    _("The ALICE core checks every few minutes; fixes arrive in the chat that opened the PR.")));
  body.replaceChildren(wrap);
}
function prCard(w) {
  const c = el("div", "prp-card");
  const top = el("div", "prp-top");
  const ci = w.state === "merged" ? "merged" : w.state === "closed" ? "closed" : (w.ci || "none");
  const dot = el("span", "prp-dot " + ci);
  dot.title = { success: _("CI green"), failure: _("CI red"), pending: _("CI running"), none: _("No CI"),
    merged: _("merged"), closed: _("closed") }[ci] || ci;
  const title = el("a", "prp-title", `#${w.number} ${w.title || ""}`);
  if (w.url) { title.href = w.url; title.target = "_blank"; title.rel = "noopener"; }
  top.append(dot, title);
  c.appendChild(top);
  const meta = el("div", "prp-meta");
  const bits = [w.repo];
  if (w.head) bits.push(`${w.head} → ${w.base}`);
  if (w.sha) bits.push(w.sha);
  if (w.draft) bits.push(_("draft"));
  meta.textContent = bits.join(" · ");
  c.appendChild(meta);
  const chips = el("div", "prp-chips");
  const chip = (cls, text) => chips.appendChild(el("span", "prp-chip " + cls, text));
  if (w.error) chip("bad", w.error);
  if (ci === "failure") chip("bad", _("{n} jobs red: {names}", { n: w.failed.length, names: w.failed.slice(0, 3).join(", ") }));
  else if (ci === "pending") chip("wait", _("{n} jobs running", { n: w.pending.length }));
  else if (ci === "success") chip("ok", _("{n} checks green", { n: w.checks }));
  if (w.open_threads > 0) chip("wait", _("{n} open comments", { n: w.open_threads }));
  if (w.mergeable === false) chip("bad", _("has conflicts"));
  if (chips.childNodes.length) c.appendChild(chips);
  if (w.status) c.appendChild(el("div", "prp-status", w.status));
  if (w.finished) {  // merged/closed: no behavior switches, only "stop watching"
    const bar = el("div", "prp-acts");
    const un = el("button", "act", _("Remove"));
    un.addEventListener("click", () => prAct("unwatch", { repo: w.repo, number: w.number }));
    bar.append(el("span", "grow"), un);
    c.appendChild(bar);
    return c;
  }
  const flags = el("div", "prp-flags");
  for (const [k, label] of PR_FLAGS) {
    const row = el("div", "prp-flag");
    row.append(el("span", "", label), switchEl(!!w[k], label, async (v) => {
      let confirmed = false;
      if (k === "auto_merge" && v) {
        confirmed = await confirmDialog(_("Automatic merge"),
          _("#{n}: ALICE will merge the PR itself when CI is green and there are no open comments or conflicts.", { n: w.number }), _("Turn on"));
        if (!confirmed) return;
      }
      prAct("flag", { repo: w.repo, number: w.number, flag: k, value: v, confirmed });
    }));
    flags.appendChild(row);
  }
  c.appendChild(flags);
  const acts = el("div", "prp-acts");
  if (ci === "failure") {
    const b = el("button", "act", _("Re-run the failed ones"));
    b.addEventListener("click", () => { b.disabled = true; prAct("rerun", { repo: w.repo, number: w.number }); });
    acts.appendChild(b);
  }
  if (w.history && w.history.length) {
    const b = el("button", "act", _("History"));
    b.addEventListener("click", () => c.classList.toggle("open"));
    acts.appendChild(b);
  }
  const un = el("button", "act", _("Stop watching"));
  un.addEventListener("click", () => prAct("unwatch", { repo: w.repo, number: w.number }));
  acts.append(el("span", "grow"), un);
  c.appendChild(acts);
  const hist = el("div", "prp-hist");
  for (const h of w.history || []) hist.appendChild(el("div", "", h));
  c.appendChild(hist);
  return c;
}

/* ============================================================= Agents panel
   This chat's subagents (task tool, alice/subagents.py): live state, last tool, stopping, and a follow-up message to a finished
   agent. Below them the custom subagent definitions (~/.alice/agents, <project>/.alice/agents): add, edit, delete. */
const AGP = { busy: false, editing: null, again: false, stale: false };
const AG_STATUS = { running: [_("Working"), "pending"], done: [_("Done"), "success"], failed: [_("Error"), "failure"],
  stopped: [_("Stopped"), "none"] };
function onSubagentEvent() {
  if (!(PREFS.panel && PREFS.tab === "agents") || AGP.editing) return;
  // Don't redraw while typing in the follow-up box: the typed text and the focus were lost. It refreshes once the box is empty.
  const typing = [...document.querySelectorAll("#panelBody .agp-send")].some((i) => i.value || i === document.activeElement);
  if (typing) { AGP.stale = true; return; }
  renderAgentsPane();
}
async function agAct(path, body) {
  const r = await api(path, body);
  if (!r || !r.ok) toast((r && r.error) || _("didn't work"));
  else if (r.note) toast(r.note);
  renderAgentsPane();
  return r && r.ok;
}
async function renderAgentsPane() {
  const body = $("#panelBody");
  if (AGP.busy) { AGP.again = true; return; }
  AGP.busy = true;
  let r;
  try { r = await api("/api/subagents"); } finally { AGP.busy = false; }
  if (AGP.again) { AGP.again = false; setTimeout(renderAgentsPane, 50); }
  if (!(PREFS.panel && PREFS.tab === "agents") || !r) return;
  const wrap = el("div", "prp");
  const head = el("div", "prp-head");
  head.append(el("b", "", _("Subagents")), el("span", "grow"), iconAct(IC.reload, _("Refresh"), renderAgentsPane));
  wrap.appendChild(head);
  if (!(r.subs || []).length && WF.runs.size) wrap.appendChild(el("div", "prp-foot", _("No subagents in this chat")));
  else if (!(r.subs || []).length) {
    wrap.appendChild(emptyState(IC.spark, _("No subagents in this chat"),
      _("When ALICE hands a job to a subagent (\"research this in the background\", \"review the three modules in parallel\") it shows here live: what it is doing and how many steps it took. You can stop it, or write a follow-up to a finished agent.")));
  }
  for (const s of r.subs || []) wrap.appendChild(subCard(s));
  const dh = el("div", "prp-head agp-defs");
  const add = el("button", "act", _("New agent"));
  const defsBox = el("div", "prp");
  add.addEventListener("click", () => { AGP.editing = {}; drawAgentDefs(defsBox, r.defs || []); });
  dh.append(el("b", "", _("Custom agents")), el("span", "grow"), add);
  wrap.appendChild(dh);
  drawAgentDefs(defsBox, r.defs || []);
  wrap.appendChild(defsBox);
  wfMount(body, wrap);
}
function subCard(s) {
  const c = el("div", "prp-card");
  const [label, cls] = AG_STATUS[s.status] || [s.status, "none"];
  const top = el("div", "prp-top");
  const dot = el("span", "prp-dot " + cls);
  dot.title = label;
  top.append(dot, el("span", "prp-title", `${s.id} · ${s.label}`));
  c.appendChild(top);
  const bits = [label, _("{n} steps", { n: s.steps }), _("{secs} s", { secs: s.secs })];
  if (s.kind) bits.push(s.kind);
  if (s.background) bits.push(_("in the background"));
  if (s.turns > 1) bits.push(_("turn {n}", { n: s.turns }));
  c.appendChild(el("div", "prp-meta", bits.join(" · ")));
  if (s.status === "running" && s.last) c.appendChild(el("div", "prp-status", s.last));
  if (s.result) c.appendChild(el("div", "agp-result", s.result));
  const acts = el("div", "prp-acts");
  if (s.status === "running") {
    const b = el("button", "act", _("Stop"));
    b.addEventListener("click", () => { b.disabled = true; agAct("/api/subagents/stop", { id: s.id }); });
    acts.appendChild(b);
  } else {
    const inp = el("input", "agp-send");
    inp.type = "text";
    inp.placeholder = _("A follow-up for this agent…");
    inp.setAttribute("aria-label", inp.placeholder);
    const go = el("button", "act", _("Send"));
    const send = () => {
      const t = inp.value.trim();
      if (!t || go.disabled) return;
      go.disabled = true;
      agAct("/api/subagents/send", { id: s.id, text: t });
    };
    go.addEventListener("click", send);
    inp.addEventListener("keydown", (e) => { if (e.key === "Enter") send(); });
    inp.addEventListener("blur", () => { if (!inp.value && AGP.stale) { AGP.stale = false; renderAgentsPane(); } });
    acts.append(inp, go);
  }
  c.appendChild(acts);
  return c;
}
function drawAgentDefs(box, defs) {
  box.replaceChildren();
  if (AGP.editing) box.appendChild(agentForm(AGP.editing, box, defs));
  if (!defs.length && !AGP.editing) {
    box.appendChild(el("div", "prp-foot", _("No custom agents defined. If you define a role (e.g. a read-only reviewer, a test writer), ALICE calls it when it fits the job. You can also say \"define a test-writer agent for me\" in a chat.")));
  }
  for (const a of defs) {
    const c = el("div", "prp-card");
    const top = el("div", "prp-top");
    top.append(el("span", "prp-title", a.name), el("span", "grow"),
      iconAct(IC.edit, _("Edit"), () => { AGP.editing = { ...a, editing: true }; drawAgentDefs(box, defs); }),
      iconAct(IC.trash, _("Delete"), async () => {
        if (await confirmDialog(_("Delete the agent"), _("The definition of {name} will be deleted ({path}).", { name: a.name, path: a.path }), _("Delete"))) {
          agAct("/api/agents/delete", { name: a.name });
        }
      }));
    c.append(top, el("div", "prp-status", a.description),
      el("div", "prp-meta", [_("tools: {tools}", { tools: a.tools.length ? a.tools.join(", ") : _("all") }),
        _("model: {model}", { model: a.model || _("the main agent") }), _("{n} steps", { n: a.max_steps }),
        a.where === "project" ? _("in this project") : _("in every project")]
        .join(" · ")));
    box.appendChild(c);
  }
}
function agentForm(a, box, defs) {
  const f = el("div", "prp-card agp-form");
  const field = (label, node) => { const w = el("label", "agp-field"); w.append(el("span", "", label), node); return w; };
  const input = (v, ph) => { const i = el("input"); i.type = "text"; i.value = v || ""; i.placeholder = ph; return i; };
  const name = input(a.name, "test-writer");
  if (a.editing) name.disabled = true;
  const desc = input(a.description, _("Writes unit tests for changed code; doesn't change the application code"));
  const prompt = el("textarea");
  prompt.rows = 7;
  prompt.value = a.prompt || "";
  prompt.placeholder = _("You are a meticulous test writer. Read the given files, write tests for the missing cases, run them and report briefly…");
  const tools = input((a.tools || []).join(", "), _("empty: all · e.g. read_file, grep, glob, list_dir, git"));
  const model = input(a.model, _("empty: the main agent · brain, fast or provider:model"));
  const steps = el("input");
  steps.type = "number"; steps.min = 1; steps.max = 200; steps.value = a.max_steps || 40;
  const where = el("select");
  for (const [v, t] of [["user", _("In every project (~/.alice/agents)")], ["project", _("Only in this project (.alice/agents)")]]) {
    const o = el("option", "", t); o.value = v; where.appendChild(o);
  }
  where.value = a.where || "user";
  const err = el("div", "prp-chip bad");
  err.hidden = true;
  const save = el("button", "btn accent", a.editing ? _("Save") : _("Add"));
  const cancel = el("button", "act", _("Cancel"));
  cancel.addEventListener("click", () => { AGP.editing = null; drawAgentDefs(box, defs); });
  save.addEventListener("click", async () => {
    save.disabled = true;
    const r = await api("/api/agents/save", { name: name.value, description: desc.value, prompt: prompt.value,
      tools: tools.value.split(",").map((t) => t.trim()).filter(Boolean), model: model.value,
      max_steps: Number(steps.value) || 40, where: where.value });
    save.disabled = false;
    if (!r || !r.ok) { err.textContent = (r && r.error) || _("could not save"); err.hidden = false; return; }
    AGP.editing = null;
    toast(r.note || _("saved"));
    renderAgentsPane();
  });
  const acts = el("div", "prp-acts");
  acts.append(save, cancel);
  f.append(field(_("Name"), name), field(_("When to use it"), desc), field(_("Instructions"), prompt), field(_("Tools"), tools),
    field(_("Model"), model), field(_("Max steps"), steps), field(_("Where"), where), err, acts);
  return f;
}

/* ================================================================== Workflows
   Runs of the workflow engine (alice/workflow/engine.py): a script that fans out many subagents. One card per run at
   the top of the Agents panel, plus a line above the composer while a run is working. The cards are built once and
   then patched in place: a run can send hundreds of updates, and redrawing would lose scroll, selection and what is
   folded open. Everything a run says (names, labels, log, result) is untrusted text and only goes into textContent. */
const WF = { runs: new Map(), cards: new Map(), open: new Map(), box: null, list: null, more: null, all: false,
  tick: 0, touched: new Map(), timer: 0, dirty: new Set(), at: 0, again: false, busy: false, session: null };
const WF_SHOWN = 12;  // older runs wait behind "Show all"
const WF_STATUS = { queued: [_("Queued"), "none"], running: [_("Working"), "pending"], done: [_("Done"), "success"],
  failed: [_("Error"), "failure"], cached: [_("Kept from the earlier run"), "cached"], stopped: [_("Stopped"), "none"] };
const wfStatus = (s) => (Object.prototype.hasOwnProperty.call(WF_STATUS, s) ? WF_STATUS[s] : [String(s || ""), "none"]);
// Writes only when the text changed, so an unchanged node keeps its selection and costs no layout.
function wfText(node, text) { if (node._t !== text) { node._t = text; node.textContent = text; } }
function wfClass(node, cls) { if (node.className !== cls) node.className = cls; }
function wfAgents(run) { return (run.phases || []).flatMap((p) => p.agents || []); }
function wfCount(agents) {
  const c = { total: agents.length, over: 0, failed: 0 };
  for (const a of agents) {
    if (a.status !== "queued" && a.status !== "running") c.over++;
    if (a.status === "failed") c.failed++;
  }
  return c;
}
// The snapshot's seconds are from when it was made; a running clock goes on from there.
function wfSecs(run, secs, running) {
  return fmtSecs(Math.max(0, Math.round((secs || 0) + (running ? (performance.now() - run._at) / 1000 : 0))));
}
function wfTokens(run) {
  const spent = run.spent || 0;
  if (run.budget) return _("{spent} of {budget} tokens", { spent: fmtTok(spent), budget: fmtTok(run.budget) });
  return spent ? _("{n} tokens", { n: fmtTok(spent) }) : "";
}
const wfVisible = () => PREFS.panel && PREFS.tab === "agents" && !!WF.box && WF.box.isConnected;
const wfMine = (run) => !run.sid || !S.status.session || run.sid === S.status.session;
// Newest first by the number in the id. The order never depends on the status: a moving card would lose its scroll.
function wfOrder() {
  const num = (r) => Number((/\d+/.exec(r.id) || [0])[0]);
  return [...WF.runs.values()].sort((a, b) => num(b) - num(a) || String(b.id).localeCompare(String(a.id)));
}
function wfPut(run) {
  run._at = performance.now();
  WF.runs.set(run.id, run);
  WF.dirty.add(run.id);
}
function onWorkflowEvent(ev) {
  if (!ev.id || !wfMine(ev)) return;
  WF.touched.set(ev.id, ++WF.tick);
  WF.at = performance.now();
  wfPut(ev);
  wfSoon();
}
function wfSoon() { if (!WF.timer) WF.timer = setTimeout(() => { WF.timer = 0; wfDraw(); }, 200); }
async function loadWorkflows() {
  if (WF.busy) { WF.again = true; return; }
  WF.busy = true;
  const from = WF.tick, session = S.status.session;
  let r = null;
  try { r = await api("/api/workflows"); } finally { WF.busy = false; }
  WF.at = performance.now();
  if (WF.again) { WF.again = false; setTimeout(loadWorkflows, 50); }
  if (!r || !Array.isArray(r.runs) || session !== S.status.session) return;
  const listed = new Set(r.runs.map((x) => x.id));
  // An event that came while the list was on its way is newer than the list.
  const newer = (id) => (WF.touched.get(id) || 0) > from;
  for (const id of [...WF.runs.keys()]) if (!listed.has(id) && !newer(id)) wfForget(id);
  for (const run of r.runs) if (run.id && wfMine(run) && !newer(run.id)) wfPut(run);
  wfDraw();
}
function wfForget(id) {
  const v = WF.cards.get(id);
  if (v) v.root.remove();
  WF.cards.delete(id);
  WF.runs.delete(id);
  WF.touched.delete(id);
  WF.dirty.delete(id);
}
// Another chat came to the front (applyStatus): its workflows are other ones.
function onWorkflowSession() {
  if (WF.session === S.status.session) return;
  WF.session = S.status.session;
  for (const id of [...WF.runs.keys()]) wfForget(id);
  WF.open.clear();
  WF.all = false;
  wfDraw();
  loadWorkflows();
}
async function wfAct(btn, path, id) {
  btn.disabled = true;
  const r = await api(path, { id });
  if (!r || !r.ok) { toast((r && r.error) || _("didn't work")); btn.disabled = false; }
  else if (r.note) toast(r.note);
  loadWorkflows();
}
// Keeps the box where it is and swaps only what follows it: detaching it would reset the scroll of log and result.
function wfMount(body, rest) {
  if (!WF.box) {
    WF.box = el("div", "prp wf-box");
    const head = el("div", "prp-head");
    head.append(el("b", "", _("Workflows")), el("span", "grow"), iconAct(IC.reload, _("Refresh"), loadWorkflows));
    WF.list = el("div", "prp");
    WF.more = el("button", "act", "");
    WF.more.addEventListener("click", () => { WF.all = true; wfDraw(); });
    WF.box.append(head, WF.list, WF.more);
  }
  if (WF.box.parentNode !== body) body.replaceChildren(WF.box, rest);
  else {
    for (const n of [...body.children]) if (n !== WF.box && n !== rest) n.remove();
    body.appendChild(rest);
  }
  wfDraw();
}
function wfDraw() {
  wfDrawBar();
  if (!wfVisible()) return;
  const runs = wfOrder(), shown = WF.all ? runs : runs.slice(0, WF_SHOWN);
  WF.box.hidden = !runs.length;
  WF.more.hidden = shown.length === runs.length;
  wfText(WF.more, _("Show all ({n})", { n: runs.length }));
  // New runs push the oldest card out of the short list.
  const keep = new Set(shown.map((r) => r.id));
  for (const [id, v] of WF.cards) if (!keep.has(id)) { v.root.remove(); WF.cards.delete(id); }
  shown.forEach((run, i) => {
    let v = WF.cards.get(run.id);
    if (!v) { v = wfCard(run.id); WF.cards.set(run.id, v); WF.dirty.add(run.id); }
    if (WF.list.children[i] !== v.root) WF.list.insertBefore(v.root, WF.list.children[i] || null);
    if (WF.dirty.delete(run.id)) wfUpdate(v, run);
  });
}
function wfFold(title) {
  const d = el("details", "wf-fold"), s = el("summary"), pre = el("pre", "wf-text");
  const label = el("span", "", title);
  s.append(svg(IC.chev), label);
  d.append(s, pre);
  return { root: d, label, pre };
}
function wfCard(id) {
  const v = { id, root: el("div", "prp-card wf"), phases: new Map(), stick: true };
  v.head = el("button", "wf-head");
  v.dot = el("span", "prp-dot");
  v.name = el("span", "prp-title");
  v.head.append(svg(IC.chev, "tchev"), v.dot, v.name);
  v.head.addEventListener("click", () => wfToggle("run/" + id, !v.root.classList.contains("open"), id));
  v.meta = el("div", "prp-meta");
  v.bar = progressBar(0, 0);
  v.bar.classList.add("wf-bar");
  v.bar.title = _("Token budget");
  v.body = el("div", "wf-body");
  v.desc = el("div", "prp-status");
  v.plist = el("div", "wf-phases");
  v.error = el("div", "wf-error");
  v.log = wfFold(_("Log"));
  v.result = wfFold(_("Result"));
  v.path = el("div", "prp-foot");
  // The log is filled only while it is open; it follows the end unless the user scrolled up.
  v.log.root.addEventListener("toggle", () => { WF.dirty.add(id); wfDraw(); });
  v.log.pre.addEventListener("scroll", () => {
    v.stick = v.log.pre.scrollHeight - v.log.pre.scrollTop - v.log.pre.clientHeight < 24;
  }, { passive: true });
  v.body.append(v.desc, v.plist, v.error, v.log.root, v.result.root, v.path);
  v.acts = el("div", "prp-acts");
  v.stop = el("button", "act", _("Stop"));
  v.stop.addEventListener("click", () => wfAct(v.stop, "/api/workflows/stop", id));
  v.resume = el("button", "act", _("Resume"));
  v.resume.title = _("Runs the script again; agents that already finished are not run twice");
  v.resume.addEventListener("click", () => wfAct(v.resume, "/api/workflows/resume", id));
  v.acts.append(v.stop, v.resume);
  v.root.append(v.head, v.meta, v.bar, v.body, v.acts);
  return v;
}
function wfToggle(key, open, id) { WF.open.set(key, open); WF.dirty.add(id); wfDraw(); }
function wfMeta(v, run) {
  const c = wfCount(wfAgents(run));
  const bits = [wfStatus(run.status)[0]];
  if (c.total) bits.push(_("{done}/{total} agents", { done: c.over, total: c.total }));
  if (c.failed) bits.push(_("{n} failed", { n: c.failed }));
  bits.push(wfSecs(run, run.secs, run.status === "running"));
  const tok = wfTokens(run);
  if (tok) bits.push(tok);
  wfText(v.meta, bits.join(" · "));
}
function wfUpdate(v, run) {
  const running = run.status === "running";
  if (running) v.seen = true;  // a run watched to its end stays open with its result
  const open = WF.open.has("run/" + run.id) ? WF.open.get("run/" + run.id) : !!v.seen;
  v.root.classList.toggle("open", open);
  v.head.setAttribute("aria-expanded", String(open));
  const [label, cls] = wfStatus(run.status);
  wfClass(v.dot, "prp-dot " + cls);
  v.dot.title = label;
  wfText(v.name, run.name || run.id);
  v.head.title = `${run.id} · ${run.name || ""}`;
  wfMeta(v, run);
  v.bar.hidden = !run.budget;
  if (run.budget) {
    const part = Math.min(1, (run.spent || 0) / run.budget);
    v.bar.firstElementChild.style.width = `${100 * part}%`;
    v.bar.classList.toggle("hot", part > 0.9);
  }
  v.stop.hidden = !running;
  v.resume.hidden = running || !run.resumable;
  if (v.last !== run.status) { v.last = run.status; v.stop.disabled = v.resume.disabled = false; }
  v.acts.hidden = v.stop.hidden && v.resume.hidden;
  v.body.hidden = !open;
  if (!open) return;
  wfText(v.desc, run.description || "");
  v.desc.hidden = !run.description;
  wfPhases(v, run);
  wfText(v.error, run.error || "");
  v.error.hidden = !run.error;
  const log = run.log || [];
  v.log.root.hidden = !log.length;
  wfText(v.log.label, _("Log ({n})", { n: log.length }));
  if (v.log.root.open) {
    wfText(v.log.pre, log.join("\n"));
    if (v.stick) v.log.pre.scrollTop = v.log.pre.scrollHeight;
  }
  v.result.root.hidden = !run.result;
  wfText(v.result.pre, run.result || "");
  wfText(v.path, run.script_path ? _("Script: {path}", { path: run.script_path }) : "");
  v.path.hidden = !run.script_path;
}
function wfPhases(v, run) {
  const seen = new Map(), used = new Set();
  let at = 0;
  for (const p of run.phases || []) {
    const agents = p.agents || [], title = p.title || "";
    // A script may use a title twice, so its count is part of the key.
    const nth = (seen.get(title) || 0) + 1;
    seen.set(title, nth);
    if (!title && !agents.length) continue;
    const key = `${nth}/${title}`;
    used.add(key);
    let g = v.phases.get(key);
    if (!g) {
      g = { root: el("div", "wf-phase"), head: el("button", "wf-phase-head"), name: el("b", ""), count: el("span", "wf-num"),
        bar: progressBar(0, 0), detail: el("div", "prp-meta"), rows: el("div", "wf-rows"), agents: new Map() };
      g.head.append(svg(IC.chev, "tchev"), g.name, el("span", "grow"), g.bar, g.count);
      const root = g.root;
      g.head.addEventListener("click", () => wfToggle(`${v.id}/${key}`, !root.classList.contains("open"), v.id));
      g.root.append(g.head, g.detail, g.rows);
      v.phases.set(key, g);
    }
    if (v.plist.children[at] !== g.root) v.plist.insertBefore(g.root, v.plist.children[at] || null);
    at++;
    const c = wfCount(agents), over = c.total > 0 && c.over === c.total;
    const k = `${v.id}/${key}`;
    const open = WF.open.has(k) ? WF.open.get(k) : c.total > 0 && (!over || c.failed > 0);
    wfClass(g.root, "wf-phase" + (open ? " open" : "") + (c.total ? "" : " idle") + (c.failed ? " bad" : ""));
    g.head.setAttribute("aria-expanded", String(open));
    wfText(g.name, title || _("Agents"));
    g.name.title = title;
    wfText(g.count, c.total ? `${c.over}/${c.total}` : "");
    g.bar.hidden = !c.total;
    g.bar.firstElementChild.style.width = c.total ? `${(100 * c.over) / c.total}%` : "0";
    wfText(g.detail, p.detail || "");
    g.detail.hidden = !open || !p.detail;
    g.rows.hidden = !open;
    if (open) wfRows(g, run, agents);
  }
  for (const [key, g] of v.phases) if (!used.has(key)) { g.root.remove(); v.phases.delete(key); }
}
function wfRows(g, run, agents) {
  const used = new Set();
  agents.forEach((a, i) => {
    used.add(a.n);
    let r = g.agents.get(a.n);
    if (!r) {
      r = { root: el("div", "wf-row"), dot: el("span", "prp-dot"), label: el("span", "wf-label"), last: el("span", "wf-last"),
        num: el("span", "wf-num") };
      r.root.append(r.dot, r.label, r.num, r.last);
      g.agents.set(a.n, r);
    }
    if (g.rows.children[i] !== r.root) g.rows.insertBefore(r.root, g.rows.children[i] || null);
    const [label, cls] = wfStatus(a.status);
    wfClass(r.dot, "prp-dot " + cls);
    r.dot.title = label;
    wfText(r.label, a.label || `#${a.n}`);
    const last = a.status === "queued" ? "" : a.last || "";
    wfText(r.last, last);
    r.last.hidden = !last;
    r.root.title = [`#${a.n} · ${label}${a.model ? " · " + a.model : ""}`, a.label, last].filter(Boolean).join("\n");
    wfNums(r, run, a);
  });
  for (const [n, r] of g.agents) if (!used.has(n)) { r.root.remove(); g.agents.delete(n); }
}
function wfNums(r, run, a) {
  const bits = [];
  if (a.steps) bits.push(_("{n} steps", { n: a.steps }));
  if (a.tokens) bits.push(fmtTok(a.tokens));
  if (a.status !== "queued" && a.status !== "cached") bits.push(wfSecs(run, a.secs, a.status === "running"));
  wfText(r.num, bits.join(" · "));
}
// The line above the composer while a workflow runs; it stays there when ALICE's own turn is over.
function wfDrawBar() {
  let bar = document.getElementById("wfbar");
  const runs = wfOrder().filter((r) => r.status === "running");
  if (!bar) {
    if (!runs.length) return;
    bar = el("button", "");
    bar.id = "wfbar";
    bar.title = _("Open the workflow in the side panel");
    bar.append(svg(IC.spark, "spark"), el("span", "pb-count"), el("span", "pb-text"), el("span", "pb-next"));
    bar.addEventListener("click", () => openPanel("agents"));
    $("#planbar").before(bar);
  }
  bar.hidden = !runs.length;
  if (!runs.length) return;
  const c = wfCount(runs.flatMap(wfAgents));
  wfText(bar.children[1], c.total ? `${c.over}/${c.total}` : "");
  wfText(bar.children[2], runs.length > 1 ? _("{n} workflows are running", { n: runs.length })
    : _("Workflow: {name}", { name: runs[0].name || runs[0].id }));
  const phase = (runs[0].phases || []).filter((p) => (p.agents || []).some((a) => a.status === "running")).pop();
  wfText(bar.children[3], [runs.length === 1 && phase ? phase.title : "", wfSecs(runs[0], runs[0].secs, true)]
    .filter(Boolean).join(" · "));
}
setInterval(() => {
  if (document.hidden) return;
  const live = [...WF.runs.values()].filter((r) => r.status === "running");
  if (!live.length) return;
  wfDrawBar();
  if (wfVisible()) {
    for (const run of live) {
      const v = WF.cards.get(run.id);
      if (!v) continue;
      wfMeta(v, run);
      if (v.body.hidden) continue;
      const working = wfAgents(run).filter((a) => a.status === "running");
      for (const g of v.phases.values()) {
        if (g.rows.hidden) continue;
        for (const a of working) if (g.agents.has(a.n)) wfNums(g.agents.get(a.n), run, a);
      }
    }
  }
  // No event for a while: one may have been lost with the connection, and the line would stay forever.
  if (performance.now() - WF.at > 20000) loadWorkflows();
}, 1000);
// The event table is in main.js, which loads after this file.
document.addEventListener("DOMContentLoaded", () => { handlers.workflow = onWorkflowEvent; });
