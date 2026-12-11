"""Built-in browser: a headless browser left from an earlier run is found on every platform, whatever the browser's
process is called, so the panel can reuse it instead of failing on the locked profile. psutil is faked."""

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


def test_a_leftover_linux_browser_is_reused_instead_of_launching_a_new_one(monkeypatch, tmp_path):
    profile = tmp_path / "builtin-browser"
    _fake_psutil(monkeypatch, [_ours(str(profile.resolve()), "chrome", "/opt/google/chrome/chrome", 9431)])
    b = bbm.BuiltinBrowser(profile=profile)
    asked = []
    monkeypatch.setattr(b, "_http", lambda path, method="GET": asked.append((b.port, path)) or {})
    assert b._adopt_orphan() is True
    assert b.port == 9431 and b.attached_pid == 431 and asked == [(9431, "/json/version")]
