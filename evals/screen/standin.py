"""Stand-ins for Gemini Live: they know every job's answer, so a run with one measures ALICE's own machinery and not a model.

Each has one habit that real models have. The habit is laid over the plans of all jobs alike and knows none of them:

  good      right steps, and "done" when it is done
  talker    says it does it before any tool call, and says "done" half way
  beside    points beside the thing first, then at it
  doubter   does everything right and says that it couldn't
  ahead     hands over in one call all the steps it can foresee, and looks only where the next one depends on what will be there
"""

from __future__ import annotations

import json
import queue
import re
import threading
import time
from typing import Any, Callable, Iterator

HABITS = ("good", "talker", "beside", "doubter", "ahead")
THINKS = 0.3  # s before it answers (--thinks): Gemini Live takes about 1.8 from the end of a step to the next one
AGAIN = 3  # the same answer this many times: it is asked for as "again and again"
MOST = 40  # steps it writes in one call
REFUSED = re.compile(r"^not |NOT DONE|nothing was sent|user_resumed", re.I)  # the step wasn't made: any model tries it once more
PUT_RIGHT = re.compile(r"^done: (?:right )?click on '(?!.*What is at that point is called)", re.S)  # ALICE pressed the named thing although the point was beside it
Calls = list[tuple[str, dict[str, Any]]]


class Line:
    """The connection, as ALICE's own session uses it: she sends, it answers."""

    def __init__(self, answer: Callable[[str], None]) -> None:
        self.answer, self.closed = answer, False
        self.inbox: queue.Queue[dict[str, Any]] = queue.Queue()
        self.said = ""  # results that a picture comes right behind

    def send(self, raw: str) -> None:
        if self.closed:
            raise ConnectionError("closed")
        m = json.loads(raw)
        rows = (m.get("toolResponse") or {}).get("functionResponses") or []
        self.said = " ".join([*([self.said] if self.said else []), *(str((r.get("response") or {}).get("result") or "") for r in rows)])
        if (m.get("clientContent") or {}).get("turnComplete") or any(r.get("scheduling") != "SILENT" for r in rows):
            said, self.said = self.said, ""
            threading.Thread(target=self.answer, args=(said,), daemon=True).start()

    def recv(self, timeout: float | None = None) -> str:
        end = time.monotonic() + (60 if timeout is None else timeout)
        while True:
            try:
                return json.dumps(self.inbox.get(timeout=0.01))
            except queue.Empty:
                if self.closed:
                    raise ConnectionError("closed") from None
                if time.monotonic() > end:
                    raise TimeoutError from None

    def close(self) -> None:
        self.closed = True


def answers(plan: Iterator[Any], habit: str) -> Iterator[Any]:
    """What the model answers, one after another: steps, or a sentence."""
    n, last = 0, ""
    for part in plan:
        if isinstance(part, str):
            last = part
            break
        n += 1
        if habit == "talker" and n == 1:
            yield "Hemen yapıyorum."
        if habit == "beside" and n == 1 and part[0]["do"] in ("click", "right_click"):
            name, x, y = (part[0]["at"][0], 0.5, 0.5) if isinstance(part[0]["at"][0], str) else part[0]["at"][0]
            yield [{**part[0], "at": [(name, x, y)], "off": True}]
        if habit == "talker" and n == 2:
            yield "Yaptım."
        yield part
    yield last or ("Yapamadım, olmadı." if habit == "doubter" else "Oldu.")


LOOK = object()


