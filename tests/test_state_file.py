"""The lists that ALICE keeps for the user (alice/state_file.py): a damaged one is set aside and told of, one that can't be opened
is left alone, and two processes may find the damage together."""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import threading
import time
from dataclasses import asdict
from pathlib import Path
from types import SimpleNamespace

import pytest

from alice import doctor, state_file, watch_store
from alice.config import alice_home
from alice.core import rules as rmod
from alice.core.rules import Rule, RuleSet
from alice.core.schedule import ScheduledTask, TaskStore
from alice.core.wakes import Wake, Wakes
from alice.sims import kneeboard


def wakes(path):
    return Wakes(lambda *a: "", lambda *a: None, path=path)


TASKS = [asdict(ScheduledTask("0 9 * * *", f"job {i}", id=f"t{i}", created=1_760_000_000)) for i in range(3)]
RULES = [asdict(Rule("pc.gpu.temp", ">", 80 + i, "hot", id=f"r{i}")) for i in range(3)]
WAKES = [asdict(Wake(on="command", task=f"look {i}", sid="s", id=f"w{i}", created=1_760_000_000)) for i in range(3)]
# name: (rows, ids in the order of the file, add one more and save)
LISTS = {
    "tasks.json": (TASKS, lambda p: [t.id for t in TaskStore(p).tasks], lambda p: TaskStore(p).add(ScheduledTask("0 9 * * *", "new", id="new"))),
    "rules.json": (RULES, lambda p: [r.id for r in RuleSet(p).rules], lambda p: RuleSet(p).add(Rule("pc.gpu.temp", ">", 90, "x", id="new"))),
    "wakes.json": (WAKES, lambda p: [w.id for w in wakes(p).rows], lambda p: wakes(p).add(Wake(on="command", task="new", sid="s", id="new"))),
    "watches.json": ([{"id": i, "sid": "s", "target": f"log {i}"} for i in range(3)], lambda p: [r["id"] for r in watch_store.load()],
                     lambda p: watch_store.put({"id": "new", "sid": "s"} | {"id": 9})),
    "kneeboard-notes.json": ([{"time": "10:00", "text": f"n{i}"} for i in range(3)], lambda p: [n["text"] for n in kneeboard.load_notes()],
                             lambda p: kneeboard.add_note("new")),
}
NEW = {"watches.json": 9}


@pytest.fixture(params=LISTS)
def kept(request):
    """One of the lists, healthy, with three entries."""
    name = request.param
    rows, ids, add = LISTS[name]
    home = alice_home()
    home.mkdir(parents=True, exist_ok=True)
    path = home / name
    path.write_text(json.dumps(rows, ensure_ascii=False, indent=2), encoding="utf-8")
    k = SimpleNamespace(name=name, path=path, rows=rows, ids=lambda: ids(path), add=lambda: add(path), new=NEW.get(name, "new"),
                        copies=lambda: sorted(home.glob(f"{path.stem}.damaged-*.json")), all=ids(path),
                        nothing=[r.id for r in rmod.DEFAULT_RULES] if name == "rules.json" else [])
    assert len(k.all) == 3 and k.copies() == []
    return k


