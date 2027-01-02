"""The card over the message box with the jobs ALICE watches (#1968): what the server says, and what the page makes of it."""

from __future__ import annotations

import json
import shutil
import subprocess
import time
from pathlib import Path

import pytest

from alice.app import watches
from alice.tools import monitor as mon
from alice.tools.monitor import Watcher
from alice.watch_rules import Event, Guard
from tests.test_app import app  # noqa: F401 - the app fixture

STATIC = Path(watches.__file__).parent / "static"


@pytest.fixture
def chat(app, monkeypatch):  # noqa: F811
    monkeypatch.setattr(mon, "_chats", {})
    state, _srv, client, _prov = app

    def put(wid, **kw):
        w = Watcher(wid, kw.pop("kind", "file"), kw.pop("target", "logs/train.log"), "", "", time.time() + 7200, sid=state.sid, **kw)
        mon._chats.setdefault(state.sid, {})[wid] = w
        return w

    return state, client, put


def test_the_card_gets_what_is_watched_its_last_output_and_its_state(chat):
    state, client, put = chat
    assert client.get("/api/watches").json() == {"watches": []}
    now = time.time()
    w = put(1, guard=Guard(now, quiet_minutes=5))
    w.guard.feed("step 1\nstep 2\n", now)
    w.output("step 1\nstep 2\n")
    row, = client.get(f"/api/watches?sid={state.sid}").json()["watches"]
    assert (row["name"], row["last"], row["state"], row["said"]) == ("train.log", "step 2", "ok", "")
    assert abs(row["last_at"] - now) < 1 and abs(row["ends"] - now - 7200) < 5
    w.tell(lambda text: None, "x", "problem", (Event("problem", "line", "", "Error: disk full"),))
    row, = client.get("/api/watches").json()["watches"]
    assert (row["state"], row["last"]) == ("problem", "Error: disk full")
    w.tell(lambda text: None, "x", "progress", (Event("progress", "line", "", "epoch 1"),))
    w.guard.tick(now + 299)
    w.guard.tick(now + 301)
    row, = client.get("/api/watches").json()["watches"]
    assert (row["state"], row["last"]) == ("silent", "step 2")
    assert client.get("/api/watches?sid=20260101-000000-none").json() == {"watches": []}


def test_a_silent_watch_that_goes_on_after_a_restart_still_says_since_when(chat):
    _state, client, put = chat
    began = time.time() - 900
    g = put(1, guard=Guard(began, quiet_minutes=5)).guard
    assert client.get("/api/watches").json()["watches"][0]["last_at"] == 0  # no output yet
    g.restore({"last": ["step 7"], "last_new": began, "silent": True}, time.time())
    row, = client.get("/api/watches").json()["watches"]
    assert (row["state"], row["last"]) == ("silent", "step 7") and abs(row["last_at"] - began) < 1


def test_the_stop_button_ends_one_watch(chat):
    state, client, put = chat
    w, other = put(1), put(2, kind="process", target="77")
    assert client.post("/api/watches/stop", json={"id": 1, "sid": "20260101-000000-none"}).json()["ok"] is False  # another chat's
    assert client.post("/api/watches/stop", json={"id": 1, "sid": state.sid}).json() == {"ok": True}
    assert w.stop.is_set() and not other.stop.is_set()
    assert [r["name"] for r in client.get("/api/watches").json()["watches"]] == ["process 77"]
    assert client.post("/api/watches/stop", json={"id": 1}).json()["ok"] is False


def test_a_plain_watch_shows_its_last_line_too():
    w = Watcher(1, "command", "gh pr checks 4", "pass", "", 0)
    w.output("lint pass\ntest pending\n\n")
    assert w.last_line == "test pending" and watches.name("command", "gh pr checks 4") == "gh pr checks 4"
    assert watches.name("file", r"C:\logs\a.log") == "a.log"


PAGE = r"""
const fs = require("fs"), vm = require("vm");
const log = [];
class Node {
  constructor(tag, cls, text) { Object.assign(this, { tag, className: cls || "", text: text || "", kids: [], dataset: {}, on: {}, hidden: false }); }
  append(...n) { this.kids.push(...n); } appendChild(n) { this.kids.push(n); } replaceChildren(...n) { this.kids = n; }
  get children() { return this.kids; } get childElementCount() { return this.kids.length; }
  setAttribute() {} contains() { return false; } addEventListener(e, f) { this.on[e] = f; } before(n) { this.card = n; }
  all() { return [this, ...this.kids.flatMap((k) => k.all())]; }
}
const dock = new Node("div"), rows = JSON.parse(process.argv[3]);
const ctx = { S: { status: { session: "s1" }, busy: false }, document: { hidden: false, addEventListener() {}, activeElement: null }, console, encodeURIComponent,
  $: (s) => (s === "#planbar" ? dock : null), el: (...a) => new Node(...a), atEnter() {}, toast: (t) => log.push(["toast", t]), luAgo: () => "now",
  _: (t, v) => t.replace(/\{(\w+)\}/g, (_a, n) => v[n]), setTimeout: () => 0, clearTimeout() {},
  api: async (path, body) => { log.push([path, body]); return body ? { ok: true } : { watches: [...rows] }; } };
vm.createContext(ctx);
vm.runInContext(fs.readFileSync(process.argv[2], "utf8"), ctx);
(async () => {
  const wait = () => new Promise((r) => setTimeout(r, 5));
  await wait();
  const box = dock.card, out = { rows: box.kids.map((r) => [r.dataset.state, r.all().map((n) => n.text).filter(Boolean)]) };
  box.kids[0].all().find((n) => n.tag === "button").on.click();
  await wait();
  out.asked = log.map(([p, b]) => [p, b || null]);
  rows.length = 0;
  await vm.runInContext("wtRefresh()", ctx);
  out.hidden = box.hidden;
  ctx.S.status.session = "s2";
  await vm.runInContext("wtRefresh()", ctx);
  await vm.runInContext("wtRefresh()", ctx);  // nothing is watched and nobody works: it isn't asked again
  out.after = log.length;
  console.log(JSON.stringify(out));
})();
"""


@pytest.mark.skipif(shutil.which("node") is None, reason="needs node")
def test_the_page_draws_the_rows_and_asks_only_while_there_is_something(tmp_path):
    now = time.time()
    row = {"id": 4, "target": "t", "last_at": now - 720, "ends": now + 7100, "said": "", "last": "step 2"}
    rows = [{**row, "name": "a.log", "state": "silent"}, {**row, "name": "b.log", "state": "problem"}, {**row, "name": "c", "state": "ok", "last": "", "last_at": 0}]
    js = tmp_path / "card.js"
    js.write_text(PAGE, encoding="utf-8")
    p = subprocess.run(["node", str(js), str(STATIC / "watches.js"), json.dumps(rows)], capture_output=True, text=True, encoding="utf-8", timeout=60)
    assert p.returncode == 0, p.stderr
    out = json.loads(p.stdout)
    assert out["rows"] == [["silent", ["a.log", "No new output for 12 m · 2 h left", "step 2", "Stop watching"]],
                           ["problem", ["b.log", "There was a problem · 2 h left", "step 2", "Stop watching"]],
                           ["ok", ["c", "No output yet · 2 h left", "Stop watching"]]]
    assert out["asked"] == [["/api/watches?sid=s1", None], ["/api/watches/stop", {"id": 4, "sid": "s1"}], ["/api/watches?sid=s1", None]]
    assert out["hidden"] is True and out["after"] == 5
