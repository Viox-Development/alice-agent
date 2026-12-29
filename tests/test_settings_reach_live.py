"""What is chosen in Settings counts for Live now, and what can't work is told."""

from __future__ import annotations

import multiprocessing
import os
import sys
import threading
import time
import tomllib
from types import SimpleNamespace as NS

import pytest

from alice import config as C
from alice.config import alice_home, load_config, set_config_value
from alice.tools import computer, desktop
from alice.tools.base import ToolContext, ToolError
from tests.conftest import FakeProvider, make_config


@pytest.fixture
def path():
    C.init_home()
    p = alice_home() / "config.toml"
    before = p.read_text(encoding="utf-8")
    yield p
    p.write_text(before, encoding="utf-8")
    load_config()


# ------------------------------------------------------------------ the model
@pytest.fixture
def state(tmp_path):
    from alice.app.server import AppState

    provider = FakeProvider("a", lambda *a, **k: "ok")
    cfg = make_config({"brain": ["a:m"], "fast": ["a:m"]}, {n: {"base_url": f"http://{n}", "api_key_env": "", "max_input_tokens": 100000}
                                                              for n in ("a", "local")})
    return AppState(cfg, tmp_path, "yolo", provider_factory=lambda pc: provider)


def test_live_follows_the_default_model(state):
    state.router.role_overrides["brain"] = ["local:Theorem"]
    assert state.live_chat().router.chain("brain")[0] == "local:Theorem"
    state.set_default_model("a:m")
    state.router.role_overrides["fast"] = ["a:quick"]
    live = state.live_chat().router
    assert live.chain("brain")[0] == "a:m" and live.chain("fast") == ["a:quick"]


def test_live_answers_with_another_model_when_the_default_is_down(state):
    state.router.role_overrides["brain"] = ["local:Theorem"]
    assert state.live_chat().router.chain("brain")[:2] == ["local:Theorem", "a:m"]
    assert state.chat.router.task_fallback is False  # a chat with a model menu keeps its pick


def test_live_keeps_its_model_in_the_middle_of_a_turn(state, monkeypatch):
    chat = state.live_chat()
    before = chat.router.chain("brain")
    monkeypatch.setattr(type(chat), "busy", True)
    state.router.role_overrides["brain"] = ["local:Theorem"]
    assert state.live_chat().router.chain("brain") == before


# ------------------------------------------------------------------ the key
def test_a_key_pasted_later_reaches_hey_alice(monkeypatch):
    from alice.voice.assistant import AutoLive, make_live

    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    monkeypatch.setattr("alice.voice.live_chatgpt.RealtimeSession.available", property(lambda self: False))
    monkeypatch.setattr("alice.safety.killswitch.live_blocked_reason", lambda cfg: "")
    monkeypatch.setitem(sys.modules, "websockets.sync.client", NS(connect=None))
    cfg = make_config({"brain": ["a:m"]})
    cfg.data["voice"] = {"mode": "live"}
    live = make_live(cfg, NS(messages=[{"content": "s"}], ui=None, tools={}))
    auto = AutoLive(NS(available=False), lambda: live)
    assert not live.available and not auto.available
    monkeypatch.setenv("GEMINI_API_KEY", "old")
    assert live.available and auto.available and live.key == "old"
    monkeypatch.setenv("GEMINI_API_KEY", "new")
    assert live.key == "new"


@pytest.mark.parametrize("code, status", [(200, "ok"), (400, "fail"), (403, "fail"), (503, "ok")])
def test_the_doctor_asks_google_about_the_key(monkeypatch, code, status):
    from alice import doctor

    monkeypatch.setenv("GEMINI_API_KEY", "k-secret")
    monkeypatch.setattr("alice.voice.audio.mic_available", lambda: True)
    monkeypatch.setattr("alice.voice.live_models.unpaid", lambda cfg: "")
    monkeypatch.setattr("importlib.util.find_spec", lambda name: object())
    asked = []
    monkeypatch.setattr("httpx.get", lambda url, **kw: asked.append((url, kw)) or NS(status_code=code))
    row = doctor.check_live(make_config({"brain": ["a:m"]}))
    assert row.status == status and "k-secret" not in asked[0][0] + row.detail + row.fix
    monkeypatch.setattr(C, "read_env", lambda: {"GEMINI_API_KEY": "saved in Settings"})
    assert "environment variables" in doctor.check_live(make_config({"brain": ["a:m"]})).detail


