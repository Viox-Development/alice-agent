"""The quick notes list: an older answer that comes late is not drawn over a newer one."""

from __future__ import annotations

import shutil
import subprocess

import pytest

from alice.app.statics import STATIC

PAGE = r"""
const assert = require("assert");
const src = require("fs").readFileSync(process.argv[1], "utf8").replace(/\r/g, "");
const from = src.indexOf("function kasaNotesTab(");
const body = src.slice(from, src.indexOf("\n}\n", from) + 2);
const asks = [], drawn = [];
const node = () => ({ value: "", on: {}, classList: { add() {} }, append() {}, appendChild() {},
  replaceChildren(head) { drawn.push(head); }, addEventListener(type, f) { this.on[type] = f; } });
const field = node();
let later = null;
new Function("el", "_", "sxField", "sxText", "sxEmpty", "sxEntry", "sxBtn", "sxItem", "api", "setTimeout", "clearTimeout",
  body + "\nkasaNotesTab({ append() {} });")(node, (s, o) => s.replace("{n}", o ? o.n : ""), () => field,
  (tag, cls, text) => text, node, node, node, node, () => new Promise((ok) => asks.push(ok)), (f) => { later = f; }, () => {});
(async () => {
  field.value = "milk";
  field.on.input();
  later();
  assert.strictEqual(asks.length, 2);
  asks[1]({ notes: [], total: 0 });
  asks[0]({ notes: [], total: 7 });
  await new Promise((ok) => setImmediate(ok));
  assert.deepStrictEqual(drawn, ["Matching (0)"]);
})().catch((e) => { console.error(e); process.exit(1); });
"""


@pytest.mark.skipif(not shutil.which("node"), reason="node is not installed")
def test_a_late_older_answer_is_not_drawn():
    r = subprocess.run(["node", "-e", PAGE, str(STATIC / "kasa.js")], capture_output=True, text=True, timeout=60)
    assert r.returncode == 0, r.stderr
