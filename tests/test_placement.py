"""Every built-in tool says whether a cloud chat can use it or it needs the user's PC (#1050)."""

from __future__ import annotations

import pytest

from alice.tools import builtin_tools, placement
from alice.tools.base import ANYWHERE, PC, Tool


def test_every_builtin_tool_has_a_place():
    names = {t.name for t in builtin_tools()}
    missing = sorted(n for n in names if n not in placement.ANYWHERE_TOOLS and n not in placement.PC_TOOLS)
    assert missing == [], f"add these tools to alice/tools/placement.py: {missing}"


def test_no_tool_is_on_both_lists():
    assert placement.ANYWHERE_TOOLS & placement.PC_TOOLS == frozenset()


def test_table_names_only_existing_tools():
    names = {t.name for t in builtin_tools()}
    stale = sorted((placement.ANYWHERE_TOOLS | placement.PC_TOOLS) - names)
    assert stale == [], f"remove these names from alice/tools/placement.py: {stale}"


def test_place_reads_the_table():
    tools = {t.name: t for t in builtin_tools()}
    assert placement.place(tools["web_search"]) == ANYWHERE
    assert placement.place(tools["memory"]) == ANYWHERE
    # Files and the shell work in a cloud chat's own workspace.
    assert placement.place(tools["run_command"]) == ANYWHERE
    assert placement.place(tools["read_file"]) == ANYWHERE
    # The screen and the devices around the PC don't.
    assert placement.place(tools["computer"]) == PC
    assert placement.place(tools["wifi"]) == PC


def test_own_attribute_wins_over_the_table():
    class Cloudy(Tool):
        name = "computer"
        where = ANYWHERE

    assert placement.place(Cloudy()) == ANYWHERE


def test_unknown_tool_needs_the_pc():
    # Plugins, self-written tools and MCP tools may need the machine, so a cloud chat leaves them out by default.
    class Plugin(Tool):
        name = "someones_plugin"

    assert placement.place(Plugin()) == PC


def test_bad_attribute_is_refused():
    class Odd(Tool):
        name = "odd"
        where = "server"

    with pytest.raises(ValueError, match="odd"):
        placement.place(Odd())


def test_cloud_chat_gets_no_pc_tools():
    tools = builtin_tools()
    cloud = placement.for_cloud(tools)
    names = [t.name for t in cloud]
    assert names == [t.name for t in tools if t.name in placement.ANYWHERE_TOOLS & placement.CLOUD_ENABLED]
    assert all(t.cloud_only for t in cloud) and not any(t.cloud_only for t in tools)
    assert "run_command" in names
    assert not set(names) & placement.PC_TOOLS
