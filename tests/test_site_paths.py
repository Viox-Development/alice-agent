"""alice/site.py paths the other tests miss: a symlink out of the site, Playwright screenshots (faked) and the
cleanup of headless browsers that won't exit."""

from __future__ import annotations

import os
import subprocess
import sys
import types

import psutil
import pytest

from alice import site


# ------------------------------------------------------------------------------------------- safe_path
@pytest.mark.skipif(sys.platform == "win32", reason="symlinks need extra rights on Windows")
def test_safe_path_refuses_a_link_that_leaves_the_site(tmp_path):
    outside = tmp_path / "secret.txt"
    outside.write_text("token", encoding="utf-8")
    root = tmp_path / "site"
    root.mkdir()
    os.symlink(outside, root / "notes.txt")
    assert site.safe_path(root, "notes.txt") is None


# ------------------------------------------------------------------------------------------ playwright
class FakePage:
    def __init__(self, log, viewport, fail):
        self.log, self.viewport, self.fail = log, viewport, fail

    def goto(self, url, wait_until, timeout):
        if self.fail:
            raise TimeoutError("page did not load")
        self.log.append(("goto", url, self.viewport["width"], timeout))

    def wait_for_timeout(self, ms):
        self.log.append(("settle", ms))

    def screenshot(self, full_page):
        return b"PNG" + str(self.viewport["width"]).encode()

    def close(self):
        self.log.append("page closed")


def fake_playwright(monkeypatch, fail_on: int | None = None) -> list:
    log: list = []
    opened = []

    class Browser:
        def new_page(self, viewport):
            opened.append(viewport)
            return FakePage(log, viewport, fail=len(opened) == fail_on)

        def close(self):
            log.append("browser closed")

    class Manager:
        def __enter__(self):
            return "p"

        def __exit__(self, *exc):
            return False

    mod = types.ModuleType("playwright.sync_api")
    mod.sync_playwright = Manager
    monkeypatch.setitem(sys.modules, "playwright", types.ModuleType("playwright"))
    monkeypatch.setitem(sys.modules, "playwright.sync_api", mod)
    monkeypatch.setattr(site, "_launch", lambda p: Browser())
    return log


def test_playwright_takes_one_screenshot_per_viewport(monkeypatch):
    import base64

    log = fake_playwright(monkeypatch)
    out = site._pw_capture("http://127.0.0.1:9/", 5, 300, {"desk": (1366, 860), "phone": (390, 844)})
    assert out == {"desk": base64.b64encode(b"PNG1366").decode(), "phone": base64.b64encode(b"PNG390").decode()}
    assert log[:3] == [("goto", "http://127.0.0.1:9/", 1366, 5000), ("settle", 300), "page closed"]
    assert log[-1] == "browser closed"


def test_playwright_keeps_what_it_got_when_a_page_fails(monkeypatch):
    log = fake_playwright(monkeypatch, fail_on=2)
    out = site._pw_capture("http://127.0.0.1:9/", 5, 0, {"desk": (1366, 860), "phone": (390, 844)})
    assert list(out) == ["desk"] and log[-1] == "browser closed"


# ---------------------------------------------------------------------------------------- browser cleanup
class StubbornProc:
    """A headless browser that never exits by itself and doesn't answer wait() in time."""

    pid = None

    def __init__(self):
        self.killed = False

    def poll(self):
        return None

    def kill(self):
        self.killed = True

    def wait(self, timeout=None):
        raise subprocess.TimeoutExpired("chrome", timeout)


def test_cli_capture_kills_a_browser_that_does_not_exit(monkeypatch, tmp_path):
    procs = []
    monkeypatch.setattr(site, "browser_exe", lambda: "/usr/bin/chromium")
    monkeypatch.setattr(site.subprocess, "Popen", lambda cmd, **kw: procs.append(StubbornProc()) or procs[-1])
    monkeypatch.setattr(site, "_kill_profile_procs", lambda folder: 0)
    assert site._cli_capture("http://127.0.0.1:9/", timeout=0.3, viewports={"desk": (800, 600)}) == {}
    assert procs and procs[0].killed


def test_kill_children_kills_every_child_and_skips_the_ones_already_gone(monkeypatch):
    killed = []

    class Child:
        def __init__(self, pid, gone=False):
            self.pid, self.gone = pid, gone

        def kill(self):
            if self.gone:
                raise psutil.NoSuchProcess(self.pid)
            killed.append(self.pid)

    class Parent:
        def __init__(self, pid):
            assert pid == 42

        def children(self, recursive):
            assert recursive
            return [Child(1), Child(2, gone=True), Child(3)]

    monkeypatch.setattr(psutil, "Process", Parent)
    site._kill_children(types.SimpleNamespace(pid=42))
    assert killed == [1, 3]


def test_kill_children_when_the_parent_already_exited(monkeypatch):
    def gone(pid):
        raise psutil.NoSuchProcess(pid)

    monkeypatch.setattr(psutil, "Process", gone)
    site._kill_children(types.SimpleNamespace(pid=42))  # nothing to do, no error
    site._kill_children(types.SimpleNamespace(pid=None))


def test_kill_profile_procs_skips_processes_it_cannot_read_or_kill(monkeypatch):
    folder = "/tmp/alice-shot-x"

    class Proc:
        def __init__(self, cmdline, deny=False):
            self.info = {"cmdline": cmdline}
            self.deny, self.killed = deny, False

        def kill(self):
            if self.deny:
                raise psutil.AccessDenied(1)
            self.killed = True

    ours = Proc(["chrome", f"--user-data-dir={folder}/profile0"])
    locked = Proc(["chrome", f"--user-data-dir={folder}/profile1"], deny=True)
    other = Proc(["bash"])
    waited = []
    monkeypatch.setattr(psutil, "process_iter", lambda attrs: [ours, locked, other, Proc(None)])
    monkeypatch.setattr(psutil, "wait_procs", lambda procs, timeout: waited.append(list(procs)))
    assert site._kill_profile_procs(folder) == 1
    assert ours.killed and not other.killed and waited == [[ours]]
