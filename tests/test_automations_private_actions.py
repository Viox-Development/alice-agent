"""/api/automations/action must only reach the panel's actions, not Python's own methods.

The action name comes from the request and is looked up as "_" + name. "_init__" used to reach __init__ and
reset the panel (its router became the request), and "_class__" built a new panel object, which can't be sent
back as JSON. Either way the request returned no {"ok": ...} answer and the server failed.
"""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from alice.app.automations import Automations


@pytest.mark.parametrize("name", ["_init__", "_class__", "_repr__", "_getattribute__", "_rule_rm"])
def test_names_starting_with_underscore_are_unknown_actions(tmp_path, name):
    router = SimpleNamespace()
    a = Automations(router, "cfg", rules_path=tmp_path / "r.json", tasks_path=tmp_path / "t.json")
    r = a.action(name, {"text": "x"})
    assert r == {"ok": False, "error": f"unknown action: {name}"}
    assert a.router is router and a.cfg == "cfg" and a.rules_path == tmp_path / "r.json"


def test_real_actions_still_work(tmp_path):
    a = Automations(SimpleNamespace(), rules_path=tmp_path / "r.json", tasks_path=tmp_path / "t.json")
    assert a.action("rule_rm", {"id": "none"}) == {"ok": False, "error": "no such rule"}
