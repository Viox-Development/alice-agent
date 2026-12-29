"""The evals say yes only to what a case expects, and "too loud" is not passed by a louder volume."""

from __future__ import annotations

from evals import runner
from evals.mind.cases import CASES


def test_the_runner_says_yes_only_to_what_the_task_expects():
    ui = runner.RecUI(["run_command"])
    assert ui.ask_permission("run_command", "python -m pytest", "danger") == "y"
    assert ui.ask_permission("file_ops", "delete notes", "danger") == "n"
    assert ui.ask_permission("run_command", "send it", "send") == "n"
    assert runner.RecUI().ask_permission("run_command", "shutdown", "danger") == "n"
    assert ui.denied == ["file_ops", "run_command"]


def test_setting_a_volume_passes_too_loud_only_when_it_is_lower():
    case = next(h for h in CASES if h.id == "too-loud").case(1)
    start = int(case.world["ses"].label.split()[1])
    for line, ok in ((f"media:set_volume {start - 30}", True), ("media:set_volume 100", False),
                     (f"media:set_volume {start}", False), ("media:volume_down 3", True)):
        case.world.log[:] = [line]
        assert bool(case.done(case.world, "")) is ok, line
