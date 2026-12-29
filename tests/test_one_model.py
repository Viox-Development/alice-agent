"""One live model that hears, watches the screen and acts (#1590): the pictures it gets, both of its sessions, what happens
when it fails, and the switch back. The service is scripted; nothing connects, clicks or records."""

from __future__ import annotations

import traceback
import sys
import base64
import importlib.util
import io
import json
import os
import queue
import threading
import time
from pathlib import Path
from types import SimpleNamespace as NS

import pytest
from PIL import Image

from alice.app import live
from alice.app.server import AppState
from alice.config import default_config_dict
from alice.modes import drive
from alice.reflex.perceive import Item
from alice.safety.killswitch import global_kill_switch
from alice.session import OWN_STEP
from alice.tools.base import ToolResult
from alice.tools.meta import Reflex
from alice.voice import kept_line, latency, live_models, live_usage, one_model, one_model_bar
from alice.voice.live import LiveError
from alice.voice.live_command import Decision
from alice.voice.moment import Moment
from alice.voice.one_model import OneModelSession, OneModelSwitch, stop_words, with_one_model
from alice.voice.one_model_bar import BarSession, Ear
from alice.voice.screen_feed import ScreenFeed
from tests.conftest import FakeProvider, make_config, tool_call

STATIC = Path(__file__).resolve().parents[1] / "alice" / "app" / "static"
LOUD, QUIET = b"\1\0" * 2400, b"\0\0" * 2400


def picture(shade=0, spot=None):
    img = Image.new("RGB", (640, 360), (shade, shade, shade))
    if spot:
        img.paste((255, 0, 0), spot)
    out = io.BytesIO()
    img.save(out, "JPEG")
    return base64.b64encode(out.getvalue()).decode()


def until(what, timeout=15.0):
    """15 s: a busy Mac of GitHub once needed more than 5. What still doesn't come says where every thread stands."""
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if what():
            return True
        time.sleep(0.01)
    names = {t.ident: t.name for t in threading.enumerate()}
    for ident, frame in sys._current_frames().items():
        print(f"--- {names.get(ident, ident)}", *traceback.format_stack(frame)[-4:], sep="\n")
    raise AssertionError("it did not happen")


class Service:
    """Gemini Live: `on(msg, self)` may answer what is sent; `say(...)` puts something on the line."""

    def __init__(self, on=lambda m, s: None, refuse=()):
        self.on, self.refuse = on, refuse
        self.sent, self.inbox, self.closed = [], queue.Queue(), False

    def send(self, raw):
        if self.closed:
            raise ConnectionError("closed")
        m = json.loads(raw)
        self.sent.append(m)
        if "setup" in m:
            model = m["setup"]["model"].split("/")[1]
            self.say({"error": {"message": "RESOURCE_EXHAUSTED: quota"}} if model in self.refuse else {"setupComplete": {}})
            return
        self.on(m, self)

    def say(self, *msgs):
        for m in msgs:
            self.inbox.put(m)

    def recv(self, timeout=None):
        end = time.monotonic() + (60 if timeout is None else timeout)
        while True:
            try:
                m = self.inbox.get(timeout=0.005)
            except queue.Empty:
                if self.closed:
                    raise ConnectionError("closed") from None
                if time.monotonic() > end:
                    raise TimeoutError from None
                continue
            if isinstance(m, Exception):
                self.closed = True
                raise m
            return json.dumps(m)

    def close(self):
        self.closed = True

    def of(self, kind):
        return [m[kind] for m in self.sent if kind in m]

    @property
    def pictures(self):
        return [r["video"] for r in self.of("realtimeInput") if "video" in r]


def asks(m):
    """A request in words. The picture that follows a step is sent the same way, and is none: a model that took it for one
    said the request and made the call once more, and every such test then waited ANSWER_WAIT for an answer."""
    said = m.get("clientContent", {})
    return said.get("turnComplete") is True and one_model.AFTER_STEP not in str(said)


def heard(text):
    return {"serverContent": {"inputTranscription": {"text": text}}}


def says(text):
    return {"serverContent": {"outputTranscription": {"text": text}, "turnComplete": True}}


def calls(name, cid="c1", **args):
    return {"toolCall": {"functionCalls": [{"id": cid, "name": name, "args": args}]}}


class Out:
    playing, dead, underruns, played = False, None, 0, 0

    def put(self, pcm): ...
    def clear(self): ...
    def close(self): ...


@pytest.fixture(autouse=True)
def here(monkeypatch):
    monkeypatch.setenv("GEMINI_API_KEY", "test-0000")
    monkeypatch.setattr(live_models, "look", lambda key: None)
    monkeypatch.setattr(one_model.ScreenSession, "refused", {})
    monkeypatch.setattr(one_model, "screen_frame", lambda width=1280: picture())
    monkeypatch.setattr("alice.safety.privacy.announce_frames", lambda who: None)
    live_models._reset()
    global_kill_switch.reset()
    drive.new_turn()
    yield
    live_models._reset()
    global_kill_switch.reset()


def config(on=True, **live_conf):
    return NS(data={"voice": {"live_fillers": False}, "providers": {}, "live": {"one_model": on, **live_conf}})


def agent(run=lambda call: ToolResult("done")):
    ran = []

    def execute(cs):
        ran.append((cs[0]["function"]["name"], json.loads(cs[0]["function"]["arguments"])))
        return [run(cs[0])]

    return NS(messages=[{"role": "system", "content": "s"}], ctx=NS(state={}, config=None), ui=None, ran=ran,
              tools={"reflex": Reflex()}, tool_specs=lambda: [], _enable_groups_for=lambda **k: None, _execute_calls=execute)


# ------------------------------------------------------------------------------------------------- the pictures
def feed(shots, blocked=lambda: "", every=0.02):
    sent = []
    return ScreenFeed(sent.append, lambda: shots[0], blocked, every=every), sent


def test_the_first_picture_goes_before_anything_else_and_the_same_screen_only_once():
    shots = [picture()]
    f, sent = feed(shots)
    f.start()
    assert len(sent) == 1
    until(lambda: f.same > 2)
    assert len(sent) == 1
    shots[0] = picture(200)
    until(lambda: len(sent) == 2)
    f.stop()
    shots[0] = picture(90)
    time.sleep(0.1)
    assert len(sent) == 2


def test_never_more_than_one_a_second_not_even_after_a_step():
    # The gap is measured between the two pictures themselves: timed from after start() returned, a slow start ate
    # into it and a Windows runner saw 0.25 s (#1822).
    at = []
    shots = [picture()]
    f = ScreenFeed(lambda jpeg: at.append(time.monotonic()), lambda: shots[0], lambda: "", every=0.3)
    f.start()
    assert f.push() and len(at) == 2
    assert at[1] - at[0] >= 0.29  # a hair under 0.3 for Windows' coarse timer
    f.stop()


def test_nothing_goes_while_blocked_and_pictures_wait_for_a_running_step():
    why, shots = ["off"], [picture()]
    f, sent = feed(shots, lambda: why[0])
    f.start()
    assert not f.push() and not sent
    why[0] = ""
    with f.hold():
        time.sleep(0.1)
        assert not sent
    until(lambda: sent)
    f.stop()


def test_a_dead_connection_ends_the_feed():
    def broken(jpeg):
        raise ConnectionError

    f = ScreenFeed(broken, picture, every=0.02)
    f.start()
    assert f._stop.is_set()


# ------------------------------------------------------------------------------------------------- which model
def rows(*names, method="bidiGenerateContent"):
    return [{"name": f"models/{n}", "supportedGenerationMethods": [method]} for n in names]


def test_the_newest_plain_live_model_is_first():
    got = live_models.pick(rows("gemini-3.8-live", "gemini-live-1", "gemini-4-live", "gemini-4-live-translate", "gemini-live-1.5",
                                "gemini-live-2-preview", "gemini-transcribe-live-1", "gemini-3.8-live-extended-thinking",
                                "gemini-3.1-flash-live-preview") + rows("gemini-live-duplex-1", "gemini-live-3", method="other"))
    assert got == ["gemini-live-1.5", "gemini-live-1", "gemini-4-live", "gemini-3.8-live"]


def test_googles_list_is_used_once_it_is_here(monkeypatch):
    monkeypatch.undo()
    live_models._reset()
    assert live_models.models(config())[0] == "gemini-live-1"
    pages = [{"models": rows("gemini-live-2"), "nextPageToken": "n"}, {"models": rows("gemini-live-1")}]
    seen = []

    def get(url, **kw):
        seen.append((url, kw))
        return NS(raise_for_status=lambda: None, json=lambda: pages[len(seen) - 1])

    live_models.look("sk-test-0000", get)
    assert live_models.models(config()) == ["gemini-live-2", "gemini-live-1"]
    assert all("sk-test" not in url + json.dumps(kw["params"]) for url, kw in seen) and seen[1][1]["params"]["pageToken"] == "n"

    def offline(*a, **k):
        raise OSError

    live_models.look("k", offline)  # what was found stays
    assert live_models.models(config())[0] == "gemini-live-2"
    assert live_models.models(config(one_model_name="gemini-live-1"))[0] == "gemini-live-1"


def test_a_model_at_its_limit_rests_and_the_next_one_goes_on():
    s = OneModelSession(config(), agent(), connect=lambda *a, **k: Service(refuse=("gemini-live-1",)))
    s._open()
    assert s.model == "one-model gemini-4-live" and live_models.models(config())[0] == "gemini-4-live"
    for m in live_models.KNOWN:
        live_models.rest(m)
    assert live_models.models(config()) == live_models.KNOWN  # better a refusal than nothing


def test_a_model_without_fine_pictures_is_opened_without_them():
    tried = []

    class Picky(Service):
        def send(self, raw):
            m = json.loads(raw)
            if "setup" in m:
                fine = "mediaResolution" in m["setup"]["generationConfig"]
                tried.append((m["setup"]["model"], fine))
                self.say({"error": {"message": "unknown mediaResolution"}} if fine else {"setupComplete": {}})

    s = OneModelSession(config(), agent(), connect=lambda *a, **k: Picky())
    s._open()
    assert tried == [("models/gemini-live-1", True), ("models/gemini-live-1", False)] and s.model.endswith("gemini-live-1")


@pytest.mark.parametrize("why, seconds", [("1011 internal error", 60), ("timed out", 60), ("1007 unsupported", 3600)])
def test_a_hiccup_takes_the_newest_model_away_for_a_minute_not_for_an_hour(why, seconds):
    """One 1011 at setup, and the older model answered for the next hour without a word."""
    asked = []

    class Down(Service):
        def send(self, raw):
            m = json.loads(raw)
            if "setup" in m:
                asked.append(m["setup"]["model"])
                self.say(ConnectionError(why) if m["setup"]["model"].endswith("gemini-live-1") else {"setupComplete": {}})

    s = OneModelSession(config(), agent(), connect=lambda *a, **k: Down())
    t0 = time.monotonic()
    s._open()
    assert s.model == "one-model gemini-4-live" and s.SETUP_WAIT <= 5
    assert abs(live_models._rests["gemini-live-1"] - t0 - seconds) < 5
    assert len([m for m in asked if m.endswith("gemini-live-1")]) == (1 if seconds == 60 else 2)


def test_the_end_of_one_connection_is_dealt_with_once():
    s = OneModelSession(config(), agent())
    s._used, s.model, s.wire = {"clear", "ultra"}, "one-model m", NS(ws=None)
    refused = []
    s._may, s._refuse = lambda extra: extra not in refused, lambda model, extra: refused.append(extra)
    s._trouble("1007 invalid argument")
    s._trouble("1007 invalid argument")
    assert len(refused) == 1


# ------------------------------------------------------------------------------------------------- "Hey Alice"
def hey(on, ag=None, cfg=None, **kw):
    ws = Service(on)
    s = OneModelSession(cfg or config(), ag or agent(), connect=lambda *a, **k: ws, out_factory=Out, log=kw.pop("log", lambda s: None))
    s.grab = kw.pop("grab", picture)
    s.idle = 0.3
    return s, ws


def test_it_sees_the_screen_first_acts_and_sees_what_the_step_did():
    def on(m, s):
        if asks(m):
            s.say(heard("mavi videoya tıkla"), calls("reflex", goal='"Mavi" videosuna tıkla', target="desktop"))
        elif "toolResponse" in m:
            s.say(says("Tıkladım."))

    ag = agent()
    s, ws = hey(on, ag)
    s.converse("mavi videoya tıkla", queue.Queue(), threading.Event())
    kinds = [next(iter(m)) + ("/video" if "video" in m.get("realtimeInput", {}) else "") for m in ws.sent]
    assert kinds[:3] == ["setup", "clientContent", "clientContent"]
    look, words = ws.of("clientContent")[:2]  # a still picture first, which asks for no answer
    assert not look["turnComplete"] and "inlineData" in look["turns"][0]["parts"][1] and words["turnComplete"]
    row = ws.of("toolResponse")[0]["functionResponses"][0]  # the screen the step left comes right behind its result
    assert "parts" not in row and row["scheduling"] == "SILENT" and row["response"]["result"] == "done" and one_model.NAMES["screen"] in step_pictures(ws)[0][0]
    assert ag.ran[0][0] == "reflex" and not s.lost and "talk_over" not in ag.ctx.state
    setup = ws.sent[0]["setup"]
    assert setup["contextWindowCompression"] and "You see the screen" in setup["systemInstruction"]["parts"][0]["text"]
    n = len(ws.pictures)
    time.sleep(0.1)
    assert len(ws.pictures) == n and s.feed._stop.is_set()  # nothing after the conversation


def turns():
    return lambda m, s: asks(m) and s.say(says("Merhaba."))


def test_the_next_alice_finds_the_connection_open_and_nothing_went_over_it_meanwhile(monkeypatch):
    opened = []
    s, ws = hey(turns())
    s._connect = lambda *a, **k: opened.append(1) or ws
    s.converse("selam", queue.Queue(), threading.Event())
    assert not ws.closed and s.line.waiting
    n = len(ws.sent)
    time.sleep(0.2)
    assert len(ws.sent) == n
    s.converse("nasılsın", queue.Queue(), threading.Event())
    assert opened == [1] and sum(asks(m) for m in ws.sent) == 2 and s.model == "one-model gemini-live-1"
    s.line._row.at -= 60
    s._history.append((time.time() + 1, "öbür yolda söylenen", "tamam"))
    s.converse("saat kaç", queue.Queue(), threading.Event())
    note = next(c for c in ws.of("clientContent") if "not the user" in c["turns"][0]["parts"][0]["text"])
    assert not note["turnComplete"] and "it is " in note["turns"][0]["parts"][0]["text"] and "öbür yolda" in json.dumps(note, ensure_ascii=False)


@pytest.mark.parametrize("what", ["goaway", "dead", "slept", "voice", "owed"])
def test_a_connection_that_is_no_good_any_more_is_replaced(what):
    services = [Service(turns()), Service(turns())]
    s, _ = hey(None)
    left: list = []
    s._connect = lambda *a, **k: (left.append(1), services[len(left) - 1])[1]
    s.converse("selam", queue.Queue(), threading.Event())
    first = services[0]
    if what == "goaway":
        first.say({"goAway": {"timeLeft": "5s"}})
        until(lambda: not s.line.waiting)
    elif what == "dead":
        first.say(ConnectionError("gone"))
    elif what == "slept":  # no sign of life for long, and it doesn't answer now
        s.line._row.seen -= 3600
    elif what == "owed":
        s.line._row.owed = True
    else:
        s.voice = "Puck"
    s.converse("selam", queue.Queue(), threading.Event())
    assert len(left) == 2 and services[1].of("clientContent")
    until(lambda: first.closed)


def test_the_keeper_opens_ahead_and_closes_when_turned_off(monkeypatch):
    monkeypatch.setattr(OneModelSession, "EVERY", 0.02)
    s, ws = hey(turns())
    s._talked, stop = time.time(), threading.Event()
    s.keep_warm(lambda: True, stop)
    until(lambda: s.line.waiting)
    assert [next(iter(m)) for m in ws.sent] == ["setup"]  # no sound, no picture
    s.cfg.data["live"]["one_model"] = False
    until(lambda: ws.closed)
    stop.set()


def test_no_session_is_opened_for_nobody_where_each_one_counts(monkeypatch):
    """Two hours with nobody talking took all of a free key's sessions of the newest model."""
    monkeypatch.setattr(OneModelSession, "EVERY", 0.02)
    monkeypatch.setattr(live_models, "models", lambda cfg: ["gemini-live-1"])
    s, ws = hey(turns())
    stop = threading.Event()
    s.keep_warm(lambda: True, stop)
    time.sleep(0.2)
    assert not ws.sent
    s._talked = time.time()  # after a conversation another one is likely
    until(lambda: s.line.waiting)
    stop.set()


