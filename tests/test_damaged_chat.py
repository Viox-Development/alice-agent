"""A chat whose file is damaged goes on with what can be read, and the file is kept; one that can't be opened now is left alone
(alice/session.py, alice/state_file.py)."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

from alice import doctor, state_file
from alice import session as sess
from alice.app.server import AppState, display_history
from alice.config import alice_home
from tests.conftest import FakeProvider, make_config

SID = "20270101-120000-abcd"


def call(i, *ids):
    return {"role": "assistant", "content": f"looking {i}", "tool_calls": [
        {"id": x, "type": "function", "function": {"name": "read_file", "arguments": "{}"}} for x in ids]}


def result(x):
    return {"role": "tool", "tool_call_id": x, "name": "read_file", "content": f"text of {x} �"}


TURNS = [m for i in range(4) for m in ({"role": "user", "content": f"soru {i} ğ"}, call(i, f"a{i}", f"b{i}"), result(f"a{i}"), result(f"b{i}"),
                                       {"role": "assistant", "content": f"answer {i}"})]
EXTRA = {"permission_mode": "auto", "waiting": ["a note"]}


@pytest.fixture
def chat(tmp_path):
    path = sess.save(SID, [{"role": "system", "content": "x"}, *TURNS], tmp_path, EXTRA)
    return SimpleNamespace(path=path, good=path.read_bytes(), copies=lambda: sorted(path.parent.glob(f"{SID}.json.damaged-*")))


def told(messages):
    return [m["content"] for m in messages if m.get("_damaged") and m["role"] == "assistant"]


def kept(messages):
    return [m for m in messages if not m.get("_damaged")]


def sound(messages):
    """What a provider asks for: each call is answered right after it, and nothing is answered that was not called."""
    open_ = set()
    for m in messages:
        if m["role"] == "tool":
            open_.remove(m["tool_call_id"])
            continue
        assert not open_, "a call without its result"
        open_ = {c["id"] for c in m.get("tool_calls") or []}
    return not open_


# ------------------------------------------------------------------------------------------------ the file
def test_a_healthy_chat_is_read_and_saved_as_before(chat, tmp_path):
    assert sess.load(SID) == (SID, TURNS) and sess.load_extra(SID) == EXTRA and sess.load_cwd(SID) == str(tmp_path)
    assert chat.path.read_bytes() == chat.good and chat.copies() == []
    sess.save(SID, [{}, *TURNS, {"role": "user", "content": "more"}], tmp_path, EXTRA)
    assert len(sess.load(SID)[1]) == len(TURNS) + 1 and chat.copies() == [] and not (alice_home() / state_file.NOTES).exists()
    assert sess.rescued(SID) == ""


@pytest.mark.parametrize("raw", [b"", b"\0" * 500, b"{broken", b"[1, 2]", b'{"messages": 5}', b"\xff\xfe{\0", b"[" * 9000],
                         ids=["empty", "zeros", "broken", "list", "no messages", "bytes", "deep"])
def test_a_chat_that_gives_nothing_is_not_an_empty_one(chat, raw):
    chat.path.write_bytes(raw)
    sid, messages = sess.load(SID)
    assert kept(messages) == [] and "no message in it could be read" in told(messages)[0]
    assert [c.read_bytes() for c in chat.copies()] == [raw] and chat.copies()[0].name in told(messages)[0]
    assert sess.load(SID) == (sid, messages) and len(chat.copies()) == 1  # told once, kept once


def test_a_chat_cut_anywhere_keeps_whole_messages_and_no_open_call(chat):
    """Each of many places: nothing is invented, nothing is half, and a provider takes it."""
    whole = json.loads(chat.good)["messages"]
    for at in range(40, len(chat.good) - 1, 37):
        chat.path.write_bytes(chat.good[:at])
        messages = sess.load(SID)[1]
        rows = kept(messages)
        lost = [m for m in rows if m["content"] == sess.LOST_RESULT]
        rest = [m for m in rows if m not in lost]
        assert rest == whole[:len(rest)] and sound(messages), at
        assert len(rest) >= chat.good[:at].count(b'\n  },') and len(told(messages)) == 1
    assert chat.copies()


def test_damage_in_the_middle(chat):
    """Zeros where a block of the disk was lost, or a byte that is no text: the chat goes on before it."""
    at = chat.good.index(b"soru 2")
    for bad in (b"\0" * 6, b"soru\xff2", b'so"u 2'):
        chat.path.write_bytes(chat.good[:at] + bad + chat.good[at + 6:])
        messages = sess.load(SID)[1]
        assert kept(messages) == TURNS[:10] and sound(messages)
        assert sess.load_cwd(SID)
    assert len(chat.copies()) == 3


def test_only_the_end_of_the_file_is_damaged(chat):
    chat.path.write_bytes(chat.good + b"}}")
    assert kept(sess.load(SID)[1]) == TURNS and sess.load_extra(SID) == EXTRA


def test_the_list_still_shows_a_damaged_chat(chat, monkeypatch):
    chat.path.write_bytes(chat.good[:len(chat.good) // 2])
    assert [(r[0], r[2]) for r in sess.list_sessions()] == [(SID, "soru 0 ğ")] and chat.copies() == []  # looking mends nothing
    chat.path.write_bytes(b"")
    assert [r[0] for r in sess.list_sessions()] == [SID] and sess.list_one(SID)
    assert sess.load() is None and chat.copies() == []  # "the latest chat" is one with something in it
    chat.path.unlink()
    assert sess.list_sessions() == [] and sess.load(SID) is None


def test_the_rewind_points_of_lost_messages_go_to_the_first_lost_one(chat):
    sess.save_checkpoints(SID, {1: {"a.txt": b"1"}, 11: {"a.txt": b"2", "b.txt": None}, 16: {"b.txt": b"3", "c.txt": b"4"}})
    chat.path.write_bytes(chat.good[:chat.good.index(b"soru 2")])
    messages = sess.load(SID)[1]
    assert len(kept(messages)) == 10
    assert sess.load_checkpoints(SID) == {1: {"a.txt": b"1"}, 11: {"a.txt": b"2", "b.txt": None, "c.txt": b"4"}}


def test_the_chat_does_not_go_on_with_more_rights_than_it_had(chat, state, tmp_path):
    """extra stands last, so nearly every cut loses it."""
    inside = chat.good.index(b'"waiting"')
    for raw, mode, line in ((chat.good[:inside], "auto", False), (chat.good[:chat.good.index(b'"extra"')], "ask", True), (chat.good[:900], "ask", True)):
        chat.path.write_bytes(raw)
        messages = sess.load(SID)[1]
        assert sess.load_extra(SID)["permission_mode"] == mode and ("permission mode of this chat was lost" in told(messages)[0]) is line
    other = "20270101-140000-zzzz"
    chat.path.with_name(f"{other}.json").write_bytes(chat.good[:900])
    state._mode_override = "yolo"  # what new chats start with
    assert state.chat_for(other, room=False).agent.permissions.mode == "ask"
    sess.set_meta(SID, task={"parent": "x", "permission_mode": "yolo"})  # what ALICE gave it; the user may have picked less
    chat.path.write_bytes(chat.good[:900])
    sess.load(SID)
    assert sess.load_extra(SID) == {"permission_mode": "ask"}
    chat.path.with_name(f"{sess.LIVE_SID}.json").write_bytes(chat.good[:900])  # its bar has no mode to pick
    assert "permission mode" not in told(sess.load(sess.LIVE_SID)[1])[0] and sess.load_extra(sess.LIVE_SID) == {}


def test_a_helper_s_mode_is_not_taken_for_the_chat_s(chat, tmp_path):
    extra = {"permission_mode": "ask", "subagents": [{"options": {"permission_mode": "yolo"}}], "permission": {"permission_mode": "yolo"}}
    good = sess.save(SID, [{}, *TURNS], tmp_path, extra).read_bytes()
    for raw in (good[:-20], good.replace(b'"permission_mode": "ask"', b'"permission\xff_mode": "ask"'), good.replace(b'"ask"', b'"a\xffsk"'),
                good.replace(b'"ask"', b'"xyz"')[:-20]):
        chat.path.write_bytes(raw)
        sess.load(SID)
        assert sess.load_extra(SID)["permission_mode"] == "ask"


def test_the_mode_is_never_the_one_before(chat, tmp_path):
    for i in range(300):  # several saves within one tick of the clock, each of the same size
        mode = ("yolo", "auto")[i % 2]
        sess.save(SID, [{}, TURNS[0]], tmp_path, {"permission_mode": mode})
        assert sess.load_extra(SID) == {"permission_mode": mode}


@pytest.mark.parametrize("calls", ["x", ["x"], [{"id": 5}], [{"id": "a"}], [{"id": "a", "function": {}}]])
def test_a_call_that_makes_no_sense_is_where_the_chat_ends(chat, calls):
    chat.path.write_text(json.dumps({"messages": [TURNS[0], {"role": "assistant", "content": "", "tool_calls": calls}]})[:-2], encoding="utf-8")
    assert kept(sess.load(SID)[1]) == TURNS[:1]


def test_a_chat_that_was_deleted_while_a_save_waited_does_not_come_back(chat, tmp_path, monkeypatch):
    sess.load(SID)
    chat.path.write_bytes(chat.good[:300])
    real = state_file.read
    monkeypatch.setattr(state_file, "read", lambda p: p.unlink(missing_ok=True) or real(p))
    sess.save(SID, [{}, *TURNS], tmp_path)
    assert not chat.path.exists() and chat.copies() == []


def test_a_chat_that_is_deleted_while_a_save_waits_for_the_file_to_rest_does_not_come_back(chat, tmp_path, monkeypatch):
    import threading

    monkeypatch.setattr(state_file, "SETTLE", 1.0)
    sess.load(SID)
    chat.path.write_bytes(chat.good[:300])
    t = threading.Thread(target=sess.save, args=(SID, [{}, *TURNS], tmp_path))
    t.start()
    time.sleep(0.2)
    chat.path.unlink()
    sess.delete_copies(SID)
    t.join(20)
    assert not chat.path.exists() and chat.copies() == []


def test_other_chats_are_saved_while_a_fresh_damage_settles(chat, tmp_path, monkeypatch):
    import threading

    monkeypatch.setattr(state_file, "SETTLE", 1.5)
    chat.path.write_bytes(chat.good[:300])
    t = threading.Thread(target=sess.load, args=(SID,))
    t.start()
    time.sleep(0.2)
    began = time.monotonic()
    sess.save("20270101-130000-zzzz", [{}, *TURNS], tmp_path)
    assert time.monotonic() - began < 0.8 and t.is_alive()
    t.join(20)
    assert len(chat.copies()) == 1


def test_chats_and_lists_share_the_notes_of_damaged_files(tmp_path):
    import threading

    home = alice_home()
    (home / "sessions").mkdir(parents=True, exist_ok=True)

    def chats():
        for i in range(12):
            sid = f"20270101-1200{i:02}-many"
            (home / "sessions" / f"{sid}.json").write_bytes(b"{broken")
            sess.load(sid)

    def lists():
        for i in range(12):
            (home / f"list{i}.json").write_bytes(b"{broken")
            state_file.load(home / f"list{i}.json", str)

    both = [threading.Thread(target=f) for f in (chats, lists)]
    for t in both:
        t.start()
    for t in both:
        t.join(60)
    assert len(state_file.notes(home)) == 24 and all(n["done"] for n in state_file.notes(home))


def test_damage_that_is_found_while_saving(chat, tmp_path):
    """The chat is open: what was damaged on the disk is kept, and written anew with all of it."""
    sess.load(SID)
    for raw in (b"", b"\0" * 90, chat.good[:300], chat.good[:900] + b"\0" * 50 + chat.good[950:]):
        chat.path.write_bytes(raw)
        sess.save(SID, [{}, *TURNS], tmp_path, EXTRA)
        assert sess.load(SID) == (SID, TURNS) and raw in [c.read_bytes() for c in chat.copies()]
        assert "written it anew" in sess.rescued(SID) and sess.rescued(SID) == ""
    assert len(chat.copies()) == 4


def test_a_save_reads_the_chat_only_when_somebody_else_wrote_it(chat, tmp_path, monkeypatch):
    looked = []
    real = sess._looks_whole
    monkeypatch.setattr(sess, "_looks_whole", lambda p: looked.append(p) or real(p))
    for _n in range(3):
        sess.save(SID, [{}, *TURNS], tmp_path)
    sess.load(SID)
    sess.save(SID, [{}, *TURNS], tmp_path)
    assert looked == []
    time.sleep(0.02)
    chat.path.write_bytes(chat.good)  # the same chat in another ALICE
    sess.save(SID, [{}, *TURNS], tmp_path)
    assert len(looked) == 1 and chat.copies() == []


def test_a_chat_that_cannot_be_kept_stays_as_it_is(chat, monkeypatch):
    raw = chat.good[:400]
    chat.path.write_bytes(raw)

    def full(*a):
        raise OSError(28, "No space left on device")

    monkeypatch.setattr(state_file, "_copy", full)
    with pytest.raises(sess.ChatClosed):
        sess.load(SID)
    assert chat.path.read_bytes() == raw


def test_a_chat_being_written_is_not_damaged(chat, monkeypatch):
    import threading

    monkeypatch.setattr(state_file, "SETTLE", 0.6)
    chat.path.write_bytes(chat.good[:500])
    threading.Timer(0.3, chat.path.write_bytes, [chat.good]).start()
    assert sess.load(SID) == (SID, TURNS) and chat.copies() == []


LOOK = """
import sys, time
from pathlib import Path
from alice import session as sess
home, sid = Path(sys.argv[1]), sys.argv[2]
(home / f"ready-{sys.argv[3]}").touch()
while not (home / "go").exists():
    time.sleep(0.001)
