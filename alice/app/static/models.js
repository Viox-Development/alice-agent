/* Settings → Models (#1100), drawn with the Atelier design language (atelier.css, docs/DESIGN.md).

   The page answers three questions in order:
   1. What does each part of ALICE use? One row per job (main model, quick tasks, voice, images): what the job is for,
      the model it uses now, and whether ALICE picks it or you did. A tap opens a list of the models that suit that job.
      A model you picked that its provider no longer offers is marked, with its replacement one press away.
   2. How hard does the main model think? The effort choice.
   3. Which providers are ready? One row per provider with its state; a tap shows its models, each with a switch that
      keeps it in or out of the automatic choice.
   The scoring weights and the full role orders stay under "Advanced".

   Uses ui.js's helpers (openMenu, menuItem, pinModel, hideModel, provLabel, scorePane, thinkOptions, setThinking,
   showSettings), settings.js's segmented control and app.js's el/svg/IC. Rows carry data-settings-row so the settings
   window's search finds them. */

const MODEL_ROLES = [
  // role, tint, icon, name, what it does
  ["brain", "violet", "brain", () => _("Main model"), () => _("Answers your messages and does the work")],
  ["fast", "yellow", "bolt", () => _("Quick tasks"), () => _("Titles, summaries and other small jobs in the background")],
  ["voice", "pink", "sound", () => _("Voice"), () => _("Spoken replies when you talk to ALICE")],
  ["vision", "aqua", "screen", () => _("Images"), () => _("Reads pictures and screenshots you send")],
];
// Which providers are open survives the page redrawing after a change.
const _modelsOpenSet = new Set();
let _modelsRefetched = false;

function mdlIcon(name) { return svg(IC[name] || IC.spark, "at-i"); }

function mdlRoleName(role) {
  const r = MODEL_ROLES.find((x) => x[0] === role);
  return r ? r[3]() : role;
}

/* The model a job uses now: the one you picked, or the first ready one in its automatic order. */
function mdlCurrent(role, data) {
  const all = data.all || {};
  const picked = (all.pins || {})[role];
  if (picked) return { ref: picked, picked: true };
  const rows = (data.models || {})[role] || [];
  const ready = rows.find((r) => r.ok);
  return { ref: ready ? ready.ref : "", picked: false };
}

/* The models that suit a job, from every provider that is on and shown. Images only lists models that read pictures. */
function mdlChoices(role, all) {
  const out = [];
  for (const p of all.providers || []) {
    if (!p.enabled || p.hidden) continue;
    const rows = p.models.filter((x) => !x.hidden && !x.twin && x.chat !== false && !x.retired &&
      (role !== "vision" || x.vision) && (role !== "brain" || x.main !== false));
    if (rows.length) out.push([p, rows]);
  }
  return out;
}

function mdlPicker(anchor, role, data) {
  const all = data.all || {};
  const cur = mdlCurrent(role, data);
  const pick = async (ref) => { await pinModel(ref, role); showSettings("models"); };
  openMenu(anchor, (m) => {
    m.appendChild(el("div", "menu-title", mdlRoleName(role)));
    const find = el("input", "menu-find"); find.type = "search"; find.placeholder = _("Search models");
    find.setAttribute("aria-label", find.placeholder);
    m.appendChild(find);
    menuItem(m, IC.spark, _("Automatic"), _("ALICE picks a ready model and moves to the next one at its limit"),
      () => pick("reset"), !cur.picked);
    const groups = mdlChoices(role, all);
    if (!groups.length) m.appendChild(el("div", "menu-title", _("No model suits this job yet. Add a key under Keys.")));
    for (const [p, rows] of groups) {
      m.appendChild(el("div", "menu-title", provLabel(p)));
      for (const x of rows) menuItem(m, null, x.model, x.ok ? "" : x.status, () => pick(x.ref), cur.picked && cur.ref === x.ref);
    }
    find.addEventListener("input", () => {
      const q = find.value.trim().toLowerCase();
      $$(".mi", m).forEach((b) => { b.hidden = !!q && !b.textContent.toLowerCase().includes(q); });
      $$(".menu-title", m).forEach((t, i) => { t.hidden = !!q && i > 0; });
    });
    setTimeout(() => find.focus(), 0);
  }, "right", true);
}

