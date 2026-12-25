"""Settings → Tools → MCP servers, the page side (#1158): each server shows its command and state with Remove, and
Add a server opens a form whose Try and add asks first, showing the command it will run. The page's function runs in
node with the kit stubbed; the endpoints themselves are in test_mcp_settings.py."""

from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

import pytest

JS = (Path(__file__).resolve().parents[1] / "alice" / "app" / "static" / "settings-alice.js").read_text(encoding="utf-8")
NODE = shutil.which("node")
pytestmark = pytest.mark.skipif(NODE is None, reason="needs node")

STUBS = r"""
const ALICE_WEB = false, webMissing = () => "";
class El {
  constructor(tag, cls, text) { this.tag = tag; this.className = cls || ""; this.children = []; this.hidden = false;
    this.textContent = text || ""; this.value = ""; this.rows = 0; }
  appendChild(c) { this.children.push(c); return c; }
  append(...c) { this.children.push(...c); }
  focus() {}
}
const el = (tag, cls, text) => new El(tag, cls, text);
const _ = (s, v) => (v ? s.replace(/\{(\w+)\}/g, (m, k) => v[k]) : s);
const sxText = (tag, cls, text) => el(tag, cls, text);
const sxSection = (page, title) => page.appendChild(el("section", "", title));
const sxField = (ph, v, o) => Object.assign(el(o && o.area ? "textarea" : "input", "sx-field"), { value: v || "", ph });
const sxNote = (t) => el("p", "sx-note", t);
const sxEmpty = (t) => el("p", "sx-empty", t);
const sxBtn = (label, onClick) => Object.assign(el("button", "sx-btn", label), { click: () => onClick() });
const sxActions = (...b) => { const r = el("div", "sx-actions"); r.append(...b); return r; };
const sxItem = (title, meta, acts, o) => Object.assign(el("div", "sx-item", title), { meta, acts, dot: o && o.dot });
const calls = [], toasts = [], asked = [];
let redraws = 0, confirmed = true, addReply = { ok: true, tools: ["mcp__gh__a", "mcp__gh__b"] };
const SERVERS = [
  { name: "files", command: "npx", args: ["-y", "server-files"], enabled: true, running: true, tools: 4 },
  { name: "old", command: "uvx", args: [], enabled: false, running: false, tools: 0 },
  { name: "broken", command: "nope", args: ["x"], enabled: true, running: false, tools: 0 },
];
async function api(url, body) { calls.push([url, body]); return url === "/api/mcp" ? { servers: SERVERS } : addReply; }
async function sxCall(url, body, ok) { calls.push([url, body]); toasts.push(ok); return { ok: true }; }
const toast = (t) => toasts.push(t);
const sxRedraw = () => { redraws += 1; };
const confirmDialog = async (title, text) => { asked.push([title, text]); return confirmed; };
const setTimeout = (f) => f();
"""


def run(script: str) -> dict:
    start = JS.index("async function sxMcp(page) {")
    fn = JS[start : JS.index("\n}\n", start) + 3]
    body = "(async () => { const page = el('div'); await sxMcp(page); const sec = page.children[0];" \
           " const [bar, form, ...rows] = sec.children; const field = (i) => form.children[i].children[1];" + script + "})();"
    r = subprocess.run([str(NODE), "-e", STUBS + fn + body], capture_output=True, text=True, encoding="utf-8",
                       timeout=30)
    assert r.returncode == 0, r.stderr
    return json.loads(r.stdout)


def test_each_server_shows_its_command_its_state_and_remove():
    out = run("""console.log(JSON.stringify({ title: sec.textContent, hidden: form.hidden, bar: bar.children[0].textContent,
      rows: rows.map((r) => [r.textContent, r.meta, r.dot, r.acts.map((a) => a.textContent)]) }));""")
    assert out["title"] == "MCP servers (3)" and out["hidden"] is True and out["bar"] == "Add a server"
    assert out["rows"] == [["files", "npx -y server-files · 4 tools", "ok", ["Remove"]],
                           ["old", "uvx · off in config.toml", "off", ["Remove"]],
                           ["broken", "nope x · didn't start; see Health", "bad", ["Remove"]]]


