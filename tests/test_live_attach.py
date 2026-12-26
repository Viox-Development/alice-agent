"""ALICE Live: attach the window in front (#1558)."""

from __future__ import annotations

import base64
from pathlib import Path
from types import SimpleNamespace

import httpx
import pytest

from alice.app import live_attach, selected_text
from alice.app.server import AppServer, AppState
from alice.safety import privacy
from alice.safety.privacy import WindowInfo
from tests.conftest import FakeProvider, make_config

STATIC = Path(__file__).resolve().parents[1] / "alice" / "app" / "static"
JS = (STATIC / "live.js").read_text(encoding="utf-8") + (STATIC / "live-view.js").read_text(encoding="utf-8")


@pytest.fixture(autouse=True)
def nothing_selected(monkeypatch):
    monkeypatch.setattr(selected_text, "read", lambda title, app="", handle=0: "")


def test_the_bar_itself_and_slivers_are_skipped_on_windows(monkeypatch):
    monkeypatch.setattr(live_attach.sys, "platform", "win32")
    wins = [WindowInfo("ALICE Live", "python.exe", (0, 900, 640, 972), True),
            WindowInfo("", "explorer.exe", (0, 0, 10, 10)),
            WindowInfo("Invoice - Acrobat", "Acrobat.exe", (100, 100, 900, 700)),
            WindowInfo("Mail", "outlook.exe", (0, 0, 800, 600))]
    assert live_attach.front_window(wins).title == "Invoice - Acrobat"
    assert live_attach.front_window([wins[0]]) is None


def test_the_taskbar_is_not_the_window_in_use(monkeypatch):
    """Windows keeps the taskbar above every window: it was attached in place of the window behind the bar."""
    monkeypatch.setattr(live_attach.sys, "platform", "win32")
    wins = [WindowInfo("ALICE Live", "python.exe", (0, 900, 640, 972), True), WindowInfo("", "explorer.exe", (0, 1032, 1920, 1080)),
            WindowInfo("NVIDIA Overlay", "nv.exe", (0, 0, 1920, 1080), handle=7), WindowInfo("Notes", "notepad.exe", (0, 0, 800, 600), handle=8),
            WindowInfo("Program Manager", "explorer.exe", (0, 0, 1920, 1080))]
    monkeypatch.setattr(live_attach, "_on_the_desktop", lambda handle: handle != 7)
    assert live_attach.front_window(wins).title == "Notes"
    assert live_attach.front_window(wins[:2] + wins[4:]) is None


def test_overlays_and_suspended_apps_are_not_windows_in_use(monkeypatch):
    import ctypes

    style, cloak = {1: 0, 2: 0x20, 3: 0}, {1: 0, 2: 0, 3: 2}

    def attribute(handle, _what, out, _size):
        out._obj.value = cloak[handle.value]

    monkeypatch.setattr(ctypes, "windll", SimpleNamespace(user32=SimpleNamespace(GetWindowLongW=lambda h, i: style[h]),
                                                          dwmapi=SimpleNamespace(DwmGetWindowAttribute=attribute)), raising=False)
    monkeypatch.setattr(live_attach.sys, "platform", "win32")
    assert [live_attach._on_the_desktop(h) for h in (0, 1, 2, 3)] == [True, True, False, False]


def test_elsewhere_the_window_the_system_says_is_in_front(monkeypatch):
    monkeypatch.setattr(live_attach.sys, "platform", "linux")
    monkeypatch.setattr(privacy, "foreground_window", lambda: WindowInfo("Notes", "gedit", None, True))
    wins = [WindowInfo("Notes", "gedit", (5, 5, 400, 300))]
    assert live_attach.front_window(wins).rect == (5, 5, 400, 300)
    monkeypatch.setattr(privacy, "foreground_window", lambda: WindowInfo("ALICE Live", "python", None, True))
    assert live_attach.front_window(wins) is None


