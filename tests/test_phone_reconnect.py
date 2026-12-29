"""When the phone's event stream opens again after it was cut, the open chat is read again (#1294): a reply that
finished while the phone was offline shows up without waiting for the next message, and a reply still streaming goes
on at the end of the chat that was drawn again.

The page code runs in Node with connect, reconcile and the delta handler cut out of m.js and stand-ins for the rest."""

from __future__ import annotations

import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest

STATIC = Path(__file__).resolve().parents[1] / "alice" / "app" / "static"

needs_node = pytest.mark.skipif(shutil.which("node") is None, reason="needs node")


def _function(src: str, name: str) -> str:
    m = re.search(rf"^(?:async )?function {name}\(.*?\) {{\n.*?^}}\n", src, re.M | re.S)
    assert m, name
    return m.group(0)


_STUBS = r"""
const calls = [];
const S = { sid: "A", chatBuilt: true, busy: true, cur: null, pending: new Map() };
let es = null;
const sources = [];
global.EventSource = { OPEN: 1, CLOSED: 2 };
global.AliceBackend = { events: () => { const s = { readyState: 0, close() {} }; sources.push(s); return s; }, outbox: null };
global.setOnline = global.setStream = global.streamHeard = () => {};
const STREAM = {};
global.loadWorkflows = () => {};
global.stateUrl = () => "/api/state?sid=" + S.sid;
global.api = async (path) => { calls.push(["api", path]); return { session: S.sid, busy: false }; };
global.applyStatus = (st) => { S.busy = !!st.busy; calls.push(["applyStatus", st.busy]); };
global.finishSteps = () => calls.push(["finishSteps"]);
global.loadHistory = async () => { calls.push(["loadHistory", S.sid]); };
const settle = () => new Promise((r) => setTimeout(r, 10));
"""


def _run(tmp_path: Path, code: str, main: str) -> list:
    js = tmp_path / "case.js"
    js.write_text(_STUBS + code + "\n(async () => {\n" + main + "\nconsole.log(JSON.stringify(calls));\n})()"
                  ".catch((e) => { console.error(e); process.exit(1); });\n", encoding="utf-8")
    p = subprocess.run(["node", str(js)], capture_output=True, text=True, encoding="utf-8", timeout=60)
    assert p.returncode == 0, p.stderr[-1500:]
    return json.loads(p.stdout)


def _connect_code() -> str:
    src = (STATIC / "m.js").read_text(encoding="utf-8")
    cut = re.search(r"^let esCut = false;\n", src, re.M)
    code = cut.group(0) if cut else ""
    if re.search(r"^async function reconcile\(", src, re.M):
        code += _function(src, "reconcile")
    return code + _function(src, "connect")


@needs_node
def test_the_first_open_reads_nothing_again(tmp_path):
    calls = _run(tmp_path, _connect_code(), "connect(); sources[0].onopen(); await settle();")
    assert ["loadHistory", "A"] not in calls


@needs_node
def test_reopening_after_a_cut_reads_the_open_chat_and_its_state(tmp_path):
    calls = _run(tmp_path, _connect_code(), """
connect(); sources[0].onopen(); await settle();
sources[0].onerror();            // the stream is cut (the phone went offline)...
sources[0].onopen(); await settle();  // ...and opens again
sources[0].onopen(); await settle();  // a second open with no cut in between reads nothing more
""")
    assert calls.count(["loadHistory", "A"]) == 1
    assert ["api", "/api/state?sid=A"] in calls and ["finishSteps"] in calls  # the turn ended while it was cut


@needs_node
def test_a_reply_still_streaming_goes_on_after_the_chat_was_drawn_again(tmp_path):
    src = (STATIC / "m.js").read_text(encoding="utf-8")
    delta = re.search(r"^  delta: \(ev\) => \{\n.*?^  \},\n", src, re.M | re.S)
    assert delta
    code = r"""
const list = [];
const el = () => ({ isConnected: true, textContent: "", set innerHTML(v) { this.textContent = v; } });
global.addNode = (n) => { list.push(n); return n; };
global.showTyping = () => {}; global.closeSteps = () => {};
global.md = (t) => t;
global.stick = () => {};
global.requestAnimationFrame = (f) => { setTimeout(f, 0); return 1; };
function renderCur(c) { c.raf = 0; if (S.cur !== c) return; c.el.innerHTML = c.text; }
const handlers = {
""" + delta.group(0) + "};\n"
    calls = _run(tmp_path, code, """
handlers.delta({ text: "Hello " }); await settle();
list.forEach((n) => { n.isConnected = false; }); list.length = 0;  // the chat was drawn again from its history
handlers.delta({ text: "world" }); await settle();
calls.push(["shown", list.length, list.length ? list[0].textContent : ""]);
""")
    assert calls[-1] == ["shown", 1, "Hello world"]
