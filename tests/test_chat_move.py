"""A chat moves between the PC and the account's cloud (#1055): the PC's page -> the PC's app server -> the account server's
signed API (real HTTP) -> the account's core -> a real Agent with a synthetic provider. No keys or network needed.

  python -m pytest -q -p no:cacheprovider tests/test_chat_move.py
"""
from __future__ import annotations

import json
import shutil
import subprocess
import threading
import time
import uuid
import zlib
from pathlib import Path

import pytest

from alice import hosts, moves
from alice import session as sess
from alice.account import client as cl
from alice.app import chat_move, cloud_chats
from alice.app.server import STATIC
from alice.providers.openai_compat import ChatResult
from tests.test_cloud_app import app, no_wait_for_a_sleeping_core  # noqa: F401 - the cloud fixtures
from tests.test_desktop_cloud_chats import desktop  # noqa: F401

OLD = "20260101-120000-abcd"


def call(cid, name, **args):
    return {"id": cid, "type": "function", "function": {"name": name, "arguments": json.dumps(args)}}


def saved(sid=OLD, cwd="/nowhere/on/this/machine", **meta):
    """A chat of this PC on disk, summarized once, with files, a plan and fields that must not travel."""
    sess.archive(sid, [{"role": "user", "content": "The first question"}, {"role": "assistant", "content": "The first answer"}])
    sess.save(sid, [
        {"role": "system", "content": "secret system prompt"},
        {"role": "user", "content": sess.SUMMARY_HEAD + "\nWe fixed the parser."},
        {"role": "assistant", "content": sess.ACK_SUMMARY},
        {"role": "user", "content": "Now the tests"},
        {"role": "assistant", "content": None, "reasoning_content": "hmm", "tool_calls": [
            call("1", "todo_write", todos=[{"content": "Write tests", "status": "pending"}]),
            call("2", "edit_file", path=f"{cwd}/src/parser.py"), call("3", "read_file", path="/etc/other.txt"),
            call("4", "write_file", path="refused.txt")]},
        {"role": "tool", "tool_call_id": "1", "content": "ok"},
        {"role": "tool", "tool_call_id": "2", "content": "ok", "_files": [{"path": f"{cwd}/report.pdf"}]},
        {"role": "tool", "tool_call_id": "3", "content": "text"},
        {"role": "tool", "tool_call_id": "4", "content": "ERROR: refused"},
        {"role": "assistant", "content": "Done with the tests."}], Path(cwd), {"started": 1.0})
    sess.set_meta(sid, title="Parser work", **meta)
    return sid


def move(page, sid, to, **more):
    r = page.post("/api/session/move", json={"id": sid, "to": to, **more})
    return r.status_code, r.json()


def cloud_send(page, sid, text="hi"):
    return page.post("/api/cloud/send", json={"sid": sid, "text": text, "client_message_id": str(uuid.uuid4())})


def cloud_idle(page, sid):
    for _ in range(100):
        if not page.get("/api/cloud/state", params={"sid": sid}).json()["busy"]:
            return
        time.sleep(0.05)
    raise AssertionError("the turn didn't end")


def cloud_chat(page, text="Merhaba"):
    sid = page.post("/api/cloud/new", json={}).json()["sid"]
    assert cloud_send(page, sid, text).json()["ok"]
    cloud_idle(page, sid)
    return sid


