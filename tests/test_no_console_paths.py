"""No ALICE code starts a process around the Windows no-console guard (#992, #1073).

`alice.winconsole` wraps `_winapi.CreateProcess`, which subprocess, asyncio and multiprocessing all call, so a console
program ALICE starts never opens a window of its own. These are the ways around it, kept out of the code:

* os.system / os.spawn* / os.exec* / os.posix_spawn: the C runtime calls CreateProcess itself, unwrapped.
* CreateProcess* through ctypes: likewise.
* CREATE_NEW_CONSOLE: an explicit request for a visible console, which the guard leaves alone.
* A Python script run by file path without importing alice: the guard is installed by `import alice`.
* Code that isn't ALICE's own (a snippet, pip, ruff, pytest) started with the core's interpreter, which is pythonw.exe:
  a GUI program gets no console, so it can't share a hidden one, and each console program it starts opens a visible
  window (#1073). Such code starts with `runtime.console_python()` instead.

The vendored beyin engine (alice/beyin/upstream) is another project's code and runs in its own processes.
"""

from __future__ import annotations

import ast
import sys
from pathlib import Path

import alice

ROOT = Path(alice.__file__).parent
SKIP = (ROOT / "beyin" / "upstream",)
GUARD = ROOT / "winconsole.py"
CREATE_NEW_CONSOLE = 0x00000010
UNWRAPPED = {"system", "spawnl", "spawnle", "spawnlp", "spawnlpe", "spawnv", "spawnve", "spawnvp", "spawnvpe",
             "execl", "execle", "execlp", "execlpe", "execv", "execve", "execvp", "execvpe", "posix_spawn",
             "posix_spawnp"}


def _sources() -> list[Path]:
    return sorted(p for p in ROOT.rglob("*.py") if p != GUARD and not any(p.is_relative_to(s) for s in SKIP))


def _ints(node: ast.AST) -> list[int]:
    return [n.value for n in ast.walk(node) if isinstance(n, ast.Constant) and isinstance(n.value, int)
            and not isinstance(n.value, bool)]


def _offenders() -> list[str]:
    out = []
    for path in _sources():
        tree = ast.parse(path.read_text(encoding="utf-8"), str(path))
        rel = path.relative_to(ROOT.parent).as_posix()
        for node in ast.walk(tree):
            where = f"{rel}:{getattr(node, 'lineno', 0)}"
            if (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
                    and isinstance(node.func.value, ast.Name) and node.func.value.id == "os"
                    and node.func.attr in UNWRAPPED):
                out.append(f"{where} os.{node.func.attr}")
            elif isinstance(node, ast.Attribute) and node.attr.startswith("CreateProcess"):
                out.append(f"{where} {node.attr}")
            elif isinstance(node, (ast.Attribute, ast.Name)) and "CREATE_NEW_CONSOLE" in (
                    node.attr if isinstance(node, ast.Attribute) else node.id):
                out.append(f"{where} CREATE_NEW_CONSOLE")
            elif isinstance(node, ast.keyword) and node.arg == "creationflags":
                if any(v & CREATE_NEW_CONSOLE for v in _ints(node.value)):
                    out.append(f"{where} creationflags with CREATE_NEW_CONSOLE")
            elif (isinstance(node, ast.Assign) and any(isinstance(t, ast.Subscript) and isinstance(t.slice, ast.Constant)
                                                        and t.slice.value == "creationflags" for t in node.targets)):
                if any(v & CREATE_NEW_CONSOLE for v in _ints(node.value)):
                    out.append(f"{where} creationflags with CREATE_NEW_CONSOLE")
    return out


def _is_interpreter(node: ast.AST) -> bool:
    """`sys.executable` or `runtime.python()`, bare or in str() / Path(): the core's own, possibly pythonw.exe."""
    if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id in ("str", "Path") and node.args:
        node = node.args[0]
    if isinstance(node, ast.Attribute) and node.attr == "executable" and isinstance(node.value, ast.Name):
        return node.value.id == "sys"
    return (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr == "python"
            and isinstance(node.func.value, ast.Name) and node.func.value.id == "runtime")


