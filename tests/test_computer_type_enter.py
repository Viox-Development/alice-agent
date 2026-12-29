"""computer's `type` with a new line, where ALICE's own hand presses it as Enter."""
from __future__ import annotations

import sys
import tomllib
from types import SimpleNamespace

import pytest

from alice.config import DEFAULT_CONFIG_TOML, Config
from alice.modes import own
from alice.tools import computer
from alice.tools.base import ToolContext, ToolError


@pytest.fixture
def ctx(tmp_path, monkeypatch):
    monkeypatch.setenv("ALICE_HOME", str(tmp_path))
    return ToolContext(config=Config(tomllib.loads(DEFAULT_CONFIG_TOML)), cwd=tmp_path)


def _own_hand(monkeypatch):
    hand = SimpleNamespace(types_elsewhere=lambda: True, field=lambda: ("Mesaj yazın", ""))
    monkeypatch.setattr(own, "hand_for", lambda _ctx: hand)


@pytest.mark.parametrize("text", ["selam\n", "selam\nnasılsın"])
def test_a_new_line_her_own_hand_presses_asks_first(ctx, monkeypatch, text):
    _own_hand(monkeypatch)
    with pytest.raises(ToolError):
        computer.ask_first(ctx, "type", text=text)


def test_one_line_and_a_pasted_new_line_are_not_asked_about(ctx, monkeypatch):
    _own_hand(monkeypatch)
    computer.ask_first(ctx, "type", text="selam")
    monkeypatch.setattr(own, "hand_for", lambda _ctx: None)
    computer.ask_first(ctx, "type", name="Mesaj yazın", text="selam\n")


def test_the_tool_hands_its_text_to_the_question(ctx, monkeypatch):
    _own_hand(monkeypatch)
    monkeypatch.setattr(computer, "type_text", lambda *_a, **_k: pytest.fail("typed without a yes"))
    res = computer.Computer().run(ctx, "type", text="selam\n")
    assert res.is_error


def test_a_bare_carriage_return_is_enter_too(ctx, monkeypatch):
    _own_hand(monkeypatch)
    with pytest.raises(ToolError):
        computer.ask_first(ctx, "type", text="selam\r")


def test_a_carriage_return_is_pasted_like_a_new_line_never_typed(monkeypatch):
    pasted = []
    clip = SimpleNamespace(paste=lambda: "", copy=pasted.append)
    monkeypatch.setitem(sys.modules, "pyperclip", clip)
    monkeypatch.setattr(own, "typed", lambda *_a: False)
    monkeypatch.setattr(computer, "_pyautogui", lambda: SimpleNamespace(
        hotkey=lambda *_k: None, write=lambda *_a, **_k: pytest.fail("typed: Enter")))
    monkeypatch.setattr(computer, "send_unicode", lambda _t: pytest.fail("typed: Enter"))
    monkeypatch.setattr(computer.time, "sleep", lambda _s: None)
    computer.type_text("selam\r")
    assert pasted == ["selam\n", ""]  # and the clipboard is as empty as before
