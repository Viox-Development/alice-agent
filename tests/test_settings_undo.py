"""One delete rule in Settings (#1151): what can be put back is deleted at once with an Undo on the toast, what can't
asks first. The server hands back what it deleted so Undo can put it back in its place, the same as before."""

from __future__ import annotations

import re
from pathlib import Path

from alice import hooks as hk
from alice.app.automations import Automations
from alice.app.journal import Journal
from alice.config import Config, default_config_dict
from alice.core.rules import Rule, RuleSet
from alice.core.schedule import ScheduledTask, TaskStore
from alice.extras import notes

STATIC = Path(__file__).resolve().parents[1] / "alice" / "app" / "static"


def panel(tmp_path):
    return Automations(None, rules_path=tmp_path / "r.json", tasks_path=tmp_path / "t.json")


def rule(rid, text):
    return Rule(id=rid, description=text, metric="pc.gpu.temp", op=">", threshold=80, message=text)


def test_a_deleted_rule_comes_back_in_its_place_with_everything_it_had(tmp_path):
    rs = RuleSet(tmp_path / "r.json")
    rs.rules = []
    for i in range(3):
        rs.add(rule(f"r{i}", f"rule {i}"))
    rs.set_enabled("r1", False)
    before = [r.__dict__.copy() for r in RuleSet(tmp_path / "r.json").rules]
    a = panel(tmp_path)
    r = a.action("rule_rm", {"id": "r1"})
    assert r["ok"] and r["undo"] == {"action": "rule_add", "rule": before[1], "at": 1}
    assert [x.id for x in RuleSet(tmp_path / "r.json").rules] == ["r0", "r2"]
    assert a.action(r["undo"]["action"], r["undo"])["ok"]
    assert [x.__dict__ for x in RuleSet(tmp_path / "r.json").rules] == before


def test_a_deleted_task_comes_back_with_its_last_run(tmp_path):
    ts = TaskStore(tmp_path / "t.json")
    for i in range(3):
        ts.add(ScheduledTask(id=f"t{i}", description=f"task {i}", cron="0 9 * * *", prompt=f"do {i}"))
    t0 = ts.get("t0")
    t0.last_run, t0.last_result = 1700000000.0, "done"
    ts.save()
    before = [t.__dict__.copy() for t in TaskStore(tmp_path / "t.json").tasks]
    a = panel(tmp_path)
    r = a.action("task_rm", {"id": "t0"})
    assert r["ok"] and r["undo"] == {"action": "task_add", "task": before[0], "at": 0}
    assert a.action(r["undo"]["action"], r["undo"])["ok"]
    assert [x.__dict__ for x in TaskStore(tmp_path / "t.json").tasks] == before


def test_undoing_a_default_rule_delete_doesnt_leave_it_marked_as_removed(tmp_path):
    a = panel(tmp_path)
    RuleSet(tmp_path / "r.json").save()  # the defaults, disk-low among them, written once
    r = a.action("rule_rm", {"id": "disk-low"})
    assert r["ok"]
    a.action(r["undo"]["action"], r["undo"])
    again = RuleSet(tmp_path / "r.json")
    assert "disk-low" in {x.id for x in again.rules}
    assert "disk-low" not in again._removed()
    # and deleting it again still keeps it away
    a.action("rule_rm", {"id": "disk-low"})
    assert "disk-low" not in {x.id for x in RuleSet(tmp_path / "r.json").rules}


def test_a_deleted_hook_comes_back_in_its_place(tmp_path):
    hk.add_hook("PostToolUse", "echo one", "edit_file")
    hk.add_hook("PreToolUse", "echo two", "", 12, "block")
    hk.add_hook("PostToolUse", "echo three")
    before = hk.file_hooks()
    a = panel(tmp_path)
    gone = before[1]
    r = a.action("hook_rm", {"index": 1})
    assert r["ok"] and r["undo"] == {"action": "hook_add", "event": gone.event, "command": gone.command,
                                     "matcher": gone.matcher, "timeout": gone.timeout, "on_failure": gone.on_failure,
                                     "at": 1}
    assert hk.file_hooks() == before[:1] + before[2:]
    assert a.action(r["undo"]["action"], r["undo"])["ok"]
    assert hk.file_hooks() == before


