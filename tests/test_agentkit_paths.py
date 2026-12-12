"""alice/tools/agentkit.py, phonecall.py and tools/__init__.py: the branches the main tests don't reach."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from alice import tools as tools_pkg
from alice.mcp import MCPError
from alice.tools import ToolContext
from alice.tools.agentkit import Advisor, McpResources, Notify
from alice.tools.base import ToolError
from alice.tools.phonecall import PhoneCall
from tests.conftest import make_config


@pytest.fixture
def ctx(workdir):
    return ToolContext(cwd=workdir, config=make_config({"brain": ["a:m"]}))


def test_notify_summary_and_desktop_fallback(ctx, monkeypatch):
    from alice.core import notify as nt

    assert Notify().summary({"title": "x" * 100}) == "x" * 80
    monkeypatch.setattr(nt, "ACTIVE", None)
    sent = []
    monkeypatch.setattr(nt, "desktop_notify", lambda n: sent.append(n) or True)
    assert Notify().run(ctx, " Bitti ", severity="loud").text == "notification sent (desktop)"
    assert sent[0].title == "Bitti" and sent[0].severity == "info"
    monkeypatch.setattr(nt, "desktop_notify", lambda n: False)
    with pytest.raises(ToolError, match="could not send"):
        Notify().run(ctx, "x")


class Srv:
    def __init__(self, name, items=None, res=None, error=None):
        self.name, self.items, self.res, self.error = name, items, res, error

    def list_resources(self):
        if self.error:
            raise MCPError(self.error)
        return self.items

    def read_resource(self, uri):
        if self.error:
            raise MCPError(self.error)
        return self.res


def test_mcp_list_skips_broken_entries_and_failing_servers(ctx):
    ctx.state["mcp_servers"] = [Srv("a", error="down"),
                                Srv("b", items=["metin", None, {"uri": "file:///b", "name": "B"}]),
                                Srv("c", items={"uri": "x"})]
    out = McpResources().run(ctx, "list").text
    assert "## a: could not list resources (down)" in out
    assert "## b (1)\n- file:///b — B" in out and "## c (0)" in out
    with pytest.raises(ToolError, match="no MCP servers connected: z"):
        McpResources().run(ctx, "list", server="z")


def test_mcp_read_branches(ctx):
    tool = McpResources()
    ctx.state["mcp_servers"] = [Srv("a")]
    with pytest.raises(ToolError, match="read needs uri"):
        tool.run(ctx, "read")
    with pytest.raises(ToolError, match="unknown action"):
        tool.run(ctx, "delete")
    ctx.state["mcp_servers"] = [Srv("a", error="no such"), Srv("b", error="gone")]
    with pytest.raises(ToolError, match="no such; gone"):
        tool.run(ctx, "read", uri="u")
    res = {"contents": ["metin", {"blob": "AAAA", "mimeType": "image/png"}, {"blob": "QUJD", "mimeType": "application/pdf"},
                        {"text": "y" * 60001}]}
    ctx.state["mcp_servers"] = [Srv("a", error="no"), Srv("b", res=res)]
    r = tool.run(ctx, "read", uri="u")
    assert r.images == ["AAAA"] and r.text.startswith("[binary content: application/pdf, 4 bytes base64]")
    assert r.text.endswith("… (shortened)")


@pytest.mark.parametrize("res", [None, "metin", {"contents": "metin"}, {"contents": [{"other": 1}]}])
def test_mcp_read_bad_reply_is_empty(ctx, res):
    ctx.state["mcp_servers"] = [Srv("a", res=res)]
    assert McpResources().run(ctx, "read", uri="u").text == "(empty resource)"


def test_advisor_needs_router_and_skips_broken_messages(tmp_path):
    cfg = make_config({"brain": ["a:m"]})
    cfg.data["agent"]["advisor"] = "a:big"
    ctx = ToolContext(cwd=tmp_path, config=cfg)
    with pytest.raises(ToolError, match="can't be used here"):
        Advisor().run(ctx, "?")
    sent = []

    class R:
        def chat(self, role, messages, **kw):
            sent.append(messages)
            return SimpleNamespace(text=None)

    ctx = ToolContext(cwd=tmp_path, config=cfg, router=R())
    ctx.state["agent"] = SimpleNamespace(messages=["metin", {"role": "user", "content": "a", "_image": True},
                                                   {"role": "user", "content": "b"}])
    assert Advisor().run(ctx, "?").text == "[advisor: a:big]\n(no answer)"
    assert [m["content"] for m in sent[0]][:1] == ["b"] and len(sent[0]) == 2


def test_phone_call(ctx, monkeypatch):
    from alice.app import call

    monkeypatch.setattr(call, "current", lambda: None)
    with pytest.raises(ToolError, match="phone bridge is off"):
        PhoneCall().run(ctx, "Selam")
    rings = []

    class Mgr:
        def __init__(self, reply):
            self.reply = reply

        def ring(self, reason, message):
            rings.append((reason, message))
            return self.reply

    monkeypatch.setattr(call, "current", lambda: Mgr({"ok": False, "error": "there is already a call"}))
    with pytest.raises(ToolError, match="already a call"):
        PhoneCall().run(ctx, "Selam")
    monkeypatch.setattr(call, "current", lambda: Mgr({"ok": False}))
    with pytest.raises(ToolError, match="could not call"):
        PhoneCall().run(ctx, "Selam")
    monkeypatch.setattr(call, "current", lambda: Mgr({"ok": True}))
    assert "ringing" in PhoneCall().run(ctx, "İlaç saati", reason="Hatırlatma").text
    assert rings[-1] == ("Hatırlatma", "İlaç saati") and rings[0] == ("Selam", "Selam")


def test_attach_mcp_and_cleanup_close_store(ctx, monkeypatch):
    import alice.mcp as mcp

    t = SimpleNamespace(name="mcp__a__x")
    srv = SimpleNamespace(close=lambda: None)
    monkeypatch.setattr(mcp, "load_mcp", lambda config, emit: ([srv], [t]))
    agent = SimpleNamespace(tools={})
    assert tools_pkg.attach_mcp(agent, ctx) == 1
    assert agent.tools == {"mcp__a__x": t} and ctx.state["mcp_servers"] == [srv]

    closed = []
    ctx.state["core_store"] = SimpleNamespace(close=lambda: closed.append(1))
    tools_pkg.cleanup(ctx)
    assert closed == [1] and "core_store" not in ctx.state
