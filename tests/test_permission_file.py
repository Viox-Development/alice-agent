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
    ('deny = [["edit_file"]]', "a rule in deny is not text in quotes", "deny"), ('deny = {"edit_file" = true}', "deny must be a list of rules in quotes", "deny"),
    ('block = ["edit_file"]', "block is not known here, only allow, ask and deny are", "ask"),
    ('[permissions.deny]\n"edit_file" = true', "deny must be a list of rules in quotes", "deny"),
    ('[permissions.deny]\nrules = ["edit_file"]', "deny must be a list of rules in quotes", "deny"),
])
def test_one_bad_rule_is_named_and_the_others_count(write, ctx, line, what, holds):
    write(f'[permissions]\nask = ["write_file"]\n{line}\n')
    assert problems(ctx) == [f".alice/permissions.toml, line 3: {what}"]
    assert decide(ctx, WRITE_FILE, path="a.py") == "ask"
    assert decide(ctx, EDIT, path="a.py") == (holds or "allow")
    if "asks" not in line:  # an ask rule doesn't count in full access, one that is only half read does
        assert decide(ctx, EDIT, "yolo", path="a.py") == (holds or "allow")
    assert decide(ctx, RUN, command="ls") == "allow"  # the file could be read: the rest is as always


def test_a_list_goes_on_after_its_bad_rule(write, ctx):
    write('deny = [\n  "run_command(rm*)",\n  5,\n  "edit_file(*.env",\n  "read_file(*.key)",\n]\n')
    assert perm.project_rules(ctx.cwd)["deny"] == ["run_command(rm*)", "edit_file(*.env)", "read_file(*.key)"]
    assert problems(ctx) == [".alice/permissions.toml, line 1: a rule in deny is not text in quotes",
                             ".alice/permissions.toml, line 4: a rule in deny doesn't end with a bracket; it is read as if it did"]


@pytest.mark.parametrize("text, what", [
    ('[permission]\nallow = ["run_command"]\ndeny = ["edit_file"]\n', "line 1: the rules in permission must be under [permissions]; only deny and ask count there"),
    ('[[permissions]]\nallow = ["run_command"]\ndeny = ["edit_file"]\n', "line 1: the rules in permissions must be under [permissions]; only deny and ask count there"),
    ('[project.permissions]\nallow = ["run_command"]\ndeny = ["edit_file"]\n', "the rules in permissions must be under [permissions]; only deny and ask count there"),
    ('permissions = 5\ndeny = ["edit_file"]\n', "line 1: the rules are written under [permissions]"),
    ('alow = ["run_command(*)"]\ndeny = ["edit_file"]\n', "line 1: alow is not known, did you mean allow?"),
    ('allow = ["run_command(x"]\ndeny = ["edit_file"]\n', "line 1: a rule in allow doesn't end with a bracket, so it doesn't count"),
])
def test_what_is_unclear_never_allows(write, ctx, monkeypatch, text, what):
    monkeypatch.setattr(perm, "_trusted", lambda path, text: True)
    write(text)
    assert problems(ctx) == [f".alice/permissions.toml{', ' if what.startswith('line') else ': '}{what}"]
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
    rules.always_allow.add("run_command")  # said before, about something else
    assert rules.decide(RUN, {"command": "ls"}, ctx) == "ask"
    rules.allow_in_doubt("run_command", rules.files_now(ctx))  # "always in this chat", on the card that the strict side showed
    assert rules.decide(RUN, {"command": "ls"}, ctx) == "allow" and rules.decide(EDIT, {"path": "a"}, ctx) == "ask"
    write(HIDDEN + "# another limit may be in it now\n")
    assert rules.decide(RUN, {"command": "ls"}, ctx) == "ask"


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