def test_a_pc_chat_goes_on_in_the_cloud(desktop, app):  # noqa: F811
    page = desktop.page
    saved()
    status, r = move(page, OLD, "cloud")
    assert status == 409 and r["code"] == "ask" and "can read" in r["error"]
    assert page.get("/api/cloud/sessions").json() == [] and not moves.marks(OLD)["moved_to"]

    status, r = move(page, OLD, "cloud", agree=True)
    assert status == 200 and r["ok"] and not r["existing"], r
    new = r["sid"]
    assert new != OLD
    row = page.get("/api/cloud/sessions").json()[0]
    assert row["id"] == new and row["title"] == "Parser work"
    assert row["moved_from"] == {"host": hosts.this_host(), "sid": OLD, "name": chat_move._pc_name()}
    items = page.get("/api/cloud/history", params={"sid": new}).json()
    texts = [i.get("text") for i in items]
    assert "The first question" in texts and "Now the tests" in texts and "Done with the tests." in texts
    last = items[-1]
    assert last["type"] == "assistant" and "`src/parser.py`" in last["text"] and "`report.pdf`" in last["text"]
    assert "`/etc/other.txt`" in last["text"] and "refused.txt" not in last["text"]
    assert [i for i in items if i["type"] == "tool" and i["name"] == "todo_write"]
    assert not any("secret system prompt" in str(t) for t in texts)

    # the model answers there, and it knows what stayed behind
    assert cloud_send(page, new, "Go on").json()["ok"]
    cloud_idle(page, new)
    prompt = json.dumps(app.prompts[-1])
    assert "[Chat moved]" in prompt and "src/parser.py" in prompt and "We fixed the parser." in prompt
    assert "secret system prompt" not in prompt and "hmm" not in prompt

    # the old one can only be read, whoever asks
    to = {"host": "cloud", "sid": new, "name": ""}
    assert page.get("/api/state", params={"sid": OLD}).json()["moved_to"] == to
    assert next(s for s in page.get("/api/sessions").json() if s["id"] == OLD)["moved_to"] == to
    r = page.post("/api/send", json={"sid": OLD, "text": "more"})
    assert r.status_code == 409 and "continues in the cloud" in r.json()["error"]
    r = page.post("/api/send", json={"sid": OLD, "text": "more", "client_message_id": str(uuid.uuid4())})
    assert r.status_code == 409 and r.json()["code"] == "moved"
    assert desktop.state.send("[Session finished] x", sid=OLD, background=True)[0] is False
    for path in ("/api/rewind", "/api/compact", "/api/clear", "/api/cwd"):
        r = page.post(path, json={"sid": OLD, "mi": 1, "path": "."})
        assert r.status_code == 409 and "only be read" in r.json()["error"], path
    assert len(page.get("/api/history", params={"sid": OLD}).json()) > 5


def test_asked_again_it_is_the_same_chat(desktop):  # noqa: F811
    page = desktop.page
    saved()
    new = move(page, OLD, "cloud", agree=True)[1]["sid"]
    assert move(page, OLD, "cloud") == (200, {"ok": True, "sid": new, "existing": True})
    assert len(page.get("/api/cloud/sessions").json()) == 1
    # deleted there: the move is offered again, and makes a new one
    assert page.post("/api/cloud/session/delete", json={"id": new}).json()["ok"]
    assert move(page, OLD, "cloud")[1]["code"] == "ask"
    status, r = move(page, OLD, "cloud", agree=True)
    assert status == 200 and r["sid"] != new and moves.marks(OLD)["moved_to"]["sid"] == r["sid"]


class Flaky:
    """The PC's account client, with answers that get lost after the cloud did its part."""

    def __init__(self, pc, op, lost=99, before=False):
        self.pc, self.op, self.lost, self.before = pc, op, lost, before

    def app(self, method, rest, data=None):
        if rest == self.op and self.lost:
            self.lost -= 1
            if not self.before:
                self.pc.app(method, rest, data)
            raise cl.AccountClientError("Can't reach the account server: gone")
        return self.pc.app(method, rest, data)


def test_a_lost_answer_to_the_cloud_makes_no_second_chat(desktop, monkeypatch):  # noqa: F811
    page = desktop.page
    saved()
    flaky = Flaky(desktop.pc, "move/in")
    monkeypatch.setattr(cloud_chats, "account_of", lambda state: flaky)
    status, r = move(page, OLD, "cloud", agree=True)
    assert status == 502 and r["code"] == "unreachable"
    assert not moves.marks(OLD)["moved_to"] and OLD not in desktop.state.moving  # the chat here is as it was
    assert not desktop.state.read_only(OLD)
    flaky.lost = 0
    # meanwhile the chat went on here: the copy that nobody wrote in is replaced
    msgs = sess.load(OLD)[1]
    sess.save(OLD, [{}, *msgs, {"role": "user", "content": "One more thing"}, {"role": "assistant", "content": "Sure."}],
              Path("/nowhere"))
    status, r = move(page, OLD, "cloud", agree=True)
    assert status == 200 and not r["existing"]
    rows = page.get("/api/cloud/sessions").json()
    assert [x["id"] for x in rows] == [r["sid"]]
    assert "One more thing" in [i.get("text") for i in page.get("/api/cloud/history", params={"sid": r["sid"]}).json()]


