"use strict";
/* The service worker of ALICE's notifications in a browser (web-push.js registers it). It shows what the account server
   sent (alice/account/push.py) and opens ALICE when it is pressed. That is all: it has no fetch handler, so no page and no
   request ever goes through it, and it keeps nothing. */

const BASE = "/lumiere";  // where ALICE lies at this address (alice/account/web_rules.py)
const HERS = /^\/lumiere(\/(chat|cloud|scenes|focus|prism|memory|settings|computer)(\/.*)?)?$|^\/account(\/devices)?$/;

self.addEventListener("install", () => self.skipWaiting());

self.addEventListener("push", (e) => {
  let d = null;
  try { d = e.data.json(); } catch { /* shown without words: a browser takes the permission away for a silent one */ }
  d = d && typeof d === "object" ? d : {};
  const now = String(d.tag || "").startsWith("perm-") || d.go === "call";
  e.waitUntil(self.registration.showNotification(String(d.title || "ALICE"), {
    body: String(d.body || ""), tag: String(d.tag || "alice"), renotify: true, requireInteraction: now,
    icon: BASE + "/static/alice.png", badge: BASE + "/static/alice.png", data: { go: String(d.go || "") },
  }));
});

self.addEventListener("notificationclick", (e) => {
  e.notification.close();
  const go = String((e.notification.data || {}).go || "");
  e.waitUntil((async () => {
    const open = await self.clients.matchAll({ type: "window", includeUncontrolled: true });
    const page = open.find((c) => HERS.test(new URL(c.url).pathname));
    if (!page) return self.clients.openWindow(BASE + (go.startsWith("chat:") ? "/chat/" + encodeURIComponent(go.slice(5)) : go === "focus" ? "/focus" : go ? "#go=" + encodeURIComponent(go) : ""));
    await page.focus();
    page.postMessage({ go });
  })());
});