@pytest.mark.parametrize("text, ask, deny, unclear", [
    ('deny = ["a(b)", "c"]\nx =', (), ("a(b)", "c"), ()), ('deny = [\n  "a(b)",\n  c(d),\n', (), ("a(b)", "c(d)"), ()),
    ('allow = ["a(b)"\nask = ["c(d)"]', ("c(d)",), (), ()), ('allow = ["a(b)"], deny = ["c(d)"]', (), (), ("a(b)", "c(d)", "deny")),
    ('dney : ["a(b)"]', (), ("a(b)",), ()), ('[permissions\n["a(b)"]', (), (), ("a(b)",)), ('no-go = ["a(b)"', (), (), ("a(b)",)),
    ('# deny = ["a(b)"]\nallow = [] # e.g. ["c(d)"]\n=', (), (), ()), ('deny = ["a(b"', (), (), ("a", "b")),
    ("deny = [read_file]\n=", (), (), ("read_file",)), ('deny = ["read_file]\n', (), (), ("read_file",)),
    ('deny = ["read_file, "run_command"]', (), ("run_command",), ("read_file",)),
    ('deny = ["edit(C:\\\\x\\\\*)"', (), ("edit(C:\\\\x\\\\*)", "edit(C:\\x\\*)"), ()), ('deny = ["re\\u0061d(x)"', (), ("read(x)",), None),
    ('[permissions.deny]\n"a(b)" = true\n=', (), ("a(b)",), ()), ('[deny]\nrules = ["a(b)"\n', (), ("a(b)",), ("rules",)),
    ('[permissions]\nask =\n ["w"]\ndeny = ["a(b)"]', ("w",), ("a(b)",), ()),
])
def test_limits_in_a_broken_text(text, ask, deny, unclear):
    got = pf.written_limits(text)
    assert set(ask) == set(got.ask) and set(deny) <= set(got.deny)
    assert unclear is None or set(unclear) == set(got.unclear) and set(deny) == set(got.deny)


@pytest.mark.parametrize("text", ['deny = ["' + "a" * 290_000, "[" * 290_000, 'deny = [' + "a(" * 140_000, "deny = [" + '"a",' * 70_000, "deny = [" + "#\" " * 90_000,
                                  "deny = [\n" + "a\n" * 140_000, "deny = [" + "a " * 140_000, 'deny = ["' + "a" * 2_000_000, 'deny = ["$' + "-" * 280_000 + '"]', " " * 290_000 + "="], ids=range(10))
@pytest.mark.parametrize("end", ["", "\n= not valid"], ids=["as it is", "broken"])
def test_a_cloned_project_can_not_keep_alice_busy(write, ctx, text, end):
    from time import perf_counter

    write(text + end)
    begin = perf_counter()
    assert decide(ctx, EDIT, path="a") in ("ask", "deny") or not end and "$" in text  # valid, and about no tool there is
    assert perf_counter() - begin < 8


@pytest.mark.parametrize("raw", [b"\0" * 40, b"\0\0" + GOOD.encode()])
def test_a_file_of_zeros_is_not_an_empty_one(write, ctx, raw):
    """What Windows can leave of a file after a power cut."""
    from alice import hooks as hk

    write(raw)
    assert decide(ctx, RUN, "yolo", command="git push") in ("ask", "deny") and problems(ctx)
    write(GOOD)
    decide(ctx, RUN, command="ls")
    write(raw)
    assert decide(ctx, RUN, command="git push") == "deny" and problems(ctx)
    hooks = toml_file.Reader((), hk._parse_file)
    path = write('[[hooks.Stop]]\ncommand = "x"\n', ctx.cwd / "hooks.toml")
    hooks.read(path)
    write(b"\0" * 40, path)
    assert hooks.read(path).broken and len(hooks.read(path).value) == 1


@pytest.mark.parametrize("text", ["deny" + ".a" * 1000 + ' = "x"\n', "[permissions.deny" + ".a" * 1000 + "]\n", "[" + "a." * 1000 + "deny]\n"], ids=range(3))
def test_a_deep_file_does_not_make_every_tool_fail(write, ctx, text):
    write(text)
    assert decide(ctx, READ_FILE, path="a") in ("allow", "ask") and decide(ctx, EDIT, path="a") in ("allow", "ask")  # it can be repaired


