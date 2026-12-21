"""Model settings detected for an OpenAI compatible key (#1227): the provider's own model list, the shipped LiteLLM
table, a probe that confirms the switch from the answers, the answers themselves, and the user's own settings. No
network: the HTTP helper and the clients are faked."""
from __future__ import annotations

import json
import time
import types

import pytest

from alice.providers import model_db, thinking
from alice.providers import reasoning_caps as rc
from alice.providers.openai_compat import ChatResult, ProviderError, has_reasoning


@pytest.fixture(autouse=True)
def _fresh_cache(monkeypatch):
    rc.forget()
    # Nothing answers at /props, /api/show, /model/info or /api/v1/models unless a test says so.
    monkeypatch.setattr(rc, "_http_json", lambda url, body=None, key=None: (_ for _ in ()).throw(OSError("404")))
    yield
    rc.forget()


def _router(provider="corp", base="https://llm.example.com/v1", client=None, custom=False, picked=(), models=None,
            agent=None):
    pc = types.SimpleNamespace(base_url=base, kind="", api_key="sk-test-0000", custom=custom)
    config = types.SimpleNamespace(data={"models": models or {}}, agent=agent or {})
    return types.SimpleNamespace(providers_cfg={provider: pc}, _real_clients=True, client=lambda name: client,
                                 role_overrides={"brain": list(picked)}, config=config)


class Server:
    """A fake OpenAI compatible server: `rejects(extra)` -> 400, `reasons(extra)` -> the answer carries reasoning."""

    def __init__(self, rejects=lambda extra: False, reasons=lambda extra: False, models=(), fail=None):
        self.rejects, self.reasons, self.models, self.fail, self.sent = rejects, reasons, list(models), fail, []

    def chat(self, model, messages, max_tokens=None, extra=None, **kw):
        self.sent.append(extra)
        if self.fail:
            raise self.fail
        if self.rejects(extra or {}):
            raise ProviderError("bad_request", "unknown field", status=400)
        msg = {"role": "assistant", "content": "OK"}
        if self.reasons(extra or {}):
            msg["reasoning_content"] = "thinking"
        return ChatResult(msg, "corp", model, reasoned=has_reasoning(msg))

    def list_models(self):
        return self.models


def _settle(ref):
    deadline = time.monotonic() + 5
    while rc.checking(ref) and time.monotonic() < deadline:
        time.sleep(0.01)


def _no_effort(extra):
    return "reasoning_effort" in extra


def _thinking_type_on(extra):
    return (extra.get("thinking") or {}).get("type") != "disabled"


# ------------------------------------------------------------------ layer 2: the shipped table
def test_the_table_knows_common_models_under_their_hosted_names():
    ds = model_db.meta("deepseek-reasoner")
    assert ds["context"] == 131072 and ds["reasoning"] and ds["tools"]
    assert model_db.meta("openai/gpt-5-2025-08-07")["context"] == model_db.meta("gpt-5")["context"]
    assert model_db.meta("qwen/qwen3-coder:free") == model_db.meta("qwen3-coder")
    assert model_db.meta("a-model-nobody-ships-xyz") == {}


def test_the_table_file_is_a_generated_artifact():
    data = json.loads(model_db.PATH.read_text(encoding="utf-8"))
    assert "litellm" in data["source"] and "MIT" in data["license"] and len(data["models"]) > 1000


# ------------------------------------------------------------------ layer 1: what the provider's list says
@pytest.mark.parametrize(("entry", "want"), [
    # Mistral GET /v1/models
    ({"id": "magistral-medium", "max_context_length": 131072,
      "capabilities": {"function_calling": True, "vision": False, "reasoning": True}},
     {"context": 131072, "tools": True, "vision": False, "reasoning": True}),
    # LM Studio GET /api/v1/models
    ({"key": "qwen3-8b", "max_context_length": 32768,
      "capabilities": {"vision": False, "trained_for_tool_use": True,
                       "reasoning": {"allowed_options": ["off", "on"], "default": "on"}}},
     {"context": 32768, "tools": True, "vision": False, "reasoning": True, "efforts": (), "off": True}),
    # LiteLLM proxy GET /model/info
    ({"model_name": "deep", "model_info": {"max_input_tokens": 65536, "supports_reasoning": True,
                                           "supports_function_calling": False, "supports_vision": True}},
     {"context": 65536, "reasoning": True, "tools": False, "vision": True}),
    # vLLM and Groq style
    ({"id": "m", "max_model_len": 40960}, {"context": 40960}),
    ({"id": "m", "context_window": 131072, "max_completion_tokens": 8192}, {"context": 131072, "max_output": 8192}),
    # a plain /models: says nothing, nothing is assumed
    ({"id": "m", "object": "model", "owned_by": "x"}, {}),
])
def test_model_list_formats(entry, want):
    got = rc.from_models_entry(entry)
    assert {k: got.get(k) for k in want} == want
    assert set(got) >= set(want)


