"""Every built-in tool says whether it runs on the server or on the PC node (#1050)."""

from __future__ import annotations

from alice.tools import builtin_tools, placement
from alice.tools.base import NODE, SERVER, Tool


def test_every_builtin_tool_has_a_place():
    names = {t.name for t in builtin_tools()}
    missing = sorted(n for n in names if n not in placement.SERVER_TOOLS and n not in placement.NODE_TOOLS)
    assert missing == [], f"add these tools to alice/tools/placement.py: {missing}"


def test_no_tool_is_on_both_sides():
    assert placement.SERVER_TOOLS & placement.NODE_TOOLS == frozenset()


def test_table_names_only_existing_tools():
    names = {t.name for t in builtin_tools()}
    stale = sorted((placement.SERVER_TOOLS | placement.NODE_TOOLS) - names)
    assert stale == [], f"remove these names from alice/tools/placement.py: {stale}"


def test_place_reads_the_table():
    tools = {t.name: t for t in builtin_tools()}
    assert placement.place(tools["web_search"]) == SERVER
    assert placement.place(tools["memory"]) == SERVER
    assert placement.place(tools["run_command"]) == NODE
    assert placement.place(tools["computer"]) == NODE
    assert placement.place(tools["read_file"]) == NODE


def test_own_attribute_wins_over_the_table():
    class Remote(Tool):
        name = "run_command"
        where = SERVER

    assert placement.place(Remote()) == SERVER


def test_unknown_tool_runs_on_the_node():
    # Plugins, self-written tools and MCP tools may touch the machine, so the safe default is the PC.
    class Plugin(Tool):
        name = "someones_plugin"

    assert placement.place(Plugin()) == NODE


def test_bad_attribute_is_refused():
    class Odd(Tool):
        name = "odd"
        where = "cloud"

    try:
        placement.place(Odd())
    except ValueError as e:
        assert "odd" in str(e)
    else:
        raise AssertionError("expected ValueError")


def test_split_lists_both_sides():
    tools = builtin_tools()
    server, node = placement.split(tools)
    assert {t.name for t in server} | {t.name for t in node} == {t.name for t in tools}
    assert all(placement.place(t) == SERVER for t in server)
    assert all(placement.place(t) == NODE for t in node)
