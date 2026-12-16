"""/clear (and /new) starts a fresh conversation on every screen, and says so.

* The phone (/m) sent "/clear" to the computer as a message; the computer knows /clear only as a page command, so it
  answered "unknown command" and the conversation stayed as it was.
* On the desktop's Everything chat, /clear opened a new chat but kept the old one as Everything on the computer, so
  the next status update brought the old conversation back as Everything (the new one dropped into Sessions).
  The phone's New chat had the same gap.
* Neither page said anything when the conversation was cleared.

The terminal's /clear already worked (tests/test_cli_main.py).

The page code runs in Node with the page's own functions cut out of the files and small stand-ins for the rest.
"""

from __future__ import annotations

import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest

STATIC = Path(__file__).resolve().parents[1] / "alice" / "app" / "static"

needs_node = pytest.mark.skipif(shutil.which("node") is None, reason="needs node")


def _src(file: str) -> str:
    return (STATIC / file).read_text(encoding="utf-8")


def _function(src: str, name: str) -> str:
    m = re.search(rf"^(?:async )?function {name}\(.*?\) {{\n.*?^}}\n", src, re.M | re.S)
    assert m, name
    return m.group(0)


def _block(src: str, start: str) -> str:
    """From the line that starts with `start` to the first line that is only "};" (an override at the top level)."""
    i = src.index(start)
    j = src.index("\n};\n", i)
    return src[i:j + 4]


# Stand-ins every case shares: each call is recorded as [name, ...string args or their type].
_STUBS = r"""
const calls = [];
const rec = (name, ret) => (...a) => { calls.push([name, ...a.map((x) => (typeof x === "string" ? x : typeof x))]);
  return ret; };
global._ = (s) => s;
global.haptic = () => {};
"""


def _run(tmp_path: Path, code: str, main: str) -> list:
    js = tmp_path / "case.js"
    js.write_text(_STUBS + code + "\n(async () => {\n" + main + "\nconsole.log(JSON.stringify(calls));\n})()"
                  ".catch((e) => { console.error(e); process.exit(1); });\n", encoding="utf-8")
    p = subprocess.run(["node", str(js)], capture_output=True, text=True, encoding="utf-8", timeout=60)
    assert p.returncode == 0, p.stderr[-1500:]
    return json.loads(p.stdout)


# ------------------------------------------------------------------------------------------------ the phone (/m)
_PHONE = r"""
const S = { busy: BUSY, images: [], files: [], sid: "old" };
const ta = { value: TEXT, blur: rec("blur") };
global.$ = (sel) => (sel === "#q" ? ta : null);
global.toast = rec("toast");
global.autosize = () => {};
global.drawAttachments = () => {};
global.updateComposer = () => {};
global.api = async (path, body) => { calls.push(["api", path, body && body.text]); return { ok: true }; };
global.newChat = async () => { calls.push(["newChat"]); S.sid = "new"; return NEW_OK; };
"""


def _phone(tmp_path: Path, text: str, busy: bool = False, new_ok: bool = True) -> tuple[list, str]:
    stubs = _PHONE.replace("BUSY", json.dumps(busy)).replace("TEXT", json.dumps(text))
    stubs = stubs.replace("NEW_OK", json.dumps(new_ok))
    calls = _run(tmp_path, stubs + _function(_src("m.js"), "send"),
                 "await send(); calls.push(['left', ta.value]);")
    return calls[:-1], calls[-1][1]


@needs_node
@pytest.mark.parametrize("text", ["/clear", "/CLEAR", " /clear ", "/new"])
def test_clear_on_the_phone_opens_a_fresh_chat_and_says_so(tmp_path, text):
    calls, left = _phone(tmp_path, text)
    assert ["newChat"] in calls
    assert not [c for c in calls if c[0] == "api"]  # not sent to the computer, which would answer "unknown command"
    assert calls[-1][0] == "toast" and left == ""


@needs_node
def test_clear_on_the_phone_works_while_alice_is_working(tmp_path):
    # The running job goes on in its own chat on the computer; the phone moves on to a fresh one, as the desktop does.
    calls, left = _phone(tmp_path, "/clear", busy=True)
    assert ["newChat"] in calls and left == ""
    assert not any(c[0] == "toast" and "A command starts new work" in c[1] for c in calls)


@needs_node
def test_clear_on_the_phone_keeps_the_text_when_no_new_chat_opens(tmp_path):
    calls, left = _phone(tmp_path, "/clear", new_ok=False)
    assert ["newChat"] in calls and left == "/clear"  # newChat said why itself; the user can try again


