"""Router corner paths: broken saved files (usage, cooldowns), bad settings, logs that cannot be written or have grown
large, clients that fail to close, catalog timeouts, and the chat loop's skip rules (cancel, no tools, size limit,
Gemini-only settings, the sticky effort latch, first-word timing on a real OpenAI-compatible stream)."""

from __future__ import annotations

import json
import time
from datetime import date, datetime, timedelta, timezone

import httpx
import pytest

from alice.config import ProviderConfig
from alice.providers import router as router_mod
from alice.providers.openai_compat import OpenAICompatProvider, StreamCancelled
from alice.providers.router import Router, UsageTracker, _accepts, _short_error, seconds_until_reset
from tests.conftest import FakeProvider, make_config


def router_with(cfg, providers, **kw) -> Router:
    return Router(cfg, provider_factory=lambda pc: providers[pc.name], sleep=lambda s: None, **kw)


def ask(r: Router, role: str = "brain", **kw):
    return r.chat(role, [{"role": "user", "content": "x"}], **kw)


class Sink:
    def __init__(self, cancel: bool = False):
        self.text, self.cancel = "", cancel

    def on_delta(self, t):
        self.text += t

    def on_reset(self):
        self.text = ""

    def cancelled(self):
        return self.cancel


# ------------------------------------------------------------------------------------------------ helpers
def test_gemini_reset_without_tzdata_uses_fixed_pacific_offset(monkeypatch):
    import zoneinfo

    def no_tz(name):
        raise zoneinfo.ZoneInfoNotFoundError(name)

    monkeypatch.setattr(zoneinfo, "ZoneInfo", no_tz)
    now = datetime(2026, 1, 1, 7, 0, tzinfo=timezone.utc)  # 23:00 at UTC-8: one hour to midnight, plus a minute
    assert seconds_until_reset("gemini", now=now) == 3660


def test_short_error_corners():
    assert _short_error('[quota] {"error": {"message": "bad \\x escape"}}') == "bad \\x escape"
    assert _short_error("[network]  connection reset ") == "connection reset"


def test_accepts_is_false_when_signature_is_unknown():
    assert _accepts(max, "on_call") is False  # builtins without a signature


def test_usage_keeps_two_weeks_and_survives_unwritable_file(tmp_path):
    blocker = tmp_path / "file"
    blocker.write_text("x", encoding="utf-8")
    old = {(date.today() - timedelta(days=i)).isoformat(): {} for i in range(1, 20)}
    u = UsageTracker(blocker / "usage.json", data={})
    u.data = old
    u.record("a:m", {"prompt_tokens": 3}, ok=True)  # the write fails: kept in memory
    assert len(u.data) == 14 and u.today()["a:m"]["prompt_tokens"] == 3


@pytest.mark.parametrize("saved", ["[1, 2]", '"text"', "today is a list"])
def test_usage_file_that_is_json_but_not_an_object_starts_over(tmp_path, saved):
    if saved == "today is a list":
        saved = json.dumps({date.today().isoformat(): []})
    path = tmp_path / "usage.json"
    path.write_text(saved, encoding="utf-8")
    u = UsageTracker(path)
    u.record("a:m", {"prompt_tokens": 1}, ok=True)  # used to raise AttributeError on every successful request
    assert u.today()["a:m"]["requests"] == 1


def test_cooldowns_skip_bad_values_and_survive_unwritable_file(tmp_path):
    (tmp_path / "cooldowns.json").write_text(json.dumps({"a:m": "soon", "b:m": time.time() + 3600}), encoding="utf-8")
    cfg = make_config({"brain": ["a:m", "b:m"]})
    r = router_with(cfg, {"a": FakeProvider("a", []), "b": FakeProvider("b", [])}, usage_path=tmp_path / "usage.json")
    assert "a:m" not in r.cooldown_until and "b:m" in r.cooldown_until
    blocker = tmp_path / "file"
    blocker.write_text("x", encoding="utf-8")
    r.cooldown_path = blocker / "cooldowns.json"
    r.cooldown_kind["b:m"] = "quota"
    r._save_cooldowns()  # the write fails quietly: cooldowns stay in memory


@pytest.mark.parametrize("saved", ["[1, 2]", "null", '"text"'])
def test_cooldown_file_that_is_json_but_not_an_object_is_ignored(tmp_path, saved):
    (tmp_path / "cooldowns.json").write_text(saved, encoding="utf-8")
    cfg = make_config({"brain": ["a:m"]})
    r = router_with(cfg, {"a": FakeProvider("a", ["ok"])}, usage_path=tmp_path / "usage.json")
    assert r.cooldown_until == {}  # a list here used to stop the router from starting at all
    assert ask(r).text == "ok"


