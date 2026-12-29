"""Unit tests for ALICE Live (ChatGPT Realtime): protocol, audio conversion, tool calls and backend selection."""

from __future__ import annotations

import base64
import json
import queue
import threading
import time
from types import SimpleNamespace as NS

import pytest

from alice.tools.base import ToolResult
from alice.voice import assistant as voice_assistant
from alice.voice import live_chatgpt
from alice.voice.live_chatgpt import RealtimeSession, resample_16_to_24


class RecordingOut:
    def __init__(self):
        self.data = bytearray()
        self.playing = False
        self.cleared = 0

    def put(self, pcm):
        self.data.extend(pcm)

    def clear(self):
        self.cleared += 1

    def close(self):
        pass


class FakeWS:
    def __init__(self, events):
        self.events = list(events)
        self.sent = []
        self.closed = False

    def recv(self, timeout=None):
        if not self.events:
            raise TimeoutError()
        ev = self.events.pop(0)
        return json.dumps(ev) if isinstance(ev, dict) else ev

    def send(self, raw):
        self.sent.append(json.loads(raw))

    def close(self):
        self.closed = True


def make_session(**voice):
    v = {"mode": "live", "live_backend": "chatgpt", "live_realtime_model": "gpt-realtime-2.1",
         "live_realtime_voice": "marin", "live_idle": 0.2, "live_silence_ms": 600}
    v.update(voice)
    cfg = NS(data={"voice": v, "providers": {}})
    agent = NS(messages=[{"role": "system", "content": "Sen ALICE'sin."}], ui=NS(), tools={},
               refresh_memory=lambda force=False: None)
    return RealtimeSession(cfg, agent, out_factory=RecordingOut, connect=lambda url, secret: None)


def test_resample_16_to_24_length_and_shape():
    pcm = b"\x00\x00" * 480  # 30 ms @16 kHz
    out = resample_16_to_24(pcm)
    assert len(out) == 480 * 3 // 2 * 2  # 720 samples, 16-bit
    assert out[:2] == b"\x00\x00"


def test_hush_detection():
    assert RealtimeSession._is_hush("Alice sus lütfen")
    assert RealtimeSession._is_hush("tamam yeter")
    assert not RealtimeSession._is_hush("bugün hava nasıl")
    # Nov 16 log: punctuation and "sana demedim" (I didn't say that to you) did not trigger hush
    for t in ("Sus.", "Sus!", "Sus ya, sus ya. Ya sus ya.", "Sana demiyorum.", "Sana demedim, sana demedim.",
              "sesini kes", "Şşt"):
        assert RealtimeSession._is_hush(t), t
    for t in ("dosyayı kapat", "susam al", "Aile başlayan.", "kes şunu ortadan ikiye"):
        assert not RealtimeSession._is_hush(t), t


def test_hush_cancels_response_in_progress():
    """Saying "Sus" (shut up) must also cancel the server's in-progress response; otherwise ALICE kept talking."""
    ws = FakeWS([
        {"type": "session.created"},
        {"type": "response.created"},
        {"type": "response.output_audio.delta", "delta": base64.b64encode(b"\x01\x02" * 12).decode()},
        {"type": "conversation.item.input_audio_transcription.completed", "transcript": "Sana demiyorum."},
    ])
    out = TimedOut(5.0)
    s = make_session()
    s._connect = lambda url, secret: ws
    s._secret = lambda: "test-secret"  # noqa: SLF001
    s._out_factory = lambda: out
    s.converse("selam", queue.Queue(), threading.Event())
    assert s.hushed
    assert {"type": "response.cancel"} in ws.sent


def test_session_config_has_audio_vad_and_tools():
    s = make_session()
    s.agent.tools = {"weather": NS(spec=lambda: {"name": "weather",
                                                 "description": "hava durumu",
                                                 "parameters": {"type": "object", "properties": {"city": {"type": "string"}}}})}
    cfg = s._session_config()
    session = cfg["session"]
    assert session["model"] == "gpt-realtime-2.1"
    assert session["audio"]["output"]["voice"] == "marin"
    assert session["audio"]["input"]["turn_detection"]["silence_duration_ms"] == 600
    assert session["audio"]["input"]["turn_detection"]["interrupt_response"] is False
    names = [t["name"] for t in session["tools"]]
    assert "think" in names and "weather" in names


def test_tool_schema_types_are_lowercase_for_realtime():
    s = make_session(live_realtime_tools="*")
    s.agent.tools = {"read_file": NS(spec=lambda: {
        "name": "read_file", "description": "dosya oku",
        "parameters": {"type": "OBJECT", "properties": {
            "path": {"type": "STRING"}, "count": {"type": "INTEGER"}}, "required": ["path"]}})}
    session = s._session_config()["session"]
    params = [t for t in session["tools"] if t["name"] == "read_file"][0]["parameters"]
    assert params["type"] == "object"
    assert params["properties"]["path"]["type"] == "string"
    assert params["properties"]["count"]["type"] == "integer"


def test_the_tool_list_may_be_true():
    assert make_session(live_realtime_tools=True).allowed_tools == set(live_chatgpt.REALTIME_TOOLS)


def test_secret_uses_proxy_key_and_converse_sends_session_update():
    """Avoid the client_secrets 64 KiB limit: connect with the proxy key, update the session over WS."""
    s = make_session()
    s._proxy = {"base": "http://127.0.0.1:8317", "key": "proxy-key"}  # noqa: SLF001
    assert s._secret() == "proxy-key"  # noqa: SLF001
    assert s._send_update is True  # noqa: SLF001
    ws = FakeWS([{"type": "session.created"}])
    s._connect = lambda url, secret: ws
    s._out_factory = RecordingOut
    frames: queue.Queue = queue.Queue()
    stop = threading.Event()
    t = threading.Thread(target=s.converse, args=("", frames, stop), daemon=True)
    t.start()
    t.join(5)
    updates = [m for m in ws.sent if m.get("type") == "session.update"]
    assert updates and updates[0]["session"]["audio"]["output"]["voice"] == "marin"


def test_think_delegates_to_agent():
    s = make_session()
    s.agent.run_turn = lambda text: "Güçlü model cevabı: 23 derece"
    call = {"id": "c", "type": "function",
            "function": {"name": "think", "arguments": json.dumps({"request": "hava nasıl?"})}}
    res = s._run_tool(call)
    assert not res.is_error and "23 derece" in res.text


