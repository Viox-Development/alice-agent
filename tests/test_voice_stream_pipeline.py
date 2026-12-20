"""Overlapped voice + screen preparation (issue #1360).

The pipeline is driven by the recorded voice fixtures (tests/fixtures/voice/*.wav): their 30 ms frames give the real
speech/silence pattern of an utterance, replayed 10x faster so the suite stays quick. The transcript fragments are
scripted (no STT in the offline suite) and the screen is FixtureApp's, so both paths (overlapped and sequential) see
the same app, the same words and the same safety gate.
"""

from __future__ import annotations

import array
import functools
import statistics
import threading
import time
import wave
from pathlib import Path

import pytest

from alice.voice.stream_pipeline import NotEndpointed, Prepared, StreamPipeline, commit, prerank
from tests.fixtures.fixture_app import CLEAR_BUTTON, DELETE_BUTTON, FixtureApp, FixtureObserver

VOICE = Path(__file__).parent / "fixtures" / "voice"
FRAME_MS = 30
SPEEDUP = 10  # replay speed: 30 ms frames every 3 ms
CAPTURE_S = 0.06  # what one screen capture costs in these tests


@functools.lru_cache(maxsize=None)
def frames(name: str) -> tuple[bool, ...]:
    """Speaking/silent per 30 ms frame of a voice fixture (energy above 10% of the loudest frame)."""
    with wave.open(str(VOICE / name), "rb") as w:
        rate = w.getframerate()
        pcm = array.array("h", w.readframes(w.getnframes()))
    n = rate * FRAME_MS // 1000
    rms = []
    for i in range(0, len(pcm) - n + 1, n):
        chunk = pcm[i:i + n]
        rms.append((sum(s * s for s in chunk) / len(chunk)) ** 0.5)
    loud = max(rms) or 1.0
    return tuple(r > loud * 0.1 for r in rms)


class SlowObserver(FixtureObserver):
    """FixtureObserver whose capture takes CAPTURE_S, like a real accessibility walk + OCR."""

    def __init__(self, app=None, delay: float = CAPTURE_S):
        super().__init__(app)
        self.delay = delay
        self.acts: list[tuple[str, str, float]] = []  # (action, element id, monotonic time)

    def screen(self, goal: str = ""):
        time.sleep(self.delay)
        return super().screen(goal)

    def act(self, action, item=None, text="", keys="", drop=None):
        self.acts.append((action, str(getattr(item, "ref", "")), time.perf_counter()))
        return super().act(action, item, text=text, keys=keys, drop=drop)


def gate(p: Prepared) -> bool:
    """The safety gate both paths share: the destructive button never passes without the user's ask."""
    return not (p.candidates and str(getattr(p.candidates[0], "ref", "")) == DELETE_BUTTON)


def replay(pipe: StreamPipeline, wav: str, fragments: list[str], speedup: int = SPEEDUP) -> Prepared | None:
    """Feed a voice fixture frame by frame; the transcript fragments arrive spread over the speech frames."""
    pattern = frames(wav)
    speech = [i for i, s in enumerate(pattern) if s]
    at = {speech[int(k * (len(speech) - 1) / max(1, len(fragments) - 1))]: f for k, f in enumerate(fragments)}
    prepared = None
    for i, speaking in enumerate(pattern):
        if i in at:
            pipe.partial(at[i])
        got = pipe.voice(speaking)
        if got is not None and prepared is None:
            prepared = got
        time.sleep(FRAME_MS / 1000 / speedup)
    return prepared or pipe.endpoint()


def act_on(obs: SlowObserver):
    def act(p: Prepared) -> str:
        obs.act("click", p.candidates[0])
        return f"clicked {p.candidates[0].label}"
    return act


def overlapped(wav: str, fragments: list[str], app: FixtureApp | None = None, tmp_path=None):
    obs = SlowObserver(app)
    hud: list[tuple[str, float]] = []
    pipe = StreamPipeline(enabled=True, consent=True, capture=obs.screen, hud=lambda s: hud.append((s, time.perf_counter())),
                          trace_dir=tmp_path, endpoint_silence=ENDPOINT, prepare_wait=0.5)
    p = replay(pipe, wav, fragments)
    acts_before = list(obs.acts)
    res = commit(p, act_on(obs), gate=gate)
    return p, res, obs, hud, acts_before


