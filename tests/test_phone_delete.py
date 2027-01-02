"""The phone follows the one delete rule of #1151: a tap shows the item with Delete inside, Delete goes at once and
the toast offers Undo; the rule a sentence turns into is shown in the readable view, as on the computer."""

from __future__ import annotations

import json
import re
import shutil
import subprocess

import pytest

from alice.app.server import STATIC

MORE = (STATIC / "dm-more.js").read_text(encoding="utf-8")


def _block(name: str) -> str:
    start = MORE.index(f"function {name}(")
    nxt = re.compile(r"\n(?:function \w+\(|/\* -{10})").search(MORE, start + 1)
    return MORE[start:nxt.start() if nxt else len(MORE)]


def test_the_understood_sheet_shows_the_readable_view():
    auto = _block("openAutomations")
    assert "r.view" in auto
    assert "r.rule || r.task" not in auto  # the raw rule has no condition line, the raw task only a cron


def test_rules_tasks_and_notes_delete_by_the_one_rule():
    for name in ("openAutomations", "openNotes"):
        src = _block(name)
        assert "confirmSheet" not in src, name  # what can be put back isn't asked about first
        assert "mxOpenItem(" in src, name
    assert _block("openAutomations").count("mxOpenItem(") == 3  # rules, tasks, and what she waits for (#1970)


def test_a_rule_or_task_can_be_changed_from_the_phone():
    auto = _block("openAutomations")
    assert "change(r, false)" in auto and "change(t, true)" in auto
    assert "{ replace: target }" in auto  # Save replaces the row, as the computer's Edit does


RUN = r"""
const fs = require("fs"), vm = require("vm");
// a Windows checkout has CRLF line ends, and pick() cuts at "\n}\n"
const src = fs.readFileSync(process.argv[2], "utf8").replace(/\r\n/g, "\n");
const pick = (name) => { const a = src.indexOf("function " + name + "("); return src.slice(a, src.indexOf("\n}\n", a) + 3); };
const node = (cls, text) => ({ cls, text, kids: [], on: {}, append(...k) { this.kids.push(...k); }, appendChild(k) { this.kids.push(k); return k; } });
const log = [];
const ctx = {
  _: (s) => s,
  el: (tag, cls, text) => node(cls, text),
  btn: (cls, text, f) => { const b = node(cls, text); b.click = f; return b; },
  openSheet: (build) => { const c = node("sheet"); build(c); ctx.sheet = c; return Promise.resolve(); },
  closeSheet: (v) => log.push(["close", v]),
  toast: (t) => log.push(["toast", t]),
  sxGone: (msg, path, undo, again) => log.push(["gone", msg, path, undo, again === ctx.again]),
  again: () => log.push(["again"]),
};
vm.createContext(ctx);
vm.runInContext(pick("mxDl") + pick("mxOpenItem") + "\nthis.mxOpenItem = mxOpenItem;", ctx);
(async () => {
  ctx.mxOpenItem("Hot GPU", [["Condition", "gpu > 80"], ["Message", ""]], async () => ({ ok: true, undo: { action: "rule_add" } }),
    "rule deleted", ctx.again);
  const dl = ctx.sheet.kids[1], row = ctx.sheet.kids[2];
  const del = row.kids.find((b) => b.text === "Delete");
  await del.click();
  const noChange = row.kids.some((b) => b.text === "Change");
  ctx.mxOpenItem("x", [], async () => ({ ok: false, error: "no such rule" }), "rule deleted", ctx.again, "", () => log.push(["change"]));
  const row2 = ctx.sheet.kids[2];
  row2.kids.find((b) => b.text === "Change").click();
  await row2.kids.find((b) => b.text === "Delete").click();
  console.log(JSON.stringify({ lines: dl.kids.length, noChange, log }));
})();
"""


@pytest.mark.skipif(not shutil.which("node"), reason="node is not installed")
def test_delete_goes_at_once_and_offers_undo(tmp_path):
    script = tmp_path / "run.js"
    script.write_text(RUN, encoding="utf-8")
    r = subprocess.run(["node", str(script), str(STATIC / "dm-more.js")], capture_output=True, text=True, timeout=60)
    assert r.returncode == 0, r.stderr
    out = json.loads(r.stdout)
    assert out["lines"] == 2  # the empty Message line is left out
    assert out["noChange"] is False  # no Change button where nothing can be changed (notes)
    assert out["log"] == [
        ["close", True], ["gone", "rule deleted", "/api/automations/action", {"action": "rule_add"}, True], ["again"],
        ["close", False], ["change"],
        ["close", True], ["toast", "no such rule"],  # a failed delete says why and puts nothing back
    ]
