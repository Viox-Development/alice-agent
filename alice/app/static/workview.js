"use strict";
/* The rules both side pages share, on the desktop (side.js) and on the phone (dm-work.js): which title a chat shows,
   the short summary under it, the state chip, the step timeline and the order to walk through tasks in. Kept apart
   from the drawing so the two screens cannot drift apart again (#1094), and pure so tests run it in node. */

/* pure:start (tests run this part in node) */
// The state a page shows: a key the CSS tints, and its label.
const WV_STATES = {
  run: () => _("Working"),
  needs: () => _("Needs you"),
  review: () => _("Ready for review"),
  stopped: () => _("Stopped before the end"),
  wait: () => _("Waiting for the usage limit"),
  held: () => _("Waiting for someone else"),
  done: () => _("Done"),
  idle: () => _("Idle"),
  paused: () => _("Paused partway"),
  suggested: () => _("Suggested"),
  unknown: () => _("Ended, outcome not recorded"),
};
function wvStateLabel(key) { return (WV_STATES[key] || WV_STATES.idle)(); }

// The open chat's title. The main chat is shown as ALICE: its stored title was made once from its
// very first request and says nothing about the chat weeks later ("Draw me a cat", #1094). A name the user gave a
// chat wins; a session shows its own title; a chat not in the list yet is "This chat".
function wvChatTitle(row, mainId) {
  const r = row || {};
  if (r.main || (mainId && r.id === mainId)) return { title: "ALICE", kicker: _("Main chat") };
  if (r.channel) return { title: String((r.channel && r.channel.name) || r.title || _("Scene")), kicker: _("Scene") };
  const t = String(r.title || "").trim();
  return { title: t || _("This chat"), kicker: r.task ? _("Task chat") : _("Session") };
}

