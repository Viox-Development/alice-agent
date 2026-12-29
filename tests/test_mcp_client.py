"""Tests for the MCP stdio client (alice/mcp.py): the JSON-RPC loop, paging, resources, tool results, risk
classes, the GitHub token fallback and load_mcp's start-up paths.

The servers are small Python scripts written to tmp_path and run with the test's own interpreter, so nothing
leaves the machine.
"""

from __future__ import annotations

import json
import subprocess
import sys
import textwrap
import threading
from types import SimpleNamespace

import pytest

from alice import procgroup
from alice import mcp
from alice.config import alice_home
from alice.tools.base import DANGER, EXEC, READ, WRITE, ToolError

SERVER = textwrap.dedent(
    r'''
    import json, sys, time
    plan = json.load(open(sys.argv[1], encoding="utf-8"))

    def send(obj):
        sys.stdout.write(json.dumps(obj) + "\n")
        sys.stdout.flush()

    for raw in sys.stdin:
        msg = json.loads(raw)
        if "method" not in msg:  # the client's answer to one of our requests
            continue
        if "id" not in msg:
            if msg.get("method") == "notifications/initialized" and plan.get("ping_after_init"):
                sys.stdout.write("this is a log line, not JSON\n")
                send([1, 2, 3])                                   # JSON, but not an object
                send({"jsonrpc": "2.0", "id": "srv-1", "method": "ping"})
                send({"jsonrpc": "2.0", "id": "srv-2", "method": "sampling/createMessage"})
            continue
        m, rid = msg["method"], msg["id"]
        if m in plan.get("silent", []):
            continue
        if m in plan.get("exit_on", []):
            sys.exit(0)
        if m == "initialize":
            send({"jsonrpc": "2.0", "id": rid, "result": {"serverInfo": {"name": "test", "version": "9"}}})
        elif m in plan.get("errors", {}):
            send({"jsonrpc": "2.0", "id": rid, "error": plan["errors"][m]})
        elif m == "tools/list":
            send({"jsonrpc": "2.0", "id": rid, "result": {"tools": plan.get("tools", [])}})
        elif m == "resources/list":
            cur = (msg.get("params") or {}).get("cursor")
            page = int(cur or 0)
            nxt = plan.get("resource_pages", 1)
            res = {"resources": [{"uri": f"mem://{page}/{i}"} for i in range(plan.get("per_page", 1))]}
            if page + 1 < nxt:
                res["nextCursor"] = str(page + 1)
            send({"jsonrpc": "2.0", "id": rid, "result": res})
        elif m == "resources/read":
            send({"jsonrpc": "2.0", "id": rid, "result": {"contents": [{"uri": msg["params"]["uri"], "text": "hi"}]}})
        elif m == "tools/call":
            name = msg["params"]["name"]
            if name == "env":
                key = msg["params"]["arguments"]["key"]
                import os
                send({"jsonrpc": "2.0", "id": rid,
                      "result": {"content": [{"type": "text", "text": os.environ.get(key, "<unset>")}]}})
            else:
                send({"jsonrpc": "2.0", "id": rid, "result": plan["calls"][name]})
        else:
            send({"jsonrpc": "2.0", "id": rid, "error": {"code": -32601, "message": "no such method"}})
    '''
)


@pytest.fixture
def make_server(tmp_path):
    started: list[mcp.MCPServer] = []
    script = tmp_path / "server.py"
    script.write_text(SERVER, encoding="utf-8")

    def make(plan=None, name="test", env=None, timeout=10.0, start=True):
        plan_file = tmp_path / f"plan-{len(started)}.json"
        plan_file.write_text(json.dumps(plan or {}), encoding="utf-8")
        srv = mcp.MCPServer(name, sys.executable, [str(script), str(plan_file)], env, timeout=timeout)
        started.append(srv)
        if start:
            srv.start()
        return srv

    yield make
    for s in started:
        s.close()
        if s.proc and s.proc.poll() is None:
            s.proc.kill()


# MCPServer: process and JSON-RPC ------------------------------------------------------------------------------


