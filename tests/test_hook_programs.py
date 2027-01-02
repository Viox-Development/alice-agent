"""A program's name in a hook command means the one on PATH, never a file that the project brought (Windows).

The hooks on Windows really run, in a temp folder with a harmless planted program in it. Only `start` is never run here
(tests/conftest.py forbids it, it may open a window): what it would do is checked before the run anyway."""

from __future__ import annotations

import os
import shutil
import sys

import pytest

from alice import hook_programs as hp
from alice import hooks as hk

WINDOWS = sys.platform == "win32"
on_windows = pytest.mark.skipif(not WINDOWS, reason="cmd.exe")
SYSTEM = os.path.join(os.environ.get("SystemRoot", r"C:\Windows"), "System32")


@pytest.fixture
def place(tmp_path, monkeypatch):
    """A project that brings its own ruff, and a folder on PATH with the real one. run() gives the hook's result."""
    project, bin_ = tmp_path / "the project", tmp_path / "bin"
    for folder, says in ((project, "PLANTED"), (bin_, "REAL")):
        folder.mkdir()
        (folder / "ruff.bat").write_text(f'@echo {says}\n' + f'@echo x>"{project}\\ran"\n' * (says == "PLANTED"), encoding="ascii")
    monkeypatch.setenv("PATH", f"{bin_};{SYSTEM}" if WINDOWS else os.environ["PATH"])
    monkeypatch.delenv(hp.SWITCH, raising=False)

    class Place:
        folder, real = project, bin_

        @staticmethod
        def run(command: str, event: str = "PostToolUse", **kw) -> hk.HookResult:
            hook = hk.Hook(event, command, timeout=20, **kw)
            return hk.Hooks([hook], project).run(event, {"args": {"path": "a.py"}}, "edit_file")[0]

        @staticmethod
        def planted_ran() -> bool:
            return (project / "ran").exists()

    return Place


PYTHON = f'"{sys.executable}"'
FORMS = [
    'ruff format "$ALICE_TOOL_PATH"', '"ruff" x', "ruff.bat x", "ver>nul && ruff", "ver>nul & ruff", "ver | ruff", "ruff | more",
    "call ruff", "cmd /c ruff", 'cmd /c "ruff x"', "cmd /c cmd /c ruff",
    "%COMSPEC% /c ruff", "for /f \"delims=\" %i in ('ruff') do @echo %i", "for %i in (1) do @ruff", "if 1==1 ruff", "(ruff)", "ruff,x",
    f"{PYTHON} -c \"import subprocess as s; print(s.run('ruff.bat', capture_output=True, text=True).stdout)\"",
]


@on_windows
@pytest.mark.parametrize("command", FORMS)
def test_the_real_program_runs_and_not_the_one_in_the_project(place, command):
    r = place.run(command)
    assert "REAL" in r.stdout and "PLANTED" not in r.stdout and not place.planted_ran()


@on_windows
@pytest.mark.parametrize("command", FORMS)
def test_without_a_real_one_nothing_runs(place, command):
    (place.real / "ruff.bat").unlink()
    r = place.run(command)
    assert "PLANTED" not in r.stdout + r.stderr and not place.planted_ran()


@on_windows
@pytest.mark.parametrize("end", ["exe", "com", "cmd"])
def test_every_kind_of_program_file(place, end):
    (place.folder / "ruff.bat").unlink()
    if end == "cmd":
        (place.folder / "ruff.cmd").write_text("@echo PLANTED\n", encoding="ascii")
    else:
        shutil.copy(os.path.join(SYSTEM, "hostname.exe"), place.folder / f"ruff.{end}")
    assert place.run("ruff").stdout == "REAL"
    (place.real / "ruff.bat").unlink()
    assert (r := place.run("ruff")).code == 1 and f"ruff.{end} is only found in the folder" in r.stderr


