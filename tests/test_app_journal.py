"""Settings → Notes and Logs (alice/app/journal.py): the paths test_journal_panel.py leaves out.

Times in the wrong form, a brief scheduled without a fixed hour, opening the weekly report and evals.toml, a broken
evals.toml, starting the tests twice, stopping them, and the summary after a run that fixed, broke or failed.
"""

from __future__ import annotations

import threading

import pytest

from alice import evals
from alice.app import automations
from alice.app.journal import Journal, _hhmm, _task
from alice.config import Config, default_config_dict
from alice.core.schedule import ScheduledTask, TaskStore


def j():
    return Journal(Config(default_config_dict()))


# ---------------------------------------------------------------- times


@pytest.mark.parametrize("value", ["8", "8:00:00", "eight:00", "8.30"])
def test_hhmm_wrong_form(value):
    with pytest.raises(ValueError, match="HH:MM"):
        _hhmm(value, "08:00")


def test_hhmm_default_and_range():
    assert _hhmm(None, "20:00") == "20:00" and _hhmm(" 7:5 ", "08:00") == "07:05"
    with pytest.raises(ValueError, match="invalid time"):
        _hhmm("12:60", "08:00")


def test_brief_install_with_a_bad_time_shows_the_error():
    r = j().notes_action("brief_install", {"at": "half past eight"})
    assert not r["ok"] and "HH:MM" in r["error"]
    r = j().notes_action("report_install", {"at": "21"})
    assert not r["ok"] and "HH:MM" in r["error"]


def test_task_without_a_fixed_hour_has_no_time():
    TaskStore().add(ScheduledTask("*/30 * * * *", "brief", id="brief", enabled=False))
    t = _task("brief")
    assert t["at"] == "" and not t["weekdays"] and not t["enabled"] and t["when"]
    assert _task("weekly-report") is None


# ---------------------------------------------------------------- report


def test_report_show_opens_the_page_and_keeps_days_in_range(monkeypatch):
    opened, built = [], []
    from alice.extras import report

    real_build = report.build
    monkeypatch.setattr(report, "build", lambda st, days: built.append(days) or real_build(st, days))
    monkeypatch.setattr(automations, "open_file", opened.append)
    p = j()
    r = p.notes_action("report_show", {"days": 500, "open": True})
    assert r["ok"] and opened and str(opened[0]) == r["path"]
    p.notes_action("report_show", {"days": -3})
    assert built == [90, 1]
    assert not p.notes_action("report_show", {"days": "a week"})["ok"]


# ---------------------------------------------------------------- logs


def test_logs_view_with_a_broken_case_file():
    p = evals.evals_path()
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text("[[case]\nsay = ", encoding="utf-8")
    assert j().logs_view()["cases"] == 0


def test_eval_add_empty_and_stop():
    p = j()
    assert p.logs_action("eval_add", {"text": "  "}) == {"ok": False, "error": "empty"}
    assert p.logs_action("eval_stop", {}) == {"ok": True} and p._eval_stop.is_set()
    assert not p.logs_action("eval_nope", {})["ok"]


def test_eval_open_creates_the_file_then_opens_it(monkeypatch):
    opened = []
    monkeypatch.setattr(automations, "open_file", opened.append)
    path = evals.evals_path()
    assert not path.exists()
    assert j().logs_action("eval_open", {}) == {"ok": True, "path": str(path)}
    assert path.read_text(encoding="utf-8").startswith("# ALICE") and opened == [path]
    path.write_text("[[case]]\nsay = \"saat kaç\"\n", encoding="utf-8")
    assert j().logs_action("eval_open", {})["ok"] and "saat kaç" in path.read_text(encoding="utf-8")


def test_eval_open_reports_when_no_editor_opens(monkeypatch):
    def fail(path):
        raise OSError("no opener")

    monkeypatch.setattr(automations, "open_file", fail)
    r = j().logs_action("eval_open", {})
    assert not r["ok"] and "no opener" in r["error"] and "evals" in r["error"]


# ---------------------------------------------------------------- running the tests


def start(monkeypatch, run_all, save=None):
    evals.add_cases(["saat kaç", "hava nasıl"])
    monkeypatch.setattr(evals, "run_all", run_all)
    if save is not None:
        monkeypatch.setattr(evals, "save_results", save)
    p = j()
    assert p.logs_action("eval_run", {})["ok"]
    return p


def outcomes(cases, passed):
    return [evals.Outcome(c, passed=ok, reply="", tools=[], reasons=[], seconds=0.0, model="m")
            for c, ok in zip(cases, passed)]


def test_eval_run_twice_while_running(monkeypatch):
    go = threading.Event()

    def run_all(cases, on_case=None, stop=None, cfg=None):
        go.wait(5)
        return []

    p = start(monkeypatch, run_all)
    try:
        r = p.logs_action("eval_run", {})
        assert not r["ok"] and "already running" in r["error"]
        assert p.eval_view()["state"] == "running" and p.eval_view()["total"] == 2
    finally:
        go.set()
        p._eval_thread.join(5)
    assert p.eval_view()["state"] == "done" and p.eval_view()["summary"] == "0/0 passed"


def test_eval_summary_names_fixed_and_broken_cases(monkeypatch):
    def run_all(cases, on_case=None, stop=None, cfg=None):
        return outcomes(cases, [True, False])

    def save(outs):
        return {"before": 1, "before_total": 2, "fixed": ["saat kaç"], "broken": ["hava nasıl"]}

    p = start(monkeypatch, run_all, save)
    p._eval_thread.join(5)
    s = p.eval_view()["summary"]
    assert s.startswith("1/2 passed (before: 1/2)") and "fixed: saat kaç" in s and "hava nasıl" in s


def test_eval_stopped_by_the_user(monkeypatch):
    def run_all(cases, on_case=None, stop=None, cfg=None):
        p.logs_action("eval_stop", {})
        assert stop()
        return outcomes(cases[:1], [True])

    evals.add_cases(["saat kaç", "hava nasıl"])
    monkeypatch.setattr(evals, "run_all", run_all)
    p = j()
    assert p.logs_action("eval_run", {})["ok"]
    p._eval_thread.join(5)
    assert p.eval_view()["state"] == "stopped" and p.eval_view()["summary"].startswith("1/1 passed")


def test_eval_run_that_fails_is_shown(monkeypatch):
    def run_all(cases, on_case=None, stop=None, cfg=None):
        raise RuntimeError("no model answered")

    p = start(monkeypatch, run_all)
    p._eval_thread.join(5)
    v = p.eval_view()
    assert v["state"] == "error" and "no model answered" in v["summary"] and v["current"] == ""

