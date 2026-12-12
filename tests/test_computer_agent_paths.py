"""alice/computer_agent.py: action inference, screen settling, recipe file edge cases and the settle hook."""

from __future__ import annotations

import json
from types import SimpleNamespace

import pytest

from alice import computer_agent as ca
from alice.computer_agent import ComputerAgent, Screen, Shot, normalize_action


@pytest.fixture(autouse=True)
def no_sleep(monkeypatch):
    monkeypatch.setattr(ca.time, "sleep", lambda s: None)


# ------------------------------------------------------------ normalize_action
@pytest.mark.parametrize(("fields", "kind"), [
    ({"target": "notepad"}, "open"),
    ({"seconds": 2}, "wait"),
    ({"point": [1, 2], "to": [3, 4]}, "drag"),
    ({"direction": "down"}, "scroll"),
    ({"point": [5, 5]}, "click"),
    ({"id": 3}, "click"),
    ({"summary": "bitti"}, "done"),
    ({"thought": "hmm"}, ""),
])
def test_normalize_infers_kind_from_fields(fields, kind):
    assert normalize_action(fields)["action"] == kind


def test_normalize_known_type_and_text():
    assert normalize_action({"type": "scroll", "direction": "up"})["action"] == "scroll"
    assert normalize_action({"text": "merhaba"})["action"] == "type"
    assert normalize_action({"keys": "ctrl+f"})["action"] == "key"


# ---------------------------------------------------------------- wait_stable
class SettleSct:
    """Frames: each grab returns the next brightness; the last one repeats."""

    def __init__(self, levels, monitors):
        self.levels = list(levels)
        self.monitors = monitors
        self.grabbed = []

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def grab(self, mon):
        self.grabbed.append(mon)
        level = self.levels.pop(0) if len(self.levels) > 1 else self.levels[0]
        w, h = mon["width"], mon["height"]
        return SimpleNamespace(size=(w, h), bgra=bytes([level, level, level, 0]) * (w * h))


MONS = [{"left": 0, "top": 0, "width": 320, "height": 180},
        {"left": 0, "top": 0, "width": 192, "height": 108},
        {"left": 192, "top": 0, "width": 96, "height": 54}]


def patch_capture(monkeypatch, sct):
    monkeypatch.setattr("alice.tools.imaging.screen_capture", lambda: sct)


def test_wait_stable_stops_when_two_frames_match(monkeypatch):
    sct = SettleSct([0, 200, 200], MONS)
    patch_capture(monkeypatch, sct)
    sc = Screen(None, monitor=2)
    took = sc.wait_stable(max_wait=5.0, every=0.0)
    assert len(sct.grabbed) == 3 and all(m is MONS[2] for m in sct.grabbed)
    assert 0 <= took < 5.0


def test_wait_stable_gives_up_at_max_wait(monkeypatch):
    t = [0.0]

    def clock():
        t[0] += 0.3
        return t[0]

    monkeypatch.setattr(ca.time, "monotonic", clock)
    sct = SettleSct([0, 255, 0, 255, 0, 255], MONS)  # flickering: never settles
    patch_capture(monkeypatch, sct)
    took = Screen(None, monitor=1).wait_stable(max_wait=1.0, every=0.1)
    assert took >= 1.0 and 1 <= len(sct.grabbed) < 6


def test_wait_stable_out_of_range_monitor_uses_foreground(monkeypatch):
    sct = SettleSct([7], MONS)
    patch_capture(monkeypatch, sct)
    sc = Screen(None, monitor=9)
    monkeypatch.setattr(Screen, "_monitor", staticmethod(lambda s: MONS[1]))
    sc.wait_stable(max_wait=5.0, every=0.0)
    assert sct.grabbed and all(m is MONS[1] for m in sct.grabbed)


# ---------------------------------------------------------- act: open + focus
SHOT = Shot("", 0, 0, 100, 100, [])


@pytest.fixture
def opener(monkeypatch):
    monkeypatch.setattr("alice.tools.desktop.open_app", lambda t: f"opened {t}")
    monkeypatch.setattr("alice.tools.desktop.is_script_target", lambda t: False)


def test_open_reports_foreground_lock(opener, monkeypatch):
    """The real refusal from focus_window: its message was never matched by the old text check."""
    from alice.tools import desktop

    win = SimpleNamespace(title="Untitled - Notepad", _hWnd=7, isMinimized=False, activate=lambda: None)
    monkeypatch.setattr(desktop, "IS_WIN", True)
    monkeypatch.setattr(desktop, "force_foreground", lambda hwnd: False)
    monkeypatch.setitem(__import__("sys").modules, "pygetwindow", SimpleNamespace(getAllWindows=lambda: [win]))
    res = Screen(None).act({"action": "open", "target": "notepad"}, SHOT)
    assert res.startswith("opened notepad; could not bring 'Untitled - Notepad' to the front")


