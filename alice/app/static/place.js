"use strict";
/* What a page says and does when ALICE runs for this person on the account server (place "web", mode.js: ALICE_WEB)
   instead of on a computer of theirs. Both pages load it, after i18n.js and mode.js.

   Nothing is taken away on the web. What only a computer can do stays where it is, off, with one line under it: why, and
   the way to get ALICE there. The words are here, once; a page only names the reason. */

const NEEDS_PC = {
  screen: _("Seeing and using a screen, mouse and keyboard needs ALICE on your own computer."),
  hey: _("“Hey Alice” listens through your computer's microphone, so it needs ALICE there."),
  speaker: _("ALICE says this through your computer's speakers, so it needs ALICE there."),
  hotkey: _("These keys work in every program of your computer, so they need ALICE there."),
  folder: _("Folders on your own computer open with ALICE there. Here you can add files to the chat."),
  game: _("This works beside a game or simulator on your computer, so it needs ALICE there."),
  metrics: _("This reads your computer's temperature, disk and memory, so it needs ALICE there."),
  model: _("A model that runs on your computer can only be used by ALICE there."),
  subscription: _("This subscription can only be used by ALICE on your own computer. Here, add an API key."),
  desktop: _("These appear on your computer's desktop, so they need ALICE there."),
  setting: _("This is a setting of ALICE on your own computer. Open it there."),
  wifi: _("This links a phone to a computer on the same Wi-Fi. Without one, sign in to this account on the phone."),
};
const PC_DOWNLOAD = "https://github.com/Viox-Development/alice-agent/releases/latest";

// The one line: the reason and the way to install. null on a computer, so `line.append(...)` callers check it first.
function needsPc(reason) {
  if (!ALICE_WEB) return null;
  const p = document.createElement("p");
  p.className = "needs-pc";
  p.dataset.needsPc = reason;
  const a = document.createElement("a");
  a.href = PC_DOWNLOAD;
  a.target = "_blank";
  a.rel = "noopener noreferrer";
  a.textContent = _("Get ALICE for your computer");
  p.append(NEEDS_PC[reason] || NEEDS_PC.screen, " ", a);
  return p;
}

/* A part of a page that needs the computer: on the web its controls are off (inert: no click, no Tab, a reader skips
   them) and the line stands above them. On a computer it does nothing. Returns the part. */
function pcOnly(part, reason) {
  const line = needsPc(reason);
  if (!line || !part || part.querySelector(":scope > .needs-pc")) return part;
  for (const child of part.children) if (!/^(H[1-6]|HEADER)$/.test(child.tagName)) { child.inert = true; child.classList.add("is-pc-only"); }
  const head = [...part.children].filter((c) => /^(H[1-6]|HEADER)$/.test(c.tagName)).pop();
  if (head) head.after(line); else part.prepend(line);
  return part;
}

/* A web address the person pressed: on the computer ALICE hands it to the default browser (the app's own window isn't
   one); in a browser it opens in a new tab. Called from the click itself, or the browser blocks the tab. */
function openAddress(url) {
  if (!ALICE_WEB) return api("/api/open", { url });
  if (!/^(https?|mailto):/i.test(url)) return Promise.resolve({ ok: false, error: _("didn't work") });
  window.open(url, "_blank", "noopener,noreferrer");
  return Promise.resolve({ ok: true });
}

/* The same for what the ALICE app on an Android phone does and a page can't: why, what the browser does in its place, and
   the app. There is none for an iPhone, so there the line has no link. */
const NEEDS_APP = {
  update: _("This page is always the newest version. Only the Android app updates itself."),
  ring: _("With this page closed, only the Android app can ring your phone when ALICE calls."),
  keys: _("The keys of your account are only on your own devices, never in a browser. This is done in ALICE on your computer or in the Android app."),
};
const APP_DOWNLOAD = PC_DOWNLOAD + "/download/ALICE.apk";
function needsApp(reason) {
  if (!ALICE_WEB) return null;
  const p = document.createElement("p");
  p.className = "needs-pc";
  p.dataset.needsApp = reason;
  p.append(NEEDS_APP[reason] || "");
  if (!/iPhone|iPad|iPod/.test(navigator.userAgent)) {
    const a = document.createElement("a");
    a.href = APP_DOWNLOAD;
    a.target = "_blank";
    a.rel = "noopener noreferrer";
    a.textContent = _("Get the Android app");
    p.append(" ", a);
  }
  return p;
}
