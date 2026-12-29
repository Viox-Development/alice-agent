"""Off Windows too, a drawing is only undone in the program that was drawn in."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from alice.safety import privacy
from alice.tools import sketch
from alice.tools.base import ToolError


def artist(monkeypatch, process):
    monkeypatch.setattr(sketch.sys, "platform", "linux")
    seen = [process]
    monkeypatch.setattr(privacy, "foreground_window",
                        lambda: privacy.WindowInfo("", seen[0], None, True) if seen[0] else None)
    a = sketch.Artist.__new__(sketch.Artist)
    a.ctx, a.sent = SimpleNamespace(state={}), []
    a.send = a.sent.append
    a.drawn_in = sketch.front(a.ctx)
    return a, seen


def test_another_program_in_front_keeps_ctrl_z_back(monkeypatch):
    a, seen = artist(monkeypatch, "paintbox")
    seen[0] = "editor"
    with pytest.raises(ToolError):
        a.undo_key()
    assert a.sent == []


@pytest.mark.parametrize("later", ["paintbox", ""])
def test_the_same_program_or_an_unknown_one_is_undone(monkeypatch, later):
    a, seen = artist(monkeypatch, "paintbox")
    seen[0] = later
    a.undo_key()
    assert len(a.sent) == 1
