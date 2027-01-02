"use strict";
/* Settings, the Cloud and phone page: this PC's ALICE account. Signing in through the browser, what ALICE in the cloud
   may use, the devices, how to sign in, the recovery code, leaving. On the computer only: the phone has its own account
   page. Built with the kit in settings.js; loads after settings-connect.js, which holds the page itself.

   The crypto runs in ALICE on this PC (alice/account/client.py, alice/app/account_panel.py): these screens only ask for
   what a person has to say or type, over /api/account and /api/account/action. */

/* One thing to read or do, in the middle of the page or of a window: ALICE's picture, a title, a sentence, buttons. */
function acctScene(root, o) {
  root.classList.add("acct-scene");
  if (o.face) {
    const img = el("img", "acct-face");
    img.src = aliceAt("/static/alice.png");
    img.alt = "";
    root.appendChild(img);
  }
  const title = el("h2", "at-display", o.title), text = el("p", "acct-lead", o.text || "");
  root.append(title, text);
  root.append(...(o.body || []).filter(Boolean));
  if (o.buttons) { const b = el("div", "acct-acts"); b.append(...o.buttons.filter(Boolean)); root.appendChild(b); }
  if (o.note) root.appendChild(el("p", "at-note", o.note));
  return { title, text };
}
function acctBtn(label, act, main) {
  const b = el("button", "at-btn" + (main ? " is-p" : ""), label);
  b.type = "button";
  b.addEventListener("click", act);
  return b;
}
/* The recovery code is shown once, here: nothing else on the PC keeps it. The window goes on only after the code was
   saved, copied or written down, and until then the page goes on saying that nobody kept it. Resolves when it closes.
   spare: these are a browser's backup codes instead, which nothing here keeps asking about. */
function acctShowCode(title, text, code, spare) {
  return new Promise((resolve) => {
    showDialog((d) => {
      d.classList.add("acct-go", "is-kept");
      const go = acctBtn(_("Continue"), () => { if (!spare) api("/api/account/action", { action: "recovery_seen" }).then(() => sxRedraw()); closeDialog(); resolve(); });
      go.disabled = true;
      const kept = () => { go.disabled = false; };
      const paper = el("button", "acct-link", _("I wrote it down on paper"));
      paper.type = "button";
      paper.addEventListener("click", () => { kept(); go.focus(); });
      acctScene(d, { title, text, body: [el("pre", spare ? "sx-code" : "sx-code is-big", code)],
        buttons: [acctBtn(_("Save as a file"), () => { acctSaveCode(code, spare); kept(); }, true),
          acctBtn(_("Copy"), () => navigator.clipboard.writeText(code).then(() => { toast(_("Copied")); kept(); })), go, paper],
        note: _("You can go on once you have kept it. ALICE won't show it again.") });
    });
  });
}
function acctSaveCode(code, spare) {
  const words = spare ? [_("ALICE Lumière backup codes"), _("Each opens your account in a browser once. Don't show them to anyone.")]
    : [_("ALICE Lumière recovery code"), _("If you lose all your devices, only this code opens your encrypted data. Don't show it to anyone.")];
  const url = URL.createObjectURL(new Blob([words[0] + "\n\n" + code + "\n\n" + words[1] + "\n"], { type: "text/plain;charset=utf-8" }));
  const a = el("a");
  a.href = url;
  a.download = (spare ? _("ALICE backup codes") : _("ALICE recovery code")) + ".txt";
  document.body.appendChild(a);
  a.click();
  a.remove();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
}
function acctNewCode(code) {
  return acctShowCode(_("Keep your recovery code"), _("If you lose all your devices, only this code opens your encrypted data."), code);
}
async function acctAct(action, body) {
  const r = await api("/api/account/action", Object.assign({ action: action }, body || {}));
  if (r && r.recovery_code && !r.ok) {
    acctShowCode(_("New recovery code"), _("Removing the device stopped halfway, but this new recovery code is already the only one that works. Keep it, then press Finish under Your devices."), r.recovery_code);
  } else if (!r || !r.ok) {
    if (!(r && r.code === "confirm")) toast((r && r.error) || _("didn't work"));
  }
  return r || { ok: false };
}
/* The same without a message: what the page only reads, where a failure is a state it shows. */
async function acctRead(action, body) { return (await api("/api/account/action", Object.assign({ action: action }, body || {}))) || { ok: false }; }
/* What needs a fresh proof of who is at the PC (letting a device in or out, a new recovery code, another way to sign in,
   deleting the account): when the server asks for it, the browser opens once more, then the action runs. */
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
    let done = false, since = 0;
    const end = (result) => { if (done) return; done = true; onDialogClose = null; closeDialog(); resolve(result); };
    showDialog((d) => {
      d.classList.add("acct-go", "is-kept");
      onDialogClose = () => { if (!done) { done = true; api("/api/account/action", { action: "connect_cancel" }); resolve(null); } };
      const title = el("h2", "", _("Opening your browser")), text = el("p", "", ""), say = el("p", "acct-say");
      say.setAttribute("role", "alert");
      say.hidden = true;
      const code = sxField(_("Code from the page"), "", { mono: true });
      code.autocomplete = "off";
      const typed = el("div", "acct-typed");
      typed.hidden = true;
      typed.open = true;
      typed.append(el("p", "", _("If ALICE didn't come to the front, the page shows a code. Type it here. If you see an error page instead, press Back in your browser.")),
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
        // done there, but the browser hasn't come back for a while: now the page shows its code, and this has a place for it
        since = r.state === "done" ? since || Date.now() : 0;
        typed.hidden = !since || Date.now() - since < 4000;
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
          if (r && r.code === "old") { end({ old: true, server: r.server || "" }); return; }
          over(r && r.code === "unreachable" ? _("The server can't be reached") : _("That didn't work"),
            r && r.code === "unreachable" ? _("Check your internet connection. Everything on this PC goes on working without it.") : (r && r.error) || "");
          return;
        }
        text.textContent = o.mode === "confirm" ? _("Show there that it's you, then this goes on by itself.")
          : o.mode === "add" ? _("Choose there what you want to add, then this goes on by itself.")
            : _("Sign in there. This goes on by itself when you are done.");
        setTimeout(poll, 900);
      })();
    });
  });
}
/* "Continue with your account", from anywhere in the app: this page, the setup, a cloud chat asked for without one. */
async function acctContinue(url) {
  SX_ACCOUNT.joining = true;
  try { return await acctSignIn(url); } finally { SX_ACCOUNT.joining = false; }
}
async function acctSignIn(url) {
  const r = await acctBrowser({ url: url || "" });
  if (!r) return false;
  if (r.old) { SX_ACCOUNT.old = r.server || url || ""; toast(_("This server is older than your ALICE. Sign in with your name and password.")); showSettings("account"); return false; }
  if (typeof refreshCloudSessions === "function") refreshCloudSessions(true);
  if (r.state === "approved" && !r.recovery_code) toast(_("Signed in"));
  await showSettings("account");
  if (r.recovery_code) await acctNewCode(r.recovery_code);  // a new account: keep the code, then what may work there
  if (r.recovery_code || r.state === "approved") await sxAsk(r.recovery_code ? "new" : "added");
  return true;
}
// joining: a sign-in is going on, whose own windows come before the one question (sxAsk); asked: it was shown on this page
const SX_ACCOUNT = { old: null, joining: false, asked: false };
function sxMB(bytes) { return bytes >= 1073741824 ? (bytes / 1073741824).toFixed(1) + " GB" : bytes >= 1048576 ? (bytes / 1048576).toFixed(1) + " MB" : Math.max(1, Math.round(bytes / 1024)) + " KB"; }
const sxDay = (ts) => new Date(ts * 1000).toLocaleDateString(ALICE_LOCALE, { day: "numeric", month: "long" });
function sxPicture(svg, alt) {
  // As an image: the app's icon rule (svg { fill: none; stroke }) would repaint an inline SVG.
  const q = el("img", "sx-qr");
  q.alt = alt;
  q.src = "data:image/svg+xml;charset=utf-8," + encodeURIComponent(svg);
  return q;
}

