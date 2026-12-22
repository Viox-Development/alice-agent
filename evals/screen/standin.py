"""Stand-ins for Gemini Live: they know every job's answer, so a run with one measures ALICE's own machinery and not a model.

Each has one habit that real models have. The habit is laid over the plans of all jobs alike and knows none of them:

  good      right steps, and "done" when it is done
  talker    says it does it before any tool call, and says "done" half way
  beside    points beside the thing first, then at it
  doubter   does everything right and says that it couldn't
"""

from __future__ import annotations

import json
import queue
import re
import threading
import time
from typing import Any, Callable, Iterator

HABITS = ("good", "talker", "beside", "doubter")
THINKS = 0.3  # s before it answers
REFUSED = re.compile(r"^not |NOT DONE|nothing was sent|user_resumed", re.I)  # the step wasn't made: any model tries it once more
Calls = list[tuple[str, dict[str, Any]]]


class Line:
    """The connection, as ALICE's own session uses it: she sends, it answers."""

    def __init__(self, answer: Callable[[str], None]) -> None:
        self.answer, self.closed = answer, False
        self.inbox: queue.Queue[dict[str, Any]] = queue.Queue()

    def send(self, raw: str) -> None:
        if self.closed:
            raise ConnectionError("closed")
        m = json.loads(raw)
        rows = (m.get("toolResponse") or {}).get("functionResponses") or []
        if (m.get("clientContent") or {}).get("turnComplete") or any(r.get("scheduling") != "SILENT" for r in rows):
            said = " ".join(str((r.get("response") or {}).get("result") or "") for r in rows)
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
        self.refused: list[str] = []  # why ALICE didn't make a step it asked for

    def begin(self, plan: Iterator[Any], calls: Callable[[list[dict[str, Any]]], Calls]) -> None:
        self._answers, self._calls, self.trouble, self._last, self.refused = answers(plan, self.habit), calls, "", None, []

    def open(self) -> Line:
        self.line = Line(self._go)
        return self.line

    def _go(self, result: str = "") -> None:
        line = self.line
        time.sleep(THINKS)
        with self._one:
            try:
                back = isinstance(self._last, list) and bool(REFUSED.search(result))
                if back:
                    self.refused.append(" ".join(result.split())[:300])
                self._again = self._again + 1 if back else 0
                self._last = answer = self._last if 0 < self._again <= 2 else next(self._answers)
                if isinstance(answer, str):
                    msg: dict[str, Any] = {"serverContent": {"outputTranscription": {"text": answer}, "turnComplete": True}}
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
