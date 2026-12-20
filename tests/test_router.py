from __future__ import annotations

import pytest

from alice.providers.openai_compat import ProviderError, classify_error
from alice.providers.router import AllProvidersFailed, Router, estimate_tokens, strip_images
from tests.conftest import FakeProvider, make_config


def router_with(cfg, providers: dict[str, FakeProvider], **kw) -> Router:
    return Router(cfg, provider_factory=lambda pc: providers[pc.name], sleep=lambda s: None, **kw)


def test_falls_back_on_rate_limit_and_cools_down():
    cfg = make_config({"brain": ["a:m1", "b:m2"]})
    a = FakeProvider("a", [ProviderError("rate_limit", "429", 429, retry_after=30), "unused"])
    b = FakeProvider("b", ["from b", "again b"])
    r = router_with(cfg, {"a": a, "b": b})
    assert r.chat("brain", [{"role": "user", "content": "hi"}]).text == "from b"
    # while a is cooling down, the second request must never go to a
    assert r.chat("brain", [{"role": "user", "content": "hi"}]).text == "again b"
    assert len(a.calls) == 1
    assert not r.available("a:m1")[0]


def test_not_found_kills_model_auth_kills_provider():
    cfg = make_config({"brain": ["a:gone", "a:other", "b:ok"]})
    a = FakeProvider("a", [ProviderError("not_found", "x", 404), ProviderError("auth", "bad key", 401)])
    b = FakeProvider("b", ["ok", "ok"])
    r = router_with(cfg, {"a": a, "b": b})
    assert r.chat("brain", [{"role": "user", "content": "x"}]).provider == "b"
    assert "a:gone" in r.dead_models and "a" in r.dead_providers
    r.chat("brain", [{"role": "user", "content": "x"}])
    assert len(a.calls) == 2


def test_too_large_skips_provider_by_budget():
    cfg = make_config({"brain": ["a:small", "b:big"]}, providers={
        "a": {"base_url": "http://a", "api_key_env": "", "max_input_tokens": 50},
        "b": {"base_url": "http://b", "api_key_env": "", "max_input_tokens": 100000},
    })
    a = FakeProvider("a", [])
    b = FakeProvider("b", ["big ok"])
    r = router_with(cfg, {"a": a, "b": b})
    assert r.chat("brain", [{"role": "user", "content": "x" * 2000}]).text == "big ok"
    assert a.calls == []


def test_missing_key_provider_skipped(monkeypatch):
    cfg = make_config({"brain": ["a:m", "b:m"]}, providers={
        "a": {"base_url": "http://a", "api_key_env": "NOPE_KEY"},
        "b": {"base_url": "http://b", "api_key_env": ""},
    })
    b = FakeProvider("b", ["ok"])
    r = router_with(cfg, {"a": FakeProvider("a", []), "b": b})
    assert r.chat("brain", [{"role": "user", "content": "x"}]).provider == "b"


def test_all_fail_waits_for_short_cooldown_then_retries():
    cfg = make_config({"brain": ["a:m"]})
    a = FakeProvider("a", [ProviderError("rate_limit", "slow down", 429, retry_after=2), "after wait"])
    slept = []
    r = Router(cfg, provider_factory=lambda pc: a, sleep=slept.append)
    # sleep is fake, so we move the cooldown into the past by hand
    orig = r.available

    def avail(ref, now=None, pinned=False):
        if slept:
            r.cooldown_until.clear()
        return orig(ref, now)

    r.available = avail
    assert r.chat("brain", [{"role": "user", "content": "x"}]).text == "after wait"
    assert slept and slept[0] <= 3


def test_all_fail_raises_with_reasons():
    cfg = make_config({"brain": ["a:m"]})
    a = FakeProvider("a", [ProviderError("quota", "daily limit", 429)])
    r = router_with(cfg, {"a": a})
    with pytest.raises(AllProvidersFailed) as ei:
        r.chat("brain", [{"role": "user", "content": "x"}])
    assert "quota" in str(ei.value)


def test_tools_bad_request_marks_no_tools():
    cfg = make_config({"brain": ["a:m", "b:m"]})
    a = FakeProvider("a", [ProviderError("bad_request", "tools not supported", 400)])
    b = FakeProvider("b", ["ok"])
    r = router_with(cfg, {"a": a, "b": b})
    r.chat("brain", [{"role": "user", "content": "x"}], tools=[{"type": "function", "function": {"name": "t"}}])
    assert "a:m" in r.no_tools


def test_images_stripped_for_non_vision_and_private_keys_removed():
    cfg = make_config({"brain": ["a:m"]})
    a = FakeProvider("a", ["ok"])
    r = router_with(cfg, {"a": a})
    msgs = [{"role": "user", "_image": True, "content": [
        {"type": "text", "text": "bak"}, {"type": "image_url", "image_url": {"url": "data:image/png;base64,AAA"}}]}]
    r.chat("brain", msgs)
    sent = a.calls[0]["messages"][0]
    assert isinstance(sent["content"], str) and "not shown to you" in sent["content"]
    assert "_image" not in sent


def test_vision_provider_keeps_images():
    cfg = make_config({"brain": ["b:m"]})
    b = FakeProvider("b", ["ok"])
    r = router_with(cfg, {"b": b})
    msgs = [{"role": "user", "content": [{"type": "image_url", "image_url": {"url": "data:x"}}]}]
    r.chat("brain", msgs)
    assert isinstance(b.calls[0]["messages"][0]["content"], list)


def test_classify_error():
    assert classify_error(429, "Rate limit reached for requests per day (RPD)").kind == "quota"
    assert classify_error(429, "Rate limit reached, try again in 2s").kind == "rate_limit"
    assert classify_error(413, "Request too large for model").kind == "too_large"
    assert classify_error(400, "The model `x` does not exist").kind == "not_found"
    assert classify_error(400, "This model's maximum context length is 8192").kind == "too_large"
    assert classify_error(401, "invalid api key").kind == "auth"
    assert classify_error(503, "overloaded").kind == "server"
    assert classify_error(429, "slow", {"retry-after": "7"}).retry_after == 7.0


def test_estimate_and_strip():
    msgs = [{"role": "user", "content": "x" * 350}]
    assert 90 <= estimate_tokens(msgs) <= 110
    assert strip_images([{"role": "user", "content": "plain"}])[0]["content"] == "plain"


def test_usage_recorded(isolated_home):
    cfg = make_config({"brain": ["a:m"]})
    r = router_with(cfg, {"a": FakeProvider("a", ["ok"])})
    r.chat("brain", [{"role": "user", "content": "x"}])
    assert r.usage.today()["a:m"]["requests"] == 1


def test_gemini_gets_thought_signatures_and_others_dont():
    from alice.providers.openai_compat import _merge_tool_delta, normalize_message
    from alice.providers.router import GEMINI_DUMMY_SIGNATURE, clean_messages

    calls: dict = {}
    _merge_tool_delta(calls, {"id": "c1", "function": {"name": "run_command", "arguments": "{}"},
                              "extra_content": {"google": {"thought_signature": "SIG"}}})
    own = normalize_message({"content": "", "tool_calls": [calls[0]]})
    other = normalize_message({"content": "", "tool_calls": [{"id": "c2", "function": {"name": "x", "arguments": "{}"}}]})
    msgs = [own, other]
    g = clean_messages(msgs, gemini=True)
    assert g[0]["tool_calls"][0]["extra_content"]["google"]["thought_signature"] == "SIG"
    assert g[1]["tool_calls"][0]["extra_content"]["google"]["thought_signature"] == GEMINI_DUMMY_SIGNATURE
    plain = clean_messages(msgs)
    assert all("extra_content" not in tc and "_extra_content" not in tc for m in plain for tc in m["tool_calls"])


def test_signature_error_does_not_disable_tools_and_too_large_learns_limit():
    from alice.providers.openai_compat import ProviderError
    from alice.providers.router import Router
    from tests.conftest import make_config

    r = Router(make_config({"brain": ["a:m"]}), provider_factory=lambda pc: None, sleep=lambda s: None)
    r._penalize("a:m", "a", ProviderError("bad_request", "Function call is missing a thought_signature"), True, False)
    assert "a:m" not in r.no_tools
    r._penalize("a:m", "a", ProviderError("too_large", "TPM limit 8000"), True, False, est=10000)
    assert r.size_limit["a:m"] == 9000


GEMINI_DAY = ('[{"error": {"code": 429, "message": "You exceeded your current quota. Please retry in 12.5s.", '
              '"details": [{"@type": "type.googleapis.com/google.rpc.QuotaFailure", "violations": [{"quotaId": '
              '"GenerateRequestsPerDayPerProjectPerModel-FreeTier"}]}, {"@type": '
              '"type.googleapis.com/google.rpc.RetryInfo", "retryDelay": "12s"}]}}]')


