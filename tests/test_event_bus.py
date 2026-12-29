"""A listener that falls behind is let go, so its stream ends and its page reads the chat again."""

from __future__ import annotations

from alice.app.server import EventBus


def test_an_overflowing_subscriber_is_ended_and_the_others_go_on():
    bus = EventBus()
    slow, quick = bus.subscribe(), bus.subscribe()
    seen = []
    for i in range(slow.maxsize + 3):
        bus.publish({"i": i})  # never blocks
        seen.append(quick.get_nowait()["i"])
    assert slow.behind and not quick.behind
    assert slow.qsize() == slow.maxsize  # nothing is added after the gap
    assert seen == list(range(slow.maxsize + 3))
