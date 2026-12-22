"""A second model beside a slow one (issue #1585).

A light turn asks the models of its chain one after another, and a model that is slow to start holds the user up for
`[routing] light_first_data` seconds before the next one is asked. Here the next usable model is asked beside it once
the first has sent nothing for `[routing] hedge_after` seconds. The first of the two to send real data (text, thinking or
a tool call) has the turn; the other is cancelled, and nothing it sends later reaches the stream or runs a tool.

The second request is one more request on somebody's plan, so by default only models that are free or come with a
subscription are asked this way (`may_hedge`).
"""

from __future__ import annotations

import threading
import time
from typing import Any, Callable

from alice.providers.openai_compat import StreamCancelled

# Providers whose key is a free one as ALICE sets them up. Not here: Gemini (the same key may be billed, and nothing in
# it says so), Cohere (about 1000 requests a month), pay-as-you-go and credit providers, a server the user added, and
# local models (a second one would load beside the first).
FREE_PROVIDERS = frozenset({"groq", "nvidia", "cerebras", "mistral", "sambanova", "zai", "cloudflare"})
POLL = 0.05


def may_hedge(ref: str, pc: Any) -> bool:
    """May this model be asked as a second one without the user having said that it may cost something?"""
    name = ref.partition(":")[0]
    if name == "cliproxy" or name.startswith("cliproxy-") or getattr(pc, "auth", "") == "chatgpt":
        return True  # a subscription
    if name == "openrouter":
        return ref.endswith(":free")
    return name in FREE_PROVIDERS and not getattr(pc, "custom", False)


class Lane:
    """The stream one of the two models writes to. It looks like the turn's own stream; what comes through depends on
    who sent real data first."""

    def __init__(self, race: "Race"):
        self.race = race
        self.ref = ""  # the model asked now
        self.since = 0.0  # and since when
        self.result: Any = None
        self.error: BaseException | None = None
        self.done = threading.Event()

    # ------------------------------------------------------------------ what the router tells
    def trying(self, ref: str) -> bool:
        """The router is about to ask `ref`. False: the other lane is asking it already. One that has lost waits only for
        its connection to end: when the faster model died in mid-answer, it kept the healthy one from being asked."""
        with self.race.lock:
            if any(lane is not self and lane.ref == ref and not lane.done.is_set() and not lane.lost for lane in self.race.lanes):
                return False
            self.ref, self.since = ref, time.monotonic()
            return True

    @property
    def lost(self) -> bool:
        winner = self.race.winner
        return winner is not None and winner is not self

    @property
    def failed(self) -> bool:
        """It ended by itself without an answer, which the router has written down already."""
        return self.done.is_set() and self.error is not None and not isinstance(self.error, StreamCancelled)

    # ------------------------------------------------------------------ the stream
    def _mine(self) -> bool:
        with self.race.lock:
            if self.race.winner is None:
                self.race.winner = self
            return self.race.winner is self

    def on_delta(self, text: str) -> None:
        if self._mine():
            self.race.stream.on_delta(text)

    def on_reset(self) -> None:
        if self.race.winner is self:
            self.race.stream.on_reset()

    def cancelled(self) -> bool:
        return self.lost or self.race.stream.cancelled()

    def _pass(self, name: str, *args: Any) -> None:
        if self._mine():
            fn = getattr(self.race.stream, name, None)
            if fn is not None:
                fn(*args)

    def on_reasoning(self, text: str) -> None:
        self._pass("on_reasoning", text)

    def on_tool(self, name: str, size: int) -> None:
        self._pass("on_tool", name, size)

    def on_call(self, call: dict[str, Any]) -> None:
        self._pass("on_call", call)

    def run(self, ask: Callable[["Lane"], Any]) -> None:
        def work() -> None:
            try:
                self.result = ask(self)
                self._mine()  # an answer that came in one piece, without any stream
            except BaseException as e:  # noqa: BLE001 - raised again in the thread that waits
                self.error = e
            finally:
                self.done.set()

        threading.Thread(target=work, daemon=True, name="alice-model-lane").start()


class Race:
    def __init__(self, stream: Any, after: float):
        self.stream, self.after = stream, after
        self.lock = threading.Lock()
        self.lanes: list[Lane] = []
        self.winner: Lane | None = None

    def run(self, first: Callable[[Lane], Any], second: Callable[[str], Callable[[Lane], Any] | None],
            lost: Callable[[str, str], None]) -> Any:
        """`first(lane)` asks the chain as always. `second(ref)`, called once when `ref` has been silent for `after`
        seconds, gives the call that asks another model, or None when there is none to ask. `lost(ref, winner)`: a
        request that was cancelled because the other was quicker."""
        main = Lane(self)
        self.lanes.append(main)
        main.run(first)
        other: Lane | None = None
        looked = False
        while True:
            main.done.wait(POLL)
            if self.stream.cancelled():
                raise StreamCancelled()
            winner = self.winner
            if winner is not None:
                break
            if other is None:
                if main.done.is_set():
                    break  # it failed as a whole before a second model was asked
                if not looked and main.since and time.monotonic() - main.since >= self.after:
                    looked = True
                    ask = second(main.ref)
                    if ask is not None:
                        other = Lane(self)
                        with self.lock:
                            self.lanes.append(other)
                        other.run(ask)
            elif main.done.is_set() and other.done.is_set():
                break
        winner = self.winner or main
        loser = other if winner is main else main
        if loser is not None and loser.ref and not loser.failed:
            lost(loser.ref, winner.ref)
        while not winner.done.wait(POLL):
            if self.stream.cancelled():
                raise StreamCancelled()
        if winner.error is not None:
            raise winner.error
        if other is not None:
            winner.result.raced = "first" if winner is main else "second"
        return winner.result
