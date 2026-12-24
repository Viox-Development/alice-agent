"""The X11 calls ALICE's own hand needs, and nothing else: tests give the hand a fake with the same methods.

XInput 2 lets a program add a second pair of a pointer and a keyboard (`XIChangeHierarchy`). The server draws that pointer, gives it a
focus and grabs of its own, and hands its input to the window under it as it does the user's. `XISetClientPointer` makes the pair the
one this connection means, so XTEST, `XGrabPointer` and `XSetInputFocus` on it are hers, and the user's own mouse and keyboard hear
nothing of them. `u` is a second connection, for which the user's pair stays the one that is meant.

python-xlib is there with pyautogui and pynput; the few requests it doesn't know are written out below.
"""

from __future__ import annotations

import os
import re
import struct
import subprocess
import sys
import threading
import time
from typing import Any, NamedTuple

NAME = re.compile(r"^ALICE (\d+)\.(\d+) pointer$")  # the process that made the pair, and when that started
SETTLED = 0.15  # s an app gets for what it still had of her pointer, after it has answered: GTK looks at it with its next frame
ANSWERS = 1.0  # s
HUNG = 5.0  # s an answer counts
SPARE = 24  # keys at most that are given characters the layout has not
# Letters whose keysym in a layout is older than Unicode. Any other character goes by its Unicode keysym on a spare key.
OLD = {0x2B9: "ı", 0x2A9: "İ", 0x1BA: "ş", 0x1AA: "Ş", 0x2BB: "ğ", 0x2AB: "Ğ", 0x20AC: "€"}


class Place(NamedTuple):
    top: int  # the window under the root there: a frame of the window manager's, a menu; 0: the bare desktop
    client: int  # the app's own window in it
    deepest: int
    inside: bool  # in the app's window, not on the frame the window manager draws round it


def session() -> bool:
    """An X11 session, where a pair of her own is possible at all."""
    from alice.hotkeys import wayland_session

    return sys.platform.startswith("linux") and bool(os.environ.get("DISPLAY")) and not wayland_session()


