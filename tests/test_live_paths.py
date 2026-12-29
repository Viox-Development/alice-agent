"""Gemini Live paths the other Live tests leave out: the audio output, opening and prefetching the connection, the
conversation loop's edge cases (selective-mode wake gate, interruptions, the mic sender, closing), background jobs,
think, the tool guard and the conversation log.

The websocket, the audio device, the screen, the models and memory are all faked: no network, sound or screen.
"""

from __future__ import annotations

import base64
import contextlib
import io
import json
import queue
import sys
import threading
import time
from types import SimpleNamespace

import pytest

from alice.config import alice_home
from alice.tools.base import ToolResult
from alice.voice import live
from alice.voice.live import AudioOut, LiveError, LiveSession, LiveUI, NoAnswer

PCM = base64.b64encode(b"\x01\x00" * 100).decode()


@pytest.fixture(autouse=True)
def offline(monkeypatch, tmp_path):
    monkeypatch.setenv("GEMINI_API_KEY", "k")
    monkeypatch.setattr(live, "screen_frame", lambda: None)
    monkeypatch.setattr(live, "monitor_layout", lambda: "one monitor (1)")
    from alice.voice import fillers

    monkeypatch.setattr(fillers, "gemini_fillers", lambda cfg, voice, key: fillers.Fillers(voice, None, tmp_path))
    monkeypatch.setattr(LiveSession, "ANSWER_WAIT", 0.4)


REAL_MONITOR_LAYOUT = live.monitor_layout


def wait_for(cond, t=3.0):
    end = time.monotonic() + t
    while time.monotonic() < end:
        if cond():
            return True
        time.sleep(0.01)
    return False


class ScriptWS:
    """A fake Live socket: answers setup, then hands out the script. send_error(msg) may raise for chosen messages."""

    def __init__(self, script=(), send_error=None, close_error=None, late=False):
        self.script = list(script)
        self.late = late  # hand out the script only after the first message following setup
        self.sent: list[dict] = []
        self.inbox: queue.Queue = queue.Queue()
        self.closed = False
        self.send_error = send_error
        self.close_error = close_error

    def send(self, data):
        msg = json.loads(data)
        if self.send_error is not None:
            err = self.send_error(msg)
            if err is not None:
                raise err
        self.sent.append(msg)
        if "setup" in msg:
            self.inbox.put({"setupComplete": {}})
        if ("setup" in msg) != self.late and self.script:
            for m in self.script:
                self.inbox.put(m)
            self.script = []

    def recv(self, timeout=None):
        while not self.closed:
            try:
                return json.dumps(self.inbox.get(timeout=0.05))
            except queue.Empty:
                continue
        raise ConnectionError("closed")

    def close(self):
        self.closed = True
        if self.close_error is not None:
            raise self.close_error


class FakeOut:
    def __init__(self, playing_until=0.0, underruns=0, dead=None):
        self.chunks: list[bytes] = []
        self.playing_until = playing_until
        self.underruns = underruns
        self.dead = dead
        self.closed = False

    @property
    def playing(self):
        return time.monotonic() < self.playing_until

    def put(self, pcm):
        self.chunks.append(pcm)

    def clear(self):
        pass

    def close(self):
        self.closed = True


def agent_ns(**kw):
    base = dict(messages=[{"role": "system", "content": "s"}], ctx=SimpleNamespace(state={}), ui=None,
                tool_specs=lambda: [], _enable_groups_for=lambda **k: None,
                _execute_calls=lambda calls: [ToolResult("ok")])
    base.update(kw)
    return SimpleNamespace(**base)


def session(ws=None, agent=None, out=None, **voice):
    cfg = SimpleNamespace(data={"voice": {"live_models": ["m1"], "live_idle": 0.3, "live_fillers": False, **voice}})
    logs: list[str] = []
    s = LiveSession(cfg, agent or agent_ns(), log=logs.append, connect=lambda url, **k: ws,
                    out_factory=lambda: out if out is not None else FakeOut())
    return s, logs


class Sent:
    """A websocket stand-in for the unit tests: records what is sent, or fails."""

    def __init__(self, error: Exception | None = None):
        self.msgs: list[dict] = []
        self.error = error

    def send(self, data):
        if self.error is not None:
            raise self.error
        self.msgs.append(json.loads(data))

    def results(self):
        return [m["toolResponse"]["functionResponses"][0]["response"]["result"] for m in self.msgs
                if "toolResponse" in m]


# -- helpers ---------------------------------------------------------------------------------------------------------