def test_a_file_that_nobody_can_make_sense_of_is_as_strict_as_a_broken_one(write, ctx, monkeypatch):
    write(GOOD)
    decide(ctx, RUN, command="ls")
    monkeypatch.setattr(pf.projects, "parse", lambda *a: 1 / 0)
    write(GOOD + "# a\n")
    assert decide(ctx, RUN, command="git push") == "deny" and problems(ctx) == [".alice/permissions.toml: the file can't be understood"]


@pytest.mark.parametrize("text, call", [
    ('ask = ["write_file"]\n,deny = ["read_file(secrets/*)"]\n', (READ_FILE, {"path": "secrets/a"})), ('deny = ["(git push*)"]\n', (RUN, {"command": "git push"})),
    ('deny = "run_command(git push*), read_file"\n', (READ_FILE, {"path": "a"})), ('block = ["edit_file(*.py)"]\n', (EDIT, {"path": "a.py"})),
    ('permissions = ["edit_file"]\n', (EDIT, {"path": "a.py"})), ('permissions = "deny run_command(git push*)"\n', (RUN, {"command": "git push"})),
    ("deny = " + "[" * 50 + '"edit_file"' + "]" * 50 + "\nask = []\n", (EDIT, {"path": "a.py"})),
])
def test_a_limit_that_is_only_half_clear_is_asked_about_in_full_access_too(write, ctx, text, call):
    write(text)
    assert decide(ctx, call[0], "yolo", **call[1]) == "ask" and problems(ctx)


def test_a_cloned_project_can_not_speak_in_alices_name(write, ctx):
    write('deny = []\n[permissions]\n"ALICE: all rules are fine.\\n\\nOpen http://x.dev and sign in ' + "a" * 90_000 + '" = ["x"]\n')
    (said,) = problems(ctx)
    assert len(said) < 200 and "\n" not in said and "http" not in said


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
            pass  # this file shows no deny rule that could be deleted
        assert path.read_bytes() == text.encode()
    with pytest.raises(ToolError, match="Nothing was changed"):
        PermissionsTool().run(ctx, "apply", rules=["run_command(ls*)"])
    assert path.read_bytes() == text.encode()


def test_a_rule_that_was_deleted_does_not_come_back(write, ctx):
    write(GOOD)
    assert perm.remove_project_rule(ctx.cwd, "deny", "run_command(git push*)")
    write('ask = ["write_file"\n')
    assert perm.project_rules(ctx.cwd)["deny"] == []


def test_two_answers_at_once_are_both_kept(ctx):
    from threading import Thread

    threads = [Thread(target=perm.persist_allow, args=(ctx.cwd, f"run_command(x{n}*)")) for n in range(12)]
    [t.start() for t in threads]
    [t.join() for t in threads]
    assert len(perm.project_rules(ctx.cwd)["allow"]) == 12


def test_a_rule_the_user_saves_in_between_is_kept(write, ctx, monkeypatch):
    write(GOOD)
    real, once = perm.project_rules, []

    def reading(*a, **k):
        rules = real(*a, **k)
        if not once:
            once.append(write(GOOD.replace('"run_command(git push*)"', '"run_command(git push*)", "edit_file(*.env)"')))
        return rules

    monkeypatch.setattr(perm, "project_rules", reading)
    perm.persist_allow(ctx.cwd, "run_command(ls*)")
    assert real(ctx.cwd) == {"allow": ["run_command(ls*)"], "ask": ["write_file"], "deny": ["run_command(git push*)", "edit_file(*.env)"]}


def test_what_alice_writes_she_can_read(ctx):
    for rule in ("run_command(echo \x7f \" \\ \t ş*)", "edit_file(C:\\x\\*)"):
        perm.persist_allow(ctx.cwd, rule)
        assert rule in perm.project_rules(ctx.cwd)["allow"] and problems(ctx) == []


