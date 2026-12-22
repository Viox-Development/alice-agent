"""What a test leaves running stays out of the next one (tests/conftest.py): a chat that ends its turn late is saved in the
home of its own test (#1721)."""

from __future__ import annotations

import threading
import time

from alice import session as sess
from alice.app.server import AppState
from alice.config import alice_home
from tests.conftest import FakeProvider, leave_behind, make_config


def test_a_chat_that_ends_its_turn_after_its_test_is_not_found_by_the_next_one(workdir, tmp_path, monkeypatch):
    asked, go = threading.Event(), threading.Event()

    def model(*a, **kw):
        asked.set()
        assert go.wait(20)
        return "an answer from the test before"

    def app():
        return AppState(make_config({"brain": ["a:m"], "fast": ["a:m"]}), workdir, "yolo",
                        provider_factory=lambda pc: FakeProvider("a", model))

    before, home = app(), alice_home()
    chat = before.live_chat()
    assert before.send("tell me something", sid=chat.sid) == (True, None)
    assert asked.wait(20)

    after = tmp_path / "next-home"
    leave_behind(after)  # what the next test's fixture does
    monkeypatch.setenv("ALICE_HOME", str(after))
    assert alice_home() == after
    go.set()
    end = time.monotonic() + 20
    while chat.busy and time.monotonic() < end:  # until its turn is over, and the chat saved
        time.sleep(0.01)
    before.shutdown()
    assert chat.agent.messages[-1]["content"] == "an answer from the test before"
    assert (home / "sessions" / f"{sess.LIVE_SID}.json").exists()
    assert sess.load(sess.LIVE_SID) is None

    now = app()
    assert len(now.live_chat().agent.messages) == 1
    now.shutdown()