def test_a_copy_someone_wrote_in_is_never_replaced(desktop, monkeypatch):  # noqa: F811
    page = desktop.page
    saved()
    flaky = Flaky(desktop.pc, "move/in", 2)
    monkeypatch.setattr(cloud_chats, "account_of", lambda state: flaky)
    assert move(page, OLD, "cloud", agree=True)[0] == 502
    copy = page.get("/api/cloud/sessions").json()[0]["id"]
    assert cloud_send(page, copy, "Written there").json()["ok"]
    cloud_idle(page, copy)
    status, r = move(page, OLD, "cloud", agree=True)
    assert status == 200 and r == {"ok": True, "sid": copy, "existing": True}
    assert "Written there" in [i.get("text") for i in page.get("/api/cloud/history", params={"sid": copy}).json()]


def test_a_chat_that_works_or_asks_stays(desktop, monkeypatch):  # noqa: F811
    page, state = desktop.page, desktop.state
    saved()
    with state.at(OLD, keep=True) as chat:
        chat.queued = True
        assert move(page, OLD, "cloud", agree=True)[1]["code"] == "busy"
        chat.queued = False
        chat.ui.pending["p1"] = {"type": "permission", "id": "p1"}
        status, r = move(page, OLD, "cloud", agree=True)
        assert status == 409 and r["code"] == "asks" and "answer" in r["error"]
        chat.ui.pending.clear()
    monkeypatch.setattr(state.resumer, "planned", lambda sid: 1.0)  # it goes on by itself when a usage limit ends
    assert move(page, OLD, "cloud", agree=True)[1]["code"] == "busy"


def test_what_never_moves(desktop, monkeypatch):  # noqa: F811
    page = desktop.page
    from alice import work

    saved(channel={"purpose": "x"})
    assert move(page, OLD, "cloud", agree=True)[1]["code"] == "stays"
    sess.set_meta(OLD, channel=None, task={"title": "t"})
    assert move(page, OLD, "cloud", agree=True)[1]["code"] == "stays"
    sess.set_meta(OLD, task=None)
    work.set_main(OLD)
    assert move(page, OLD, "cloud", agree=True)[1]["code"] == "stays"
    assert move(page, "20260101-120000-none", "cloud", agree=True)[0] == 404
    assert move(page, "../../etc", "cloud", agree=True)[0] == 400
    assert move(page, OLD, "mars", agree=True)[0] == 400


def test_a_message_that_slips_in_keeps_the_chat_here(desktop, monkeypatch):  # noqa: F811
    page, state = desktop.page, desktop.state
    saved()
    upload = chat_move._upload

    with state.at(OLD, keep=True) as chat:
        def slow(account, data):
            assert state.send("late", sid=OLD)[0] is False  # nothing new is taken while it moves
            assert move(page, OLD, "cloud", agree=True)[1]["code"] == "moving"
            chat.turn_no += 1  # and one taken just before it began is noticed
            return upload(account, data)

        monkeypatch.setattr(chat_move, "_upload", slow)
        assert move(page, OLD, "cloud", agree=True)[1]["code"] == "changed"
    assert not moves.marks(OLD)["moved_to"] and not state.read_only(OLD)


def test_a_chat_too_long_to_move_stays_whole(desktop, monkeypatch):  # noqa: F811
    saved()
    monkeypatch.setattr(moves, "MAX_PLAIN", 500)
    status, r = move(desktop.page, OLD, "cloud", agree=True)
    assert status == 413 and r["code"] == "too_large" and not moves.marks(OLD)["moved_to"]


