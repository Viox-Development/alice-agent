/* Settings, the Connections pages: Services, Model keys and accounts, Cloud and phone. Built with the kit in
   settings.js. cliproxySection is also used by the setup wizard (wizard.js), so it stays a global that draws into any box. */

/* ================================================================== Services */
/* Every service on one page, each with its own key: a key is entered on the service's line, not on another page.
   Google (the client, Calendar, Drive and the Gmail accounts) is one section, and the keys no service file names (the
   GitHub token, ElevenLabs, TypeSafe) are under Other services (#1154, items 30 to 33 of #1158). */
const SX_GOOGLE = new Set(["google_calendar", "google_workspace"]);
// what each key that isn't a service file's is for, said where it's entered
const SX_OTHER_KEYS = { "GITHUB_TOKEN": () => _("The git and GitHub tools: cloning, commit and push, pull requests"),
  "ELEVENLABS_API_KEY": () => _("ALICE's voice and speech to text with ElevenLabs"), "TYPESAFE_API_KEY": () => _("The Jev decider") };
SX_DRAW.connect = async () => {
  const [d0, a0, k0, s0] = await Promise.all([api("/api/connect"), api("/api/assistant"), api("/api/keys"), api("/api/setup")]);
  const d = d0 || {}, assistant = a0 || {}, keys = (k0 && k0.keys) || [], setup = s0 || {};
  const page = sxPage(_("Services"), _("Connects services to ALICE. Keys stay in ~/.alice/.env; a service of your own is added at the bottom of this page."));
  for (const e of d.errors || []) page.appendChild(sxNote(e, "warn"));
  // a key in parts (an id and a secret) is one entry; the service names its first part
  const partsOf = (env) => keys.filter((x) => x.key === env || x.part_of === env);
  const byKey = Object.fromEntries(keys.map((x) => [x.key, x]));
  const isModel = (x) => !!(x.provider || (byKey[x.part_of] || {}).provider);
  const conns = d.connectors || [];
  const line = (c) => {
    // The state is short; a long explanation ("… missing — page → Bot → Reset Token") goes on its own line below.
    const [short, ...more] = String(c.ready ? _("ready") : c.status || _("not ready")).split(" — ");
    const meta = el("div");
    meta.appendChild(sxText("div", "sx-item-m", (c.ready ? _("ready") : c.env ? _("no key") : short) + (c.description ? " · " + c.description : "")));
    if (more.length) meta.appendChild(sxText("div", "sx-item-m is-help", more.join(" — ")));
    const acts = [];
    if (c.kind === "oauth2") {
      acts.push(sxBtn(c.ready ? _("Sign out") : _("Connect"), async () => {
        const r = c.ready ? await api("/api/connect/logout", { name: c.name }) : await api("/api/connect/auth", { name: c.name });
        toast((r && (r.note || r.error)) || (c.ready ? _("Signed out") : _("Check the browser")));
        sxRedraw();
      }, c.ready ? "q" : ""));
    }
    const parts = c.env && !SX_GOOGLE.has(c.name) ? partsOf(c.env) : [];
    const it = parts.length ? sxKey(parts, { title: c.title, sub: meta, acts, dot: c.ready ? "ok" : "off" })
      : sxItem(c.title, meta, acts, { dot: c.ready ? "ok" : "off" });
    it.title = (c.actions || []).join(", ") + (c.help ? "\n" + c.help : "");
    return it;
  };
  const rest = conns.filter((c) => !SX_GOOGLE.has(c.name));
  const ready = rest.filter((c) => c.ready).length;
  const list = sxSection(page, _("Services"), _("{ready} of {total} ready.", { ready, total: rest.length }));
  for (const c of rest.slice().sort((a, b) => b.ready - a.ready)) list.appendChild(line(c));
  if (!rest.length) list.appendChild(sxEmpty(_("No services yet.")));

  sxGoogle(page, setup.google || { steps: [] }, conns.filter((c) => SX_GOOGLE.has(c.name)).map(line), assistant, partsOf("GOOGLE_CLIENT_ID"));

  // the keys no service file names and no model provider uses
  const named = new Set(conns.map((c) => c.env).filter(Boolean));
  const other = new Map();
  for (const k of keys.filter((x) => !isModel(x) && !named.has(x.part_of || x.key))) {
    const id = k.part_of || k.key;
    if (!other.has(id)) other.set(id, []);
    other.get(id).push(k);
  }
  if (other.size) {
    const s = sxSection(page, _("Other services"));
    for (const [id, parts] of [...other.entries()].sort(([, a], [, b]) => b.every((p) => p.set) - a.every((p) => p.set))) {
      const what = SX_OTHER_KEYS[id];
      s.appendChild(sxKey(parts, what && !parts.every((p) => p.set) ? { sub: what() } : {}));
    }
  }
  sxNewService(page);
  return page;
};
/* A service of your own (#1158, item 7: it used to be a command line): ALICE writes an empty
   definition under ~/.alice/connect and opens it; it shows up above once it's filled in. */
function sxNewService(page) {
  const s = sxSection(page, _("Add a service"), _("Any service with an HTTP API. ALICE writes an empty definition and opens it; fill in its address and what it can do, and it shows up above with a place for its key."));
  const name = sxField(_("A short name, e.g. weather"), "", { label: _("Service name"), mono: true });
  const go = sxBtn(_("Create"), async () => {
    const n = name.value.trim().toLowerCase();
    if (!n) { name.focus(); return; }
    const r = await api("/api/connect/new", { name: n });
    if (!r || !r.ok) { toast((r && r.error) || _("didn't work")); return; }
    name.value = "";
    toast(r.opened === false ? _("Written to {path}; open it in an editor", { path: r.path })
      : r.created ? _("{path} created and opened", { path: r.path }) : _("{path} was already there; opened it", { path: r.path }));
    sxRedraw();
  }, "p");
  s.appendChild(sxLine(_("Add a service"), _("Small letters, digits, - and _; it becomes the file's name"), sxEntry(name, go), { stack: true }));
}
/* Google: the client steps until it's saved, then the Calendar and Drive connections and the Gmail accounts ALICE reads
   mail from (data: /api/setup's google, /api/assistant's gmail and google_ready). */
function sxGoogle(page, g, lines, assistant, clientKey) {
  const gs = sxSection(page, "Google", g.client ? _("Calendar, Drive and the Gmail accounts ALICE reads mail from.")
    : _("At each step \"Open\" opens the right page; do it, then go to the next. At the end, choose the downloaded file here."));
  if (!g.client) {
    const ol = el("ol", "sx-steps-list");
    (g.steps || []).forEach((st, i) => {
      const li = el("li");
      const w = el("div", "sx-steps-w");
      w.append(sxText("b", "", st.title), sxText("span", "", st.how));
      li.append(w, sxBtn(_("Open"), () => sxSetup("google_open", { step: i }), "q"));
      ol.appendChild(li);
    });
    gs.appendChild(ol);
    if (g.found_json) gs.appendChild(sxLine(_("Found in Downloads: ") + g.found_json, _("Is this the file you downloaded from Google?"),
      sxBtn(_("Use this"), () => sxSetup("google_client", { use_download: true }).then(sxDone(_("Google client saved"))).then(sxRedraw), "p")));
    const id = sxField(_("Client ID (….apps.googleusercontent.com) or the JSON content"), "");
    const secret = sxField(_("Client secret"), "", { type: "password" });
    const row = el("div", "sx-entry");
    row.append(id, secret, sxBtn(_("Save"), () => sxSetup("google_client", { text: id.value, secret: secret.value }).then(sxDone(_("Google client saved"))).then(sxRedraw), "p"));
    gs.appendChild(row);
    return;
  }
  if (clientKey.length) gs.appendChild(sxKey(clientKey, { title: _("Google client"), sub: _("saved ✓") }));
  for (const it of lines) gs.appendChild(it);
  for (const a of assistant.gmail || []) {
    const it = sxItem(_("Gmail: {account}", { account: a.account }), a.email || "", [sxBtn(_("Sign out"), async () => {
      if (!(await confirmDialog(_("Sign out of {account}?", { account: a.email || a.account }), _("ALICE stops reading this Gmail account. To use it again, sign in again in the browser."), _("Sign out")))) return;
      const x = await api("/api/assistant/action", { action: "gmail_logout", account: a.account });
      if (x && x.ok) it.remove();
      else toast((x && x.error) || _("didn't work"));
    }, "q")], { dot: "ok" });
    gs.appendChild(it);
  }
  const f = sxField(_("Account name, e.g. school"), "", { label: _("Add a Gmail account") });
  gs.appendChild(sxLine(_("Add a Gmail account"), _("Type a name for it and press Enter, then pick that account in the browser"),
    sxEntry(f, sxBtn(_("Add"), async () => {
      if (!f.value.trim()) return;
      const x = await api("/api/assistant/action", { action: "gmail_connect", account: f.value.trim() });
      toast(x && x.ok ? _("The permission page opened in the browser") : (x && x.error) || _("could not start"));
      f.value = "";
    })), { stack: true }));
}

