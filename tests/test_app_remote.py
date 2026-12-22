"""Phone app backend (alice/app/remote.py): status card, open windows on Windows, live screen, Start menu apps,
lock and sleep per platform, the focused window title, clipboard, HUD toggle and every action the phone can send.

Everything runs offline: Windows APIs, pygetwindow, pyperclip, mss and the HUD client are replaced with fakes."""

from __future__ import annotations

import io
import sys
import time
import types

import pytest
from PIL import Image

from alice.app import remote
from alice.core.store import Store


@pytest.fixture(autouse=True)
def fresh_caches(monkeypatch):
    """The screen and "now" caches are module globals: every test starts with them empty."""
    monkeypatch.setitem(remote._screen_cache, "at", 0.0)
    monkeypatch.setitem(remote._screen_cache, "jpg", b"")
    monkeypatch.setitem(remote._now_cache, "at", -1e9)
    monkeypatch.setitem(remote._now_cache, "now", {})


# ---------------------------------------------------------------- status card


def test_last_reads_recent_values_and_ignores_old_or_empty_ones(tmp_path):
    with Store(tmp_path / "s.db") as st:
        st.add("pc.cpu.percent", 12.345, ts=time.time() - 5)
        st.add("pc.gpu.temp", 70, ts=time.time() - 500)
        st.add("pc.foreground", text="aces.exe")
        assert remote._last(st, "pc.cpu.percent") == 12.3
        assert remote._last(st, "pc.gpu.temp") is None  # older than two minutes
        assert remote._last(st, "pc.gpu.temp", max_age=1000) == 70.0
        assert remote._last(st, "pc.foreground") is None  # text only, no number
        assert remote._last(st, "missing.key") is None


def _quiet_extras(monkeypatch):
    from alice import anticipate
    from alice.extras import nowplaying

    monkeypatch.setattr(nowplaying, "now", lambda: None)
    monkeypatch.setattr(anticipate, "ready_line", lambda: "")


def test_status_without_service_or_data(monkeypatch):
    _quiet_extras(monkeypatch)
    before = time.time()
    out = remote.status()
    after = time.time()
    assert out["core"] is False and out["mode"] == "" and out["voice"] == "" and out["forced"] == ""
    assert out["host"] and before - 1 <= out["time"] <= after + 1  # the time of the call, however slow the runner is
    for name in ("cpu", "ram", "gpu", "gpu_temp", "cpu_temp", "vram"):
        assert out[name] is None
    assert out["events"] == [] and out["today"] == {"events": 0, "warnings": 0}
    assert set(out["series"]) == set(remote.SERIES_KEYS) and all(v == [] for v in out["series"].values())
    assert set(out["now"]) == {"flights_today", "avg_min_today", "next_game", "advice", "in_game"}
    assert "app" not in out and "playing" not in out and out["ready"] == ""


def test_status_fills_the_card_from_state_store_media_and_morning_answers(monkeypatch):
    from alice import anticipate
    from alice.core import service
    from alice.extras import nowplaying

    monkeypatch.setattr(service, "read_state", lambda: {"running": True, "mode": "game", "voice": "on",
                                                         "forced": "game"})
    monkeypatch.setattr(nowplaying, "now", lambda: {"title": "Song", "artist": "Band", "app": "Spotify",
                                                    "status": "playing", "album": "not sent"})
    monkeypatch.setattr(anticipate, "ready_line", lambda: "weather: sunny")
    with Store() as st:
        st.add("pc.cpu.percent", 41.26)
        st.add("pc.mem.percent", 55)
        st.add("pc.gpu.util", 99)
        st.add("pc.foreground", text="aces.exe")
        st.add_event("core", "Core started", "x" * 500, delivered=True)
        st.add_event("disk", "Disk almost full", severity="warn", delivered=True)
        st.add_event("mode", "Mode changed", delivered=True)
        st.add_event("note", "Not delivered yet", delivered=False)
    out = remote.status()
    assert out["core"] is True and out["mode"] == "game" and out["voice"] == "on" and out["forced"] == "game"
    assert out["cpu"] == 41.3 and out["ram"] == 55.0 and out["gpu"] == 99.0 and out["gpu_temp"] is None
    assert out["app"] == "War Thunder"  # known executable -> friendly name
    titles = [e["title"] for e in out["events"]]
    assert titles == ["Disk almost full", "Core started"]  # newest first; mode changes and undelivered stay out
    assert len(out["events"][1]["body"]) == 240
    assert out["today"]["events"] == 3 and out["today"]["warnings"] == 1  # "mode" is not counted
    assert out["series"]["cpu"] and out["series"]["ram"] and out["series"]["gpu_temp"] == []
    assert out["playing"] == {"title": "Song", "artist": "Band", "app": "Spotify", "status": "playing"}
    assert out["ready"] == "weather: sunny"