/* One job: its mark, what it is for, the model it uses and who chose it. */
function mdlRoleRows(data, i) {
  const all = data.all || {};
  const retired = Object.fromEntries((all.retired || []).map((x) => [x.role, x]));
  const out = [];
  for (const [role, tint, icon, name, about] of MODEL_ROLES) {
    const cur = mdlCurrent(role, data);
    const gone = retired[role];
    const row = el("button", "at-row mdl-role" + (gone ? " is-warn" : ""));
    row.dataset.settingsRow = "";
    row.dataset.tint = tint;
    row.dataset.role = role;
    const ic = el("span", "at-ic"); ic.appendChild(mdlIcon(icon));
    const t = el("span", "at-row-t");
    t.append(el("b", "", name()), el("small", "", about()));
    const v = el("span", "at-row-c");
    const model = el("span", "at-row-v", cur.ref ? shortModel(cur.ref) : _("no model"));
    model.title = cur.ref || "";
    const chip = el("span", "at-chip", gone ? _("no longer offered") : cur.picked ? _("Your pick") : _("Automatic"));
    if (gone) chip.dataset.tint = "yellow";
    v.append(model, chip);
    row.append(ic, t, v, svg(IC.chev || IC.fwd, "at-i at-chev"));
    row.setAttribute("aria-label", _("{role}: {model}. Change", { role: name(), model: cur.ref ? shortModel(cur.ref) : _("no model") }));
    row.addEventListener("click", () => mdlPicker(row, role, data));
    out.push(row);
    if (gone) {
      // The pick its provider retired: say so under it and offer the replacement in one press.
      const fix = el("div", "at-row is-stack is-warn mdl-fix");
      fix.dataset.settingsRow = "";
      const ft = el("div", "at-row-t");
      ft.appendChild(el("small", "", _("{role}: {model} is no longer offered by its provider.",
        { role: name(), model: shortModel(gone.ref) })));
      const fc = el("div", "at-row-c");
      if (gone.suggest) {
        const use = el("button", "at-btn is-p is-sm", _("Use {model}", { model: shortModel(gone.suggest) }));
        use.addEventListener("click", async () => { await pinModel(gone.suggest, role); showSettings("models"); });
        fc.appendChild(use);
      }
      const auto = el("button", "at-btn is-sm", _("Back to automatic"));
      auto.addEventListener("click", async () => { await pinModel("reset", role); showSettings("models"); });
      fc.appendChild(auto);
      fix.append(ft, fc);
      out.push(fix);
    }
  }
  const g = el("div", "at-group at-in");
  g.style.setProperty("--i", i);
  g.append(...out);
  return g;
}

function mdlSec(title, i, extra) {
  const s = el("div", "at-sec at-in");
  s.style.setProperty("--i", i);
  s.appendChild(el("h3", "", title));
  if (extra) s.appendChild(extra);
  return s;
}

/* A provider's state in a few words, and the tint of its chip. */
function mdlProvState(p) {
  const failing = p.enabled && !p.hidden && !p.models.length && !!p.error;
  if (p.hidden) return ["hidden", "gray", _("hidden"), _("Left out of the automatic choice and the model menu")];
  if (failing) return ["off", "red", _("error"), _("the models aren't answering: {error}", { error: p.error.slice(0, 200) })];
  if (p.enabled && p.models.length) {
    const shown = p.models.filter((x) => !x.hidden && !x.retired).length;
    return ["ok", "green", _("ready"), _("{shown}/{total} models on", { shown, total: p.models.length })];
  }
  if (p.enabled) return ["off", "gray", _("no model"), _("no model")];
  return ["off", "yellow", _("waiting"), p.name === "chatgpt" ? _("not signed in") : _("no {key}", { key: p.key || _("key") })];
}

/* Which jobs a model is picked for, so the provider list shows where each pick lives. */
function mdlPickedFor(ref, all) {
  return Object.entries(all.pins || {}).filter(([, r]) => r === ref).map(([role]) => mdlRoleName(role));
}

