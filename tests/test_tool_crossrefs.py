"""Tool descriptions and the prompts that steer the model to tools must point at things that exist.

A description that names a retired action, a wrong result marker or a tool that is not there sends the model into
calls that fail. These checks pin the cross references so a rename or a retired feature shows up here first.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

from alice import prompts
from alice.connect.manifest import load_file
from alice.connect.tool import ConnectTool
from alice.providers.thinking import BACKGROUND_HEADS
from alice.tools import builtin_tools
from alice.tools.details import FLOWING_DETAILS
from alice.voice import assistant

TOOLS = builtin_tools()
BY_NAME = {t.name: t for t in TOOLS}
BUILTIN_CONNECTORS = sorted((Path(__file__).parent.parent / "alice" / "connect" / "builtin").glob("*.toml"))


def _texts() -> list[tuple[str, str]]:
    """Every model-facing text that tells the model which tool to call: tool and parameter descriptions and the
    chat and voice prompts."""
    out = [("SYSTEM_PROMPT", prompts.SYSTEM_PROMPT), ("MEMORY_RULE", prompts.MEMORY_RULE), ("VOICE_PROMPT", assistant.VOICE_PROMPT),
           ("computer_task (flowing)", FLOWING_DETAILS)]
    for t in TOOLS:
        out += [(t.name, t.description), (f"{t.name} (full)", t.details)]
        for k, p in ((t.parameters or {}).get("properties") or {}).items():
            out.append((f"{t.name}.{k}", str(p.get("description", ""))))
    return out


# Calls that no longer exist: the memory tool takes beyin args since the vault replaced the old engine, follow-ups
# were retired with it, and the subagent result marker is English.
STALE = ("memory action=", "action=followup", "action=forget", "Alt ajan", "search_chats")


@pytest.mark.parametrize("stale", STALE)
def test_no_retired_calls_are_suggested(stale):
    hits = [where for where, text in _texts() if stale in text]
    assert not hits, f"{stale!r} is still suggested in: {hits}"


def test_tool_action_references_name_real_actions():
    """'X action=Y' in any description or prompt: X is a tool with an action parameter and Y one of its values."""
    rx = re.compile(r"\b([a-z][a-z0-9_]+) action=([a-z_]+)")
    bad = []
    for where, text in _texts():
        for tool, action in rx.findall(text):
            t = BY_NAME.get(tool)
            if t is None:
                continue  # prose such as "the action=open form"; only tool names are checked
            enum = (((t.parameters or {}).get("properties") or {}).get("action") or {}).get("enum")
            if enum is None or action not in enum:
                bad.append(f"{where}: {tool} action={action}")
    assert not bad, bad


def test_memory_guidance_uses_beyin_args():
    """The memory tool runs beyin commands; prompts that teach it show the args form."""
    assert "args" in ((BY_NAME["memory"].parameters or {}).get("properties") or {})
    for text in (prompts.MEMORY_RULE, assistant.VOICE_PROMPT, BY_NAME["memory"].description):
        assert '["context"' in text or "['context'" in text


@pytest.mark.parametrize("name", ["task", "run_command", "session"])
def test_background_result_markers_match_the_code(name):
    """A description that tells the model what a finished background job looks like quotes a real marker."""
    quoted = re.findall(r"'(\[[A-Z][^']*\])", BY_NAME[name].description)
    assert quoted, f"{name} no longer says how its result comes back"
    for q in quoted:
        assert q.startswith(BACKGROUND_HEADS), f"{name}: {q!r} is not one of {BACKGROUND_HEADS}"


def test_named_alternatives_exist():
    """'use X' pointers in descriptions name a tool, parameter or action that exists (catches renames and typos)."""
    known = set(BY_NAME) | {"spotify", "google_calendar", "google_workspace", "discord", "steam", "youtube"}
    for t in TOOLS:  # parameter names and enum values are fine to point at too ("use review_reply", "with allowed_domains")
        for k, p in ((t.parameters or {}).get("properties") or {}).items():
            known |= {k, *map(str, p.get("enum") or [])}
    rx = re.compile(r"\b(?:use|Use|prefer|try|with|via|then|load) (?:the )?([a-z]+_[a-z_]+)\b")
    bad = sorted({f"{where}: {n}" for where, text in _texts() for n in rx.findall(text)
                  if n not in known and not n.endswith(("_id", "_ids", "_path", "_url", "_name"))})
    assert not bad, bad


@pytest.mark.parametrize("path", BUILTIN_CONNECTORS, ids=lambda p: p.stem)
def test_builtin_connector_descriptions_fit(path):
    """A connector's tool description (summary, action list and the not-connected note) fits the 1000-character
    limit that Gemini Live cuts tool descriptions at."""
    t = ConnectTool(load_file(path))
    assert len(t.description) <= 1000, (t.name, len(t.description))