def test_silence_frames_do_not_keep_session_open():
    ws = FakeWS([{"type": "session.created"}])
    s = make_session(live_idle=0.3)
    s._connect = lambda url, secret: ws
    s._secret = lambda: "test-secret"  # noqa: SLF001
    s._out_factory = RecordingOut
    frames: queue.Queue = queue.Queue()
    stop = threading.Event()
    running = threading.Event()
    running.set()

    def mic():
        while running.is_set():
            frames.put(b"\x00\x00" * 480)  # silence
            time.sleep(0.03)

    threading.Thread(target=mic, daemon=True).start()
    t0 = time.monotonic()
    s.converse("", frames, stop)
    elapsed = time.monotonic() - t0
    running.clear()
    assert elapsed < 2.0  # closes on silence (the 5 s setting is 0.3 s here)


def test_converse_plays_audio_and_sends_mic_frames():
    events = [
        {"type": "session.created"},
        {"type": "conversation.item.input_audio_transcription.completed", "transcript": "merhaba"},
        {"type": "response.output_audio.delta", "delta": base64.b64encode(b"\x01\x02" * 12).decode()},
        {"type": "response.done", "response": {"status": "completed"}},
    ]
    ws = FakeWS(events)
    out = RecordingOut()
    s = make_session()
    s._connect = lambda url, secret: ws
    s._secret = lambda: "test-secret"  # noqa: SLF001 - no network call
    s._out_factory = lambda: out
    frames: queue.Queue = queue.Queue()
    frames.put(b"\x10\x00" * 480)  # 30 ms mic frame
    stop = threading.Event()
    t = threading.Thread(target=s.converse, args=("", frames, stop), daemon=True)
    t.start()
    t.join(10)
    assert not t.is_alive()
    assert out.data == b"\x01\x02" * 12  # ALICE's audio was played
    appends = [m for m in ws.sent if m.get("type") == "input_audio_buffer.append"]
    assert appends and len(base64.b64decode(appends[0]["audio"])) == 720 * 2
    assert ws.closed


def test_echo_guard_drops_mic_frames_while_assistant_audio_is_playing():
    """Speaker echo must not open a new turn or cancel the Realtime response."""
    class SpeakingOut(RecordingOut):
        def put(self, pcm):
            super().put(pcm)
            self.playing = True

    ws = FakeWS([
        {"type": "session.created"},
        {"type": "response.output_audio.delta", "delta": base64.b64encode(b"\\x01\\x02" * 12).decode()},
    ])
    out = SpeakingOut()
    s = make_session(live_idle=0.5)
    s._connect = lambda url, secret: ws
    s._secret = lambda: "test-secret"  # noqa: SLF001
    s._out_factory = lambda: out
    frames: queue.Queue = queue.Queue()
    stop = threading.Event()
    t = threading.Thread(target=s.converse, args=("", frames, stop), daemon=True)
    t.start()
    end = time.monotonic() + 2
    while not out.playing and time.monotonic() < end:
        time.sleep(0.01)
    frames.put(b"\\x10\\x00" * 480)  # 30 ms frame echoed from the speaker back into the mic
    time.sleep(0.1)
    stop.set()
    t.join(3)
    assert not [m for m in ws.sent if m.get("type") == "input_audio_buffer.append"]


class TimedOut(RecordingOut):
    """Plays incoming audio in real time: playing is True for `secs` after put(); close() cuts the rest."""

    def __init__(self, secs):
        super().__init__()
        self.secs = secs
        self.until = 0.0
        self.closed_while_playing = None

    @property
    def playing(self):
        return time.monotonic() < self.until

    @playing.setter
    def playing(self, value):
        pass

    def put(self, pcm):
        super().put(pcm)
        self.until = time.monotonic() + self.secs

    def close(self):
        self.closed_while_playing = self.playing


def test_single_turn_waits_until_answer_is_played():
    """Single answer (Discord/games): on response.done, don't close before the audio ends and cut the sentence."""
    ws = FakeWS([
        {"type": "session.created"},
        {"type": "response.output_audio.delta", "delta": base64.b64encode(b"\x01\x02" * 12).decode()},
        {"type": "response.done", "response": {"status": "completed"}},
    ])
    out = TimedOut(0.6)
    s = make_session()
    s.single_turn = True
    s._connect = lambda url, secret: ws
    s._secret = lambda: "test-secret"  # noqa: SLF001
    s._out_factory = lambda: out
    t0 = time.monotonic()
    s.converse("selam", queue.Queue(), threading.Event())
    assert time.monotonic() - t0 >= 0.5
    assert out.closed_while_playing is False


class FakeClock:
    """A monotonic clock that only moves when the test says so (#1009: the real one made the idle test flaky)."""

    def __init__(self):
        self.now = 1000.0

    def __call__(self):
        return self.now


class ClockedWS(FakeWS):
    """Like FakeWS, but an empty recv(timeout) waits that long on the fake clock. `stalls` maps a recv number to a
    longer wait: a loaded runner that doesn't get the CPU back for a while."""

    def __init__(self, events, clock, stalls=None):
        super().__init__(events)
        self.clock, self.stalls, self.waits = clock, dict(stalls or {}), 0

    def recv(self, timeout=None):
        if self.events:
            return super().recv(timeout)
        self.waits += 1
        self.clock.now += self.stalls.get(self.waits, timeout or 0)
        raise TimeoutError()


class ClockedOut(RecordingOut):
    """Plays incoming audio for `secs` on the fake clock after put(); remembers when playback ended."""

    def __init__(self, clock, secs):
        super().__init__()
        self.clock, self.secs, self.until = clock, secs, 0.0
        self.closed_at = None
        self.closed_while_playing = None

    @property
    def playing(self):
        return self.clock() < self.until

    @playing.setter
    def playing(self, value):
        pass

    def put(self, pcm):
        super().put(pcm)
        self.until = self.clock() + self.secs

    def close(self):
        self.closed_at = self.clock()
        self.closed_while_playing = self.playing


