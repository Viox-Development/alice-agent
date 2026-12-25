"""The full description of every built-in tool, as the chat models read it (Tool.details).

The class of a tool holds a short one of at most 1000 characters: Gemini Live cuts there, and narrow models get it too. What
is said there must also hold here. One file per part of ALICE; tests/test_tool_details.py checks that every tool has one."""

from __future__ import annotations

from alice.tools.details import agents, code, daily, outside, screen

DETAILS: dict[str, str] = {**code.DETAILS, **agents.DETAILS, **outside.DETAILS, **screen.DETAILS, **daily.DETAILS}
FLOWING_DETAILS = screen.FLOWING_TASK