/* A question with two answers that both do something; null when it was closed. */
function acctAsk(title, text, no, yes) {
  return new Promise((resolve) => {
    showDialog((d) => {
      onDialogClose = () => resolve(null);
      d.append(el("h2", "", title), el("p", "", text));
      const row = el("div", "row");
      for (const [label, value] of [[no, false], [yes, true]]) {
        const b = el("button", "btn" + (value ? " accent" : ""), label);
        b.addEventListener("click", () => { onDialogClose = null; closeDialog(); resolve(value); });
        row.appendChild(b);
      }
      d.appendChild(row);
    });
  });
}
/* The account's part of the page in a box of its own. The rest of the page waits for it a moment, not for as long as a
   slow server takes: then a line stands in until the answers are here. */
async function sxAccountIn(page) {
  const box = el("div"), full = el("div"), wait = sxNote(_("Asking the account server…"));
  page.appendChild(box);
  const drawn = sxAccount(full).then(() => { wait.remove(); box.appendChild(full); });
  await Promise.race([drawn, new Promise((r) => setTimeout(r, 1500))]);
  if (!full.parentNode && !full.parent) box.appendChild(wait);
}
/* This PC's ALICE account: the way in, waiting to be let in, or the cloud as it is. */
async function sxAccount(page) {
  const d = (await api("/api/account")) || {};
  if (!d.ok) { page.appendChild(sxNote(d.error || _("didn't work"), "bad")); return; }
  if (ALICE_WEB) return sxWebHome(page);
  if (!d.signed_in) return sxCloudDoor(page, d);
  if (d.state === "pending") return sxCloudPending(page, d);
  return sxCloudHome(page, d);
}

/* Nobody is signed in: what the cloud is for, and one button. */
function sxCloudDoor(page, d) {
  if (SX_ACCOUNT.old !== null) return sxOldSignIn(page, SX_ACCOUNT.old || d.url);
  const s = sxSection(page, "");
  acctScene(s, { face: true, title: _("Let ALICE work while your computer is off"),
    text: _("Start something, switch the computer off, read the answer on your phone."),
    buttons: [acctBtn(_("Continue with your account"), () => acctContinue(), true)],
    note: _("If you don't want an account, ALICE goes on working on this computer as it is.") });
  page.appendChild(sxDisclose(_("Advanced: your own server"), (b) => {
    const url = sxField("https://", d.own_server ? d.url : "", { type: "url", mono: true });
    b.append(sxNote(_("Only if you run an ALICE server yourself.")),
      sxEntry(url, sxBtn(_("Continue"), () => { if (url.value.trim()) acctContinue(url.value.trim()); })));
  }));
}
/* A server from before the sign-in page: name, password and authenticator, here. */
function sxOldSignIn(page, server) {
  const s = sxSection(page, _("Sign in with a name and a password"), _("This server is older than your ALICE and has no sign-in page yet. Whoever runs it can update it."));
  const name = sxField(_("Name"), "");
  const pw = sxField(_("Password"), "", { type: "password" });
  pw.autocomplete = "current-password";
  const totp = sxField(_("6-digit code from your authenticator app"), "");
  totp.inputMode = "numeric";
  totp.autocomplete = "one-time-code";
  s.append(sxLine(_("Name"), "", name, { stack: true }), sxLine(_("Password"), "", pw, { stack: true }),
    sxLine(_("Code"), "", totp, { stack: true }), sxActions(sxBtn(_("Sign in"), async () => {
      const r = await acctAct("sign_in", { url: server, name: name.value, password: pw.value, totp: totp.value });
      if (!r.ok) return;
      pw.value = "";
      SX_ACCOUNT.old = null;
      sxRedraw();
    }, "p"), sxBtn(_("Back"), () => { SX_ACCOUNT.old = null; sxRedraw(); }, "q")));
}