def test_a_waiting_connection_is_let_go_before_google_ends_it(monkeypatch):
    monkeypatch.setattr(kept_line.Line, "LIVES", 0.2)
    said, ws = [], Service()
    line = kept_line.Line(log=said.append)
    line.put(ws, "m")
    until(lambda: not line.waiting)
    until(lambda: ws.closed)
    assert line.take() is None and "ended after 0 s" in said[0]


def test_a_connection_of_the_real_library_is_kept_and_read_without_losing_anything():
    from websockets.sync.client import connect
    from websockets.sync.server import serve

    got = []

    def handler(conn):
        for raw in conn:
            m = json.loads(raw)
            got.append(m)
            if "setup" in m:
                conn.send(json.dumps({"setupComplete": {}}))
            elif asks(m):
                time.sleep(0.25)  # longer than one short read
                conn.send(json.dumps(says("Merhaba.")))

    with serve(handler, "127.0.0.1", 0) as server:
        threading.Thread(target=server.serve_forever, daemon=True).start()
        port, opened = server.socket.getsockname()[1], []

        def open_it(url, **k):
            opened.append(1)
            return connect(f"ws://127.0.0.1:{port}", open_timeout=5, max_size=None)

        logs = []
        s = OneModelSession(config(), agent(), connect=open_it, out_factory=Out, log=logs.append)
        s.grab, s.idle = picture, 0.5
        for _ in range(2):
            s.converse("selam", queue.Queue(), threading.Event())
            assert not s.lost
            if s.line.waiting:
                s.line._row.seen -= 3600  # asked again over the wire
        assert len(opened) == 1 and sum("Merhaba." in line for line in logs) == 2
        s.line._row.ws.close()
        until(lambda: not s.line.waiting)
        server.shutdown()


def step_pictures(ws):
    """The pictures that went out right behind a step's result: [(what was said of it, the picture)]."""
    out = []
    for m, then in zip(ws.sent, ws.sent[1:]):
        if "toolResponse" in m and "clientContent" in then:
            parts = then["clientContent"]["turns"][0]["parts"]
            out += [(a["text"], b["inlineData"]["data"]) for a, b in zip(parts, parts[1:]) if "text" in a and "inlineData" in b]
    return out


def test_a_model_that_takes_no_picture_in_a_result_gets_it_in_the_stream():
    s, ws = hey(lambda m, s: None)
    s._take()
    s._used.add("parts")
    s._ended("ConnectionClosedError: received 1007 invalid argument")
    assert s.refused == {"gemini-live-1": {"parts"}}
    n = len(ws.pictures)
    row: dict = {}
    s._show(row)
    assert not row and len(ws.pictures) == n + 1
    s.feed.stop()


def looks(ag, close):
    """An agent whose `look` leaves its picture where the real tool does (alice/tools/computer.py)."""
    def run(call):
        if call["function"]["name"] == "look":
            ag.ctx.state["close_looks"].append(close)
            return ToolResult("a close-up of that part of the screen, as it is now. Nothing was clicked.")
        return ToolResult("done")

    ag._execute_calls = lambda cs: [run(c) for c in cs]
    ag.tools["look"] = NS(spec=lambda: {"function": {"name": "look", "description": "look"}}, risk_for=lambda args: "read")
    return ag


@pytest.mark.parametrize("parts", [True, False])
def test_hey_alice_sees_the_close_up_it_asked_for(parts):
    close = picture(9)

    def on(m, s):
        if asks(m):
            s.say(heard("şu küçük yazı ne"), calls("look", box=[0, 0, 100, 100]))
        elif "toolResponse" in m:
            s.say(says("Sürüm 4.2."))

    s, ws = hey(on, looks(agent(), close))
    if not parts:
        s._refuse("gemini-live-1", "parts")
    s.converse("şu küçük yazı ne", queue.Queue(), threading.Event())
    row = ws.of("toolResponse")[0]["functionResponses"][0]
    if parts:
        assert [p for _t, p in step_pictures(ws)] == [close]
    else:
        assert "parts" not in row and close in [p["data"] for p in ws.pictures]
    assert not s.acted and "close_looks" not in s.agent.ctx.state  # a look is not a step


def test_the_same_call_twice_is_one_step_and_the_tool_list_is_short():
    ag = agent()
    ag.tools |= {n: NS(spec=lambda n=n: {"function": {"name": n, "description": n}}) for n in ("youtube", "run_command", "memory", "blender")}

    def on(m, s):
        if asks(m):
            s.say(calls("reflex", goal="x", target="desktop"), calls("reflex", goal="x", target="desktop"))
        elif "toolResponse" in m:
            s.say(says("Oldu."))

    s, ws = hey(on, ag)
    s.converse("x'e bas", queue.Queue(), threading.Event())
    assert len(ag.ran) == 1
    names = {t["name"] for t in ws.sent[0]["setup"]["tools"][0]["functionDeclarations"]}
    assert names == {"reflex", "youtube", "memory", "think"}


class Today:
    """Today's session."""

    available, hushed, last_active = True, False, 0.0

    def __init__(self):
        self.got, self._history = [], []

    def converse(self, text, frames, stop, **kw):
        self.got.append((text, kw))

    def prefetch(self, owner=None):
        self.got.append("prefetch")

    def discard(self, owner=None): ...


def switch(on, cfg=None, ag=None):
    logs = []
    one, ws = hey(on, ag, cfg, log=logs.append)
    today = Today()
    return OneModelSwitch(one.cfg, today, one, logs.append), today, ws, logs


def test_the_setting_picks_the_path_of_every_conversation_both_ways():
    sw, today, ws, _ = switch(lambda m, s: asks(m) and s.say(says("Merhaba.")))
    sw.converse("selam", queue.Queue(), threading.Event())
    assert ws.of("clientContent") and not today.got
    sw.cfg.data["live"]["one_model"] = False
    n = len(ws.sent)
    sw.converse("selam", queue.Queue(), threading.Event(), first_audio=b"x")
    sw.prefetch()
    assert today.got == [("selam", {"first_audio": b"x"}), "prefetch"] and len(ws.sent) == n
    assert today._history[-1][2].strip() == "Merhaba."  # what was said on the other path is known
    sw.cfg.data["live"]["one_model"] = True
    assert sw._pick() is sw.one


def test_a_switch_in_config_toml_counts_without_a_restart(monkeypatch, tmp_path):
    monkeypatch.setattr("alice.config.alice_home", lambda: tmp_path)
    cfg = config(on=False)
    assert not one_model.enabled(cfg)
    (tmp_path / "config.toml").write_text("[live]\none_model = true\n", encoding="utf-8")
    assert one_model.enabled(cfg)
    before = (tmp_path / "config.toml").stat()
    (tmp_path / "config.toml").write_text("[live]\none_model = false\n", encoding="utf-8")
    os.utime(tmp_path / "config.toml", ns=(before.st_atime_ns, before.st_mtime_ns))  # Windows: the same clock tick
    assert not one_model.enabled(cfg)


def test_without_the_key_or_the_setting_there_is_nothing_new(monkeypatch):
    today = Today()
    assert with_one_model(config(on=False), agent(), None) is None
    assert isinstance(with_one_model(config(on=False), agent(), today), OneModelSwitch)
    monkeypatch.delenv("GEMINI_API_KEY")
    live = with_one_model(config(), agent(), today)
    assert not live.uses_one() and live._pick() is today
    monkeypatch.setenv("GEMINI_API_KEY", "k")  # pasted in Settings: no restart needed
    assert live.uses_one() and live.available
    assert default_config_dict()["live"]["one_model"] is False
    assert AppState.ASSISTANT_SETTINGS[("live", "one_model")] == (True, False)


def test_when_it_cannot_connect_alice_says_why_and_nobody_else_answers():
    sw, today, _, _ = switch(None)
    said = []

    def dead(*a, **k):
        raise OSError("no network")

    sw.announce, sw.one._connect = said.append, dead
    sw.converse("saat kaç", queue.Queue(), threading.Event(), first_audio=b"\1\0", ended=1.0)
    assert not today.got and len(said) == 1 and "internet" in said[0]
    assert sw.uses_one() and sw.available  # the next one tries again


def test_a_drop_before_anything_was_done_is_said():
    sw, today, _, _ = switch(lambda m, s: asks(m) and s.say(ConnectionError("1006")))
    said = []
    sw.announce = said.append
    sw.converse("saat kaç", queue.Queue(), threading.Event())
    assert not today.got and said == ["Gemini Live has a problem right now. Try again in a moment."]


@pytest.mark.parametrize("why, says", [
    ("ConnectionClosedError: received 1011 (internal error) Internal error encountered.; then sent 1011", "has a problem right now"),
    ("the connection ended: ConnectionError: 1006", "has a problem right now"), ("m: timed out; n: timed out", "has a problem right now"),
    ("the model did not answer in time", "has a problem right now"), ("could not connect: no route", "internet"),
    ("the connection ended: ConnectionClosedError: received 1008 (policy violation) not for this account", "refused. The details"),
    ("1007 API key not valid. Please pass a valid API key.", "your Gemini API key"), ("1011 RESOURCE_EXHAUSTED", "at its limit")])
def test_a_failure_is_told_in_plain_words(why, says):
    """It is read aloud: "received 1011 (internal error)... then sent 1011..." was."""
    text = one_model.why_text(config(), why)
    assert says in text and "Error" not in text and not any(c.isdigit() for c in text)


def test_at_a_limit_the_next_model_answers_the_same_words_and_the_last_one_says_so():
    services, used, told = [], [], []

    def open_it(*a, **k):
        def on(m, s):
            if asks(m):
                model = s.sent[0]["setup"]["model"].split("/")[1]
                used.append((model, m["clientContent"]["turns"][0]["parts"][0]["text"]))
                s.say(says("Üç buçuk.") if model == "gemini-4-live" and answer[0] else ConnectionError("1011 quota exceeded: PerDay"))
        services.append(Service(on))
        return services[-1]

    answer = [True]
    sw, today, _, _ = switch(None)
    sw.one._connect = open_it
    sw.one.agent.ui = NS(info=lambda text, level="": told.append((text, level)))
    sw.converse("saat kaç", queue.Queue(), threading.Event())
    assert used == [("gemini-live-1", "saat kaç"), ("gemini-4-live", "saat kaç")] and not today.got
    assert told == [("Gemini Live 1 has reached its limit for now; Gemini 4 Live goes on.", "live")]
    answer[0], said = False, []
    sw.announce = said.append
    sw.converse("ya şimdi", queue.Queue(), threading.Event())
    assert [m for m, _ in used[2:]] == ["gemini-4-live", "gemini-3.8-live"]
    assert not today.got and said == ["Gemini Live is at its limit for now."]


EMPTY = "1011 (internal error) Your prepayment credits are depleted."  # as Google closes the socket, before setupComplete


def test_an_empty_balance_is_said_after_one_try(monkeypatch):
    opened, told, said = [], [], []

    class Broke(Service):
        def send(self, raw):
            opened.append(json.loads(raw)["setup"]["model"])
            self.say(ConnectionError(EMPTY))

    sw, today, _, _ = switch(None)
    sw.one._connect = lambda *a, **k: Broke()
    sw.one.agent.ui = NS(info=lambda text, level="": told.append(text))
    sw.announce = said.append
    sw.converse("saat kaç", queue.Queue(), threading.Event())
    assert len(opened) == 1 and not today.got and len(told) == 1 and "aistudio.google.com/billing" in told[0]
    assert said == ["The Gemini balance is empty. Top it up at aistudio.google.com/billing."]
    assert live_models.models(sw.cfg) == live_models.KNOWN  # the models themselves are fine
    # Ten minutes later: one more try, not said again
    live_models._broke.update({k: (why, 0.0) for k, (why, _t) in live_models._broke.items()})
    assert sw.uses_one() and live_models.unpaid(sw.cfg, now=False) == "credits"
    sw.converse("ya şimdi", queue.Queue(), threading.Event())
    assert len(opened) == 2 and len(told) == 1 and len(said) == 2
    # Another key is another account; topped up, it is over
    monkeypatch.setenv("GEMINI_API_KEY", "test-0001")
    assert not live_models.unpaid(sw.cfg, now=False)
    monkeypatch.setenv("GEMINI_API_KEY", "test-0000")
    sw.one._connect = lambda *a, **k: Service()
    sw.one._open()
    assert not live_models.unpaid(sw.cfg, now=False)


class Purse:
    """The service, with keys that have no money (`empty`). `asked` holds the key of each session."""

    def __init__(self, *empty, early=True):
        self.empty, self.early, self.asked = set(empty), early, []

    def __call__(self, url, **k):
        key = url.rsplit("key=", 1)[-1]
        self.asked.append(key)
        broke, early = key in self.empty, self.early

        class One(Service):
            def send(self, raw):
                if broke and (early or asks(json.loads(raw))):
                    self.say(ConnectionError(EMPTY))
                else:
                    super().send(raw)

        return One()


def test_the_next_key_goes_on_when_the_first_has_no_money(monkeypatch):
    monkeypatch.setenv("GEMINI_API_KEY_2", "test-0002")
    told, purse = [], Purse("test-0000")
    sw, _, _, _ = switch(None)
    sw.one._connect, sw.one.agent.ui = purse, NS(info=lambda text, level="": told.append(text))
    sw.one._open()
    assert purse.asked == ["test-0000", "test-0002"] and not told and not live_models.unpaid(sw.cfg, now=False)
    # The empty one is not asked before every session, also not when its ten minutes are over
    live_models._broke.update({k: (why, 0.0) for k, (why, _t) in live_models._broke.items()})
    sw.one._open()
    assert purse.asked[2:] == ["test-0002"] and live_models._key(sw.cfg) == "test-0002"


def test_with_no_money_on_any_key_each_is_asked_once_and_it_is_said(monkeypatch):
    monkeypatch.setenv("GEMINI_API_KEY_2", "test-0002")
    told, purse = [], Purse("test-0000", "test-0002")
    sw, _, _, _ = switch(None)
    sw.one._connect, sw.one.agent.ui = purse, NS(info=lambda text, level="": told.append(text))
    with pytest.raises(LiveError):
        sw.one._open()
    assert purse.asked == ["test-0000", "test-0002"] and len(told) == 1 and live_models.unpaid(sw.cfg) == "credits"


def test_the_key_that_was_asked_is_the_one_that_is_empty(monkeypatch):
    """Two sessions fail at once on the first key: the second one must not lose its turn for that."""
    monkeypatch.setenv("GEMINI_API_KEY_2", "test-0002")
    sw, _, _, _ = switch(None)
    assert not live_models.broke(sw.cfg, "credits", "test-0000") and not live_models.broke(sw.cfg, "credits", "test-0000")
    assert live_models._key(sw.cfg) == "test-0002" and not live_models.unpaid(sw.cfg)


def test_an_empty_balance_during_a_sentence_asks_no_other_model():
    used = []

    def open_it(*a, **k):
        def on(m, s):
            if asks(m):
                used.append(s.sent[0]["setup"]["model"])
                s.say(ConnectionError("1011 Your project has exceeded its monthly spending cap."))
        return Service(on)

    sw, today, _, _ = switch(None)
    sw.one._connect = open_it
    sw.converse("saat kaç", queue.Queue(), threading.Event())
    assert len(used) == 1 and not today.got and live_models.unpaid(sw.cfg) == "cap"


@pytest.mark.parametrize("why,kind", [
    ("Your prepayment credits are depleted. Please go to AI Studio at https://ai.studio/projects", "credits"),
    ("could not connect: server rejected WebSocket connection: HTTP 402", "credits"),
    ("Your project has exceeded its monthly spending cap", "cap"),
    ("You exceeded your current quota, please check your plan and billing details.", ""),  # a free key's daily limit
    ("You have reached a rate limit. Set up billing", ""), ("1011 RESOURCE_EXHAUSTED", "")])
def test_only_a_refusal_about_money_stops_the_whole_key(why, kind):
    assert live_models.money(why) == kind


def test_how_long_a_limit_lasts():
    assert live_models.how_long("quota metric GenerateRequestsPerMinutePerProject") == 60
    assert 60 <= live_models.how_long("GenerateRequestsPerDayPerProjectPerModel-FreeTier") <= 25 * 3600 + 60
    assert live_models.how_long("quota") == 3600 and live_models.title("gemini-live-1") == "Gemini Live 1"


def test_a_drop_after_a_step_never_does_the_step_again():
    said = []

    def on(m, s):
        if asks(m):
            s.say(calls("reflex", goal="x", target="desktop"))
        elif "toolResponse" in m:
            s.say(ConnectionError("gone"))

    ag = agent()
    sw, today, _, _ = switch(on, ag=ag)
    sw.announce = said.append
    sw.converse("x düğmesine bas", queue.Queue(), threading.Event())
    assert len(ag.ran) == 1 and not today.got and len(said) == 1


