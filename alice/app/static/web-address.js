"use strict";
/* ALICE in a browser (place "web", mode.js): each of her pages has an address of its own under /lumiere, and the account's
   lie under /account. The address follows what is on the screen; opening an address, loading it again, Back and Forward
   lead to the same page. On a computer there is no address bar, and nothing here runs. Both pages load this, just before
   the script that starts them.

   The page itself says where it is (where()), so nothing else has to tell this file when it moves. A move after a press is
   a new step for Back; what a page does by itself (opening its first note, giving a new chat its name) isn't. */
const aliceAddress = (() => {
  if (!ALICE_WEB) return null;
  const PHONE = !!window.ALICE_PHONE || !!document.getElementById("dmTabs");
  // Settings: the word in the address, where it isn't the page's own short name
  const WORD = { keys: "shortcuts", auto: "automations", notify: "notifications", connect: "services", apikeys: "keys", system: "core" };
  const PAGE = Object.fromEntries(Object.entries(WORD).map(([page, word]) => [word, page]));
  const enc = (s) => encodeURIComponent(s).replace(/%3A/gi, ":");
  const at = (...parts) => [aliceAt("")].concat(parts.map((p) => String(p).split("/").map(enc).join("/"))).join("/");
  const parts = (path) => path.split("/").slice(1).map((p) => { try { return decodeURIComponent(p); } catch { return p; } });
  // The account's address is two pages: itself, and /account/devices (WEB_AT, place.js)
  const settings = (tab) => (tab === "account" ? "/account" + (WEB_AT.devices ? "/devices" : "") : at("settings", WORD[tab] || tab));
  const cloud = () => typeof isCloud === "function" && isCloud();
  const scene = (id) => (S.sessions || []).some((x) => x.id === id && x.channel);
  const chat = (id, main) => (!id || id === main ? aliceAt("") : scene(id) ? at("scenes", id) : at("chat", id));

  // What is on the screen, as an address. "": nothing to say yet. In a browser that others use too, a note's name stays
  // out of it, because the browser's history outlives the session.
  function deskWhere() {
    const layer = $("#setLayer");
    if (!layer.hidden && !layer.classList.contains("is-leaving")) return settings(SX.tab);
    if (S.proj) return at("scenes", S.proj.id);
    const sec = app.dataset.sec;
    if (sec === "kasa") { const t = typeof kasaTab === "function" && kasaTab(); return t && t.path && ALICE_WHO.own ? at("memory", t.path) : at("memory"); }
    if (sec === "tasks") return LUM.pageTask ? at("focus", LUM.pageTask) : at("focus");
    if (sec === "projects") return at("prism");
    if (sec === "scenes") return at("scenes");
    if (cloud()) return at("cloud", CLOUD.sid);
    return S.status && S.status.session ? chat(S.status.session, LUM.main) : "";
  }
  function phoneWhere() {
    if (DM.drawer) return at("scenes");
    const top = STACK[S.tab] && STACK[S.tab][STACK[S.tab].length - 1];
    if (top && top.sxTab) return settings(top.sxTab);
    for (const e of [...(STACK[S.tab] || [])].reverse()) if (e.at && (ALICE_WHO.own || !e.at.startsWith("memory\n"))) return e.at[0] === "/" ? e.at : at(...e.at.split("\n"));
    if (S.tab === "chat") return S.sid ? chat(S.sid, DM.main) : "";
    return at({ bell: "focus", proj: "prism", mem: "memory", pc: "computer", more: "settings" }[S.tab] || "");
  }
  const where = PHONE ? phoneWhere : deskWhere;

  // Open what an address names. A thing that isn't there any more leaves the page where it was, and the address follows.
  async function deskOpen([, first, ...rest]) {
    const id = rest.join("/");
    if (first !== "settings" && !$("#setLayer").hidden) closeSettingsWindow();
    switch (first) {
      case "settings": return showSettings(PAGE[id] || id || "general");
      case "computer": return showSettings("computer");
      case "memory": return app.dataset.sec === "kasa" && id ? kasaOpen(id) : showKasa(id || undefined);
      case "focus": {
        if (app.dataset.sec !== "tasks") await showTasks();
        const r = id && paneRows().find((x) => x.key === id);
        return r && LUM.pageTask !== r.key ? taskPage(r) : undefined;
      }
      case "prism": return goSection("projects");
      case "cloud": return openCloud(id);
      case "scenes":
        if (!id) return showScenes();
        return (S.projects || []).some((p) => p.id === id) ? openProject(id) : openChat(id);
      case "chat": return openChat(id);
      default: return luGoMain();
    }
  }
  async function openChat(id) {
    if (app.dataset.sec !== "chat" || S.proj) showChat();
    if (cloud()) { leaveChat(); leaveCloud(); if (id === S.status.session) S.status.session = ""; }
    return id === S.status.session ? undefined : resume(id);
  }
  async function phoneOpen([, first, ...rest]) {
    const id = rest.join("/"), tab = (t) => { if (S.tab !== t) show(t); popAll(t); };
    dmDrawer(false);
    switch (first) {
      case "settings": tab("more"); return id ? sxPhoneOpen(PAGE[id] || id) : undefined;
      case "computer": return tab("pc");
      case "memory": tab("mem"); return id ? mkOpen(id) : undefined;
      case "focus": {
        tab("bell");
        if (!id) return;
        if (!(DM.work.tasks || []).length) await dmLoadTasks();
        const w = (DM.work.tasks || []).find((x) => "w:" + x.id === id || x.id === id);
        return w ? dmWorkPage(w) : undefined;
      }
      case "prism": return tab("proj");
      case "scenes": case "chat": case "cloud": {
        if (!id) { tab("chat"); return first === "scenes" ? dmDrawer(true) : undefined; }
        const p = (S.projects || []).find((x) => x.id === id);
        if (p) { tab("proj"); return openProject(p); }
        return dmResume(id);
      }
      default: return DM.main && DM.main !== S.sid ? dmResume(DM.main) : tab("chat");
    }
  }
  async function open(path) {
    const [root, ...rest] = parts(path);
    if (root === "account") {
      WEB_AT.devices = rest[0] === "devices";
      if (!PHONE) return showSettings("account");
      show("more"); popAll("more");
      openWebAccount();
      return WEB_AT.devices ? openWebDevices() : undefined;
    }
    return (PHONE ? phoneOpen : deskOpen)([root, ...rest]);
  }

  let pressed = 0, moved = 0, busy = true;  // busy: an address is being opened, so what the page does belongs to it
  const here = () => location.pathname;
  function follow() {
    if (busy || document.hidden) return;
    let path = "";
    try { path = where(); } catch { return; /* between two pages */ }
    if (!path || path === here() || /\/\.\.?(\/|$)/.test(path)) return;  // a name of hers is a name, never a way up to another page
    const step = pressed > moved && performance.now() - pressed < 4000;
    if (step) moved = performance.now();
    history[step ? "pushState" : "replaceState"](history.state, "", path + (/[?&](desktop|phone)\b/.test(location.search) ? location.search : ""));
  }
  const soon = () => { for (const ms of [0, 120, 400, 1200]) setTimeout(follow, ms); };
  for (const kind of ["pointerdown", "keydown"]) window.addEventListener(kind, () => { pressed = performance.now(); soon(); }, true);
  window.addEventListener("click", soon, true);
  setInterval(follow, 700);

  async function go(path) {
    busy = true;
    try { await open(path); } catch (e) { /* the page stays as it is */ }
    setTimeout(() => { busy = false; follow(); }, 300);
  }
  // Back on the phone closes what is over the page or on top of it first (m.js); the address is right again then.
  window.addEventListener("popstate", () => {
    if (PHONE && where() === here()) return;
    go(here());
  });

  // The page starts with the chat its address names (place.js), and goes to any other page once it knows its chats.
  const first = here();
  const [root, what, id] = parts(first);
  if (root !== "account" && (what === "chat" || what === "scenes") && id && !PHONE) showsChat(id);
  window.addEventListener("load", () => {
    let left = 60;
    const t = setInterval(() => {
      const ready = PHONE ? S.sid || S.sessions : S.status && S.status.session && Array.isArray(S.sessions);
      if (!ready && --left > 0) return;
      clearInterval(t);
      // who pressed something meanwhile isn't taken away from where that led
      let there = "";
      try { there = where(); } catch { /* not drawn yet */ }
      if (pressed || there === first) { busy = false; follow(); } else go(first);
    }, 100);
  });
  return { where, go };
})();
