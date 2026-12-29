"""A window that has been minimized for a while closes its browser and opens it again with the window (window.py
WindowRest, #1175). Nothing that is only in the page may be lost by it: the page is asked first (window-rest.js)."""

from __future__ import annotations

import json
import shutil
import subprocess
from types import SimpleNamespace

import pytest

from alice.app import window
from tests.test_web_page import page, server  # noqa: F401 - the whole desktop page in node

WAS = json.dumps({"sec": "tasks", "proj": "", "note": "", "local": {"alice.pane": "1"}, "session": {}})


class Rest(window.WindowRest):
    """Everything but the real window: `down` is whether it is minimized, `did` what was done to its browser."""

    def __init__(self, says=WAS, after=600.0):
        self.now, self.down, self.did, self.asked, self.says = 1000.0, False, [], 0, says
        super().__init__(SimpleNamespace(evaluate_js=self._answer), lambda: "http://127.0.0.1:9/?t=x", after, clock=lambda: self.now)

    def _answer(self, _script):
        self.asked += 1
        return self.says

    def _minimized(self):
        return self.down

    def _sleep(self, was):
        self.did.append("closed")
        self._was, self.asleep = was, True

    def _wake(self):
        self.did.append("opened")
        self.asleep = False

    def after_s(self, seconds):
        self.now += seconds
        self.look()


def test_only_a_window_that_stays_minimized_gives_its_browser_back():
    r = Rest()
    r.after_s(5000)
    assert not r.asked  # it is open: nothing to ask
    r.down = True
    r.after_s(1)
    r.after_s(500)
    r.down = False
    r.after_s(1)  # looked at in between: it counts from the start again
    r.down = True
    r.after_s(1)
    r.after_s(500)
    assert r.did == [] and not r.asked
    r.after_s(101)
    assert r.did == ["closed"] and r.asleep
    r.after_s(9000)
    assert r.did == ["closed"] and r.asked == 1
    r.down = False
    r.after_s(1)
    assert r.did == ["closed", "opened"]
    r.down = True
    r.after_s(1)
    assert r.did == ["closed", "opened"]  # and again only after the whole time


@pytest.mark.parametrize("says", ["", None, 7])
def test_a_page_with_something_in_it_stays_and_is_asked_again_a_minute_later(says):
    r = Rest(says)
    r.down = True
    r.after_s(1)
    r.after_s(601)
    r.after_s(30)
    assert r.asked == 1 and not r.did
    r.says = WAS
    r.after_s(31)
    assert r.asked == 2 and r.did == ["closed"]


def test_asked_for_its_memory_it_rests_as_soon_as_it_is_minimized():
    r = Rest()
    r.soon()
    r.after_s(30)
    assert not r.asked  # still open
    r.down = True
    r.after_s(1)
    assert r.did == ["closed"]
    r.down = False
    r.after_s(1)
    r.down = True
    r.after_s(1)
    r.after_s(300)
    assert r.did == ["closed", "opened"]  # once: after that it waits its usual time again


def test_asked_for_its_memory_while_a_job_runs_in_it_it_is_asked_again_shortly():
    r = Rest("")
    r.down = True
    r.soon()
    r.after_s(1)
    r.after_s(2)
    assert r.asked == 1 and not r.did
    r.says = WAS
    r.after_s(4)
    assert r.asked == 2 and r.did == ["closed"]


def test_a_window_minimized_long_after_it_was_asked_waits_its_usual_time():
    r = Rest()
    r.soon()
    r.after_s(601)
    r.down = True
    r.after_s(1)
    r.after_s(500)
    assert not r.asked and not r.did


def test_the_page_passes_the_wish_on_to_its_window():
    seen = []
    p = window.WindowPage({})
    p.rest()  # an app-mode browser window has nothing to ask
    p._rest = SimpleNamespace(soon=lambda: seen.append(1))
    p.rest()
    assert seen == [1]


def test_it_is_off_with_0_and_where_there_is_no_webview2(monkeypatch):
    started = []
    monkeypatch.setattr(window.threading, "Thread", lambda **kw: SimpleNamespace(start=lambda: started.append(kw["name"])))
    monkeypatch.setattr(window.sys, "platform", "win32")
    assert not Rest(after=0).start()
    monkeypatch.setattr(window.sys, "platform", "darwin")
    assert not Rest().start()
    assert started == []
    monkeypatch.setattr(window.sys, "platform", "win32")
    assert Rest().start() and started == ["alice-window-rest"]