def test_capture_takes_the_picture_and_the_text(monkeypatch):
    win = WindowInfo("Invoice - Acrobat", "Acrobat.exe", (100, 100, 900, 700))
    monkeypatch.setattr(live_attach, "front_window", lambda windows=None: win)
    monkeypatch.setattr(privacy, "current_policy", lambda: SimpleNamespace(active=False))
    seen = {}
    monkeypatch.setattr(live_attach, "_picture", lambda rect: seen.setdefault("rect", rect) and "PNG64")
    monkeypatch.setattr(live_attach, "_text", lambda title: "Total 120 TL")
    out = live_attach.capture(SimpleNamespace(data={}))
    assert out == {"kind": "window", "title": "Invoice - Acrobat", "app": "Acrobat.exe", "image": "PNG64", "text": "Total 120 TL"}
    assert seen["rect"] == (100, 100, 900, 700)


def test_an_excluded_app_is_never_taken(monkeypatch):
    win = WindowInfo("Bank", "bank.exe", (0, 0, 800, 600))
    monkeypatch.setattr(live_attach, "front_window", lambda windows=None: win)
    monkeypatch.setattr(privacy, "current_policy", lambda: SimpleNamespace(active=True))
    monkeypatch.setattr(privacy, "excluded_app", lambda w, pol, target="": "bank")
    monkeypatch.setattr(live_attach, "_picture", lambda rect: pytest.fail("took a picture of an excluded app"))
    with pytest.raises(live_attach.AttachError, match="excluded"):
        live_attach.capture(SimpleNamespace(data={}))


def test_no_window_says_what_to_do(monkeypatch):
    monkeypatch.setattr(live_attach, "front_window", lambda windows=None: None)
    with pytest.raises(live_attach.AttachError, match="click the window"):
        live_attach.capture(SimpleNamespace(data={}))


def test_text_is_the_trees_words_once_and_capped(monkeypatch):
    import alice.tools.desktop as desktop

    items = [{"name": "Total", "value": "120 TL"}, {"name": "Total", "value": "120 TL"}, {"name": "Pay", "value": ""},
             {"name": "x" * 7000, "value": ""}]
    monkeypatch.setattr(desktop, "collect_ui_elements", lambda ctx, title=None, limit=0, budget=0: ("t", items))
    text = live_attach._text("Invoice")
    assert text.startswith("Total 120 TL\nPay\n") and len(text) == live_attach.MAX_TEXT
    monkeypatch.setattr(desktop, "collect_ui_elements", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("no")))
    assert live_attach._text("Invoice") == ""


@pytest.fixture
def app(workdir):
    c = make_config({"brain": ["a:m"], "fast": ["a:m"]})
    state = AppState(c, workdir, "auto", provider_factory=lambda pc: FakeProvider("a", []))
    srv = AppServer(state).start()
    client = httpx.Client(base_url=srv.url.split("/?")[0], headers={"X-Alice-Token": state.token}, timeout=10)
    yield state, client
    srv.stop()


def test_the_route_answers_the_capture_or_why_not(app, monkeypatch):
    _state, client = app
    png = base64.b64encode(b"\x89PNG").decode()
    monkeypatch.setattr(live_attach, "capture", lambda cfg, whole=False: {"title": "W", "app": "a", "image": png, "text": ""})
    r = client.post("/api/live/attach", json={}).json()
    assert r["ok"] and r["image"] == png

    def refuse(cfg, whole=False):
        raise live_attach.AttachError("nope")

    monkeypatch.setattr(live_attach, "capture", refuse)
    r = client.post("/api/live/attach", json={})
    assert r.status_code == 409 and r.json()["error"] == "nope"


def test_the_bar_attaches_and_sends_it_with_the_next_message():
    html = (STATIC / "live.html").read_text(encoding="utf-8")
    assert '"Ctrl+Shift+A", attachWindow)' in JS and 'id="att"' in html and 'id="attDrop"' in html
    assert 'api("/api/live/attach", ask)' in JS and "const attachWindow = () => attach({});" in JS
    assert "body.images = [att.image];" in JS and 'body.files = [{ name:' in JS
    assert 'e.ctrlKey && e.shiftKey && e.code === "KeyA"' in JS