/* ================================================================== Model keys and accounts */
/* What the models run on: the providers' keys, a local server, and the subscription accounts (the Claude Code proxy and
   ChatGPT), all on one page (#1154, item 35 of #1158). Service keys are on Services. */
SX_DRAW.apikeys = async () => {
  const d = (await api("/api/keys")) || {};
  const page = sxPage(_("Model keys and accounts"), _("Paste the key and save: it's used right away, no restart needed. They all stay on this computer in ")
    + (d.path || "~/.alice/.env") + _(". At least two model keys (e.g. Gemini + Groq) keep ALICE going when one hits its quota."));
  const byKey = Object.fromEntries((d.keys || []).map((x) => [x.key, x]));
  const isModel = (x) => !!(x.provider || (byKey[x.part_of] || {}).provider);
  // a key in parts (an id and a secret) is one entry
  const groups = new Map();
  for (const k of (d.keys || []).filter(isModel)) {
    const id = k.part_of || k.key;
    if (!groups.has(id)) groups.set(id, []);
    groups.get(id).push(k);
  }
  // a server added without a key counts as connected (#1231)
  const ready = (parts) => parts.every((p) => p.set) || !!parts[0].keyless;
  const list = [...groups.values()].sort((a, b) => ready(b) - ready(a));
  const done = list.filter(ready).length;
  const s = sxSection(page, _("Model providers"), _("{done} of {total} connected.", { done, total: list.length }));
  s.appendChild(sxLine(_("When a provider has more than one key"), "",
    sxOptions([["round-robin", _("Use them in turn")], ["fill-first", _("Switch when one runs out")]], d.strategy || "round-robin",
      (v) => api("/api/keys/strategy", { strategy: v }).then((r) => { toast(r && r.ok ? _("saved") : (r && r.error) || _("didn't work")); return !!(r && r.ok); }),
      _("When a provider has more than one key"))));
  for (const parts of list) s.appendChild(sxKey(parts));
  s.appendChild(sxServer());
  sxAccounts(page);
  return page;
};
/* The subscription accounts the models can run on, right below the providers: the Claude Code proxy and ChatGPT. */
function sxAccounts(page) {
  cliproxySection(page);
  chatgptSection(page);
}
/* One key (or one key in parts): its name, whether it is there, and Change opens the fields under it. o: on a service's
   line, its own title, state line, dot and buttons (Connect) instead of the key's. */
function sxKey(parts, o) {
  o = o || {};
  const k = parts[0];
  const many = parts.length > 1;
  const all = parts.every((p) => p.set);
  const some = parts.some((p) => p.set);
  // "Cohere (trial key free, ...)": the name, and the text in parentheses on the line below
  const m = /^(.*?)\s*\((.*)\)\s*$/.exec(k.label);
  const title = m ? m[1] : k.label, note = m ? m[2] : "";
  const pooled = !many && k.provider && k.set;
  let sub = all ? (many ? _("connected") : (k.preview || _("connected")) + (k.source === "env" ? _(" · environment variable") : ""))
    : some ? _("missing: {fields}", { fields: parts.filter((p) => !p.set).map((p) => p.field).join(", ") }) : (k.help || note || _("no key"));
  if (pooled && (k.pool || []).length > 1) sub = _("{n} keys · {ready} ready", { n: k.pool.length, ready: k.pool.filter((x) => x.state === "ready").length });
  // a server added without a key (#1231): it works as it is; a key can still be added later
  if (k.keyless) sub = _("no key needed") + (k.help ? " · " + k.help : "");
  // the last try of the saved key (#1147): a key that couldn't be tried isn't shown as plainly connected
  const tried = parts.map((p) => p.check).find(Boolean);
  if (all && tried) sub += tried.state === "works" ? _(" · works") : _(" · not tried: {error}", { error: tried.error || "" });
  // an added server: the context window its models get, read from the server or ALICE's model table (#1227)
  const cx = k.context || {};
  // short token counts (128k, 1M); the phone page has no app.js, so not its formatter
  const tok = (n) => (n >= 1e6 ? +(n / 1048576).toFixed(1) + "M" : Math.round(n / 1000) + "k");
  if (cx.max) sub += " · " + (cx.min === cx.max ? _("context {size}", { size: tok(cx.max) })
    : _("context {low} to {high}", { low: tok(cx.min), high: tok(cx.max) }));
  const wrap = el("div", "sx-key");
  const form = el("div", "sx-sub");
  form.hidden = true;
  const acts = (o.acts || []).slice();
  if (k.url) {
    const get = sxBtn(_("Get a key"), () => api("/api/open", { url: k.url }), "q");
    get.title = k.url;
    acts.push(get);
  }
  if (k.custom) acts.push(sxBtn(_("Remove"), async () => {
    if (!(await confirmDialog(_("Remove {name}?", { name: k.label }), _("Its address and key leave ALICE; to use it again, add it again."), _("Remove")))) return;
    const r = await api("/api/providers/remove", { name: k.provider });
    toast(r && r.ok ? _("{name} removed", { name: k.label }) : (r && r.error) || _("could not remove"));
    sxRedraw();
  }, "d"));
  const edit = sxBtn(all ? _("Change") : k.keyless ? _("Add a key") : _("Add"), () => {
    form.hidden = !form.hidden;
    edit.setAttribute("aria-expanded", form.hidden ? "false" : "true");
    if (!form.hidden) setTimeout(() => (form.querySelector("input") || form).focus(), 0);
  }, all || k.keyless ? "" : "p");
  edit.setAttribute("aria-expanded", "false");
  acts.push(edit);
  const item = sxItem(o.title || title, o.sub || sub, acts, { dot: o.dot || (all ? (tried && tried.state !== "works" ? "warn" : "ok") : some ? "warn" : k.keyless ? "ok" : "off") });
  item.title = k.label + (k.help ? "\n" + k.help : "");
  wrap.append(item, form);

  if (pooled) form.appendChild(sxPool(k));
  const label = (p) => (many ? `${k.label} ${p.field}` : k.label);
  const inputs = [];
  for (const p of parts) {
    const what = many ? p.field : _("key");
    const f = sxField(p.set ? _("paste a new {what}", { what }) : _("paste the {what}", { what }), "", { type: "password", mono: true });
    if (pooled && (k.pool || []).length > 1 && !inputs.length) f.placeholder = _("Change key 1");
    f.addEventListener("keydown", (e) => { if (e.key === "Enter") save.click(); if (e.key === "Escape") form.hidden = true; });
    const row = el("div", "sx-entry");
    if (many) row.appendChild(sxText("span", "sx-entry-l", p.field));
    row.appendChild(f);
    // a key isn't kept anywhere once deleted, so it asks first (#1151)
    if (p.source === "file") row.appendChild(sxBtn(_("Delete"), async () => {
      if (!(await confirmDialog(_("Delete the key?"), _("{name} is deleted from this computer; to use it again, paste it again.", { name: label(p) }), _("Delete")))) return;
      const r = await api("/api/keys/set", { key: p.key, value: "" });
      if (!r || !r.ok) { toast((r && r.error) || _("could not save")); return; }
      toast(_("{name} deleted", { name: label(p) }));
      sxRedraw();
    }, "d"));
    inputs.push([p, f]);
    form.appendChild(row);
  }
  const save = sxBtn(_("Save"), async () => {
    // the parts that aren't the key itself (an account id in the address) go first, so the key is tried with them
    const filled = inputs.filter(([, f]) => f.value.trim()).sort(([a], [b]) => (a.provider ? 1 : 0) - (b.provider ? 1 : 0));
    if (!filled.length) return;
    let check = null;
    for (const [p, f] of filled) {
      const r = await api("/api/keys/set", { key: p.key, value: f.value.trim() });
      // a part that didn't save stops here and says why; its field keeps what was pasted, the saved ones are emptied (#1147)
      if (!r || !r.ok) { toast((r && r.error) || _("could not save {name}", { name: label(p) })); return; }
      check = r.check || check;
      f.value = "";
    }
    toast(!check ? _("{name} saved", { name: k.label }) : check.state === "works" ? _("{name} saved; it works", { name: k.label })
      : _("{name} saved, but it couldn't be tried: {error}", { name: k.label, error: check.error || "" }));
    sxRedraw();
  }, "p");
  form.appendChild(sxActions(save, sxBtn(_("Cancel"), () => { form.hidden = true; }, "q")));
  return wrap;
}
/* A provider's keys of other accounts, each with its state (ready, waiting, off), and a field to add another. */
function sxPool(k) {
  const box = el("div", "sx-pool");
  const pool = k.pool || [];
  const extra = k.extra || [];
  if (pool.length > 1) {
    for (const x of pool) {
      const waits = Object.entries(x.waiting || {});
      const label = { ready: _("ready"), waiting: _("waiting"), off: _("off") }[x.state] || x.state;
      const st = x.state === "waiting" && waits.length
        ? label + " · " + waits.slice(0, 2).map(([m, sec]) => m.split("/").pop() + " " + (sec > 3600 ? _("{n} h", { n: Math.round(sec / 3600) })
          : sec > 60 ? _("{n} min", { n: Math.round(sec / 60) }) : _("{secs} s", { secs: sec }))).join(", ")
        : label;
      const ex = x.index > 1 ? extra[x.index - 2] : null;
      const it = sxItem(x.preview, st + (x.uses ? " · " + _("{n} requests", { n: x.uses }) : ""), [
        ex && ex.source === "file" && sxBtn(_("Delete"), async () => {
          if (!(await confirmDialog(_("Delete the key?"), _("{name} is deleted from this computer; to use it again, paste it again.", { name: x.preview }), _("Delete")))) return;
          const res = await api("/api/keys/set", { key: ex.key, value: "" });
          toast(res && res.ok ? _("key deleted") : (res && res.error) || _("could not delete"));
          sxRedraw();
        }, "d"),
      ], { mono: true, dot: x.state === "ready" ? "ok" : x.state === "off" ? "bad" : "warn" });
      if (x.error && x.state === "off") it.title = x.error;
      box.appendChild(it);
    }
  }
  const f = sxField(_("paste another key (another account)"), "", { type: "password", mono: true });
  box.append(sxEntry(f, sxBtn(_("Add"), async () => {
    if (!f.value.trim()) { f.focus(); return; }
    const r = await api("/api/keys/add", { base: k.key, value: f.value.trim() });
    if (!r || !r.ok) { toast((r && r.error) || _("could not add")); return; }
    toast(r.check && r.check.state === "untried" ? _("Key added, but it couldn't be tried: {error}", { error: r.check.error || "" })
      : _("Key added: requests are now shared between them"));
    sxRedraw();
  })), sxText("p", "sx-hint", _("Keys of other accounts at the same provider: when one hits its limit or daily quota, ALICE goes on with another without waiting.")));
  return box;
}
/* Your own server or another OpenAI-compatible service (LM Studio, vLLM, LiteLLM, a proxy), added by its address. */
function sxServer() {
  const wrap = el("div", "sx-key");
  const form = el("div", "sx-sub sx-form");
  form.hidden = true;
  const open = sxBtn(_("Add"), () => { form.hidden = !form.hidden; if (!form.hidden) setTimeout(() => name.focus(), 0); });
  wrap.append(sxItem(_("Add an OpenAI-compatible server"), _("LM Studio, vLLM, LiteLLM, your own proxy or another cloud"), [open], { dot: "off" }), form);
  const field = (label, ph, type) => {
    const f = sxField(ph, "", { type, label, mono: true });
    const row = el("label", "sx-form-r");
    row.append(sxText("span", "sx-entry-l", label), f);
    form.appendChild(row);
    return f;
  };
  const name = field(_("Name"), _("e.g. lmstudio"));
  const url = field(_("Address"), "http://localhost:1234/v1");
  const key = field(_("Key"), _("leave empty if none"), "password");
  const models = field(_("Models"), _("read from the server when empty (comma-separated)"));
  // empty: known models use their own window (1M on GLM 5.x, Gemini), unknown ones 32K (#1226)
  const ctx = field(_("Context window"), _("tokens; automatic when empty (e.g. 128000)"));
  let force = false;
  const save = sxBtn(_("Try and add"), async () => {
    const r = await api("/api/providers/add", { name: name.value.trim(), base_url: url.value.trim(), key: key.value.trim(), models: models.value.trim(), max_input_tokens: ctx.value.trim(), force });
    if (r && r.ok) { toast(_("{name} added", { name: r.name }) + (r.models && r.models.length ? _(" · {n} models", { n: r.models.length }) : "")); sxRedraw(); return; }
    if (r && r.can_force) { force = true; save.textContent = _("Add anyway"); }
    toast((r && r.error) || _("could not add"));
  }, "p");
  form.appendChild(sxActions(save, sxBtn(_("Cancel"), () => { form.hidden = true; }, "q")));
  return wrap;
}