def test_meta_to_caps():
    assert rc.from_meta({}, "server") is None
    assert rc.from_meta({"reasoning": False}, "server").none
    always = rc.from_meta({"reasoning": True, "off": False, "efforts": ("low", "high")}, "database")
    assert always.modes == () and always.efforts == ("low", "high") and always.style == "effort_low"
    switch = rc.from_meta({"reasoning": True}, "server")
    assert switch.modes == ("off", "on") and switch.style == "effort_none" and switch.source == "server"


# ------------------------------------------------------------------ thinking.type (DeepSeek, Z.ai GLM)
def test_thinking_type_request_fields():
    c = thinking.ReasoningCaps(("off", "on"), (), "thinking_type")
    assert thinking.request_fields(c, "off", "") == {"thinking": {"type": "disabled"}}
    assert thinking.request_fields(c, "on", "") == {"thinking": {"type": "enabled"}}
    assert thinking.request_fields(c, "", "") == {}
    assert thinking.static_caps("zai", "glm-4.6").style == "thinking_type"


def test_open_weight_thinkers_on_a_hosted_api_keep_their_row():
    assert thinking.static_caps("groq", "qwen/qwen3-32b").style != "template_toggle"


# ------------------------------------------------------------------ who gets probed
def test_a_catalog_model_nobody_picked_is_not_probed_and_says_so():
    server = Server()
    router = _router(client=server)
    got = rc.caps(router, "corp:deepseek-reasoner", wait=5)
    assert got.none and got.note == rc.NOTE_UNCONFIRMED and got.source == "database"
    assert server.sent == []  # the table said it thinks; nothing was sent to find out how
    info = rc.info(router, "corp:deepseek-reasoner")
    assert info["context"] == 131072 and info["context_source"] == "database"


def test_picking_the_model_lets_the_probe_find_the_switch():
    server = Server(rejects=_no_effort, reasons=_thinking_type_on)
    router = _router(client=server)
    assert rc.caps(router, "corp:deepseek-reasoner", wait=5).note == rc.NOTE_UNCONFIRMED
    router.role_overrides["brain"] = ["corp:deepseek-reasoner"]
    assert rc.caps(router, "corp:deepseek-reasoner").note == rc.NOTE_UNCONFIRMED  # served while it is probed
    _settle("corp:deepseek-reasoner")
    got = rc.caps(router, "corp:deepseek-reasoner")
    assert got.style == "thinking_type" and got.modes == ("off", "on") and got.source == "probe"
    assert server.sent[:2] == [{"reasoning_effort": rc.BOGUS}, {"reasoning_effort": "low"}]
    # effort_none is never tried on a server that refused reasoning_effort
    assert all("reasoning_effort" not in s for s in server.sent[2:])


@pytest.mark.parametrize("how", ["custom", "default", "pinned"])
def test_a_server_the_user_added_or_a_default_model_may_be_probed(how):
    server = Server(rejects=lambda e: e.get("reasoning_effort") == rc.BOGUS)
    router = _router(client=server, custom=how == "custom",
                     agent={"default": {"default_model": "corp:m"}, "pinned": {"pinned_brain": "corp:m"}}.get(how))
    got = rc.caps(router, "corp:m", wait=5)
    assert got.style == "effort_none" and server.sent[0] == {"reasoning_effort": rc.BOGUS}


def test_a_lenient_local_server_whose_model_thinks_gets_the_template_switch():
    server = Server(reasons=lambda e: (e.get("chat_template_kwargs") or {}).get("enable_thinking", True))
    got = rc.caps(_router("lm", "http://127.0.0.1:1234/v1", client=server), "lm:qwen3-8b", wait=5)
    assert got.style == "template_toggle" and got.modes == ("off", "on")