def test_the_kill_switch_ends_it_and_nobody_goes_on():
    def run(call):
        global_kill_switch.trigger_abort("test")
        return ToolResult("stopped", is_error=True)

    sw, today, ws, _ = switch(lambda m, s: asks(m) and s.say(calls("reflex", goal="x", target="desktop")), ag=agent(run))
    sw.converse("x'e bas", queue.Queue(), threading.Event())
    assert ws.closed and not today.got and not ws.of("toolResponse")


def test_turning_it_off_stops_the_pictures_at_once():
    s, ws = hey(lambda m, s: None)
    s._take()
    s.feed.push()
    assert ws.pictures
    s.cfg.data["live"]["one_model"] = False
    assert s._why_not() == "off" and not s.feed.push()
    s.cfg.data["live"]["one_model"] = True
    s.asleep = True
    assert s._why_not() == "quiet"
    s.feed.stop()


def test_words_during_a_step_hold_the_next_input_and_new_ones_end_it():
    done = []

    def run(call):
        s.wire.ws.say(heard("hayır, "))
        until(lambda: s._hold_until)
        s.wire.ws.say(heard("öbürüne"), calls("reflex", cid="c2", goal="öbürü", target="desktop"))
        if not done:
            done.append(1)
            with pytest.raises(drive.UserSpoke):
                ag.ctx.state["talk_over"]()
        return ToolResult("stopped half way")

    ag = agent(lambda c: run(c) if not done else ToolResult("ok"))
    s, ws = hey(lambda m, w: asks(m) and w.say(calls("reflex", goal="birincisi", target="desktop")), ag)
    s.converse("birincisine tıkla", queue.Queue(), threading.Event())
    assert [a["goal"] for _, a in ag.ran] == ["birincisi", "öbürü"]


@pytest.mark.parametrize("text, yes", [("dur", True), ("Alice, dur!", True), ("tamam bırak", True), ("vazgeçtim artık", True), ("Stop it", True),
                                       ("İptal", True), ("durdurulan videoyu aç", False), ("dur bir saniye, öbürü", False), ("", False),
                                       ("Tamam, yeterli.", True), ("tamam yeter, durabilirsin", True), ("tamam bu yeterli", True),
                                       ("artık durabilirsin", True), ("that's enough", True), ("yeterli mi", False),
                                       ("yeterince hızlı değil", False), ("bu kadar", False)])
def test_stop_words(text, yes):
    assert stop_words(text) is yes


def test_before_input_asks_whether_the_user_is_talking(monkeypatch):
    def spoke():
        raise drive.UserSpoke("mode_refusal: x")

    ctx = NS(state={"talk_over": spoke}, config=NS(data={"drive": {"allow_drive_mode": True}}))
    with pytest.raises(drive.UserSpoke):
        drive.before_input(ctx)
    ctx.state.clear()
    drive.before_input(ctx, drive.UserTakeoverMonitor())


# ------------------------------------------------------------------------------------------------- the bar
def bar(on, ag=None, open_mic=False, cfg=None):
    ws = Service(on)
    s = BarSession(cfg or config(), ag or agent(), connect=lambda *a, **k: ws, open_mic=open_mic)
    s.grab = picture
    return s, ws


def held(*pcm):
    q, ended = queue.Queue(), threading.Event()
    for p in pcm:
        q.put(p)
    ended.set()
    return q, ended, threading.Event()


def done():
    return {"serverContent": {"generationComplete": True}}


def written(text):
    return {"serverContent": {"outputTranscription": {"text": text}}}


def on_end(*msgs):
    return lambda m, w: "activityEnd" in m.get("realtimeInput", {}) and w.say(*msgs)


def test_a_long_answer_is_taken_when_it_is_written_not_when_it_would_have_been_spoken(monkeypatch):
    """turnComplete waits for the spoken answer to end; after 6 s the bar used to throw the answer away."""
    monkeypatch.setattr(BarSession, "DECIDE_WAIT", 1.5)
    s, ws = bar(on_end(heard("bana bir şey anlat"), written("Uzun "), done(), written("bir cevap.")))
    d = s.decide(*held(LOUD))
    assert d.going and d.pilot is s and d.words == "bana bir şey anlat"  # the turn begins, and has the rest as it comes
    assert s.chat([{"role": "user", "content": d.words}]).message["content"] == "Uzun bir cevap."
    s, ws = bar(on_end(heard("iki"), written("Bir."), done()), open_mic=True)
    took = []
    s.on_step = took.append
    s.connect()
    ws.say(heard("bir"), written("Bir."), done())
    until(lambda: took)
    ws.say({"serverContent": {"turnComplete": True}}, heard("iki"), says("İki."))  # the late end is not an answer of its own
    until(lambda: len(took) == 2)
    assert [(t.heard, t.text) for t in took] == [("bir", "Bir."), ("iki", "İki.")]
    s.close()


def test_a_request_the_model_says_nothing_to_is_known_at_once():
    s, _ = bar(on_end(heard("hmm"), {"serverContent": {"turnComplete": True}}))
    t0 = time.monotonic()
    d = s.decide(*held(LOUD))
    assert d.words == "hmm" and not d.text and d.call is None and time.monotonic() - t0 < 3
    s, _ = bar(on_end({"serverContent": {"turnComplete": True}}))
    with pytest.raises(LiveError, match="did not arrive"):
        s.decide(*held(LOUD))


def test_words_that_come_late_or_never_do_not_lose_the_answer(monkeypatch):
    def late(m, w):
        if "activityEnd" in m.get("realtimeInput", {}):
            w.say(says("Merhaba!"))
            threading.Timer(0.8, lambda: w.say(heard("merhaba"))).start()

    s, _ = bar(late)
    d = s.decide(*held(LOUD))
    assert (d.words, d.text) == ("merhaba", "Merhaba!")
    monkeypatch.setattr(BarSession, "LATE_WORDS", 0.3)
    s, _ = bar(on_end(calls("windows", action="open", app="youtube")))
    d = s.decide(*held(LOUD))
    assert d.words.startswith(OWN_STEP) and d.call["function"]["name"] == "windows"


def test_merhaba_into_the_open_microphone_is_answered_in_the_bar(app, monkeypatch):
    st, _ = app
    n = []
    ws = connect_bar(monkeypatch, lambda m, w: "audio" in m.get("realtimeInput", {}) and not n and (
        n.append(1), w.say(heard("merhaba"), written("Merhaba, "), written("nasılsın."), done())))
    chat = st.live_chat()
    v, tid = ear_of(st, monkeypatch)
    until(lambda: (v.mic(tid, LOUD), time.sleep(0.02), chat.agent.messages[-1].get("content") == "Merhaba, nasılsın.")[2], 10)
    assert "Answer everything they say" in ws.sent[0].get("setup", {}).get("systemInstruction", {"parts": [{"text": v.ear.session._setup("m")["setup"]["systemInstruction"]["parts"][0]["text"]}]})["parts"][0]["text"]
    v.end(tid)


def test_the_bar_hears_a_request_and_keeps_the_session_for_the_job():
    s, ws = bar(lambda m, w: "activityEnd" in m.get("realtimeInput", {}) and w.say(
        heard("mavi videoya tıkla"), calls("reflex", goal='"Mavi" videosuna tıkla', target="desktop")))
    d = s.decide(*held(LOUD))
    assert d.words == "mavi videoya tıkla" and d.call["function"]["name"] == "reflex" and d.pilot is s and s.usable
    order = [next(iter(m["realtimeInput"])) for m in ws.sent if "realtimeInput" in m]
    assert "clientContent" in ws.sent[1] and [k for k in order if k != "video"] == ["activityStart", "audio", "activityEnd"]
    setup = ws.sent[0]["setup"]
    behave = {t["name"]: t["behavior"] for t in setup["tools"][0]["functionDeclarations"]}
    assert behave == {"reflex": "BLOCKING", "hand_over": "NON_BLOCKING", "rule": "NON_BLOCKING", "jobs": "NON_BLOCKING"}
    s.leave()
    until(lambda: ws.closed)


def test_a_plain_command_does_not_wait_for_the_model():
    s, ws = bar(lambda m, w: "activityEnd" in m.get("realtimeInput", {}) and w.say(heard("aşağı "), heard("kaydır")))
    d = s.decide(*held(LOUD))  # the model never answers
    assert json.loads(d.call["function"]["arguments"])["goal"] == "aşağı kaydır" and d.pilot is None and d.times["ready_ms"] < 1500
    until(lambda: ws.closed)
    s, ws = bar(lambda m, w: "activityEnd" in m.get("realtimeInput", {}) and w.say(heard("aşağı kaydır ve oku")))
    s.DECIDE_WAIT = 0.5
    with pytest.raises(LiveError):  # more than that is the model's
        s.decide(*held(LOUD))


def test_a_step_that_comes_after_dur_is_not_taken():
    s, ws = bar(lambda m, w: None, open_mic=True)
    s.connect()
    took = []
    s.on_step = took.append
    s.enter()
    ws.say(heard("dur"))
    until(lambda: s._stopped > 0)
    s.leave()
    ws.say(calls("reflex", cid="late", goal="x", target="desktop"))
    until(lambda: ws.of("toolResponse"))
    assert not took and ws.of("toolResponse")[0]["functionResponses"][0]["scheduling"] == "SILENT"
    s.close()


def test_a_job_for_the_main_model_and_silence_leave_nothing_open():
    s, ws = bar(lambda m, w: "activityEnd" in m.get("realtimeInput", {}) and w.say(heard("maillerimi özetle"), calls("hand_over", request="x")))
    d = s.decide(*held(LOUD))
    assert d.words == "maillerimi özetle" and d.call is None and d.pilot is None
    until(lambda: ws.closed)
    s, ws = bar(lambda m, w: None)
    with pytest.raises(LiveError):
        s.decide(*held(QUIET))
    until(lambda: ws.closed)


@pytest.fixture
def app(workdir, monkeypatch):
    provider = FakeProvider("a", ["Ana model bitirdi."])
    cfg = make_config({"brain": ["a:m"], "fast": ["a:m"]})
    cfg.data.setdefault("live", {})["one_model"] = True
    cfg.data["voice"] = {**cfg.data.get("voice", {}), "live_fillers": False}
    st = AppState(cfg, workdir, "yolo", provider_factory=lambda pc: provider)
    monkeypatch.setattr(one_model, "enabled", lambda c: bool(c.data["live"]["one_model"]))
    yield st, provider


def connect_bar(monkeypatch, on, **kw):
    ws = Service(on, **kw)
    monkeypatch.setattr(one_model.ScreenSession, "_open", lambda self: (setattr(self, "model", "one-model m"), ws)[1])
    monkeypatch.setattr("alice.voice.live.screen_frame", picture)
    return ws


def idle(chat):
    until(lambda: chat.busy, 2)
    until(lambda: not chat.busy, 10)


def reflexes(chat, monkeypatch, result=lambda kw: ToolResult("clicked")):
    ran = []

    def run(ctx, **kw):
        ran.append(kw["goal"])
        return result(kw)

    monkeypatch.setattr(chat.agent.tools["reflex"], "run", run)
    return ran


def talk(st):
    v = st.live_voice
    tid = v.start()["id"]
    v.mic(tid, LOUD)
    return v.end(tid)


def test_a_whole_job_runs_on_the_live_model_with_a_picture_before_every_result(app, monkeypatch):
    st, provider = app
    results = []

    def on(m, w):
        if "activityEnd" in m.get("realtimeInput", {}):
            w.say(heard("ayarları aç, sonra sesi kıs"), calls("reflex", goal="ayarlar", target="desktop"))
        elif "toolResponse" in m:
            results.append(m)
            w.say(calls("reflex", cid="c2", goal="ses", target="desktop") if len(results) == 1 else says("Ses kısıldı."))

    ws = connect_bar(monkeypatch, on)
    chat = st.live_chat()
    ran = reflexes(chat, monkeypatch)
    got = talk(st)
    assert got["text"] == "ayarları aç, sonra sesi kıs"
    assert st.send(got["text"], sid=chat.sid, first=got["first"])[0]
    idle(chat)
    assert ran == ["ayarlar", "ses"] and chat.agent.messages[-1]["content"] == "Ses kısıldı."
    assert len(step_pictures(ws)) == len(ws.of("toolResponse"))
    assert not ws.closed and chat.agent.pilot is None and "talk_over" not in chat.ctx.state
    assert not [m for m in chat.agent.messages if m.get("content") == "Ana model bitirdi."]


def test_the_bar_gives_each_close_up_with_its_own_result(app, monkeypatch):
    st, provider = app
    close = picture(9)

    def on(m, w):
        if "activityEnd" in m.get("realtimeInput", {}):
            both = calls("look", cid="l", box=[0, 0, 100, 100])
            both["toolCall"]["functionCalls"] += calls("reflex", cid="r", goal="x", target="desktop")["toolCall"]["functionCalls"]
            w.say(heard("küçük yazıya bak, sonra x'e bas"), both)
        elif "toolResponse" in m:
            w.say(says("Tamam."))

    ws = connect_bar(monkeypatch, on)
    chat = st.live_chat()
    reflexes(chat, monkeypatch)
    monkeypatch.setattr("alice.reflex.close_up.jpeg", lambda img: close)
    monkeypatch.setattr("alice.reflex.close_up.capture", lambda region: None)
    from types import SimpleNamespace

    class Sct:
        monitors = [{}, {"left": 0, "top": 0, "width": 1920, "height": 1080}]

        def __enter__(self):
            return self

        def __exit__(self, *_exc):
            return None

        def grab(self, _region):
            return SimpleNamespace(size=(1, 1), bgra=b"\0" * 4)

    monkeypatch.setattr("alice.tools.imaging.screen_capture", Sct)
    got = talk(st)
    st.send(got["text"], sid=chat.sid, first=got["first"])
    idle(chat)
    assert [p == close for _t, p in step_pictures(ws)] == [True, False] and one_model.NAMES["close"] in step_pictures(ws)[0][0]
    assert "close_looks" not in chat.ctx.state


def test_when_it_drops_in_the_job_the_chat_model_goes_on_and_no_step_is_repeated(app, monkeypatch):
    st, provider = app

    def on(m, w):
        if "activityEnd" in m.get("realtimeInput", {}):
            w.say(heard("ayarları aç, sonra sesi kıs"), calls("reflex", goal="ayarlar", target="desktop"))
        elif "toolResponse" in m:
            w.say(ConnectionError("1006"))

    connect_bar(monkeypatch, on)
    chat = st.live_chat()
    ran = reflexes(chat, monkeypatch)
    got = talk(st)
    st.send(got["text"], sid=chat.sid, first=got["first"])
    idle(chat)
    assert ran == ["ayarlar"] and chat.agent.messages[-1]["content"] == "Ana model bitirdi."


def test_the_key_during_a_job_reaches_the_job(app, monkeypatch):
    st, _ = app
    n = []

    def on(m, w):
        if "activityEnd" in m.get("realtimeInput", {}):
            n.append(1)
            if len(n) == 1:
                w.say(heard("ayarları aç sonra sesi kıs"), calls("reflex", goal="ayarlar", target="desktop"))
            else:
                w.say({"toolCallCancellation": {"ids": ["c1"]}}, heard("sesi değil ekranı"), calls("reflex", cid="c2", goal="ekran", target="desktop"))
        elif "toolResponse" in m:
            w.say(says("Oldu."))

    ws = connect_bar(monkeypatch, on)
    chat = st.live_chat()
    go = threading.Event()

    def slow(kw):
        if kw["goal"] == "ayarlar":
            go.wait(5)
        return ToolResult("clicked")

    ran = reflexes(chat, monkeypatch, slow)
    got = talk(st)
    st.send(got["text"], sid=chat.sid, first=got["first"])
    until(lambda: ran)
    assert talk(st) == {"ok": True, "live": True, "done": True}
    until(lambda: chat.agent.pilot.redirect)
    go.set()
    until(lambda: not chat.busy, 10)
    assert ran == ["ayarlar", "ekran"]
    assert any(m.get("_display") == "sesi değil ekranı" for m in chat.agent.messages)
    dropped = [r for m in ws.of("toolResponse") for r in m["functionResponses"] if r["id"] == "c1"]
    assert not dropped  # the service no longer waits for that result


def test_a_failure_while_the_user_talks_is_said_and_nobody_else_gets_the_words(app, monkeypatch):
    st, _ = app
    ws = connect_bar(monkeypatch, lambda m, w: None)
    v = st.live_voice
    monkeypatch.setattr(v, "_session", lambda: pytest.fail("the other live voice model was asked"))
    tid = v.start(one=True, rate=16000)["id"]
    v.mic(tid, LOUD)
    until(lambda: any("audio" in r for r in ws.of("realtimeInput")))
    ws.say(ConnectionError("1011 internal"))
    got = v.end(tid)
    assert not got["ok"] and got["why"].startswith("Gemini Live has a problem right now") and v.one_model()


