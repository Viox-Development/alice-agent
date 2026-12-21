/* Settings, the Connections pages: Services, Model keys and accounts, Phone and devices. Built with the kit in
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

/* ================================================================== Phone and devices */
/* The phone on the same Wi-Fi (the phone bridge, its QR code and key) and this PC's ALICE account: sign up or in to an
   ALICE server, approve new devices with the code and fingerprint they show, remove one, and keep the recovery code. The
   crypto runs in ALICE on this PC (alice/account/client.py); this page only asks for what a person has to type. The phone
   was on Setup; both are how your other devices reach ALICE, so they are one page (#1154, item 36 of #1158). */
function acctShowCode(title, text, code) {
  // The recovery code is shown once, here: nothing else on the PC keeps it.
  showDialog((d) => {
    d.append(el("h2", "", title), el("p", "", text), el("pre", "sx-code is-big", code));
    const row = el("div", "row");
    const copy = el("button", "btn", _("Copy"));
    copy.addEventListener("click", () => navigator.clipboard.writeText(code).then(() => toast(_("Copied"))));
    const ok = el("button", "btn primary", _("I wrote it down"));
    ok.addEventListener("click", closeDialog);
    row.append(copy, ok);
    d.appendChild(row);
  });
}
async function acctAct(action, body) {
  const r = await api("/api/account/action", Object.assign({ action: action }, body || {}));
  if (r && r.recovery_code && !r.ok) {
    acctShowCode(_("New recovery code"), _("Removing the device stopped halfway, but this new recovery code is already the only one that works. Write it down, then try again."), r.recovery_code);
  } else if (!r || !r.ok) {
    toast((r && r.error) || _("didn't work"));
  }
  return r || { ok: false };
}
const SX_ACCOUNT = { mode: "in" };
SX_DRAW.account = async () => {
  const page = sxPage(_("Phone and devices"), _("Your phone on the same Wi-Fi, and one ALICE account for this PC, your phone and ALICE in the cloud."));
  const phone = el("div");
  page.appendChild(phone);
  // On the phone the bridge is the line it talks through: turning it off or making a new key there would cut it off.
  if (SX_PHONE) sxSection(phone, _("Phone")).appendChild(sxLine(_("This phone"), _("Connected to the computer at {host}. The phone bridge and its key are changed on the PC.", { host: window.AliceBackend ? AliceBackend.host() : location.host }), null));
  else await sxPhoneBridge(phone);
  // the account asks its server for devices and codes: not while the search index is built off screen
  if (SX.indexing) { sxSection(page, _("ALICE account")); return page; }
  await sxAccount(page);
  return page;
};
/* The phone bridge: on, then the QR code to scan, the address, the Android app's state and a new key. Redrawn in place
   so the account below isn't asked again. */
