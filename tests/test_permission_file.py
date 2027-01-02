"""A mistake in a file of permission rules never loosens a limit: what can be read counts, what was read before stays, and
where nothing is known ALICE asks. The user hears what is wrong, and nothing is written over the file."""

from __future__ import annotations

import os
from types import SimpleNamespace

import pytest

from alice import permission_file as pf
from alice import permissions as perm
from alice import toml_file
from alice.i18n import english
from alice.permissions import Permissions
from alice.tools.base import EXEC, NETWORK, READ, WRITE, Tool, ToolContext, ToolError, obj
from tests.conftest import make_config

GOOD = '[permissions]\nallow = []\nask = ["write_file"]\ndeny = ["run_command(git push*)"]\n'
BROKEN = '[permissions]\nallow = []\nask = ["write_file"\ndeny = ["run_command(git push*)"]\n'
HIDDEN = '[permissions]\ndeny = [[["""\n'  # nothing can be made out in it


class Fake(Tool):
    parameters = obj({}, [])
    description = ""

    def __init__(self, name, risk):
        self.name, self.risk = name, risk


RUN, READ_FILE, WRITE_FILE, EDIT, SEARCH = (Fake("run_command", EXEC), Fake("read_file", READ), Fake("write_file", WRITE),
                                            Fake("edit_file", WRITE), Fake("web_search", NETWORK))


@pytest.fixture(autouse=True)
def fresh(monkeypatch):
    for reader in (pf.projects, pf.configs):
        reader.clear()
    monkeypatch.setattr(toml_file, "sleep", lambda s: None)
    yield
    for reader in (pf.projects, pf.configs):
        reader.clear()


@pytest.fixture
def write(workdir):
    at = iter(range(1_700_000_000, 1_800_000_000, 10))

    def put(text: str | bytes, path=workdir / ".alice" / "permissions.toml"):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(text if isinstance(text, bytes) else text.encode())
        os.utime(path, (now := next(at), now))
        return path

    return put


@pytest.fixture
def ctx(workdir):
    return ToolContext(cwd=workdir, config=make_config({"brain": ["a:m"]}))


def decide(ctx, tool, mode="auto", **args):
    return Permissions(mode).decide(tool, args, ctx)


def problems(ctx) -> list[str]:
    return [english(p.text) for f in Permissions().files(ctx) for p in f.problems]


# ------------------------------------------------------------------------------------------------ one bad rule
@pytest.mark.parametrize("line, what, holds", [
    ("deny = [5]", "a rule in deny is not text in quotes", None), ('deny = [""]', "a rule in deny is not text in quotes", None),
    ("deny = 5", "deny must be a list of rules in quotes", None), ('dney = ["edit_file"]', "dney is taken as deny", "deny"),
    ('Deny = ["edit_file"]', "Deny is taken as deny", "deny"), ('asks = ["edit_file"]', "asks is taken as ask", "ask"),
    ('deny = ["edit_file(*.py"]', "a rule in deny doesn't end with a bracket; it is read as if it did", "deny"),
    ('deny = ["edit_file(*.py)x"]', "a rule in deny doesn't end with a bracket; it is read as if it did", "deny"),
    ('deny = ["edit_file: *.py"]', "a rule in deny is not written as tool or tool(pattern)", "ask"),
])
def test_one_bad_rule_is_named_and_the_others_count(write, ctx, line, what, holds):
    write(f'[permissions]\nask = ["write_file"]\n{line}\n')
    assert problems(ctx) == [f".alice/permissions.toml, line 3: {what}"]
    assert decide(ctx, WRITE_FILE, path="a.py") == "ask"
    assert decide(ctx, EDIT, path="a.py") == (holds or "allow")
    assert decide(ctx, RUN, command="ls") == "allow"  # the file could be read: the rest is as always


def test_a_list_goes_on_after_its_bad_rule(write, ctx):
    write('deny = [\n  "run_command(rm*)",\n  5,\n  "edit_file(*.env",\n  "read_file(*.key)",\n]\n')
    assert perm.project_rules(ctx.cwd)["deny"] == ["run_command(rm*)", "edit_file(*.env)", "read_file(*.key)"]
    assert problems(ctx) == [".alice/permissions.toml, line 1: a rule in deny is not text in quotes",
                             ".alice/permissions.toml, line 4: a rule in deny doesn't end with a bracket; it is read as if it did"]


