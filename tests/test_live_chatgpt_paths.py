"""alice/voice/live_chatgpt.py paths the protocol tests in test_live_chatgpt.py leave out: proxy discovery, warm-up,
server errors, echo and barge-in corners, the phone-call hooks, and the think/press_key/tool runners.

No network and no real audio: the WebSocket, the player and the agent are fakes."""

from __future__ import annotations

import base64
import json
import queue
import sys
import threading
import time
from types import SimpleNamespace as NS

import pytest

from alice.tools.base import ToolResult
from alice.voice import live_chatgpt
from alice.voice.live import LiveError
from alice.voice.live_chatgpt import RealtimeSession, openai_schema, resample_16_to_24

AUDIO = base64.b64encode(b"\x01\x02" * 12).decode()


class Out:
    """A player whose `playing` follows put/clear, with optional failing drain/close."""

    def __init__(self, play_secs: float = 0.0):
        self.data = bytearray()
        self.cleared = 0
        self.secs = play_secs
        self.until = 0.0
        self.underruns = 0

    @property
    def playing(self):
        return time.monotonic() < self.until

    def put(self, pcm):
        self.data.extend(pcm)
        self.until = time.monotonic() + self.secs

    def clear(self):
        self.cleared += 1
        self.until = 0.0

    def close(self):
        pass


class WS:
    """Scripted server: dicts are sent as JSON, exceptions are raised, callables run (then the next event comes)."""

    def __init__(self, events=(), fail_send=False, fail_close=False):
        self.events = list(events)
        self.sent: list[dict] = []
        self.closed = False
        self.fail_send, self.fail_close = fail_send, fail_close

    def recv(self, timeout=None):
        while self.events:
            ev = self.events.pop(0)
            if callable(ev):
                ev()
                continue
            if isinstance(ev, BaseException):
                raise ev
            return json.dumps(ev) if isinstance(ev, dict) else ev
        raise TimeoutError()

    def send(self, raw):
        if self.fail_send:
            raise OSError("socket closed")
        self.sent.append(json.loads(raw))

    def close(self):
        self.closed = True
        if self.fail_close:
            raise OSError("already closed")

    def types(self):
        return [m.get("type") for m in self.sent]


def session(ws=None, out=None, logs=None, **voice):
    v = {"live_realtime_model": "gpt-realtime-2.1", "live_realtime_voice": "marin", "live_idle": 0.2,
         "live_silence_ms": 600}
    v.update(voice)
    cfg = NS(data={"voice": v, "providers": {}})
    agent = NS(messages=[{"role": "system", "content": "Sen ALICE'sin."}], ui=NS(), tools={},
               refresh_memory=lambda force=False: None)
    log = logs.append if logs is not None else (lambda s: None)
    s = RealtimeSession(cfg, agent, log=log, out_factory=(lambda: out) if out is not None else Out,
                        connect=(lambda url, secret: ws) if ws is not None else None)
    s._secret = lambda: "sk-test-0000"  # noqa: SLF001
    s.hud_on = False
    return s


def run(s, first="", frames=None, **kw):
    s.converse(first, frames if frames is not None else queue.Queue(), threading.Event(), **kw)


# ------------------------------------------------------------------ module helpers
def test_openai_schema_type_lists_and_nullable():
    got = openai_schema({"type": "OBJECT", "properties": {
        "a": {"type": ["STRING", "null"], "nullable": True},
        "b": {"type": ["integer", "NUMBER"]},
        "c": {"type": ["null"]},  # bug: became an empty list, which the server rejects
        "d": {"anyOf": [{"type": "BOOLEAN"}, {"type": "Custom"}]}}})
    props = got["properties"]
    assert props["a"] == {"type": "string"}
    assert props["b"]["type"] == ["integer", "number"]
    assert props["c"]["type"] == "null"
    assert props["d"]["anyOf"] == [{"type": "boolean"}, {"type": "custom"}]


def test_close_waits_for_a_running_prepare_and_ignores_close_errors():
    t = threading.Thread(target=time.sleep, args=(0.05,))
    t.start()
    ws = WS(fail_close=True)
    live_chatgpt._close({"thread": t, "ws": ws})
    assert not t.is_alive() and ws.closed
    live_chatgpt._close({})  # nothing prepared: nothing to do