# ------------------------------------------------------------------ the selected text, or a part of the screen (#1588)
NOTES = WindowInfo("Notes", "notes.exe", (0, 0, 800, 600))


def test_on_macos_the_window_behind_the_bar_is_the_one_in_use(monkeypatch):
    monkeypatch.setattr(live_attach.sys, "platform", "darwin")
    wins = [WindowInfo("ALICE Live", "Python", (0, 900, 640, 972), True), WindowInfo("", "Python", (0, 0, 640, 300)),
            WindowInfo("Notes", "Notes", (5, 5, 400, 300))]
    assert live_attach.front_window(wins).title == "Notes"
    # without the Screen Recording permission no window has a title: the one the system says is in front, as before
    monkeypatch.setattr(privacy, "foreground_window", lambda: WindowInfo("Mail", "Mail", None, True))
    assert live_attach.front_window([WindowInfo("", "Mail", (0, 0, 640, 300))]).title == "Mail"


def test_selected_text_is_taken_alone_and_the_whole_window_when_asked(monkeypatch):
    monkeypatch.setattr(live_attach, "front_window", lambda windows=None: NOTES)
    monkeypatch.setattr(privacy, "current_policy", lambda: SimpleNamespace(active=False))
    monkeypatch.setattr(live_attach, "_text", lambda title: "all of it")
    pictures = []
    monkeypatch.setattr(live_attach, "_picture", lambda rect: pictures.append(rect) or "PNG64")
    monkeypatch.setattr(selected_text, "read", lambda title, app="", handle=0: f"this line of {title}")
    assert live_attach.capture(None) == {"kind": "selection", "title": "Notes", "app": "notes.exe", "image": "",
                                         "text": "this line of Notes", "cut": False}
    assert pictures == []
    out = live_attach.capture(None, whole=True)
    assert (out["kind"], out["image"], out["text"]) == ("window", "PNG64", "all of it")
    monkeypatch.setattr(selected_text, "read", lambda title, app="", handle=0: "x" * (selected_text.MAX_TEXT + 1))
    out = live_attach.capture(None)
    assert out["cut"] and len(out["text"]) == selected_text.MAX_TEXT


def test_the_selection_of_an_excluded_app_is_not_read(monkeypatch):
    monkeypatch.setattr(live_attach, "front_window", lambda windows=None: NOTES)
    monkeypatch.setattr(privacy, "current_policy", lambda: privacy.CapturePolicy(never=("notes",)))
    monkeypatch.setattr(selected_text, "read", lambda title, app="", handle=0: pytest.fail("read an excluded app"))
    with pytest.raises(live_attach.AttachError, match="excluded"):
        live_attach.capture(None)


def _png(w=30, h=20):
    import io

    from PIL import Image

    buf = io.BytesIO()
    Image.new("RGB", (w, h), "red").save(buf, "PNG")
    return buf.getvalue()


def test_a_picked_area(monkeypatch):
    monkeypatch.setattr(privacy, "current_policy", privacy.CapturePolicy)
    asked = []

    def run(answer):
        return lambda cmd, **kw: asked.append((cmd, kw)) or answer

    png = _png()
    out = live_attach.area(None, run=run(SimpleNamespace(returncode=0, stdout=png, stderr=b"")))
    assert (out["kind"], out["w"], out["h"]) == ("area", 30, 20) and base64.b64decode(out["image"]) == png
    assert asked[0][0][1:] == ["-m", "alice.app.pick_area"] and asked[0][1]["timeout"] == live_attach.PICK_SECONDS
    assert live_attach.area(None, run=run(SimpleNamespace(returncode=0, stdout=b"", stderr=b""))) is None  # Esc
    with pytest.raises(live_attach.AttachError, match="no display"):
        live_attach.area(None, run=run(SimpleNamespace(returncode=3, stdout=b"", stderr=b"x\nno display")))

    def late(cmd, **kw):
        raise live_attach.subprocess.TimeoutExpired(cmd, 1)

    assert live_attach.area(None, run=late) is None
    assert live_attach.area(None, run=run(SimpleNamespace(returncode=0, stdout=png, stderr=b"")))  # not left locked

    def twice(cmd, **kw):
        with pytest.raises(live_attach.AttachError, match="already"):
            live_attach.area(None, run=twice)
        return SimpleNamespace(returncode=0, stdout=b"", stderr=b"")

    assert live_attach.area(None, run=twice) is None


