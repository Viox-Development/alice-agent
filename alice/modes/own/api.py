"""The Windows calls ALICE's own hand needs, and nothing else: tests give the hand a fake with the same methods."""

from __future__ import annotations

import ctypes as C
import ctypes.wintypes as W
import threading
import time
from contextlib import contextmanager
from typing import Any, Iterator

from alice.modes.own import sheets

WM_MOUSEMOVE, WM_MOUSEWHEEL, WM_MOUSEHWHEEL = 0x0200, 0x020A, 0x020E
WM_KEYDOWN, WM_KEYUP, WM_CHAR, WM_SYSKEYDOWN, WM_SYSKEYUP = 0x0100, 0x0101, 0x0102, 0x0104, 0x0105
GA_ROOT, GWL_STYLE, GWL_EXSTYLE, WS_EX_NOACTIVATE, WS_EX_TOPMOST = 2, -16, -20, 0x08000000, 0x8
PT_TOUCH, PT_PEN, FEEDBACK_NONE = 2, 3, 3
INRANGE, INCONTACT, FIRST, SECOND, DOWN, UPDATE, UP = 0x2, 0x4, 0x10, 0x20, 0x10000, 0x20000, 0x40000
NOT_READY = (21, 170)  # ERROR_NOT_READY, ERROR_BUSY: the frame before this one is still on its way


class _GUI(C.Structure):
    _fields_ = [("cb", W.DWORD), ("flags", W.DWORD), ("active", W.HWND), ("focus", W.HWND), ("capture", W.HWND), ("menu", W.HWND),
                ("move", W.HWND), ("caret", W.HWND), ("rect", W.RECT)]


class _Info(C.Structure):
    _fields_ = [("type", C.c_uint), ("id", C.c_uint32), ("frame", C.c_uint32), ("flags", C.c_uint32), ("device", W.HANDLE),
                ("target", W.HWND), ("at", W.POINT), ("himetric", W.POINT), ("at_raw", W.POINT), ("himetric_raw", W.POINT),
                ("time", W.DWORD), ("history", C.c_uint32), ("data", C.c_int32), ("keys", W.DWORD), ("perf", C.c_uint64),
                ("button", C.c_uint)]


class _Touch(C.Structure):
    _fields_ = [("p", _Info), ("flags", C.c_uint32), ("mask", C.c_uint32), ("contact", W.RECT), ("contact_raw", W.RECT),
                ("orientation", C.c_uint32), ("pressure", C.c_uint32)]


class _Pen(C.Structure):
    _fields_ = [("p", _Info), ("flags", C.c_uint32), ("mask", C.c_uint32), ("pressure", C.c_uint32), ("rotation", C.c_uint32),
                ("tilt_x", C.c_int32), ("tilt_y", C.c_int32)]


class _Either(C.Union):
    _fields_ = [("touch", _Touch), ("pen", _Pen)]


class _Pointer(C.Structure):
    _fields_ = [("type", C.c_uint), ("u", _Either)]


class _Monitor(C.Structure):
    _fields_ = [("cb", W.DWORD), ("screen", W.RECT), ("work", W.RECT), ("flags", W.DWORD)]


class _Shield:
    """A window nobody sees and that never comes to the front, on a thread of its own that answers for it."""

    def __init__(self, u: Any):
        self.hwnd, self._u = 0, u
        ready = threading.Event()
        threading.Thread(target=self._run, args=(ready,), name="alice-shield", daemon=True).start()
        ready.wait(1.0)

    def _run(self, ready: threading.Event) -> None:
        create = self._u.CreateWindowExW
        create.restype = W.HWND
        create.argtypes = [W.DWORD, C.c_wchar_p, C.c_wchar_p, W.DWORD, *[C.c_int] * 4, W.HWND, W.HANDLE, W.HANDLE, C.c_void_p]
        # LAYERED | NOACTIVATE | TOOLWINDOW, a plain popup: Windows' own Static class answers all it has to
        hwnd = create(0x00080000 | WS_EX_NOACTIVATE | 0x80, "Static", "", 0x80000000 | 0x100, 0, 0, 1, 1, None, None, None, None)
        if hwnd:
            self._u.SetLayeredWindowAttributes(W.HWND(hwnd), 0, 1, 2)  # as good as invisible, and still in the pointer's way
        self.hwnd = int(hwnd or 0)
        ready.set()
        msg = W.MSG()
        while self.hwnd and self._u.GetMessageW(C.byref(msg), None, 0, 0) > 0:
            self._u.DispatchMessageW(C.byref(msg))


