"""Exporting one chat as Markdown (#573): chat_markdown and the /api/session/export route."""

from __future__ import annotations

import json

import httpx
import pytest

from alice import i18n
from alice import session as sess
from alice.app.server import AppServer, AppState, chat_markdown, display_history
from tests.conftest import FakeProvider, make_config

SYSTEM = "You are ALICE. SECRET-SYSTEM-PROMPT"


def fake_messages() -> list[dict]:
    """A small chat: system prompt, a question with a pasted image, one tool call, a nudge and a screenshot."""
    return [
        {"role": "system", "content": SYSTEM},
        {"role": "user", "content": "How many lines does notes.txt have?", "_user_images": 1},
        {"role": "assistant", "content": "", "tool_calls": [
            {"id": "c1", "type": "function", "function": {"name": "bash", "arguments": json.dumps({"command": "wc -l notes.txt"})}}]},
        {"role": "tool", "tool_call_id": "c1", "content": "42 notes.txt"},
        {"role": "user", "content": "INTERNAL-NUDGE: keep going", "_nudge": True},
        {"role": "user", "content": [{"type": "image_url", "image_url": {"url": "data:image/png;base64,AAAA"}}], "_image": True},
        {"role": "assistant", "content": "notes.txt has **42** lines."},
    ]


def test_turns_tool_call_and_image_note():
    md = chat_markdown("Line count", display_history(fake_messages()))
    assert md.startswith("# Line count\n")
    assert "## You\n\nHow many lines does notes.txt have?\n" in md
    assert "*(1 image(s) left out)*" in md
    assert "## ALICE\n\nnotes.txt has **42** lines.\n" in md
    assert "<details><summary>Tool: bash" in md
    assert "```\n42 notes.txt\n```" in md and "</details>" in md
    # The question comes before the tool call, and the tool call before the answer.
    assert md.index("## You") < md.index("<details>") < md.index("notes.txt has")


def test_internal_messages_are_left_out():
    md = chat_markdown("t", display_history(fake_messages()))
    assert "SECRET-SYSTEM-PROMPT" not in md
    assert "INTERNAL-NUDGE" not in md
    assert "base64" not in md
    assert md.count("## You") == 1 and md.count("## ALICE") == 1


def test_long_results_are_trimmed_and_backticks_cannot_close_the_block():
    items = [{"type": "tool", "name": "read", "summary": "<a.md>", "text": "```py\nx = 1\n```\n" + "y" * 3000,
              "is_error": True}]
    md = chat_markdown("t", items, result_chars=100)
    assert "<summary>Tool: read: &lt;a.md&gt; (error)</summary>" in md
    assert "````\n```py" in md  # a longer fence around a result that holds ```
    assert "more characters]" in md and "y" * 200 not in md


def test_empty_title_and_turkish_headings(monkeypatch):
    monkeypatch.setenv("ALICE_LANG", "tr")
    i18n.set_language(None)
    md = chat_markdown("", [{"type": "user", "text": "merhaba"}, {"type": "assistant", "text": "selam"}])
    assert md.startswith("# ALICE sohbeti\n") and "## Sen\n\nmerhaba" in md and "## ALICE\n\nselam" in md


@pytest.fixture
def client(workdir):
    state = AppState(make_config({"brain": ["a:m"], "fast": ["a:m"], "vision": ["a:m"]}, stream=False), workdir, "auto",
                     provider_factory=lambda pc: FakeProvider("a", lambda *a, **k: "ok"))
    srv = AppServer(state).start()
    c = httpx.Client(base_url=srv.url.split("/?")[0], headers={"X-Alice-Token": state.token}, timeout=10)
    yield c, workdir
    srv.stop()


def test_export_route_returns_the_saved_chat(client):
    c, workdir = client
    sid = "20261211-120000-abcdef"
    # A session file stores the messages without the system prompt.
    (sess.sessions_dir() / f"{sid}.json").write_text(
        json.dumps({"cwd": str(workdir), "saved": 0, "messages": fake_messages()[1:]}), encoding="utf-8")
    r = c.get("/api/session/export", params={"id": sid}).json()
    assert r["ok"] and r["title"] == "How many lines does notes.txt have?"
    assert "<details><summary>Tool: bash" in r["markdown"] and "INTERNAL-NUDGE" not in r["markdown"]
    sess.set_meta(sid, title="Notes")
    r = c.get("/api/session/export", params={"id": sid}).json()
    assert r["title"] == "Notes" and r["markdown"].startswith("# Notes\n")


def test_export_route_refuses_bad_and_unknown_ids(client):
    c, _ = client
    assert c.get("/api/session/export", params={"id": "../../etc/passwd"}).status_code == 404
    assert c.get("/api/session/export", params={"id": "20261211-000000-nothere"}).status_code == 404
