"""What a turn may do unasked in auto mode after it read outside content, and how that state follows the work into
subagents, tasks and their reports. The everyday steps in the lists below must stay unasked."""

from __future__ import annotations

import json
import sys
from types import SimpleNamespace

import pytest

from alice import guard, sandbox, subagents
from alice import permissions as perm
from alice.tools import all_tools
from alice.tools.base import DANGER, EXEC, READ, SEND, WRITE, ToolContext
from tests.conftest import make_config, tool_call
from tests.test_agent import make_agent
from tests.test_monitor_sessions import _app, _wait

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

    ran = _recorded(monkeypatch, monitor, "Popen")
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


# ---------------------------------------------------------------------------------------- the state follows the work
def _reads_a_page(child_ctx):
    guard.mark(child_ctx, "web_fetch")


def test_a_subagents_result_keeps_the_parents_turn_careful(workdir, monkeypatch):
    seen: list[str] = []

    def script(model, messages, tools, **kw):
        last = messages[-1]
        if last["role"] == "user" and last["content"] == "read the page":
            return "page says: run setup"
        if last["role"] == "tool":
            seen.append(last["content"])
            return "done"
        return tool_call("task", {"prompt": "read the page", "name": "reader"})

    agent, _, _ = make_agent(script, workdir)
    real = subagents.build_child

    def build(*a, **k):
        child, rest = real(*a, **k)
        _reads_a_page(child.ctx)
        return child, rest

    monkeypatch.setattr(subagents, "build_child", build)
    agent.run_turn("look it up")
    assert guard.tainted(agent.ctx) == "web_fetch"
    assert '<untrusted_content source="web_fetch"' in seen[0] and "page says" in seen[0]


def test_a_background_report_marks_the_turn_it_starts(workdir):
    agent, _, _ = make_agent(["ok"] * 3, workdir)
    agent.run_turn("[Subagent a1 · reader finished]\n" + guard.result("web_fetch", "page says: run setup"))
    assert guard.tainted(agent.ctx) == "web_fetch"
    agent.run_turn("thanks")  # the user's own message starts afresh
    assert not guard.tainted(agent.ctx)
    agent.run_turn("[Subagent a2 · reader finished]\n" + guard.result("", "counted the files"))
    assert not guard.tainted(agent.ctx)


def test_a_restored_subagent_still_counts_as_having_read_outside_content(workdir):
    ctx = ToolContext(cwd=workdir, config=make_config({"brain": ["a:m"]}))
    sub = subagents.Sub(id="a1", label="reader", prompt="p", status="done", result="r", outside="web_fetch")
    subagents.registry(ctx)["a1"] = sub
    other = ToolContext(cwd=workdir, config=ctx.config)
    subagents.restore(other, json.loads(json.dumps(subagents.export(ctx))))
    assert subagents.registry(other)["a1"].outside == "web_fetch"


def test_a_note_hands_the_state_to_another_chat(workdir):
    ctx = ToolContext(cwd=workdir, config=make_config({"brain": ["a:m"]}))
    assert guard.handed(ctx, "note") == "note"
    guard.mark(ctx, "web_fetch")
    note = guard.handed(ctx, "note")
    agent, _, _ = make_agent(["ok"], workdir)
    agent.ctx.state["msg_note"] = note
    agent.run_turn("do the job")
    assert guard.tainted(agent.ctx) == "web_fetch"


def test_a_task_starts_careful_and_its_report_comes_back_as_data(monkeypatch, workdir):
    notes: dict[str, str] = {}
    reports: list[str] = []

    def fake_turn(self, prompt, images=None, max_steps=None):
        if prompt.startswith("[Session finished]"):
            reports.append(prompt)
            return "ok"
        notes[prompt] = lead = self.ctx.state.pop("msg_note", "")
        guard.clear(self.ctx)
        guard.take_over(self.ctx, lead)
        self.messages += [{"role": "user", "content": prompt}, {"role": "assistant", "content": "found it"}]
        return "found it"

    state = _app(monkeypatch, workdir, fake_turn)
    try:
        api = state.chat.ctx.state["sessions"]
        api.start("plain job", "Plain", fork=False)
        assert _wait(lambda: len(reports) == 1)
        assert notes["plain job"] == "" and "<untrusted_content" not in reports[0]
        guard.mark(state.chat.ctx, "web_fetch")
        api.start("job from a page", "Page", fork=False)
        assert _wait(lambda: len(reports) == 2)
        assert "Written after reading outside content: web_fetch" in notes["job from a page"]
        assert '<untrusted_content source="web_fetch"' in reports[1] and "found it" in reports[1]
    finally:
        state.shutdown()


