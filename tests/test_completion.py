"""`alice completion`: shell completion scripts generated from SUBCOMMANDS."""

from __future__ import annotations

import pytest

from alice import cli
from alice.completion import SHELLS, completion_cmd, generate_bash, generate_powershell, generate_zsh

GENERATORS = {"bash": generate_bash, "zsh": generate_zsh, "powershell": generate_powershell}


def test_completion_is_a_subcommand():
    assert "completion" in cli.SUBCOMMANDS


def test_completion_has_help_text():
    assert "alice completion <bash|zsh|powershell>" in cli.subcommand_help("completion")


@pytest.mark.parametrize("shell", SHELLS)
def test_every_subcommand_appears_in_each_script(shell):
    script = GENERATORS[shell](cli.SUBCOMMANDS)
    missing = [name for name in cli.SUBCOMMANDS if name not in script]
    assert not missing, f"{shell} script is missing: {missing}"


@pytest.mark.parametrize("shell", SHELLS)
def test_scripts_mention_the_command_they_complete(shell):
    assert "alice" in GENERATORS[shell](cli.SUBCOMMANDS)


def test_bash_script_completes_only_the_first_argument():
    script = generate_bash(cli.SUBCOMMANDS)
    assert 'COMP_CWORD" -eq 1' in script
    assert "complete -F _alice alice" in script


def test_zsh_script_is_a_compdef_file():
    script = generate_zsh(cli.SUBCOMMANDS)
    assert script.startswith("#compdef alice\n")
    assert "_describe 'alice subcommand' commands" in script


def test_powershell_script_registers_a_native_completer():
    script = generate_powershell(cli.SUBCOMMANDS)
    assert "Register-ArgumentCompleter -Native -CommandName 'alice'" in script
    assert "CompletionResult" in script


def test_completion_cmd_prints_the_script(capsys):
    assert completion_cmd(["bash"]) == 0
    out = capsys.readouterr().out
    assert "complete -F _alice alice" in out
    assert "doctor" in out


def test_completion_cmd_rejects_an_unknown_shell(capsys):
    with pytest.raises(SystemExit) as exc:
        completion_cmd(["fish"])
    assert exc.value.code == 2
    assert "fish" in capsys.readouterr().err


def test_completion_cmd_needs_a_shell():
    with pytest.raises(SystemExit) as exc:
        completion_cmd([])
    assert exc.value.code == 2


def test_completion_cmd_help_lists_the_shells(capsys):
    with pytest.raises(SystemExit) as exc:
        completion_cmd(["--help"])
    assert exc.value.code == 0
    assert "bash" in capsys.readouterr().out


def test_main_dispatches_completion(capsys):
    assert cli.main(["completion", "zsh"]) == 0
    assert "#compdef alice" in capsys.readouterr().out


def test_main_completion_without_a_shell_is_an_error():
    with pytest.raises(SystemExit) as exc:
        cli.main(["completion"])
    assert exc.value.code == 2
