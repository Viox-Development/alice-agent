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
  watch: _("Your watch sends its data to ALICE on your own computer, so it needs ALICE there."),
  account: _("This takes a key that a browser never gets. Do it in ALICE on your computer or phone."),
  model: _("A model that runs on your computer can only be used by ALICE there."),
  subscription: _("This subscription can only be used by ALICE on your own computer. Here, add an API key."),
  desktop: _("These appear on your computer's desktop, so they need ALICE there."),
  setting: _("This is a setting of ALICE on your own computer. Open it there."),
  browser: _("ALICE's own browser isn't on this server. She can still read pages and search the web."),
  commands: _("Whoever runs this server hasn't allowed your account to run programs yet, so this is off."),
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

function pcOff(node) {
  node.inert = true;
  node.classList.add("is-pc-only");
  for (const sw of node.querySelectorAll("[role=switch]")) sw.setAttribute("aria-checked", "false");
}

/* A part of a page that needs the computer: on the web its controls are off (inert: no click, no Tab, a reader skips
   them; a switch reads off) and the line stands above them. On a computer it does nothing. Returns the part. */
function pcOnly(part, reason) {
  const line = needsPc(reason);
  if (!line || !part || part.querySelector(":scope > .needs-pc")) return part;
  for (const child of part.children) if (!/^(H[1-6]|HEADER)$/.test(child.tagName)) pcOff(child);
  const head = [...part.children].filter((c) => /^(H[1-6]|HEADER)$/.test(c.tagName)).pop();
  if (head) head.after(line); else part.prepend(line);
  return part;
}

/* Several tabs and devices show different chats of one ALICE at the same time, so what a page asks about a chat names the
   one it shows (AppState.at in alice/app/server.py). On a computer there is one window and one front chat: nothing is
   added there. A tab keeps its chat when it is loaded again. */
const CHAT_CALLS = new RegExp("^/api/(state|history|changes(/revert)?|usage|prs(/.*)?|procs(/.*)?|subagents(/.*)?|agents/.*|skills/.*"
  + "|workflows(/.*)?|files|commands|recap|models/(all|hide)|send|stop|mode|model(/settings)?|ultracode|thinking(/.*)?|clear|new|compact"
  + "|rewind|cwd|github/open|git/.*|work/action|feed/tick|channel|main|project/(create|check_guess))$");
let chatShown = (() => { try { return (ALICE_WEB && sessionStorage.getItem("alice.chat")) || ""; } catch { return ""; } })();
function showsChat(sid) {
  if (!ALICE_WEB || sid === chatShown) return;
  chatShown = sid || "";
  try { sessionStorage.setItem("alice.chat", chatShown); } catch { /* it lasts until the page is loaded again */ }
}
function forChat(path, body, sid = chatShown) {
  const [name, query] = path.split("?");
  if (!ALICE_WEB || !sid || !CHAT_CALLS.test(name) || (body && "sid" in body) || new URLSearchParams(query).has("sid")) return [path, body];
  return body === undefined ? [`${path}${query ? "&" : "?"}sid=${encodeURIComponent(sid)}`, body] : [path, { sid, ...body }];
}

// On the web the account's devices are a page of their own (/account/devices, web-address.js)
const WEB_AT = { devices: false };

// The server doesn't know the browser's time zone: dates and schedules follow it (AppState.here).
if (ALICE_WEB) window.addEventListener("load", () => {
  if (typeof api === "function") api("/api/here", { time_zone: Intl.DateTimeFormat().resolvedOptions().timeZone });
});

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