# ------------------------------------------------------------------ config.toml
def test_a_table_is_written_as_toml(path):
    set_config_value("agent", "extra", {"x": 1, "names": ["ı", True]})
    assert tomllib.loads(path.read_text(encoding="utf-8"))["agent"]["extra"] == {"x": 1, "names": ["ı", True]}


def test_a_broken_file_is_neither_written_nor_called_saved(path):
    path.write_text('[voice]\nlanguage = "tr\n', encoding="utf-8")
    load_config()
    assert C.load_problem
    with pytest.raises(C.ConfigBroken):
        set_config_value("live", "one_model", True)
    assert path.read_text(encoding="utf-8") == '[voice]\nlanguage = "tr\n'
    path.write_bytes('[voice]\nname = "ışık"\n'.encode("cp1254"))
    with pytest.raises(C.ConfigBroken, match="UTF-8"):
        set_config_value("live", "one_model", True)
    path.write_text("[voice]\n", encoding="utf-8")
    load_config()
    assert C.load_problem == ""


def _save(home, key, times):
    os.environ["ALICE_HOME"] = home
    for i in range(times):
        set_config_value("voice", f"{key}_{i}", i)


def test_two_processes_that_save_keep_each_others_settings(path):
    ctx = multiprocessing.get_context("spawn")
    writers = [ctx.Process(target=_save, args=(str(alice_home()), k, 15)) for k in ("core", "app")]
    seen_empty = []
    for w in writers:
        w.start()
    while any(w.is_alive() for w in writers):
        try:
            seen_empty.append(not path.read_text(encoding="utf-8").strip())
        except PermissionError:
            pass  # Windows: it is being replaced
        time.sleep(0.001)
    voice = tomllib.loads(path.read_text(encoding="utf-8"))["voice"]
    assert [w.exitcode for w in writers] == [0, 0] and not any(seen_empty)
    assert sum(k.startswith(("core_", "app_")) for k in voice) == 30


# ------------------------------------------------------------------ what is told
def test_a_taken_shortcut_is_told(monkeypatch):
    from alice.app import quick
    from alice.core import cli

    class Bar:
        hotkey_problem = "another program uses these shortcuts: <ctrl>+<space>"

        def __init__(self, cfg, state=None):
            pass

        def start_hotkeys(self):
            return True

    monkeypatch.setattr(quick, "QuickBar", Bar)
    monkeypatch.setattr("importlib.util.find_spec", lambda name: object())
    monkeypatch.setattr("alice.hotkeys.pynput_problem", lambda: "")
    monkeypatch.setattr("alice.hotkeys.wayland_session", lambda: False)
    told = []
    assert cli._start_quick(None, tell=told.append) is not None and told == [Bar.hotkey_problem]


def test_the_bar_names_the_shortcuts_that_did_not_register(monkeypatch):
    from alice import hotkeys
    from alice.app.quick import QuickBar

    class Keys:
        failed = ["<ctrl>+<space>"]

        def __init__(self, mapping):
            pass

        def start(self):
            return True

    monkeypatch.setattr(hotkeys, "WinHotkeys", Keys)
    monkeypatch.setattr(hotkeys, "PynputHotkeys", Keys)
    bar = QuickBar.__new__(QuickBar)
    bar.hotkeys, bar.hotkey_problem, bar._start_talk_key = {"open": "a", "region": "b", "clipboard": "c"}, "", lambda: None
    assert bar.start_hotkeys() and "<ctrl>+<space>" in bar.hotkey_problem


# ------------------------------------------------------------------ the second model
def test_a_model_that_lost_does_not_keep_another_from_being_asked():
    from alice.providers.race import Lane

    race = NS(lock=threading.Lock(), winner=None, stream=None)
    mine, other = Lane(race), Lane(race)
    race.lanes = [mine, other]
    assert other.trying("cerebras:m") and not mine.trying("cerebras:m")
    race.winner = mine  # it began to answer, and dies
    assert mine.trying("cerebras:m")