def test_is_open_reads_the_protocol_state():
    assert live_chatgpt._is_open(NS(protocol=NS(state=NS(name="OPEN"))))
    assert not live_chatgpt._is_open(NS(protocol=NS(state=NS(name="CLOSED"))))
    assert live_chatgpt._is_open(object())  # unknown: try it anyway


def test_resample_odd_or_tiny_input():
    assert resample_16_to_24(b"") == b""
    assert resample_16_to_24(b"\x01") == b""  # half a sample
    assert len(resample_16_to_24(b"\x10\x00")) == 2  # one sample -> one sample (3 // 2)


# ------------------------------------------------------------------ proxy and availability
def test_read_proxy_from_cliproxy_settings(tmp_path, monkeypatch):
    from alice.app import cliproxy

    (tmp_path / "keys.txt").write_text("# keys\napi_key= sk-test-0000 \n", encoding="utf-8")
    monkeypatch.setattr(cliproxy, "settings", lambda: {"installed": True, "dir": tmp_path, "port": 9999})
    assert RealtimeSession._read_proxy() == {"base": "http://127.0.0.1:9999", "key": "sk-test-0000"}
    (tmp_path / "keys.txt").write_text("other=1\n", encoding="utf-8")
    assert RealtimeSession._read_proxy() is None  # installed but no client key
    monkeypatch.setattr(cliproxy, "settings", lambda: {"installed": False})
    assert RealtimeSession._read_proxy() is None
    (tmp_path / "keys.txt").unlink()
    monkeypatch.setattr(cliproxy, "settings", lambda: {"installed": True, "dir": tmp_path, "port": 1})
    assert RealtimeSession._read_proxy() is None  # unreadable keys file


def test_available_needs_proxy_websockets_and_a_model(monkeypatch):
    s = session()
    s._proxy = None  # noqa: SLF001
    assert not s.available
    s._proxy = {"base": "http://127.0.0.1:8317", "key": "sk-test-0000"}  # noqa: SLF001
    assert s.available
    s.model = ""
    assert not s.available
    s.model = "gpt-realtime-2.1"
    monkeypatch.setitem(sys.modules, "websockets.sync.client", None)
    assert not s.available


def test_secret_without_proxy_and_ws_url():
    s = session()
    del s._secret  # the real method  # noqa: SLF001
    s._proxy = None  # noqa: SLF001
    with pytest.raises(LiveError, match="not set up"):
        s._secret()  # noqa: SLF001
    assert s._ws_url() == "ws://127.0.0.1:8317/v1/realtime?model=gpt-realtime-2.1"  # noqa: SLF001
    s._proxy = {"base": "https://proxy.test", "key": "k"}  # noqa: SLF001
    assert s._ws_url() == "wss://proxy.test/v1/realtime?model=gpt-realtime-2.1"  # noqa: SLF001


def test_open_uses_websockets_with_the_bearer_key(monkeypatch):
    from websockets.sync import client

    got = {}

    def fake_connect(url, **kw):
        got.update(url=url, **kw)
        return "conn"

    monkeypatch.setattr(client, "connect", fake_connect)
    s = session()
    s._proxy = {"base": "http://127.0.0.1:8317", "key": "sk-test-0000"}  # noqa: SLF001
    assert s._open() == "conn"  # noqa: SLF001
    assert got["additional_headers"] == {"Authorization": "Bearer sk-test-0000"} and got["max_size"] is None

    def refuse(url, **kw):
        raise ConnectionRefusedError("proxy down")

    monkeypatch.setattr(client, "connect", refuse)
    with pytest.raises(LiveError, match="could not connect: proxy down"):
        s._open()  # noqa: SLF001


# ------------------------------------------------------------------ instructions and tools
def test_instructions_survive_broken_agent_memory_and_clock(monkeypatch):
    from alice.voice import assistant

    s = session()
    s.agent.messages = []  # no system message

    def broken(force=False):
        raise RuntimeError("memory locked")

    s.agent.refresh_memory = broken

    def no_clock(text):
        raise RuntimeError("no clock")

    monkeypatch.setattr(assistant, "with_clock", no_clock)
    text = s._instructions()  # noqa: SLF001
    assert "# Live voice conversation" in text and "# Now" not in text


