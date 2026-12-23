// The pages scripts/ui_compare.mjs takes of the desktop app and of its web version: what is pressed to get to each one
// and what has to be on the screen before a picture is taken. Every selector and every function of the page is named
// here and nowhere else; tests/test_ui_compare.py looks each of them up in alice/app/static, and the run stops at a page
// whose selector isn't there, naming both, instead of taking a picture of something else.
//
// A step is a list:
//   ["click", selector]              the first one that can be seen
//   ["clickIf", selector]            the same, if there is one
//   ["key", "Control+k"]
//   ["call", "name", ...arguments]   a function of the page, waited for
//   ["start", "name", ...arguments]  the same, not waited for (it ends when the person answers)
//   ["do", "name"]                   one of ACTIONS below
//   ["find", list, [selectors], [steps]]  opens the rows of a list one after another until all the selectors are there;
//                                    the steps bring the list back before each try
//   ["frame", iframe, selector]      a page inside the page has loaded and shows this
// needs: what must be seen at the end. gone: what must not be (a page that still says "Loading").
// scroll: the box that is shot screen by screen, at most `parts` of them. light: also taken in the light theme.
// stay: opens over the page before it, with no reload in between.

export const SETTINGS = ["general", "models", "voice", "permissions", "computer", "kairos", "tools", "keys", "auto", "notify",
  "connect", "apikeys", "account", "health", "system", "usage", "activity"];
const SETTINGS_TR = { general: "Genel", models: "Modeller", voice: "Ses", permissions: "İzinler ve güvenlik", computer: "Bilgisayar kontrolü",
  kairos: "KAIROS", tools: "Araçlar", keys: "Kısayollar", auto: "Kurallar ve görevler", notify: "Bildirimler", connect: "Hizmetler",
  apikeys: "Model anahtarları ve hesaplar", account: "Bulut ve telefon", health: "Sağlık", system: "Çekirdek", usage: "Kullanım", activity: "Etkinlik" };

// What no press reaches, or not without words in the page's language. Each runs in the page and must be self-contained.
export const ACTIONS = {
  // the site of the first project that has one, in Prism's preview
  sitePreview: async () => {
    for (const p of S.projects || []) {
      const d = await api("/api/project?id=" + encodeURIComponent(p.id));
      if (d && d.preview) { await openProject(p.id, "__preview"); return ""; }
    }
    return "no project with a site";
  },
  // the rail's whole list of chats
  allSessions: () => { document.querySelector("#sessions").scrollIntoView({ block: "start" }); return ""; },
};

const rail = (sec) => ["click", `#rail [data-sec="${sec}"]`];
const CHAT = ["find", "#sessions .sess", ["#messages .turn-ai pre", "#messages .lu-steps"], []];
const wizard = (id, title, step) => ({ id: `wizard-${id}`, title: `İlk kurulum, ${title}`, steps: [["call", "wzLoad"], ["call", "openWizard", step]], needs: ["#wizard .wz-card"] });