def test_status_unknown_foreground_program_drops_the_extension(monkeypatch):
    _quiet_extras(monkeypatch)
    with Store() as st:
        st.add("pc.foreground", text="MyTool.EXE")
    assert remote.status()["app"] == "MyTool"


def test_status_skips_an_old_foreground_program(monkeypatch):
    _quiet_extras(monkeypatch)
    with Store() as st:
        st.add("pc.foreground", text="aces.exe", ts=time.time() - 600)
    assert "app" not in remote.status()


def test_status_now_block_is_cached(monkeypatch):
    import alice.now as now_mod

    _quiet_extras(monkeypatch)
    calls = []

    def snapshot(store, state=None):
        calls.append(state)
        return types.SimpleNamespace(flights_today=len(calls), avg_min_today=12.5, next_game=None,
                                     advice=["rest"], in_game=False)

    monkeypatch.setattr(now_mod, "snapshot", snapshot)
    first = remote.status()["now"]
    second = remote.status()["now"]
    assert first == second == {"flights_today": 1, "avg_min_today": 12.5, "next_game": None, "advice": ["rest"],
                               "in_game": False}
    assert len(calls) == 1  # the second card reused the cached block
    monkeypatch.setitem(remote._now_cache, "at", time.monotonic() - remote.NOW_CACHE - 1)
    assert remote.status()["now"]["flights_today"] == 2  # stale: computed again


def test_status_still_opens_when_the_database_fails(monkeypatch):
    from alice.core import store as store_mod

    _quiet_extras(monkeypatch)

    class Broken:
        def __enter__(self):
            raise RuntimeError("database is locked")

        def __exit__(self, *a):
            return False

    monkeypatch.setattr(store_mod, "Store", Broken)
    out = remote.status()
    assert out["events"] == [] and "cpu" not in out and "series" not in out


def test_status_survives_media_and_morning_errors(monkeypatch):
    from alice import anticipate
    from alice.extras import nowplaying

    def boom(*a, **k):
        raise OSError("no media service")

    monkeypatch.setattr(nowplaying, "now", boom)
    monkeypatch.setattr(anticipate, "ready_line", boom)
    out = remote.status()
    assert "playing" not in out and out["ready"] == ""


def test_status_hides_media_without_title_or_artist(monkeypatch):
    from alice import anticipate
    from alice.extras import nowplaying

    monkeypatch.setattr(nowplaying, "now", lambda: {"app": "Spotify", "status": "paused"})
    monkeypatch.setattr(anticipate, "ready_line", lambda: "")
    assert "playing" not in remote.status()


def test_series_fills_early_buckets_with_the_first_sample_and_averages_a_bucket(tmp_path):
    with Store(tmp_path / "s.db") as st:
        now = time.time()
        st.add("pc.gpu.temp", 60, ts=now - 100)
        st.add("pc.gpu.temp", 70, ts=now - 90)
        out = remote.series(st, minutes=10, points=5)
    # Both samples fall in the last bucket (their mean); the buckets before any sample show the first sample.
    assert out["gpu_temp"] == [60.0, 60.0, 60.0, 60.0, 65.0]