def test_tool_specs_variants():
    s = session(live_tools=False)
    assert [t["name"] for t in s._tool_specs()] == ["think"]  # noqa: SLF001
    s = session(live_realtime_tools=["weather"], live_think=False)
    s.agent = NS(tool_specs=lambda: [{"function": {"name": "weather", "description": "w", "parameters": {
        "type": "OBJECT", "properties": {"city": {"type": "STRING"}}}}}, {"function": {"description": "nameless"}},
        {"name": "now", "parameters": {"type": "object"}}])
    specs = s._tool_specs()  # noqa: SLF001
    assert [t["name"] for t in specs] == ["weather", "now"]  # no press_key: neither it nor windows is allowed
    assert specs[0]["parameters"]["properties"]["city"]["type"] == "string" and "parameters" not in specs[1]

    def broken():
        raise RuntimeError("no registry")

    s.agent = NS(tool_specs=broken)
    assert s._tool_specs() == []  # noqa: SLF001


# ------------------------------------------------------------------ warm-up
def test_prefetch_does_nothing_when_unavailable():
    s = session()
    s._proxy = None  # noqa: SLF001
    s.prefetch()
    assert s._pre == {}  # noqa: SLF001


def test_prefetch_once_then_failed_prepare_falls_back_to_a_new_connection():
    logs: list[str] = []
    s = session(logs=logs)
    fresh = WS([{"type": "session.created"}])
    tries = []

    def connect(url, secret):
        tries.append(url)
        if len(tries) == 1:
            raise OSError("proxy restarting")
        return fresh

    s._connect = connect
    s.prefetch()
    s.prefetch()  # already preparing: no second connection
    ws, warm = s._take()  # noqa: SLF001
    assert (ws, warm) == (fresh, False) and len(tries) == 2
    assert any("pre-connect failed: proxy restarting" in line for line in logs)


def test_prefetched_session_too_old_is_closed_and_replaced():
    old, new = WS([{"type": "session.created"}]), WS()
    conns = [old, new]
    s = session()
    s._connect = lambda url, secret: conns.pop(0)
    s.prefetch()
    s._pre["thread"].join(2)  # noqa: SLF001
    s._pre["t"] -= s.WARM_MAX + 1  # noqa: SLF001
    assert s._take() == (new, False) and old.closed  # noqa: SLF001


def test_prefetched_session_expires_on_its_own():
    ws = WS([{"type": "session.created"}])
    s = session(ws=ws)
    s.WARM_MAX = 0.05
    s.prefetch()
    end = time.monotonic() + 3
    while not ws.closed and time.monotonic() < end:
        time.sleep(0.01)
    assert ws.closed and s._pre == {}  # noqa: SLF001
    assert any(m.get("type") == "session.update" for m in ws.sent)


def test_taken_session_is_not_closed_when_its_timer_fires(monkeypatch):
    # The expiry timer is captured and fired by hand after the take (#1408): with a real 0.1 s timer the prefetch
    # thread or the timer could win the race on a slow runner, and the test checked scheduling, not the behaviour.
    expiries = []

    class Timer:
        def __init__(self, interval, fn):
            expiries.append(fn)
            self.daemon = False

        def start(self):
            pass

    class Threading:
        def __getattr__(self, name):
            return getattr(threading, name)

    Threading.Timer = Timer
    monkeypatch.setattr(live_chatgpt, "threading", Threading())
    ws = WS([{"type": "session.created"}])
    s = session(ws=ws)
    s.prefetch()
    s._pre["thread"].join(2)  # noqa: SLF001
    assert s._take() == (ws, True)  # noqa: SLF001
    assert len(expiries) == 1
    expiries[0]()  # the warm session's timer fires after it was taken
    assert not ws.closed


def test_addressed_check_uses_the_last_reply_of_the_previous_session(monkeypatch):
    from alice.voice import addressed

    got = []
    monkeypatch.setattr(addressed, "is_addressed", lambda cfg, text, last, log: got.append(last) or (True, None))
    s = session()
    assert s._addressed("aç onu")  # noqa: SLF001
    s._history = [(time.time(), "müzik", "Hangi şarkı?")]  # noqa: SLF001
    assert s._addressed("aç onu")  # noqa: SLF001
    assert s._addressed("aç onu", "Bu oturumdaki cevap")  # noqa: SLF001
    assert got == ["", "Hangi şarkı?", "Bu oturumdaki cevap"]


