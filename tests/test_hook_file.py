"""A mistake in hooks.toml: the good hooks stay, the user hears what is wrong and where, once, and nothing is overwritten."""

from __future__ import annotations

import os

import pytest

from alice import hooks as hk
from alice.app.automations import Automations
from alice.tools.base import ToolContext, ToolError
from alice.tools.hooks_usage import HooksTool, describe_hooks
from tests.conftest import make_config

GOOD = '[[hooks.PreToolUse]]\nmatcher = "run_command"\ncommand = "check"\non_failure = "block"\n'
BROKEN = GOOD + '\n[[hooks.PostToolUse]]\ncommand = ".\\lint.cmd"\n'


@pytest.fixture
def home(tmp_path, monkeypatch):
    monkeypatch.setattr("alice.config.alice_home", lambda: tmp_path)
    monkeypatch.setattr(hk, "_told", set())
    monkeypatch.setattr(hk, "_files", {})
    monkeypatch.setattr(hk, "sleep", lambda s: None)
    return tmp_path


@pytest.fixture
def write(home):
    """Each version gets a time stamp of its own, as an edit by hand does."""
    at = iter(range(1_700_000_000, 1_800_000_000, 10))

    def put(text: str | bytes, name: str = "hooks.toml") -> None:
        (home / name).write_bytes(text if isinstance(text, bytes) else text.encode())
        os.utime(home / name, (now := next(at), now))

    return put


def chat(cfg=None):
    hooks = hk.Hooks.from_config(cfg or make_config({"brain": ["a:m"]}))
    said: list[str] = []
    hooks.tell = said.append
    return hooks, said


def problems(source: hk.Source) -> list[str]:
    return [hk.english(p.text) for p in source.problems]


# ------------------------------------------------------------------------------------------------ one bad hook
@pytest.mark.parametrize("entry, what", [
    ('[[hooks.PreToolUSe]]\ncommand = "x"', "line 6: there is no event PreToolUSe, did you mean PreToolUse?"),
    ('[[hooks.Banana]]\ncommand = "x"', "line 6: there is no event Banana"),
    ('[[hooks.Stop]]\nmatcher = "x"', "line 6: this Stop hook is off: it has no command"),
    ('[[hooks.Stop]]\ncommand = "  "', "line 6: this Stop hook is off: it has no command"),
    ('[[hooks.Stop]]\ncommand = ["ruff", "check"]', "line 6: this Stop hook is off: command must be text in quotes"),
    ('[[hooks.Stop]]\ncommand = 5', "line 6: this Stop hook is off: command must be text in quotes"),
    ('[[hooks.PostToolUse]]\ncommand = "x"\nmatcher = ["a", "b"]', "line 6: this PostToolUse hook is off: matcher must be text in quotes"),
    ('[[hooks.Stop]]\ntype = "http"', "line 6: this Stop hook is off: it has no url"),
    ('[[hooks.Stop]]\ntype = "htpp"\nurl = "https://x.dev/SECRET"', "line 6: this Stop hook is off: its type is not known (command or http)"),
    ("[hooks]\nStop = 3", None), ('[hooks]\nStop = ["x"]', None),
])
def test_one_bad_hook_is_named_and_the_others_work(write, entry, what):
    if what is None:  # [hooks] can only stand before [[hooks.X]]
        write(f"{entry}\n{GOOD}")
        assert "Stop" in problems(hk.read_file())[0]
    else:
        write(f"{GOOD}\n{entry}\n")
        assert problems(hk.read_file()) == [f"hooks.toml, {what}"]
    assert [h.command for h in hk.file_hooks()] == ["check"] and not hk.read_file().broken
    hooks, said = chat()
    assert hooks.has("PreToolUse") and len(said) == 1 and "SECRET" not in said[0]


