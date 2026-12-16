"""Settings → Rules and tasks: a rule or a task can be edited (#1158, item 24). The row's Edit puts its sentence back
in the one box; the new reading replaces the old one in its place, keeping its id and whether it was on. A sentence
that now reads as the other kind moves it: the old one goes only once the new one is saved."""

from __future__ import annotations

import json
from types import SimpleNamespace

from alice.app.automations import Automations
from alice.core.rules import RuleSet
from alice.core.schedule import ScheduledTask, TaskStore


class Router:
    """The fast model: says task or rule for the kind question, otherwise answers with the given JSON."""

    def __init__(self, reply, kind="rule"):
        self.reply, self.kind = reply, kind

    def chat(self, role, msgs, **kw):
        text = msgs[-1]["content"]
        if "Reply with one word, task or rule" in text:
            return SimpleNamespace(text=self.kind)
        return SimpleNamespace(text=json.dumps(self.reply))


RULE = {"metric": "pc.gpu.temp", "op": ">", "threshold": 85, "message": "GPU {value}°C", "severity": "warn"}
RULE2 = {"metric": "pc.gpu.temp", "op": ">", "threshold": 90, "message": "GPU hot", "severity": "critical"}
TASK = {"cron": "0 9 * * *", "prompt": "summarize Discord", "catch_up": True}
TASK2 = {"cron": "30 18 * * 5", "prompt": "weekly report", "catch_up": False}


def panel(tmp_path, reply, kind="rule"):
    return Automations(Router(reply, kind), rules_path=tmp_path / "r.json", tasks_path=tmp_path / "t.json")


def ids(tmp_path):
    return [r.id for r in RuleSet(tmp_path / "r.json").rules]


def test_editing_a_rule_replaces_it_in_its_place(tmp_path):
    a = panel(tmp_path, RULE)
    a.action("rule_add", {"rule": a.action("rule_parse", {"text": "GPU over 85"})["rule"]})
    a.action("rule_add", {"rule": {**RULE, "threshold": 50, "description": "last one"}})
    order = ids(tmp_path)
    rid = order[-2]
    assert a.action("rule_enable", {"id": rid, "on": False})["ok"]
    a.router.reply = RULE2
    r = a.action("parse", {"text": "GPU over 90, critical"})
    assert r["ok"] and r["kind"] == "rule"
    assert a.action("rule_add", {"rule": r["rule"], "replace": {"kind": "rule", "id": rid}}) == {"ok": True}
    assert ids(tmp_path) == order  # same place, same id
    got = RuleSet(tmp_path / "r.json").get(rid)
    assert got.threshold == 90 and got.description == "GPU over 90, critical" and got.enabled is False


def test_editing_a_task_starts_its_schedule_again(tmp_path):
    a = panel(tmp_path, TASK, "task")
    a.action("task_add", {"task": a.action("task_parse", {"text": "every morning at 9"})["task"]})
    ts = TaskStore(tmp_path / "t.json")
    t = ts.tasks[0]
    t.last_run, t.last_result, t.pending = 1_000_000.0, "old answer", True
    ts.save()
    a.router.reply = TASK2
    r = a.action("parse", {"text": "Friday 18:30 weekly report"})
    assert r["ok"] and r["kind"] == "task"
    assert a.action("task_add", {"task": r["task"], "replace": {"kind": "task", "id": t.id}})["ok"]
    after = TaskStore(tmp_path / "t.json").tasks
    assert [x.id for x in after] == [t.id]
    new = after[0]
    assert new.cron == "30 18 * * 5" and new.prompt == "weekly report" and new.description == "Friday 18:30 weekly report"
    # the old run belongs to the old schedule: the new one waits for its own time
    assert new.last_run is None and new.last_result == "" and new.pending is False and new.enabled


def test_an_off_task_stays_off_after_an_edit(tmp_path):
    a = panel(tmp_path, TASK, "task")
    a.action("task_add", {"task": a.action("task_parse", {"text": "nine"})["task"]})
    tid = TaskStore(tmp_path / "t.json").tasks[0].id
    a.action("task_enable", {"id": tid, "on": False})
    a.router.reply = TASK2
    a.action("task_add", {"task": a.action("task_parse", {"text": "friday"})["task"], "replace": {"kind": "task", "id": tid}})
    assert TaskStore(tmp_path / "t.json").get(tid).enabled is False