def test_keep_warm_survives_an_error_in_its_check():
    logs: list[str] = []
    s = session(logs=logs)
    s.KEEP_WARM_EVERY = 0.01
    stop = threading.Event()

    def should():
        raise RuntimeError("game state unknown")

    t = s.keep_warm(should, stop)
    end = time.monotonic() + 2
    while not logs and time.monotonic() < end:
        time.sleep(0.01)
    stop.set()
    t.join(2)
    assert "realtime warm-up error: game state unknown" in logs


# ------------------------------------------------------------------ converse: start
def test_text_hint_is_said_first_when_audio_is_not_preferred():
    ws = WS([{"type": "session.created"}])
    s = session(ws=ws, live_realtime_text_hint=True)
    run(s, hint=lambda: "hava nasıl")
    items = [m for m in ws.sent if m["type"] == "conversation.item.create"]
    assert items[0]["item"]["content"][0]["text"] == "hava nasıl"

    def broken():
        raise RuntimeError("whisper busy")

    ws2 = WS([{"type": "session.created"}])
    s2 = session(ws=ws2, live_realtime_text_hint=True)
    run(s2, hint=broken)
    assert "conversation.item.create" not in ws2.types()


def test_send_failure_is_a_live_error():
    s = session(ws=WS([{"type": "session.created"}], fail_send=True))
    with pytest.raises(LiveError, match="could not send: socket closed"):
        run(s, "selam")


def test_dropped_connection_is_a_live_error():
    s = session(ws=WS([{"type": "session.created"}, ConnectionResetError("reset by peer")]))
    with pytest.raises(LiveError, match="connection dropped: reset by peer"):
        run(s, "selam")


# ------------------------------------------------------------------ converse: follow-up gate (Discord)
def test_gated_follow_up_turns_off_auto_answers_and_opens_on_an_addressed_sentence():
    ws = WS([{"type": "session.created"}, {"type": "conversation.item.input_audio_transcription.completed",
                                           "transcript": "Alice ses aç", "item_id": "i1"}])
    s = session(ws=ws)
    s._addressed = lambda text, last=None: True  # noqa: SLF001
    run(s, check_addressed=True)
    updates = [m for m in ws.sent if m["type"] == "session.update"]
    assert updates[-1]["session"]["audio"]["input"]["turn_detection"]["create_response"] is False
    assert "response.create" in ws.types() and "Alice ses aç" in s.history_text()


def test_gated_follow_up_said_to_someone_else_declines():
    ws = WS([{"type": "session.created"}, {"type": "conversation.item.input_audio_transcription.completed",
                                           "transcript": "gel buraya", "item_id": "i1"}])
    s = session(ws=ws, live_idle=5)
    s._addressed = lambda text, last=None: False  # noqa: SLF001
    t0 = time.monotonic()
    run(s, check_addressed=True)
    assert time.monotonic() - t0 < 2 and s.declined and "response.create" not in ws.types()
    assert s.history_text() == ""


def test_gated_follow_up_without_a_transcript_gives_up(monkeypatch):
    logs: list[str] = []
    clock = {"skip": 0.0}
    monkeypatch.setattr(live_chatgpt, "time", NS(monotonic=lambda: time.monotonic() + clock["skip"],
                                                 time=time.time, sleep=time.sleep))
    ws = WS([{"type": "session.created"}, lambda: clock.update(skip=9.0)])
    s = session(ws=ws, logs=logs, live_idle=60)
    run(s, check_addressed=True)
    assert s.declined
    assert "realtime: no transcript came for the follow-up sentence, no answer" in logs