def _clocked_session(monkeypatch, secs, idle, stalls=None):
    clock = FakeClock()
    monkeypatch.setattr(live_chatgpt, "time", NS(monotonic=clock, sleep=time.sleep))
    ws = ClockedWS([
        {"type": "session.created"},
        {"type": "response.output_audio.delta", "delta": base64.b64encode(b"\x01\x02" * 12).decode()},
        {"type": "response.done", "response": {"status": "completed"}},
    ], clock, stalls)
    out = ClockedOut(clock, secs)
    s = make_session(live_idle=idle)
    s._connect = lambda url, secret: ws
    s._secret = lambda: "test-secret"  # noqa: SLF001
    s._out_factory = lambda: out
    return s, out, ws


def test_idle_window_starts_after_assistant_stops_talking(monkeypatch):
    """Audio arrives faster than real time: count silence from when ALICE stops, not the last packet."""
    s, out, _ = _clocked_session(monkeypatch, secs=0.8, idle=0.3)
    s.converse("selam", queue.Queue(), threading.Event())
    assert out.closed_while_playing is False
    # The full silence window after playback, give or take one 0.05 s poll.
    assert out.until + 0.3 < out.closed_at <= out.until + 0.3 + 0.1


def test_idle_window_is_not_shortened_by_a_slow_poll(monkeypatch):
    """A poll that comes back late (a busy runner) must not count the end of ALICE's speech as silence (#1009)."""
    # Playback ends at +0.8 s; poll number 15 (at +0.7 s) takes 0.35 s, so the next look is at +1.05 s, past the
    # end of playback and more than live_idle after the last poll that saw ALICE talking.
    s, out, _ = _clocked_session(monkeypatch, secs=0.8, idle=0.3, stalls={15: 0.35})
    s.converse("selam", queue.Queue(), threading.Event())
    assert out.closed_while_playing is False
    assert out.closed_at > out.until + 0.3  # the window starts when playback ends, not at the last poll before it


def test_hush_still_cuts_immediately():
    ws = FakeWS([
        {"type": "session.created"},
        {"type": "response.output_audio.delta", "delta": base64.b64encode(b"\x01\x02" * 12).decode()},
        {"type": "conversation.item.input_audio_transcription.completed", "transcript": "Alice sus"},
    ])
    out = TimedOut(5.0)
    s = make_session()
    s._connect = lambda url, secret: ws
    s._secret = lambda: "test-secret"  # noqa: SLF001
    s._out_factory = lambda: out
    t0 = time.monotonic()
    s.converse("selam", queue.Queue(), threading.Event())
    assert time.monotonic() - t0 < 2.0 and s.hushed


def test_next_session_gets_previous_turns_and_log_has_reply():
    """Discord: each sentence is a new session, so earlier turns go into the instructions; log records reply and tool."""
    logs = []
    ws = FakeWS([
        {"type": "session.created"},
        {"type": "response.output_audio_transcript.done", "transcript": "Bir bakayım."},
        {"type": "response.function_call_arguments.done", "call_id": "c1", "name": "think",
         "arguments": "{\"request\": \"YouTube'da video aç\"}"},
        {"type": "response.done", "response": {"status": "completed"}},
        {"type": "response.output_audio_transcript.done", "transcript": "Açtım."},
    ])
    s = make_session()
    s.log = logs.append
    s._connect = lambda url, secret: ws
    s._secret = lambda: "test-secret"  # noqa: SLF001
    s._run_tool = lambda call: ToolResult("tamam")  # noqa: SLF001
    s.converse("Alice, bana video açar mısın?", queue.Queue(), threading.Event())
    line = [m for m in logs if m.startswith("realtime heard:")][0]
    assert "video açar mısın" in line and "Bir bakayım. Açtım." in line and "think(" in line
    instr = s._session_config()["session"]["instructions"]
    assert "Recent conversation" in instr and "video açar mısın" in instr and "Açtım." in instr
    assert "accent" in instr  # pronunciation instruction was not truncated


def test_voice_choice_and_unsupported_voice_falls_back():
    assert make_session(live_realtime_voice="Cedar")._session_config()["session"]["audio"]["output"]["voice"] == "cedar"
    # "quip" is not on the server: don't let it reject the whole session.update
    assert make_session(live_realtime_voice="quip")._session_config()["session"]["audio"]["output"]["voice"] == "marin"


def test_session_stays_open_while_tool_runs():
    """Even if think takes 1 s, don't close on 0.2 s silence; the result must reach the model."""
    ws = FakeWS([
        {"type": "session.created"},
        {"type": "response.function_call_arguments.done", "call_id": "c1", "name": "think",
         "arguments": "{\"request\": \"video aç\"}"},
        {"type": "response.done", "response": {"status": "completed"}},
    ])
    s = make_session(live_idle=0.2)
    s._connect = lambda url, secret: ws
    s._secret = lambda: "test-secret"  # noqa: SLF001

    def slow(call):
        time.sleep(1.0)
        return ToolResult("açıldı")

    s._run_tool = slow  # noqa: SLF001
    s.converse("selam", queue.Queue(), threading.Event())
    assert any((m.get("item") or {}).get("type") == "function_call_output" for m in ws.sent)


def test_late_think_result_is_announced_when_session_closed():
    s = make_session()
    said = []
    s.announce = said.append
    s._run_tool = lambda call: ToolResult("YouTube'da bir video açtım.")  # noqa: SLF001

    def closed(obj):
        raise RuntimeError("bağlantı kapalı")

    s._handle_calls([{"id": "c", "type": "function", "function": {"name": "think", "arguments": "{}"}}], closed)
    assert said == ["YouTube'da bir video açtım."]


def test_think_uses_fast_think_models_and_restores_role():
    s = make_session(live_think_models=["gemini:fast", "chatgpt:big"])
    seen = []
    router = NS(role_overrides={}, auto_chain=lambda r: [], chain=lambda r: [])
    s.agent.router = router
    s.agent.role = "voice"
    s.agent.run_turn = lambda text: seen.append(s.agent.role) or "tamam"
    res = s._think(json.dumps({"request": "hava nasıl"}))  # noqa: SLF001
    assert not res.is_error and seen == ["live-think"] and s.agent.role == "voice"
    assert router.role_overrides["live-think"] == ["gemini:fast", "chatgpt:big"]