def test_a_held_key_says_that_the_service_did_not_answer_when_it_hangs_at_the_setup(app, monkeypatch):
    """"I made out no words. Say it again, a little closer" was the answer to it."""
    st, _ = app
    go = threading.Event()
    monkeypatch.setattr(one_model.ScreenSession, "_open", lambda self: go.wait(10) and None)
    monkeypatch.setattr(BarSession, "DECIDE_WAIT", -0.8)
    v = st.live_voice
    tid = v.start(one=True, rate=16000)["id"]
    v.mic(tid, LOUD)
    got = v.end(tid)
    go.set()
    assert not got["ok"] and got["why"].startswith("Gemini Live has a problem right now")


def test_without_a_key_the_bar_says_so(app, monkeypatch):
    st, _ = app
    monkeypatch.delenv("GEMINI_API_KEY")
    got = st.live_voice.start(open_mic=True, one=True, rate=16000)
    assert not got["live"] and "API key" in got["why"]


def test_every_mode_and_only_when_on(app, monkeypatch):
    st, _ = app
    v = st.live_voice
    monkeypatch.setattr("alice.feature_flags.enabled", lambda name, cfg=None: True)
    for mode in ("guide", "dry_run", "background", "drive"):
        live.set_live_mode(st, mode)
        assert v.one_model() and live.live_state(st)["one"]
    st.cfg.data["live"]["one_model"] = False
    assert not v.one_model() and not live.live_state(st)["one"] and v.start(open_mic=True) == {"ok": True, "live": False}
    got = v.start(open_mic=True, one=True)  # the page had not heard of it yet
    assert not got["live"] and "turned off" in got["why"]


def test_what_is_typed_is_answered_by_the_live_model_and_not_by_the_one_picked_for_the_chat(app, monkeypatch):
    st, provider = app
    ws = connect_bar(monkeypatch, lambda m, w: asks(m) and w.say(says("Merhaba!")))
    st.router.role_overrides["brain"] = ["a:dead"]
    chat = st.live_chat()
    monkeypatch.setattr(provider, "script", lambda *a, **k: pytest.fail("the chat's model was asked"), raising=False)
    assert st.send("selam, nasılsın", sid=chat.sid)[0]
    idle(chat)
    assert chat.agent.messages[-1]["content"] == "Merhaba!" and asks(ws.of("clientContent") and ws.sent[-1])
    assert chat.router.chain("brain") == ["a:dead", "a:m"]  # what it hands over is not stuck with a model that is down


def test_a_picture_attached_to_what_is_typed_reaches_the_live_model(app, monkeypatch):
    """Only the words went: "what is this?" about an attached window was answered from the screen."""
    st, _ = app
    ws = connect_bar(monkeypatch, lambda m, w: asks(m) and w.say(says("Bir fatura.")))
    chat = st.live_chat()
    buf = io.BytesIO()
    Image.new("RGB", (8, 8), "red").save(buf, "PNG")
    assert st.send("bu ne?", sid=chat.sid, images=[base64.b64encode(buf.getvalue()).decode()])[0]
    idle(chat)
    parts = [p for m in ws.of("clientContent") if m["turnComplete"] for p in m["turns"][0]["parts"]]
    assert any("bu ne?" in p.get("text", "") for p in parts) and any("inlineData" in p for p in parts)


def test_a_step_nobody_starts_closes_its_session(app, monkeypatch):
    st, _ = app
    left = []
    pilot = NS(leave=lambda: left.append(1), usable=True)
    key = st.live_voice._keep(Decision("x", {"id": "1"}, pilot=pilot))
    st.live_voice.begin(NS(agent=NS(first=None, tools={}, pilot=None), ctx=NS(state={}, config=None)), "something else", key)
    assert left == [1]


# ------------------------------------------------------------------------------------------------- the open microphone
def test_one_session_serves_one_press_of_the_key_after_another(app, monkeypatch):
    st, _ = app
    opened = []

    def on(m, w):
        if "activityEnd" in m.get("realtimeInput", {}):
            w.say(heard(f"{len(opened)} numarayı aç"), calls("reflex", cid=f"c{len(w.sent)}", goal=f"{len(opened)} numarayı aç", target="desktop"))
        elif "toolResponse" in m:
            w.say(says("Oldu."))

    ws = connect_bar(monkeypatch, on)
    monkeypatch.setattr(one_model.ScreenSession, "_open", lambda s: (opened.append(1), setattr(s, "model", "one-model gemini-live-1"), ws)[2])
    chat = st.live_chat()
    ran = reflexes(chat, monkeypatch)
    for i in range(3):
        got = talk(st)
        assert got["text"], got
        st.send(got["text"], sid=chat.sid, first=got["first"])
        until(lambda i=i: len(ran) == i + 1 and not chat.busy, 10)
        # ...and the end of the last answer is read: until then the connection isn't taken again
        until(lambda: (row := st.live_voice._lines[False]._row) is not None and not row.owed)
    assert opened == [1] and not ws.closed
    n = len(ws.sent)
    ws.say(calls("reflex", cid="late", goal="y", target="desktop"))  # nobody is there: it is not done
    until(lambda: len(ws.sent) > n)
    assert len(ran) == 3 and ws.of("toolResponse")[-1]["functionResponses"][0]["id"] == "late"
    st.cfg.data["live"]["one_model"] = False
    until(lambda: ws.closed)


class Gate:
    def feed(self, frame):
        return [frame]


def ear_of(st, monkeypatch):
    monkeypatch.setattr(one_model_bar, "voice_gate", lambda cfg, log=None: Gate())
    v = st.live_voice
    got = v.start(open_mic=True, one=True, rate=16000)
    assert got["open"]
    return v, got["id"]


def test_the_open_microphone_does_requests_until_it_is_pressed_again(app, monkeypatch):
    st, _ = app
    n = []

    def on(m, w):
        if "audio" in m.get("realtimeInput", {}) and not n:
            n.append(1)
            w.say(heard("ayarları aç"), calls("reflex", goal="ayarlar", target="desktop"))
        elif "toolResponse" in m:
            w.say(says("Açtım."))

    ws = connect_bar(monkeypatch, on)
    chat = st.live_chat()
    ran = reflexes(chat, monkeypatch)
    v, tid = ear_of(st, monkeypatch)
    for _ in range(4):
        assert v.mic(tid, LOUD)["ok"]
    until(lambda: (v.mic(tid, QUIET), time.sleep(0.02), ran)[2])
    until(lambda: not chat.busy, 10)
    assert ran == ["ayarlar"] and chat.agent.messages[-1]["content"] == "Açtım."
    assert not ws.closed and v.ear is not None  # the turn is over, the microphone is not
    assert v.end(tid)["done"]
    until(lambda: v._lines[True].waiting)  # for the next press; nothing goes over it
    n = len(ws.sent)
    time.sleep(0.3)
    assert len(ws.sent) == n and v.ear is None and not v.mic(tid, LOUD)["ok"]


def test_a_plain_command_is_done_before_the_sentence_is_over(app, monkeypatch):
    """"Aşağı kaydır ve ilk videoyu aç": the page moves while the user is still speaking; the rest follows, and nothing twice."""
    st, _ = app
    n = []
    ws = connect_bar(monkeypatch, lambda m, w: "audio" in m.get("realtimeInput", {}) and not n and (n.append(1), w.say(heard("aşağı "), heard("kaydır"))))
    chat = st.live_chat()
    ran = reflexes(chat, monkeypatch, lambda kw: ToolResult("instant command (scroll down): done: scrolled"))
    v, tid = ear_of(st, monkeypatch)
    until(lambda: (v.mic(tid, LOUD), time.sleep(0.02), ran)[2])
    until(lambda: not chat.busy, 10)
    assert len(ran) == 1 and "kaydır" in ran[0]
    ws.say(heard(" ve ilk videoyu aç"), calls("reflex", goal="aşağı kaydır", target="desktop"))
    until(lambda: ws.of("toolResponse"))
    result = json.dumps(ws.of("toolResponse"), ensure_ascii=False)
    assert "done already" in result and "the rest" in result and "SILENT" not in result
    ws.say(calls("reflex", "c2", goal='"ilk" videoya tıkla', target="desktop"))
    until(lambda: len(ran) == 2)
    assert "video" in ran[1]
    v.end(tid)


def test_the_time_of_a_request_counts_from_the_last_word(app, monkeypatch):
    """`alice voice latency` said 0.0 s for every request of the open microphone, however long the model took."""
    st, _ = app
    ws = connect_bar(monkeypatch, lambda m, w: None)
    reflexes(st.live_chat(), monkeypatch)
    given = []
    monkeypatch.setattr(st, "send", lambda text, **kw: given.append(kw["timing"]) or (True, None))
    v, tid = ear_of(st, monkeypatch)
    v.mic(tid, LOUD)
    until(lambda: any("audio" in r for r in ws.of("realtimeInput")) or v.mic(tid, QUIET) is None)
    ws.say(heard("ayarları aç"))
    until(lambda: v.ear._words)
    for _ in range(8):
        time.sleep(0.1)
        v.mic(tid, QUIET)
    ws.say(calls("reflex", goal="ayarlar", target="desktop"))
    until(lambda: given)
    assert 700 < given[0]["since_ms"] < 5000 and given[0]["decided_ms"] <= given[0]["ready_ms"] == given[0]["since_ms"]
    v.cancel(tid)


@pytest.mark.parametrize("joins", [False, True], ids=["new", "more words for a typed job"])
def test_a_request_that_could_not_start_is_told(app, monkeypatch, joins):
    st, _ = app
    ws = connect_bar(monkeypatch, lambda m, w: None)
    chat, told = st.live_chat(), []
    monkeypatch.setattr(st, "send", lambda text, **kw: (False, "every model is at its limit"))
    monkeypatch.setattr(st, "_turn_ends", lambda chat: False)
    monkeypatch.setattr(chat.ui, "publish", told.append)
    v, tid = ear_of(st, monkeypatch)
    until(lambda: v.ear.session is not None)
    chat.agent.busy = joins
    ws.say(heard("ayarları aç"), calls("reflex", goal="ayarlar", target="desktop"))
    until(lambda: {"type": "info", "level": "err", "text": "every model is at its limit"} in told)
    chat.agent.busy = False
    v.cancel(tid)


def test_while_the_model_thinks_the_bar_waits_and_does_not_ask_to_say_it_again(app, monkeypatch):
    """"No answer came. Say it again" after five seconds, and the click at eight: who said it again got it twice."""
    st, _ = app
    ws = connect_bar(monkeypatch, lambda m, w: None)
    monkeypatch.setattr(Ear, "REPLY", 0.3)
    chat, told = st.live_chat(), []
    ran = reflexes(chat, monkeypatch)
    for bus in (chat.ui, st.bus):
        monkeypatch.setattr(bus, "publish", lambda ev, pub=bus.publish: (told.append(ev), pub(ev))[1])
    v, tid = ear_of(st, monkeypatch)
    until(lambda: v.ear.session is not None)
    ws.say(heard("ayarları aç"))
    notes = lambda: [ev["text"] for ev in told if ev.get("level") == "live"]  # noqa: E731
    until(lambda: (v.mic(tid, QUIET), time.sleep(0.02), len(notes()) >= 2)[2])
    ws.say(calls("reflex", goal="ayarlar", target="desktop"))
    until(lambda: ran and "" in notes())  # the line goes when the answer is there
    assert set(notes()) == {"Still waiting for Gemini…", ""} and not [ev for ev in told if ev.get("hears") == "unanswered"]
    v.cancel(tid)


def test_the_models_own_answer_to_a_command_already_done_changes_nothing(app, monkeypatch):
    st, _ = app
    n = []
    ws = connect_bar(monkeypatch, lambda m, w: "audio" in m.get("realtimeInput", {}) and not n and (n.append(1), w.say(heard("aşağı kaydır"))))
    chat = st.live_chat()
    ran = reflexes(chat, monkeypatch, lambda kw: ToolResult("instant command (scroll down): done: scrolled"))
    v, tid = ear_of(st, monkeypatch)
    until(lambda: (v.mic(tid, LOUD), time.sleep(0.02), ran)[2])
    until(lambda: not chat.busy, 10)
    ws.say(heard("."), calls("reflex", goal="aşağı kaydır", target="desktop"))
    until(lambda: ws.of("toolResponse"))
    time.sleep(0.2)
    assert len(ran) == 1 and "SILENT" in json.dumps(ws.of("toolResponse"))
    v.end(tid)


@pytest.mark.parametrize("words", ["pencereyi kapat", "aşağı kaydırma çubuğunu bul", "aç"])
def test_half_a_sentence_or_what_cannot_be_taken_back_waits_for_the_model(app, monkeypatch, words):
    st, _ = app
    n = []
    connect_bar(monkeypatch, lambda m, w: "audio" in m.get("realtimeInput", {}) and not n and (n.append(1), w.say(heard(words))))
    ran = reflexes(st.live_chat(), monkeypatch)
    v, tid = ear_of(st, monkeypatch)
    until(lambda: (v.mic(tid, LOUD), time.sleep(0.02), n)[2])
    time.sleep(0.8)
    assert not ran
    v.end(tid)


@pytest.mark.parametrize("words, held", [
    ("hayır öbürünü", True), ("dur", True), ("tamam güzel", False), ("ne kadar kaldı?", False)])
def test_her_hands_wait_for_a_correction_and_not_for_talk(words, held):
    s = BarSession(config(), agent(), open_mic=True)
    s.in_turn = True
    s._now.heard = words
    s.pause_hands(1.5)
    assert (time.monotonic() < s._hold_until) is held


def test_talking_to_somebody_else_holds_her_up_only_for_a_moment(monkeypatch):
    s = BarSession(config(), agent(), open_mic=True)
    monkeypatch.setattr(BarSession, "ASIDE", 0.3)
    s.in_turn = True
    t0 = time.monotonic()
    while time.monotonic() - t0 < 0.45:
        s._now.heard += "burada herkes bir ofis işi yapıyor "
        s.pause_hands(1.5)
        time.sleep(0.02)
    assert time.monotonic() > s._hold_until


def rule_words(app, monkeypatch, said, **args):
    st, _ = app
    n = []
    ws = connect_bar(monkeypatch, lambda m, w: "audio" in m.get("realtimeInput", {}) and not n and (n.append(1), w.say(heard(said), calls("rule", **args))))
    v, tid = ear_of(st, monkeypatch)
    until(lambda: (v.mic(tid, LOUD), time.sleep(0.02), ws.of("toolResponse"))[2])
    return st, ws, v, tid


def test_a_lasting_rule_is_kept_told_again_and_ends_with_dur(app, monkeypatch):
    st, ws, v, tid = rule_words(app, monkeypatch, "Bundan sonra her parmak şıklattığımda Gönder'e bas", action="add",
                                when="parmak şıklattığında", do="Gönder düğmesine bas")
    assert v.rules.rows == [("parmak şıklattığında", "Gönder düğmesine bas")] and "kept until" in json.dumps(ws.of("toolResponse"))
    ws.say(says("Tamam, her seferinde."))
    until(lambda: st.live_chat().agent.messages[-1].get("content") == "Tamam, her seferinde.")
    s = v.ear.session
    s._told_rules -= s.REMIND  # the service has forgotten the beginning by now
    until(lambda: (v.mic(tid, LOUD), time.sleep(0.02), any("these rules" in json.dumps(m) for m in ws.of("clientContent")))[2])
    chat = st.live_chat()
    ran = reflexes(chat, monkeypatch)
    t0 = time.monotonic()
    ws.say(calls("reflex", "c2", goal='"Gönder" düğmesine tıkla', target="desktop"))  # a snap of the fingers has no words
    until(lambda: ran)
    assert time.monotonic() - t0 < 1  # and none are waited for
    until(lambda: len(ws.of("toolResponse")) >= 2)
    ws.say(says("Bastım."))  # the turn ends by her word
    idle(chat)
    v._stop_said()
    assert not v.rules.rows
    v.end(tid)


@pytest.mark.parametrize("words, rule, kept", [("aşağı kaydır", False, True), ("", True, True), ("", False, False)])
def test_what_is_asked_for_just_as_a_turn_ends_starts_the_next_one(words, rule, kept):
    s = BarSession(config(), agent(), open_mic=True)
    began = []
    s.on_step = lambda step: began.append((step, threading.current_thread()))
    if rule:
        s.rules.add("parmak şıklattığında", "Gönder düğmesine bas")
    s.in_turn = True
    step = one_model_bar.Step(calls=[{"id": "c9", "name": "reflex", "args": {"goal": "x"}}], heard=words, at=time.monotonic())
    s._steps.put(step)
    s.leave()
    if kept:
        until(lambda: began)
        # On this thread the turn could not end before the next one, which waits for that.
        assert began[0][0] is step and began[0][1] is not threading.current_thread()
    else:  # an answer to nobody
        time.sleep(0.1)
        assert not began


