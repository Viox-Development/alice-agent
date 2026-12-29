"""The commands taken from Claude Code's list (code.claude.com/docs/en/commands) that fit ALICE, on every screen.

* New: /simplify (a message to the model, like /review), /copy, /export, /rename, /resume, /status, /context, /diff,
  /recap, /stop, /doctor, /config, /permissions, /tasks, /theme and /update in the command list.
* Claude Code's other names: /cost and /stats (/usage), /undo and /checkpoint (/rewind), /effort (/think), /cd (/cwd),
  /settings (/config), /quit (/exit).
* The terminal runs what it can and says "works in the ALICE window" for the rest; the phone does the same for the
  computer; the quick bar knows the names so it says where they work instead of "unknown command".

The page code runs in Node with the page's own functions cut out of the files and small stand-ins for the rest.
"""

from __future__ import annotations

import io
import json
import re
import shutil
import subprocess
from pathlib import Path
from types import SimpleNamespace

import pytest
from rich.console import Console

from alice import cli, commands
from alice import session as sess
from alice.permissions import Permissions
from alice.providers.router import Router
from alice.tools.base import ToolContext
from tests.conftest import make_config

STATIC = Path(__file__).resolve().parents[1] / "alice" / "app" / "static"
needs_node = pytest.mark.skipif(shutil.which("node") is None, reason="needs node")

NEW = ["simplify", "copy", "export", "rename", "resume", "status", "context", "diff", "recap", "stop", "doctor",
       "config", "permissions", "tasks", "theme", "update", "free"]


# ------------------------------------------------------------------------------------------------ the catalog
def test_new_commands_are_in_the_list_with_a_description(tmp_path):
    names = {c["name"]: c["description"] for c in commands.catalog(tmp_path)}
    for n in NEW:
        assert names.get(n), n


def test_aliases_point_at_existing_commands():
    for alias, target in commands.ALIASES.items():
        assert target in commands.BUILTINS or target == "exit", (alias, target)  # /exit is the terminal's own
        assert alias not in commands.BUILTINS, alias  # an alias is not listed twice
    assert commands.canonical("COST") == "usage" and commands.canonical("Undo") == "rewind"
    assert commands.canonical("effort") == "think" and commands.canonical("cd") == "cwd"
    assert commands.canonical("sessions") == "sessions"  # /sessions lists, /resume loads: not the same
    assert commands.canonical("whatever") == "whatever"


def test_simplify_is_a_message_to_the_model(tmp_path):
    p = commands.builtin_prompt("/simplify alice/cli.py")
    assert p and "alice/cli.py" in p and "behavior" in p
    assert "uncommitted changes" in commands.builtin_prompt("/simplify")
    # the user's own /simplify wins, as their /review does
    d = tmp_path / ".alice" / "commands"
    d.mkdir(parents=True)
    (d / "simplify.md").write_text("Benim: $ARGUMENTS", encoding="utf-8")
    assert commands.expand_custom("/simplify x", tmp_path) == "Benim: x"
    assert "simplify" in commands.OVERRIDABLE


def test_writing_style_asks_before_it_reads_and_keeps_only_style():
    from alice.config import alice_home

    p = commands.builtin_prompt("/writing-style only my mails to friends")
    assert "only my mails to friends" in p and "read nothing before I say yes" in p and "no names" in p
    assert str(alice_home() / "skills" / "my-writing-style" / "SKILL.md") in p


def test_verify_uses_the_program_and_keeps_away_from_real_data():
    p = commands.builtin_prompt("/verify the login page")
    assert "the login page" in p and "never the user's real" in p and "COULDN'T CHECK" in p and "run-<project>" in p
    assert "uncommitted changes" in commands.builtin_prompt("/verify")


# ------------------------------------------------------------------------------------------------ session helpers
def test_replies_one_string_per_turn():
    msgs = [{"role": "system", "content": "s"},
            {"role": "user", "content": "ilk"},
            {"role": "assistant", "content": "Bakıyorum."},
            {"role": "tool", "content": "çıktı"},
            {"role": "assistant", "content": "Bitti."},
            {"role": "user", "content": "devam et", "_nudge": True},  # not the user's: same turn
            {"role": "assistant", "content": "  Bir şey daha.  "},
            {"role": "user", "content": "ikinci"},
            {"role": "assistant", "content": ""},
            {"role": "assistant", "content": [{"type": "text", "text": "liste"}]},
            {"role": "user", "content": "üçüncü"},
            {"role": "assistant", "content": "Son yanıt"}]
    assert sess.replies(msgs) == ["Bakıyorum.\n\nBitti.\n\nBir şey daha.", "Son yanıt"]
    assert sess.replies([{"role": "system", "content": "s"}]) == []


