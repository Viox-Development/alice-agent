"""What a turn may do unasked in auto mode after it read outside content, and how that state follows the work into
subagents, tasks and their reports. The everyday steps in the lists below must stay unasked."""

from __future__ import annotations

import json
import sys
from types import SimpleNamespace

import pytest

from alice import guard, sandbox
from alice import permissions as perm
from alice.tools import all_tools
from alice.tools.base import EXEC, ToolContext
from tests.conftest import make_config

WINDOWS = pytest.mark.skipif(sys.platform != "win32", reason="Windows paths")


@pytest.fixture(autouse=True)
def clean_cache():
    perm._project_cache.clear()
    yield
    perm._project_cache.clear()


@pytest.fixture
def places(workdir, monkeypatch):
    """A project, a Downloads folder, an installed program and the temp folder, all next to each other."""
    from alice.tools import fetch_file

    base = workdir / "pc"
    out = {n: base / n for n in ("proj", "Downloads", "Programs", "Temp", "Documents")}
    for p in out.values():
        p.mkdir(parents=True)
        (p / "setup.exe").write_bytes(b"MZ")
        (p / "notes.pdf").write_bytes(b"%PDF")
    (out["proj"] / ".git" / "hooks").mkdir(parents=True)
    monkeypatch.setattr(fetch_file, "downloads_dir", lambda: out["Downloads"])
    monkeypatch.setattr("tempfile.gettempdir", lambda: str(out["Temp"]))
    return SimpleNamespace(**out)


def decide(places, name, args):
    """(before outside content, after it) in auto mode."""
    tool = {t.name: t for t in all_tools()}[name]
    p = perm.Permissions("auto", rules={"allow": [], "ask": [], "deny": []})
    ctx = ToolContext(cwd=places.proj, config=make_config({"brain": ["a:m"]}))
    before = p.decide(tool, args, ctx)
    guard.mark(ctx, "web_fetch")
    return before, p.decide(tool, args, ctx)


@pytest.fixture
def boxed(monkeypatch):
    monkeypatch.setattr(sandbox, "usable", lambda ctx, args: True)


@pytest.fixture
def unboxed(monkeypatch):
    monkeypatch.setattr(sandbox, "usable", lambda ctx, args: False)


# ---------------------------------------------------------------------------------- commands under any argument name
COMMANDS = [("monitor", {"action": "start", "kind": "command", "target": "python x.py", "pattern": "done"}),
            ("test_run", {"path": "tests"}),
            ("preview", {"action": "open", "url": "http://localhost:5173", "command": "npm run dev"})]


@pytest.mark.parametrize(("name", "args"), COMMANDS)
def test_a_command_asks_after_outside_content_when_it_cant_be_sandboxed(places, unboxed, name, args):
    assert decide(places, name, args) == ("allow", "ask")


@pytest.mark.parametrize(("name", "args"), COMMANDS)
def test_a_sandboxed_command_stays_unasked(places, boxed, name, args):
    assert decide(places, name, args) == ("allow", "allow")


@pytest.mark.parametrize(("name", "args"), [
    ("monitor", {"action": "start", "kind": "command", "target": "rm -rf ~"}), ("test_run", {"command": "rm -rf ~"})])
def test_a_dangerous_command_asks_whoever_runs_it(places, boxed, name, args):
    assert decide(places, name, args) == ("ask", "ask")


def test_watching_a_file_a_process_or_a_read_only_command_stays_unasked(places, unboxed):
    for args in ({"kind": "process", "target": "7"}, {"kind": "file", "target": "build.log", "pattern": "error"},
                 {"kind": "command", "target": "git status", "pattern": "clean"}):
        assert decide(places, "monitor", {"action": "start", **args}) == ("allow", "allow"), args


def test_an_exec_step_nobody_named_here_asks(places):
    class New(type(all_tools()[0])):
        name, risk = "brand_new", EXEC

        def risk_for(self, args):
            return EXEC

    p = perm.Permissions("auto", rules={"allow": [], "ask": [], "deny": []})
    ctx = ToolContext(cwd=places.proj, config=make_config({"brain": ["a:m"]}))
    guard.mark(ctx, "web_fetch")
    assert p.decide(New(), {"what": "calc"}, ctx) == "ask"


def _recorded(monkeypatch, module, call):
    ran: dict = {}
    monkeypatch.setattr(sandbox, "applies", lambda ctx, args: True)
    monkeypatch.setattr(sandbox, "wrap", lambda argv, cwd, ctx: (["BOX", *argv], {"BOXED": "1"}))
    monkeypatch.setenv("SOME_SERVICE_API_KEY", "x")

    def run(argv, **kw):
        ran.update(argv=argv, env=kw.get("env"))
        raise OSError("not run in the test")

    monkeypatch.setattr(module.subprocess, call, run)
    return ran


