"""A cloud chat gets only the tools that don't need the PC, plus the connections (#1050)."""

from __future__ import annotations

from alice import plugins
from alice.tools import all_tools, attach_mcp, builtin_tools, placement
from alice.tools.base import ANYWHERE


def test_a_pc_chat_gets_every_tool():
    names = {t.name for t in all_tools(host="pc:0123456789ab")}
    assert {t.name for t in builtin_tools()} <= names


def test_a_cloud_chat_gets_no_pc_tool():
    names = {t.name for t in all_tools(host="cloud")}
    assert names & placement.PC_TOOLS == set()
    assert {"web_search", "memory", "run_command", "read_file"} <= names
    builtin = {t.name for t in builtin_tools()}
    assert names & builtin == {t.name for t in placement.for_cloud(builtin_tools())}


def test_the_host_comes_from_this_machine_by_default(monkeypatch):
    monkeypatch.setenv("ALICE_HOST", "cloud")
    assert {t.name for t in all_tools()} & placement.PC_TOOLS == set()


def test_connections_work_in_a_cloud_chat():
    from alice.connect import connector_tools
    from alice.connect.tool import ConnectTool

    assert ConnectTool.where == ANYWHERE
    conns = {t.name for t in connector_tools(None, lambda s: None, reserved=set())}
    assert conns and conns <= {t.name for t in all_tools(host="cloud")}


def test_plugins_are_not_loaded_in_a_cloud_chat(monkeypatch):
    loaded = []
    monkeypatch.setattr(plugins, "load_plugins", lambda *a, **k: loaded.append(1))
    all_tools(host="cloud")
    assert loaded == []
    all_tools(host="pc:0123456789ab")
    assert loaded == [1]


def test_mcp_servers_are_not_started_in_a_cloud_chat(monkeypatch):
    import alice.mcp

    started = []
    monkeypatch.setattr(alice.mcp, "load_mcp", lambda config, emit: started.append(1) or ([], []))

    class Ctx:
        config = None
        state: dict = {}

    assert attach_mcp(object(), Ctx(), host="cloud") == 0
    assert started == []
    attach_mcp(object(), Ctx(), host="pc:0123456789ab")
    assert started == [1]