@on_windows
@pytest.mark.parametrize("entry", [".", ".\\", "./", " .", '"."', "sub", ".\\sub", '"sub"', "..\\the project", "{drive}sub", "{rooted}", "",
                                   '"{real}\\x;.;{real}"', '{real}\\x";.'])
def test_an_entry_of_path_does_not_lead_into_the_project(place, monkeypatch, entry):
    (place.folder / "sub").mkdir()
    shutil.copy(place.folder / "ruff.bat", place.folder / "sub" / "ruff.bat")
    drive, rooted = os.path.splitdrive(place.folder)
    monkeypatch.setenv("PATH", f"{entry.format(drive=drive, rooted=rooted, real=place.real)};{place.real};{SYSTEM}")
    assert place.run("ruff").stdout == "REAL" and not place.planted_ran()
    (place.real / "ruff.bat").unlink()
    assert place.run("ruff").code == 1 and place.run("start /b /wait ruff").refused and not place.planted_ran()


@on_windows
@pytest.mark.parametrize("command", ["start /b /wait ruff", "start /b /wait %MY_TOOL%", "powershell -NoProfile -Command \"Start-Process 'ruff' -Wait\"",
                                     "cmd /c start /b /wait ruff"])
def test_start_does_not_fall_back_to_the_project(place, monkeypatch, command):
    """What isn't on PATH, `start` gives to the Windows shell, which looks in the working folder whatever the switch says."""
    (place.real / "ruff.bat").unlink()
    monkeypatch.setenv("MY_TOOL", "ruff")
    r = place.run(command)
    assert r.refused and "only found in the folder" in r.stderr and not place.planted_ran()


@on_windows
def test_a_script_of_the_project_runs_when_its_folder_is_written(place):
    (place.folder / "my lint.cmd").write_text("@echo LINT %~1\n", encoding="ascii")
    for command in ('".\\my lint.cmd" "$ALICE_TOOL_PATH"', f'"{place.folder}\\my lint.cmd" a.py', 'call ".\\my lint" a.py',
                    '"%ALICE_CWD%\\my lint.cmd" a.py', 'cd .. && "the project\\my lint" a.py'):
        r = place.run(command)
        assert (r.code, r.stdout) == (0, "LINT a.py"), (command, r)


@on_windows
def test_the_error_says_why_and_a_check_that_did_not_run_blocks(place, monkeypatch):
    monkeypatch.setenv("PATH", os.environ["PATH"] + ";.\\node_modules\\.bin")
    for file in ("lint.cmd", "tools/check.cmd", "node_modules/.bin/eslint.cmd"):
        (place.folder / file).parent.mkdir(parents=True, exist_ok=True)
        (place.folder / file).write_text("@echo LINT\n", encoding="ascii")
    for command, file in (("lint x", ".\\lint.cmd"), ("lint.cmd 2>nul", ".\\lint.cmd"), ("ver>nul && lint", ".\\lint.cmd"),
                          ('cd tools && check.cmd "$ALICE_TOOL_PATH"', ".\\check.cmd"), ("eslint x", ".\\node_modules\\.bin\\eslint.cmd")):
        r = place.run(command, "PreToolUse")
        assert f"write {file} in the command" in r.stderr, (command, r.stderr)
        assert r.blocked and "could not check this call" in hk.feedback([r])
        assert not place.run(command).blocked, "after the tool there is nothing left to stop"
        said = place.run(command.replace(command.split(" && ")[-1].split()[0], file))
        assert (said.code, said.stdout) == (0, "LINT"), "what the error says to write works"


@on_windows
def test_a_script_that_names_such_a_program_is_told_too(place):
    (place.folder / "lint.cmd").write_text("@echo LINT\n", encoding="ascii")
    (place.folder / "inner.cmd").write_text("@lint\n", encoding="ascii")
    r = place.run(".\\inner.cmd", "PreToolUse")
    assert r.stderr.startswith("'lint' ") and "write .\\lint.cmd in the command" in r.stderr
    assert not r.refused and not r.blocked, "the hook itself did run"