# ------------------------------------------------------------------ converse: audio and transcripts
def test_interrupted_answer_chunks_are_dropped_and_bad_audio_is_skipped():
    frames: queue.Queue = queue.Queue()
    out = Out(play_secs=5.0)
    ws = WS([{"type": "session.created"}, {"type": "response.created"},
             {"type": "response.output_audio.delta", "delta": AUDIO},
             lambda: frames.put(b"\x10\x00" * 480),  # the user talks over ALICE, voice print confirmed
             {"type": "session.updated"},  # one more turn of the loop: the frame is read before the next chunk
             {"type": "response.output_audio.delta", "delta": AUDIO},  # same answer: muted
             {"type": "response.done", "response": {"status": "cancelled"}},
             {"type": "response.created"},
             {"type": "response.audio.delta", "delta": "abc"}])  # broken base64: skipped, not a crash
    s = session(ws=ws, out=out)
    s.barge_ok = lambda: True
    run(s, "selam", frames)
    assert bytes(out.data) == b"\x01\x02" * 12
    assert ws.types().count("response.cancel") == 1 and out.cleared >= 1


def test_transcript_deltas_build_the_said_text_and_screen_errors_are_ignored():
    logs: list[str] = []
    ws = WS([{"type": "session.created"},
             {"type": "conversation.item.input_audio_transcription.completed", "transcript": "saat kaç"},
             {"type": "response.output_audio_transcript.delta", "delta": "Saat "},
             {"type": "response.audio_transcript.delta", "delta": None},  # bug: None crashed with TypeError
             {"type": "response.audio_transcript.delta", "delta": "beş."},
             {"type": "response.output_audio_transcript.done"}])
    s = session(ws=ws, logs=logs)

    def broken(text):
        raise RuntimeError("call screen closed")

    s.on_heard = s.on_said = broken
    run(s)
    assert "realtime heard: saat kaç | answer: Saat beş." in logs


def test_barge_in_on_a_gated_session_waits_for_the_transcript_then_cuts():
    frames: queue.Queue = queue.Queue()
    out = Out(play_secs=5.0)
    ws = WS([{"type": "session.created"}, {"type": "response.created"},
             {"type": "response.output_audio.delta", "delta": AUDIO},
             lambda: frames.put(b"\x10\x00" * 480),
             {"type": "input_audio_buffer.speech_started"},  # comes back as an event; not cleared on its own
             {"type": "input_audio_buffer.committed", "item_id": "u"},
             {"type": "conversation.item.input_audio_transcription.completed", "transcript": "Alice hava nasıl",
              "item_id": "u"}])
    s = session(ws=ws, out=out)
    s.single_turn = True
    s.barge_ok = lambda: True
    s._addressed = lambda text, last=None: True  # noqa: SLF001
    run(s, "selam", frames)
    assert out.cleared == 1
    assert ws.types().count("response.cancel") == 1 and ws.types().count("response.create") == 2


def test_barge_in_with_the_addressed_check_reopens_the_gate():
    logs: list[str] = []
    frames: queue.Queue = queue.Queue()
    out = Out(play_secs=5.0)
    ws = WS([{"type": "session.created"}, {"type": "response.output_audio.delta", "delta": AUDIO},
             lambda: frames.put(b"\x10\x00" * 480)])
    s = session(ws=ws, out=out, logs=logs)
    s.barge_ok = lambda: True
    s._addressed = lambda text, last=None: True  # noqa: SLF001
    run(s, "selam", frames, check_addressed=True)
    assert "realtime: the user cut in, ALICE goes quiet" in logs and out.cleared == 1
    assert "response.cancel" not in ws.types()  # nothing was being produced


def test_speech_during_playback_is_echo_with_the_guard_and_cuts_without_it():
    logs: list[str] = []
    ws = WS([{"type": "session.created"}, {"type": "response.output_audio.delta", "delta": AUDIO},
             {"type": "input_audio_buffer.speech_started"}, {"type": "input_audio_buffer.speech_started"}])
    out = Out(play_secs=0.2)
    run(session(ws=ws, out=out, logs=logs), "selam")
    assert logs.count("realtime: speech heard during playback was ignored by the echo guard") == 1
    assert out.cleared == 0

    ws = WS([{"type": "session.created"}, {"type": "response.output_audio.delta", "delta": AUDIO},
             {"type": "input_audio_buffer.speech_started"}])
    out = Out(play_secs=5.0)
    run(session(ws=ws, out=out, live_realtime_echo_guard=False), "selam")
    assert out.cleared == 1


