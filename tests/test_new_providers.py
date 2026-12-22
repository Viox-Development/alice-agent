from __future__ import annotations

from alice.config import ENV_TEMPLATE, default_config_dict
from alice.providers.openai_compat import classify_error
from alice.voice.live import LiveError


def test_default_config_has_new_providers():
    p = default_config_dict()["providers"]
    assert p["zai"]["base_url"] == "https://api.z.ai/api/paas/v4"
    assert "glm-4.7-flash" in p["zai"]["models"]
    assert p["cohere"]["base_url"].endswith("/compatibility/v1")
    assert p["vercel"]["auto"] is False
    for key in ("ZAI_API_KEY", "COHERE_API_KEY", "AI_GATEWAY_API_KEY"):
        assert key in ENV_TEMPLATE


def test_gemini_billing_rate_limit_is_quota():
    body = ("You have reached a rate limit. Set up billing to increase your limits and unblock your work. "
            "https://aistudio.google.com/rate-limit")
    assert classify_error(429, body).kind == "quota"
    assert classify_error(429, "Rate limit reached, try again in 2s").kind == "rate_limit"


def test_live_error_limited():
    assert LiveError("gemini-live: received 1011 (internal error) You have reached a rate limit").limited
    assert LiveError("m: RESOURCE_EXHAUSTED").limited
    assert not LiveError("bağlanılamadı: timed out").limited