@pytest.mark.parametrize("error", [RuntimeError("found the window but could not bring it to the front"),
                                   "missing"])
def test_open_ignores_other_focus_errors(opener, monkeypatch, error):
    from alice.tools import desktop

    def fail(name):
        if error == "missing":
            desktop.pick_window([], name)  # the real "no window titled" error
        raise error

    monkeypatch.setattr("alice.tools.desktop.focus_window", fail)
    assert Screen(None).act({"action": "open", "target": "notepad"}, SHOT) == "opened notepad"


def test_open_url_skips_focus(opener, monkeypatch):
    called = []
    monkeypatch.setattr("alice.tools.desktop.focus_window", called.append)
    assert Screen(None).act({"action": "open", "target": "https://x.org"}, SHOT) == "opened https://x.org"
    assert called == []


# -------------------------------------------------------------------- recipes
def write_rows(rows):
    path = ca.recipes_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(rows), encoding="utf-8")


def test_save_recipe_survives_write_error(monkeypatch):
    class Broken:
        parent = SimpleNamespace(mkdir=lambda **k: None)

        def write_text(self, *a, **k):
            raise OSError("disk full")

        def read_text(self, *a, **k):
            raise OSError("missing")

    monkeypatch.setattr(ca, "recipes_path", lambda: Broken())
    ca.save_recipe("dosyayı kaydet", "done", "ok", ["1. key ctrl+s"])  # must not raise


def test_load_recipes_drops_broken_rows():
    write_rows([{"goal": "notları aç", "status": "done", "steps": []}, "metin", None, {"goal": 5}, {"status": "x"}])
    assert ca.load_recipes() == [{"goal": "notları aç", "status": "done", "steps": []}]
    write_rows({"goal": "dict"})
    assert ca.load_recipes() == []


def test_save_and_match_with_broken_rows():
    write_rows(["metin", {"goal": 3}, {"goal": "hesap makinesini aç", "status": "done", "steps": ["1. open calc"]}])
    ca.save_recipe("not defterini aç", "fail", "olmadı", ["1. open notepad (try)"])
    goals = [r["goal"] for r in ca.load_recipes()]
    assert goals == ["hesap makinesini aç", "not defterini aç"]


def test_similar_recipes_skips_rows_without_terms():
    write_rows([{"goal": "", "status": "done"}, {"goal": "a b", "status": "done"},
                {"goal": "hesap makinesini aç", "status": "done", "steps": ["1. open calc"]}])
    assert [r["goal"] for r in ca.similar_recipes("hesap makinesini aç")] == ["hesap makinesini aç"]
    assert ca.similar_recipes("a") == []


def test_recipe_hint_ignores_bad_steps():
    write_rows([{"goal": "hesap makinesini aç", "status": "done", "steps": ["1. open calc", 7, None]},
                {"goal": "hesap makinesini kapat", "status": "fail", "summary": "olmadı", "steps": "1. tek metin"}])
    hint = ca.recipe_hint("hesap makinesini aç kapat")
    assert "PAST SUCCESS" in hint and "1. open calc" in hint and "None" not in hint
    assert "PAST FAILED ATTEMPT" in hint and "tek metin" not in hint


# ------------------------------------------------------------- settle hook
class SettlingScreen:
    def __init__(self):
        self.n = 0
        self.settled = []

    def observe(self):
        self.n += 1
        return Shot(f"IMG{self.n}", 0, 0, 100, 100, [], "")

    def act(self, a, shot):
        return "ok"

    def wait_stable(self, max_wait):
        self.settled.append(max_wait)


def test_run_waits_for_screen_to_settle():
    answers = iter(['{"action": "key", "keys": "ctrl+s"}', '{"action": "done", "summary": "kaydedildi"}'])
    s = SettlingScreen()
    res = ComputerAgent(s, lambda m: next(answers), settle=0.7, learn=False).run("kaydet")
    assert res.status == "done" and s.settled == [0.7]


def test_run_without_settle_skips_wait_stable():
    answers = iter(['{"action": "key", "keys": "ctrl+s"}', '{"action": "done", "summary": "kaydedildi"}'])
    s = SettlingScreen()
    assert ComputerAgent(s, lambda m: next(answers), settle=0, learn=False).run("kaydet").status == "done"
    assert s.settled == []