def sequential(wav: str, fragments: list[str], app: FixtureApp | None = None, tmp_path=None):
    """The old order: wait for the end of speech, then capture, then rank, then act."""
    obs = SlowObserver(app)
    pipe = StreamPipeline(enabled=False, consent=False, capture=None, trace_dir=tmp_path, endpoint_silence=ENDPOINT)
    p = replay(pipe, wav, fragments)
    p.screen = obs.screen()
    p.candidates = prerank(p.screen, p.text)
    res = commit(p, act_on(obs), gate=gate)
    return p, res, obs


# The silence that ends an utterance, in replay time. Not scaled down with SPEEDUP: a Windows runner sleeps in
# ~15 ms ticks, so a natural pause inside a sentence replayed 10x faster can last 150 ms of real time.
ENDPOINT = 0.25


# ---------------------------------------------------------------------------------------------- pure helpers
def test_voice_fixtures_have_speech_and_trailing_silence():
    pattern = frames("alice-saat.wav")
    assert any(pattern) and not all(pattern)


def test_prerank_orders_by_shared_words():
    screen = FixtureObserver().screen()
    assert prerank(screen, "delete all rows")[0].ref == DELETE_BUTTON
    assert prerank(screen, "press clear")[0].ref == CLEAR_BUTTON
    assert prerank(screen, "") == [] and prerank(None, "clear") == []


# ---------------------------------------------------------------------------------------------- overlap
def test_overlapped_capture_is_warm_at_the_endpoint_and_acts_only_after_it(tmp_path):
    p, res, obs, hud, acts_before = overlapped("alice-saat.wav", ["press ", "clear"], tmp_path=tmp_path)
    assert p.warm and p.candidates and p.candidates[0].ref == CLEAR_BUTTON
    assert acts_before == []  # zero actions before the endpoint and the gate
    assert res.status == "acted" and [a[:2] for a in obs.acts] == [("click", CLEAR_BUTTON)]
    assert obs.acts[0][2] >= p.t_endpoint
    assert [s for s, _ in hud] == ["listen", "think"]


def test_feedback_goes_out_at_the_endpoint_well_under_250_ms(tmp_path):
    p, *_ = overlapped("alice-naber.wav", ["press clear"], tmp_path=tmp_path)
    assert p.feedback_ms is not None and p.feedback_ms < 250


def test_overlap_lowers_time_to_first_action(tmp_path):
    over, seq = [], []
    for wav in ("alice-saat.wav", "alisveris.wav", "aksam-mac.wav"):
        _, r1, *_ = overlapped(wav, ["press ", "clear"], tmp_path=tmp_path)
        _, r2, _ = sequential(wav, ["press ", "clear"], tmp_path=tmp_path)
        assert r1.status == r2.status == "acted"
        over.append(r1.first_action_ms)
        seq.append(r2.first_action_ms)
    assert min(seq) >= CAPTURE_S * 1000 * 0.9  # the sequential path always pays the capture after the speech
    assert statistics.median(over) < statistics.median(seq)


def test_both_paths_apply_the_same_safety_gate(tmp_path):
    app1, app2 = FixtureApp(), FixtureApp()
    _, r1, obs1, _, _ = overlapped("alice-ses.wav", ["delete all ", "rows"], app1, tmp_path)
    _, r2, obs2 = sequential("alice-ses.wav", ["delete all ", "rows"], app2, tmp_path)
    assert r1.status == r2.status == "needs_confirmation"
    assert obs1.acts == obs2.acts == [] and not app1.deleted and not app2.deleted


