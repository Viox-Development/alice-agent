"use strict";
/* The person's own files on ALICE's pages (place "web"), where a button on a computer opens an editor or a folder: the
   feeds, the test set, a service, the plugins, a report. alice/app/own_files.py says which files that may be. The window
   is each page's own (showDialog: a dialog on the computer's page, a sheet on the phone's). */

const ownUrl = (path, more) => aliceAt("/api/own/get?path=") + encodeURIComponent(path) + (more || "");

function ownDownload(path) {
  const a = document.createElement("a");
  a.href = ownUrl(path);
  a.download = "";
  document.body.appendChild(a);
  a.click();
  a.remove();
}

/* After a button that opens a file on a computer: r is its answer. Says whether it took care of it, so on a computer the
   button goes on as always. */
function ownOpened(r) {
  if (!ALICE_WEB || !r || !r.ok || !r.path) return false;
  ownOpen(r.path);
  return true;
}
/* A page ALICE wrote (the weekly report), in a tab of its own. The tab opens in the press itself, before the page is there:
   one that opens later is blocked. */
async function ownPage(ask) {
  const tab = window.open("", "_blank");
  if (tab) tab.opener = null;
  const r = await ask();
  if (!r || !r.ok || !r.path) { if (tab) tab.close(); return toast((r && r.error) || _("could not open")); }
  if (tab) tab.location.replace(ownUrl(r.path, "&inline=1")); else ownDownload(r.path);
}

async function ownOpen(path, back) {
  const r = await api("/api/own/file?path=" + encodeURIComponent(path));
  if (!r || !r.ok) return toast((r && r.error) || _("could not open"));
  let area = null;
  const changed = () => !!area && area.value !== r.text;
  showDialog((d) => {
    d.classList.add("own-file");
    d.append(sxText("h2", "sx-sec-t", r.name), sxText("p", "sx-sec-n is-mono", r.path));
    const acts = [];
    if (r.kind === "folder") {
      const list = el("div");
      for (const it of r.items) {
        list.appendChild(sxItem(it.name, it.folder ? _("folder") : ownSize(it.size), [
          sxBtn(_("Open"), () => ownOpen(it.path, path), "q"), sxBtn(_("Download"), () => ownDownload(it.path), "q")], { mono: true }));
      }
      d.appendChild(r.items.length ? list : sxEmpty(_("This folder is empty.")));
      acts.push(sxBtn(_("Download all as a .zip"), () => ownDownload(path), "q"));
    } else if (r.kind === "text") {
      area = sxField("", r.text, { area: true, mono: true, label: r.name });
      area.rows = 18;
      d.classList.add("is-kept");  // closed by its buttons, so a click beside it loses nothing
      d.appendChild(area);
      acts.push(sxBtn(_("Download"), () => ownDownload(path), "q"));
      acts.push(sxBtn(_("Save"), async () => {
        const x = await api("/api/own/save", { path: r.path, text: area.value, sha256: r.sha256 });
        if (!x || !x.ok) return toast((x && x.error) || _("could not save"));
        r.text = area.value;
        r.sha256 = x.sha256;
        toast(_("saved"));
        sxRedraw();
      }, "p"));
    } else {
      d.appendChild(sxNote(_("This file isn't text, so it can't be shown here. Download it instead.")));
      acts.push(sxBtn(_("Download"), () => ownDownload(path), "p"));
    }
    const leave = async (then) => {
      if (changed()) {
        if (!leave.sure) { leave.sure = true; return toast(_("Not saved yet. Press again to leave without saving.")); }
      }
      closeDialog();
      if (then) then();
    };
    if (back) acts.unshift(sxBtn(_("Back"), () => leave(() => ownOpen(back)), "q"));
    acts.unshift(sxBtn(_("Close"), () => leave(), "q"));
    d.appendChild(sxActions(...acts));
  });
}
function ownSize(n) { return n < 1024 ? n + " B" : n < 1048576 ? Math.round(n / 1024) + " KB" : (n / 1048576).toFixed(1) + " MB"; }