def test_no_area_where_an_excluded_app_could_not_be_painted_over(monkeypatch):
    monkeypatch.setattr(privacy, "current_policy", lambda: privacy.CapturePolicy(never=("bank",)))
    monkeypatch.setattr(privacy, "visible_windows", lambda fresh=False: None)
    with pytest.raises(live_attach.AttachError, match="excluded"):
        live_attach.area(None, run=lambda *a, **k: pytest.fail("picked"))
    monkeypatch.setattr(privacy, "visible_windows", lambda fresh=False: [])
    assert live_attach.area(None, run=lambda *a, **k: SimpleNamespace(returncode=0, stdout=b"", stderr=b"")) is None


def test_the_picker_reads_the_exclusions_and_writes_the_picture(monkeypatch, capfdbinary):
    from PIL import Image

    from alice.app import pick_area, quick

    order = []
    monkeypatch.setattr("alice.config.load_config", lambda: order.append("config"))
    monkeypatch.setattr(quick, "select_region", lambda: order.append("pick") or Image.new("RGB", (30, 20)))
    assert pick_area.main() == 0 and order == ["config", "pick"]
    assert capfdbinary.readouterr().out.startswith(b"\x89PNG")
    monkeypatch.setattr(quick, "select_region", lambda: None)
    assert pick_area.main() == 0 and capfdbinary.readouterr().out == b""

    def broken():
        raise RuntimeError("no display")

    monkeypatch.setattr(quick, "select_region", broken)
    assert pick_area.main() == 3 and b"no display" in capfdbinary.readouterr().err


def test_the_route_takes_an_area_or_the_whole_window(app, monkeypatch):
    _state, client = app
    monkeypatch.setattr(live_attach, "area", lambda cfg: {"kind": "area", "image": "x", "w": 3, "h": 2})
    assert client.post("/api/live/attach", json={"part": "area"}).json()["kind"] == "area"
    monkeypatch.setattr(live_attach, "area", lambda cfg: None)
    assert client.post("/api/live/attach", json={"part": "area"}).json() == {"ok": True, "cancelled": True}
    monkeypatch.setattr(live_attach, "capture", lambda cfg, whole=False: {"kind": "window", "whole": whole})
    assert client.post("/api/live/attach", json={"whole": True}).json()["whole"] is True
    assert client.post("/api/live/attach", json={}).json()["whole"] is False


def test_the_bar_steps_aside_for_the_picker_and_comes_back_by_itself(monkeypatch):
    from alice.app import live

    did = []
    api = live.WindowApi((1920, 1080))
    assert api.aside(True) is False  # no window yet
    api._window = SimpleNamespace(hide=lambda: did.append("hide"), show=lambda: did.append("show"))
    api.aside(True)
    api.aside(False)
    assert did == ["hide", "show"] and api._back is None
    monkeypatch.setattr(live, "ASIDE_SECONDS", 0.01)
    api.aside(True)
    api._back.join(5)
    assert did == ["hide", "show", "hide", "show"]
    assert live_attach.PICK_SECONDS < 100


# ------------------------------------------------------------------ reading a selection
class Range:
    def __init__(self, text):
        self.text = text

    def GetText(self, n):
        return self.text[:n]


def _element(kind, *selected, password=False, cls="", handle=0):
    ranges = SimpleNamespace(Length=len(selected), GetElement=lambda i: Range(selected[i]))
    info = SimpleNamespace(control_type=kind, class_name=cls, handle=handle, element=SimpleNamespace(CurrentIsPassword=password))
    return SimpleNamespace(element_info=info, iface_text=SimpleNamespace(GetSelection=lambda: ranges))


