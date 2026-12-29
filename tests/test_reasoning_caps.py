"""Thinking and effort as two settings, detected per model (alice/providers/reasoning_caps.py). No network: the HTTP
helper and the provider clients are faked."""
from __future__ import annotations

import json
import types
import urllib.error

import pytest

from alice.providers import reasoning_caps as rc
from alice.providers import thinking
from alice.providers.openai_compat import ProviderError

# chat_template_caps of the real llama-server b13363 running Qwen4-35B-A3B (http://127.0.0.1:8080/props).
QWEN4_PROPS = {
    "build_info": "b13363-3f380df20",
    "model_path": "F:\\models\\qwen4\\Qwen4-35B-A3B-UD-Q3_K_XL-00001-of-00002.gguf",
    "chat_template": "{%- set enable_thinking = enable_thinking | default(none) -%}"
                     "{%- set reasoning_effort = reasoning_effort | default(none) -%}",
    "chat_template_caps": {
        "supports_reasoning_effort": True, "reasoning_effort_levels": ["low", "high", "xhigh"],
        "reasoning_effort_rejected": ["minimal", "medium", "max"], "supports_preserve_reasoning": True,
        "supports_tools": True,
    },
}


@pytest.fixture(autouse=True)
def _fresh_cache():
    rc.forget()
    yield
    rc.forget()


def qwen4() -> thinking.ReasoningCaps:
    caps = rc.from_llamacpp_props(QWEN4_PROPS)
    assert caps is not None
    return caps


# ------------------------------------------------------------------ parsing
def test_llamacpp_props_give_two_axes_with_thinking_off_by_default():
    c = qwen4()
    assert c.modes == ("off", "on") and c.efforts == ("low", "high", "xhigh")
    assert c.style == "llamacpp" and c.default_mode == "off" and c.default_effort == "low"
    assert rc.describe(c)["modes"] == ["default", "off", "on"]
    assert rc.describe(c)["efforts"] == ["default", "low", "high", "xhigh"]
    assert thinking.legacy_levels(c) == (["off", "low", "high", "xhigh", "default"], "graded")


def test_llamacpp_template_with_only_a_switch_and_with_nothing():
    switch = {"chat_template": "{% if enable_thinking %}<think>{% endif %}", "chat_template_caps": {}}
    c = rc.from_llamacpp_props(switch)
    assert c is not None and c.modes == ("off", "on") and not c.efforts and c.default_mode == "off"
    plain = rc.from_llamacpp_props({"chat_template": "{{ messages }}", "chat_template_caps": {"supports_tools": True}})
    assert plain is not None and plain.none


def test_a_server_without_template_caps_is_not_llamacpp():
    assert rc.from_llamacpp_props({"default_generation_settings": {}}) is None
    assert rc.from_llamacpp_props("not json") is None  # type: ignore[arg-type]


def test_llamacpp_signature_follows_the_template():
    other = {**QWEN4_PROPS, "chat_template": QWEN4_PROPS["chat_template"] + " "}
    assert rc.llamacpp_signature(QWEN4_PROPS) != rc.llamacpp_signature(other)


def test_ollama_show_capabilities():
    c = rc.from_ollama_show({"capabilities": ["completion", "tools", "thinking"]})
    assert c is not None and c.modes == ("off", "on") and c.style == "effort_none"
    none = rc.from_ollama_show({"capabilities": ["completion", "vision"]})
    assert none is not None and none.none
    assert rc.from_ollama_show({"error": "model not found"}) is None


def test_openrouter_supported_parameters():
    yes = rc.from_openrouter_model({"id": "x/think", "supported_parameters": ["tools", "reasoning", "include_reasoning"]})
    assert yes.style == "openrouter" and yes.efforts == ("low", "medium", "high")
    assert rc.from_openrouter_model({"id": "x/plain", "supported_parameters": ["tools"]}).none


def test_probe_answers():
    assert rc.from_probe({"low": False}).none
    c = rc.from_probe({"low": True, "medium": True, "high": True, "none": True})
    assert c.modes == ("off", "on") and c.style == "effort_none"
    always = rc.from_probe({"low": True, "medium": False, "high": True, "none": False})
    assert always.modes == () and always.efforts == ("low", "high") and always.style == "effort_low"


