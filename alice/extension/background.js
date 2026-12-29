// ALICE browser extension: connects to the ALICE core over a local WebSocket and runs the commands it gets in your tabs.
// Remote debugging (CDP) is not used: Opera doesn't ask for permission on every start, downloads and theme are left alone.
// Protocol: ALICE -> {id, method, params}; extension -> {id, result} | {id, error}. On connect {hello}, then {ping}
// every 20 s (so the service worker doesn't fall asleep).

const URL = "ws://127.0.0.1:9340/alice-ext";
let ws = null;
let state = "off";

function setState(s) {
  state = s;
  chrome.action.setBadgeText({text: s === "on" ? "" : "!"}).catch(() => {});
  chrome.action.setBadgeBackgroundColor({color: "#86868B"}).catch(() => {});
}

function connect() {
  if (ws && (ws.readyState === WebSocket.OPEN || ws.readyState === WebSocket.CONNECTING)) return;
  try {
    ws = new WebSocket(URL);
  } catch (e) {
    setState("off");
    return;
  }
  ws.onopen = () => {
    setState("on");
    ws.send(JSON.stringify({hello: {version: chrome.runtime.getManifest().version, ua: navigator.userAgent}}));
  };
  ws.onclose = () => {
    setState("off");
    ws = null;
    setTimeout(connect, 3000);
  };
  ws.onerror = () => {};
  ws.onmessage = async (ev) => {
    let msg;
    try { msg = JSON.parse(ev.data); } catch (e) { return; }
    if (msg.id === undefined) return;
    let reply;
    try {
      const fn = METHODS[msg.method];
      if (!fn) throw new Error("unknown command: " + msg.method);
      reply = {id: msg.id, result: await fn(msg.params || {})};
    } catch (e) {
      reply = {id: msg.id, error: String((e && e.message) || e)};
    }
    if (ws && ws.readyState === WebSocket.OPEN) ws.send(JSON.stringify(reply));
  };
}

setInterval(() => {
  if (ws && ws.readyState === WebSocket.OPEN) ws.send(JSON.stringify({ping: Date.now()}));
  else connect();
}, 20000);
chrome.alarms.create("alice-wake", {periodInMinutes: 1});
chrome.alarms.onAlarm.addListener(() => connect());
chrome.runtime.onStartup.addListener(() => connect());
chrome.runtime.onInstalled.addListener(() => connect());
chrome.runtime.onMessage.addListener((m, _s, send) => { if (m === "state") send(state); });
connect();

// ------------------------------------------------------------------ tabs
function tabInfo(t) {
  return {id: t.id, windowId: t.windowId, index: t.index, title: t.title || "", url: t.url || t.pendingUrl || "",
          active: t.active, status: t.status};
}

async function normalTabs() {
  const wins = await chrome.windows.getAll({populate: true, windowTypes: ["normal"]});
  const out = [];
  for (const w of wins) for (const t of w.tabs) out.push(tabInfo(t));
  return out;
}

function waitLoad(tabId, timeout) {
  return new Promise((resolve) => {
    let done = false;
    const finish = async () => {
      if (done) return;
      done = true;
      chrome.tabs.onUpdated.removeListener(on);
      try { resolve(tabInfo(await chrome.tabs.get(tabId))); } catch (e) { resolve(null); }
    };
    const on = (id, info) => { if (id === tabId && info.status === "complete") finish(); };
    chrome.tabs.onUpdated.addListener(on);
    chrome.tabs.get(tabId).then((t) => { if (t.status === "complete") finish(); }).catch(finish);
    setTimeout(finish, timeout || 15000);
  });
}

async function focusTab(tabId) {
  const t = await chrome.tabs.update(tabId, {active: true});
  await chrome.windows.update(t.windowId, {focused: true});
  return tabInfo(t);
}