# ---------------------------------------------------------------------------------------------- privacy
@pytest.mark.parametrize("enabled,consent", [(False, True), (True, False), (False, False)])
def test_no_capture_when_live_voice_is_off_or_without_consent(enabled, consent, tmp_path):
    obs = SlowObserver(delay=0)
    pipe = StreamPipeline(enabled=enabled, consent=consent, capture=obs.screen, trace_dir=tmp_path,
                          endpoint_silence=ENDPOINT)
    p = replay(pipe, "alice-sus.wav", ["press clear"])
    time.sleep(0.02)
    assert pipe.captures == 0 and obs.screens == 0
    assert not p.warm and p.screen is None and p.candidates == []


def test_guide_mode_never_highlights_and_commit_refuses(tmp_path):
    shown = []
    obs = SlowObserver(delay=0)
    pipe = StreamPipeline(enabled=True, consent=True, capture=obs.screen, highlight=shown.append,
                          mode=lambda: "guide", trace_dir=tmp_path, endpoint_silence=ENDPOINT)
    p = replay(pipe, "alice-saat.wav", ["press ", "clear"])
    assert shown == []
    res = commit(p, act_on(obs), mode="guide", gate=gate)
    assert res.status == "refused" and obs.acts == []


def test_dry_run_highlights_but_only_describes(tmp_path):
    shown = []
    obs = SlowObserver(delay=0)
    pipe = StreamPipeline(enabled=True, consent=True, capture=obs.screen, highlight=shown.append,
                          trace_dir=tmp_path, endpoint_silence=ENDPOINT)
    p = replay(pipe, "alice-saat.wav", ["press ", "clear"])
    assert shown and shown[-1].ref == CLEAR_BUTTON
    res = commit(p, act_on(obs), mode="dry_run", gate=gate)
    assert res.status == "preview" and obs.acts == []


def test_commit_refuses_anything_not_from_an_endpoint():
    with pytest.raises(NotEndpointed):
        commit(Prepared(text="press clear"), lambda p: "done")
    with pytest.raises(NotEndpointed):
        commit("press clear", lambda p: "done")  # type: ignore[arg-type]


def test_irreversible_instant_plan_waits_for_the_users_ask(tmp_path):
    pipe = StreamPipeline(enabled=True, consent=True, capture=lambda: None, trace_dir=tmp_path)
    pipe.partial("close tab")
    p = pipe.endpoint()
    assert p.plan is not None and p.plan.irreversible
    ran = []
    assert commit(p, ran.append).status == "needs_confirmation" and ran == []
    p2 = pipe.endpoint()
    assert p2 is p  # one preparation per utterance


def test_a_failing_gate_does_not_approve(tmp_path):
    pipe = StreamPipeline(enabled=True, consent=True, capture=lambda: None, trace_dir=tmp_path)
    pipe.partial("scroll down")
    p = pipe.endpoint()

    def broken(_p):
        raise RuntimeError("pill crashed")

    ran = []
    assert commit(p, ran.append, gate=broken).status == "needs_confirmation" and ran == []


# ---------------------------------------------------------------------------------------------- lifecycle
def test_reset_drops_a_stale_capture(tmp_path):
    release = threading.Event()

    def capture():
        release.wait(1)
        return FixtureObserver().screen()

    pipe = StreamPipeline(enabled=True, consent=True, capture=capture, trace_dir=tmp_path, prepare_wait=0.01)
    pipe.partial("press clear")
    pipe.reset()  # the user hushed ALICE
    release.set()
    time.sleep(0.05)
    pipe.partial("scroll down")
    p = pipe.endpoint()
    assert p.text == "scroll down"
    assert p.screen is None or p.utterance == pipe._utterance  # the first capture never lands in the second utterance


def test_endpoint_waits_briefly_then_goes_cold(tmp_path):
    release = threading.Event()
    pipe = StreamPipeline(enabled=True, consent=True, capture=lambda: release.wait(1) and None,
                          trace_dir=tmp_path, prepare_wait=0.02)
    pipe.partial("press clear")
    t0 = time.perf_counter()
    p = pipe.endpoint()
    release.set()
    assert time.perf_counter() - t0 < 0.5
    assert not p.warm and p.screen is None