export const DESKTOP = [
  { id: "home", title: "ALICE, başlangıç", light: true, steps: [rail("chat")], needs: ["#composer", "#projects .lu-scene", "#sessions .sess"] },
  { id: "chat", title: "Sohbet", light: true, steps: [rail("chat"), CHAT, ["click", "#messages .lu-steps > .steps-head"]],
    needs: ["#messages .tool", "#messages .turn-ai pre"] },
  { id: "scene", title: "Sahne", steps: [rail("chat"), ["click", "#projects .lu-scene[data-chan]"]], needs: ["#app.chan-chat", "#projects .lu-scene[aria-current]"] },
  { id: "scene-new", title: "Yeni sahne", steps: [["click", "#newProjectRow"]], needs: ["#dialog .lu-dlg-head", "#dialog .lu-swatches"] },
  { id: "focus", title: "Odak", steps: [rail("tasks")], needs: ["#app.tasks-max", "#tpList .lu-job-b"] },
  { id: "task", title: "Görev sayfası", steps: [rail("tasks"), ["click", '#tpList .lu-job[data-key^="w:"] .lu-job-b']], needs: ["#taskPage", "#tpScroll", "#tpReply"] },
  { id: "prism", title: "Prizma", light: true, steps: [rail("projects")], needs: ["#createKinds .pr-kind", "#createGrid .pr-look.is-in"] },
  { id: "prism-page", title: "Prizma, açılan web sayfası", steps: [rail("projects"), ["click", '#createGrid .lu-made-f[title$=".html"] .lu-made-b']],
    needs: ["#dialog .pv-file iframe"] },
  { id: "prism-preview", title: "Prizma, çalışan önizleme", steps: [["do", "sitePreview"], ["frame", ".pv-host iframe", "h1"]],
    needs: ["#projectView .pv-frame-slot", ".pv-host iframe"] },
  { id: "memory", title: "Hafıza", steps: [rail("kasa")], needs: ["#kasaSide .kasa-row", "#kasaMain .kasa-doc"] },
  { id: "cloud", title: "Bulut", steps: [["click", "#cloudRow"]], needs: ["#setLayer", "#setRows .sx-page"], gone: ["#setRows .sx-wait"], scroll: "#setRows", parts: 3 },
  { id: "sessions", title: "Oturumlar", steps: [rail("chat"), ["click", "#sessAll"], ["do", "allSessions"]], needs: ["#sessions li:nth-child(13) .sess"] },
  { id: "this-chat", title: "Bu sohbet paneli", steps: [rail("chat"), CHAT, ["clickIf", "#paneClose"], ["click", "#panelBtn"], ["click", '#paneTabs [data-pt="chat"]']],
    needs: ["#panelBody .ld-page.ld-chat"] },
  { id: "pane-browser", title: "Bu sohbet, tarayıcı", steps: [rail("chat"), ["call", "openPanel", "browser"]], needs: ["#panelBody .ld-bb"] },
  { id: "find", title: "Komut penceresi", light: true, steps: [rail("chat"), ["key", "Control+k"]], needs: ["#findDlg", "#findList .lu-find-row"] },
  { id: "model-menu", title: "Model menüsü", steps: [rail("chat"), ["click", "#modelBtn"]], needs: ["#menu .mi"] },
  { id: "account-menu", title: "Hesap menüsü", steps: [["click", "#accountBtn"]], needs: ["#menu .mi"] },
  ...SETTINGS.filter((tab) => tab !== "account").map((tab, i) => ({  // "account" is the page the Cloud row opens, above
    id: `settings-${tab}`, title: `Ayarlar, ${SETTINGS_TR[tab]}`, light: tab === "general", stay: i > 0, steps: i ? [["call", "showSettings", tab]] : [["click", "#settingsBtn"], ["wait", "#setRows .sx-page"], ["call", "showSettings", tab]],
    needs: ["#setLayer", "#setRows .sx-page"], gone: ["#setRows .sx-wait"], scroll: "#setRows", parts: 3 })),
  wizard("welcome", "karşılama", 0),
  wizard("model", "anahtar ekleme", 1),
  wizard("features", "özellikler", 2),
  wizard("done", "bitti", 4),
];

const tab = (name) => ["click", `#dmTabs [data-tab="${name}"]`];
const part = (name) => ["click", `#dmPcSeg [data-k="${name}"]`];
const DRAWER = [["click", "#drawerBtn"], ["wait", "#stage.is-open"]];
const MORE = [["click", "#plugBtn"], ["wait", "#moreBody .mx-go"]];
const TOP = "#v-more .page.push:last-child";
const inMore = (id, title, fn, needs) => ({ id, title, steps: [...MORE, ["call", fn]], needs, scroll: `${TOP} .scroll`, parts: 3 });

export const PHONE = [
  { id: "m-home", title: "ALICE, başlangıç", light: true, steps: [...DRAWER, ["click", "#chMain"]], needs: ["#v-chat", "#q"] },
  { id: "m-chat", title: "Sohbet", light: true, steps: [["find", "#dmSess .dm-srow", ["#msgs pre", "#msgs .steps"], [tab("pc"), part("sess")]], ["click", "#msgs .steps .steps-h"]],
    needs: ["#msgs .steps.open .step", "#msgs pre"] },
  { id: "m-attach", title: "Ekleme menüsü", steps: [tab("chat"), ["click", "#plusBtn"]], needs: ["#sheet .sheet-card > *"] },
  { id: "m-drawer", title: "Sahneler çekmecesi", steps: DRAWER, needs: ["#stage.is-open", "#chList .dm-door"] },
  { id: "m-scene", title: "Sahne", steps: [...DRAWER, ["click", "#chList .dm-door"]], needs: ["#stage:not(.is-open)", "#v-chat", "#msgs .turn-user"] },
  { id: "m-focus", title: "Odak", light: true, steps: [tab("bell")], needs: ["#v-bell .lu-job-b"] },
  { id: "m-task", title: "Görev sayfası", steps: [tab("bell"), ["click", "#v-bell .lu-job-b"]], needs: ["#v-bell .page.push .scroll > *"] },
  { id: "m-prism", title: "Prizma", steps: [tab("proj")], needs: ["#dmcKinds .pr-kind", "#dmcList .dmc-file"] },
  { id: "m-computer", title: "Bilgisayar", steps: [tab("pc"), part("pc")], needs: ["#dmPanePc", "#dmLive"] },
  { id: "m-sessions", title: "Oturumlar", steps: [tab("pc"), part("sess")], needs: ["#dmPaneSess", "#dmSess .dm-srow"] },
  { id: "m-memory", title: "Hafıza", steps: [...DRAWER, ["click", "#chMemory"]], needs: ["#v-mem", "#mkList .mk-row"] },
  { id: "m-account", title: "Hesap menüsü", steps: [["click", "#acctBtn"]], needs: ["#sheet .dm-acct .dm-mi"] },
  { id: "m-model", title: "Model seçimi", steps: [["start", "modelSheet"]], needs: ["#sheet .sheet-card .opt"] },
  { id: "m-history", title: "Sohbet geçmişi", steps: [["start", "historySheet"]], needs: ["#sheet .sheet-card .opt"] },
  { id: "m-more", title: "Daha fazla", light: true, steps: MORE, needs: ["#moreBody .mx-go"], scroll: "#moreBody", parts: 3 },
  inMore("m-automations", "Otomasyonlar", "openAutomations", [`${TOP}.mx-page .scroll > *`]),
  inMore("m-notes", "Notlar", "openNotes", [`${TOP}.mx-page .mx-entry`]),
  inMore("m-health", "Sağlık", "openHealth", [`${TOP}.mx-page .mx-lead`]),
  inMore("m-settings", "Ayarlar", "openSettings", [`${TOP}.mx-page .mx-go`]),
  ...SETTINGS.map((name) => ({ id: `m-settings-${name}`, title: `Ayarlar, ${SETTINGS_TR[name]}`, steps: [...MORE, ["call", "sxPhoneOpen", name]],
    needs: [name === "account" ? `${TOP}.mx-page .scroll > *` : `${TOP}.mx-sx .sx-page`], gone: [`${TOP} .sx-wait`], scroll: `${TOP} .scroll`, parts: 3 })),
];

