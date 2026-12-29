"""The phone page keeps what it knew, sends an answer once and loses no message."""

from __future__ import annotations

import json
import subprocess

import pytest

from tests.test_phone_live_stream import NODE, PAGE

WORLD = r"""
const { phone } = require(%s);
const eq = (a, b, why) => { if (JSON.stringify(a) !== JSON.stringify(b)) throw new Error((why || "") + ": " + JSON.stringify(a) + " is not " + JSON.stringify(b)); };
let down = false, state = { session: "A", busy: false, main: "A" };
const routes = {};
const answer = (m, path, body) => {
  if (down) return "down";
  for (const k of Object.keys(routes).sort((a, b) => b.length - a.length)) if (path.startsWith(k)) return typeof routes[k] === "function" ? routes[k](body) : routes[k];
  if (path.startsWith("/api/state")) return state;
  if (path.startsWith("/api/history")) return [];
  return { ok: true };
};
(async () => {
  const p = await phone({ answer, place: "" });
  const es = () => p.streams[p.streams.length - 1];
  const open = async () => { es().readyState = 1; es().onopen && es().onopen(); await p.settle(); };
  const say = async (ev) => { es().onmessage({ data: JSON.stringify(ev) }); await p.settle(); };
  const sent = (path) => p.asked.filter((a) => a[1] === path).map((a) => a[2]);
  const team = { id: "p1", title: "T", status: "running", members: [], questions: [{ id: "q1", text: "Which one?" }] };
  routes["/api/projects"] = [{ id: "p1", title: "T", questions: 1, members: [] }];
  routes["/api/project?id=p1"] = team;
  %s
  process.exit(0);
})().catch((e) => { console.error(e); process.exit(1); });
"""


def page(script: str) -> None:
    if NODE is None:
        pytest.skip("node is not installed")
    r = subprocess.run([NODE, "-e", WORLD % (json.dumps(str(PAGE)), script)], capture_output=True, text=True, encoding="utf-8", timeout=60)
    assert r.returncode == 0, r.stderr[-3000:]


def test_waiting_questions_stay_while_the_computer_is_out_of_reach():
    page(r"""
      await open();
      await p.win.loadProjects(); await p.settle();
      eq(p.$("#projBadge").hidden, false);
      down = true;
      await p.win.loadProjects(); await p.settle();
      eq([p.$("#projBadge").hidden, p.eval("S.projects.length")], [false, 1]);
    """)


def test_an_answer_to_a_project_question_goes_out_once():
    page(r"""
      await open();
      let done; routes["/api/project/action"] = () => new Promise((r) => { done = r; });
      p.eval('show("proj"); openProject({ id: "p1", title: "T" })'); await p.settle();
      const send = async (box, text) => { box.querySelector("input").value = text; await p.tap("Send", box); };
      await send(p.$(".ask"), "this"); await send(p.$(".ask"), "this");
      eq(sent("/api/project/action").length, 1, "tapped twice");
      p.eval("STACK.proj[STACK.proj.length - 1].refresh()"); await p.settle();
      await send(p.$(".ask"), "this");
      eq(sent("/api/project/action").length, 1, "drawn again meanwhile");
      done({ ok: false, error: "no" }); await p.settle();
      await send(p.$(".ask"), "this");
      eq(sent("/api/project/action").length, 2, "refused: it can be sent again");
      done({ ok: true }); await p.settle();
      await send(p.$(".ask"), "this");
      eq(sent("/api/project/action").length, 2, "taken");
    """)


def test_the_waiting_screen_sends_an_answer_once():
    page(r"""
      await open();
      await p.win.loadProjects(); await p.settle();
      let done; routes["/api/project/action"] = () => new Promise((r) => { done = r; });
      p.eval('show("bell"); DM.tasksTab = "pending"; renderBell()'); await p.settle();
      const box = p.$(".ask2");
      box.querySelector("input").value = "this";
      await p.tap("Send", box); await p.tap("Send", box);
      eq(sent("/api/project/action").length, 1);
      done({ ok: false, error: "no" }); await p.settle();
      await p.tap("Send", box);
      eq(sent("/api/project/action").length, 2, "refused: it can be sent again");
    """)