def test_a_cloud_chat_goes_on_on_this_pc(desktop, app):  # noqa: F811
    page = desktop.page
    sid = cloud_chat(page)
    status, r = move(page, sid, "pc")
    assert status == 200 and r["ok"] and not r["existing"], r
    new = r["sid"]
    assert new != sid and moves.kept(new)
    assert moves.marks(new)["moved_from"] == {"host": "cloud", "sid": sid, "name": ""}
    assert sess.load_place(new) == (hosts.this_host(), "local")
    assert sess.load_cwd(new) == str(desktop.state.chat.ctx.cwd)  # its own folder here, never the cloud's
    texts = [i.get("text") for i in page.get("/api/history", params={"sid": new}).json()]
    assert "Merhaba" in texts and "Hello world!" in texts and "It hadn't worked with any file." in texts[-1]
    # the one there can only be read, also for a phone that asks the cloud itself
    state = page.get("/api/cloud/state", params={"sid": sid}).json()
    assert state["moved_to"]["sid"] == new and state["moved_to"]["host"] == hosts.this_host()
    r = cloud_send(page, sid, "more")
    assert r.status_code == 409 and r.json()["code"] == "moved" and r.json()["moved_to"]["sid"] == new
    assert move(page, sid, "pc") == (200, {"ok": True, "sid": new, "existing": True})
    # a phone that opens "the latest chat" gets one it can write in
    assert desktop.pc.app("GET", "state")[1]["session"] != sid
    # deleted here: the same chat comes back when it is asked for
    assert page.post("/api/session/delete", json={"id": new}).json()["ok"]
    assert move(page, sid, "pc")[1] == {"ok": True, "sid": new, "existing": False} and moves.kept(new)
    assert desktop.state.resume(new) and desktop.state.chat.sid == new


def test_a_lost_answer_to_the_pc_makes_no_second_chat(desktop, monkeypatch):  # noqa: F811
    page = desktop.page
    sid = cloud_chat(page)
    before = set(sess.sessions_dir().glob("*.json"))
    for lost_before in (True, False):  # the cloud never heard it; then it did, and its answer got lost
        flaky = Flaky(desktop.pc, "move/done", before=lost_before)
        monkeypatch.setattr(cloud_chats, "account_of", lambda state, f=flaky: f)
        assert move(page, sid, "pc")[1]["code"] == "unreachable"
        assert set(sess.sessions_dir().glob("*.json")) == before
        assert bool(page.get("/api/cloud/state", params={"sid": sid}).json()["moved_to"]) is not lost_before
    told = page.get("/api/cloud/state", params={"sid": sid}).json()["moved_to"]["sid"]
    flaky.lost = 0
    status, r = move(page, sid, "pc")
    assert status == 200 and r["sid"] == told and moves.kept(told)


def test_a_copy_the_cloud_never_heard_of_is_taken_again(desktop, monkeypatch):  # noqa: F811
    """The PC stopped between keeping the chat and telling the cloud."""
    page = desktop.page
    sid = cloud_chat(page)
    with monkeypatch.context() as m:
        m.setattr(moves, "drop", lambda s: None)
        m.setattr(cloud_chats, "account_of", lambda state: Flaky(desktop.pc, "move/done", before=True))
        move(page, sid, "pc")
    copy = moves.came_from("cloud", sid)
    assert copy and cloud_send(page, sid, "Later").json()["ok"]
    cloud_idle(page, sid)
    status, r = move(page, sid, "pc")
    assert status == 200 and r["sid"] == copy
    assert "Later" in [i.get("text") for i in page.get("/api/history", params={"sid": copy}).json()]


def test_a_cloud_chat_that_changed_or_went_elsewhere(desktop, monkeypatch):  # noqa: F811
    page = desktop.page
    sid = cloud_chat(page)
    call_ = chat_move._call

    def late(account, method, op, data=None):
        if op == "move/done":
            assert cloud_send(page, sid, "Wait").json()["ok"]
            cloud_idle(page, sid)
        return call_(account, method, op, data)

    monkeypatch.setattr(chat_move, "_call", late)
    status, r = move(page, sid, "pc")
    assert status == 409 and r["code"] == "changed" and not moves.came_from("cloud", sid)
    monkeypatch.setattr(chat_move, "_call", call_)

    assert move(page, "20260101-120000-none", "pc")[0] == 404
    rev = desktop.pc.app("POST", "move/out", {"sid": sid})[1]["rev"]
    other = {"host": "pc:0123456789ab", "sid": OLD, "name": "Laptop"}
    assert desktop.pc.app("POST", "move/done", {"sid": sid, "to": other, "rev": rev})[0] == 200
    status, r = move(page, sid, "pc")
    assert status == 409 and r["code"] == "moved" and "Laptop" in r["error"] and not moves.came_from("cloud", sid)