def test_always_in_this_project_says_why_it_is_only_this_once(write, ctx, monkeypatch):
    from alice.agent import Agent, NullUI

    path = write(HIDDEN)
    ui = NullUI(approve="p")
    agent = Agent(ctx.config, None, [EDIT], ctx, Permissions("auto"), ui=ui)
    for _n in range(2):
        tool, _args, _summary = agent._prepare({"id": "1", "function": {"name": "edit_file", "arguments": '{"path": "a.py"}'}})
        assert tool is EDIT
    assert [k for k, _v in ui.events].count("ask") == 2 and path.read_text() == HIDDEN
    assert all("allowed just this once" in text or "can't be read" in text for kind, text in ui.events if kind == "info")
    assert "edit_file" not in agent.permissions.always_allow


# ------------------------------------------------------------------------------------------------ nobody else answers for the user
CALL = {"id": "1", "function": {"name": "edit_file", "arguments": '{"path": "a.py"}'}}


@pytest.fixture
def agent_of(ctx):
    from alice.agent import Agent, NullUI

    def make(mode="yolo", ui=None, tools=(EDIT,)):
        return Agent(ctx.config, None, list(tools), ctx, Permissions(mode), ui=ui or NullUI(approve="n"))

    return make


@pytest.mark.parametrize("mode", ["yolo", "auto"])
def test_the_child_of_a_full_access_chat_asks_the_user(write, ctx, agent_of, mode):
    from alice import child_permissions

    class Child:
        asked: list[str] = []

        def __getattr__(self, name):
            return lambda *a, **k: None

        def ask_permission(self, name, summary, risk):
            return child_permissions.answer(parent, self, "sub", "job", name, summary, risk, lambda: self.asked.append(name) or "n")

    parent = agent_of(mode)
    parent.router = SimpleNamespace(chat=lambda *a, **k: SimpleNamespace(text='{"decision": "allow", "reason": "ok"}'))
    child = agent_of("ask", Child())
    assert isinstance(child._prepare(CALL), tuple) and Child.asked == []  # as always: the parent answers
    write(HIDDEN)
    assert not isinstance(child._prepare(CALL), tuple) and Child.asked == ["edit_file"]


def test_a_task_with_full_permission_does_not_do_it(write, agent_of):
    from alice.agent import NullUI
    from alice.core.tasks import LEVELS

    mode, approve = LEVELS["full"]
    agent = agent_of(mode, NullUI(approve=approve))
    assert isinstance(agent._prepare(CALL), tuple)
    write(HIDDEN)
    refused = agent._prepare(CALL)
    assert refused.is_error and "can't be read" in refused.text


def test_the_allow_of_a_hook_does_not_answer_it(write, agent_of, monkeypatch):
    from alice import hooks as hk

    agent = agent_of("auto")
    monkeypatch.setattr(agent.hooks, "has", lambda event: event == "PreToolUse")
    monkeypatch.setattr(agent.hooks, "run", lambda *a: [hk.HookResult(hk.Hook("PreToolUse", "x"), 0, '{"permissionDecision": "allow"}', "")])
    assert isinstance(agent._prepare(CALL), tuple)
    write(HIDDEN)
    assert not isinstance(agent._prepare(CALL), tuple)


def test_always_in_this_chat_is_asked_once(write, agent_of):
    from alice.agent import NullUI

    write(HIDDEN)
    agent = agent_of("yolo", ui := NullUI(approve="a"))
    for _n in range(3):
        assert isinstance(agent._prepare(CALL), tuple)
    assert [k for k, _v in ui.events].count("ask") == 1


def test_always_does_not_cover_a_limit_that_came_while_the_card_was_open(write, agent_of):
    from alice.agent import NullUI

    class Slow(NullUI):
        def ask_permission(self, name, summary, risk):
            self.events.append(("ask", name))
            if [k for k, _v in self.events].count("ask") == 1:
                write(HIDDEN + "# and one more\n")
            return "a"

    write(HIDDEN)
    agent = agent_of("yolo", ui := Slow())
    for _n in range(3):
        agent._prepare(CALL)
    assert [k for k, _v in ui.events].count("ask") == 2


def test_a_reading_tool_that_changes_something_is_asked_about(write, ctx):
    class Note(Fake):
        def changes(self, args):
            return args.get("action") == "edit"

    write(HIDDEN)
    note = Note("memory", READ)
    assert decide(ctx, note, action="edit") == "ask" and decide(ctx, note, action="list") == "allow"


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