def test_monitor_layout_names_each_screen_in_english(monkeypatch):
    import alice.tools.imaging as imaging

    mons = [{}, {"left": 0, "width": 1920, "height": 1080, "is_primary": True},
            {"left": 3840, "width": 2560, "height": 1440}, {"left": 1920, "width": 1920, "height": 1080}]

    @contextlib.contextmanager
    def capture():
        yield SimpleNamespace(monitors=mons)

    monkeypatch.setattr(imaging, "screen_capture", capture)
    assert REAL_MONITOR_LAYOUT() == "1: main, 1920x1080, left; 2: 2560x1440, right; 3: 1920x1080, middle"


def test_monitor_layout_without_a_screen_is_unknown(monkeypatch):
    import alice.tools.imaging as imaging

    def broken():
        raise OSError("no display")

    monkeypatch.setattr(imaging, "screen_capture", broken)
    assert REAL_MONITOR_LAYOUT() == "unknown"


def test_small_helpers():
    assert live.sanitize_schema("x") == "x"
    assert live.decode(b'{"a": 1}') == {"a": 1}
    closed = []

    def bad_close():
        closed.append(1)
        raise OSError("gone")

    live._close(SimpleNamespace(close=bad_close))
    assert closed == [1]


def test_live_ui_forwards_unknown_events_and_keeps_tools_to_itself():
    calls = []
    ui = LiveUI(SimpleNamespace(stream_delta=lambda t: calls.append(t), tool_start=lambda *a: calls.append("tool")))
    ui.stream_delta("merhaba")
    ui.whatever("x")  # the inner UI has no such event: swallowed
    ui.tool_start("c1", "windows", "y" * 200)
    ui.tool_end("c1", "windows", "ok")
    assert calls == ["merhaba"] and ui.tools == ["windows(" + "y" * 80 + ")"]


def test_playback_thread_priority_is_raised_on_windows(monkeypatch):
    raised = []
    kernel = SimpleNamespace(GetCurrentThread=lambda: "me", SetThreadPriority=lambda t, p: raised.append((t, p)))
    monkeypatch.setattr(live, "sys", SimpleNamespace(platform="win32"))
    monkeypatch.setitem(sys.modules, "ctypes", SimpleNamespace(windll=SimpleNamespace(kernel32=kernel)))
    live._raise_thread_priority()
    assert raised == [("me", 2)]
    monkeypatch.setitem(sys.modules, "ctypes", SimpleNamespace())  # no windll: only a hint, playback goes on
    live._raise_thread_priority()


# -- AudioOut --------------------------------------------------------------------------------------------------------


class Stream:
    def __init__(self, out_ref, underrun=True):
        self.out_ref = out_ref
        self.writes: list[bytes] = []
        self.underrun = underrun

    def __enter__(self):
        return self

    def __exit__(self, *a):
        pass

    def write(self, piece):
        self.writes.append(piece)
        if len(self.writes) == 1:
            self.out_ref[0].clear()  # the user cut in while the first piece played
        return self.underrun


def test_playback_stops_mid_chunk_after_an_interruption_and_counts_stutters(monkeypatch):
    holder: list = []
    stream = Stream(holder)
    monkeypatch.setitem(sys.modules, "sounddevice", SimpleNamespace(RawOutputStream=lambda **kw: stream))
    out = AudioOut.__new__(AudioOut)
    holder.append(out)
    out.PREBUFFER = 0.0
    AudioOut.__init__(out)
    out.put(b"\x01\x00" * 2400)  # two 50 ms pieces
    assert wait_for(lambda: len(stream.writes) == 1 and out.played > 0)
    out.close()
    out._t.join(2)
    assert out.underruns == 1 and out.played == 2400 and len(stream.writes) == 1


def test_gather_takes_the_same_answer_and_skips_while_already_playing():
    out = AudioOut.__new__(AudioOut)
    out.rate, out._gen, out.q = 24000, 3, queue.Queue()
    out.PREBUFFER = 0.05
    out.busy_until = time.monotonic() + 5
    assert out._gather(b"a") == b"a"  # still playing: no prebuffer wait
    out.busy_until = 0.0
    out.q.put((2, b"old"))
    out.q.put((3, b"new"))
    assert out._gather(b"a", 3) == b"anew"


def test_drain_waits_until_playing_ends_or_stop():
    out = AudioOut.__new__(AudioOut)
    out.q, out._holding, out.busy_until = queue.Queue(), False, time.monotonic() + 0.15
    t0 = time.monotonic()
    out.drain(timeout=2)
    assert 0.1 <= time.monotonic() - t0 < 1.5
    out.busy_until = time.monotonic() + 5
    out.drain(timeout=2, stop=lambda: True)  # stop: returns at once


# -- availability, setup and the connection --------------------------------------------------------------------------


def test_playing_follows_the_open_output():
    s, _logs = session()
    assert s.playing is False
    s._out = SimpleNamespace(playing=True)
    assert s.playing is True