def test_early_end_is_logged_and_a_second_tool_batch_waits_for_the_first():
    logs: list[str] = []
    ran: list[str] = []

    def call(cid, name):
        return {"type": "response.function_call_arguments.done", "call_id": cid, "name": name, "arguments": "{}"}

    ws = WS([{"type": "session.created"}, call("c1", "now"), {"type": "response.done", "response": "garbage"},
             call("c2", "weather"), {"type": "response.done", "response": {"status": "failed"}}])
    s = session(ws=ws, logs=logs)

    def slow_tool(c):
        time.sleep(0.1)
        ran.append(c["function"]["name"])
        return ToolResult("ok")

    s._run_tool = slow_tool  # noqa: SLF001
    run(s, "selam")
    assert ran == ["now", "weather"]
    assert "realtime answer ended early: failed" in logs
    assert ws.types().count("function_call_output") == 0  # items are wrapped in conversation.item.create
    outputs = [m["item"]["call_id"] for m in ws.sent if m["type"] == "conversation.item.create"
               and m["item"].get("type") == "function_call_output"]
    assert outputs == ["c1", "c2"]


# ------------------------------------------------------------------ converse: server errors
@pytest.mark.parametrize("error, match", [
    ({"code": "invalid_api_key", "message": "bad key"}, "session is not valid: invalid_api_key"),
    ({"type": "rate_limit_exceeded", "message": "Rate limit reached"}, "quota/rate limit"),
    ({"code": "invalid_model", "message": "no such model"}, "model is not supported: no such model"),
    ("Quota exhausted for this account", "quota/rate limit"),  # bug: a bare string crashed with AttributeError
])
def test_server_errors_end_the_session(error, match):
    ws = WS([{"type": "session.created"}, {"type": "error", "error": error}])
    with pytest.raises(LiveError, match=match):
        run(session(ws=ws), "selam")


def test_harmless_and_unknown_errors_keep_the_session():
    logs: list[str] = []
    ws = WS([{"type": "session.created"}, {"type": "session.updated"},
             {"type": "error", "error": {"code": "response_cancel_not_active"}},
             {"type": "error", "error": {"code": "unknown_parameter", "message": "x"}},
             {"type": "error"}])
    run(session(ws=ws, logs=logs), "selam")
    errors = [line for line in logs if line.startswith("realtime error:")]
    assert len(errors) == 2 and "unknown_parameter" in errors[0]


# ------------------------------------------------------------------ converse: cleanup
def test_cleanup_survives_every_failing_step_and_warms_the_next_session():
    logs: list[str] = []
    ws = WS([{"type": "response.output_audio.delta", "delta": AUDIO}], fail_close=True)

    class BadOut(Out):
        def __init__(self):
            super().__init__()
            self.underruns = 3

        def drain(self, secs, stopped):
            raise RuntimeError("device gone")

        def close(self):
            raise RuntimeError("device gone")

    s = session(out=BadOut(), logs=logs)
    s._take = lambda: (ws, True)  # noqa: SLF001
    warmed = []

    def prefetch(owner=None):
        warmed.append(owner)
        raise RuntimeError("proxy down")

    def remember(*a):
        raise RuntimeError("disk full")

    s.prefetch = prefetch
    s._remember = remember  # noqa: SLF001
    run(s, "selam")
    assert ws.closed and warmed == [None]
    assert "realtime audio stuttered: 3 times" in logs
    assert s._ws is None and s._out is None  # noqa: SLF001


# ------------------------------------------------------------------ phone-call hooks
def test_inject_and_interrupt():
    s = session()
    assert not s.inject("selam")  # no open session
    ws, out = WS(), Out()
    s._ws, s._out = ws, out  # noqa: SLF001
    assert not s.inject("   ")
    assert s.inject("merhaba") and ws.types() == ["conversation.item.create", "response.create"]
    s.interrupt()
    assert out.cleared == 1 and ws.types()[-1] == "response.cancel"
    ws.fail_send = True
    assert not s.inject("merhaba")
    s.interrupt()  # a send error while cancelling is harmless
    s._ws = s._out = None  # noqa: SLF001
    s.interrupt()


