"""The desktop window: words belong to the chat they were written in, and a page does what it says (audit of Dec 28)."""

from __future__ import annotations

import json
import re

import pytest

from tests.test_slash_commands_pages import _function, _run, _src, needs_node

_BOX = r"""
const calls = [];
const S = { status: { session: "a" }, attachments: [], textFiles: [], queue: [], pasted: [], busy: false };
const input = { value: "" };
const DRAFTS = {};
const CLOUD = { sid: "" };
const isCloud = () => !!CLOUD.sid;
const chatKey = () => (isCloud() ? "cloud:" + CLOUD.sid : S.status.session || "");
const LD = { peek: { at: 5, subs: {} } };
const _ = (t) => t, toast = (t) => calls.push(["toast", t]);
const drawAttachments = () => {}, autosize = () => {}, drawQueue = () => {}, setBusy = () => {};
let OK = true;
const api = async (path, body) => { calls.push([path, body && body.text]); return OK ? { ok: true } : { ok: false, error: "no" }; };
"""


def _box(*names: tuple[str, str]) -> str:
    return _BOX.replace("const calls = [];\n", "") + "\n".join(_function(_src(f), n) for f, n in names)


@needs_node
def test_a_draft_stays_with_its_chat(tmp_path):
    code = _box(("app.js", "leaveChat"), ("app.js", "takeDraft"), ("ui.js", "flushQueue"))
    out = _run(tmp_path, code, """
input.value = "half a sentence"; S.attachments = ["pic"]; S.queue = [{ text: "next" }];
leaveChat(); S.status.session = "b"; takeDraft();
calls.push(["b", input.value, S.attachments.length, S.queue.length]);
leaveChat(); S.status.session = "a"; S.busy = true; takeDraft();
calls.push(["a", input.value, S.attachments.length, S.queue.length]);
""")
    assert ["b", "", 0, 0] in out and ["a", "half a sentence", 1, 1] in out


@needs_node
def test_a_queued_message_that_fails_stays_in_line_and_stop_gives_it_back(tmp_path):
    code = _box(("ui.js", "flushQueue"), ("ui.js", "queueBack"))
    out = _run(tmp_path, code, """
OK = false; S.queue = [{ text: "one" }, { text: "two" }];
await flushQueue(); calls.push(["left", S.queue.length]);
input.value = "three"; queueBack(); calls.push(["box", input.value, S.queue.length]);
""")
    assert ["left", 2] in out and ["box", "one\n\ntwo\n\nthree", 0] in out


@needs_node
def test_a_model_is_found_by_its_name(tmp_path):
    code = _BOX.replace("const calls = [];\n", "").replace("const api =", "const api_ =") + """
const api = async () => ({ providers: [{ enabled: true, models: [{ ref: "c:opus-5" }, { ref: "c:sonnet-5" }, { ref: "d:sonnet-4" }] }] });
const pinModel = (r) => calls.push(["pin", r]);
const modelMenu = async () => calls.push(["menu"]);
const $ = () => null;
""" + _function(_src("ui.js"), "modelNamed")
    out = _run(tmp_path, code, 'await modelNamed("opus"); await modelNamed("sonnet"); await modelNamed("auto"); await modelNamed("x:y");')
    assert out == [["pin", "c:opus-5"], ["menu"], ["pin", "reset"], ["pin", "x:y"]]


@needs_node
def test_vault_notes_keep_their_code_and_show_one_part(tmp_path):
    code = _function(_src("kasa.js"), "kasaOutsideCode") + "\n" + _function(_src("kasa.js"), "kasaPart")
    out = _run(tmp_path, code, r"""
const up = (t) => t.replace(/\[\[(\w+)\]\]/g, "<$1>");
calls.push(kasaOutsideCode("[[a]] `[[b]]`\n```js\n[[c]]\n```\n[[d]]", up));
calls.push(kasaPart("# One\nx\n## Two\ny\n### In\nz\n## Three\nw", "two"));
calls.push(kasaPart("no heading", "two"));
""")
    assert out == ["<a> `[[b]]`\n```js\n[[c]]\n```\n<d>", "## Two\ny\n### In\nz", "no heading"]


@needs_node
def test_turkish_tags_are_whole(tmp_path):
    line = re.search(r"src\.replace\((/\(\^\|\[ \\t\]\)#.*?/gmu)", _src("kasa.js"))
    assert line
    out = _run(tmp_path, "", f'calls.push([..."#kişi ve #iş/ödev #1".matchAll({line.group(1)})].map((m) => m[2]));')
    assert out == [["kişi", "iş/ödev"]]


def test_the_cloud_chat_never_rewinds_the_computer():
    app = _src("app.js")
    for name in ("rewindTo", "resendFrom"):
        assert "isCloud()) return" in _function(app, name).split("/api/rewind")[0]


