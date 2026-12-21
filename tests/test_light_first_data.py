"""Light turns move on from a model that is slow to give its first answer (#1551).

A one-word Live question waited 41 s on one slow free model before the router tried the next one: the usual
first-data limit (30 s, longer for long prompts) suits a brain turn, not a light one."""

from __future__ import annotations

import time

import httpx
import pytest

from alice.config import ProviderConfig, default_config_dict
from alice.providers import chatgpt
from alice.providers.openai_compat import ChatResult, OpenAICompatProvider, ProviderError, normalize_message
from alice.providers.router import LIGHT_ROLES, Router
from tests.conftest import make_config


class Slow(httpx.SyncByteStream):
    """A model that starts answering only after `delay` seconds."""

    def __init__(self, delay: float):
        self.delay = delay

    def __iter__(self):
        time.sleep(self.delay)
        yield b'data: {"choices": [{"delta": {"content": "ok"}}]}\n\ndata: [DONE]\n\n'


def _compat(delay: float, first_data_timeout: float = 0.0) -> OpenAICompatProvider:
    cfg = ProviderConfig("x", "http://x", first_data_timeout=first_data_timeout)
    return OpenAICompatProvider(cfg, client=httpx.Client(transport=httpx.MockTransport(
        lambda r: httpx.Response(200, stream=Slow(delay)))))


class Trickle(httpx.SyncByteStream):
    """A model that keeps the connection busy with keep-alive lines and never answers."""

    def __iter__(self):
        for _ in range(300):
            time.sleep(0.01)
            yield b": PROCESSING\n\n"


# ------------------------------------------------------------------ providers
def test_compat_gives_up_at_the_shorter_limit():
    p = OpenAICompatProvider(ProviderConfig("x", "http://x"), client=httpx.Client(transport=httpx.MockTransport(
        lambda r: httpx.Response(200, stream=Trickle()))))
    t0 = time.monotonic()
    with pytest.raises(ProviderError, match="first answer") as ei:
        p.chat_stream("m", [], lambda t: None, first_data=0.1)
    assert ei.value.kind == "network" and time.monotonic() - t0 < 1.5  # the usual limit would be 30 s


def test_compat_shorter_limit_never_lengthens_the_usual_one():
    p = _compat(0.6)
    p.FIRST_DATA = 0.1
    with pytest.raises(ProviderError, match="first answer"):
        p.chat_stream("m", [], lambda t: None, first_data=30.0)


def test_compat_provider_setting_wins_over_the_light_limit():
    """A local server sets first_data_timeout because it reads prompts slowly: a light turn must not cut it."""
    assert _compat(0.3, first_data_timeout=5.0).chat_stream("m", [], lambda t: None, first_data=0.05).text == "ok"


def test_compat_without_the_limit_waits_as_before():
    assert _compat(0.2).chat_stream("m", [], lambda t: None).text == "ok"


def test_chatgpt_gives_up_at_the_shorter_limit():
    from tests.test_chatgpt import tokens
    from tests.test_chatgpt_paths import _provider

    chatgpt.save_auth(tokens())
    p = _provider(lambda r: httpx.Response(200, stream=Slow(2.0)))
    p.WATCH_TICK = 0.01
    t0 = time.monotonic()
    with pytest.raises(ProviderError, match="first answer for 0 s") as ei:
        p.chat_stream("gpt-5.5", [{"role": "user", "content": "x"}], lambda t: None, first_data=0.1)
    assert ei.value.kind == "network" and time.monotonic() - t0 < 1.5


def test_claude_api_client_takes_the_keyword():
    """A key pool passes the router's keywords on unchanged, so every streaming client must accept it."""
    import inspect

    from alice.providers.anthropic_api import AnthropicProvider

    assert "first_data" in inspect.signature(AnthropicProvider.chat_stream).parameters