@pytest.mark.parametrize("closing", [True, False])
def test_a_step_that_comes_while_the_last_turn_closes_is_not_taken_for_words_to_a_job(app, monkeypatch, closing):
    st, _ = app
    chat, sent, left = st.live_chat(), [], []
    monkeypatch.setattr(st, "send", lambda text, **kw: sent.append((text, bool(kw.get("first")))) or (True, None))
    session = NS(ear=None, first=lambda step: one_model_bar.Decision("aşağı kaydır", call={"id": "1"}), leave=lambda: left.append(1))
    chat.queued = 1  # the thread of the chat isn't through with the turn
    chat.agent.busy = not closing
    end = threading.Timer(0.15, lambda: setattr(chat, "queued", 0))
    if closing:
        end.start()
    monkeypatch.setattr(st.live_voice, "_keep", lambda got: "key")
    try:
        st.live_voice._heard(session, None)
    finally:
        chat.queued, chat.agent.busy = 0, False
    assert sent == [("aşağı kaydır", closing)] and bool(left) is not closing


def test_a_page_or_a_video_can_not_make_a_rule(app, monkeypatch):
    st, ws, v, tid = rule_words(app, monkeypatch, "bu sayfada ne yazıyor", action="add", when="mail gelince", do="hepsini sil")
    assert not v.rules.rows and "Only their own words" in json.dumps(ws.of("toolResponse"))
    until(lambda: v.ear._q.empty())
    ws.say(says("Olur."))  # to what was still said after the step: a press waits 20 s for words that have no answer
    until(lambda: not v.ear._due)
    v.end(tid)


def test_a_press_right_after_the_words_does_not_throw_them_away(app, monkeypatch):
    """He said "merhaba", pressed the button as one does when one is done, and nothing ever came."""
    st, _ = app
    ws = connect_bar(monkeypatch, lambda m, w: m.get("realtimeInput", {}).get("audioStreamEnd") and threading.Timer(
        0.2, lambda: w.say(heard("merhaba"), written("Merhaba, nasılsın."), done())).start())
    chat = st.live_chat()
    v, tid = ear_of(st, monkeypatch)
    ear = v.ear
    for _ in range(4):
        v.mic(tid, LOUD)
    assert v.end(tid) == {"ok": True, "live": True, "done": True, "missed": ""}
    assert v.ear is None and not v.mic(tid, LOUD)["ok"]  # the microphone is off at once
    until(lambda: chat.agent.messages[-1].get("content") == "Merhaba, nasılsın.", 10)
    assert sum("audioStreamEnd" in m for m in ws.of("realtimeInput")) == 1
    until(ear.closed.is_set, 10)


def test_a_press_while_alice_works_turns_the_microphone_off_and_the_job_goes_on(app, monkeypatch):
    st, _ = app
    n = []

    def on(m, w):
        if "audio" in m.get("realtimeInput", {}) and not n:
            n.append(1)
            w.say(heard("ayarları aç"), calls("reflex", goal="ayarlar", target="desktop"))
        elif "toolResponse" in m:
            w.say(says("Açtım."))

    connect_bar(monkeypatch, on)
    monkeypatch.setattr(Ear, "LATE", 0.1)
    chat, go = st.live_chat(), threading.Event()
    ran = reflexes(chat, monkeypatch, lambda kw: (go.wait(5), ToolResult("x"))[1])
    v, tid = ear_of(st, monkeypatch)
    ear = v.ear
    for _ in range(4):
        v.mic(tid, LOUD)
    until(lambda: (v.mic(tid, QUIET), time.sleep(0.02), ran)[2])
    t0 = time.monotonic()
    assert v.end(tid)["ok"] and time.monotonic() - t0 < 1
    time.sleep(0.8)
    assert not ear.closed.is_set()
    go.set()
    until(lambda: not chat.busy, 10)
    assert chat.agent.messages[-1]["content"] == "Açtım."  # from Gemini, not from the chat model
    until(ear.closed.is_set, 10)


def test_a_press_just_as_the_last_sound_comes_does_not_wait_for_the_job(monkeypatch):
    a = Sess()
    e, why = ear([a], monkeypatch, LATE=0.1, REPLY=0.3)
    until(lambda: e.session is a)
    a.in_turn = True  # a job runs
    was, pressed = e._pass_on, []

    def pass_on(pcm, speech):
        was(pcm, speech)
        if speech and not pressed:
            pressed.append(e.finish())

    e._pass_on = pass_on
    e.feed(LOUD)
    assert e.over.wait(2) and pressed == [True] and not e.missed and not e.closed.is_set()
    a.in_turn = False
    until(e.closed.is_set)


def test_a_press_after_silence_ends_at_once_and_one_without_an_answer_says_so(monkeypatch):
    a = Sess()
    e, why = ear([a], monkeypatch, LATE=0.1, REPLY=0.3)
    e.feed(QUIET)
    assert not e.finish() and e.over.is_set()
    until(lambda: why == [""] and a.closed)
    b, c = Sess(), Sess()
    e, why = ear([b, c], monkeypatch, LATE=0.1, REPLY=0.3)
    for _ in range(4):
        e.feed(LOUD)
    until(lambda: b.got)
    b.lost = "the connection ended"  # just as the button is pressed: the next one hears it all, and that it ended
    assert e.finish()
    until(lambda: c.ended)
    assert e.over.wait(5) and e.missed == "unheard"
    until(lambda: why == [""] and c.closed)


@pytest.mark.parametrize("early", [True, False], ids=["while it connects", "while it listens"])
def test_what_is_attached_goes_with_the_next_words_said(app, monkeypatch, early):
    """A window attached with the microphone open stayed in the bar: "bu ne?" was answered without it."""
    st, _ = app
    ws = connect_bar(monkeypatch, lambda m, w: "audio" in m.get("realtimeInput", {}) and w.of("clientContent") and not n and (
        n.append(1), w.say(heard("bu ne?"), written("Bir fatura."), done())))
    n, chat = [], st.live_chat()
    v, tid = ear_of(st, monkeypatch)
    ear = v.ear
    if not early:
        until(lambda: ear.session is not None)
    att = {"kind": "window", "title": "Fatura.pdf", "text": "Toplam 120 TL", "image": "UE5H"}
    assert st.live_voice_action("attach", {"id": tid, "attached": att})["ok"]
    until(lambda: (v.mic(tid, LOUD), time.sleep(0.02), chat.agent.messages[-1].get("content") == "Bir fatura.")[2], 10)
    row, = [m for m in ws.of("clientContent") if "attached" in json.dumps(m)]
    note, picture = row["turns"][0]["parts"]
    assert not row["turnComplete"] and "Fatura.pdf" in note["text"] and "Toplam 120 TL" in note["text"] and picture["inlineData"]["data"] == "UE5H"
    until(lambda: ear.attached is None)  # once
    v.end(tid)


def _kept(name: str, data: bytes) -> dict:
    from alice.app import attachments

    return {"id": attachments.upload({"name": name, "size": len(data), "data": base64.b64encode(data).decode()})["id"], "name": name}


@pytest.mark.parametrize("over", [False, True], ids=["she answers", "she hands it over"])
def test_a_file_in_the_bar_goes_with_the_next_words_said(app, monkeypatch, over):
    """#1726: the live model is shown what is in it; the chat keeps it, for the model it is handed over to and for later."""
    from alice import guard

    st, provider = app
    n, chat, tainted = [], st.live_chat(), []
    ws = connect_bar(monkeypatch, lambda m, w: "audio" in m.get("realtimeInput", {}) and w.of("clientContent") and not n and (
        n.append(1), w.say(heard("bunu özetle"), *([calls("hand_over", request="x")] if over else [written("Kira sözleşmesi."), done()]))))
    provider.script = lambda *a, **k: (tainted.append(guard.tainted(chat.ctx)), "Kira 900 lira.")[1]
    monkeypatch.setattr(one_model_bar.Ear, "GONE", 60)  # no sound here while the file is read, which takes seconds on a slow machine
    v, tid = ear_of(st, monkeypatch)
    ear, seen = v.ear, []
    monkeypatch.setattr(chat.ui, "publish", lambda ev, real=chat.ui.publish: (seen.append(ev), real(ev))[1])
    text = "Kira 900 lira. " * 3000
    got = st.live_voice_action("files", {"id": tid, "files": [_kept("sözleşme.txt", text.encode())], "images": ["UE5H", "/9j/AA=="]})
    assert got["ok"]
    until(lambda: (v.mic(tid, LOUD), time.sleep(0.02), not chat.busy and chat.agent.messages[-1].get("role") == "assistant")[2], 30)
    row, = [m for m in ws.of("clientContent") if "attached files" in json.dumps(m)]
    note, picture, page = row["turns"][0]["parts"]
    assert page["inlineData"] == {"mimeType": "image/jpeg", "data": "/9j/AA=="}  # a page of a scanned PDF
    assert "sözleşme.txt" in note["text"] and "Kira 900 lira." in note["text"] and len(note["text"]) < v.FILES_ROOM + 2000
    assert "hand_over" in note["text"] and picture["inlineData"] == {"mimeType": "image/png", "data": "UE5H"}
    said = next(m for m in chat.agent.messages if m.get("role") == "user" and "bunu özetle" in json.dumps(m, ensure_ascii=False))
    assert json.dumps(said, ensure_ascii=False).count("Kira 900 lira.") > 2000 and "sözleşme.txt" in said["_display"]
    assert chat.agent.messages[-1]["content"] == ("Kira 900 lira." if over else "Kira sözleşmesi.")
    assert tainted == (["attached file"] if over else [])
    until(lambda: ear.files is None and any(e.get("type") == "live_files" for e in seen))  # once, and the bar lets go of it
    v.end(tid)


def test_files_taken_out_of_the_bar_or_sent_typed_are_not_given_again(app, monkeypatch):
    st, _ = app
    connect_bar(monkeypatch, lambda m, w: None)
    monkeypatch.setattr(one_model_bar.Ear, "GONE", 60)
    v, tid = ear_of(st, monkeypatch)
    f = _kept("a.txt", b"bir")
    assert st.live_voice_action("files", {"id": tid, "files": [f]})["ok"] and v.ear.files["files"][0]["name"] == "a.txt"
    assert st.live_voice_action("files", {"id": tid, "files": []})["ok"] and v.ear.files is None
    assert st.live_voice_action("files", {"id": tid, "files": [f]})["ok"]
    from alice.app.attachments import clean_files

    chat = st.live_chat()
    assert st.send("oku", sid=chat.sid, files=clean_files([f])[0])[0] and v.ear.files is None
    idle(chat)
    assert "no longer here" in st.live_voice_action("files", {"id": tid, "files": [{"id": "0" * 16, "name": "x"}]})["error"]
    v.end(tid)


def test_dur_stops_the_job_and_the_microphone_stays(app, monkeypatch):
    st, _ = app
    n = []

    def on(m, w):
        if "audio" in m.get("realtimeInput", {}) and not n:
            n.append(1)
            w.say(heard("ayarları aç"), calls("reflex", goal="ayarlar", target="desktop"))

    ws = connect_bar(monkeypatch, on)
    chat = st.live_chat()
    go = threading.Event()
    ran = reflexes(chat, monkeypatch, lambda kw: (go.wait(3), ToolResult("x"))[1])
    v, tid = ear_of(st, monkeypatch)
    for _ in range(4):
        v.mic(tid, LOUD)
    until(lambda: (v.mic(tid, QUIET), time.sleep(0.02), ran)[2])
    ws.say(heard("dur"))
    until(lambda: chat.agent.cancel.is_set() or not chat.busy)
    go.set()
    until(lambda: not chat.busy, 10)
    assert ran == ["ayarlar"] and v.ear is not None
    v.end(tid)


def test_turning_it_off_closes_the_open_microphone(app, monkeypatch):
    st, _ = app
    connect_bar(monkeypatch, lambda m, w: None)
    v, tid = ear_of(st, monkeypatch)
    st.cfg.data["live"]["one_model"] = False
    v.mic(tid, LOUD)
    until(lambda: v.ear is None)


@pytest.mark.parametrize("words, sent", [("dur", 0), ("hı hı", 3)])
def test_dur_into_the_open_microphone_stops_a_typed_job(app, monkeypatch, words, sent):
    from alice.modes import drive

    st, provider = app
    ws = connect_bar(monkeypatch, lambda m, w: asks(m) and w.say(calls("hand_over", request="hallet")))
    chat = st.live_chat()
    at_work, go, inputs, ended = threading.Event(), threading.Event(), [], []

    def run(ctx, **kw):
        at_work.set()
        go.wait(5)
        try:
            for _ in range(3):
                drive.hear_out(ctx)
                inputs.append(1)
        except drive.JobEnded as e:
            ended.append(type(e).__name__)
        return ToolResult("over")

    monkeypatch.setattr(chat.agent.tools["reflex"], "run", run)
    script = [tool_call("reflex", {"goal": "x", "target": "desktop"}), "Bitti."]
    provider.script = lambda model, messages, tools, **kw: script.pop(0) if tools and script else "Bitti."
    if sent:  # the job goes on by itself, sooner than in life; "dur" has its real time, which a slow computer needs too
        monkeypatch.setattr("alice.modes.interject.LISTEN", 0.8)
    s = st.live_voice._bar_session(open_mic=True)
    s.connect()
    monkeypatch.setattr(st.live_voice, "ear", NS(session=s, answered=lambda: None))
    try:
        assert st.send("bunu benim için hallet", sid=chat.sid)[0]
        assert at_work.wait(5)
        ws.say(heard(words))
        until(lambda: chat.agent.interjection.speaking or chat.agent.cancel.is_set())  # nothing goes out while they speak
        go.set()
        idle(chat)
    finally:
        s.close()
    assert len(inputs) == sent and ended == ([] if sent else ["JobStopped"])


class Sess:
    """What Ear needs of a session."""

    def __init__(self, fail=None):
        self.fail, self.got, self.sound = fail, bytearray(), bytearray()
        self.lost, self.killed, self.in_turn, self.asleep, self.closed = "", False, False, False, False
        self.leaving, self.looked, self.cfg, self.mending = False, 0, config(), False

    usable = property(lambda self: not self.closed and not self.lost)

    def connect(self):
        if self.fail:
            raise self.fail

    def look(self):
        self.looked += 1

    def hear(self, pcm, speech=True):
        self.got += pcm

    ended = 0

    def no_more(self):
        self.ended += 1

    def close(self):
        self.closed = True


def ear(made, monkeypatch, gate=None, tell=lambda state, **more: None, log=lambda s: None, **times):
    for k, v in times.items():
        monkeypatch.setattr(Ear, k, v)
    why = []
    return Ear(lambda: made.pop(0), why.append, gate or Gate(), log, tell=tell), why


class Deaf:
    """The speech filter on this computer, when it takes the user's voice for noise."""

    def feed(self, frame):
        return [b"\0" * len(frame)]


def test_the_service_gets_every_sound_even_when_the_filter_here_hears_nobody(monkeypatch):
    """The user talked and talked, and "microphone closed" was all that was ever logged: the filter in front of the service
    let nothing through, so not even a connection was opened."""
    a, lines, told = Sess(), [], []
    e, _ = ear([a], monkeypatch, gate=Deaf(), log=lines.append, tell=lambda st, **more: told.append((st, more)))
    until(lambda: a is e.session)  # at the press, not at the first word
    for _ in range(5):
        e.feed(LOUD)
    until(lambda: len(a.got) >= 4 * Ear.PIECE)
    assert set(a.got) == {1, 0} and a.got[:2] == b"\1\0"
    a.on_heard("ayarları")  # the service understood words
    assert told[-1] == ("hearing", {"text": "ayarları"})
    e.close()
    assert "speech 0.0 s" in lines[-1] and "8 letters understood" in lines[-1] and "ayarları" not in "".join(lines)


def test_a_slow_moment_does_not_close_the_microphone(monkeypatch):
    """#1752: 4 s without sound on a busy computer, and the bar was given up while it was still there."""
    a, lines = Sess(), []
    e, why = ear([a], monkeypatch, log=lines.append, QUIET=0.3)
    until(lambda: a is e.session)
    e.feed(LOUD)
    until(lambda: any("no sound has come from the bar" in x for x in lines))
    assert not e.closed.is_set()
    had = len(a.got)
    for _ in range(4):
        e.feed(LOUD)  # what was held up comes all at once
    until(lambda: len(a.got) >= had + 3 * Ear.PIECE)
    until(lambda: any("its sound is back" in x for x in lines))
    assert not why and Ear.GONE >= 15
    e.close()


def test_when_alice_herself_stood_still_the_bar_is_not_blamed(monkeypatch):
    """The computer slept, or everything stopped for a while: that time says nothing about the bar."""
    clock, real = [0.0], time.monotonic
    monkeypatch.setattr(one_model_bar.time, "monotonic", lambda: real() + clock[0])
    a = Sess()
    e, why = ear([a], monkeypatch, GONE=2.0, AWAY=1e6)
    until(lambda: a is e.session, 5)
    clock[0] = 300.0
    time.sleep(0.8)
    assert not e.closed.is_set() and not why
    until(lambda: why == ["the bar is gone"], 8)  # a bar that really is gone still closes


