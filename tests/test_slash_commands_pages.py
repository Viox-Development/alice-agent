"""Slash commands work with one Enter on every screen; /clear empties the chat it is typed in and /new opens another.

* Desktop: with the command list open, Enter only completed the name ("/clear" became "/clear "), so every command
  took a second Enter and seemed to do nothing. A name typed in full now runs on Enter; a part of one is completed.
* Phone (/m): every slash command went to the computer, which only knows the ones that become a message (/init,
  /kurul, /review, /btw, the user's own), so /clear, /mode, /model, /think, /help... answered "unknown command".
  The phone now runs them itself, and the ones only the computer's window can do say so.
* The main chat (desktop and phone): /new opened a new chat but kept the old one as main on the computer, so the next
  status update brought the old conversation back as the main chat.
* /clear (hayat, Dec 16): it opened a new empty chat and the one it was typed in kept everything. It now empties that
  chat in place on every screen (the server side is tests/test_clear_in_place.py).
* Quick bar: the window's own commands say where they work instead of "unknown command".

The terminal's commands already worked (tests/test_cli_main.py).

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
const ALICE_WEB = false;
const S = { busy: BUSY, images: [], files: [], sid: "old", status: { ultracode: false } };
const ta = { value: TEXT, blur: rec("blur"), focus: () => {} };
global.$ = (sel) => (sel === "#q" ? ta : null);
global.toast = rec("toast");
global.autosize = () => {};
global.drawAttachments = () => {};
global.updateComposer = () => {};
global.api = async (path, body) => {
  calls.push(["api", path, body && (body.text || body.mode || body.level || body.ref || (body.on !== undefined ? String(body.on) : undefined))]);
  return path === "/api/commands" ? [{ name: "clear", description: "x" }] : { ok: true };
};
global.newChat = async () => { calls.push(["newChat"]); S.sid = "new"; return NEW_OK; };
global.clearChat = async () => { calls.push(["clearChat", S.sid]); return NEW_OK; };
const MODES = { plan: ["Plan"], ask: ["Ask"], auto: ["Automatic"], yolo: ["Full access"] };
const THINK = { off: ["Off"], low: ["Low"], high: ["High"], default: ["Auto"] };
for (const n of ["modeSheet", "thinkSheet", "modelSheet", "applyStatus"]) global[n] = rec(n);
global.stateUrl = () => "/api/state?sid=" + S.sid;
global.shortModel = (r) => r;
global.pickSheet = async (title, sub, opts) => { calls.push(["pickSheet", opts.map((o) => o[1]).join(",")]); return "clear"; };
"""


def _phone(tmp_path: Path, text: str, busy: bool = False, new_ok: bool = True) -> tuple[list, str]:
    stubs = _PHONE.replace("BUSY", json.dumps(busy)).replace("TEXT", json.dumps(text))
    stubs = stubs.replace("NEW_OK", json.dumps(new_ok))
    src = _src("m.js")
    pc = re.search(r"^const PC_COMMANDS = .*\n", src, re.M)
    assert pc
    aliases = re.search(r"^const PHONE_ALIASES = \{.*?\};\n", src, re.M | re.S)
    assert aliases
    code = (stubs + pc.group(0) + aliases.group(0) + _function(src, "phoneCommand") + _function(src, "phoneMore")
            + _function(src, "helpSheet") + _function(src, "send"))
    calls = _run(tmp_path, code, "await send(); await new Promise((r) => setImmediate(r)); calls.push(['left', ta.value]);")
    return calls[:-1], calls[-1][1]


def _toasts(calls: list) -> list:
    return [c[1] for c in calls if c[0] == "toast"]


@needs_node
@pytest.mark.parametrize("text", ["/clear", "/CLEAR", " /clear "])
def test_clear_on_the_phone_empties_the_open_chat_and_says_so(tmp_path, text):
    calls, left = _phone(tmp_path, text)
    # The same chat is emptied; before, a new chat opened and the one /clear was typed in kept everything.
    assert ["clearChat", "old"] in calls and ["newChat"] not in calls
    assert not [c for c in calls if c[0] == "api"]  # not sent to the computer, which would answer "unknown command"
    assert _toasts(calls) == ["Conversation cleared"] and left == ""