def test_recap_needs_a_conversation_and_a_model():
    short = [{"role": "system", "content": "s"}, {"role": "user", "content": "a"}]
    assert sess.recap_prompt(short) == ""
    long = short + [{"role": "assistant", "content": "b"}, {"role": "user", "content": "c"},
                    {"role": "assistant", "content": "d"}]
    assert "ALICE: d" in sess.recap_prompt(long)
    ok = SimpleNamespace(chat=lambda role, m, max_tokens: SimpleNamespace(text=" Testler\n geçti. "))
    assert sess.recap_text(ok, long) == "Testler geçti."
    bad = SimpleNamespace(chat=lambda *a, **k: (_ for _ in ()).throw(RuntimeError("down")))
    assert sess.recap_text(bad, long) == ""
    assert sess.recap_text(ok, short) == ""


def test_recap_of_another_chat(workdir, monkeypatch):
    """/recap on the phone asks for its own chat, which may be only on disk."""
    from tests.test_app_server_rest import _state

    state = _state(workdir)
    try:
        msgs = [{"role": "user", "content": "a"}, {"role": "assistant", "content": "b"},
                {"role": "user", "content": "c"}, {"role": "assistant", "content": "d"}]
        monkeypatch.setattr(sess, "load", lambda sid=None: (sid, msgs) if sid == "disk-chat-1" else None)
        monkeypatch.setattr(sess, "recap_text", lambda router, m: f"{len(m)} mesaj")
        assert state.recap("disk-chat-1") == {"text": "5 mesaj"}
        assert state.recap("no-such-chat") == {"text": ""}
        assert state.recap("../bad") == {"text": ""}
        assert state.recap() == {"text": ""}  # the chat in front is empty
    finally:
        state.shutdown()


# ------------------------------------------------------------------------------------------------ the terminal
@pytest.fixture
def out(monkeypatch):
    buf = io.StringIO()
    monkeypatch.setattr(cli, "console", Console(file=buf, width=200, highlight=False, color_system=None))
    return buf.getvalue


@pytest.fixture
def env(workdir):
    cfg = make_config({"brain": ["a:m1"], "fast": ["a:f"]})
    router = Router(cfg, lists={})
    ctx = ToolContext(cwd=workdir, config=cfg)
    agent = SimpleNamespace(permissions=Permissions("auto"), tools={}, memory=None, config=cfg, compact_at=50000,
                            messages=[{"role": "system", "content": "sys"},
                                      {"role": "user", "content": "selam"},
                                      {"role": "assistant", "content": "Merhaba!"},
                                      {"role": "user", "content": "nasılsın"},
                                      {"role": "assistant", "content": "İyiyim."}],
                            checkpoints={}, context_tokens=lambda: 1500)
    return cfg, router, ctx, agent


def _slash(env, text):
    cfg, router, ctx, agent = env
    return cli.handle_slash(text, agent, router, ctx, cfg)


def test_copy_last_and_nth_reply(env, out, monkeypatch):
    got = []
    monkeypatch.setattr(cli, "copy_to_clipboard", lambda t: got.append(t) or True)
    _slash(env, "/copy")
    _slash(env, "/copy 2")
    _slash(env, "/copy 5")
    assert got == ["İyiyim.", "Merhaba!"]
    text = out()
    assert "Copied (7 characters)" in text and "No reply to copy" in text


def test_copy_without_a_clipboard_prints_the_reply(env, out, monkeypatch):
    monkeypatch.setattr(cli, "copy_to_clipboard", lambda t: False)
    _slash(env, "/copy")
    assert "No clipboard here" in out() and "İyiyim." in out()