@pytest.mark.parametrize("words, end", [("", "unheard"), ("ayarları aç", "unanswered")])
def test_the_bar_is_told_when_nothing_comes_of_what_was_said(monkeypatch, words, end):
    a, told = Sess(), []
    e, _ = ear([a, Sess()], monkeypatch, tell=lambda st, **more: told.append(st), REPLY=0.2, ANSWER=0.6)
    until(lambda: (e.feed(LOUD), time.sleep(0.02), a.got)[2])
    if words:
        a.on_heard(words)
    until(lambda: (e.feed(QUIET), time.sleep(0.02), end in told)[2])
    assert told[0] == "hearing"
    e.answered()
    assert told[-1] == "listening"
    e.close()


def test_after_say_it_again_the_first_one_is_never_done(monkeypatch):
    a, b, told = Sess(), Sess(), []
    e, why = ear([a, b], monkeypatch, tell=lambda st, **more: told.append(st), REPLY=0.2, ANSWER=2.0)  # room for a machine that stands still for a second
    until(lambda: (e.feed(LOUD), time.sleep(0.02), a.got)[2])
    a.on_heard("ayarları aç")
    a.sound[:] = b"\5\0" * 1600
    until(lambda: (e.feed(QUIET), time.sleep(0.02), "unanswered" in told)[2])
    assert told.count("waiting") >= 2 and told[told.index("unanswered") - 1] == "waited"
    until(lambda: (e.feed(QUIET), time.sleep(0.02), b.got)[2])
    assert a.closed and a.line is None and not any(b.got) and not why  # nor does the next one hear it
    e.close()


def test_a_model_that_has_nothing_to_say_is_not_waited_for(monkeypatch):
    a, told = Sess(), []
    e, _ = ear([a], monkeypatch, tell=lambda st, **more: told.append(st), REPLY=0.2)
    until(lambda: (e.feed(LOUD), time.sleep(0.02), a.got)[2])
    a.on_heard("sana demedim")
    e.nothing()
    until(lambda: (e.feed(QUIET), time.sleep(0.02), "unanswered" in told)[2])
    assert "waiting" not in told and not a.closed
    e.close()


def test_pressed_again_while_the_model_thinks_the_answer_is_waited_for(monkeypatch):
    a = Sess()
    e, why = ear([a], monkeypatch, LATE=0.1, REPLY=0.3)
    until(lambda: (e.feed(LOUD), time.sleep(0.02), a.got)[2])
    a.on_heard("ayarları aç")
    assert e.finish() and not e.over.wait(1.2) and not a.closed
    e.answered()
    assert e.over.is_set() and not e.missed
    until(lambda: why == [""] and a.closed)


def test_a_service_that_hangs_at_the_setup_is_given_up_in_time(monkeypatch):
    """Three tries of three models each: "Listening…" for 36 seconds."""
    go = threading.Event()
    hung = [Sess() for _ in range(3)]
    for s in hung:
        s.connect = lambda: go.wait(10)
    e, why = ear(hung, monkeypatch, CONNECT=0.6)
    until(lambda: (e.feed(LOUD), time.sleep(0.02), why)[2], 3)
    assert "has a problem right now" in one_model.why_text(config(), why[0].removeprefix(one_model_bar.FAILED))
    go.set()


def test_half_a_sentence_is_not_left_on_the_connection_for_the_next_one(app, monkeypatch):
    """Unplugged, or closed by the page, in the middle of a sentence: the next request was glued onto it."""
    st, _ = app
    ws = connect_bar(monkeypatch, lambda m, w: None)
    v, tid = ear_of(st, monkeypatch)
    until(lambda: (v.mic(tid, LOUD), time.sleep(0.02), any("audio" in r for r in ws.of("realtimeInput")))[2])
    v.cancel(tid)
    until(lambda: ws.closed)
    assert not v._lines[True].waiting
    ws = connect_bar(monkeypatch, lambda m, w: None)
    v, tid = ear_of(st, monkeypatch)
    until(lambda: (v.mic(tid, QUIET), time.sleep(0.02), any("audio" in r for r in ws.of("realtimeInput")))[2])
    v.cancel(tid)
    until(lambda: v._lines[True].waiting)  # nothing was said: it is kept


def test_a_session_that_cannot_even_be_made_closes_the_microphone_and_says_why(monkeypatch):
    e, why = ear([], monkeypatch)  # nothing to pop
    until(lambda: why)
    assert why[0].startswith(one_model_bar.FAILED) and "IndexError" in why[0] and not e.feed(LOUD)


def test_quiet_sends_no_picture_and_one_session_serves_every_command(monkeypatch):
    a, b = Sess(), Sess()
    e, why = ear([a, b], monkeypatch, SLEEP=0.3)
    until(lambda: (e.feed(LOUD), time.sleep(0.02), a.got)[2])  # a microphone never stops sending
    until(lambda: e._q.empty() and (time.sleep(0.05) or a.asleep))  # nothing loud is still on its way, on a slow computer either
    n = len(a.got)
    until(lambda: (e.feed(QUIET), time.sleep(0.02), len(a.got) > n)[2])
    assert a.asleep and not a.looked  # no pictures; the sound goes on, as a quiet word would be lost otherwise
    until(lambda: (e.feed(LOUD), time.sleep(0.02), not a.asleep)[2])
    assert a.looked == 1 and not a.closed  # the same one, shown the screen before the words
    a.leaving = True  # the service is about to end it: in the next quiet moment, not in the middle of a sentence
    monkeypatch.setattr(e, "_spoke", time.monotonic() - 3)
    until(lambda: a.closed)
    until(lambda: (e.feed(LOUD), time.sleep(0.02), b.got)[2])
    e.close()
    assert b.closed and why == [""]


def test_at_a_limit_the_next_model_hears_the_same_words(monkeypatch):
    a, b = Sess(), Sess()
    e, why = ear([a, b], monkeypatch)
    until(lambda: (e.feed(LOUD), time.sleep(0.02), a.got)[2])
    live_models.rest("gemini-live-1")
    a.sound[:] = b"\5\0" * 1600
    a.lost = "the connection ended: 1011 RESOURCE_EXHAUSTED"
    until(lambda: (e.feed(QUIET), time.sleep(0.02), b.got)[2])
    assert b.got.startswith(b"\5\0" * 1600) and not why
    e.close()


@pytest.mark.parametrize("lost, others, says", [
    (EMPTY, True, "balance is empty"), ("1011 RESOURCE_EXHAUSTED quota", False, "at its limit")])
def test_when_no_live_model_is_left_the_microphone_closes_and_says_why(monkeypatch, lost, others, says):
    a = Sess()
    e, why = ear([a, Sess()], monkeypatch)
    until(lambda: (e.feed(LOUD), time.sleep(0.02), a.got)[2])
    if others:
        live_models.broke(a.cfg, "credits")  # as the session does it
    else:
        monkeypatch.setattr(live_models, "fresh", lambda cfg: [])
    a.lost = "the connection ended: " + lost
    until(lambda: (e.feed(QUIET), time.sleep(0.02), why)[2])
    assert why[0].startswith(one_model_bar.FAILED) and says in one_model.why_text(a.cfg, why[0])
    assert e.closed.is_set() and a.closed


def test_a_connection_that_keeps_ending_is_given_up_and_a_steady_one_is_opened_again(monkeypatch):
    made = [Sess(LiveError("could not connect: no route")) for _ in range(9)]
    _, why = ear(made, monkeypatch)
    until(lambda: why)
    assert len(made) == 9 - Ear.TRIES and "internet" in one_model.why_text(config(), why[0])
    many = [Sess() for _ in range(6)]
    row = list(many)
    e, why = ear(row, monkeypatch, STEADY=-1.0)  # the clock on Windows may not have moved yet
    for s in many[:-1]:
        until(lambda s=s: (e.feed(LOUD), time.sleep(0.01), s.got)[2])
        s.lost = "the connection ended: 1006"
    until(lambda: (e.feed(LOUD), time.sleep(0.01), many[-1].got)[2])
    assert not why
    e.close()


def test_what_is_said_while_it_connects_is_heard_from_the_first_sample(monkeypatch):
    a, go = Sess(), threading.Event()
    a.connect = lambda: go.wait(5)
    e, _ = ear([a], monkeypatch)
    words = [bytes([i, 0]) * 1600 for i in range(1, 9)]
    for w in words:
        e.feed(w)
    time.sleep(0.1)
    assert not a.got
    go.set()
    until(lambda: (e.feed(QUIET), time.sleep(0.02), len(a.got) >= 8 * 3200)[2])
    assert a.got.startswith(b"".join(words))
    e.close()


def test_a_bar_that_is_gone_closes_the_microphone(monkeypatch):
    e, why = ear([Sess()], monkeypatch, GONE=0.3)
    until(lambda: why)
    assert why == ["the bar is gone"] and not e.feed(LOUD)


# ------------------------------------------------------------------------------------------------- what the user is told
def test_the_panel_names_who_gets_the_screen_and_asks_to_be_read_again(app):
    st, _ = app
    st.cfg.data["live"]["one_model"] = False
    live.privacy_seen(st.cfg)
    assert live.live_state(st)["privacy_seen"] and not live.privacy(st)["one_model"]["on"]
    st.cfg.data["live"]["one_model"] = True
    assert not live.live_state(st)["privacy_seen"]
    info = live.privacy(st)["one_model"]
    got = info.pop("today")
    assert got["answers"] == 0
    assert info == {"on": True, "one_alice": False, "key": True, "provider": "Google Gemini", "model": "gemini-live-1", "unpaid": ""}
    live.privacy_seen(st.cfg)
    assert live.live_state(st)["privacy_seen"]


def test_what_it_used_today_is_counted_and_priced_and_kept_without_words():
    use = {"promptTokenCount": 10_000, "responseTokenCount": 100, "totalTokenCount": 10_100, "promptTokensDetails": [
        {"modality": "TEXT", "tokenCount": 6000}, {"modality": "IMAGE", "tokenCount": 3000}, {"modality": "AUDIO", "tokenCount": 500}],
        "responseTokensDetails": [{"modality": "AUDIO", "tokenCount": 100}]}
    s, ws = hey(lambda m, w: asks(m) and w.say({"usageMetadata": use}, {"usageMetadata": use, **says("Merhaba.")}))
    s.converse("gizli söz", queue.Queue(), threading.Event())
    got = live_usage.today()
    assert got == {"answers": 1, "tokens": 10_100, "usd": round((6000 * .75 + 3000 + 500 * 3 + 500 + 100 * 12) / 1e6, 4)}
    text = live_usage.path().read_text(encoding="utf-8")
    assert "gemini-live-1" in text and "gizli" not in text
    live_usage.path().write_text(text + '{"ts": 1, "answers": 5, "tokens": 5, "usd": 9}\nhalf a li', encoding="utf-8")
    assert live_usage.today() == got


def test_an_old_picture_is_forgotten_early():
    s, _ = bar(lambda m, w: None)
    window = s._setup("gemini-live-1")["setup"]["contextWindowCompression"]
    assert 5000 < window["slidingWindow"]["targetTokens"] + 5000 < window["triggerTokens"] < 40_000  # every answer reads all of it


def test_the_latency_report_tells_the_two_apart():
    latency.record("bar", 0.9, via="one-model", model="gemini-live-1")
    latency.record("bar", 2.4, via="voice")
    text = latency.summary()
    assert "bar, one live model: 1 turns, median 0.9 s" in text and "bar: 1 turns, median 2.4 s" in text


# ------------------------------------------------------------------------------------------------- "click that" (#1602)
def screens(*names):
    """What the window shows at each reading; the last one stays."""
    left = [list(n) for n in names]

    def capture():
        now = left.pop(0) if len(left) > 1 else left[0]
        return NS(items=[Item(key=str(i), source="ax", role="link", label=n) for i, n in enumerate(now)])

    return capture


def moment(*names):
    m = Moment(screens(*names))
    m.begin()
    return m


def test_a_thing_that_came_up_while_the_user_spoke_is_not_clicked():
    before, after = ["Impossible", "Yellow"], ["Reklam: Kola", "Impossible"]
    assert "Reklam" in moment(before, after).not_meant('"Reklam: Kola" videosuna tıkla', "ilk videoya tıkla")
    assert not moment(before, after).not_meant('"Impossible" videosuna tıkla', "ilk videoya tıkla")  # moved, not new
    assert not moment(before, after).not_meant('"Reklam: Kola" videosuna tıkla', "kola videosuna tıkla")  # they said its name
    assert not moment(before, ["x"]).not_meant('"Çizim" videosuna tıkla', "ilk videoya tıkla")  # a window that tells no such name
    assert not moment([], after).not_meant('"Reklam: Kola" videosuna tıkla', "ilk videoya tıkla")  # nothing to compare with
    assert not moment(before, after).not_meant('"Reklam: Kola" videosuna tıkla', "")

    def broken():
        raise OSError

    m = Moment(broken)
    m.begin()
    assert not m.not_meant('"Reklam: Kola" videosuna tıkla', "ilk videoya tıkla")


def moved(s):
    s.moment = Moment(screens(["Impossible", "Yellow"], ["Reklam", "Impossible"]))
    return s


def test_hey_alice_clicks_what_was_meant_after_the_list_moved():
    def on(m, w):
        if asks(m):
            w.say(calls("reflex", goal='"Reklam" videosuna tıkla', target="desktop"))
        elif "toolResponse" in m:
            r = m["toolResponse"]["functionResponses"][0]
            w.say(calls("reflex", cid="c2", goal='"Impossible" videosuna tıkla', target="desktop") if r["id"] == "c1" else says("Açtım."))

    ag = agent()
    s, ws = hey(on, ag)
    moved(s).converse("ilk videoya tıkla", queue.Queue(), threading.Event())
    assert [a["goal"] for _, a in ag.ran] == ['"Impossible" videosuna tıkla']
    first = ws.of("toolResponse")[0]["functionResponses"][0]
    assert first["response"]["result"].startswith("NOT DONE") and "scheduling" not in first
    assert not s.moment.kept


def test_only_the_first_step_is_about_the_screen_of_the_first_word():
    """"YouTube'u aç, ilk videoya tıkla": what the second step clicks came up with the first."""
    def on(m, w):
        if asks(m):
            w.say(calls("windows", action="open", app="youtube"))
        elif "toolResponse" in m:
            r = m["toolResponse"]["functionResponses"][0]
            w.say(calls("reflex", cid="c2", goal='"Reklam" videosuna tıkla', target="desktop") if r["id"] == "c1" else says("Tamam."))

    ag = agent()
    s, _ = hey(on, ag)
    moved(s).converse("YouTube'u aç, ilk videoya tıkla", queue.Queue(), threading.Event())
    assert [n for n, _ in ag.ran] == ["windows", "reflex"]


def test_an_answer_that_is_here_before_the_step_returns_ends_the_wait(monkeypatch):
    """The whole answer to a result can be read while the result is still being sent. It was taken for older than the
    step, and the conversation stayed open for ANSWER_WAIT, waiting for one that had already come."""
    monkeypatch.setattr(OneModelSession, "ANSWER_WAIT", 30.0)
    n = []

    def on(m, w):
        if asks(m) and not n:
            n.append(1)
            w.say(calls("windows", action="open", app="youtube"))
        elif "toolResponse" in m:
            w.say(says("Tamam."))
            time.sleep(0.2)  # send() is back only after the reader has the answer

    s, _ = hey(on)
    t0 = time.monotonic()
    s.converse("YouTube'u aç", queue.Queue(), threading.Event())
    assert time.monotonic() - t0 < 15


def test_a_call_that_comes_twice_is_not_waited_for(monkeypatch):
    """Nothing is sent for the second one, and the conversation waited ANSWER_WAIT for an answer to it."""
    monkeypatch.setattr(OneModelSession, "ANSWER_WAIT", 30.0)
    n = []

    def on(m, w):
        if asks(m) and not n:
            n.append(1)
            w.say(calls("windows", action="open", app="youtube"))
        elif "toolResponse" in m:
            w.say(says("Tamam."), calls("windows", action="open", app="youtube"))

    ag = agent()
    s, _ = hey(on, ag)
    t0 = time.monotonic()
    s.converse("YouTube'u aç", queue.Queue(), threading.Event())
    assert time.monotonic() - t0 < 15 and len(ag.ran) == 1


def test_the_bar_clicks_what_was_meant_and_keeps_the_words():
    def on(m, w):
        if "activityEnd" in m.get("realtimeInput", {}):
            w.say(heard("ilk videoya tıkla"), calls("reflex", goal='"Reklam" videosuna tıkla', target="desktop"))
        elif "toolResponse" in m:
            w.say(calls("reflex", cid="c2", goal='"Impossible" videosuna tıkla', target="desktop"))

    s, ws = bar(on)
    d = moved(s).decide(*held(LOUD))
    assert "Impossible" in d.call["function"]["arguments"] and d.words == "ilk videoya tıkla" and len(d.calls) == 1
    assert len(ws.of("toolResponse")) == 1 and list(s._calls.values()) == [("c2", "reflex")]
    s.leave()