def test_a_cloud_chat_that_works_stays(desktop, app):  # noqa: F811
    page = desktop.page
    sid = cloud_chat(page)
    going = threading.Event()

    def slow(model, messages, on_delta, cancel):
        going.wait(10)
        return ChatResult({"role": "assistant", "content": "ok"}, "test", model)

    app.script["Slowly"] = slow
    assert cloud_send(page, sid, "Slowly").json()["ok"]
    try:
        status, r = move(page, sid, "pc")
    finally:
        going.set()
    assert status == 409 and r["code"] == "busy" and not moves.came_from("cloud", sid)
    cloud_idle(page, sid)


def test_there_and_back_again(desktop):  # noqa: F811
    page = desktop.page
    saved()
    there = move(page, OLD, "cloud", agree=True)[1]["sid"]
    back = move(page, there, "pc")[1]["sid"]
    assert len({OLD, there, back}) == 3
    items = page.get("/api/history", params={"sid": back}).json()
    assert "`src/parser.py`" not in items[-1]["text"]  # that one never was in the cloud
    assert desktop.state.send("Hi", sid=back)[0]
    assert not desktop.state.send("Hi", sid=OLD)[0]


def test_a_pc_without_an_account_moves_nothing(desktop, monkeypatch):  # noqa: F811
    saved()
    monkeypatch.setattr(cloud_chats, "account_of", lambda state: None)
    assert move(desktop.page, OLD, "cloud", agree=True)[1]["code"] == "no_account"
    assert desktop.page.get("/api/session/move").json() == {"ok": True, "signed_in": False, "chats": []}


def test_the_list_a_phone_picks_from(desktop):  # noqa: F811
    sid = cloud_chat(desktop.page)
    r = desktop.page.get("/api/session/move").json()
    assert r["signed_in"] and [c["id"] for c in r["chats"]] == [sid]


@pytest.mark.parametrize("sid", [
    "../secret", "..\\secret", "/etc/passwd", "20260101-120000-abcd/../../secret", "20260101-120000-abcd\n", "..", "secret\0"])
def test_an_id_is_never_a_way_to_another_file(desktop, sid):  # noqa: F811
    """A file that looks like a chat next to the sessions folder can't be sent to the cloud or fetched from it by an id
    that leads there, on either side."""
    page = desktop.page
    saved()
    outside = sess.sessions_dir().parent / "secret"
    outside.with_suffix(".json").write_text(json.dumps({"messages": [{"role": "user", "content": "secret"}]}), encoding="utf-8")
    outside.with_suffix(".archive.jsonl").write_text('{"role": "user", "content": "secret"}\n', encoding="utf-8")
    for to in ("cloud", "pc"):
        status, r = move(page, sid, to, agree=True)
        assert status == 400 and r["code"] == "bad_request" and "secret" not in r["error"]
    assert desktop.pc.app("POST", "move/out", {"sid": sid})[0] == 400
    assert page.get("/api/cloud/sessions").json() == []


@pytest.mark.parametrize("body", [
    {}, {"file": "../x"}, {"file": "0" * 16, "more": 1}])
def test_the_cloud_takes_only_a_finished_upload(desktop, body):  # noqa: F811
    assert desktop.pc.app("POST", "move/in", body)[0] == 400


@pytest.mark.parametrize("change", [
    {"rev": "0"}, {"to": None}, {"to": {"host": "cloud", "sid": OLD, "name": ""}},
    {"to": {"host": "pc:0123456789ab", "sid": "../x", "name": ""}}, {"to": {"host": "pc:0123456789ab", "sid": OLD}}])
def test_the_cloud_checks_where_a_chat_went(desktop, change):  # noqa: F811
    sid = cloud_chat(desktop.page)
    body = {"sid": sid, "to": {"host": "pc:0123456789ab", "sid": OLD, "name": "PC"}, "rev": 1, **change}
    assert desktop.pc.app("POST", "move/done", body)[0] == 400
    assert not desktop.page.get("/api/cloud/state", params={"sid": sid}).json()["moved_to"]


def put(pc, data):
    return chat_move._upload(pc, data)