def test_add_asks_first_showing_the_command_then_sends_the_form():
    out = run("""
      bar.children[0].click();
      field(0).value = " gh "; field(4).value = "npx"; field(5).value = "-y @mcp/github"; field(6).value = "A=${A}";
      await form.children[7].children[0].click();
      console.log(JSON.stringify({ shown: !form.hidden, asked, calls, toasts, redraws }));""")
    assert out["shown"] is True
    assert out["asked"] == [["Start gh?", "ALICE runs this program on this computer and asks it for its tools: npx -y @mcp/github"]]
    assert out["calls"][1] == ["/api/mcp/add", {"name": "gh", "command": "npx", "args": "-y @mcp/github", "env": "A=${A}"}]
    assert out["toasts"] == ["gh added · 2 tools"] and out["redraws"] == 1


def test_saying_no_runs_nothing_and_an_error_is_shown():
    out = run("""
      field(0).value = "gh"; field(4).value = "npx";
      confirmed = false;
      await form.children[7].children[0].click();
      const first = calls.length;
      confirmed = true; addReply = { ok: false, error: "gh didn't start: boom" };
      await form.children[7].children[0].click();
      field(4).value = "";
      await form.children[7].children[0].click();
      console.log(JSON.stringify({ first, calls: calls.length, toasts, redraws }));""")
    assert out["first"] == 1 and out["calls"] == 2  # only the list, then the one add that was confirmed
    assert out["toasts"] == ["gh didn't start: boom", "a name and an address or a command are needed"] and out["redraws"] == 0


def test_remove_asks_then_removes_and_redraws():
    out = run("""
      await rows[0].acts[0].click();
      confirmed = false;
      await rows[1].acts[0].click();
      console.log(JSON.stringify({ asked: asked.map((a) => a[0]), calls: calls.slice(1), toasts, redraws }));""")
    assert out["asked"] == ["Remove files?", "Remove old?"]
    assert out["calls"] == [["/api/mcp/remove", {"name": "files"}]]
    assert out["toasts"] == ["files removed"] and out["redraws"] == 1


def test_an_address_is_asked_about_as_an_address_and_sent_without_a_command():
    out = run("""
      field(0).value = "notion"; field(1).value = "https://mcp.example.com/mcp"; field(2).value = " k ";
      await form.children[7].children[0].click();
      console.log(JSON.stringify({ asked, calls: calls.slice(1), type: field(2).ph }));""")
    assert out["asked"][0][0] == "Connect notion?" and "https://mcp.example.com/mcp" in out["asked"][0][1]
    assert out["calls"] == [["/api/mcp/add", {"name": "notion", "url": "https://mcp.example.com/mcp", "key": "k"}]]


def test_a_server_with_a_sign_in_page_can_be_signed_in_to_again():
    out = run("""
      SERVERS.splice(0, 3, { name: "n", url: "https://a.example/mcp", key: false, command: "", args: [], enabled: true, running: false, tools: 0 },
        { name: "k", url: "https://b.example/mcp", key: true, command: "", args: [], enabled: true, running: true, tools: 2 });
      const p2 = el("div"); await sxMcp(p2); const [, , a, b] = p2.children[0].children;
      await a.acts[0].click();
      console.log(JSON.stringify({ a: a.acts.map((x) => x.textContent), b: b.acts.map((x) => x.textContent), meta: b.meta, last: calls.at(-1) }));""")
    assert out["a"] == ["Sign in", "Remove"] and out["b"] == ["Remove"]
    assert out["meta"] == "https://b.example/mcp · 2 tools" and out["last"] == ["/api/mcp/signin", {"name": "n"}]