@pytest.mark.parametrize("text, what", [
    ('[permission]\nallow = ["run_command"]\ndeny = ["edit_file"]\n', "line 1: [permission] must be [permissions]; only its deny and ask rules count"),
    ('permissions = 5\ndeny = ["edit_file"]\n', "line 1: the rules are written under [permissions]"),
    ('alow = ["run_command(*)"]\ndeny = ["edit_file"]\n', "line 1: alow is not known, did you mean allow?"),
    ('allow = ["run_command(x"]\ndeny = ["edit_file"]\n', "line 1: a rule in allow doesn't end with a bracket, so it doesn't count"),
])
def test_what_is_unclear_never_allows(write, ctx, monkeypatch, text, what):
    monkeypatch.setattr(perm, "_trusted", lambda path, text: True)
    write(text)
    assert problems(ctx) == [f".alice/permissions.toml, {what}"]
    assert perm.project_rules(ctx.cwd) == {"allow": [], "ask": [], "deny": ["edit_file"]}


@pytest.mark.parametrize("text", [GOOD, GOOD.replace("[permissions]\n", ""), 'deny = "run_command(git push*)"\n', "# nothing\n", "",
                                  '# é\r\ndeny = ["run_command(git push*)"]\r\n', 'name = "mine"\n[other]\nx = 1\n'])
def test_a_right_file_says_nothing(write, ctx, text):
    write("\ufeff" + text)
    assert problems(ctx) == [] and decide(ctx, RUN, command="git push") == ("deny" if "push" in text else "allow")
    assert decide(ctx, RUN, command="ls") == "allow"


# ------------------------------------------------------------------------------------------------ the whole file
def test_a_file_that_breaks_keeps_its_rules_and_takes_new_limits(write, ctx):
    write(GOOD)
    assert decide(ctx, RUN, command="git push") == "deny"
    write('[permissions]\ndeny = ["edit_file(*.env)"\nx\n')
    assert decide(ctx, RUN, command="git push") == "deny" and decide(ctx, WRITE_FILE, path="a") == "ask"
    assert decide(ctx, EDIT, path="a.env") == "deny"  # new, and it can be made out
    assert decide(ctx, RUN, command="ls") == decide(ctx, EDIT, path="a.py") == "allow"  # the rules are known: no need to ask
    assert "The ones from before stay on" in english(Permissions().files(ctx)[1].text)
    write(GOOD.replace("push", "pull"))
    assert decide(ctx, RUN, command="git push") == "allow" and decide(ctx, RUN, command="git pull") == "deny"


@pytest.mark.parametrize("mode", ["auto", "ask", "yolo"])
@pytest.mark.parametrize("text", [BROKEN, HIDDEN, b'# \xfe\ndeny = ["run_command(git push*)"]\n'])
def test_broken_from_the_start_asks_before_everything_except_reading(write, ctx, mode, text):
    write(text)
    for tool, args in ((RUN, {"command": "ls"}), (EDIT, {"path": "a.py"}), (SEARCH, {"query": "x"})):
        assert decide(ctx, tool, mode, **args) == "ask"
    assert decide(ctx, READ_FILE, mode, path="a.py") == "allow"
    if text != HIDDEN:
        assert decide(ctx, RUN, mode, command="git push origin") == "deny"  # it can be made out
    assert "asks before everything except reading" in english(Permissions().files(ctx)[1].text)


def test_plan_mode_stays_what_it_is(write, ctx):
    write(HIDDEN)
    assert decide(ctx, EDIT, "plan", path="a") == "deny" and decide(ctx, SEARCH, "plan", query="x") == "ask"
    assert decide(ctx, READ_FILE, "plan", path="a") == "allow"


def test_an_allow_rule_or_yes_of_before_does_not_open_it_but_an_answer_does(write, ctx):
    ctx.config.data["permissions"] = {"allow": ["run_command(ls*)"]}
    write(HIDDEN)
    rules = Permissions("auto")
    assert rules.decide(RUN, {"command": "ls"}, ctx) == "ask"
    rules.always_allow.add("run_command")  # "always in this chat", on the card that the strict side showed
    assert rules.decide(RUN, {"command": "ls"}, ctx) == "allow"