# ------------------------------------------------------------------ mapping
@pytest.mark.parametrize(("value", "fields"), [
    # nothing chosen: the template would think at "high"; ALICE always sends thinking off instead
    ("default", {"chat_template_kwargs": {"enable_thinking": False}}),
    ("off", {"chat_template_kwargs": {"enable_thinking": False}}),
    # an older single-axis effort keeps the model's own mode, which is off here
    ("medium", {"chat_template_kwargs": {"enable_thinking": False}}),
    ("on", {"chat_template_kwargs": {"enable_thinking": True, "reasoning_effort": "low"}}),
    # medium is rejected by the template: the nearest level below goes out
    ("on+medium", {"chat_template_kwargs": {"enable_thinking": True, "reasoning_effort": "low"}}),
    ("on+high", {"chat_template_kwargs": {"enable_thinking": True, "reasoning_effort": "high"}}),
    ("on+max", {"chat_template_kwargs": {"enable_thinking": True, "reasoning_effort": "xhigh"}}),
    ("auto+high", {"chat_template_kwargs": {"enable_thinking": True, "reasoning_effort": "high"}}),
])
def test_llamacpp_request_fields(value, fields):
    c = qwen4()
    assert thinking.request_fields(c, *thinking.resolve(c, value)) == fields


def test_llamacpp_never_gets_medium_or_an_empty_request():
    c = qwen4()
    for value in ("default", *thinking.LEVELS, "on", "auto", *(f"on+{e}" for e in thinking.EFFORTS)):
        out = thinking.request_fields(c, *thinking.resolve(c, value))
        assert out, value
        assert out["chat_template_kwargs"].get("reasoning_effort") in (None, "low", "high", "xhigh"), value


def test_split_and_join_keep_old_values_valid():
    assert thinking.split("off") == ("off", "default")
    assert thinking.split("high") == ("default", "high")
    assert thinking.split("default") == ("default", "default")
    assert thinking.split("on+xhigh") == ("on", "xhigh")
    assert thinking.join("on", "default") == "on" and thinking.join("default", "low") == "low"
    assert thinking.join("off", "high") == "off+high" and thinking.join("default", "default") == "default"
    for v in (*thinking.LEVELS, "on", "auto", "on+high", "off+low"):
        assert thinking.valid(v), v
    for v in ("galaxy", "on+galaxy", "sideways+high", ""):
        assert not thinking.valid(v), v
    assert thinking.level_for({"thinking": {"brain": "on+high"}}, "brain") == "on+high"
    assert thinking.level_for({"thinking": {"brain": "warp"}}, "brain") == "default"


def test_claude_thinking_off_keeps_the_effort():
    claude = thinking.static_caps("anthropic", "claude-opus-4-8")
    assert thinking.params("anthropic", "claude-opus-4-8", "off+high", claude) == {
        "thinking": {"type": "disabled"}, "reasoning_effort": "high"}
    assert thinking.params("anthropic", "claude-opus-5-5", "high") == {"reasoning_effort": "high"}
    assert thinking.params("anthropic", "claude-opus-5-5", "default") == {}
    assert thinking.params("anthropic", "claude-opus-4-6", "xhigh") == {"reasoning_effort": "high"}
    assert thinking.params("anthropic", "claude-haiku-5-5", "xhigh") == {"reasoning_effort": "xhigh"}
    assert thinking.params("anthropic", "claude-haiku-4-5", "high") == {}  # takes no effort at all


def test_one_knob_apis_map_off_to_none_and_on_to_an_effort():
    assert thinking.params("chatgpt", "gpt-6-luna", "off+high") == {"reasoning_effort": "none"}
    assert thinking.params("chatgpt", "gpt-6-luna", "on+max") == {"reasoning_effort": "max"}
    assert thinking.params("chatgpt", "gpt-6-luna", "on") == {}  # thinking is already on by default there
    assert thinking.params("cliproxy", "kimi-k3", "on") == {"reasoning_effort": "high"}
    assert thinking.params("groq", "qwen/qwen3.8-27b", "on") == {"reasoning_effort": "default"}
    assert thinking.params("openrouter", "x/y", "on") == {"reasoning": {"enabled": True}}
    # gpt-oss cannot stop thinking: "off" is its lowest effort
    assert thinking.params("groq", "openai/gpt-oss-120b", "off") == {"reasoning_effort": "low"}