def test_unavailable_without_a_key_or_the_websockets_package(monkeypatch):
    s, _logs = session()
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    assert s.available is False
    monkeypatch.setenv("GEMINI_API_KEY", "k")
    s._connect = None
    monkeypatch.setitem(sys.modules, "websockets.sync.client", None)
    assert s.available is False


def test_setup_refreshes_memory_and_leaves_the_list_of_loadable_tools_out():
    seen = []
    agent = agent_ns(refresh_memory=lambda force=False: seen.append(("memory", force)))
    agent.messages[0]["content"] += "\n\n# Loadable tools\n- github (git)"
    s, _logs = session(agent=agent)
    setup = s._setup("m1")["setup"]
    assert setup["model"] == "models/m1" and seen == [("memory", True)]
    assert "# Loadable tools" not in setup["systemInstruction"]["parts"][0]["text"]


def test_a_broken_config_file_keeps_the_voice():
    p = alice_home() / "config.toml"
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text("[voice\nlive_voice = ", encoding="utf-8")
    s, _logs = session()
    assert s.current_voice() == "Kore"


def test_history_comes_from_the_session_log():
    s, _logs = session()
    s._history = [(time.time(), "saat kaç", "on bir")]
    text = s.history_text()
    assert "User: saat kaç / You: on bir" in text


def test_open_uses_the_websockets_package_and_reports_every_failure(monkeypatch):
    urls = []

    class Broken:
        def send(self, data):
            raise OSError("1007 invalid argument")

        def close(self):
            raise OSError("already closed")

    def connect(url, **kw):
        urls.append(url)
        return Broken()

    monkeypatch.setitem(sys.modules, "websockets.sync.client", SimpleNamespace(connect=connect))
    s, _logs = session()
    s._connect = None
    with pytest.raises(LiveError, match="m1: 1007 invalid argument"):
        s._open()
    assert len(urls) == 1


def test_open_reports_a_connection_failure():
    def refuse(url, **kw):
        raise OSError("refused")

    s, _logs = session()
    s._connect = refuse
    with pytest.raises(LiveError, match="could not connect: refused"):
        s._open()


def test_prefetch_once_and_report_its_error_when_taken():
    s, _logs = session()
    opened = threading.Event()

    def failing_open():
        opened.wait(2)
        raise LiveError("quota exhausted")

    s._open = failing_open
    s.discard()  # nothing opened yet: nothing to close
    s.prefetch()
    first = s._pre
    s.prefetch()  # already opening: the same attempt is kept
    assert s._pre is first
    opened.set()
    with pytest.raises(LiveError, match="quota exhausted"):
        s._take()


# -- the conversation loop -------------------------------------------------------------------------------------------


def sc(**kw):
    return {"serverContent": kw}


def audio_part():
    return {"modelTurn": {"parts": [{"inlineData": {"data": PCM}}]}}


def test_selective_mode_holds_the_answer_until_gemini_hears_alice():
    ws = ScriptWS([sc(**audio_part()), sc(inputTranscription={"text": " "}),
                   sc(inputTranscription={"text": "Alice naber"}), sc(turnComplete=True)])
    out = FakeOut()
    s, logs = session(ws, out=out)

    def hint():
        raise RuntimeError("whisper crashed")

    s.converse("", queue.Queue(), threading.Event(), first_audio=b"\x01\x00" * 1600, hint=hint, need_wake=True)
    assert out.chunks == [b"\x01\x00" * 100]  # held, then played once "Alice" was heard
    assert not any("did not hear" in line for line in logs)


@pytest.mark.parametrize("last", [sc(**audio_part()), sc(turnComplete=True),
                                  {"toolCall": {"functionCalls": [{"id": "1", "name": "windows", "args": {}}]}}])
def test_selective_mode_stays_silent_when_gemini_did_not_hear_alice(last):
    ws = ScriptWS([sc(inputTranscription={"text": "merhaba arkadaşlar nasılsınız"}), last])
    out = FakeOut()
    ran = []
    s, logs = session(ws, agent=agent_ns(_execute_calls=lambda c: ran.append(c) or [ToolResult("ok")]), out=out)
    corrections = []
    s.on_correction = corrections.append
    s.converse("", queue.Queue(), threading.Event(), first_audio=b"\x01\x00" * 1600, need_wake=True)
    assert out.chunks == [] and ran == []
    assert any("Gemini did not hear 'Alice'" in line for line in logs)
    assert corrections and corrections[0].startswith("[gemini duymadı] merhaba")