@needs_node
@pytest.mark.parametrize("text", ["/clearly", "/clear this chat please", "/init"])
def test_other_slash_text_on_the_phone_still_goes_to_the_computer(tmp_path, text):
    calls, _left = _phone(tmp_path, text)
    assert ["newChat"] not in calls and ["api", "/api/send", text] in calls


def test_the_phone_new_chat_reports_whether_it_opened():
    body = _function(_src("m.js"), "newChat")
    assert "return true;" in body and "return false;" in body


# ------------------------------------------------------------------------------------------------ Everything (phone)
@needs_node
def test_a_new_chat_on_the_phone_everything_becomes_the_main_one_on_the_computer(tmp_path):
    src = _src("dm.js")
    code = (r"""
const S = { sid: "old" };
const DM = {};
global.api = async (path, body) => { calls.push(["api", path, body && body.id]); return { ok: true }; };
global.dmDrawChannels = () => {};
var newChat = async () => { S.sid = "new"; return true; };
""" + _function(src, "dmSetMain") + _block(src, "const _dmNewChat = newChat;"))
    calls = _run(tmp_path, code, 'DM.main = "old"; calls.push(["opened", await newChat()]);')
    # Without telling the computer, its next status still named the old chat as main and the phone went back to it.
    assert ["api", "/api/main", "new"] in calls and ["opened", True] in calls


# ------------------------------------------------------------------------------------------------ the desktop
_DESK = r"""
const S = { status: { session: "old" } };
const DUET = { main: "old" };
global.api = async (path, body) => { calls.push(["api", path, body && body.id]); return { ok: true }; };
global.toast = rec("toast");
global.drawSessions = () => {};
global.dOnMain = () => S.status.session === DUET.main;
var newChat = async () => { calls.push(["newChat"]); S.status.session = "new"; return NEW_OK; };
var runCommand = async (text) => { calls.push(["page", text]); return true; };
"""


def _desk(tmp_path: Path, text: str, new_ok: bool = True) -> list:
    src = _src("duet.js")
    code = (_DESK.replace("NEW_OK", json.dumps(new_ok)) + _function(src, "dSetMain")
            + _block(src, "const _dRunCommandMain = runCommand;"))
    return _run(tmp_path, code, f"calls.push(['done', await runCommand({json.dumps(text)})]);")


@needs_node
@pytest.mark.parametrize("text", ["/clear", "/new"])
def test_clear_on_the_desktop_everything_makes_the_new_chat_the_main_one(tmp_path, text):
    calls = _desk(tmp_path, text)
    assert ["newChat"] in calls and ["api", "/api/main", "new"] in calls and ["done", True] in calls
    assert ["toast", "Conversation cleared" if text == "/clear" else "New chat"] in calls


@needs_node
def test_a_failed_new_chat_on_the_desktop_everything_keeps_the_old_main(tmp_path):
    calls = _desk(tmp_path, "/clear", new_ok=False)
    assert ["newChat"] in calls and not [c for c in calls if c[0] == "api"] and ["done", True] in calls


@needs_node
def test_other_commands_on_the_desktop_everything_go_to_the_page(tmp_path):
    assert ["page", "/compact"] in _desk(tmp_path, "/compact")


@needs_node
@pytest.mark.parametrize(("text", "said"), [("/clear", "Conversation cleared"), ("/new", "New chat")])
def test_clear_on_the_desktop_says_the_conversation_was_cleared(tmp_path, text, said):
    code = (r"""
global.toast = rec("toast");
global.showHelp = rec("showHelp");
global.newChat = async () => { calls.push(["newChat"]); return true; };
""" + _function(_src("ui.js"), "runCommand"))
    calls = _run(tmp_path, code, f"calls.push(['done', await runCommand({json.dumps(text)})]);")
    assert calls == [["newChat"], ["toast", said], ["done", True]]


@needs_node
def test_the_desktop_new_chat_reports_whether_it_opened(tmp_path):
    code = (r"""
const S = {};
const input = { focus: () => {} };
let ANSWER = { ok: true };
global.api = async () => ANSWER;
for (const n of ["markSection", "leaveChat", "clearChat", "applyStatus", "loadSessions", "refreshChanges"]) global[n] = rec(n);
global.toast = rec("toast");
""" + _function(_src("app.js"), "newChat"))
    calls = _run(tmp_path, code, "calls.push(['ok', await newChat()]); ANSWER = { ok: false, error: 'full' };"
                                 "calls.push(['ok', await newChat()]);")
    assert ["ok", True] in calls and ["ok", False] in calls and ["toast", "full"] in calls


def test_conversation_cleared_is_translated():
    tr = json.loads((STATIC.parents[1] / "locales" / "tr.json").read_text(encoding="utf-8"))
    assert tr.get("Conversation cleared") and tr.get("New chat")