# ------------------------------------------------------------------ existing providers: unchanged
@pytest.mark.parametrize(("provider", "model", "level", "fields"), [
    ("gemini", "gemini-3.6-flash", "off", {"reasoning_effort": "none"}),
    ("gemini", "gemini-3.6-flash", "xhigh", {"reasoning_effort": "high"}),
    ("groq", "qwen/qwen3.8-27b", "low", {"reasoning_effort": "none"}),
    ("groq", "qwen/qwen3.8-27b", "medium", {"reasoning_effort": "default"}),
    ("nvidia", "z-ai/glm-5.3", "high", {"chat_template_kwargs": {"enable_thinking": True, "thinking": True}}),
    ("nvidia", "z-ai/glm-5.3", "low", {"chat_template_kwargs": {"enable_thinking": False, "thinking": False}}),
    ("ollama", "qwen3:8b", "off", {"reasoning_effort": "none"}),
    ("ollama", "qwen3:8b", "medium", {"reasoning_effort": "medium"}),
    ("openrouter", "x/y", "max", {"reasoning": {"effort": "high"}}),
    ("cliproxy", "claude-opus-5-5", "off", {"reasoning_effort": "low"}),
    ("cliproxy", "claude-opus-5-5", "xhigh", {"reasoning_effort": "xhigh"}),
    ("chatgpt", "gpt-6-luna", "medium", {"reasoning_effort": "medium"}),
    ("mistral", "mistral-large", "high", {}),
])
def test_existing_providers_send_what_they_sent_before(provider, model, level, fields):
    assert thinking.params(provider, model, level) == fields


# ------------------------------------------------------------------ detection and cache
def _router(provider="llamacpp", base="http://127.0.0.1:8080/v1", kind="", client=None, real=True):
    pc = types.SimpleNamespace(base_url=base, kind=kind, api_key=None)
    return types.SimpleNamespace(providers_cfg={provider: pc}, _real_clients=real, client=lambda name: client)


def test_detect_reads_llamacpp_props_and_caches_them(monkeypatch):
    calls = []

    def http(url, body=None, key=None):
        calls.append(url)
        if url.endswith("/props"):
            return QWEN4_PROPS
        raise urllib.error.URLError("no")

    monkeypatch.setattr(rc, "_http_json", http)
    router = _router()
    got = rc.caps(router, "llamacpp:ALICE Theorem", wait=5)
    assert got.style == "llamacpp" and calls == ["http://127.0.0.1:8080/props"]
    saved = json.loads(rc.path().read_text(encoding="utf-8"))["refs"]["llamacpp:ALICE Theorem"]
    assert saved["efforts"] == ["low", "high", "xhigh"] and saved["sig"]
    rc.forget()  # a new process reads the file and does not ask again while it is fresh
    assert rc.caps(router, "llamacpp:ALICE Theorem").efforts == ("low", "high", "xhigh") and len(calls) == 1


def test_cache_written_for_another_server_is_not_used(monkeypatch):
    rc.remember("llamacpp:m", qwen4(), "http://127.0.0.1:9999/v1", rc.LOCAL_TTL)
    found, fresh = rc.cached("llamacpp:m", "http://127.0.0.1:8080/v1")
    assert found is None and not fresh


def test_stale_cache_is_served_while_it_is_read_again(monkeypatch):
    rc.remember("llamacpp:m", qwen4(), "http://127.0.0.1:8080/v1", ttl=-1)
    started = []
    monkeypatch.setattr(rc, "_start", lambda router, ref: started.append(ref) or types.SimpleNamespace(
        wait=lambda t: False))
    assert rc.caps(_router(), "llamacpp:m").style == "llamacpp" and started == ["llamacpp:m"]


def test_ollama_is_asked_when_props_is_missing(monkeypatch):
    def http(url, body=None, key=None):
        if url.endswith("/api/show"):
            assert body == {"model": "qwen3:8b"}
            return {"capabilities": ["completion", "thinking"]}
        raise urllib.error.HTTPError(url, 404, "nf", None, None)  # type: ignore[arg-type]

    monkeypatch.setattr(rc, "_http_json", http)
    router = _router("ollama", "http://localhost:11434/v1")
    assert rc.caps(router, "ollama:qwen3:8b", wait=5).source == "ollama /api/show"


def test_openrouter_catalog_fills_every_model_at_once():
    models = [{"id": "a/think", "supported_parameters": ["reasoning"]}, {"id": "b/plain", "supported_parameters": []}]
    client = types.SimpleNamespace(list_models=lambda: models)
    router = _router("openrouter", "https://openrouter.ai/api/v1", client=client)
    assert rc.caps(router, "openrouter:a/think", wait=5).style == "openrouter"
    assert rc.caps(router, "openrouter:b/plain").none  # already in the cache from the same call


class _Client:
    def __init__(self, rejects):
        self.rejects, self.sent = rejects, []

    def chat(self, model, messages, max_tokens=None, extra=None):
        self.sent.append(extra["reasoning_effort"])
        if extra["reasoning_effort"] in self.rejects:
            raise ProviderError("bad_request", "unsupported reasoning_effort", status=400)


def test_probe_is_the_last_resort_and_is_remembered(monkeypatch):
    monkeypatch.setattr(rc, "_http_json", lambda url, body=None, key=None: (_ for _ in ()).throw(OSError("404")))
    client = _Client(rejects={rc.BOGUS, "none"})
    router = _router("custom", "http://192.168.1.20:8000/v1", client=client)
    got = rc.caps(router, "custom:m", wait=5)
    assert got.efforts == ("low", "medium", "high") and got.modes == () and got.style == "effort_low"
    assert client.sent == [rc.BOGUS, "low", "medium", "high", "none"]
    rc.caps(router, "custom:m")
    assert len(client.sent) == 5  # never probed again