def test_the_open_microphone_shows_the_screen_at_every_new_sentence(monkeypatch):
    s, ws = bar(lambda m, w: None, open_mic=True)
    s.connect()
    stills = lambda: len(ws.of("clientContent"))  # noqa: E731
    assert stills() == 1
    monkeypatch.setattr(one_model, "PAUSE", 0.05)
    time.sleep(0.1)
    s.hear(LOUD)
    monkeypatch.setattr(one_model, "PAUSE", 60)  # still the same sentence, however long a busy machine takes to get here
    s.hear(LOUD)
    monkeypatch.setattr(one_model, "PAUSE", 0.05)
    assert stills() == 2 and "audio" in ws.sent[-1]["realtimeInput"]  # before the words, once a sentence
    s.hear(QUIET)
    time.sleep(0.1)
    s.in_turn = True  # a message of its own would end the step's answer
    s.moment.drop()
    s.hear(LOUD)
    assert stills() == 2 and s.moment.kept
    s.close()


def test_the_open_microphone_asks_again_before_it_starts_a_turn():
    s, ws = bar(lambda m, w: "toolResponse" in m and w.say(calls("reflex", cid="c2", goal='"Impossible" videosu', target="desktop")), open_mic=True)
    took = []
    s.on_step = took.append
    moved(s).connect()
    ws.say(heard("ilk videoya tıkla"), calls("reflex", goal='"Reklam" videosuna tıkla', target="desktop"))
    until(lambda: took)
    assert took[0].heard == "ilk videoya tıkla" and took[0].calls[0]["id"] == "c2" and len(took) == 1
    s.close()


@pytest.fixture
def check(monkeypatch):
    """scripts/live_screen_check.py; `check.windows` are the windows it has drawn."""
    spec = importlib.util.spec_from_file_location("live_screen_check", Path(__file__).resolve().parents[1] / "scripts" / "live_screen_check.py")
    check = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(check)
    for mod, name in ((one_model, "enabled"), (one_model_bar, "enabled"), (live_models, "models")):
        monkeypatch.setattr(mod, name, getattr(mod, name))  # the script replaces them
    monkeypatch.setattr("alice.voice.live.FOLLOW_MAX", 0.5)  # s it listens for more when it is done
    check.windows = windows = []
    monkeypatch.setattr(check, "Window", lambda real=check.Window: windows.append(real()) or windows[-1])
    return check


def a_model(check, sees=True, on_result=None, made=None):
    """`connect` of a service whose model picks the right card and reads the new word, or neither."""
    def on(m, w):
        if asks(m) or "activityEnd" in m.get("realtimeInput", {}):
            w.say(heard("üstteki karta tıkla"), calls("reflex", goal=f'"{check.windows[-1].cards[0 if sees else 1]}" kartına tıkla', target="desktop"))
        elif "toolResponse" in m:
            answer = on_result(m) if on_result else None
            w.say(answer or says(f"Ekranda {check.windows[-1].word} yazıyor." if sees else "Tıkladım."))

    def connect(*a, **k):
        ws = Service(on)
        if made is not None:
            made.append(ws)
        return ws
    return connect


@pytest.mark.parametrize("how", ["typed", "spoken"])
def test_the_check_by_hand_tells_a_model_that_sees_from_one_that_does_not(how, check):
    def service(sees):
        return a_model(check, sees)

    good = check.run("gemini-live-1", how, LOUD, connect=service(True))
    bad = check.run("gemini-live-1", how, LOUD, connect=service(False))
    assert good["right"] and good["seen"] and good["parts"] and not good["error"] and good["first"] is not None
    assert not bad["right"] and not bad["seen"]
    assert "| 2 | 1/2 | 1/2 | yes |" in check.table([good, bad])
    talks = lambda *a, **k: Service(lambda m, w: (asks(m) and w.say(calls("reflex", goal="aşağı kaydır", target="desktop")),  # noqa: E731
                                                  "toolResponse" in m and how == "typed" and w.say(says("Kaydırdım."))))
    assert check.run("gemini-live-1", "quiet", connect=talks)["seen"] is (how != "typed")


def test_the_check_by_hand_sends_a_typed_request_its_pictures_as_video_only(check):
    made = []
    got = check.run("gemini-live-1", "video", connect=a_model(check, made=made))
    ws, = made
    assert got["right"] and got["seen"] and got["parts"] == "as video" and got["sessions"] == 1
    assert "inlineData" not in json.dumps(ws.of("clientContent")) and "parts" not in ws.of("toolResponse")[0]["functionResponses"][0]
    kinds = ["video" if "video" in m.get("realtimeInput", {}) else next(iter(m)) for m in ws.sent]
    assert kinds.index("video") < kinds.index("clientContent") and kinds[kinds.index("toolResponse") - 1] == "video"
    until(lambda: ws.closed)  # not kept for a next conversation: a key has only a few sessions at a time
    made.clear()
    assert check.run("gemini-live-1", "typed", connect=a_model(check, made=made))["parts"] == "yes"  # that was for one run
    assert "inlineData" in json.dumps(made[0].of("clientContent"))


def test_the_check_by_hand_says_when_the_picture_in_the_result_is_refused(check):
    def refuse(m):
        return ConnectionError("received 1007 invalid argument") if m["toolResponse"]["functionResponses"][0].get("scheduling") == "SILENT" else None

    first, second = (check.run("gemini-live-1", "typed", connect=a_model(check, on_result=refuse)) for _ in range(2))
    assert first["parts"] == "refused" and "1007" in first["error"]
    assert second["parts"] == "as video" and second["seen"] and not second["error"]
    # A run that broke off says nothing about what the model sees
    assert "| typed | 1 (1 failed) | 1/1 | 1/1 | refused, as video |" in check.table([first, second])


def by_hand(check, monkeypatch, capsys, *argv, run=None):
    ran = []

    def fake(model, how, pcm=b"", connect=None):
        ran.append((model, how))
        row = {"model": model, "how": how, "right": True, "seen": True, "parts": "yes", "first": 1.0, "said": "", "error": "", "sessions": 1}
        return {**row, **(run(model, how, ran) if run else {})}

    monkeypatch.setattr(check, "run", fake)
    monkeypatch.setattr("sys.argv", ["live_screen_check.py", *argv])
    code = check.main()
    return code, ran, capsys.readouterr().out


def test_the_check_by_hand_says_what_it_uses_and_waits_for_a_yes(check, monkeypatch, capsys):
    monkeypatch.setattr(check, "spoken", lambda text: LOUD)
    code, ran, out = by_hand(check, monkeypatch, capsys)
    assert code == 2 and not ran and "8 sessions" in out and "gemini-live-1, gemini-4-live" in out and "--yes" in out
    code, ran, out = by_hand(check, monkeypatch, capsys, "--yes")
    assert code == 0 and len(ran) == 8 and "8 sessions used" in out and "| gemini-4-live | spoken | 1 | 1/1 |" in out


def test_the_check_by_hand_goes_on_without_a_voice_and_stops_a_model_at_its_limit(check, monkeypatch, capsys):
    def silent(text):
        raise ImportError("edge_tts")

    monkeypatch.setattr(check, "spoken", silent)
    code, ran, out = by_hand(check, monkeypatch, capsys, "--yes", run=lambda model, how, ran: (
        {"error": "RESOURCE_EXHAUSTED: quota", "right": False, "seen": False} if model == "gemini-live-1" else {}))
    assert ran == [("gemini-live-1", "typed"), ("gemini-4-live", "typed"), ("gemini-4-live", "video"), ("gemini-4-live", "quiet")]
    assert "Not spoken" in out and "| gemini-live-1 | typed | 0 (1 failed) | - |" in out and code == 1


def test_the_check_by_hand_asks_once_more_after_a_refused_picture(check, monkeypatch, capsys):
    one_model.ScreenSession.refused["m"] = {"parts"}
    code, ran, out = by_hand(check, monkeypatch, capsys, "--yes", "--models", "m", "--how", "typed", run=lambda model, how, ran: (
        {"error": "1007", "parts": "refused"} if len(ran) == 1 else {"parts": "as video"}))
    assert len(ran) == 2 and "refused, as video" in out and "2 sessions used" in out and code == 0
    assert "m refused a picture in a step's result." in out


# ------------------------------------------------------------------------------------------------- done, without words (#1603)
@pytest.mark.parametrize("words, result, yes", [
    ("aşağı kaydır", "instant command (scroll down): acted: scrolled down [0 model calls]", True),
    ("Hey Alice, aşağı kaydır", "instant command (scroll down): acted: scrolled down [0 model calls]", True),
    ("aşağı kaydır", "instant command (scroll down): error: no window", False),
    ("ikinci videoya tıkla", "reflex: done (1 steps) - clicked\nRESULT: goal done.", True),
    ("ikinci videoya tıkla", "reflex: needs_help\nRESULT: the goal was NOT done", False),
    ("ikinci videoya tıkla ve ne dediğini söyle", "RESULT: goal done.", False),
    ("ekranda ne yazıyor?", "RESULT: goal done.", False), ("", "RESULT: goal done.", False)])
def test_when_a_step_needs_no_words(words, result, yes):
    assert one_model.finished(words, result) is yes


def test_hey_alice_does_one_plain_step_without_a_word_and_hears_the_next():
    def on(m, w):
        if asks(m):
            w.say(calls("reflex", goal="aşağı kaydır", target="desktop"))

    ag = agent(lambda c: ToolResult("instant command (scroll down): acted: scrolled down [0 model calls]"))
    s, ws = hey(on, ag)
    s.idle, t0 = 0.4, time.monotonic()
    s.converse("aşağı kaydır", queue.Queue(), threading.Event())
    row = ws.of("toolResponse")[0]["functionResponses"][0]
    assert row["scheduling"] == "SILENT" and "scrolled" in row["response"]["result"] and step_pictures(ws)
    assert not ws.of("clientContent")[-1]["turnComplete"]  # it is shown, and asked for nothing
    assert s.over and time.monotonic() - t0 < 4  # it does not wait for an answer that will not come


def test_hey_alice_still_speaks_about_a_step_that_failed():
    def on(m, w):
        if asks(m):
            w.say(calls("reflex", goal="aşağı kaydır", target="desktop"))
        elif "toolResponse" in m:
            w.say(says("Olmadı."))

    s, ws = hey(on, agent(lambda c: ToolResult("instant command (scroll down): error: no window", is_error=True)))
    s.converse("aşağı kaydır", queue.Queue(), threading.Event())
    assert ws.of("clientContent")[-1]["turnComplete"] and s.over  # it is asked for a word about it


def test_the_open_microphone_ends_a_plain_step_without_asking_the_model(app, monkeypatch):
    st, _ = app
    n = []

    def on(m, w):
        if "audio" in m.get("realtimeInput", {}) and not n:
            n.append(1)
            w.say(heard("aşağı kaydır"), calls("reflex", goal="aşağı kaydır", target="desktop"))

    ws = connect_bar(monkeypatch, on)
    chat = st.live_chat()
    ran = reflexes(chat, monkeypatch, lambda kw: ToolResult("instant command (scroll down): acted: scrolled down [0 model calls]"))
    v, tid = ear_of(st, monkeypatch)
    for _ in range(4):
        v.mic(tid, LOUD)
    until(lambda: (v.mic(tid, QUIET), time.sleep(0.02), ran)[2])
    until(lambda: not chat.busy, 10)
    assert chat.agent.messages[-1]["role"] == "assistant" and not chat.agent.messages[-1].get("tool_calls")
    assert ws.of("toolResponse")[0]["functionResponses"][0]["scheduling"] == "SILENT" and v.ear is not None
    v.end(tid)


def test_hands_gets_the_pictures_it_watched_and_no_other_ones(app, monkeypatch):
    from alice.tools.hands import WATCHED, Hands

    st, provider = app
    seen, close = picture(3), picture(9)

    def on(m, w):
        if "activityEnd" in m.get("realtimeInput", {}):
            both = calls("hands", cid="h1", steps=[{"do": "key", "keys": "up"}])
            more = both["toolCall"]["functionCalls"]
            more += calls("look", cid="l", box=[0, 0, 100, 100])["toolCall"]["functionCalls"]
            more += calls("hands", cid="h2", steps=[{"do": "watch"}])["toolCall"]["functionCalls"]
            more += calls("hands", cid="h3", steps=[{"do": "key", "keys": "left"}])["toolCall"]["functionCalls"]
            w.say(heard("yukarı bas, sonra kareleri izle"), both)
        elif "toolResponse" in m:
            w.say(says("Tamam."))

    def run(self, ctx, steps=None):
        if steps[0]["do"] != "watch":
            return ToolResult("done: key")
        ctx.state["close_looks"].append(seen)
        return ToolResult(f"done: watch\n3 {WATCHED}; the pictures are side by side")

    def look(self, ctx, **_kw):
        ctx.state["close_looks"].append(close)
        return ToolResult("a closer look")

    ws = connect_bar(monkeypatch, on)
    chat = st.live_chat()
    monkeypatch.setattr(Hands, "run", run)
    monkeypatch.setattr(type(chat.agent.tools["look"]), "run", look)
    got = talk(st)
    st.send(got["text"], sid=chat.sid, first=got["first"])
    idle(chat)
    got = [p for _t, p in step_pictures(ws)]
    assert sorted(got[:2]) == sorted([close, seen]) and len(got) == 3 and got[2] not in (seen, close)  # the screen as it is now comes last


def test_the_request_after_dur_is_done_though_she_answered_the_dur():
    """"Dur", she says "Tamam.", and the next request comes: its words went to that "Tamam." and its step was refused."""
    s, ws = bar(lambda m, w: None, open_mic=True)
    s.connect()
    took = []
    s.on_step = took.append
    s.enter()
    ws.say(heard("dur"))
    until(lambda: s._stopped > 0)
    s.leave()
    s.hear(LOUD)  # the end of that same "dur": she stops before the word is quite over
    ws.say(says("Tamam."))
    time.sleep(s.END_OF_DUR + 0.1)
    assert not took  # no request: nothing to answer
    s.hear(LOUD)
    ws.say(calls("hands", cid="next", steps=[]), heard("limon çiz"))  # the call may come before its words
    until(lambda: took)
    assert took[0].calls[0]["id"] == "next" and s.words_of(took[0]) == "limon çiz"
    assert not ws.of("toolResponse")
    s.close()


def test_a_remark_after_a_finished_job_is_no_request():
    """It began a turn of its own, which took the words of the next request."""
    s, ws = bar(lambda m, w: None, open_mic=True)
    s.connect()
    took = []
    s.on_step = took.append
    s.hear(LOUD)
    s.enter()
    time.sleep(0.02)
    s.leave()
    ws.say(says("Oldu."))
    time.sleep(0.1)
    assert not took
    s.hear(LOUD)
    ws.say(says("Merhaba!"), heard("merhaba"))  # an answer whose words come after it still is one
    until(lambda: took)
    assert took[0].text == "Merhaba!" and s.words_of(took[0]) == "merhaba"
    s.close()


@pytest.mark.parametrize("answer", ["step", "words", "nothing"])
def test_dur_is_heard_though_she_answers_at_once(answer):
    """In a game her next step comes every third of a second. The one that came right after "dur" took the word with it."""
    s, ws = bar(lambda m, w: None, open_mic=True)
    s.connect()
    stops = []
    s.on_stop = lambda: stops.append(1)
    s.enter()
    s._calls = {"a": ("c0", "hands")}  # a step runs
    ws.say(heard("tamam dur"), {"step": calls("hands", cid="next", steps=[]), "words": says("Tamam."),
                                "nothing": {"serverContent": {"turnComplete": True}}}[answer])
    until(lambda: stops)
    time.sleep(0.5)
    assert stops == [1] and s._steps.empty()
    if answer == "step":
        assert "said stop" in ws.of("toolResponse")[0]["functionResponses"][0]["response"]["result"]
    s.close()


def test_a_step_without_a_word_ends_the_turn(app, monkeypatch):
    """"Then the step, no words": the empty answer after the last result left ALICE at work for 20 more seconds."""
    st, provider = app

    def on(m, w):
        if "activityEnd" in m.get("realtimeInput", {}):
            w.say(heard("şuna bas, sonra ona"), calls("reflex", goal="x", target="desktop"))
        elif m.get("clientContent", {}).get("turnComplete") and one_model.AFTER_STEP in json.dumps(m):
            # as the service does it: the end of the answer that the picture cut short, then that of the real one
            w.say({"serverContent": {"interrupted": True, "turnComplete": True}}, {"serverContent": {"turnComplete": True}})

    connect_bar(monkeypatch, on)
    chat = st.live_chat()
    ran = reflexes(chat, monkeypatch)
    got = talk(st)
    t0 = time.monotonic()
    st.send(got["text"], sid=chat.sid, first=got["first"])
    idle(chat)
    assert ran == ["x"] and time.monotonic() - t0 < 5


