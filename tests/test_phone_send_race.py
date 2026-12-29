"""The phone's send() while its request is still out: what the user does meanwhile (open another chat, type the next
message, tap again) must not change where the message goes or lose text (#1285).

The page code runs in Node with send() cut out of m.js, a request that answers only when the test says so, and small
stand-ins for the rest.

#1286: only the draft that was sent is cleared; one typed while it went out stays.
#1288: a second tap on the draft already going out does nothing; another draft still goes."""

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
const out = { posts: [], queued: [], toasts: [] };
const S = { sid: "A", busy: false, images: [], files: [] };
const ta = { value: "", blur() {}, focus() {} };
global.$ = (sel) => (sel === "#q" ? ta : null);
global._ = (s) => s;
global.toast = (t) => out.toasts.push(t);
global.autosize = () => {}; global.drawAttachments = () => {}; global.updateComposer = () => {};
global.phoneCommand = async () => null;
global.echoSend = global.echoTaken = global.echoRefused = () => {};  // test_phone_live_stream.py has these
global.setSid = (sid) => { S.sid = sid; };
global.applyStatus = () => {};
const answers = [];  // each request waits here until the test answers it
global.api = (path, body) => new Promise((resolve) => {
  out.posts.push([path, body && body.sid, body && body.text, body && body.client_message_id]);
  answers.push(resolve);
});
let ids = 0;
const box = [];
global.AliceBackend = {
  kind: KIND, newId: () => String(++ids),
  outbox: { list: async () => box.slice(), add: async (it) => { box.push(it); out.queued.push([it.id, it.sid, it.text]); }, kick() {} },
};
const settle = () => new Promise((r) => setTimeout(r, 5));
"""


def _run(tmp_path: Path, main: str, kind: str = "pc") -> dict:
    src = (STATIC / "m.js").read_text(encoding="utf-8")
    js = tmp_path / "case.js"
    js.write_text(_STUBS.replace("KIND", json.dumps(kind)) + _function(src, "send")
                  + "\n(async () => {\n" + main + "\nout.left = ta.value;\nconsole.log(JSON.stringify(out));\n})()"
                  ".catch((e) => { console.error(e); process.exit(1); });\n", encoding="utf-8")
    p = subprocess.run(["node", str(js)], capture_output=True, text=True, encoding="utf-8", timeout=60)
    assert p.returncode == 0, p.stderr[-1500:]
    return json.loads(p.stdout)


@needs_node
def test_a_chat_switch_during_the_request_keeps_the_retry_in_the_first_chat(tmp_path):
    out = _run(tmp_path, """
ta.value = "for A";
const p = send(); await settle();
S.sid = "B";                          // the user opens chat B while the message is out
answers[0]({ ok: false, unreachable: true }); await p;
""")
    assert out["posts"] == [["/api/send", "A", "for A", "1"]]
    assert out["queued"] == [["1", "A", "for A"]]


@needs_node
def test_the_first_cloud_chat_is_bound_once_and_the_send_goes_there(tmp_path):
    out = _run(tmp_path, """
S.sid = ""; ta.value = "first";
const p = send(); await settle();
S.sid = "B";                          // another chat opened while the new one was being made
answers[0]({ ok: true, sid: "N1" }); await settle();
answers[1]({ ok: false, unreachable: true }); await p;
out.open = S.sid;
""", kind="cloud")
    assert out["posts"][1] == ["/api/send", "N1", "first", "1"]
    assert out["queued"] == [["1", "N1", "first"]]
    assert out["open"] == "B"  # the chat the user opened stays open


@needs_node
def test_a_new_draft_typed_during_a_slow_send_stays(tmp_path):
    out = _run(tmp_path, """
ta.value = "first";
const p = send(); await settle();
S.sid = "B"; ta.value = "new draft";  // another chat, and the next message typed while the first is out
answers[0]({ ok: false, unreachable: true }); await p;
""")
    assert out["queued"] == [["1", "A", "first"]]
    assert out["left"] == "new draft"


@needs_node
def test_the_sent_draft_is_cleared(tmp_path):
    out = _run(tmp_path, """
ta.value = "first";
const p = send(); await settle();
answers[0]({ ok: true }); await p;
""")
    assert out["left"] == ""


@needs_node
def test_a_double_tap_sends_the_draft_once(tmp_path):
    out = _run(tmp_path, """
ta.value = "A";
const p1 = send(); const p2 = send(); await settle();
answers.forEach((a) => a({ ok: true })); await Promise.all([p1, p2]);
""")
    assert out["posts"] == [["/api/send", "A", "A", "1"]]


@needs_node
def test_the_same_text_written_again_after_a_send_still_goes(tmp_path):
    out = _run(tmp_path, """
ta.value = "ok";
let p = send(); await settle(); answers[0]({ ok: true }); await p;
ta.value = "ok";
p = send(); await settle(); answers[1]({ ok: true }); await p;
""")
    assert [x[2] for x in out["posts"]] == ["ok", "ok"] and out["posts"][0][3] != out["posts"][1][3]


@needs_node
def test_a_failed_send_lets_the_same_draft_be_tried_again(tmp_path):
    out = _run(tmp_path, """
ta.value = "again";
let p = send(); await settle(); answers[0]({ ok: false, error: "no" }); await p;
p = send(); await settle(); answers[1]({ ok: true }); await p;
""")
    assert len(out["posts"]) == 2 and out["left"] == ""


@needs_node
def test_concurrent_sends_enter_outbox_in_submission_order(tmp_path):
    out = _run(tmp_path, """
let seq = 0;
const seen = [];
const origAdd = AliceBackend.outbox.add;
AliceBackend.outbox.reserve = () => ++seq;
AliceBackend.outbox.add = async (it) => { seen.push([it.id, it.seq, it.text]); return origAdd(it); };
ta.value = "first";
const p1 = send();
ta.value = "second";
const p2 = send();
await settle();
answers[1]({ ok: false, unreachable: true }); await p2;
answers[0]({ ok: false, unreachable: true }); await p1;
out.seen = seen;
""")
    assert out["seen"] == [["2", 2, "second"], ["1", 1, "first"]]