def test_an_interruption_notes_the_unheard_part_and_logs_stutters():
    ws = ScriptWS([sc(**audio_part(), outputTranscription={"text": "Bu, sana anlatacağım epey uzun bir cevabın ilk "
                                                                    "cümlesi ve devamı da var."}),
                   sc(interrupted=True)])
    s, logs = session(ws, out=FakeOut(underruns=2))
    s.converse("anlat", queue.Queue(), threading.Event())
    assert "live interrupted (the user spoke, or noise)" in logs and "live audio stuttered: 2 times" in logs
    notes = [m for m in ws.sent if "clientContent" in m and not m["clientContent"]["turnComplete"]]
    assert notes and "did not hear" in notes[0]["clientContent"]["turns"][0]["parts"][0]["text"]


def test_a_background_task_can_speak_and_think_fills_the_wait(tmp_path):
    agent = agent_ns()

    def run(calls):
        agent.ctx.state["task_hooks"]["say"]("yarısı bitti")  # a background task's progress, said by Alice
        return [ToolResult("ok")]

    agent._execute_calls = run
    ws = ScriptWS([{"toolCall": {"functionCalls": [{"id": "1", "name": "windows", "args": {}},
                                                    {"id": "2", "name": "think", "args": {"question": "neden?"}}]}}])
    s, _logs = session(ws, agent=agent)
    filled = []
    s._fill = lambda state, out, fc: filled.append(fc["name"])
    s.think_answer = lambda q, c="": "çünkü"
    s.converse("selam", queue.Queue(), threading.Event())
    texts = [m["clientContent"]["turns"][0]["parts"][0]["text"] for m in ws.sent if "clientContent" in m]
    assert "yarısı bitti" in texts and filled == ["think"]
    assert wait_for(lambda: any("çünkü" in r for r in Sent.results(SimpleNamespace(msgs=ws.sent))))
    assert "task_hooks" not in agent.ctx.state


def test_screen_frames_go_out_and_a_failed_one_is_skipped():
    video = []

    def fail_second_video(msg):
        if (msg.get("realtimeInput") or {}).get("video"):
            video.append(1)
            if len(video) == 2:
                return OSError("socket closed")
        return None

    ws = ScriptWS([sc(turnComplete=True), sc(inputTranscription={"text": "ekrana bak"})], send_error=fail_second_video,
                  late=True)  # the turn starts after the first frame went out with the first sentence
    s, _logs = session(ws, live_screen="turn")
    s.grab = lambda: base64.b64encode(b"jpeg").decode()
    s.converse("", queue.Queue(), threading.Event(), first_audio=b"\x01\x00" * 1600)
    assert wait_for(lambda: len(video) == 2)
    assert sum(1 for m in ws.sent if (m.get("realtimeInput") or {}).get("video")) == 1


def test_the_mic_sender_streams_real_sound_and_stops_on_a_send_error():
    audio_sends = []

    def fail_second_audio(msg):
        if (msg.get("realtimeInput") or {}).get("audio"):
            audio_sends.append(1)
            if len(audio_sends) == 2:
                return OSError("socket closed")
        return None

    ws = ScriptWS(send_error=fail_second_audio)
    frames: queue.Queue = queue.Queue()
    for _ in range(4):
        frames.put(b"\x01\x00" * 800)  # 1600 bytes each: two make one 100 ms send
    s, _logs = session(ws, live_idle=3)
    s.gated = True
    t0 = time.monotonic()
    with pytest.raises(NoAnswer, match="socket closed"):
        s.converse("selam", frames, threading.Event())
    assert len(audio_sends) == 2 and time.monotonic() - t0 < 2.5  # the failed send ended the session


def test_closing_waits_for_the_last_sentence_and_keeps_a_pending_question(monkeypatch):
    from alice.hud import views

    def broken(state, detail=""):
        raise RuntimeError("no hud")

    monkeypatch.setattr(views, "voice_state", broken)
    agent = agent_ns()
    stop = threading.Event()

    def ask_then_stop(calls):
        # The user stops the session once the question is out (#1447). A 0.3 s timer started before converse() ran
        # out during the session's own start on a slow runner (connecting, opening the audio output), so the session
        # closed before it read the tool call, and there was no question to keep.
        answer = agent.ui.ask_permission("shell", "sil", "high")
        stop.set()
        return [ToolResult(answer)]

    agent._execute_calls = ask_then_stop
    ws = ScriptWS([{"toolCall": {"functionCalls": [{"id": "1", "name": "run_command", "args": {"command": "rm x"}}]}}],
                  close_error=OSError("already closed"))
    out = FakeOut(dead=RuntimeError("no device"))
    s, logs = session(ws, agent=agent, out=out)

    def converse_while_playing():
        out.playing_until = time.monotonic() + 0.6  # still speaking when stopped
        s.converse("dosyayı sil", queue.Queue(), stop)

    t0 = time.monotonic()
    converse_while_playing()
    assert time.monotonic() - t0 >= 0.5  # the last sentence was not cut off
    assert "live could not open the audio output: no device" in logs and s._ask is not None
    # The next session still waits for the user's answer to that question (asked at the same moment).
    first = s._ask
    s._connect = lambda url, **k: ScriptWS()
    s._out_factory = FakeOut
    with pytest.raises(NoAnswer):
        s.converse("hmm", queue.Queue(), threading.Event())
    assert s._ask == first


