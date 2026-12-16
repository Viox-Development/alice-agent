"""Settings → Tools → Skills and subagents, the page side (#1158): each row has a switch and Edit, a subagent of yours
also Delete, and New skill / New subagent open one form that saves to the right endpoint. The page's function runs in
node with the kit stubbed; the endpoints themselves are in test_skills_settings.py."""

from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

import pytest

JS = (Path(__file__).resolve().parents[1] / "alice" / "app" / "static" / "settings-alice.js").read_text(encoding="utf-8")
NODE = shutil.which("node")

STUBS = r"""
class El {
  constructor(tag, cls, text) { this.tag = tag; this.className = cls || ""; this.children = []; this.listeners = {};
    this.textContent = text || ""; this.hidden = false; this.value = ""; this.disabled = false; this.title = ""; }
  addEventListener(t, f) { this.listeners[t] = f; }
  appendChild(c) { this.children.push(c); return c; }
  append(...c) { this.children.push(...c); }
  focus() {}
}
const el = (tag, cls, text) => new El(tag, cls, text);
const _ = (s, v) => (v ? s.replace(/\{(\w+)\}/g, (m, k) => v[k]) : s);
const sxText = (tag, cls, text) => el(tag, cls, text);
const sxSection = (page, title) => page.appendChild(el("section", "", title));
const sxField = (ph, v, o) => Object.assign(el(o && o.area ? "textarea" : "input", "sx-field"), { value: v || "", ph });
const sxSelect = (opts, v) => Object.assign(el("select"), { value: v, opts });
const sxNote = (t) => el("p", "sx-note", t);
const sxEmpty = (t) => el("p", "sx-empty", t);
const sxBtn = (label, onClick) => Object.assign(el("button", "sx-btn", label), { click: () => onClick() });
const sxActions = (...b) => { const r = el("div", "sx-actions"); r.append(...b); return r; };
const sxSwitch = (on, onChange, label) => Object.assign(el("button", "sx-sw"), { on, label, flip: () => onChange(!on) });
const sxItem = (title, meta, acts, o) => Object.assign(el("div", "sx-item" + (o && o.off ? " is-off" : ""), title), { meta, acts });
const calls = [], toasts = [];
let redraws = 0, confirmed = true;
const REPLIES = {
  "/api/skills/read": { ok: true, name: "build", description: "builds it", body: "Step one.", where: "other" },
  "/api/subagents": { defs: [{ name: "rev", description: "reviews", prompt: "Review.", tools: ["grep", "git"], model: "fast", max_steps: 30 }] },
};
async function api(url, body) { calls.push([url, body]); return REPLIES[url] || { ok: true, note: "saved!" }; }
async function sxCall(url, body, ok) { calls.push([url, body]); toasts.push(ok); return { ok: true }; }
const toast = (t) => toasts.push(t);
const sxRedraw = () => { redraws += 1; };
const confirmDialog = async () => confirmed;
const setTimeout = (f) => f();
"""


def sx_skills() -> str:
    start = JS.index("function sxSkills(page, d) {")
    return JS[start : JS.index("\n}\n", start) + 3]


def run(script: str) -> dict:
    r = subprocess.run([str(NODE), "-e", STUBS + sx_skills() + script], capture_output=True, text=True,
                       encoding="utf-8", timeout=30)
    assert r.returncode == 0, r.stderr
    return json.loads(r.stdout)


DATA = """
const page = el("div");
sxSkills(page, { skills: [{ name: "build", description: "builds it", path: "/v/build", off: true, where: "other" }],
                 agents: [{ name: "rev", description: "reviews", path: "/h/agents/rev.md", off: false, where: "user" },
                          { name: "vault", description: "x", path: "/v/vault.md", off: false, where: "other" }] });
const sec = page.children[0];
const [bar, form, ...rows] = sec.children;
const labelOf = (row) => row.acts.map((a) => a.textContent || "switch");
const field = (i) => form.children[i].children[1];
"""