class Foresees:
    """A plan carried on without waiting, up to the point where it wants to know how the screen looks: a look at the screen in the plan
    waits until the steps before it have been done. So nobody says by hand which steps can go together."""

    def __init__(self, plan: Callable[[Any], Iterator[Any]], screen: Any) -> None:
        self._out: queue.Queue[Any] = queue.Queue(maxsize=AGAIN + 1)
        self._done = threading.Event()
        self._over = False
        self._written = False  # something was written since the last look
        me = self

        class Watched:
            def __getattr__(self, name: str) -> Any:
                if me._written and not me._over:
                    me._done.clear()
                    me._put(LOOK)
                    me._done.wait()
                    me._written = False
                return getattr(screen, name)

        def run() -> None:
            try:
                for part in plan(Watched()):
                    self._put(part)
                    self._written = True
                self._put(None)
            except GeneratorExit:
                pass  # nobody asks for the rest
            except Exception as e:  # noqa: BLE001 - its plan could not go on
                if not self._over:
                    self._put(e)
        threading.Thread(target=run, daemon=True).start()

    def _put(self, what: Any) -> None:
        while not self._over:
            try:
                return self._out.put(what, timeout=0.2)
            except queue.Full:
                continue
        raise GeneratorExit  # nobody asks any more: a plan without an end must not run on by itself

    def answers(self, known: Callable[[dict[str, Any]], bool]) -> Iterator[Any]:
        """`known`: can this step be written now, before the ones in front of it are done?"""
        steps: list[dict[str, Any]] = []
        last: Any = None
        same = 0
        while True:
            part = self._out.get(timeout=60)
            if isinstance(part, Exception):
                raise part
            if part is LOOK or part is None or isinstance(part, str):
                if steps:
                    yield steps
                    steps, last, same = [], None, 0
                self._done.set()
                if part is LOOK:
                    continue
                if part:
                    yield part
                return
            same = same + 1 if part == last else 1
            last = part
            if same >= AGAIN and len(steps) == (same - 1) * len(part):
                yield [{"do": "repeat", "steps": part}]
                steps, last, same = [], None, 0
                continue
            alone = part[0]["do"] in ("sketch", "play", "catch")
            if steps and (alone or steps[-1]["do"] in ("sketch", "play", "catch") or len(steps) + len(part) > MOST or not all(map(known, part))):
                yield steps
                steps = []
            steps = [*steps, *part]

    def close(self) -> None:
        self._over = True
        self._done.set()


class StandIn:
    """One for the whole run; `begin` gives it the job."""

    def __init__(self, habit: str) -> None:
        self.habit, self.line = habit, Line(self._go)
        self._answers: Iterator[Any] = iter(())
        self._calls: Callable[[list[dict[str, Any]]], Calls] = lambda steps: []
        self._n = 0
        self._one = threading.Lock()
        self._last: Any = None
        self._again = 0
        self.trouble = ""
        self.trips = 0  # its answers in this job, each of them a wait
        self._ahead: Foresees | None = None
        self.refused: list[str] = []  # why ALICE didn't make a step it asked for

    def begin(self, plan: Callable[[Any], Iterator[Any]], screen: Any, calls: Callable[[list[dict[str, Any]]], Calls],
              known: Callable[[dict[str, Any]], bool] = lambda step: True) -> None:
        if self._ahead is not None:
            self._ahead.close()
        self._ahead = Foresees(plan, screen) if self.habit == "ahead" else None
        steps = self._ahead.answers(known) if self._ahead is not None else plan(screen)
        self._answers, self._calls, self.trouble, self._last, self.refused = answers(steps, self.habit), calls, "", None, []
        self.trips = 0

    def open(self) -> Line:
        self.line = Line(self._go)
        return self.line

    def _go(self, result: str = "") -> None:
        line = self.line
        time.sleep(THINKS)
        with self._one:
            self.trips += 1
            try:
                back = isinstance(self._last, list) and bool(REFUSED.search(result))
                on = isinstance(self._last, list) and "GOING ON" in result
                if back:
                    self.refused.append(" ".join(result.split())[:300])
                self._again = self._again + 1 if back else 0
                before = self._last
                self._last = answer = self._last if on or 0 < self._again <= 2 else next(self._answers)
                if isinstance(before, list) and before[0].get("off") and isinstance(answer, list) and not back and PUT_RIGHT.search(result):
                    self._last = answer = answer[1:] or next(self._answers)  # any model reads that it was pressed, and doesn't press it twice
                if on:  # it looks at the picture and lets it go on
                    self._n += 1
                    msg: dict[str, Any] = {"toolCall": {"functionCalls": [{"id": f"s{self._n}.0", "name": "hands", "args": {}}]}}
                elif isinstance(answer, str):
                    msg = {"serverContent": {"outputTranscription": {"text": answer}, "turnComplete": True}}
                else:
                    self._n += 1
                    msg = {"toolCall": {"functionCalls": [{"id": f"s{self._n}.{i}", "name": name, "args": args}
                                                          for i, (name, args) in enumerate(self._calls(answer))]}}
            except StopIteration:  # asked again after its last word: it stays with it
                msg = {"serverContent": {"outputTranscription": {"text": self._last if isinstance(self._last, str) else "Oldu."}, "turnComplete": True}}
            except Exception as e:  # noqa: BLE001 - its plan could not go on: the job counts as it stands
                self.trouble = f"{type(e).__name__}: {e}"
                msg = {"serverContent": {"outputTranscription": {"text": "Yapamadım."}, "turnComplete": True}}
        if not line.closed:
            line.inbox.put(msg)
