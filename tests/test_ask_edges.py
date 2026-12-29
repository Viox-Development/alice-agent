"""Small cases of what is asked about, what counts as an order, and what goes into the record of sends."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from alice import actionlog
from alice.safety import asked
from alice.safety.gate import SafetyGate, sends_on_enter
from alice.tools.base import DANGER, EXEC
from alice.tools.shell import RunCommand


@pytest.mark.parametrize("words, yes", [
    ("Gönder tuşu çalışmıyor", False), ("fix the send button", False), ("Gönder butonunun rengini değiştir", False),
    ("send is broken on this page", False), ("gönder çalışmıyor", False),
    ("press the send button", True), ("gönder tuşuna bas ve gönder", True), ("write it and send it", True), ("send the list to Bob", True),
])
def test_a_mention_of_sending_is_no_order(words, yes):
    assert asked.ordered(words, "send") is yes