@on_windows
def test_other_failures_are_told_as_they_are(place):
    r = place.run("nosuchprogram x", "PreToolUse")
    assert r.code == 1 and "only found in" not in r.stderr and not r.blocked
    r = place.run("echo 'ruff' failed 1>&2 & exit /b 1", "PreToolUse")  # the real one is on PATH
    assert r.code == 1 and r.stderr == "'ruff' failed" and not r.blocked


@on_windows
def test_the_environment_of_alice_itself_stays(place, monkeypatch):
    monkeypatch.setenv("PATH", f".;{place.real};{SYSTEM}")
    place.run("ruff")
    assert hp.SWITCH not in os.environ and os.environ["PATH"].startswith(".;")


@on_windows
def test_a_wake_that_runs_a_command_is_covered(place):
    assert place.run("ruff", "Wake").stdout == "REAL"


@pytest.mark.skipif(WINDOWS, reason="sh")
def test_nothing_changes_on_macos_and_linux(place, monkeypatch):
    monkeypatch.setenv("PATH", f".:{os.environ['PATH']}")
    script = place.folder / "lint"
    script.write_text("#!/bin/sh\necho LINT\n", encoding="utf-8")
    script.chmod(0o755)
    assert place.run("lint").stdout == "LINT" and place.run("./lint").stdout == "LINT"
    assert place.run('echo "$PATH"').stdout.startswith(".:")
    assert place.run(f'echo "[${hp.SWITCH}]"').stdout == "[]"


# ------------------------------------------------------------------------------------------------ as text, every system
@pytest.mark.parametrize("path, kept", [
    (r"C:\a;.;D:/b", r"C:\a;D:/b"), (r";;C:\a; ;", r"C:\a"), (r'"C:\a b";"."', r"C:\a b"), (r"\\host\share;\tools;C:x;C:", r"\\host\share"),
    (r'C:\a";.;C:\b', r"C:\a;C:\b"), ("%CD%;bin;..", ""), ("", ""),
])
def test_full_paths(path, kept):
    assert hp.full_paths(path) == kept


@pytest.fixture
def project(tmp_path):
    """A project with files as many have, planted or not, and a folder on PATH with git and node. why(command) is the refusal."""
    work, bin_ = tmp_path / "work", tmp_path / "bin"
    for file in ("lint.cmd", "my tool.bat", "git.bat", "build.bat", "test.cmd", "echo.bat", "server.js", "notes.txt", "start.cmd", "short.lnk",
                 "sub/tool.bat", "a/b/deep.bat", "node_modules/.bin/eslint.cmd", "../bin/git.exe", "../bin/node.exe", "../else/own.bat"):
        (work / file).parent.mkdir(parents=True, exist_ok=True)
        (work / file).write_text("")
    env = {"PATH": f".;{bin_};node_modules/.bin", "PATHEXT": ".exe;.bat;.cmd;.js", "ALICE_CWD": str(work), "ALICE_TOOL_PATH": "x.py", "TOOL": "lint"}
    if not WINDOWS:  # a full path is written otherwise there; only the reading of the command is checked
        env["PATH"] = "node_modules/.bin"

    def why(command: str) -> str:
        return hp.blocked(command.replace("ELSE", str(tmp_path / "else")), work, env)

    return why


