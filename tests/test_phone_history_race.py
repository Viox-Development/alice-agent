"""The phone never shows one chat's messages under another chat's name (#1291): a slow history answer for a chat
that is no longer open, or that a newer read already replaced, is dropped before it touches the page.

The page code runs in Node with loadHistory cut out of m.js and small stand-ins for the rest."""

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


_HARNESS = r"""
const S = { sid: "A" };
let allHistoryItems = [], historyRenderCount = 80;
const rendered = [];
const pending = {};
global.api = (path) => new Promise((resolve) => {
  const sid = decodeURIComponent(path.split("sid=")[1]);
  (pending[sid] = pending[sid] || []).push(resolve);
});
global.renderHistoryBatch = (items) => rendered.push([S.sid, items.map((i) => i.text).join("|")]);
global.drawQueued = async () => {};
global.$ = () => null; global.echoAgain = () => {};
global.stick = () => rendered.push(["stick", S.sid]);
const settle = () => new Promise((r) => setImmediate(r));
"""


def _run(tmp_path: Path, main: str) -> list:
    src = (STATIC / "m.js").read_text(encoding="utf-8")
    gen = re.search(r"^let historyGen = 0.*;\n", src, re.M)
    code = _HARNESS + (gen.group(0) if gen else "") + _function(src, "loadHistory")
    js = tmp_path / "case.js"
    js.write_text(code + "\n(async () => {\n" + main + "\nconsole.log(JSON.stringify(rendered));\n})()"
                  ".catch((e) => { console.error(e); process.exit(1); });\n", encoding="utf-8")
    p = subprocess.run(["node", str(js)], capture_output=True, text=True, encoding="utf-8", timeout=60)
    assert p.returncode == 0, p.stderr[-1500:]
    return json.loads(p.stdout)


@needs_node
def test_a_late_answer_for_the_chat_left_behind_is_dropped(tmp_path):
    rendered = _run(tmp_path, """
const a = loadHistory();
S.sid = "B";
const b = loadHistory();
pending.B[0]([{ text: "B text" }]); await b;
pending.A[0]([{ text: "A text" }]); await a; await settle();
""")
    assert [r for r in rendered if r[0] != "stick"] == [["B", "B text"]]


@needs_node
def test_two_reads_of_the_same_chat_keep_the_newer_answer(tmp_path):
    rendered = _run(tmp_path, """
const first = loadHistory();
const second = loadHistory();
pending.A[1]([{ text: "new" }]); await second;
pending.A[0]([{ text: "old" }]); await first; await settle();
""")
    assert [r for r in rendered if r[0] != "stick"] == [["A", "new"]]


@needs_node
def test_one_read_still_draws_the_chat(tmp_path):
    rendered = _run(tmp_path, """
const p = loadHistory();
pending.A[0]({ messages: [{ text: "hi" }] }); await p;
""")
    assert rendered == [["A", "hi"], ["stick", "A"]]