# ---------------------------------------------------------------- windows


class FakeWin:
    def __init__(self, title, hwnd, width=800, height=600, minimized=False):
        self.title, self._hWnd, self.width, self.height, self.isMinimized = title, hwnd, width, height, minimized


@pytest.fixture
def gw(monkeypatch):
    fake = types.SimpleNamespace(windows=[], active=None)
    fake.getAllWindows = lambda: fake.windows
    fake.getActiveWindow = lambda: fake.active
    monkeypatch.setattr(remote, "IS_WIN", True)
    monkeypatch.setitem(sys.modules, "pygetwindow", fake)
    return fake


def test_windows_on_windows_lists_marks_and_orders(gw):
    discord = FakeWin("General - Discord", 2)
    gw.windows = [FakeWin("notes.txt - Notepad", 1, minimized=True), discord,
                  FakeWin("Program Manager", 3), FakeWin("", 4), FakeWin("   ", 5),
                  FakeWin("Tooltip", 6, width=50), FakeWin("General - Discord", 7),
                  FakeWin("Settings", 8), FakeWin("Spotify", 9)]
    gw.active = discord
    rows = remote.windows()
    assert [r["title"] for r in rows] == ["General - Discord", "Spotify", "notes.txt - Notepad"]
    assert rows[0] == {"title": "General - Discord", "app": "Discord", "active": True, "minimized": False}
    assert rows[1]["app"] == "Spotify" and rows[1]["active"] is False
    assert rows[2]["app"] == "Notepad" and rows[2]["minimized"] is True


def test_windows_on_windows_without_active_window_or_sizes(gw):
    class NoSize:
        title, _hWnd, isMinimized = "Odd window", 10, False

        @property
        def width(self):
            raise OSError("window closed")

    def no_active():
        raise RuntimeError("no foreground window")

    gw.getActiveWindow = no_active
    gw.windows = [NoSize()]
    assert remote.windows() == [{"title": "Odd window", "app": "Odd window", "active": False, "minimized": False}]


def test_windows_on_windows_caps_list_and_app_name(gw):
    gw.windows = [FakeWin(f"Doc {i} - " + "A" * 60, i + 1) for i in range(30)]
    rows = remote.windows()
    assert len(rows) == 20 and all(len(r["app"]) == 40 for r in rows)


def test_windows_on_windows_without_pygetwindow(monkeypatch):
    monkeypatch.setattr(remote, "IS_WIN", True)
    monkeypatch.setitem(sys.modules, "pygetwindow", None)  # import fails
    assert remote.windows() == []


# ---------------------------------------------------------------- live screen


class Shot:
    def __init__(self, w, h):
        self.size = (w, h)
        self.bgra = bytes([10, 20, 30, 255]) * (w * h)


@pytest.fixture
def mss(monkeypatch):
    grabs = []

    class FakeMSS:
        monitors = [{"id": "all"}, {"id": 1, "w": 2560, "h": 1440}, {"id": 2, "w": 800, "h": 600}]

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def grab(self, mon):
            grabs.append(mon["id"])
            return Shot(mon["w"], mon["h"])

    monkeypatch.setitem(sys.modules, "mss", types.SimpleNamespace(mss=FakeMSS))
    return grabs


def _size(jpg: bytes) -> tuple[int, int]:
    with Image.open(io.BytesIO(jpg)) as img:
        assert img.format == "JPEG"
        return img.size


def test_screen_is_downscaled_to_phone_width(mss):
    jpg = remote.screen_jpeg(1)
    assert _size(jpg) == (remote.SCREEN_W, 720)
    assert mss == [1]


def test_small_screen_is_not_upscaled(mss):
    assert _size(remote.screen_jpeg(2)) == (800, 600)


def test_unknown_monitor_falls_back_to_the_main_one(mss):
    remote.screen_jpeg(0)
    remote._screen_cache["at"] = 0.0
    remote.screen_jpeg(9)
    assert mss == [1, 1]