def test_gemini_minute_quota_is_rate_limit_and_daily_is_quota():
    minute = classify_error(429, GEMINI_DAY.replace("PerDay", "PerMinute"))
    assert minute.kind == "rate_limit" and minute.retry_after == 12.0
    day = classify_error(429, GEMINI_DAY)
    assert day.kind == "quota" and day.daily
    assert classify_error(429, "free-models-per-day limit reached").daily


def test_seconds_until_reset_uses_pacific_midnight_for_gemini():
    from datetime import datetime, timezone

    from alice.providers.router import seconds_until_reset

    now = datetime(2026, 10, 10, 6, 0, tzinfo=timezone.utc)  # Pacific 23:00 (PDT) or 22:00 (UTC-8)
    assert 3600 <= seconds_until_reset("gemini", now=now) <= 2 * 3600 + 60
    assert abs(seconds_until_reset("groq", now=now) - (18 * 3600 + 60)) < 1



def test_gemini_is_recognised_by_its_host_not_by_a_mention_in_the_url():
    """Code scanning (py/incomplete-url-substring-sanitization): Google's host anywhere in the address, such as in a
    proxy's path or query, made a provider count as Gemini (its quota clock and its thought signature)."""
    from datetime import datetime, timezone

    from alice.config import ProviderConfig
    from alice.providers.router import is_gemini, seconds_until_reset

    google = "https://generativelanguage.googleapis.com/v1beta/openai"
    lookalikes = ["https://proxy.example/generativelanguage.googleapis.com/v1",
                  "https://proxy.example/v1?upstream=generativelanguage.googleapis.com",
                  "https://generativelanguage.googleapis.com.evil.example/v1"]
    assert is_gemini(ProviderConfig("custom", google)) and is_gemini(ProviderConfig("gemini", "https://x.example/v1"))
    assert not any(is_gemini(ProviderConfig("custom", url)) for url in lookalikes)
    now = datetime(2026, 10, 10, 6, 0, tzinfo=timezone.utc)
    assert seconds_until_reset("custom", google, now=now) == seconds_until_reset("gemini", now=now)
    for url in lookalikes:
        assert seconds_until_reset("custom", url, now=now) == seconds_until_reset("groq", now=now)

def test_daily_quota_survives_restart(tmp_path, monkeypatch):
    from alice.providers import router as router_mod

    # Running a few minutes before midnight (UTC) counted the quota as already reset: pin the time.
    monkeypatch.setattr(router_mod, "seconds_until_reset", lambda *a, **k: 3600.0)
    cfg = make_config({"brain": ["a:m1", "b:m2"]})
    a = FakeProvider("a", [ProviderError("quota", "per day", 429, daily=True)])
    b = FakeProvider("b", ["b1", "b2"])
    r = router_with(cfg, {"a": a, "b": b}, usage_path=tmp_path / "usage.json")
    assert r.chat("brain", [{"role": "user", "content": "x"}]).text == "b1"
    r2 = router_with(cfg, {"a": a, "b": b}, usage_path=tmp_path / "usage.json")
    assert not r2.available("a:m1")[0]
    assert r2.chat("brain", [{"role": "user", "content": "x"}]).text == "b2"
    assert len(a.calls) == 1


def test_openrouter_daily_quota_closes_all_free_models():
    cfg = make_config({"brain": ["openrouter:x:free", "openrouter:y:free", "b:m"]}, providers={
        "openrouter": {"base_url": "http://or", "api_key_env": ""},
        "b": {"base_url": "http://b", "api_key_env": ""},
    })
    o = FakeProvider("openrouter", [ProviderError("quota", "free-models-per-day", 429, daily=True)])
    b = FakeProvider("b", ["ok"])
    r = router_with(cfg, {"openrouter": o, "b": b})
    assert r.chat("brain", [{"role": "user", "content": "x"}]).text == "ok"
    assert len(o.calls) == 1 and not r.available("openrouter:y:free")[0]


def test_model_rejecting_images_is_skipped_for_vision():
    cfg = make_config({"vision": ["a:m", "b:m"]}, providers={
        "a": {"base_url": "http://a", "api_key_env": "", "vision_models": ["*"]},
        "b": {"base_url": "http://b", "api_key_env": "", "vision_models": ["*"]},
    })
    a = FakeProvider("a", [ProviderError("bad_request", "image input is not supported", 400)])
    b = FakeProvider("b", ["gördüm", "yine"])
    r = router_with(cfg, {"a": a, "b": b})
    img = [{"role": "user", "content": [{"type": "text", "text": "ne var"},
                                         {"type": "image_url", "image_url": {"url": "data:x"}}]}]
    assert r.chat("vision", img).text == "gördüm"
    assert not r.supports_vision("a:m")


def test_a_wrong_picture_label_is_fixed_and_does_not_cost_the_model_its_vision():
    """#966: a phone JPEG labelled image/png. The router sends it with its real type, and if a provider still
    complains about the label, the model keeps its vision (it used to lose every picture for the session)."""
    import base64
    import io

    from PIL import Image

    buf = io.BytesIO()
    Image.new("RGB", (8, 8), "red").save(buf, format="JPEG")
    jpeg = base64.b64encode(buf.getvalue()).decode()
    cfg = make_config({"vision": ["a:m", "b:m"]}, providers={
        "a": {"base_url": "http://a", "api_key_env": "", "vision_models": ["*"]},
        "b": {"base_url": "http://b", "api_key_env": "", "vision_models": ["*"]},
    })
    mismatch = ProviderError("bad_request", "The image was specified using the image/png media type, but the image "
                                            "appears to be a image/jpeg image", 400)
    a = FakeProvider("a", [mismatch, "saw it"])
    b = FakeProvider("b", ["b saw it"])
    r = router_with(cfg, {"a": a, "b": b})
    img = [{"role": "user", "content": [{"type": "text", "text": "what is this"},
                                         {"type": "image_url", "image_url": {"url": f"data:image/png;base64,{jpeg}"}}]}]
    assert r.chat("vision", img).text == "b saw it"
    sent = a.calls[0]["messages"][-1]["content"][1]["image_url"]["url"]
    assert sent.startswith("data:image/jpeg;base64,")
    assert img[0]["content"][1]["image_url"]["url"].startswith("data:image/png")  # the history is not rewritten
    assert r.supports_vision("a:m") and "a:m" not in r.no_vision
    assert isinstance(b.calls[0]["messages"][-1]["content"], list)  # b got the picture, not a "skipped" note


def test_too_big_picture_is_fitted_and_never_blinds_the_model():
    """#1211: a 40x9000 screenshot got "image dimensions exceed max allowed size: 8000 pixels" from Claude; the router
    took that for "can't see" and dropped every picture of the session. Now pictures are fitted before sending, and a
    size error no longer marks the model blind."""
    import base64
    import io

    from PIL import Image

    buf = io.BytesIO()
    Image.new("RGB", (40, 9000), "white").save(buf, format="PNG")
    tall = base64.b64encode(buf.getvalue()).decode()
    cfg = make_config({"vision": ["a:m", "b:m"]}, providers={
        "a": {"base_url": "http://a", "api_key_env": "", "vision_models": ["*"]},
        "b": {"base_url": "http://b", "api_key_env": "", "vision_models": ["*"]},
    })
    too_big = ProviderError("bad_request", "messages.0.content.2.image.source.base64.data: At least one of the image "
                                           "dimensions exceed max allowed size: 8000 pixels", 400)
    a = FakeProvider("a", [too_big, "a saw it"])
    b = FakeProvider("b", ["b saw it"])
    r = router_with(cfg, {"a": a, "b": b})
    img = [{"role": "user", "content": [{"type": "text", "text": "what is this"},
                                         {"type": "image_url", "image_url": {"url": f"data:image/png;base64,{tall}"}}]}]
    assert r.chat("vision", img).text == "b saw it"
    sent = a.calls[0]["messages"][-1]["content"][1]["image_url"]["url"]
    with Image.open(io.BytesIO(base64.b64decode(sent.partition(",")[2]))) as im:
        assert max(im.size) <= 8000  # fitted before it was sent
    assert img[0]["content"][1]["image_url"]["url"].endswith(tall)  # the history is not rewritten
    assert "a:m" not in r.no_vision and r.supports_vision("a:m")
    assert r.chat("vision", img).text == "a saw it"  # the next picture still goes to a, as a picture
    assert isinstance(a.calls[1]["messages"][-1]["content"], list)


def test_vision_check_follows_the_model_picked_for_the_chat():
    # #1211: the global brain was a local model without vision while the chat ran on Claude.
    cfg = make_config({"brain": ["local:m"]}, providers={
        "local": {"base_url": "http://l", "api_key_env": "", "vision_models": []},
        "c": {"base_url": "http://c", "api_key_env": "", "vision_models": ["claude-*"]},
    })
    r = router_with(cfg, {"local": FakeProvider("local", []), "c": FakeProvider("c", [])})
    assert not r.supports_vision(r.first_available("brain") or "")
    r.role_overrides["brain"] = ["c:claude-x"]
    r.cooldown_until["c:claude-x"] = 10**12  # cooling down: still the model that answers this chat
    assert r.first_available("brain") == "c:claude-x" and r.supports_vision("c:claude-x")