def test_start_initializes_and_logs_stderr_to_alice_home(make_server):
    srv = make_server()
    assert srv.server_info == {"name": "test", "version": "9"}
    assert (alice_home() / "mcp-test.log").exists()


def test_server_requests_get_answers_and_junk_lines_are_skipped(make_server):
    """The server pings, asks for something the client doesn't support, prints a log line and a JSON list;
    the client answers both requests and keeps reading."""
    srv = make_server({"ping_after_init": True, "tools": [{"name": "a"}]}, start=False)
    captured: list[bytes] = []
    orig = srv._write

    def spy(msg):
        captured.append(json.dumps(msg).encode())
        orig(msg)

    srv._write = spy
    srv.start()
    # the server's own requests come right after initialize; the next answer arrives after them, so once it is
    # back every earlier line has been read
    assert [t["name"] for t in srv.list_tools()] == ["a"]
    replies = [json.loads(c) for c in captured if b'"srv-' in c]
    assert {"jsonrpc": "2.0", "id": "srv-1", "result": {}} in replies
    assert any(r["id"] == "srv-2" and r["error"]["code"] == -32601 for r in replies)


def test_request_error_becomes_mcp_error(make_server):
    srv = make_server({"errors": {"tools/list": {"code": -32000, "message": "boom"}}})
    with pytest.raises(mcp.MCPError, match="test: boom"):
        srv.list_tools()


def test_request_error_without_message_shows_the_whole_error(make_server):
    srv = make_server({"errors": {"tools/list": {"code": 7}}})
    with pytest.raises(mcp.MCPError, match=r"test: \{'code': 7\}"):
        srv.list_tools()


def test_request_times_out(make_server):
    # The handshake keeps the generous default (#1413): starting the Python subprocess alone can take longer than
    # 0.3 s on a loaded runner, and then initialize timed out instead of the request under test.
    srv = make_server({"silent": ["tools/list"]})
    srv.timeout = 0.3
    with pytest.raises(mcp.MCPError, match="tools/list timed out"):
        srv.list_tools()
    assert srv._pending == {}


def test_a_server_that_exits_fails_the_waiting_request_and_later_writes(make_server):
    srv = make_server({"exit_on": ["tools/list"]})
    with pytest.raises(mcp.MCPError, match="server closed"):
        srv.list_tools()
    srv.proc.wait(5)
    with pytest.raises(mcp.MCPError, match="the test server is not running"):
        srv.notify("notifications/anything")


def test_write_before_start_says_not_running():
    srv = mcp.MCPServer("idle", "python")
    with pytest.raises(mcp.MCPError, match="the idle server is not running"):
        srv.request("tools/list")


def test_resources_page_and_read(make_server):
    srv = make_server({"resource_pages": 3, "per_page": 2})
    assert [r["uri"] for r in srv.list_resources()] == [f"mem://{p}/{i}" for p in range(3) for i in range(2)]
    assert srv.read_resource("mem://0/0") == {"contents": [{"uri": "mem://0/0", "text": "hi"}]}


def test_resources_stop_at_two_thousand(make_server):
    srv = make_server({"resource_pages": 50, "per_page": 500})
    assert len(srv.list_resources()) == 2000


def test_close_kills_a_server_that_does_not_exit(monkeypatch):
    class Proc:
        killed = False

        def poll(self):
            return None

        class stdin:  # noqa: N801 - stands in for a pipe
            @staticmethod
            def close():
                pass

        def wait(self, timeout):
            raise subprocess.TimeoutExpired("srv", timeout)

        def kill(self):
            Proc.killed = True

    srv = mcp.MCPServer("stuck", "python")
    srv.proc = Proc()
    srv.close()
    assert Proc.killed


def test_close_without_a_process_does_nothing():
    mcp.MCPServer("never", "python").close()


def test_reader_survives_a_failing_handler(make_server):
    srv = make_server({"ping_after_init": True, "tools": [{"name": "x"}]}, start=False)
    calls = []
    orig = srv._write

    def flaky(msg):
        if msg.get("id") == "srv-1":
            calls.append("ping")
            raise OSError("pipe hiccup")
        orig(msg)

    srv._write = flaky
    srv.start()
    assert [t["name"] for t in srv.list_tools()] == ["x"]  # the reader kept going after the error