@pytest.mark.parametrize("option, what, kept", [
    ('timeout = "30s"', "timeout must be a number", {"timeout": 30.0}), ('on_failure = "blok"', 'on_failure can be "ignore" or "block"', {"on_failure": "ignore"}),
    ('onfailure = "block"', "onfailure is not known, did you mean on_failure?", {"on_failure": "ignore"}),
    ('matchr = "x"', "matchr is not known, did you mean matcher?", {"matcher": ""}), ('matcher = "("', "matcher is not a valid pattern", {"matcher": "("}),
    ('background = "yes"', "background can be true or false", {"background": False}),
])
def test_a_setting_that_does_not_count_is_said_and_the_hook_works(write, option, what, kept):
    write(f'[[hooks.PostToolUse]]\ncommand = "x"\n{option}\n')
    (h,) = hk.file_hooks()
    assert {k: getattr(h, k) for k in kept} == kept
    (said,) = problems(hk.read_file())
    assert said.startswith("hooks.toml, line 1: PostToolUse hook: " + what)


def test_a_right_file_says_nothing(write):
    write(GOOD + '\n[[hooks.Stop]]\ncommand = "x"\ndescription = "mine"\ntimeout = 5\nbackground = false\ntype = "command"\n'
          '[[hooks.TaskEnd]]\ntype = "http"\nurl = "${X}"\nfields = ["name"]\nformat = "discord"\n')
    hooks, said = chat()
    assert hooks.has("Stop") and len(hk.file_hooks()) == 3 and said == [] and hk.read_file().text() == ""
    write(GOOD.replace("hooks.", ""))  # without the word hooks, as it always could be
    assert len(hk.file_hooks()) == 1 and not hk.read_file().problems
    write(GOOD + GOOD.replace("hooks.PreToolUse", "Stop"))
    assert problems(hk.read_file()) == ["hooks.toml, line 5: Stop is not used, write [[hooks.Stop]]"]


# ------------------------------------------------------------------------------------------------ the whole file
def test_a_file_that_breaks_keeps_the_hooks_it_had(write):
    write(GOOD)
    hooks, said = chat()
    assert hooks.waits("PreToolUse") and said == []
    write(BROKEN)
    for _n in range(3):
        assert hooks.waits("PreToolUse") and [h.command for h in hooks.hooks] == ["check"]
    assert len(said) == 1 and "hooks.toml, line 7: Unescaped" in said[0] and "(1)" in said[0]
    other, said_there = chat()
    assert other.waits("PreToolUse") and said_there == []  # once, not once in every chat
    write(BROKEN + "# a\n")
    assert hooks.waits("PreToolUse") and len(said) == 2  # after each change
    write(BROKEN.replace('".\\lint.cmd"', "'.\\lint.cmd'"))
    assert len(hk.file_hooks()) == 2 and hooks.has("PostToolUse") and len(said) == 2


def test_a_file_that_is_broken_from_the_start_says_that_no_hook_is_on(write):
    write(BROKEN)
    hooks, said = chat()
    assert not hooks.has("PreToolUse") and len(said) == 1
    assert "no hook in it is on" in said[0] and "line 7" in said[0] and "single quotes" in said[0]


@pytest.mark.parametrize("text, what", [
    (b"# \xfe\xff\n", "isn't saved as UTF-8"), ('a = "sk-test-0000', "line 1: Unterminated string"), ("[[hooks.Stop]\n", "line 1: Expected"),
])
def test_what_is_wrong_is_told_without_the_text_of_the_file(write, text, what):
    write(text)
    (said,) = problems(hk.read_file())
    assert what in said and "sk-test" not in said and hk.read_file().broken


def test_a_chat_nobody_sees_does_not_use_up_the_message(write):
    write(BROKEN)
    hk.Hooks.from_config(make_config({"brain": ["a:m"]})).has("Stop")
    hooks, said = chat()
    hooks.tell = lambda text: 1 / 0  # a closed chat must not stop the turn
    assert not hooks.has("Stop")


def test_a_deleted_file_has_no_hooks_and_no_problem(write, home):
    write(GOOD)
    assert hk.file_hooks()
    (home / "hooks.toml").unlink()
    hooks, said = chat()
    assert not hooks.has("PreToolUse") and said == [] and hk.read_file() == hk.Source()


def test_a_file_another_program_holds_is_read_when_it_is_free(write, monkeypatch):
    write(GOOD)
    hk.read_file()
    write(GOOD + "# a\n")
    real = hk.Path.read_text
    monkeypatch.setattr(hk.Path, "read_text", lambda self, *a, **k: (_ for _ in ()).throw(PermissionError(13, "Permission denied")))
    assert hk.read_file().broken and "can't be opened" in problems(hk.read_file())[0] and len(hk.file_hooks()) == 1
    monkeypatch.setattr(hk.Path, "read_text", real)
    assert not hk.read_file().broken  # though the file did not change