def test_an_edited_message_keeps_its_pasted_mark():
    assert "submit(text, r.pasted || [])" in _function(_src("app.js"), "resendFrom")
    assert "_submit(textArg, pastes)" in _src("lumiere.js")


def test_the_history_says_when_a_message_was_sent():
    from alice.app.server import display_history

    items = display_history([{"role": "user", "content": "hi", "_sent_at": 1700000000}, {"role": "user", "content": "old"}], {})
    assert items[0]["at"] == 1700000000 and "at" not in items[1]


def test_a_pinned_chat_is_listed_however_old_it_is(monkeypatch, tmp_path):
    from alice import session

    monkeypatch.setattr(session, "sessions_dir", lambda: tmp_path)
    (tmp_path / "20200101-000000.json").write_text(json.dumps({"cwd": "/x", "messages": [{"role": "user", "content": "old one"}]}))
    found = session.list_one("20200101-000000")
    assert found is not None and found[1:] == ("/x", "old one") and session.list_one("gone") is None


def test_the_quick_bar_leaves_the_windows_chat_alone(monkeypatch):
    from types import SimpleNamespace

    from alice.app import host, quick

    new = []
    state = SimpleNamespace(agent=SimpleNamespace(busy=False), _queued=[], new_session=lambda: new.append(1), quick_pending=None)
    bar = SimpleNamespace(state=state, last_open=1.0, launcher=lambda url: None, url="x")
    monkeypatch.setattr(quick.time, "monotonic", lambda: 1e6)
    monkeypatch.setattr(host, "window_open", lambda: True)
    quick.QuickBar.open(bar)
    assert new == []
    bar.last_open = 1.0
    monkeypatch.setattr(host, "window_open", lambda: False)
    quick.QuickBar.open(bar)
    assert new == [1]


# the chats' own functions, with a server whose status event reaches the page before its answer does
_SWITCH = r"""
const app = { dataset: { sec: "chat" } };
S.proj = null;
let NEXT = "b";
const applyStatus = (r) => { if (r.session) S.status.session = r.session; };
const server = async (path) => {
  if (path === "/api/clear") return { ok: true, session: S.status.session };
  applyStatus({ session: NEXT });  // the event: a chat in another folder
  return { ok: true, session: NEXT, history: [] };
};
const renderHistory = () => calls.push(["drawn for", S.status.session]);
const markSection = () => {}, clearChat = () => {}, loadSessions = () => {}, refreshChanges = () => {}, closeSideOnMobile = () => {};
let LEFT = "";
"""


def _switching() -> str:
    box = _box(*((("app.js", n) for n in ("leaveChat", "takeDraft", "resume", "clearChat_", "newChat", "leaveDeleted", "opening"))),
               ("ui.js", "flushQueue"), ("ui.js", "queueBack"))
    return box.replace("const api = async (path, body) => {", "const api_ = async (path, body) => {") + _SWITCH + (
        "const api = server;\nconst OPENING = { clicks: 0, from: null };\ninput.focus = () => {};\n")


@needs_node
def test_a_status_that_comes_first_takes_no_draft_along(tmp_path):
    out = _run(tmp_path, _switching(), """
input.value = "for a"; S.attachments = ["pic"];
await resume("b");
calls.push(["b", input.value, S.attachments.length]);
NEXT = "a"; await resume("a");
calls.push(["a", input.value, S.attachments.length]);
""")
    assert ["b", "", 0] in out and ["a", "for a", 1] in out
    assert out[0] == ["drawn for", "b"]  # the pictures of that history are asked from that chat


@needs_node
def test_clear_keeps_what_was_attached_and_a_deleted_chat_hands_its_text_on(tmp_path):
    out = _run(tmp_path, _switching(), """
S.attachments = ["pic"];
await clearChat_();
calls.push(["cleared", S.attachments.length]);
input.value = "half"; S.queue = [{ text: "next", images: ["two"] }];
await leaveDeleted("a");
calls.push(["new", S.status.session, input.value, S.attachments.length, S.queue.length]);
""")
    assert ["cleared", 1] in out and ["new", "b", "next\n\nhalf", 2, 0] in out


# a message on its way: the server answers when the case says so
_GOING = r"""
let answer;
const wait = () => new Promise((ok) => { answer = ok; });
api = wait;
const cloudSubmit = async () => (await wait()).ok;
const filesReady = async () => true, tick = () => new Promise((ok) => setImmediate(ok));
const hidePopup = () => {}, remember = () => {}, pastedIn = () => ({}), attachPayload = (f) => f.slice(), runCommand = async () => false;
const chat = (id) => { if (id.startsWith("c")) CLOUD.sid = id; else { CLOUD.sid = ""; S.status.session = id; } };
const open = (id) => { leaveChat(); chat(id); takeDraft(); };
const box = () => [input.value, S.attachments.join(), S.textFiles.length];
"""


