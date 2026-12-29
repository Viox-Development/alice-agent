"""cliproxy's native Claude endpoint as a second provider (kind = "anthropic"): same local key, Claude API thinking
rules, cache hints reach the Claude client."""
from __future__ import annotations

from alice.config import ProviderConfig
from alice.providers.router import Router
from tests.conftest import FakeProvider, make_config


def _router(level="high", model="claude-opus-5-5"):
    cfg = make_config({"brain": [f"cliproxy-claude:{model}"]},
                      providers={"cliproxy-claude": {"base_url": "http://127.0.0.1:8317", "api_key_env": "",
                                                     "kind": "anthropic", "max_input_tokens": 1000000}})
    cfg.data["thinking"] = {"brain": level}
    prov = FakeProvider("cliproxy-claude", lambda *a, **k: "ok")
    return Router(cfg, provider_factory=lambda pc: prov, sleep=lambda s: None), prov


def test_thinking_follows_api_format_not_provider_name():
    router, prov = _router("off", "claude-haiku-5-5")  # Opus 5.5 always thinks
    router.chat("brain", [{"role": "user", "content": "a"}], cache={"ttl": "1h", "mode": "write"})
    extra = prov.calls[-1]["extra"]
    # Claude API rule: "off" is thinking {"type": "disabled"}, not reasoning_effort "none" (what cliproxy's OpenAI
    # endpoint gets, and which the Claude format does not know); no effort was chosen, so none is sent.
    assert extra["thinking"] == {"type": "disabled"} and "reasoning_effort" not in extra
    assert extra["_cache_ttl"] == "1h" and extra["_cache_mode"] == "write"


def test_uses_the_proxys_local_key(monkeypatch):
    from alice import config

    monkeypatch.setattr(config, "cliproxy_local_key", lambda: "yerel-anahtar")
    pc = ProviderConfig(name="cliproxy-claude", base_url="http://127.0.0.1:8317", kind="anthropic")
    assert pc.api_keys == ["yerel-anahtar"]
