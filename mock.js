"use strict";
/* Fake ALICE server for the static phone page: answers /api/* from window.MOCK, no events. */
(function () {
  const q = new URLSearchParams(location.search);
  const theme = q.get("theme") || "dark";
  document.documentElement.dataset.theme = theme;
  try { localStorage.setItem("alice.theme", theme); localStorage.setItem("alice-theme", theme); } catch (e) {}
  const M = window.MOCK;
  if (q.get("empty")) { M.history = []; M.work = { tasks: [], suggested: [], done: [] }; M.created = []; M.tasks.tasks = []; }
  const answer = (path, body) => {
    const p = path.split("?")[0];
    if (p === "/api/state") return M.state;
    if (p === "/api/sessions") return M.sessions;
    if (p === "/api/history") return path.includes("sid=w") ? M.history : M.history;
    if (p === "/api/tasks") return M.tasks;
    if (p === "/api/tasks/approvals") return M.approvals;
    if (p === "/api/work") return path.includes("archived") ? M.work_archived : M.work;
    if (p === "/api/projects") return M.projects;
    if (p === "/api/created") return M.created;
    if (p === "/api/system") return M.system;
    if (p === "/api/remote/status") return M.remote;
    if (p === "/api/automations") return M.automations;
    if (p === "/api/notes") return M.notes;
    if (p === "/api/models/all") return M.models;
    if (p === "/api/workflows") return { runs: [] };
    if (p === "/api/remote/windows") return { windows: [] };
    if (p === "/api/remote/apps") return { apps: [] };
    if (p === "/api/phone/app") return { available: false };
    if (p === "/api/resume") return Object.assign({ ok: true, sid: body && body.id }, M.state);
    return { ok: true };
  };
  const realFetch = window.fetch.bind(window);
  window.fetch = (url, opts) => {
    const u = String(url);
    if (!u.startsWith("/api/")) return realFetch(url, opts);
    let body; try { body = opts && opts.body ? JSON.parse(opts.body) : undefined; } catch (e) {}
    if (u.startsWith("/api/file_get")) return realFetch("static/alice.png");
    const data = answer(u, body);
    return Promise.resolve(new Response(JSON.stringify(data), { status: 200, headers: { "Content-Type": "application/json" } }));
  };
  window.EventSource = function () { this.readyState = 1; setTimeout(() => this.onopen && this.onopen(), 10); };
  window.EventSource.CLOSED = 2;
  window.EventSource.prototype.close = function () {};
  // scenes: click things after the page is up
  const scene = q.get("scene") || "";
  window.addEventListener("load", () => setTimeout(() => {
    const c = (s) => { const e = document.querySelector(s); if (e) e.click(); };
    for (const step of scene.split(",").filter(Boolean)) {
      if (step === "drawer") c("#drawerBtn");
      else if (step === "acct") c("#acctBtn");
      else if (step.startsWith("click:")) c(step.slice(6));
      else if (step.startsWith("seg:")) { const b = [...document.querySelectorAll(".dm-seg-o")][+step.slice(4)]; if (b) b.click(); }
      else if (step.startsWith("row:")) { const b = [...document.querySelectorAll('#v-bell [data-part="line-open"]')][+step.slice(4)]; if (b) b.click(); }
    }
  }, 900));
})();
