"""A second Enter or click while the first is still on its way must not send the message or make the task again."""

from __future__ import annotations

import shutil
import subprocess

import pytest

from alice.app.server import STATIC

pytestmark = pytest.mark.skipif(shutil.which("node") is None, reason="node isn't installed")

# Enough of a page: every element takes anything and remembers its listeners.
PAGE = """
const fs = require("fs"), vm = require("vm"), assert = require("assert");
const made = [], calls = [];
function node(tag, cls, text) {
  const n = { tag, textContent: text || "", value: "", style: {}, dataset: {}, on: {}, hidden: false, disabled: false,
    classList: { add() {}, remove() {}, contains: () => false },
    addEventListener(t, f) { this.on[t] = f; }, append() {}, appendChild() {}, replaceChildren() {}, remove() {}, focus() {},
    querySelector: () => null };
  made.push(n);
  return n;
}
const found = {};
const ctx = { console, setTimeout: () => 0, setInterval: () => 0, clearTimeout() {}, encodeURIComponent,
  _: (s) => s, el: node, window: { addEventListener() {} }, mdHtml: (s) => s,
  EventSource: class { close() {} },
  document: { querySelector: (s) => (found[s] = found[s] || Object.assign(node("div"), { content: "t" })),
    getElementById: (s) => node("a"), createElement: (t) => node(t), addEventListener() {} } };
vm.createContext(ctx);
const load = (name) => vm.runInContext(fs.readFileSync(process.argv[1] + "/" + name, "utf8"), ctx, { filename: name });
const flush = () => new Promise((ok) => setImmediate(ok));
"""


def run(script: str) -> None:
    code = PAGE + f"(async () => {{ {script} }})().catch((e) => {{ console.error(e); process.exit(1); }});"
    r = subprocess.run(["node", "-e", code, str(STATIC)], capture_output=True, text=True, encoding="utf-8", timeout=60)
    assert r.returncode == 0, r.stderr[-3000:]


def test_the_quick_bar_sends_a_message_once():
    run("""
    ctx.fetch = async (path) => { calls.push(path); return { json: async () => ({ ok: true }) }; };
    load("quick.js");
    await flush();
    found["#q"].value = "hello";
    ctx.send(); ctx.send();
    for (let i = 0; i < 5; i++) await flush();
    assert.strictEqual(calls.filter((p) => p === "/api/send").length, 1);
    assert.strictEqual(found["#q"].value, "");
    found["#q"].value = "again";
    await ctx.send();
    assert.strictEqual(calls.filter((p) => p === "/api/send").length, 2);
    """)


def test_two_clicks_on_create_make_one_task():
    run("""
    Object.assign(ctx, { api: async (path) => { calls.push(path); await flush(); return { ok: false, error: "no" }; },
      $: () => null, app: { dataset: {} }, ALICE_WEB: false, toast() {}, closeDialog() {}, field: () => node("div"),
      txt: () => node("input"), sel: () => node("select"), setRow: () => node("div"), switchEl: () => node("button"),
      pcOnly() {}, showDialog: (f) => f(node("div")) });
    load("tasks.js");
    ctx.taskDialog({ name: "n", responsibility: "r" });
    const save = made.find((n) => n.tag === "button" && n.textContent === "Create");
    const click = () => { if (!save.disabled) save.on.click(); };
    click(); click();
    for (let i = 0; i < 5; i++) await flush();
    assert.strictEqual(calls.length, 1);
    assert.strictEqual(save.disabled, false);  // after an error it can be pressed again
    """)


def test_a_new_chat_that_could_not_be_opened_keeps_what_is_shown():
    run("""
    let key, ok = false;
    ctx.document.addEventListener = (t, f) => { if (t === "keydown") key = f; };
    ctx.fetch = async (path) => ({ json: async () => (path === "/api/new" ? { ok, error: "busy" } : {}) });
    load("quick.js");
    await flush();
    const out = found["#out"], press = async () => {
      key({ key: "n", ctrlKey: true, preventDefault() {} });
      for (let i = 0; i < 5; i++) await flush();
    };
    out.innerHTML = "the answer"; out.hidden = false;
    await press();
    assert.strictEqual(out.innerHTML, "the answer");
    assert.strictEqual(made.filter((n) => n.textContent === "busy").length, 1);
    ok = true;
    await press();
    assert.strictEqual(out.innerHTML, "");
    """)