def test_think_routes_heavy_request_to_voice_strong(monkeypatch):
    from alice.providers import jev_route

    s = make_session(live_think_models=["gemini:fast"])
    s.cfg.data["routing"] = {"enabled": True, "voice_strong": ["cliproxy:claude-sonnet-5-5"]}
    monkeypatch.setattr(jev_route, "route", lambda *a, **k: jev_route.Route("strong", "derin düşünme"))
    router = NS(role_overrides={}, auto_chain=lambda r: [], chain=lambda r: [])
    s.agent.router, s.agent.role = router, "voice"
    s.agent.run_turn = lambda text: "plan hazır"
    assert not s._think(json.dumps({"request": "haftalık spor programı çıkar"})).is_error  # noqa: SLF001
    assert router.role_overrides["live-think"] == ["cliproxy:claude-sonnet-5-5", "gemini:fast"]


def test_audio_out_counts_held_chunk_as_playing():
    from alice.voice.live import AudioOut

    o = AudioOut.__new__(AudioOut)
    o.q = queue.Queue()
    o.busy_until = 0.0
    assert not o.playing
    o._holding = True  # noqa: SLF001 - chunk taken from the queue, waiting on the pre-buffer
    assert o.playing


def test_converse_runs_tool_and_sends_result():
    events = [
        {"type": "session.created"},
        {"type": "response.function_call_arguments.done", "call_id": "c1", "name": "weather",
         "arguments": "{\"city\": \"Ankara\"}"},
        {"type": "response.done", "response": {"status": "completed"}},
    ]
    ws = FakeWS(events)
    s = make_session()
    s._connect = lambda url, secret: ws
    s._secret = lambda: "test-secret"  # noqa: SLF001
    s._out_factory = RecordingOut
    s._run_tool = lambda call: ToolResult("23 derece")  # noqa: SLF001
    frames: queue.Queue = queue.Queue()
    stop = threading.Event()
    t = threading.Thread(target=s.converse, args=("selam", frames, stop), daemon=True)
    t.start()
    end = time.time() + 5
    sent = []
    while time.time() < end:
        sent = [m for m in ws.sent if m.get("type") == "conversation.item.create"]
        if any((m.get("item") or {}).get("type") == "function_call_output" for m in sent):
            break
        time.sleep(0.05)
    t.join(10)
    outputs = [(m.get("item") or {}) for m in ws.sent if m.get("type") == "conversation.item.create"]
    results = [o for o in outputs if o.get("type") == "function_call_output"]
    assert results and results[0]["call_id"] == "c1" and "23 derece" in results[0]["output"]
    assert any(m.get("type") == "response.create" for m in ws.sent)


def test_make_live_prefers_realtime_and_falls_back(monkeypatch):
    monkeypatch.setenv("GEMINI_API_KEY", "k")
    cfg = NS(data={"voice": {"mode": "live", "live_backend": "auto"}, "providers": {}})
    agent = NS(messages=[{"role": "system", "content": "x"}], ui=NS(), tools={})

    monkeypatch.setattr(live_chatgpt.RealtimeSession, "available", property(lambda self: True))
    auto = voice_assistant.make_live(cfg, agent)
    assert isinstance(auto, voice_assistant.AutoLive) and isinstance(auto.primary, live_chatgpt.RealtimeSession)
    cfg_rt = NS(data={"voice": {"mode": "live", "live_backend": "chatgpt"}, "providers": {}})
    assert isinstance(voice_assistant.make_live(cfg_rt, agent), live_chatgpt.RealtimeSession)  # no fallback asked

    monkeypatch.setattr(live_chatgpt.RealtimeSession, "available", property(lambda self: False))
    from alice.voice.live import LiveSession

    got = voice_assistant.make_live(cfg, agent)
    assert isinstance(got, LiveSession)

    cfg_only = NS(data={"voice": {"mode": "live", "live_backend": "chatgpt"}, "providers": {}})
    assert voice_assistant.make_live(cfg_only, agent) is None


def test_only_quick_tools_go_to_realtime_and_transcription_is_on():
    s = make_session()
    spec = lambda n: NS(spec=lambda: {"name": n, "description": "d", "parameters": {  # noqa: E731
        "type": "object", "properties": {"x": {"type": "string"}}}})
    s.agent.tools = {"youtube": spec("youtube"), "github": spec("github"), "blender": spec("blender")}
    session = s._session_config()["session"]
    assert [t["name"] for t in session["tools"]] == ["think", "press_key", "youtube"]
    assert session["audio"]["input"]["transcription"] == {"model": "gpt-4o-mini-transcribe", "language": "tr"}  # "auto": the speech language (tests: Turkish)
    assert make_session(live_realtime_tools="*")._tool_specs is not None
    s2 = make_session(live_realtime_tools="*")
    s2.agent.tools = s.agent.tools
    assert len(s2._session_config()["session"]["tools"]) == 5


def test_prefetched_session_is_reused_without_second_update():
    """Pre-warmed session: connection and settings ready ahead; no second session.update during the talk."""
    ws = FakeWS([{"type": "session.created"},
                 {"type": "response.output_audio.delta", "delta": base64.b64encode(b"\x01\x02" * 12).decode()},
                 {"type": "response.done", "response": {"status": "completed"}}])
    opened = []
    s = make_session()
    s._connect = lambda url, secret: opened.append(1) or ws
    s._proxy = {"base": "http://127.0.0.1:8317", "key": "k"}  # noqa: SLF001
    s.prefetch(owner="o")
    s._pre["thread"].join(5)  # noqa: SLF001
    s.discard(owner="baskası")  # another owner's wake-up does not close the pre-warmed session
    s.converse("selam", queue.Queue(), threading.Event())
    assert opened == [1]
    assert [m["type"] for m in ws.sent].count("session.update") == 1


def test_discard_closes_own_prefetch():
    ws = FakeWS([{"type": "session.created"}])
    s = make_session()
    s._connect = lambda url, secret: ws
    s._proxy = {"base": "http://127.0.0.1:8317", "key": "k"}  # noqa: SLF001
    s.prefetch(owner="o")
    s._pre["thread"].join(5)  # noqa: SLF001
    s.discard(owner="o")
    time.sleep(0.2)
    assert ws.closed and not s._pre  # noqa: SLF001