def test_an_agents_page_that_did_not_load_says_so_and_can_be_tried_again():
    page(r"""
      await open();
      routes["/api/project?id=p1&member=bob"] = { ok: false, error: "no way through" };
      p.eval('show("proj"); openMember({ id: "p1", title: "T" }, { name: "bob" })'); await p.settle();
      const text = () => p.$("#v-proj").textContent;
      eq(text().includes("no way through"), true, "the error");
      routes["/api/project?id=p1&member=bob"] = { id: "p1", member: { name: "bob", task: "count them", history: [] } };
      await p.tap("Try again", p.$("#v-proj"));
      eq([text().includes("count them"), text().includes("no way through")], [true, false]);
      routes["/api/project?id=p1&member=bob"] = { ok: false, error: "gone again" };
      p.eval("STACK.proj[STACK.proj.length - 1].refresh()"); await p.settle();
      eq([text().includes("count them"), text().includes("gone again")], [true, false], "what was read stays");
    """)


def test_a_message_waiting_for_a_deleted_chat_comes_back_unsent():
    page(r"""
      await open(); await say({ type: "status", session: "A" });
      const box = p.$("#q");
      const drop = async (id) => {
        p.eval(`sessionMenu({ id: "${id}", title: "t" })`); await p.settle();
        await p.tap("Delete", p.$("#sheet")); await p.tap("Delete", p.$("#sheet"));
      };
      const sendFrom = async (sid, text) => {
        p.eval(`setSid("${sid}")`);
        let done; routes["/api/send"] = () => new Promise((r) => { done = r; });
        box.value = text; p.$("#go").click(); await p.settle();
        return async () => { done({ ok: false, error: "no" }); await p.settle(); };
      };
      const refuse = await sendFrom("A", "keep me");
      p.eval('setSid("B")'); await refuse();
      eq(box.value, "");
      await drop("A");
      eq([box.value, sent("/api/send").length], ["keep me", 1]);
      box.value = "";
      const late = await sendFrom("C", "and me");
      p.eval('setSid("B")'); await drop("C"); await late();
      eq([box.value, sent("/api/send").length], ["and me", 2], "refused after its chat was deleted");
    """)


def test_a_question_answered_while_the_stream_was_cut_leaves_the_phone():
    page(r"""
      await open(); await say({ type: "status", session: "A" });
      await say({ type: "ask_choice", id: "c1", sid: "A", question: "Which?", options: ["one"] });
      await say({ type: "ask_choice", id: "c2", sid: "A", question: "And?", options: ["two"] });
      state = { ...state, pending: [{ type: "ask_choice", id: "c2", sid: "A", question: "And?", options: ["two"] }] };
      es().onerror(); await open();
      eq(p.eval("[...S.pending.keys()]"), ["c2"]);
    """)


QUICK = r"""
const fs = require("fs"), path = require("path"), { page } = require(%s);
const STATIC = path.join(__dirname_, "..", "alice", "app", "static");
(async () => {
  let es;
  const p = page(fs.readFileSync(path.join(STATIC, "quick.html"), "utf8").replace("{{TOKEN}}", "t").replace("{{I18N}}", "{}"), {
    fetch: async () => new Response("{}"), EventSource: class { constructor() { es = this; } close() {} static get CLOSED() { return 2; } } });
  for (const f of ["i18n.js", "marked.min.js", "purify.min.js", "md.js", "attach.js", "quick.js"]) p.run(path.join(STATIC, f));
  await p.settle();
  const say = (ev) => es.onmessage({ data: JSON.stringify(ev) });
  const ask = (id) => ({ type: "ask_choice", id, sid: "A", question: id + "?", options: ["one"] });
  say({ type: "status", session: "A", busy: false, pending: [] });
  say({ type: "busy", sid: "A", value: true }); say(ask("c1"));
  es.readyState = 0; es.onerror(); es.onopen();
  say({ type: "status", session: "A", busy: false, pending: [ask("c2"), { ...ask("c3"), sid: "B" }] });
  const got = [p.eval("busy"), p.doc.querySelectorAll(".perm").map((n) => n.id)];
  if (JSON.stringify(got) !== JSON.stringify([false, ["perm-c2"]])) throw new Error(JSON.stringify(got));
  process.exit(0);
})().catch((e) => { console.error(e); process.exit(1); });
"""


def test_the_quick_bar_reads_its_state_again_after_the_stream_was_cut():
    if NODE is None:
        pytest.skip("node is not installed")
    code = (QUICK % json.dumps(str(PAGE.with_name("page_dom.js")))).replace("__dirname_", json.dumps(str(PAGE.parent)))
    r = subprocess.run([NODE, "-e", code], capture_output=True, text=True, encoding="utf-8", timeout=60)
    assert r.returncode == 0, r.stderr[-3000:]