/* Subscriptions (CLIProxyAPI): one entry per service. Sign in opens that service's sign-in page in the browser; once you
   sign in with your own account the proxy keeps it and the list refreshes itself. With several accounts on one service,
   requests take turns; when one hits its limit, the next one is used. */
function cpBlocked(a) { return !!(a.disabled || a.quota_blocked || a.cooldown || a.needs_sign_in || a.error || a.ready === false); }
function cpUntil(ts) {
  const m = Math.max(0, Math.round((ts * 1000 - Date.now()) / 60000));
  return m >= 1440 ? _("resets in {n} days", { n: Math.round(m / 1440) }) : m >= 60 ? _("resets in {h} h {m} min", { h: Math.floor(m / 60), m: m % 60 }) : _("resets in {m} min", { m: m });
}
function cliproxySection(pane) {
  const box = el("section", "sx-sec sx-cp");
  pane.appendChild(box);
  const refresh = () => api("/api/cliproxy").then((d) => draw(d || {}));
  const draw = (d) => {
    box.replaceChildren();
    const accs = d.accounts || [];
    const ready = accs.filter((a) => !cpBlocked(a)).length;
    box.append(sxText("h2", "sx-sec-t", _("Subscriptions")),
      sxText("p", "sx-sec-n", d.running ? _("{n} accounts, {ready} ready", { n: accs.length, ready }) : "Claude Code proxy"));
    if (!d.installed || !d.running) { box.appendChild(sxProxyState(d, refresh)); return; }
    const names = Object.fromEntries((d.providers || []).map((p) => [p.key, p.name]));
    const keys = (d.providers || []).map((p) => p.key);
    for (const a of accs) if (!keys.includes(a.provider)) { keys.push(a.provider); names[a.provider] = a.provider_name || a.provider; }
    keys.sort((x, y) => accs.some((a) => a.provider === y) - accs.some((a) => a.provider === x));  // services with an account first
    for (const k of keys) box.appendChild(sxService(k, names[k], accs.filter((a) => a.provider === k), refresh));
  };
  refresh();
  return box;
}
function sxProxyState(d, refresh) {
  if (!d.installed) {
    const install = sxBtn(_("Install (automatic)"), async () => {
      install.textContent = _("Downloading…");
      const r = await api("/api/cliproxy/install", {});
      if (!r || !r.ok) { toast((r && r.error) || _("could not start the install")); install.textContent = _("Install (automatic)"); return; }
      toast(_("Downloading CLIProxyAPI…"));
      let n = 0;
      sxPoll(install, async () => {
        n += 1;
        const st = await api("/api/cliproxy");
        if (st && st.installed) { toast(_("CLIProxyAPI installed")); refresh(); return false; }
        if (n > 90) { toast(_("the install didn't finish; try the manual way in the README")); install.textContent = _("Install (automatic)"); return false; }
        return true;
      }, 2000);
    }, "p");
    return sxLine(_("Claude Code proxy is not installed"), _("CLIProxyAPI isn't installed. ALICE can download and install it from the GitHub release ")
      + _("(~25 MB, checksum verified; ") + (d.dir || "~/.alice/cliproxy") + _("). After installing, the proxy starts by itself ")
      + _("and you connect the accounts below."), install, { stack: true });
  }
  return sxLine(_("Could not start the proxy") + (d.error ? ": " + d.error : "") + ".", "",
    sxBtn(_("Try again"), () => refresh()), { state: "warn" });
}
function sxService(key, name, accs, refresh) {
  const ready = accs.filter((a) => !cpBlocked(a)).length;
  const wrap = el("div", "sx-key");
  const flow = el("div", "sx-sub");
  flow.hidden = true;
  let stop = null;
  const login = async () => {
    go.hidden = true;
    flow.hidden = false;
    flow.replaceChildren(sxText("p", "sx-hint", name + _(" sign-in page being prepared…")));
    const r = await api("/api/cliproxy/login", { provider: key });
    if (!r || !r.ok) { go.hidden = false; flow.replaceChildren(sxNote((r && r.error) || _("could not start the sign-in"), "bad")); return; }
    const msg = sxNote(_("The {name} sign-in page opened in the browser. Sign in with the account you want to add; when you finish it shows up here by itself.", { name }));
    const again = sxBtn(_("Open the page again"), () => api("/api/open", { url: r.url }), "q");
    again.title = r.url;
    flow.replaceChildren(msg, sxActions(again, sxBtn(_("Cancel"), () => {
      if (stop) stop();
      api("/api/cliproxy/login/cancel", { state: r.state });
      flow.hidden = true;
      go.hidden = false;
    }, "q")));
    api("/api/open", { url: r.url });  // the system browser: the inner window may not open the sign-in page
    let n = 0;
    if (stop) stop();
    stop = sxPoll(flow, async () => {
      n += 1;
      const st = await api("/api/cliproxy/login/status", { state: r.state });
      if (st && st.status === "ok") { toast(name + _(" account added")); refresh(); return false; }
      if (n > 90 || (st && st.status === "error")) {
        msg.textContent = (st && st.error) || (n > 90 ? _("Timed out: the sign-in didn't finish.") : _("The sign-in didn't finish."));
        msg.className = "sx-note is-bad";
        return false;
      }
      return true;
    }, 2000);
  };
  const go = sxBtn(accs.length ? _("Add an account") : _("Sign in"), login, accs.length ? "q" : "");
  go.title = name + _(" opens the sign-in page in the browser");
  wrap.append(sxItem(name, accs.length ? _("{n} accounts · {ready} ready", { n: accs.length, ready }) : _("no connected accounts"), [go],
    { dot: ready ? "ok" : accs.length ? "warn" : "off" }), flow);
  if (!accs.length) return wrap;
  const body = el("div", "sx-sub");
  for (const a of accs) {
    const blocked = cpBlocked(a);
    const state = a.needs_sign_in ? _("sign in again") : a.disabled ? _("off")
      : a.cooldown ? _("quota full · ") + a.cooldown + _(" until it opens") : a.quota_blocked ? _("quota full")
      : a.error ? _("error") : _("ready");
    const meta = el("div");
    meta.appendChild(sxText("div", "sx-item-m", state));
    // each quota window (Claude: 5 hours and 7 days) is its own bar; a window whose reset time has passed counts as empty
    const wins = (a.quota && a.quota.windows) || (a.quota && a.quota.percent != null ? [a.quota] : []);
    for (const w of wins) {
      const pct = Math.max(0, Math.min(100, w.percent));
      const q = el("div", "sx-quota" + (pct >= 100 ? " is-bad" : pct >= 85 ? " is-warn" : ""));
      q.append(sxMeter(pct / 100), sxText("span", "", (w.label || _("quota")) + " · " + _("{pct}%", { pct }) + (w.reset ? " · " + cpUntil(w.reset) : w.stale ? _(" · reset") : "")));
      meta.appendChild(q);
    }
    if (!wins.length && !a.needs_sign_in && !a.error) meta.appendChild(sxText("div", "sx-item-m", _("no usage info (no requests sent yet)")));
    if (a.quota && a.quota.observed) meta.title = _("Last measured: ") + new Date(a.quota.observed * 1000).toLocaleString(ALICE_LOCALE);
    const it = sxItem(a.email || a.name, meta, [
      a.needs_sign_in && sxBtn(_("Sign in"), login),
      sxBtn(_("Remove"), async () => {
        if (!(await confirmDialog(_("Remove the account?"), (a.email || a.name) + " · " + name, _("Remove")))) return;
        const r = await api("/api/cliproxy/remove", { name: a.name });
        toast(r && r.ok ? _("account removed") : (r && r.error) || _("could not remove"));
        refresh();
      }, "d"),
    ], { off: blocked, dot: blocked ? (a.needs_sign_in || a.error ? "bad" : "warn") : "ok" });
    if (a.error) it.title = a.error;
    body.appendChild(it);
  }
  if (accs.length > 1) body.appendChild(sxText("p", "sx-hint", _("Requests are shared between these accounts in turn; when one hits its limit the next is used without waiting.")));
  wrap.appendChild(body);
  return wrap;
}