def test_clipboard_helper(monkeypatch):
    import sys

    got = []
    monkeypatch.setitem(sys.modules, "pyperclip", SimpleNamespace(copy=got.append))
    assert cli.copy_to_clipboard("x") is True and got == ["x"]
    monkeypatch.setitem(sys.modules, "pyperclip", SimpleNamespace(copy=lambda t: (_ for _ in ()).throw(OSError())))
    assert cli.copy_to_clipboard("x") is False


def test_export_writes_markdown_and_never_overwrites(env, out):
    _slash(env, "/export sohbet.md")
    path = env[2].cwd / "sohbet.md"
    assert path.exists() and "Merhaba!" in path.read_text(encoding="utf-8")
    path.write_text("benim", encoding="utf-8")
    _slash(env, "/export sohbet.md")
    assert path.read_text(encoding="utf-8") == "benim" and "already exists" in out()
    _slash(env, "/export")  # no name: from the first message
    assert (env[2].cwd / "selam.md").exists()


def test_export_of_an_empty_chat(env, out):
    env[3].messages = env[3].messages[:1]
    _slash(env, "/export")
    assert "This chat is empty" in out()


def test_rename(env, out, monkeypatch):
    cfg, router, ctx, agent = env
    _slash(env, "/rename Yeni ad")
    assert "not saved yet" in out()
    ctx.state[cli.kasa.SESSION_KEY] = "s-1"
    meta = {}
    monkeypatch.setattr(sess, "set_meta", lambda sid, **kw: meta.update({sid: kw}))
    monkeypatch.setattr(sess, "ensure_title", lambda router, sid, messages: "Otomatik ad")
    _slash(env, "/rename Yeni ad")
    assert meta == {"s-1": {"title": "Yeni ad"}} and "Chat name: Yeni ad" in out()
    _slash(env, "/rename")
    assert meta == {"s-1": {"title": ""}} and "Chat name: Otomatik ad" in out()


def test_status_context_diff_recap_stop_doctor_config(env, out, monkeypatch):
    monkeypatch.setattr(cli, "doctor", lambda cfg: cli.console.print("DOCTOR"))
    monkeypatch.setattr(sess, "recap_text", lambda router, m: "Selamlaştık.")
    for c in ("/status", "/context", "/diff", "/recap", "/stop", "/doctor", "/config"):
        assert _slash(env, c) is None
    text = out()
    assert "Permission mode" in text and "auto" in text and "1,500 of" in text
    assert "%" in text and "/compact does it now" in text
    assert "ALICE has changed no files in this chat" in text
    assert "Selamlaştık." in text and "Nothing is running" in text and "DOCTOR" in text
    assert "Settings file:" in text


def test_recap_of_a_short_chat(env, out, monkeypatch):
    monkeypatch.setattr(sess, "recap_text", lambda router, m: "")
    _slash(env, "/recap")
    assert "Nothing to sum up yet" in out()


def test_diff_shows_what_alice_changed(env, out, monkeypatch):
    from alice.app import server

    monkeypatch.setattr(server, "session_changes", lambda cps, cwd: [
        {"path": "a.py", "binary": False, "diff": "--- a/a.py\n+++ b/a.py\n@@ -1 +1 @@\n-eski\n+yeni\n"},
        {"path": "logo.png", "binary": True, "diff": ""}])
    _slash(env, "/diff")
    text = out()
    assert "yeni" in text and "logo.png" in text and "(binary file)" in text


def test_window_only_and_unknown(env, out):
    for c in ("/permissions", "/tasks", "/theme"):
        _slash(env, c)
    _slash(env, "/yokboylebir")
    text = out()
    assert "/permissions works in the ALICE window" in text and "/theme works in the ALICE window" in text
    assert "Unknown command /yokboylebir" in text


def test_claude_code_names_run_the_same_command(env, out, monkeypatch):
    cfg, router, ctx, agent = env
    used = []
    monkeypatch.setattr(cli, "print_usage", lambda r: used.append("usage"))
    monkeypatch.setattr(cli, "rewind_prompt", lambda a: used.append("rewind"))
    _slash(env, "/cost")
    _slash(env, "/stats")
    _slash(env, "/undo")
    _slash(env, "/checkpoint")
    _slash(env, "/effort high")
    assert used == ["usage", "usage", "rewind", "rewind"]
    assert router.thinking_overrides["*"] == "high"
    (ctx.cwd / "alt").mkdir()
    agent.refresh_memory = lambda force=False: None
    _slash(env, "/cd alt")
    assert ctx.cwd.name == "alt"
    assert _slash(env, "/quit") == "exit"