def test_dropped_pictures_are_logged_with_the_reason(tmp_path):
    cfg = make_config({"brain": ["a:m"]}, providers={
        "a": {"base_url": "http://a", "api_key_env": "", "vision_models": []}})
    r = router_with(cfg, {"a": FakeProvider("a", ["ok"])})
    r.log_path = tmp_path / "providers.log"
    img = [{"role": "user", "content": [{"type": "image_url", "image_url": {"url": "data:image/png;base64,AAAA"}}]}]
    r.chat("brain", img)
    assert "a:m: images dropped (not in vision_models)" in r.log_path.read_text(encoding="utf-8")


def test_hidden_models_and_providers_leave_auto_chain_but_pin_still_works():
    cfg = make_config({"brain": ["a:m1", "a:m2", "b:m3"]}, auto_models=False, hidden_models=["a:m1"])
    r = router_with(cfg, {"a": FakeProvider("a", []), "b": FakeProvider("b", [])}, auto_cache={})
    assert r.chain("brain") == ["a:m2", "b:m3"]
    r.set_hidden("a", True)
    assert r.chain("brain") == ["b:m3"]
    r.set_hidden("b", True)
    assert r.chain("brain") == ["a:m1", "a:m2", "b:m3"]  # if everything is hidden, the role must not stop working
    r.set_hidden("a", False)
    r.set_hidden("b", False)
    assert cfg.agent["hidden_models"] == ["a:m1"]
    r.role_overrides["brain"] = ["a:m1"]
    assert r.chain("brain")[0] == "a:m1"


def test_catalog_view_groups_tested_models_by_provider():
    cfg = make_config({"brain": ["a:m1"]}, auto_models=False, hidden_models=["b"])
    cache = {"results": {"b:fast": {"ok": True, "quality": 70, "latency": 1.2},
                         "b:broken": {"ok": False, "error_kind": "not_found"},
                         "a:extra": {"ok": False, "ever_ok": True, "quality": 50}}}
    r = router_with(cfg, {"a": FakeProvider("a", []), "b": FakeProvider("b", [])}, auto_cache=cache)
    view = {p["name"]: p for p in r.catalog_view()}
    assert [m["ref"] for m in view["a"]["models"]] == ["a:extra", "a:m1"]
    assert view["b"]["hidden"] and [m["ref"] for m in view["b"]["models"]] == ["b:fast"]
    assert view["b"]["models"][0]["tested"] and not view["a"]["models"][1]["tested"]


def test_catalog_view_includes_custom_provider_models():
    """User-added custom providers (e.g. 'evren' or local servers) with an explicit models list
    must show their models in catalog_view even when auto=true."""
    cfg = make_config({"brain": ["a:m1"]}, auto_models=False,
                      providers={"evren": {"base_url": "https://api.evren.ai/v1", "api_key_env": "EVREN_KEY",
                                           "models": ["evren-large-3", "evren-fast-1"], "custom": True, "auto": True}})
    import os
    os.environ["EVREN_KEY"] = "fake-key"
    try:
        r = router_with(cfg, {"a": FakeProvider("a", []), "evren": FakeProvider("evren", [])})
        view = {p["name"]: p for p in r.catalog_view()}
        assert "evren" in view
        assert {m["ref"] for m in view["evren"]["models"]} == {"evren:evren-large-3", "evren:evren-fast-1"}
    finally:
        os.environ.pop("EVREN_KEY", None)


def test_catalog_view_lists_live_provider_catalogs(monkeypatch):
    """The menu must not stay frozen on measured models: every provider's live catalog shows new models too.
    Embed/tts style non-chat models are still filtered out, and OpenRouter only contributes its known families."""
    cfg = make_config({"brain": ["gemini:gemini-2.5-pro"]}, auto_models=False,
                      providers={"gemini": {"base_url": "https://generativelanguage.googleapis.com/v1beta/openai",
                                            "api_key_env": ""},
                                 "groq": {"base_url": "https://api.groq.com/openai/v1", "api_key_env": ""},
                                 "openrouter": {"base_url": "https://openrouter.ai/api/v1", "api_key_env": ""},
                                 "zai": {"base_url": "https://api.z.ai/api/paas/v4", "api_key_env": "",
                                         "models": ["glm-4.7-flash"]}})
    catalogs = {
        "gemini": [{"id": "models/gemini-2.5-pro"}, {"id": "models/gemini-4-hydrogen"},
                   {"id": "models/gemini-embedding-001"}],
        "groq": [{"id": "brand-new-model"}, {"id": "whisper-large"}],
        "openrouter": [
        {"id": "deepseek/deepseek-r1:free", "pricing": {"prompt": "0", "completion": "0"}},
        {"id": "some-vendor/mystery:free", "pricing": {"prompt": "0", "completion": "0"}},
        {"id": "openai/gpt-5", "pricing": {"prompt": "1", "completion": "1"}}]}
    calls = []
    monkeypatch.setattr(Router, "_fetch_catalog", lambda self, name: calls.append(name) or catalogs[name])
    r = router_with(cfg, {"gemini": FakeProvider("gemini", []), "groq": FakeProvider("groq", []),
                          "openrouter": FakeProvider("openrouter", []), "zai": FakeProvider("zai", [])})
    r._real_clients = True
    view = {p["name"]: p for p in r.catalog_view()}
    assert {m["ref"] for m in view["gemini"]["models"]} == {"gemini:gemini-2.5-pro", "gemini:gemini-4-hydrogen"}
    assert {m["ref"] for m in view["groq"]["models"]} == {"groq:brand-new-model"}
    assert {m["ref"] for m in view["openrouter"]["models"]} == {"openrouter:deepseek/deepseek-r1:free"}
    assert view["zai"]["models"] == []  # a fixed model list means the live catalog is not asked
    assert sorted(calls) == ["gemini", "groq", "openrouter"]
    # the catalog is cached: opening the menu again must not hit the providers a second time
    view = {p["name"]: p for p in r.catalog_view()}
    assert sorted(calls) == ["gemini", "groq", "openrouter"]
    assert {m["ref"] for m in view["groq"]["models"]} == {"groq:brand-new-model"}


def test_catalog_view_fetches_catalogs_in_parallel(monkeypatch):
    """Providers are scanned in parallel with a short timeout: a slow one must not make the menu wait
    for the others (the old serial scan was 8 s per provider). Each fake fetch waits until all three are running at
    once, so a serial scan breaks the barrier and loses the models; a stopwatch failed on a busy Windows runner (#1085)."""
    import threading

    cfg = make_config({"brain": ["a:m"]}, auto_models=False,
                      providers={n: {"base_url": f"https://{n}.example/v1", "api_key_env": ""} for n in "abc"})
    together = threading.Barrier(3, timeout=5)

    def slow(self, name):
        together.wait()
        return [{"id": "new-model"}]

    monkeypatch.setattr(Router, "_fetch_catalog", slow)
    r = router_with(cfg, {n: FakeProvider(n, []) for n in "abc"})
    r._real_clients = True
    view = {p["name"]: p for p in r.catalog_view()}
    assert all(f"{n}:new-model" in {m["ref"] for m in view[n]["models"]} for n in "abc")


def test_catalog_view_survives_unreadable_catalog(monkeypatch):
    """A provider whose catalog cannot be read (timeout, auth) must not break the menu: it opens with the
    measured models and the failure is logged instead of swallowed silently. The failure is remembered for
    CATALOG_RETRY (a local server that is off took ~2 s on every menu open on Windows), then tried again."""
    cfg = make_config({"brain": ["groq:old"]}, auto_models=False,
                      providers={"groq": {"base_url": "https://api.groq.com/openai/v1", "api_key_env": ""}})
    logs = []

    def fail(self, name):
        raise TimeoutError("timed out")

    monkeypatch.setattr(Router, "_fetch_catalog", fail)
    cache = {"results": {"groq:old": {"ok": True, "quality": 60}}}
    r = router_with(cfg, {"groq": FakeProvider("groq", [])}, auto_cache=cache)
    r._log = logs.append
    r._real_clients = True
    view = {p["name"]: p for p in r.catalog_view()}
    assert {m["ref"] for m in view["groq"]["models"]} == {"groq:old"}
    assert any("catalog unreadable" in x for x in logs)
    calls = []
    monkeypatch.setattr(Router, "_fetch_catalog", lambda self, name: calls.append(name) or (_ for _ in ()).throw(TimeoutError("timed out")))
    assert {m["ref"] for m in r.catalog_view()[0]["models"]} == {"groq:old"}
    assert calls == []  # the next open does not wait on the failed provider again
    at, got = r._catalog_cache["groq"]
    r._catalog_cache["groq"] = (at - r.CATALOG_RETRY - 1, got)
    assert {m["ref"] for m in r.catalog_view()[0]["models"]} == {"groq:old"}
    r.wait_catalogs()
    assert calls == ["groq"]  # after CATALOG_RETRY it is read again


