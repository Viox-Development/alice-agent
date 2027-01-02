"""Settings, Automations: the list of wakes (#1970), one written as a sentence, and the button that plays an event."""

from __future__ import annotations

import json
from types import SimpleNamespace

import pytest

from alice.app.automations import Automations, sentence_kind
from alice.core.wakes import Wake, Wakes
from alice.happened import Happening
from tests.test_app import app  # noqa: F401 - the app fixture

SID = "20270102-120000-abcd"


class Router:
    def __init__(self, kind, reply):
        self.kind, self.reply, self.asked = kind, reply, []

    def chat(self, role, messages, **kw):
        text = messages[0]["content"]
        self.asked.append(text)
        return SimpleNamespace(text=self.kind if "Reply with one word" in text else self.reply if isinstance(self.reply, str) else json.dumps(self.reply))


@pytest.fixture
def made(tmp_path):
    def make(kind="wake", reply=""):
        wakes = Wakes(lambda *a: "", lambda *a: None, path=tmp_path / "w.json")
        wakes.sync = True
        return Automations(Router(kind, reply), rules_path=tmp_path / "r.json", tasks_path=tmp_path / "t.json", wakes=wakes), wakes

    return make


def test_a_sentence_is_shown_first_and_saved_when_the_user_agrees(made, tmp_path):
    a, wakes = made(reply={"on": "file", "target": str(tmp_path / "*.zip"), "task": "Unpack it", "every": True, "modes": ["!flight"], "junk": 1})
    r = a.action("parse", {"text": "when a zip arrives, unpack it"})
    assert r["ok"] and r["kind"] == "wake" and wakes.rows == []
    v = r["view"]
    assert v["text"] == "when a zip arrives, unpack it" and v["then"] == "starts a task" and v["only_if"] == "you are not in a game" and v["every"]
    assert a.action("wake_add", {"wake": r["wake"]}) == {"ok": True}
    w, = wakes.rows
    assert w.sid == "" and w.target.endswith("*.zip") and a.view()["wakes"][0]["id"] == w.id


@pytest.mark.parametrize("reply, why", [("no idea", "Couldn't read this"), ({"on": "moon", "task": "x"}, "unknown event"), ({"on": "file", "task": "x"}, "needs a path")])
def test_a_sentence_that_cannot_be_read_says_why(made, reply, why):
    a, wakes = made(reply=reply)
    r = a.action("parse", {"text": "hm"})
    assert not r["ok"] and why in r["error"] and wakes.rows == []
    assert a.action("wake_parse", {"text": " "})["error"] == "empty"


def test_a_sentence_about_what_is_not_there_says_so(made):
    a, wakes = made(reply={"on": "pr", "target": "o/r#12", "result": "fail", "task": "Look at why"})
    wakes.pull = lambda target: {"state": "open"}
    r = a.action("parse", {"text": "when the tests of my PR fail look why"})
    assert r["ok"] and r["view"]["when"].startswith("the checks of o/r#12") and "one of the feeds brings something: none" in a.router.asked[-1]
    wakes.pull = lambda target: 1 / 0
    assert a.action("parse", {"text": "x"})["error"] == "o/r#12 can't be looked at. Check its name and the connection."


def test_the_three_kinds_and_no_wake_without_the_app(made):
    assert [sentence_kind("x", Router(k, "")) for k in ("Task", "rule.", "WAKE", "?")] == ["task", "rule", "wake", "rule"]
    a, _wakes = made(reply={"metric": "pc.cpu.temp", "op": ">", "threshold": 90, "message": "hot"})
    a.wakes = None
    assert a.action("parse", {"text": "x"})["kind"] == "rule" and a.view()["wakes"] == []