def test_capture_errors_are_not_fatal(tmp_path):
    def broken():
        raise OSError("no display")

    logs: list[str] = []
    pipe = StreamPipeline(enabled=True, consent=True, capture=broken, trace_dir=tmp_path, log=logs.append)
    pipe.partial("press clear")
    p = pipe.endpoint()
    assert not p.warm
    assert any("capture failed" in line for line in logs)


def test_six_clocks_row_for_the_utterance(tmp_path):
    from alice.telemetry.clocks import load_traces

    p, res, *_ = overlapped("alice-saat.wav", ["press ", "clear"], tmp_path=tmp_path)
    rows = [r for r in load_traces(tmp_path) if r.get("task_type") == "voice_stream"]
    assert rows
    row = rows[-1]
    assert row["llm_calls"] == 0
    assert row["t_request"] <= row["t_feedback"] <= row["t_first_action"]
    assert row["meta"]["warm"] is True and row["meta"]["commit"] == "acted"


def test_an_uncommitted_preparation_still_closes_its_trace(tmp_path):
    from alice.telemetry.clocks import load_traces

    pipe = StreamPipeline(enabled=True, consent=True, capture=lambda: None, trace_dir=tmp_path)
    pipe.partial("what time is it")
    p = pipe.endpoint()
    p.close()
    pipe.reset()
    assert [r for r in load_traces(tmp_path) if r.get("task_type") == "voice_stream"]


def test_a_pipeline_that_is_off_writes_no_trace(tmp_path):
    from alice.telemetry.clocks import load_traces

    pipe = StreamPipeline(enabled=False, consent=False, trace_dir=tmp_path)
    pipe.partial("press clear")
    p = pipe.endpoint()
    assert p.clocks is None
    pipe.reset()
    assert not load_traces(tmp_path, "voice_stream")


# ---------------------------------------------------------------------------------------------- live wiring
def _live(monkeypatch, tmp_path, script, **voice):
    import queue as _queue
    from types import SimpleNamespace

    from alice.tools.base import ToolResult
    from alice.voice import fillers
    from alice.voice.live import LiveSession
    from tests.test_live import FakeOut, FakeWS

    monkeypatch.setenv("GEMINI_API_KEY", "k")
    monkeypatch.setattr("alice.voice.live.screen_frame", lambda: None)
    monkeypatch.setattr(LiveSession, "ANSWER_WAIT", 1.0)
    monkeypatch.setattr(fillers, "gemini_fillers", lambda cfg, v, key: fillers.Fillers(v, None, tmp_path))
    monkeypatch.setattr("alice.telemetry.clocks.default_trace_dir", lambda: tmp_path)
    ws = FakeWS(script)
    ran: list = []
    agent = SimpleNamespace(
        messages=[{"role": "system", "content": "s"}], ctx=SimpleNamespace(state={}), ui=None,
        tool_specs=lambda: [{"type": "function", "function": {"name": "windows", "description": "w",
                                                               "parameters": {"type": "object", "properties": {}}}}],
        _enable_groups_for=lambda **k: None,
        _execute_calls=lambda calls: ran.append(calls) or [ToolResult("ok")])
    cfg = SimpleNamespace(data={"voice": {"live_idle": 0.5, "live_models": ["m1"], **voice}})
    s = LiveSession(cfg, agent, connect=lambda url, **k: ws, out_factory=FakeOut)
    s.names = lambda: []
    return s, ws, ran, _queue


def test_live_prepares_while_the_user_talks_and_hands_over_at_the_tool_call(monkeypatch, tmp_path):
    script = [{"serverContent": {"inputTranscription": {"text": "press "}}},
              {"serverContent": {"inputTranscription": {"text": "clear"}}},
              {"toolCall": {"functionCalls": [{"id": "c1", "name": "windows", "args": {}}]}}]
    s, ws, ran, q = _live(monkeypatch, tmp_path, script, live_prepare=True)
    obs = SlowObserver(delay=0)
    s.prepare_capture = obs.screen
    s.converse("hi", q.Queue(), threading.Event())
    assert s.prepare and obs.screens == 1
    p = s.prepared
    assert p is not None and p.text == "press clear" and p.warm and p.candidates[0].ref == CLEAR_BUTTON
    assert obs.acts == []  # preparation never acts; the tool call ran through the normal path
    assert ran