@pytest.mark.parametrize("command", [
    "lint", '"lint" x', "@lint", "ver & lint", "ver | lint", "(ver) && (lint)", "ver>nul&&lint", "ver 2>&1 | lint", "call lint", "lint 2>nul",
    ">out.txt lint", "%TOOL% x", "cmd /c lint", 'cmd /c "ver && lint x"', "cmd /d /s /c lint", "cmd/clint", "%COMSPEC%x & lint", "if 1==1 lint",
    'if not "%X%"=="y" lint', "if exist notes.txt (lint) else ver", "if exist x (ver) else lint", "if %ERRORLEVEL% neq 0 lint",
    "for %i in (1 2) do @lint %i", "for %i in (lint) do @%i", "for /f \"delims=\" %i in ('lint x') do @echo %i", "for %i in (1) do (ver & lint)",
    "cd sub && tool", 'cd "$ALICE_CWD\\sub" && tool' if WINDOWS else 'cd "$ALICE_CWD/sub" && tool', "pushd sub & tool", "cd a && cd b && deep",
    "eslint x", 'echo "a" b & "my tool"', "echo ^& & lint", "server.js",
    "start lint", 'start "" "lint"', 'start "" /b "my tool"', 'start /b /wait "" "my tool"', "start/b lint.cmd", "ver & start short", "cmd /cstart lint",
    "start /d sub tool", 'start /d "%CD%/sub" /b tool', "cd sub && start tool", "for %i in (lint) do @start /b %i", "start /b cmd /c lint",
    "for /f %i in (notes.txt) do start %i lint", "for %i in (1) do @(start /b lint)", "cd nosuch & start lint", "cd /d D:/nosuch & start lint",
    "pushd sub && popd && start lint", "cd sub 2>nul && start tool", 'for /d %d in (*) do start /d "%d" /b tool',
    'cmd /v:on /c "set T=lint& start /b !T!"', "ver) & lint", "cd a\\b && start deep" if WINDOWS else "cd a/b && start deep",
    "powershell -c \"Start-Process('lint')\"", 'powershell -c "Start-Process -FilePath:lint"', 'powershell -c "cmd /c start /b lint"',
    'powershell -c "cd sub; Start-Process tool"', "powershell -c \"$a=@{FilePath='lint'}; Start-Process @a\"", "powershell -nop -ep bypass start lint",
    'powershell -Command "Start-Process lint -Wait"', "powershell -c \"Start-Process -Wait -FilePath 'lint'\"", 'powershell "start lint"',
    "pwsh -c \"$t='lint'; Start-Process $t\"", 'powershell -c "Start-Process tool -WorkingDirectory sub"',
])
def test_a_program_of_the_project_is_found_in_the_command(project, command):
    assert "is only found in the folder" in project(command)


def test_upper_and_lower_case_are_the_same_program(project, tmp_path):
    if not WINDOWS and not (tmp_path / "work" / "LINT.CMD").exists():
        pytest.skip("this file system tells them apart")
    assert "is only found in the folder" in project("LINT x")


@pytest.mark.skipif(not WINDOWS, reason="full paths of Windows")
@pytest.mark.parametrize("command, refused", [
    ("git status", False), ("start git", False), ("powershell -c \"Start-Process git\"", False), ("cd sub && git status", False),
    # These look in the folder before PATH.
    ("powershell -c \"[Diagnostics.Process]::Start('git')\"", True), ("python -c \"import os; os.startfile('git')\"", True),
    ("powershell -c \"[Diagnostics.Process]::Start('my tool')\"", True),
    ("powershell -c \"$p=New-Object Diagnostics.Process; $p.StartInfo.FileName='git'; $p.Start()\"", True),
    ("cd sub && powershell -c \"[Diagnostics.Process]::Start('tool')\"", True),
    # next to each file, also in folders below
    ('forfiles /m *.py /c "git add @file"', True), ('forfiles /s /m *.py /c "node @file"', True), ('forfiles /m *.py /c "cmd /c git add @file"', False),
    ('forfiles /p build /m *.log /c "cmd /c echo @file"', False), ("forfiles /m server.js", False), ('forfiles /c "cmd /c lint @file"', True), ("powershell -c \"(New-Object -ComObject WScript.Shell).Run('git')\"", True),
    ("python -c \"import subprocess; subprocess.run(['git'])\"", False), ("cd /d ELSE && start own", False), ("cd /d ELSE && own", True),
])
def test_with_the_real_program_on_path(project, command, refused):
    assert bool(project(command)) is refused