class X11:
    def __init__(self) -> None:
        import psutil

        self.u = self._open()
        self.root = self.u.screen().root
        self.h: Any = None
        self.pair: tuple[int, int] | None = None  # (pointer, keyboard) while there is one
        self.lock = threading.RLock()
        self.name = f"ALICE {os.getpid()}.{int(psutil.Process().create_time())}"
        self._probe = self.root.create_window(0, 0, 1, 1, 0, 0, window_class=2)  # InputOnly, never shown
        self._answered: dict[int, float] = {}
        self._taken: dict[int, int] = {}  # app -> a window of it whose core grabs and questions are answered with her pair
        self._rows: list[list[int]] = []
        self._first = self.u.display.info.min_keycode
        self._spare: dict[str, int] = {}  # character -> the key it lies on
        self._free: list[int] = []
        self._serial = 0
        self._framed: dict[int, int] = {}  # frame -> the app's window in it
        self._told: set[int] = set()  # windows that think they have the keyboard

    def _open(self) -> Any:
        from Xlib import display

        d = display.Display()
        d.set_error_handler(lambda *_a: None)  # a window that has just closed; what matters is asked for and raises
        ext = d.query_extension("XInputExtension")
        if ext is None or not ext.present or not d.query_extension("XTEST").present:
            raise OSError("this X server has no XInput 2 or no XTEST")
        d.xi = ext.major_opcode
        got = _requests().Version(display=d.display, opcode=d.xi, major=2, minor=2)
        if got.major < 2:
            raise OSError("this X server has no XInput 2")
        return d

    def close(self) -> None:
        self.u.close()

    # ------------------------------------------------------------------ the pair
    def devices(self) -> list[tuple[int, int, int, str]]:
        """(id, use, master or partner, name); use 1 is a master pointer, 2 a master keyboard, 4 a keyboard that belongs to one."""
        got = _requests().Devices(display=self.u.display, opcode=self.u.xi, device=0)
        raw, out, at = bytes(got.data), [], 0
        for _ in range(got.n):
            number, use, partner, classes, length, _on = struct.unpack_from("=HHHHHB", raw, at)
            at += 12
            out.append((number, use, partner, raw[at:at + length].decode(errors="replace")))
            at += (length + 3) & ~3
            for _ in range(classes):
                at += struct.unpack_from("=HH", raw, at)[1] * 4
        return out

    def ensure(self) -> bool:
        """Is there a pair now? It is made at the first input, after what a crash left behind is gone. True: it is new."""
        with self.lock:
            if self.pair is not None:
                return False
            self.clean()
            self.h = self._open()
            name = self.name.encode()
            size = 2 + (len(name) + 3) // 4
            self._hierarchy(self.h, struct.pack("=HHHBB", 1, size, len(name), 1, 1) + name + b"\0" * (-len(name) % 4))
            found = {n: i for i, _use, _to, n in self.devices()}
            pointer, keyboard = found.get(f"{self.name} pointer"), found.get(f"{self.name} keyboard")
            if pointer is None or keyboard is None:
                raise OSError("the X server made no second pointer")
            self.pair = (pointer, keyboard)
            self._client_pointer(0, pointer)
            self.h.set_input_focus(1, 1, 0)  # PointerRoot: her keys go to the window under her pointer, and no window hears of a focus
            self._copy_layout()
            self.h.sync()
            return True

    def drop(self) -> bool:
        """The pair is gone from the screen again. False: an app doesn't answer; the pair stays till it does, as an app of GTK's
        that asks for a pointer that is no more is ended by its own toolkit."""
        with self.lock:
            if self.pair is None:
                return True
            for app in list(self._taken):
                self.give_back(app)
            if not self._remove(self.h, self.pair[0]):
                return False
            self.pair, (h, self.h) = None, (self.h, None)
            for number in self._spare.values():
                self._bind(self.u, number, 0)
            self._spare.clear()
            self.u.sync()
            h.close()
            return True

    def clean(self) -> list[str]:
        """Pairs of an ALICE that is no more (a crash) are removed."""
        import psutil

        gone = []
        for number, use, _to, name in self.devices():
            m = NAME.match(name) if use == 1 else None
            if m is None:
                continue
            try:
                alive = int(psutil.Process(int(m[1])).create_time()) == int(m[2])
            except Exception:  # noqa: BLE001 - no such process
                alive = False
            if alive:
                continue
            d = self._open()
            try:
                self._client_pointer(0, number, d)
                if self._remove(d, number):
                    gone.append(name)
            finally:
                d.close()
        return gone

    def _remove(self, d: Any, pointer: int) -> bool:
        """Her pointer first goes to a window nobody sees, and every app has heard of that before the pointer is no more."""
        sheet = self.root.create_window(0, 0, 1, 1, 0, 0, window_class=2, override_redirect=True)
        try:
            sheet.map()
            self.u.sync()
            for button in range(1, 6):
                d.xtest_fake_input(5, button)
            d.xtest_fake_input(6, 0, x=0, y=0)
            d.sync()
            for _ in range(2):
                if not self.answer(self.clients()):
                    return False
                time.sleep(SETTLED)
            self._hierarchy(d, struct.pack("=HHHBBHH", 2, 3, pointer, 2, 0, 0, 0))  # what hangs on it floats, and goes with it
        finally:
            sheet.destroy()
            self.u.sync()
        return all(i != pointer for i, *_rest in self.devices())

    def _hierarchy(self, d: Any, change: bytes) -> None:
        _requests().Hierarchy(display=d.display, opcode=d.xi, n=1, data=list(change))
        d.sync()

    def _client_pointer(self, window: int, pointer: int, d: Any = None) -> None:
        d = d or self.h or self.u
        _requests().ClientPointer(display=d.display, opcode=d.xi, window=window, device=pointer)
        d.sync()

    # ------------------------------------------------------------------ windows
    def _window(self, xid: int) -> Any:
        return self.u.create_resource_object("window", xid)

    def _numbers(self, xid: int, name: str) -> list[int]:
        try:
            got = self._window(xid).get_full_property(self.u.intern_atom(name), 0)
        except Exception:  # noqa: BLE001 - it has closed
            return []
        return [int(n) for n in got.value] if got is not None and got.format == 32 else []

    def active(self) -> int:
        return next(iter(self._numbers(self.root.id, "_NET_ACTIVE_WINDOW")), 0)

    def clients(self) -> list[int]:
        """The apps' windows, the ones in front last."""
        return self._numbers(self.root.id, "_NET_CLIENT_LIST_STACKING") or self._numbers(self.root.id, "_NET_CLIENT_LIST")

    def managed(self, xid: int) -> bool:
        """A window of its own, not a menu or a list that dropped down."""
        return bool(self._numbers(xid, "WM_STATE"))

    def client(self, top: int) -> int:
        """The app's window in a frame of the window manager's."""
        if (known := self._framed.get(top)) and self.managed(known):
            return known
        level = [top]
        for _ in range(4):
            for xid in level:
                if self.managed(xid):
                    self._framed[top] = xid
                    return xid
            below = []
            for xid in level:
                try:
                    below += [w.id for w in self._window(xid).query_tree().children]
                except Exception:  # noqa: BLE001
                    continue
            level = below[::-1][:300]  # Openbox draws a frame with 55 windows
        return top

    def app(self, xid: int) -> int:
        """The same for all windows of one program's connection."""
        return xid & ~self.u.display.info.resource_id_mask

    def alive(self, xid: int) -> bool:
        try:
            return bool(xid) and self._window(xid).get_attributes().map_state == 2
        except Exception:  # noqa: BLE001
            return False

    def title(self, xid: int) -> str:
        for name in ("_NET_WM_NAME", "WM_NAME"):
            try:
                got = self._window(xid).get_full_property(self.u.intern_atom(name), 0)
            except Exception:  # noqa: BLE001
                return ""
            if got is not None and got.value:
                return got.value.decode("utf-8", "replace") if isinstance(got.value, bytes) else str(got.value)
        return ""

    def rect(self, xid: int) -> tuple[int, int, int, int]:
        size, at = self._window(xid).get_geometry(), self.root.translate_coords(self._window(xid), 0, 0)
        # translate_coords(src, 0, 0) on the root gives where the corner of src lies there
        return int(at.x), int(at.y), int(at.x + size.width), int(at.y + size.height)

    def dialog(self, xid: int) -> int:
        """The window this one waits for, else itself."""
        for other in reversed(self.clients()):
            if other != xid and xid in self._numbers(other, "WM_TRANSIENT_FOR") and self.alive(other):
                return other
        return xid

    def top_at(self, x: int, y: int) -> int:
        """The top window at a point, whoever's pointer is where."""
        for w in reversed(self.root.query_tree().children):
            try:
                look, g = w.get_attributes(), w.get_geometry()
            except Exception:  # noqa: BLE001
                continue
            if look.map_state == 2 and g.x <= x < g.x + g.width + 2 * g.border_width and g.y <= y < g.y + g.height + 2 * g.border_width:
                return w.id
        return 0

    def answer(self, windows: list[int], wait: float = ANSWERS) -> bool:
        """Do these apps go through their events? (`_NET_WM_PING`; one that doesn't know it counts as answering.)"""
        from Xlib.protocol import event

        ping, protocols = self.u.intern_atom("_NET_WM_PING"), self.u.intern_atom("WM_PROTOCOLS")
        d = self._open()
        try:
            root = d.screen().root
            root.change_attributes(event_mask=0x80000)  # SubstructureNotify: the answer is sent to the root
            open_: set[int] = set()
            self._serial += 1
            for xid in windows:
                if ping not in self._numbers(xid, "WM_PROTOCOLS"):
                    continue
                w = d.create_resource_object("window", xid)
                w.send_event(event.ClientMessage(window=w, client_type=protocols, data=(32, [ping, self._serial, xid, 0, 0])), event_mask=0)
                open_.add(xid)
            d.sync()
            end = time.monotonic() + wait
            while open_:
                while d.pending_events():
                    e = d.next_event()
                    if e.type == 33 and e.data[0] == 32 and int(e.data[1][0]) == ping and int(e.data[1][1]) == self._serial:
                        open_.discard(int(e.data[1][2]))
                if open_ and time.monotonic() > end:
                    return all(not self.alive(xid) for xid in open_)
                time.sleep(0.002)
            return True
        finally:
            d.close()

    def hung(self, xid: int) -> bool:
        if time.monotonic() - self._answered.get(xid, -HUNG) < HUNG:
            return False
        if not self.answer([xid]):
            return True
        self._answered[xid] = time.monotonic()
        return False

    # ------------------------------------------------------------------ whose app it is
    def take(self, xid: int) -> None:
        """This app's own grabs (a menu) and its questions where the pointer is are about hers from now on."""
        if self.app(xid) not in self._taken:
            self._taken[self.app(xid)] = xid
            self._client_pointer(xid, self.pair[0] if self.pair else 2)

    def give_back(self, app: int) -> None:
        """The app belongs to the user's pointer again, and no longer thinks it is in front."""
        xid = self._taken.pop(app, 0)
        if not xid:
            return
        for told in [w for w in self._told if self.app(w) == app]:
            self.focus(told, False)
        users = min((i for i, use, *_ in self.devices() if use == 1), default=2)
        self._client_pointer(xid, users)

    def focus(self, xid: int, on: bool) -> None:
        """Tells the app alone that it has the keyboard. The window manager hears nothing of it, so the user's window stays in front.
        Without it Qt asks to be brought there at every press."""
        from Xlib.protocol import event

        if on:
            for other in self._told - {xid}:
                self.focus(other, False)
            self._told.add(xid)
        else:
            self._told.discard(xid)
            if xid == self.active():
                return  # it has it by now, the user's
        w = self.h.create_resource_object("window", xid)
        w.send_event((event.FocusIn if on else event.FocusOut)(window=w, detail=3, mode=0), event_mask=0)
        self.h.sync()

    # ------------------------------------------------------------------ her pointer
    def move(self, x: int, y: int) -> None:
        self.h.xtest_fake_input(6, 0, x=int(x), y=int(y))
        self.h.sync()

    def under(self) -> Place:
        """What lies under her pointer."""
        root = w = self.h.screen().root
        path: list[int] = []
        while True:
            child = w.query_pointer().child
            if not child:
                break
            w = child
            path.append(w.id)
        if not path:
            return Place(0, 0, root.id, False)
        client = self.client(path[0])
        return Place(path[0], client, path[-1], client in path)

    def top(self) -> int:
        child = self.h.screen().root.query_pointer().child
        return child.id if child else 0

    def press(self, button: int, deepest: int) -> None:
        """A window manager listens for a press in every window that is not in front, to bring it there. So the press is caught first
        (a grab that holds it) and let on from the very window it is for: grabs above that are passed over (`ReplayPointer`)."""
        w = self.h.create_resource_object("window", deepest)
        # Not given while the app has caught the pointer itself, for a menu: then it goes there anyway
        w.grab_pointer(False, 0x4, 0, 1, 0, 0, 0)  # ButtonPress; sync, async
        self.h.allow_events(1, 0)  # SyncPointer: up to the next press
        self.h.xtest_fake_input(4, button)
        self.h.allow_events(2, 0)  # ReplayPointer
        self.h.ungrab_pointer(0)
        self.h.sync()
        while self.h.pending_events():
            self.h.next_event()

    def release(self, button: int) -> None:
        self.h.xtest_fake_input(5, button)
        self.h.sync()

    # ------------------------------------------------------------------ the user's
    def cursor(self) -> tuple[int, int]:
        p = self.root.query_pointer()
        return int(p.root_x), int(p.root_y)

    def corners(self) -> list[tuple[int, int]]:
        g = self.root.get_geometry()
        return [(x, y) for x in (0, g.width - 1) for y in (0, g.height - 1)]

    def user_presses(self) -> bool:
        return bool(self.root.query_pointer().mask & 0x1F00)

    def users_caught(self) -> bool:
        """Has a program caught the user's pointer? Asked with a window that isn't shown, so that nothing is ever caught by asking."""
        return self._probe.grab_pointer(False, 0, 1, 1, 0, 0, 0) == 1  # AlreadyGrabbed

    # ------------------------------------------------------------------ her keyboard
    def key(self, code: int, down: bool) -> None:
        self.h.xtest_fake_input(2 if down else 3, code)
        self.h.sync()

    def wm_takes(self, code: int, mods: int) -> bool:
        """Is this combination a shortcut of the desktop's? The server then refuses it to anyone else."""
        from Xlib import error

        root, refused = self.h.screen().root, error.CatchError(error.BadAccess)
        root.grab_key(code, mods, False, 1, 1, onerror=refused)
        self.h.sync()
        if refused.get_error():
            return True
        root.ungrab_key(code, mods)
        self.h.sync()
        return False

    def _mapping(self) -> list[list[int]]:
        info = self.u.display.info
        return [list(row) for row in self.u.get_keyboard_mapping(info.min_keycode, info.max_keycode - info.min_keycode + 1)]

    def group(self) -> int:
        """Which of the user's layouts is on."""
        r = _requests()
        ext = self.u.query_extension("XKEYBOARD")
        if ext is None or not ext.present:
            return 0
        r.XkbUse(display=self.u.display, opcode=ext.major_opcode, major=1, minor=0)
        return int(r.XkbState(display=self.u.display, opcode=ext.major_opcode, device=0x100).group)

    def _copy_layout(self) -> None:
        """Her keyboard has the user's keys: a new one comes with the server's own layout, and an app that read that would go on
        reading the user's typing by it."""
        self._rows = self._mapping()
        self._spare.clear()
        self._free = [self._first + n for n, row in enumerate(self._rows) if not any(row)][-SPARE:]
        where, keyboard = self.u.get_display_name(), self.pair[1] if self.pair else 0
        users = min((i for i, use, *_ in self.devices() if use == 2), default=3)
        mine = [keyboard, *(i for i, use, to, _n in self.devices() if use == 4 and to == keyboard)]
        try:
            layout = subprocess.run(["xkbcomp", "-w0", "-i", str(users), where, "-"], capture_output=True, timeout=5, check=True).stdout
            for number in mine:
                subprocess.run(["xkbcomp", "-w0", "-i", str(number), "-", where], input=layout, capture_output=True, timeout=5, check=True)
        except (OSError, subprocess.SubprocessError) as e:
            self._rows = []
            raise OSError(f"her keyboard could not get the user's layout (xkbcomp: {e})") from None

    def layout(self) -> None:
        """The user may have changed theirs meanwhile."""
        now = self._mapping()
        spare = {n - self._first for n in self._spare.values()}
        if [r for n, r in enumerate(now) if n not in spare] != [r for n, r in enumerate(self._rows) if n not in spare]:
            self._copy_layout()

    def find(self, keysym: int, text: str = "") -> tuple[int, bool] | None:
        """(key, with Shift) in the user's layout; None: it is on none."""
        group = self.group()
        if group > 1:
            return None
        for shift in (False, True):
            for n, row in enumerate(self._rows):
                at = 2 * group + shift
                there = row[at] if at < len(row) else 0
                if there and (there == keysym or text and OLD.get(there) == text) and self._first + n not in self._spare.values():
                    return self._first + n, shift
        return None

    def char(self, c: str, window: int) -> tuple[int, bool]:
        """The key for a character. One the layout has not is put on a key that is not in use, for both keyboards, since some apps ask
        only for the user's; it is taken away again with the pair."""
        cp = ord(c)
        keysym = cp if 0x20 <= cp <= 0x7E or 0xA0 <= cp <= 0xFF else 0x1000000 | cp
        if found := self.find(keysym, c):
            return found
        if (code := self._spare.pop(c, None)) is None:
            if len(self._spare) < len(self._free):
                code = next(n for n in self._free if n not in self._spare.values())
            elif self._spare:
                self.answer([window])  # it has read what was typed on that key
                code = self._spare.pop(next(iter(self._spare)))
            else:
                raise OSError("no key is free for a character the layout has not")
            for d in (self.u, self.h):
                self._bind(d, code, keysym)
            time.sleep(0.02)
        self._spare[c] = code  # the one used last comes last
        return code, False

    def _bind(self, d: Any, code: int, keysym: int) -> None:
        d.change_keyboard_mapping(code, [[keysym] * max(2, len(self._rows[0]) if self._rows else 2)])
        d.sync()