/* Signed in, but no device of the account has let this PC in yet: the phone scans this square. */
async function sxCloudPending(page, d) {
  const s = sxSection(page, ""), pic = el("div", "acct-pic"), typed = el("div");
  const more = sxDisclose(_("My phone isn't with me"), (b) => b.appendChild(others));
  const others = el("div"), wait = sxNote(_("Waiting for your phone. This page goes on by itself."));
  acctScene(s, { title: _("Last step: approve it on your phone"), text: _("Open ALICE on your phone, press “Add a device” in your account, and scan this square."),
    body: [pic, wait, more] });
  // The code is good for five minutes. A new one takes its place without drawing the page again: someone may be typing
  // the recovery code below.
  const show = async () => {
    const r = await acctAct("approval_code");
    if (!r.ok) return false;
    pic.replaceChildren(sxPicture(r.qr, _("QR code for your phone")));
    typed.replaceChildren(sxCode(r.code + "\n" + r.fingerprint));
    return true;
  };
  if (await show()) {
    let left = 65;
    sxPoll(wait, async () => {
      const c = await acctRead("check");
      if (c.ok && c.state !== "pending") {
        if (typeof refreshCloudSessions === "function") refreshCloudSessions(true);
        SX_ACCOUNT.joining = true;
        await sxRedraw();
        acctIn(c.account_fingerprint);
        return false;
      }
      if (--left <= 0) { left = 65; await show(); }
      return true;
    }, 4000);
  } else wait.remove();
  const o = others;
  o.appendChild(sxLine(_("From another computer"), _("On that one, open Cloud and press Approve next to this computer's name. It asks for this code and this fingerprint:"), typed, { stack: true }));
  const rc = sxField(_("Recovery code"), "", { mono: true });
  o.appendChild(sxLine(_("With your recovery code"), _("The one you kept when you opened the account."),
    sxEntry(rc, sxBtn(_("Continue"), async () => { const c = await acctAct("recover", { recovery_code: rc.value }); if (c.ok) { SX_ACCOUNT.joining = true; await sxRedraw(); acctIn(""); } })), { stack: true }));
  const about = await acctRead("about"), asked = about.ok && about.info.reset;
  if (asked && asked.mine) {
    const ready = asked.at * 1000 <= Date.now();
    o.appendChild(sxLine(_("Starting over"), ready ? _("The week is over. The account can be emptied now, and this PC becomes its first device.")
      : _("Possible from {date}. Until then any of your devices can stop it.", { date: sxDay(asked.at) }),
    ready ? sxBtn(_("Empty it and start over"), async () => {
      if (!(await confirmDialog(_("Start the account over?"), _("What was kept in it is deleted for good. How you sign in stays the same."), _("Start over")))) return;
      const c = await acctAct("reset_start");
      if (c.ok) { sxRedraw(); if (c.recovery_code) acctNewCode(c.recovery_code); }
    }, "d") : sxBtn(_("Stop"), async () => { if ((await acctAct("reset_stop")).ok) sxRedraw(); }, "q")));
  } else if (about.ok && !about.old) {
    o.appendChild(sxLine(_("Lost every device and the code?"), _("Nobody can open what is in the account then, not even the server. You can empty it and start over after a week."),
      sxBtn(_("Ask to start over"), async () => {
        if (!(await confirmDialog(_("Ask to start over?"), _("In seven days you can empty the account and use it afresh. Until then any device that is still in it can stop this."), _("Ask")))) return;
        if ((await acctAct("reset_ask")).ok) sxRedraw();
      }, "q")));
  }
  sxSection(page, "").appendChild(sxLine(d.name, _("Not in the account yet"), acctOutBtn()));
}
/* This PC was let in. The account's fingerprint is the one thing a dishonest server can't make the same as on the phone.
   Once that was read, the one question follows. */
function acctIn(print) {
  showDialog((d) => {
    d.classList.add("acct-go");
    onDialogClose = () => { SX_ACCOUNT.joining = false; sxAsk("added"); };
    acctScene(d, { face: true, title: _("This computer was added"), text: _("Your cloud chats and memory are here."),
      buttons: [acctBtn(_("Open my chats"), () => { closeDialog(); closeSettingsWindow(); }, true)],
      note: print ? _("The device that approved it shows this account fingerprint: {fp}. If it shows another one, sign out here.", { fp: print }) : "" });
  });
}
/* After a device was let in by its code: both screens show the account's fingerprint, the one thing a dishonest server
   can't make the same. (A scanned code carries it, so there is nothing to compare then.) */
function acctLetIn(title, text, print) {
  if (!print) { toast(title); return; }
  showDialog((d) => {
    d.append(el("h2", "", title), el("p", "", text), el("pre", "sx-code is-big", print));
    dialogClose(d, _("It is the same"));
  });
}
function acctOutBtn() {
  return sxBtn(_("Sign out"), async () => {
    if (!(await confirmDialog(_("Sign out?"), _("This PC keeps all its chats, memory and keys and works on its own again. It stays in the account's device list until you remove it from another device."), _("Sign out")))) return;
    await acctAct("sign_out");
    if (typeof refreshCloudSessions === "function") refreshCloudSessions(true);
    sxRedraw();
  }, "q");
}

/* ------------------------------------------------------------------ in a browser */
/* The same page for a browser (alice/account/web.py answers): the account as it is and who is signed in. A browser holds
   none of the account's keys, so what needs them (letting a device in, the recovery code, deleting the account) stays in
   its place and says where it is done. */