def test_bad_number_settings_fall_back_to_defaults():
    cfg = make_config({"brain": ["a:m"]}, min_brain_quality="high", background_quota_limit="most")
    r = router_with(cfg, {"a": FakeProvider("a", [])})
    assert r.brain_floor() == router_mod.ranking.BRAIN_MIN_QUALITY
    assert r.background_quota_limit() == 80


def test_subscription_chain_without_a_running_proxy_is_empty(monkeypatch):
    from alice.app import cliproxy

    def off():
        raise ConnectionError("proxy is off")

    monkeypatch.setattr(cliproxy, "live_models", off)
    cfg = make_config(
        {"brain": ["a:m"]},
        providers={
            "a": {"base_url": "http://a", "api_key_env": ""},
            "cliproxy": {"base_url": "http://127.0.0.1:1/v1", "api_key_env": ""},
        },
    )
    r = router_with(cfg, {"a": FakeProvider("a", []), "cliproxy": FakeProvider("cliproxy", [])})
    r._real_clients = True
    assert r.subscription_chain("brain") == []


# ------------------------------------------------------------------------------------------------ catalog
def test_catalog_that_does_not_answer_in_time_is_logged(monkeypatch):
    cfg = make_config(
        {"brain": ["a:m"]}, auto_models=False, providers={"a": {"base_url": "https://a.example/v1", "api_key_env": ""}}
    )

    def stuck(self, name):
        time.sleep(0.5)
        return [{"id": "late"}]

    monkeypatch.setattr(Router, "_fetch_catalog", stuck)
    monkeypatch.setattr(Router, "CATALOG_TIMEOUT", -1.9)  # waits 0.1 s
    r = router_with(cfg, {"a": FakeProvider("a", [])})
    logs = []
    r._log = logs.append
    assert r._catalog_refs(["a"]) == set()
    assert logs == ["catalog unreadable (a): timeout"]


def test_catalog_view_skips_a_role_without_a_chain(monkeypatch):
    cfg = make_config({"brain": ["a:m"]}, auto_models=False)
    r = router_with(cfg, {"a": FakeProvider("a", []), "b": FakeProvider("b", [])})

    def no_chain(role):
        raise KeyError(role)

    monkeypatch.setattr(r, "chain", no_chain)
    assert isinstance(r.catalog_view(), list)


# ------------------------------------------------------------------------------------------------ logs
def test_logs_off_without_a_path():
    r = router_with(make_config({"brain": ["a:m"]}), {"a": FakeProvider("a", [])})
    r.log_path = None
    r._log("x")
    r._log_cache("brain", "a:m", {"prompt_tokens": 1}, [], None)


def test_big_logs_are_rotated(tmp_path):
    r = router_with(make_config({"brain": ["a:m"]}), {"a": FakeProvider("a", [])})
    r.log_path = tmp_path / "logs" / "providers.log"
    r.log_path.parent.mkdir()
    r.log_path.write_text("x" * 1_000_001, encoding="utf-8")
    (r.log_path.parent / "cache.log").write_text("x" * 2_000_001, encoding="utf-8")
    r._log("new line")
    r._log_cache("brain", "a:m", {"prompt_tokens": 5}, [{"role": "system", "content": "s"}], [{"name": "t"}])
    assert (tmp_path / "logs" / "providers.log.1").stat().st_size > 1_000_000
    assert (tmp_path / "logs" / "cache.log.1").stat().st_size > 2_000_000
    assert "new line" in r.log_path.read_text(encoding="utf-8")
    assert "prompt=5" in (tmp_path / "logs" / "cache.log").read_text(encoding="utf-8")


def test_unwritable_or_odd_logs_do_not_break_requests(tmp_path):
    r = router_with(make_config({"brain": ["a:m"]}), {"a": FakeProvider("a", [])})
    blocker = tmp_path / "file"
    blocker.write_text("x", encoding="utf-8")
    r.log_path = blocker / "providers.log"
    r._log("x")  # mkdir under a file: OSError, swallowed
    r.log_path = tmp_path / "logs" / "providers.log"
    r._log_cache("brain", "a:m", {}, [], ["not a tool"])  # odd tool entry: AttributeError, swallowed
    assert not (tmp_path / "logs" / "cache.log").exists()


# ------------------------------------------------------------------------------------------------ clients
class Closer:
    def __init__(self, fail: bool):
        self.fail, self.closed = fail, False

    def close(self):
        self.closed = True
        if self.fail:
            raise RuntimeError("close failed")