def test_verified_user_can_interrupt_alice():
    """Verified user audio while ALICE speaks: playback is cut, response cancelled, user's voice goes through."""
    class SpeakingOut(RecordingOut):
        def put(self, pcm):
            super().put(pcm)
            self.playing = True

        def clear(self):
            super().clear()
            self.playing = False

    ws = FakeWS([
        {"type": "session.created"},
        {"type": "response.created"},
        {"type": "response.output_audio.delta", "delta": base64.b64encode(b"\x01\x02" * 12).decode()},
    ])
    out = SpeakingOut()
    s = make_session(live_idle=0.5)
    s.barge_ok = lambda: True
    s._connect = lambda url, secret: ws
    s._secret = lambda: "test-secret"  # noqa: SLF001
    s._out_factory = lambda: out
    frames: queue.Queue = queue.Queue()
    stop = threading.Event()
    t = threading.Thread(target=s.converse, args=("", frames, stop), daemon=True)
    t.start()
    end = time.monotonic() + 2
    while not out.playing and time.monotonic() < end:
        time.sleep(0.01)
    for _ in range(5):  # user's verified voice; just after playback is cut it briefly looks "playing"
        out.playing = True
        frames.put(b"\x10\x00" * 480)
        time.sleep(0.03)
    time.sleep(0.2)
    stop.set()
    t.join(3)
    types = [m.get("type") for m in ws.sent]
    assert types.count("response.cancel") == 1 and out.cleared == 1  # one cancel per response
    assert "input_audio_buffer.append" in types


# Helpers around the realtime loop (#477): plain data in, data out, so no network or audio is needed.


def _fake_tool(name):
    def spec():
        return {"function": {"name": name, "description": "A fake tool",
                             "parameters": {"type": "object", "properties": {"x": {"type": "string"}}}}}
    return NS(spec=spec)


def test_history_text_drops_old_turns_respects_limit_and_omits_empty_reply():
    s = make_session(live_history_minutes=5)
    now = time.time()
    s._history = [(now - 600, "too old", "old"), (now - 100, "first", "answer"), (now - 50, "second", "")]
    text = s.history_text()
    assert "too old" not in text
    assert "first" in text and "answer" in text
    second = [line for line in text.splitlines() if "second" in line]
    assert len(second) == 1 and "/ Sen:" not in second[0]
    limited = s.history_text(limit=1)
    assert "second" in limited and "first" not in limited


def test_remember_appends_reply_to_last_turn_and_caps_history():
    s = make_session()
    s._remember("  hello  ", "  hi  ", [])
    assert len(s._history) == 1 and s._history[0][1] == "hello" and s._history[0][2] == "hi"
    s._remember("", "again", [])
    assert len(s._history) == 1 and s._history[0][2] == "hi again"
    for i in range(25):
        s._remember(f"turn {i}", "", [])
    assert len(s._history) == 20 and s._history[-1][1] == "turn 24"


def test_tool_specs_skip_mcp_and_loader_and_respect_allowlist():
    s = make_session(live_realtime_tools="*")
    s.agent.tools = {"weather": _fake_tool("get_weather"), "mcp__x": _fake_tool("mcp_tool"),
                     "load_tools": _fake_tool("load_tools")}
    names = [item["name"] for item in s._tool_specs()]
    assert "think" in names and "get_weather" in names
    assert "mcp_tool" not in names and "load_tools" not in names
    s.allowed_tools = {"weather"}
    names = [item["name"] for item in s._tool_specs()]
    assert "get_weather" in names
    s.allowed_tools = {"something_else"}
    assert "get_weather" not in [item["name"] for item in s._tool_specs()]
    s.think = False
    assert "think" not in [item["name"] for item in s._tool_specs()]


def test_instructions_trim_long_base_but_keep_history_and_live_prompt():
    s = make_session()
    s.agent.messages[0]["content"] = "BASE " * 5000
    s._history = [(time.time(), "MARKER_HISTORY", "reply")]
    text = s._instructions()
    assert len(text) < 12500
    assert live_chatgpt.realtime_prompt(s.language) in text
    assert "MARKER_HISTORY" in text
    assert "BASE " * 5000 not in text


def test_think_role_without_router_is_none_and_chain_is_deduplicated():
    s = make_session()
    assert s._think_role() is None
    router = NS(role_overrides={}, auto_chain=lambda kind: ["m1", "m2", "m1"],
                chain=lambda kind: ["m2", "m3"])
    s.agent.router = router
    s.think_models = []
    assert s._think_role() == RealtimeSession.THINK_ROLE
    assert router.role_overrides[RealtimeSession.THINK_ROLE] == ["m1", "m2", "m3"]


def test_decode_accepts_str_and_bytes_but_ignores_garbage():
    assert RealtimeSession._decode('{"type": "x"}') == {"type": "x"}
    assert RealtimeSession._decode(b'{"n": 1}') == {"n": 1}
    for bad in ("not json", "[1, 2]", None, b"\xff\xfe"):
        assert RealtimeSession._decode(bad) == {}


# Discord/game sessions (30 Nov): friends' sentences reached the open session and were answered.


def _transcript(text, item):
    return {"type": "conversation.item.input_audio_transcription.completed", "transcript": text, "item_id": item}


def _discord_session(ws, addressed, out=None, **voice):
    s = make_session(**voice)
    s.single_turn = True
    s._connect = lambda url, secret: ws
    s._secret = lambda: "test-secret"  # noqa: SLF001
    s._out_factory = lambda: out or RecordingOut()
    s._addressed = lambda text, last=None: addressed(text)  # noqa: SLF001
    return s


def test_discord_follow_up_said_to_friends_is_not_answered_and_ends_session():
    ws = FakeWS([
        {"type": "session.created"},
        {"type": "input_audio_buffer.committed", "item_id": "i1"},
        {"type": "response.created"},
        _transcript("Alice naber", "i1"),
        {"type": "response.done", "response": {"status": "in_progress"}},
        {"type": "input_audio_buffer.committed", "item_id": "i2"},
        _transcript("DoorDash", "i2"),
    ])
    checked = []
    s = _discord_session(ws, lambda text: checked.append(text) or False, live_idle=5)
    t0 = time.monotonic()
    s.converse("", queue.Queue(), threading.Event(), first_audio=b"\x01\x00" * 480)
    assert time.monotonic() - t0 < 2  # closed on the friend's sentence, not after the idle window
    assert checked == ["DoorDash"]  # the first (answered) turn is not checked again
    updates = [m for m in ws.sent if m.get("type") == "session.update"]
    assert updates[-1]["session"]["audio"]["input"]["turn_detection"]["create_response"] is False
    assert [m for m in ws.sent if m.get("type") == "response.create"] == []
    assert "DoorDash" not in s.history_text() and "Alice naber" in s.history_text()


