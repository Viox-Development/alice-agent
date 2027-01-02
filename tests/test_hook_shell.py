"""$ALICE_* in a hook command: works the same on Windows, macOS and Linux, and no value ever runs as a command.

The hooks here really run (in a temp folder) on the system the test runs on; for_cmd is also checked as text everywhere."""

from __future__ import annotations

import json
import subprocess
import sys

import pytest

from alice import hooks as hk
from alice.hook_shell import for_cmd

WINDOWS = sys.platform == "win32"
on_windows = pytest.mark.skipif(not WINDOWS, reason="cmd.exe")
on_posix = pytest.mark.skipif(WINDOWS, reason="sh")

# Each would leave a file named "pwned" in the working folder if any part of it ran.
HOSTILE = [
    "a&echo x>pwned&b.py", "a & echo x>pwned & b.py", "a|echo x>pwned", "a||echo x>pwned", "a&&echo x>pwned",
    'a"&echo x>pwned&"b.py', 'a" & echo x>pwned & "', 'a^"&echo x>pwned&^"', "a^&echo x>pwned", "a\necho x>pwned",
    "a\r\necho x>pwned\r\n", "a;echo x>pwned", "$(echo x>pwned).py", "`echo x>pwned`.py", "'; echo x>pwned; '",
    "%CMDCMDLINE:~-1%&echo x>pwned&", "%%CMDCMDLINE:~-1%&echo x>pwned&", "!CMDCMDLINE:~-1!&echo x>pwned&",
    "%cmdcmdline:~-1%&echo x>pwned&", "a) else echo x>pwned & (b", "a echo x>pwned", "a>pwned",
]


@pytest.fixture
def show(tmp_path):
    """A script that prints its arguments and ALICE_TOOL_PATH as JSON, and a runner for a hook that uses it."""
    script = tmp_path / "show args.py"
    script.write_text("import json, os, sys\nsys.stdin.read()\n"
                      "print(json.dumps([sys.argv[1:], os.environ['ALICE_TOOL_PATH']]))\n", encoding="utf-8")
    prog = f'"{sys.executable}" "{script}"'
    work = tmp_path / "work dir"
    work.mkdir()

    def run(command: str, path: str, event: str = "PostToolUse", **kw) -> hk.HookResult:
        hook = hk.Hook(event, command.replace("SHOW", prog), **kw)
        return hk.Hooks([hook], work).run(event, {"args": {"path": path}}, "edit_file")[0]

    run.work = work
    return run


def args_of(r: hk.HookResult) -> list[str]:
    assert r.code == 0, r.stderr
    return json.loads(r.stdout)[0]


# ------------------------------------------------------------------------------------------------ every system
@pytest.mark.parametrize("path", ["a.py", "C:/x/a b.py", "src/R&D (new)/çğı ünlü.py", "100%.py", "it's.py", "a;b,c=d.py",
                                  "https://x.dev/a%20b%20c?q=1&r=2", "Foo$Bar.class", "wow!.py", "x^y.py"])
@pytest.mark.parametrize("ref", ["$ALICE_TOOL_PATH", "${ALICE_TOOL_PATH}"])
def test_the_path_arrives_whole(show, path, ref):
    r = show(f'SHOW "{ref}"', path)
    assert args_of(r) == [path] and json.loads(r.stdout)[1] == path


def test_every_name_works(show):
    r = show('SHOW "$ALICE_EVENT" "$ALICE_TOOL" "${ALICE_CWD}" "$ALICE_TOOL_PATHS"', "a.py")
    assert args_of(r)[:3] == ["PostToolUse", "edit_file", str(show.work)]
    assert args_of(r)[3] in ("", "$ALICE_TOOL_PATHS")  # a longer name is not ours


def test_an_empty_value_is_empty(show):
    assert args_of(show('SHOW "$ALICE_TOOL_PATH" end', "")) == ["", "end"]


@pytest.mark.parametrize("path", HOSTILE)
@pytest.mark.parametrize("command", ['SHOW "$ALICE_TOOL_PATH"', "SHOW $ALICE_TOOL_PATH", 'echo "$ALICE_TOOL_PATH"',
                                     'echo "$ALICE_TOOL_PATH" | SHOW', 'SHOW "x" && echo "${ALICE_TOOL_PATH}"'])
def test_a_hostile_path_never_runs(show, command, path):
    show(command, path)
    assert not (show.work / "pwned").exists()


def test_a_value_with_a_nul_is_a_failed_hook_not_a_crash(show):
    assert show('SHOW "$ALICE_TOOL_PATH"', "a\0b").failed
    assert show('SHOW "$ALICE_TOOL_PATH"', "a\0b", "PreToolUse", on_failure="block").blocked