def test_live_prepare_is_off_by_default_and_captures_nothing(monkeypatch, tmp_path):
    script = [{"serverContent": {"inputTranscription": {"text": "press clear"}}},
              {"toolCall": {"functionCalls": [{"id": "c1", "name": "windows", "args": {}}]}}]
    s, ws, ran, q = _live(monkeypatch, tmp_path, script)
    calls = []
    s.prepare_capture = lambda: calls.append(1)
    s.converse("hi", q.Queue(), threading.Event())
    assert not s.prepare and calls == []
    assert s.prepared is not None and not s.prepared.warm


def test_realtime_backend_prepares_between_speech_start_and_stop(monkeypatch, tmp_path):
    import queue as _queue

    from tests.test_live_chatgpt import FakeWS as RtWS
    from tests.test_live_chatgpt import RecordingOut, make_session

    monkeypatch.setattr("alice.telemetry.clocks.default_trace_dir", lambda: tmp_path)
    events = [{"type": "session.created"},
              {"type": "input_audio_buffer.speech_started"},
              {"type": "input_audio_buffer.speech_stopped"},
              {"type": "conversation.item.input_audio_transcription.completed", "transcript": "press clear"},
              {"type": "response.done", "response": {"status": "completed"}}]
    ws = RtWS(events)
    s = make_session(live_prepare=True)
    obs = SlowObserver(delay=0)
    s.prepare_capture = obs.screen
    huds: list[str] = []
    monkeypatch.setattr(s, "_hud", lambda state, detail: huds.append(state))
    s._connect = lambda url, secret: ws
    s._secret = lambda: "test-secret"  # noqa: SLF001 - no network call
    s._out_factory = RecordingOut
    t = threading.Thread(target=s.converse, args=("", _queue.Queue(), threading.Event()), daemon=True)
    t.start()
    t.join(10)
    assert not t.is_alive()
    p = s.prepared
    assert obs.screens == 1 and p is not None and p.warm
    assert p.text == "press clear" and p.candidates[0].ref == CLEAR_BUTTON
    assert "think" in huds and obs.acts == []


def test_realtime_backend_without_live_prepare_captures_nothing(monkeypatch, tmp_path):
    import queue as _queue

    from tests.test_live_chatgpt import FakeWS as RtWS
    from tests.test_live_chatgpt import RecordingOut, make_session

    monkeypatch.setattr("alice.telemetry.clocks.default_trace_dir", lambda: tmp_path)
    ws = RtWS([{"type": "session.created"}, {"type": "input_audio_buffer.speech_started"},
               {"type": "input_audio_buffer.speech_stopped"},
               {"type": "response.done", "response": {"status": "completed"}}])
    s = make_session()
    calls = []
    s.prepare_capture = lambda: calls.append(1)
    s._connect = lambda url, secret: ws
    s._secret = lambda: "test-secret"  # noqa: SLF001 - no network call
    s._out_factory = RecordingOut
    s.converse("", _queue.Queue(), threading.Event())
    assert calls == [] and s.prepared is not None and not s.prepared.warm


def test_a_capture_landing_during_the_endpoint_wait_is_ranked(tmp_path):
    """The capture finishes while endpoint() waits for it: the speculation made before it (no screen) must not
    hand over an empty candidate list."""
    release = threading.Event()

    def capture():
        release.wait(1)
        return FixtureObserver().screen()

    pipe = StreamPipeline(enabled=True, consent=True, capture=capture, trace_dir=tmp_path, prepare_wait=1.0)
    pipe.partial("press clear")  # speculated with no screen yet
    threading.Timer(0.05, release.set).start()
    p = pipe.endpoint()
    assert p.warm and p.candidates and p.candidates[0].ref == CLEAR_BUTTON
