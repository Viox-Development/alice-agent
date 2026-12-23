"""Settings pages for #1158, the page side: Rules and tasks has one box for both, and Edit on a row puts its sentence
back in the box so Save replaces that row; Usage switches between today and the last 7 days and shows the
subscriptions' quotas (read from Model keys and accounts' code). The pages' functions run in node with the kit stubbed; the endpoints are in
test_automations_edit.py and test_usage_week.py."""

from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

import pytest

STATIC = Path(__file__).resolve().parents[1] / "alice" / "app" / "static"
AUTO = (STATIC / "settings-auto.js").read_text(encoding="utf-8")
SYSTEM = (STATIC / "settings-system.js").read_text(encoding="utf-8")
CONNECT = (STATIC / "settings-connect.js").read_text(encoding="utf-8")
NODE = shutil.which("node")
ON_PC = "const ALICE_WEB = false;"  # apart from STUBS: test_web_reach.py takes those for a page in a browser
pytestmark = pytest.mark.skipif(NODE is None, reason="needs node")

STUBS = r"""
class El {
  constructor(tag, cls, text) { this.tag = tag; this.className = cls || ""; this.children = []; this.hidden = false;
    this.textContent = text || ""; this.value = ""; }
  appendChild(c) { this.children.push(c); return c; }
  append(...c) { this.children.push(...c); }
  replaceChildren(...c) { this.children = c; }
  focus() {}
}
const el = (tag, cls, text) => new El(tag, cls, text);
const _ = (s, v) => (v ? s.replace(/\{(\w+)\}/g, (m, k) => v[k]) : s);
const sxText = (tag, cls, text) => el(tag, cls, text);
const sxPage = (title) => el("div", "page", title);
const sxSection = (page, title, note) => page.appendChild(Object.assign(el("section", "", title), { note }));
const sxField = (ph, v) => Object.assign(el("input", "sx-field"), { value: v || "", ph });
const sxEntry = (f, b) => { const r = el("div", "sx-entry"); r.append(f, b); return r; };
const sxEmpty = (t) => el("p", "sx-empty", t);
const sxNote = (t) => el("p", "sx-note", t);
const sxBtn = (label, onClick) => Object.assign(el("button", "sx-btn", label), { click: () => onClick() });
const sxActions = (...b) => { const r = el("div", "sx-actions"); r.append(...b.filter(Boolean)); return r; };
const sxItem = (title, meta, acts, o) => Object.assign(el("div", "sx-item", title), { meta, acts, dot: o && o.dot });
const sxMeter = (f) => Object.assign(el("div", "sx-meter"), { frac: f });
const sxFigures = (list) => Object.assign(el("div", "sx-figs"), { list });
const sxOptions = (opts, value, onPick) => Object.assign(el("div", "sx-opts"), { opts, value, pick: onPick });
const decimal = (t) => t;
const cpUntil = (ts) => "resets " + ts;
const ALICE_LOCALE = "en-GB";
const toasts = [], calls = [], shown = [];
let redraws = 0;
const toast = (t) => toasts.push(t);
const sxRedraw = () => { redraws += 1; };
const showSettings = (id) => shown.push(id);
const text = (n) => [n.textContent, ...(n.children || []).map(text)].join(" ");
"""


def fn(src: str, head: str) -> str:
    start = src.index(head)
    return src[start : src.index("\n}\n", start) + 3]


def node(code: str) -> dict:
    r = subprocess.run([str(NODE), "-e", code], capture_output=True, text=True, encoding="utf-8", timeout=30)
    assert r.returncode == 0, r.stderr
    return json.loads(r.stdout)


def understood(script: str) -> dict:
    replies = r"""
const REPLIES = {
  parse: { ok: true, kind: "rule", rule: { id: "x", condition: "gpu_temp > 85" },
           view: { condition: "GPU over 85", message: "hot", severity: "warn", modes: ["desk"] } },
  rule_add: { ok: true }, task_add: { ok: true },
};
const call = async (action, body) => { calls.push([action, body]); return REPLIES[action]; };
"""
    body = ("(async () => { const box = sxUnderstood(call); const [editing, entry, hint, out] = box.children;"
            " const [field, go] = entry.children;" + script + "})();")
    needs = AUTO[AUTO.index("const sxRuleNeeds") :].splitlines()[0]
    return node(ON_PC + STUBS + replies + needs + fn(AUTO, "function sxUnderstood(call) {") + body)


def test_the_one_box_shows_what_it_understood_and_saves_it():
    out = understood("""
      field.value = "tell me if the GPU stays over 85";
      await go.click();
      const card = out.children[0];
      await card.children[2].children[0].click();
      console.log(JSON.stringify({ head: card.children[0].textContent, card: text(card), calls, toasts, redraws,
        field: field.value }));""")
    assert out["head"] == "What I understood: a rule"
    assert "GPU over 85" in out["card"] and "desk" in out["card"]
    assert out["calls"] == [["parse", {"text": "tell me if the GPU stays over 85"}],
                            ["rule_add", {"rule": {"id": "x", "condition": "gpu_temp > 85"}}]]
    assert out["toasts"] == ["saved"] and out["redraws"] == 1 and out["field"] == ""