/* Each subscription's quota windows as this page shows them, read only, for Usage (#1158), with a way back here. */
async function sxQuotas(page) {
  const [cp0, setup] = await Promise.all([api("/api/cliproxy"), api("/api/setup")]);
  const cp = cp0 || {};
  const cg = (setup && setup.chatgpt) || {};
  const bar = (label, used, reset, stale) => {
    const p = Math.max(0, Math.min(100, Math.round(used || 0)));
    const q = el("div", "sx-quota" + (p >= 100 ? " is-bad" : p >= 85 ? " is-warn" : ""));
    q.append(sxMeter(p / 100), sxText("span", "", label + " · " + _("{pct}%", { pct: p }) + (reset ? " · " + cpUntil(reset) : stale ? _(" · reset") : "")));
    return q;
  };
  const rows = [];
  for (const a of cp.accounts || []) {
    const wins = (a.quota && a.quota.windows) || (a.quota && a.quota.percent != null ? [a.quota] : []);
    if (!wins.length) continue;
    const meta = el("div");
    for (const w of wins) meta.appendChild(bar(w.label || _("quota"), w.percent, w.reset, w.stale));
    rows.push(sxItem((a.email || a.name) + " · " + (a.provider || ""), meta, [], { dot: wins.some((w) => w.percent >= 100) ? "bad" : "ok" }));
  }
  const lim = cg.limits || {};
  if (cg.logged_in && (lim.primary || lim.secondary)) {
    const meta = el("div");
    for (const w of [lim.primary, lim.secondary].filter(Boolean)) {
      const name = !w.window_minutes ? _("limit") : w.window_minutes >= 60 * 24 * 6 ? _("weekly") : w.window_minutes >= 60 ? _("{h}-hour", { h: Math.round(w.window_minutes / 60) }) : _("{m}-minute", { m: w.window_minutes });
      meta.appendChild(bar(name, w.used_percent, w.reset_at));
    }
    rows.push(sxItem((cg.email || _("account")) + " · ChatGPT", meta, [], { dot: [lim.primary, lim.secondary].some((w) => w && w.used_percent >= 100) ? "bad" : "ok" }));
  }
  const sec = sxSection(page, _("Quotas"), _("How much of each subscription's limit is used. They are measured on Model keys and accounts."));
  for (const r of rows) sec.appendChild(r);
  if (!rows.length) sec.appendChild(sxEmpty(_("No subscription has measured a quota yet.")));
  sec.appendChild(sxActions(sxBtn(_("Open Model keys and accounts"), () => showSettings("apikeys"), "q")));
}

/* The ChatGPT account (Codex limit; free plan included): sign in, its limits, saved accounts. Refreshed while a sign-in
   or a model list is on its way. */
function chatgptSection(pane) {
  const box = el("section", "sx-sec sx-chatgpt");
  pane.appendChild(box);
  const act = (action, extra) => api("/api/setup/action", Object.assign({ action }, extra || {}));
  const done = (msg) => (r) => {
    if (!r || !r.ok) toast((r && r.error) || _("didn't work"));
    else if (msg) toast(msg);
    load();
  };
  const fmtReset = (t) => {
    if (!t) return "";
    const m = Math.max(0, Math.round((t * 1000 - Date.now()) / 60000));
    return m >= 60 * 24 ? _(" · resets in {n} days", { n: Math.round(m / 1440) }) : m >= 60 ? _(" · resets in {h} h {m} min", { h: Math.floor(m / 60), m: m % 60 }) : _(" · resets in {m} min", { m: m });
  };
  const winName = (w) => !w.window_minutes ? _("limit") : w.window_minutes >= 60 * 24 * 6 ? _("weekly")
    : w.window_minutes >= 60 ? _("{h}-hour", { h: Math.round(w.window_minutes / 60) }) : _("{m}-minute", { m: w.window_minutes });
  const draw = (cg) => {
    box.replaceChildren(sxText("h2", "sx-sec-t", _("ChatGPT account")));
    const signIn = sxBtn(cg.state === "running" ? _("waiting in the browser…") : cg.logged_in ? _("Add an account") : _("Sign in"),
      () => act("chatgpt_login").then(done()), cg.logged_in ? "q" : "p");
    signIn.disabled = cg.state === "running";
    box.appendChild(sxLine(cg.logged_in ? _("ChatGPT connected ✓") : _("Sign in with ChatGPT"),
      cg.logged_in ? _("{account}{plan}. Once measured, the models join the automatic order; at the limit the next one is used.", { account: cg.email || _("account"), plan: cg.plan ? " · " + cg.plan : "" })
        : _("GPT models with your ChatGPT account (free plan included), without an API key. Usage counts against your plan's Codex limit. Not officially approved (OpenCode uses the same route)."),
      signIn, { state: cg.logged_in ? "ok" : "" }));
    box.appendChild(sxJob(cg));
    if (cg.logged_in) {
      const lim = cg.limits || {};
      for (const key of ["primary", "secondary"]) {
        const w = lim[key];
        if (!w) continue;
        const q = el("div", "sx-quota" + (w.used_percent >= 100 ? " is-bad" : w.used_percent >= 85 ? " is-warn" : ""));
        q.append(sxMeter(Math.min(100, w.used_percent) / 100), sxText("span", "", winName(w) + " · " + _("{pct}% used{reset}", { pct: Math.round(w.used_percent), reset: fmtReset(w.reset_at) })));
        box.appendChild(q);
      }
      box.appendChild(sxLine(lim.primary || lim.secondary ? _("Limit") : _("The limit isn't known yet."), "", sxBtn(_("Refresh the limit"), () => act("chatgpt_usage").then(done()), "q")));
      if ((cg.models || []).length) {
        box.appendChild(sxText("p", "sx-hint", _("Models: {models}. Choose one from the model menu under the chat, or leave it on Automatic.", { models: cg.models.join(", ") })));
      } else {
        box.appendChild(sxNote(cg.models_state === "loading" ? _("Reading the model list…") : _("Could not get the model list: ") + (cg.models_error || _("unknown")),
          cg.models_state === "loading" ? "" : "bad"));
        // usable even when no list comes: add the name by hand
        const f = sxField(_("Model name (e.g. gpt-5.5)"), "", { mono: true });
        box.append(sxEntry(f, sxBtn(_("Add"), () => act("chatgpt_model_add", { name: f.value }).then(done(_("model added; it's in the model menu"))), "p")),
          sxActions(sxBtn(_("Try again"), () => act("chatgpt_models_retry").then(done()), "q")));
      }
    }
    for (const a of cg.accounts || []) {
      box.appendChild(sxItem(a.email || a.key, (a.plan || "") + (a.active ? _(" · in use") : ""), [
        !a.active && sxBtn(_("Use"), () => act("chatgpt_use", { key: a.key }).then(done(_("{account} in use", { account: a.email || _("account") }))), "q"),
        sxBtn(_("Remove"), async () => {
          // removing signs the account out of ALICE: its sign-in is gone and has to be done again in the browser
          if (!(await confirmDialog(_("Remove {account}?", { account: a.email || _("account") }), _("ALICE signs out of this ChatGPT account. To use it again, sign in again."), _("Remove")))) return;
          act("chatgpt_logout", { key: a.key }).then(done(_("account removed")));
        }, "d"),
      ], { dot: a.active ? "ok" : "off" }));
    }
    if ((cg.accounts || []).length > 1) box.appendChild(sxNote(_("The account is chosen by hand; it doesn't change by itself at the limit. Switching accounts to get past the limit is against OpenAI's rules and accounts can be closed."), "warn"));
    if (cg.state === "done" && cg.lines && cg.lines.length) box.appendChild(sxText("p", "sx-hint", cg.lines.slice(-1)[0]));
    return cg.state === "running" || cg.models_state === "loading";
  };
  let busy = false;
  async function load() {
    const d = await api("/api/setup");
    if (!d) return true;
    if (box.querySelector("input:focus")) return true;
    busy = draw(d.chatgpt || {});
    return true;
  }
  load().then(() => sxPoll(box, () => (busy ? load() : true), 1000));
  return box;
}

