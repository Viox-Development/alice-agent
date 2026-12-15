"""Where each tool runs once ALICE is split into an always-on server and the PC as an optional node (#1050).

SERVER tools need only the network and ALICE's own data (chats, memory, tasks, connections, provider keys), so they keep
working while the PC is off. NODE tools need the machine itself: screen, mouse and keyboard, files, shell, browser,
games, home devices. When no node is connected they are unavailable.

Nothing reads this yet; today server and node are the same process. A tool can override its row with `where = ...`
(alice/tools/base.py). Tools that aren't built in (plugins, self-written tools, MCP) default to NODE: they may touch the
machine, and the safe side is the PC. tests/test_placement.py checks that every built-in tool is listed here once.
"""

from __future__ import annotations

from collections.abc import Iterable

from alice.tools.base import NODE, SERVER, Tool

SERVER_TOOLS: frozenset[str] = frozenset({
    # The agent managing itself: plans, todo, memory, subagents, skills, questions to the user.
    "agent_defs", "ask_user", "enter_plan_mode", "exit_plan_mode", "feedback", "load_tools", "memory", "next_step",
    "skill", "subagents", "suggest_task", "task", "todo_write",
    # Other model calls and orchestration: they call tools, but run no machine work themselves.
    "advisor", "code_review", "council", "run_plan", "session", "task_control", "team", "workflow",
    # Network only.
    "generate_image", "http_request", "web_crawl", "web_fetch", "web_search", "weather",
    # Connections and the user's own data.
    "gmail", "notes",
    # Background brain: scheduled tasks, rules, feeds, the action log, metrics already collected.
    "action_log", "feeds", "metrics", "rules", "schedule",
    # Companions, state and talking to the user's devices.
    "app_state", "buddy", "kairos", "notify", "now", "permissions", "phone_call", "react", "usage",
})

NODE_TOOLS: frozenset[str] = frozenset({
    # Files and code in the user's folders.
    "apply_patch", "code_intel", "edit_file", "file_ops", "find_files", "glob", "grep", "list_dir", "multi_edit",
    "notebook_edit", "read_file", "write_file", "send_file", "share", "projects", "make_tool", "preview",
    "git", "github",
    # Shell, processes, the machine's own state.
    "run_command", "process_output", "process_stop", "process_wait", "process_kill", "process_list", "system_info",
    "service_diagnose", "test_run", "hooks", "monitor", "report",
    # Screen, mouse and keyboard, windows, the browser, apps.
    "app", "browser", "clipboard", "computer", "computer_task", "reflex", "ui_act", "ui_elements", "windows",
    "media", "youtube", "blender", "timeline",
    # Games and flight sims.
    "dcs_wingman", "flight", "game",
    # The PC, home network and devices around it.
    "android", "pc", "tv", "wifi",
    # MCP servers run as local processes (per-server placement comes later in #1050).
    "mcp_resources",
})


def place(tool: Tool) -> str:
    """SERVER or NODE for one tool: its own `where`, else its row here, else NODE."""
    own = getattr(tool, "where", "")
    if own:
        if own not in (SERVER, NODE):
            raise ValueError(f"tool {tool.name!r}: where must be {SERVER!r} or {NODE!r}, not {own!r}")
        return own
    if tool.name in SERVER_TOOLS:
        return SERVER
    return NODE


def split(tools: Iterable[Tool]) -> tuple[list[Tool], list[Tool]]:
    """The given tools as (server tools, node tools), keeping their order."""
    server: list[Tool] = []
    node: list[Tool] = []
    for t in tools:
        (server if place(t) == SERVER else node).append(t)
    return server, node
