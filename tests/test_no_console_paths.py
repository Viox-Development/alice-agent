"""No ALICE code starts a process around the Windows no-console guard (#992, #1073).

`alice.winconsole` wraps `_winapi.CreateProcess`, which subprocess, asyncio and multiprocessing all call, so a console
program ALICE starts never opens a window of its own. These are the ways around it, kept out of the code:

* os.system / os.spawn* / os.exec* / os.posix_spawn: the C runtime calls CreateProcess itself, unwrapped.
* CreateProcess* through ctypes: likewise.
* CREATE_NEW_CONSOLE: an explicit request for a visible console, which the guard leaves alone.
* A Python script run by file path without importing alice: the guard is installed by `import alice`.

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


def test_no_process_start_goes_around_the_guard():
    assert _offenders() == []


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