def test_a_rule_that_now_reads_as_a_task_moves(tmp_path):
    a = panel(tmp_path, RULE)
    a.action("rule_add", {"rule": {**RULE, "description": "gpu"}})
    rid = ids(tmp_path)[-1]
    a.router.reply, a.router.kind = TASK, "task"
    r = a.action("parse", {"text": "every morning at 9 summarize Discord"})
    assert r["kind"] == "task"
    assert a.action("task_add", {"task": r["task"], "replace": {"kind": "rule", "id": rid}})["ok"]
    assert rid not in ids(tmp_path)
    assert [t.prompt for t in TaskStore(tmp_path / "t.json").tasks] == ["summarize Discord"]


def test_a_task_that_now_reads_as_a_rule_moves(tmp_path):
    a = panel(tmp_path, TASK, "task")
    a.action("task_add", {"task": a.action("task_parse", {"text": "nine"})["task"]})
    tid = TaskStore(tmp_path / "t.json").tasks[0].id
    a.router.reply, a.router.kind = RULE2, "rule"
    r = a.action("parse", {"text": "tell me when the GPU goes over 90"})
    assert a.action("rule_add", {"rule": r["rule"], "replace": {"kind": "task", "id": tid}})["ok"]
    assert TaskStore(tmp_path / "t.json").tasks == []
    assert RuleSet(tmp_path / "r.json").rules[-1].threshold == 90


def test_editing_one_that_is_gone_saves_nothing(tmp_path):
    a = panel(tmp_path, RULE)
    before = ids(tmp_path)
    r = a.action("rule_add", {"rule": RULE, "replace": {"kind": "rule", "id": "nope"}})
    assert r == {"ok": False, "error": "no such rule"} and ids(tmp_path) == before
    r = a.action("task_add", {"task": TASK, "replace": {"kind": "task", "id": "nope"}})
    assert r == {"ok": False, "error": "no such task"} and TaskStore(tmp_path / "t.json").tasks == []
    r = a.action("task_add", {"task": TASK, "replace": {"kind": "rule", "id": "nope"}})
    assert r == {"ok": False, "error": "no such rule"} and TaskStore(tmp_path / "t.json").tasks == []
    r = a.action("task_add", {"task": TASK, "replace": {"kind": "feed", "id": "x"}})
    assert not r["ok"] and TaskStore(tmp_path / "t.json").tasks == []


def test_an_invalid_new_reading_leaves_the_old_one(tmp_path):
    a = panel(tmp_path, RULE)
    a.action("rule_add", {"rule": {**RULE, "description": "keep"}})
    rid = ids(tmp_path)[-1]
    assert not a.action("rule_add", {"rule": {**RULE, "op": "~"}, "replace": {"kind": "rule", "id": rid}})["ok"]
    assert not a.action("task_add", {"task": {"cron": "0 0 30 2 *", "prompt": "x"}, "replace": {"kind": "rule", "id": rid}})["ok"]
    assert RuleSet(tmp_path / "r.json").get(rid).description == "keep"


def test_the_replace_helpers_keep_the_place_and_the_owner(tmp_path):
    ts = TaskStore(tmp_path / "t.json")
    a, b = ts.add(ScheduledTask(cron="0 9 * * *", prompt="a")), ts.add(ScheduledTask(cron="0 9 * * *", prompt="b"))
    a.host, a.account = "cloud", ""
    ts.save()
    new = ScheduledTask(cron="0 10 * * *", prompt="a2")
    assert TaskStore(tmp_path / "t.json").replace(a.id, new) is not None
    got = TaskStore(tmp_path / "t.json").tasks
    assert [t.prompt for t in got] == ["a2", "b"] and got[0].id == a.id and got[0].host == "cloud"
    assert TaskStore(tmp_path / "t.json").replace("nope", new) is None and b.id