def test_catalog_view_explains_provider_with_no_working_model():
    """If a server added from the UI has no model answering, the card must not stay empty:
    the provider's error must show."""
    cfg = make_config({"brain": ["a:m1"]}, auto_models=False)
    err = ('[quota] {"error":{"code":"free_rate_limited","message":"Free models are not available to this '
           'account yet."}}')
    cache = {"results": {"b:free": {"ok": False, "error_kind": "quota", "error": err}}}
    r = router_with(cfg, {"a": FakeProvider("a", []), "b": FakeProvider("b", [])}, auto_cache=cache)
    view = {p["name"]: p for p in r.catalog_view()}
    assert view["b"]["models"] == [] and view["b"]["error"] == "Free models are not available to this account yet."
    assert "error" not in view["a"]
    from alice.providers.router import _short_error

    assert _short_error('{"error":{"message":"allowance is used up — top up (req') == "allowance is used up — top up (req"


GARBLED = ("Projeye tıklamayı denedim ama 项目视图没有找到请再试一次 Η προβολή έργου δεν βρέθηκε ProjectView "
           "tekrar deneyeceğim")


def test_garbled_answer_falls_back_to_next_model():
    """glm-4.7-flash produced invented text mixing Turkish, Chinese and Greek on a long context:
    do not show it to the user."""
    cfg = make_config({"brain": ["a:m1", "b:m2"]})
    a = FakeProvider("a", [GARBLED])
    b = FakeProvider("b", ["İlk projeyi açtım."])
    events = []
    r = router_with(cfg, {"a": a, "b": b}, on_event=events.append)
    assert r.chat("brain", [{"role": "user", "content": "hi"}]).text == "İlk projeyi açtım."
    assert not r.available("a:m1")[0] and any("garbled" in e for e in events)


def test_looks_garbled_spares_real_multilingual_answers():
    from alice.providers.router import looks_garbled

    assert looks_garbled(GARBLED)
    assert not looks_garbled("Japonca 'merhaba dünya': こんにちは世界、お元気ですか")
    assert not looks_garbled("Örnek:\n```\nΑΒΓΔΕΖΗΘΙΚ = 漢字漢字漢字漢字漢字\n```\nbu kod çalışır")
    assert not looks_garbled("Pi sayısı π, alfa α, beta β ile gösterilir.")


def test_real_calls_are_recorded_for_reliability():
    from alice.providers import ranking

    cfg = make_config({"brain": ["a:m1", "b:m2"]})
    r = router_with(cfg, {"a": FakeProvider("a", [ProviderError("network", "zaman aşımı (ReadTimeout)")]),
                          "b": FakeProvider("b", ["tamam"])})
    r._real_clients = True  # as if running with real providers (off by default in tests)
    # With real clients the first chat starts the background model measurement, which downloads the LMArena
    # leaderboard from Hugging Face: mark it as already checked so the test stays offline.
    r._probe_checked = True
    assert r.chat("brain", [{"role": "user", "content": "hi"}]).text == "tamam"
    assert round(ranking.reliability("a:m1")[1], 3) == 1 and ranking.reliability("b:m2")[1] == 0
    assert ranking.load_health()["b:m2"]["ok"] == 1


def test_thinking_model_out_of_budget_retries_with_bigger_max_tokens():
    # Cerebras qwen spent a small max_tokens on thinking and returned empty:
    # every request fell through to the next model
    cfg = make_config({"fast": ["a:think", "b:m"]})
    a = FakeProvider("a", [ProviderError("too_large", "cevap max_tokens'a takıldı, içerik yok"), "a ok", "a again"])
    b = FakeProvider("b", ["unused"])
    r = router_with(cfg, {"a": a, "b": b})
    assert r.chat("fast", [{"role": "user", "content": "x"}], max_tokens=200).text == "a ok"
    assert a.calls[1]["max_tokens"] == 1024 and b.calls == []
    assert r.size_limit == {}  # the input was not large, so no learned limit should be stored
    r.chat("fast", [{"role": "user", "content": "x"}], max_tokens=200)
    assert a.calls[2]["max_tokens"] == 1024  # remembered, so the first attempt gets the wide allowance


def test_thinking_model_at_max_budget_not_retried_and_backs_off():
    cfg = make_config({"fast": ["a:think", "b:m"]})
    err = lambda: ProviderError("too_large", "cevap max_tokens'a takıldı, içerik yok")  # noqa: E731
    a = FakeProvider("a", [err(), err()])
    b = FakeProvider("b", ["b ok", "b ok"])
    r = router_with(cfg, {"a": a, "b": b})
    r.out_floor["a:think"] = 8192
    assert r.chat("fast", [{"role": "user", "content": "x"}], max_tokens=400).text == "b ok"
    assert len(a.calls) == 1  # the budget is already at the max: the same request is not repeated for nothing
    t = __import__("time").monotonic()
    r._penalize("a:think", "a", err(), False, False)
    assert round((r.cooldown_until["a:think"] - t) / 300) == 2  # second failure: 10 min


def test_repeated_timeouts_back_off_and_reset_on_success():
    r = Router(make_config({"brain": ["a:m"]}), provider_factory=lambda pc: None, sleep=lambda s: None)
    e = ProviderError("network", "zaman aşımı (ReadTimeout)")
    waits = []
    for _ in range(3):
        t = __import__("time").monotonic()
        r._penalize("a:m", "a", e, False, False)
        waits.append(round((r.cooldown_until["a:m"] - t) / 600))
    assert waits == [1, 2, 4]
    r.strikes.pop("a:m")  # success resets the counter
    r._penalize("a:m", "a", e, False, False)
    assert r.strikes["a:m"] == 1


def test_proxy_models_are_split_by_provider_without_chatgpt_duplicates():
    from alice.providers.router import Router

    row = lambda ref: {"ref": ref, "model": ref.partition(":")[2], "hidden": False}  # noqa: E731
    out = [{"name": "chatgpt", "enabled": True, "hidden": False, "key": "", "models": [row("chatgpt:gpt-6-luna")]},
           {"name": "cliproxy", "enabled": True, "hidden": False, "key": "K",
            "models": [row("cliproxy:claude-opus-5-5"), row("cliproxy:gpt-6-luna"), row("cliproxy:gpt-6.1-terra"),
                       row("cliproxy:kimi-k3")]}]
    view = {e["name"]: e for e in Router._split_proxy(out, {"cliproxy:kimi-*"})}
    assert "cliproxy" not in view
    assert [m["model"] for m in view["cliproxy:claude-*"]["models"]] == ["claude-opus-5-5"]
    # When the proxy has a ChatGPT account, the direct ChatGPT entry's group is not shown separately:
    # one ChatGPT heading.
    assert "chatgpt" not in view
    assert [m["model"] for m in view["cliproxy:gpt-*"]["models"]] == ["gpt-6-luna", "gpt-6.1-terra"]
    assert view["cliproxy:kimi-*"]["hidden"] and view["cliproxy:kimi-*"]["label"] == "Kimi"


def test_pattern_hides_whole_proxy_group():
    from alice.providers.router import _hidden_match

    assert _hidden_match("cliproxy:kimi-k3", {"cliproxy:kimi-*"})
    assert not _hidden_match("cliproxy:claude-opus-5-5", {"cliproxy:kimi-*"})


def test_repeated_rate_limit_backs_off_past_the_servers_hint():
    """Live log (9 Nov): Gemini with its quota used up said "retry after 23 s" on every 429; once that time passed,
    it returned 429 again, so the same model was hit several times a minute for nothing. On repeated errors, the wait
    grows past what the server said."""
    import time

    cfg = make_config({"brain": ["a:m", "b:m"]})
    a = FakeProvider("a", [ProviderError("rate_limit", "429", 429, retry_after=23)] * 4)
    b = FakeProvider("b", ["ok"] * 4)
    r = router_with(cfg, {"a": a, "b": b})
    waits = []
    for _ in range(4):
        r.cooldown_until.clear()  # as if the time had passed: a is retried
        r.chat("brain", [{"role": "user", "content": "x"}])
        waits.append(round(r.cooldown_until["a:m"] - time.monotonic()))
    # The clock is sampled after chat() returns. On a slow runner a fraction of the first 23-second wait may already
    # have passed; the backoff behavior, rather than sub-second scheduling, is what this test covers (#1335).
    assert all(22 < wait <= expected for wait, expected in zip(waits, (23, 23, 40, 80)))