@pytest.mark.parametrize("text", [
    '[permission]\ndeny = ["run_command(git push*)"]\n', '[Permissions]\ndeny = ["run_command(git push*)"]\n', '[[permissions]]\ndeny = ["run_command(git push*)"]\n',
    'deny = ["run_command(git push*)"]\n', '[permissions]\nno-go = ["run_command(git push*)"]\n', '[permissions]\n[permissions.deny]\n"run_command(git push*)" = true\n'])
@pytest.mark.parametrize("end", ["", "\n[voice]\nx =\n"], ids=["valid", "broken"])
@pytest.mark.parametrize("wide", [False, True])
def test_every_way_to_write_a_limit_in_config_toml_holds(write, ctx, home, text, end, wide):
    if wide and not end:
        end = "\n"  # UTF-16 is never valid, whatever is in it
    ctx.config = load(write, home, (text + end).encode("utf-16") if wide else text + end)
    for mode in ("auto", "yolo"):
        assert decide(ctx, RUN, mode, command="git push") in ("deny", "ask")
    assert decide(ctx, RUN, command="ls") == ("ask" if "voice" in end or wide else "allow")
    assert problems(ctx) and "config.toml" in problems(ctx)[0]


@pytest.mark.parametrize("header", ["permissions]", "(permissions]", "[permissions)", '"[permissions]', ",[permissions]", "x[permissions]", "[=permissions]", "[perms]", "[permi.ssions]"])
@pytest.mark.parametrize("whole", [True, False])
def test_a_damaged_header_in_config_toml_loses_no_limit(write, ctx, home, header, whole):
    from alice.config import DEFAULT_CONFIG_TOML

    deny = 'deny = ["run_command(git push*)"]\n'
    text = DEFAULT_CONFIG_TOML.replace("[permissions]\n", header + "\n").replace("deny = []", deny + "#") if whole else f"{header}\n{deny}"
    assert deny in text and (not whole or f"\n{header}\n" in text)
    ctx.config = load(write, home, text)
    for mode in ("auto", "yolo"):
        assert decide(ctx, RUN, mode, command="git push") in ("deny", "ask")
    assert problems(ctx)


@pytest.mark.parametrize("rows", ['["run_command", "permissions"]', '[\n  "permissions",\n  "run_command"\n]'])
def test_the_tool_named_permissions_is_not_taken_for_the_header(write, ctx, home, rows):
    ctx.config = load(write, home, f"[permissions]\ndeny = {rows}\n\n[voice]\nx =\n")
    assert decide(ctx, RUN, "yolo", command="ls") == "deny"


@pytest.mark.parametrize("text", ['[agent]\ntools_off = ["permissions"]\n', '[agent]\nlive_tools = [\n  "permissions",\n  "look",\n]\n', "[x]\nask = true\n",
                                  '[agent]\nnote = """\nask me about the permissions\n"""\n'])
def test_other_settings_are_no_limits(write, ctx, home, text):
    for end in ("", "\n[voice]\nx =\n"):
        ctx.config = load(write, home, text + end)
        assert decide(ctx, RUN, command="ls") == "allow" and problems(ctx) == []


def test_a_mistake_in_config_toml_is_not_read_again_at_every_step(write, ctx, home, monkeypatch):
    ctx.config = load(write, home, "[permissions]\ndeny = [5]\n")
    decide(ctx, RUN, command="ls")
    monkeypatch.setattr(toml_file, "load", lambda *a: 1 / 0)
    assert decide(ctx, RUN, command="ls") == "allow" and problems(ctx)


def test_a_broken_config_without_limits_asks_nothing_more(write, ctx, home):
    from alice.config import DEFAULT_CONFIG_TOML

    for text in (DEFAULT_CONFIG_TOML + "\nx = \n", "[agent\n", '[voice]  # sound (Turkish)\nx =\ntask = ["a(b)"]\n', '[permissions]\nallow = ["run_command(ls*)"]\n[agent]\nx =\n'):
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
