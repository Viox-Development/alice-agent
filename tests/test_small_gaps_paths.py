"""The last uncovered lines of hooks.py, multistep.py, presence.py, tools/stealth.py and updater.py."""
from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace

import pytest

from alice import hooks, updater
from alice.multistep import _first_json
from alice.presence import Greeter
from alice.tools import stealth


# ------------------------------------------------------------------ hooks.decision
def test_decision_reads_json_with_leading_whitespace_and_skips_broken_json():
    hook = hooks.Hook(event="PreToolUse", command="x")
    results = [hooks.HookResult(hook, 0, "{not json", ""),
               hooks.HookResult(hook, 0, '  \n{"permissionDecision": "deny", "reason": "no"}', "")]
    out = hooks.decision(results)
    assert out["permissionDecision"] == "deny"


# ------------------------------------------------------------------ multistep._first_json
def test_first_json_takes_the_object_out_of_a_fenced_answer():
    assert _first_json('Here is the plan:\n```json\n{"steps": []}\n```') == {"steps": []}


def test_first_json_refuses_text_that_only_looks_like_an_object():
    with pytest.raises(ValueError):
        _first_json("{steps: one, two}")


# ------------------------------------------------------------------ presence.Greeter._save_day
def test_saving_the_same_day_again_does_not_touch_the_disk(tmp_path):
    state = tmp_path / "greeting-state.json"
    g = Greeter(SimpleNamespace(data={"greeting": {}}), lambda n: True, idle=lambda: 5.0,
                clock=lambda: datetime(2026, 12, 12, 9), state_path=state)
    g._save_day("2026-12-12")
    state.write_text(json.dumps({"last_day": "marker"}), encoding="utf-8")
    g._save_day("2026-12-12")
    assert json.loads(state.read_text(encoding="utf-8")) == {"last_day": "marker"}
    assert g.last_day == "2026-12-12"


# ------------------------------------------------------------------ stealth._Tab.send
class _Socket:
    def __init__(self):
        self.sent: list = []

    def send(self, raw):
        self.sent.append(json.loads(raw))

    def recv(self, timeout=None):
        raise AssertionError("no wait expected: the time was already up")


def test_a_call_with_no_time_left_fails_without_waiting():
    tab = object.__new__(stealth._Tab)
    tab.ws, tab._n, tab.inflight = _Socket(), 0, set()
    with pytest.raises(stealth.RenderError, match=r"^Page\.reload did not answer$"):
        tab.send("Page.reload", timeout=0)
    assert tab.ws.sent == [{"id": 1, "method": "Page.reload", "params": {}}]


# ------------------------------------------------------------------ updater.write_state
def test_write_state_survives_a_temp_file_it_cannot_remove(tmp_path, monkeypatch):
    class Locked(type(Path())):
        def replace(self, target):
            raise OSError("disk full")

        def unlink(self, missing_ok=False):
            raise PermissionError("locked by the antivirus")

    state = Locked(tmp_path / "update-state.json")
    monkeypatch.setattr(updater, "_state_path", lambda: state)
    monkeypatch.setattr(updater, "os", SimpleNamespace(getpid=lambda: 1, replace=lambda src, dst: src.replace(dst)))
    updater.write_state(update_to="b" * 40)  # nothing raised: the state is written again next time
    assert not state.exists() and len(list(tmp_path.glob("*.tmp"))) == 1