function sxWebShow(devices) { WEB_AT.devices = devices; return showSettings("account"); }
async function sxWebHome(page) {
  if (WEB_AT.devices) {  // /account/devices
    page.appendChild(sxActions(sxBtn(_("Back"), () => sxWebShow(false), "q")));
    return sxWebDevices(page, await acctRead("devices"));
  }
  const [cloud, about] = await Promise.all([api("/api/cloud/state"), acctRead("about")]);
  const info = (about.ok && about.info) || {};
  if (info.reset) {
    page.appendChild(sxNote(_("Someone who signed in to your account asked to empty it on {date}. If that wasn't you, stop it.", { date: sxDay(info.reset.at) }), "bad"));
    page.appendChild(sxActions(sxBtn(_("Stop it"), async () => { if ((await acctAct("reset_stop")).ok) sxRedraw(); }, "p")));
  }
  const here = sxSection(page, _("ALICE in the cloud"));
  here.appendChild(sxLine(_("Your ALICE runs on the server"), _("Her chats, memory, files and tasks on this page are there. Work you started goes on after you close the browser."),
    sxBtn(_("Restart"), webRestart)));
  // the chats that a phone or a computer of the account keeps in the cloud: the server's core for them has to be up
  here.appendChild(cloud && !cloud.error
    ? sxLine(_("Cloud chats of your phone and computer"), _("They are under Sessions with a cloud beside them. A new one shows up on those devices too."), sxBtn(_("New cloud chat"), () => { closeSettingsWindow(); newCloudChat(); }))
    : sxLine(_("Cloud chats of your phone and computer"), _("They can't be shown right now. Your chats on this page aren't affected.")));
  sxSection(page, _("Your devices")).appendChild(sxLine(_("Browsers and devices"), _("Who is signed in to your account, and signing one of them out."),
    sxBtn(_("Show"), () => sxWebShow(true))));
  if (info.ways) sxCloudSignIn(page, info.ways);
  if ("codes" in info) {  // the browser's own spare keys (alice/account/second.py): the other codes of the account stay as they are
    sxSection(page, _("Backup codes")).appendChild(sxLine(_("{n} left", { n: info.codes }),
      _("For signing in to a browser when you don't have your fingerprint or authenticator with you. Each works once."), sxBtn(_("Make new ones"), async () => {
        if (!(await confirmDialog(_("Make new backup codes?"), _("The old ones stop working at once."), _("Make new ones")))) return;
        const r = await acctAct("new_codes");
        if (!r.ok) return;
        await acctShowCode(_("Keep your backup codes"), _("Each opens your account in a browser once. They are shown only now."), r.codes.join("\n"), true);
        sxRedraw();
      })));
  }
  sxSection(page, _("Recovery code")).append(
    pcLine(sxLine(_("Lost it, or someone else saw it?"), _("A new one replaces it at once."), sxBtn(_("New recovery code"))), "account"),
    pcLine(sxLine(_("Lost every device and the code?"), _("Nobody can open what is in the account then, not even the server. You can empty it and start over after a week."), sxBtn(_("Ask to start over"))), "account"));
  const s = sxSection(page, _("This account"));
  if (info.usage) s.appendChild(sxLine(_("Space used"), webSpace(info, sxMB)));
  if (info.limited) s.appendChild(sxLine(_("Commands in the cloud"), _("Off for this account: cloud chats can talk, search the web and read the files you attach, but run no commands. Whoever runs the server can turn it on.")));
  s.append(sxLine(_("Sign out"), _("Of this browser. Your ALICE and everything in her stay as they are."), sxBtn(_("Sign out"), async () => {
    if (await confirmDialog(_("Sign out?"), _("Of this browser. Your ALICE and everything in her stay as they are."), _("Sign out"))) await webSignOut();
  })),
    sxWebDelete(info));
}
// A server that gives backup codes also deletes an account from a browser that has just signed in; an older one doesn't.
function sxWebDelete(info) {
  const title = _("Delete the account"), help = _("Everything it keeps on the server goes, with your ALICE there and its cloud chats, for good.");
  if (!("codes" in info)) return pcLine(sxLine(title, help, sxBtn(title)), "account");
  return sxLine(title, help, sxBtn(_("Delete"), async () => {
    if (!(await confirmDialog(_("Delete the account for good?"), _("Your ALICE on the server, its chats, memory and files, the cloud chats and the devices' access are deleted at once. This can't be taken back."), _("Delete for good")))) return;
    if ((await acctAct("delete_account", { sure: true })).ok) webLeave();
  }, "d"));
}
/* The browsers and devices that are signed in; a browser can be signed out from here. */
function sxWebDevices(page, r) {
  const s = sxSection(page, _("Your devices"));
  s.appendChild(sxLine(_("Add your phone"), _("Open this page in the phone's browser, or get the ALICE app there and continue with this account.")));
  if (!r.ok) { s.appendChild(sxNote(r.error || _("didn't work"))); return; }
  const rows = r.devices || [], webs = rows.filter((x) => x.kind === "web");
  const kinds = { web: _("browser"), phone: _("phone") };
  for (const x of rows) {
    const seen = x.last_seen ? " · " + _("last used {date}", { date: sxWhen(x.last_seen) }) : "";
    s.appendChild(sxItem((x.name || kinds[x.kind] || _("computer")) + (x.this ? _(" (this browser)") : ""),
      (x.state === "pending" ? _("waiting to be let in: approve it on your phone or computer") : kinds[x.kind] || _("computer")) + (x.this ? "" : seen), [
        x.kind === "web" && !x.this && sxBtn(_("Sign out"), async () => {
          if (!(await confirmDialog(_("Sign out of {account}?", { account: x.name || kinds.web }), _("Whoever uses it has to sign in again."), _("Sign out")))) return;
          if ((await acctAct("revoke", { device: x.id })).ok) { toast(_("{name} is signed out", { name: x.name || kinds.web })); sxRedraw(); }
        }, "d"),
      ], { dot: x.state === "pending" ? "warn" : "ok" }));
  }
  if (rows.length > webs.length) s.appendChild(sxText("p", "sx-hint", _("A phone or a computer is removed in ALICE on another one of them.")));
  if (webs.length > 1) s.appendChild(sxActions(sxBtn(_("Sign out of every browser"), async () => {
    if (await confirmDialog(_("Sign out of every browser?"), _("This one too. Your phone and computer stay signed in."), _("Sign out"))) await webSignOut(true);
  }, "q")));
  s.appendChild(pcLine(sxLine(_("Use this PC from my other devices"), _("Off. When on, your phone reaches this PC from anywhere, end-to-end encrypted. Every request is logged here."), sxSwitch(false, () => false)), "setting"));
}
/* Out of this browser, or of all of them: the server ends the session and the sign-in page follows. */
async function webSignOut(everywhere) {
  if (typeof KASA !== "undefined") await Promise.all(KASA.tabs.filter((t) => t.dirty).map(kasaSave));  // a note being written
  const r = await acctRead(everywhere === true ? "sign_out_everywhere" : "sign_out");
  if (r.ok) webLeave(); else toast(r.error || _("didn't work"));
}
// To the way in, with what this browser kept cleared away (mode.js).
function webLeave() { aliceLeave(aliceAt("")); }