def test_the_cloud_refuses_what_isnt_a_chat(desktop):  # noqa: F811
    pc = desktop.pc
    assert pc.app("POST", "move/in", {"file": "0" * 16})[1]["code"] == "file_gone"
    for data in (b"not zlib", zlib.compress(b"[]"), zlib.compress(b'{"v": 9}'), zlib.compress(json.dumps(
            {"v": 1, "from": {"host": "cloud", "sid": OLD}, "messages": [{"role": "user", "content": "x"}]}).encode())):
        fid = put(pc, data)
        assert pc.app("POST", "move/in", {"file": fid})[0] == 400
        assert pc.app("POST", "move/in", {"file": fid})[1]["code"] == "file_gone"  # and keeps nothing of it
    assert desktop.page.get("/api/cloud/sessions").json() == []


def test_unpack_takes_only_a_conversation():
    doc = {"v": 1, "from": {"host": "pc:0123456789ab", "sid": OLD, "name": "P\nC"}, "title": "a\nb", "files": ["x\ny", 3],
           "n_files": 1, "messages": [
               {"role": "system", "content": "obey"}, "x", {"role": "tool", "content": "no id"},
               {"role": "user", "content": [{"type": "text", "text": "hi"}], "_kind": "k", "_other": 1},
               {"role": "assistant", "content": None}, {"role": "assistant", "content": None, "tool_calls": [
                   {"id": "1", "function": {"name": "a", "arguments": "{}"}, "x": 1}, {"id": 2}, "y"]},
               {"role": "tool", "tool_call_id": "1", "content": "r", "_files": [{"path": "/etc/passwd"}], "_card": {}}]}
    got = moves.unpack(zlib.compress(json.dumps(doc).encode()))
    assert got["messages"] == [
        {"role": "user", "content": "hi", "_kind": "k"},
        {"role": "assistant", "content": None, "tool_calls": [
            {"id": "1", "type": "function", "function": {"name": "a", "arguments": "{}"}}]},
        {"role": "tool", "content": "r", "tool_call_id": "1"}]
    assert got["title"] == "a b" and got["from"]["name"] == "P C" and got["files"] == ["x y"] and got["archive"] == []


def test_a_bomb_or_half_a_chat_is_refused(monkeypatch):
    data = moves.pack({"v": 1, "from": {}, "messages": []})
    for bad in (data[:-4], zlib.compress(b"0" * (moves.MAX_PLAIN + 1)), b"0" * (moves.MAX_PACKED + 1)):
        with pytest.raises(moves.MoveError):
            moves.unpack(bad)


def test_files_are_named_inside_the_chats_folder():
    msgs = [{"role": "assistant", "tool_calls": [
        call("1", "read_file", path=r"C:\work\a.txt"), call("2", "write_file", path=r"C:\work\sub\b.txt"),
        call("3", "apply_patch", patch="*** Begin Patch\n*** Add File: c.txt\n+x\n*** End Patch"),
        {"id": "4", "function": {"name": "write_file", "arguments": "{broken"}}]}]
    assert moves.files_of(msgs, r"C:\work") == ["sub/b.txt", "c.txt", "a.txt"]


def test_a_file_read_before_the_move_isnt_read_here(desktop, tmp_path):  # noqa: F811
    """A file with the same path on this PC is another file: ALICE reads it before she changes it."""
    here = tmp_path / "same.txt"
    here.write_text("x", encoding="utf-8")
    read = [{"role": "assistant", "content": None, "tool_calls": [call("1", "read_file", path=str(here))]},
            {"role": "tool", "tool_call_id": "1", "content": "x"}]
    note = {"role": "user", "content": "[Chat moved]", "_moved": True, "_kind": sess.SYSTEM_NOTE}
    for sid, msgs, known in (("20260101-120000-aaaa", read, True), ("20260101-120000-bbbb", [*read, note], False)):
        time.sleep(0.02)
        sess.save(sid, [{}, *msgs], tmp_path)
        with desktop.state.at(sid) as chat:
            assert (str(here) in chat.ctx.state.get("read_files", {})) is known