def test_a_switch_is_only_believed_when_the_answers_show_it():
    # takes every field, always reasons: none of the switches turns it off
    server = Server(reasons=lambda e: True)
    got = rc.caps(_router("lm", "http://127.0.0.1:1234/v1", client=server), "lm:m", wait=5)
    assert got.none and got.note == rc.NOTE_UNDETECTED


def test_a_budget_spent_on_thinking_counts_as_reasoning():
    class Thinker(Server):
        def chat(self, model, messages, max_tokens=None, extra=None):
            self.sent.append(extra)
            if (extra.get("chat_template_kwargs") or {}).get("enable_thinking") is False:
                return ChatResult({"role": "assistant", "content": "OK"}, "lm", model)
            raise ProviderError("too_large", "the answer hit max_tokens, no content")

    got = rc.caps(_router("lm", "http://127.0.0.1:1234/v1", client=Thinker()), "lm:m", wait=5)
    assert got.style == "template_toggle"


@pytest.mark.parametrize("kind", ["auth", "rate_limit", "server", "network"])
def test_auth_quota_and_server_errors_are_not_answers(kind):
    server = Server(fail=ProviderError(kind, "nope"))
    router = _router("lm", "http://127.0.0.1:1234/v1", client=server)
    assert rc.caps(router, "lm:m", wait=5) is thinking.UNKNOWN
    assert rc.cached("lm:m", "http://127.0.0.1:1234/v1")[0] is None  # tried again later, not "no setting"


# ------------------------------------------------------------------ layer 1 calls
def test_the_model_list_is_read_once_for_every_model_of_a_provider():
    calls = []
    server = Server(models=[{"id": "a", "context_length": 200000, "supported_parameters": ["reasoning", "tools"]},
                            {"id": "b", "context_length": 8192, "supported_parameters": ["tools"]}])
    server.list_models = lambda: calls.append(1) or server.models
    router = _router(client=server)
    assert rc.caps(router, "corp:a", wait=5).note == rc.NOTE_UNCONFIRMED
    assert rc.caps(router, "corp:b", wait=5).none and rc.caps(router, "corp:b").note == ""
    assert len(calls) == 1
    assert rc.info(router, "corp:a")["context"] == 200000 and rc.info(router, "corp:a")["context_source"] == "server"


def test_a_litellm_proxy_is_asked_for_model_info(monkeypatch):
    def http(url, body=None, key=None):
        if url == "https://llm.example.com/model/info":
            assert key == "sk-test-0000"
            return {"data": [{"model_name": "m", "model_info": {"max_input_tokens": 99000, "supports_vision": True}}]}
        raise OSError("404")

    monkeypatch.setattr(rc, "_http_json", http)
    router = _router(client=Server(models=[{"id": "m"}]))
    rc.caps(router, "corp:m", wait=5)
    assert rc.info(router, "corp:m")["context"] == 99000 and rc.info(router, "corp:m")["vision"] is True


# ------------------------------------------------------------------ layer 4: answers
def test_a_rejected_field_is_remembered_past_a_restart():
    base = "http://127.0.0.1:1234/v1"
    router = _router("lm", base, client=Server())
    rc.remember("lm:m", thinking.ReasoningCaps(("off", "on"), ("low",), "effort_none", source="probe"), base,
                rc.PROBE_TTL)
    rc.reject("lm:m", base, ["reasoning_effort"], "unknown field reasoning_effort")
    rc.forget()
    got = rc.caps(router, "lm:m")
    assert got.none and got.source == "rejected" and got.note == rc.NOTE_REJECTED
    assert rc.rejected("lm:m", base)["reason"] == "unknown field reasoning_effort"
    # another switch, using other fields, is still offered
    rc.remember("lm:m", thinking.ReasoningCaps(("off", "on"), (), "template_toggle", source="probe"), base,
                rc.PROBE_TTL)
    assert rc.caps(router, "lm:m").style == "template_toggle"


