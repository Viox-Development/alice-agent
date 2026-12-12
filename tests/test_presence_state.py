"""The day's greeting is recorded before it is shown, so a restart while it is still being shown or spoken does not
greet again; a greeting the mode silenced is not recorded."""

from __future__ import annotations

import json
from datetime import datetime
from types import SimpleNamespace

from alice.presence import Greeter

DAY = datetime(2026, 10, 22, 8)


def cfg():
    return SimpleNamespace(data={"greeting": {"quiet_hours": ""}})


def greeter(state, notify):
    return Greeter(cfg(), notify, idle=lambda: 5.0, clock=lambda: DAY, morning=lambda c, n: {"weather": "sunny"},
                   state_path=state)


def test_the_day_is_on_disk_before_the_greeting_is_shown(tmp_path):
    state = tmp_path / "greeting-state.json"
    seen = []

    def notify(n):
        # A new ALICE started right now (the core restarted mid-greeting) must already know today was greeted.
        seen.append(greeter(state, lambda n: True).last_day)
        return True

    assert greeter(state, notify).greet(8 * 3600)
    assert seen == ["2026-10-22"]
    assert json.loads(state.read_text(encoding="utf-8")) == {"last_day": "2026-10-22"}
    assert not greeter(state, notify).tick()


def test_a_silenced_greeting_is_not_recorded(tmp_path):
    state = tmp_path / "greeting-state.json"
    g = greeter(state, lambda n: False)
    assert g.greet(8 * 3600) == ""
    assert g.last_day == "" and not state.exists()


def test_a_silenced_greeting_keeps_the_previous_day(tmp_path):
    state = tmp_path / "greeting-state.json"
    state.write_text(json.dumps({"last_day": "2026-10-21"}), encoding="utf-8")
    g = greeter(state, lambda n: False)
    assert g.greet(8 * 3600) == ""
    assert g.last_day == "2026-10-21"
    assert json.loads(state.read_text(encoding="utf-8")) == {"last_day": "2026-10-21"}


def test_an_unwritable_state_file_still_greets_once_in_this_process(tmp_path):
    state = tmp_path / "missing-folder" / "greeting-state.json"
    sent = []
    g = greeter(state, lambda n: sent.append(n) or True)
    assert g.greet(8 * 3600)
    assert g.last_day == "2026-10-22" and len(sent) == 1
    assert g.greet(10.0) == ""  # nothing new and not the first today