def test_help_lists_the_new_commands(env, out):
    _slash(env, "/help")
    text = out()
    for c in ("/copy", "/export", "/rename", "/diff", "/recap", "/simplify", "/doctor", "/cost"):
        assert c in text, c


# ------------------------------------------------------------------------------------------------ the pages
def _src(file: str) -> str:
    return (STATIC / file).read_text(encoding="utf-8")


def _function(src: str, name: str) -> str:
    m = re.search(rf"^(?:async )?function {name}\(.*?\) {{\n.*?^}}\n", src, re.M | re.S)
    assert m, name
    return m.group(0)


_STUBS = r"""
const calls = [];
const rec = (name, ret) => (...a) => { calls.push([name, ...a.map((x) => (typeof x === "string" ? x : typeof x))]);
  return ret; };
global._ = (s, v) => (v ? s.replace(/\{(\w+)\}/g, (m, k) => v[k]) : s);
const HISTORY = [{ type: "user", text: "a" }, { type: "assistant", text: "Bakıyorum." }, { type: "tool", name: "x" },
  { type: "assistant", text: "Bitti." }, { type: "user", text: "b" }, { type: "assistant", text: " Son " }];
global.api = async (path, body) => {
  calls.push(["api", path, body ? JSON.stringify(body) : undefined]);
  if (path.startsWith("/api/history")) return HISTORY;
  if (path.startsWith("/api/recap")) return { text: RECAP };
  if (path === "/api/system/action") return { ok: true, text: "12 MB\nclosed" };
  return { ok: true };
};
"""


def _run(tmp_path: Path, code: str, main: str) -> list:
    js = tmp_path / "case.js"
    js.write_text(_STUBS + code + "\n(async () => {\n" + main + "\nconsole.log(JSON.stringify(calls));\n})()"
                  ".catch((e) => { console.error(e); process.exit(1); });\n", encoding="utf-8")
    p = subprocess.run(["node", str(js)], capture_output=True, text=True, encoding="utf-8", timeout=60)
    assert p.returncode == 0, p.stderr[-1500:]
    return json.loads(p.stdout)


_DESK = r"""
const chatKey = () => "s1";
const S = { busy: BUSY, status: { session: "s1" }, sessions: [{ id: "s1", title: "Eski" }] };
const PREFS = { theme: "dark" };
const RECAP = "Testler geçti.";
global.$ = (sel) => ({ id: sel });
for (const n of ["toast", "copyText", "exportSession", "renameSession", "loadSessions", "openPalette", "openPanel",
  "stop", "showSettings", "goSection", "setPref", "checkUpdate", "toBottom"]) global[n] = rec(n);
global.el = (tag, cls, text) => ({ tag, cls, text, append(...k) { this.kids = k; } });
global.add = (card) => calls.push(["add", card.cls, card.kids.map((k) => k.text).join(" | ")]);
"""


@needs_node
@pytest.mark.parametrize("cmd,expected", [
    ("copy", [["copyText", "Son"]]),
    ("copy 2", [["copyText", "Bakıyorum.\n\nBitti."]]),
    ("copy 3", [["toast", "No reply to copy"]]),
    ("export", [["exportSession", "object"]]),
    ("rename", [["renameSession", "object", "object"]]),
    ("rename Yeni ad", [["api", "/api/session/rename", '{"id":"s1","title":"Yeni ad"}'], ["toast", "Chat name: Yeni ad"],
                        ["loadSessions"]]),
    ("resume", [["openPalette", ""]]),
    ("sessions abc", [["openPalette", "abc"]]),
    ("status", [["openPanel", "context"]]),
    ("context", [["openPanel", "context"]]),
    ("diff", [["openPanel", "changes"]]),
    ("recap", [["api", "/api/recap", None], ["add", "btw-card recap", "Recap | Testler geçti."], ["toBottom", "boolean"]]),
    ("stop", [["toast", "Nothing is running"]]),
    ("doctor", [["showSettings", "health"]]),
    ("config", [["showSettings", "general"]]),
    ("settings", [["showSettings", "general"]]),
    ("permissions", [["showSettings", "permissions"]]),
    ("tasks", [["goSection", "tasks"]]),
    ("theme", [["setPref", "theme", "system"], ["toast", "Theme: System"]]),
    ("theme light", [["setPref", "theme", "light"], ["toast", "Theme: Light"]]),
    ("update", [["checkUpdate"]]),
    ("free", [["toast", "Giving memory back…"], ["api", "/api/system/action", '{"action":"free_memory"}'],
              ["add", "btw-card", "Free up memory | 12 MB | closed"], ["toBottom", "boolean"]]),
])
def test_desktop_more_commands(tmp_path, cmd, expected):
    ui = _src("ui.js")
    code = _DESK.replace("BUSY", "false") + _function(ui, "moreCommand") + _function(ui, "replyTexts")
    name, _, arg = cmd.partition(" ")
    calls = _run(tmp_path, code, f"calls.push(['ret', String(await moreCommand({name!r}, {arg!r})).toString()]);")
    assert calls[-1] == ["ret", "true"]
    got = [c for c in calls[:-1] if not (c[0] == "api" and c[1].startswith("/api/history"))]
    assert [[x for x in c if x is not None] for c in got] == [[x for x in c if x is not None] for c in expected]