def test_discord_follow_up_said_to_alice_is_answered():
    ws = FakeWS([
        {"type": "session.created"},
        {"type": "response.created"},
        {"type": "response.done", "response": {"status": "in_progress"}},
        {"type": "input_audio_buffer.committed", "item_id": "i2"},
        _transcript("War Thunder'ı aç", "i2"),
    ])
    s = _discord_session(ws, lambda text: True, live_idle=0.2)
    s.converse("selam", queue.Queue(), threading.Event())
    assert sum(m.get("type") == "response.create" for m in ws.sent) == 2  # "selam" + the follow-up
    assert "War Thunder'ı aç" in s.history_text()


def test_discord_barge_in_waits_for_transcript_before_cutting_alice():
    class SpeakingOut(RecordingOut):
        def put(self, pcm):
            super().put(pcm)
            self.playing = True

        def clear(self):
            super().clear()
            self.playing = False

    events = [
        {"type": "session.created"},
        {"type": "response.created"},
        {"type": "response.output_audio.delta", "delta": base64.b64encode(b"\x01\x02" * 12).decode()},
    ]
    ws = FakeWS(events)
    out = SpeakingOut()
    s = _discord_session(ws, lambda text: "Alice" in text, out=out, live_idle=0.5)
    s.barge_ok = lambda: True
    frames: queue.Queue = queue.Queue()
    stop = threading.Event()
    t = threading.Thread(target=s.converse, args=("selam", frames, stop), daemon=True)
    t.start()
    end = time.monotonic() + 2
    while not out.playing and time.monotonic() < end:
        time.sleep(0.01)
    frames.put(b"\x10\x00" * 480)  # a friend on Discord passes the voice print
    time.sleep(0.15)
    ws.events += [{"type": "input_audio_buffer.committed", "item_id": "f"}, _transcript("Stay blessed", "f")]
    time.sleep(0.2)
    assert out.cleared == 0 and {"type": "response.cancel"} not in ws.sent  # ALICE kept talking
    out.playing = True
    frames.put(b"\x10\x00" * 480)
    time.sleep(0.15)
    ws.events += [{"type": "input_audio_buffer.committed", "item_id": "u"}, _transcript("Alice dur bir", "u")]
    time.sleep(0.2)
    stop.set()
    t.join(3)
    assert out.cleared == 1 and {"type": "response.cancel"} in ws.sent


def test_slow_think_moves_to_background_and_result_is_announced_later():
    s = make_session(live_think_wait=5)
    s.think_wait = 0.1
    release = threading.Event()

    def run_turn(text):
        release.wait(3)
        return "Maça girdim."

    s.agent.run_turn = run_turn
    said = []
    s.announce = said.append
    res = s._think(json.dumps({"request": "War Thunder'da maça gir"}))  # noqa: SLF001
    assert not res.is_error and "background" in res.text
    busy = s._think(json.dumps({"request": "başka bir şey"}))  # noqa: SLF001 - the lock is still held
    assert busy.is_error and "still running" in busy.text
    release.set()
    end = time.monotonic() + 2
    while not said and time.monotonic() < end:
        time.sleep(0.01)
    assert said == ["Maça girdim."]
    assert s._think_lock.acquire(timeout=1)  # noqa: SLF001 - released once the job finished


def test_keep_warm_keeps_one_session_ready_only_when_allowed(monkeypatch):
    """30 Nov: on Discord every "Alice" waited ~1.1 s for a new connection; keep one ready instead."""
    s = make_session()
    s._connect = None  # noqa: SLF001 - the keeper is off for injected (test) connections
    monkeypatch.setattr(RealtimeSession, "KEEP_WARM_EVERY", 0.01)
    calls = []

    def fake_prefetch(owner=None):
        calls.append(owner)
        s._pre = {"t": time.monotonic()}  # noqa: SLF001

    s.prefetch = fake_prefetch
    allowed = threading.Event()
    stop = threading.Event()
    t = s.keep_warm(allowed.is_set, stop)
    time.sleep(0.1)
    assert calls == []  # not allowed (busy, live not ready)
    allowed.set()
    end = time.monotonic() + 2
    while not calls and time.monotonic() < end:
        time.sleep(0.01)
    time.sleep(0.1)
    assert calls == [None]  # one waiting session, not one per tick
    s._pre = {}  # noqa: SLF001 - it expired or was used: the keeper prepares the next one
    end = time.monotonic() + 2
    while len(calls) < 2 and time.monotonic() < end:
        time.sleep(0.01)
    stop.set()
    t.join(1)
    assert len(calls) == 2 and not t.is_alive()
    assert make_session(live_realtime_keep_warm=False).keep_warm(lambda: True, stop) is None


def test_playback_stutter_is_logged():
    """Choppy speech must leave a trace: the playback thread's underrun count goes to voice.log at session end."""
    logs = []
    out = RecordingOut()
    out.underruns = 3
    ws = FakeWS([{"type": "session.created"},
                 {"type": "response.output_audio.delta", "delta": base64.b64encode(b"\x01\x02" * 12).decode()}])
    s = make_session()
    s.log = logs.append
    s._connect = lambda url, secret: ws
    s._secret = lambda: "test-secret"  # noqa: SLF001
    s._out_factory = lambda: out
    s.converse("selam", queue.Queue(), threading.Event())
    assert "realtime audio stuttered: 3 times" in logs


def test_think_wait_default_is_short():
    """A 45 s wait felt like a hang (Dec 1, 50 s War Thunder think): the live talk moves on after 12 s."""
    assert make_session().think_wait == 12.0


def test_wake_sentence_is_sent_first_with_silence_for_server_vad():
    """The "Alice ..." audio goes before mic frames queued while connecting, followed by silence_duration_ms of
    silence: server VAD counts audio time, so it ends the turn at once instead of waiting ~0.6 s in real time."""
    ws = FakeWS([{"type": "session.created"}])
    frames = queue.Queue()
    frames.put(b"\x07\x00" * 480)  # said while the connection opened
    s = make_session(live_silence_ms=600)
    s._connect = lambda url, secret: ws
    s._secret = lambda: "test-secret"  # noqa: SLF001
    s.converse("", frames, threading.Event(), first_audio=b"\x01\x00" * 1600)
    chunks = [base64.b64decode(m["audio"]) for m in ws.sent if m.get("type") == "input_audio_buffer.append"]
    first = chunks[0]
    tail = 24000 * 600 // 1000 * 2
    assert len(first) == 2400 * 2 + tail and first[-tail:] == b"\0" * tail and any(first[:-tail])
    assert any(chunks[1])  # the queued mic frame comes after the sentence


