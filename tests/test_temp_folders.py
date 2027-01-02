"""A test run leaves nothing in the temp folder and opens nothing on this computer (#1967): tests/temp_folders.py and the
parts of conftest.py that use it. The runs here are real ones, of a small test file in a temp folder of their own."""

from __future__ import annotations

import os
import re
import subprocess
import sys
import time
from pathlib import Path

import pytest

from tests import conftest, temp_folders

ROOT = Path(__file__).resolve().parents[1]
DEAD = 2**22 + 1  # no process has this number: Linux and macOS stay below it, and those of Windows are multiples of 4
MINE = temp_folders.names("alice-thing-")


def old(folder: Path, days: float = 2) -> Path:
    then = time.time() - days * temp_folders.DAY
    os.utime(folder, (then, then))
    return folder


def folder(where: Path, name: str, days: float = 2) -> Path:
    made = where / name
    made.mkdir()
    (made / "a.txt").write_text("a", encoding="utf-8")
    return old(made, days)


def link(at: Path, to: Path) -> None:
    """A link to a folder; on Windows a junction, which needs no rights."""
    if sys.platform == "win32":
        import _winapi

        _winapi.CreateJunction(str(to), str(at))
    else:
        at.symlink_to(to, target_is_directory=True)


# ---------------------------------------------------------------------------------- what a run that was killed left
def test_only_old_folders_of_runs_that_are_over_go(tmp_path):
    gone = folder(tmp_path, f"alice-thing-{DEAD}-abcd_123")
    kept = [folder(tmp_path, f"alice-thing-{DEAD}-abcd_124", days=0.9), folder(tmp_path, f"alice-thing-{os.getpid()}-abcd_123"),
            folder(tmp_path, "alice-thing-notes"), folder(tmp_path, f"my-alice-thing-{DEAD}-abcd_123"),
            folder(tmp_path, f"alice-thing-{DEAD}-abcd_123-copy"), folder(tmp_path, "something else")]
    (tmp_path / f"alice-thing-{DEAD}-abcd_125").write_text("a file", encoding="utf-8")
    old(tmp_path / f"alice-thing-{DEAD}-abcd_125")
    temp_folders.sweep(MINE, str(tmp_path))
    assert not gone.exists()
    assert all((k / "a.txt").is_file() for k in kept) and (tmp_path / f"alice-thing-{DEAD}-abcd_125").is_file()


def test_a_link_with_such_a_name_stays_and_nothing_behind_it_is_touched(tmp_path, monkeypatch):
    temp, mine = tmp_path / "temp", folder(tmp_path, "mine")
    temp.mkdir()
    link(temp / f"alice-thing-{DEAD}-abcd_123", mine)
    monkeypatch.setattr(temp_folders, "_age", lambda f: 9 * temp_folders.DAY)
    temp_folders.sweep(MINE, str(temp))
    assert not temp_folders.remove(temp / f"alice-thing-{DEAD}-abcd_123", (0,))
    assert (temp / f"alice-thing-{DEAD}-abcd_123" / "a.txt").is_file() and (mine / "a.txt").is_file()


def test_a_link_inside_goes_without_what_it_leads_to(tmp_path):
    mine, made = folder(tmp_path, "mine"), folder(tmp_path, "made")
    link(made / "there", mine)
    assert temp_folders.remove(made)
    assert not made.exists() and (mine / "a.txt").is_file()


def test_read_only_files_and_folders_go_too(tmp_path):
    made = folder(tmp_path, "made")
    (made / "b").mkdir()
    (made / "b" / "object").write_text("git keeps its files read-only", encoding="utf-8")
    (made / "b" / "object").chmod(0o400)
    (made / "b").chmod(0o500)
    assert temp_folders.remove(made)


def test_a_file_still_held_open_is_tried_again(tmp_path, monkeypatch):
    made, calls = folder(tmp_path, "made"), []
    real = temp_folders.shutil.rmtree
    monkeypatch.setattr(temp_folders.shutil, "rmtree", lambda f, **how: calls.append(f) if len(calls) < 2 else real(f, **how))
    assert temp_folders.remove(made, (0, 0, 0, 0)) and len(calls) == 2
    other = folder(tmp_path, "other")
    monkeypatch.setattr(temp_folders.shutil, "rmtree", lambda f, **how: None)
    assert not temp_folders.remove(other, (0, 0)) and other.exists()


@pytest.mark.parametrize("name, over", [
    ("alice-tests-abcd_123", True), ("alice-tests-appdata-abcd_123", True), ("alice-tests-config-abcd_123", True),
    (f"alice-tests-{DEAD}-abcd_123", True), ("alice-tests-results", False), ("alice-tests-appdata", False),
    ("alice-tests-", False), ("alice-tests-my-abcd_123", False), ("alice-tests-ABCD_123", False)])
def test_the_names_a_test_run_gives(name, over):
    assert bool(conftest.LEFT_BEHIND.fullmatch(name)) is over


# ---------------------------------------------------------------------------------------------------- a whole run
def run(temp: Path, text: str, *args: str, **env: str) -> subprocess.CompletedProcess[str]:
    """pytest on a file with `text`, in which this repo's conftest.py holds, with `temp` as the temp folder."""
    temp.mkdir(exist_ok=True)
    file = temp.parent / "test_small.py"
    file.write_text(text, encoding="utf-8")
    clean = {k: v for k, v in os.environ.items() if not k.startswith(("PYTEST_", "ALICE_TEST"))}
    return subprocess.run(
        [sys.executable, "-m", "pytest", "-q", "-p", "tests.conftest", "-p", "no:cacheprovider", "-c", str(ROOT / "pyproject.toml"),
         "--rootdir", str(temp.parent), *args, str(file)],
        cwd=ROOT, env={**clean, "TMPDIR": str(temp), "TEMP": str(temp), "TMP": str(temp), **env},
        capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=240)