def test_stdin_and_exit_code_stay_as_they_were(show):
    code = "import json,sys; d=json.load(sys.stdin); sys.stderr.write(d['args']['path']); sys.exit(2)"
    r = show(f'"{sys.executable}" -c "{code}" "$ALICE_TOOL_PATH"', 'a "b" & c')
    assert r.blocked and r.stderr == 'a "b" & c'


# ------------------------------------------------------------------------------------------------ macOS, Linux
@on_posix
def test_sh_gets_the_command_as_it_is_written(show, monkeypatch):
    seen = []
    real = subprocess.Popen
    monkeypatch.setattr(subprocess, "Popen", lambda c, **k: seen.append(c) or real(c, **k))
    path = 'a" & $(x) `y` %PATH% b'
    assert args_of(show('SHOW "$ALICE_TOOL_PATH"', path)) == [path]
    assert seen[0].endswith('"$ALICE_TOOL_PATH"')


# ------------------------------------------------------------------------------------------------ Windows
@on_windows
@pytest.mark.parametrize("path", HOSTILE)
@pytest.mark.parametrize("command", [
    'SHOW "%ALICE_TOOL_PATH%"', "SHOW %ALICE_TOOL_PATH%", "echo %ALICE_TOOL_PATH% | SHOW",
    'if exist "%ALICE_TOOL_PATH%" echo ok', "if exist %ALICE_TOOL_PATH% echo ok", "if 1==2 (echo %ALICE_TOOL_PATH%)",
    r'echo "%ALICE_TOOL_PATH:\=/%"', "echo ^%ALICE_TOOL_PATH%", 'echo ^"%ALICE_TOOL_PATH%^"',
    'echo "a ^"%ALICE_TOOL_PATH% b"', "call echo %ALICE_TOOL_PATH%", 'cmd /c "echo ""$ALICE_TOOL_PATH"""',
    "cmd /c echo $ALICE_TOOL_PATH", """for /f "delims=" %i in ('"echo" "$ALICE_TOOL_PATH"') do @echo %i"""])
def test_the_percent_form_never_runs_a_value_either(show, command, path):
    show(command, path)
    assert not (show.work / "pwned").exists()


@on_windows
def test_a_batch_file_gets_the_path_safely(show):
    (show.work / "lint.cmd").write_text("@echo off\necho got %*\ncall echo again %*\n", encoding="utf-8")
    assert '"a b&c.py"' in show(r'.\lint.cmd "$ALICE_TOOL_PATH"', "a b&c.py").stdout
    for path in HOSTILE:
        show(r'.\lint.cmd "$ALICE_TOOL_PATH"', path)
        assert not (show.work / "pwned").exists(), path


@on_windows
@pytest.mark.parametrize("path", HOSTILE)
def test_text_that_is_read_again_never_runs_a_value(show, path):
    """cmd.exe reads these twice: in the child of a pipe, in a batch file's %*, or after a part that drops the quotes."""
    (show.work / "s.cmd").write_text("@echo off\necho got %*\necho %* | more\n", encoding="utf-8")
    for command in ('echo {^"path^": ^"$ALICE_TOOL_PATH^"} | more', 'echo ^"%ALICE_TOOL_PATH%^" | more',
                    'echo ^^"$ALICE_TOOL_PATH" | more', r'.\s.cmd ^"$ALICE_TOOL_PATH^"', r'.\s.cmd "$ALICE_TOOL_PATH"',
                    'for %i in ("$ALICE_TOOL_PATH") do echo %~i | more', 'set "F=$ALICE_TOOL_PATH" && echo %F% | more',
                    'start /b "" "s.cmd" "$ALICE_TOOL_PATH"', 'start/b "" "s.cmd" "$ALICE_TOOL_PATH"',
                    'echo %STRAY:~0,4% "$ALICE_TOOL_PATH"', r'echo "{\"p\": \"%ALICE_TOOL_PATH%\"}" | more',
                    'echo %PROG% "$ALICE_TOOL_PATH"', 'echo %PROG:"=% "$ALICE_TOOL_PATH"',
                    'echo "%PROG:"=%" "%ALICE_TOOL_PATH%"', 'echo %PROG:*"=% "$ALICE_TOOL_PATH"'):
        with pytest.MonkeyPatch.context() as mp:
            mp.setenv("PROG", 'C:\\x"')  # a stray quote in a variable of the user's
            mp.setenv("STRAY", '"C:\\x y"')
            show(command, path)
        assert not (show.work / "pwned").exists(), command