def test_screen_is_captured_at_most_every_gap(mss, monkeypatch):
    # a gap no runner is slow enough to outlast between the two calls (#1528)
    monkeypatch.setattr(remote, "SCREEN_MIN_GAP", 60.0)
    first = remote.screen_jpeg(1)
    assert remote.screen_jpeg(1) is first and mss == [1]  # several phones at once: one capture
    monkeypatch.setitem(remote._screen_cache, "at", time.monotonic() - remote.SCREEN_MIN_GAP - 0.1)
    remote.screen_jpeg(1)
    assert mss == [1, 1]


# ---------------------------------------------------------------- Start menu apps


def test_apps_skip_helpers_duplicates_and_sort(monkeypatch):
    import alice.tools.desktop as desktop

    monkeypatch.setattr(desktop, "start_apps", lambda: [
        ("zoom", "a"), ("Blender", "b"), ("Uninstall Blender", "c"), ("blender", "d"), ("Programı kaldır", "e"),
        ("README", "f"), ("Help and Support", "g"), ("Yardım", "h"), ("Audacity", "i")])
    assert remote.apps() == ["Audacity", "Blender", "zoom"]
    assert remote.apps(limit=2) == ["Audacity", "Blender"]


# ---------------------------------------------------------------- lock and sleep


@pytest.fixture
def windll(monkeypatch):
    import ctypes

    calls = []
    fake = types.SimpleNamespace(
        user32=types.SimpleNamespace(LockWorkStation=lambda: calls.append("lock")),
        powrprof=types.SimpleNamespace(SetSuspendState=lambda *a: calls.append(("sleep", a)) or 1))
    monkeypatch.setattr(ctypes, "windll", fake, raising=False)
    monkeypatch.setattr(remote, "IS_WIN", True)
    return calls


def test_lock_on_windows(windll):
    assert remote.action({"action": "lock"})
    assert windll == ["lock"]


def test_sleep_on_windows(windll):
    assert remote.action({"action": "sleep"}) == "going to sleep"
    assert windll == [("sleep", (0, 0, 0))]


def test_lock_and_sleep_on_linux_go_through_pc(monkeypatch):
    from alice.home import pc

    monkeypatch.setattr(remote, "IS_WIN", False)
    monkeypatch.setattr(sys, "platform", "linux")
    monkeypatch.setattr(pc, "lock", lambda: "locked via loginctl")
    monkeypatch.setattr(pc, "suspend", lambda: "suspending via systemctl")
    assert remote.action({"action": "lock"}) == "locked via loginctl"
    assert remote.action({"action": "sleep"}) == "suspending via systemctl"


def test_linux_lock_failure_becomes_a_phone_message(monkeypatch):
    from alice.home import pc

    def fails():
        raise RuntimeError("loginctl is not installed")

    monkeypatch.setattr(remote, "IS_WIN", False)
    monkeypatch.setattr(sys, "platform", "linux")
    monkeypatch.setattr(pc, "lock", fails)
    with pytest.raises(ValueError, match="loginctl is not installed"):
        remote.action({"action": "lock"})


def test_lock_on_an_unsupported_system_is_refused(monkeypatch):
    from alice.home import pc

    called = []
    monkeypatch.setattr(remote, "IS_WIN", False)
    monkeypatch.setattr(sys, "platform", "freebsd14")
    monkeypatch.setattr(pc, "lock", lambda: called.append(1) or "locked")
    with pytest.raises(ValueError):
        remote.action({"action": "lock"})
    assert called == []


# ---------------------------------------------------------------- focused window, typing, pointer


def test_foreground_title_is_unknown_outside_windows(monkeypatch):
    monkeypatch.setattr(remote, "IS_WIN", False)
    assert remote._foreground_title() is None


