"""The desktop window: a key pressed twice acts once, and an answer that comes late lands where it was asked for."""

from __future__ import annotations

import re

from tests.test_slash_commands_pages import _function, _run, _src, needs_node
from tests.test_window_keeps_what_you_wrote import _BOX, _GOING, _box

pytestmark = needs_node


def test_enter_twice_sends_once_and_keeps_what_was_typed_meanwhile(tmp_path):
    code = _box(("app.js", "leaveChat"), ("app.js", "takeDraft"), ("app.js", "sentOut"), ("ui.js", "submit"),
                ("ui.js", "sendMessage"), ("ui.js", "flushQueue"))
    out = _run(tmp_path, code.replace("const api =", "let api =") + _GOING, """
input.value = "hello";
api = (path, body) => { calls.push([path, body.text]); return wait(); };
const one = submit(), two = submit(); await tick();
input.value += " and more"; const three = submit(); await tick();
answer({ ok: true }); await one; await two; await three;
calls.push(["left", input.value]);
const next = submit(); await tick(); answer({ ok: true }); await next;
""")
    assert [c for c in out if c[0] == "/api/send"] == [["/api/send", "hello"], ["/api/send", "and more"]]
    assert ["left", "and more"] in out


def test_words_typed_while_a_command_runs_stay(tmp_path):
    code = _box(("ui.js", "submit"), ("ui.js", "sendMessage"))
    out = _run(tmp_path, code.replace("const api =", "let api =") + _GOING.replace("runCommand = async () => false",
               "runCommand = async () => (await wait()).ok"), """
input.value = "/compact";
const going = submit(); await tick();
input.value = "my next words"; answer({ ok: true }); await going;
calls.push(["left", input.value]);
input.value = "/help"; const two = submit(); await tick(); answer({ ok: true }); await two;
calls.push(["left", input.value]);
""")
    assert [c for c in out if c[0] == "left"] == [["left", "my next words"], ["left", ""]]


# the edit box of one message: just enough of the elements it builds
_EDIT = r"""
const made = [];
const el = (tag, cls, text) => {
  const n = { tag, textContent: text || "", value: "", style: {}, disabled: false, on: {}, scrollHeight: 0,
    classList: { add() {}, remove() {} }, addEventListener(t, f) { this.on[t] = f; }, setAttribute() {}, setSelectionRange() {},
    append() {}, appendChild() {}, focus() {}, remove() {}, querySelector: () => null };
  made.push(n);
  return n;
};
const _ = (t) => t;
const resendFrom = async (mi, text) => { calls.push(["resend", mi, text]); await new Promise((r) => setImmediate(r)); return true; };
"""


def test_enter_twice_in_the_edit_box_rewinds_once(tmp_path):
    out = _run(tmp_path, _EDIT + _function(_src("app.js"), "editInline"), """
editInline(el("div"), "old words", 3);
const ta = made.find((n) => n.tag === "textarea");
const press = () => ta.on.keydown({ key: "Enter", preventDefault() {} });
press(); press();
await new Promise((r) => setImmediate(r));
""")
    assert len([c for c in out if c[0] == "resend"]) == 1


# the server answers when the case says so, and another chat is opened meanwhile
_LATE = r"""
let answer, CONFIRM = () => {};
const api = (path, body) => { calls.push([path, body && body.mi]); return new Promise((ok) => { answer = ok; }); };
const confirmDialog = async () => { CONFIRM(); return true; };
const renderHistory = () => calls.push(["drawn over", S.status.session]);
const applyStatus = () => {}, refreshChanges = () => {}, stop = () => {}, loadWorkflows = () => {};
const loadCloudHistory = () => {}, submit = async (t) => calls.push(["sent", t, S.status.session]);
const refreshStatus = async () => {};
const tick = () => new Promise((ok) => setImmediate(ok));
"""


def _late(tmp_path, main: str) -> list:
    code = _BOX.replace("const calls = [];\n", "").replace("const api =", "const unused =") + _LATE
    code += "\n".join(_function(_src("app.js"), n) for n in ("rewindTo", "resendFrom", "loadHistory"))
    return _run(tmp_path, code, main)


def test_a_late_history_or_rewind_is_not_drawn_over_another_chat(tmp_path):
    out = _late(tmp_path, """
const ok = { ok: true, history: [], restored: [] };
for (const [ask, reply] of [[() => loadHistory(), []], [() => rewindTo(1, false), ok]]) {
  S.status.session = "a";
  const going = ask(); await tick();
  S.status.session = "b"; answer(reply); await going;
  S.status.session = "a";
  const again = ask(); await tick(); answer(reply); await again;
}
S.status.session = "a"; CONFIRM = () => { S.status.session = "b"; };
await rewindTo(7, false);
""")
    assert [c for c in out if c[0] == "drawn over"] == [["drawn over", "a"]] * 2
    assert ["/api/rewind", 7] not in out  # the other chat is in front by then: it is not the one to rewind