const METHODS = {
  async tabs() {
    const focused = await chrome.windows.getLastFocused({windowTypes: ["normal"]}).catch(() => null);
    return {tabs: await normalTabs(), focusedWindow: focused ? focused.id : null};
  },
  async tab({tabId}) { return tabInfo(await chrome.tabs.get(tabId)); },
  async focus({tabId}) { return focusTab(tabId); },
  async navigate({tabId, url, timeout}) {
    await chrome.tabs.update(tabId, {url});
    await new Promise((r) => setTimeout(r, 150));  // so "complete" isn't the old page's
    return waitLoad(tabId, timeout);
  },
  async create({url, timeout}) {
    const w = await chrome.windows.getLastFocused({windowTypes: ["normal"]}).catch(() => null);
    const t = await chrome.tabs.create({url: url || "about:blank", windowId: w ? w.id : undefined, active: true});
    return url ? waitLoad(t.id, timeout) : tabInfo(t);
  },
  async wait({tabId, timeout}) { return waitLoad(tabId, timeout); },
  async back({tabId, timeout}) {
    await chrome.tabs.goBack(tabId);
    await new Promise((r) => setTimeout(r, 150));
    return waitLoad(tabId, timeout);
  },
  async capture({tabId}) {
    const t = await focusTab(tabId);
    return chrome.tabs.captureVisibleTab(t.windowId, {format: "png"});
  },
  // Download the file directly: no "where to save" dialog opens (with that setting on in Opera, ALICE got stuck in
  // Save As), it lands in Downloads. Waits until it finishes (or the time runs out) and returns the last state.
  async download({url, timeout}) {
    const name = decodeURIComponent(url.split("?")[0].split("/").pop() || "").replace(/[\\/:*?"<>|~\x00-\x1f]/g, "_").replace(/^[. ]+|[. ]+$/g, "");  // letters of any language stay
    const opts = {url, saveAs: false, conflictAction: "uniquify"};
    if (name) opts.filename = name;
    const id = await chrome.downloads.download(opts);
    const end = Date.now() + (timeout || 240000);
    let d = null;
    while (Date.now() < end) {
      [d] = await chrome.downloads.search({id});
      if (!d || d.state !== "in_progress") break;
      await new Promise((r) => setTimeout(r, 500));
    }
    if (!d) throw new Error("the download is gone");
    return {file: d.filename, url: d.finalUrl || d.url, state: d.state, error: d.error || "",
            bytes: d.bytesReceived, total: d.totalBytes, started: d.startTime};
  },
  async downloads({limit}) {
    const items = await chrome.downloads.search({orderBy: ["-startTime"], limit: limit || 5});
    return items.map((d) => ({file: d.filename, url: d.finalUrl || d.url, state: d.state, error: d.error || "",
                              bytes: d.bytesReceived, total: d.totalBytes, started: d.startTime}));
  },
  async run({tabId, fn, args}) {
    const func = PAGE[fn];
    if (!func) throw new Error("unknown page function: " + fn);
    const [r] = await chrome.scripting.executeScript({target: {tabId}, func, args: args || []});
    if (r && r.result && r.result.__error) throw new Error(r.result.__error);
    return r ? r.result : null;
  },
  async eval({tabId, code}) {
    const [r] = await chrome.scripting.executeScript({
      target: {tabId}, world: "MAIN",
      func: async (c) => { try { let v = (0, eval)(c); if (typeof v === "function") v = v(); return {v: JSON.parse(JSON.stringify((await v) ?? null))}; } catch (e) { return {e: String(e)}; } },
      args: [code]});
    if (!r || !r.result) return null;
    if (r.result.e) throw new Error("the page did not allow eval, or it failed: " + r.result.e);
    return r.result.v;
  },
};

// ------------------------------------------------------------------ functions that run inside the page
// executeScript copies these into the page as text: they can't rely on anything outside and must be written as
// "function (...)" (the short method syntax "name(...) {}" doesn't run in the page, it silently returned nothing).
const PAGE = {
  // Same selector and fields as SNAPSHOT_JS in alice/tools/browser.py (a test checks they match)
  snapshot: function (limit) {
    const sel = 'a[href],button,input:not([type=hidden]),textarea,select,summary,[role=button],[role=link],' +
                '[role=tab],[role=menuitem],[role=checkbox],[role=option],[role=combobox],[role=textbox],' +
                '[role=searchbox],[contenteditable=true],[onclick],[tabindex]:not([tabindex="-1"]),[draggable=true],[ondrop]';
    document.querySelectorAll('[data-alice-id]').forEach(e => e.removeAttribute('data-alice-id'));
    const out = [];
    const vh = window.innerHeight, vw = window.innerWidth;
    for (const el of document.querySelectorAll(sel)) {
      const r = el.getBoundingClientRect();
      if (r.width < 2 || r.height < 2) continue;
      const st = getComputedStyle(el);
      if (st.visibility === 'hidden' || st.display === 'none' || st.opacity === '0') continue;
      if (r.bottom < 0 || r.top > vh * 2.5 || r.right < 0 || r.left > vw) continue;
      const tag = el.tagName.toLowerCase();
      let text = (el.getAttribute('aria-label') || el.innerText || el.value || el.placeholder ||
                  el.title || el.getAttribute('alt') || '').trim().replace(/\s+/g, ' ');
      if (!text && tag === 'a') text = el.getAttribute('href') || '';
      if (!text && tag !== 'input' && tag !== 'textarea' && tag !== 'select') continue;
      const id = out.length + 1;
      el.setAttribute('data-alice-id', String(id));
      out.push({
        id, tag, role: el.getAttribute('role') || '', type: el.type || '',
        text: text.slice(0, 90),
        placeholder: (el.placeholder || '').slice(0, 40),
        value: (tag === 'input' || tag === 'textarea') && el.type !== 'password' ? (el.value || '').slice(0, 60) : '',
        href: tag === 'a' ? (el.getAttribute('href') || '').slice(0, 80) : '',
        inView: r.top >= 0 && r.bottom <= vh,
      });
      if (out.length >= limit) break;
    }
    return out;
  },
  text: function () { return document.body ? document.body.innerText : ''; },
  title: function () { return document.title; },
  viewport: function () { return {width: innerWidth, height: innerHeight}; },
  // Box of the element (or of the page if there is no id) and the window's place on screen: for real clicks and the HUD.
  place: function (id) {
    let r = {left: 0, top: 0, width: 0, height: 0};
    if (id !== null && id !== undefined) {
      const el = document.querySelector('[data-alice-id="' + id + '"]');
      if (!el) return {__error: "element [" + id + "] is gone; the page may have changed, take a new snapshot"};
      r = el.getBoundingClientRect();
    }
    return {left: r.left, top: r.top, width: r.width, height: r.height, sx: window.screenX, sy: window.screenY,
            ow: window.outerWidth, oh: window.outerHeight, iw: window.innerWidth, ih: window.innerHeight,
            dpr: window.devicePixelRatio, visible: document.visibilityState === 'visible' && document.hasFocus()};
  },
  reveal: function (id) {
    const el = document.querySelector('[data-alice-id="' + id + '"]');
    if (!el) return {__error: "element [" + id + "] is gone; the page may have changed, take a new snapshot"};
    el.scrollIntoView({block: 'center', inline: 'center', behavior: 'instant'});
    return true;
  },
  outline: function (id) {
    const el = document.querySelector('[data-alice-id="' + id + '"]');
    if (!el) return {__error: "element [" + id + "] is gone"};
    const o = el.style.outline, f = el.style.outlineOffset;
    el.style.outline = '3px solid #0066CC'; el.style.outlineOffset = '2px';
    setTimeout(() => { el.style.outline = o; el.style.outlineOffset = f; }, 3000);
    return true;
  },
  // When the window is in the background or minimized: click with page events instead of the real mouse
  click: function (id, button, count) {
    const el = document.querySelector('[data-alice-id="' + id + '"]');
    if (!el) return {__error: "element [" + id + "] is gone; the page may have changed, take a new snapshot"};
    el.scrollIntoView({block: 'center', behavior: 'instant'});
    const r = el.getBoundingClientRect();
    const o = {bubbles: true, cancelable: true, composed: true, view: window, clientX: r.left + r.width / 2,
               clientY: r.top + r.height / 2, button: button === 'right' ? 2 : 0};
    for (let i = 0; i < (count || 1); i++) {
      el.dispatchEvent(new PointerEvent('pointerdown', o)); el.dispatchEvent(new MouseEvent('mousedown', o));
      if (el.focus) el.focus();
      el.dispatchEvent(new PointerEvent('pointerup', o)); el.dispatchEvent(new MouseEvent('mouseup', o));
      if (button === 'right') el.dispatchEvent(new MouseEvent('contextmenu', o));
      else el.click();
    }
    if (count === 2) el.dispatchEvent(new MouseEvent('dblclick', o));
    return true;
  },
  // Like Playwright's fill: clears the field and types; frameworks like React/Vue see the change
  fill: function (id, text) {
    const el = document.querySelector('[data-alice-id="' + id + '"]');
    if (!el) return {__error: "element [" + id + "] is gone; the page may have changed, take a new snapshot"};
    el.scrollIntoView({block: 'center', behavior: 'instant'});
    el.focus();
    if (el.isContentEditable) {
      document.execCommand('selectAll', false, null);
      document.execCommand('insertText', false, text);
    } else {
      el.select && el.select();
      if (!document.execCommand('insertText', false, text) || el.value !== text) {
        const proto = el.tagName === 'TEXTAREA' ? HTMLTextAreaElement.prototype : HTMLInputElement.prototype;
        Object.getOwnPropertyDescriptor(proto, 'value').set.call(el, text);
        el.dispatchEvent(new Event('input', {bubbles: true}));
      }
      el.dispatchEvent(new Event('change', {bubbles: true}));
    }
    return true;
  },
  focus: function (id) {
    const el = document.querySelector('[data-alice-id="' + id + '"]');
    if (!el) return {__error: "element [" + id + "] is gone; the page may have changed, take a new snapshot"};
    el.focus();
    return true;
  },
  select: function (id, label) {
    const el = document.querySelector('[data-alice-id="' + id + '"]');
    if (!el) return {__error: "element [" + id + "] is gone; the page may have changed, take a new snapshot"};
    const want = String(label).trim().toLowerCase();
    const opt = [...(el.options || [])].find(o => o.text.trim().toLowerCase() === want) ||
                [...(el.options || [])].find(o => o.text.trim().toLowerCase().includes(want));
    if (!opt) return {__error: "no such option: " + label};
    el.value = opt.value;
    el.dispatchEvent(new Event('input', {bubbles: true}));
    el.dispatchEvent(new Event('change', {bubbles: true}));
    return opt.text;
  },
  // Key while the window is in the background: keyboard events to the focused element; Enter submits the form if in one
  key: function (key, held) {
    const has = (...n) => (held || []).some((h) => n.includes(h));
    const el = document.activeElement || document.body;
    const o = {key, code: key, bubbles: true, cancelable: true, composed: true, shiftKey: has("shift"),
               ctrlKey: has("ctrl", "control", "controlormeta"), altKey: has("alt"), metaKey: has("meta", "cmd")};
    const go = el.dispatchEvent(new KeyboardEvent('keydown', o));
    el.dispatchEvent(new KeyboardEvent('keypress', o));
    el.dispatchEvent(new KeyboardEvent('keyup', o));
    if (go && key === 'Enter' && (held || []).length && has("shift") && (el.isContentEditable || el.tagName === 'TEXTAREA')) document.execCommand('insertLineBreak');
    else if (go && key === 'Enter' && !(held || []).length && el.form) {
      if (el.form.requestSubmit) el.form.requestSubmit(); else el.form.submit();
    }
    return true;
  },
  scroll: function (dy) { window.scrollBy({top: dy, behavior: 'instant'}); return true; },
};
