"""The ChatGPT stream watchdog: a transport error while closing an aborted stream, and a reader that gets a line
after the stream was given up."""

from __future__ import annotations

import threading
import time

import httpx
import pytest

from alice.providers import chatgpt
from alice.providers.openai_compat import ProviderError, StreamCancelled
from tests.test_chatgpt import sse, tokens
from tests.test_chatgpt_paths import _provider


class _Sock:
    """A socket that shuts down and closes cleanly, so the watchdog does not close the response itself."""

    def close(self):
        pass


class _Net:
    def get_extra_info(self, name):
        return _Sock() if name == "socket" else None


class _ClosingFails(httpx.SyncByteStream):
    """A server that stays silent; closing the response after the watchdog gave up raises a transport error."""

    def __init__(self):
        self.closed = threading.Event()

    def __iter__(self):
        self.closed.wait(10)
        raise httpx.ReadError("closed")
        yield b""  # pragma: no cover

    def close(self):
        self.closed.set()
        raise httpx.ReadError("connection reset while closing")


def _silent_with_socket(req):
    return httpx.Response(200, stream=_ClosingFails(), extensions={"network_stream": _Net()})


def test_a_cancel_stays_a_cancel_when_closing_the_stream_fails():
    chatgpt.save_auth(tokens())
    p = _provider(_silent_with_socket)
    p.WATCH_TICK = 0.01
    with pytest.raises(StreamCancelled):
        p.chat_stream("gpt-5.5", [{"role": "user", "content": "x"}], lambda t: None, cancel=lambda: True)


def test_a_first_data_timeout_stays_a_timeout_when_closing_the_stream_fails():
    chatgpt.save_auth(tokens())
    p = _provider(_silent_with_socket)
    p.WATCH_TICK, p.FIRST_DATA = 0.01, 0.05
    with pytest.raises(ProviderError, match="first answer") as ei:
        p.chat("gpt-5.5", [{"role": "user", "content": "x"}])
    assert ei.value.kind == "network"


class _LateLine(httpx.SyncByteStream):
    """A server that is silent until the response is closed, then still delivers a line."""

    def __init__(self):
        self.closed = threading.Event()
        self.sent = threading.Event()

    def __iter__(self):
        self.closed.wait(10)
        time.sleep(0.3)  # the reader gets the line well after the call has given the stream up
        self.sent.set()
        yield sse({"type": "response.output_text.delta", "delta": "late"})

    def close(self):
        self.closed.set()


def test_the_reader_drops_a_line_that_comes_after_the_stream_was_given_up():
    chatgpt.save_auth(tokens())
    stream = _LateLine()
    p = _provider(lambda req: httpx.Response(200, stream=stream))
    p.WATCH_TICK = 0.01
    deltas = []
    with pytest.raises(StreamCancelled):
        p.chat_stream("gpt-5.5", [{"role": "user", "content": "x"}], deltas.append, cancel=lambda: True)
    assert stream.sent.wait(5)
    for t in [t for t in threading.enumerate() if t.name == "alice-chatgpt-read"]:
        t.join(5)
        assert not t.is_alive()
    assert deltas == []