def test_hush_on_empty_text_and_hud_errors(monkeypatch):
    assert not RealtimeSession._is_hush("")
    assert not RealtimeSession._is_hush("   ")
    from alice.hud import views

    seen = []

    def broken(state, detail=""):
        seen.append(state)
        raise RuntimeError("no HUD")

    monkeypatch.setattr(views, "voice_state", broken)
    s = session()
    s._hud("listen", "")  # off for this session  # noqa: SLF001
    s.hud_on = True
    s._hud("listen", "")  # noqa: SLF001
    assert seen == ["listen"]


# ------------------------------------------------------------------ tool runners
def test_tool_result_lost_with_the_session_is_announced_if_think_answered():
    logs: list[str] = []
    s = session(logs=logs)
    s.agent.run_turn = lambda text: "Hava 23 derece."
    said = []
    s.announce = said.append

    def closed(obj):
        raise OSError("closed")

    think = {"id": "t", "function": {"name": "think", "arguments": json.dumps({"request": "hava"})}}
    s._handle_calls([think], closed)  # noqa: SLF001
    assert said == ["Hava 23 derece."] and any("could not send the tool result" in line for line in logs)

    def broken(text):
        raise RuntimeError("speaker busy")

    s.announce = broken
    s._handle_calls([think], closed)  # an announce error is swallowed too  # noqa: SLF001


def test_ordinary_tools_run_on_one_worker_thread(monkeypatch):
    com = []
    monkeypatch.setitem(sys.modules, "comtypes", NS(CoInitialize=lambda: com.append(1)))  # as on Windows
    s = session()
    enabled = []
    s.agent._enable_groups_for = lambda tool_names: enabled.append(tool_names)

    def execute(calls):
        if calls[0]["function"]["name"] == "boom":
            raise RuntimeError("tool crashed")
        return [ToolResult("7 C")]

    s.agent._execute_calls = execute
    res = s._run_tool({"id": "1", "function": {"name": "weather", "arguments": "{}"}})  # noqa: SLF001
    assert res.text == "7 C" and enabled == [("weather",)]
    res = s._run_tool({"id": "2", "function": {"name": "boom", "arguments": "{}"}})  # noqa: SLF001
    assert res.is_error and res.text == "RuntimeError: tool crashed"
    assert com == [1]  # one worker thread, initialised once


def test_stuck_tool_times_out():
    logs: list[str] = []
    s = session(logs=logs)
    release = threading.Event()
    s.agent._enable_groups_for = lambda tool_names: None
    s.agent._execute_calls = lambda calls: release.wait(5) and [ToolResult("late")]
    s.TOOL_TIMEOUT = 0.05
    res = s._run_tool({"id": "1", "function": {"name": "spotify", "arguments": "{}"}})  # noqa: SLF001
    release.set()
    assert res.is_error and "did not finish within 0 s" in res.text
    assert "realtime tool stuck: spotify" in logs


@pytest.mark.parametrize("raw, error", [
    ("{not json", "not valid JSON"),
    ('["f"]', "not valid JSON"),  # bug: a list raised AttributeError and the call was never answered
    ('{"keys": "f", "hold_seconds": "long"}', "not valid JSON"),
    ('{"keys": "  "}', "keys is empty"),
])
def test_press_key_rejects_bad_arguments(raw, error):
    res = session()._press_key(raw)  # noqa: SLF001
    assert res.is_error and error in res.text


@pytest.mark.parametrize("raw, error", [
    ("{not json", "not valid JSON"),
    ('"open youtube"', "not valid JSON"),  # bug: a bare string raised AttributeError
    ('{"request": ""}', "request is empty"),
])
def test_think_rejects_bad_arguments(raw, error):
    res = session()._think(raw)  # noqa: SLF001
    assert res.is_error and error in res.text


def test_think_while_another_runs_and_its_failures():
    s = session()
    s._think_lock = NS(acquire=lambda timeout: False)  # noqa: SLF001
    res = s._think('{"request": "hava"}')  # noqa: SLF001
    assert res.is_error and "still running in the background" in res.text

    s = session()

    def crash(text):
        raise ConnectionError("all models down")

    s.agent.run_turn = crash
    res = s._think('{"request": "hava"}')  # noqa: SLF001
    assert res.is_error and res.text == "think error: ConnectionError: all models down"
    s.agent.run_turn = lambda text: "   "
    res = s._think('{"request": "hava"}')  # noqa: SLF001
    assert res.is_error and "empty answer" in res.text


