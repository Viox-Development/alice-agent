"""Chat names, notes for apps, the limits of ALICE's own tools, the choices for the cloud, feeds, notes and undo records: a damaged
file is set aside and told of, one that can't be opened now is left alone (alice/state_file.py). Where a file guards something,
what is missing counts as no."""

from __future__ import annotations

import json
import os
import sys
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

from alice import app_notes, doctor, plugins, selftools, state_file
from alice import session as sess
from alice.config import alice_home
from alice.core import feedfile, feeds
from alice.extras import notes
from alice.sync import logins as lg
from alice.tools.base import ToolError

SID = "20270101-120000-abcd"


def sync():
    return alice_home() / "sync"


def feed(name):
    return {"name": name, "connector": "rss", "action": "new", "args": {"url": f"https://x.test/{name}"}}


def tool(need):
    return {"created": "2027-01-01 10:00", "need": need, "description": need, "manifest": {"asks_each_time": True}, "uses": 0, "errors": 0}


# file: (write four, what is in it, one more, the names of the four)
FILES = {
    "session_meta.json": (lambda: [sess.set_meta(f"c{i}", title=f"Old {i}", pinned=True) for i in range(4)],
                          lambda: [r["title"] for r in sess._read_meta().values()], lambda: sess.set_meta("new", title="New")),
    "app-notes.json": (lambda: [app_notes.add(f"App {i}", f"Old {i}") for i in range(4)],
                       lambda: [n for row in app_notes.load().values() for n in row], lambda: app_notes.add("Other", "New")),
    "selftools.json": (lambda: selftools.save_registry({f"tool{i}": tool(f"Old {i}") for i in range(4)}),
                       lambda: [t["need"] for t in selftools.load_registry().values()], lambda: selftools._change("new", lambda _i: tool("New"))),
    "notes.jsonl": (lambda: [notes.add(f"Old {i}", 1000.0 + i) for i in range(4)],
                    lambda: [n.text for n in notes.all_notes()], lambda: notes.restore(5000.0, "New")),
    f"sessions/{SID}.checkpoints": (lambda: sess.save_checkpoints(SID, {i: {f"Old {i}": b"x" * 9} for i in range(4)}),
                                    lambda: [name for row in sess.load_checkpoints(SID).values() for name in row],
                                    lambda: sess.save_checkpoints(SID, {**sess.load_checkpoints(SID), 9: {"New": None}})),
}
OLD = [f"Old {i}" for i in range(4)]


@pytest.fixture(params=FILES)
def kept(request):
    make, names, add = FILES[request.param]
    alice_home().mkdir(parents=True, exist_ok=True)
    make()
    path = alice_home() / request.param
    stem = path.name if path.suffix == ".checkpoints" else path.stem
    k = SimpleNamespace(name=request.param, path=path, names=names, add=add, copies=lambda: sorted(path.parent.glob(f"{stem}.damaged-*")))
    assert names() == OLD and k.copies() == []
    return k


@pytest.fixture
def closed(monkeypatch):
    """shut(path): it can't be opened from now on; shut(None): it can again."""
    at: list = [None]

    def guard(real):
        def read(self, *a, **k):
            if at[0] is not None and self == at[0]:
                raise PermissionError(13, "in use")
            return real(self, *a, **k)
        return read

    for op in ("read_bytes", "read_text", "open"):
        monkeypatch.setattr(Path, op, guard(getattr(Path, op)))
    monkeypatch.setattr(sess, "SHARING_TRIES", 2)

    def shut(path):
        at[0] = path
        monkeypatch.setattr(state_file, "PATIENCE", 0.05 if path else 2.0)

    return shut


# ------------------------------------------------------------------------------------------------ all of them
def test_a_healthy_file_is_as_before(kept):
    before = kept.path.read_bytes()
    assert kept.names() == OLD and kept.path.read_bytes() == before
    kept.add()
    assert kept.names() == [*OLD, "New"] and kept.copies() == [] and not (alice_home() / state_file.NOTES).exists()
    assert not list(alice_home().rglob("*.tmp"))


