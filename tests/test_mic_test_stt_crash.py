"""The microphone test caught only STTError while transcribing. Any other error from building the STT router or
from a speech engine (a bad config value, a network error, a missing module) ended the thread with the view stuck
on "transcribing", so the panel showed a spinner forever."""

from __future__ import annotations

import time

import pytest

from alice.app import system
from alice.config import Config, default_config_dict


class FakeMic:
    def __enter__(self):
        return self

    def __exit__(self, *a):
        pass

    def read(self):
        time.sleep(0.003)
        return b"\x00\x20" * 480


def _run(stt):
    t = system.MicTest(Config(default_config_dict()), mic=FakeMic, stt=stt, seconds=0.05)
    t._run()
    return t.view()


@pytest.mark.parametrize("error", [ValueError("bad stt engine name"), ConnectionError("network down"),
                                   ImportError("no module named groq")])
def test_router_errors_end_the_test_with_a_message(error):
    def make(cfg):
        raise error

    v = _run(make)
    assert v["state"] == "done" and v["message"] == f"could not transcribe: {error}"


def test_engine_errors_end_the_test_with_a_message():
    class Engine:
        def transcribe(self, audio):
            raise TimeoutError("read timed out")

    v = _run(lambda cfg: Engine())
    assert v["state"] == "done" and v["message"] == "could not transcribe: read timed out"