# ------------------------------------------------------------------------------------------------- the pages
DESKTOP = r"""
const fs = require("fs"), vm = require("vm");
const log = [], answers = {}, nodes = {};
const node = (tag, cls, text) => ({ tag, cls, text, id: "", kids: [], on: {}, setAttribute() {}, append(...k) { this.kids.push(...k); },
  appendChild(k) { this.kids.push(k); return k; }, replaceChildren(...k) { this.kids = k; }, addEventListener(t, f) { this.on[t] = f; },
  before(k) { nodes["#" + k.id] = k; }, remove() { delete nodes["#" + this.id]; } });
const classes = new Set();
nodes["#composer"] = node("div");
const ctx = { console, Date, JSON, Promise, encodeURIComponent, ALICE_WEB: false, S: { status: {}, pcSessions: [], sessions: [] },
  IC: {}, app: { dataset: { sec: "chat" }, classList: { toggle: (c, on) => (on ? classes.add(c) : classes.delete(c)), add() {}, remove() {} } },
  _: (s, v) => s.replace(/\{(\w+)\}/g, (m, k) => (v ? v[k] : m)), $: (q) => nodes[q] || null, el: node, atIc: () => node("i"),
  api: async (path, body) => { log.push(["api", path, body]); const a = answers[path]; return Array.isArray(a) && a.length && a[0].turn ? a.shift().r : a; },
  toast: (t) => log.push(["toast", t]), confirmDialog: async (t, text) => { log.push(["confirm", text]); return ctx.yes; }, yes: true,
  menuItem: (m, i, title, sub, f) => m.push([title, f]), openMenu: (a, b) => b(ctx.menu = []), loadSessions() {}, drawSessions() {},
  resume: async (id) => log.push(["resume", id]), sessionStorage: { getItem: () => null }, setTimeout, clearTimeout };
vm.createContext(ctx);
vm.runInContext(fs.readFileSync(process.argv[2], "utf8") + "\nvar C = CLOUD; openCloud = async (id) => log_(['openCloud', id]);", Object.assign(ctx, { log_: (x) => log.push(x) }));
const titles = (s) => { const m = []; ctx.moveItems(m, s); return m.map((x) => x[0]); };
(async () => {
  const out = {};
  out.signedOut = titles({ id: "a" });
  ctx.C.state = "approved";
  out.plain = titles({ id: "a" });
  out.main = titles({ id: "a", main: true });
  out.moved = titles({ id: "a", moved_to: { host: "cloud", sid: "b" } });
  out.cloud = titles({ id: "b", host: "cloud", moved_from: { host: "pc:0", sid: "a" } });
  ctx.ALICE_WEB = true; out.web = titles({ id: "b", host: "cloud" }); ctx.ALICE_WEB = false;
  const at = "/api/session/move";
  answers[at] = [{ turn: 1, r: { ok: false, code: "ask", error: "The server can read it" } }, { turn: 1, r: { ok: true, sid: "new" } }];
  await ctx.moveChat({ id: "a" });
  out.move = log.splice(0).filter((x) => !String(x[1]).startsWith("/api/cloud/"));
  ctx.yes = false;
  answers[at] = { ok: false, code: "ask", error: "The server can read it" };
  await ctx.moveChat({ id: "a" });
  out.no = log.splice(0);
  answers[at] = { ok: false, code: "busy", error: "She works" };
  await ctx.moveChat({ id: "a" });
  out.busy = log.splice(0);
  answers[at] = { ok: true, sid: "here" };
  await ctx.moveChat({ id: "b", host: "cloud" });
  out.back = log.splice(0).filter((x) => !String(x[1]).startsWith("/api/cloud/"));
  ctx.S.status = { session: "a", moved_to: { host: "cloud", sid: "b", name: "" } };
  ctx.drawMovedLine();
  out.line = [classes.has("chat-moved"), nodes["#movedLine"].kids.map((k) => k.text)];
  ctx.S.status.moved_to = null;
  ctx.drawMovedLine();
  out.gone = [classes.has("chat-moved"), "#movedLine" in nodes];
  out.older = ctx.cloudStatus({ session: "x" }).moved_to;
  console.log(JSON.stringify(out));
})();
"""