def test_think_sends_the_request_as_is_when_the_clock_fails(monkeypatch):
    from alice.voice import assistant

    def no_clock(text):
        raise RuntimeError("tz")

    monkeypatch.setattr(assistant, "with_clock", no_clock)
    s = session()
    got = []
    s.agent.run_turn = lambda text: got.append(text) or "tamam"
    assert s._think('{"request": "YouTube aç"}').text == "tamam"  # noqa: SLF001
    assert got == ["YouTube aç"]


def test_late_think_result_survives_an_announce_error():
    logs: list[str] = []
    s = session(logs=logs)
    s.think_wait = 0.05
    release = threading.Event()
    s.agent.run_turn = lambda text: release.wait(5) and "bitti"

    def broken(text):
        raise RuntimeError("speaker busy")

    s.announce = broken
    res = s._think('{"request": "uzun iş"}')  # noqa: SLF001
    assert not res.is_error and "Still working on it" in res.text
    release.set()
    end = time.monotonic() + 3
    while not any("finished in the background" in line for line in logs) and time.monotonic() < end:
        time.sleep(0.01)
    assert any("finished in the background: bitti" in line for line in logs)


def test_think_role_fallbacks(monkeypatch):
    logs: list[str] = []
    s = session(logs=logs)
    s.agent.router = NS()  # no role_overrides: the agent's own chain
    assert s._think_role("x") is None  # noqa: SLF001

    def no_measure(role):
        raise RuntimeError("no measurement")

    s.agent.router = NS(role_overrides={}, auto_chain=no_measure, chain=lambda role: [])
    assert s._think_role("x") is None  # noqa: SLF001
    s.agent.router = NS(role_overrides={}, auto_chain=lambda role: [], chain=lambda role: [])
    assert s._think_role("x") is None  # noqa: SLF001

    from alice.providers import jev_route

    def broken(*a, **k):
        raise RuntimeError("jev offline")

    monkeypatch.setattr(jev_route, "voice_chain", broken)
    s.agent.router = NS(role_overrides={}, auto_chain=lambda role: ["a/1", "b/2"], chain=lambda role: ["a/1"])
    assert s._think_role("hava nasıl") == s.THINK_ROLE  # noqa: SLF001
    assert s.agent.router.role_overrides[s.THINK_ROLE] == ["a/1", "b/2"]
    assert "realtime think routing error: jev offline" in logs


def test_news_that_could_not_be_sent_is_told_next_time():
    s = session(ws=WS([{"type": "session.created"}, {"type": "response.created"},
                       {"type": "response.output_audio.delta", "delta": ""}, {"type": "response.done"}], fail_send=True))
    s.tell("the file is ready")
    with pytest.raises(LiveError, match="could not send"):
        run(s)
    assert s._news.get_nowait() == "the file is ready"  # noqa: SLF001


def test_a_drop_before_the_call_was_run_does_not_count_as_done():
    s = session(ws=WS([{"type": "session.created"},
                       {"type": "response.function_call_arguments.done", "name": "timer", "call_id": "c1", "arguments": "{}"},
                       ConnectionResetError("reset by peer")]))
    with pytest.raises(LiveError, match="connection dropped"):  # the first request is asked again, not left unanswered
        run(s, "set a timer")
    assert "timer(" not in s.history_text()


def test_the_calls_of_a_cancelled_answer_are_not_run():
    ran = []
    ws = WS([{"type": "session.created"}, {"type": "response.created"},
             {"type": "response.function_call_arguments.done", "name": "timer", "call_id": "c1", "arguments": "{}"},
             {"type": "response.done", "response": {"status": "cancelled"}}])
    s = session(ws=ws)
    s._handle_calls = lambda calls, send: ran.append(calls)  # noqa: SLF001
    run(s, "set a timer")
    assert not ran and "timer(" not in s.history_text()
    out = [m["item"] for m in ws.sent if m.get("item", {}).get("type") == "function_call_output"]
    assert [o["call_id"] for o in out] == ["c1"] and "NOT DONE" in out[0]["output"]