async function sxPhoneBridge(box) {
  const ph = ((await api("/api/setup")) || {}).phone || {};
  box.replaceChildren();
  const again = () => sxPhoneBridge(box);
  const ps = sxSection(box, _("Phone"));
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
/* The provider sign-ins and .env keys the account sync carries (alice/sync/logins.py): where each one is kept, and a
   switch to keep a sign-in on devices only (out of the server's reach) or to send a key to ALICE in the cloud. The
   secrets themselves never come to this page. */
async function sxAccountSecrets(page) {
  const r = await acctAct("secrets");
  if (!r.ok) return;
  const s = sxSection(page, _("Synced sign-ins and keys"), _("Provider sign-ins go to every device of this account. In the cloud vault ALICE in the cloud can use them too; on devices only, the server can't read them."));
  if (!(r.logins || []).length) s.appendChild(sxEmpty(_("No provider sign-ins yet.")));
  for (const x of r.logins || []) {
    const where = x.where === "cloud" ? _("in the cloud vault") : x.where === "devices" ? _("on devices only") : _("on this PC, not synced yet");
    const sub = x.provider + " · " + where + (x.moving_to ? " · " + _("moving") : "");
    const devicesOnly = (x.moving_to || x.where) === "devices";
    s.appendChild(sxLine(x.name, sub, x.where === "local" ? null : sxSwitch(devicesOnly, async (v) => {
      const a = await acctAct("secret_where", { name: x.name, devices_only: v });
      if (!a.ok) return false;
      toast(v ? _("Moving it to devices only") : _("Moving it to the cloud vault"));
    }, _("Devices only"))));
  }
  const env = r.env || [];
  if (!env.length) return;
  s.appendChild(sxDisclose(_("API keys for ALICE in the cloud"), (b) => {
    b.appendChild(sxNote(_("Off by default. A key you turn on here goes to the cloud vault, for ALICE in the cloud; your other PCs keep their own keys.")));
    for (const k of env) {
      b.appendChild(sxLine(k.name, k.in_cloud ? _("in the cloud vault") : _("on this PC only"), sxSwitch(k.marked, async (v) => {
        const a = await acctAct("secret_env", { name: k.name, on: v });
        if (!a.ok) return false;
      }, _("Send to the cloud"))));
    }
  }));
}
/* Bringing this PC's data into the account (alice/sync/migration.py, #1050 step 13): until the user says yes, only the
   chat list goes up. The section lists what would go up (memory notes, sign-ins, the keys marked for the cloud) and what
   stays (the chats themselves, plugins, hooks and MCP servers, unmarked keys), then Upload; once on, Stop. */
function sxMB(bytes) { return bytes >= 1048576 ? (bytes / 1048576).toFixed(1) + " MB" : Math.max(1, Math.round(bytes / 1024)) + " KB"; }
async function sxAccountUpload(page) {
  const st = await acctAct("upload");
  if (!st.ok) return;
  const s = sxSection(page, _("This PC's data in the account"));
  if (st.state === "on") {
    s.appendChild(sxLine(_("Syncing"), _("This PC's memory notes and provider sign-ins go to the account, and ALICE in the cloud can use them. Its chats stay on this PC."),
      sxBtn(_("Stop"), async () => {
        if (!(await confirmDialog(_("Stop sending this PC's data?"), _("Nothing more goes up from this PC. What is already in the account stays there, and this PC keeps all its data."), _("Stop")))) return;
        const r = await acctAct("upload_stop");
        if (r.ok) sxRedraw();
      }, "q")));
    return;
  }
  s.appendChild(sxNote(st.state === "stopped" ? _("Stopped: nothing goes up from this PC. Upload again to go on.")
    : _("Nothing has gone up yet. This is what Upload sends; everything stays on this PC too.")));
  const r = await acctAct("upload", { preview: true });
  if (!r.ok || !r.preview) return;
  const p = r.preview, m = p.memory || {};
  const up = sxSection(page, _("Goes up to the account"));
  up.appendChild(m.on
    ? sxItem(_("Memory notes"), _("{n} notes, {size}; {new} not in the account yet", { n: m.files, size: sxMB(m.bytes || 0), new: m.new }), [], { dot: "ok" })
    : sxItem(_("Memory notes"), _("The memory is off on this PC, so no notes go up."), [], { dot: "off" }));
  if (m.on && (m.names || []).length) up.appendChild(sxDisclose(_("The notes that go up"), (b) => b.appendChild(sxCode(m.names.join("\n") + (m.new > m.names.length ? "\n…" : "")))));
  if ((p.logins || []).length) {
    up.appendChild(sxItem(_("Provider sign-ins"), p.logins.map((x) => x.name + " · " + (x.where === "devices" ? _("devices only") : _("cloud vault"))).join(", "), [], { dot: "ok" }));
  } else up.appendChild(sxItem(_("Provider sign-ins"), _("None on this PC."), [], { dot: "off" }));
  up.appendChild(sxItem(_("API keys for ALICE in the cloud"), (p.keys || []).length ? p.keys.join(", ") : _("None marked. Keys go up only when you turn them on below."), [], { dot: (p.keys || []).length ? "ok" : "off" }));
  const stays = sxSection(page, _("Stays on this PC only"));
  stays.appendChild(sxItem(_("Your chats"), _("They stay PC chats. Your phone sees them while this PC is on."), [], { dot: "off" }));
  stays.appendChild(sxItem(_("Plugins, hooks and MCP servers"), _("Never synced: they run programs."), [], { dot: "off" }));
  if ((p.keys_left || []).length) stays.appendChild(sxItem(_("Other API keys"), p.keys_left.join(", "), [], { dot: "off" }));
  if (m.too_large_count) stays.appendChild(sxItem(_("Notes too large to sync"), (m.too_large || []).join(", "), [], { dot: "warn" }));
  stays.appendChild(sxActions(sxBtn(_("Upload"), async () => {
    const a = await acctAct("upload_start");
    if (!a.ok) return;
    toast(_("Uploading in the background"));
    sxRedraw();
  }, "p")));
}
/* This PC's ALICE account, below the phone. */
async function sxAccount(page) {
  const d = (await api("/api/account")) || {};
  sxSection(page, _("ALICE account"), _("One account for this PC, your phone and ALICE in the cloud. Secrets are encrypted on your devices; the server only stores what it can't read, except the cloud vault that cloud chats need."));
  if (!d.ok) { page.appendChild(sxNote(d.error || _("didn't work"), "bad")); return; }
  if (!d.signed_in) {
    const s = sxSection(page, "");
    const up = SX_ACCOUNT.mode === "up";
    s.appendChild(sxOptions([["in", _("Sign in")], ["up", _("Create account")]], SX_ACCOUNT.mode, (v) => { SX_ACCOUNT.mode = v; sxRedraw(); }, _("Sign in or create an account")));
    const url = sxField(_("Server address (https://...)"), d.url || "", { type: "url", mono: true });
    const name = sxField(_("User name"), "");
    const pw = sxField(_("Password"), "", { type: "password" });
    pw.autocomplete = up ? "new-password" : "current-password";
    const totp = sxField(_("6-digit code from your authenticator app"), "");
    totp.inputMode = "numeric";
    totp.autocomplete = "one-time-code";
    s.append(sxLine(_("Server"), _("The ALICE server you run, or 127.0.0.1 for a test"), url, { stack: true }),
      sxLine(_("User name"), "", name, { stack: true }),
      sxLine(_("Password"), up ? _("At least 12 characters") : "", pw, { stack: true }));
    if (up) {
      const setup = el("div", "sx-totp");
      s.append(sxLine(_("Second step"), _("A code from an app on your phone is asked at every sign-in"), sxBtn(_("Set up the authenticator"), async () => {
        const r = await acctAct("totp", { url: url.value, name: name.value });
        if (!r.ok) return;
        setup.replaceChildren(sxText("p", "sx-hint", _("Scan this with an authenticator app (or type the key), then enter the code it shows.")));
        if (r.qr) { const q = el("img", "sx-qr"); q.alt = _("QR code"); q.src = "data:image/svg+xml;charset=utf-8," + encodeURIComponent(r.qr); setup.appendChild(q); }
        setup.appendChild(sxCode(r.secret));
      })), setup);
    }
    s.append(sxLine(_("Code"), "", totp, { stack: true }), sxActions(sxBtn(up ? _("Create account") : _("Sign in"), async () => {
      const r = await acctAct(up ? "sign_up" : "sign_in", { url: url.value, name: name.value, password: pw.value, totp: totp.value });
      if (!r.ok) return;
      pw.value = "";
      if (r.recovery_code) {
        acctShowCode(_("Your recovery code"), _("If you lose every device, this code is the only way back into your vaults. Write it on paper and keep it somewhere safe. ALICE won't show it again."), r.recovery_code);
      }
      sxRedraw();
    }, "p")));
    return;
  }
  const me = sxSection(page, _("This PC"));
  me.append(
    sxLine(_("Server"), d.url, sxBtn(_("Sign out"), async () => {
      if (await confirmDialog(_("Sign out?"), _("This PC keeps all its chats, memory and keys and works on its own again. It stays in the account's device list until you remove it from another device."), _("Sign out"))) {
        await acctAct("sign_out");
        sxRedraw();
      }
    }, "q")),
    sxLine(d.name, _("fingerprint {fp}", { fp: d.fingerprint })));
  if (d.state === "pending") {
    const w = sxSection(page, _("Waiting for approval"), _("On a device that is already in the account, open Account, choose this PC and enter this code. Check that the fingerprint it shows is the same as here."));
    const r = await acctAct("approval_code");
    if (r.ok) w.appendChild(sxCode(r.code + "\n" + r.fingerprint));
    const rc = sxField(_("Recovery code"), "", { mono: true });
    w.append(
      sxLine(_("Approved elsewhere?"), "", sxBtn(_("I approved it"), async () => {
        const c = await acctAct("check");
        if (c.ok && c.state === "pending") toast(_("Not approved yet"));
        else sxRedraw();
      }, "p")),
      sxLine(_("No other device?"), _("The recovery code approves this PC instead"),
        sxEntry(rc, sxBtn(_("Use the recovery code"), async () => { const c = await acctAct("recover", { recovery_code: rc.value }); if (c.ok) sxRedraw(); })), { stack: true }));
    return;
  }
  const g = await acctAct("gateway");
  if (g.ok) {
    const s = sxSection(page, _("Your other devices"));
    const sub = !g.enabled ? _("Off. When on, your approved devices reach this PC through the account server, end-to-end encrypted. Every request is logged here.")
      : g.connected ? _("On, connected to the account server") : _("On, not connected yet");
    s.appendChild(sxLine(_("Let my other devices use this PC"), sub, sxSwitch(g.enabled, async (v) => { await acctAct("gateway_set", { on: v }); sxRedraw(); })));
    if ((g.recent || []).length) s.appendChild(sxDisclose(_("Recent requests"), (b) => b.appendChild(sxCode(g.recent.join("\n")))));
  }
  await sxAccountUpload(page);
  const devs = sxSection(page, _("Devices"));
  const r = await acctAct("devices");
  if (r.account_fingerprint) devs.appendChild(sxLine(_("Account fingerprint"), r.account_fingerprint + " · " + _("the same on every device of this account")));
  for (const x of r.devices || []) {
    const odd = x.state === "unverified";
    devs.appendChild(sxItem((x.name || x.kind) + (x.this ? _(" (this PC)") : ""),
      (x.state === "pending" ? _("waiting for approval") : odd ? _("not in the signed device list: don't trust it") : x.kind) + " · " + x.fingerprint, [
        x.state === "pending" && sxBtn(_("Approve"), () => showDialog((dd) => {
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
        }), "p"),
        !x.this && !odd && sxBtn(_("Remove"), async () => {
          if (!(await confirmDialog(_("Remove {name}?", { name: x.name || x.kind }), _("It loses access at once, and the vaults move to new keys. That also gives you a new recovery code."), _("Remove")))) return;
          const a = await acctAct("revoke", { device: x.id });
          if (!a.ok) return;
          if (a.recovery_code) acctShowCode(_("New recovery code"), _("The old recovery code no longer works. Write this one down."), a.recovery_code);
          sxRedraw();
        }, "d"),
      ], { mono: false, dot: x.state === "pending" || odd ? "warn" : "ok" }));
  }
  await sxAccountSecrets(page);
  const pk = await acctAct("passkeys");
  if (pk.ok && pk.available) {
    const ps = sxSection(page, _("Passkeys"), _("Sign in with your phone's or computer's screen lock instead of a password and a code. A new device still needs approval from one you already have."));
    for (const k of pk.passkeys || []) {
      const when = new Date(k.created * 1000).toLocaleDateString();
      ps.appendChild(sxItem(_("Passkey {id}", { id: String(k.id).slice(0, 8) }),
        _("added {date}", { date: when }) + (k.last_used ? " · " + _("last used {date}", { date: new Date(k.last_used * 1000).toLocaleDateString() }) : "") + (k.synced ? " · " + _("synced") : ""), [
          sxBtn(_("Remove"), async () => {
            if (!(await confirmDialog(_("Remove this passkey?"), _("It can't sign in any more. Your devices stay as they are."), _("Remove")))) return;
            const a = await acctAct("remove_passkey", { id: k.id });
            if (a.ok) sxRedraw();
          }, "d"),
        ], { mono: false, dot: "ok" }));
    }
    ps.appendChild(sxLine(_("Add a passkey"), _("Open this address in the browser on your phone or computer, sign in there and choose Add a passkey."), sxCode(pk.page)));
  }
  sxSection(page, _("Recovery")).appendChild(sxLine(_("Recovery code"), _("Lost it, or someone else saw it? Make a new one."), sxBtn(_("New recovery code"), async () => {
    if (!(await confirmDialog(_("Make a new recovery code?"), _("The old code stops working at once."), _("Make a new one")))) return;
    const a = await acctAct("new_recovery");
    if (a.ok) acctShowCode(_("New recovery code"), _("The old recovery code no longer works. Write this one down."), a.recovery_code);
  })));
}
