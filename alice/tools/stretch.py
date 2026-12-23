"""A whole stretch of work for `hands`: steps done again and again, or steps that go on while the model writes the next ones.

It is carried out here, one step after another, with every check a single call has. The model gets it back when it is over, when a step
did not turn out as expected (the rest is not done then), when it is time to write the next steps, or every LOOK seconds with the
picture, so that it can let it go on, add to it or put something else in its place.
"""

from __future__ import annotations

import time
from dataclasses import dataclass, field
from typing import Any

from alice.tools import going_on, until, why
from alice.tools.base import ToolContext, ToolError, ToolResult

LOOK = 12.0  # s after which the model sees how far it is
LONG = 6.0  # s, by a guess: a call that takes longer is shown on the way too
NAMED = 1.0  # s for a thing that has yet to come and be found
AHEAD = 2.5  # s before the end the next steps are asked for: about what an answer takes
WAITS = 8.0  # s for next steps that were announced
TIMES = 10000
STILL = 3  # rounds in a row in which nothing on the screen changed: it does nothing any more
CHECKS = 0.3  # s between two looks for what a repeat is to go on until


@dataclass
class Repeat:
    times: int = 1
    until: str = ""
    text: str = ""


@dataclass
class Job:
    steps: list[Any]
    expect: str = ""
    again: Repeat = field(default_factory=Repeat)
    screen: Any = None  # (the monitor its points are of, its number); None: the one she is on when it begins

    def seconds(self) -> float:
        """About how long one round takes."""
        out = 0.0
        for s in self.steps:
            if not isinstance(s, dict):
                continue
            out += NAMED * bool(s.get("on") and not s.get("points")) + NAMED * bool(s.get("see"))
            do, n = str(s.get("do") or ""), max(1, int(s.get("times") or 1))
            out += n * (float(s["seconds"]) if s.get("seconds") else 0.03 * len(str(s.get("text") or "")) + 0.2 if do == "type" else
                        0.07 * len(str(s.get("keys") or "").split()) if do == "key" else 0.5 if do in ("drag", "wait") else 0.2 * max(1, len(s.get("points") or [])))
        return out


def read_repeat(raw: Any) -> Repeat:
    if raw is None or raw == {}:
        return Repeat()
    if isinstance(raw, (int, float)) and not isinstance(raw, bool):
        raw = {"times": raw}
    if not isinstance(raw, dict):
        raise ToolError("repeat is an object: {times: 5} or {until: 'gone', text: 'Yükleniyor'}")
    kind, text = str(raw.get("until") or "").strip().lower(), " ".join(str(raw.get("text") or "").split())
    if kind and (kind not in (until.THERE, until.GONE) or not text):
        raise ToolError("repeat until is 'there' or 'gone', with the name of the thing in text")
    from alice.tools.hands import _number

    return Repeat(int(_number(raw.get("times") or (TIMES if kind else 1), "times", 1, TIMES)), kind, text)