def test_a_rule_of_which_only_the_tool_can_be_read_asks_for_that_tool(write, ctx):
    write(GOOD)
    decide(ctx, RUN, command="ls")
    write('deny = ["read_file(secrets/*]\n')
    assert decide(ctx, READ_FILE, path="a") == "ask" and decide(ctx, EDIT, path="a") == "allow"


def test_a_file_that_can_not_be_opened_asks_before_reading_too(write, ctx, monkeypatch):
    path = write(GOOD)
    real = type(path).read_bytes
    monkeypatch.setattr(type(path), "read_bytes", lambda self: (_ for _ in ()).throw(PermissionError(13, "Permission denied")))
    assert decide(ctx, READ_FILE, path="a") == "ask" and "can't be opened" in problems(ctx)[0]
    monkeypatch.setattr(type(path), "read_bytes", real)
    pf.projects._closed.clear()
    assert decide(ctx, READ_FILE, path="a") == "allow"


@pytest.mark.parametrize("text, ask, deny, tools", [
    ('deny = ["a(b)", "c"]\nx =', (), ("a(b)", "c"), ()), ('deny = [\n  "a(b)",\n  c(d),\n', (), ("a(b)", "c(d)"), ()),
    ('allow = ["a(b)"\nask = ["c(d)"]', ("c(d)",), (), ()), ('allow = ["a(b)"], deny = ["c(d)"]', ("a(b)", "c(d)"), (), ()),
    ('dney : ["a(b)"]', (), ("a(b)",), ()), ('[permissions\n["a(b)"]', ("a(b)",), (), ()),
    ('# deny = ["a(b)"]\nallow = [] # e.g. ["c(d)"]\n=', ("=",)[:0], (), ()), ('deny = ["a(b"', (), (), ("a",)),
    ("deny = [\"run_command(python -c 'x')\"", (), ("x",), ("run_command",)), ('deny = ["edit(C:\\\\x\\\\*)"', (), ("edit(C:\\x\\*)",), ()),
])
def test_limits_in_a_broken_text(text, ask, deny, tools):
    got = pf.written_limits(text)
    assert (got.ask, got.deny, got.tools) == (ask, deny, tools)


# ------------------------------------------------------------------------------------------------ nothing is written over it
@pytest.mark.parametrize("text", [BROKEN, 'deny = ["a(b"]\n', 'dney = ["a"]\nallow = ["run_command(x)"]\n'])
@pytest.mark.parametrize("known", [True, False])
def test_nothing_is_saved_over_it(write, ctx, text, known):
    from alice.tools.permshare import PermissionsTool

    if known:
        write(GOOD)
        perm.project_rules(ctx.cwd)
    path = write(text)
    for change in (lambda: perm.persist_allow(ctx.cwd, "run_command(ls*)"), lambda: perm.trust_project_rules(ctx.cwd),
                   lambda: perm.remove_project_rule(ctx.cwd, "deny", perm.project_rules(ctx.cwd)["deny"][0])):
        try:
            change()
        except perm.NotSaved as e:
            assert str(e).startswith("Nothing was changed.")
        except IndexError:
            pass
        assert path.read_bytes() == text.encode()
    with pytest.raises(ToolError, match="Nothing was changed"):
        PermissionsTool().run(ctx, "apply", rules=["run_command(ls*)"])
    assert path.read_bytes() == text.encode()


def test_a_rule_that_was_deleted_does_not_come_back(write, ctx):
    write(GOOD)
    assert perm.remove_project_rule(ctx.cwd, "deny", "run_command(git push*)")
    write('ask = ["write_file"\n')
    assert perm.project_rules(ctx.cwd)["deny"] == []


