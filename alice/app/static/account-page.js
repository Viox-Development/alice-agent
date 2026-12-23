"use strict";
/* The sign-in page the account server sends (account.html, alice/account/link.py). ALICE opens it as
   /account#<link>; here the user proves who they are, and the page goes back to ALICE with a one-time code. It never
   sees a device key, a vault key or a recovery code: those are made and kept by the app. */
(function () {
  const root = document.documentElement;
  const dark = window.matchMedia("(prefers-color-scheme: dark)");
  const mode = () => root.setAttribute("data-mode", dark.matches ? "dark" : "light");
  mode();
  dark.addEventListener("change", mode);

  const $ = (id) => document.getElementById(id);
  const link = location.hash.slice(1);
  const LIT = { stop: 0, start: .2, full: .2, ways: .25, other: .3, password: .35, invite: .4, otp: .5, second: .5, backup: .6, codes: .9, new: .4, newpass: .5, totp: .6, code: .6, create: .8, done: 1 };
  const AWAY = 4500;      // how long ALICE has to come to the front before the page shows the code to type there
  let info = {};          // what /v1/link/open said
  let first = "ways";     // the view the page begins with
  let joining = false;    // "Create an account" was pressed: the same ways, said for someone who has none yet
  let wait = 0;           // when a new code may be asked for
  let account = {};       // name and password until the authenticator's code is there too
  let filling = null;     // the browser's offer of a passkey in the address field
  let ways = null;        // in a browser: what the account's second step can be, once the first is done
  let renewing = false;   // ... a backup code was used, and a new passkey is offered

  class Refused extends Error {
    constructor(answer, status) { super(answer.error || ""); this.code = answer.code || ""; this.status = status; }
  }

  async function post(action, data) {
    let response;
    try {
      response = await fetch("/account/v1/link/" + action, { method: "POST", headers: { "Content-Type": "application/json" },
        credentials: "same-origin", body: JSON.stringify({ link, lang: root.lang, ...data }) });
    } catch (e) {
      throw new Refused({ error: "The server can't be reached. Check your connection and try again." }, 0);
    }
    const answer = await response.json().catch(() => ({}));
    if (!response.ok) throw new Refused(answer, response.status);
    return answer;
  }

  function say(text) { $("say").textContent = text ? _(text) : ""; $("say").hidden = !text; }

  /* Text with one part in bold: the address or the like that the reader has to check. */
  function bold(node, text, value) {
    const b = document.createElement("b"), [before, after] = text.split("{it}");
    b.textContent = value;
    node.replaceChildren(before, b, after || "");
  }

  function words(view) {
    const signin = info.mode === "signin";
    const t = {
      ways: info.mode === "confirm" ? [_("Is it you?"), _("Sign in once more, so that nobody else who has your device can do this.")]
        : info.mode === "add" ? [_("Another way to sign in"), _("Choose what you want to add to your account.")]
          : joining ? [_("Create an account"), !info.email ? "" : info.google ? _("With Google, or with a code we send to your e-mail.")
            : _("We send a code to your e-mail address.")]
            : [_("Sign in to ALICE Lumière"), ""],
      start: ["ALICE Lumière", _("The cloud and your phone need an ALICE account. Create one, or sign in if you have one.")],
      full: [_("No room for new accounts"), _("This server is full right now. If you have an account, you can still sign in.")],
      other: signin ? [_("Sign in another way"), _("These only open an account you already have.")] : [_("Another way to sign in"), ""],
      code: [_("Enter the code from your e-mail"), _("We sent a 6-digit code to {it}."), info.address],
      create: [_("Open your new account?"), _("There is no ALICE account for {it} yet."), info.address],
      password: [info.google || info.email ? _("Name and password") : _("Sign in to ALICE Lumière"), ""],
      otp: [_("Enter the code from your authenticator"), _("The 6 digits that the authenticator app on your phone shows now.")],
      second: !info.web ? [_("One more step"), _("This is the first computer or phone of your account. Show that it's you with one of these, and it is let in.")] : [_("One more step"), _("In a browser your e-mail alone isn't enough: show that it's you with one of these.")],
      backup: [_("Enter a backup code"), _("One of the ten codes you saved when you made your account. Each works once.")],
      codes: [_("Save your backup codes"), _("If you lose the device you sign in with, one of these lets you in, together with your e-mail. Each works once. Nobody can show them to you again.")],
      invite: [_("Create an account"), _("On this server an account opens with an invitation code. You get one from the server's owner.")],
      new: renewing ? [_("Add your fingerprint again?"), _("Then you won't need a backup code next time. You also get ten new codes.")]
        : info.web ? [_("Add your fingerprint too"), _("So that nobody who gets into your mailbox gets into your account. Your face, Windows Hello or your phone's lock works as well.")]
          : [_("Open your new account"), _("Choose how you want to sign in from now on.")],
      newpass: [_("Choose a name and a password"), ""],
      totp: [_("Add the second step"), _("Scan this with an authenticator app, for example Google Authenticator.")],
      done: [signin ? _("You're signed in") : _("Done"), _("You can go back to ALICE and close this tab.")],
    }[view];
    if (!t) return;
    $("title").textContent = t[0];
    if (t.length > 2) bold($("lead"), t[1], t[2] || ""); else $("lead").textContent = t[1];
  }

  function show(view, error) {
    if (view === "ways") { view = first; ways = null; }
    if (view === "start" || view === "password") joining = false;
    sides();
    for (const s of document.querySelectorAll("section")) s.hidden = s.id !== "v-" + view;
    $("lamp").style.setProperty("--lit", LIT[view]);
    $("foot").hidden = !info.notice || view !== first;
    words(view);
    say(error || "");
    const field = $("v-" + view).querySelector("input");
    if (field && !("ontouchstart" in window)) field.focus();
  }

  /* "Create an account": with whatever this server has. Without mail and Google an invitation is the only way in. */
  function join() {
    joining = true;
    if (info.signup === "full") return show("full");
    show(info.signup === "open" ? "ways" : "invite");
  }

  /* What differs between signing in and creating an account on the page that serves both. */
  function sides() {
    const signin = info.mode === "signin";
    for (const n of document.querySelectorAll("[data-swap]")) n.hidden = !signin || joining;
    $("to-other").hidden = joining;
    $("have").hidden = $("to-invite").hidden = $("ways-note").hidden = !joining;
    $("later").hidden = !renewing;
    $("new-password").hidden = renewing;
    if (ways) for (const n of document.querySelectorAll("[data-swap]")) n.hidden = true;  // the account is known by now
    $("login-back").dataset.to = ways ? "second" : info.google || info.email ? "other" : "ways";
  }

  function stop(title, lead) {
    show("stop");
    $("title").textContent = title;
    $("lead").textContent = lead;
  }

  /* Where the server says to go on. */
  function next(answer) {
    if (answer.address !== undefined) info.address = answer.address;
    if (answer.next === "done") return done(answer);
    if (answer.next === "picked") return show("done");
    if (answer.next === "failed") return refused(answer.error);
    if (answer.next === "code") {
      wait = Date.now() + 30000;
      show("code");
      $("code-note").textContent = answer.note ? _(answer.note) : _("If it isn't there, look in your spam folder.");
      return tick();
    }
    if (answer.next === "second") {
      ways = answer.ways;
      $("second-passkey").hidden = !ways.passkey || !window.PublicKeyCredential;
      $("second-password").hidden = !ways.password;
      $("second-backup").hidden = !ways.backup;
      $("second-none").hidden = !!info.web;  // a computer or phone can wait, and ask to start over; a browser can't
    }
    renewing = answer.next === "renew";
    if (answer.next === "codes") spare(answer.codes);
    show(renewing ? "new" : answer.next || "ways");
  }

  /* The backup codes: shown once, and as a file for whoever has no printer or notebook at hand. */
  function spare(codes) {
    $("codes").replaceChildren(...codes.map((c) => { const li = document.createElement("li"); li.textContent = c; return li; }));
    $("codes-save").onclick = () => {
      const a = document.createElement("a");
      a.href = URL.createObjectURL(new Blob([_("Backup codes for ALICE Lumière") + "\n\n" + codes.join("\n") + "\n"], { type: "text/plain" }));
      a.download = "alice-codes.txt";
      a.click();
      URL.revokeObjectURL(a.href);
    };
  }

  /* Back to ALICE. The code is shown only when ALICE hasn't come for the sign-in after a few seconds: the way back is
     to this machine alone, but a code can be talked out of someone. */
  function done(answer) {
    show("done");
    $("finish").textContent = answer.code;
    $("finish").hidden = $("finish-note").hidden = !answer.code;  // back to ALICE on the web there is only the way back
    $("back").hidden = !answer.back;
    $("finish-note").textContent = answer.back ? _("If that doesn't help, type this code in ALICE:") : _("Type this code in ALICE:");
    if (answer.back) $("back").href = answer.back;
    if (!answer.back || answer.again) return stuck(), void arrived(false);  // again: loaded once more, so the way back didn't work
    setTimeout(() => { location.href = answer.back; }, 400);
    setTimeout(() => arrived(true), AWAY);
  }

  function stuck() {
    $("fallback").hidden = false;
    $("title").textContent = $("back").hidden ? _("One more step") : _("ALICE didn't open?");
    $("lead").textContent = "";
  }

  async function arrived(late) {
    let picked = false, failed = "";
    try { ({ picked, failed } = await post("picked", {})); } catch (e) { if (e.code === "gone") return; }
    if (picked) { $("fallback").hidden = true; return show("done"); }
    if (failed) return refused(failed);
    if (late === true) stuck();
    setTimeout(() => arrived(false), 2000);
  }

  /* ALICE came for the sign-in, and the server couldn't finish it: there is nothing left to do here. */
  function refused(why) { stop(_("That didn't work"), _(why) + " " + _("Go back to ALICE and start again.")); }

  function failed(e) {
    if (!(e instanceof Refused)) return say("Something went wrong on this page. Load it again.");
    if (e.code === "gone") return stop(_("This page ran out"), _("Go back to ALICE and start again."));
    if (e.code === "tries") return stop(_("Too many wrong codes"), _("Go back to ALICE and start again."));
    if (e.code === "elsewhere") return stop(_("This page is open in another browser"), _("Go on there, or go back to ALICE and start again."));
    if (e.code === "full" || e.code === "closed") return stop(e.code === "full" ? _("There is no room right now") : _("No new accounts"), _(e.message));
    return say(e.message || "That didn't work. Try again.");
  }

  /* One action at a time: its button waits, and whatever is refused is said above the form. */
  async function run(node, act) {
    const buttons = [...document.querySelectorAll("main button")].filter((b) => !b.disabled);
    buttons.forEach((b) => { b.disabled = true; });
    node.setAttribute("aria-busy", "true");
    say("");
    try { await act(); } catch (e) { failed(e); } finally {
      node.removeAttribute("aria-busy");
      buttons.forEach((b) => { b.disabled = false; });
      tick();
    }
  }

  function tick() {
    const left = Math.ceil((wait - Date.now()) / 1000);
    $("again").disabled = left > 0;
    $("again").textContent = left > 0 ? _("Send again in {n} s", { n: left }) : _("Send it again");
    if (left > 0) { clearTimeout(tick.timer); tick.timer = setTimeout(tick, 1000); }
  }

  /* WebAuthn: the browser asks for the fingerprint, face or screen lock. */
  async function ceremony(path, create) {
    const pk = window.PublicKeyCredential;
    if (!pk || !pk.parseCreationOptionsFromJSON) throw new Refused({ error: "This browser can't use your fingerprint or face here. Choose another way." }, 0);
    if (filling) { filling.abort(); filling = null; }
    const { publicKey } = await post(path, {});
    let credential;
    try {
      credential = create
        ? await navigator.credentials.create({ publicKey: pk.parseCreationOptionsFromJSON(publicKey) })
        : await navigator.credentials.get({ publicKey: pk.parseRequestOptionsFromJSON(publicKey) });
    } catch (e) {
      throw new Refused({ error: create ? "That wasn't confirmed, so nothing was added. Try again, or choose another way."
        : "That wasn't confirmed. Try again, or choose another way." }, 0);
    }
    next(await post(path + "/finish", { challenge: publicKey.challenge, credential: credential.toJSON() }));
  }

  /* Someone who has a passkey is offered it by the browser when they touch the address field. Everyone else sees
     nothing of it, so whatever goes wrong before a passkey is chosen stays silent. */
  async function offerPasskey() {
    const pk = window.PublicKeyCredential;
    let publicKey, credential;
    try {
      if (!pk || !pk.parseRequestOptionsFromJSON || !pk.isConditionalMediationAvailable
        || !(await pk.isConditionalMediationAvailable())) return;
      ({ publicKey } = await post("passkey", {}));
      filling = new AbortController();
      credential = await navigator.credentials.get({ mediation: "conditional", signal: filling.signal,
        publicKey: pk.parseRequestOptionsFromJSON(publicKey) });
    } catch (e) { return; }
    filling = null;
    if (credential) await run($("mail"), async () => next(await post("passkey/finish", { challenge: publicKey.challenge, credential: credential.toJSON() })));
  }

  function draw(modules) {
    const n = modules.length, ns = "http://www.w3.org/2000/svg";
    const svg = document.createElementNS(ns, "svg"), path = document.createElementNS(ns, "path");
    svg.setAttribute("viewBox", `0 0 ${n} ${n}`);
    svg.setAttribute("shape-rendering", "crispEdges");
    svg.setAttribute("role", "img");
    svg.setAttribute("aria-label", _("QR code for the authenticator app"));
    path.setAttribute("d", modules.map((row, y) => [...row].map((on, x) => (on === "1" ? `M${x} ${y}h1v1h-1z` : "")).join("")).join(""));
    svg.append(path);
    $("qr").replaceChildren(svg);
  }

  function on(id, event, act) {
    $(id).addEventListener(event, (e) => { e.preventDefault(); run($(id), act); });
  }

  function wire() {
    on("google", "click", async () => { location.href = (await post("google", {})).url; });
    on("mail", "submit", async () => next(await post("email", { email: $("address").value })));
    on("again", "click", async () => next(await post("email/again", {})));
    on("code", "submit", async () => {
      try { next(await post("email/code", { code: $("digits").value })); } finally { $("digits").value = ""; }
    });
    on("create", "click", async () => next(await post("create", {})));
    on("passkey", "click", () => (info.mode === "add" ? ceremony("passkey/new", true) : ceremony("passkey", false)));
    on("new-passkey", "click", () => ceremony("passkey/new", true));
    on("login", "submit", async () => {
      account = { name: $("user").value, password: $("secret").value };
      show("otp");
    });
    on("second", "submit", async () => {
      try { next(await post("password", { ...account, totp_code: $("otp").value })); } catch (e) {
        if (!(e instanceof Refused) || e.status !== 401) throw e;
        show("password");  // which of the three was wrong isn't said, so all of them are asked for again
        throw e;
      } finally { $("otp").value = ""; }
    });
    on("invite", "submit", async () => next(await post("invite", { code: $("ticket").value })));
    on("signup", "submit", async () => {
      account = { name: $("nuser").value, password: $("nsecret").value };
      const totp = await post("totp", { name: account.name });
      draw(totp.modules);
      $("typed").textContent = totp.text;
      show("totp");
    });
    on("prove", "submit", async () => {
      try { next(await post("password/new", { ...account, totp_code: $("notp").value })); } finally { $("notp").value = ""; }
    });
    on("login-passkey", "click", () => ceremony("passkey", false));
    on("second-passkey", "click", () => ceremony("passkey", false));
    on("spare", "submit", async () => {
      try { next(await post("backup", { code: $("spare-code").value })); } finally { $("spare-code").value = ""; }
    });
    for (const id of ["later", "second-none"]) on(id, "click", async () => next(await post("later", {})));
    on("kept", "click", async () => next(await post("codes", {})));
    for (const b of document.querySelectorAll("[data-join]")) b.addEventListener("click", join);
    $("have").addEventListener("click", () => { joining = false; show("ways"); });
    $("password").addEventListener("click", () => show(info.mode === "add" ? "newpass" : "password"));
    $("new-password").addEventListener("click", () => show("newpass"));
    for (const b of document.querySelectorAll("[data-to]")) {
      // adding a way skips the invited person's choice, so there is nothing to go back to there
      b.addEventListener("click", () => show(b.dataset.to === "new" && info.mode === "add" ? "other" : b.dataset.to));
    }
    // the browser's own "back", from a page of ALICE's that didn't load
    window.addEventListener("pageshow", (e) => { if (e.persisted && !$("v-done").hidden) arrived(true); });
  }

  async function start() {
    wire();
    if (!link) return stop("ALICE Lumière", _("Open ALICE on your computer or phone and choose “Continue with your account”. It brings you here."));
    try { info = await post("open", {}); } catch (e) { return failed(e); }
    const signin = info.mode === "signin", address = info.google || info.email;
    first = address ? "ways" : info.mode === "add" ? "other" : signin ? "start" : "password";
    $("google").hidden = !info.google;
    if (info.logo) { $("logo").src = info.logo; $("logo").hidden = false; }
    $("mail").hidden = !info.email;
    $("or").hidden = !(info.google && info.email);
    $("passkey").hidden = !info.passkey || !window.PublicKeyCredential;
    $("new-passkey").hidden = $("passkey").hidden;
    if (info.mode === "add") $("to-other").textContent = _("Add your fingerprint or a password");
    $("login-passkey").hidden = !!address || $("passkey").hidden;
    $("login-back").hidden = first === "password";
    $("other-back").hidden = first === "other";
    $("notice").hidden = !info.notice;
    if (info.next) next(info); else show("ways");
    if (info.error && info.next !== "failed") say(info.error);
    if (!info.next && first === "ways" && info.mode !== "add" && info.email && info.passkey) offerPasskey();
  }

  document.addEventListener("DOMContentLoaded", start);
})();