# ------------------------------------------------------------------ the screen
MONITORS = [{}, {"left": 0, "top": 0, "width": 1920, "height": 1080}, {"left": -1920, "top": 0, "width": 1920, "height": 1080}]


def test_with_the_bar_in_front_the_users_monitor_is_the_one_behind_it(monkeypatch):
    from alice.reflex import observers
    from alice.tools import screens

    # where no job has a place (tests/test_screens.py has the rest); on Windows it looked at the real desktop
    monkeypatch.setattr(screens, "SCREENS", NS(now=lambda monitors: None))
    monkeypatch.setattr(observers, "_bar_in_front", lambda: True)
    monkeypatch.setattr(observers, "user_windows", lambda: [NS(rect=(-1800, 50, -200, 900), title="Chrome")])
    assert observers.user_monitor(MONITORS) is MONITORS[2]
    monkeypatch.setattr(observers, "user_windows", lambda: [])
    assert observers.user_monitor(MONITORS) in MONITORS[1:]


def test_an_app_alice_must_not_see_is_not_read_either(tmp_path, monkeypatch):
    from alice.safety import privacy

    cfg = make_config({"brain": ["a:m"]})
    cfg.data["safety"] = {"never_capture_apps": ["keepass"]}
    ctx = ToolContext(cwd=tmp_path, config=cfg)
    monkeypatch.setattr(privacy, "foreground_window", lambda: NS(process="KeePass.exe", title="Database"))
    with pytest.raises(ToolError, match="never_capture_apps"):
        desktop._may_read(ctx, "Passwords - KeePass")
    with pytest.raises(ToolError):
        desktop._may_read(ctx, "Database", front=True)
    desktop._may_read(ctx, "Notepad")


def test_the_next_click_belongs_to_the_monitor_of_the_last_screenshot(tmp_path, monkeypatch):
    ctx = ToolContext(cwd=tmp_path, config=make_config({"brain": ["a:m"]}))
    ctx.state["screen"] = {"scale": 1.0, "monitor": 2, "left": -1920, "top": 0, "w": 1920, "h": 1080}
    shots = []
    monkeypatch.setattr(computer, "grab_screen", lambda ctx, grid=False, monitor=1: shots.append(monitor) or ("", "shot"))
    computer.Computer().run(ctx, action="screenshot")
    computer.Computer().run(ctx, action="screenshot", monitor=1)
    assert shots == [2, 1]


# ------------------------------------------------------------------ keys and text
class Keys:
    KEYBOARD_KEYS = ["ctrl", "win", "enter", "down", "c", "r", "f5"]

    def __init__(self):
        self.sent = []

    def press(self, *a, **k):
        self.sent.append(a)

    hotkey = write = press


def test_an_unknown_key_presses_nothing(monkeypatch):
    pg = Keys()
    monkeypatch.setattr(computer, "_pyautogui", lambda: pg)
    with pytest.raises(ToolError, match="hyper"):
        computer.press_keys("hyper+c")
    assert pg.sent == []
    computer.press_keys("ArrowDown")
    computer.press_keys("ctrl+ş")  # one letter: left to the layout
    assert pg.sent == [("down",), ("ctrl", "ş")]


def test_a_short_turkish_word_leaves_the_clipboard_alone(monkeypatch):
    clip = []
    monkeypatch.setitem(sys.modules, "pyperclip", NS(paste=lambda: "", copy=clip.append))
    monkeypatch.setattr(computer, "_pyautogui", Keys)
    monkeypatch.setattr(computer.time, "sleep", lambda s: None)
    monkeypatch.setattr(computer, "send_unicode", lambda text: True)
    computer.type_text("ışık")
    assert clip == []
    monkeypatch.setattr(computer, "send_unicode", lambda text: False)  # not Windows
    computer.type_text("ışık")
    assert clip == ["ışık", ""]  # what was there is gone either way: the typed text doesn't stay behind