class Stretch(going_on.Going):
    def __init__(self, hands: Any, ctx: ToolContext):
        super().__init__(ctx, "alice-works")
        self.hands, self.jobs = hands, []  # type: ignore[var-annotated]
        self.n = self.round = self.rounds = 0  # the job, which round of it, and all rounds together
        self.last: ToolResult | None = None
        self.notes: list[str] = []
        self.told = False  # the model knows how it ended
        self.before: Any = None

    def add(self, job: Job, more: bool) -> bool:
        """False: it has ended meanwhile."""
        with self.changed:
            if self.over.is_set() or self.dropped:
                return False
            self.jobs.append(job)
            self.more = more
            self.changed.notify_all()
        return True

    def left(self) -> float:
        """About how many seconds of work there are still."""
        jobs = self.jobs[self.n:]
        return sum(j.seconds() * (j.again.times - (self.round if not i else 0)) for i, j in enumerate(jobs))

    def work(self) -> None:
        while (job := self._next()) is not None:
            self._all_of(job)
            self.n += 1
            self.round = 0

    def _next(self) -> Job | None:
        end = time.monotonic() + WAITS
        while True:
            with self.changed:
                if self.dropped or len(self.jobs) <= self.n and (not self.more or time.monotonic() > end):
                    self.over.set()  # under the lock: steps that come now begin a new one
                    return None
                if len(self.jobs) > self.n:
                    return self.jobs[self.n]
                self.changed.wait(0.05)
            if self.ctx.cancelled():
                raise why.Failed("the user stopped ALICE", why.STOPPED)

    def _all_of(self, job: Job) -> None:
        from alice.tools import hands

        screen, monitor = job.screen or hands.the_screen()
        again, finder, looked, idle = job.again, None, 0.0, 0
        if again.until:
            finder = until.Finder(again.text, screen)
        before = hands.picture(monitor) if again.times > 1 else None
        while self.round < again.times and not self.dropped:
            last = self.round + 1 == again.times and not again.until
            plan = hands.read_plan(job.steps, screen)
            self.last = self.hands._run(self.ctx, plan, screen, monitor, judge=last, expect=job.expect, again=again.times > 1)
            self.round += 1
            self.rounds += 1
            if finder is not None and time.monotonic() - looked >= CHECKS:
                looked, found = time.monotonic(), finder()
                if found is not None and bool(found) == (again.until == until.THERE):
                    self.notes.append(f'"{again.text[:60]}" is {again.until}: it was enough after {self.round} times')
                    return
            if before is not None and not last:
                now = hands.picture(monitor)
                idle = 0 if now is None or now.size != before.size or hands.differences(before, now) else idle + 1
                before = now
                if idle >= STILL and again.until:
                    raise why.Failed(f"NOT RUN any further: the last {STILL} rounds changed nothing on the screen ({self.round} were done). Look at the newest "
                                     "picture.", why.TOO_EARLY)
        if again.until and not self.dropped:
            raise why.Failed(f'NOT RUN any further: {self.round} rounds were done, and "{again.text[:60]}" is still not {again.until}.', why.TOO_EARLY)

    # ------------------------------------------------------------------ what the model is told
    def answer(self) -> ToolResult:
        end = time.monotonic() + LOOK
        while not self.over.wait(0.03) and time.monotonic() < end:
            if self.more and self.left() <= AHEAD:
                break
        done = f"{self.rounds} rounds are done" if self.rounds > 1 or self.jobs[-1].again.times > 1 else ""
        if self.over.is_set():
            self.told = True
            self.thread.join(2.0)
            if self.error is not None:
                if done and isinstance(self.error, ToolError):
                    self.error.args = (f"{self.error} ({done})",)
                raise self.error
            res = self.last or ToolResult("nothing was done")
            res.text = "\n".join([*([f"done: {done}"] if done else []), *self.notes, res.text])
            return res
        from alice.reflex.verify import unverified

        self.ctx.state["last_outcome"] = unverified("click", "it is still being done")
        if self.more and self.left() <= AHEAD:
            return ToolResult(f"GOING ON: these steps are nearly done{'; ' + done if done else ''}. Send the next ones now, they follow without a pause.")
        return ToolResult(f"GOING ON: it is still being done{'; ' + done if done else ''}. The picture shows how far it is. To let it go on, call hands without "
                          "steps. To change it, send other steps with instead = true. It is not finished: don't say that it is.")


def now(ctx: Any) -> Stretch | None:
    it = going_on.now(ctx)
    return it if isinstance(it, Stretch) else None


def ended(ctx: Any) -> Stretch | None:
    """One that came to its end between two calls: the model has not heard yet how."""
    state = getattr(ctx, "state", None)
    it = state.get(going_on.KEY) if isinstance(state, dict) else None
    return it if isinstance(it, Stretch) and it.over.is_set() and not it.told and not it.dropped else None


def go(hands: Any, ctx: ToolContext, live: Stretch | None, job: Job, more: bool, instead: bool) -> ToolResult:
    if live is not None and instead:
        live.end(drop=True)
        live = None
    if live is None or not live.add(job, more):
        if (before := ended(ctx)) is not None and before.error is not None:
            return before.answer()  # it went wrong, and these steps were written without knowing it
        going_on.let_it_end(ctx)
        live = Stretch(hands, ctx)
        live.add(job, more)
        live.begin()
    return live.answer()