def test_the_first_selection_in_a_ui_automation_tree(monkeypatch):
    import time

    def read(*els, left=5.0):
        return selected_text.uia_selection(SimpleNamespace(iter_descendants=lambda depth: iter(els)), time.monotonic() + left)

    no_pattern = SimpleNamespace(element_info=_element("Edit").element_info)
    assert read(no_pattern, _element("Text", "not asked"), _element("Edit", ""), _element("Document", "a\r\nb", "c")) == "a\nb\nc"
    assert read(_element("Edit", "secret", password=True)) == ""
    assert read(_element("Document", "C:\\> dir     \r\nnotes.txt     \r\n")) == "C:\\> dir\nnotes.txt\n"
    monkeypatch.setattr(selected_text, "field_selection", lambda hwnd: f"from field {hwnd}")
    assert read(_element("Edit", cls="Edit", handle=9)) == "from field 9"
    assert read(_element("Custom", "ls -la", cls="TermControl")) == "ls -la"
    assert read(_element("Edit", "late"), left=-1) == ""


def test_the_selection_on_macos_and_linux():
    def run(out, code=0):
        return lambda cmd, **kw: SimpleNamespace(returncode=code, stdout=out) if cmd[-1] == "Notes" else pytest.fail(str(cmd))

    assert selected_text._mac("Notes", run("two\nlines\n")) == "two\nlines"
    assert selected_text._mac("Notes", run("missing value\n")) == "" == selected_text._mac("Notes", run("x", 1))
    assert selected_text._mac("") == ""

    class Acc:
        def __init__(self, role, *children, sel=None, name=""):
            self.role, self.children, self.sel, self.name = role, children, sel, name

        def get_role_name(self): return self.role
        def get_name(self): return self.name
        def get_child_count(self): return len(self.children)
        def get_child_at_index(self, i): return self.children[i]
        def get_n_selections(self): return 1
        def get_selection(self, i): return SimpleNamespace(start_offset=self.sel[0], end_offset=self.sel[1])
        def get_text(self, a, b): return "hello world"[a:b]
        def get_text_iface(self): return self if self.sel else None

    def desktop(*fields):
        root = Acc("desktop frame", Acc("application", Acc("frame", Acc("panel", *fields), name="Notes")))
        return SimpleNamespace(get_desktop=lambda i: root)

    assert selected_text._linux("Notes", 5, desktop(Acc("text", sel=(3, 3)), Acc("text", sel=(6, 11)))) == "world"
    assert selected_text._linux("Notes", 5, desktop(Acc("password text", sel=(0, 5)))) == ""


def test_an_app_that_does_not_say_reads_as_nothing_selected(monkeypatch):
    monkeypatch.undo()
    monkeypatch.setattr(selected_text.sys, "platform", "win32")
    monkeypatch.setattr(selected_text, "_windows", lambda title, handle, budget: (_ for _ in ()).throw(OSError("gone")))
    assert selected_text.read("Notes") == ""
    monkeypatch.setattr(selected_text, "_windows", lambda title, handle, budget: "  \n")
    assert selected_text.read("Notes") == ""


def test_the_card_says_what_goes_along():
    html = (STATIC / "live.html").read_text(encoding="utf-8")
    assert '"Ctrl+Shift+S", attachArea)' in JS and 'id="attWhole"' in html
    assert 'e.ctrlKey && e.shiftKey && e.code === "KeyS"' in JS and "attach({ whole: true })" in JS
    assert "if (att.image) body.images = [att.image];" in JS  # a selection has no picture
    assert "win.aside(true);" in JS and "win.aside(false);" in JS[JS.index("finally {"):]


@pytest.mark.parametrize("picked,want", [((6, 11), "world"), ((3, 3), "")])
def test_a_standard_text_fields_selection(monkeypatch, picked, want):
    import ctypes

    def send(_hwnd, msg, a, b, _flags, _wait, out):
        if msg == 0xB0:
            a._obj.value, b._obj.value = picked
        elif msg == 0x0E:
            out._obj.value = 11
        else:
            b.value = "hello world"[: a.value - 1]
        return 1

    monkeypatch.setattr(ctypes, "windll", SimpleNamespace(user32=SimpleNamespace(SendMessageTimeoutW=send)), raising=False)
    assert selected_text.field_selection(5) == want