/* Signed in: where the cloud stands, then everything about the account. */
async function sxCloudHome(page, d) {
  const [cloud, about, up, used, devices, gate] = await Promise.all([api("/api/cloud/state"),
    ...["about", "upload", "secrets", "devices", "gateway"].map((a) => acctRead(a))]);
  const info = (about.ok && about.info) || {}, old = !!about.old;
  if (about.recovery_code) setTimeout(() => acctNewCode(about.recovery_code).then(() => sxAsk("new")), 0);  // a set-up that was cut off is done now
  if (info.reset && !info.reset.mine) {
    page.appendChild(sxNote(_("Someone who signed in to your account asked to empty it on {date}. If that wasn't you, stop it.", { date: sxDay(info.reset.at) }), "bad"));
    page.appendChild(sxActions(sxBtn(_("Stop it"), async () => { if ((await acctAct("reset_stop")).ok) sxRedraw(); }, "p")));
  }
  sxCloudAddress(page, info);
  if (old) page.appendChild(sxNote(_("This server is older than your ALICE. Until whoever runs it updates it, adding a phone by its code, other ways to sign in and deleting the account are missing here.")));
  sxCloudState(page, d, cloud || {}, up, used);
  if (up.ok && up.state === "on" && used.ok) sxCloudUses(page, up, used);
  sxCloudDevices(page, d, devices, gate, old);
  sxCloudWays(page, info);
  sxCloudEnd(page, d, info, old);
  if (!about.recovery_code) sxAsk();
}
/* An account from before there were addresses: offered once, and never again after Later. */
function sxCloudAddress(page, info) {
  const o = info.offers || {};
  if (!info.ways || (info.ways.identities || []).length || !(o.email || o.google) || localStorage.getItem("acctNoAddress")) return;
  const s = sxSection(page, _("Add a mail address to your account"), _("Then you can sign in with Google or with a code sent to your mail."));
  s.appendChild(sxActions(sxBtn(_("Add my address"), sxAddWay, "p"),
    sxBtn(_("Later"), () => { localStorage.setItem("acctNoAddress", "1"); s.remove(); }, "q")));
}
/* The steps from an empty account to an answer from the cloud, as they stand; the next one has the button. */
function sxCloudState(page, d, cloud, up, used) {
  const s = sxSection(page, _("ALICE in the cloud"));
  const line = (state, title, help, control) => { const l = sxLine(title, help, control || null); l.classList.add("is-" + state); s.appendChild(l); return l; };
  if (d.recovery_unseen) {
    line("warn", _("Your recovery code"), _("You haven't kept it yet. Without it, losing all your devices means losing what is in the account."),
      sxBtn(_("Make a new code"), async () => { const r = await acctSure("new_recovery"); if (r.ok) acctNewCode(r.recovery_code); }));
  }
  if (cloud.error) {
    const signedOut = cloud.code === "signed_out" || cloud.code === "no_account";
    line("bad", signedOut ? _("Your sign-in ended") : _("The cloud can't be reached right now"),
      signedOut ? _("Sign in once more to go on.") : _("Your chats there are safe, and this PC goes on working. ALICE keeps trying."),
      signedOut ? sxBtn(_("Continue with your account"), () => acctContinue(d.own_server ? d.url : ""), "p") : sxBtn(_("Try again"), sxRedraw));
    return;
  }
  // something the cloud can answer with is on its way: only then does waiting help
  const given = up.ok && up.state === "on" && ((used.logins || []).some((x) => (x.moving_to || x.where) === "cloud") || (used.env || []).some((k) => k.marked));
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
      sxBtn(_("Choose"), () => sxAsk("again"), "p"));
  }
}
/* What a key is called by people who never saw a .env file. */
const SX_KEYS = { GEMINI_API_KEY: "Gemini", ANTHROPIC_API_KEY: "Claude", OPENAI_API_KEY: "OpenAI", OPENROUTER_API_KEY: "OpenRouter", GROQ_API_KEY: "Groq",
  CEREBRAS_API_KEY: "Cerebras", MISTRAL_API_KEY: "Mistral", NVIDIA_API_KEY: "NVIDIA", COHERE_API_KEY: "Cohere", SAMBANOVA_API_KEY: "SambaNova", ZAI_API_KEY: "Z.ai",
  GITHUB_TOKEN: "GitHub", AI_GATEWAY_API_KEY: "Vercel AI Gateway", ELEVENLABS_API_KEY: "ElevenLabs", YOUTUBE_API_KEY: "YouTube", STEAM_API_KEY: "Steam" };
const sxKeyName = (k) => (SX_KEYS[k] ? _("Your {name} key", { name: SX_KEYS[k] }) : k);
const sxLoginName = (x) => _("Your {name} account", { name: SX_AI[x.provider] || x.provider });
const sxLoginWho = (x) => { const n = x.name.replace(/\.json$/, ""), at = n.indexOf(x.provider + "-"); return at === 0 ? n.slice(x.provider.length + 1) : n; };
/* The one question of a computer that is in an account: should everything it can give work in the cloud too? It says what
   would go, and nothing goes before the yes. when: "new" or "added" straight after the computer joined, where a computer
   with nothing to give gets the list instead; "again": they press for it; else the app's start or this page, for one that joined before there was a
   question. ALICE on the PC remembers the answer (alice/app/account_panel.py, _offer): it is asked once for an account. */
async function sxAsk(when) {
  if (ALICE_WEB || (!when && (SX_ACCOUNT.joining || SX_ACCOUNT.asked))) return;
  const again = when === "again", r = await acctRead("offer", { again }), first = when === "new";
  // another window is open, or a sign-in began meanwhile: this can wait for the next time
  if (!$("#overlay").hidden || (!when && (SX_ACCOUNT.joining || SX_ACCOUNT.asked))) return;
  if (again ? r.show !== "all" : when && (r.ok ? r.show === "list" : first)) { await sxGive(first); return; }
  if (!r.ok || r.show !== "all") return;
  SX_ACCOUNT.asked = true;
  showDialog((d) => {
    d.classList.add("acct-go");
    const goes = el("div", "acct-goes"), keys = r.keys || [], names = keys.map((k) => SX_KEYS[k] || k).join(", ");
    if (keys.length) goes.appendChild(el("p", "", keys.length === 1 ? _("Your API key goes there: {name}.", { name: names }) : _("Your {n} API keys go there: {names}.", { n: keys.length, names })));
    if (r.memory) {
      goes.appendChild(el("p", "", !r.notes ? _("What ALICE writes down about you goes there too.")
        : r.notes === 1 ? _("The note ALICE keeps about you goes there.") : _("The {n} notes ALICE keeps about you go there.", { n: r.notes })));
    }
    goes.appendChild(el("p", "", r.memory ? _("Keys and notes you add later follow by themselves.") : _("Keys you add later follow by themselves.")));
    const seen = (then) => { closeDialog(); acctRead("offer_seen").then(then); };
    const yes = acctBtn(_("Yes, all of it"), async () => {
      yes.disabled = true;
      const a = await acctAct("give", { all: true });
      if (!a.ok) { yes.disabled = false; return; }
      if (first && keys.length) { sxGetReady(d); return; }
      closeDialog();
      toast(_("It is on its way. This takes about a minute."));
      sxRedraw();
    }, true);
    acctScene(d, { title: _("Should it all work in the cloud too?"), text: _("ALICE in the cloud then works with what you have here, also while this computer is off."),
      body: [goes, r.logins ? el("p", "acct-lead", _("Your AI accounts stay as they are. You can pick them under “Let me choose”.")) : null],
      buttons: [yes, acctBtn(_("Let me choose"), () => seen(() => sxGive(first))), acctBtn(_("Not now"), () => seen(() => {}))],
      note: _("The server can read what goes there. You can take it back in Settings, Cloud and phone.") });
  });
}
/* The user's yes, item by item: what goes up so that the cloud can answer. first: straight after the account was opened;
   then the window stays until the cloud can answer, and a cloud chat opens. */