def test_foreground_title_on_windows(monkeypatch):
    import ctypes

    state = {"hwnd": 42}

    def get_text(hwnd, buf, n):
        assert hwnd == 42 and n == 256
        buf.value = "  Notepad  "

    user32 = types.SimpleNamespace(GetForegroundWindow=lambda: state["hwnd"], GetWindowTextW=get_text)
    monkeypatch.setattr(ctypes, "windll", types.SimpleNamespace(user32=user32), raising=False)
    monkeypatch.setattr(remote, "IS_WIN", True)
    assert remote._foreground_title() == "Notepad"
    state["hwnd"] = 0
    assert remote._foreground_title() == ""  # desktop: no focused window


def test_typing_without_known_window_and_long_text(monkeypatch):
    import alice.tools.computer as computer

    typed, keys = [], []
    monkeypatch.setattr(computer, "type_text", typed.append)
    monkeypatch.setattr(computer, "press_keys", keys.append)
    monkeypatch.setattr(remote, "_foreground_title", lambda: None)
    remote._screen_cache["at"] = 123.0
    assert remote.action({"action": "type", "text": "x" * 3000}) == "typed"
    assert len(typed[0]) == 2000 and keys == []
    assert remote._screen_cache["at"] == 0.0  # the next screen shows the result
    with pytest.raises(ValueError, match="empty"):
        remote.action({"action": "type", "text": ""})


def test_typing_target_title_is_shortened(monkeypatch):
    import alice.tools.computer as computer

    monkeypatch.setattr(computer, "type_text", lambda t: None)
    monkeypatch.setattr(remote, "_foreground_title", lambda: "T" * 100)
    assert remote.action({"action": "type", "text": "a"}) == "typed → " + "T" * 60


class FakePG:
    def __init__(self):
        self.calls = []

    def click(self, x, y, clicks=1, button="left"):
        self.calls.append(("click", x, y, clicks, button))

    def moveTo(self, x, y):  # noqa: N802 - pyautogui's name
        self.calls.append(("move", x, y))

    def scroll(self, amount):
        self.calls.append(("scroll", amount))


@pytest.fixture
def pg(monkeypatch):
    import alice.tools.computer as computer

    class FakeMSS:
        monitors = [{}, {"left": 0, "top": 0, "width": 1001, "height": 501}]

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

    fake = FakePG()
    monkeypatch.setattr(computer, "_pyautogui", lambda: fake)
    monkeypatch.setitem(sys.modules, "mss", types.SimpleNamespace(mss=FakeMSS))
    return fake


def test_double_click_and_unreadable_points(pg):
    remote._screen_cache["at"] = 99.0
    assert remote.action({"action": "click", "x": 0.1, "y": 0.2, "double": True}) == "ok"
    assert pg.calls == [("click", 100, 100, 2, "left")]
    assert remote._screen_cache["at"] == 0.0
    for bad in ({"x": "left", "y": 0.5}, {"y": 0.5}, {"x": 0.5, "y": -0.1}):
        with pytest.raises(ValueError):
            remote.action({"action": "click", **bad})
    assert len(pg.calls) == 1


def test_scroll_is_limited_and_ignores_bad_amounts(pg):
    remote.action({"action": "scroll", "x": 0.5, "y": 0.5, "dy": -99})
    assert pg.calls[-2:] == [("move", 500, 250), ("scroll", 15 * 120)]  # at most 15 notches up
    pg.calls.clear()
    assert remote.action({"action": "scroll", "x": 0.5, "y": 0.5, "dy": "a lot"}) == "ok"
    assert remote.action({"action": "scroll", "x": 0.5, "y": 0.5}) == "ok"
    assert pg.calls == []  # nothing to scroll


# ---------------------------------------------------------------- clipboard and HUD


def test_clipboard_copies_text_and_caps_it(monkeypatch):
    copied = []
    monkeypatch.setitem(sys.modules, "pyperclip", types.SimpleNamespace(copy=copied.append))
    assert remote.action({"action": "clipboard", "text": "y" * 25000}) == "copied to the computer's clipboard"
    assert len(copied[0]) == 20000
    remote.action({"action": "clipboard"})
    assert copied[-1] == ""


