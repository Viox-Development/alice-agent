"""alice/cli.py: the REPL's slash commands (return shapes, /think ultracode, /update), the numbered choice prompt and
`alice update` (#517). The updater is faked, so nothing is downloaded and no process is started."""

from __future__ import annotations

import io
import sys
from types import SimpleNamespace

import pytest
from rich.console import Console

from alice import cli, updater
from alice.permissions import Permissions
from alice.providers.router import Router
from alice.tools.base import ToolContext
from alice.updater import UpdateInfo
from tests.conftest import make_config


@pytest.fixture
def out(monkeypatch):
    buf = io.StringIO()
    monkeypatch.setattr(cli, "console", Console(file=buf, width=200, highlight=False, color_system=None))
    return buf.getvalue


def _answers(monkeypatch, *answers):
    it = iter(answers)
    monkeypatch.setattr(cli.console, "input", lambda prompt="": next(it))


@pytest.fixture
def env(workdir):
    cfg = make_config({"brain": ["a:m1"], "fast": ["a:f"]})
    agent = SimpleNamespace(permissions=Permissions("auto"), tools={}, memory=None, config=cfg,
                            messages=[{"role": "system", "content": "sys"}])
    agent.rewind = lambda i: (agent.messages[i]["content"], [])
    return cfg, Router(cfg, auto_cache={}), ToolContext(cwd=workdir, config=cfg), agent


def _slash(env, text):
    cfg, router, ctx, agent = env
    return cli.handle_slash(text, agent, router, ctx, cfg)


def _available(**kw):
    base = {"local": "1111111aaaa", "remote": "2222222bbbb", "branch": "main", "ci": "success",
            "commits": ["Fix the HUD", "Add a test"]}
    return UpdateInfo(**{**base, **kw})


# ------------------------------------------------------------------------------------------- slash commands
def test_each_return_shape_of_handle_slash(env, out, monkeypatch):
    assert _slash(env, "/exit") == "exit"
    kind, prompt = _slash(env, "/init")
    assert kind == "run" and prompt
    assert _slash(env, "/help") is None and "/help" in out()

    env[3].messages.append({"role": "user", "content": "the old question"})
    _answers(monkeypatch, "1")
    assert _slash(env, "/rewind") == ("prefill", "the old question")


def test_unknown_slash_command_is_named_and_returns_none(env, out):
    assert _slash(env, "/nosuch arg") is None
    assert "Unknown command /nosuch" in out()


def test_rewind_returns_none_when_cancelled_or_out_of_range(env, out, monkeypatch):
    assert _slash(env, "/rewind") is None and "No message to rewind to" in out()
    env[3].messages.append({"role": "user", "content": "a question"})
    for answer in ("", "7", "x"):
        _answers(monkeypatch, answer)
        assert _slash(env, "/rewind") is None


def test_think_ultracode_toggles_whatever_the_level(env, out):
    router = env[1]
    before = router.ultracode
    _slash(env, "/think high ultracode")
    assert router.ultracode is (not before)
    _slash(env, "/think ultracode")
    assert router.ultracode is before
    assert "Ultracode:" in out()


def test_slash_update_reports_an_error_or_up_to_date(env, out, monkeypatch):
    monkeypatch.setattr(updater, "check", lambda cfg: UpdateInfo(error="not a git checkout"))
    assert _slash(env, "/update") is None
    assert "not a git checkout" in out()

    monkeypatch.setattr(updater, "check", lambda cfg: UpdateInfo(local="1234567abc", remote="1234567abc"))
    _slash(env, "/update")
    assert "ALICE is up to date" in out() and "main @ 1234567" in out()


def test_slash_update_lists_commits_and_only_applies_when_asked(env, out, monkeypatch):
    monkeypatch.setattr(updater, "check", lambda cfg: _available())
    applied = []
    monkeypatch.setattr(updater, "apply_update", lambda info, cfg, force, emit: applied.append(force) or (True, "ok"))

    _slash(env, "/update")
    text = out()
    assert "1111111 → 2222222" in text and "Fix the HUD" in text and "/update apply" in text
    assert applied == []

    _slash(env, "/update apply --force")
    assert applied == [True] and "restart ALICE" in out()