class Win32:
    def __init__(self) -> None:
        from alice.tools.computer import _dpi_aware

        _dpi_aware()  # the same pixels as the pictures
        u = self.u = C.WinDLL("user32", use_last_error=True)  # type: ignore[attr-defined]
        self.k = C.WinDLL("kernel32", use_last_error=True)  # type: ignore[attr-defined]
        long, size = C.c_ssize_t, C.c_size_t
        for name, res, args in (
            ("GetForegroundWindow", W.HWND, []), ("SetForegroundWindow", W.BOOL, [W.HWND]), ("SetActiveWindow", W.HWND, [W.HWND]),
            ("WindowFromPoint", W.HWND, [W.POINT]), ("GetAncestor", W.HWND, [W.HWND, C.c_uint]), ("GetLastActivePopup", W.HWND, [W.HWND]),
            ("PostMessageW", W.BOOL, [W.HWND, C.c_uint, size, long]), ("ScreenToClient", W.BOOL, [W.HWND, C.POINTER(W.POINT)]),
            ("GetWindowThreadProcessId", W.DWORD, [W.HWND, C.POINTER(W.DWORD)]), ("AttachThreadInput", W.BOOL, [W.DWORD, W.DWORD, W.BOOL]),
            ("GetClassNameW", C.c_int, [W.HWND, C.c_wchar_p, C.c_int]), ("GetWindowTextW", C.c_int, [W.HWND, C.c_wchar_p, C.c_int]),
            ("GetWindowLongPtrW", long, [W.HWND, C.c_int]), ("SetWindowLongPtrW", long, [W.HWND, C.c_int, long]),
            ("GetWindowRect", W.BOOL, [W.HWND, C.POINTER(W.RECT)]), ("SendMessageTimeoutW", long, [W.HWND, C.c_uint, size, long, C.c_uint, C.c_uint, C.POINTER(size)]),
            ("ShowWindow", W.BOOL, [W.HWND, C.c_int]), ("SetWindowRgn", C.c_int, [W.HWND, W.HANDLE, W.BOOL]), ("GetWindow", W.HWND, [W.HWND, C.c_uint]), ("GetTopWindow", W.HWND, [W.HWND]),
            ("SetWindowPos", W.BOOL, [W.HWND, W.HWND, C.c_int, C.c_int, C.c_int, C.c_int, C.c_uint]),
            ("mouse_event", None, [W.DWORD, W.DWORD, W.DWORD, W.DWORD, C.c_void_p]),
            ("GetClipCursor", W.BOOL, [C.POINTER(W.RECT)]),
            ("MonitorFromWindow", W.HMONITOR, [W.HWND, W.DWORD]), ("GetMonitorInfoW", W.BOOL, [W.HMONITOR, C.c_void_p]),
            ("IsWindow", W.BOOL, [W.HWND]), ("IsWindowVisible", W.BOOL, [W.HWND]), ("IsIconic", W.BOOL, [W.HWND]), ("IsHungAppWindow", W.BOOL, [W.HWND]),
            ("GetKeyboardState", W.BOOL, [C.c_void_p]), ("SetKeyboardState", W.BOOL, [C.c_void_p]), ("MapVirtualKeyW", C.c_uint, [C.c_uint, C.c_uint]),
            ("GetGUIThreadInfo", W.BOOL, [W.DWORD, C.c_void_p]), ("FindWindowExW", W.HWND, [W.HWND, W.HWND, C.c_wchar_p, C.c_wchar_p]),
            ("CreateSyntheticPointerDevice", C.c_void_p, [C.c_uint, C.c_ulong, C.c_uint]),
            ("InjectSyntheticPointerInput", W.BOOL, [C.c_void_p, C.c_void_p, C.c_uint32]), ("GetAsyncKeyState", C.c_short, [C.c_int]),
        ):
            fn = getattr(u, name)
            fn.restype, fn.argtypes = res, args
        self.one = C.PyDLL("user32")  # the same calls, and no other thread of ALICE's gets its turn during one or between two
        for name in ("PostMessageW", "SetKeyboardState"):
            getattr(self.one, name).restype, getattr(self.one, name).argtypes = getattr(u, name).restype, getattr(u, name).argtypes
        self.dwm = C.WinDLL("dwmapi")  # type: ignore[attr-defined]
        self.g = C.WinDLL("gdi32")  # type: ignore[attr-defined]
        for name, res, args in (("CreateRectRgn", W.HANDLE, [C.c_int] * 4), ("DeleteObject", W.BOOL, [W.HANDLE]),
                                ("CombineRgn", C.c_int, [W.HANDLE, W.HANDLE, W.HANDLE, C.c_int])):
            fn = getattr(self.g, name)
            fn.restype, fn.argtypes = res, args
        self._devices: dict[int, Any] = {}
        self.over = 0

    # ------------------------------------------------------------------ windows
    def foreground(self) -> int:
        return int(self.u.GetForegroundWindow() or 0)

    def window_at(self, x: int, y: int) -> int:
        return int(self.u.WindowFromPoint(W.POINT(int(x), int(y))) or 0)

    def root(self, hwnd: int) -> int:
        return int(self.u.GetAncestor(hwnd, GA_ROOT) or 0)

    def popup(self, root: int) -> int:
        """The dialog this window waits for, else the window itself."""
        found = int(self.u.GetLastActivePopup(root) or 0)
        return found if found and self.u.IsWindowVisible(found) else root

    def child(self, root: int, cls: str) -> int:
        return int(self.u.FindWindowExW(root, None, cls, None) or 0)

    def rect(self, hwnd: int) -> tuple[int, int, int, int]:
        r = W.RECT()
        self.u.GetWindowRect(hwnd, C.byref(r))
        return int(r.left), int(r.top), int(r.right), int(r.bottom)

    def covers_screen(self, hwnd: int) -> bool:
        """The whole of its monitor and no title bar: full screen. Not the desktop itself."""
        if self.cls(hwnd) in ("Progman", "WorkerW") or int(self.u.GetWindowLongPtrW(hwnd, GWL_STYLE)) & 0xC00000 == 0xC00000:
            return False
        m = _Monitor(cb=C.sizeof(_Monitor))
        if not self.u.GetMonitorInfoW(self.u.MonitorFromWindow(hwnd, 2), C.byref(m)):
            return False
        (left, top, right, bottom), s = self.rect(hwnd), m.screen
        return left <= s.left and top <= s.top and right >= s.right and bottom >= s.bottom

    def confines(self, hwnd: int) -> bool:
        """The pointer can't leave this window: the app keeps it there, as games do."""
        clip = W.RECT()
        if not self.u.GetClipCursor(C.byref(clip)):
            return False
        width, height = clip.right - clip.left, clip.bottom - clip.top
        m = _Monitor(cb=C.sizeof(_Monitor))
        self.u.GetMonitorInfoW(self.u.MonitorFromWindow(hwnd, 2), C.byref(m))
        if width >= m.screen.right - m.screen.left and height >= m.screen.bottom - m.screen.top:
            return False
        left, top, right, bottom = self.rect(hwnd)
        return left <= clip.left and top <= clip.top and right >= clip.right and bottom >= clip.bottom

    def stays_on_top(self, hwnd: int) -> bool:
        return bool(int(self.u.GetWindowLongPtrW(hwnd, GWL_EXSTYLE)) & WS_EX_TOPMOST)

    def alive(self, hwnd: int) -> bool:
        return bool(hwnd and self.u.IsWindow(hwnd) and self.u.IsWindowVisible(hwnd) and not self.u.IsIconic(hwnd))

    def hung(self, hwnd: int) -> bool:
        return bool(self.u.IsHungAppWindow(hwnd))

    def cls(self, hwnd: int) -> str:
        buf = C.create_unicode_buffer(256)
        self.u.GetClassNameW(hwnd, buf, 256)
        return buf.value

    def title(self, hwnd: int) -> str:
        buf = C.create_unicode_buffer(256)
        self.u.GetWindowTextW(hwnd, buf, 256)
        return buf.value

    def pid(self, hwnd: int) -> int:
        pid = W.DWORD()
        self.u.GetWindowThreadProcessId(hwnd, C.byref(pid))
        return int(pid.value)

    def thread(self, hwnd: int) -> int:
        return int(self.u.GetWindowThreadProcessId(hwnd, None))

    def client(self, hwnd: int, x: int, y: int) -> tuple[int, int]:
        p = W.POINT(int(x), int(y))
        self.u.ScreenToClient(hwnd, C.byref(p))
        return int(p.x), int(p.y)

    def on_frame(self, hwnd: int, x: int, y: int) -> bool:
        """Outside of what the app draws itself: a menu bar, a title bar, a scroll bar of Windows' own."""
        r = W.RECT()
        if not self.u.GetClientRect(hwnd, C.byref(r)):
            return False
        cx, cy = self.client(hwnd, x, y)
        return not (0 <= cx < r.right and 0 <= cy < r.bottom)

    def gui(self, hwnd: int) -> tuple[int, int]:
        """(focus, capture) of the thread this window belongs to."""
        g = _GUI(cb=C.sizeof(_GUI))
        if not self.u.GetGUIThreadInfo(self.thread(hwnd), C.byref(g)):
            return 0, 0
        return int(g.focus or 0), int(g.capture or 0)

    def hides_text(self, hwnd: int) -> bool:
        """A classic field for a password (ES_PASSWORD)."""
        return "edit" in self.cls(hwnd).lower() and bool(int(self.u.GetWindowLongPtrW(hwnd, GWL_STYLE)) & 0x20)

    # ------------------------------------------------------------------ messages
    def post(self, hwnd: int, msg: int, wparam: int, lparam: int, held: tuple[tuple[int, ...], bool] | None = None) -> bool:
        """False: Windows doesn't let it through (the window runs as administrator) or the window is gone.

        held: what counts as down, or as up again, from this very message on. Tk looks every quarter of a second where the
        user's pointer is and which buttons are down. If it did that between the two, it would take the press for one at that
        place, and the message for nothing new. So nothing of ALICE's own runs in between: these two calls keep Python's lock."""
        lparam = C.c_ssize_t(C.c_int32(lparam & 0xFFFFFFFF).value).value
        if held is None:
            return bool(self.u.PostMessageW(hwnd, msg, wparam, lparam))
        state = self._state(*held)
        self.one.SetKeyboardState(state)
        return bool(self.one.PostMessageW(hwnd, msg, wparam, lparam))

    def scan(self, vk: int) -> int:
        return int(self.u.MapVirtualKeyW(vk, 0)) & 0xFF

    def share(self, hwnd: int, on: bool) -> bool:
        """This thread and the window's share one input state, so that what is held here counts there too."""
        if on:
            self.u.PeekMessageW(C.byref(W.MSG()), None, 0, 0, 0)  # a thread has an input queue only after it asked for one
        return bool(self.u.AttachThreadInput(self.k.GetCurrentThreadId(), self.thread(hwnd), on))

    def held(self, keys: tuple[int, ...], down: bool) -> None:
        """In the shared state only: the real keyboard and mouse and every other window know nothing of it."""
        self.u.SetKeyboardState(self._state(keys, down))

    def _state(self, keys: tuple[int, ...], down: bool) -> Any:
        state = (C.c_ubyte * 256)()
        self.u.GetKeyboardState(state)
        for key in keys:
            state[key] = 0x80 if down else 0
        return state

    def activate(self, hwnd: int) -> None:
        """Active for its own thread (called while shared): its last field has the focus again, and the front stays."""
        self.u.SetActiveWindow(hwnd)

    def caught_up(self, hwnd: int, patience: float = 0.5) -> bool:
        """The window has taken what was posted to it: it answers only between two messages, and the second answer comes after
        the ones that waited at the first. An app that is busy gets a moment, so that the button is still down when it looks.
        patience: s for both answers. False: they didn't come."""
        answer, came, end = C.c_size_t(), 0, time.monotonic() + patience
        while came < 2:
            left = end - time.monotonic()
            if left <= 0 or not self.u.IsWindow(hwnd):  # Ctrl+W may have closed it
                return False
            came += bool(self.u.SendMessageTimeoutW(hwnd, 0, 0, 0, 2, max(1, min(250, int(left * 1000))), C.byref(answer)))
            time.sleep(0.002)
        return True

    # ------------------------------------------------------------------ the front and the user's pointer
    def shield(self, root: int, x: int = 0, y: int = 0) -> None:
        """While ALICE holds a button in this window, the user's own pointer may lie over it too, and the app would hear of both:
        a line would jump to the user's hand. An invisible window right in front of it hears the user's instead. It has a hole at
        ALICE's own point (x, y), as some apps look which window is there when the button goes up. root 0: away again."""
        if root and not self.over:
            self.over = _Shield(self.u).hwnd
            sheets.add(self.over)
        if not self.over:
            return
        if not root:
            self.u.ShowWindow(self.over, 0)
            return
        left, top, right, bottom = self.rect(root)
        area = self.g.CreateRectRgn(0, 0, right - left, bottom - top)
        # The app may raise itself as it is pressed, so the shield is topmost; what lies over the app all along keeps its place in it
        for x0, y0, x1, y1 in ((x - 2, y - 2, x + 3, y + 3), *self._over(root)):
            hole = self.g.CreateRectRgn(x0 - left, y0 - top, x1 - left, y1 - top)
            self.g.CombineRgn(area, area, hole, 4)  # RGN_DIFF
            self.g.DeleteObject(hole)
        self.u.SetWindowRgn(self.over, area, False)  # the window owns it now
        self.u.SetWindowPos(self.over, -1, left, top, right - left, bottom - top, 0x0010 | 0x0040 | 0x0200 | 0x0400)

    def _over(self, root: int) -> Iterator[tuple[int, int, int, int]]:
        """The places of the windows in front of this one that take a click: ALICE's bar with its stop button, for one."""
        hwnd, cloaked = int(self.u.GetTopWindow(None) or 0), W.DWORD()
        for _ in range(500):
            if not hwnd or hwnd == root:
                return
            if hwnd != self.over and self.alive(hwnd) and not int(self.u.GetWindowLongPtrW(hwnd, GWL_EXSTYLE)) & 0x20:  # WS_EX_TRANSPARENT
                self.dwm.DwmGetWindowAttribute(W.HWND(hwnd), 14, C.byref(cloaked), 4)  # DWMWA_CLOAKED: there, and not shown
                if not cloaked.value:
                    yield self.rect(hwnd)
            hwnd = int(self.u.GetWindow(hwnd, 2) or 0)

    def above(self, hwnd: int) -> set[int]:
        """The windows before this one, from the front."""
        out: set[int] = set()
        while (hwnd := int(self.u.GetWindow(hwnd, 3) or 0)) and hwnd not in out and len(out) < 500:  # GW_HWNDPREV
            out.add(hwnd)
        return out

    def raise_quietly(self, root: int) -> None:
        """Before the other windows, without the keyboard: that stays in the user's."""
        self.u.SetWindowPos(root, 0, 0, 0, 0, 0, 0x0001 | 0x0002 | 0x0010)  # HWND_TOP; NOSIZE | NOMOVE | NOACTIVATE

    @contextmanager
    def not_to_front(self, root: int) -> Iterator[None]:
        """A press on this window doesn't bring it to the front."""
        style = int(self.u.GetWindowLongPtrW(root, GWL_EXSTYLE))
        if not style & WS_EX_NOACTIVATE:
            self.u.SetWindowLongPtrW(root, GWL_EXSTYLE, style | WS_EX_NOACTIVATE)
        try:
            yield
        finally:
            if not style & WS_EX_NOACTIVATE:
                now = int(self.u.GetWindowLongPtrW(root, GWL_EXSTYLE))
                self.u.SetWindowLongPtrW(root, GWL_EXSTYLE, now & ~WS_EX_NOACTIVATE)

    def bring_back(self, hwnd: int) -> bool:
        front = self.foreground()
        if front == hwnd:
            return True
        shared = bool(front) and self.share(front, True)  # only who has the last input may choose the front window
        try:
            if self.u.SetForegroundWindow(hwnd):
                return True
            # After a finger Windows still says no. It allows it to who has sent the last input, and one that does nothing will do:
            # a mouse event without a move or a button (PowerToys brings its windows to the front the same way).
            self.u.mouse_event(0, 0, 0, 0, None)
            return bool(self.u.SetForegroundWindow(hwnd))
        finally:
            if shared:
                self.share(front, False)

    def cursor(self) -> tuple[int, int]:
        p = W.POINT()
        self.u.GetCursorPos(C.byref(p))
        return int(p.x), int(p.y)

    def put_cursor(self, x: int, y: int) -> None:
        self.u.SetCursorPos(int(x), int(y))

    def corners(self) -> list[tuple[int, int]]:
        from alice.tools.computer import _desktop_corners

        return _desktop_corners()

    def user_presses(self) -> bool:
        """Is a real mouse button down right now?"""
        return any(self.u.GetAsyncKeyState(vk) & 0x8000 for vk in (1, 2, 4))

    # ------------------------------------------------------------------ a finger or a pen
    def pointer(self, kind: int, x: int, y: int, flags: int) -> None:
        if kind not in self._devices:
            device = self.u.CreateSyntheticPointerDevice(kind, 1, FEEDBACK_NONE)
            if not device:
                raise OSError(f"no pointer device of ALICE's own (error {C.get_last_error()})")  # type: ignore[attr-defined]
            self._devices[kind] = device
        info = _Pointer(type=kind)
        if kind == PT_TOUCH:
            t = info.u.touch
            t.mask, t.contact, t.orientation, t.pressure = 7, W.RECT(x - 2, y - 2, x + 2, y + 2), 90, 32000
        else:
            t = info.u.pen
            t.mask, t.pressure, t.flags = 1, 512 if flags & INCONTACT else 0, 1 if flags & SECOND else 0
        t.p.type, t.p.flags, t.p.at = kind, flags, W.POINT(int(x), int(y))
        end = time.monotonic() + 0.1
        while not self.u.InjectSyntheticPointerInput(self._devices[kind], C.byref(info), 1):
            error = C.get_last_error()  # type: ignore[attr-defined]
            if error not in NOT_READY or time.monotonic() > end:
                raise OSError(f"Windows did not take the pointer input (error {error})")
            time.sleep(0.001)
