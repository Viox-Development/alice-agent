"""How fast the pointer may go from corner to corner of a drawn line without the app losing any (#1748).

Windows keeps only the newest place of the pointer until the app asks for it, and an app asks once for each picture of the
screen. A pointer that stayed 10, 16 or 26 ms on every corner lost some all the same, because its clock and the screen's ran
past each other; only 40 ms was safe. Measured with 50 corners on a Windows desktop, in Paint, a Tk window and a page:

* moves sent as "don't put them together" all arrive in Paint and Tk, at 0.2 ms a corner. A browser puts them together itself;
* one corner for each picture of the screen, waited for and not guessed, all arrive in the three of them.

So a drawing begins with the first way, and takes the next one when the canvas shows that corners are missing (sketch.py).
"""

from __future__ import annotations

import sys
import time
from dataclasses import dataclass

A_FRAME = 1 / 60  # s, where the screen can't be asked


@dataclass(frozen=True)
class Pace:
    """How long on each corner: so many seconds, or until the screen was drawn so many times."""

    seconds: float = 0.0
    frames: int = 0
    every: bool = False  # Windows hands on every single move

    @property
    def sure(self) -> bool:
        """Nearly every app has looked by then: what is still missing isn't the pace's doing."""
        return self.frames > 0 or self.seconds >= 0.04

    def __str__(self) -> str:
        return f"{self.frames} frames a corner" if self.frames else f"{self.seconds * 1000:.1f} ms a corner"


WINDOWS = (Pace(0.0015, every=True), Pace(frames=1), Pace(frames=2), Pace(frames=4))
ELSEWHERE = tuple(Pace(s) for s in (0.010, 0.016, 0.026, 0.041, 0.066))


def paces() -> tuple[Pace, ...]:
    """From the fastest to the slowest."""
    return WINDOWS if sys.platform == "win32" else ELSEWHERE


def next_frame() -> None:
    """Come back when the screen has been drawn once more: 17 ms at 60 Hz, 7 ms at 144 Hz."""
    if sys.platform == "win32":
        import ctypes

        try:
            if ctypes.windll.dwmapi.DwmFlush() == 0:
                return
        except Exception:  # noqa: BLE001 - no compositor
            pass
    time.sleep(A_FRAME)


def every_move(x: int, y: int) -> None:
    """Windows: put the pointer there, and let the app hear of it even when the next move comes before it has looked."""
    if sys.platform != "win32":
        raise OSError("only on Windows")
    import ctypes
    import ctypes.wintypes as wintypes

    class MOUSEINPUT(ctypes.Structure):
        _fields_ = [("dx", wintypes.LONG), ("dy", wintypes.LONG), ("mouseData", wintypes.DWORD), ("dwFlags", wintypes.DWORD),
                    ("time", wintypes.DWORD), ("dwExtraInfo", ctypes.c_size_t)]

    class INPUT(ctypes.Structure):
        _fields_ = [("type", wintypes.DWORD), ("mi", MOUSEINPUT)]

    user32 = ctypes.windll.user32
    left, top, width, height = (user32.GetSystemMetrics(n) for n in (76, 77, 78, 79))  # all screens together
    move = 0x0001 | 0x2000 | 0x4000 | 0x8000  # MOVE, MOVE_NOCOALESCE, VIRTUALDESK, ABSOLUTE: 0-65535 over all screens
    event = INPUT(0, MOUSEINPUT(((x - left) * 65536 + 32768) // width, ((y - top) * 65536 + 32768) // height, 0, move, 0, 0))
    user32.SendInput(1, ctypes.byref(event), ctypes.sizeof(INPUT))
