"""#1120: the server says how a chat note reads ("" plain, "warn", "err") and whether a typed sentence is a task or a
rule, so the phone and the desktop decide by that and not by Turkish (or English) words in the text."""

from __future__ import annotations

import json
import re
from types import SimpleNamespace

from alice.app.automations import Automations, sentence_kind
from alice.app.server import STATIC, AppUI
from alice.notes import Note, level_of

M = (STATIC / "m.js").read_text(encoding="utf-8")
MAIN = (STATIC / "main.js").read_text(encoding="utf-8")


class Bus:
    def __init__(self):
        self.events = []

    def publish(self, ev):
        self.events.append(ev)


def test_a_note_is_still_a_string_and_carries_its_level():
    n = Note("MCP 'x' could not start: boom", "err")
    assert isinstance(n, str) and n == "MCP 'x' could not start: boom"
    assert level_of(n) == "err" and level_of("plain") == "" and level_of("x", "warn") == "warn"
    assert Note("x", "shout").level == "" and level_of("x", "shout") == ""


def test_the_app_publishes_the_level_with_the_note():
    bus = Bus()
    ui = AppUI(bus)
    ui.info("stopped", "warn")
    ui.info(Note("a tool failed", "err"))
    ui.info("Gmail connected")
    assert [(e["text"], e["level"]) for e in bus.events] == [
        ("stopped", "warn"),
        ("a tool failed", "err"),
        ("Gmail connected", ""),
    ]
    assert all(type(e["text"]) is str for e in bus.events)


def test_the_screens_read_the_level_not_the_words():
    for src in (M, MAIN):
        for word in ("hata", "başarısız", "veremedi", "durduruldu", "pazartesi", "sabah"):
            assert not re.search(r"/[^/\n]*\b" + word + r"\b[^/\n]*/i\.test", src), word
    assert 'ev.level === "err"' in M and 'it.level === "err"' in M and 'ev.level === "err"' in MAIN


def test_the_phone_lets_the_server_decide_task_or_rule():
    more = (STATIC / "dm-more.js").read_text(encoding="utf-8")
    assert 'call("parse", { text })' in more and 'r.kind === "task"' in more


class Router:
    def __init__(self, kind, reply):
        self.kind, self.reply = kind, reply

    def chat(self, role, msgs, **kw):
        prompt = msgs[-1]["content"]
        return SimpleNamespace(text=self.kind if prompt.startswith("A desktop assistant") else json.dumps(self.reply))


def test_an_english_schedule_is_a_task_and_a_watch_is_a_rule(tmp_path):
    task = {"cron": "0 9 * * *", "prompt": "Summarize my mail", "catch_up": True}
    a = Automations(Router("task", task), rules_path=tmp_path / "r.json", tasks_path=tmp_path / "t.json")
    r = a.action("parse", {"text": "every morning at 9 summarize my mail"})
    assert r["ok"] and r["kind"] == "task" and r["task"]["cron"] == "0 9 * * *"
    rule = {
        "metric": "pc.gpu.temp",
        "op": ">",
        "threshold": 85,
        "duration": 120,
        "message": "GPU {value}°C",
        "severity": "warn",
    }
    a = Automations(Router(" Rule.", rule), rules_path=tmp_path / "r.json", tasks_path=tmp_path / "t.json")
    r = a.action("parse", {"text": "tell me when the GPU passes 85 for two minutes"})
    assert r["ok"] and r["kind"] == "rule" and r["rule"]["metric"] == "pc.gpu.temp"
    assert not a.action("parse", {"text": "  "})["ok"]
    assert sentence_kind("x", Router("TASK", {})) == "task"