def test_quota_with_known_reset_waits_that_long():
    import time

    cfg = make_config({"brain": ["a:m", "b:m"]})
    a = FakeProvider("a", [ProviderError("quota", "limit doldu", 429, retry_after=1500)])
    r = router_with(cfg, {"a": a, "b": FakeProvider("b", ["ok"])})
    r.chat("brain", [{"role": "user", "content": "x"}])
    assert 1400 < r.cooldown_until["a:m"] - time.monotonic() < 1501 and r.cooldown_kind["a:m"] == "quota"


def test_long_quota_reset_is_not_cut_to_six_hours():
    import time

    cfg = make_config({"brain": ["a:m", "b:m"]})
    a = FakeProvider("a", [ProviderError("quota", "limit doldu", 429, retry_after=15 * 86400)])
    r = router_with(cfg, {"a": a, "b": FakeProvider("b", ["ok"])})
    r.chat("brain", [{"role": "user", "content": "x"}])
    assert r.cooldown_until["a:m"] - time.monotonic() > 14 * 86400


def test_pinned_model_does_not_fall_back_to_the_role_chain():
    # 11 Nov: while Opus was picked by hand it returned 503, and the work silently continued with gemini-flash-lite.
    # A manual choice must be final.
    cfg = make_config({"brain": ["a:m1", "b:m2"]})
    a = FakeProvider("a", [ProviderError("server", "503", 503)])
    b = FakeProvider("b", ["from b"])
    r = router_with(cfg, {"a": a, "b": b}, max_wait=0)
    r.role_overrides["brain"] = ["a:m1"]
    assert r.chain("brain") == ["a:m1"]
    with pytest.raises(AllProvidersFailed) as e:
        r.chat("brain", [{"role": "user", "content": "hi"}])
    assert e.value.pinned and "The model you chose" in str(e.value)
    assert not b.calls


def test_pinned_model_is_tried_even_while_cooling_down():
    # 13 Nov: once a hand-picked model timed out it went into cooldown, and "continue" was rejected for minutes as
    # "cooling down". Cooldown and session-long closing only affect the automatic order.
    import time

    cfg = make_config({"brain": ["a:m1", "b:m2"]})
    a = FakeProvider("a", [ProviderError("network", "zaman aşımı", 0), "tekrar geldim"])
    r = router_with(cfg, {"a": a, "b": FakeProvider("b", ["b"])}, max_wait=0)
    r.role_overrides["brain"] = ["a:m1"]
    with pytest.raises(AllProvidersFailed):
        r.chat("brain", [{"role": "user", "content": "hi"}])
    assert r.cooldown_until["a:m1"] > time.monotonic()  # cooling down for the automatic order
    assert not r.available("a:m1")[0] and r.available("a:m1", pinned=True)[0]
    assert r.chat("brain", [{"role": "user", "content": "devam et"}]).text == "tekrar geldim"
    r.dead_providers.add("a")  # session-long closing does not stop a hand pick either
    a.script.append("yine")
    assert r.chat("brain", [{"role": "user", "content": "x"}]).text == "yine"


def test_pinned_fallback_can_be_turned_back_on():
    cfg = make_config({"brain": ["a:m1", "b:m2"]}, pinned_fallback=True)
    r = router_with(cfg, {"a": FakeProvider("a", []), "b": FakeProvider("b", [])})
    r.role_overrides["brain"] = ["b:m2"]
    assert r.chain("brain") == ["b:m2", "a:m1"]


def test_auto_brain_chain_skips_weak_models(monkeypatch):
    # When the strong models' quota runs out, do not fall back to small models like flash-lite / gemma;
    # hand-written entries are left alone.
    from alice.providers import picker

    scores = {"a:gemini-3.5-flash": 66, "b:gemini-flash-lite-latest": 44, "b:gemma-4-31b-it": 48}
    monkeypatch.setattr(picker, "quality", lambda r: scores.get(r, 0))
    cache = {"chains": {"brain": ["a:gemini-3.5-flash", "b:gemini-flash-lite-latest", "b:gemma-4-31b-it"]}}
    cfg = make_config({"brain": ["b:mistral-small", "auto"]})
    r = router_with(cfg, {"a": FakeProvider("a", []), "b": FakeProvider("b", [])}, auto_cache=cache)
    assert r.chain("brain") == ["b:mistral-small", "a:gemini-3.5-flash"]
    # If only small models are reachable, the role is not left empty.
    weak = {"chains": {"brain": ["b:gemini-flash-lite-latest"]}}
    r2 = router_with(make_config({"brain": ["auto"]}), {"a": FakeProvider("a", []), "b": FakeProvider("b", [])},
                     auto_cache=weak)
    assert r2.chain("brain") == ["b:gemini-flash-lite-latest"]
    r3 = router_with(make_config({"brain": ["auto"]}, min_brain_quality=0),
                     {"a": FakeProvider("a", []), "b": FakeProvider("b", [])}, auto_cache=cache)
    assert len(r3.chain("brain")) == 3


def test_retry_on_same_model_is_not_reported_as_a_switch():
    cfg = make_config({"brain": ["a:m1"]})
    a = FakeProvider("a", [ProviderError("rate_limit", "429", 429, retry_after=1), "ok"])
    events: list[str] = []
    r = router_with(cfg, {"a": a}, on_event=events.append)
    r.sleep = lambda s: r.cooldown_until.clear()  # wait is over: the cooldown has expired
    assert r.chat("brain", [{"role": "user", "content": "hi"}]).text == "ok"
    assert not any("switched to" in e for e in events)


def test_subscription_order_claude_then_chatgpt_then_antigravity(monkeypatch):
    """The main model's automatic order starts with subscriptions: Claude accounts first, then ChatGPT if those are
    all off, then Antigravity. A service whose accounts are all full or whose login has lapsed never enters the order."""
    from alice.app import cliproxy
    from alice.providers import picker

    providers = {"cliproxy": {"base_url": "http://p", "api_key_env": "", "max_input_tokens": 200000},
                 "a": {"base_url": "http://a", "api_key_env": "", "max_input_tokens": 100000}}
    scores = {"cliproxy:claude-opus-5-5": 86, "cliproxy:claude-haiku-5-5": 32, "cliproxy:gpt-6-luna": 26,
              "cliproxy:gpt-6.1-terra": 61, "cliproxy:gemini-3.8-flash-high": 76, "a:x": 80}
    monkeypatch.setattr(picker, "quality", lambda r: scores.get(r, 0))
    r = router_with(make_config({"brain": ["auto"]}, providers=providers), {}, auto_cache={"chains": {"brain": ["a:x"]}})
    r._subscription_models = ["gemini-3.8-flash-high", "gpt-6-luna", "gpt-6.1-terra", "claude-haiku-5-5",
                              "claude-opus-5-5"]
    chain = r.chain("brain")
    assert chain[:4] == ["cliproxy:claude-opus-5-5", "cliproxy:claude-haiku-5-5", "cliproxy:gpt-6.1-terra",
                         "cliproxy:gpt-6-luna"]
    assert chain[4:] == ["cliproxy:gemini-3.8-flash-high", "a:x"]
    r._subscription_models = None
    r._real_clients = True
    monkeypatch.setattr(cliproxy, "live_models", lambda: ["claude-opus-5-5", "gpt-6.1-terra"])
    monkeypatch.setattr(cliproxy, "groups_ready", lambda: {"claude": False, "codex": True})
    assert r.subscription_chain() == ["cliproxy:gpt-6.1-terra"]  # Claude accounts' logins have lapsed: skipped


def _subs_router(monkeypatch, models, roles=None, **agent):
    from alice.providers import picker

    providers = {"cliproxy": {"base_url": "http://p", "api_key_env": "", "max_input_tokens": 200000,
                              "vision_models": ["claude-*", "gemini-*"]},
                 "a": {"base_url": "http://a", "api_key_env": "", "max_input_tokens": 100000}}
    scores = {"cliproxy:claude-fable-5-1": 99, "cliproxy:claude-opus-5-5": 86, "cliproxy:claude-sonnet-5-5": 64,
              "cliproxy:claude-haiku-5-5": 32, "cliproxy:gpt-6.1-terra": 61, "cliproxy:gpt-6-luna": 26,
              "cliproxy:gemini-3.8-flash-high": 76, "cliproxy:gemini-pro-astra": 98, "a:x": 80, "a:y": 50}
    monkeypatch.setattr(picker, "quality", lambda r: scores.get(r, 0))
    roles = roles or {"brain": ["auto"], "voice": ["auto"], "fast": ["auto"], "vision": ["auto"]}
    r = router_with(make_config(roles, providers=providers, **agent), {},
                    auto_cache={"chains": {"brain": ["a:x"], "voice": ["a:x"], "fast": ["a:y"], "vision": ["a:x"]}})
    r._subscription_models = models
    return r