def _runs_alice(elts: list[ast.expr]) -> bool:
    """`[python, "-m", "alice..."]`: ALICE's own code, which installs the guard for whatever it starts."""
    return (len(elts) > 2 and isinstance(elts[1], ast.Constant) and elts[1].value == "-m"
            and isinstance(elts[2], ast.Constant) and isinstance(elts[2].value, str)
            and (elts[2].value == "alice" or elts[2].value.startswith("alice.")))


def _foreign_code_under_pythonw() -> list[str]:
    out = []
    for path in _sources():
        tree = ast.parse(path.read_text(encoding="utf-8"), str(path))
        rel = path.relative_to(ROOT.parent).as_posix()
        for node in ast.walk(tree):
            if (isinstance(node, ast.List) and node.elts and _is_interpreter(node.elts[0])
                    and not _runs_alice(node.elts)):
                out.append(f"{rel}:{node.lineno}")
    return out


def test_no_process_start_goes_around_the_guard():
    assert _offenders() == []


def test_code_that_isnt_alices_runs_under_console_python():
    # #1073: `pythonw -X utf8 -` ran a task's snippet; the python.exe and node.exe it started opened visible windows.
    assert _foreign_code_under_pythonw() == []


def test_the_interpreter_scan_tells_alice_from_other_code(tmp_path, monkeypatch):
    bad = tmp_path / "alice"
    bad.mkdir()
    (bad / "m.py").write_text(
        "import subprocess, sys\nfrom alice import runtime\n"
        "subprocess.run([sys.executable, '-m', 'pip', 'install', 'x'])\n"
        "subprocess.run([str(runtime.python()), '-X', 'utf8', '-'])\n"
        "subprocess.run([sys.executable])\n"
        "subprocess.run([sys.executable, '-m', 'alice', 'app'])\n"  # ALICE itself: fine
        "subprocess.run([str(sys.executable), '-m', 'alice.tools.browser_bridge'])\n"  # fine
        "subprocess.run([str(runtime.console_python()), '-m', 'pip'])\n",  # fine
        encoding="utf-8")
    me = sys.modules[__name__]
    monkeypatch.setattr(me, "ROOT", bad)
    monkeypatch.setattr(me, "SKIP", ())
    assert [o.rsplit(":", 1)[1] for o in me._foreign_code_under_pythonw()] == ["3", "4", "5"]


def test_the_scan_catches_each_way_around(tmp_path, monkeypatch):
    bad = tmp_path / "alice"
    bad.mkdir()
    (bad / "m.py").write_text(
        "import os, subprocess, ctypes\n"
        "os.system('cmd')\n"
        "os.spawnv(0, 'x', [])\n"
        "ctypes.windll.kernel32.CreateProcessW(None)\n"
        "subprocess.Popen(['x'], creationflags=subprocess.CREATE_NEW_CONSOLE)\n"
        "subprocess.Popen(['x'], creationflags=0x00000010 | 0x200)\n"
        "kw = {}\nkw['creationflags'] = 0x10\n"
        "subprocess.Popen(['x'], creationflags=0x08000000 | 0x00000200)\n",  # hidden: fine
        encoding="utf-8")
    me = sys.modules[__name__]
    monkeypatch.setattr(me, "ROOT", bad)
    monkeypatch.setattr(me, "SKIP", ())
    got = [o.split(" ", 1)[1] for o in me._offenders()]
    assert got.count("creationflags with CREATE_NEW_CONSOLE") == 2
    assert {"os.system", "os.spawnv", "CreateProcessW", "CREATE_NEW_CONSOLE"} <= set(got)
    assert len(got) == 6


def test_the_workflow_host_starts_no_process():
    # The workflow host runs as `python -I -S host.py`: alice is not imported there, so the guard is not either.
    # It must not start processes of its own.
    tree = ast.parse((ROOT / "workflow" / "host.py").read_text(encoding="utf-8"))
    names = {a.name.split(".")[0] for n in ast.walk(tree) if isinstance(n, (ast.Import, ast.ImportFrom))
             for a in n.names} | {n.module.split(".")[0] for n in ast.walk(tree)
                                  if isinstance(n, ast.ImportFrom) and n.module}
    assert not names & {"subprocess", "multiprocessing", "asyncio", "_winapi", "ctypes"}
