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
  const LIT = { stop: 0, ways: .25, password: .35, new: .35, newpass: .45, totp: .6, code: .6, create: .8, done: 1 };
  let info = {};          // what /v1/link/open said
  let address = "";       // the address the last code went to
  let wait = 0;           // when a new code may be asked for
  let account = {};       // name and password while the authenticator is being set up

  class Refused extends Error {
    constructor(answer, status) { super(answer.error || ""); this.code = answer.code || ""; this.status = status; }
  }

  async function post(action, data) {
    let response;
    try {
      response = await fetch("/v1/link/" + action, { method: "POST", headers: { "Content-Type": "application/json" },
        credentials: "same-origin", body: JSON.stringify({ link, lang: root.lang, ...data }) });
    } catch (e) {
      throw new Refused({ error: "The server can't be reached. Check your connection and try again." }, 0);
    }
    const answer = await response.json().catch(() => ({}));
    if (!response.ok) throw new Refused(answer, response.status);
    return answer;
  }

  function say(text) { $("say").textContent = text ? _(text) : ""; $("say").hidden = !text; }

  function words(view) {
    const where = info.mode === "add" || info.mode === "confirm";
    const t = {
      ways: info.mode === "confirm" ? [_("Is it you?"), _("Sign in once more, so that nobody else can do this with your computer.")]
        : info.mode === "add" ? [_("Another way to sign in"), _("Choose what you want to add to your account.")]
          : [_("Continue to ALICE"), _("Sign in, or make an account. It is the same step.")],
      code: [_("Look at your mail"), _("If {address} can get mail, a code is there now. It works for 10 minutes.", { address: info.hint || "" })],
      create: [_("You are new here"), _("There is no ALICE account for {who} yet.", { who: info.hint || _("this") })],
      password: [_("Name and password"), ""],
      new: [_("Make an account"), where ? "" : _("Choose how you want to sign in from now on.")],
      newpass: [_("Choose a name and a password"), ""],
      totp: [_("Add the second step"), _("Scan this with an authenticator app, for example Google Authenticator.")],
      done: [_("Done"), _("This page can be closed. ALICE goes on from here.")],
    }[view];
    if (t) { $("title").textContent = t[0]; $("lead").textContent = t[1]; }
  }

  function show(view, error) {
    for (const s of document.querySelectorAll("section")) s.hidden = s.id !== "v-" + view;
    $("lamp").style.setProperty("--lit", LIT[view]);
    $("device").hidden = !(view === "ways" || view === "create");
    words(view);
    say(error || "");
    const first = $("v-" + view).querySelector("input");
    if (first && !("ontouchstart" in window)) first.focus();
  }

  function stop(title, lead) {
    show("stop");
    $("title").textContent = title;
    $("lead").textContent = lead;
  }

  /* Where the server says to go on. */
  function next(answer) {
    if (answer.hint !== undefined) info.hint = answer.hint;
    if (answer.next === "done") return done(answer);
    if (answer.next === "code") { wait = Date.now() + 30000; show("code"); return tick(); }
    show(answer.next || "ways");
  }

  function done(answer) {
    show("done");
    $("finish").textContent = answer.code;
    $("back").hidden = !answer.back;
    $("finish-note").textContent = answer.back ? _("If ALICE doesn't go on by itself, type this code there:") : _("Type this code in ALICE:");
    if (answer.back) {
      $("back").href = answer.back;
      setTimeout(() => { location.href = answer.back; }, 700);
    }
  }

  function failed(e) {
    if (!(e instanceof Refused)) return say("Something went wrong on this page. Load it again.");
    if (e.code === "gone") return stop(_("This page ran out"), _("Go back to ALICE and start again."));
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
    $("again").textContent = left > 0 ? _("New code in {n} s", { n: left }) : _("Send a new code");
    if (left > 0) { clearTimeout(tick.timer); tick.timer = setTimeout(tick, 1000); }
  }

  /* WebAuthn: the browser asks for the fingerprint, face or screen lock. */
  async function ceremony(path, create) {
    const pk = window.PublicKeyCredential;
    if (!pk || !pk.parseCreationOptionsFromJSON) throw new Refused({ error: "This browser can't use passkeys. Choose another way." }, 0);
    const { publicKey } = await post(path, create ? { name: "" } : {});
    let credential;
    try {
      credential = create
        ? await navigator.credentials.create({ publicKey: pk.parseCreationOptionsFromJSON(publicKey) })
        : await navigator.credentials.get({ publicKey: pk.parseRequestOptionsFromJSON(publicKey) });
    } catch (e) {
      throw new Refused({ error: create ? "No passkey was made. Try again, or choose another way."
        : "No passkey was used. Try again, or choose another way." }, 0);
    }
    next(await post(path + "/finish", { challenge: publicKey.challenge, credential: credential.toJSON() }));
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
    on("mail", "submit", async () => { address = $("address").value; next(await post("email", { email: address })); });
    on("again", "click", async () => {
      if (!address) return show("ways");
      next(await post("email", { email: address }));
    });
    on("code", "submit", async () => {
      try { next(await post("email/code", { code: $("digits").value })); } finally { $("digits").value = ""; }
    });
    on("create", "click", async () => next(await post("create", {})));
    on("passkey", "click", () => ceremony("passkey", false));
    on("new-passkey", "click", () => ceremony("passkey/new", true));
    on("login", "submit", async () => {
      try {
        next(await post("password", { name: $("user").value, password: $("secret").value, totp_code: $("otp").value }));
      } finally { $("otp").value = ""; }
    });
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
    $("password").addEventListener("click", () => show(info.mode === "add" ? "newpass" : "password"));
    $("to-new").addEventListener("click", () => show("new"));
    $("new-password").addEventListener("click", () => show("newpass"));
    for (const b of document.querySelectorAll("[data-to]")) {
      // adding a way skips the "make an account" choice, so there is nothing to go back to there
      b.addEventListener("click", () => show(b.dataset.to === "new" && info.mode === "add" ? "ways" : b.dataset.to));
    }
  }

  async function start() {
    wire();
    if (!link) return stop("ALICE Lumière", _("Open ALICE on your computer or phone and choose “Continue with your account”. It brings you here."));
    try { info = await post("open", {}); } catch (e) { return failed(e); }
    const add = info.mode === "add", open = info.signup === "open" && info.mode === "signin";
    $("google").hidden = !info.google;
    $("mail").hidden = !info.email;
    $("or").hidden = !(info.google || info.email);
    $("passkey").hidden = !info.passkey || !window.PublicKeyCredential;
    $("new-passkey").hidden = $("passkey").hidden;
    $("to-new").hidden = !open;
    $("to-new").textContent = info.email || info.google ? _("Make an account without e-mail") : _("Make an account");
    $("new-note").hidden = false;
    $("notice").hidden = !info.notice;
    if (add) $("passkey").addEventListener("click", (e) => { e.stopImmediatePropagation(); run($("passkey"), () => ceremony("passkey/new", true)); }, true);
    const name = document.createElement("b");
    name.textContent = info.device;
    const [before, after] = _("For {device}. Go on only if you just started this there.").split("{device}");
    $("device").replaceChildren(before, name, after || "");
    if (info.next) { if (info.next === "code") address = ""; next(info); } else show("ways");
    if (info.error) say(info.error);
  }

  document.addEventListener("DOMContentLoaded", start);
})();