@needs_node
def test_new_on_the_phone_opens_a_fresh_chat_and_says_so(tmp_path):
    calls, left = _phone(tmp_path, "/new")
    assert ["newChat"] in calls and ["clearChat", "old"] not in calls
    assert _toasts(calls) == ["New chat"] and left == ""


@needs_node
def test_new_on_the_phone_works_while_alice_is_working(tmp_path):
    # The running job goes on in its own chat on the computer; the phone moves on to a fresh one, as the desktop does.
    calls, left = _phone(tmp_path, "/new", busy=True)
    assert ["newChat"] in calls and left == ""
    assert not any("A command starts new work" in t for t in _toasts(calls))


@needs_node
@pytest.mark.parametrize("text", ["/clear", "/new"])
def test_clear_and_new_on_the_phone_keep_the_text_when_they_fail(tmp_path, text):
    calls, left = _phone(tmp_path, text, new_ok=False)
    assert left == text and not _toasts(calls)  # they said why themselves; the user can try again


@needs_node
def test_the_phone_clear_empties_its_own_chat_on_the_computer(tmp_path):
    code = (r"""
const S = { sid: "phone-chat", status: { user: "" } };
let ANSWER = { ok: true, session: "desk" };
const box = { replaceChildren: rec("replaceChildren"), appendChild: () => {} };
global.$ = () => box;
global.api = async (path, body) => { calls.push(["api", path, body.sid]); return ANSWER; };
for (const n of ["applyStatus", "loadSessions", "emptyChat"]) global[n] = rec(n);
global.toast = rec("toast");
""" + _function(_src("m.js"), "clearChat") + _function(_src("m.js"), "showCleared"))
    calls = _run(tmp_path, code, "calls.push(['ok', await clearChat()]); ANSWER = { ok: false, error: 'busy' };"
                                 "calls.push(['ok', await clearChat()]);")
    # Its own chat (the phone keeps one apart from the computer's front chat), and the screen is emptied.
    assert calls[0] == ["api", "/api/clear", "phone-chat"] and ["replaceChildren"] in calls and ["ok", True] in calls
    assert ["toast", "busy"] in calls and calls[-1] == ["ok", False]


@needs_node
@pytest.mark.parametrize(("sid", "emptied"), [("phone-chat", True), ("other", False)])
def test_the_phone_empties_its_chat_when_another_screen_clears_it(tmp_path, sid, emptied):
    src = _src("m.js")
    line = re.search(r"^  cleared: .*\n", src, re.M)
    assert line
    code = (r"""
const S = { sid: "phone-chat" };
global.showCleared = rec("showCleared");
global.loadSessions = () => {};
const handlers = {
""" + line.group(0) + "};\n")
    calls = _run(tmp_path, code, f"handlers.cleared({{ type: 'cleared', sid: {json.dumps(sid)} }});")
    assert (["showCleared"] in calls) is emptied


@needs_node
@pytest.mark.parametrize(("text", "api", "said"), [
    ("/plan", ["api", "/api/mode", "plan"], "Permission mode: {mode}"),
    ("/mode yolo", ["api", "/api/mode", "yolo"], "Permission mode: {mode}"),
    ("/think high", ["api", "/api/thinking", "high"], "Effort: {level}"),
    ("/think ultracode", ["api", "/api/ultracode", "true"], "Effort: {level}"),
    ("/model a:m", ["api", "/api/model", "a:m"], "Model: {name}"),
    ("/model reset", ["api", "/api/model", "reset"], "Automatic choice"),
])
def test_setting_commands_work_on_the_phone(tmp_path, text, api, said):
    calls, left = _phone(tmp_path, text)
    assert api in calls and said in _toasts(calls) and left == ""
    assert not [c for c in calls if c[:2] == ["api", "/api/send"]]


@needs_node
@pytest.mark.parametrize(("text", "sheet"), [("/mode", "modeSheet"), ("/mode nope", "modeSheet"),
                                             ("/think", "thinkSheet"), ("/model", "modelSheet")])
