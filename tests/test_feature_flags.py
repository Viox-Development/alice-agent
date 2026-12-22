"""[computer_use] feature flags and zero-downtime rollback (#1383)."""

from __future__ import annotations

import os
import re
import time
import types
from pathlib import Path

import pytest

from alice import feature_flags as ff
from alice.config import DEFAULT_CONFIG_TOML, alice_home, default_config_dict, load_config
from alice.config_scope import HOST, scope

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture(autouse=True)
def fresh():
    ff.clear_cache()
    yield
    ff.clear_cache()


def write_config(text: str):
    home = alice_home()
    home.mkdir(parents=True, exist_ok=True)
    path = home / "config.toml"
    path.write_text(text, encoding="utf-8")
    st = path.stat()
    os.utime(path, ns=(st.st_atime_ns, st.st_mtime_ns + 1_000_000_000))  # a new mtime even on a coarse clock
    return path


def test_defaults_match_the_shipped_config():
    sec = default_config_dict()["computer_use"]
    assert sec == ff.DEFAULTS
    assert "[computer_use]" in DEFAULT_CONFIG_TOML
    flags = ff.load_flags()
    assert flags.background_mode is False  # the high-risk one is opt-in
    assert all(getattr(flags, n) for n in ("instant_commands", "diff_perception", "guide_mode",
                                           "drive_takeover_guard", "verify_outcomes"))
    assert scope("computer_use.diff_perception") == HOST  # not synced from the account


@pytest.mark.parametrize("name", sorted(ff.DEFAULTS))
def test_each_flag_turns_on_and_off(name):
    for value in (True, False):
        cfg = types.SimpleNamespace(data={"computer_use": {name: value}}, path=None)
        assert ff.enabled(name, cfg) is value
        others = {n: getattr(ff.load_flags(cfg), n) for n in ff.DEFAULTS if n != name}
        assert others == {n: ff.DEFAULTS[n] for n in others}  # one flag never moves another


def test_values_are_read_leniently_and_unknown_names_raise():
    cfg = {"computer_use": {"instant_commands": "off", "diff_perception": "Evet", "verify_outcomes": "maybe",
                            "background_mode": 1}}
    flags = ff.load_flags(cfg)
    assert flags.instant_commands is False and flags.diff_perception is True and flags.background_mode is True
    assert flags.verify_outcomes is True  # unreadable: the default, not silently off
    with pytest.raises(KeyError):
        ff.enabled("diff_perceptoin")
    with pytest.raises(KeyError):
        with ff.override(nope=True):
            pass


def test_rollback_applies_to_a_running_process_without_a_restart():
    path = write_config("[computer_use]\ndiff_perception = true\n")
    cfg = load_config()
    assert cfg.path == path and ff.enabled("diff_perception", cfg) and ff.enabled("diff_perception")
    write_config("[computer_use]\ndiff_perception = false\n")  # the user rolls back while the core runs
    assert not ff.enabled("diff_perception", cfg) and not ff.enabled("diff_perception")
    write_config("[computer_use]\ndiff_perception = true\n")
    assert ff.enabled("diff_perception", cfg)


def test_a_broken_edit_keeps_the_last_good_flags():
    write_config("[computer_use]\ninstant_commands = false\n")
    assert not ff.enabled("instant_commands")
    write_config("[computer_use\ninstant_commands = ")  # half-written
    assert not ff.enabled("instant_commands")


def test_override_wins_and_is_restored():
    with ff.override(verify_outcomes=False):
        assert not ff.enabled("verify_outcomes")
        with ff.override(verify_outcomes=True):
            assert ff.enabled("verify_outcomes")
        assert not ff.enabled("verify_outcomes")
    assert ff.enabled("verify_outcomes")


def test_reading_is_cheap_when_the_file_does_not_change():
    write_config("[computer_use]\n")
    ff.enabled("verify_outcomes")
    t0 = time.perf_counter()
    for _ in range(1000):
        ff.enabled("verify_outcomes")
    assert time.perf_counter() - t0 < 0.5  # checked at every step


# ------------------------------------------------------------------ every subsystem checks its flag at entry
@pytest.mark.parametrize("name", sorted(ff.DEFAULTS))
def test_every_flag_is_asked_by_the_code(name):
    """A switch in Settings that no code reads does nothing (#1753)."""
    asks = re.compile(rf"""\b(?:enabled|flag)\(\s*["']{name}["']""")
    files = [p for p in (ROOT / "alice").rglob("*.py") if "upstream" not in p.parts and p.name != "feature_flags.py"]
    assert any(asks.search(p.read_text(encoding="utf-8")) for p in files), f"no code asks for {name}"