/* ================================================================== Cloud and phone */
/* This PC's ALICE account: signing in through the browser, what ALICE in the cloud may use, the devices, how to sign in,
   the recovery code; then the phone on the same Wi-Fi (the phone bridge, its QR code and key). The crypto runs in ALICE on
   this PC (alice/account/client.py, alice/app/account_panel.py); this page only asks for what a person has to say or type.
   Both are how ALICE is reached away from this PC, so they are one page (#1154, item 36 of #1158). */
function acctShowCode(title, text, code) {
  // The recovery code is shown once, here: nothing else on the PC keeps it. Until the button is pressed the page goes on
  // saying that no recovery code was written down.
  showDialog((d) => {
    d.append(el("h2", "", title), el("p", "", text), el("pre", "sx-code is-big", code));
    const row = el("div", "row");
    const copy = el("button", "btn", _("Copy"));
    copy.addEventListener("click", () => navigator.clipboard.writeText(code).then(() => toast(_("Copied"))));
    const ok = el("button", "btn primary", _("I wrote it down"));
    ok.addEventListener("click", () => { api("/api/account/action", { action: "recovery_seen" }).then(() => sxRedraw()); closeDialog(); });
    row.append(copy, ok);
    d.appendChild(row);
  });
}
function acctNewCode(code) {
  acctShowCode(_("Your recovery code"), _("If you lose every device, this code is the only way back to what you keep in your account. Write it on paper and keep it somewhere safe. ALICE won't show it again."), code);
}
async function acctAct(action, body) {
  const r = await api("/api/account/action", Object.assign({ action: action }, body || {}));
  if (r && r.recovery_code && !r.ok) {
    acctShowCode(_("New recovery code"), _("Removing the device stopped halfway, but this new recovery code is already the only one that works. Write it down, then try again."), r.recovery_code);
  } else if (!r || !r.ok) {
    if (!(r && r.code === "confirm")) toast((r && r.error) || _("didn't work"));
  }
  return r || { ok: false };
}
/* What needs a fresh proof of who is at the PC (adding a phone, another way to sign in, deleting the account): when the
   server asks for it, the browser opens once more, then the action runs. */
async function acctSure(action, body) {
  const r = await acctAct(action, body);
  if (r.ok || r.code !== "confirm") return r;
  const c = await acctBrowser({ mode: "confirm" });
  return c ? acctAct(action, body) : r;
}
/* The browser part of signing in: opens the account server's page and waits for it to come back. Resolves what came of it
   ({state, new, recovery_code} or {added}), or null when it was given up. */
function acctBrowser(o) {
  return new Promise((resolve) => {
    let done = false;
    const end = (result) => { if (done) return; done = true; onDialogClose = null; closeDialog(); resolve(result); };
    showDialog((d) => {
      d.classList.add("acct-go");
      onDialogClose = () => { if (!done) { done = true; api("/api/account/action", { action: "connect_cancel" }); resolve(null); } };
      const title = el("h2", "", _("Opening your browser")), text = el("p", "", ""), say = el("p", "acct-say");
      say.setAttribute("role", "alert");
      say.hidden = true;
      const code = sxField(_("Code from the page"), "", { mono: true });
      code.autocomplete = "off";
      const typed = el("details", "acct-typed");
      typed.append(el("summary", "", _("The page shows a code instead of coming back?")),
        sxEntry(code, sxBtn(_("Continue"), async () => {
          const r = await api("/api/account/action", { action: "connect_code", code: code.value });
          if (r && r.ok) return handle(r);
          bad((r && r.error) || _("didn't work"));
        }, "p")));
      const row = el("div", "row"), no = el("button", "btn", _("Cancel"));
      let again = el("button", "btn", _("Open the page again"));
      no.addEventListener("click", closeDialog);
      again.addEventListener("click", () => api("/api/account/action", { action: "connect_open" }));
      row.append(no, again);
      d.append(title, text, say, typed, row);
      const bad = (t) => { say.textContent = t; say.hidden = !t; };
      const over = (t, x) => { title.textContent = t; text.textContent = x; typed.hidden = true; const b = retry(); again.replaceWith(b); again = b; };
      const retry = () => { const b = el("button", "btn primary", _("Try again")); b.addEventListener("click", () => { done = true; onDialogClose = null; closeDialog(); acctBrowser(o).then(resolve); }); return b; };
      const handle = (r) => {
        if (r.state === "finished") {
          if (r.result && r.result.ok) return end(r.result);
          over(_("That didn't work"), (r.result && r.result.error) || "");
          return false;
        }
        if (r.state === "gone") { over(_("The page ran out"), _("It is good for ten minutes. Start again.")); return false; }
        title.textContent = r.state === "opened" ? _("Go on in your browser") : r.state === "done" ? _("Signing in") : _("Opening your browser");
        return true;
      };
      const poll = async () => {
        if (done || !d.isConnected) return;
        const r = await api("/api/account/action", { action: "connect_state" });
        if (done) return;
        if (r && r.ok) { bad(""); if (handle(r) !== true) return; } else bad((r && r.error) || _("didn't work"));
        setTimeout(poll, 1200);
      };
      (async () => {
        const r = await api("/api/account/action", { action: "connect", mode: o.mode || "signin", url: o.url || "" });
        if (done) return;
        if (!r || !r.ok) {
          if (r && r.code === "old") { end({ old: true }); return; }
          over(r && r.code === "unreachable" ? _("The server can't be reached") : _("That didn't work"),
            r && r.code === "unreachable" ? _("Check your internet connection. Everything on this PC goes on working without it.") : (r && r.error) || "");
          return;
        }
        text.textContent = o.mode === "confirm" ? _("Show there that it's you, then this goes on by itself.")
          : o.mode === "add" ? _("Choose there what you want to add, then this goes on by itself.")
            : _("Sign in there, or make an account. This goes on by itself when you are done.");
        setTimeout(poll, 900);
      })();
    });
  });
}
/* "Continue with your account", from anywhere in the app: this page, the setup, a cloud chat asked for without one. */
async function acctContinue(url) {
  const r = await acctBrowser({ url: url || "" });
  if (!r) return false;
  if (r.old) { SX_ACCOUNT.old = url || ""; toast(_("This server is older than your ALICE. Sign in with your name and password.")); showSettings("account"); return false; }
  if (typeof refreshCloudSessions === "function") refreshCloudSessions(true);
  if (r.state === "approved" && !r.recovery_code) toast(_("Signed in"));
  await showSettings("account");
  if (r.recovery_code) acctNewCode(r.recovery_code);
  return true;
}
const SX_ACCOUNT = { mode: "in", old: null, reset: 0 };
SX_DRAW.account = async () => {
  const page = sxPage(_("Cloud and phone"), _("ALICE on a server that goes on while this PC is off, and ALICE on your phone."));
  // the account asks its server for devices and codes: not while the search index is built off screen, and never from the phone
  if (SX.indexing) sxSection(page, _("ALICE in the cloud"));
  else if (!SX_PHONE) await sxAccount(page);
  const phone = el("div");
  page.appendChild(phone);
  // On the phone the bridge is the line it talks through: turning it off or making a new key there would cut it off.
  if (SX_PHONE) sxSection(phone, _("Phone")).appendChild(sxLine(_("This phone"), _("Connected to the computer at {host}. The phone bridge and its key are changed on the PC.", { host: window.AliceBackend ? AliceBackend.host() : location.host }), null));
  else await sxPhoneBridge(phone);
  return page;
};
/* The phone bridge: on, then the QR code to scan, the address, the Android app's state and a new key. Redrawn in place
   so the account below isn't asked again. */