@on_windows
def test_a_folder_at_the_end_does_not_swallow_the_next_argument(show):
    for ref in ('"$ALICE_TOOL_PATH"', "$ALICE_TOOL_PATH"):
        for path in ("C:\\", "C:\\my dir\\"):
            assert args_of(show(f"SHOW {ref} --fix", path)) == [path, "--fix"]


@on_windows
def test_a_guard_hook_can_not_be_switched_off_by_what_it_checks(show):
    """Otherwise a harmless looking %PATH% or a very long tail in a command would get the rest past the check."""
    for tail in (" & echo %PATH%", " #" + "a" * 9000, " #" + "a" * 8100, " %ALICE_TOOL_PATH_ARG%", " \U0001f600" * 4200, "\0"):
        r = show('SHOW "$ALICE_TOOL_PATH"', "rm -rf x" + tail, "PreToolUse")
        assert r.refused and r.blocked and "could not check this call" in hk.feedback([r])
        assert not show('SHOW "$ALICE_TOOL_PATH"', "rm -rf x" + tail).blocked  # PostToolUse: nothing left to stop


@on_windows
def test_a_guard_behind_a_batch_file_is_not_switched_off_either(show):
    """`call` in the batch file puts %1 in the value, with its quotes, and then runs nothing and reports no error."""
    (show.work / "guard.cmd").write_text('@echo off\ncall "%PYEXE%" "%~dp0guard.py" "%~1"\nexit /b %errorlevel%\n', "utf-8")
    (show.work / "guard.py").write_text("import sys\nsys.exit(2 if 'rm -rf' in sys.argv[1] else 0)\n", "utf-8")
    with pytest.MonkeyPatch.context() as mp:
        mp.setenv("PYEXE", sys.executable)
        for tail in ("", " %1& echo b", " %*" * 5 + "a" * 2500, " %1" * 4 + "a" * 2500, " %~1&", " #" + "^" * 6000):
            assert show(r'.\guard.cmd "$ALICE_TOOL_PATH"', "rm -rf x" + tail, "PreToolUse").blocked, tail[:20]
        assert show(r'.\guard.cmd "$ALICE_TOOL_PATH"', "https://x.dev/a%20b", "PreToolUse").code == 0


@on_windows
def test_the_percent_form_keeps_working(show):
    assert args_of(show('SHOW "%ALICE_TOOL_PATH%"', "C:/x/a b.py")) == ["C:/x/a b.py"]
    assert show("echo %alice_tool_path%", "a.py").stdout == "a.py"
    assert show(r'echo "%ALICE_TOOL_PATH:\=/%"', r"C:\x\a b.py").stdout == '"C:/x/a b.py"'
    # A command with quotes in it: readable in the line, exact in the environment.
    r = show('SHOW "%ALICE_TOOL_PATH%"', 'git commit -m "fix it"')
    assert json.loads(r.stdout) == [["git commit -m 'fix it'"], 'git commit -m "fix it"']


@on_windows
def test_a_refused_value_says_why_and_can_block(show):
    path = "%CMDCMDLINE:~-1%&echo x>pwned&"
    r = show('echo "$ALICE_TOOL_PATH"', path)
    assert r.failed and r.refused and not r.blocked and "could not be run: ALICE_TOOL_PATH holds %CMDCMDLINE%" in r.stderr
    assert show('echo "$ALICE_TOOL_PATH"', path, "PreToolUse", on_failure="block").blocked


# ------------------------------------------------------------------------------------------------ the text for cmd.exe
def cmd(command: str, path: str = "a b.py", **more: str) -> str:
    env = {"ALICE_EVENT": "Stop", "ALICE_TOOL": "", "ALICE_TOOL_PATH": path, "ALICE_CWD": "C:\\w", "PATH": "x", **more}
    return for_cmd(command, env)[0]


def test_the_value_itself_is_never_in_the_command():
    for path in HOSTILE:
        for command in ('x "$ALICE_TOOL_PATH"', "x %ALICE_TOOL_PATH%"):
            try:
                out = cmd(command, path)
            except ValueError:
                continue
            assert out in ('x "%ALICE_TOOL_PATH%"', 'x "%ALICE_TOOL_PATH_ARG%"')


def test_a_command_without_our_names_is_untouched():
    for command in ('pytest -q -x || (echo broken! 1>&2 && exit 2)', 'echo ^"%PATH%^" $HOME "$ALICE" %ALICE_X%',
                    "$env:ALICE_TOOL_PATH", "echo %PATH%ALICE_TOOL_PATH%"):
        assert cmd(command, "a & b") == command