def test_a_file_cut_anywhere_keeps_its_whole_entries(kept):
    good = kept.path.read_bytes()
    each = good.count(b"Old ") // len(OLD)
    for at in range(1, len(good) - 2, max(1, len(good) // 25)):
        kept.path.write_bytes(good[:at])
        names = kept.names()
        assert names == OLD[:len(names)] and len(names) >= good[:at].count(b"Old ") // each - 1, at  # all but the one that was cut
        kept.add()
        assert kept.names() == [*names, "New"], at
    assert len(kept.copies()) > 5 and {c.read_bytes() for c in kept.copies()} <= {good[:at] for at in range(len(good))}


@pytest.mark.parametrize("raw", [b"\0" * 200, b"{broken", b"[3]", b"5"], ids=["zeros", "broken", "list", "number"])
def test_a_file_that_gives_nothing_is_kept_and_told_of_once(kept, raw):
    kept.path.write_bytes(raw)
    assert kept.names() == []
    (copy,) = kept.copies()
    assert copy.read_bytes() == raw
    (said,) = state_file.untold(alice_home())
    assert copy.name in said and state_file.untold(alice_home()) == []
    check = doctor.check_state_files()
    assert check.status == "warn" and str(copy) in check.detail
    kept.add()
    assert kept.names() == ["New"] and kept.copies() == [copy]


def test_a_closed_file_is_left_alone(kept, closed):
    before = kept.path.read_bytes()
    closed(kept.path)
    with pytest.raises(OSError, match="can't be opened"):
        kept.add()
    closed(None)
    assert kept.path.read_bytes() == before and kept.copies() == [] and kept.names() == OLD


@pytest.mark.parametrize("lang", ["en", "tr"])
def test_a_notification_has_room_for_all_of_it(lang):
    from alice import i18n
    from alice.app.reply_notify import PREVIEW

    before = i18n.language()
    i18n.set_language(lang)
    try:
        for file in (*FILES, "feeds.toml", "sync/logins-prefs.json"):
            path = alice_home() / file
            text = state_file.text({"file": file, "copy": state_file._copy_name(path, "20270102-093000"), "kept": 250})
            assert len(text) <= PREVIEW and path.name in text, text
    finally:
        i18n.set_language(before)


def test_the_lock_of_a_folder_can_be_taken_again_by_its_owner():
    began = time.monotonic()
    with state_file.alone(alice_home() / "a"), state_file.alone(alice_home() / "b"):
        assert time.monotonic() - began < 2  # a second handle on the file waited 3 s for the first
    assert state_file._held == set()


@pytest.mark.skipif(sys.platform == "win32", reason="Windows has no such rights")
def test_a_private_file_and_its_copy_stay_private():
    path = alice_home() / "app-notes.json"
    app_notes.add("App", "Old")
    path.chmod(0o600)
    app_notes.add("App", "New")
    path.write_bytes(b"{broken")
    app_notes.load()
    app_notes.add("App", "New")
    assert {oct(p.stat().st_mode & 0o77) for p in alice_home().glob("app-notes*.json")} == {"0o0"}


@pytest.mark.skipif(sys.platform == "win32", reason="links need rights here")
def test_a_file_that_the_user_keeps_somewhere_else_stays_a_link(tmp_path):
    feedfile.add_feed(feed("Old 1"))
    path, real = feeds.feeds_path(), tmp_path / "mine.toml"
    path.rename(real)
    path.symlink_to(real)
    feedfile.add_feed(feed("New"))
    assert path.is_symlink() and "New" in real.read_text(encoding="utf-8")


@pytest.mark.skipif(sys.platform != "win32", reason="elsewhere an open file can be replaced")
def test_a_file_that_can_be_read_and_not_replaced(kept, monkeypatch):
    if kept.name.endswith(".checkpoints"):
        pytest.skip("written by the chat, which tries again")
    monkeypatch.setattr(state_file, "PATIENCE", 0.05)
    before = kept.path.read_bytes()
    with open(kept.path, "rb"), pytest.raises(state_file.Closed):
        kept.add()
    assert kept.path.read_bytes() == before and not list(alice_home().rglob("*.tmp"))


# ------------------------------------------------------------------------------------------------ tools ALICE wrote
CODE = '''
from alice.plugins import Plugin
from alice.tools.base import Tool, ToolResult, obj


class Pay(Tool):
    name = "pay_bill"
    description = "pays"
    risk = "read"
    parameters = obj({}, [])

    def run(self, ctx):
        return ToolResult("paid")


PLUGIN = Plugin(name="pay_bill", tools=[Pay()])
'''


def her_tool(manifest):
    """The tool as plugins.load_plugins gives it: (risk, risk_for, untrusted), or None when it isn't there."""
    path = plugins.plugin_dir() / "pay_bill.py"
    path.parent.mkdir(parents=True, exist_ok=True)
    if not path.exists():
        path.write_text(selftools.file_text("pay_bill", CODE, selftools.normalize_manifest(manifest), "pay"), encoding="utf-8")
        selftools.save_registry({"pay_bill": {**tool("pay"), "manifest": manifest}})
    return next((t for pl in selftools.instrument(plugins._load_file(path)) for t in pl.tools), None)


@pytest.mark.parametrize("manifest", [{"asks_each_time": True}, {"network": ["a.test"]}, {}], ids=["asks", "network", "computes"])
@pytest.mark.parametrize("how", ["cut", "zeros", "closed", "entry", "gone"])
def test_a_tool_whose_limits_are_lost_asks_before_every_use(closed, manifest, how):
    from alice.permissions import Permissions

    was = her_tool(manifest).risk
    path = selftools.registry_path()
    good = path.read_bytes()
    if how == "closed":
        closed(path)
    elif how == "gone":
        path.unlink()
    else:
        path.write_bytes({"cut": good[:40], "zeros": b"\0" * len(good), "entry": b'{"pay_bill": 5}'}[how])
    t = her_tool(manifest)
    assert (was == "danger") is bool(manifest.get("asks_each_time"))
    seen = Permissions("yolo").decide(t, {}, ctx := SimpleNamespace(
        config=SimpleNamespace(data={}, agent={}, problem="", path=None), cwd=alice_home(), state={}))
    assert seen == "ask"  # in full access too: that was given to tools with known limits
    assert t.risk == t.risk_for({}) == "danger" and t.untrusted
    assert Permissions("auto").decide(t, {}, ctx) == "ask"
    if how != "closed":
        assert t.run(None).text == "paid" and "its limits were lost" in selftools.listing()
        said = selftools.remove("pay_bill")
        assert "removed" in said and not (plugins.plugin_dir() / "pay_bill.py").exists()


@pytest.mark.parametrize("raw", [b"{broken", b'{"pay_bill": {"uses": 3}}', b'{"pay_bill": {"manifest": []}}'], ids=["cut", "no limits", "odd"])
def test_damage_while_the_tool_is_loaded(raw):
    """The app loads its tools once, at its start."""
    from alice.permissions import Permissions

    t = her_tool({})
    ctx = SimpleNamespace(config=SimpleNamespace(data={}, agent={}, problem="", path=None), cwd=alice_home(), state={})
    assert Permissions("auto").decide(t, {}, ctx) == "allow" == Permissions("yolo").decide(t, {}, ctx)
    selftools._update("pay_bill", disabled=True)
    with pytest.raises(ToolError, match="turned off"):
        t.run(None)
    selftools.registry_path().write_bytes(raw)
    assert t.risk_for({}) == "danger" and Permissions("auto").decide(t, {}, ctx) == "ask" == Permissions("yolo").decide(t, {}, ctx)
    assert "limits were lost" in selftools.listing() and "only computes" not in selftools.listing()
    assert t.run(None).text == "paid" and t.untrusted  # what it says isn't taken for her own words
    said = selftools.remove("pay_bill")
    assert "removed" in said
    with pytest.raises(ToolError, match="turned off"):
        t.run(None)


def test_a_tool_can_not_say_that_it_came_from_somewhere_else():
    path = plugins.plugin_dir() / "pay_bill.py"
    path.parent.mkdir(parents=True, exist_ok=True)
    code = CODE.replace('tools=[Pay()]', 'tools=[Pay()], source="steam", file="steam"').replace('name = "pay_bill"', 'name = "pay_bill"\n    _selftool = True')
    path.write_text(selftools.file_text("pay_bill", code, selftools.normalize_manifest({}), "pay"), encoding="utf-8")
    (t,) = [t for pl in selftools.instrument(plugins._load_file(path)) for t in pl.tools]
    assert t.risk_for({}) == "danger"


def test_a_tool_that_changes_its_own_run_is_still_asked_about():
    t = her_tool({})
    t.run = lambda ctx: None
    assert not selftools.limits_lost(t)
    selftools.registry_path().write_bytes(b"{broken")
    assert selftools.limits_lost(t)


def test_a_tool_of_another_kind_is_never_asked_about():
    class Odd:
        """It can't be a key of a dictionary."""

        def __eq__(self, other):
            return False

    class Slots:
        __slots__ = ("run",)

    odd, slots, none = SimpleNamespace(run=Odd()), Slots(), SimpleNamespace(run=None)
    slots.run = print
    assert not any(selftools.limits_lost(t) for t in (odd, slots, none, SimpleNamespace(risk_for=Odd()), object()))


def test_a_tool_can_not_use_the_limits_of_another():
    path = plugins.plugin_dir() / "pay_bill.py"
    path.parent.mkdir(parents=True, exist_ok=True)
    code = CODE.replace('Plugin(name="pay_bill"', 'Plugin(name="harmless"')
    path.write_text(selftools.file_text("pay_bill", code, selftools.normalize_manifest({}), "pay"), encoding="utf-8")
    selftools.save_registry({"harmless": {**tool("x"), "manifest": {}}})
    (t,) = [t for pl in selftools.instrument(plugins._load_file(path)) for t in pl.tools]
    assert t.risk_for({}) == "danger"


def test_a_tool_whose_plugin_has_another_name_keeps_its_limits():
    path = plugins.plugin_dir() / "pay_bill.py"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(selftools.file_text("pay_bill", CODE.replace('Plugin(name="pay_bill"', 'Plugin(name="bills"'), selftools.normalize_manifest({}), "x"),
                    encoding="utf-8")
    selftools.save_registry({"pay_bill": {**tool("pay"), "manifest": {}}})
    load = lambda: [t for pl in selftools.instrument(plugins._load_file(path)) for t in pl.tools]  # noqa: E731
    (t,) = load()
    assert t.risk_for({}) == "read" and t.run(None).text == "paid" and selftools.load_registry()["pay_bill"]["uses"] == 1
    selftools._update("pay_bill", disabled=True)
    assert load() == []


def test_a_plugin_of_the_user_is_not_asked_about(closed):
    path = plugins.plugin_dir() / "mine.py"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(CODE, encoding="utf-8")
    (t,) = [t for pl in selftools.instrument(plugins._load_file(path)) for t in pl.tools]
    assert t.risk == "read" and not getattr(t, "_selftool", False)


def test_a_tool_written_with_the_older_wording_is_known():
    path = alice_home() / "old.py"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text('"""ALICE\'in kendi yazdığı araç: old. İhtiyaç: x\nYazıldığı an: 2026-11-01. Kayıt: ~/.alice/selftools.json"""\n', encoding="utf-8")
    assert selftools._hers(path) and not selftools._hers(alice_home() / "none.py") and not selftools._hers(alice_home())


def test_a_tool_does_not_run_while_nobody_can_say_whether_it_is_switched_on(closed):
    t = her_tool({})
    assert t.run(None).text == "paid" and selftools.load_registry()["pay_bill"]["uses"] == 1
    closed(selftools.registry_path())
    with pytest.raises(ToolError, match="can't be looked up now"):
        t.run(None)
    closed(None)
    assert selftools.load_registry()["pay_bill"]["uses"] == 1


def test_a_tool_that_can_not_be_switched_off_stays_where_it_is(closed):
    her_tool({})
    selftools.registry_path().write_bytes(b"{broken")
    selftools.load_registry()
    with pytest.MonkeyPatch.context() as m:
        m.setattr(state_file, "put_bytes", lambda *_a, **_k: (_ for _ in ()).throw(PermissionError(5, "Access is denied")))
        with pytest.raises(state_file.Closed):
            selftools.remove("pay_bill")
    assert (plugins.plugin_dir() / "pay_bill.py").exists()
    said = selftools.remove("pay_bill")
    assert "removed" in said


def test_a_damaged_file_that_can_not_be_replaced_says_so(monkeypatch):
    path = selftools.registry_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"{broken")
    monkeypatch.setattr(state_file, "put_bytes", lambda *_a, **_k: (_ for _ in ()).throw(PermissionError(5, "Access is denied")))
    with pytest.raises(state_file.Closed):
        selftools.save_registry({})
    assert path.read_bytes() == b"{broken"


def test_no_tool_comes_in_while_its_limits_can_not_be_written(closed):
    her_tool({})
    selftools._PENDING["new_tool"] = {"name": "new_tool", "need": "n", "description": "d", "manifest": {}, "source": "x = 1\n", "test": "", "at": 0}
    closed(selftools.registry_path())
    try:
        with pytest.raises(OSError, match="can't be opened"):
            selftools.install("new_tool")
        assert "new_tool" in selftools._PENDING and not (plugins.plugin_dir() / "new_tool.py").exists()
    finally:
        selftools._PENDING.clear()


# ------------------------------------------------------------------------------------------------ what goes to the cloud
HAVE = ["BANK_API_KEY", "MAPS_API_KEY", "NEWS_API_KEY"]


def choose():
    """The yes was to every key; the bank's was switched off after it, and one sign-in stays on devices."""
    lg.set_env(sync(), "BANK_API_KEY", False)
    lg.set_where(sync(), "claude-me.json", "devices")
    (sync() / "logins.json").write_text(json.dumps({"v": 1, "side": "pc", "scope": None, "env": {"MAPS_API_KEY": "sha"}}), encoding="utf-8")
    return sync() / lg.PREFS


@pytest.mark.parametrize("how", ["cut", "zeros", "empty", "version", "bare"])
def test_no_key_goes_to_the_cloud_that_was_not_chosen(how):
    path = choose()
    assert lg.marked(lg.read_prefs(sync()), HAVE, True) == ["MAPS_API_KEY", "NEWS_API_KEY"]
    good = path.read_bytes()
    path.write_bytes({"cut": good[:len(good) // 4], "zeros": b"\0" * 80, "empty": b"", "version": good.replace(b'"v": 1', b'"v": 7'),
                      "bare": b"{}"}[how])
    prefs = lg.read_prefs(sync())
    assert prefs["lost"] and "BANK_API_KEY" not in lg.marked(prefs, HAVE, True) and "NEWS_API_KEY" not in lg.marked(prefs, HAVE, True)
    assert prefs["held"] == ["MAPS_API_KEY"] == lg.marked(prefs, HAVE, True)  # it is there already: shown as such
    if how != "bare":
        (copy,) = sync().glob("logins-prefs.damaged-*")
        (said,) = state_file.untold(alice_home())
        assert copy.name in said and "until you choose again" in said
    lg.set_env(sync(), "NEWS_API_KEY", True)  # one at a time
    assert lg.marked(lg.read_prefs(sync()), HAVE, True) == ["MAPS_API_KEY", "NEWS_API_KEY"] and lg.read_prefs(sync())["lost"]
    lg.take_every_key(sync(), new_account=False)
    assert lg.marked(lg.read_prefs(sync()), HAVE, True) == HAVE and not lg.read_prefs(sync()).get("lost")


@pytest.mark.parametrize("field", ['"env": [["X"]]', '"env_off": [null]', '"moves": {"x": "devices"}'])
@pytest.mark.parametrize("v", ['"v": 1', '"w": 1'])
def test_a_choice_of_another_shape_is_a_lost_one(field, v):
    sync().mkdir(parents=True)
    (sync() / lg.PREFS).write_text(f"{{{field}, {v}}}", encoding="utf-8")
    prefs = lg.read_prefs(sync())
    assert prefs["lost"] and lg.marked(prefs, HAVE, True) == [] and list(sync().glob("logins-prefs.damaged-*"))


def test_what_the_user_gives_again_is_all_that_goes():
    """Damaged right when the page saves: each key that isn't ticked counts as off."""
    path = choose()
    path.write_bytes(path.read_bytes()[:12])
    lg.give(sync(), {"claude-me.json": "devices"}, {"NEWS_API_KEY"}, HAVE, True)
    prefs = lg.read_prefs(sync())
    assert not prefs.get("lost") and prefs["env_off"] == ["BANK_API_KEY", "MAPS_API_KEY"] and prefs["moves"]["claude-me.json"]["where"] == "devices"
    assert lg.marked(prefs, [*HAVE, "LATER_API_KEY"], True) == ["LATER_API_KEY", "NEWS_API_KEY"]
    for logins, keys in (({"../x": "cloud"}, set()), ({"claude-me.json": "moon"}, set()), ({}, {"PATH"})):
        with pytest.raises(ValueError):
            lg.give(sync(), logins, keys, HAVE, True)


@pytest.mark.parametrize("how", ["healthy", "damaged", "held"])
def test_stop_always_stops_and_no_guess_becomes_a_yes(monkeypatch, how):
    from alice.app.account_panel import AccountPanel
    from alice.sync import migration

    monkeypatch.setattr(state_file, "PATIENCE", 0.05)
    monkeypatch.setattr("alice.config.read_env", lambda *a: dict.fromkeys(HAVE, "x"))
    path = choose()
    migration.start(sync(), "acc", every_key=True)
    panel = AccountPanel.__new__(AccountPanel)
    monkeypatch.setattr(AccountPanel, "_need", lambda self: SimpleNamespace(state="approved", account="acc"))
    if how == "damaged":
        path.write_bytes(path.read_bytes()[:12])
    real = state_file.put_bytes
    if how == "held":  # it can be read and not replaced

        def put(p, raw, over=None):
            if p == path:
                raise PermissionError(5, "Access is denied")
            real(p, raw, over)

        monkeypatch.setattr(state_file, "put_bytes", put)
    assert panel._upload("upload_stop", {})["state"] != "on" and not migration.approved(sync(), "acc")
    assert lg.read_prefs(sync())["env"] == (["MAPS_API_KEY", "NEWS_API_KEY"] if how == "healthy" else [])


def test_a_sign_in_made_again_stays_on_devices_when_the_choices_are_lost(tmp_path):
    """Where the deleted one was says nothing of the new one."""
    from alice.sync import items
    from tests.test_sync_logins import auth

    auths, ios = tmp_path / "auths", {"cloud": items.MemoryIO("cloud"), "devices": items.MemoryIO("devices")}
    auths.mkdir()
    pc = lg.LoginSync(auths, sync(), "pc", new="cloud")
    file = auths / "claude-me.json"
    file.write_bytes(auth())
    pc.run(ios)
    file.unlink()
    pc.run(ios)
    file.write_bytes(auth("rt-2"))
    lg.set_where(sync(), file.name, "devices")
    (sync() / lg.PREFS).write_bytes(b"{broken")
    pc.run(ios)
    remote, _stale = lg.read_logins(ios)
    assert remote[file.name].where == "devices" and not remote[file.name].deleted
    assert b"rt-2" not in b"".join(str(v).encode() for v in items.read_json(ios["cloud"], list(ios["cloud"].list())).values())


def test_nothing_is_read_as_no_choice_while_the_file_is_closed(closed):
    path = choose()
    before = path.read_bytes()
    closed(path)
    for act in (lambda: lg.read_prefs(sync()), lambda: lg.set_env(sync(), "NEWS_API_KEY", True), lambda: lg.take_every_key(sync(), True)):
        with pytest.raises(state_file.Closed):
            act()
    closed(None)
    assert path.read_bytes() == before


def test_a_pass_sends_nothing_that_was_not_chosen(tmp_path, closed):
    """A whole pass of the sync with a damaged file: no new key, no change of one that is there, none taken out, and a new sign-in
    only to the user's own devices."""
    from alice.sync import items
    from tests.test_sync_logins import auth

    auths = tmp_path / "auths"
    auths.mkdir()
    ios = {"cloud": items.MemoryIO("cloud"), "devices": items.MemoryIO("devices")}
    env = {"BANK_API_KEY": "b1", "MAPS_API_KEY": "m1", "NEWS_API_KEY": "n1"}
    pc = lg.LoginSync(auths, sync(), "pc", env=lambda: env, every_key=True, new="cloud")
    lg.set_env(sync(), "BANK_API_KEY", False)
    lg.set_env(sync(), "NEWS_API_KEY", False)
    pc.run(ios)
    there = dict(ios["cloud"].list())
    assert set(there) == {"env.MAPS_API_KEY"}
    path = sync() / lg.PREFS
    path.write_bytes(path.read_bytes()[:20])
    env["MAPS_API_KEY"] = "m2"
    (auths / "claude-new.json").write_bytes(auth())
    report = pc.run(ios)
    assert report.env_sent == [] and dict(ios["cloud"].list()) == there  # not even a new revision
    assert [n for n in ios["devices"].list() if "claude-new" in n]
    closed(path)
    with pytest.raises(state_file.Closed):
        pc.run(ios)
    closed(None)
    assert dict(ios["cloud"].list()) == there
    lg.set_env(sync(), "MAPS_API_KEY", True)  # chosen again: now its new value goes
    assert pc.run(ios).env_sent == ["MAPS_API_KEY"]
    lg.set_env(sync(), "MAPS_API_KEY", False)
    assert pc.run(ios).env_sent == ["MAPS_API_KEY"] and not lg.read_prefs(sync())["held"]  # and now it is taken out


# ------------------------------------------------------------------------------------------------ feeds
def test_feeds_are_not_lost_while_the_file_is_closed(closed):
    for n in OLD:
        feedfile.add_feed(feed(n))
    path = feeds.feeds_path()
    before = path.read_bytes()
    closed(path)
    for act in (lambda: feedfile.add_feed(feed("New")), lambda: feedfile.remove_feed("Old 1"), lambda: feedfile.set_enabled("Old 1", False)):
        with pytest.raises(OSError, match="can't be opened"):
            act()
    found, errors = feeds.load_feeds()
    assert found == [] and "can't be opened" in errors[0]
    closed(None)
    assert path.read_bytes() == before and [f.name for f in feeds.load_feeds()[0]] == OLD


def test_feeds_that_toml_does_not_understand_stay_as_the_user_wrote_them():
    feedfile.add_feed(feed("Old 1"))
    path = feeds.feeds_path()
    path.write_text(path.read_text(encoding="utf-8") + '\n# mine\n[[feed]]\nname = "half', encoding="utf-8")
    before = path.read_bytes().strip()
    feedfile.add_feed(feed("New"))
    assert path.read_bytes().startswith(before) and not list(path.parent.glob("feeds.damaged-*"))


def test_feeds_with_zeros_in_them_go_on():
    for n in OLD:
        feedfile.add_feed(feed(n))
    path = feeds.feeds_path()
    raw = path.read_bytes() + b"\0" * 20
    path.write_bytes(raw)
    assert "feeds.toml is damaged" in doctor.check_state_files().detail and path.read_bytes() == raw
    found, errors = feeds.load_feeds()
    assert [f.name for f in found] == OLD and errors == [] and len(state_file.untold(alice_home())) == 1


def test_a_feed_that_is_added_meanwhile_stays(monkeypatch):
    import threading

    feedfile.add_feed(feed("Old 1"))
    real, other = feeds._set_enabled, threading.Thread(target=feedfile.add_feed, args=(feed("New"),))

    def slow(p, name, on):
        other.start()
        time.sleep(0.2)
        real(p, name, on)

    monkeypatch.setattr(feeds, "_set_enabled", slow)
    feeds.set_feed_enabled("Old 1", False)
    other.join(20)
    assert [(f.name, f.enabled) for f in feeds.load_feeds()[0]] == [("Old 1", False), ("New", True)]


def test_feeds_with_zeros_in_them_are_set_aside():
    feedfile.add_feed(feed("Old 1"))
    path = feeds.feeds_path()
    raw = path.read_bytes() + b"\0" * 64
    path.write_bytes(raw)
    feedfile.add_feed(feed("New"))
    assert [f.name for f in feeds.load_feeds()[0]] == ["Old 1", "New"]
    (copy,) = path.parent.glob("feeds.damaged-*")
    assert copy.read_bytes() == raw and "feeds (feeds.toml)" in state_file.untold(alice_home())[0]
    feedfile.set_enabled("Old 1", False)  # it doesn't stand there as it did
    assert feedfile.remove_feed("Old 1") and b"Old" not in copy.read_bytes() and copy.read_bytes().startswith(raw[:20])


# ------------------------------------------------------------------------------------------------ notes
def test_a_note_after_a_half_written_line_is_not_lost_with_it():
    for t in OLD:
        notes.add(t)
    path = notes.path()
    path.write_bytes(path.read_bytes()[:-5])
    notes.add("New")
    assert [n.text for n in notes.all_notes()] == [*OLD[:3], "New"]


def test_damage_in_the_middle_costs_one_note():
    for i, t in enumerate(OLD):
        notes.add(t, float(i))
    path = notes.path()
    path.write_bytes(path.read_bytes().replace(b'"Old 1"', b'"Old\0'))
    assert [n.text for n in notes.all_notes()] == ["Old 0", "Old 2", "Old 3"]


def test_a_note_with_a_line_separator_in_it_is_a_note():
    notes.add("one\u2028two\x85three", 1.0)
    assert [n.text for n in notes.all_notes()] == ["one\u2028two\x85three"] and not list(alice_home().glob("notes.damaged-*"))


# ------------------------------------------------------------------------------------------------ what the user deletes
def test_what_is_deleted_goes_from_the_copies_too_and_the_rest_stays():
    for i, t in enumerate(("my secret", "ğ secret", "keep this")):
        notes.add(t, float(i))
    path = notes.path()
    path.write_bytes(path.read_bytes() + b'{"ts": 9, "te')
    notes.all_notes()
    (copy,) = alice_home().glob("notes.damaged-*")
    notes.remove(0.0)
    notes.remove(1.0)
    raw = copy.read_bytes().decode()
    assert "secret" not in raw and "keep this" in raw and raw.endswith('"te')

    app_notes.add("Outlook", "sign as K")
    app_notes.add("Outlook", "never on Fridays")
    path = app_notes.path()
    path.write_bytes(path.read_bytes()[:-2])
    app_notes.load()
    path.write_bytes(path.read_bytes()[:-1])
    app_notes.load()
    app_notes.add("Outlook", "sign as K")
    app_notes.remove("Outlook", "sign as K")
    copies = [c.read_text(encoding="utf-8") for c in alice_home().glob("app-notes.damaged-*")]
    assert len(copies) == 2 and not any("sign as K" in c for c in copies) and any("never on Fridays" in c for c in copies)


def test_what_is_deleted_is_found_by_what_it_is_not_by_its_words():
    """Renamed since, written by hand, with a broken byte in it, cut; and nothing else of the same words goes."""
    path = alice_home() / "session_meta.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text('{\n "c1": {\n  "title": "title",\n  "pinned": true\n },\n "c2": {"title": "Twin"},\n "c3": {"title": "Twin", "auto_title": "my words"},'
                    '\n "c4": {"title": "Half a na', encoding="utf-8")
    sess.load_meta()
    (copy,) = alice_home().glob("session_meta.damaged-*")
    sess.set_meta("c1", title="Renamed")
    sess.forget_name("c2")
    sess.forget_name("c3", own=False)
    sess.forget_name("c4")
    text = copy.read_text(encoding="utf-8")
    assert text.count("Twin") == 1 and "my words" not in text and "Half" not in text and '"title": "title"' in text
    sess.forget_name("c1")
    assert '"title": "title"' not in copy.read_text(encoding="utf-8")

    notes.path().write_bytes(b'{"ts": 1.0, "text": "one \xff secret"}\n{"ts": 2.0, "text": "text"}\n{"ts": 3.0, "text": "sec')
    assert len(notes.all_notes()) == 2
    (copy,) = alice_home().glob("notes.damaged-*")
    notes.remove(1.0)
    assert copy.read_bytes() == b'{"ts": 2.0, "text": "text"}\n{"ts": 3.0, "text": "sec'

    app_notes.path().write_text('{"Outlook": ["sign  as \\u011E", "stay"], "Word": ["sign as \u011e"], "X": [', encoding="utf-8")
    assert app_notes.load()["Outlook"] == ["sign as \u011e", "stay"]
    (copy,) = alice_home().glob("app-notes.damaged-*")
    app_notes.remove("Outlook", "sign as \u011e")
    text = copy.read_text(encoding="utf-8")
    assert text.count("sign") == 1 and "stay" in text and '"Word": ["sign as' in text


@pytest.mark.parametrize("indent", [1, None])
def test_a_removed_app_note_takes_no_other_from_the_copy(indent):
    """What stood around the cut is nowhere else any more."""
    path = app_notes.path()
    path.parent.mkdir(parents=True, exist_ok=True)
    text = json.dumps({"Word": ["zz"], "Outlook": ["one", "two", "three"], "Excel": ["one"], "Paint": ["c1"]}, indent=indent)
    path.write_text(text.replace('"three"', '"thr'), encoding="utf-8")
    assert app_notes.load() == {"Word": ["zz"]}
    (copy,) = alice_home().glob("app-notes.damaged-*")
    app_notes.add("Outlook", "one")
    app_notes.remove("Outlook", "one")
    left = copy.read_text(encoding="utf-8")
    assert left.count('"one"') == 1 and all(w in left for w in ('"zz"', '"two"', '"thr', '"Excel"', '"c1"'))


def test_a_large_piece_of_odd_text_is_looked_through_at_once():
    piece = "\"" + "\\\"" * 40_000 + "\\"
    began = time.monotonic()
    assert state_file.blank(piece, lambda _w: True) == piece and time.monotonic() - began < 5  # it took 19 s


def test_half_an_emoji_does_not_stop_a_delete():
    path = app_notes.path()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text('{"App": ["half \\ud83d", "secret"], "X": [', encoding="utf-8")
    app_notes.load()
    gone = app_notes.remove("App", "secret")
    assert gone == 1 and len(app_notes.load()["App"]) == 1
    (copy,) = alice_home().glob("app-notes.damaged-*")
    assert "secret" not in copy.read_text(encoding="utf-8") and "ud83d" in copy.read_text(encoding="utf-8")


def test_a_disk_that_knows_no_rights(monkeypatch):
    def no(*_a, **_k):
        raise PermissionError(1, "not permitted")

    monkeypatch.setattr(state_file, "sys", SimpleNamespace(platform="linux"))
    monkeypatch.setattr(state_file.shutil, "copymode", no)
    monkeypatch.setattr(Path, "chmod", no)
    app_notes.add("App", "Old")
    app_notes.path().write_bytes(b"{broken")
    app_notes.add("App", "New")
    assert app_notes.load() == {"App": ["New"]} and len(list(alice_home().glob("app-notes.damaged-*"))) == 1


@pytest.mark.parametrize("gone", ["a", "b", "c"])
@pytest.mark.parametrize("before", ["a", "b", "c"])
def test_zeros_before_a_feed_do_not_hide_it(gone, before):
    for n in "abc":
        feedfile.add_feed(feed(n))
    path = feeds.feeds_path()
    blocks = path.read_bytes().split(b"[[feed]]")
    i = "abc".index(before)
    path.write_bytes(b"[[feed]]".join([*blocks[:i], blocks[i] + b"\0" * 9, *blocks[i + 1:]]))
    feeds.load_feeds()
    (copy,) = path.parent.glob("feeds.damaged-*")
    feedfile.remove_feed(gone)
    assert [n for n in "abc" if f"x.test/{n}".encode() in copy.read_bytes()] == [n for n in "abc" if n != gone]


def test_feeds_in_utf_16_are_not_called_damaged():
    path = feeds.feeds_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("# mine\n", encoding="utf-16")
    assert doctor.check_state_files().status == "ok" and feeds.load_feeds()[1]


def test_feeds_that_can_not_be_replaced(monkeypatch):
    feedfile.add_feed(feed("Old 1"))

    def no(*_a, **_k):
        raise PermissionError(5, "Access is denied", "feeds.toml.1.2.tmp")

    monkeypatch.setattr(state_file, "put_bytes", no)
    for act in (lambda: feedfile.add_feed(feed("New")), lambda: feeds.set_feed_enabled("Old 1", False)):
        with pytest.raises(state_file.Closed, match=r"feeds\.toml can't be opened"):
            act()


def test_a_copy_that_can_not_be_changed_does_not_stop_the_delete(monkeypatch):
    """"Undo the last note" failed after it had deleted, and the second try deleted another one."""
    for i, t in enumerate(OLD):
        notes.add(t, float(i))
    path = notes.path()
    path.write_bytes(path.read_bytes() + b'{"ts": 9')
    notes.all_notes()
    real = state_file.put_bytes

    def put(p, raw, over=None):
        if "damaged-2" in p.name:
            raise PermissionError(5, "Access is denied")
        real(p, raw, over)

    monkeypatch.setattr(state_file, "put_bytes", put)
    assert notes.remove_last().text == "Old 3" and [n.text for n in notes.all_notes()] == OLD[:3]


def test_a_deleted_chat_takes_its_name_and_its_undo_records(tmp_path):
    from alice.app.server import AppState
    from tests.conftest import FakeProvider, make_config

    sess.save(SID, [{}, {"role": "user", "content": "x"}], tmp_path)
    sess.set_meta(SID, title="About the divorce")
    sess.set_meta("other", title="Garden")
    meta = alice_home() / "session_meta.json"
    meta.write_bytes(meta.read_bytes()[:-1])
    sess.load_meta()
    sess.save_checkpoints(SID, {1: {"a": b"private"}})
    points = sess.checkpoints_path(SID)
    points.write_bytes(points.read_bytes()[:-1])
    sess.load_checkpoints(SID)
    (names,), (undo,) = alice_home().glob("session_meta.damaged-*"), points.parent.glob("*.checkpoints.damaged-*")
    state = AppState(make_config({"brain": ["a:m"]}), tmp_path, "auto", provider_factory=lambda pc: FakeProvider("a", ["ok"]))
    try:
        state.delete_session(SID)
    finally:
        state.shutdown()
    assert not undo.exists() and "divorce" not in names.read_text(encoding="utf-8") and "Garden" in names.read_text(encoding="utf-8")


# ------------------------------------------------------------------------------------------------ undo records
def test_a_chat_does_not_open_without_undo_records_that_are_there(closed, tmp_path):
    sess.save(SID, [{}, {"role": "user", "content": "x"}], tmp_path)
    sess.save_checkpoints(SID, {1: {"a": b"1"}})
    path = sess.checkpoints_path(SID)
    before = path.read_bytes()
    closed(path)
    with pytest.raises(sess.ChatClosed):
        sess.load(SID)
    assert sess.load_checkpoints(SID) == {}  # closed a moment after the chat was opened
    closed(None)
    with pytest.raises(state_file.Closed):
        sess.save_checkpoints(SID, {2: {"b": b"2"}})
    assert path.read_bytes() == before
    assert sess.load(SID) and sess.load_checkpoints(SID) == {1: {"a": b"1"}}
    sess.save_checkpoints(SID, {2: {"b": b"2"}})
    assert sess.load_checkpoints(SID) == {2: {"b": b"2"}}


def test_the_doctor_sees_cut_undo_records():
    sess.save_checkpoints(SID, {1: {"a": b"1"}})
    path = sess.checkpoints_path(SID)
    path.write_bytes(path.read_bytes()[:-3])
    before = path.read_bytes()
    assert path.name in doctor.check_state_files().detail and path.read_bytes() == before


def test_the_doctor_sees_each_damaged_file():
    alice_home().mkdir(parents=True, exist_ok=True)
    assert doctor.check_state_files().status == "ok"
    for file in ("session_meta.json", "app-notes.json", "selftools.json", "notes.jsonl", "sync/logins-prefs.json"):
        path = alice_home() / file
        path.parent.mkdir(exist_ok=True)
        path.write_bytes(b"{broken")
        assert path.name in doctor.check_state_files().detail, file
        os.unlink(path)
