"""Edge paths of Jev routing (alice/providers/jev_route.py) and the connection tool (alice/connect/tool.py)."""

from __future__ import annotations

from types import SimpleNamespace as NS

import pytest

from alice.connect import manifest as mf
from alice.connect.runner import ConnectError
from alice.connect.tool import ConnectTool
from alice.providers import jev_route
from alice.tools.base import ToolContext, ToolError
from tests.conftest import make_config


# ------------------------------------------------------------------ jev routing
@pytest.fixture
def fresh_jev(monkeypatch):
    monkeypatch.setattr(jev_route, "_engine", None)
    monkeypatch.setattr(jev_route, "_broken_until", 0.0)


def jev_config(**decider):
    return NS(decider=decider, data={})


def test_engine_is_built_once_from_the_key(fresh_jev, monkeypatch):
    monkeypatch.setenv("MY_JEV_KEY", "k-1")
    cfg = jev_config(jev_api_key_env="MY_JEV_KEY", jev_url="https://jev.test/v1", jev_model="jev-9")
    eng = jev_route._get_engine(cfg)
    assert eng is not None and eng.name == "jev-route" and eng.url == "https://jev.test/v1" and eng.model == "jev-9"
    assert jev_route._get_engine(cfg) is eng
    assert eng.api_key == "k-1"
    eng.close()


def test_no_key_routes_normal(fresh_jev, monkeypatch):
    monkeypatch.delenv("TYPESAFE_API_KEY", raising=False)
    assert jev_route._get_engine(jev_config()) is None
    assert jev_route.route(jev_config(), "bunu düzelt").reason == "no TypeSafe key"


def test_empty_message_routes_normal():
    assert jev_route.route(jev_config(), "   ").reason == "empty message"


class Boom:
    cooldown = 120.0

    def __init__(self):
        self.calls = 0

    def decide(self, state, questions):
        self.calls += 1
        raise RuntimeError("HTTP 503")


def test_a_failing_shared_engine_is_rested(fresh_jev, monkeypatch):
    eng = Boom()
    monkeypatch.setattr(jev_route, "_engine", eng)
    logs = []
    first = jev_route.route(jev_config(), "selam", log=logs.append)
    assert first.reason == "jev error"
    assert jev_route._broken_until > 0 and "HTTP 503" in logs[0]
    assert jev_route.route(jev_config(), "selam").reason == "jev temporarily off"
    assert eng.calls == 1


def test_hidden_check_that_raises_is_ignored():
    class Router:
        def is_hidden(self, ref):
            raise RuntimeError("catalog not loaded")

    assert jev_route._hidden(Router(), "a:m") is False


# ------------------------------------------------------------------ connection tool
STEAM = """
name = "deneme"
title = "Deneme"
base_url = "https://api.example.com"

[auth]
kind = "api_key"
env = "DENEME_KEY"
place = "query"
name = "key"

[actions.liste]
summary = "Şeyleri listele"
path = "/v1/things"
[actions.liste.params.owner]
type = "string"
description = "Sahip"

[actions.mesaj]
summary = "Mesaj gönder"
method = "POST"
path = "/v1/messages"
writes = true
sends = true
[actions.mesaj.params.text]
type = "string"
description = "İçerik"
"""


@pytest.fixture
def tool(tmp_path, monkeypatch):
    monkeypatch.setenv("DENEME_KEY", "k")
    p = tmp_path / "deneme.toml"
    p.write_text(STEAM, encoding="utf-8")
    return ConnectTool(mf.load_file(p))


def test_risk_of_unknown_and_sending_actions(tool):
    assert tool.risk_for({"action": "yok"}) == "read"
    assert tool.risk_for({"action": "mesaj"}) == "send"


def test_summary_shows_the_first_arguments(tool):
    assert tool.summary({"action": "liste"}) == "Deneme · liste"
    s = tool.summary({"action": "liste", "owner": "hayat", "empty": "", "none": None, "a": 1, "b": 2, "c": 3})
    assert s == "Deneme · liste owner=hayat a=1 b=2"
    assert tool.summary({}) == "Deneme · ?"


def ctx(workdir):
    return ToolContext(cwd=workdir, config=make_config({"brain": ["a:m"]}))


def test_failed_call_that_cannot_be_recovered(tool, workdir, monkeypatch):
    def fail(*a, **k):
        raise ConnectError("HTTP 500: down")

    monkeypatch.setattr("alice.connect.tool.call", fail)
    monkeypatch.setattr("alice.connect.tool.verify.recover", lambda *a: "")
    with pytest.raises(ToolError, match="HTTP 500"):
        tool.run(ctx(workdir), action="liste")


@pytest.mark.parametrize("fixed,is_error", [("WARNING: sent twice?", True), ("Listed again: 2 items", False)])
def test_failed_call_that_verify_recovers(tool, workdir, monkeypatch, fixed, is_error):
    def fail(*a, **k):
        raise ConnectError("timeout")

    monkeypatch.setattr("alice.connect.tool.call", fail)
    monkeypatch.setattr("alice.connect.tool.verify.recover", lambda *a: fixed)
    res = tool.run(ctx(workdir), action="liste")
    assert res.text == fixed and res.is_error is is_error


def test_verify_note_is_added_after_the_result(tool, workdir, monkeypatch):
    monkeypatch.setattr("alice.connect.tool.call", lambda *a, **k: [{"id": 1}])
    monkeypatch.setattr("alice.connect.tool.verify.after", lambda *a: "(checked)")
    assert tool.run(ctx(workdir), action="mesaj", text="selam").text.endswith("\n(checked)")