@needs_node
def test_desktop_stop_while_busy_and_unknown(tmp_path):
    ui = _src("ui.js")
    code = _DESK.replace("BUSY", "true") + _function(ui, "moreCommand") + _function(ui, "replyTexts")
    calls = _run(tmp_path, code, "calls.push(['a', String(await moreCommand('stop', ''))]);"
                                 "calls.push(['b', String(await moreCommand('init', ''))]);")
    assert calls == [["stop"], ["a", "true"], ["b", "false"]]


def test_desktop_runs_the_claude_code_names_and_hands_the_rest_on():
    ui = _src("ui.js")
    run = _function(ui, "runCommand")
    for alias in ("effort", "undo", "checkpoint", "cost", "stats", "cd"):
        assert f'case "{alias}":' in run, alias
    assert "return moreCommand(cmd.toLowerCase(), arg);" in run


_PHONE = r"""
const S = { busy: BUSY, sid: "p1", sessions: [{ id: "p1" }],
  status: { model: "a:m1", thinking: "high", mode: "auto", ctx_tokens: 500, ctx_window: 1000, cwd: "/w", version: "0.7.0" } };
const RECAP = "RECAPTEXT";
const MODES = { auto: ["Otomatik"] };
const THINK = { high: ["Yüksek"] };
global.shortModel = (m) => m.split(":")[1];
global.toast = rec("toast");
global.renameSession = rec("renameSession");
global.loadSessions = rec("loadSessions");
global.historySheet = rec("historySheet");
global.el = (tag, cls, text) => ({ tag, cls, text, kids: [], append(...k) { this.kids.push(...k); },
  appendChild(k) { this.kids.push(k); }, select() {}, setSelectionRange() {}, remove() {}, click() { calls.push(["click", this.download]); } });
global.document = { createTextNode: (t) => ({ text: t }), body: { appendChild() {} }, execCommand: () => true };
global.openSheet = (fill) => { const c = el("div"); fill(c);
  const flat = (n) => [n.text || "", ...(n.kids || []).map(flat)].join("");
  calls.push(["sheet", ...c.kids.map(flat)]); };
Object.defineProperty(global, "navigator", { configurable: true, writable: true,
  value: { clipboard: { writeText: async (t) => { calls.push(["clip", t]); } } } });
const PC_COMMANDS = [], ALICE_WEB = false;
async function phoneCommand(text) { calls.push(["phoneCommand", text]); return true; }
"""