def test_always_in_this_project_says_why_it_is_only_this_once(write, ctx, monkeypatch):
    from alice.agent import Agent, NullUI

    path = write(HIDDEN)
    ui = NullUI(approve="p")
    agent = Agent(ctx.config, None, [EDIT], ctx, Permissions("auto"), ui=ui)
    for _n in range(2):
        tool, _args, _summary = agent._prepare({"id": "1", "function": {"name": "edit_file", "arguments": '{"path": "a.py"}'}})
        assert tool is EDIT
    assert [k for k, _v in ui.events].count("ask") == 2 and path.read_text() == HIDDEN
    assert all("Allowed just this once." in text for kind, text in ui.events if kind == "info")
    assert "edit_file" not in agent.permissions.always_allow


# ------------------------------------------------------------------------------------------------ config.toml
def load(write, home, text):
    from alice import config

    write(text, home / "config.toml")
    return config.load_config()


@pytest.fixture
def home(tmp_path, monkeypatch):
    (folder := tmp_path / "home").mkdir()
    monkeypatch.setattr("alice.config.alice_home", lambda: folder)
    yield folder
    from alice import config

    config.load_problem = ""


def test_the_rules_in_config_toml_are_as_strict(write, ctx, home):
    ctx.config = load(write, home, "[agent]\nx = 1\n\n[permissions]\ndeny = [\"run_command(git push*)\", 5]\n")
    assert problems(ctx) == ["config.toml, line 5: a rule in deny is not text in quotes"] and decide(ctx, RUN, command="git push") == "deny"
    ctx.config = load(write, home, '[permissions]\ndeny = ["run_command(git push*)"\n\n[voice]\nx = "y"\n')
    assert decide(ctx, RUN, command="git push") == "deny" and decide(ctx, RUN, command="ls") == "ask"
    write('[permissions]\ndeny = ["run_command(git pull*)"]\n', home / "config.toml")  # corrected while ALICE runs
    assert decide(ctx, RUN, command="git pull") == "deny" and decide(ctx, RUN, command="ls") == "allow" and problems(ctx) == []


def test_a_broken_config_without_limits_asks_nothing_more(write, ctx, home):
    from alice.config import DEFAULT_CONFIG_TOML

    for text in (DEFAULT_CONFIG_TOML + "\nx = \n", "[agent\n", '[permissions]\nallow = ["run_command(ls*)"]\n[agent]\nx =\n'):
        ctx.config = load(write, home, text)
        assert ctx.config.problem and decide(ctx, RUN, command="ls") == "allow" and problems(ctx) == []


# ------------------------------------------------------------------------------------------------ where it is said
def test_the_chat_says_it_once(write, ctx):
    from alice.agent import Agent, NullUI

    class Screen(NullUI):
        pass

    write(BROKEN)
    agent = Agent(ctx.config, None, [READ_FILE], ctx, Permissions("auto"), ui=(ui := Screen()))
    for _n in range(3):
        agent._prepare({"id": "1", "function": {"name": "read_file", "arguments": '{"path": "a.py"}'}})
    (said,) = [text for kind, text in ui.events if kind == "info"]
    assert ".alice/permissions.toml, line 4: " in said


def test_settings_doctor_core_and_the_tool_show_it(write, ctx, home, monkeypatch):
    from alice import doctor
    from alice.core.cli import tell_hooks
    from alice.tools.permshare import PermissionsTool

    write(BROKEN)
    row = doctor.check_rules(ctx.config, ctx.cwd)
    assert row.status == "warn" and "line 4" in row.detail and row.fix.endswith("permissions.toml")
    assert "line 4" in PermissionsTool().run(ctx, "list").text
    sent = []
    tell_hooks(SimpleNamespace(notifier=SimpleNamespace(send=sent.append)), load(write, home, BROKEN))
    assert [n.title for n in sent] == ["Permission rules"] and "config.toml, line 4" in sent[0].body


def test_what_starts_by_itself_does_not_start(write, ctx):
    """A wake's command and a watch that goes on after a restart: nobody is there to be asked."""
    from alice.app.wake_host import WakeHost
    from alice.tools.monitor import _refused, _rights

    had = _rights(ctx)
    assert not WakeHost._denied("ls", ctx) and not _refused(ctx, "ls", had)
    write(HIDDEN)
    assert WakeHost._denied("ls", ctx) and "can't be read" in _refused(ctx, "ls", had)