def test_an_edited_message_is_not_sent_into_another_chat(tmp_path):
    out = _late(tmp_path, """
S.status.session = "a";
const going = resendFrom(1, "edited words"); await tick();
S.status.session = "b"; answer({ ok: true, history: [] }); await going;
calls.push(["waits", DRAFTS.a && DRAFTS.a.text, input.value]);
""")
    assert not [c for c in out if c[0] in ("sent", "drawn over")]
    assert ["waits", "edited words", ""] in out


def test_a_sent_task_reply_leaves_another_tasks_draft(tmp_path):
    tell = re.search(r"^  const tell = async .*?^  };\n", _src("lumiere.js"), re.M | re.S)
    assert tell
    out = _run(tmp_path, r"""
const _ = (t) => t, toast = () => {}, luWorkSoon = () => {}, attachBusy = () => false, attachPayload = (f) => f.slice();
let answer;
const api = () => new Promise((ok) => { answer = ok; });
const send = { dataset: {} }, reply = { value: "" }, fit = () => {}, drawFiles = () => {};
const LUM = { pageTask: "w:1", replyTo: "w:1", replyFiles: [], drafts: {} };
const open = (key) => {
  LUM.drafts[LUM.replyTo] = { text: reply.value, files: LUM.replyFiles };
  const was = LUM.drafts[key] || { text: "", files: [] };
  LUM.pageTask = LUM.replyTo = key; LUM.replyFiles = was.files; reply.value = was.text;
};
const box = () => [reply.value, LUM.replyFiles.map((f) => f.name).join()];
""" + tell.group(0), """
reply.value = "for one"; LUM.replyFiles = [{ name: "f" }];
let going = tell({ id: "1" }, "for one", LUM.replyFiles);
open("w:2"); reply.value = "half for two"; LUM.replyFiles.push({ name: "g" });
answer({ ok: true }); await going;
calls.push(["two", ...box()]);
open("w:1"); calls.push(["one", ...box()]);
reply.value = "again"; going = tell({ id: "1" }, "again", LUM.replyFiles);
reply.value = "again and more"; LUM.replyFiles.push({ name: "h" });
answer({ ok: true }); await going;
calls.push(["same", ...box()]);
""")
    assert ["two", "half for two", "g"] in out and ["one", "", ""] in out
    assert ["same", "and more", "h"] in out


def test_the_way_to_the_main_chat_loses_to_a_later_click(tmp_path):
    code = _BOX.replace("const calls = [];\n", "").replace("const api =", "const unused =") + r"""
const app = { dataset: { sec: "chat" } };
S.proj = null;
const OPENING = { clicks: 0, from: null };
const LUM = { main: "m" };
const waiting = [];
const api = (path, body) => new Promise((ok) => waiting.push({ id: body && body.id, ok }));
const answer = (i) => waiting[i].ok({ ok: true, session: waiting[i].id, history: [] });
const applyStatus = () => {}, renderHistory = () => calls.push(["drawn", S.status.session]), markSection = () => {};
const refreshChanges = () => {}, closeSideOnMobile = () => {}, showChat = () => {}, luMarkMain = () => {};
"""
    code += "\n".join(_function(_src(f), n) for f, n in (("app.js", "leaveChat"), ("app.js", "takeDraft"),
                                                         ("app.js", "opening"), ("app.js", "resume"), ("lumiere.js", "luGoMain")))
    out = _run(tmp_path, code.replace("if (!S.busy) flushQueue();", ""), """
S.status.session = "a";
const one = luGoMain(), two = resume("b");
answer(1); await two; answer(0); await one;
calls.push(["shown", S.status.session]);
const three = resume("c"), four = luGoMain();
answer(3); await four; answer(2); await three;
calls.push(["shown", S.status.session]);
""")
    assert out == [["drawn", "b"], ["shown", "b"], ["drawn", "m"], ["shown", "m"]]


def test_clear_puts_a_queued_message_back_into_the_box_unsent(tmp_path):
    code = _box(*(("app.js", n) for n in ("leaveChat", "takeDraft", "clearChat_")),
                ("ui.js", "queueBack"), ("ui.js", "flushQueue"))
    out = _run(tmp_path, code + r"""
S.proj = null; input.focus = () => {};
const markSection = () => {}, clearChat = () => {}, applyStatus = () => {}, loadSessions = () => {}, refreshChanges = () => {};
""", """
S.queue = [{ text: "next", images: ["pic"] }]; input.value = "/clear";
await clearChat_();
calls.push(["box", input.value, S.attachments.join(), S.queue.length]);
""")
    assert ["box", "next", "pic", 0] in out
    assert not [c for c in out if c[0] == "/api/send"]