async function sxPhoneBridge(box) {
  const ph = ((await api("/api/setup")) || {}).phone || {};
  box.replaceChildren();
  const again = () => sxPhoneBridge(box);
  const ps = sxSection(box, _("Phone on the same Wi-Fi"));
  ps.appendChild(sxLine(_("ALICE on your phone"), _("Chat, voice typing, projects, computer control and approval notifications with the Android app. Works on the same Wi-Fi while the core runs."),
    sxSwitch(!!ph.enabled, (on) => sxSetup("phone_enable", { on }).then(sxDone(on ? _("phone bridge starting") : _("phone bridge turned off"))).then((ok) => { again(); return ok; }))));
  if (!ph.enabled) return;
  const q0 = el("div", "sx-phone");
  // As an image: the app's icon rule (svg { fill: none; stroke }) would repaint an inline SVG.
  if (ph.qr) { const q = el("img", "sx-qr"); q.alt = _("QR code"); q.src = "data:image/svg+xml;charset=utf-8," + encodeURIComponent(ph.qr); q0.appendChild(q); }
  const info = el("div", "sx-phone-w");
  info.append(
    sxText("p", "", _("Scan the QR code with the phone's camera. If the app is installed choose \"Open with ALICE\"; otherwise the page opens in the browser and offers to install the app.")),
    sxCode(ph.url || ""),
    sxText("p", "", _("The Android app comes from GitHub Releases ({url}) and updates itself from there, also with this computer off.", { url: ph.app_download || "" })));
  // the QR code's package installs here, as on Core, not with a pip command (#1158, item 7)
  if (!ph.qr_lib) {
    const get = sxBtn(_("Install the QR code package"), async () => {
      const r = await api("/api/system/action", { action: "install", name: "qrcode" });
      if (!r || !r.ok) { toast((r && r.error) || _("didn't work")); return; }
      toast(_("installing {name}", { name: "qrcode" }));
      // the install runs in the background: the page redraws once Core isn't busy any more
      sxPoll(get, async () => {
        const st = await api("/api/system");
        if (st && st.core && st.core.busy) return true;
        const last = (st && st.installed) || {};
        toast(last.ok ? _("{name} installed", { name: "qrcode" }) : _("Could not install {name}: {error}", { name: "qrcode", error: last.error || _("unknown error") }));
        again();
        return false;
      }, 2000);
    });
    info.appendChild(sxLine(_("No QR code yet"), _("The QR code needs a small package; until then, type the address above on the phone."), get, { stack: true }));
  }
  info.appendChild(sxActions(sxBtn(_("New key"), () => sxSetup("phone_new_token").then(sxDone(_("the old address no longer works"))).then(again))));
  q0.appendChild(info);
  ps.appendChild(q0);
}
function sxMB(bytes) { return bytes >= 1048576 ? (bytes / 1048576).toFixed(1) + " MB" : Math.max(1, Math.round(bytes / 1024)) + " KB"; }
const sxDay = (ts) => new Date(ts * 1000).toLocaleDateString(ALICE_LOCALE, { day: "numeric", month: "long" });
function sxPicture(svg, alt) {
  // As an image: the app's icon rule (svg { fill: none; stroke }) would repaint an inline SVG.
  const q = el("img", "sx-qr");
  q.alt = alt;
  q.src = "data:image/svg+xml;charset=utf-8," + encodeURIComponent(svg);
  return q;
}

/* This PC's ALICE account: the way in, waiting to be let in, or the cloud as it is. */
async function sxAccount(page) {
  const d = (await api("/api/account")) || {};
  if (!d.ok) { page.appendChild(sxNote(d.error || _("didn't work"), "bad")); return; }
  if (!d.signed_in) return sxCloudDoor(page, d);
  if (d.state === "pending") return sxCloudPending(page, d);
  return sxCloudHome(page, d);
}

/* Nobody is signed in: what the cloud is for, and one button. */
function sxCloudDoor(page, d) {
  const s = sxSection(page, _("ALICE in the cloud"));
  s.append(
    sxLine(_("It goes on without this PC"), _("Start a chat in the cloud, switch the PC off, read the answer on your phone.")),
    sxLine(_("This PC stays yours"), _("Your chats, files and keys stay here. Nothing goes up until you choose it.")),
    sxLine(_("One account for all your devices"), _("New or not, it is the same button. Your browser opens, and you come back here signed in.")),
    sxActions(sxBtn(_("Continue with your account"), () => acctContinue(), "p")));
  if (SX_ACCOUNT.old !== null) sxOldSignIn(page, SX_ACCOUNT.old || d.url);
  s.appendChild(sxDisclose(_("Your own server"), (b) => {
    const url = sxField("https://", d.own_server ? d.url : "", { type: "url", mono: true });
    b.append(sxNote(_("Only if you run an ALICE server yourself.")),
      sxEntry(url, sxBtn(_("Continue"), () => { if (url.value.trim()) acctContinue(url.value.trim()); })));
  }));
}
/* A server from before the sign-in page: name, password and authenticator, here. */
function sxOldSignIn(page, server) {
  const s = sxSection(page, _("Sign in with a name and a password"), _("This server is older than your ALICE and has no sign-in page yet. Whoever runs it can update it."));
  const up = SX_ACCOUNT.mode === "up";
  s.appendChild(sxOptions([["in", _("Sign in")], ["up", _("Create account")]], SX_ACCOUNT.mode, (v) => { SX_ACCOUNT.mode = v; sxRedraw(); }, _("Sign in or create an account")));
  const name = sxField(_("User name"), "");
  const pw = sxField(_("Password"), "", { type: "password" });
  pw.autocomplete = up ? "new-password" : "current-password";
  const totp = sxField(_("6-digit code from your authenticator app"), "");
  totp.inputMode = "numeric";
  totp.autocomplete = "one-time-code";
  s.append(sxLine(_("User name"), "", name, { stack: true }), sxLine(_("Password"), up ? _("At least 10 characters") : "", pw, { stack: true }));
  if (up) {
    const setup = el("div", "sx-totp");
    s.append(sxLine(_("Second step"), _("A code from an app on your phone is asked at every sign-in"), sxBtn(_("Set up the authenticator"), async () => {
      const r = await acctAct("totp", { url: server, name: name.value });
      if (!r.ok) return;
      setup.replaceChildren(sxText("p", "sx-hint", _("Scan this with an authenticator app (or type the key), then enter the code it shows.")), sxPicture(r.qr, _("QR code")), sxCode(r.secret));
    })), setup);
  }
  s.append(sxLine(_("Code"), "", totp, { stack: true }), sxActions(sxBtn(up ? _("Create account") : _("Sign in"), async () => {
    const r = await acctAct(up ? "sign_up" : "sign_in", { url: server, name: name.value, password: pw.value, totp: totp.value });
    if (!r.ok) return;
    pw.value = "";
    SX_ACCOUNT.old = null;
    if (r.recovery_code) acctNewCode(r.recovery_code);
    sxRedraw();
  }, "p")));
}

/* Signed in, but no device of the account has let this PC in yet. */
async function sxCloudPending(page, d) {
  const s = sxSection(page, _("One more step: let this PC in"), _("You are signed in. Your other devices keep the keys, so one of them has to say yes."));
  const r = await acctAct("approval_code");
  if (r.ok) {
    const box = el("div", "sx-phone"), w = el("div", "sx-phone-w");
    w.append(sxText("p", "", _("On your phone, open ALICE, then Account, then “Let a computer in”, and point it at this picture.")),
      sxText("p", "", _("From another PC: Settings, Cloud and phone, this PC's name, Approve. It asks for these two:")),
      sxCode(r.code + "\n" + r.fingerprint));
    box.append(sxPicture(r.qr, _("QR code for your phone")), w);
    s.appendChild(box);
    const wait = sxNote(_("Waiting for your other device. This page goes on by itself."));
    s.appendChild(wait);
    let left = 65;  // the code is good for five minutes: then a new one
    sxPoll(wait, async () => {
      const c = await api("/api/account/action", { action: "check" });
      if (c && c.ok && c.state !== "pending") { toast(_("This PC is in")); if (typeof refreshCloudSessions === "function") refreshCloudSessions(true); sxRedraw(); return false; }
      if (--left <= 0) { sxRedraw(); return false; }
      return true;
    }, 4000);
  }
  const rc = sxField(_("Recovery code"), "", { mono: true });
  const o = sxSection(page, _("No other device at hand?"));
  o.appendChild(sxLine(_("Use your recovery code"), _("The one you wrote down when you made the account."),
    sxEntry(rc, sxBtn(_("Continue"), async () => { const c = await acctAct("recover", { recovery_code: rc.value }); if (c.ok) sxRedraw(); })), { stack: true }));
  const about = await acctAct("about"), asked = about.ok && about.info.reset;
  if (asked && asked.mine) {
    const ready = asked.at * 1000 <= Date.now();
    o.appendChild(sxLine(_("Starting over"), ready ? _("The week is over. The account can be emptied now, and this PC becomes its first device.")
      : _("Possible from {date}. Until then any of your devices can stop it.", { date: sxDay(asked.at) }),
    ready ? sxBtn(_("Empty it and start over"), async () => {
      if (!(await confirmDialog(_("Start the account over?"), _("What was kept in it is deleted for good. How you sign in stays the same."), _("Start over")))) return;
      const c = await acctAct("reset_start");
      if (c.ok) { sxRedraw(); if (c.recovery_code) acctNewCode(c.recovery_code); }
    }, "d") : sxBtn(_("Stop"), async () => { if ((await acctAct("reset_stop")).ok) sxRedraw(); }, "q")));
  } else {
    o.appendChild(sxLine(_("Lost every device and the code?"), _("Nobody can open what is in the account then, not even the server. You can empty it and start over after a week."),
      sxBtn(_("Ask to start over"), async () => {
        if (!(await confirmDialog(_("Ask to start over?"), _("In seven days you can empty the account and use it afresh. Until then any device that is still in it can stop this."), _("Ask")))) return;
        if ((await acctAct("reset_ask")).ok) sxRedraw();
      }, "q")));
  }
  sxSection(page, "").appendChild(sxLine(d.name, _("Not in the account yet"), acctOutBtn()));
}
function acctOutBtn() {
  return sxBtn(_("Sign out"), async () => {
    if (!(await confirmDialog(_("Sign out?"), _("This PC keeps all its chats, memory and keys and works on its own again. It stays in the account's device list until you remove it from another device."), _("Sign out")))) return;
    await acctAct("sign_out");
    if (typeof refreshCloudSessions === "function") refreshCloudSessions(true);
    sxRedraw();
  }, "q");
}