# -- small session methods -------------------------------------------------------------------------------------------


def test_wake_verdict_accepts_ali_anywhere():
    assert LiveSession._wake_verdict("tamam ali gel") is True


def test_unverified_claim_on_close_is_only_logged_and_a_closed_socket_is_tolerated():
    s, logs = session()
    s._new_turn()
    state = {"said": ["Dosyayı sildim."], "asked": 1.0, "pending": True}
    s._check_claim(Sent(), state, send=False)
    assert any("live unverified claim (no tool was called)" in line for line in logs)
    state = {"said": ["Mesajı gönderdim."], "asked": 2.0, "pending": True}
    s._check_claim(Sent(OSError("closed")), state)
    assert state["pending"] is False


def test_a_tool_whose_risk_check_fails_is_not_a_read():
    def risk_for(args):
        raise ValueError("bad args")

    s, _logs = session(agent=agent_ns(tools={"blender": SimpleNamespace(risk_for=risk_for)}))
    assert s._is_read({"name": "blender", "args": {}}) is False


def test_latency_measures_end_to_end_and_survives_a_broken_record(monkeypatch):
    from alice.voice import latency

    def broken(*a, **kw):
        raise OSError("disk")

    monkeypatch.setattr(latency, "record", broken)
    s, logs = session()
    s._latency(0.5, {"ended": time.monotonic() - 1.0}, LiveUI())
    assert any(line.startswith("live end-to-end latency: ") for line in logs)


def test_cut_notes_are_skipped_when_off_heard_or_unsendable():
    s, logs = session()
    out = SimpleNamespace(played=100)
    s.cut_notes = False
    s._note_cut(Sent(), {"recv": 100, "said": ["uzun bir cevap"], "mute": False}, out)
    s.cut_notes = True
    ws = Sent()
    s._note_cut(ws, {"recv": 100, "play0": 0, "said": ["her şey duyuldu"], "mute": False}, out)  # all of it played
    assert ws.msgs == []
    state = {"recv": 200, "play0": 0, "said": ["Bu cevabın yarısı duyuldu ama geri kalanı hiç duyulmadı."],
             "mute": False}
    s._note_cut(Sent(OSError("closed")), state, out)
    assert state["said"] == ["Bu cevabın yarısı duyuldu ama geri kalanı hiç duyulmadı."] and not logs


def test_a_broken_filler_stays_silent():
    s, logs = session(live_fillers=True)

    class Broken:
        def get(self, *a):
            raise OSError("no audio")

    s.fillers = lambda: Broken()
    out = FakeOut()
    s._fill({"asked": 1.0}, out, {"name": "windows"})
    assert out.chunks == [] and logs == []


# -- background jobs and their delivery ------------------------------------------------------------------------------


def test_a_second_screen_task_is_refused_even_on_a_closed_socket():
    s, _logs = session()
    s._tasks = 1
    s._run_background(Sent(OSError("closed")), {"id": "1", "name": "computer_task", "args": {}})
    assert s._tasks == 1


def test_a_background_task_that_cannot_be_acknowledged_does_not_start():
    ran = []
    s, _logs = session(agent=agent_ns(_execute_calls=lambda c: ran.append(c) or [ToolResult("ok")]))
    s._run_background(Sent(OSError("closed")), {"id": "1", "name": "computer_task", "args": {}})
    time.sleep(0.05)
    assert ran == [] and s._tasks == 0


def test_a_crashing_background_task_reports_the_error(monkeypatch):
    inits = []
    monkeypatch.setitem(sys.modules, "comtypes", SimpleNamespace(CoInitialize=lambda: inits.append(1)))

    def crash(calls):
        raise RuntimeError("mouse locked")

    s, logs = session(agent=agent_ns(_execute_calls=crash))
    ws = Sent()
    s._run_background(ws, {"id": "1", "name": "computer_task", "args": {"task": "x"}})
    assert wait_for(lambda: len(ws.msgs) == 2)
    assert inits == [1] and "ERROR RuntimeError: mouse locked" in ws.msgs[1]["clientContent"]["turns"][0]["parts"][0]["text"]
    assert wait_for(lambda: s._tasks == 0)