_made: Any = None


def _requests() -> Any:
    """The requests of XInput 2 and XKB that python-xlib has not, made once it is there."""
    global _made
    if _made is not None:
        return _made
    from Xlib.protocol import rq

    def head(minor: int, *fields: Any) -> Any:
        return rq.Struct(rq.Card8("opcode"), rq.Opcode(minor), rq.RequestLength(), *fields)

    def back(*fields: Any) -> Any:
        return rq.Struct(rq.ReplyCode(), rq.Card8("extra"), rq.Card16("sequence_number"), rq.ReplyLength(), *fields)

    class Hierarchy(rq.Request):
        _request = head(43, rq.Card8("n"), rq.Pad(3), rq.List("data", rq.Card8Obj, pad=0))

    class ClientPointer(rq.Request):
        _request = head(44, rq.Card32("window"), rq.Card16("device"), rq.Pad(2))

    class Version(rq.ReplyRequest):
        _request = head(47, rq.Card16("major"), rq.Card16("minor"))
        _reply = back(rq.Card16("major"), rq.Card16("minor"), rq.Pad(20))

    class Devices(rq.ReplyRequest):
        _request = head(48, rq.Card16("device"), rq.Pad(2))
        _reply = back(rq.Card16("n"), rq.Pad(22), rq.List("data", rq.Card8Obj, pad=0))

    class XkbUse(rq.ReplyRequest):
        _request = head(0, rq.Card16("major"), rq.Card16("minor"))
        _reply = back(rq.Card16("major"), rq.Card16("minor"), rq.Pad(20))

    class XkbState(rq.ReplyRequest):
        _request = head(4, rq.Card16("device"), rq.Pad(2))
        _reply = back(rq.Pad(4), rq.Card8("group"), rq.Pad(19))

    class All:
        pass

    for made in (Hierarchy, ClientPointer, Version, Devices, XkbUse, XkbState):
        setattr(All, made.__name__, made)
    _made = All
    return _made