/* Signed in: where the cloud stands, then everything about the account. */
async function sxCloudHome(page, d) {
  const [cloud, about, up] = await Promise.all([api("/api/cloud/state"), acctAct("about"), acctAct("upload")]);
  const info = (about.ok && about.info) || {};
  if (info.reset && !info.reset.mine) {
    page.appendChild(sxNote(_("Someone who signed in to your account asked to empty it on {date}. If that wasn't you, stop it.", { date: sxDay(info.reset.at) }), "bad"));
    page.appendChild(sxActions(sxBtn(_("Stop it"), async () => { if ((await acctAct("reset_stop")).ok) sxRedraw(); }, "p")));
  }
  sxCloudState(page, d, cloud || {}, up);
  if (up.ok && up.state === "on") await sxCloudUses(page, up);
  await sxCloudDevices(page, d);
  sxCloudWays(page, info);
  sxCloudEnd(page, d, info);
}
/* The steps from an empty account to an answer from the cloud, as they stand; the next one has the button. */
function sxCloudState(page, d, cloud, up) {
  const s = sxSection(page, _("ALICE in the cloud"));
  const line = (state, title, help, control) => { const l = sxLine(title, help, control || null); l.classList.add("is-" + state); s.appendChild(l); return l; };
  if (d.recovery_unseen) {
    line("warn", _("Your recovery code"), _("You haven't said that you wrote it down. Without it, losing every device means losing what is in the account."),
      sxBtn(_("Make a new code"), async () => { const r = await acctAct("new_recovery"); if (r.ok) acctNewCode(r.recovery_code); }));
  }
  if (cloud.error) {
    const signedOut = cloud.code === "signed_out" || cloud.code === "no_account";
    line("bad", signedOut ? _("Your sign-in ended") : _("The cloud can't be reached right now"),
      signedOut ? _("Sign in once more to go on.") : _("Your chats there are safe, and this PC goes on working. ALICE keeps trying."),
      signedOut ? sxBtn(_("Continue with your account"), () => acctContinue(d.own_server ? d.url : ""), "p") : sxBtn(_("Try again"), sxRedraw));
    return;
  }
  const given = up.ok && up.state === "on";
  if (cloud.model_ready) {
    line("ok", _("Ready"), _("It answers with {model}, also while this PC is off.", { model: String(cloud.model || "").split(":").pop() }),
      sxBtn(_("New cloud chat"), () => { closeSettingsWindow(); newCloudChat(); }, "p"));
  } else if (given) {
    const l = line("warn", _("Getting its model"), _("What you chose is on its way. This takes about a minute while ALICE runs here."), null);
    sxPoll(l, async () => {
      const c = await api("/api/cloud/state");
      if (c && c.model_ready) { toast(_("ALICE in the cloud is ready")); sxRedraw(); return false; }
      return true;
    }, 5000);
    s.appendChild(sxActions(sxBtn(_("Choose again"), () => sxGive())));
  } else {
    line("warn", _("It has no model yet"), _("To answer you, ALICE in the cloud needs one of the AI accounts or keys you use here. You choose which."),
      sxBtn(_("Choose"), () => sxGive(), "p"));
  }
}
/* The user's yes, item by item: what goes up so that the cloud can answer. */
async function sxGive() {
  const r = await acctAct("upload", { preview: true });
  if (!r.ok || !r.preview) return;
  const p = r.preview, logins = p.logins || [], keys = [...(p.keys || []), ...(p.keys_left || [])], m = p.memory || {};
  showDialog((d) => {
    d.classList.add("acct-give");
    d.append(el("h2", "", _("What may ALICE in the cloud use?")));
    if (!logins.length && !keys.length) {
      d.append(el("p", "", _("This PC has no AI account or key yet. Connect one first, then come back.")));
      const row = el("div", "row"), go = el("button", "btn primary", _("Connect one"));
      go.addEventListener("click", () => { closeDialog(); showSettings("apikeys"); });
      row.append(go);
      d.appendChild(row);
      return;
    }
    d.append(el("p", "", _("The server can read what you tick here: it has to, to answer you while this PC is off. Everything else stays between your own devices.")));
    const list = el("div", "acct-list");
    const box = (label, note, value, on) => {
      const l = el("label", "acct-tick"), i = document.createElement("input"), w = el("span", "acct-tick-w");
      i.type = "checkbox"; i.checked = on; i.value = value;
      w.append(el("b", "", label), el("small", "", note));
      l.append(i, w);
      list.appendChild(l);
      return i;
    };
    const ticks = [];
    for (const x of logins) ticks.push(["login", box(SX_AI[x.provider] || x.provider, x.name.replace(/\.json$/, ""), x.name, r.state === "on" && x.where === "cloud")]);
    for (const k of keys) ticks.push(["key", box(k, _("API key"), k, (p.keys || []).includes(k))]);
    const notes = m.on ? box(_("What ALICE remembers about you"), _("{n} notes, {size}", { n: m.files, size: sxMB(m.bytes || 0) }), "memory", r.state === "on" && r.memory !== false) : null;
    d.appendChild(list);
    const row = el("div", "row"), no = el("button", "btn", _("Cancel")), yes = el("button", "btn primary", _("Let the cloud use these"));
    const look = () => { yes.disabled = !ticks.some(([, i]) => i.checked); };
    list.addEventListener("change", look);
    look();
    no.addEventListener("click", closeDialog);
    yes.addEventListener("click", async () => {
      yes.disabled = true;
      const on = (kind) => ticks.filter(([k, i]) => k === kind && i.checked).map(([, i]) => i.value);
      const a = await acctAct("give", { logins: on("login"), keys: on("key"), memory: !!(notes && notes.checked) });
      if (!a.ok) { look(); return; }
      closeDialog();
      sxRedraw();
    });
    row.append(no, yes);
    d.appendChild(row);
  });
}
const SX_AI = { claude: "Claude", codex: "ChatGPT", gemini: "Gemini", antigravity: "Google Antigravity", qwen: "Qwen", kimi: "Kimi", iflow: "iFlow" };
/* What the cloud may use now (alice/sync/logins.py): one switch each. The secrets themselves never come to this page. */
async function sxCloudUses(page, up) {
  const r = await acctAct("secrets");
  if (!r.ok) return;
  const s = sxSection(page, _("What ALICE in the cloud may use"), _("On: the server can read it and answer with it. Off: it only goes between your own devices, encrypted, and the server can't read it."));
  for (const x of r.logins || []) {
    const cloud = (x.moving_to || x.where) === "cloud";
    s.appendChild(sxLine(SX_AI[x.provider] || x.provider, x.name.replace(/\.json$/, "") + (x.moving_to ? " · " + _("moving") : x.where === "local" ? " · " + _("on this PC, not synced yet") : ""),
      sxSwitch(cloud, async (v) => { const a = await acctAct("secret_where", { name: x.name, devices_only: !v }); if (!a.ok) return false; }, x.name)));
  }
  for (const k of r.env || []) {
    s.appendChild(sxLine(k.name, _("API key") + (k.marked && !k.in_cloud ? " · " + _("on its way") : ""),
      sxSwitch(k.marked, async (v) => { const a = await acctAct("secret_env", { name: k.name, on: v }); if (!a.ok) return false; }, k.name)));
  }
  s.appendChild(sxLine(_("What ALICE remembers about you"), _("Your memory notes, kept the same here and in the cloud. Off: nothing new goes up."),
    sxSwitch(up.memory !== false, async (v) => { const a = await acctAct("give_memory", { on: v }); if (!a.ok) return false; }, _("What ALICE remembers about you"))));
  s.appendChild(sxNote(_("Your chats on this PC never go up. Plugins, hooks and MCP servers don't either: they run programs.")));
  s.appendChild(sxActions(sxBtn(_("Stop sending from this PC"), async () => {
    if (!(await confirmDialog(_("Stop sending this PC's data?"), _("Nothing more goes up from this PC. What is already in the account stays there, and this PC keeps all its data."), _("Stop")))) return;
    if ((await acctAct("upload_stop")).ok) sxRedraw();
  }, "q")));
}

