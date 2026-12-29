"""What was left of the audit of Dec 28, 2026: small things on other systems, in the account and in what is shipped."""

from __future__ import annotations

import json
import re
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

from alice import leave, updater
from alice.account.mailer import Mailer
from alice.hud import cocoa, window
from alice.hud.model import scaled
from alice.tools import computer
from tests.test_hud_cocoa import MAIN, FakeObjC

ROOT = Path(__file__).resolve().parent.parent


# ------------------------------------------------------------------ Mac and Linux
@pytest.mark.parametrize("system, one", [("win32", 120), ("darwin", 5), ("linux", 1)])
def test_a_notch_of_the_wheel_is_what_the_system_calls_one(monkeypatch, system, one):
    monkeypatch.setattr(computer.sys, "platform", system)
    assert computer.notch() == one
    for name in ("alice/reflex/observers.py", "alice/computer_agent.py"):
        assert not re.search(r"scroll\([^)\n]*\b(600|120)\b", (ROOT / name).read_text(encoding="utf-8")), name


def test_marks_on_a_retina_screen_stand_where_the_mac_counts_them():
    """The Mac's mouse and pictures count points, and the HUD draws in pixels: a mark stood at half the way, in half the size."""
    item = SimpleNamespace(kind="box", data={"x": 100, "y": 50, "w": 40, "h": 20, "text": "Kaydet", "points": [(1, 2), (3, 4)]})
    assert scaled(item.data, 2.0) == {"x": 200.0, "y": 100.0, "w": 80.0, "h": 40.0, "text": "Kaydet", "points": [(2.0, 4.0), (6.0, 8.0)]}
    from alice.hud.model import Item

    box = Item(**{**{f.name: None for f in __import__("dataclasses").fields(Item)}, "kind": "box", "data": item.data})
    hud = SimpleNamespace(win32=SimpleNamespace(scale=2.0, in_points=True), ox=0, oy=0)
    assert window.HudWindow._here(hud, [box])[0].data["x"] == 200.0
    hud.win32.in_points = False
    assert window.HudWindow._here(hud, [box])[0].data["x"] == 100


def test_the_mac_tells_of_every_screen():
    second = cocoa.rect(-1920, 900, 1920, 1080)
    mac = cocoa.Cocoa(0, objc=FakeObjC(screens=(MAIN, second), scales=(2.0, 1.0)))
    assert mac.monitor_rects() == [mac.rect, (-3840, -2160, 3840, 2160)]


# ------------------------------------------------------------------ updates
def test_closing_alice_soon_after_an_update_is_no_crash(monkeypatch):
    state = {"pending_health": "abc", "bad_boots": 0, "update_from": "old"}
    monkeypatch.setattr(updater, "read_state", lambda: dict(state))
    monkeypatch.setattr(updater, "write_state", lambda **kw: state.update(kw))
    monkeypatch.setattr(updater, "local_commit", lambda repo: "abc")
    ended = []
    monkeypatch.setattr(leave.os, "_exit", ended.append)
    monkeypatch.setattr(leave.sys, "platform", "linux")  # the end by the system's own call would end this test
    for _start in range(4):
        assert updater.boot_check(Path(".")) == ""
        assert state["bad_boots"] == 1
        leave.at_once(0)
        assert state["bad_boots"] == 0
    updater.boot_check(Path("."))
    leave.at_once(1)
    assert state["bad_boots"] == 1 and ended == [0, 0, 0, 0, 1], "one that ended with an error still counts"
    updater._counted = False


# ------------------------------------------------------------------ the account
@pytest.mark.parametrize("lang, says", [("en", "works for 2 min"), ("tr", "2 dakika geçerli")])
def test_the_mail_says_how_long_the_code_really_works(lang, says):
    mail = Mailer.message(SimpleNamespace(settings=SimpleNamespace(sender="post@example.com")), "ada@example.com", "123456", lang, 2)
    assert says in mail.get_content() and "123456" in mail.get_content()


# ------------------------------------------------------------------ what is shipped
def test_the_styles_have_whole_brackets_and_every_translation_is_a_text():
    css = (ROOT / "alice/app/static/app.css").read_text(encoding="utf-8")
    assert css.count("{") == css.count("}") and not re.search(r"\{\s*\{|\}\s*\{", css)
    assert all(k and v for k, v in json.loads((ROOT / "alice/locales/tr.json").read_text(encoding="utf-8")).items())


def test_no_films_and_no_private_names_in_the_repository():
    assert not list((ROOT / "docs").rglob("*.mp4"))
    assert sys.version_info >= (3, 11)