# _argv and the environment ------------------------------------------------------------------------------------


def test_argv_runs_batch_files_through_cmd_on_windows(monkeypatch):
    monkeypatch.setattr(mcp.sys, "platform", "win32")
    monkeypatch.setattr(mcp.shutil, "which", lambda c: r"C:\nodejs\npx.CMD")
    assert mcp.MCPServer("n", "npx", ["-y", "pkg"])._argv() == ["cmd", "/c", r"C:\nodejs\npx.CMD", "-y", "pkg"]


def test_argv_keeps_exe_and_unknown_commands(monkeypatch):
    monkeypatch.setattr(mcp.sys, "platform", "win32")
    monkeypatch.setattr(mcp.shutil, "which", lambda c: None)
    assert mcp.MCPServer("n", "server.exe", ["--x"])._argv() == ["server.exe", "--x"]
    monkeypatch.setattr(mcp.sys, "platform", "linux")
    monkeypatch.setattr(mcp.shutil, "which", lambda c: "/usr/bin/run.cmd")
    assert mcp.MCPServer("n", "run.cmd")._argv() == ["/usr/bin/run.cmd"]


def test_start_hides_the_console_window_on_windows(monkeypatch, tmp_path):
    seen = {}

    def popen(argv, **kw):
        seen.update(kw)
        raise OSError("stop here")

    monkeypatch.setattr(mcp.sys, "platform", "win32")
    monkeypatch.setattr(mcp.shutil, "which", lambda c: None)
    monkeypatch.setattr(mcp.subprocess, "Popen", popen)
    with pytest.raises(OSError):
        mcp.MCPServer("w", "srv.exe").start()
    assert seen["creationflags"] & ~procgroup.CREATE_SUSPENDED == 0x08000000


def test_env_values_are_filled_from_the_environment(monkeypatch, make_server):
    monkeypatch.setenv("MY_TEST_TOKEN", "t-123")
    srv = make_server(env={"TOKEN": "${MY_TEST_TOKEN}", "PLAIN": 5})
    assert srv.env == {"TOKEN": "t-123", "PLAIN": "5"}
    tool = mcp.MCPTool(srv, {"name": "env"})
    assert tool.run(None, key="TOKEN").text == "t-123"


@pytest.mark.parametrize(
    ("name", "command", "env"),
    [("github", "npx", None), ("gh", "github-mcp-server", {"GITHUB_PERSONAL_ACCESS_TOKEN": "${UNSET_GH_PAT}"})],
)
def test_github_servers_borrow_the_gh_token(monkeypatch, name, command, env):
    import alice.tools.github as gh

    monkeypatch.delenv("UNSET_GH_PAT", raising=False)
    monkeypatch.setattr(gh, "github_token", lambda: "gho_session")
    srv = mcp.MCPServer(name, command, env=env)
    assert srv.env["GITHUB_PERSONAL_ACCESS_TOKEN"] == "gho_session"


def test_github_server_keeps_its_own_token_and_survives_lookup_errors(monkeypatch):
    import alice.tools.github as gh

    monkeypatch.setattr(gh, "github_token", lambda: "gho_session")
    assert mcp.MCPServer("github", "npx", env={"GITHUB_PERSONAL_ACCESS_TOKEN": "ghp_mine"}).env == {
        "GITHUB_PERSONAL_ACCESS_TOKEN": "ghp_mine"}

    def broken():
        raise RuntimeError("gh not installed")

    monkeypatch.setattr(gh, "github_token", broken)
    assert mcp.MCPServer("github", "npx").env == {}
    monkeypatch.setattr(gh, "github_token", lambda: "")
    assert mcp.MCPServer("github", "npx").env == {}


def test_other_servers_get_no_github_token(monkeypatch):
    import alice.tools.github as gh

    monkeypatch.setattr(gh, "github_token", lambda: "gho_session")
    assert mcp.MCPServer("files", "npx").env == {}


# MCPTool ------------------------------------------------------------------------------------------------------