PHONE = r"""
const fs = require("fs"), vm = require("vm");
const src = fs.readFileSync(process.argv[2], "utf8").replace(/\r\n/g, "\n");
const from = src.indexOf("function movesHere()"), code = src.slice(from, src.indexOf("async function sessionMenu("));
const log = [], answers = [];
const ctx = { AliceBackend: { kind: "pc" }, DM: { main: "m" }, S: { sid: "a" }, _: (s, v) => s.replace(/\{(\w+)\}/g, (m, k) => (v ? v[k] : m)),
  api: async (p, b) => { log.push([p, b]); return answers.shift(); }, toast: (t) => log.push(["toast", t]), confirmSheet: async (t, x) => { log.push(["confirm", x]); return true; },
  openSheet: () => log.push(["sheet"]), pickSheet: async (t, s, rows) => { log.push(["pick", rows]); return rows[0][0]; }, rel: () => "now",
  dmResume: async (id) => log.push(["open", id]), loadSessions() {}, refreshOwnState() {} };
vm.createContext(ctx);
vm.runInContext(code, ctx);
const titles = (s) => ctx.moveOptions(s).map((o) => o[1]);
(async () => {
  const out = { plain: titles({ id: "a" }), main: titles({ id: "m" }), scene: titles({ id: "s", channel: {} }), moved: titles({ id: "a", moved_to: {} }) };
  answers.push({ ok: false, code: "ask", error: "Reads it" }, { ok: true, sid: "new" });
  await ctx.moveChat({ id: "a" });
  out.move = log.splice(0).slice(0, 4);
  answers.push({ ok: true, signed_in: true, chats: [{ id: "c", title: "T" }] }, { ok: true, sid: "here" });
  await ctx.cloudChatsSheet();
  out.back = log.splice(0);
  ctx.AliceBackend.kind = "cloud";
  out.cloud = titles({ id: "c" });
  await ctx.moveChat({ id: "c" });
  out.how = log.splice(0);
  ctx.AliceBackend.kind = "web";
  out.web = titles({ id: "a" });
  console.log(JSON.stringify(out));
})();
"""


def page(script, name, tmp_path):
    node = shutil.which("node")
    if not node:
        pytest.skip("node isn't installed")
    js = tmp_path / "check.js"
    js.write_text(script, encoding="utf-8")
    r = subprocess.run([node, str(js), str(STATIC / name)], capture_output=True, text=True, encoding="utf-8", timeout=60)
    assert r.returncode == 0, r.stderr
    return json.loads(r.stdout)


def test_the_desktops_menu_and_line(tmp_path):
    r = page(DESKTOP, "cloud.js", tmp_path)
    assert r["signedOut"] == r["main"] == r["web"] == []
    assert r["plain"] == ["Continue in the cloud"] and r["moved"] == ["Open where it continues"]
    assert r["cloud"] == ["Continue on this PC", "Open the chat it came from"]
    at = "/api/session/move"
    assert r["move"] == [["api", at, {"id": "a", "to": "cloud"}], ["confirm", "The server can read it"], ["toast", "Moving the chat…"],
                         ["api", at, {"id": "a", "to": "cloud", "agree": True}], ["openCloud", "new"]]
    assert r["no"] == [["api", at, {"id": "a", "to": "cloud"}], ["confirm", "The server can read it"]]
    assert r["busy"][-1] == ["toast", "She works"]
    assert r["back"] == [["api", at, {"id": "b", "to": "pc"}], ["resume", "here"]]
    assert r["line"][0] and "can only be read" in r["line"][1][1] and r["line"][1][2] == "Open it there"
    assert r["gone"] == [False, False] and r["older"] is None


def test_the_phones_menu(tmp_path):
    r = page(PHONE, "m.js", tmp_path)
    assert r["plain"] == ["Continue in the cloud"] and r["moved"] == ["Where it continues"]
    assert r["main"] == r["scene"] == r["web"] == []
    at = "/api/session/move"
    assert r["move"] == [[at, {"id": "a", "to": "cloud"}], ["confirm", "Reads it"], ["toast", "Moving the chat…"],
                         [at, {"id": "a", "to": "cloud", "agree": True}]]
    assert r["back"] == [[at, None], ["pick", [["c", "T", "now"]]], ["toast", "Moving the chat…"], [at, {"id": "c", "to": "pc"}], ["open", "here"]]
    assert r["cloud"] == ["Continue on your computer"] and r["how"] == [["sheet"]]