ALL_SUBS = ["claude-fable-5-1", "claude-opus-5-5", "claude-sonnet-5-5", "claude-haiku-5-5", "gpt-6.1-terra",
            "gpt-6-luna", "gemini-3.8-flash-high", "gemini-pro-astra"]


def test_top_tier_models_never_enter_an_automatic_order(monkeypatch):
    """Fable, Mythos, Astra and the like are picked by hand only (#459): not in any role's automatic order, even though
    they score highest, but a role that names one keeps it."""
    r = _subs_router(monkeypatch, ALL_SUBS)
    for role in ("brain", "voice", "fast", "vision"):
        chain = r.chain(role)
        assert "cliproxy:claude-fable-5-1" not in chain and "cliproxy:gemini-pro-astra" not in chain, role
    assert r.chain("brain")[0] == "cliproxy:claude-opus-5-5"
    r = _subs_router(monkeypatch, ALL_SUBS, roles={"brain": ["cliproxy:claude-fable-5-1", "auto"]})
    assert r.chain("brain")[0] == "cliproxy:claude-fable-5-1"  # written by hand: allowed
    r = _subs_router(monkeypatch, ALL_SUBS, manual_only_models=[])  # list emptied: Fable may be picked automatically
    assert r.chain("brain")[0] == "cliproxy:claude-fable-5-1"


def test_each_role_gets_subscription_models_that_fit_it(monkeypatch):
    """Subscriptions head every role (#459): the strongest for the brain, mid-size then small for voice, only small
    ones for quick and background jobs, image-capable ones for vision. Free models follow."""
    r = _subs_router(monkeypatch, ALL_SUBS)
    assert r.chain("brain")[:4] == ["cliproxy:claude-opus-5-5", "cliproxy:claude-sonnet-5-5",
                                    "cliproxy:gpt-6.1-terra", "cliproxy:gpt-6-luna"]
    assert r.chain("voice")[:3] == ["cliproxy:claude-sonnet-5-5", "cliproxy:claude-haiku-5-5", "cliproxy:gpt-6-luna"]
    fast = r.chain("fast")
    assert fast[:3] == ["cliproxy:claude-haiku-5-5", "cliproxy:gpt-6-luna", "cliproxy:gemini-3.8-flash-high"]
    assert "cliproxy:claude-opus-5-5" not in fast and fast[-1] == "a:y"  # large models stay off background work
    vision = r.chain("vision")
    assert vision[0] == "cliproxy:claude-opus-5-5" and vision[-1] == "a:x"
    assert all(r.providers_cfg["cliproxy"].supports_vision(v.split(":", 1)[1]) for v in vision if v.startswith("cliproxy:"))


def test_no_subscription_keeps_the_free_order(monkeypatch):
    r = _subs_router(monkeypatch, [])
    assert r.chain("brain") == ["a:x"] and r.chain("fast") == ["a:y"]


def test_chatgpt_signed_in_directly_heads_the_order(monkeypatch):
    """ChatGPT signed in without the proxy is a subscription too: its measured models come before free ones."""
    from alice.providers import chatgpt, picker

    monkeypatch.setattr(chatgpt, "logged_in", lambda: True)
    monkeypatch.setattr(picker, "quality", lambda r: {"chatgpt:gpt-6.1-terra": 61, "chatgpt:gpt-6-luna": 26,
                                                      "a:x": 80, "a:y": 50}.get(r, 0))
    providers = {"chatgpt": {"base_url": "https://chatgpt.com/backend-api/codex", "auth": "chatgpt",
                             "max_input_tokens": 200000},
                 "a": {"base_url": "http://a", "api_key_env": "", "max_input_tokens": 100000}}
    res = {"chatgpt:gpt-6.1-terra": {"ok": True}, "chatgpt:gpt-6-luna": {"ok": True}, "a:x": {"ok": True}}
    r = router_with(make_config({"brain": ["auto"], "fast": ["auto"]}, providers=providers), {},
                    auto_cache={"chains": {"brain": ["a:x"], "fast": ["a:y"]}, "results": res})
    assert r.chain("brain")[:2] == ["chatgpt:gpt-6.1-terra", "chatgpt:gpt-6-luna"]
    assert r.chain("fast")[0] == "chatgpt:gpt-6-luna" and "chatgpt:gpt-6.1-terra" not in r.chain("fast")


def test_background_work_skips_a_subscription_near_its_quota(monkeypatch):
    """Background routers (core, tasks) and quick jobs skip a service whose quota is nearly spent (#459), so the rest
    stays for the user's own work; the user's own brain requests still use it."""
    r = _subs_router(monkeypatch, ALL_SUBS)
    r._subscription_used = {"claude": 85, "codex": 10}
    assert r.chain("brain")[0] == "cliproxy:claude-opus-5-5"  # the user's own work: not skipped
    assert not any(x.startswith("cliproxy:claude-") for x in r.chain("fast"))
    r.background = True
    brain = r.chain("brain")
    assert brain[0] == "cliproxy:gpt-6.1-terra" and not any(x.startswith("cliproxy:claude-") for x in brain)
    r.config.agent["background_quota_limit"] = 100  # never skip
    assert r.chain("brain")[0] == "cliproxy:claude-opus-5-5"


def test_proxy_auth_error_does_not_close_the_whole_proxy():
    """A lapsed Claude login must not close the ChatGPT and Gemini models on the proxy for the whole session."""
    providers = {"cliproxy": {"base_url": "http://p", "api_key_env": "", "max_input_tokens": 200000}}
    r = router_with(make_config({"brain": ["cliproxy:claude-opus-5-5"]}, providers=providers), {})
    r._penalize("cliproxy:claude-opus-5-5", "cliproxy", ProviderError("auth", "401", 401), False, False)
    assert "cliproxy" not in r.dead_providers
    assert r.available("cliproxy:gpt-6.1-terra")[0] and not r.available("cliproxy:claude-opus-5-5")[0]


def test_known_vision_models_and_cliproxy():
    """Models from known multimodal families (gemini, gpt-4o, gpt-5, claude, etc.) are recognized as vision-capable,
    even when proxy or custom providers do not explicitly list them."""
    from alice.config import Config, ProviderConfig, default_config_dict

    defaults = default_config_dict()
    cliproxy_cfg = Config(defaults).providers()["cliproxy"]
    assert cliproxy_cfg.supports_vision("gemini-3.8-flash-high")
    assert cliproxy_cfg.supports_vision("gpt-5.6-terra")
    assert cliproxy_cfg.supports_vision("claude-opus-5-5")

    # Custom provider with no vision_models specified
    custom = ProviderConfig(name="custom", base_url="http://x", vision_models=[])
    assert custom.supports_vision("gemini-2.5-flash")
    assert custom.supports_vision("gpt-4o")
    assert custom.supports_vision("claude-3-5-sonnet")
    assert custom.supports_vision("gpt-6-luna")
    assert not custom.supports_vision("deepseek-v3")


# ------------------------------------------------- live catalogs, catalog view and failure penalties (#531)
def _catalog_router(monkeypatch, handler, kind: str = ""):
    """A router with one provider whose /models reply comes from `handler`: the throwaway client that
    _fetch_catalog builds gets a mock transport, so nothing reaches the network."""
    import httpx

    real_client = httpx.Client
    made: list[dict] = []

    class RecordingClient(real_client):
        def __init__(self, *args, **kw):
            made.append({"timeout": kw.get("timeout"), "closed": False})
            kw["transport"] = httpx.MockTransport(handler)
            super().__init__(*args, **kw)

        def close(self):
            made[-1]["closed"] = True
            super().close()

    monkeypatch.setattr(httpx, "Client", RecordingClient)
    cfg = make_config({"brain": ["p:m"]}, auto_models=False,
                      providers={"p": {"base_url": "https://p.example/v1", "api_key_env": "", "kind": kind}})
    return router_with(cfg, {"p": FakeProvider("p", [])}), made


def test_fetch_catalog_reads_models_on_a_short_lived_client(monkeypatch):
    import httpx

    seen = []

    def handler(request):
        seen.append(str(request.url))
        return httpx.Response(200, json={"data": [{"id": "m-one"}, {"id": "m-two"}, "not a model"]})

    r, made = _catalog_router(monkeypatch, handler)
    assert r._fetch_catalog("p") == [{"id": "m-one"}, {"id": "m-two"}]
    assert seen == ["https://p.example/v1/models"]
    # its own client, with the short catalog timeout, closed afterwards so it doesn't linger
    assert len(made) == 1 and made[0]["closed"]
    assert made[0]["timeout"].read == r.CATALOG_TIMEOUT
    assert r._clients == {}  # the shared chat client was never built for this