def test_a_result_for_a_closed_conversation_is_announced():
    s, _logs = session()
    said = []
    s.announce = said.append
    s._deliver("computer_task", "ERROR: window not found. More.", origin=Sent(OSError("closed")))
    assert said == ["Screen task failed: ERROR: window not found."]


# -- think -----------------------------------------------------------------------------------------------------------


def test_an_empty_think_question_is_sent_back():
    s, _logs = session()
    ws = Sent()
    s._run_think(ws, {"id": "1", "name": "think", "args": {"question": "  "}})
    assert ws.results() == ["ERROR: question is empty. Put the user's question in question."]
    s._run_think(Sent(OSError("closed")), {"id": "2", "name": "think", "args": {}})  # closed: no crash


def test_a_failing_think_tells_the_model_to_answer_itself():
    s, logs = session()

    def boom(q, c=""):
        raise TimeoutError("all models busy")

    s.think_answer = boom
    ws = Sent()
    s._run_think(ws, {"id": "1", "name": "think", "args": {"question": "neden?"}})
    assert wait_for(lambda: ws.results())
    assert ws.results()[0].startswith("ERROR: could not think it through (TimeoutError)")
    assert wait_for(lambda: s._bg == 0 and s._thinking == 0)


def _late(s, ws, age):
    s._bg, s._thinking = 1, 1
    s.think_answer = lambda q, c="": "geç cevap"
    timer = threading.Timer(60, lambda: None)
    s._think_thread(ws, "neden?", "", lambda text: None, [True], threading.Lock(), timer, time.monotonic() - age)


def test_a_think_answer_that_is_too_late_is_dropped():
    s, logs = session()
    ws = Sent()
    _late(s, ws, live.THINK_STALE + 5)
    assert ws.msgs == [] and any("came too late" in line for line in logs) and s._bg == 0 and s._thinking == 0


def test_a_late_think_answer_on_a_closed_socket_is_dropped_quietly():
    s, _logs = session()
    _late(s, Sent(OSError("closed")), 30)
    assert s._bg == 0


def test_think_role_falls_back_to_the_brain():
    s, logs = session()

    def broken(role):
        raise KeyError(role)

    assert s._think_role(SimpleNamespace(auto_chain=broken)) == "brain"
    assert s._think_role(SimpleNamespace(auto_chain=lambda role: [], chain=lambda role: [])) == "brain"


def test_think_routing_errors_keep_the_fast_chain(monkeypatch):
    from alice.providers import jev_route

    def broken(*a, **kw):
        raise RuntimeError("no measurements")

    monkeypatch.setattr(jev_route, "voice_chain", broken)
    s, logs = session()
    router = SimpleNamespace(auto_chain=lambda role: ["groq:a"], chain=lambda role: ["x:b", "groq:a"], role_overrides={})
    assert s._think_role(router, "neden?") == LiveSession.THINK_ROLE
    assert router.role_overrides[LiveSession.THINK_ROLE] == ["groq:a", "x:b"]
    assert "live think routing error: no measurements" in logs


# -- the tool thread -------------------------------------------------------------------------------------------------


def test_a_stuck_background_tool_times_out(monkeypatch):
    monkeypatch.setitem(sys.modules, "comtypes", SimpleNamespace(CoInitialize=lambda: None))
    s, _logs = session()
    release = threading.Event()
    res = s._on_tool_thread(lambda: release.wait(5) and ToolResult("late"), timeout=0.05)
    release.set()
    assert res.is_error and "did not finish within 0 s" in res.text


def test_a_crashing_background_tool_returns_an_error():
    s, _logs = session()

    def crash():
        raise ValueError("no tab")

    res = s._on_tool_thread(crash, timeout=2)
    assert res.is_error and res.text == "ValueError: no tab"


# -- _run_call -------------------------------------------------------------------------------------------------------


def test_the_tool_limit_reply_survives_a_closed_socket():
    s, _logs = session(live_tool_budget=0)
    s._run_call(Sent(OSError("closed")), {"id": "1", "name": "windows", "args": {}})
    assert s._turn["n"] == 1


def test_task_control_on_a_closed_socket_does_not_crash():
    ran = []
    s, _logs = session(agent=agent_ns(_execute_calls=lambda c: ran.append(c) or [ToolResult("paused")]))
    s._run_call(Sent(OSError("closed")), {"id": "1", "name": "task_control", "args": {"action": "pause"}})
    assert len(ran) == 1


def test_think_calls_go_to_the_thinker():
    s, _logs = session()
    s.think_answer = lambda q, c="": "çünkü"
    ws = Sent()
    s._run_call(ws, {"id": "1", "name": "think", "args": {"question": "neden?"}})
    assert wait_for(lambda: ws.results() and "çünkü" in ws.results()[0])