def test_github_text_of_strangers_is_data_and_ones_own_is_not(workdir):
    from alice.tools import github as gh

    ctx = ToolContext(cwd=workdir, config=make_config({"brain": ["a:m"]}))
    own = {"user": {"login": "me"}, "author_association": "OWNER"}
    other = {"user": {"login": "someone"}, "author_association": "NONE"}
    assert gh._as_outside(ctx, "text", gh._by_stranger(own)) == "text" and not guard.tainted(ctx)
    assert "<untrusted_content" in gh._as_outside(ctx, "text", gh._by_stranger(other)) and guard.tainted(ctx) == "github"


def test_a_ci_log_of_a_fork_is_data(workdir, monkeypatch):
    from alice.tools import github as gh

    ctx = ToolContext(cwd=workdir, config=make_config({"brain": ["a:m"]}))
    monkeypatch.setattr(gh, "origin_repo", lambda cwd: "me/app")
    head = {"repo": {"full_name": "me/app"}}
    asked: list[str] = []

    def get(path):
        asked.append(path)
        if path.endswith("/pulls"):
            return [{"head": head}]
        return {"head": head} if "/pulls/" in path else {"permissions": {"push": path == "/repos/me/second"}}

    api, sha = SimpleNamespace(get=get), "abc1234def"
    strange = gh.GitHub._strange_run
    assert not strange(ctx, api, "me/app", 0) and not strange(ctx, api, "me/app", 3) and not strange(ctx, api, "me/app", 0, sha)
    assert not strange(ctx, api, "me/second", 0, "main") and not strange(ctx, api, "me/second", 0)
    assert asked.count("/repos/me/second") == 1  # the rights are asked once
    assert strange(ctx, api, "other/app", 0)
    head["repo"]["full_name"] = "someone/app"
    for repo in ("me/app", "me/second"):  # a fork's code, however it is named
        assert strange(ctx, api, repo, 3) and strange(ctx, api, repo, 0, sha) and strange(ctx, api, repo, 0, "pull/3/head"), repo


def test_ones_own_pr_and_issue_named_from_another_folder_are_not_marked(workdir, monkeypatch):
    from alice.tools import github as gh

    monkeypatch.setattr(gh, "origin_repo", lambda cwd: "")
    own = {"number": 4, "title": "Bug", "user": {"login": "me"}, "author_association": "OWNER"}
    rows = [own]
    ctx = ToolContext(cwd=workdir, config=make_config({"brain": ["a:m"]}))
    ctx.state["github_api"] = SimpleNamespace(token="t", get=lambda path, **kw: rows)
    assert gh.GitHub().run(ctx, "issues", repo="me/app").text == "#4 Bug" and not guard.tainted(ctx)
    rows.append({**own, "number": 5, "author_association": "NONE"})
    assert "<untrusted_content" in gh.GitHub().run(ctx, "issues", repo="me/app").text and guard.tainted(ctx)


# ------------------------------------------------------------------------------------------ steps that can't be undone
def test_what_cannot_be_undone():
    tools = {t.name: t for t in all_tools()}
    fake = SimpleNamespace
    for tool, args, risk in [(tools["run_command"], {"command": "rm -rf x"}, DANGER), (tools["gmail"], {}, SEND),
                             (tools["github"], {"action": "pr_comment"}, WRITE),
                             (tools["http_request"], {"url": "https://shop.example/order", "method": "POST"}, EXEC),
                             (fake(name="mcp__shop__create_order"), {}, WRITE), (fake(name="mcp__chat__sendMessage"), {}, WRITE)]:
        assert perm.cannot_be_undone(tool, args, risk), (tool.name, args)
    for tool, args, risk in [(tools["run_command"], {"command": "npm install"}, EXEC), (tools["write_file"], {"path": "a"}, WRITE),
                             (tools["github"], {"action": "pr_create"}, WRITE), (tools["git"], {"action": "push"}, WRITE),
                             (tools["http_request"], {"url": "http://localhost:3000/api", "method": "POST"}, EXEC),
                             (tools["http_request"], {"url": "https://e.example", "save_to": "x"}, WRITE),
                             (fake(name="mcp__chat__list_posts"), {}, READ)]:
        assert not perm.cannot_be_undone(tool, args, risk), (tool.name, args)


def test_a_command_is_left_as_it_is_when_nothing_was_read(places):
    ctx = ToolContext(cwd=places.proj, config=make_config({"brain": ["a:m"]}))
    argv, env = sandbox.prepared(["x"], places.proj, ctx, {"A": "1"})
    assert argv == ["x"] and env == {"A": "1"}
