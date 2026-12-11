"""An automation whose file can't be written answers with an error instead of failing the request.

Saving a rule or task, or creating feeds.toml, raised OSError straight out of Automations.action, which only
caught ValueError, TypeError and KeyError, so /api/automations/action failed with no message on the page.
"""

from __future__ import annotations

import json
from types import SimpleNamespace

from alice.app.automations import Automations

RULE = {"metric": "pc.gpu.temp", "op": ">", "threshold": 85, "message": "hot"}
TASK = {"cron": "0 9 * * *", "prompt": "summarize"}


def blocked(tmp_path):
    (tmp_path / "file").write_text("not a folder", encoding="utf-8")
    return tmp_path / "file" / "inside"  # a folder can't be made under a file


def test_rule_and_task_that_cannot_be_saved(tmp_path):
    where = blocked(tmp_path)
    a = Automations(SimpleNamespace(), rules_path=where / "r.json", tasks_path=where / "t.json")
    r = a.action("rule_add", {"rule": json.loads(json.dumps(RULE))})
    assert r["ok"] is False and r["error"]
    r = a.action("task_add", {"task": TASK})
    assert r["ok"] is False and r["error"]


def test_feeds_file_that_cannot_be_created(tmp_path, monkeypatch):
    from alice.core import feeds as feeds_mod

    monkeypatch.setattr(feeds_mod, "feeds_path", lambda: blocked(tmp_path) / "feeds.toml")
    r = Automations(SimpleNamespace()).action("feed_open", {})
    assert r["ok"] is False and r["error"]