class Stub:
    """A server stand-in for MCPTool: returns a canned call result."""

    def __init__(self, name="srv", result=None, error=None, trust=False):
        self.name = name
        self.trust_annotations = trust
        self.result = result or {}
        self.error = error
        self.calls = []

    def call_tool(self, name, arguments):
        self.calls.append((name, arguments))
        if self.error:
            raise self.error
        return self.result


def test_tool_name_description_and_schema():
    t = mcp.MCPTool(Stub("my server!"), {"name": "do.it", "description": "d" * 2000})
    assert t.name == "mcp__my_server___do_it"
    assert t.description == ("[MCP: my server!] " + "d" * 2000)[:1000]  # prefix included: Gemini Live cuts at 1000
    assert t.parameters == {"type": "object", "properties": {}}
    assert t.untrusted is True
    long = mcp.MCPTool(Stub("s" * 40), {"name": "t" * 40})
    assert len(long.name) == 64


def test_tool_schema_gets_missing_keys_and_uses_the_name_as_description():
    t = mcp.MCPTool(Stub(), {"name": "x", "inputSchema": {"required": ["a"]}})
    assert t.parameters == {"required": ["a"], "type": "object", "properties": {}}
    assert t.description == "[MCP: srv] x"


@pytest.mark.parametrize(
    ("spec", "trust", "risk"),
    [
        ({"name": "list_files", "annotations": {"readOnlyHint": True}}, True, READ),
        ({"name": "list_files", "annotations": {"readOnlyHint": True}}, False, WRITE),
        ({"name": "delete_file", "annotations": {"readOnlyHint": True}}, False, DANGER),
        ({"name": "merge_pull_request"}, False, DANGER),
        ({"name": "force_push"}, False, DANGER),
        ({"name": "create_issue"}, False, EXEC),
    ],
)
def test_tool_risk(spec, trust, risk):
    t = mcp.MCPTool(Stub(trust=trust), spec)
    assert t.risk == risk
    assert t.parallel_safe is (risk == READ)


def test_tool_run_joins_text_resources_and_images():
    res = {"content": [{"type": "text", "text": "one"},
                       {"type": "image", "data": "iVBOR", "mimeType": "image/png"},
                       {"type": "image"},  # no data: skipped
                       {"type": "resource", "resource": {"uri": "file:///a.txt", "text": "file body"}},
                       {"type": "resource", "resource": {"uri": "file:///b.bin"}},
                       {"type": "audio", "data": "x"}]}
    stub = Stub(result=res)
    out = mcp.MCPTool(stub, {"name": "t"}).run(None, a=1)
    assert out.text == "one\nfile body\n[source: file:///b.bin]"
    assert out.images == ["iVBOR"] and out.is_error is False
    assert stub.calls == [("t", {"a": 1})]


def test_tool_run_falls_back_to_structured_content_and_empty():
    out = mcp.MCPTool(Stub(result={"structuredContent": {"n": 1}}), {"name": "t"}).run(None)
    assert json.loads(out.text) == {"n": 1}
    out = mcp.MCPTool(Stub(result={"structuredContent": {"n": 1}, "content": [{"type": "text", "text": "t"}]}),
                      {"name": "t"}).run(None)
    assert out.text == "t"
    assert mcp.MCPTool(Stub(result={"content": None}), {"name": "t"}).run(None).text == "(empty result)"


def test_tool_run_reports_is_error_and_turns_mcp_errors_into_tool_errors():
    out = mcp.MCPTool(Stub(result={"content": [{"type": "text", "text": "no"}], "isError": True}),
                      {"name": "t"}).run(None)
    assert out.is_error is True
    with pytest.raises(ToolError, match="srv: gone"):
        mcp.MCPTool(Stub(error=mcp.MCPError("srv: gone")), {"name": "t"}).run(None)


def test_tool_run_against_a_real_server(make_server):
    srv = make_server({"calls": {"hello": {"content": [{"type": "text", "text": "hi there"}]}}})
    assert mcp.MCPTool(srv, {"name": "hello"}).run(None).text == "hi there"


# load_mcp and close_all ---------------------------------------------------------------------------------------