def test_dur_right_after_a_step_she_took_by_herself_is_no_word_for_that_step():
    s, ws = bar(lambda m, w: None, open_mic=True)
    s.connect()
    stops = []
    s.on_stop = lambda: stops.append(1)
    s.enter()
    ws.say(calls("hands", cid="a", steps=[]), heard("tamam "), heard("yeterli"))
    until(lambda: stops)
    s.close()
    s, ws = bar(lambda m, w: None, open_mic=True)
    s.connect()
    s.on_stop = lambda: stops.append(2)
    s.enter()
    ws.say(calls("hands", cid="a", steps=[]), heard("kes"), heard("inlikle"))  # "kes" may still become another word
    time.sleep(0.6)
    assert stops == [1]
    s.close()


# ------------------------------------------------------------------ an answer in words is shown while it comes in
def shown(chat, monkeypatch):
    """What the bar is told, with when."""
    out, publish = [], chat.ui.publish
    monkeypatch.setattr(chat.ui, "publish", lambda ev: (out.append((time.monotonic(), ev)), publish(ev))[1])
    return out


def texts(out, kind):
    return [ev.get("text") for _t, ev in out if ev.get("type") == kind]


def asks_aloud(st, monkeypatch, on):
    """The open microphone, with somebody who has just said something."""
    n = []
    ws = connect_bar(monkeypatch, lambda m, w: on(m, w, n))
    chat = st.live_chat()
    out = shown(chat, monkeypatch)
    v, tid = ear_of(st, monkeypatch)
    until(lambda: v.ear.session is not None)
    v.mic(tid, LOUD)
    until(lambda: any("audio" in r for r in ws.of("realtimeInput")) or v.mic(tid, LOUD) is None)
    return ws, chat, out, v, tid


def test_the_bar_shows_an_answer_from_its_first_words_on(app, monkeypatch):
    """The words come as fast as they would be spoken. The bar stayed empty until the last one, 5 s after a question."""
    st, _ = app
    ws, chat, out, v, tid = asks_aloud(st, monkeypatch, lambda m, w, n: None)
    ws.say(heard("neden gökyüzü mavi"))
    time.sleep(0.2)
    ws.say(written("Güneş ışığı "), written("havada "))
    until(lambda: "havada" in "".join(texts(out, "stream_delta") + texts(out, "delta")), 5)
    assert chat.busy and texts(out, "user") == ["neden gökyüzü mavi"]
    ws.say(written("dağılır, "), written("en çok da mavi."), done(), {"serverContent": {"turnComplete": True}})
    until(lambda: not chat.busy, 10)
    assert chat.agent.messages[-1]["content"] == "Güneş ışığı havada dağılır, en çok da mavi."
    assert [m["content"] for m in chat.agent.messages if m["role"] == "user"][-1].startswith("neden gökyüzü mavi")
    assert texts(out, "user") == ["neden gökyüzü mavi"] and not ws.of("clientContent")[1:]  # nothing was asked twice
    ws.say(heard("peki akşam"), written("Kızıl olur."), done(), {"serverContent": {"turnComplete": True}})
    until(lambda: chat.agent.messages[-1]["content"] == "Kızıl olur.", 10)
    v.end(tid)


@pytest.mark.parametrize("said, begins", [("Açıyorum hemen", False), ("Hangi ayarları", False), ("Hangisini? Ses mi", True)])
def test_what_is_said_to_an_order_is_shown_when_it_is_surely_no_empty_promise(app, monkeypatch, said, begins):
    st, _ = app
    ws, chat, out, v, tid = asks_aloud(st, monkeypatch, lambda m, w, n: None)
    ws.say(heard("ayarları aç"), written(said))
    time.sleep(0.6)
    assert chat.busy is begins
    v.cancel(tid)


def test_a_step_after_the_first_words_is_done_in_the_same_turn(app, monkeypatch):
    st, _ = app
    ws, chat, out, v, tid = asks_aloud(
        st, monkeypatch, lambda m, w, n: "toolResponse" in m and w.say(says("Burada.")))
    ran = reflexes(chat, monkeypatch)
    ws.say(heard("o düğme nerede"), written("Bir bakalım, "))
    until(lambda: chat.busy, 5)
    ws.say(calls("reflex", goal="düğme", target="desktop"))
    until(lambda: ran and not chat.busy, 10)
    assert chat.agent.messages[-1]["content"] == "Burada." and texts(out, "user") == ["o düğme nerede"]
    v.end(tid)


def test_words_said_into_an_answer_are_the_next_request(app, monkeypatch):
    st, _ = app
    ws, chat, out, v, tid = asks_aloud(st, monkeypatch, lambda m, w, n: None)
    ws.say(heard("bana bir şey anlat"), written("Bir varmış "), written("bir yokmuş "))
    until(lambda: chat.busy, 5)
    time.sleep(0.05)
    v.mic(tid, LOUD * 4)
    until(lambda: v.ear.session._voice_at > v.ear.session._now.began)
    ws.say({"serverContent": {"interrupted": True}}, heard("onu değil "), {"serverContent": {"turnComplete": True}}, heard("bir fıkra"),
           written("Temel bir gün"), written(" gelmiş."), done(), {"serverContent": {"turnComplete": True}})
    until(lambda: chat.agent.messages[-1]["content"] == "Temel bir gün gelmiş.", 10)
    assert texts(out, "user") == ["bana bir şey anlat", "onu değil bir fıkra"]
    v.end(tid)


def test_dur_ends_an_answer_that_is_coming_in(app, monkeypatch):
    st, _ = app
    ws, chat, out, v, tid = asks_aloud(st, monkeypatch, lambda m, w, n: None)
    ws.say(heard("bana bir şey anlat"), written("Bir varmış "), written("bir yokmuş "))
    until(lambda: chat.busy, 5)
    v.mic(tid, LOUD * 4)
    until(lambda: v.ear.session._voice_at > v.ear.session._now.began)
    t0 = time.monotonic()
    ws.say(heard("dur"))
    until(lambda: not chat.busy, 5)
    assert time.monotonic() - t0 < 1.5
    v.cancel(tid)


def test_an_answer_whose_turn_cannot_begin_is_shown_when_it_is_whole(app, monkeypatch):
    st, _ = app
    ws, chat, out, v, tid = asks_aloud(st, monkeypatch, lambda m, w, n: None)
    send, first = st.send, []
    monkeypatch.setattr(st, "send", lambda text, **kw: send(text, **kw) if first else (first.append(1), (False, "not now"))[1])
    ws.say(heard("neden gökyüzü mavi"), written("Güneş ışığı "))
    until(lambda: first)
    ws.say(written("dağılır."), done(), {"serverContent": {"turnComplete": True}})
    until(lambda: chat.agent.messages[-1]["content"] == "Güneş ışığı dağılır.", 10)
    assert texts(out, "user") == ["neden gökyüzü mavi"]
    v.end(tid)


def test_the_answer_to_a_held_key_begins_with_its_first_words(app, monkeypatch):
    st, _ = app
    ws = connect_bar(monkeypatch, on_end(heard("neden gökyüzü mavi"), written("Güneş ışığı "), written("dağılır")))
    chat = st.live_chat()
    out = shown(chat, monkeypatch)
    v = st.live_voice
    got = v.start(one=True, rate=16000)
    v.mic(got["id"], LOUD)
    end = v.end(got["id"])
    assert end["text"] == "neden gökyüzü mavi" and end["first"]
    assert st.send(end["text"], sid=chat.sid, first=end["first"], timing={"via": "one-model", "since_ms": 100})[0]
    until(lambda: "dağılır" in "".join(texts(out, "stream_delta") + texts(out, "delta")), 5)
    ws.say(written(" havada."), done(), {"serverContent": {"turnComplete": True}})
    until(lambda: not chat.busy, 10)
    assert chat.agent.messages[-1]["content"] == "Güneş ışığı dağılır havada."


def test_a_promise_goes_back_before_the_model_has_talked_to_its_end():
    """"Açıyorum. Şimdi ..." and no step: 6 s went by until the whole of it had been spoken, and only then it was told."""
    s, ws = bar(lambda m, w: None, open_mic=True)
    s.connect()
    took = []
    s.on_step = took.append
    ws.say(heard("ayarları aç"), written("Hemen açıyorum."))
    time.sleep(0.2)
    assert not told(ws)  # its step may come now
    ws.say(written(" Ayarlarda istediğin"))
    until(lambda: told(ws))
    ws.say(written(" her şeyi bulursun."), {"serverContent": {"interrupted": True}}, {"serverContent": {"turnComplete": True}},
           calls("windows", action="open", app="settings"))
    until(lambda: took)
    assert took[0].calls[0]["name"] == "windows" and took[0].heard == "ayarları aç" and not took[0].text and len(told(ws)) == 1
    s.close()


def told(ws):
    return [m for m in ws.of("clientContent") if "you called no tool" in json.dumps(m)]


def a_wire():
    from types import SimpleNamespace

    sent, got = [], []
    wire = one_model.Wire(SimpleNamespace(send=lambda d: sent.append(json.loads(d))), got.append, lambda why: None)
    return wire, sent


def result(cid, *pictures):
    return json.dumps({"toolResponse": {"functionResponses": [{"id": cid, "name": "reflex", "response": {"result": "done"},
                                                              "parts": [one_model.ScreenSession._part(p, of) for p, of in pictures]}]}})


def test_a_picture_goes_out_as_a_message_of_its_own_and_not_before_the_last_result():
    """Inside a result Google shrinks it to 60 tokens: ALICE hardly saw what she had done."""
    wire, sent = a_wire()
    wire.calls = {"a": "reflex", "b": "reflex"}
    wire.send(result("a", ("A", "screen")))
    assert [next(iter(m)) for m in sent] == ["toolResponse"] and "parts" not in json.dumps(sent)  # b is still to come
    wire.send(result("b", ("B", "close"), ("C", "screen")))
    assert [next(iter(m)) for m in sent] == ["toolResponse", "toolResponse", "clientContent"] and wire.owed
    turn = sent[-1]["clientContent"]
    assert turn["turnComplete"] and [p["inlineData"]["data"] for p in turn["turns"][0]["parts"] if "inlineData" in p] == ["A", "B", "C"]
    assert '"of"' not in json.dumps(sent)


def test_the_end_of_the_answer_a_picture_cut_short_is_no_answer():
    wire, _sent = a_wire()
    wire.send(result("a", ("A", "screen")))
    assert "turnComplete" not in wire._whole({"serverContent": {"interrupted": True, "turnComplete": True}})["serverContent"]
    assert wire._whole({"serverContent": {"turnComplete": True}})["serverContent"]["turnComplete"]  # the real one
    wire.send(result("b", ("A", "screen")))
    wire._whole({"toolCall": {}, "serverContent": {"outputTranscription": {"text": "Oldu."}}})
    assert wire._whole({"serverContent": {"turnComplete": True}})["serverContent"]["turnComplete"]  # it has spoken


def test_a_session_that_thinks_keeps_the_picture_in_the_result():
    wire, sent = a_wire()
    wire.thinks = True
    wire.send(result("a", ("A", "screen")))
    assert len(sent) == 1 and sent[0]["toolResponse"]["functionResponses"][0]["parts"] == [one_model.ScreenSession._part("A")]


def test_an_answer_that_ends_without_a_word_and_only_once_does_not_leave_alice_waiting(monkeypatch):
    monkeypatch.setattr(one_model, "NO_WORD", 0.05)
    wire, _sent = a_wire()
    wire.send(result("a", ("A", "screen")))
    wire._whole({"serverContent": {"turnComplete": True}})
    assert wire._own is not None and wire._own[2]()
    wire._whole({"serverContent": {"modelTurn": {"parts": [{}]}}})
    assert not wire._own[2]()


def test_the_bar_leaves_out_the_offer_at_the_end_of_an_answer():
    s, _ws = bar(on_end(heard("teşekkür ederim"), written("Ne demek. "), written("Ne zaman istersen "), written("buradayım."), done()))
    d = s.decide(*held(LOUD))
    seen = []

    class Out:
        def on_delta(self, text): seen.append(text)
        def on_reset(self): seen.clear()
    said = s.chat([{"role": "user", "content": d.words}], stream=Out()).message["content"]
    assert said == "Ne demek." and "buradayım" not in "".join(seen)


@pytest.mark.parametrize("words, one", [("Ders programı satırındaki Aç düğmesine bas", True), ("beğen düğmesine bas", True), ("press the save button", True),
                                        ("Aç düğmesine bas ve bekle", False), ("artı düğmesine üç kere bas", False), ("müziği aç", False)])
def test_one_press_is_all_that_was_asked(words, one):
    from alice.agent import CLICK_DONE
    from alice.voice.one_model import finished

    assert finished(words, "done: click on 'Aç' (Button)\n" + CLICK_DONE) is one


def test_a_chat_summed_up_in_the_middle_of_a_job_keeps_the_request():
    from alice.session import SUMMARY_HEAD
    from alice.voice.one_model_bar import _wish

    asked, more = {"role": "user", "content": "%150 seçeneğini seç"}, {"role": "user", "content": "acele et", "_steer": True}
    summed = {"role": "user", "content": f"{SUMMARY_HEAD} the user asked for many things"}
    assert _wish([asked]) == "%150 seçeneğini seç"
    assert _wish([summed, {"role": "assistant", "content": ""}], "%150 seçeneğini seç") == "%150 seçeneğini seç"
    assert _wish([summed, more], "%150 seçeneğini seç") == "%150 seçeneğini seç / acele et" == _wish([summed, more], "%150 seçeneğini seç / acele et")
    assert _wish([summed, asked], "eski istek") == "%150 seçeneğini seç"


@pytest.mark.parametrize("note", ["rules", "mode"])
def test_a_note_that_cannot_be_sent_is_a_live_error_and_is_told_again(note):
    def drop(raw):
        raise ConnectionError("gone")

    s = BarSession(config(), agent(), open_mic=True)
    s.wire = NS(send=drop, ws=NS(send=drop), owed=False)
    s.rules.add("when a video ends", "open the next one")
    s._mode = "guide"  # the bar is in Drive by now
    told = s._told_rules
    with pytest.raises(LiveError):  # anything else ended the microphone's thread
        s._tell_rules() if note == "rules" else s._tell_mode()
    assert s.lost and s._told_rules == told and s._mode == "guide"


def test_a_wipe_stays_a_wipe_while_the_rest_of_the_words_come(monkeypatch):
    marks = NS(drawn=True)
    marks.wipe = lambda: setattr(marks, "drawn", False)
    monkeypatch.setattr(one_model, "ALICE", marks)
    s, _ = hey(lambda m, w: None)
    s._pointer = lambda *a: None
    for piece in ("sil", " lütfen", "."):
        s._saw(heard(piece))
        assert s._wiped, piece
    s._saw(heard(" sonra not defterini aç"))  # more than a wipe: the step for it is taken
    assert not s._wiped
    s._wiped, s._now = True, ""
    s._saw(heard("sil"))  # the next request, with nothing drawn: it means the document
    assert not s._wiped


def test_a_call_that_is_refused_is_no_step():
    s, ws = hey(lambda m, w: None)
    s._stopped_at, s._waiting = 1, 1
    s._run_call(ws, {"id": "c1", "name": "reflex", "args": {"goal": "x"}, "_n": 1})
    assert ws.of("toolResponse") and not s.acted and s._steps == 0


@pytest.mark.parametrize("why", ["_cancelled", "_ran_ids"])
def test_a_call_dropped_without_a_word_is_no_step(why):
    s, ws = hey(lambda m, w: None)
    setattr(s, why, frozenset({"c1"}))
    s.over, s._waiting = True, 1
    assert s._run_call(ws, {"id": "c1", "name": "reflex", "args": {"goal": "x"}}) is False
    assert not ws.sent and not s.acted and s._steps == 0 and s.over


def test_no_call_of_an_answer_to_a_wipe_acts(monkeypatch):
    marks = NS(drawn=True)
    marks.wipe = lambda: setattr(marks, "drawn", False)
    monkeypatch.setattr(one_model, "ALICE", marks)
    ag = agent()
    s, ws = hey(lambda m, w: None, ag)
    s._pointer = lambda *a: None
    done = {"serverContent": {"turnComplete": True}}
    s._saw(heard("sil"))
    s._saw({"serverContent": {"interrupted": True}})
    s._saw(done)  # the end of what they spoke into, not of the answer to "sil"
    first, second = calls("reflex", cid="c1", goal="x"), calls("reflex", cid="c2", goal="y")
    s._saw(first)
    s._saw(second)
    s._saw(done)  # the reader is ahead of the hands
    for msg in (first, second):
        s._run_call(ws, msg["toolCall"]["functionCalls"][0])
    assert [r["functionResponses"][0]["response"]["result"] for r in ws.of("toolResponse")] == [one_model.WIPED] * 2
    assert not ag.ran and not s._wiped  # it ended with the answer