// The pages of a run in the order they are taken: everything dark, then the few that are also taken light.
// only: words, one of which has to be in a page's id ("settings", "m-", "prism"); none takes all.
export function plan(only = []) {
  const out = [];
  for (const theme of ["dark", "light"]) for (const [device, pages] of [["desktop", DESKTOP], ["phone", PHONE]]) {
    for (const p of pages) if ((theme === "dark" || p.light) && (!only.length || only.some((w) => p.id.includes(w)))) out.push({ ...p, device, theme });
  }
  return out;
}

export const STEPS = { click: 1, clickIf: 1, wait: 1, key: 0, call: 0, start: 0, do: 0, find: 1, frame: 2 };  // how many of a step's first arguments are selectors

export function selectorsOf(page) {
  const out = [...page.needs, ...(page.gone || []), ...(page.scroll ? [page.scroll] : [])];
  const walk = (steps) => {
    for (const [kind, ...args] of steps) {
      out.push(...args.slice(0, STEPS[kind]));
      if (kind === "find") { out.push(...args[1]); walk(args[2]); }
    }
  };
  walk(page.steps);
  return out;
}
export const functionsOf = (page) => page.steps.filter(([kind]) => kind === "call" || kind === "start").map((s) => s[1]);

// What a line of the log may say of an address: where it went, without the query and without a key in the path. The
// job's log can be read by anyone who can see the repository.
export function plain(text) {
  return String(text).replace(/(https?:\/\/[^\s"'<>)?#]+|\/[^\s"'<>)?#]*)([?#][^\s"'<>)]*)/g, "$1")
    .replace(/\/preview\/[^/\s]+/g, "/preview/…")
    .replace(/[A-Za-z0-9_-]{24,}/g, (m) => (/\d/.test(m) && /[A-Z]/.test(m) ? "…" : m));
}

// How a box is shot: the scroll position of each picture. Neighbours overlap by 80 px, so no line falls between two.
export function stops(total, view, most) {
  if (!view || total <= view + 4) return [0];
  const step = Math.max(1, view - 80);
  return Array.from({ length: Math.min(most, Math.ceil((total - 80) / step)) }, (_x, i) => i * step);
}

// The same complaint is written once, with how often it came and on which pages.
export class Complaints {
  constructor() { this.rows = new Map(); }
  add(side, kind, text, page) {
    const key = `${kind} ${plain(text).replace(/\s+/g, " ").slice(0, 400)}`;
    const row = this.rows.get(key) || { key, n: { app: 0, web: 0 }, pages: new Set() };
    row.n[side]++;
    if (side === "web" || !row.n.web) row.pages.add(page);
    this.rows.set(key, row);
  }
  // only the web version's first, then what both do, then the app's own
  lines() {
    const kind = (r) => (r.n.web && !r.n.app ? "web only" : r.n.web ? "both" : "app only");
    const order = ["web only", "both", "app only"];
    return [...this.rows.values()].sort((a, b) => order.indexOf(kind(a)) - order.indexOf(kind(b)) || a.key.localeCompare(b.key))
      .map((r) => `${kind(r)} | ${r.key} | web ${r.n.web}, app ${r.n.app} | ${[...r.pages].slice(0, 6).join(", ")}${r.pages.size > 6 ? ", …" : ""}`);
  }
}
