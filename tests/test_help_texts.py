"""Help texts match what the code does (#1264): /btw in the terminal, /think's levels, the Enter shortcut in
Settings, `alice --help` listing every subcommand, and `alice hud --help`."""

import re
from pathlib import Path
from types import SimpleNamespace

from alice import cli, commands
from alice.providers.thinking import LEVELS

ROOT = Path(__file__).resolve().parents[1]


def test_btw_in_the_terminal_says_it_works_in_the_window(monkeypatch):
    said = []
    monkeypatch.setattr(cli.console, "print", lambda *a, **k: said.append(" ".join(map(str, a))))
    ctx = SimpleNamespace(state={})
    assert cli.more_slash("/btw", ["what", "now"], None, None, ctx, None) is True
    assert said and "works in the ALICE window" in said[0] and "btw" in said[0]
    assert "/btw" in cli.WINDOW_ONLY


def test_think_help_lists_every_level_and_the_combined_values():
    desc = commands.BUILTINS["think"]
    for level in LEVELS:
        assert re.search(rf"\b{level}\b", cli.HELP), level
        assert re.search(rf"\b{level}\b", desc), level
    assert "on+high" in cli.HELP and "on+high" in desc
    assert "/think ultracode" in cli.HELP


def test_main_help_lists_every_subcommand():
    doc = cli.__doc__ or ""
    missing = [n for n in cli.SUBCOMMANDS
               if not re.search(rf"^\s+alice (?:\w+ \| )*{re.escape(n)}\b", doc, re.M)]
    assert missing == []


def test_hud_help_prints_every_option(capsys):
    assert cli.main(["hud", "--help"]) == 0
    out = capsys.readouterr().out
    for opt in ("--demo", "--preview", "--port"):
        assert opt in out


def test_enter_shortcut_says_a_message_goes_to_the_running_work():
    js = (ROOT / "alice" / "app" / "static" / "settings-alice.js").read_text(encoding="utf-8")
    line = next(ln for ln in js.splitlines() if '["Enter",' in ln)
    assert "queues it while working" not in line and "running work" in line
