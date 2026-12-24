"""pyautogui's mouse as ALICE's callers use it, moved by her own hand; what the hand can't do goes to the user's real mouse
where that is allowed, one input at a time."""

from __future__ import annotations

import time
from contextlib import contextmanager
from typing import Any, Callable, Iterator

from alice.modes.own import NotOwn, real

# What pyautogui sends with the user's own mouse and keyboard and `OwnPointer` has no way of its own for
SENDS = frozenset({"moveRel", "move", "dragRel", "drag", "tripleClick", "vscroll", "write", "typewrite", "press", "keyDown", "keyUp", "hotkey", "hold"})
STEP = 0.012  # s between two places of a move that takes time


def refuse(why: str) -> Exception:
    from alice.modes.policy import BackgroundRefusalError

    return BackgroundRefusalError("hands", "input", f"{why}. In Background mode ALICE never uses the user's own mouse and keyboard; ask the user to "
                                                    "switch this task to Drive mode for this step.")


@contextmanager
def borrowed(hand: Any, why: NotOwn, keyboard: bool = False) -> Iterator[None]:
    """One input with the user's real mouse and keyboard, or the refusal. The keys go to the window ALICE works in, and the user
    gets their window and their pointer's place back."""
    if hand.borrow is None:
        raise refuse(str(why))
    with real(), hand.borrow():
        if why.system:
            yield
            return
        with hand.lent(keyboard):
            from alice.tools.computer import key_down

            ups = [key_down(k) for k in hand.held_now()]  # held on her keyboard, so on the real one for this input
            try:
                yield
            finally:
                for up in reversed(ups):
                    up()


class OwnPointer:
    own = True  # what sends to the system without pyautogui asks for this first (alice/tools/mouse.py)

    def __init__(self, hand: Any, pg: Any):
        self._hand, self._pg = hand, pg
        self._way: list[tuple[int, int]] = []  # of a drag, for the real mouse to do again if it has to take over
        self._lent: Any = None  # the rest of this drag is the real mouse's

    def __getattr__(self, name: str) -> Any:
        if name in SENDS and getattr(self._hand, "only_hers", False):
            raise refuse(f"ALICE's own hand has no '{name}'")
        return getattr(self._pg, name)

    def _do(self, own: Callable[[], Any], other: Callable[[], Any]) -> Any:
        try:
            return own()
        except NotOwn as e:
            if self._hand.whole:
                raise
            with borrowed(self._hand, e):
                return other()

    def position(self, *_a: Any) -> Any:
        return self._hand.at or self._pg.position()

    # ------------------------------------------------------------------ mouse
    def _to(self, x: Any, y: Any) -> tuple[int, int]:
        at = self.position()
        return int(at[0] if x is None else x), int(at[1] if y is None else y)

    def _glide(self, x: int, y: int, duration: float) -> None:
        x0, y0 = self.position()
        steps = max(1, round(duration / STEP))
        for n in range(1, steps + 1):
            self._hand.move(round(x0 + (x - x0) * n / steps), round(y0 + (y - y0) * n / steps))
            if steps > 1:
                time.sleep(STEP)

    def moveTo(self, x: Any = None, y: Any = None, duration: float = 0.0, *_a: Any, **kw: Any) -> None:
        x, y = self._to(x, y)
        self._do(lambda: self._glide(x, y, duration), lambda: self._pg.moveTo(x, y, duration=duration, **kw))

    def click(self, x: Any = None, y: Any = None, clicks: int = 1, interval: float = 0.0, button: str = "left", *_a: Any, **kw: Any) -> None:
        x, y = self._to(x, y)
        button = {"primary": "left", "secondary": "right"}.get(button, button)
        self._do(lambda: self._hand.click(x, y, button, clicks, interval),
                 lambda: self._pg.click(x, y, clicks=clicks, interval=interval, button=button, **kw))

    def doubleClick(self, x: Any = None, y: Any = None, interval: float = 0.0, button: str = "left", **kw: Any) -> None:
        self.click(x, y, 2, interval, button, **kw)

    def rightClick(self, x: Any = None, y: Any = None, **kw: Any) -> None:
        self.click(x, y, 1, 0.0, "right", **kw)

    def middleClick(self, x: Any = None, y: Any = None, **kw: Any) -> None:
        self.click(x, y, 1, 0.0, "middle", **kw)

    def scroll(self, clicks: Any, x: Any = None, y: Any = None, *_a: Any, **kw: Any) -> None:
        self._wheel(clicks, x, y, False, kw)

    def hscroll(self, clicks: Any, x: Any = None, y: Any = None, *_a: Any, **kw: Any) -> None:
        self._wheel(clicks, x, y, True, kw)

    def _wheel(self, clicks: Any, x: Any, y: Any, sideways: bool, kw: dict[str, Any]) -> None:
        x, y = self._to(x, y)
        turn = self._pg.hscroll if sideways else self._pg.scroll
        self._do(lambda: self._hand.scroll(int(clicks), x, y, sideways), lambda: (self._pg.moveTo(x, y, _pause=False), turn(clicks, **kw)))

    # ------------------------------------------------------------------ a drag: down, on, up
    def mouseDown(self, x: Any = None, y: Any = None, button: str = "left", *_a: Any, **_kw: Any) -> None:
        x, y = self._to(x, y)
        self._way = [(x, y)]
        try:
            self._hand.mouse_down(x, y, button)
        except NotOwn as e:
            self._lend(e, button)

    def _lend(self, why: NotOwn, button: str) -> None:
        """The real mouse takes the drag over from where it began."""
        self._hand.rest()
        if self._hand.whole:
            raise why
        self._lent = borrowed(self._hand, why)
        try:
            self._lent.__enter__()
        except BaseException:
            self._lent = None
            raise
        self._pg.moveTo(*self._way[0], _pause=False)
        self._pg.mouseDown(button=button, _pause=False)
        time.sleep(0.05)  # drag and drop needs to notice the press before it moves
        for p in self._way[1:]:
            self._pg.dragTo(*p, button=button, mouseDownUp=False, _pause=False)
            time.sleep(0.005)

    def dragTo(self, x: Any = None, y: Any = None, duration: float = 0.0, *_a: Any, button: str = "left", mouseDownUp: bool = True, **_kw: Any) -> None:
        x, y = self._to(x, y)
        if mouseDownUp:
            self.mouseDown(button=button)
        try:
            x0, y0 = self._way[-1] if self._way else self.position()
            steps = max(1, round(duration / STEP))
            for n in range(1, steps + 1):
                p = round(x0 + (x - x0) * n / steps), round(y0 + (y - y0) * n / steps)
                self._way.append(p)
                if self._lent is not None:
                    self._pg.dragTo(*p, button=button, mouseDownUp=False, _pause=False)
                    self._hand._moved(*p)
                else:
                    try:
                        self._hand.move(*p)
                    except NotOwn as e:
                        self._lend(e, button)
                if steps > 1:
                    time.sleep(STEP)
        finally:
            if mouseDownUp:
                self.mouseUp(button=button)

    def mouseUp(self, x: Any = None, y: Any = None, button: str = "left", *_a: Any, **_kw: Any) -> None:
        if self._lent is None:
            try:
                self._hand.mouse_up()
                return
            except NotOwn as e:
                self._lend(e, button)
        self.over(button)

    def over(self, button: str = "left") -> None:
        """The real mouse gives back what it was lent, if the drag did not end by itself."""
        if self._lent is None:
            return
        lent, self._lent = self._lent, None
        try:
            self._pg.mouseUp(button=button, _pause=False)
        finally:
            lent.__exit__(None, None, None)
