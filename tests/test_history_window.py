"""The desktop chat draws only the last part of a long chat (#1175).

Every row of a chat stayed in the page: Hayat's main chat (525 rows, about 26,000 elements) kept the window's renderer
at ~380 MB. Drawing the last 120 history items brought it to ~220 MB; "Load earlier messages" draws 120 more and keeps
the reader where they were. The phone already did the same (m.js, 80 items).

The page code runs in Node with app.js's own functions cut out and small stand-ins for the rest.
"""

from __future__ import annotations

import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest

STATIC = Path(__file__).resolve().parents[1] / "alice" / "app" / "static"

needs_node = pytest.mark.skipif(shutil.which("node") is None, reason="needs node")


def _app() -> str:
    return (STATIC / "app.js").read_text(encoding="utf-8")


def _function(src: str, name: str) -> str:
    m = re.search(rf"^function {name}\(.*?\) {{\n.*?^}}\n", src, re.M | re.S)
    assert m, name
    return m.group(0)


def _const(src: str, name: str) -> str:
    m = re.search(rf"^const {name} = .*?;\n", src, re.M)
    assert m, name
    return m.group(0)


_STUBS = r"""
const calls = [];
global._ = (s, v) => s.replace(/\{(\w+)\}/g, (m, k) => (v && k in v ? String(v[k]) : m));
const S = { busy: false };
const rows = [];
const list = { appendChild: (n) => rows.push(n) };
const scroller = { scrollTop: 0, scrollHeight: 0, clientHeight: 500 };
function el(tag, cls, text) {
  const n = { tag, className: cls, textContent: text, handlers: {} };
  n.addEventListener = (ev, fn) => { n.handlers[ev] = fn; };
  return n;
}
function add(n) { rows.push(n); scroller.scrollHeight += 100; return n; }
function clearChat() { rows.length = 0; scroller.scrollHeight = 0; }
function addUser(text) { return add({ user: text }); }
function addAiStatic(text) { add({ ai: text }); }
function addNote(text) { add({ note: text }); }
function remember() {}
function showReactions() {}
function finishTool() {}
function toolRow(id, name) { return add({ tool: name }); }
function cardNode() { return null; }
function setEmpty(v) { calls.push(["empty", v]); }
function markFinals() {}
function collapseSteps() {}
function toBottom() { scroller.scrollTop = scroller.scrollHeight - scroller.clientHeight; }
function updateJump() {}
function toast(t) { calls.push(["toast", t]); }
let served = null;  // what /api/history answers; null: the chat as it was drawn
let api = async (path) => { calls.push(["api", path]); return served === null ? HIST.items : served; };
global.setTimeout = (fn) => fn();
function chat(turns, tools) {  // turns of: a user message, `tools` tool rows, a reply
  const out = [];
  for (let t = 0; t < turns; t++) {
    out.push({ type: "user", text: "u" + t });
    for (let k = 0; k < tools; k++) out.push({ type: "tool", name: "t" + t + "." + k });
    out.push({ type: "assistant", text: "a" + t });
  }
  return out;
}
const firstText = () => { const r = rows.find((x) => !x.tag); return r && (r.user || r.ai || r.tool); };
const button = () => rows.find((x) => x.tag === "button");
"""


def _run(tmp_path: Path, main: str) -> dict:
    src = _app()
    code = "\n".join([_STUBS, _const(src, "HISTORY_WINDOW"), _const(src, "HIST"), _function(src, "historyStart"),
                      _function(src, "earlierButton"), _function(src, "renderHistory")])
    js = tmp_path / "case.js"
    js.write_text(code + "\nconst out = {};\n(async () => {\n" + main
                  + "\nconsole.log(JSON.stringify({ ...out, calls }));\n})().catch((e) => { console.error(e); process.exit(1); });\n",
                  encoding="utf-8")
    p = subprocess.run(["node", str(js)], capture_output=True, text=True, encoding="utf-8", timeout=60)
    assert p.returncode == 0, p.stderr[-1500:]
    return json.loads(p.stdout)


@needs_node
def test_a_short_chat_is_drawn_whole(tmp_path):
    out = _run(tmp_path, """
renderHistory(chat(10, 3));
out.rows = rows.length; out.button = !!button(); out.first = firstText();
""")
    assert (out["rows"], out["button"], out["first"]) == (50, False, "u0")


@needs_node
def test_a_long_chat_draws_its_last_items_from_the_start_of_a_turn(tmp_path):
    out = _run(tmp_path, """
renderHistory(chat(100, 3));  // 500 items, turns of 5
out.rows = rows.filter((x) => !x.tag).length; out.label = button().textContent; out.first = firstText();
""")
    assert out["rows"] == 120
    assert out["label"] == "Load earlier messages (380)"
    assert out["first"] == "u76"  # the drawn part opens with the user message of its turn