def test_half_a_file_that_an_editor_is_writing_is_no_mistake(write, monkeypatch):
    write(BROKEN)
    monkeypatch.setattr(hk, "sleep", lambda s: write(GOOD))
    assert not hk.read_file().problems and len(hk.file_hooks()) == 1


# ------------------------------------------------------------------------------------------------ config.toml
def test_mistakes_in_config_toml_are_found_too(write, home):
    from alice import config

    write('[agent]\nhttp_hooks = false\n\n' + GOOD + '\n[[hooks.Stop]]\nmatcher = "x"\n', "config.toml")
    hooks, said = chat(config.load_config())
    assert hooks.has("PreToolUse") and hooks.has("PreToolUse")
    assert said == ["Not everything in your hooks can be used as it is written:\n- config.toml, line 9: this Stop hook is off: it has no command"]
    write(BROKEN, "config.toml")
    hooks, said = chat(config.load_config())
    assert not hooks.has("PreToolUse") and len(said) == 1 and "config.toml, line 7" in said[0]
    write("[agent]\nx = \n", "config.toml")  # no hook in it: the message about the settings is enough
    hooks, said = chat(config.load_config())
    assert not hooks.has("PreToolUse") and said == []
    config.load_config(home / "none.toml")
    (home / "config.toml").unlink()
    config.load_config()


# ------------------------------------------------------------------------------------------------ where hooks are listed and changed
@pytest.mark.parametrize("text", [BROKEN, GOOD + '[[hooks.Stop]]\nmatcher = "x"\n', GOOD + 'timout = 5\n'])
def test_nothing_is_saved_over_what_could_not_be_read(write, home, tmp_path, text):
    from alice.config import read_env, set_env_value

    write(GOOD)
    hk.read_file()
    write(text)
    set_env_value("HOOK_URL_1", "https://x.dev/a")
    before, env = (home / "hooks.toml").read_bytes(), read_env()
    api = Automations(None, make_config({"brain": ["a:m"]}))
    for action, d in (("hook_add", {"event": "Stop", "command": "y"}), ("hook_rm", {"index": 0}),
                      ("hook_add", {"event": "TaskEnd", "url": "https://x.dev/b", "fields": ["name"]})):
        r = api.action(action, d)
        assert not r["ok"] and r["error"].startswith("Nothing was changed."), action
    with pytest.raises(ToolError, match="Nothing was changed"):
        HooksTool().run(ToolContext(cwd=tmp_path, config=api.cfg), "remove", index=0)
    assert (home / "hooks.toml").read_bytes() == before and read_env() == env


def test_the_core_says_it_when_it_starts(write):
    from types import SimpleNamespace

    from alice.core.cli import tell_hooks

    sent = []
    core, cfg = SimpleNamespace(notifier=SimpleNamespace(send=sent.append)), make_config({"brain": ["a:m"]})
    write(GOOD)
    tell_hooks(core, cfg)
    assert sent == []
    write(BROKEN)
    tell_hooks(core, cfg)
    assert [n.title for n in sent] == ["Hooks"] and "line 7" in sent[0].body and sent[0].severity == "warn"


def test_every_list_of_hooks_shows_the_problem(write, tmp_path, monkeypatch):
    from alice import doctor, i18n

    write(GOOD)
    cfg = make_config({"brain": ["a:m"]})
    hk.read_file()
    assert doctor.check_rules(cfg, tmp_path).status == "ok"
    write(BROKEN)
    api = Automations(None, cfg)
    view = api._hooks_view()
    assert len(view["hooks"]) == 1 and "line 7" in view["hook_problems"][0]
    row = doctor.check_rules(cfg, tmp_path)
    assert row.status == "warn" and "line 7" in row.detail and row.fix.endswith("hooks.toml")
    monkeypatch.setattr(i18n, "_current", "tr")
    assert "7. satır" in api._hooks_view()["hook_problems"][0]
    listed = describe_hooks(ToolContext(cwd=tmp_path, config=cfg))  # the model reads English
    assert listed.startswith("Your hooks file can't be read.") and "0. PreToolUse" in listed