@needs_node
@pytest.mark.parametrize("cmd,expected", [
    ("copy", [["clip", "Son"], ["toast", "Copied"]]),
    ("copy 9", [["toast", "No reply to copy"]]),
    ("rename", [["renameSession", "object"]]),
    ("rename Yeni", [["api", "/api/session/rename", '{"id":"p1","title":"Yeni"}'], ["toast", "Chat name: Yeni"],
                     ["loadSessions"]]),
    ("resume", [["historySheet"]]),
    ("status", [["sheet", "Chat status", "Model: m1", "Effort: Yüksek", "Permission mode: Otomatik",
                 "Context: 50% · 500 / 1000", "Folder: /w", "Version: 0.7.0"]]),
    ("recap", [["api", "/api/recap?sid=p1", None], ["sheet", "Recap", "RECAPTEXT"]]),
    ("stop", [["toast", "Nothing is running"]]),
    ("free", [["toast", "Giving memory back…"], ["api", "/api/system/action", '{"action":"free_memory"}'],
              ["sheet", "Free up memory", "12 MB", "closed"]]),
    ("diff", [["toast", "/diff works in ALICE on the computer"]]),
    ("theme", [["toast", "/theme works in ALICE on the computer"]]),
])
def test_phone_more_commands(tmp_path, cmd, expected):
    m = _src("m.js")
    code = (_PHONE.replace("BUSY", "false") + _function(m, "phoneMore") + _function(m, "replyTexts")
            + _function(m, "phoneCopy") + _function(m, "statusSheet"))
    name, _, arg = cmd.partition(" ")
    calls = _run(tmp_path, code, f"calls.push(['ret', String(await phoneMore({name!r}, {arg!r}))]);")
    assert calls[-1] == ["ret", "true"]
    got = [c for c in calls[:-1] if not (c[0] == "api" and c[1].startswith("/api/history"))]
    assert [[x for x in c if x is not None] for c in got] == [[x for x in c if x is not None] for c in expected]


@needs_node
def test_phone_stop_export_copy_fallback_and_unknown(tmp_path):
    m = _src("m.js")
    code = (_PHONE.replace("BUSY", "true") + _function(m, "phoneMore") + _function(m, "replyTexts")
            + _function(m, "phoneCopy") + _function(m, "exportChat")
            + r"""
global.api = async (path, body) => { calls.push(["api", path, body ? JSON.stringify(body) : undefined]);
  return path.startsWith("/api/session/export") ? { ok: true, title: "Bir: sohbet", markdown: "# x" } : { ok: true }; };
global.Blob = class { constructor(parts) { this.parts = parts; } };
global.File = class { constructor(parts, name) { this.name = name; } };
navigator.canShare = () => true;
navigator.share = async (d) => { calls.push(["share", d.files[0].name]); };
""")
    calls = _run(tmp_path, code, r"""
calls.push(["stop", String(await phoneMore("stop", ""))]);
calls.push(["export", String(await phoneMore("export", ""))]);
navigator.clipboard.writeText = async () => { throw new Error("not secure"); };
calls.push(["fallback", String(await phoneCopy("x"))]);
calls.push(["init", String(await phoneMore("init", ""))]);
""")
    assert ["api", "/api/stop", '{"sid":"p1"}'] in calls
    assert ["api", "/api/session/export?id=p1", None] in [[*c[:2], c[2] if len(c) > 2 else None] for c in calls]
    assert ["share", "Bir_ sohbet.md"] in calls
    assert ["fallback", "true"] in calls and ["init", "null"] in calls


@needs_node
def test_phone_claude_code_names_go_to_the_command(tmp_path):
    m = _src("m.js")
    aliases = re.search(r"^const PHONE_ALIASES = \{.*?\};\n", m, re.M | re.S).group(0)
    calls = _run(tmp_path, _PHONE.replace("BUSY", "false") + aliases,
                 "for (const a of ['cost', 'stats', 'undo', 'checkpoint', 'effort', 'cd', 'settings', 'sessions'])"
                 " calls.push([a, PHONE_ALIASES[a]]);")
    assert dict(calls) == {"cost": "usage", "stats": "usage", "undo": "rewind", "checkpoint": "rewind",
                           "effort": "think", "cd": "cwd", "settings": "config", "sessions": "resume"}
    default = m[m.index("const alias = PHONE_ALIASES[cmd];"):m.index("const PHONE_ALIASES")]
    assert 'return phoneCommand("/" + alias' in default and "await phoneMore(cmd, arg)" in default


def test_quick_bar_knows_the_new_names():
    q = _src("quick.js")
    pushed = re.search(r"PAGE_COMMANDS\.push\((.*?)\);", q, re.S).group(1)
    names = set(re.findall(r'"([a-z-]+)"', pushed))
    for n in NEW + ["cost", "stats", "undo", "effort", "cd", "settings", "sessions"]:
        if n != "simplify":  # /simplify is a message to ALICE, the quick bar sends it
            assert n in names, n