def _going(tmp_path, main: str) -> list:
    code = _box(("app.js", "leaveChat"), ("app.js", "takeDraft"), ("app.js", "sentOut"), ("ui.js", "submit"), ("ui.js", "sendMessage"),
                ("ui.js", "flushQueue"))
    return _run(tmp_path, code.replace("const api =", "let api =") + _GOING, main)


@needs_node
def test_what_went_out_leaves_the_draft_of_the_chat_it_was_sent_from(tmp_path):
    out = _going(tmp_path, """
for (const [from, to] of [["a", "b"], ["c1", "c2"]]) {
  for (const more of ["", " and more"]) {
    open(from); input.value = "hello"; S.attachments = ["pic"]; S.textFiles = [{ name: "f" }];
    const going = submit(); await tick();
    input.value += more;
    open(to); input.value = "other chat";
    answer({ ok: true }); await going;
    calls.push([to, ...box()]);
    open(from); calls.push([from, ...box()]);
    input.value = "";
    open(to); input.value = ""; open(from);
  }
}
""")
    for came, to in (("a", "b"), ("c1", "c2")):
        assert [r for r in out if r[0] == came] == [[came, "", "", 0], [came, "and more", "", 0]]
        assert [r for r in out if r[0] == to] == [[to, "other chat", "", 0]] * 2


@needs_node
def test_what_was_written_while_it_went_out_stays_and_what_failed_stays_whole(tmp_path):
    out = _going(tmp_path, """
for (const id of ["a", "c1"]) {
  open(id); input.value = "hello"; S.attachments = ["pic"];
  let going = submit(); await tick();
  input.value = "hello, and then"; S.attachments.push("new");
  answer({ ok: true }); await going;
  calls.push([id + " sent", ...box()]);
  input.value = "kept"; S.attachments = ["pic"];
  going = submit(); await tick();
  open(id + "x");
  answer({ ok: false, error: "no" }); await going;
  calls.push([id + " other", ...box(), S.queue.length]);
  open(id); calls.push([id + " failed", ...box(), S.queue.length]);
  input.value = ""; S.attachments = [];
}
open("a"); S.busy = true; input.value = "steer";
let going = submit(); await tick();
open("b"); answer({ ok: false, error: "no" }); await going;
calls.push(["steer", S.queue.length]); open("a"); calls.push(["steered", input.value]);
""")
    for i in ("a", "c1"):
        assert [i + " sent", ", and then", "new", 0] in out
        assert [i + " other", "", "", 0, 0] in out and [i + " failed", "kept", "pic", 0, 0] in out
    assert ["steer", 0] in out and ["steered", "steer"] in out


# the server answers each request when the case says so, in any order
_CLICKS = r"""
const app = { dataset: { sec: "chat" } };
S.proj = null;
const OPENING = { clicks: 0, from: null };
const waiting = [];
const api = (path, body) => new Promise((ok) => waiting.push({ path, id: body && body.id, ok }));
const answer = (i) => waiting[i].ok({ ok: true, session: waiting[i].id, sid: waiting[i].id, history: [] });
const applyStatus = () => {}, renderHistory = () => {}, markSection = () => {}, refreshChanges = () => {}, closeSideOnMobile = () => {};
const leaveCloud = () => { CLOUD.sid = ""; };
const enterCloud = (sid, history, state, from) => { leaveChat(from); CLOUD.sid = sid; S.status.session = sid; takeDraft(); };
const shown = () => calls.push(["shown", S.status.session, input.value]);
"""


def _clicking(tmp_path, main: str) -> list:
    code = _box(("app.js", "leaveChat"), ("app.js", "takeDraft"), ("app.js", "opening"), ("app.js", "resume"),
                ("cloud.js", "openCloud"), ("ui.js", "flushQueue"))
    return _run(tmp_path, code.replace("const api =", "const unused =") + _CLICKS, main)


@needs_node
@pytest.mark.parametrize("first,second", [("openCloud", "openCloud"), ("resume", "resume"), ("resume", "openCloud"),
                                          ("openCloud", "resume")])
def test_the_last_chat_clicked_wins(tmp_path, first, second):
    out = _clicking(tmp_path, f"""
input.value = "for a";
const one = {first}("b"), two = {second}("c");
answer(1); await two; answer(0); await one;
shown();
const back = resume("a"); answer(2); await back; shown();
""")
    assert [r for r in out if r[0] == "shown"] == [["shown", "c", ""], ["shown", "a", "for a"]]


@needs_node
def test_clicking_back_to_the_chat_on_screen_wins_too(tmp_path):
    out = _clicking(tmp_path, """
input.value = "for a";
const one = resume("b");
S.status.session = "b";  // the computer's status event, before its answer
const two = resume("a");
S.status.session = "a"; const three = resume("a");
calls.push(["asked", waiting.map((w) => w.id)]);
for (let i = waiting.length - 1; i >= 0; i--) answer(i);
await one; await two; await three;
shown();
""")
    assert ["asked", ["b", "a", "a"]] in out and ["shown", "a", "for a"] in out
