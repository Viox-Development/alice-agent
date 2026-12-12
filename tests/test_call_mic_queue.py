"""In-app call: microphone frames that meet a full queue (the live session is reconnecting) push out the oldest
frame and are kept themselves, so the session resumes with the most recent audio."""

from __future__ import annotations

import queue

import pytest

from alice.app import call
from alice.app.server import AppState
from tests.conftest import FakeProvider, make_config
from tests.test_call import FakeTTS


@pytest.fixture
def calls(workdir):
    cfg = make_config({"brain": ["a:m"], "fast": ["a:m"], "vision": ["a:m"]})
    state = AppState(cfg, workdir, "auto", provider_factory=lambda pc: FakeProvider("a", []))
    state._calls = call.CallManager(state, tts_factory=FakeTTS)
    yield state.calls
    call.register(None)


def _frames(n):
    return [bytes([i]) * call.PCM_FRAME for i in range(n)]


def _live(calls, size):
    c = call.Call(id="x", outbound=False, state="active", live=True, mic=queue.Queue(maxsize=size))
    calls.call = c
    return c


def _drain(q):
    out = []
    while True:
        try:
            out.append(q.get_nowait())
        except queue.Empty:
            return out


def test_full_queue_keeps_the_newest_frames(calls):
    c = _live(calls, 2)
    f = _frames(4)
    assert calls.mic("x", b"".join(f)) == {"ok": True}
    assert _drain(c.mic) == [f[2], f[3]]


def test_frames_sent_in_separate_requests_also_keep_the_newest(calls):
    c = _live(calls, 3)
    f = _frames(5)
    for frame in f:
        calls.mic("x", frame)
    assert _drain(c.mic) == f[2:]
    assert c.mic_bytes == 5 * call.PCM_FRAME


def test_queue_with_room_keeps_every_frame_in_order(calls):
    c = _live(calls, 10)
    f = _frames(3)
    calls.mic("x", b"".join(f) + b"\x01")  # an odd trailing byte is not half a sample
    assert _drain(c.mic) == f and c.mic_bytes == 3 * call.PCM_FRAME


def test_a_queue_refilled_meanwhile_does_not_raise(calls):
    class Racy(queue.Queue):
        """Full on every put: another request keeps refilling it between our get and put."""

        def put_nowait(self, item):
            raise queue.Full

    c = _live(calls, 1)
    c.mic = Racy(maxsize=1)
    assert calls.mic("x", _frames(1)[0]) == {"ok": True}
