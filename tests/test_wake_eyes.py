"""What a wake looks for itself (#1970): programs, measurements, pull requests and what a feed brings. The programs, the
measurements and GitHub are made up; no model is called."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from alice import happened
from alice.core import feeds as fd
from alice.core import wake_eyes as eyes
from alice.core.store import Store
from alice.core.wakes import Wake
from alice.happened import Happening
from alice.tools.base import ToolError
from alice.tools.wake import WakeTool, built
from tests.test_wakes import World, ctx  # noqa: F401 - the ctx fixture


@pytest.fixture
def world(tmp_path):
    w = World(tmp_path / "wakes.json")
    w.wakes.programs = lambda: w.programs
    w.wakes.pull = lambda target: w.pull
    w.programs, w.pull = {"explorer"}, {}
    yield w
    w.wakes.measured.close()


def test_mail_from_school_during_a_game_is_summed_up_afterwards(world, tmp_path, monkeypatch):
    """The fourth example of the issue, through a feed."""
    (tmp_path / "feeds.toml").write_text('[[feed]]\nname = "post"\nconnector = "x"\naction = "list"\ntitle = "{from}"\nbody = "{text}"\n'
                                         'quiet = "00:00-23:59"\n', encoding="utf-8")
    monkeypatch.setattr(fd, "feeds_path", lambda: tmp_path / "feeds.toml")
    monkeypatch.setattr(fd, "state_path", lambda: tmp_path / "feeds.json")
    items = [{"id": "1", "from": "school", "text": "old"}]
    feed = fd.FeedMonitor(fetch=lambda f: list(items), clock=lambda: world.now)
    w = world.add(on="message", target="post", match="school", modes=["!flight"], every=True, task="Sum it up")
    other = world.add(on="message", target="another")
    off = happened.listen(world.wakes.offer)
    try:
        feed.collect()
        world.in_mode = "flight"
        items += [{"id": "2", "from": "school", "text": "No lessons tomorrow"}, {"id": "3", "from": "shop", "text": "Sale"}]
        world.later(3600)
        feed.collect()
        world.later(600)
        assert world.done == []
        world.in_mode = "normal"
        world.later(10)
    finally:
        off()
    (wid, names, text), = world.done
    assert wid == w.id and names == ["school"] and "No lessons tomorrow" in text and "Sale" not in text and not other.state


def test_a_program_starts_and_ends(world):
    start = world.add(on="program_starts", target="Blender.exe", every=True, pause=1)
    end = world.add(on="program_ends", target="blender", task="Save a copy")
    world.later(20)
    assert world.done == []
    world.programs = {"explorer", "blender"}
    world.later(20)
    assert [d[0] for d in world.done] == [start.id]
    world.programs = {"explorer"}
    world.later(5)
    world.programs = {"blender"}  # it restarted itself
    world.later(20)
    assert len(world.done) == 1
    world.programs = set()
    world.again()  # what it saw outlives a restart
    world.wakes.programs = lambda: set()
    world.later(20)
    assert [d[0] for d in world.done] == [start.id, end.id]


def test_programs_are_read_once_a_round_and_known_by_their_plain_name(world):
    reads = []
    world.wakes.programs = lambda: reads.append(1) or set()
    for _i in range(3):
        world.add(on="program_starts", target="x")
    world.wakes.look()
    assert len(reads) == 1
    assert {eyes.plain(n) for n in ("Blender.exe", "C:\\x\\blender.EXE", "blender", "Blender.app")} == {"blender"}
    assert any(n.startswith("python") or n.startswith("pytest") for n in eyes.running_programs())


def test_a_measurement_past_its_limit_is_told_once_until_it_was_back(world, tmp_path):
    store = world.wakes.measured._store = Store(tmp_path / "core.db")

    def run(value, minutes):
        for _i in range(int(minutes * 2)):
            store.add("pc.gpu.temp", value, ts=world.now)
            store.add("pc.cpu.temp", 20, ts=world.now)
            world.later(30)

    world.add(on="measure", target="pc.*.temp", number={"above": 80}, minutes=3, every=True, pause=1, task="Pause the training")
    run(70, 5)
    run(90, 2)
    assert world.done == []
    run(90, 8)
    assert len(world.done) == 1 and "pc.gpu.temp = 90 for 3 minutes" in world.done[0][2]
    run(60, 2)
    run(95, 6)
    assert len(world.done) == 2
    world.later(600)  # nothing was measured: the computer slept
    run(95, 6)
    assert len(world.done) == 2
    now = world.add(on="measure", target="pc.cpu.temp", number={"below": 30, "above": 10})
    run(60, 1)
    assert world.done[-1][0] == now.id  # so already when it was set up


def test_the_checks_of_a_pull_request(world):
    def row(checks, sha="a" * 40, state="open", failed=""):
        world.pull = {"title": "Fix it", "sha": sha, "state": state, "checks": checks, "failed": failed}

    look = world.add(on="pr", target="o/r#12", result="fail", every=True, pause=1, task="Look at why")
    tell = world.add(on="pr", target="o/r#12", result="ok", then="notify", every=True, pause=1, task="They pass")
    row("pending")
    world.later(300)
    row("failure", failed="lint, test")
    world.later(600)
    assert [d[0] for d in world.done] == [look.id] and "the checks failed: lint, test" in world.done[0][2]
    row("success", sha="b" * 40)
    world.later(130)
    row("pending", sha="b" * 40)  # more checks came
    world.later(200)
    assert len(world.done) == 1
    row("success", sha="b" * 40)
    world.later(400)
    assert [d[0] for d in world.done] == [look.id, tell.id]
    row("none", sha="b" * 40, state="merged")
    world.later(300)
    assert len(world.done) == 3 and "was merged" in world.done[2][2]


def test_github_is_asked_through_the_connection_there_is():
    asked = []
    api = SimpleNamespace(get=lambda p: asked.append(p) or {"title": "T", "head": {"sha": "abc"}, "state": "open", "merged": False},
                          checks=lambda repo, sha: {"state": "failure", "failed": ["lint"]})
    assert eyes.pull("o/r#12", api) == {"title": "T", "sha": "abc", "state": "open", "checks": "failure", "failed": "lint"}
    assert asked == ["/repos/o/r/pulls/12"]
    with pytest.raises(ValueError):
        eyes.pull("12", api)


def test_a_look_that_fails_or_hangs_holds_up_nobody(world):
    def broken(target):
        raise OSError("no network")

    world.add(on="pr", target="o/r#1")
    world.add()
    world.wakes.pull = broken
    world.command("x")
    world.later(300)
    assert world.done[0][1] == ["x"] and world.wakes._busy == set()


def test_a_pull_request_that_cannot_be_read_any_more_is_told_once(world):
    world.add(on="pr", target="o/r#1")
    world.wakes.pull = lambda target: 1 / 0
    world.later(3000)
    assert world.told == []
    world.later(9000)
    assert len(world.told) == 1 and "o/r#1 can't be read" in world.told[0][0]


def test_only_shortly_after_something_else(world):
    w = world.add(after={"on": "command", "match": "backup", "result": "ok", "hours": 2}, match="upload", every=True, pause=1)
    world.command("upload")
    world.command("backup", code=1)
    world.command("upload")
    world.later(70)
    assert world.done == [] and "not within 2 h" in w.state["last_event"]["why"]
    world.command("backup")
    world.later(3600)
    world.again()
    world.command("upload")
    world.later(3700)
    world.command("upload")
    world.later(70)
    assert len(world.done) == 1
    p = world.add(on="command", after={"on": "program_ends", "target": "blender", "hours": 1})
    world.wakes.programs = lambda: world.programs
    world.programs = {"blender"}
    world.later(20)
    world.programs = set()
    world.later(20)
    world.command("render")
    world.later(10)
    assert world.done[-1][0] == p.id
    assert p.only_if() == ["at most 1 h after this: blender ends"]


@pytest.mark.parametrize("args, why", [
    ({"on": "program_starts"}, "which program"), ({"on": "pr", "target": "12"}, "owner/repo#12"), ({"on": "measure", "target": "pc.cpu.temp"}, "below or above"),
    ({"on": "command", "after": {"hours": 2}}, "unknown event"), ({"on": "command", "after": {"on": "file"}}, "needs a path")])
def test_one_that_cannot_work_is_refused(args, why):
    with pytest.raises(ValueError, match=why):
        built({"task": "x", **args})


def test_the_tool_says_at_once_that_there_is_nothing_to_look_at(ctx, world, tmp_path, monkeypatch):  # noqa: F811
    t = WakeTool()
    ctx.state["wakes"] = world.wakes
    store = world.wakes.measured._store = Store(tmp_path / "core.db")
    store.add("pc.gpu.temp", 50)
    monkeypatch.setattr(fd, "feeds_path", lambda: tmp_path / "none.toml")
    limit = {"on": "measure", "number": {"above": 80}, "task": "x"}
    with pytest.raises(ToolError, match=r"nothing named pc.gpu.heat was measured.*pc.gpu.temp"):
        t.run(ctx, "add", target="pc.gpu.heat", **limit)
    assert "pc.gpu.temp is above 80" in t.run(ctx, "add", target="pc.gpu.temp", **limit).text
    monkeypatch.setattr("alice.core.notify.ACTIVE", None)  # an earlier test may have started a core
    with pytest.raises(ToolError, match="runs without it"):
        t.run(ctx, "add", on="message", target="post", task="x")
    monkeypatch.setattr("alice.core.notify.ACTIVE", SimpleNamespace())
    for target in ("post", ""):
        with pytest.raises(ToolError, match="is on; there are: none"):
            t.run(ctx, "add", on="message", target=target, task="x")
    monkeypatch.setattr("alice.tools.github.origin_repo", lambda cwd: "o/r")
    assert "the checks of o/r#12" in t.run(ctx, "add", on="pr", target="#12", task="x").text
    world.wakes.pull = lambda target: 1 / 0
    with pytest.raises(ToolError, match="can't be read"):
        t.run(ctx, "add", on="pr", target="o/r#13", task="x")
    assert t.run(ctx, "test", on="pr", target="o/r#12", result="fail", task="x", sample="lint", sample_code=1).text.startswith("Yes.")
    assert t.run(ctx, "test", on="measure", target="pc.gpu.temp", number={"above": 80}, task="x").text.startswith("Yes.")


def test_every_kind_is_said_in_words():
    for w in (Wake("program_ends", "x", target="blender"), Wake("message", "x"), Wake("message", "x", target="post"),
              Wake("measure", "x", target="pc.cpu.temp", number={"above": 80}, minutes=5), Wake("pr", "x", target="o/r#1")):
        assert w.describe().startswith("When ") and "{" not in w.describe()
    assert Wake("measure", "x", target="pc.cpu.temp", number={"above": 80}, minutes=5).when() == "pc.cpu.temp is above 80 for 5 min"
    assert Happening("message", "a", key="post").sid == ""