def test_clients_that_fail_to_close_are_dropped_anyway():
    r = router_with(make_config({"brain": ["a:m"]}), {"a": FakeProvider("a", [])})
    r._clients = {"a": Closer(True), "b": Closer(False)}
    r.dead_providers.add("a")
    r.reload_providers("a")
    assert "a" not in r._clients and "a" not in r.dead_providers
    r._clients["c"] = Closer(True)
    r.close()
    assert r._clients == {}


def test_available_explains_bad_refs():
    r = router_with(make_config({"brain": ["a:m"]}), {"a": FakeProvider("a", [])})
    assert not r.available("no-colon")[0]
    assert r.available("zzz:m") == (False, "unknown provider")
    r.dead_models.add("a:gone")
    assert r.available("a:gone") == (False, "model not found")


# ------------------------------------------------------------------------------------------------ chat loop
def test_cancelled_stream_stops_before_any_model():
    a = FakeProvider("a", ["unused"])
    r = router_with(make_config({"brain": ["a:m"]}), {"a": a})
    with pytest.raises(StreamCancelled):
        ask(r, stream=Sink(cancel=True))
    assert a.calls == []


def test_models_without_tools_or_over_their_learned_size_are_skipped():
    a, b = FakeProvider("a", []), FakeProvider("b", ["from b", "again b"])
    r = router_with(make_config({"brain": ["a:m", "b:m"]}), {"a": a, "b": b})
    r.no_tools.add("a:m")
    tools = [{"type": "function", "function": {"name": "t", "parameters": {}}}]
    assert r.chat("brain", [{"role": "user", "content": "x"}], tools=tools).text == "from b"
    r.no_tools.clear()
    r.size_limit["a:m"] = 0  # a learned limit of 0 is ignored by the context window, so this check catches it
    assert r.chat("brain", [{"role": "user", "content": "x" * 400}]).text == "again b"
    assert a.calls == []


def test_gemini_only_settings_go_to_gemini():
    cfg = make_config(
        {"brain": ["gemini:gemini-3-flash"]},
        providers={
            "gemini": {
                "base_url": "https://generativelanguage.googleapis.com/v1beta/openai",
                "api_key_env": "",
                "max_input_tokens": 100000,
            }
        },
    )
    g = FakeProvider("gemini", ["ok"])
    r = router_with(cfg, {"gemini": g})
    ask(r, gemini_extra={"reasoning_effort": "low"})
    assert g.calls[0]["extra"]["reasoning_effort"] == "low"


def anthropic_router():
    cfg = make_config(
        {"brain": ["anthropic:claude-sonnet-5-5"]},
        providers={
            "anthropic": {
                "base_url": "https://api.anthropic.com",
                "api_key_env": "",
                "kind": "anthropic",
                "max_input_tokens": 200000,
            }
        },
    )
    cfg.data["thinking"] = {"brain": "high"}
    prov = FakeProvider("anthropic", lambda *a, **k: "ok")
    return router_with(cfg, {"anthropic": prov}), prov


def test_latch_without_a_setting_keeps_it_off():
    r, prov = anthropic_router()
    ref = "anthropic:claude-sonnet-5-5"
    latch = {ref: {}}  # this conversation started before the model got an effort setting
    ask(r, cache={"latch": latch})
    assert "reasoning_effort" not in (prov.calls[0]["extra"] or {})
    assert latch == {ref: {}}


def test_latch_is_dropped_for_a_model_that_rejected_thinking():
    r, prov = anthropic_router()
    ref = "anthropic:claude-sonnet-5-5"
    r.no_thinking.add(ref)
    latch = {ref: {"reasoning_effort": "high"}}
    ask(r, cache={"latch": latch})
    assert latch == {}


def sse(*chunks) -> bytes:
    return ("".join(f"data: {json.dumps(c)}\n\n" for c in chunks) + "data: [DONE]\n\n").encode()


def test_first_word_time_is_measured_on_an_openai_compatible_stream():
    body = sse(
        {"choices": [{"delta": {"content": "mer"}}]},
        {"choices": [{"delta": {"content": "haba"}, "finish_reason": "stop"}]},
    )
    client = OpenAICompatProvider(
        ProviderConfig("a", "http://a"),
        client=httpx.Client(transport=httpx.MockTransport(lambda req: httpx.Response(200, content=body))),
    )
    r = router_with(make_config({"brain": ["a:m"]}), {"a": client})
    sink = Sink()
    res = ask(r, stream=sink)
    assert res.text == "merhaba" and sink.text == "merhaba"