def test_a_server_that_takes_any_value_has_no_setting(monkeypatch):
    monkeypatch.setattr(rc, "_http_json", lambda url, body=None, key=None: (_ for _ in ()).throw(OSError("404")))
    client = _Client(rejects=set())
    assert rc.caps(_router("vllm", "http://localhost:8000/v1", client=client), "vllm:m", wait=5).none
    assert client.sent == [rc.BOGUS]


def test_remote_unknown_hosts_are_never_probed(monkeypatch):
    monkeypatch.setattr(rc, "_http_json", lambda url, body=None, key=None: (_ for _ in ()).throw(OSError("404")))
    client = _Client(rejects=set())
    router = _router("groq", "https://api.groq.com/openai/v1", client=client)
    assert rc.caps(router, "groq:llama-3.3-70b", wait=5).none  # as before: no setting
    assert client.sent == [] and rc.cached("groq:llama-3.3-70b", router.providers_cfg["groq"].base_url)[1]


@pytest.mark.parametrize(("url", "local"), [
    ("http://127.0.0.1:8080/v1", True), ("http://localhost:11434/v1", True), ("http://192.168.1.4:8000/v1", True),
    ("http://10.0.0.2/v1", True), ("http://box.local:1234/v1", True), ("https://api.groq.com/openai/v1", False),
    ("https://8.8.8.8/v1", False), ("not a url", False),
])
def test_is_local(url, local):
    assert rc.is_local(url) is local


def test_an_explicit_effort_on_a_default_off_model_turns_thinking_on():
    assert thinking.chosen(qwen4(), "high") == "on+high"
    assert thinking.chosen(qwen4(), "off") == "off"
    claude = thinking.static_caps("anthropic", "claude-opus-5-5")
    assert thinking.chosen(claude, "high") == "high"


def test_probe_stops_when_low_is_rejected_and_a_network_error_is_not_remembered(monkeypatch):
    monkeypatch.setattr(rc, "_http_json", lambda url, body=None, key=None: (_ for _ in ()).throw(OSError("404")))
    client = _Client(rejects={rc.BOGUS, "low"})
    assert rc.caps(_router("custom", "http://127.0.0.1:9000/v1", client=client), "custom:m", wait=5).none
    assert client.sent == [rc.BOGUS, "low"]

    class Down:
        def chat(self, *a, **k):
            raise ProviderError("network", "connection refused")

    rc.forget()
    down = _router("other", "http://127.0.0.1:9001/v1", client=Down())
    assert rc.caps(down, "other:m", wait=5) is thinking.UNKNOWN
    assert rc.cached("other:m", "http://127.0.0.1:9001/v1")[0] is None


def test_first_party_rows_and_test_routers_are_never_detected(monkeypatch):
    monkeypatch.setattr(rc, "_start", lambda router, ref: pytest.fail("detection started"))
    assert rc.caps(_router("chatgpt", "https://chatgpt.com/backend-api/codex"), "chatgpt:gpt-6-luna").efforts
    claude_kind = _router("cliproxy-claude", "http://127.0.0.1:8317", kind="anthropic")
    assert rc.caps(claude_kind, "cliproxy-claude:claude-opus-5-5").style == "anthropic"
    assert rc.caps(_router(real=False), "llamacpp:ALICE Theorem") is thinking.UNKNOWN


def test_broken_cache_file_is_ignored():
    rc.path().parent.mkdir(parents=True, exist_ok=True)
    rc.path().write_text("{not json", encoding="utf-8")
    assert rc.cached("llamacpp:m", "http://x/v1") == (None, False)
    assert thinking.ReasoningCaps.from_json({"style": "warp"}) is None


def test_anthropic_client_disables_thinking_when_asked():
    from alice.providers.anthropic_api import AnthropicProvider

    p = AnthropicProvider.__new__(AnthropicProvider)
    p._binding = False
    msgs = [{"role": "user", "content": "hi"}]
    off = p._params("claude-opus-5-5", msgs, None, 100, None, {"thinking": {"type": "disabled"},
                                                               "reasoning_effort": "high"}, stream=False)
    assert off["thinking"] == {"type": "disabled"} and off["output_config"]["effort"] == "high"
    on = p._params("claude-opus-5-5", msgs, None, 100, None, {"reasoning_effort": "low"}, stream=False)
    assert on["thinking"]["type"] == "adaptive"