def test_setting_commands_without_a_value_open_the_phone_list(tmp_path, text, sheet):
    calls, left = _phone(tmp_path, text)
    assert [sheet] in calls and left == "" and not [c for c in calls if c[0] == "api"]


@needs_node
def test_help_on_the_phone_lists_the_commands_and_writes_the_chosen_one(tmp_path):
    calls, left = _phone(tmp_path, "/help")
    assert ["api", "/api/commands", None] in calls and ["pickSheet", "/clear"] in calls
    assert left == "/clear "  # the chosen command waits in the box


@needs_node
@pytest.mark.parametrize("text", ["/compact", "/usage", "/rewind", "/memory", "/tools", "/cwd", "/mcp"])
def test_computer_only_commands_say_so_on_the_phone(tmp_path, text):
    calls, left = _phone(tmp_path, text)
    assert _toasts(calls) == ["/{name} works in ALICE on the computer"] and left == ""
    assert not [c for c in calls if c[0] == "api"]  # never "unknown command"


@needs_node
@pytest.mark.parametrize("text", ["/clearly", "/init", "/review PR 12", "/kurul topic", "/btw what?", "/myown"])
def test_commands_alice_answers_still_go_to_the_computer(tmp_path, text):
    calls, _left = _phone(tmp_path, text)
    assert ["newChat"] not in calls and ["api", "/api/send", text] in calls


def test_the_phone_new_chat_reports_whether_it_opened():
    body = _function(_src("m.js"), "newChat")
    assert "return true;" in body and "return false;" in body


# ------------------------------------------------------------------------------------------------ the main chat (phone)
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
const LUM = { main: "old" };
global.api = async (path, body) => { calls.push(["api", path, body && body.id]); return { ok: true }; };
global.toast = rec("toast");
global.drawSessions = () => {};
global.luOnMain = () => S.status.session === LUM.main;
var newChat = async () => { calls.push(["newChat"]); S.status.session = "new"; return NEW_OK; };
var runCommand = async (text) => { calls.push(["page", text]); return true; };
"""


def _desk(tmp_path: Path, text: str, new_ok: bool = True) -> list:
    src = _src("lumiere.js")
    code = (_DESK.replace("NEW_OK", json.dumps(new_ok)) + _function(src, "luSetMain")
            + _block(src, "const _luRunCommandMain = runCommand;"))
    return _run(tmp_path, code, f"calls.push(['done', await runCommand({json.dumps(text)})]);")


@needs_node
def test_new_on_the_desktop_everything_makes_the_new_chat_the_main_one(tmp_path):
    calls = _desk(tmp_path, "/new")
    assert ["newChat"] in calls and ["api", "/api/main", "new"] in calls and ["done", True] in calls
    assert ["toast", "New chat"] in calls


@needs_node
def test_clear_on_the_desktop_everything_empties_everything_itself(tmp_path):
    # ALICE stays the main chat: no new chat, no change of main; the page's own /clear empties it in place.
    calls = _desk(tmp_path, "/clear")
    assert calls == [["page", "/clear"], ["done", True]]


@needs_node
def test_a_failed_new_chat_on_the_desktop_everything_keeps_the_old_main(tmp_path):
    calls = _desk(tmp_path, "/new", new_ok=False)
    assert ["newChat"] in calls and not [c for c in calls if c[0] == "api"] and ["done", True] in calls


@needs_node
def test_other_commands_on_the_desktop_everything_go_to_the_page(tmp_path):
    assert ["page", "/compact"] in _desk(tmp_path, "/compact")


@needs_node
@pytest.mark.parametrize(("text", "did", "said"), [("/clear", "clearChat_", "Conversation cleared"),
                                                   ("/CLEAR", "clearChat_", "Conversation cleared"),
                                                   ("/new", "newChat", "New chat")])
def test_clear_and_new_on_the_desktop(tmp_path, text, did, said):
    code = (r"""