def test_edit_puts_the_sentence_back_and_save_replaces_that_row():
    out = understood("""
      box.edit("rule", { id: "r1", text: "warn me when the disk is full" });
      const during = { field: field.value, go: go.textContent, hidden: editing.hidden, note: editing.children[0].textContent };
      await go.click();
      await out.children[0].children[2].children[0].click();
      console.log(JSON.stringify({ during, after: { hidden: editing.hidden, go: go.textContent }, calls }));""")
    assert out["during"] == {"field": "warn me when the disk is full", "go": "Update", "hidden": False,
                             "note": "Editing the rule: warn me when the disk is full"}
    assert out["calls"][1] == ["rule_add", {"rule": {"id": "x", "condition": "gpu_temp > 85"},
                                            "replace": {"kind": "rule", "id": "r1"}}]
    assert out["after"]["hidden"] is True


def test_a_task_that_now_reads_as_a_rule_says_it_moves():
    out = understood("""
      box.edit("task", { id: "t1", text: "check the GPU every morning" });
      await go.click();
      const card = out.children[0];
      console.log(JSON.stringify({ note: card.children[1].textContent }));""")
    assert out["note"] == "This now reads as a rule, so it moves from the tasks to the rules."


def test_cancel_while_editing_goes_back_to_adding():
    out = understood("""
      box.edit("task", { id: "t1", text: "every morning at 9" });
      editing.children[1].click();
      console.log(JSON.stringify({ hidden: editing.hidden, field: field.value, go: go.textContent }));""")
    assert out == {"hidden": True, "field": "", "go": "Add"}


USAGE = r"""
const ROW = { requests: 3, errors: 1, prompt_tokens: 2000, cached_tokens: 1000, completion_tokens: 500 };
let DATA = {
  today: { "a/m": ROW },
  week: { "a/m": { ...ROW, requests: 10 }, "b/n": { requests: 4, errors: 0, prompt_tokens: 0, completion_tokens: 0 } },
  days: [{ day: "2026-12-15", requests: 4, errors: 0, prompt_tokens: 100 }, { day: "2026-12-16", requests: 10, errors: 1, prompt_tokens: 900 }],
};
let CP = { accounts: [
  { name: "c1", email: "me@example.com", provider: "claude", quota: { windows: [{ label: "5 hours", percent: 90, reset: 99 }] } },
  { name: "c2", email: "other@example.com", provider: "claude", quota: {} },
] };
let SETUP = { chatgpt: { logged_in: true, email: "gpt@example.com",
  limits: { primary: { used_percent: 100, reset_at: 77, window_minutes: 300 }, secondary: { used_percent: 10, window_minutes: 10080 } } } };
async function api(url) { calls.push(url); return url === "/api/usage" ? DATA : url === "/api/cliproxy" ? CP : SETUP; }
const SX_DRAW = {};
"""


def usage(script: str) -> dict:
    start = SYSTEM.index('let SX_USAGE_SPAN = "today";')
    end = SYSTEM.index("/* ================================================================== Activity")
    body = "(async () => {" + script + "})();"
    return node(ON_PC + STUBS + USAGE + fn(CONNECT, "async function sxQuotas(page) {") + SYSTEM[start:end] + body)


def test_usage_shows_today_and_the_quotas_with_a_way_to_the_accounts():
    out = usage("""
      const page = await SX_DRAW.usage();
      const secs = page.children.filter((c) => c.tag === "section");
      const quotas = secs.find((s) => s.textContent === "Quotas");
      const rows = quotas.children.filter((c) => c.className === "sx-item");
      quotas.children[quotas.children.length - 1].children[0].click();
      console.log(JSON.stringify({ title: page.textContent, opts: page.children[0].value, secs: secs.map((s) => s.textContent),
        figs: page.children[1].list[0], rows: rows.map((r) => [r.textContent, text(r.meta), r.dot]), shown }));""")
    assert out["title"] == "Usage today" and out["opts"] == "today"
    assert out["secs"] == ["By model", "Quotas"] and out["figs"] == [3, "requests"]
    assert out["rows"][0][0] == "me@example.com · claude" and "5 hours · 90% · resets 99" in out["rows"][0][1]
    assert out["rows"][0][2] == "ok"
    assert out["rows"][1][0] == "gpt@example.com · ChatGPT" and out["rows"][1][2] == "bad"
    assert "5-hour · 100% · resets 77" in out["rows"][1][1] and "weekly · 10%" in out["rows"][1][1]
    assert len(out["rows"]) == 2  # an account with no measured window has no row
    assert out["shown"] == ["apikeys"]


def test_the_week_adds_a_bar_per_day_and_sums_the_seven_days():
    out = usage("""
      let page = await SX_DRAW.usage();
      page.children[0].pick("week");
      page = await SX_DRAW.usage();
      const secs = page.children.filter((c) => c.tag === "section");
      const days = secs.find((s) => s.textContent === "By day").children;
      console.log(JSON.stringify({ redraws, title: page.textContent, opts: page.children[0].value, secs: secs.map((s) => s.textContent),
        figs: page.children[1].list[0], days: days.map((d) => [d.meta, d.acts[0].children[0].frac, d.dot]) }));""")
    assert out["redraws"] == 1 and out["title"] == "Usage this week" and out["opts"] == "week"
    assert out["secs"] == ["By day", "By model", "Quotas"] and out["figs"] == [14, "requests"]
    assert out["days"] == [["4 requests · 0 errors · 0.1k input", 0.4, ""], ["10 requests · 1 errors · 0.9k input", 1, "warn"]]


def test_nothing_used_and_nothing_measured_says_so():
    out = usage("""
      DATA = { today: {}, week: {}, days: [] }; CP = null; SETUP = null;
      const page = await SX_DRAW.usage();
      console.log(JSON.stringify({ all: text(page) }));""")
    assert "No requests today yet." in out["all"] and "No subscription has measured a quota yet." in out["all"]