def test_quotes_are_added_only_where_they_are_needed():
    assert cmd("x $ALICE_TOOL_PATH", "C:/a/b.py") == "x %ALICE_TOOL_PATH%"
    assert cmd("x $ALICE_TOOL_PATH") == 'x "%ALICE_TOOL_PATH%"'
    assert cmd('x "^$ALICE_TOOL_PATH"') == 'x "^%ALICE_TOOL_PATH%"'
    # Between ^" and ^" or \" and \" the quotes belong to the text: more of them would break a JSON argument.
    assert cmd('x {^"p^": ^"$ALICE_TOOL_PATH^"}') == 'x {^"p^": ^"%ALICE_TOOL_PATH%^"}'
    assert cmd(r'x "{\"p\": \"%ALICE_TOOL_PATH%\"}"') == r'x "{\"p\": \"%ALICE_TOOL_PATH%\"}"'
    # Only the part that is used decides: the extension needs no quotes.
    assert cmd("if %ALICE_TOOL_PATH:~-3%==.py x") == "if %ALICE_TOOL_PATH:~-3%==.py x"
    assert cmd("x %ALICE_TOOL_PATH:~0,3%") == 'x "%ALICE_TOOL_PATH:~0,3%"'
    assert cmd("x ^%ALICE_TOOL_PATH% ^$ALICE_TOOL_PATH") == 'x "%ALICE_TOOL_PATH%" ^$ALICE_TOOL_PATH'
    assert cmd("x [$ALICE_TOOL] %ALICE_TOOL%") == "x [] %ALICE_TOOL%"


def test_another_shell_keeps_its_own_dollar():
    """bash expands $NAME itself, safely. Writing the value there would run a file named `$(calc).py`."""
    for command in ("bash -c 'ruff \"$ALICE_TOOL_PATH\"'", 'bash -lc "ruff $ALICE_TOOL_PATH"',
                    'bash "-c" "ruff $ALICE_TOOL_PATH"', '"C:/Git/bin/bash.exe" -c "ruff $ALICE_TOOL_PATH"',
                    "echo ruff $ALICE_TOOL_PATH | sh", "wsl ruff $ALICE_TOOL_PATH", "ssh host ls $ALICE_TOOL_PATH",
                    'powershell -Command "ruff $ALICE_TOOL_PATH"', 'pwsh -NoProfile -c "ruff $ALICE_TOOL_PATH"',
                    "sh bash -c $ALICE_TOOL_PATH", '"%SHELL%" -c "ruff $ALICE_TOOL_PATH"',
                    'bash +e -c "ruff $ALICE_TOOL_PATH"', "bash '-c' 'ruff $ALICE_TOOL_PATH'",
                    'bash %OPTS% -c "ruff $ALICE_TOOL_PATH"', 'docker exec x ash -c "ruff $ALICE_TOOL_PATH"',
                    'bash -o pipefail -c "ruff $ALICE_TOOL_PATH"',
                    'bash -O extglob -c "ruff $ALICE_TOOL_PATH"', "bash --rcfile x -c 'ruff $ALICE_TOOL_PATH'",
                    """powershell -Command "'{0}' -f $ALICE_TOOL_PATH" """,
                    "powershell -NoProfile echo -f $ALICE_TOOL_PATH", "bash a.sh | bash -c 'x $ALICE_TOOL_PATH'"):
        assert cmd(command, "$(calc).py") == command


def test_a_script_of_another_shell_gets_the_path():
    for start in ("bash check.sh", "bash -x ./check.sh", 'bash "my check.sh"', "powershell -NoProfile -ExecutionPolicy Bypass -File check.ps1",
                  "pwsh -f check.ps1", "./check.sh", "python bash.py"):
        assert cmd(f'{start} "$ALICE_TOOL_PATH"') == f'{start} "%ALICE_TOOL_PATH%"'


def test_values_that_could_be_expanded_or_split_again_are_refused():
    for path in ("%PATH%", "a%path:~0,1%b", "!PATH!", "%%CMDCMDLINE%", "50%PATH"):
        with pytest.raises(ValueError, match="stdin"):
            cmd('x "$ALICE_TOOL_PATH"', path)
    for command in ('cmd /c "x ""$ALICE_TOOL_PATH"""', 'start "" x "$ALICE_TOOL_PATH"', "%ComSpec% /c x $ALICE_TOOL_PATH",
                    "for /f %i in ('x \"$ALICE_TOOL_PATH\"') do y"):
        with pytest.raises(ValueError, match="stdin"):
            cmd(command, "R&D.py")
        assert "%ALICE_TOOL_PATH%" in cmd(command, "a b.py")