def test_slash_update_apply_shows_the_failure(env, out, monkeypatch):
    monkeypatch.setattr(updater, "check", lambda cfg: _available())
    monkeypatch.setattr(updater, "apply_update", lambda info, cfg, force, emit: (False, "the tree is dirty"))
    _slash(env, "/update apply")
    assert "the tree is dirty" in out() and "restart ALICE" not in out()


# ------------------------------------------------------------------------------------------- ask_choice
@pytest.mark.parametrize(("answer", "multi", "expected"), [
    ("2", False, "beta"),
    ("1, 3", True, "alpha, gamma"),
    ("3,1", False, "gamma"),          # a single choice takes the first number
    ("4", False, "4"),                # out of range: kept as the user's own answer
    ("0", False, "0"),
    ("something else", False, "something else"),
    ("", False, ""),                  # empty cancels
])
def test_ask_choice_maps_numbers_to_options(out, monkeypatch, answer, multi, expected):
    _answers(monkeypatch, answer)
    assert cli.RichUI().ask_choice("Which one?", ["alpha", "beta", "gamma"], multi=multi) == expected
    text = out()
    assert "? Which one?" in text and "1 alpha" in text and "3 gamma" in text


# ------------------------------------------------------------------------------------------- alice update
@pytest.fixture
def upd(monkeypatch, out):
    """Fakes for `alice update`: the updater's answer, what apply_update was called with and restart's argv."""
    state = SimpleNamespace(info=_available(), applied=[], restarted=[], result=(True, "updated"))
    monkeypatch.setattr(cli, "load_config", lambda: make_config({"brain": ["a:m1"]}))
    monkeypatch.setattr(updater, "check", lambda cfg: state.info)

    def apply_update(info, cfg, force, emit):
        emit("pulling")
        state.applied.append(force)
        return state.result

    monkeypatch.setattr(updater, "apply_update", apply_update)
    monkeypatch.setattr(updater, "restart", lambda argv: state.restarted.append(argv))
    state.out = out
    return state


def test_update_check_when_up_to_date(upd):
    upd.info = UpdateInfo(local="abcdef0123", remote="abcdef0123", branch="stable")
    assert cli.update_cmd(["--check"]) == 0
    assert "ALICE is up to date" in upd.out() and "stable @ abcdef0" in upd.out()
    assert upd.applied == []


def test_update_check_when_an_update_is_available(upd):
    upd.info = _available(commits=[f"commit {i}" for i in range(13)])
    assert cli.update_cmd(["--check"]) == 0
    text = upd.out()
    assert "New version available" in text and "1111111 → 2222222" in text and "CI: success" in text
    assert "commit 9" in text and "commit 10" not in text and "3 more commits" in text
    assert upd.applied == []


def test_update_check_says_why_it_would_not_update_by_itself(upd):
    upd.info = _available(on="my-feature")  # the checkout is on another branch than the one in the settings
    assert cli.update_cmd(["--check"]) == 0
    assert "Won't update automatically" in upd.out() and "'my-feature' branch" in upd.out()
    assert upd.applied == []


def test_update_error_returns_one(upd):
    upd.info = UpdateInfo(error="git is not installed")
    assert cli.update_cmd([]) == 1
    assert "git is not installed" in upd.out() and upd.applied == []


def test_update_applies_and_restarts_only_when_asked(upd):
    assert cli.update_cmd(["--force"]) == 0
    assert upd.applied == [True] and upd.restarted == []
    assert "pulling" in upd.out() and "updated" in upd.out()

    assert cli.update_cmd(["--restart"]) == 0
    assert upd.applied == [True, False]
    assert upd.restarted == [[sys.executable, "-m", "alice", "app"]]


def test_update_failure_returns_one_and_does_not_restart(upd):
    upd.result = (False, "local changes would be overwritten")
    assert cli.update_cmd(["--restart"]) == 1
    assert "local changes would be overwritten" in upd.out() and upd.restarted == []
