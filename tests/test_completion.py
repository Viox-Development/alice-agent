"""alice completion bash|zsh|powershell (#545)."""

from __future__ import annotations

import shutil
import subprocess
import sys

import pytest

from alice import cli, completion
from alice.config_cli import ACTIONS


@pytest.mark.parametrize("shell", completion.SHELLS)
def test_every_subcommand_is_in_each_script(shell, capsys):
    assert cli.main(["completion", shell]) == 0
    out = capsys.readouterr().out
    for name in cli.SUBCOMMANDS:
        assert name in out, (shell, name)
    for word in ("--resume", "--yolo", *completion.SHELLS, *ACTIONS):
        assert word in out


@pytest.mark.parametrize("argv", [["fish"], [], ["bash", "zsh"]])
def test_unknown_or_missing_shell_is_a_clear_error(argv, capsys):
    assert cli.main(["completion", *argv]) == 2
    err = capsys.readouterr().err
    assert "usage: alice completion <bash|zsh|powershell>" in err
    if argv:
        assert "unknown shell" in err


def test_script_refuses_an_unknown_shell():
    with pytest.raises(ValueError):
        completion.script("fish", ["doctor"], [], {})


def test_shell_name_is_case_insensitive(capsys):
    assert cli.main(["completion", "PowerShell"]) == 0
    assert "Register-ArgumentCompleter" in capsys.readouterr().out


def _bash_complete(script: str, words: list[str]) -> list[str]:
    line = " ".join(words)
    prog = (script + f"\nCOMP_WORDS=({line}); COMP_CWORD={len(words) - 1}; _alice_complete; "
            'printf "%s\\n" "${COMPREPLY[@]}"\n')
    r = subprocess.run(["bash", "--norc", "--noprofile", "-c", prog], capture_output=True, text=True, timeout=30)
    assert r.returncode == 0, r.stderr
    return r.stdout.split()


@pytest.mark.skipif(sys.platform == "win32" or not shutil.which("bash"), reason="needs bash")
def test_bash_script_completes_names_and_second_words():
    script = completion.script("bash", cli.SUBCOMMANDS, ["--yolo"], {"config": ACTIONS, "completion": completion.SHELLS})
    assert _bash_complete(script, ["alice", "doc"]) == ["doctor"]
    assert _bash_complete(script, ["alice", "--yo"]) == ["--yolo"]
    assert _bash_complete(script, ["alice", "config", "s"]) == ["set"]
    assert _bash_complete(script, ["alice", "completion", "z"]) == ["zsh"]
    assert _bash_complete(script, ["alice", "doctor", "x"]) == []


@pytest.mark.skipif(not shutil.which("zsh"), reason="needs zsh")
def test_zsh_script_parses():
    script = completion.script("zsh", cli.SUBCOMMANDS, ["--yolo"], {"config": ACTIONS})
    r = subprocess.run(["zsh", "-n", "-c", script], capture_output=True, text=True, timeout=30)
    assert r.returncode == 0, r.stderr


@pytest.mark.skipif(not shutil.which("pwsh"), reason="needs PowerShell 7")
def test_powershell_script_parses():
    script = completion.script("powershell", cli.SUBCOMMANDS, ["--yolo"], {"config": ACTIONS})
    check = ("$e = $null; [System.Management.Automation.Language.Parser]::ParseInput($input | Out-String, "
             "[ref]$null, [ref]$e) | Out-Null; if ($e) { $e; exit 1 }")
    r = subprocess.run(["pwsh", "-NoProfile", "-Command", check], input=script, capture_output=True, text=True,
                       timeout=60)
    assert r.returncode == 0, r.stdout + r.stderr