def test_a_model_seen_thinking_gets_the_switch_and_is_looked_at_again():
    base = "https://llm.example.com/v1"
    router = _router(client=Server())
    rc.remember("corp:m", thinking.ReasoningCaps(source="remote, not probed"), base, rc.PROBE_TTL)
    rc.seen(router, "corp:m")
    got, fresh = rc.cached("corp:m", base)
    assert got.modes == ("off", "on") and got.source == "seen in answer" and fresh
    rc.forget()
    assert json.loads(rc.path().read_text(encoding="utf-8"))["refs"]["corp:m"]["seen"] is True


def test_has_reasoning():
    assert has_reasoning({"reasoning_content": "x"}) and has_reasoning({"reasoning": "x"})
    assert has_reasoning({"content": "<think>a</think>b"})
    assert not has_reasoning({"content": "b", "reasoning_content": ""})


# ------------------------------------------------------------------ layer 5: the user's own settings
def test_the_users_setting_wins_over_everything():
    server = Server()
    models = {"corp:m": {"thinking_style": "thinking_type", "context": 64000, "vision": False},
              "corp:n": {"thinking_style": "none"},
              "corp:e": {"thinking_style": "effort_none", "thinking_efforts": ["low", "max", "bogus"]}}
    router = _router(client=server, models=models, picked=["corp:m", "corp:n", "corp:e"])
    m = rc.caps(router, "corp:m", wait=5)
    assert m.style == "thinking_type" and m.modes == ("off", "on") and m.source == "manual"
    assert rc.caps(router, "corp:n").none and rc.caps(router, "corp:n").source == "manual"
    assert rc.caps(router, "corp:e").efforts == ("low", "max")
    assert server.sent == []  # nothing detected for a model the user set by hand
    info = rc.info(router, "corp:m")
    assert info["context"] == 64000 and info["context_source"] == "manual" and info["vision"] is False


def test_detect_again_drops_what_was_learned():
    base = "https://llm.example.com/v1"
    rc.remember("corp:m", thinking.ReasoningCaps(source="probe"), base, rc.PROBE_TTL)
    rc.reject("corp:m", base, ["thinking"], "no")
    rc.clear("corp:m")
    assert rc.cached("corp:m", base) == (None, False) and rc.rejected("corp:m", base) is None
    assert not rc.checking("corp:m")


# ------------------------------------------------------------------ the router learns from answers
def _real_router(tmp_path, monkeypatch, client, caps):
    monkeypatch.setenv("GEMINI_API_KEY", "k")
    from alice.config import load_config
    from alice.providers.router import Router

    r = Router(load_config(tmp_path / "c.toml"), provider_factory=lambda pc: client, usage_path=tmp_path / "u.json",
               auto_cache={})
    r._real_clients = True  # as with real clients: what it learns is stored
    # but no background model measurement: it would probe in a thread that outlives the test (#1459)
    monkeypatch.setattr(r, "_probe_checked", True)
    monkeypatch.setattr(rc, "caps", lambda router, ref, wait=0.0: caps)
    return r


def test_router_stores_a_rejection_only_when_the_retry_without_it_works(tmp_path, monkeypatch):
    stored, seen = [], []
    monkeypatch.setattr(rc, "reject", lambda ref, base, fields, reason: stored.append((ref, fields, reason)))
    monkeypatch.setattr(rc, "seen", lambda router, ref: seen.append(ref))
    server = Server(rejects=_no_effort)
    r = _real_router(tmp_path, monkeypatch, server,
                     thinking.ReasoningCaps(("off", "on"), ("low", "high"), "effort_none", source="probe"))
    assert r.chat("gemini:gemini-x", [{"role": "user", "content": "hi"}]).text == "OK"
    assert stored == [("gemini:gemini-x", ["reasoning_effort"], "unknown field")] and seen == []

    stored.clear()
    always = Server(rejects=lambda e: True)  # the input is the problem, not the setting: nothing is stored
    r = _real_router(tmp_path, monkeypatch, always,
                     thinking.ReasoningCaps(("off", "on"), ("low", "high"), "effort_none", source="probe"))
    from alice.providers.router import AllProvidersFailed

    with pytest.raises((ProviderError, AllProvidersFailed)):
        r.chat("gemini:gemini-y", [{"role": "user", "content": "hi"}])
    assert stored == []