def cut(text):
    return text[:len(text) * 8 // 10]  # in the middle of the third entry


# ------------------------------------------------------------------------------------------------ damaged
def test_a_healthy_file_is_read_and_written_as_before(kept):
    before = kept.path.read_bytes()
    assert kept.ids() == kept.all and kept.path.read_bytes() == before
    kept.add()
    assert kept.ids() == [*kept.all, kept.new] and isinstance(json.loads(kept.path.read_text(encoding="utf-8")), list)
    assert kept.copies() == [] and state_file.untold(alice_home()) == [] and not list(alice_home().glob("*.tmp"))


@pytest.mark.parametrize("raw", [b"", b"\0" * 300, b"{broken", b'{"a": 1}', b"null", b"[" * 5000, b"\xff\xfe\x00"],
                         ids=["empty", "zeros", "broken", "not a list", "null", "deep", "bytes"])
def test_a_file_that_gives_nothing_is_set_aside_and_a_new_list_begins(kept, raw):
    kept.path.write_bytes(raw)
    assert kept.ids() == kept.nothing
    (copy,) = kept.copies()
    assert copy.read_bytes() == raw
    kept.add()
    assert kept.ids() == [*kept.nothing, kept.new] and kept.copies() == [copy] and copy.read_bytes() == raw
    (told,) = state_file.untold(alice_home())
    assert kept.name in told and copy.name in told and "nothing in it could be read" in told
    assert state_file.untold(alice_home()) == []  # once


def test_of_a_file_that_was_cut_short_the_whole_entries_stay(kept):
    raw = cut(kept.path.read_text(encoding="utf-8")).encode()
    kept.path.write_bytes(raw)
    assert kept.ids() == kept.all[:2]
    kept.add()
    assert kept.ids() == [*kept.all[:2], kept.new]
    assert [c.read_bytes() for c in kept.copies()] == [raw]
    assert "(2)" in state_file.untold(alice_home())[0]


def test_an_entry_that_nobody_can_use_is_not_dropped_without_a_word(kept):
    raw = json.dumps([kept.rows[0], "junk", {"no": "such"}, kept.rows[2]]).encode()
    kept.path.write_bytes(raw)
    assert kept.ids() == [kept.all[0], kept.all[2]] and [c.read_bytes() for c in kept.copies()] == [raw]
    assert kept.ids() == [kept.all[0], kept.all[2]] and len(kept.copies()) == 1


def test_a_file_that_is_damaged_between_reading_and_saving_is_set_aside_too(kept):
    if kept.name not in ("tasks.json", "rules.json", "wakes.json"):
        pytest.skip("reads the file anew at each change")
    it = {"tasks.json": TaskStore, "rules.json": RuleSet, "wakes.json": wakes}[kept.name](kept.path)
    kept.path.write_bytes(b"\0" * 9)
    it.remove(kept.all[0])
    assert kept.ids() == kept.all[1:] and [c.read_bytes() for c in kept.copies()] == [b"\0" * 9]


def test_what_alice_still_knows_goes_back_into_the_file():
    path = alice_home() / "tasks.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(TASKS), encoding="utf-8")
    core = TaskStore(path)
    path.write_text(cut(json.dumps(TASKS)), encoding="utf-8")
    assert core.load() and [t.id for t in core.tasks] == ["t0", "t1", "t2"] == [t.id for t in TaskStore(path).tasks]


def test_an_entry_that_was_taken_out_by_hand_does_not_come_back():
    path = alice_home() / "tasks.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(TASKS), encoding="utf-8")
    core = TaskStore(path)
    path.write_text(json.dumps([TASKS[0], TASKS[2] | {"cron": "never"}]), encoding="utf-8")  # t1 is gone, and a slip in t2
    assert core.load() and [(t.id, t.cron) for t in core.tasks] == [("t0", "0 9 * * *"), ("t2", "0 9 * * *")]


def test_each_damage_gets_a_copy_of_its_own(kept):
    for i in range(3):
        kept.path.write_bytes(b"{broken %d" % i)
        kept.ids()
    assert sorted(c.read_bytes() for c in kept.copies()) == [b"{broken %d" % i for i in range(3)]
    assert len(state_file.untold(alice_home())) == 3


def test_when_no_copy_can_be_made_the_file_stays_as_it_is(kept, monkeypatch):
    kept.path.write_bytes(b"{broken")
    real = Path.open

    def full(self, mode="r", *a, **kw):
        if ".damaged-" in self.name and "x" in mode:
            raise OSError(28, "No space left on device")
        return real(self, mode, *a, **kw)

    monkeypatch.setattr(Path, "open", full)
    try:
        kept.ids()
        kept.add()
    except OSError:
        pass  # that is the answer; what counts is that the file is as it was
    assert kept.path.read_bytes() == b"{broken" and kept.copies() == []


def test_a_list_that_can_not_be_written_makes_one_copy_not_one_a_tick(monkeypatch):
    path = alice_home() / "tasks.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(cut(json.dumps(TASKS)), encoding="utf-8")
    real = state_file.put_bytes

    def put(p, rows, over=None):
        if p == path:
            raise OSError("read-only")
        real(p, rows, over)

    monkeypatch.setattr(state_file, "put_bytes", put)
    for _n in range(4):
        assert TaskStore(path).unread
    assert len(list(alice_home().glob("tasks.damaged-*"))) == 1
    assert state_file.untold(alice_home()) == []  # ALICE doesn't go on with anything yet
    monkeypatch.setattr(state_file, "put_bytes", real)
    assert len(TaskStore(path).tasks) == 2
    assert len(list(alice_home().glob("tasks.damaged-*"))) == 1 == len(state_file.untold(alice_home()))


@pytest.mark.parametrize("at", ["note", "list", "done"])
def test_alice_ends_in_the_middle_of_it_and_the_user_still_hears_of_it(monkeypatch, at):
    path = damaged()
    real, calls = state_file.put_bytes, []

    def put(p, rows, over=None):
        calls.append(p.name)
        if calls[-1] == (path.name if at == "list" else state_file.NOTES) and len(calls) == {"note": 1, "list": 2, "done": 3}[at]:
            raise KeyboardInterrupt
        real(p, rows, over)

    with monkeypatch.context() as m:
        m.setattr(state_file, "put_bytes", put)
        with pytest.raises(KeyboardInterrupt):
            TaskStore(path)
    assert len(TaskStore(path).tasks) == 2
    assert len(list(alice_home().glob("tasks.damaged-*"))) == 1 == len(state_file.untold(alice_home()))


def test_the_same_damage_again_is_told_again_even_when_the_first_was_not_noted_as_done():
    path = damaged()
    for _n in range(2):
        path.write_bytes(b"")
        TaskStore(path)
        assert len(state_file.untold(alice_home())) == 1
        rows = json.loads((alice_home() / state_file.NOTES).read_text(encoding="utf-8"))
        (alice_home() / state_file.NOTES).write_text(json.dumps([{k: v for k, v in r.items() if k != "done"} for r in rows]), encoding="utf-8")
    assert len(list(alice_home().glob("tasks.damaged-*"))) == 2


# ------------------------------------------------------------------------------------------------ being written right now
@pytest.mark.parametrize("first", [b"", None], ids=["emptied", "half"])
@pytest.mark.parametrize("act", ["load", "save"])
def test_a_file_that_is_being_written_is_not_damaged(monkeypatch, first, act):
    monkeypatch.setattr(state_file, "SETTLE", 0.6)
    path = damaged()
    path.write_text(json.dumps(TASKS), encoding="utf-8")
    core = TaskStore(path)
    whole = json.dumps([*TASKS, TASKS[0] | {"id": "t3"}]).encode()
    half = whole[:len(whole) // 2] if first is None else first
    path.write_bytes(half)
    threading.Timer(0.3, path.write_bytes, [whole]).start()
    if act == "load":
        assert [t.id for t in TaskStore(path).tasks] == ["t0", "t1", "t2", "t3"]
        assert core.load() and len(core.tasks) == 4 and path.read_bytes() == whole
    else:
        core.save()
        assert [t.id for t in TaskStore(path).tasks] == ["t0", "t1", "t2"]
    assert not list(alice_home().glob("tasks.damaged-*")) and state_file.untold(alice_home()) == []


def test_a_file_that_never_comes_to_rest_is_left_alone(monkeypatch):
    monkeypatch.setattr(state_file, "SETTLE", 0.2)
    path = damaged()
    raw = path.read_bytes()
    monkeypatch.setattr(state_file, "abs", lambda x: 0, raising=False)  # always written just now
    assert TaskStore(path).unread and path.read_bytes() == raw and not list(alice_home().glob("tasks.damaged-*"))


def test_one_that_was_finished_while_alice_waited_to_replace_it_stays(monkeypatch):
    path, whole = damaged(), json.dumps(TASKS).encode()
    real = state_file._instead

    def instead(p, over, do):
        if p == path and over != whole:
            path.write_bytes(whole)
        real(p, over, do)

    monkeypatch.setattr(state_file, "_instead", instead)
    assert len(TaskStore(path).tasks) == 3 and path.read_bytes() == whole and state_file.untold(alice_home()) == []


@pytest.mark.skipif(sys.platform != "win32", reason="elsewhere an open file can be replaced")
def test_a_file_that_somebody_reads_is_replaced_a_moment_later(kept):
    f = kept.path.open("rb")
    threading.Timer(0.3, f.close).start()
    kept.add()
    assert kept.ids() == [*kept.all, kept.new]


def test_half_an_emoji_does_not_keep_alice_from_starting():
    path = damaged()
    path.write_text(json.dumps([TASKS[0] | {"prompt": "\ud83d"}, 5]), encoding="utf-8")
    assert TaskStore(path).tasks[0].prompt == "\ud83d" == TaskStore(path).tasks[0].prompt


# ------------------------------------------------------------------------------------------------ only closed
@pytest.fixture
def closed(monkeypatch):
    """shut(path): it can't be opened from now on; shut(None): it can again."""
    at: list = [None]
    real = Path.read_bytes

    def read(self):
        if self == at[0]:
            raise PermissionError(13, "in use")
        return real(self)

    monkeypatch.setattr(Path, "read_bytes", read)
    monkeypatch.setattr(state_file, "PATIENCE", 0.05)
    return lambda path: at.__setitem__(0, path)


@pytest.mark.parametrize("raw", [None, b"{broken"], ids=["healthy", "damaged"])
def test_a_file_that_can_not_be_opened_is_not_moved_and_not_written_over(kept, closed, raw):
    if raw:
        kept.path.write_bytes(raw)
    before = kept.path.read_bytes()
    closed(kept.path)
    with pytest.raises(state_file.Closed, match="can't be opened or changed right now"):
        kept.add()
    closed(None)
    assert kept.path.read_bytes() == before and kept.copies() == [] and state_file.untold(alice_home()) == []
    if not raw:
        assert kept.ids() == kept.all


@pytest.mark.skipif(sys.platform != "win32", reason="only Windows refuses to open a file that another program holds")
def test_a_file_that_another_program_holds(kept, monkeypatch):
    import ctypes

    monkeypatch.setattr(state_file, "PATIENCE", 0.05)
    k32 = ctypes.WinDLL("kernel32")
    k32.CreateFileW.restype = ctypes.c_void_p
    handle = k32.CreateFileW(str(kept.path), 0x80000000, 0, None, 3, 0, None)  # shared with nobody
    try:
        with pytest.raises(state_file.Closed):
            kept.add()
    finally:
        k32.CloseHandle(ctypes.c_void_p(handle))
    assert kept.ids() == kept.all and kept.copies() == []


def test_a_lock_that_ends_soon_is_waited_for(kept, closed, monkeypatch):
    if sys.platform != "win32":
        pytest.skip("elsewhere no access stays no access")
    monkeypatch.setattr(state_file, "PATIENCE", 5)
    closed(kept.path)
    threading.Timer(0.2, closed, [None]).start()
    assert kept.ids() == kept.all


def test_while_it_is_closed_nobody_says_that_there_is_no_such_task(closed):
    from alice.app.automations import Automations
    from alice.tools.core import Schedule

    path = alice_home() / "tasks.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(TASKS), encoding="utf-8")
    closed(path)
    page = Automations(SimpleNamespace())
    for action in ("task_rm", "task_run", "task_enable"):
        r = page.action(action, {"id": "t0"})
        assert not r["ok"] and "can't be opened" in r["error"]
    with pytest.raises(OSError, match="can't be opened"):
        Schedule().run(None, action="list")
    assert any("tasks.json" in text for text in page.view()["file_problems"])
    closed(None)
    assert page.view()["file_problems"] == []


def test_the_core_reads_a_closed_file_as_soon_as_it_can(closed):
    from alice.core.service import Core

    path = alice_home() / "tasks.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(TASKS), encoding="utf-8")
    closed(path)
    core = SimpleNamespace(rules=RuleSet(), tasks=TaskStore(), _last_files=None)
    Core._reload_if_changed(core)
    assert core.tasks.unread and core.tasks.tasks == []
    closed(None)
    Core._reload_if_changed(core)
    assert len(core.tasks.tasks) == 3 and core._last_files


def test_the_wake_ups_come_back_when_the_file_can_be_read_again(closed, monkeypatch):
    from alice.core import wakes as wk

    monkeypatch.setattr(wk, "LOOK", 0.05)
    path = alice_home() / "wakes.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(WAKES), encoding="utf-8")
    closed(path)
    w = wakes(path)
    w.start()
    try:
        assert w.unread and w.rows == []
        closed(None)
        until = time.monotonic() + 10
        while w.unread and time.monotonic() < until:
            time.sleep(0.02)
        assert [r.id for r in w.rows] == ["w0", "w1", "w2"]
    finally:
        w.stop()


def test_the_saved_watches_go_on_when_the_file_can_be_read_again(monkeypatch):
    from alice.app import watches
    from alice.tools import monitor

    tries = []

    def resume(*a):
        tries.append(1)
        if len(tries) < 3:
            raise state_file.Closed(Path("watches.json"))

    monkeypatch.setattr(monitor, "resume_saved", resume)
    monkeypatch.setattr(watches, "AGAIN", 0.01)
    w = watches.Watches(SimpleNamespace(cfg=None, deliver=None, _gone=None))
    w.start()
    until = time.monotonic() + 10
    while len(tries) < 3 and time.monotonic() < until:
        time.sleep(0.01)
    w.stop()
    assert len(tries) == 3


def test_a_new_watch_does_not_take_the_number_of_one_that_can_not_be_read(closed):
    from alice.tools import monitor

    watch_store.put({"id": 5, "sid": "s"})
    closed(watch_store.path())
    with pytest.raises(OSError):
        monitor.resume_saved(None, None)
    assert monitor._new_id() > 5


# ------------------------------------------------------------------------------------------------ two at once
LOOK = """
import sys, time
from pathlib import Path
from alice import state_file
from alice.core.schedule import ScheduledTask, TaskStore
home = Path(sys.argv[1])
(home / f"ready-{sys.argv[2]}").touch()
while not (home / "go").exists():
    time.sleep(0.001)
store = TaskStore(home / "tasks.json")
print(len(store.tasks), len(state_file.untold(home)))
"""


def test_two_processes_that_find_the_damage_together_make_one_copy_and_tell_once(tmp_path):
    (tmp_path / "tasks.json").write_text(cut(json.dumps(TASKS)), encoding="utf-8")
    os.utime(tmp_path / "tasks.json", (1_760_000_000, 1_760_000_000))
    env = {**os.environ, "ALICE_HOME": str(tmp_path), "PYTHONPATH": str(Path(state_file.__file__).parents[1])}
    both = [subprocess.Popen([sys.executable, "-c", LOOK, str(tmp_path), str(i)], stdout=subprocess.PIPE, text=True, env=env) for i in range(3)]
    until = time.monotonic() + 30
    while len(list(tmp_path.glob("ready-*"))) < 3 and time.monotonic() < until:
        time.sleep(0.01)
    (tmp_path / "go").touch()
    said = [p.communicate(timeout=30)[0].split() for p in both]
    assert [s[0] for s in said] == ["2"] * 3 and sorted(s[1] for s in said) == ["0", "0", "1"]
    assert len(list(tmp_path.glob("tasks.damaged-*"))) == 1 and len(TaskStore(tmp_path / "tasks.json").tasks) == 2


def test_many_threads_that_change_the_watches_lose_none():
    path = watch_store.path()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"\0" * 20)
    all_ = [threading.Thread(target=watch_store.put, args=({"id": i},)) for i in range(12)]
    for t in all_:
        t.start()
    for t in all_:
        t.join(30)
    assert sorted(r["id"] for r in watch_store.load()) == list(range(12)) and len(list(path.parent.glob("watches.damaged-*"))) == 1


# ------------------------------------------------------------------------------------------------ the user hears of it
def damaged():
    path = alice_home() / "tasks.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(cut(json.dumps(TASKS)), encoding="utf-8")
    return path


def test_the_core_tells_once():
    from alice.core.service import Core

    damaged()
    TaskStore()
    sent = []
    core = SimpleNamespace(notifier=SimpleNamespace(send=sent.append))
    Core._tell_damaged(core)
    Core._tell_damaged(core)
    (n,) = sent
    assert n.severity == "warn" and "scheduled tasks (tasks.json)" in n.body and "tasks.damaged-" in n.body


def test_the_tick_of_the_core_tells(tmp_path):
    from tests.test_core import make_core

    core, _sent = make_core(tmp_path)
    told = []
    core.notifier.send = told.append
    damaged()
    TaskStore()
    core.tick(1000)
    core.tick(1015)
    assert [n.title for n in told].count("Damaged file") == 1


def test_the_app_tells_when_it_runs_without_the_core():
    """Also of what is found only after the start, such as the watches."""
    from alice.app.wake_host import WakeHost

    told = []
    damaged()
    TaskStore()
    host = WakeHost(SimpleNamespace(reply_notify=SimpleNamespace(news=lambda **kw: told.append(kw["text"])), cfg=None))
    host.start()
    try:
        assert len(told) == 1 and "tasks.json" in told[0]
        watch_store.path().write_bytes(b"\0" * 9)
        watch_store.load()
        until = time.monotonic() + 10
        while len(told) < 2 and time.monotonic() < until:
            time.sleep(0.01)
        assert len(told) == 2 and "watches.json" in told[1]
    finally:
        host.stop()
    assert state_file._listeners == []


@pytest.mark.parametrize("lang", ["en", "tr"])
def test_a_notification_has_room_for_all_of_it(lang, monkeypatch):
    from alice import i18n
    from alice.app.reply_notify import PREVIEW

    before = i18n.language()
    i18n.set_language(lang)
    try:
        for file in (*LISTS, "rules-removed.json"):
            for n in (0, 250):
                text = state_file.text({"file": file, "copy": f"{Path(file).stem}.damaged-20270102-093000.json", "kept": n})
                assert len(text) <= PREVIEW, text
    finally:
        i18n.set_language(before)


def test_the_notes_page_comes_up_without_the_tasks(closed):
    from alice.app import journal

    closed(damaged())
    assert journal._task("brief") is None


def test_the_kneeboard_does_not_say_no_notes_while_it_can_not_be_read(closed):
    from alice.tools.flight import Flight

    kneeboard.add_note("Bingo 2.4")
    closed(kneeboard.notes_path())
    with pytest.raises(OSError, match="can't be opened"):
        Flight().run(None, action="kneeboard_show")


def test_a_kneeboard_note_that_was_saved_is_not_reported_as_an_error(closed, monkeypatch, tmp_path):
    from alice.sims import dcs
    from alice.tools.flight import Flight

    monkeypatch.setattr(dcs, "saved_games_dirs", lambda: [tmp_path])
    monkeypatch.setattr(dcs, "latest_mission", lambda dirs: closed(kneeboard.notes_path()))  # held from here on
    assert Flight().run(None, action="kneeboard_note", text="Bingo 2.4").text.startswith("done, but")
    closed(None)
    assert [n["text"] for n in kneeboard.load_notes()] == ["Bingo 2.4"]


def test_the_terminal_tells(capsys):
    from alice.core import cli

    damaged()
    assert cli.tasks_cmd(["list"]) == 0
    out = re.sub(r"\s+", "", capsys.readouterr().out)
    assert "job1" in out and "tasks.damaged-" in out
    cli.tasks_cmd(["list"])
    assert "damaged" not in capsys.readouterr().out


def test_the_page_and_the_doctor_show_it_as_long_as_the_copy_is_there():
    from alice.app.automations import Automations

    path = damaged()
    before = path.read_bytes()
    check = doctor.check_state_files()
    assert check.status == "warn" and "tasks.json is damaged" in check.detail and path.read_bytes() == before  # it only looks
    TaskStore()
    state_file.untold(alice_home())
    page = Automations(SimpleNamespace())
    (text,) = page.view()["file_problems"]
    assert doctor.check_state_files().detail == text and str(alice_home()) in text and "tasks.damaged-" in text
    next(alice_home().glob("tasks.damaged-*")).unlink()
    assert doctor.check_state_files().status == "ok" and page.view()["file_problems"] == []


def test_the_doctor_sees_an_entry_that_nobody_can_use(kept):
    kept.path.write_text(json.dumps([*kept.rows, {"no": "such"}]), encoding="utf-8")
    assert kept.name in doctor.check_state_files().detail and kept.copies() == []


def test_the_doctor_names_a_closed_file(closed):
    path = alice_home() / "rules.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("[]", encoding="utf-8")
    closed(path)
    check = doctor.check_state_files()
    assert check.status == "warn" and "rules.json can't be opened" in check.detail


def test_a_damaged_list_of_damaged_files_stops_nothing():
    damaged()
    (alice_home() / state_file.NOTES).write_text('[{"file": "x"}, 5, {"copy": 3, "file', encoding="utf-8")
    assert len(TaskStore().tasks) == 2 and len(state_file.untold(alice_home())) == 1


# ------------------------------------------------------------------------------------------------ the rules' own corners
def test_the_list_of_deleted_rules(closed):
    path = alice_home() / "rules.json"
    late = next(iter(rmod.ADDED_LATER))
    rules = RuleSet(path)
    gone_now = rules.remove(late)
    assert gone_now and late not in [r.id for r in RuleSet(path).rules]
    gone = path.with_name("rules-removed.json")
    closed(gone)
    assert late not in [r.id for r in RuleSet(path).rules]  # not known which ones were deleted: none is put back
    closed(None)
    gone.write_text('["' + late + '", "ot', encoding="utf-8")
    assert late not in [r.id for r in RuleSet(path).rules]
    assert json.loads(gone.read_text(encoding="utf-8")) == [late] and list(path.parent.glob("rules-removed.damaged-*"))