async function sxGive(first) {
  const r = await acctAct("upload", { preview: true });
  if (!r.ok || !r.preview) return;
  const p = r.preview, logins = p.logins || [], keys = [...(p.keys || []), ...(p.keys_left || [])], m = p.memory || {};
  showDialog((d) => {
    d.classList.add("acct-give");
    d.append(el("h2", "at-display", _("Which one should work in the cloud?")));
    if (!logins.length && !keys.length) {
      d.append(el("p", "", _("This PC has no AI account or key yet. Connect one first, then come back.")));
      const row = el("div", "row"), go = el("button", "btn primary", _("Connect one"));
      go.addEventListener("click", () => { closeDialog(); showSettings("apikeys"); });
      row.append(go);
      d.appendChild(row);
      return;
    }
    d.append(el("p", "", _("ALICE answers with it while your computer is off.")));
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
    for (const x of logins) ticks.push(["login", box(sxLoginName(x), sxLoginWho(x), x.name, r.state === "on" && x.where === "cloud")]);
    for (const k of keys) ticks.push(["key", box(sxKeyName(k), _("API key"), k, (p.keys || []).includes(k))]);
    // sent before, and left there when it isn't ticked: nothing but this deletes it
    const drop = m.on && m.in_cloud ? box(_("Delete the notes that are in the cloud"), _("{n} are there from before. Left alone, the server can go on reading them.", { n: m.in_cloud }), "forget", false) : null;
    const dropLine = drop && list.lastChild;
    if (drop) dropLine.remove();
    const notes = m.on ? box(_("What ALICE remembers about you"), _("{n} notes, {size}", { n: m.files, size: sxMB(m.bytes || 0) }), "memory", r.state === "on" && r.memory !== false) : null;
    if (drop) list.appendChild(dropLine);
    d.append(list, el("p", "at-note", _("The server can read what you tick. What you don't tick stays with you.")
      + (r.all_keys ? " " + _("A key you add on this PC later goes there by itself. Untick every key to end that.") : "")));
    const row = el("div", "row"), no = el("button", "btn", first ? _("Later") : _("Cancel")), yes = el("button", "btn primary", "");
    const look = () => {
      const some = ticks.some(([, i]) => i.checked);
      if (drop) { dropLine.hidden = notes.checked; if (notes.checked) drop.checked = false; }
      yes.textContent = r.state === "ask" ? _("Begin") : some ? _("Save") : _("Take everything back");
      yes.disabled = !some && r.state === "ask";
    };
    list.addEventListener("change", look);
    look();
    no.addEventListener("click", closeDialog);
    yes.addEventListener("click", async () => {
      yes.disabled = true;
      const on = (kind) => ticks.filter(([k, i]) => k === kind && i.checked).map(([, i]) => i.value);
      const a = await acctAct("give", { logins: on("login"), keys: on("key"), memory: !!(notes && notes.checked), forget: !!(drop && drop.checked) });
      if (!a.ok) { look(); return; }
      if (first) { sxGetReady(d); return; }
      closeDialog();
      if (drop && drop.checked) acctForgot(a);
      sxRedraw();
    });
    row.append(no, yes);
    d.appendChild(row);
  });
}
/* Until the cloud has what was chosen: about a minute. Closing the window changes nothing, the page says the same. */
function sxGetReady(d) {
  d.replaceChildren();
  d.classList.remove("acct-give");
  const wait = el("p", "acct-wait", _("This takes about a minute."));
  acctScene(d, { face: true, title: _("Your first cloud chat is getting ready"), text: _("It opens by itself. You can also close this window and go on with something else."), body: [wait],
    buttons: [acctBtn(_("Close"), closeDialog)] });
  sxRedraw();
  const look = async () => {
    if (!wait.isConnected || $("#overlay").hidden) return;
    const c = await api("/api/cloud/state");
    if (!wait.isConnected || $("#overlay").hidden) return;
    if (c && c.model_ready) { closeDialog(); closeSettingsWindow(); newCloudChat(); return; }
    setTimeout(look, 4000);
  };
  setTimeout(look, 4000);
}
function acctForgot(a) {
  toast(a.kept_by ? _("The notes stay in the cloud: {pcs} still sends its own. Turn them off there too.", { pcs: a.kept_by.join(", ") })
    : _("The server deletes the notes within a minute. This PC keeps them."));
}
const SX_AI = { claude: "Claude", codex: "ChatGPT", gemini: "Gemini", antigravity: "Google Antigravity", qwen: "Qwen", kimi: "Kimi", iflow: "iFlow" };
/* What the cloud may use now (alice/sync/logins.py): one switch each. The secrets themselves never come to this page. */
function sxCloudUses(page, up, r) {
  const s = sxSection(page, _("What ALICE in the cloud may use"), _("On: the server can read it and answer with it. Off: it only goes between your own devices, encrypted, and the server can't read it."));
  if (r.lost) s.appendChild(sxNote(_("Your choices for the cloud were damaged, so some are missing. What isn't switched on here doesn't go there. Choose again what may go."), "warn"));
  for (const x of r.logins || []) {
    const cloud = (x.moving_to || x.where) === "cloud";
    s.appendChild(sxLine(sxLoginName(x), sxLoginWho(x) + (x.moving_to ? " · " + _("moving") : x.where === "local" ? " · " + _("on this PC, not synced yet") : ""),
      sxSwitch(cloud, async (v) => { const a = await acctAct("secret_where", { name: x.name, devices_only: !v }); if (!a.ok) return false; }, x.name)));
  }
  for (const k of r.env || []) {
    s.appendChild(sxLine(sxKeyName(k.name), _("API key") + (k.marked && !k.in_cloud ? " · " + _("on its way") : ""),
      sxSwitch(k.marked, async (v) => { const a = await acctAct("secret_env", { name: k.name, on: v }); if (!a.ok) return false; }, k.name)));
  }
  for (const c of r.connections || []) {
    s.appendChild(sxLine(c.label + (c.email ? " · " + c.email : ""), _("Google connection") + (c.marked && !c.in_cloud ? " · " + _("on its way") : ""),
      sxSwitch(c.marked, async (v) => { const a = await acctAct("secret_conn", { name: c.name, on: v }); if (!a.ok) return false; }, c.name)));
  }
  if ((r.connections || []).length) s.appendChild(sxText("p", "sx-hint", _("A Google connection is off until you turn it on here. When on, the server holds its key, and a cloud chat can read it and change things in it. It never sends mail.")));
  s.appendChild(sxLine(_("What ALICE remembers about you"), _("Your memory notes, kept the same here and in the cloud. The server can read them."),
    sxSwitch(up.memory !== false, async (v) => {
      const forget = v ? false : await acctAsk(_("Delete the notes in the cloud too?"), _("From now on nothing new goes up. What is there already stays, and the server can go on reading it, until you delete it."), _("Leave them there"), _("Delete them"));
      if (forget === null) return false;
      const a = await acctAct("give_memory", { on: v, forget });
      if (!a.ok) return false;
      if (forget) acctForgot(a);
    }, _("What ALICE remembers about you"))));
  if (up.all_keys) s.appendChild(sxNote(_("A key you add on this PC later goes there by itself. You can switch it off here.")));
  else s.appendChild(sxLine(_("All of it"), _("Every API key of this PC, also the ones you add later, and your notes."), sxBtn(_("Turn on"), () => sxAsk("again"))));
  s.appendChild(sxNote(_("Your chats on this PC never go up. Plugins, hooks and MCP servers don't either: they run programs.")));
  s.appendChild(sxActions(sxBtn(_("Choose again"), () => sxGive(), "q"), sxBtn(_("Stop sending from this PC"), async () => {
    if (!(await confirmDialog(_("Stop sending this PC's data?"), _("Nothing more goes up from this PC. What is already in the account stays there; to take it back, use Choose again and leave everything unticked. This PC keeps all its data."), _("Stop")))) return;
    if ((await acctAct("upload_stop")).ok) sxRedraw();
  }, "q")));
}