def test_a_core_that_restarts_meanwhile_is_opened_at_its_new_address(monkeypatch):
    loaded, kept = [], {}
    win = SimpleNamespace(load_url=loaded.append, destroy=lambda: None)

    class Held(window.WindowRest):
        def __init__(self, *a, **kw):
            super().__init__(*a, **kw)
            kept["rest"] = self

        def start(self):
            return False

    def start(**_kw):
        kept["load"]("http://127.0.0.1:10/?t=a")
        kept["rest"].asleep = True
        kept["load"]("http://127.0.0.1:11/?t=b")

    monkeypatch.setattr(window, "WindowRest", Held)
    monkeypatch.setattr(window, "_watch", lambda watch, close, load: kept.update(load=load))
    monkeypatch.setitem(__import__("sys").modules, "webview", SimpleNamespace(create_window=lambda *a, **k: win, start=start))
    assert window.open_window("http://127.0.0.1:9/?t=x", watch=lambda: "") == "webview"
    assert loaded == ["http://127.0.0.1:10/?t=a"] and kept["rest"].url() == "http://127.0.0.1:11/?t=b"


@pytest.mark.skipif(shutil.which("node") is None, reason="needs node")
def test_what_the_browser_kept_is_there_before_the_page_starts():
    r = Rest()
    r._was = json.dumps({"sec": "tasks", "local": {"a": "</script>'\"1"}, "session": {"b": "2"}})
    js = """
const store = () => { const m = {}; return { m, getItem: (k) => (k in m ? m[k] : null), setItem: (k, v) => { m[k] = v; } }; };
const run = (origin, session = store()) => { const w = { localStorage: store(), sessionStorage: session, location: { origin } };
  w.window = w.top = w; require("vm").runInNewContext(process.argv[1], w); return [w.localStorage.m, w.sessionStorage.m, w.aliceWas ? w.aliceWas.sec : null]; };
const s = store();
console.log(JSON.stringify([run("http://127.0.0.1:9", s), run("http://127.0.0.1:9", s), run("https://elsewhere.example")]));"""
    p = subprocess.run(["node", "-e", js, r._start_script()], capture_output=True, text=True, encoding="utf-8")
    assert p.returncode == 0, p.stderr[-800:]
    first, reloaded, elsewhere = json.loads(p.stdout)
    assert first == [{"a": "</script>'\"1"}, {"b": "2", "alice.rested": "1"}, "tasks"]
    assert reloaded[0] == {} and reloaded[2] is None  # loaded again: the page has gone on since
    assert elsewhere == [{}, {}, None]


DOM = """
const proto = Object.getPrototypeOf(p.doc.body);
proto.getClientRects = function () { return [1]; };
Object.defineProperty(proto, "defaultValue", { get() { return this.attrs.value || ""; } });
for (const d of p.$$("[aria-modal=true]")) d.hidden = true;
"""


@pytest.mark.skipif(shutil.which("node") is None, reason="needs node")
def test_the_page_says_no_while_something_would_be_lost(server):  # noqa: F811
    out = page(server, DOM + """
const S = p.get("S"), KASA = p.get("KASA"), LUM = p.get("LUM"), rest = () => p.win.aliceRest() !== "";
const during = (set, back) => { set(); const r = rest(); back(); return r; };
out.free = rest();
out.where = JSON.parse(p.win.aliceRest()).sec;
const input = p.$("#input");
out.typed = during(() => { input.value = "half a sen"; }, () => { input.value = ""; });
out.busy = during(() => { S.busy = true; }, () => { S.busy = false; });
out.queued = during(() => { S.queue.push({ text: "x" }); }, () => { S.queue.length = 0; });
out.picture = during(() => { S.attachments.push("x"); }, () => { S.attachments.length = 0; });
const DICT = p.get("DICT");
out.dictated = during(() => { DICT.rec = {}; }, () => { DICT.rec = null; });
out.reply = during(() => { LUM.drafts.t1 = { text: "x", files: [] }; }, () => { delete LUM.drafts.t1; });
out.note = during(() => { KASA.tabs.push({ dirty: true, note: {} }); }, () => { KASA.tabs.pop(); });
const card = p.doc.createElement("div"); p.doc.body.append(card);
out.question = during(() => { S.perms.set("q", card); }, () => { card.classList.add("answered"); });
out.settings = during(() => { p.$("#setLayer").hidden = false; }, () => { p.$("#setLayer").hidden = true; });
out.free_again = rest();
""", place="pc")
    assert out.pop("free") and out.pop("free_again") and out.pop("where") == "chat"
    assert not any(v for k, v in out.items() if k != "errors"), out


