from __future__ import annotations

import copy

from alice.tools import (agentkit, apps, companions, blender, browser, computer, core, crawl, desktop, diagnostics, extras, files, findfiles, flight, game, github, guidetool, drawtool, soundtool, sketch, play,
                         gmail, groups, hands, home, images, meta, monitor, nowtool, patch, permshare, hooks_usage, phonecall, preview, react, review, selftool, sessions, shell, system, wake,
                         tasks, timelinetool, web, workflow, worktools)
from alice.tools.details import DETAILS, FLOWING_DETAILS
from alice.tools.base import Tool, ToolContext, ToolError, ToolResult


def builtin_tools() -> list[Tool]:
    found: list[Tool] = [*files.TOOLS, *patch.TOOLS, *shell.TOOLS, *web.TOOLS, *crawl.TOOLS, *system.TOOLS, *computer.TOOLS, *hands.TOOLS, *sketch.TOOLS, *play.TOOLS, *desktop.TOOLS,
            *browser.TOOLS, *blender.TOOLS, *meta.TOOLS, *groups.TOOLS, *core.TOOLS, *flight.TOOLS, *extras.TOOLS,
            *diagnostics.TOOLS, *tasks.TOOLS, *github.TOOLS, *home.TOOLS, *apps.TOOLS, *gmail.TOOLS, *game.TOOLS, *findfiles.TOOLS,
            *selftool.TOOLS, *review.TOOLS, *monitor.TOOLS, *wake.TOOLS, *sessions.TOOLS, *react.TOOLS, *permshare.TOOLS, *hooks_usage.TOOLS, *preview.TOOLS, *nowtool.TOOLS, *timelinetool.TOOLS, *phonecall.TOOLS, *agentkit.TOOLS, *companions.TOOLS, *workflow.TOOLS, *worktools.TOOLS, *images.TOOLS, *guidetool.TOOLS, *drawtool.TOOLS, *soundtool.TOOLS]
    for t in found:
        t.details = DETAILS.get(t.name, "")
    return found


def all_tools(config=None, emit=lambda s: None, host: str | None = None) -> list[Tool]:
    """Built-in tools + plugin tools (see alice/plugins.py).

    host: where the chat runs, this machine by default. A cloud chat (#1050) gets only the tools that don't need the
    PC and have a confined implementation (alice/tools/placement.py). In the browser (hosts.WEB) alice/places.py says
    which there are."""
    from alice import feature_flags, hosts, kasa, places, plugins

    from alice.connect import connector_tools

    cloud = hosts.is_cloud(hosts.this_host()) or host == hosts.CLOUD
    tools = builtin_tools()
    if kasa.switched_off(config):
        tools = [t for t in tools if t.name != "memory"]
    if config is not None and feature_flags.enabled("stream_commands", config):
        from alice.tools.computer import FLOWING_TASK

        for i, t in enumerate(tools):
            if t.name == "computer_task":  # a copy: the tools themselves are shared by every chat
                tools[i] = t = copy.copy(t)
                t.description, t.details = FLOWING_TASK, FLOWING_DETAILS
    if cloud:
        from alice.tools.placement import for_cloud

        return for_cloud(tools)
    tools = places.tools(tools)
    reserved = {t.name for t in tools} | set(groups.GROUPS) | {"all"}
    # Connections (TOML-defined services) before plugins: reserve their names for plugins too.
    conns = connector_tools(config, emit, reserved=reserved)
    reserved |= {t.name for t in conns}
    if places.is_limited():
        return tools + conns  # a plugin is a program
    plugins.load_plugins(config, emit, reserved=reserved)
    return tools + conns + plugins.plugin_tools()


def attach_mcp(agent, ctx: ToolContext, emit=lambda s: None, host: str | None = None) -> int:
    """Start MCP servers in config and add their tools to the agent. Not in a cloud chat (#1050): an MCP server is a
    program started on the machine, like a plugin."""
    from alice import hosts, places

    if hosts.is_cloud(hosts.this_host()) or host == hosts.CLOUD or places.is_limited():
        return 0
    from alice.mcp import load_mcp

    servers, tools = load_mcp(ctx.config, emit)
    ctx.state["mcp_servers"] = servers
    for t in tools:
        agent.tools[t.name] = t
    return len(tools)


HOOKS_WAIT = 1.5  # s; closing ALICE gives a background chat two seconds


def cleanup(ctx: ToolContext) -> None:
    from alice import hooks
    from alice.agent import NullUI

    agent = ctx.state.get("agent")
    said = len(getattr(agent, "messages", None) or []) - 1
    if said > 0 and type(getattr(agent, "ui", None)) is not NullUI:  # a chat somebody wrote in, not a job of ALICE's
        hooks.tell(ctx, "SessionEnd", lambda: {"session": str(ctx.state.get("session_id") or ""), "messages": said})
    if callable(off := ctx.state.pop("watch_hooks_off", None)):
        off()
    shell.cleanup(ctx)
    st = ctx.state.pop("core_store", None)
    if st is not None:
        st.close()
    browser.cleanup(ctx)
    from alice import plugins

    plugins.cleanup(ctx)
    from alice.mcp import close_all

    close_all(ctx.state.pop("mcp_servers", []))
    if isinstance(getattr(agent, "hooks", None), hooks.Hooks):  # `alice -p` ends right after this
        agent.hooks.finish(HOOKS_WAIT)


__all__ = ["Tool", "ToolContext", "ToolError", "ToolResult", "all_tools", "attach_mcp", "builtin_tools", "cleanup"]