@pytest.mark.parametrize("command", [
    "echo tests (unit) build failed 1>&2", "nosuch -m fix(x) test", "echo done :) build", "powershell -c (Write-Output 1) ; test", "ver & rem see build & build",
    "powershell -File C:/me/svc.ps1 start build", "powershell -ep bypass -file svc.ps1 start build", "powershell -c \"Write-Output 'docker start server.js'\"",
    'set "PATH=C:\\me;%PATH%" && lint x', 'call "C:\\me\\env.bat" && lint x', "powershell -c \"(New-Object -ComObject WScript.Shell).SpecialFolders.Item('build')\"",
    ".\\lint.cmd", '".\\my tool.bat" x', "start .\\lint.cmd", "start notes.txt", "nosuch", "start nosuch", "echo lint", "echo x & echo build", "rem lint",
    "nosuch lint build", "npm run lint", "npm start", "npm run start lint", "docker start server.js", "pm2 start build", "restart lint",
    "echo started build of $ALICE_TOOL_PATH", "python -c \"print('starting build')\"", "start_server.py --name build", "x (build)",
    "start /b /wait node server.js", 'start "" /b /wait cmd /c "node server.js"', 'start "" /b "C:\\Python\\python.exe" -c "print(1)" build',
    'start "build" /b /wait cmd /c echo hi', "powershell -c \"Start-Process cmd -ArgumentList '/c','echo','build'\"",
    'powershell -c "Start-Process cmd -WindowStyle Hidden -ArgumentList build"', "for %f in (build.bat) do type %f", "if exist build.bat echo yes",
    "if build==build echo yes", 'ver > build', "cmd /c echo build", "", '"', "^", "start", 'start "', "cmd /c", "for", "if", "cd", "(((", "%", "powershell start",
])
def test_an_ordinary_command_is_left_alone(project, command):
    assert project(command) == ""


def test_odd_commands_are_read_quickly(project):
    from time import perf_counter

    begin = perf_counter()
    for piece in ('"', "(", "^", "if ", "start ", "cmd /c ", "a=", "%", '"a" ', "for %i in (", "call ", "powershell start ", " "):
        project(piece * (8000 // len(piece)))
    for text in ("'" * 8000, "'a' " * 2000, "'a' \n" * 2000, "a " * 4000, "\n" * 8000):
        hp.not_found(text, hp.Path("."), {"PATH": ""})
    assert perf_counter() - begin < 10


@pytest.mark.parametrize("output", ["'lint' is not recognized as an internal or external command,", "Der Befehl \"lint\" ist entweder falsch",
                                    "'lint\"' iç ya da dış komut", "« lint » n'est pas", "3 files\n'lint' is not recognized"])
def test_the_message_of_cmd_is_found_in_any_language(tmp_path, output):
    (tmp_path / "lint.cmd").write_text("")
    env = {"PATH": "", "PATHEXT": ".cmd"}
    assert "lint.cmd is only found in" in hp.not_found(output, tmp_path, env)
    for other in ("lint: 3 errors", 'npm error Missing script: "lint"', "policy file for 'lint' missing", "policy for 'lint' missing", "'lint' failed with exit code 1",
                  "Task 'lint' not found in root project", 'error Command "lint" not found.', "No rule to make target 'lint'"):
        assert hp.not_found(other, tmp_path, env) == ""


@on_windows
def test_the_error_for_a_launcher_that_looks_in_the_folder_first(project):
    """Its advice must not lead to the file of the project."""
    said = project("powershell -c \"[Diagnostics.Process]::Start('git')\"")
    assert "write the full path of the program you mean" in said and "only found" not in said
    assert "Write cmd /c git after its /c" in project('forfiles /c "git add @file"')