def test_router_tells_detection_when_a_model_without_a_setting_thinks(tmp_path, monkeypatch):
    seen = []
    monkeypatch.setattr(rc, "seen", lambda router, ref: seen.append(ref))
    r = _real_router(tmp_path, monkeypatch, Server(reasons=lambda e: True), thinking.ReasoningCaps(source="probe"))
    r.chat("gemini:gemini-x", [{"role": "user", "content": "hi"}])
    assert seen == ["gemini:gemini-x"]
    seen.clear()  # a model whose setting could not be detected is not offered a guess
    r = _real_router(tmp_path, monkeypatch, Server(reasons=lambda e: True),
                     thinking.ReasoningCaps(source="probe", note=rc.NOTE_UNDETECTED))
    r.chat("gemini:gemini-x", [{"role": "user", "content": "hi"}])
    assert seen == []


# ------------------------------------------------------------------ context window, tools, vision (#1227 part 2)
def test_context_limit_order():
    from alice.providers import context

    # the provider's own list beats WINDOWS, which beats the shipped table
    assert context.context_limit(32000, "glm-5.3", provider_set=False, listed=200000, table=128000) == 200000
    assert context.context_limit(32000, "glm-5.3", provider_set=False, table=128000) == 1_048_576
    assert context.context_limit(32000, "mystery-7b", provider_set=False, table=65536) == 65536
    assert context.context_limit(32000, "mystery-7b", provider_set=False) == 32000
    # a small limit the user set stays a free-tier cap
    assert context.context_limit(8000, "mystery-7b", provider_set=True, listed=131072) == 8000
    # the user's own value wins, except over a limit learned from a "too large" answer
    assert context.context_limit(32000, "glm-5.3", manual=50000) == 50000
    assert context.context_limit(32000, "glm-5.3", learned=40000, manual=50000) == 40000


def _cfg_router(tmp_path, monkeypatch, toml):
    from alice.config import load_config
    from alice.providers.router import Router

    monkeypatch.setenv("CORP_API_KEY", "sk-test-0000")
    path = tmp_path / "c.toml"
    path.write_text(toml, encoding="utf-8")
    return Router(load_config(path), provider_factory=lambda pc: Server(), usage_path=tmp_path / "u.json",
                  auto_cache={})


CORP = '''
[providers.corp]
base_url = "https://llm.example.com/v1"
api_key_env = "CORP_API_KEY"
custom = true
'''


def test_router_uses_the_detected_window(tmp_path, monkeypatch):
    r = _cfg_router(tmp_path, monkeypatch, CORP + '\n[models."corp:pinned-model"]\ncontext = 40000\n')
    base = "https://llm.example.com/v1"
    rc.remember("corp:gateway-model", thinking.ReasoningCaps(source="probe"), base, rc.PROBE_TTL,
                info={"context": 400000, "info_source": "server"})
    assert r.context_limit("corp:gateway-model") == 400000  # from the server's model list, not the 32000 default
    assert r.context_limit("corp:deepseek-reasoner") == 131072  # WINDOWS
    assert r.context_limit("corp:mystery-7b") == 32000
    assert r.context_limit("corp:pinned-model") == 40000


def test_router_vision_and_tools_follow_the_list_and_the_user(tmp_path, monkeypatch):
    toml = CORP + '\n[models."corp:no-tools"]\ntools = false\n\n[models."corp:blind-vl"]\nvision = false\n'
    r = _cfg_router(tmp_path, monkeypatch, toml)
    base = "https://llm.example.com/v1"
    rc.remember("corp:seer", thinking.ReasoningCaps(source="probe"), base, rc.PROBE_TTL,
                info={"vision": True, "info_source": "server"})
    assert r.supports_vision("corp:seer")
    assert not r.supports_vision("corp:mistral-medium-latest")  # the table knows it sees, but not whether this server does
    assert not r.supports_vision("corp:blind-vl")
    assert r.tools_off("corp:no-tools") and not r.tools_off("corp:seer")


def test_settings_row_shows_the_window_of_an_added_server(tmp_path, monkeypatch):
    from alice.app.server import AppState

    r = _cfg_router(tmp_path, monkeypatch, CORP + 'models = ["glm-5.3", "mystery-7b"]\n')
    state = types.SimpleNamespace(router=r)
    assert AppState._server_context(state, "corp") == {"min": 32000, "max": 1_048_576, "models": 2}