def test_a_tool_result_on_a_closed_socket_does_not_crash():
    s, _logs = session()
    s.TOOL_TIMEOUT = 5
    s._run_call(Sent(OSError("closed")), {"id": "1", "name": "windows", "args": {}})
    assert s._turn["ok"] == 1


def test_a_refused_call_asks_for_approval_and_the_repeat_runs():
    """LiveUI refuses the first call so the model asks out loud; the agent's refusal is English now."""
    answers = iter([ToolResult("The user denied this call. Don't try the same thing again; find another way or ask "
                               "the user.", is_error=True), ToolResult("silindi")])
    ran = []
    s, _logs = session(agent=agent_ns(_execute_calls=lambda c: ran.append(c) or [next(answers)]))
    s.TOOL_TIMEOUT = 5
    ws = Sent()
    call = {"id": "1", "name": "run_command", "args": {"command": "rm eski.txt"}}
    s._run_call(ws, call)
    s._run_call(ws, {**call, "id": "2"})  # the user said "evet" (yes) a moment later
    assert ws.results() == ["approval needed: ask the user briefly; if they say yes, repeat the same call.", "silindi"]
    assert len(ran) == 2 and not s._turn.get("errors")


def _png() -> str:
    from PIL import Image

    buf = io.BytesIO()
    Image.new("RGB", (4, 4), "red").save(buf, "PNG")
    return base64.b64encode(buf.getvalue()).decode()


@pytest.mark.parametrize("video_ok", [True, False])
def test_a_tool_image_is_shown_to_the_model(video_ok):
    res = ToolResult("ekran")
    res.images = [_png()]
    s, _logs = session(agent=agent_ns(_execute_calls=lambda c: [res]))
    s.TOOL_TIMEOUT = 5

    class WS(Sent):
        def send(self, data):
            if "video" in json.loads(data).get("realtimeInput", {}) and not video_ok:
                raise OSError("too big")
            super().send(data)

    ws = WS()
    s._run_call(ws, {"id": "1", "name": "computer", "args": {"action": "screenshot"}})
    assert ws.results() == (["ekran\n(the image was sent to you separately)"] if video_ok else ["ekran"])


def test_reply_on_a_closed_socket_does_not_crash():
    s, _logs = session()
    s._reply(Sent(OSError("closed")), {"id": "1", "name": "windows"}, "x")


# -- corrections, memory and the conversation log --------------------------------------------------------------------


def test_an_old_turn_is_not_recorded_as_corrected():
    s, _logs = session()
    seen = []
    s.on_correction = seen.append
    s._record_correction((time.time() - 300, "aç", "açtım"), "sana demedim")
    assert seen == []


def test_correction_recording_errors_do_not_break_the_conversation(monkeypatch):
    import alice.evals as evals

    def broken(*a, **kw):
        raise OSError("disk full")

    monkeypatch.setattr(evals, "record_feedback", broken)
    s, logs = session()

    def bad_hook(text):
        raise RuntimeError("corpus locked")

    s.on_correction = bad_hook
    s._record_correction((time.time(), "aç", "açtım"), "sana demedim")
    assert not any("added to the test set" in line for line in logs)


def test_recall_brings_the_memory_vaults_context():
    asked = []

    def context(text):
        asked.append(text)
        return "V3 source-backed context: Kullanıcının adı Hayat."

    s, _logs = session(agent=agent_ns(kasa=True, _kasa_context=context))
    assert s._recall("adımı hatırlıyor musun") == "[hafızadan]\nV3 source-backed context: Kullanıcının adı Hayat."
    assert asked == ["adımı hatırlıyor musun"]


def test_recall_without_a_vault_or_with_a_broken_one_gives_no_extra_context():
    def broken(text):
        raise RuntimeError("index broken")

    assert session()[0]._recall("dün ne konuştuk") == ""  # no vault attached (tests, a subagent)
    assert session(agent=agent_ns(kasa=False, _kasa_context=lambda t: "x"))[0]._recall("dün") == ""
    assert session(agent=agent_ns(kasa=True, _kasa_context=broken))[0]._recall("dün ne konuştuk") == ""
    assert session(agent=agent_ns(kasa=True, _kasa_context=lambda t: ""))[0]._recall("selam") == ""


def test_recall_goes_with_the_first_sentence():
    ws = ScriptWS([{"serverContent": {"turnComplete": True}}])
    s, _logs = session(ws, agent=agent_ns(kasa=True, _kasa_context=lambda t: "Kurallar: kısa cevap."))
    s.converse("selam", queue.Queue(), threading.Event())
    texts = [m["clientContent"]["turns"][0]["parts"][-1]["text"] for m in ws.sent if "clientContent" in m]
    assert texts and texts[0] == "selam\n\n[hafızadan]\nKurallar: kısa cevap."