m = sess.load(sid)[1]
print(len(m), sum(1 for x in m if x.get("_damaged")))
"""


def test_processes_that_find_the_damage_together_make_one_copy(tmp_path, chat):
    home = tmp_path / "home"
    (home / "sessions").mkdir(parents=True)
    path = home / "sessions" / f"{SID}.json"
    path.write_bytes(chat.good[:chat.good.index(b"soru 2")])
    os.utime(path, (1_760_000_000, 1_760_000_000))
    env = {**os.environ, "ALICE_HOME": str(home), "PYTHONPATH": str(Path(sess.__file__).parents[1])}
    runs = [subprocess.Popen([sys.executable, "-c", LOOK, str(home), SID, str(i)], stdout=subprocess.PIPE, text=True, env=env) for i in range(3)]
    until = time.monotonic() + 40
    while len(list(home.glob("ready-*"))) < 3 and time.monotonic() < until:
        time.sleep(0.01)
    (home / "go").touch()
    assert [p.communicate(timeout=40)[0].split() for p in runs] == [["12", "2"]] * 3
    assert len(list(path.parent.glob("*.damaged-*"))) == 1


# ------------------------------------------------------------------------------------------------ the app
@pytest.fixture
def state(workdir):
    asked = []
    prov = FakeProvider("a", lambda *a, **k: asked.append(next(x for x in (*a, *k.values()) if isinstance(x, list))) or "ok")
    st = AppState(make_config({"brain": ["a:m"], "fast": ["a:m"], "vision": ["a:m"]}), workdir, "auto", provider_factory=lambda pc: prov)
    st.asked = asked
    yield st
    st.shutdown()


@pytest.fixture
def closed(monkeypatch, chat):
    """shut(True): the chat's file can't be opened from now on."""
    at = [False]
    text, raw = Path.read_text, Path.read_bytes

    def guard(real):
        def read(self, *a, **k):
            if at[0] and self == chat.path:
                raise PermissionError(13, "in use")
            return real(self, *a, **k)
        return read

    monkeypatch.setattr(Path, "read_text", guard(text))
    monkeypatch.setattr(Path, "read_bytes", guard(raw))

    def shut(on):
        at[0] = on
        monkeypatch.setattr(sess, "SHARING_TRIES", 2 if on else 40)
        monkeypatch.setattr(state_file, "PATIENCE", 0.05 if on else 2.0)

    return shut


def has(path, text):
    try:
        return text in path.read_bytes()
    except PermissionError:  # Windows: it is being replaced
        return False


def until_done(state, what):
    end = time.monotonic() + 15
    while not what() and time.monotonic() < end:
        time.sleep(0.02)
    assert what()


@pytest.mark.parametrize("front", [False, True], ids=["behind", "in front"])
def test_the_next_message_writes_over_nothing(state, chat, front):
    raw = chat.good[:chat.good.index(b'"b2"', chat.good.index(b"text of a2"))]  # between the two results of a step
    chat.path.write_bytes(raw)
    if front:
        assert state.resume(SID)
    shown = state.history_for(SID)
    assert [i["text"] for i in shown if i["type"] == "user"] == ["soru 0 ğ", "soru 1 ğ", "soru 2 ğ"]
    assert "was damaged" in shown[-1]["text"] and shown[-1]["type"] == "assistant"
    assert state.send("go on", sid=SID) == (True, None)
    until_done(state, lambda: has(chat.path, b"go on") and not state.running())
    messages = sess.load(SID)[1]
    assert kept(messages)[:13] == TURNS[:13] and sound(messages) and len(told(messages)) == 1
    request = next(m for m in state.asked if any(x.get("content") == "go on" or "go on" in str(x.get("content")) for x in m))
    assert sound(request[1:]) and any(sess.DAMAGE_NOTE in str(m.get("content")) for m in request)
    assert [c.read_bytes() for c in chat.copies()] == [raw]


def test_a_chat_that_can_not_be_opened_says_so_and_nothing_is_written(state, chat, closed):
    closed(True)
    ok, why = state.send("hello", sid=SID)
    assert not ok and "can't be opened right now" in why
    (line,) = state.history_for(SID)
    assert line["type"] == "info" and line["text"] == why
    with pytest.raises(sess.ChatClosed):
        state.resume(SID)
    with pytest.raises(sess.ChatClosed):
        with state.at(SID):
            pass
    assert [r[0] for r in sess.list_sessions()] == [SID] and state.find_chat(SID) is None
    closed(False)
    assert chat.path.read_bytes() == chat.good and chat.copies() == []
    assert state.send("hello", sid=SID) == (True, None)
    until_done(state, lambda: has(chat.path, b"hello") and not state.running())
    assert sess.load(SID)[1][:len(TURNS)] == TURNS


def test_live_s_chat_is_not_begun_anew_while_its_file_is_closed(state, monkeypatch):
    def shut(sid=None):
        raise sess.ChatClosed

    with monkeypatch.context() as m:
        m.setattr(sess, "load", shut)
        with pytest.raises(sess.ChatClosed):
            state.live_chat()
    assert state.live is None and state.live_chat() is state.live


def test_the_page_gets_the_reason(state, chat, closed):
    import httpx

    from alice.app.server import AppServer

    srv = AppServer(state, owns_state=False).start()
    try:
        with httpx.Client(base_url=srv.url.split("/?")[0], headers={"X-Alice-Token": state.token}, timeout=20) as c:
            closed(True)
            r = c.post("/api/resume", json={"id": SID})
            assert r.status_code == 503 and "can't be opened right now" in r.json()["error"]
            r = c.post("/api/resume", json={"id": SID, "detached": True}).json()
            assert r["ok"] and "can't be opened right now" in r["history"][0]["text"]
            closed(False)
            assert c.post("/api/resume", json={"id": SID}).json()["ok"]
    finally:
        srv.stop()


def test_an_open_chat_tells_when_its_file_was_damaged(state, chat):
    assert state.resume(SID)
    said = []
    state.chat.ui.info = lambda text, level="": said.append(text)
    chat.path.write_bytes(chat.good[:200])
    state.chat.save()
    state.chat.save()
    assert len(said) == 1 and "written it anew" in said[0] and sess.load(SID)[1] == TURNS and len(chat.copies()) == 1


def test_deleting_a_chat_takes_its_copies_too(state, chat):
    other = chat.path.with_name("20270101-120000-zzzz.json.damaged-20270101-000000")
    other.write_text("{", encoding="utf-8")
    chat.path.write_bytes(chat.good[:300])
    sess.load(SID)
    assert chat.copies()
    state.delete_session(SID)
    assert chat.copies() == [] and not chat.path.exists() and other.exists() and state_file.notes(alice_home()) == []


@pytest.mark.parametrize("front", [False, True], ids=["behind", "in front"])
def test_an_emptied_chat_leaves_no_words(state, chat, front):
    if front:
        state.resume(SID)
    chat.path.write_bytes(chat.good[:-50])
    said = []
    state.chat.ui.info = lambda text, level="": said.append(text)
    assert state.clear_session(SID)["ok"]
    assert chat.copies() == [] and sess.load(SID) == (SID, []) and said == [] and sess.rescued(SID) == ""


def test_a_report_waits_until_its_chat_can_be_opened(state, chat, closed, monkeypatch):
    import threading

    closed(True)
    threading.Timer(0.5, closed, [False]).start()
    assert state.deliver(SID, "[Session finished] 'x': done") == ""
    until_done(state, lambda: has(chat.path, b"[Session finished] 'x'") and not state.running())
    assert sess.load(SID)[1][:len(TURNS)] == TURNS


def test_the_terminal_goes_on_and_says_it(chat, capsys, closed):
    from alice import cli

    agent, ctx = SimpleNamespace(messages=[{"role": "system", "content": ""}], checkpoints={},
                                 permissions=SimpleNamespace(mode="yolo")), SimpleNamespace(state={}, cwd=Path("."))
    closed(True)
    assert cli._resume(agent, ctx, SID) is None and "can't be opened" in capsys.readouterr().out
    closed(False)
    chat.path.write_bytes(chat.good[:chat.good.index(b"soru 2")])
    assert cli._resume(agent, ctx, SID) == SID and "was damaged" in " ".join(capsys.readouterr().out.split())
    assert agent.permissions.mode == "ask"
    chat.path.write_bytes(b"")
    cli._save(SID, agent, ctx)
    assert "written it anew" in " ".join(capsys.readouterr().out.split())
    assert kept(sess.load(SID)[1]) == TURNS[:10]


def test_the_doctor_shows_it_and_the_rules_page_does_not(chat):
    from alice.app.automations import Automations

    assert doctor.check_state_files().status == "ok"
    chat.path.write_bytes(chat.good[:300])
    before = chat.path.read_bytes()
    assert f"{SID}.json is damaged" in doctor.check_state_files().detail and chat.path.read_bytes() == before
    sess.load(SID)
    check = doctor.check_state_files()
    assert check.status == "warn" and str(chat.copies()[0]) in check.detail and "The file of a chat" in check.detail
    assert Automations(SimpleNamespace()).view()["file_problems"] == [] and state_file.untold(alice_home()) == []


def test_the_model_s_note_is_not_shown_as_the_user_s(chat):
    chat.path.write_bytes(b"")
    messages = sess.load(SID)[1]
    items = display_history([{"role": "system", "content": ""}, *messages], {})
    assert [i["type"] for i in items] == ["report", "assistant"] and sess.first_prompt(messages) == ""