global.toast = rec("toast");
global.showHelp = rec("showHelp");
global.newChat = async () => { calls.push(["newChat"]); return true; };
global.clearChat_ = async () => { calls.push(["clearChat_"]); return true; };
""" + _function(_src("ui.js"), "runCommand"))
    calls = _run(tmp_path, code, f"calls.push(['done', await runCommand({json.dumps(text)})]);")
    assert calls == [[did], ["toast", said], ["done", True]]


@needs_node
def test_a_failed_clear_on_the_desktop_says_nothing_more(tmp_path):
    code = (r"""
global.toast = rec("toast");
global.clearChat_ = async () => { calls.push(["clearChat_"]); return false; };
""" + _function(_src("ui.js"), "runCommand"))
    assert _run(tmp_path, code, "calls.push(['done', await runCommand('/clear')]);") == [["clearChat_"], ["done", True]]


@needs_node
def test_the_desktop_clear_empties_the_chat_in_front_in_place(tmp_path):
    code = (r"""
const S = {};
const input = { focus: () => {} };
let ANSWER = { ok: true, session: "same" };
global.api = async (path) => { calls.push(["api", path]); return ANSWER; };
for (const n of ["markSection", "leaveChat", "takeDraft", "chatKey", "clearChat", "applyStatus", "loadSessions", "refreshChanges", "queueBack"]) global[n] = rec(n);
global.toast = rec("toast");
""" + _function(_src("app.js"), "clearChat_"))
    calls = _run(tmp_path, code, "calls.push(['ok', await clearChat_()]); ANSWER = { ok: false, error: 'stop first' };"
                                 "calls.push(['ok', await clearChat_()]);")
    first = calls[:calls.index(["ok", True])]
    assert ["api", "/api/clear"] in first and ["clearChat"] in first and ["api", "/api/new"] not in calls
    assert ["toast", "stop first"] in calls and calls[-1] == ["ok", False]


@needs_node
def test_the_desktop_empties_the_chat_when_another_screen_clears_it(tmp_path):
    src = _src("main.js")
    line = re.search(r"^  cleared: .*\n", src, re.M)
    assert line
    code = (r"""