def test_press_key_is_a_live_tool_and_focuses_the_window(monkeypatch):
    """"Open the game and press F" must not go through think (Dec 1: ~50 s of planning for one key)."""
    from alice.tools import computer, desktop

    s = make_session()
    assert "press_key" in [t["name"] for t in s._tool_specs()]  # noqa: SLF001
    done = []
    monkeypatch.setattr(desktop, "focus_window", lambda title: done.append(("focus", title)) or "War Thunder")
    monkeypatch.setattr(computer, "press_keys_game", lambda keys, hold: done.append(("press", keys)))
    monkeypatch.setattr(time, "sleep", lambda s: None)
    res = s._run_tool({"function": {"name": "press_key",  # noqa: SLF001
                                    "arguments": json.dumps({"keys": "f", "window": "war thunder"})}})
    assert not res.is_error and done == [("focus", "war thunder"), ("press", "f")]
    assert s._run_tool({"function": {"name": "press_key", "arguments": "{}"}}).is_error  # noqa: SLF001


def test_press_key_failure_goes_back_to_the_model(monkeypatch):
    from alice.tools import desktop
    from alice.tools.base import ToolError

    def refuse(title):
        raise ToolError("could not bring it to the front")

    monkeypatch.setattr(desktop, "focus_window", refuse)
    res = make_session()._press_key(json.dumps({"keys": "enter", "window": "Oyun"}))  # noqa: SLF001
    assert res.is_error and "could not bring" in res.text


def test_think_routes_on_the_users_words_not_the_retelling():
    s = make_session()
    routed = []
    s._think_role = lambda text="": routed.append(text) or None  # noqa: SLF001
    s.agent.run_turn = lambda text: "tamam"
    s._user_words = lambda: "War Thunder'ı aç F'ye bas"  # noqa: SLF001
    s._think(json.dumps({"request": "Check whether there is a safe and possible way using the tools to..."}))  # noqa: SLF001
    assert routed == ["War Thunder'ı aç F'ye bas"]


def test_scan_code_sender_falls_back_to_pyautogui_off_windows(monkeypatch):
    from alice.tools import computer

    calls = []
    monkeypatch.setattr(computer, "SCANCODES", False)
    monkeypatch.setattr(computer, "press_keys", lambda k: calls.append(("tap", k)))
    monkeypatch.setattr(computer, "hold_keys", lambda k, s: calls.append(("hold", k, s)))
    computer.press_keys_game("enter")
    computer.press_keys_game("w", 2.0)
    assert calls == [("tap", "enter"), ("hold", "w", 2.0)]


def test_heard_line_is_english_and_still_read_by_the_log_readers(tmp_path):
    # #480: the line is English now; mood and the morning habits must still find what was heard in it.
    from alice import anticipate, mood

    logs: list[str] = []
    s = make_session()
    s.log = logs.append
    s._remember("Alice, hava nasıl?", "Güneşli.", ["weather"])  # noqa: SLF001
    assert logs == ["realtime heard: Alice, hava nasıl? | answer: Güneşli. tools: weather"]
    line = "2026-12-12 08:15:02 " + logs[0]
    path = tmp_path / "voice.log"
    path.write_text(line + "\n", encoding="utf-8")
    assert [h.strip() for h in mood.heard_lines(path, 0)] == ["Alice, hava nasıl?"]
    m = anticipate._LINE.match(line)  # noqa: SLF001
    assert m is not None and m.group(4) == "Alice, hava nasıl?"


def test_addressed_check_is_logged_in_english(monkeypatch):
    from alice.voice import addressed

    logs: list[str] = []
    s = make_session()
    s.log = logs.append
    monkeypatch.setattr(addressed, "is_addressed", lambda cfg, text, last, log=None: (False, 0.12))
    assert s._addressed("gel buraya", "x") is False  # noqa: SLF001
    assert logs == ["addressed check: to friends/self, no answer (p=0.12)"]


# ------------------------------------------------- #1266: auto with the proxy installed but not running


class FakeLive:
    def __init__(self, fails=(), available=True):
        self.fails, self.available, self.calls, self.pre = list(fails), available, [], []
        self.single_turn = False

    def converse(self, first_text, frames, stop, **kw):
        self.calls.append(kw)
        if self.fails:
            raise self.fails.pop(0)

    def prefetch(self, owner=None):
        self.pre.append(("prefetch", owner))

    def discard(self, owner=None):
        self.pre.append(("discard", owner))


def test_auto_starts_the_proxy_and_tries_realtime_again():
    from alice.voice.live import ProxyDown

    rt, gem, started = FakeLive([ProxyDown("realtime could not connect: refused")]), FakeLive(), []
    auto = voice_assistant.AutoLive(rt, lambda: gem, start=lambda: started.append(1) or True)
    auto.converse("", None, None, check_addressed=True)
    assert started == [1] and len(rt.calls) == 2 and not gem.calls and auto.active is rt


def test_auto_goes_to_gemini_live_when_the_proxy_stays_down():
    from alice.voice.live import ProxyDown

    rt = FakeLive([ProxyDown("down"), ProxyDown("still down")])
    gem = FakeLive()
    auto = voice_assistant.AutoLive(rt, lambda: gem, start=lambda: True)
    auto.single_turn = True
    auto.converse("", None, None, check_addressed=True, need_wake=True)
    assert gem.calls == [{"need_wake": True}]  # Gemini Live has no check_addressed
    assert auto.active is gem and gem.single_turn is True and rt.single_turn is True
    auto.prefetch(owner="o")
    assert rt.pre == [("prefetch", "o")] and not gem.pre  # the next conversation tries Realtime first
    auto.converse("", None, None)
    assert auto.active is rt and len(rt.calls) == 3


def test_auto_without_gemini_or_with_another_error_raises():
    from alice.voice.live import LiveError, ProxyDown

    rt = FakeLive([ProxyDown("down")])
    auto = voice_assistant.AutoLive(rt, lambda: FakeLive(available=False), start=lambda: False)
    with pytest.raises(ProxyDown):
        auto.converse("", None, None)
    other = FakeLive([LiveError("realtime quota/rate limit: 429")])
    gem = FakeLive()
    auto = voice_assistant.AutoLive(other, lambda: gem, start=lambda: True)
    with pytest.raises(LiveError):
        auto.converse("", None, None)  # a quota or a dropped call is not the proxy being down: no switch
    assert not gem.calls