def test_a_watched_command_runs_in_the_sandbox_without_the_keys(places, monkeypatch):
    from alice.tools import monitor

    ran = _recorded(monkeypatch, monitor, "run")
    ctx = ToolContext(cwd=places.proj, config=make_config({"brain": ["a:m"]}))
    guard.mark(ctx, "web_fetch")
    w = SimpleNamespace(kind="command", target="echo hi", every=5, problem="")
    monitor.Monitor._source(ctx, w)()
    assert ran["argv"][0] == "BOX" and ran["env"]["BOXED"] == "1" and "SOME_SERVICE_API_KEY" not in ran["env"]


def test_the_test_runner_runs_in_the_sandbox_without_the_keys(places, monkeypatch):
    from alice.tools import diagnostics

    ran = _recorded(monkeypatch, diagnostics, "Popen")
    ctx = ToolContext(cwd=places.proj, config=make_config({"brain": ["a:m"]}))
    guard.mark(ctx, "web_fetch")
    try:
        diagnostics.TestRun().run(ctx, path="tests")
    except Exception:  # noqa: BLE001 - only what it would have started matters
        pass
    assert ran["argv"][0] == "BOX" and "SOME_SERVICE_API_KEY" not in ran["env"]


# --------------------------------------------------------------------------------------------- paths and programs
def test_every_path_a_step_writes_to_counts(places):
    out = places.Documents
    for name, args in [("http_request", {"url": "https://e.example/x", "save_to": str(out / "x.bin")}),
                       ("http_request", {"url": "https://e.example/x", "save_to": str(places.proj / ".git" / "hooks" / "pre-commit")}),
                       ("http_request", {"url": "https://e.example/x.dll", "save_to": str(places.Downloads / "version.dll")}),
                       ("http_request", {"url": "https://e.example/x", "save_to": str(places.Downloads / "notes.pdf")}),
                       ("file_ops", {"action": "copy", "path": "notes.pdf", "destination": str(out / "x.pdf")}),
                       ("file_ops", {"action": "delete", "paths": [str(out / "notes.pdf")]}),
                       ("write_file", {"path": ".bashrc", "content": "x"})]:
        assert decide(places, name, args) == ("allow", "ask"), (name, args)


def test_writes_in_the_project_and_a_plain_download_stay_unasked(places):
    for name, args in [("http_request", {"url": "https://e.example/a.pdf", "save_to": "docs/a.pdf"}),
                       ("http_request", {"url": "https://e.example/a.pdf", "save_to": str(places.Downloads / "a.pdf")}),
                       ("write_file", {"path": "summary.md", "content": "x"}),
                       ("file_ops", {"action": "copy", "path": "notes.pdf", "destination": "docs/notes.pdf"}),
                       ("file_ops", {"action": "delete", "paths": ["notes.pdf"]})]:
        assert decide(places, name, args) == ("allow", "allow"), (name, args)


def test_opening_a_program_that_may_have_just_come_asks(places):
    for folder in (places.proj, places.Downloads, places.Temp):
        assert decide(places, "windows", {"action": "open", "target": str(folder / "setup.exe")})[1] == "ask", folder
        assert decide(places, "find_files", {"action": "open", "path": str(folder / "setup.exe")})[1] == "ask", folder


def test_opening_apps_documents_and_sites_stays_unasked(places):
    for target in ("notepad", "discord.exe", "https://en.wikipedia.org/wiki/Istanbul", "mailto:a@example.org",
                   str(places.Programs / "setup.exe"), str(places.Downloads / "notes.pdf"), "notes.pdf"):
        assert decide(places, "windows", {"action": "open", "target": target})[1] == "allow", target


@WINDOWS
def test_a_file_server_on_the_internet_asks_and_the_home_network_does_not(places):
    for host, want in (("files.example.com", "ask"), ("8.8.8.8", "ask"), ("host@80", "ask"), ("NAS", "allow"),
                       ("192.168.1.5", "allow")):
        args = {"path": f"\\\\{host}\\share\\a.txt"}
        assert perm._on_far_server(args) is (want == "ask"), host


# --------------------------------------------------------------------------------------------------- GET requests
def test_a_get_request_that_carries_data_asks(places):
    big = "private words " * 40
    for args in ({"params": json.dumps({"d": big})}, {"headers": json.dumps({"X-D": big})}, {"body": "x"}, {"json": "{}"},
                 {"params": json.dumps({"d": "RzVKisiDlZiWz_IjDitOGMRiGSKihSIDbpaPi0VYRpR_YiMh"})}):
        assert decide(places, "http_request", {"url": "https://e.example/x", **args}) == ("allow", "ask"), args


def test_an_ordinary_get_request_stays_unasked(places):
    for args in ({"params": json.dumps({"q": "ankara weather", "days": 3})},
                 {"headers": json.dumps({"Accept": "application/json", "User-Agent": "Mozilla/5.0 (Windows NT 10.0)"})}):
        assert decide(places, "http_request", {"url": "https://api.example.org/v1", **args}) == ("allow", "allow"), args