@needs_node
def test_a_turn_longer_than_the_lookback_is_cut_rather_than_drawn_whole(tmp_path):
    out = _run(tmp_path, """
renderHistory(chat(2, 300));  // two turns of 302 items
out.rows = rows.filter((x) => !x.tag).length; out.first = firstText();
""")
    assert out["rows"] == 120
    assert out["first"] == "t1.181"


@needs_node
def test_load_earlier_draws_more_and_keeps_the_reader_in_place(tmp_path):
    out = _run(tmp_path, """
renderHistory(chat(100, 3));
scroller.scrollTop = 4000;  // reading somewhere in the middle
const fromBottom = scroller.scrollHeight - scroller.scrollTop;
await button().handlers.click();
out.rows = rows.filter((x) => !x.tag).length; out.label = button().textContent;
out.kept = scroller.scrollHeight - scroller.scrollTop === fromBottom;
for (let i = 0; i < 5; i++) if (button()) await button().handlers.click();
out.all = rows.filter((x) => !x.tag).length; out.left = !!button();
renderHistory(chat(100, 3));  // another chat (or the same one reloaded) starts from the last items again
out.again = rows.filter((x) => !x.tag).length;
""")
    assert out["rows"] == 240
    assert out["label"] == "Load earlier messages (260)"
    assert out["kept"] is True
    assert out["all"] == 500 and out["left"] is False
    assert out["again"] == 120


@needs_node
def test_load_earlier_waits_while_alice_is_working(tmp_path):
    out = _run(tmp_path, """
renderHistory(chat(100, 3));
S.busy = true;
await button().handlers.click();
out.rows = rows.filter((x) => !x.tag).length;
""")
    assert out["rows"] == 120
    assert ["toast", "Wait until the reply finishes"] in out["calls"]


@needs_node
def test_load_earlier_keeps_messages_sent_since_the_chat_was_drawn(tmp_path):
    out = _run(tmp_path, """
const drawn = chat(100, 3);
renderHistory(drawn);
addUser("new question"); addAiStatic("new answer");  // live rows: on the page, not in the drawn history
served = [...drawn, { type: "user", text: "new question" }, { type: "assistant", text: "new answer" }];
await button().handlers.click();
const last = rows[rows.length - 1];
out.last = last.ai; out.rows = rows.filter((x) => !x.tag).length;
""")
    assert ["api", "/api/history"] in out["calls"]
    assert out["last"] == "new answer"
    assert out["rows"] == 242  # the last 240 of 502 items start at 262, counted back to u52's message at 260


@needs_node
def test_an_empty_chat_draws_nothing_and_says_it_is_empty(tmp_path):
    out = _run(tmp_path, """
renderHistory([]);
out.rows = rows.length;
renderHistory(null);
out.rows2 = rows.length;
""")
    assert out["rows"] == 0 and out["rows2"] == 0
    assert out["calls"].count(["empty", True]) == 2


@needs_node
def test_the_first_item_can_open_the_drawn_part(tmp_path):
    out = _run(tmp_path, """
const items = [{ type: "user", text: "u0" }];
for (let k = 0; k < 124; k++) items.push({ type: "tool", name: "t" + k });
renderHistory(items);
out.first = firstText(); out.button = !!button();
""")
    assert (out["first"], out["button"]) == ("u0", False)


@needs_node
def test_load_earlier_keeps_the_page_when_the_history_cannot_be_fetched(tmp_path):
    out = _run(tmp_path, """
renderHistory(chat(100, 3));
addUser("new question"); addAiStatic("new answer");
served = { ok: false, error: "offline" };
const before = rows.length;
await button().handlers.click();
out.same = rows.length === before; out.last = rows[rows.length - 1].ai;
""")
    assert out["same"] is True and out["last"] == "new answer"
    assert ["toast", "Could not load the earlier messages"] in out["calls"]


@needs_node
def test_load_earlier_does_nothing_when_another_chat_was_drawn_meanwhile(tmp_path):
    out = _run(tmp_path, """
renderHistory(chat(100, 3));
const other = chat(3, 1);
api = async (path) => { renderHistory(other); return chat(100, 3); };  // the user switched chats during the fetch
await button().handlers.click();
out.rows = rows.length; out.first = firstText();
renderHistory(chat(100, 3));
out.again = rows.filter((x) => !x.tag).length;
""")
    assert out["rows"] == 9 and out["first"] == "u0"
    assert out["again"] == 120  # the flag didn't stay on


def test_the_desktop_wrappers_keep_the_one_argument_renderhistory():
    """lumiere.js wraps renderHistory(items) twice and passes only the items: "load earlier" must not rely on a second
    argument."""
    js = (STATIC / "lumiere.js").read_text(encoding="utf-8")
    assert "renderHistory = function (items)" in js
    assert "HIST.more = true" in _app()