// A short, readable summary from a reply or a request written in markdown: code, tables, headings' marks, links'
// targets, list bullets and emphasis go; the first sentences up to `max` characters stay, cut at a word.
function wvSummary(text, max) {
  const lim = max || 220;
  let s = String(text || "");
  s = s.replace(/```[\s\S]*?(```|$)/g, " ").replace(/`([^`]*)`/g, "$1");
  s = s.split("\n").filter((ln) => !/^\s*\|/.test(ln) && !/^\s*[-*_]{3,}\s*$/.test(ln)).join("\n");
  s = s.replace(/!\[[^\]]*\]\([^)]*\)/g, " ").replace(/\[([^\]]*)\]\([^)]*\)/g, "$1");
  s = s.replace(/^\s{0,3}#{1,6}\s+/gm, "").replace(/^\s*(?:[-*+]|\d+[.)])\s+/gm, "").replace(/^\s*>\s?/gm, "");
  s = s.replace(/(\*\*|__)(.*?)\1/g, "$2").replace(/(^|[\s(])[*_]([^*_\n]+)[*_](?=[\s).,!?:;]|$)/g, "$1$2");
  s = s.replace(/\s+/g, " ").trim();
  if (s.length <= lim) return s;
  // whole sentences if they fit, else a cut at the last space
  const sentences = s.match(/[^.!?…]+[.!?…]+(?=\s|$)/g) || [];
  let out = "";
  for (const x of sentences) {
    if ((out + x).length > lim) break;
    out += x;
  }
  out = out.trim();
  if (out.length >= lim * 0.45) return out;
  const cut = s.slice(0, lim - 1);
  const sp = cut.lastIndexOf(" ");
  return (sp > lim * 0.6 ? cut.slice(0, sp) : cut).replace(/[\s,;:.-]+$/, "") + "…";
}

// The open chat's state: working, waiting for an answer, steps left with nothing running, finished steps, or idle.
function wvChatState(o) {
  const x = o || {};
  const items = x.items || [];
  const done = items.filter((i) => i.state === "done").length;
  if (x.needs) return "needs";
  if (x.busy) return "run";
  if (items.length && done < items.length) return "paused";
  if (items.length) return "done";
  return "idle";
}

// A task chat's state from its /api/work row: how its last turn ended decides between ready and stopped.
function wvTaskState(w) {
  const t = w || {};
  if (t.suggestion) return "suggested";
  // the server's phase (#1396): a task waiting for an approval or an answer needs you, whether it runs or not
  if (t.phase === "needs_approval" || t.phase === "needs_answer") return "needs";
  if (t.state === "running") return "run";
  if (t.state === "done" || t.archived) return "done";
  if (t.phase === "waiting") return "held";
  if (t.outcome === "limit" || t.phase === "limit_wait") return "wait";
  if (t.phase === "unknown") return "unknown";
  if (["error", "denied", "step_limit", "budget"].includes(t.outcome)) return "stopped";
  if (t.outcome === "stopped") return "paused";
  return "review";
}

// The line under a task's title (#1396): why it waits or stopped, else its latest real activity and when it happened;
// "No activity recorded yet" when nothing was seen, never a guess. `ago` turns a timestamp into "3 min ago".
function wvTaskLine(w, ago) {
  const t = w || {};
  const a = t.activity;
  let what = "";
  if (a && a.kind === "tool") what = String(a.text || "");
  else if (a && a.kind === "model") what = _("The model is answering");
  else if (a && a.kind === "answer") what = _("Answered: {text}", { text: String(a.text || "") });
  const when = a && a.at && ago ? ago(a.at) : "";
  const latest = what ? [what, when].filter(Boolean).join(" · ") : "";
  if (t.reason) return latest && t.phase !== "stopped" && t.phase !== "unknown" ? t.reason + " · " + _("last: {what}", { what: latest }) : t.reason;
  return latest || (t.phase ? _("No activity recorded yet") : "");
}

// The timeline: every step with its state, the current one marked; the finished ones before the last finished one
// fold behind "N earlier steps" unless `open`. Steps are {text, state} with state "done", "doing", "error" or "".
function wvSteps(steps, open) {
  const all = (steps || []).map((s, i) => ({ text: String(s.text || ""), state: s.state || "", i }));
  let cur = all.findIndex((s) => s.state === "doing");
  if (cur < 0) cur = all.findIndex((s) => s.state === "");
  const lastDone = all.map((s) => s.state === "done" || s.state === "error").lastIndexOf(true);
  // the last finished step stays in view, above the current one (a current step before it keeps itself in view)
  const anchor = cur >= 0 && cur < lastDone ? cur : lastDone;
  const fold = open ? 0 : Math.max(0, anchor);
  return {
    folded: fold, total: all.length, current: cur,
    done: all.filter((s) => s.state === "done").length,
    shown: all.slice(fold).map((s) => Object.assign(s, { current: s.i === cur })),
  };
}

// The steps a task chat took, from its history: each tool call is a step, an error marks it, and the last one is
// still going while the task runs.
function wvToolSteps(items, running, label) {
  const tools = (items || []).filter((it) => it && it.type === "tool");
  const name = label || ((it) => String(it.name || ""));
  return tools.map((it, i) => {
    const head = name(it);
    const sum = String(it.summary || "").replace(/\s+/g, " ").trim().slice(0, 140);
    const state = it.is_error ? "error" : running && i === tools.length - 1 ? "doing" : "done";
    return { text: sum ? head + " · " + sum : head, state };
  });
}

// A plan as the plan tool writes it ("[x] done", "[~] doing", "[ ] to do"), as steps.
// What a change to the list did (alice/todos.py _event): "Started #2 · the task", then its times and description, indented.
const TODO_VERB = { Added: _("Added task"), Started: _("Started task"), Completed: _("Completed task"), Removed: _("Removed task"),
  Changed: _("Changed task"), Reopened: _("Reopened task") };
const TODO_TIME = { added: _("Added"), started: _("Started"), completed: _("Completed") };
function todoEvents(text) {
  const out = [];
  for (const line of (text || "").split("\n")) {
    const m = line.match(/^(Added|Started|Completed|Removed|Changed|Reopened) #(\d+) · (.*)$/);
    if (m) out.push({ what: m[1], id: +m[2], text: m[3], times: null, about: [] });
    else if (/^  /.test(line) && out.length) {
      const e = out[out.length - 1];
      if (e.times) e.about.push(line.replace(/^  > /, ""));
      else e.times = line.trim().split(" · ").map((t) => t.match(/^(\w+) (\d\d:\d\d)$/)).filter(Boolean).map((t) => [t[1], t[2]]);
    } else break;  // the list itself begins
  }
  return out;
}
function wvParsePlan(text) {
  const out = [];
  for (const line of String(text || "").split("\n")) {
    const m = line.match(/^\s*\[( |~|x|X)\]\s*(?:#\d+ )?(.*)$/);
    if (m) out.push({ state: /x/i.test(m[1]) ? "done" : m[1] === "~" ? "doing" : "", text: m[2].trim() });
  }
  return out;
}
// What a chat's history says, for its page: its last plan, its first request and its last answer.
function wvFromHistory(items) {
  const list = items || [];
  let plan = [], ask = "", answer = "";
  for (const it of list) {
    if (!it) continue;
    if (it.type === "tool" && it.name === "todo_write" && !it.is_error) {
      const p = wvParsePlan(it.text);
      if (p.length) plan = p;
    } else if (it.type === "user" && !ask && it.text) ask = String(it.text);
    else if (it.type === "assistant" && it.text) answer = String(it.text);
  }
  return { plan, ask, answer };
}
// A task's steps: its plan when it wrote one (what it set out to do), else the tools it ran.
function wvTaskSteps(items, running, label) {
  const plan = wvFromHistory(items).plan;
  if (plan.length) return plan;
  return wvToolSteps((items || []).filter((it) => !(it && it.name === "todo_write")), running, label);
}

// Where a task sits in the list and its neighbours, for "3 of 18" and the arrows.
function wvNav(keys, key) {
  const list = keys || [];
  const i = list.indexOf(key);
  if (i < 0) return { index: 0, total: list.length, prev: null, next: null };
  return { index: i + 1, total: list.length, prev: i > 0 ? list[i - 1] : null, next: i < list.length - 1 ? list[i + 1] : null };
}
// Where a plan stands, counted once for every place that shows it (the chat's sentence, the Plan heading,
// the bar over the composer, the phone): the step being worked on, and how many are done.
function wvPlanAt(items) {
  const list = items || [];
  const n = list.length;
  const done = list.filter((i) => i.state === "done").length;
  const cur = list.find((i) => i.state === "doing") || list.find((i) => i.state !== "done") || null;
  return { n, done, cur, i: cur ? list.indexOf(cur) + 1 : n };
}
// The Plan heading's count: "Step 3 of 5" while a step is open, "All 5 done" after.
function wvPlanCount(items) {
  const p = wvPlanAt(items);
  if (!p.n) return "";
  return p.cur ? _("Step {i} of {n}", { i: p.i, n: p.n }) : _("All {n} done", { n: p.n });
}
// The sentence under a chat's title: what the chat is doing now, from its state and plan. It replaces the summary
// that was taken from the last reply (#1094): a reply can open with anything ("Correction: …"), the state cannot.
function wvChatLine(state, items, needs) {
  const list = items || [];
  const { n, done, cur, i } = wvPlanAt(list);
  if (state === "needs") return needs > 1 ? _("Waiting for your answer to {n} questions.", { n: needs }) : _("Waiting for your answer.");
  if (state === "run") {
    if (n && cur) return _("Working on step {i} of {n}: {step}", { i, n, step: cur.text });
    return _("Working on a reply.");
  }
  if (state === "paused") return _("Stopped partway, {done} of {n} steps done.", { done, n });
  if (state === "done") return n === 1 ? _("Its one step is done.") : _("All {n} steps are done.", { n });
  return _("Idle. Nothing is running.");
}

// A watched pull request in plain words: what its checks say, then what else waits on it.
function wvPrSay(w) {
  const x = w || {};
  const out = [];
  if (x.state === "merged") return _("Merged.");
  if (x.state === "closed") return _("Closed without merging.");
  const failed = x.failed || [], pending = x.pending || [];
  if (x.ci === "failure") out.push(failed.length === 1 ? _("1 job is red: {names}.", { names: failed[0] })
    : _("{n} jobs are red: {names}.", { n: failed.length, names: failed.slice(0, 3).join(", ") }));
  else if (x.ci === "pending") out.push(pending.length === 1 ? _("1 job is still running.") : _("{n} jobs are still running.", { n: pending.length }));
  else if (x.ci === "success") out.push(x.checks === 1 ? _("Its check is green.") : _("All {n} checks are green.", { n: x.checks || 0 }));
  else out.push(_("No checks ran on it."));
  if (x.open_threads > 0) out.push(x.open_threads === 1 ? _("1 review comment is open.") : _("{n} review comments are open.", { n: x.open_threads }));
  if (x.mergeable === false) out.push(_("It has conflicts with its base branch."));
  return out.join(" ");
}
// The one word a pull request shows in a short list.
function wvPrWord(w) {
  const x = w || {};
  if (x.state === "merged") return _("Merged");
  if (x.state === "closed") return _("Closed");
  if (x.mergeable === false) return _("Conflicts");
  return { failure: _("Checks failing"), pending: _("Checks running"), success: _("Checks pass") }[x.ci] || _("No checks");
}
// A project's agents (#1223). The count shows who is at work now, not every agent the project ever made: a finished,
// stopped or replaced agent is no longer running a model. Replaced agents point at the one that took over their job.
const WV_TEAM_ENDED = ["done", "failed", "stopped"];
function wvAgentEnded(m) { return WV_TEAM_ENDED.includes((m || {}).status); }
function wvTeamCounts(members) {
  const c = { working: 0, queued: 0, review: 0, ended: 0, done: 0, failed: 0, stopped: 0, total: 0 };
  for (const m of members || []) {
    c.total++;
    if (wvAgentEnded(m)) {
      c.ended++;
      if (m.status === "done") c.done++;
      else if (m.replaced_by) continue;  // a replaced one's job goes on in its successor
      else if (m.status === "failed") c.failed++;  // crashed or no model answered: not the user's stop (#1283)
      else c.stopped++;
    } else if (m.status === "queued") c.queued++;
    else if (m.status === "review") c.review++;
    else c.working++;
  }
  return c;
}
// "3 working · 1 queued"; with nobody at work, how the agents ended ("4 done · 1 failed · 1 stopped"); "" with no
// agents.
function wvTeamLine(members) {
  const c = wvTeamCounts(members), out = [];
  if (c.working) out.push(_("{n} working", { n: c.working }));
  if (c.review) out.push(_("{n} awaiting review", { n: c.review }));
  if (c.queued) out.push(_("{n} queued", { n: c.queued }));
  if (!out.length) {
    if (c.done) out.push(_("{n} done", { n: c.done }));
    if (c.failed) out.push(_("{n} failed", { n: c.failed }));
    if (c.stopped) out.push(_("{n} stopped", { n: c.stopped }));
  }
  return out.join(" · ");
}
// The agents in the order a page lists them: those still in play, then the ended ones (shown folded, muted).
function wvTeamGroups(members) {
  const live = [], ended = [];
  for (const m of members || []) (wvAgentEnded(m) ? ended : live).push(m);
  return { live, ended };
}
// The model an agent runs on, short: "glm-5.3", "claude-opus-4-5"; "" when it was left to auto and not picked yet.
function wvAgentModel(m) {
  const x = m || {};
  if (x.picked) return String(x.picked).split(" · ").pop().trim();
  const ref = String(x.model || "").trim();
  if (!ref || ref === "auto") return "";
  return ref.split(":").pop().split("/").pop();
}
// Why an ended agent ended, in a few words; "" for one still in play.
function wvAgentEnd(m) {
  const x = m || {};
  if (x.replaced_by) return _("replaced by {name}", { name: x.replaced_by });
  return { done: _("Done"), failed: _("Failed"), stopped: _("Stopped") }[x.status] || "";
}
// The team as timeline steps for a task page: agents still in play first, then the ended ones with why they ended.
// stateOf maps an agent's status to the timeline's state key.
function wvTeamSteps(members, stateOf) {
  const { live, ended } = wvTeamGroups(members);
  return [...live, ...ended].map((m) => ({
    text: [m.name || m.role || _("Agent"), wvAgentModel(m), wvAgentEnd(m), m.task || ""].filter(Boolean).join(" · "),
    state: stateOf(m.status),
  }));
}
// "Continue with another model" on a stopped task (#1225): the models that can take it over, from /api/models/all for
// that task's chat. Only ones that answer now (the task usually stopped because its model didn't); the one it stopped on
// is marked, so the pick reads as the same task changing model.
function wvResumeChoices(all, max = 12) {
  const x = all || {};
  const now = x.pinned || (x.brain || [])[0] || "";
  const out = [];
  for (const p of x.providers || []) {
    if (!p.enabled || p.hidden) continue;
    for (const m of p.models || []) {
      if (m.hidden || m.twin || m.chat === false || m.main === false || m.ok === false) continue;
      out.push({ ref: m.ref, provider: p.label || p.name || "", now: m.ref === now });
    }
  }
  return out.slice(0, max);
}
// The label under a message sent while ALICE works (#1397): each one only after its event really happened. queued: the
// app holds it for the running turn; delivered: it went into the conversation the model is sent; read: a model answer
// that included it came back; dropped: the work stopped before it was taken in. None of them means it was acted on.
const WV_RECEIPTS = {
  queued: () => _("Queued"),
  delivered: () => _("Delivered"),
  read: () => _("Read"),
  dropped: () => _("Not delivered: the work stopped first"),
};
function wvReceiptText(state) { return WV_RECEIPTS[state] ? WV_RECEIPTS[state]() : ""; }
// A receipt never goes back: a late "delivered" arriving after "read" leaves "read".
const WV_RECEIPT_RANK = { queued: 1, delivered: 2, read: 3, dropped: 3 };
function wvReceiptNext(now, next) { return (WV_RECEIPT_RANK[next] || 0) > (WV_RECEIPT_RANK[now] || 0) ? next : now; }
/* pure:end */

// Put or update the label on a message's bubble, on both screens: the bubble is found by its receipt id, or, for a
// message just drawn, as the newest one with that text and no id yet (it takes the id then).
function wvMarkReceipt(rids, state, text) {
  const ids = (Array.isArray(rids) ? rids : [rids]).filter(Boolean).map(String);
  if (!ids.length || !wvReceiptText(state)) return;
  let row = null;
  for (const id of ids) row = row || document.querySelector(`[data-rid~="${CSS.escape(id)}"]`);
  if (!row && text !== undefined) {
    const fresh = [...document.querySelectorAll(".turn-user, .u")].filter((r) => r.dataset.say === String(text) && !r.dataset.rid);
    row = fresh[fresh.length - 1] || null;
    if (row) row.dataset.rid = ids.join(" ");
  }
  if (!row) return;
  let tag = row.querySelector(":scope > .wv-receipt");
  if (!tag) { tag = document.createElement("span"); tag.className = "wv-receipt"; row.appendChild(tag); }
  const st = wvReceiptNext(tag.dataset.state || "", state);
  tag.dataset.state = st;
  tag.textContent = wvReceiptText(st);
}

// The menu itself, the same on the desktop task page (side.js) and the phone's (dm-work.js): a pick pins the model on
// the task's own chat, as its model menu would, then the task continues in that same chat: no second task (#1225).
async function wvResumeWithModel(anchor, sid, done) {
  const all = await api("/api/models/all?sid=" + encodeURIComponent(sid));
  const rows = wvResumeChoices(all);
  openMenu(anchor, (m) => {
    m.appendChild(el("div", "menu-title", _("Continue with")));
    if (!rows.length) menuItem(m, null, _("No model can take it over right now"), _("Add a key or an account in Settings"), () => {});
    for (const x of rows) {
      menuItem(m, null, shortModel(x.ref), x.now ? _("It stopped on this one") : x.provider, () => wvResumeOn(sid, x.ref, done), x.now);
    }
  }, "right", true);
}
async function wvResumeOn(sid, ref, done) {
  const r = await api("/api/model", { role: "brain", ref, sid });
  if (!r || r.ok === false) return toast((r && r.error) || _("Could not change the model"));
  const x = await api("/api/send", { text: _("Continue"), sid });
  if (!x || !x.ok) return toast((x && x.error) || _("Could not send"));
  toast(_("Continuing with {model}", { model: shortModel(ref) }));
  if (done) done();
}