@pytest.mark.skipif(shutil.which("node") is None, reason="needs node")
@pytest.mark.parametrize("fails", [False, True])
def test_what_was_dictated_keeps_the_page_until_it_is_in_the_box(server, fails):  # noqa: F811
    out = page(server, DOM + """
const rest = () => p.win.aliceRest() !== "", input = p.$("#input");
let rec, answered;
p.win.navigator.mediaDevices = { getUserMedia: async () => ({ getTracks: () => [] }) };
p.win.MediaRecorder = function () { rec = this; this.start = () => {}; this.stop = () => this.onstop(); };
p.win.Blob = function () { this.size = 3; this.type = "audio/webm"; };
p.win.FileReader = function () { this.readAsDataURL = () => { this.result = "data:x,AAAA"; this.onload(); }; };
answers["/api/transcribe"] = () => new Promise((res, rej) => { answered = () => (FAILS ? rej(new Error("gone")) : res({ ok: true, text: "hello" })); });
await p.get("luDictate")(p.$("#micBtn"), input, () => {});
out.talking = rest();
const end = rec.onstop();
await p.settle(20);
out.writing = rest();
answered();
await end.catch(() => {});
out.text = input.value; input.value = "";
out.after = rest();
""".replace("FAILS", "true" if fails else "false"), place="pc")
    assert out["talking"] is False and out["writing"] is False and out["after"] is True
    assert out["text"] == ("" if fails else "hello")


@pytest.mark.skipif(shutil.which("node") is None, reason="needs node")
def test_what_was_dictated_goes_to_the_chat_it_was_said_to(server):  # noqa: F811
    out = page(server, DOM + """
const input = p.$("#input"), S = p.get("S");
let rec, answered;
p.win.navigator.mediaDevices = { getUserMedia: async () => ({ getTracks: () => [] }) };
p.win.MediaRecorder = function () { rec = this; this.start = () => {}; this.stop = () => this.onstop(); };
p.win.Blob = function () { this.size = 3; this.type = "audio/webm"; };
p.win.FileReader = function () { this.readAsDataURL = () => { this.result = "data:x,AAAA"; this.onload(); }; };
answers["/api/transcribe"] = () => new Promise((res) => { answered = () => res({ ok: true, text: "hello" }); });
S.status.session = "one";
await p.get("luDictate")(p.$("#micBtn"), input, () => {});
const end = rec.onstop();
await p.settle(20);
S.status.session = "two"; input.value = "";
answered(); await end;
out.other = input.value;
S.status.session = "one"; p.get("takeDraft")();
out.back = input.value; input.value = "";
""", place="pc")
    assert out["other"] == "" and out["back"] == "hello"


@pytest.mark.skipif(shutil.which("node") is None, reason="needs node")
def test_the_page_tells_its_window_and_a_browser_has_none_to_tell(server):  # noqa: F811
    out = page(server, """
const H = p.get("handlers");
H.rest();
out.told = 0;
p.win.pywebview = { api: { rest: () => { out.told += 1; } } };
H.rest();
""", place="pc")
    assert out["told"] == 1, out


@pytest.mark.skipif(shutil.which("node") is None, reason="needs node")
def test_the_button_in_the_settings_says_what_came_back(server):  # noqa: F811
    out = page(server, """
p.get('showSettings("system")');
await p.settle(400);
const find = () => p.doc.body.querySelectorAll("button").find((b) => p.text(b) === "Free up");
press(find());
await p.settle(50);
out.off = find().disabled;
out.busy = p.$$("[role=progressbar]").length;
go({ ok: true, text: "12 MB of memory are free again." });
await p.settle(200);
out.said = p.$$(".sx-note").map((n) => p.text(n));
out.on = !find().disabled;
""", place="pc", before="""
var go;
answers["/api/system/action"] = (b) => { out.asked = b; return new Promise((r) => { go = r; }); };
""")
    assert out["asked"] == {"action": "free_memory"} and out["off"] and out["busy"] == 1
    assert "12 MB of memory are free again." in out["said"] and out["on"], out


@pytest.mark.skipif(shutil.which("node") is None, reason="needs node")
def test_the_new_page_goes_back_to_where_the_last_one_was(server):  # noqa: F811
    out = page(server, 'p.win.fire("load"); await p.settle(600); out.sec = p.$("#app").dataset.sec;',
               place="pc", window={"aliceWas": json.loads(WAS)})
    assert out["sec"] == "tasks"