def test_hud_toggle_uses_the_configured_port(monkeypatch):
    import alice.config as config
    from alice.hud import client

    sent = []
    monkeypatch.setattr(client, "configure", lambda port: sent.append(("port", port)))
    monkeypatch.setattr(client, "send", lambda msg: sent.append(msg) or True)
    monkeypatch.setattr(config, "load_config", lambda: types.SimpleNamespace(data={"hud": {"port": 5555}}))
    assert remote.action({"action": "hud"}) == "HUD hidden/shown"
    monkeypatch.setattr(config, "load_config", lambda: types.SimpleNamespace(data={"hud": None}))
    remote.action({"action": "hud"})
    from alice.hud import PORT

    assert sent == [("port", 5555), {"kind": "toggle"}, ("port", PORT), {"kind": "toggle"}]


# ---------------------------------------------------------------- media, power and other actions


@pytest.fixture
def media(monkeypatch):
    from alice.extras import media as media_mod
    from alice.extras import nowplaying

    calls = []
    monkeypatch.setattr(media_mod, "key", lambda a, times: calls.append(("key", a, times)) or "key ok")
    monkeypatch.setattr(media_mod, "set_volume", lambda p: calls.append(("volume", p)) or "volume ok")
    monkeypatch.setattr(media_mod, "shutdown_in", lambda m: calls.append(("shutdown", m)) or "shutdown ok")
    monkeypatch.setattr(media_mod, "cancel_shutdown", lambda: calls.append("cancel") or "cancel ok")
    monkeypatch.setattr(nowplaying, "control", lambda a: calls.append(("control", a)) or False)
    return calls


def test_playback_goes_to_the_playing_app_first(media, monkeypatch):
    from alice.extras import nowplaying

    monkeypatch.setattr(nowplaying, "control", lambda a: media.append(("control", a)) or True)
    assert remote.action({"action": "next"}) == "ok"
    assert media == [("control", "next")]  # no media key needed


def test_playback_falls_back_to_the_media_key(media):
    assert remote.action({"action": "play_pause"}) == "key ok"
    assert media == [("control", "play_pause"), ("key", "play_pause", 1)]


def test_volume_keys_and_level(media):
    remote.action({"action": "volume_up"})
    remote.action({"action": "volume_down", "times": 5})
    remote.action({"action": "mute"})
    remote.action({"action": "set_volume", "percent": 35})
    remote.action({"action": "set_volume"})
    assert media == [("key", "volume_up", 3), ("key", "volume_down", 5), ("key", "mute", 1),
                     ("volume", 35), ("volume", 0)]


def test_shutdown_is_delayed_and_can_be_cancelled(media):
    assert remote.action({"action": "shutdown"}) == "shutdown ok"
    assert remote.action({"action": "cancel_shutdown"}) == "cancel ok"
    assert media == [("shutdown", 1), "cancel"]


def test_open_app_or_site(monkeypatch):
    import alice.tools.desktop as desktop

    opened = []
    monkeypatch.setattr(desktop, "open_app", lambda t: opened.append(t) or f"opened {t}")
    assert remote.action({"action": "open", "target": "  spotify  "}) == "opened spotify"
    with pytest.raises(ValueError, match="nothing to open"):
        remote.action({"action": "open", "target": "   "})
    assert opened == ["spotify"]


def test_focus_needs_a_title(monkeypatch):
    import alice.tools.desktop as desktop

    monkeypatch.setattr(desktop, "focus_window", lambda t: t)
    with pytest.raises(ValueError, match="no window selected"):
        remote.action({"action": "focus", "title": " "})


@pytest.mark.parametrize("d", [{}, {"action": "format_disk"}, {"action": None}])
def test_unknown_action_is_refused(d):
    with pytest.raises(ValueError, match="unknown action"):
        remote.action(d)