/* The account's devices, and letting a new one in. */
async function sxCloudDevices(page, d) {
  const devs = sxSection(page, _("Your devices"));
  devs.appendChild(sxLine(_("Add your phone"), _("Open ALICE on the phone, choose “Scan the code on my computer”, and point it at the code shown here."), sxBtn(_("Show the code"), sxInvite, "p")));
  const r = await acctAct("devices");
  for (const x of r.devices || []) {
    const odd = x.state === "unverified";
    devs.appendChild(sxItem((x.name || x.kind) + (x.this ? _(" (this PC)") : ""),
      (x.state === "pending" ? _("waiting to be let in") : odd ? _("not in the signed device list: don't trust it") : x.kind === "phone" ? _("phone") : _("computer")) + " · " + x.fingerprint, [
        x.state === "pending" && sxBtn(_("Approve"), () => sxLetIn(x), "p"),
        !x.this && !odd && sxBtn(_("Remove"), async () => {
          if (!(await confirmDialog(_("Remove {name}?", { name: x.name || x.kind }), _("It loses access at once, and the vaults move to new keys. That also gives you a new recovery code."), _("Remove")))) return;
          const a = await acctAct("revoke", { device: x.id });
          if (!a.ok) return;
          if (a.recovery_code) acctShowCode(_("New recovery code"), _("The old recovery code no longer works. Write this one down."), a.recovery_code);
          sxRedraw();
        }, "d"),
      ], { mono: false, dot: x.state === "pending" || odd ? "warn" : "ok" }));
  }
  if (r.account_fingerprint) devs.appendChild(sxLine(_("Account fingerprint"), r.account_fingerprint + " · " + _("the same on every device of this account")));
  const g = await acctAct("gateway");
  if (g.ok) {
    const sub = !g.enabled ? _("Off. When on, your phone reaches this PC from anywhere, end-to-end encrypted. Every request is logged here.")
      : g.connected ? _("On, connected to the account server") : _("On, not connected yet");
    devs.appendChild(sxLine(_("Use this PC from my other devices"), sub, sxSwitch(g.enabled, async (v) => { await acctAct("gateway_set", { on: v }); sxRedraw(); })));
    if ((g.recent || []).length) devs.appendChild(sxDisclose(_("Recent requests"), (b) => b.appendChild(sxCode(g.recent.join("\n")))));
  }
}
function sxLetIn(x) {
  showDialog((dd) => {
    const code = sxField(_("Code shown on the new device"), "");
    const fp = sxField(_("Fingerprint shown on the new device"), "", { mono: true });
    dd.append(el("h2", "", _("Approve {name}?", { name: x.name || x.kind })),
      el("p", "", _("Only approve a device you are holding. Type the code and the fingerprint it shows; ALICE checks the fingerprint against the device's keys.")), code, fp);
    const b = el("div", "row"), no = el("button", "btn", _("Cancel")), yes = el("button", "btn accent", _("Approve"));
    no.addEventListener("click", closeDialog);
    yes.addEventListener("click", async () => {
      const a = await acctAct("approve", { device: x.id, code: code.value, fingerprint: fp.value });
      if (a.ok) { closeDialog(); toast(_("Approved")); sxRedraw(); }
    });
    b.append(no, yes);
    dd.appendChild(b);
  });
}
/* A QR code for a new phone; when a phone has scanned it, one yes lets it in. */
async function sxInvite() {
  const r = await acctSure("invite");
  if (!r.ok) return;
  showDialog((d) => {
    d.classList.add("acct-invite");
    const title = el("h2", "", _("Scan this with ALICE on your phone")), text = el("p", "", _("On the phone: ALICE, “Scan the code on my computer”. The code is good for five minutes."));
    const row = el("div", "row"), no = el("button", "btn", _("Close"));
    no.addEventListener("click", closeDialog);
    row.append(no);
    const pic = sxPicture(r.qr, _("QR code for your phone"));
    d.append(title, pic, text, row);
    const poll = async () => {
      if (!pic.isConnected || $("#overlay").hidden) return;
      if (Date.now() / 1000 > r.ends) { title.textContent = _("The code ran out"); text.textContent = _("Close this and show a new one."); pic.remove(); return; }
      const s = await api("/api/account/action", { action: "invite_state" });
      if (!pic.isConnected || $("#overlay").hidden) return;
      if (!s || !s.found) { setTimeout(poll, 1500); return; }
      title.textContent = _("Let {name} in?", { name: s.found.name || _("this phone") });
      text.textContent = _("It scanned the code just now. It will see your account's chats and what your devices share.");
      pic.remove();
      const yes = el("button", "btn primary", _("Let it in"));
      yes.addEventListener("click", async () => {
        yes.disabled = true;
        const a = await acctAct("invite_accept");
        if (a.ok) { closeDialog(); toast(_("Your phone is in")); sxRedraw(); } else yes.disabled = false;
      });
      no.textContent = _("No");
      row.append(yes);
      yes.focus();
    };
    setTimeout(poll, 1500);
  });
}

/* How the owner signs in, and the recovery code. */
function sxCloudWays(page, info) {
  const w = info.ways;
  if (!w) return;
  const s = sxSection(page, _("How you sign in"), _("A new device also needs a yes from one of yours, whichever way you use."));
  const gone = (kind, id, title) => sxBtn(_("Remove"), async () => {
    if (!(await confirmDialog(_("Remove {name}?", { name: title }), _("You can't sign in with it any more. Your devices stay as they are."), _("Remove")))) return;
    if ((await acctSure("remove_way", { kind, id })).ok) sxRedraw();
  }, "d");
  for (const i of w.identities || []) {
    const title = i.kind === "google" ? "Google" : _("E-mail");
    s.appendChild(sxItem(title, i.hint, [gone(i.kind, i.id, title)], { mono: false, dot: "ok" }));
  }
  for (const k of w.passkeys || []) {
    s.appendChild(sxItem(_("Fingerprint, face or screen lock"), _("added {date}", { date: sxDay(k.created) }) + (k.last_used ? " · " + _("last used {date}", { date: sxDay(k.last_used) }) : ""), [gone("passkey", k.id, _("Fingerprint, face or screen lock"))], { mono: false, dot: "ok" }));
  }
  if (w.password) s.appendChild(sxItem(_("Name and password"), w.name, [gone("password", "", _("Name and password"))], { mono: false, dot: "ok" }));
  s.appendChild(sxActions(sxBtn(_("Add another way"), async () => {
    const r = await acctBrowserAdd();
    if (r && r.added) { toast(_("Added")); sxRedraw(); }
  })));
  const rec = sxSection(page, _("Recovery code"));
  rec.appendChild(sxLine(_("Lost it, or someone else saw it?"), _("A new one replaces it at once."), sxBtn(_("New recovery code"), async () => {
    if (!(await confirmDialog(_("Make a new recovery code?"), _("The old code stops working at once."), _("Make a new one")))) return;
    const a = await acctAct("new_recovery");
    if (a.ok) acctNewCode(a.recovery_code);
  })));
}
async function acctBrowserAdd() {
  // "add" itself asks for a fresh proof: with an older sign-in the page opens twice, first to confirm
  const about = await acctAct("about");
  if (about.ok && about.info && about.info.fresh === false && !(await acctBrowser({ mode: "confirm" }))) return null;
  return acctBrowser({ mode: "add" });
}
/* Space, signing out, deleting. */
function sxCloudEnd(page, d, info) {
  const s = sxSection(page, _("This account"));
  if (info.usage) s.appendChild(sxLine(_("Space used"), _("{size} of {most}", { size: sxMB(info.usage.bytes), most: sxMB(info.usage.most_bytes) })));
  if (info.limited) s.appendChild(sxLine(_("Commands in the cloud"), _("Off for this account: cloud chats can talk, search the web and read the files you attach, but run no commands. Whoever runs the server can turn it on.")));
  if (d.own_server) s.appendChild(sxLine(_("Server"), d.url));
  s.appendChild(sxLine(d.name, _("fingerprint {fp}", { fp: d.fingerprint }), acctOutBtn()));
  s.appendChild(sxLine(_("Delete the account"), _("Everything it keeps on the server goes, with its cloud chats, for good. This PC keeps its own chats and files."), sxBtn(_("Delete"), async () => {
    if (!(await confirmDialog(_("Delete the account for good?"), _("Its cloud chats, its files on the server and the devices' access are deleted at once. This can't be taken back."), _("Delete for good")))) return;
    const r = await acctSure("delete_account");
    if (!r.ok) return;
    toast(_("The account is deleted"));
    if (typeof refreshCloudSessions === "function") refreshCloudSessions(true);
    sxRedraw();
  }, "d")));
}
