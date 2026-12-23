"""Work that goes on while the model is writing what comes next.

Every answer of a live model takes about two seconds. A job done in small calls stands still for that long after each of them: a tune
falls apart, a game is lost, a long list takes minutes. So a call can hand over a whole stretch (alice/tools/hands.py, `repeat` and
`more`; alice/tools/play.py) that is carried out here, on a thread of its own, and comes back early to say how far it is. The model
can let it go on, add to it or put something else in its place meanwhile. There is one at a time in a conversation; any other input
of hers waits for its end, and it ends with the turn, with Stop, "dur", double Esc and the user's own hand.
"""

from __future__ import annotations

import contextvars
import threading
from typing import Any

from alice.tools.base import ToolError, ToolResult

KEY = "going_on"
LONGEST = 600.0  # s
PATIENT = 20.0  # s: something else waits for so long until it is over; for more, the model has to say what it wants


class Going:
    def __init__(self, ctx: Any, name: str):
        self.ctx = ctx
        self.over = threading.Event()
        self.more = False  # another part was announced
        self.dropped = False  # what isn't done yet is not wanted any more
        self.error: BaseException | None = None
        self.changed = threading.Condition()
        self.thread = threading.Thread(target=contextvars.copy_context().run, args=(self._run,), daemon=True, name=name)

    def begin(self) -> None:
        self.ctx.state[KEY] = self
        self.thread.start()

    def work(self) -> None:
        raise NotImplementedError

    def _run(self) -> None:
        try:
            self.work()
        except BaseException as e:  # noqa: BLE001 - told to the call that waits for it
            self.error = e
        finally:
            self.over.set()

    def left(self) -> float:
        """About how many seconds of it there are still."""
        return 0.0

    def end(self, drop: bool = False) -> None:
        """No more of it comes. `drop`: and what is left of it isn't done either."""
        with self.changed:
            self.more = False
            self.dropped = self.dropped or drop
            self.changed.notify_all()
        if self.thread is not threading.current_thread():
            self.over.wait(LONGEST)
            self.thread.join(2.0)


def now(ctx: Any) -> Going | None:
    """What still goes on in this conversation."""
    state = getattr(ctx, "state", None)
    it = state.get(KEY) if isinstance(state, dict) else None
    return it if it is not None and not it.over.is_set() else None


def let_it_end(ctx: Any) -> None:
    """Before any other input of hers (alice/modes/drive.py before_input): it is done to its end first."""
    it = now(ctx)
    if it is None or it.thread is threading.current_thread():
        return
    if (left := it.left()) > PATIENT:
        raise ToolError(f"NOT RUN: what you handed over is still being done, for about {min(left, 9999):.0f} s more, and this would get in its way. Wait for it "
                        "(call hands without steps), or put this in its place: hands with these steps and instead = true.")
    it.end()


def wait(ctx: Any, seconds: float) -> ToolResult:
    """The model has nothing to add and waits for the end."""
    it = now(ctx)
    if it is not None:
        with it.changed:
            it.more = False
            it.changed.notify_all()
        if not it.over.wait(seconds):
            return ToolResult(f"GOING ON: it is still being done, for about {it.left():.0f} s more. Call hands without steps to go on waiting.")
        if it.error is not None:
            raise it.error
    return ToolResult("done: what was going on is over now. Look at the newest picture.")


def stop(ctx: Any) -> None:
    """The turn is over, and so is what was done for it."""
    it = now(ctx)
    if it is not None and it.thread is not threading.current_thread():
        it.end(drop=True)