def test_guide_mode_flag_tells_the_steps_in_words(monkeypatch):
    from alice.hud import ondemand
    from alice.modes.policy import set_mode
    from alice.tools.guidetool import Guide

    asked = []
    monkeypatch.setattr(ondemand, "ensure", lambda cfg=None: asked.append(1) or "no overlay here")
    data = {"computer_use": {"guide_mode": False}}
    ctx = types.SimpleNamespace(config=types.SimpleNamespace(data=data, path=None), state={})
    r = Guide().run(ctx, action="circle", x=1, y=2, w=3, h=4)
    assert r.is_error and "in words" in r.text and not asked
    set_mode(ctx, "guide")  # the user chose Guide for this chat: that is shown
    assert Guide().run(ctx, action="circle", x=1, y=2, w=3, h=4).text == "no overlay here" and asked
    asked.clear()
    set_mode(ctx, "drive")
    data["computer_use"]["guide_mode"] = True
    assert Guide().run(ctx, action="circle", x=1, y=2, w=3, h=4).text == "no overlay here" and asked


def test_verify_outcomes_flag_turns_the_done_gate_off():
    from alice.reflex.verify import needs_gate

    assert needs_gate("click")
    with ff.override(verify_outcomes=False):
        assert not needs_gate("click") and not needs_gate("type_text")


def test_instant_commands_flag_sends_the_goal_to_the_loop(monkeypatch):
    from alice.reflex import instant
    from alice.tools.base import ToolError
    from alice.tools.meta import Reflex

    ran = []
    monkeypatch.setattr(instant, "resolvable", lambda plan: True)
    monkeypatch.setattr(instant, "run_instant", lambda plan, **kw: ran.append(plan) or types.SimpleNamespace(
        status="done", report=lambda: "scrolled"))
    ctx = types.SimpleNamespace(config=types.SimpleNamespace(data={"computer_use": {"instant_commands": True}},
                                                             path=None),
                                router=None, decider=None, state={})
    assert "scrolled" in Reflex().run(ctx, goal="scroll down", target="desktop").text and ran
    ran.clear()
    ctx.config.data["computer_use"]["instant_commands"] = False
    with pytest.raises(ToolError, match="decision engine"):  # the legacy path: the full loop needs its engine
        Reflex().run(ctx, goal="scroll down", target="desktop")
    assert not ran


def _observer(flag: bool):
    from alice.reflex.observers import DesktopObserver

    ob = DesktopObserver.__new__(DesktopObserver)
    ob.ctx = types.SimpleNamespace(config=types.SimpleNamespace(data={"computer_use": {"diff_perception": flag}},
                                                                path=None))
    return ob


def test_diff_perception_flag_falls_back_to_the_fixed_settle(monkeypatch):
    ob = _observer(False)
    monkeypatch.setattr(type(ob), "snapshot", lambda self, hwnd=0: pytest.fail("no frame is needed for the legacy wait"))
    assert ob.wait_settled(0.4) is None  # None: the loop sleeps its fixed settle, as before #1358
    ob = _observer(True)
    monkeypatch.setattr(type(ob), "_target_hwnd", lambda self: 0)
    monkeypatch.setattr(type(ob), "snapshot", lambda self, hwnd=0: None)
    assert ob.wait_settled(0.4) is None  # no frame here either: same fallback
    assert ob._diff_perception() is True and _observer(False)._diff_perception() is False


def test_diff_perception_flag_controls_the_computer_agent_wait(monkeypatch):
    from alice import computer_agent

    screen = computer_agent.Screen.__new__(computer_agent.Screen)
    screen.ctx = types.SimpleNamespace(config={"computer_use": {"diff_perception": False}})
    screen.monitor = 1
    called = []
    monkeypatch.setattr(computer_agent.Screen, "_wait_stable_legacy",
                        lambda self, max_wait, every: called.append((max_wait, every)) or 0.25)
    assert screen.wait_stable(0.8, 0.1) == 0.25 and called == [(0.8, 0.1)]


def test_legacy_wait_stops_when_two_frames_match(monkeypatch):
    import sys

    from alice import computer_agent

    W, H = 96, 54

    class Shot:
        size = (W, H)
        bgra = b"\x10\x20\x30\x00" * (W * H)

    class FakeMss:
        monitors = [{}, {"left": 0, "top": 0, "width": W, "height": H}]
        grabs = 0

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def grab(self, mon):
            FakeMss.grabs += 1
            return Shot()

    monkeypatch.setitem(sys.modules, "mss", types.SimpleNamespace(MSS=FakeMss))
    screen = computer_agent.Screen.__new__(computer_agent.Screen)
    screen.monitor = 1
    elapsed = screen._wait_stable_legacy(2.0, 0.001)
    assert FakeMss.grabs == 2 and elapsed < 1.0