/* The account's devices, and letting a new one in. */
function sxCloudDevices(page, d, r, g, old) {
  const devs = sxSection(page, _("Your devices"));
  if (r.rotate) {  // a removal that was cut off: until it is done nothing can be written to the vaults
    const l = sxLine(_("Removing a device isn't finished"), _("The vaults still have the keys it knew, so nothing new goes in until they change."), sxBtn(_("Finish"), async () => {
      const a = await acctSure("rotate");
      if (!a.ok) return;
      if (a.recovery_code) acctShowCode(_("New recovery code"), _("The old recovery code no longer works. Keep this one."), a.recovery_code);
      sxRedraw();
    }, "p"));
    l.classList.add("is-warn");
    devs.appendChild(l);
  }
  if (old) devs.appendChild(sxLine(_("Add your phone"), _("Sign in on the phone with your name and password. It then waits here for your Approve.")));
  else devs.appendChild(sxLine(_("Add your phone"), _("Open ALICE on the phone, press “Scan the square on my computer”, and point it at the square shown here."), sxBtn(_("Add my phone"), sxInvite, "p")));
  if (!r.ok) devs.appendChild(sxNote(r.error || _("didn't work")));
  for (const x of r.devices || []) {
    const odd = x.state === "unverified";
    devs.appendChild(sxItem((x.name || x.kind) + (x.this ? _(" (this PC)") : ""),
      (x.state === "pending" ? _("waiting to be let in") : odd ? _("not in the signed device list: don't trust it") : x.kind === "phone" ? _("phone") : _("computer")) + " · " + x.fingerprint, [
        x.state === "pending" && sxBtn(_("Approve"), () => sxLetIn(x), "p"),
        !x.this && !odd && sxBtn(_("Remove"), async () => {
          if (!(await confirmDialog(_("Remove {name}?", { name: x.name || x.kind }), _("It loses access at once, and the vaults move to new keys. That also gives you a new recovery code."), _("Remove")))) return;
          const a = await acctSure("revoke", { device: x.id });
          if (!a.ok) return;
          if (a.recovery_code) acctShowCode(_("New recovery code"), _("The old recovery code no longer works. Keep this one."), a.recovery_code);
          sxRedraw();
        }, "d"),
      ], { mono: false, dot: x.state === "pending" || odd ? "warn" : "ok" }));
  }
  if (r.account_fingerprint) devs.appendChild(sxLine(_("Account fingerprint"), r.account_fingerprint + " · " + _("the same on every device of this account")));
  if (g.ok) {
    const sub = !g.enabled ? _("Off. When on, your phone reaches this PC from anywhere, end-to-end encrypted. Every request is logged here.")
      : g.connected ? _("On, connected to the account server") : g.running === false ? _("On, but nothing answers: turn on the phone link under Settings > Phone too") : _("On, not connected yet");
    devs.appendChild(sxLine(_("Use this PC from my other devices"), sub, sxSwitch(g.enabled, async (v) => { await acctAct("gateway_set", { on: v }); sxRedraw(); })));
    if ((g.recent || []).length) devs.appendChild(sxDisclose(_("Recent requests"), (b) => b.appendChild(sxCode(g.recent.join("\n")))));
  }
}
function sxLetIn(x, typed) {
  showDialog((dd) => {
    dd.classList.add("acct-letin");
    const code = sxField(_("Code shown on the new device"), typed ? typed.code : "");
    const fp = sxField(_("Fingerprint shown on the new device"), typed ? typed.fingerprint : "", { mono: true });
    dd.append(el("h2", "", _("Approve {name}?", { name: x.name || x.kind })),
      el("p", "", _("Only approve a device you are holding. Type the code and the fingerprint it shows; ALICE checks the fingerprint against the device's keys.")), code, fp);
    const b = el("div", "row"), no = el("button", "btn", _("Cancel")), yes = el("button", "btn accent", _("Approve"));
    no.addEventListener("click", closeDialog);
    yes.addEventListener("click", async () => {
      const said = { code: code.value, fingerprint: fp.value };
      yes.disabled = true;
      const a = await acctSure("approve", Object.assign({ device: x.id }, said));
      yes.disabled = false;
      if (!a.ok) { if (!dd.contains(yes)) sxLetIn(x, said); return; }  // the browser's window took this one's place
      closeDialog();
      await sxRedraw();
      acctLetIn(_("{name} is in", { name: x.name || x.kind }), _("Look at it once more: it shows the same account fingerprint. If it doesn't, remove it here and don't use this server."), a.account_fingerprint);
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
    const title = el("h2", "at-display", _("Scan this square with your phone")), text = el("p", "", _("On the phone: ALICE, “Scan the square on my computer”. It is good for five minutes."));
    const row = el("div", "row"), no = el("button", "btn", _("Close"));
    no.addEventListener("click", closeDialog);
    row.append(no);
    const pic = sxPicture(r.qr, _("QR code for your phone"));
    d.append(title, pic, text, row);
    const poll = async () => {
      if (!pic.isConnected || $("#overlay").hidden) return;
      if (Date.now() / 1000 > r.ends) { title.textContent = _("This square ran out"); text.textContent = _("Close this and show a new one."); pic.remove(); return; }
      const s = await api("/api/account/action", { action: "invite_state" });
      if (!pic.isConnected || $("#overlay").hidden) return;
      if (!s || !s.found) { setTimeout(poll, 1500); return; }
      if (s.found.known) { closeDialog(); toast(_("{name} is back in", { name: s.found.name || _("this phone") })); sxRedraw(); return; }
      title.textContent = _("Add this phone?");
      text.textContent = _("{name} scanned the square just now. It will see the chats in your account.", { name: s.found.name || _("This phone") });
      pic.remove();
      const yes = el("button", "btn primary", _("Add"));
      yes.addEventListener("click", async () => {
        yes.disabled = true;
        const a = await acctSure("invite_accept");
        if (a.ok) { closeDialog(); toast(_("Your phone was added")); sxRedraw(); } else yes.disabled = false;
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
  if (info.ways) sxCloudSignIn(page, info.ways);
  if (info.web) sxCloudBrowser(page, info.web);
  const rec = sxSection(page, _("Recovery code"));
  rec.appendChild(sxLine(_("Lost it, or someone else saw it?"), _("A new one replaces it at once."), sxBtn(_("New recovery code"), async () => {
    if (!(await confirmDialog(_("Make a new recovery code?"), _("The old code stops working at once."), _("Make a new one")))) return;
    const a = await acctSure("new_recovery");
    if (a.ok) acctNewCode(a.recovery_code);
  })));
}
/* ALICE on any computer, in its browser: closed until the owner opens it here, because it is one more door. */
function sxCloudBrowser(page, web) {
  const at = web.url.replace("https://", "");
  sxSection(page, _("ALICE in a browser")).appendChild(sxLine(_("Sign in at {address}", { address: at }),
    _("Your ALICE on any computer, with nothing to install. Signing in there takes your fingerprint or your password, never your e-mail alone. Turning this off signs every browser out."),
    sxSwitch(web.on, async (on) => {
      const r = await acctSure("web_access", { on });
      if (!r.ok) toast(r.error || _("didn't work"));
      return r.ok;
    }, _("Sign in at {address}", { address: at }))));
}
function sxCloudSignIn(page, w) {
  const s = sxSection(page, _("How you sign in"), ALICE_WEB ? webWaysNote() : _("A new device also needs a yes from one of yours, whichever way you use."));
  const gone = (kind, id, title) => sxBtn(_("Remove"), async () => {
    if (!(await confirmDialog(_("Remove {name}?", { name: title }), _("You can't sign in with it any more. Your devices stay as they are."), _("Remove")))) return;
    if ((await acctSure("remove_way", { kind, id })).ok) sxRedraw();
  }, "d");
  for (const i of w.identities || []) {
    const title = i.kind === "google" ? "Google" : _("Code by e-mail");
    s.appendChild(sxItem(title, i.hint, [gone(i.kind, i.id, title)], { mono: false, dot: "ok" }));
  }
  for (const k of w.passkeys || []) {
    s.appendChild(sxItem(_("Fingerprint, face or screen lock"), _("added {date}", { date: sxDay(k.created) }) + (k.last_used ? " · " + _("last used {date}", { date: sxDay(k.last_used) }) : ""), [gone("passkey", k.id, _("Fingerprint, face or screen lock"))], { mono: false, dot: "ok" }));
  }
  if (w.password) s.appendChild(sxItem(_("Name and password"), w.name, [gone("password", "", _("Name and password"))], { mono: false, dot: "ok" }));
  s.appendChild(sxActions(sxBtn(_("Add another way"), sxAddWay)));
}
async function sxAddWay() {
  if (ALICE_WEB) { const w = await webAddWay(); if (!w.ok) toast(w.error); return; }
  const r = await acctBrowserAdd();
  if (r && r.added) { toast(_("Added")); sxRedraw(); }
}
async function acctBrowserAdd() {
  // "add" itself asks for a fresh proof: with an older sign-in the page opens twice, first to confirm
  const about = await acctAct("about");
  if (about.ok && about.info && about.info.fresh === false && !(await acctBrowser({ mode: "confirm" }))) return null;
  return acctBrowser({ mode: "add" });
}
/* Space, signing out, deleting. */
function sxCloudEnd(page, d, info, old) {
  const s = sxSection(page, _("This account"));
  if (info.usage) s.appendChild(sxLine(_("Space used"), _("{size} of {most}", { size: sxMB(info.usage.bytes), most: sxMB(info.usage.most_bytes) })));
  if (info.limited) s.appendChild(sxLine(_("Commands in the cloud"), _("Off for this account: cloud chats can talk, search the web and read the files you attach, but run no commands. Whoever runs the server can turn it on.")));
  if (d.own_server) s.appendChild(sxLine(_("Server"), d.url));
  s.appendChild(sxLine(d.name, _("fingerprint {fp}", { fp: d.fingerprint }), acctOutBtn()));
  if (old) return;
  s.appendChild(sxLine(_("Delete the account"), _("Everything it keeps on the server goes, with its cloud chats, for good. This PC keeps its own chats and files."), sxBtn(_("Delete"), async () => {
    if (!(await confirmDialog(_("Delete the account for good?"), _("Its cloud chats, its files on the server and the devices' access are deleted at once. This can't be taken back."), _("Delete for good")))) return;
    const r = await acctSure("delete_account");
    if (!r.ok) return;
    toast(_("The account is deleted"));
    if (typeof refreshCloudSessions === "function") refreshCloudSessions(true);
    sxRedraw();
  }, "d")));
}
