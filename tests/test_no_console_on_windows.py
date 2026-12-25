"""No console window opens for what ALICE runs, on a real Windows desktop (#1073).

ALICE's core is a pythonw.exe without a console. One is started here, it runs commands the way the core does, and every console
window that shows meanwhile is written down by `alice.consolewatch`. First a program that isn't ALICE's opens one, to see that
the watcher would notice."""

from __future__ import annotations

import json
import subprocess
import sys
import time
from pathlib import Path

import pytest

PYTHONW = Path(sys.executable).with_name("pythonw.exe")
PYTHON = Path(sys.executable).with_name("python.exe")
pytestmark = pytest.mark.skipif(sys.platform != "win32" or not PYTHONW.exists(), reason="needs a Windows desktop")

OTHERS = "import subprocess, sys; subprocess.run([sys.argv[1], '-c', 'import time; time.sleep(1.5)'])"
# Children of a snippet, of PowerShell, of a sandboxed command and of one in the background: each starts console programs itself
CORE = r"""
import json, os, sys, time
from pathlib import Path
from types import SimpleNamespace

out, here = Path(sys.argv[1]), Path(sys.argv[2])
os.environ["ALICE_HOME"] = str(here / "home")
from alice.config import init_home, load_config
from alice.tools.base import ToolContext
from alice.tools.shell import RunCommand

init_home()
here = here / "work"
here.mkdir()
SNIPPET = '''
import shutil, subprocess, sys
print("python", subprocess.run([sys.executable, "-c", "pass"]).returncode)
for name, args in (("node", ["-e", "0"]), ("npm", ["--version"]), ("git", ["--version"])):
    if exe := shutil.which(name):
        print(name, subprocess.run([exe, *args], stdout=subprocess.DEVNULL).returncode)
'''
TOOLS = "foreach ($x in 'gh','git','npm','node') { if (Get-Command $x -ErrorAction SilentlyContinue) { & $x --version | Out-Null; \"$x $LASTEXITCODE\" } }; " \
        "if (Get-Command ssh -ErrorAction SilentlyContinue) { cmd /c 'ssh -V 2>&1' | Out-Null; \"ssh $LASTEXITCODE\" }"
(here / "snippet.py").write_text(SNIPPET, encoding="utf-8")
said = {}
for name, sandbox, args in (("snippet", "off", {"python": SNIPPET}), ("command", "off", {"command": TOOLS}), ("sandboxed", "on", {"command": TOOLS}),
                            ("background", "off", {"command": f"& '{sys.argv[3]}' snippet.py; 'end'", "background": True})):
    cfg = load_config()
    cfg.agent["sandbox"] = sandbox
    ctx = ToolContext(cwd=here, config=cfg, state={"agent": SimpleNamespace(cancel=None)})
    try:
        said[name] = RunCommand().run(ctx, timeout=60, **args).text
        if name == "background":
            end = time.time() + 30
            while time.time() < end and any(p.popen.poll() is None for p in ctx.state["bg_procs"].values()):
                time.sleep(0.1)
            said[name] = " ".join(p.text() for p in ctx.state["bg_procs"].values())
    except Exception as e:
        said[name] = f"{type(e).__name__}: {e}"
out.write_text(json.dumps(said), encoding="utf-8")
"""


def test_nothing_that_alice_runs_opens_a_console_window(tmp_path):
    windows, said = tmp_path / "windows.jsonl", tmp_path / "said.json"
    rows = lambda: [json.loads(line) for line in windows.read_text(encoding="utf-8").splitlines()] if windows.exists() else []  # noqa: E731
    watcher = subprocess.Popen([str(PYTHON), "-X", "utf8", "-m", "alice.consolewatch", "--seconds", "240", "--out", str(windows)],
                               stdout=subprocess.PIPE, text=True, encoding="utf-8")
    try:
        assert "Watching" in (watcher.stdout.readline() if watcher.stdout else "")
        subprocess.run([str(PYTHONW), "-c", OTHERS, str(PYTHON)], timeout=60, check=True)
        end = time.time() + 15
        while not rows() and time.time() < end:
            time.sleep(0.2)
        before = len(rows())
        assert before, "the watcher noticed no window of a program that isn't ALICE's"
        script = tmp_path / "core.py"
        script.write_text(CORE, encoding="utf-8")
        subprocess.run([str(PYTHONW), "-X", "utf8", str(script), str(said), str(tmp_path), str(PYTHON)], timeout=200, check=True)
        time.sleep(1.5)
        got = json.loads(said.read_text(encoding="utf-8"))
        assert "python 0" in got["snippet"] and "git 0" in got["command"] and "git 0" in got["sandboxed"] and "python 0" in got["background"], got
        print(json.dumps(got, indent=1))
        assert rows()[before:] == []
    finally:
        watcher.kill()
        watcher.wait()