@pytest.mark.skipif(NODE is None, reason="needs node")
def test_rows_have_a_switch_and_edit_and_only_your_subagents_delete():
    out = run(DATA + """
console.log(JSON.stringify({ classes: rows.map((r) => r.className), acts: rows.map(labelOf),
  switches: rows.map((r) => r.acts[r.acts.length - 1].on), formHidden: form.hidden, bar: bar.children.map((b) => b.textContent) }));
""")
    assert out["classes"] == ["sx-item is-off", "sx-item", "sx-item"]
    assert out["acts"] == [["Edit", "switch"], ["Edit", "Delete", "switch"], ["Edit", "switch"]]
    assert out["switches"] == [False, True, True] and out["formHidden"] is True
    assert out["bar"] == ["New skill", "New subagent"]


@pytest.mark.skipif(NODE is None, reason="needs node")
def test_switch_sends_the_kind_and_the_new_state():
    out = run(DATA + """
(async () => {
  await rows[0].acts[1].flip();
  await rows[1].acts[2].flip();
  console.log(JSON.stringify({ calls, toasts, redraws }));
})();
""")
    assert out["calls"] == [["/api/skills/switch", {"kind": "skill", "name": "build", "on": True}],
                            ["/api/skills/switch", {"kind": "agent", "name": "rev", "on": False}]]
    assert out["toasts"] == ["build turned on", "rev turned off"] and out["redraws"] == 2


@pytest.mark.skipif(NODE is None, reason="needs node")
def test_editing_a_skill_reads_it_then_saves_the_changes():
    out = run(DATA + """
(async () => {
  await rows[0].acts[0].click();
  const shown = { hidden: form.hidden, name: field(0).value, locked: field(0).disabled, body: field(2).value,
    toolsHidden: form.children[3].hidden, copyNote: !form.children[6].hidden };
  field(2).value = "Step two.";
  await form.children[7].children[0].click();
  console.log(JSON.stringify({ shown, calls, redraws }));
})();
""")
    assert out["shown"] == {"hidden": False, "name": "build", "locked": True, "body": "Step one.", "toolsHidden": True,
                            "copyNote": True}
    assert out["calls"] == [["/api/skills/read", {"name": "build"}],
                            ["/api/skills/save", {"name": "build", "description": "builds it", "body": "Step two.",
                                                  "where": "user"}]]
    assert out["redraws"] == 1


@pytest.mark.skipif(NODE is None, reason="needs node")
def test_editing_a_subagent_keeps_its_tools_model_and_step_limit():
    out = run(DATA + """
(async () => {
  await rows[1].acts[0].click();
  await form.children[7].children[0].click();
  console.log(JSON.stringify({ calls, tools: field(3).value, model: field(4).value }));
})();
""")
    assert out["tools"] == "grep, git" and out["model"] == "fast"
    assert out["calls"][-1] == ["/api/agents/save", {"name": "rev", "description": "reviews", "prompt": "Review.",
                                                     "model": "fast", "max_steps": 30, "where": "user",
                                                     "tools": ["grep", "git"]}]


@pytest.mark.skipif(NODE is None, reason="needs node")
def test_a_new_skill_starts_empty_and_a_refused_save_keeps_the_form():
    out = run(DATA + """
REPLIES["/api/skills/save"] = { ok: false, error: "a description and instructions are needed" };
(async () => {
  await bar.children[0].click();
  const fresh = { name: field(0).value, locked: field(0).disabled, save: form.children[7].children[0].textContent };
  field(0).value = "new-one";
  await form.children[7].children[0].click();
  console.log(JSON.stringify({ fresh, toasts, redraws, hidden: form.hidden }));
})();
""")
    assert out["fresh"] == {"name": "", "locked": False, "save": "Add the skill"}
    assert out["toasts"] == ["a description and instructions are needed"] and out["redraws"] == 0
    assert out["hidden"] is False


@pytest.mark.skipif(NODE is None, reason="needs node")
def test_delete_asks_first():
    out = run(DATA + """
confirmed = false;
(async () => {
  await rows[1].acts[1].click();
  const before = calls.length;
  confirmed = true;
  await rows[1].acts[1].click();
  console.log(JSON.stringify({ before, calls }));
})();
""")
    assert out["before"] == 0 and out["calls"] == [["/api/agents/delete", {"name": "rev"}]]


@pytest.mark.skipif(NODE is None, reason="needs node")
def test_nothing_yet_says_what_the_two_buttons_do():
    out = run("""
const page = el("div");
sxSkills(page, {});
console.log(JSON.stringify(page.children[0].children.map((c) => c.className)));
""")
    assert out == ["sx-actions", "sx-sub sx-form", "sx-empty"]