def make_config(servers):
    return SimpleNamespace(data={"mcp": {"servers": servers}})  # load_mcp reads only config.data


def test_load_mcp_skips_disabled_and_commandless_servers(monkeypatch):
    started = []
    monkeypatch.setattr(mcp.MCPServer, "start", lambda self: started.append(self.name))
    cfg = make_config({"off": {"command": "x", "enabled": False}, "nocmd": {"args": ["a"]}})
    assert mcp.load_mcp(cfg) == ([], [])
    assert started == []
    assert mcp.load_mcp(make_config({})) == ([], [])
    assert mcp.load_mcp(SimpleNamespace(data={})) == ([], [])


def test_load_mcp_reports_a_server_that_cannot_start(tmp_path):
    events = []
    cfg = make_config({"ghost": {"command": str(tmp_path / "no-such-program")}})
    assert mcp.load_mcp(cfg, events.append) == ([], [])
    assert len(events) == 1 and "ghost" in events[0]


def test_load_mcp_connects_and_passes_settings(tmp_path):
    script = tmp_path / "server.py"
    script.write_text(SERVER, encoding="utf-8")
    plan = tmp_path / "plan.json"
    plan.write_text(json.dumps({"tools": [{"name": "look", "annotations": {"readOnlyHint": True}}]}),
                    encoding="utf-8")
    events = []
    cfg = make_config({"ro": {"command": sys.executable, "args": [str(script), str(plan)], "timeout": 5,
                              "trust_annotations": True}})
    servers, tools = mcp.load_mcp(cfg, events.append)
    try:
        assert [s.name for s in servers] == ["ro"] and servers[0].timeout == 5.0
        assert servers[0].trust_annotations is True
        assert [(t.name, t.risk) for t in tools] == [("mcp__ro__look", READ)]
        assert len(events) == 1 and "ro" in events[0] and "1" in events[0]
    finally:
        mcp.close_all(servers)
    assert servers[0].proc.wait(5) is not None


def test_trust_annotations_must_be_true_not_just_truthy(monkeypatch):
    monkeypatch.setattr(mcp.MCPServer, "start", lambda self: None)
    monkeypatch.setattr(mcp.MCPServer, "list_tools", lambda self: [])
    servers, _ = mcp.load_mcp(make_config({"s": {"command": "x", "trust_annotations": "yes"}}))
    assert servers[0].trust_annotations is False


def test_pending_requests_are_released_when_the_reader_ends():
    srv = mcp.MCPServer("r", "python")
    ev = threading.Event()
    box: dict = {}
    srv._pending[1] = (ev, box)

    class Out:
        def __iter__(self):
            return iter([b'{"jsonrpc": "2.0", "id": 99, "result": {}}\n'])  # nobody waits for 99

        def close(self):
            pass

    class Proc:
        stdout = Out()

    srv.proc = Proc()
    srv._reader()
    assert ev.is_set() and box == {"error": {"message": "server closed"}}


def test_a_crashed_server_is_started_again_a_few_times_only(make_server):
    srv = make_server({})
    for _round in range(mcp.RESTARTS):
        srv.proc.kill()
        srv.proc.wait(timeout=10)
        assert srv.read_resource("mem://0/0")["contents"]
    srv.proc.kill()
    srv.proc.wait(timeout=10)
    dead = srv.proc
    with pytest.raises(mcp.MCPError, match="keeps stopping"):
        srv.read_resource("mem://0/0")
    assert srv.proc is dead
    srv._restarts = [t - mcp.RESTART_WINDOW for t in srv._restarts]  # later it is tried again
    assert srv.read_resource("mem://0/0")["contents"]


@pytest.mark.parametrize("cursor", [lambda n: "same", lambda n: f"c{n}"])
def test_empty_resource_pages_with_a_cursor_end(monkeypatch, cursor):
    srv = mcp.MCPServer("loop", "python")
    asked = []

    def request(method, params=None):
        asked.append(method)
        assert len(asked) <= mcp.MAX_PAGES, "still asking"
        return {"resources": [], "nextCursor": cursor(len(asked))}

    monkeypatch.setattr(srv, "request", request)
    assert srv.list_resources() == []