for (const n of ["clearChat", "loadSessions", "refreshChanges", "queueBack"]) global[n] = rec(n);
const handlers = {
""" + line.group(0) + "};\n")
    # main.js hands this chat's events to handlers and other chats' to onBackground, so no sid check is needed here.
    assert ["clearChat"] in _run(tmp_path, code, "handlers.cleared({ type: 'cleared', sid: 'x' });")


@needs_node
def test_the_desktop_new_chat_reports_whether_it_opened(tmp_path):
    code = (r"""
const S = {};
const input = { focus: () => {} };
let ANSWER = { ok: true };
global.api = async () => ANSWER;
for (const n of ["markSection", "leaveChat", "takeDraft", "chatKey", "clearChat", "applyStatus", "loadSessions", "refreshChanges", "queueBack"]) global[n] = rec(n);
global.toast = rec("toast");
const opening = () => ({ late: () => false });
""" + _function(_src("app.js"), "newChat"))
    calls = _run(tmp_path, code, "calls.push(['ok', await newChat()]); ANSWER = { ok: false, error: 'full' };"
                                 "calls.push(['ok', await newChat()]);")
    assert ["ok", True] in calls and ["ok", False] in calls and ["toast", "full"] in calls


def test_conversation_cleared_is_translated():
    tr = json.loads((STATIC.parents[1] / "locales" / "tr.json").read_text(encoding="utf-8"))
    assert tr.get("Conversation cleared") and tr.get("New chat") and tr.get("Could not clear the conversation")
    assert tr.get("Clear this conversation") and "Reset the conversation (new chat)" not in tr


# ------------------------------------------------------------------------------------------------ desktop composer
_KEYS = r"""
let handler = null;
const input = { value: VALUE, addEventListener: (ev, f) => { if (ev === "keydown") handler = f; } };
const S = { popup: { kind: KIND, start: 0, sel: 0, items: [{ value: ITEM }] } };
global.submit = rec("submit");
global.choosePopup = rec("choosePopup");
global.hidePopup = () => { calls.push(["hidePopup"]); S.popup = null; };
for (const n of ["drawPopup", "recallSent", "cycleMode"]) global[n] = () => false;
"""


def _enter(tmp_path: Path, value: str, item: str, kind: str = "cmd") -> list:
    src = _src("ui.js")
    i = src.index('input.addEventListener("keydown", (e) => {')
    block = src[i:src.index("\n});\n", i) + 4]
    stubs = _KEYS.replace("VALUE", json.dumps(value)).replace("ITEM", json.dumps(item)).replace("KIND", json.dumps(kind))
    return _run(tmp_path, stubs + block, "handler({ key: 'Enter', shiftKey: false, isComposing: false, "
                                         "preventDefault: () => {}, stopPropagation: () => {} });")


@needs_node
@pytest.mark.parametrize(("value", "item"), [("/clear", "/clear "), ("/compact", "/compact "), ("/HELP", "/help "),
                                             ("/review", "/review ")])
def test_enter_on_a_command_typed_in_full_runs_it_on_the_desktop(tmp_path, value, item):
    # Before, Enter only completed it ("/clear" became "/clear ") and every command needed a second Enter.
    assert _enter(tmp_path, value, item) == [["hidePopup"], ["submit"]]


@needs_node
def test_enter_on_part_of_a_command_name_still_completes_it(tmp_path):
    assert _enter(tmp_path, "/cle", "/clear ") == [["choosePopup", "number"]]


@needs_node
def test_enter_on_a_file_suggestion_still_completes_it(tmp_path):
    assert _enter(tmp_path, "@a.py", "@a.py ", kind="file") == [["choosePopup", "number"]]


# ------------------------------------------------------------------------------------------------ the quick bar
@needs_node
@pytest.mark.parametrize(("text", "page"), [("/new", True), ("/Mode yolo", True), ("/compact", True),
                                            ("/review PR 12", False), ("hello /clear", False)])
def test_the_quick_bar_says_where_page_commands_work(tmp_path, text, page):
    src = _src("quick.js")
    pc = re.search(r"^const PAGE_COMMANDS = .*?\];\n", src, re.M | re.S)
    assert pc
    code = (r"""
let busy = false, session = "", image = null, files = [], waiting = false, sending = false;
const q = { value: "" };
global.setStatus = rec("setStatus");
global.addErr = rec("addErr");
global.setImage = () => {};
global.autosize = () => {};
global.api = async (path, body) => { calls.push(["api", path, body && body.text]); return { ok: true }; };
const out = { innerHTML: "x", hidden: false };
""" + pc.group(0) + _function(src, "send"))
    calls = _run(tmp_path, code, f"await send({json.dumps(text)});")
    if page:
        assert calls == [["addErr", "/{name} works in the ALICE window"]]
    else:
        assert ["api", "/api/send", text] in calls


@needs_node
@pytest.mark.parametrize(("ok", "err"), [(True, None), (False, "stop the current job first")])
def test_the_quick_bar_clear_empties_the_chat_in_front(tmp_path, ok, err):
    src = _src("quick.js")
    pc = re.search(r"^const PAGE_COMMANDS = .*?\];\n", src, re.M | re.S)
    assert pc
    code = (r"""
let busy = false, session = "", image = null, files = [], waiting = false, sending = false;
const q = { value: "/clear" };
const out = { innerHTML: "old answer", hidden: false };
global.setStatus = rec("setStatus");
global.addErr = rec("addErr");
global.setImage = () => {};
global.autosize = () => {};
global.api = async (path, body) => { calls.push(["api", path]); return { ok: OK, error: ERR }; };
""".replace("OK", json.dumps(ok)).replace("ERR", json.dumps(err)) + pc.group(0) + _function(src, "send"))
    calls = _run(tmp_path, code, "await send(); calls.push(['out', out.innerHTML, q.value]);")
    assert ["api", "/api/clear"] in calls and ["api", "/api/send"] not in calls
    assert calls[-1] == (["out", "", ""] if ok else ["out", "old answer", "/clear"])
    assert (["addErr", err] in calls) is (not ok)