# ------------------------------------------------------------------ router
class StreamFake:
    """A streaming provider that records the first-data limit it was given."""

    def __init__(self, name: str, fail: bool = False):
        self.name = name
        self.fail = fail
        self.limits: list[float | None] = []

    def chat_stream(self, model, messages, on_delta, first_data=None, **kw):
        self.limits.append(first_data)
        if self.fail:
            raise ProviderError("network", "timed out: the model hasn't given its first answer for 8 s")
        on_delta("ok")
        return ChatResult(normalize_message({"content": "ok"}), self.name, model,
                          {"prompt_tokens": 10, "completion_tokens": 5})


class Sink:
    def __init__(self):
        self.text: list[str] = []

    def on_delta(self, t):
        self.text.append(t)

    def on_reset(self):
        self.text.clear()

    def cancelled(self):
        return False


def _router(role: str, fakes: dict[str, StreamFake], providers: dict | None = None, light: float | None = None):
    cfg = make_config({role: [f"{n}:m" for n in fakes]}, providers)
    if light is not None:
        cfg.data["routing"]["light_first_data"] = light
    return Router(cfg, provider_factory=lambda pc: fakes[pc.name], sleep=lambda s: None)


def test_default_is_short():
    assert default_config_dict()["routing"]["light_first_data"] == 8


@pytest.mark.parametrize("role", LIGHT_ROLES)
def test_light_role_models_get_the_short_limit_but_the_last_keeps_the_usual(role):
    a, b = StreamFake("a", fail=True), StreamFake("b")
    r = _router(role, {"a": a, "b": b})
    assert r.chat(role, [{"role": "user", "content": "naber"}], stream=Sink()).text == "ok"
    assert a.limits == [8.0]  # moved on after 8 s instead of 30-41 s
    assert b.limits == [None]  # nothing after it: the usual limit, so a slow chain still answers


def test_brain_turns_keep_the_usual_limit():
    a, b = StreamFake("a"), StreamFake("b")
    _router("brain", {"a": a, "b": b}).chat("brain", [{"role": "user", "content": "x"}], stream=Sink())
    assert a.limits == [None]


def test_setting_zero_turns_it_off():
    a, b = StreamFake("a"), StreamFake("b")
    _router("route-light", {"a": a, "b": b}, light=0).chat("route-light", [{"role": "user", "content": "x"}],
                                                          stream=Sink())
    assert a.limits == [None]


def test_bad_setting_turns_it_off():
    a, b = StreamFake("a"), StreamFake("b")
    r = _router("fast", {"a": a, "b": b}, light="soon")  # type: ignore[arg-type]
    r.chat("fast", [{"role": "user", "content": "x"}], stream=Sink())
    assert a.limits == [None]


def test_a_model_followed_only_by_resting_models_keeps_the_usual_limit():
    a, b = StreamFake("a"), StreamFake("b")
    r = _router("route-light", {"a": a, "b": b})
    r.cooldown_until["b:m"] = time.monotonic() + 600
    r.cooldown_kind["b:m"] = "network"
    r.chat("route-light", [{"role": "user", "content": "x"}], stream=Sink())
    assert a.limits == [None]


def test_provider_with_its_own_limit_is_left_alone():
    providers = {
        "a": {"base_url": "http://a", "api_key_env": "", "max_input_tokens": 100000, "first_data_timeout": 600},
        "b": {"base_url": "http://b", "api_key_env": "", "max_input_tokens": 100000},
    }
    a, b = StreamFake("a"), StreamFake("b")
    _router("fast", {"a": a, "b": b}, providers).chat("fast", [{"role": "user", "content": "x"}], stream=Sink())
    assert a.limits == [None]


def test_clients_without_the_keyword_are_not_sent_it():
    class Old:
        name = "a"

        def chat_stream(self, model, messages, on_delta, tools=None, temperature=None, max_tokens=None,
                        response_format=None, extra=None, cancel=None, on_reasoning=None, on_tool=None):
            on_delta("ok")
            return ChatResult(normalize_message({"content": "ok"}), "a", model, {"prompt_tokens": 1})

    cfg = make_config({"fast": ["a:m", "b:m"]})
    old, b = Old(), StreamFake("b")
    r = Router(cfg, provider_factory=lambda pc: {"a": old, "b": b}[pc.name], sleep=lambda s: None)
    assert r.chat("fast", [{"role": "user", "content": "x"}], stream=Sink()).text == "ok"
