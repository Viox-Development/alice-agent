"""A broken or hostile MCP server, or a bad server entry in config.toml, no longer stops ALICE from starting.

Before, load_mcp caught only MCPError and OSError: a tool without a name, an answer that wasn't an object, an
error that was a plain string or a timeout that wasn't a number raised out of start-up. A server that always sent
a nextCursor kept start-up waiting forever, and two tools that shared a name after cleaning replaced each other.
"""

from __future__ import annotations

import json
import sys
import textwrap
from types import SimpleNamespace

import pytest

from alice import mcp

SERVER = textwrap.dedent(
    r'''
    import json, sys
    plan = json.load(open(sys.argv[1], encoding="utf-8"))
    pages = 0
    for raw in sys.stdin:
        msg = json.loads(raw)
        if "id" not in msg:
            continue
        m, rid = msg["method"], msg["id"]
        if m == "initialize":
            out = {"result": plan.get("init", {"serverInfo": {"name": "bad"}})}
        elif m == "tools/list":
            pages += 1
            out = plan["tools_list"]
            if plan.get("count_pages"):
                out = {"result": {"tools": [{"name": f"t{pages}"}]}}
                if pages < 300:  # stop at last, so an unfixed client ends with 300 tools rather than hanging
                    out["result"]["nextCursor"] = "again"
        elif m == "tools/call":
            out = {"result": plan.get("call", {})}
        else:
            out = {"error": {"code": -32601, "message": "no"}}
        sys.stdout.write(json.dumps({"jsonrpc": "2.0", "id": rid, **out}) + "\n")
        sys.stdout.flush()
    '''
)


@pytest.fixture
def load(tmp_path):
    script = tmp_path / "bad_server.py"
    script.write_text(SERVER, encoding="utf-8")
    loaded: list[mcp.MCPServer] = []

    def run(plans: dict, extra: dict | None = None, timeout: float = 10):
        servers = {}
        for name, plan in plans.items():
            f = tmp_path / f"{name}.json"
            f.write_text(json.dumps(plan), encoding="utf-8")
            servers[name] = {"command": sys.executable, "args": [str(script), str(f)], "timeout": timeout}
        servers.update(extra or {})
        events: list[str] = []
        srvs, tools = mcp.load_mcp(SimpleNamespace(data={"mcp": {"servers": servers}}), events.append)
        loaded.extend(srvs)
        return srvs, tools, events

    yield run
    mcp.close_all(loaded)


GOOD = {"tools_list": {"result": {"tools": [{"name": "ok"}]}}}


@pytest.mark.parametrize(
    "plan",
    [
        {"tools_list": {"result": ["not", "an", "object"]}},
        {"tools_list": {"error": "plain string error"}},
        {"init": "hello", "tools_list": GOOD["tools_list"]},
    ],
)
def test_a_broken_server_is_skipped_and_the_others_still_load(load, plan):
    srvs, tools, events = load({"bad": plan, "good": GOOD})
    assert [s.name for s in srvs] == ["good"]
    assert [t.name for t in tools] == ["mcp__good__ok"]
    assert len(events) == 2


def test_plain_string_errors_and_non_object_results_are_mcp_errors(load):
    srvs, tools, events = load({"bad": {"tools_list": {"error": "plain string error"}}})
    assert srvs == [] and tools == []
    assert "plain string error" in events[0]
    srvs, tools, events = load({"bad2": {"tools_list": {"result": [1]}}})
    assert "tools/list answered with list, not an object" in events[0]


def test_a_tools_field_that_is_not_a_list_gives_no_tools(load):
    srvs, tools, events = load({"odd": {"tools_list": {"result": {"tools": "nope"}}}})
    assert [s.name for s in srvs] == ["odd"] and tools == []


def test_tools_without_a_usable_name_are_dropped(load):
    listed = [{"name": "keep"}, {"description": "no name"}, {"name": ""}, {"name": 5}, "just text", None,
              {"name": "odd_schema", "inputSchema": "not a schema", "description": 7}]
    srvs, tools, events = load({"mixed": {"tools_list": {"result": {"tools": listed}}}})
    assert [t.name for t in tools] == ["mcp__mixed__keep", "mcp__mixed__odd_schema"]
    odd = tools[1]
    assert odd.parameters == {"type": "object", "properties": {}}
    assert odd.description == "[MCP: mixed] odd_schema"
    assert events == [mcp._("MCP '{name}' connected: {n} tools", name="mixed", n=2)]


def test_a_server_that_repeats_its_cursor_does_not_hang_start_up(load):
    srvs, tools, events = load({"loop": {"tools_list": {}, "count_pages": True}})
    assert [t.name for t in tools] == ["mcp__loop__t1", "mcp__loop__t2"]


def test_new_cursors_forever_stop_at_the_page_cap(monkeypatch):
    calls = []

    def request(self, method, params=None):
        calls.append(params)
        return {"tools": [{"name": f"t{len(calls)}"}], "nextCursor": f"c{len(calls)}"}

    monkeypatch.setattr(mcp.MCPServer, "request", request)
    monkeypatch.setattr(mcp, "MAX_PAGES", 5)
    assert len(mcp.MCPServer("s", "x").list_tools()) == 5 and len(calls) == 5


def test_bad_server_entries_in_config_are_skipped(load):
    srvs, tools, events = load({"good": GOOD}, extra={
        "not_a_table": "npx something",
        "bad_timeout": {"command": sys.executable, "timeout": "soon"},
    })
    assert [s.name for s in srvs] == ["good"]
    assert any("bad_timeout" in e for e in events)


def test_tools_that_share_a_name_after_cleaning_both_stay(load):
    listed = [{"name": "a.b"}, {"name": "a_b"}, {"name": "a b"}]
    srvs, tools, events = load({"s": {"tools_list": {"result": {"tools": listed}}}})
    assert [t.name for t in tools] == ["mcp__s__a_b", "mcp__s__a_b_2", "mcp__s__a_b_3"]
    assert [t.remote_name for t in tools] == ["a.b", "a_b", "a b"]


def test_servers_whose_names_clean_to_the_same_name_keep_all_tools(load):
    srvs, tools, events = load({"my.files": GOOD, "my_files": GOOD})
    assert [t.name for t in tools] == ["mcp__my_files__ok", "mcp__my_files__ok_2"]
    assert tools[0].server is not tools[1].server


def test_unique_name_keeps_64_characters():
    taken: set[str] = set()
    name = "mcp__" + "x" * 59
    assert mcp._unique_name(name, taken) == name
    second = mcp._unique_name(name, taken)
    assert second.endswith("_2") and len(second) == 64


def test_tool_results_with_odd_content_are_read_safely():
    class Srv:
        name = "s"
        trust_annotations = False

        def __init__(self, res):
            self.res = res

        def call_tool(self, name, args):
            return self.res

    assert mcp.MCPTool(Srv({"content": "just a string"}), {"name": "t"}).run(None).text == "(empty result)"
    out = mcp.MCPTool(Srv({"content": ["x", None, {"type": "text", "text": "kept"}]}), {"name": "t"}).run(None)
    assert out.text == "kept"


def test_a_schema_from_the_server_is_not_changed_in_place():
    schema = {"required": ["a"]}
    mcp.MCPTool(SimpleNamespace(name="s", trust_annotations=False), {"name": "t", "inputSchema": schema})
    assert schema == {"required": ["a"]}