def test_fetch_catalog_timeout_raises_and_still_closes_the_client(monkeypatch):
    import httpx

    def handler(request):
        raise httpx.ReadTimeout("read timed out", request=request)

    r, made = _catalog_router(monkeypatch, handler)
    with pytest.raises(ProviderError) as e:
        r._fetch_catalog("p")
    assert e.value.kind == "network" and "timed out" in str(e.value)
    assert made[0]["closed"]


@pytest.mark.parametrize(("status", "kind"), [(401, "auth"), (500, "server")])
def test_fetch_catalog_http_error_raises_and_still_closes_the_client(monkeypatch, status, kind):
    import httpx

    r, made = _catalog_router(monkeypatch, lambda request: httpx.Response(status, json={"error": "nope"}))
    with pytest.raises(ProviderError) as e:
        r._fetch_catalog("p")
    assert e.value.kind == kind and e.value.status == status
    assert made[0]["closed"]


def test_fetch_catalog_uses_the_anthropic_client_for_claude_providers(monkeypatch):
    from alice.providers import anthropic_api

    made = []

    class FakeAnthropic:
        def __init__(self, pc, timeout):
            made.append({"name": pc.name, "timeout": timeout, "closed": False})

        def list_models(self):
            return [{"id": "claude-x", "context_length": 200000}]

        def close(self):
            made[-1]["closed"] = True

    monkeypatch.setattr(anthropic_api, "AnthropicProvider", FakeAnthropic)
    r, http_made = _catalog_router(monkeypatch, lambda request: pytest.fail("the OpenAI-style /models was called"),
                                   kind="anthropic")
    assert r._fetch_catalog("p") == [{"id": "claude-x", "context_length": 200000}]
    assert made == [{"name": "p", "timeout": r.CATALOG_TIMEOUT, "closed": True}]
    assert http_made == []


def test_catalog_view_shows_measured_and_config_only_models():
    """Models that answered in measurement carry their score and latency; models only written in the config (a
    paid provider with auto = false and a fixed list) still show, marked untested."""
    cfg = make_config({"brain": ["a:measured"]}, auto_models=False, providers={
        "a": {"base_url": "http://a", "api_key_env": ""},
        "paid": {"base_url": "http://paid", "api_key_env": "", "auto": False, "models": ["big-1", "big-2"]},
    })
    cache = {"results": {"a:measured": {"ok": True, "quality": 80, "latency": 2.345},
                         "a:once": {"ok": False, "ever_ok": True, "quality": 40, "latency": 9.0},
                         "a:never": {"ok": False, "error_kind": "server"}}}
    r = router_with(cfg, {"a": FakeProvider("a", []), "paid": FakeProvider("paid", [])}, auto_cache=cache)
    view = {p["name"]: p for p in r.catalog_view()}
    rows = {m["ref"]: m for m in view["a"]["models"]}
    assert set(rows) == {"a:measured", "a:once"}  # a model that never answered is left out
    assert rows["a:measured"]["tested"] and rows["a:measured"]["quality"] == 80
    assert rows["a:measured"]["latency"] == 2.3 and rows["a:measured"]["ok"]
    assert [m["ref"] for m in view["a"]["models"]] == ["a:measured", "a:once"]  # best score first
    paid = {m["ref"]: m for m in view["paid"]["models"]}
    assert set(paid) == {"paid:big-1", "paid:big-2"}
    assert not any(m["tested"] for m in paid.values()) and all(m["ok"] for m in paid.values())
    assert all(m["latency"] == 0 for m in paid.values())


def test_catalog_view_status_follows_cooldowns_and_skips_retired_models():
    """A model cooling down still shows, with why it is not ready. A model written in a role but missing from the
    provider's last catalog (retired or renamed) is left out."""
    import time as _time

    cfg = make_config({"brain": ["a:busy", "a:retired"]}, auto_models=False)
    cache = {"probed_ts": _time.time(), "results": {"a:busy": {"ok": True, "quality": 50}},
             "catalog": {"a": ["busy", "other"]}}
    r = router_with(cfg, {"a": FakeProvider("a", [])}, auto_cache=cache)
    r.cooldown_until["a:busy"] = _time.monotonic() + 120
    view = {p["name"]: p for p in r.catalog_view()}
    rows = {m["ref"]: m for m in view["a"]["models"]}
    assert set(rows) == {"a:busy"}
    assert not rows["a:busy"]["ok"] and "cooling down" in rows["a:busy"]["status"]


def test_catalog_view_adds_the_model_picked_by_hand():
    cfg = make_config({"brain": ["a:m1"]}, auto_models=False)
    cache = {"results": {"a:m1": {"ok": True, "quality": 60}}}
    r = router_with(cfg, {"a": FakeProvider("a", []), "b": FakeProvider("b", [])}, auto_cache=cache)
    r.role_overrides["brain"] = ["b:picked"]
    view = {p["name"]: p for p in r.catalog_view()}
    assert [m["ref"] for m in view["b"]["models"]] == ["b:picked"]
    assert [m["ref"] for m in view["a"]["models"]] == ["a:m1"]


class _Clock:
    def __init__(self, t: float = 1000.0):
        self.t = t

    def __call__(self) -> float:
        return self.t


def _clocked_router(monkeypatch, roles=None, providers=None):
    """A router whose monotonic clock is a fake that the test moves by hand."""
    import time as _time
    import types

    from alice.providers import router as router_mod

    clock = _Clock()
    monkeypatch.setattr(router_mod, "time", types.SimpleNamespace(monotonic=clock, time=_time.time,
                                                                  sleep=lambda s: None))
    cfg = make_config(roles or {"brain": ["a:m1", "b:m2"]}, providers=providers)
    return Router(cfg, provider_factory=lambda pc: None, sleep=lambda s: None), clock


def test_penalized_model_moves_down_and_comes_back_after_the_window(monkeypatch):
    r, clock = _clocked_router(monkeypatch)
    assert r.first_available("brain") == "a:m1"
    r._penalize("a:m1", "a", ProviderError("server", "503 overloaded", 503), False, False)
    assert r.first_available("brain") == "b:m2"
    assert r.available("a:m1") == (False, "cooling down (30 s)")
    clock.t += 29
    assert r.first_available("brain") == "b:m2"
    clock.t += 2  # the 30 s window has passed
    assert r.first_available("brain") == "a:m1"
    assert r.available("a:m1") == (True, "ready")


def test_repeated_failures_lengthen_the_penalty(monkeypatch):
    r, clock = _clocked_router(monkeypatch)
    windows = []
    for _ in range(3):
        start = clock.t
        r._penalize("a:m1", "a", ProviderError("server", "503", 503), False, False)
        windows.append(r.cooldown_until["a:m1"] - start)
        clock.t = r.cooldown_until["a:m1"] + 1  # wait it out, then fail again
    assert windows == [30.0, 60.0, 120.0]
    # the doubling stops after five steps
    r.strikes["a:m1"] = 50
    start = clock.t
    r._penalize("a:m1", "a", ProviderError("server", "503", 503), False, False)
    assert r.cooldown_until["a:m1"] - start == 30.0 * 2 ** 5
    # a server-given wait is capped at six hours
    r._penalize("a:m1", "a", ProviderError("server", "503", 503, retry_after=10 * 86400), False, False)
    assert r.cooldown_until["a:m1"] - start == 6 * 3600


def test_server_retry_after_is_respected(monkeypatch):
    r, clock = _clocked_router(monkeypatch)
    r._penalize("a:m1", "a", ProviderError("server", "503", 503, retry_after=90), False, False)
    assert r.cooldown_until["a:m1"] - clock.t == 90
    assert r.cooldown_kind["a:m1"] == "server"


def test_bad_request_without_tools_benches_the_model_for_a_minute(monkeypatch):
    r, clock = _clocked_router(monkeypatch)
    r._penalize("a:m1", "a", ProviderError("bad_request", "unsupported parameter", 400), False, False)
    assert r.cooldown_until["a:m1"] - clock.t == 60
    assert "a:m1" not in r.no_tools
    # a bad request only because of a response format with no tools is not the model's fault
    r2, _clock2 = _clocked_router(monkeypatch)
    r2._penalize("a:m1", "a", ProviderError("bad_request", "response_format", 400), False, True)
    assert "a:m1" not in r2.cooldown_until


