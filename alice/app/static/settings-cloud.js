"use strict";
/* Settings, the Cloud and phone page: this PC's ALICE account. Signing in through the browser, what ALICE in the cloud
   may use, the devices, how to sign in, the recovery code, leaving. On the computer only: the phone has its own account
   page. Built with the kit in settings.js; loads after settings-connect.js, which holds the page itself.

   The crypto runs in ALICE on this PC (alice/account/client.py, alice/app/account_panel.py): these screens only ask for
   what a person has to say or type, over /api/account and /api/account/action. */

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
        if (r.state === "gone" || r.state === "none") { over(_("The page ran out"), _("It is good for ten minutes. Start again.")); return false; }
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
    w.append(sxText("p", "", _("On your phone, open your account in ALICE, choose “Scan its code” under “Let a device in”, and point it at this picture.")),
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
