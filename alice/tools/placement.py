"""Which tools need the user's PC, and which work wherever a chat runs (#1050).

A chat runs where it was started and does all its work there: a chat started on the PC uses the PC, a cloud chat
uses its own workspace on the server and never touches the PC. So the question for each tool is whether it can run
in a cloud chat at all.

ANYWHERE tools work in any ALICE: the network, ALICE's own data, and files, shell and git inside the chat's own
working folder (on the PC that's the user's folder, in the cloud the chat's workspace). PC tools need a real desktop
or the devices around it: screen, mouse and keyboard, windows, the user's browser and apps, games, home network.
A cloud chat leaves PC tools out.

Nothing reads this yet. A tool can override its row with `where = ...` (alice/tools/base.py). Tools that aren't built
in (plugins, self-written tools, MCP) default to PC: they may need the machine, and leaving them out of a cloud chat is
the safe side. tests/test_placement.py checks that every built-in tool is listed here once.
"""

from __future__ import annotations

from collections.abc import Iterable

from alice.tools.base import ANYWHERE, PC, Tool

ANYWHERE_TOOLS: frozenset[str] = frozenset({
    # The agent managing itself: plans, todo, memory, subagents, skills, questions to the user.
    "agent_defs", "ask_user", "enter_plan_mode", "exit_plan_mode", "feedback", "load_tools", "memory", "next_step",
    "skill", "subagents", "suggest_task", "task", "todo_write",
    # Other model calls and orchestration.
    "advisor", "code_review", "council", "run_plan", "session", "task_control", "team", "workflow",
    # Network.
    "generate_image", "http_request", "web_crawl", "web_fetch", "web_search", "weather", "gmail", "share",
    # Files, code and the shell in the chat's own working folder.
    "apply_patch", "code_intel", "edit_file", "file_ops", "glob", "grep", "list_dir", "multi_edit", "notebook_edit",
    "read_file", "write_file", "send_file", "make_tool", "git", "github", "test_run",
    "run_command", "process_output", "process_stop", "process_wait", "process_kill", "process_list", "system_info",
    "hooks", "monitor", "mcp_resources",
    # ALICE's own background work and data: tasks, rules, feeds, notes, the action log.
    "action_log", "feeds", "metrics", "rules", "schedule", "notes",
    # Companions, state and talking to the user.
    "app_state", "service_diagnose", "buddy", "kairos", "notify", "now", "permissions", "phone_call", "react", "usage",
})

PC_TOOLS: frozenset[str] = frozenset({
    # Screen, mouse and keyboard, windows, the user's browser and apps.
    "app", "browser", "clipboard", "computer", "computer_task", "reflex", "ui_act", "ui_elements", "windows",
    "media", "youtube", "blender", "preview", "timeline",
    # The user's own files and projects across the PC, and the PC's health report.
    "find_files", "projects", "report",
    # Games and flight sims.
    "dcs_wingman", "flight", "game",
    # The PC itself, the home network and devices around it.
    "android", "pc", "tv", "wifi",
})


def place(tool: Tool) -> str:
    """ANYWHERE or PC for one tool: its own `where`, else its row here, else PC."""
    own = getattr(tool, "where", "")
    if own:
        if own not in (ANYWHERE, PC):
            raise ValueError(f"tool {tool.name!r}: where must be {ANYWHERE!r} or {PC!r}, not {own!r}")
        return own
    if tool.name in ANYWHERE_TOOLS:
        return ANYWHERE
    return PC


def for_cloud(tools: Iterable[Tool]) -> list[Tool]:
    """The tools a cloud chat gets: everything that doesn't need the PC, in the given order."""
    return [t for t in tools if place(t) == ANYWHERE]
