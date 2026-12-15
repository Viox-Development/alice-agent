"""/api/history?brief=1: the phone's history without tool results, which it never shows."""

from __future__ import annotations

import json

import httpx
import pytest

from alice.app.server import STATIC, AppServer, AppState
from tests.conftest import FakeProvider, make_config


@pytest.fixture
def app(workdir):
    cfg = make_config({"brain": ["a:m"], "fast": ["a:m"], "vision": ["a:m"]})
    prov = FakeProvider("a", lambda *a, **k: "ok")
    st = AppState(cfg, workdir, "auto", provider_factory=lambda pc: prov)
    srv = AppServer(st, owns_state=False).start()
    client = httpx.Client(base_url=srv.url.split("/?")[0], headers={"X-Alice-Token": st.token}, timeout=10)
    yield st, client
    client.close()
    srv.stop()
    st.shutdown()


def _chat(st) -> None:
    call = {"id": "c1", "type": "function", "function": {"name": "read_file", "arguments": json.dumps({"path": "a.txt"})}}
    bad = {"id": "c2", "type": "function", "function": {"name": "shell", "arguments": json.dumps({"command": "x"})}}
    st.agent.messages[1:] = [
        {"role": "user", "content": "read a.txt"},
        {"role": "assistant", "content": "Reading it.", "tool_calls": [call, bad]},
        {"role": "tool", "tool_call_id": "c1", "content": "x" * 12000,
         "_files": [{"path": "/tmp/a.txt", "name": "a.txt"}]},
        {"role": "tool", "tool_call_id": "c2", "content": "ERROR: no such command"},
        {"role": "assistant", "content": "Done."},
    ]


def test_brief_history_drops_tool_results_and_keeps_the_rest(app):
    st, c = app
    _chat(st)
    full = c.get("/api/history").json()
    brief = c.get("/api/history", params={"brief": "1"}).json()
    tools = [it for it in brief if it["type"] == "tool"]
    assert [t["name"] for t in tools] == ["read_file", "shell"]
    assert all("text" not in t for t in tools)
    assert tools[0]["files"] == [{"path": "/tmp/a.txt", "name": "a.txt"}] and tools[1]["is_error"] is True
    # everything else is the same as the full history
    assert [{k: v for k, v in it.items() if k != "text"} if it["type"] == "tool" else it for it in full] == brief
    assert any(it.get("text") == "x" * 12000 for it in full)


def test_phone_asks_for_the_brief_history():
    m = (STATIC / "m.js").read_text(encoding="utf-8")
    load = m[m.index("async function loadHistory()"):]
    assert '"/api/history?brief=1&sid="' in load[:load.index("\n}\n")]