BUSY = """
import os, subprocess, sys, tempfile, threading, time

def test_writes(tmp_path):
    (tmp_path / "a.txt").write_text("a")
    tempfile.mkdtemp()
    subprocess.run([sys.executable, "-c", "import tempfile; tempfile.mkdtemp(prefix='of-a-command-')"], check=True)

def test_a_thread_outlives_it():
    threading.Thread(target=lambda: (open(os.path.join(os.environ["APPDATA"], "log"), "w"), time.sleep(60)), daemon=True).start()
"""


@pytest.mark.parametrize("workers", ["0", "2"])
def test_a_run_leaves_nothing_and_clears_what_killed_ones_left(tmp_path, workers):
    temp = tmp_path / "temp"
    temp.mkdir()
    left = [folder(temp, "alice-tests-abcd_123"), folder(temp, f"alice-tests-{DEAD}-abcd_123")]
    other = folder(temp, f"alice-tests-{DEAD}-new_run1", days=0)
    r = run(temp, BUSY, "-n", workers)
    assert r.returncode == 0 and "2 passed" in r.stdout, r.stdout + r.stderr
    assert not any(f.exists() for f in left)
    assert other.is_dir()
    # pytest's own parent folder may stay, with a link to the last run and nothing of a test in it. Without workers,
    # Windows lets the file that the thread held open go only after the run.
    def rest():
        files = [Path(at, f) for at, _dirs, names in os.walk(temp) for f in names]
        return [f for f in files if other not in f.parents and f.name != "pytest-current"] + [
            p for p in temp.iterdir() if p != other and not p.name.startswith("pytest-of-")]

    end = time.monotonic() + 20
    while rest() and time.monotonic() < end:
        time.sleep(0.1)
    assert not rest()


def test_the_folder_of_a_worker_ended_by_force_goes_with_the_run(tmp_path):
    r = run(tmp_path / "temp", "import os\ndef test_hangs():\n    os._exit(3)\n", "-n", "1")
    assert "crashed while running" in r.stdout, r.stdout + r.stderr
    assert not list((tmp_path / "temp").glob("alice-tests*"))


OPENS = """
import subprocess, sys, threading, webbrowser

def test_opens():
    try:
        webbrowser.open("https://example.com/one")
    except Exception:
        pass

def test_opens_in_a_thread():
    t = threading.Thread(target=lambda: subprocess.Popen(["xdg-open", "https://example.com/two"]))
    t.start()
    t.join()

def test_opens_nothing():
    subprocess.run([sys.executable, "-c", "print('https://example.com/three')"], check=True)
"""


def test_a_test_that_opens_a_browser_fails_by_name(tmp_path):
    r = run(tmp_path / "temp", OPENS, "-p", "no:xdist", "-p", "no:threadexception")
    assert "2 failed, 1 passed" in r.stdout, r.stdout + r.stderr
    assert re.search(r"_ test_opens _+\s+tests open nothing on this computer.*https://example.com/one", r.stdout), r.stdout
    assert re.search(r"_ test_opens_in_a_thread _+\s+tests open nothing .*https://example.com/two", r.stdout), r.stdout


@pytest.mark.parametrize("event, args, opens", [
    ("webbrowser.open", ("https://a.example",), True),
    ("os.startfile", ("ms-settings:", None), True),
    ("ctypes.dlsym", (None, "ShellExecuteExW"), True),
    ("ctypes.dlsym", (None, "SetWindowPos"), False),
    ("ctypes.dlsym", (None, 12), False),
    ("subprocess.Popen", (None, ["/usr/bin/xdg-open", "https://a.example"], None, None), True),
    ("subprocess.Popen", (None, [b"xdg-open", Path("a.txt")], None, None), True),
    ("subprocess.Popen", (None, r'"C:\Program Files\Google\Chrome\chrome.exe" --app=x', None, None), True),
    ("subprocess.Popen", (None, r"C:\Opera\opera.exe -- https://a.example", None, None), True),
    ("subprocess.Popen", (None, ["/x/playwright/driver/node", "/x/cli.js", "run-driver"], None, None), True),
    ("subprocess.Popen", (None, ["python", "-c", "a stand-in", "cli.js", "run-driver"], None, None), False),
    ("subprocess.Popen", (None, 'cmd /c start "" notepad', None, None), True),
    ("subprocess.Popen", (None, ["cmd", "/d", "/s", "/c", "start", "", "https://a.example"], None, None), True),
    ("subprocess.Popen", (None, r'C:\WINDOWS\system32\cmd.exe /c "start/b "" a.cmd"', None, None), True),
    ("subprocess.Popen", (None, 'cmd.exe /c "cd x && @start a.html"', None, None), True),
    ("subprocess.Popen", (None, 'cmd.exe /c "npm start -- a"', None, None), False),
    ("subprocess.Popen", (None, 'cmd.exe /c "echo a & startup.cmd"', None, None), False),
    ("subprocess.Popen", (r"C:\WINDOWS\system32\cmd.exe", r'C:\WINDOWS\system32\cmd.exe /c "ver"', None, None), False),
    ("subprocess.Popen", (None, "git -C chrome status", None, None), False),
    ("subprocess.Popen", (None, ["node", "-e", "open('https://a.example')"], None, None), False),
    ("subprocess.Popen", (None, "", None, None), False),
    ("open", ("chrome", "r", 0), False)])
def test_what_counts_as_opening(event, args, opens):
    assert bool(conftest._starts_a_browser(event, args)) is opens