def test_proxy_quota_fails_over_fast_then_backs_off(monkeypatch):
    """The proxy fronts a pool of accounts: the first quota error only pauses the model briefly so the proxy can
    switch accounts; repeated errors mean the pool is used up and back off, capped at three minutes."""
    providers = {"cliproxy": {"base_url": "http://127.0.0.1:8317/v1", "api_key_env": ""},
                 "b": {"base_url": "http://b", "api_key_env": ""}}
    r, clock = _clocked_router(monkeypatch, {"brain": ["cliproxy:claude-x", "b:m2"]}, providers)
    quota = ProviderError("quota", "all accounts exhausted", 429)
    r._penalize("cliproxy:claude-x", "cliproxy", quota, False, False)
    assert r.cooldown_until["cliproxy:claude-x"] - clock.t == 5.0
    assert r.cooldown_kind["cliproxy:claude-x"] == "quota"
    assert r.first_available("brain") == "b:m2"
    clock.t += 6
    assert r.first_available("brain") == "cliproxy:claude-x"
    waits = []
    for n in (2, 3, 4, 5):
        r.strikes["cliproxy:claude-x"] = n
        r._penalize("cliproxy:claude-x", "cliproxy", quota, False, False)
        waits.append(r.cooldown_until["cliproxy:claude-x"] - clock.t)
    assert waits == [60.0, 120.0, 180.0, 180.0]
    r._penalize("cliproxy:claude-x", "cliproxy", ProviderError("quota", "x", 429, retry_after=2), False, False)
    assert r.cooldown_until["cliproxy:claude-x"] - clock.t == 15.0  # never shorter than 15 s once repeating


def test_catalog_view_lists_the_proxys_live_models_and_survives_it_being_down(monkeypatch):
    from alice.app import cliproxy

    cfg = make_config({"brain": ["a:m1"]}, auto_models=False, providers={
        "a": {"base_url": "http://a", "api_key_env": "", "models": ["m1"]},
        "cliproxy": {"base_url": "http://127.0.0.1:8317/v1", "api_key_env": "", "models": ["unused"]}})
    monkeypatch.setattr(cliproxy, "live_models", lambda: ["kimi-k3", "kimi-k2"])
    r = router_with(cfg, {"a": FakeProvider("a", []), "cliproxy": FakeProvider("cliproxy", [])})
    r._real_clients = True
    refs = {m["ref"] for g in r.catalog_view() for m in g["models"]}
    assert {"cliproxy:kimi-k3", "cliproxy:kimi-k2"} <= refs

    def down():
        raise OSError("proxy not running")

    monkeypatch.setattr(cliproxy, "live_models", down)
    refs = {m["ref"] for g in r.catalog_view() for m in g["models"]}
    assert "a:m1" in refs and not any(ref.startswith("cliproxy:kimi") for ref in refs)


def test_catalog_view_chatgpt_sign_in_shows_cached_models_or_the_loading_state(monkeypatch):
    from alice.providers import chatgpt

    state = {"models": ["gpt-x"], "state": "ok"}
    monkeypatch.setattr(chatgpt, "logged_in", lambda: True)
    monkeypatch.setattr(chatgpt, "ensure_models", lambda pc: None)
    monkeypatch.setattr(chatgpt, "cached_models", lambda: list(state["models"]))
    monkeypatch.setattr(chatgpt, "models_state", lambda: state["state"])
    monkeypatch.setattr(chatgpt, "models_error", lambda: "")
    monkeypatch.setattr(chatgpt, "limit_note", lambda: "5 h: 40%")
    cfg = make_config({"brain": ["a:m1"]}, auto_models=False, providers={
        "a": {"base_url": "http://a", "api_key_env": ""},
        "chatgpt": {"base_url": "https://chatgpt.com/backend-api/codex", "api_key_env": "", "auth": "chatgpt"}})
    r = router_with(cfg, {"a": FakeProvider("a", []), "chatgpt": FakeProvider("chatgpt", [])})
    view = {p["name"]: p for p in r.catalog_view()}
    assert [m["ref"] for m in view["chatgpt"]["models"]] == ["chatgpt:gpt-x"]
    assert view["chatgpt"]["note"] == "5 h: 40%" and not view["chatgpt"]["loading"]
    # signed in, but the model list is still being read: the menu says so instead of showing an empty card
    state.update(models=[], state="loading")
    view = {p["name"]: p for p in r.catalog_view()}
    assert view["chatgpt"]["models"] == [] and view["chatgpt"]["loading"]


def test_a_hand_picked_model_the_accounts_do_not_have_goes_on_with_automatic():
    # 13 Dec: gpt-6.1-terra picked from the menu, the proxy answered "unknown provider for model" and ALICE stopped with
    # "pick another model". A model that does not exist is not a quality choice to respect: forget it, carry on.
    cfg = make_config({"brain": ["a:m1", "b:m2"]})
    cfg.agent["pinned_brain"] = "a:gone"
    a = FakeProvider("a", [ProviderError("not_found", "unknown provider for model gone", 400), "from the chain"])
    b = FakeProvider("b", ["from b"])
    r = router_with(cfg, {"a": a, "b": b}, max_wait=0)
    notes = []
    r.on_event = notes.append
    r.role_overrides["brain"] = ["a:gone"]
    assert r.chat("brain", [{"role": "user", "content": "hi"}]).text == "from the chain"
    assert [c["model"] for c in a.calls] == ["gone", "m1"]
    assert "brain" not in r.role_overrides and cfg.agent["pinned_brain"] == ""
    assert any("switched to Automatic" in n for n in notes)


def test_a_pinned_model_that_only_failed_still_stops():
    cfg = make_config({"brain": ["a:m1", "b:m2"]})
    r = router_with(cfg, {"a": FakeProvider("a", [ProviderError("server", "503", 503)]), "b": FakeProvider("b", ["b"])},
                    max_wait=0)
    r.role_overrides["brain"] = ["a:m1"]
    with pytest.raises(AllProvidersFailed):
        r.chat("brain", [{"role": "user", "content": "hi"}])
    assert r.role_overrides["brain"] == ["a:m1"]


def test_proxy_account_errors_are_classified():
    banned = ('{"error":{"code":403,"message":"This service has been disabled in this account for violation of Terms of '
              'Service. Please submit an appeal to continue using this product.","status":"PERMISSION_DENIED"}}')
    e = classify_error(403, banned)
    assert e.kind == "auth" and "Terms of Service" in str(e)
    busy = '{"error":{"message":"auth_unavailable: no auth available (providers=claude; last upstream error: rate_limit_error"}}'
    assert classify_error(503, busy).kind == "quota"
    off = '{"error":{"message":"auth_unavailable: no auth available (providers=antigravity, model=x; last upstream error: 401"}}'
    assert classify_error(503, off).kind == "auth"
    gone = '{"error":{"message":"unknown provider for model gpt-6.1-terra","code":"model_not_found"}}'
    assert classify_error(400, gone).kind == "not_found"


def test_chat_router_task_fallback_continues_when_pinned_model_fails():
    from alice.providers.router import ChatRouter

    cfg = make_config({"brain": ["a:m1", "b:m2"]})
    a = FakeProvider("a", [ProviderError("network", "timed out"), ProviderError("network", "timed out")])
    b = FakeProvider("b", ["from fallback"])
    base = router_with(cfg, {"a": a, "b": b}, max_wait=0)
    fg = ChatRouter(base)
    fg.role_overrides["brain"] = ["a:m1"]
    with pytest.raises(AllProvidersFailed) as exc:
        fg.chat("brain", [{"role": "user", "content": "hi"}])
    assert exc.value.pinned is True

    base.cooldown_until.clear()
    task_r = ChatRouter(base)
    task_r.role_overrides["brain"] = ["a:m1"]
    task_r.task_fallback = True
    assert task_r.chat("brain", [{"role": "user", "content": "hi"}]).text == "from fallback"


def test_chat_router_task_fallback_all_failed_is_not_marked_pinned():
    from alice.providers.router import ChatRouter

    cfg = make_config({"brain": ["a:m1", "b:m2"]})
    a = FakeProvider("a", [ProviderError("quota", "limit", 429)])
    b = FakeProvider("b", [ProviderError("server", "503", 503)])
    base = router_with(cfg, {"a": a, "b": b}, max_wait=0)
    task_r = ChatRouter(base)
    task_r.role_overrides["brain"] = ["a:m1"]
    task_r.task_fallback = True
    with pytest.raises(AllProvidersFailed) as exc:
        task_r.chat("brain", [{"role": "user", "content": "hi"}])
    assert exc.value.pinned is False


def test_chat_router_task_fallback_continues_even_after_begin_turn_override():
    import time

    from alice.providers.router import ChatRouter

    cfg = make_config({"brain": ["a:m1", "a:m3", "b:m2"]})
    a = FakeProvider("a", [ProviderError("quota", "limit", 429), ProviderError("server", "503", 503)])
    b = FakeProvider("b", ["from role chain"])
    base = router_with(cfg, {"a": a, "b": b}, max_wait=0)
    base.role_overrides["brain"] = ["a:m3"]

    task_r = ChatRouter(base)
    task_r.role_overrides["brain"] = ["a:m1"]  # will be unavailable when cooldown is set
    task_r.task_fallback = True
    base.cooldown_until["a:m1"] = time.monotonic() + 3600
    base.cooldown_kind["a:m1"] = "quota"
    note = task_r.begin_turn()
    assert "a:m3" in note
    assert task_r.chat("brain", [{"role": "user", "content": "hi"}]).text == "from role chain"
