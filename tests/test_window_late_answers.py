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