def test_a_deleted_note_comes_back_with_its_time_and_order():
    j = Journal(Config(default_config_dict()))
    for ts, text in [(100.0, "first"), (200.0, "second"), (300.0, "third")]:
        notes.add(text, ts=ts)
    r = j.notes_action("remove", {"ts": 200.0})
    assert r["ok"] and r["undo"] == {"action": "restore", "ts": 200.0, "text": "second"}
    assert [n.text for n in notes.all_notes()] == ["first", "third"]
    assert j.notes_action(r["undo"]["action"], r["undo"])["ok"]
    assert [(n.ts, n.text) for n in notes.all_notes()] == [(100.0, "first"), (200.0, "second"), (300.0, "third")]
    # the last note is still the last one, so "delete the last note" in a chat takes the right one
    assert notes.remove_last().text == "third"


def test_restoring_a_note_needs_its_text():
    j = Journal(Config(default_config_dict()))
    assert not j.notes_action("restore", {"ts": 5.0, "text": "  "})["ok"]
    assert notes.all_notes() == []


# ---------------------------------------------------------------------------------------------- the pages
def _delete_buttons(src: str):
    """Every Settings button that takes something away ("d"), with the code that runs when it is pressed."""
    out = []
    for m in re.finditer(r'sxBtn\(_\("(Delete|Remove|Sign out|Delete my voiceprint)"\)', src):
        depth, i = 0, src.index("(", m.start())
        while True:
            c = src[i]
            depth += c == "("
            depth -= c == ")"
            if depth == 0:
                break
            i += 1
        out.append((m.group(1), src[m.start():i + 1]))
    return out


def test_every_delete_in_settings_asks_first_or_offers_undo():
    found = 0
    for f in sorted(STATIC.glob("settings*.js")):
        src = f.read_text(encoding="utf-8")
        for label, body in _delete_buttons(src):
            found += 1
            assert "confirmDialog" in body or "sxGone" in body, f"{f.name}: a {label} button neither asks nor offers Undo:\n{body}"
    # the voiceprint button is made by a helper; it asks too
    alice = (STATIC / "settings-alice.js").read_text(encoding="utf-8")
    assert re.search(r'action === "remove"[^\n]*confirmDialog|confirmDialog\(_\("Delete your voiceprint\?"\)', alice)
    assert found >= 12


def test_the_undo_toast_puts_it_back_and_says_so():
    """The desktop toast takes an action: a button on it runs the undo and the toast goes away."""
    import json
    import shutil
    import subprocess

    import pytest

    node = shutil.which("node")
    if not node:
        pytest.skip("node is not installed")
    app = (STATIC / "app.js").read_text(encoding="utf-8")
    start = app.index("function toast(")
    end = app.index("\n}\n", start) + 3
    kit = (STATIC / "settings.js").read_text(encoding="utf-8")
    s2 = kit.index("function sxGone(")
    e2 = kit.index("\n}\n", s2) + 3
    script = """
const log = [];
class Node { constructor(tag, cls, text) { this.tag = tag; this.className = cls || ""; this.textContent = text || ""; this.kids = []; this.on = {}; }
  appendChild(n) { this.kids.push(n); return n; } replaceChildren(...k) { this.kids = k; this.textContent = k.map((x) => x.textContent || "").join(""); }
  addEventListener(e, f) { this.on[e] = f; } }
const t = new Node("div"); t.hidden = true;
const $ = () => t;
const el = (tag, cls, text) => new Node(tag, cls, text);
const _ = (s) => s;
const timers = [];
const setTimeout = (f, ms) => { timers.push([f, ms]); return timers.length; };
const clearTimeout = () => {};
const document = { createTextNode: (s) => ({ textContent: s }) };
const api = async (path, body) => { log.push([path, body]); return { ok: true }; };
const sxRedraw = () => log.push("redraw");
""" + app[start:end] + kit[s2:e2] + """
(async () => {
  sxGone("rule deleted", "/api/automations/action", { action: "rule_add", rule: { id: "r1" }, at: 1 });
  const btn = t.kids.find((k) => k.tag === "button");
  const shown = !t.hidden, wait = timers[timers.length - 1][1], text = t.kids[0].textContent;
  await btn.on.click();
  await new Promise((r) => setImmediate(r));
  console.log(JSON.stringify({ shown, text, label: btn.textContent, wait, log, after: t.kids[0].textContent }));
})();
"""
    out = subprocess.run([node, "-e", script], capture_output=True, text=True, timeout=30)
    assert out.returncode == 0, out.stderr
    r = json.loads(out.stdout)
    assert r["shown"] and r["text"] == "rule deleted" and r["label"] == "Undo"
    assert r["wait"] >= 5000  # long enough to reach the button
    assert r["log"][0] == ["/api/automations/action", {"action": "rule_add", "rule": {"id": "r1"}, "at": 1}]
    assert "redraw" in r["log"] and r["after"] == "Put back"
