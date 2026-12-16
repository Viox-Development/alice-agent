"""Tools turned off in Settings → Tools (#1158): [agent] tools_off keeps a tool's definition away from the model and
refuses a call to it by name; the page's switch writes the list, one tool or a whole MCP server at a time."""

from __future__ import annotations

import copy
import os
import tomllib

import httpx
import pytest

from alice.agent import tool_is_off
from alice.app.server import AppServer, AppState
from alice.config import alice_home, set_config_value
from tests.conftest import FakeProvider, make_config
from tests.test_agent import make_agent, tool_call


@pytest.mark.parametrize("name,off,want", [
    ("read_file", ["read_file"], True), ("read_files", ["read_file"], False),
    ("mcp__gh__merge", ["mcp__gh__*"], True), ("mcp__ghx__merge", ["mcp__gh__*"], False), ("grep", [], False)])
def test_tool_is_off(name, off, want):
    assert tool_is_off(name, off) is want


def sent_names(agent):
    return {s["function"]["name"] for s in agent.tool_specs()}


@pytest.mark.parametrize("groups", ["auto", "all"])
def test_an_off_tool_is_not_sent(workdir, groups):
    agent, _, _ = make_agent(["ok"], workdir, tool_groups=groups, tools_off=["read_file", "web_*"])
    names = sent_names(agent)
    assert "read_file" not in names and not any(n.startswith("web_") for n in names) and "grep" in names


def test_a_bad_list_turns_nothing_off(workdir):
    agent, _, _ = make_agent(["ok"], workdir, tools_off="read_file")
    assert agent.tools_off() == [] and "read_file" in sent_names(agent)
    agent.config.agent["tools_off"] = ["read_file", 3, " "]
    assert agent.tools_off() == ["read_file"]


def test_a_call_by_name_is_refused_and_the_turn_goes_on(workdir):
    (workdir / "a.txt").write_text("secret", encoding="utf-8")
    agent, _, _ = make_agent([tool_call("read_file", {"path": "a.txt"}), "done"], workdir, tools_off=["read_file"])
    assert agent.run_turn("read a.txt") == "done"
    result = [m for m in agent.messages if m["role"] == "tool"][0]["content"]
    assert "turned the tool 'read_file' off" in result and "secret" not in result


def test_a_change_in_config_toml_applies_without_a_restart(workdir):
    from alice.config import load_config

    set_config_value("agent", "tools_off", [])
    cfg = load_config(alice_home() / "config.toml")
    agent, _, _ = make_agent(["ok"], workdir)
    agent.config = cfg
    assert "read_file" in sent_names(agent)
    path = alice_home() / "config.toml"
    set_config_value("agent", "tools_off", ["read_file"])
    st = path.stat()
    os.utime(path, (st.st_atime, st.st_mtime + 5))  # a coarse file clock may not see a write in the same second
    assert "read_file" not in sent_names(agent)


# ------------------------------------------------------------------------------------------------- the endpoint


@pytest.fixture
def app(workdir):
    cfg = make_config({"brain": ["a:m"], "fast": ["a:m"], "vision": ["a:m"]})
    prov = FakeProvider("a", lambda *a, **k: "ok")
    state = AppState(cfg, workdir, "auto", provider_factory=lambda pc: prov)
    srv = AppServer(state, owns_state=False).start()
    client = httpx.Client(base_url=srv.url.split("/?")[0], headers={"X-Alice-Token": state.token}, timeout=10)
    yield state, client
    client.close()
    srv.stop()
    state.shutdown()


def saved():
    return tomllib.loads((alice_home() / "config.toml").read_text(encoding="utf-8"))["agent"]["tools_off"]


def test_switch_writes_the_list_and_the_tools_list_shows_it(app):
    state, client = app
    assert client.post("/api/tools/switch", json={"name": "read_file", "on": False}).json() == {"ok": True}
    assert saved() == ["read_file"] and state.cfg.agent["tools_off"] == ["read_file"]
    tools = {t["name"]: t["off"] for t in client.get("/api/tools").json()}
    assert tools["read_file"] is True and tools["grep"] is False
    assert client.post("/api/tools/switch", json={"name": "read_file", "on": True}).json() == {"ok": True}
    assert saved() == []


def test_switch_refuses_an_unknown_tool(app):
    state, client = app
    r = client.post("/api/tools/switch", json={"name": "nope", "on": False})
    assert r.status_code == 404 and "no such tool" in r.json()["error"]


def test_a_whole_mcp_server(app):
    state, client = app
    tool = copy.copy(state.agent.tools["grep"])  # stands in for an MCP tool; only the name matters here
    tool.name = "mcp__gh__merge"
    state.agent.tools[tool.name] = tool
    assert client.post("/api/tools/switch", json={"name": "mcp__gh__*", "on": False}).json()["ok"]
    assert {t["name"]: t["off"] for t in client.get("/api/tools").json()}["mcp__gh__merge"] is True
    r = client.post("/api/tools/switch", json={"name": "mcp__gh__merge", "on": True})
    assert r.status_code == 400 and "whole MCP server" in r.json()["error"]
    assert client.post("/api/tools/switch", json={"name": "mcp__zz__*", "on": False}).status_code == 404


def test_a_gone_tool_can_still_be_taken_off_the_list(app):
    state, client = app
    state.cfg.agent["tools_off"] = ["old_tool"]
    set_config_value("agent", "tools_off", ["old_tool"])
    assert client.post("/api/tools/switch", json={"name": "old_tool", "on": True}).json() == {"ok": True}
    assert saved() == []


def test_the_page_has_a_switch_per_tool_and_per_mcp_server():
    from pathlib import Path

    js = (Path(__file__).resolve().parents[1] / "alice" / "app" / "static" / "settings-alice.js").read_text(
        encoding="utf-8")
    tools = js[js.index("SX_DRAW.tools = async"): js.index("function sxSkills(")]
    assert 'sxCall("/api/tools/switch", { name, on }' in tools
    assert "sxSwitch(!t.off, (on) => turn(t.name, on, t.name)" in tools and "off: !!t.off" in tools
    assert 'turn("mcp__" + srv + "__*", on, srv)' in tools
