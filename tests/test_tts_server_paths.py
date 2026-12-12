"""Edge paths of the local voice server (``alice/voice/tts_server.py``): draining request bodies, a model whose
generate() has no readable signature, and the English error messages."""

from __future__ import annotations

import inspect
import json

import pytest

from alice.voice import tts_server
from tests.test_tts_server import fakes, fresh_state, request, server, tone_model  # noqa: F401


class _Conn:
    def __init__(self):
        self.timeouts = []

    def settimeout(self, t):
        self.timeouts.append(t)


class _Body:
    """The request body as the handler reads it: chunks from read1, or an error."""

    def __init__(self, *chunks, error=None):
        self.chunks, self.error, self.reads = list(chunks), error, []

    def read(self, n):
        self.reads.append(("read", n))
        return b"x" * n

    def read1(self, n):
        self.reads.append(("read1", n))
        if self.error is not None:
            raise self.error
        return self.chunks.pop(0) if self.chunks else b""


def _handler(body):
    h = tts_server.Handler.__new__(tts_server.Handler)  # no socket: only the attributes _discard_body uses
    h.rfile, h.connection = body, _Conn()
    return h


def test_no_body_is_not_waited_for():
    h = _handler(_Body())
    h._discard_body(0)
    # It used to set a 0.2 s timeout and wait for a body that never comes, on every bodiless 404.
    assert h.rfile.reads == [] and h.connection.timeouts == []


def test_a_known_length_is_read_at_once():
    h = _handler(_Body())
    h._discard_body(5)
    assert h.rfile.reads == [("read", 5)] and h.connection.timeouts == []


def test_a_refused_length_reads_what_arrived_until_the_client_stops():
    h = _handler(_Body(b"a" * 10, b"b" * 10))
    h._discard_body(-1)
    assert h.connection.timeouts == [0.2] and [r for r, _ in h.rfile.reads] == ["read1"] * 3


def test_a_refused_length_stops_at_the_read_timeout():
    h = _handler(_Body(error=TimeoutError("timed out")))
    h._discard_body(tts_server.MAX_BODY + 1)  # no exception
    assert h.rfile.reads == [("read1", 65536)]


def test_bad_requests_answer_in_english(server):  # noqa: F811
    port, calls = server
    status, _, body = request(port, "POST", "/synth", b"{not json", {"Content-Length": "9"})
    assert status == 400 and json.loads(body) == {"error": "invalid JSON"}
    status, _, body = request(port, "POST", "/synth", b"[1]", {"Content-Length": "3"})
    assert status == 400 and json.loads(body) == {"error": "expected a JSON object"}
    assert calls["synth"] == []


@pytest.mark.parametrize("data, error", [
    ({"text": "a" * (tts_server.MAX_TEXT + 1)}, "text is too long"),
    ({"text": "a", "device": "tpu"}, "device must be cuda or cpu"),
    ({"text": "a", "exaggeration": True}, "exaggeration must be a number"),
    ({"text": "  "}, "text is empty"),
])
def test_validate_explains_in_english(data, error):
    with pytest.raises(tts_server.BadRequest, match=error):
        tts_server.validate(data)


def test_a_generate_without_a_signature_gets_every_option(fakes, monkeypatch):  # noqa: F811
    _, calls = tone_model(fakes, accepts_any=True)

    def unreadable(obj):
        raise ValueError("no signature found for builtin")

    monkeypatch.setattr(inspect, "signature", unreadable)
    tts_server.synth_one({"text": "Merhaba", "device": "cpu", "verify": False, "cfg_weight": 0.3, "top_p": 0.9})
    _, kw = calls[0]
    assert kw["cfg_weight"] == 0.3 and kw["top_p"] == 0.9  # unknown parameters: passed on rather than dropped


def test_running_the_file_parses_the_command_line(monkeypatch, capsys):
    import runpy
    import sys

    monkeypatch.setattr(sys, "argv", ["tts_server.py", "--help"])
    with pytest.raises(SystemExit) as e:
        runpy.run_path(tts_server.__file__, run_name="__main__")
    assert e.value.code == 0 and "load the model at startup" in capsys.readouterr().out