def test_pause_delete_and_undo(made):
    a, wakes = made()
    w = wakes.add(Wake("command", "Look", description="when it ends", sid=SID))
    wakes.offer(Happening("command", "x", sid=SID, ok=True))
    row, = a.view()["wakes"]
    assert (row["status"], row["waiting"], row["text"], row["last"]) == ("on", 1, "when it ends", "")
    assert a.action("wake_enable", {"id": w.id, "on": False})["ok"] and a.view()["wakes"][0]["status"] == "off"
    gone = a.action("wake_rm", {"id": w.id})
    assert wakes.rows == [] and a.action(gone["undo"].pop("action"), gone["undo"])["ok"]
    assert wakes.rows[0].id == w.id and "waiting" not in wakes.rows[0].state
    w.state.update(going=[{"kind": "command"}], going_left=1, tries=3)  # deleted while it was being done
    gone = a.action("wake_rm", {"id": w.id})
    assert a.action(gone["undo"].pop("action"), gone["undo"])["ok"] and not {"going", "going_left", "tries"} & set(wakes.rows[0].state)
    for action in ("wake_rm", "wake_enable", "wake_test"):
        assert a.action(action, {"id": "nope"}) == {"ok": False, "error": "this one is gone already"}


def test_a_rule_or_a_task_edited_into_one_moves_there(made, tmp_path):
    from alice.core.rules import RuleSet
    from alice.core.schedule import TaskStore

    a, wakes = made()
    assert a.action("rule_add", {"rule": {"metric": "pc.cpu.temp", "op": ">", "threshold": 90, "message": "hot"}})["ok"]
    assert a.action("task_add", {"task": {"cron": "0 9 * * *", "prompt": "x"}})["ok"]
    rule, task = RuleSet(a.rules_path).rules[-1], TaskStore(a.tasks_path).tasks[-1]
    for kind, item in (("rule", rule), ("task", task)):
        row = {"on": "command", "task": kind, "then": "new_chat"}
        assert not a.action("wake_add", {"wake": {**row, "on": "moon"}, "replace": {"kind": kind, "id": item.id}})["ok"]  # nothing is lost
        assert a.action("wake_add", {"wake": row, "replace": {"kind": kind, "id": item.id}})["ok"]
    assert [w.task for w in wakes.rows] == ["rule", "task"]
    assert RuleSet(a.rules_path).get(rule.id) is None and TaskStore(a.tasks_path).get(task.id) is None


def test_while_another_alice_looks_after_them_they_are_only_shown(made):
    a, wakes = made()
    w = wakes.add(Wake("command", "Look", sid=SID))
    wakes.mine = False
    assert a.view()["wakes"][0]["id"] == w.id and "Another ALICE" in a.action("wake_enable", {"id": w.id, "on": False})["error"]


def test_the_button_plays_an_event_and_does_nothing(made, tmp_path):
    a, wakes = made()
    w = wakes.add(Wake("task", "Sum it up", result="ok", contains="done", sid=SID))
    assert a.action("wake_test", {"id": w.id, "sample": "all done", "fine": False}) == {"ok": True, "says": "No: it did not end well.", "reads": ""}
    r = a.action("wake_test", {"id": w.id, "sample": "all done", "fine": True})
    assert r["says"] == "Yes." and "Job: Sum it up" in r["reads"] and "all done" in r["reads"] and not w.state
    f = wakes.add(Wake("file", "It is here", then="notify", target=str(tmp_path), match=r"\.zip$", sid=SID))
    assert a.action("wake_test", {"id": f.id, "name": "a.zip"}) == {"ok": True, "says": "Yes.", "reads": "It is here"}
    assert a.action("wake_test", {"id": f.id, "name": "a.txt"})["says"].startswith("No: this is not the event")
    t = wakes.add(Wake("time", "x", target="0 9 * * *", sid=SID))
    assert a.action("wake_test", {"id": t.id})["says"] == "Yes." and a.view()["wakes"][0]["next"]


def test_the_page_gets_them_through_the_server(app):  # noqa: F811
    state, _srv, client, _prov = app
    state.wakes.wakes.add(Wake("command", "Look at why", sid=state.sid))
    row, = client.get("/api/automations").json()["wakes"]
    r = client.post("/api/automations/action", json={"action": "wake_test", "id": row["id"], "sample": "x"}).json()
    assert r["ok"] and "Look at why" in r["reads"]