function mdlProviders(pane, all, i) {
  const rank = (p) => {
    const [st] = mdlProvState(p);
    return p.hidden ? 4 : st === "ok" ? 1 : p.enabled ? 2 : 3;
  };
  const provs = (all.providers || []).slice().sort((a, b) =>
    (rank(a) - rank(b)) || (b.models.length - a.models.length) || provLabel(a).localeCompare(provLabel(b)));
  const ready = provs.filter((p) => mdlProvState(p)[0] === "ok").length;
  pane.appendChild(mdlSec(_("Providers · {ready}/{total} ready", { ready, total: provs.length }), i));
  const find = el("input", "at-field mdl-find at-in"); find.type = "search"; find.placeholder = _("Search models");
  find.setAttribute("aria-label", find.placeholder);
  find.style.setProperty("--i", i + 1);
  const group = el("div", "at-group mdl-provs at-in");
  group.style.setProperty("--i", i + 2);
  pane.append(find, group);
  const draw = () => {
    group.replaceChildren();
    const q = find.value.trim().toLowerCase();
    for (const p of provs) {
      const rows = p.models.filter((x) => !q || x.ref.toLowerCase().includes(q));
      if (q && !rows.length) continue;
      const [st, tint, label, about] = mdlProvState(p);
      const open = _modelsOpenSet.has(p.name) || !!q;
      const head = el("button", "at-row mdl-prov" + (st === "ok" ? "" : " is-off"));
      head.dataset.settingsRow = "";
      head.setAttribute("aria-expanded", open ? "true" : "false");
      const ic = el("span", "at-ic"); ic.dataset.tint = tint; ic.appendChild(mdlIcon("plug"));
      const t = el("span", "at-row-t");
      t.append(el("b", "", provLabel(p)), el("small", "", about));
      const chip = el("span", "at-chip", label); chip.dataset.tint = tint;
      const chev = svg(IC.chev || IC.fwd, "at-i at-chev" + (open ? " is-open" : ""));
      head.append(ic, t, chip, chev);
      head.addEventListener("click", () => {
        _modelsOpenSet.has(p.name) ? _modelsOpenSet.delete(p.name) : _modelsOpenSet.add(p.name);
        draw();
      });
      group.appendChild(head);
      if (!open) continue;
      const body = el("div", "mdl-body");
      const acts = el("div", "at-row mdl-acts");
      if (!p.enabled && !p.hidden) {
        const add = el("button", "at-btn is-p is-sm", p.name === "chatgpt" ? _("Sign in") : _("Add a key"));
        add.addEventListener("click", () => showSettings(p.name === "chatgpt" ? "setup" : "apikeys"));
        acts.appendChild(add);
      }
      const hb = el("button", "at-btn is-sm", p.hidden ? _("Show") : _("Hide"));
      hb.title = p.hidden ? _("Put it back in the automatic chain") : _("Don't use it in the automatic chain or the model menu");
      hb.addEventListener("click", async () => { await hideModel(p.name, !p.hidden, provLabel(p)); showSettings("models"); });
      acts.appendChild(hb);
      body.appendChild(acts);
      for (const x of rows) {
        const r = el("div", "at-row mdl-model" + (x.hidden || x.retired ? " is-off" : "") + (x.retired ? " is-warn" : ""));
        r.dataset.settingsRow = "";
        const mt = el("div", "at-row-t");
        const name = el("b", "at-mono", x.model);
        const used = mdlPickedFor(x.ref, all);
        mt.append(name, el("small", "", used.length ? _("Your pick for {jobs}", { jobs: used.join(", ") }) :
          x.tested ? x.status : (x.ok ? _("ready · not measured") : x.status)));
        const c = el("div", "at-row-c");
        const q = el("span", "mdl-q"); q.title = _("Quality score"); q.style.setProperty("--q", (x.quality || 0) + "%");
        const sw = el("button", "at-switch");
        sw.setAttribute("role", "switch");
        sw.setAttribute("aria-checked", x.hidden ? "false" : "true");
        sw.setAttribute("aria-label", _("Use {model} in the automatic choice", { model: x.model }));
        sw.addEventListener("click", async () => { await hideModel(x.ref, !x.hidden); showSettings("models"); });
        c.append(q, sw);
        r.append(mt, c);
        body.appendChild(r);
      }
      group.appendChild(body);
    }
    if (!group.children.length) {
      const empty = el("div", "at-empty");
      empty.appendChild(el("p", "", _("No matching models.")));
      group.appendChild(empty);
    }
  };
  find.addEventListener("input", draw);
  draw();
}

function modelsPage(pane, data) {
  const all = data.all || { providers: [] };
  pane.classList.add("mdl-page");
  // The settings window turns the heading and the line under it into the page's tinted head (settings.js stShape).
  pane.append(el("h2", "", _("Models")),
    el("p", "", _("ALICE picks a free model for each job and moves to the next one when one hits its limit. You can pick one yourself for any job.")));

  pane.appendChild(mdlSec(_("What each job uses"), 1));
  pane.appendChild(mdlRoleRows(data, 2));

  // Effort: how long the main model thinks before it answers.
  pane.appendChild(mdlSec(_("Effort"), 3));
  const eg = el("div", "at-group at-in"); eg.style.setProperty("--i", 4);
  const er = el("div", "at-row is-stack");
  er.dataset.settingsRow = "";
  const et = el("div", "at-row-t");
  et.append(el("b", "", _("How hard the main model thinks")), el("small", "", (thinkLabel() || ["", ""])[1]));
  const ec = el("div", "at-row-c");
  ec.appendChild(segmented(thinkOptions().map(([k, [l]]) => [k, l]), S.status.thinking_effective || S.status.thinking,
    (v) => setThinking(v)));
  er.append(et, ec);
  eg.appendChild(er);
  pane.appendChild(eg);

  mdlProviders(pane, all, 5);

  // Advanced: the scoring weights and each job's full order.
  const adv = el("details", "mdl-adv");
  adv.appendChild(el("summary", "", _("Advanced: scoring weights and role orders")));
  adv.appendChild(scorePane());
  const chains = el("div", "mdl-chains");
  for (const [role, rows] of Object.entries(data.models || {})) {
    const c = el("div", "at-group mdl-chain");
    const h = el("div", "at-row");
    const ht = el("div", "at-row-t"); ht.appendChild(el("b", "", _("{role} order", { role: mdlRoleName(role) })));
    h.appendChild(ht);
    c.appendChild(h);
    const ol = el("ol");
    for (const r of rows) {
      const li = el("li", r.ok ? "is-ok" : "");
      li.append(el("span", "at-mono", r.ref), el("small", "", r.status));
      ol.appendChild(li);
    }
    c.appendChild(ol);
    chains.appendChild(c);
  }
  adv.appendChild(chains);
  pane.appendChild(adv);

  // The page opened with the last known model lists; when fresh ones are still being read, show them once they land.
  if (all.refreshing && !_modelsRefetched) {
    _modelsRefetched = true;
    setTimeout(() => { if (pane.isConnected) showSettings("models"); }, 4000);
  } else if (!all.refreshing) {
    _modelsRefetched = false;
  }
}