def _wait(cond, t=3.0):
    end = time.monotonic() + t
    while time.monotonic() < end:
        if cond():
            return True
        time.sleep(0.02)
    return False


def _texts(ws, complete=None):
    return [(m["clientContent"]["turns"][0]["parts"][-1]["text"], m["clientContent"].get("turnComplete"))
            for m in ws.sent if "clientContent" in m and (complete is None or
                                                          m["clientContent"].get("turnComplete") is complete)]


def test_a_spoken_turn_gets_the_memory_vaults_context_for_the_next_answer():
    asked = []

    def context(text):
        asked.append(text)
        return "Kullanıcının adı Hayat."

    ws = ScriptWS([{"serverContent": {"inputTranscription": {"text": "adımı hatırlıyor musun"}}},
                   {"serverContent": {"turnComplete": True}}])
    s, _logs = session(ws, agent=agent_ns(kasa=True, _kasa_context=context, _kasa_stop=lambda c: ""))
    s.converse("", queue.Queue(), threading.Event(), first_audio=b"\0\0" * 1600)
    assert _wait(lambda: _texts(ws))
    assert asked == ["adımı hatırlıyor musun"]
    # Added to the history without asking for a reply: it informs the next answer and doesn't start one.
    assert _texts(ws) == [("[hafızadan]\nKullanıcının adı Hayat.", False)]


def test_a_live_turn_that_ran_tools_gets_beyins_receipt_reminder_once():
    stops = []

    def stop(continued):
        stops.append(continued)
        return "" if continued else "Write the receipt for this work."

    ws = ScriptWS([{"serverContent": {"inputTranscription": {"text": "app.py dosyasını düzelt"}}},
                   {"toolCall": {"functionCalls": [{"id": "c1", "name": "edit_file", "args": {"path": "app.py"}}]}},
                   {"serverContent": {"turnComplete": True}}])
    agent = agent_ns(kasa=True, _kasa_context=lambda t: "", _kasa_stop=stop)
    s, _logs = session(ws, agent=agent, live_idle=1.0)
    s.converse("", queue.Queue(), threading.Event(), first_audio=b"\0\0" * 1600)
    assert _wait(lambda: stops)
    assert stops == [False]
    reminders = [t for t, done in _texts(ws) if "receipt" in t]
    assert reminders == ["[memory vault] Write the receipt for this work."]
    assert ("[memory vault] Write the receipt for this work.", True) in _texts(ws)  # the model answers it


def test_a_live_turn_without_tools_asks_beyin_nothing_at_its_end():
    stops = []
    ws = ScriptWS([{"serverContent": {"inputTranscription": {"text": "saat kaç"}}},
                   {"serverContent": {"turnComplete": True}}])
    s, _logs = session(ws, agent=agent_ns(kasa=True, _kasa_context=lambda t: "", _kasa_stop=stops.append))
    s.converse("", queue.Queue(), threading.Event(), first_audio=b"\0\0" * 1600)
    assert stops == []


def test_the_turn_after_a_reminder_is_a_continued_stop_and_a_new_spoken_turn_is_not():
    from alice.voice.live import LiveSession

    stops = []
    s, _logs = session(agent=agent_ns(kasa=True, _kasa_context=lambda t: "",
                                      _kasa_stop=lambda c: stops.append(c) or ("Write it." if not c else "")))
    sent = Sent()
    state: dict = {}
    LiveSession._kasa_turn_end(s, sent, state, "dosyayı düzelt", tooled=True)
    LiveSession._kasa_turn_end(s, sent, state, "", tooled=True)  # the model's answer to the reminder
    LiveSession._kasa_turn_end(s, sent, state, "başka bir dosya", tooled=True)  # the user's next request
    assert stops == [False, True, False]


def test_log_marks_an_empty_cut():
    s, logs = session()
    ui = LiveUI()
    s._flush_log({"heard": [], "said": [], "cut": True}, ui)
    assert "live empty cut-off: the answer was cut but no speech came from the user (echo or noise)" in logs
    state = {"heard": ["saat kaç"], "said": ["on bir"]}
    s._flush_log(state, ui)
    assert "ep" not in state and s._history[-1][1:] == ("saat kaç", "on bir")


def test_the_server_going_away_ends_the_conversation():
    s, logs = session(ScriptWS([{"goAway": {"timeLeft": "1s"}}]), live_idle=3)
    t0 = time.monotonic()
    with pytest.raises(NoAnswer):  # so that "selam" gets its answer another way
        s.converse("selam", queue.Queue(), threading.Event())
    assert time.monotonic() - t0 < 2.5 and "live closed" in logs
