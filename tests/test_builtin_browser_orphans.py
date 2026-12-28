"""Built-in browser: a headless browser left from an earlier run is found on every platform, whatever the browser's
process is called, so the panel can end it instead of failing on the locked profile. psutil is faked."""

from __future__ import annotations

import sys
import types

import pytest

from alice.app import builtin_browser as bbm


def _fake_psutil(monkeypatch, procs):
    mod = types.ModuleType("psutil")

    class P:
        def __init__(self, info):
            self.info = info

    mod.process_iter = lambda attrs: [P(p) for p in procs]
    monkeypatch.setitem(sys.modules, "psutil", mod)


def _ours(want, name, exe, port):
    return {"pid": port - 9000, "name": name,
            "cmdline": [exe, "--headless=new", f"--user-data-dir={want}", f"--remote-debugging-port={port}",
                        "about:blank"]}


@pytest.mark.parametrize("name,exe", [
    ("msedge.exe", r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe"),
    ("chrome", "/opt/google/chrome/chrome"),
    ("chromium-browser", "/usr/lib/chromium-browser/chromium-browser"),
    ("chromium", "/usr/lib/chromium/chromium"),
    ("msedge", "/opt/microsoft/msedge/msedge"),
    ("Google Chrome", "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"),
    ("Microsoft Edge", "/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge"),
    ("brave", "/usr/bin/brave"),  # a Chromium picked through ALICE_CHROMIUM or the default browser
])
def test_a_leftover_headless_browser_is_found_whatever_its_name(monkeypatch, tmp_path, name, exe):
    profile = tmp_path / "builtin-browser"
    _fake_psutil(monkeypatch, [_ours(str(profile.resolve()), name, exe, 9411)])
    assert bbm._headless_browsers(profile) == [(9411, 411)]


def test_only_headless_processes_with_this_profile_and_a_port_are_taken(monkeypatch, tmp_path):
    profile = tmp_path / "builtin-browser"
    want = str(profile.resolve())
    _fake_psutil(monkeypatch, [
        _ours(want, "chrome", "/opt/google/chrome/chrome", 9421),
        {"pid": 2, "name": "chrome", "cmdline": ["/opt/google/chrome/chrome", f"--user-data-dir={want}",
                                                 "--remote-debugging-port=9422"]},  # the user's visible browser
        {"pid": 3, "name": "chrome", "cmdline": ["/opt/google/chrome/chrome", "--headless",
                                                 f"--user-data-dir={want}-old", "--remote-debugging-port=9423"]},
        {"pid": 4, "name": "chrome", "cmdline": ["/opt/google/chrome/chrome", "--type=renderer", "--headless",
                                                 f"--user-data-dir={want}"]},  # a child: no debugging port
        {"pid": 5, "name": "python3", "cmdline": ["python3", "-m", "http.server"]},
        {"pid": 6, "name": None, "cmdline": None},
    ])
    assert bbm._headless_browsers(profile) == [(9421, 421)]


def test_a_browser_with_a_pipe_is_found_too(monkeypatch, tmp_path):
    want = str((tmp_path / "builtin-browser").resolve())
    row = {"name": "chrome", "cmdline": ["chrome", "--headless=new", f"--user-data-dir={want}", "--remote-debugging-pipe"]}
    _fake_psutil(monkeypatch, [{**row, "pid": 7}, {**row, "pid": 8, "cmdline": [*row["cmdline"], "--type=renderer"]}])
    assert bbm._headless_browsers(tmp_path / "builtin-browser") == [(0, 7)]


def test_a_leftover_is_asked_to_close_and_then_ended(monkeypatch, tmp_path):
    """One from before the pipe has a port anyone can use: it isn't taken over."""
    did = []
    monkeypatch.setattr(bbm, "_headless_browsers", lambda profile: [(9431, 431), (0, 7)])
    monkeypatch.setattr(bbm, "_in_use", lambda pid: False)
    monkeypatch.setattr(bbm, "_ask_to_close", lambda port, pid: did.append(("ask", port, pid)))
    monkeypatch.setattr(bbm, "_kill_tree", lambda pid: did.append(("end", pid)))
    bbm.end_leftovers(tmp_path)
    assert did == [("ask", 9431, 431), ("end", 431), ("end", 7)]


@pytest.mark.parametrize("parent,used", [(None, False), (["/sbin/init"], False), (["python", "-m", "alice.app"], True),
                                         ([r"C:\Program Files\ALICE\ALICE.exe"], True)])
def test_the_browser_of_another_running_alice_is_left_alone(monkeypatch, tmp_path, parent, used):
    if parent and "\\" in parent[0] and sys.platform != "win32":
        pytest.skip("a Windows path")
    up = parent and types.SimpleNamespace(pid=1, cmdline=lambda: parent)
    monkeypatch.setitem(sys.modules, "psutil",
                        types.SimpleNamespace(Process=lambda pid: types.SimpleNamespace(parent=lambda: up)))
    assert bbm._in_use(5) is used
    monkeypatch.setattr(bbm, "_headless_browsers", lambda profile: [(0, 5)])
    killed = []
    monkeypatch.setattr(bbm, "_kill_tree", killed.append)
    if used:
        with pytest.raises(bbm.BrowserError, match="another ALICE window"):
            bbm.end_leftovers(tmp_path)
    else:
        bbm.end_leftovers(tmp_path)
    assert killed == ([] if used else [5])