def test_inside_a_longer_text_only_harmless_values_go_in():
    """It may be code for a program whose rules nobody knows here (npx, git aliases and docker all run it in a shell)."""
    for command in ('npx -c "lint $ALICE_TOOL_PATH"', 'git -c alias.x="!ruff $ALICE_TOOL_PATH" x',
                    'git -c alias.x="!ruff ""$ALICE_TOOL_PATH""" x', 'git -c alias.x="!ruff "$ALICE_TOOL_PATH" #" x',
                    'bash retry.sh "ruff "$ALICE_TOOL_PATH" --fix"', "bash many.sh \"don't\" 'ruff $ALICE_TOOL_PATH'",
                    r'git -c alias.x="!echo \"my dir\"/$ALICE_TOOL_PATH" x', r'bash retry.sh "echo \"a b\"$ALICE_TOOL_PATH"',
                    """python -c "open('$ALICE_TOOL_PATH')" """, "bash retry.sh 'ruff \"$ALICE_TOOL_PATH\"'"):
        assert "%ALICE_TOOL_PATH%" in cmd(command, "C:/x/çğ a b.py")
        for path in ("a&b", "$(calc).py", "`calc`", "a;b", "it's", "a(b)", 'a"b', "a|b"):
            with pytest.raises(ValueError, match="stdin"):
                cmd(command, path)
    # An argument of its own, and a plain echo, take any name.
    for command in ('x --file="$ALICE_TOOL_PATH"', 'x "$ALICE_CWD\\$ALICE_TOOL_PATH"', 'echo "done: $ALICE_TOOL_PATH">>log',
                    'python -c "print(1)" "$ALICE_TOOL_PATH"', 'if exist "$ALICE_TOOL_PATH" (x "$ALICE_TOOL_PATH")'):
        assert "%ALICE_TOOL_PATH%" in cmd(command, "R&D $(x) it's.py")


def test_words_that_only_look_like_cmd_or_start_do_not_matter():
    for command in ('npm start -- "$ALICE_TOOL_PATH"', 'pytest tests/cmd "$ALICE_TOOL_PATH"', 'x "$ALICE_TOOL_PATH" --set a'):
        assert "%ALICE_TOOL_PATH%" in cmd(command, "R&D.py")


def test_a_name_with_a_turkish_letter_is_not_ours():
    assert cmd("echo %ALİCE_TOOL_PATH%") == "echo %ALİCE_TOOL_PATH%"


def test_a_slice_counts_like_cmd_does():
    """An emoji is two characters for cmd.exe: counted as one, `&pw` looked like `pw` and got no quotes."""
    for ref, path in (("%ALICE_TOOL_PATH:~2%", "\U0001f600&pw"), ("%ALICE_TOOL_PATH:~3%", "\U0001f600\U0001f600&pw.bat"),
                      ("%ALICE_TOOL_PATH:~0,-5%", "a&p\U00020000\U00020000.")):
        assert cmd(f"echo {ref}", path) == f'echo "{ref}"'


def test_a_name_used_twice_keeps_both_texts():
    env = {"ALICE_TOOL_PATH": 'say "hi"\\', "PATH": "x"}
    out, extra = for_cmd('x "$ALICE_TOOL_PATH" "$ALICE_TOOL_PATH/x"', env)
    assert out == 'x "%ALICE_TOOL_PATH_ARG%" "%ALICE_TOOL_PATH_ARG2%/x"'
    assert extra == {"ALICE_TOOL_PATH_ARG": "say 'hi'\\\\", "ALICE_TOOL_PATH_ARG2": "say 'hi'\\"}


def test_a_long_variable_of_the_user_counts_too():
    assert cmd("set P=%PATH% & x $ALICE_TOOL_PATH", "a.py", PATH="p" * 7500)
    with pytest.raises(ValueError, match="too long"):
        cmd("set P=%PATH% & x $ALICE_TOOL_PATH", "a" * 2000, PATH="p" * 6500)


@on_windows
def test_a_path_with_a_space_works_in_if_and_for(show):
    for command in ('for %i in ("%ALICE_TOOL_PATH%") do @if "%~xi"==".py" echo ok',
                    'if "%ALICE_TOOL_PATH:~-3%"==".py" (echo ok) else (echo no ^& gone)',
                    'for %i in ("%ALICE_TOOL_PATH%") do @if /i %~xi==.PY echo ok',
                    'if %ALICE_TOOL_PATH:~-3%==.py echo ok', '(set "X=1") & if not exist "%ALICE_TOOL_PATH%" echo ok'):
        assert show(command, "C:/my dir/a.py").stdout == "ok", command