/* ------------------------------------------------------------------ signing in to a service */
const connectBack = () => location.origin + aliceAt("/connect/return");

/* Connect (Google, Spotify, ...) in a browser: the service's page opens in a tab, and comes back to the account server
   (alice/account/connect_return.py). Called from the press itself: a tab that opens later is blocked. As an app on a
   Home Screen there are no tabs, and one that opened wouldn't know who is signed in: the service opens in place. */
function connectService(what, again) { return openTrip(() => api("/api/connect/auth", what), again); }
/* ask: the request whose answer has the page to open. again: what to draw when the person is back. */
async function openTrip(ask, again) {
  const alone = navigator.standalone || matchMedia("(display-mode: standalone)").matches;
  const tab = alone ? null : window.open("", "_blank");
  if (tab) tab.opener = null;
  const r = await ask();
  if (!r || !r.ok || !/^https?:\/\//.test(r.url || "")) {
    if (tab) tab.close();
    return { ok: false, error: (r && r.error) || _("didn't work") };
  }
  if (tab) tab.location.replace(r.url); else location.assign(r.url);
  window.addEventListener("focus", () => (again || sxRedraw)(), { once: true });  // back from there: is it connected now?
  return { ok: true, note: _("Allow it on the page that opened, then come back here.") };
}
/* A model key without copying one: OpenRouter asks its person, and ALICE gets a key of theirs (alice/connect/openrouter.py).
   On a computer ALICE opens the default browser and waits there herself. */
async function openrouterSignIn(again) {
  const r = ALICE_WEB ? await connectService({ name: "openrouter" }, again) : await api("/api/connect/auth", { name: "openrouter" });
  if (!ALICE_WEB && r && r.ok) window.addEventListener("focus", () => (again || sxRedraw)(), { once: true });
  toast((r && (r.note || r.error)) || _("didn't work"));
}
/* Stops the person's ALICE on the server and starts her again (alice/account/web.py). What it would break off is said first. */
async function webRestart() {
  if (!(await confirmDialog(_("Restart ALICE?"), _("She is back in a few seconds. Chats, files and memory stay as they are."), _("Restart")))) return;
  const go = (more) => api("/api/account/action", { action: "restart", ...more });
  let r = await go();
  if (r && r.code === "working") {
    if (!(await confirmDialog(_("Restart anyway?"), r.error, _("Restart anyway")))) return;
    r = await go({ sure: true });
  }
  toast(r && r.ok ? _("ALICE is starting again") : (r && r.error) || _("didn't work"));
}
// What the account takes up: the person's ALICE on the server, and what their phone and computers keep in the account.
function webSpace(info, size) {
  const part = (u, all, some) => u && (u.most_bytes ? all(size(u.bytes), size(u.most_bytes)) : some(size(u.bytes)));
  return [part(info.space, (n, most) => _("Your ALICE here: {size} of {most}", { size: n, most }), (n) => _("Your ALICE here: {size}", { size: n })),
    part(info.usage, (n, most) => _("From your phone and computers: {size} of {most}", { size: n, most }), () => "")].filter(Boolean).join(" · ");
}
// Another way to sign in: on the account's own page, which brings it back here. The server wants a sign-in from just now.
const webAddWay = (again) => openTrip(() => api("/api/account/action", { action: "add_way" }), again);
const webWaysNote = () => _("To add or remove one, you have to have signed in here in the last ten minutes. If you haven't, sign out and sign in again first.");
// The address a service has to know before it sends anybody back, ready to copy.
function connectAddress() {
  const f = sxField("", connectBack(), { mono: true, label: _("Return address") });
  f.readOnly = true;
  return sxEntry(f, sxBtn(_("Copy"), async () => {
    try { await navigator.clipboard.writeText(connectBack()); toast(_("copied")); } catch { f.select(); }
  }, "q"));
}