def test_a_realtime_that_cant_connect_says_the_proxy_is_down():
    from alice.voice.live import ProxyDown

    s = make_session()
    s._proxy = None
    s._connect = None
    with pytest.raises(ProxyDown):
        s._secret()


def test_a_page_of_a_file_reaches_the_live_model_whole():
    page = "x" * 9000 + "\n... (9 more lines; continue with offset=80)"
    s, sent = make_session(), []
    s._run_tool = lambda call: ToolResult(page)  # noqa: SLF001
    s._handle_calls([{"id": n, "type": "function", "function": {"name": n, "arguments": "{}"}} for n in ("read_file", "browser")],
                    sent.append)
    got = [json.loads(m["item"]["output"])["result"] for m in sent if m["type"] == "conversation.item.create"]
    assert got == [page, page[:4000]]


def test_news_of_a_job_waits_until_the_request_is_answered_and_comes_one_at_a_time():
    """A second response.create while one is on its way is refused: the user's question, or the news, went unsaid."""
    s = make_session()
    asked_at: list[int] = []

    class WS(FakeWS):
        def recv(self, timeout=None):
            asked_at.append(sum(m["type"] == "response.create" for m in self.sent))
            return super().recv(timeout)

    delta = {"type": "response.output_audio.delta", "delta": base64.b64encode(b"\x01\x02" * 12).decode()}
    ws = WS([{"type": "session.created"}, {"type": "response.created"}, delta, {"type": "response.done"},
             {"type": "response.created"}, delta, {"type": "response.done"}])
    s._connect = lambda url, secret: ws
    s._secret = lambda: "test-secret"  # noqa: SLF001
    s.tell("the first file is ready")
    s.tell("the second file is ready")
    s.converse("what time is it", queue.Queue(), threading.Event())
    # session.created, then the request's own answer (created, sound, done): only the request was asked for
    assert asked_at[1:4] == [1, 1, 1]
    # then one piece of news, and the other only when the answer about the first is over
    assert asked_at[4:7] == [2, 2, 2]
    assert sum(m["type"] == "response.create" for m in ws.sent) == 3



def test_a_refused_request_does_not_hold_back_later_news():
    s = make_session()
    delta = {"type": "response.output_audio.delta", "delta": base64.b64encode(b"\x01\x02" * 12).decode()}
    ws = FakeWS([{"type": "session.created"}, {"type": "response.created"}, delta, {"type": "response.done"},
                 {"type": "error", "error": {"code": "server_error", "message": "try again"}},
                 {"type": "session.updated"}])  # no other answer begins
    s._connect = lambda url, secret: ws
    s._secret = lambda: "test-secret"  # noqa: SLF001
    s.tell("the first file is ready")
    s.tell("the second file is ready")
    s.converse("what time is it", queue.Queue(), threading.Event())
    assert any("the second file is ready" in json.dumps(m) for m in ws.sent)


def test_news_waits_for_the_answer_to_a_followup_that_was_judged_to_be_for_alice():
    s = make_session()
    delta = {"type": "response.output_audio.delta", "delta": base64.b64encode(b"\x01\x02" * 12).decode()}
    heard = {"type": "conversation.item.input_audio_transcription.completed", "item_id": "i2", "transcript": "and tomorrow"}

    class WS(FakeWS):
        def recv(self, timeout=None):
            if sum(m["type"] == "response.create" for m in self.sent) == 2:
                s.tell("the file is ready")  # the follow-up is asked for, its answer has not begun
            return super().recv(timeout)

    ws = WS([{"type": "session.created"}, {"type": "response.created"}, delta, {"type": "response.done"}, heard,
             {"type": "session.updated"}, {"type": "session.updated"}])
    s._connect = lambda url, secret: ws
    s._secret = lambda: "test-secret"  # noqa: SLF001
    s._addressed = lambda *a: True  # noqa: SLF001
    s.converse("what time is it", queue.Queue(), threading.Event(), check_addressed=True)
    assert sum(m["type"] == "response.create" for m in ws.sent) == 2  # no third one while the second is on its way


def test_news_waits_while_a_followup_is_being_judged():
    s = make_session()
    delta = {"type": "response.output_audio.delta", "delta": base64.b64encode(b"\x01\x02" * 12).decode()}
    heard = {"type": "conversation.item.input_audio_transcription.completed", "item_id": "i2", "transcript": "and tomorrow"}

    class WS(FakeWS):
        def recv(self, timeout=None):
            if self.events and self.events[0] is heard:
                s.tell("the file is ready")  # stopped speaking, the words are not here yet
                if not hasattr(self, "waited"):
                    self.waited = True
                    return json.dumps({"type": "session.updated"})
            return super().recv(timeout)

    ws = WS([{"type": "session.created"}, {"type": "response.created"}, delta, {"type": "response.done"},
             {"type": "input_audio_buffer.speech_stopped"}, heard, {"type": "session.updated"}])
    s._connect = lambda url, secret: ws
    s._secret = lambda: "test-secret"  # noqa: SLF001
    s._addressed = lambda *a: True  # noqa: SLF001
    s.converse("what time is it", queue.Queue(), threading.Event(), check_addressed=True)
    assert "the file is ready" not in json.dumps(ws.sent)


def test_an_error_on_the_only_request_does_not_hold_back_news():
    s = make_session()
    ws = FakeWS([{"type": "session.created"}, {"type": "error", "error": {"code": "server_error", "message": "try again"}},
                 {"type": "session.updated"}])
    s._connect = lambda url, secret: ws
    s._secret = lambda: "test-secret"  # noqa: SLF001
    s.tell("the file is ready")
    s.converse("what time is it", queue.Queue(), threading.Event())
    assert "the file is ready" in json.dumps(ws.sent)


def test_a_hold_that_is_cut_short_is_not_said_to_be_whole(monkeypatch):
    from alice.tools import computer

    held = []
    monkeypatch.setattr(computer, "press_keys_game", lambda keys, hold: held.append(hold))
    res = make_session()._press_key(json.dumps({"keys": "w", "hold_seconds": 30}))  # noqa: SLF001
    assert held == [10.0] and "10 s" in res.text
