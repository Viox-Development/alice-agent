"""A light turn asks a second model beside a slow first one (#1585)."""

from __future__ import annotations

import threading
import time

import pytest

from alice.config import ProviderConfig, default_config_dict
from alice.providers.openai_compat import ChatResult, ProviderError, StreamCancelled, normalize_message
from alice.providers.race import Lane, may_hedge
from alice.providers.router import AllProvidersFailed, Router
from tests.conftest import make_config

FREE = ("groq", "nvidia", "cerebras")


class Model:
    """A streaming provider: silent for `wait` seconds, then `says`; it ends early when it is cancelled. `beside`: its
    silence only starts to count once that other model was asked, however late a busy machine starts its thread (#1668).
    `until`: it stays silent until this is so, where a number of seconds would only be a guess at when it is (#1734)."""

    def __init__(self, name, wait=0.0, says="", error=None, call=None, gap=0.0, beside=None, until=None):
        self.name, self.wait, self.says, self.error, self.call, self.gap = name, wait, says or name, error, call, gap
        self.asked = 0
        self.cancelled = threading.Event()
        self.beside, self.was_asked = beside, threading.Event()
        self.until = until

    def chat_stream(self, model, messages, on_delta, cancel=None, on_call=None, **kw):
        self.asked += 1
        self.was_asked.set()
        if self.beside is not None:
            assert self.beside.was_asked.wait(10), "the other model was never asked"
        end, last = time.monotonic() + self.wait, time.monotonic() + 10
        while time.monotonic() < end or self.until is not None and not self.until():
            assert self.until is None or time.monotonic() < last, "what it waits for never came"
            if cancel():
                self.cancelled.set()
                raise StreamCancelled()
            time.sleep(0.005)
        if self.error:
            raise self.error
        if self.call:
            on_call(self.call)
        else:
            for word in self.says.split(" "):
                on_delta(word)
                time.sleep(self.gap)
        return ChatResult(normalize_message({"content": self.says}), self.name, model,
                          {"prompt_tokens": 7, "completion_tokens": 3})


class Sink:
    def __init__(self):
        self.text, self.calls, self.stop = [], [], False

    def on_delta(self, t):
        self.text.append(t)

    def on_reset(self):
        self.text.clear()

    def on_call(self, call):
        self.calls.append(call)

    def cancelled(self):
        return self.stop


def _router(role, *models, after=0.05, **routing):
    providers = {m.name: {"base_url": f"http://{m.name}", "api_key_env": "", "max_input_tokens": 100000} for m in models}
    cfg = make_config({role: [f"{m.name}:m" for m in models]}, providers)
    cfg.data["routing"].update(hedge_after=after, **routing)
    made = {m.name: m for m in models}
    r = Router(cfg, provider_factory=lambda pc: made[pc.name], sleep=lambda s: None)
    refs = list(cfg.data["roles"][role])  # these and no others: the automatic order adds more models of a known provider
    r.chain = lambda name: list(r.role_overrides.get(name) or refs)
    return r


def _ask(r, role="fast", sink=None):
    sink = sink or Sink()
    return r.chat(role, [{"role": "user", "content": "a question of some length"}], stream=sink), sink


def _once_lost(cancel):
    """Wait until the other model has the turn. Seconds don't tell: a busy machine may start the other one late, and then
    this one is the first to answer and rightly wins (#1734)."""
    end = time.monotonic() + 10
    while not cancel():
        assert time.monotonic() < end, "the other model never answered"
        time.sleep(0.005)


def _settled(*models):
    for m in models:
        assert m.cancelled.wait(3)


def test_the_quicker_of_the_two_answers_and_the_other_is_only_cancelled():
    slow, quick = Model("groq", wait=5), Model("nvidia", says="hello there")
    r = _router("fast", slow, quick)
    began = time.monotonic()
    res, sink = _ask(r)
    assert time.monotonic() - began < 2 and res.text == "hello there" and res.raced == "second"
    assert sink.text == ["hello", "there"]
    _settled(slow)
    today = r.usage.today()
    assert today["groq:m"]["requests"] == 1 and today["groq:m"]["errors"] == 0 and today["groq:m"]["prompt_tokens"] > 0
    assert r.available("groq:m")[0] and "groq:m" not in r.strikes
    assert r.last_ref["fast"] == "nvidia:m"


def test_a_first_model_that_is_quick_enough_is_asked_alone():
    a, b = Model("groq", wait=0.02), Model("nvidia")
    res, sink = _ask(_router("fast", a, b, after=0.5))
    assert res.text == "groq" and res.raced == "" and b.asked == 0


def test_the_first_may_still_win():
    b = Model("nvidia", wait=5)
    a = Model("groq", wait=0.02, says="first", beside=b)
    r = _router("fast", a, b)
    res, sink = _ask(r)
    assert res.text == "first" and res.raced == "first" and sink.text == ["first"]
    _settled(b)
    assert r.usage.today()["nvidia:m"]["requests"] == 1 and r.last_ref["fast"] == "groq:m"


def test_only_one_answer_reaches_the_stream_word_by_word():
    a, b = Model("groq", wait=0.12, says="a a a a a", gap=0.01), Model("nvidia", wait=0.06, says="b b b b b", gap=0.01)
    for _ in range(5):
        res, sink = _ask(_router("fast", a, b))
        assert len(set(sink.text)) == 1 and len(sink.text) == 5 and sink.text[0] == res.text[0]


def test_a_tool_call_of_the_loser_never_runs():
    class Deaf(Model):
        def chat_stream(self, model, messages, on_delta, cancel=None, on_call=None, **kw):
            self.asked += 1
            _once_lost(cancel)  # it doesn't stop for that, and calls its tool afterwards
            on_call({"id": "late"})
            on_delta("late")
            self.cancelled.set()
            return ChatResult(normalize_message({"content": "late"}), self.name, model, {"prompt_tokens": 7})

    slow, quick = Deaf("groq"), Model("nvidia", call={"id": "good"})
    r = _router("fast", slow, quick)
    res, sink = _ask(r)
    _settled(slow)
    time.sleep(0.05)
    assert sink.calls == [{"id": "good"}] and sink.text == [] and r.last_ref["fast"] == "nvidia:m"
    assert r.usage.today()["groq:m"]["requests"] == 1


def test_a_loser_that_fails_later_is_not_blamed():
    class Late(Model):
        def chat_stream(self, *a, cancel=None, **kw):
            _once_lost(cancel)
            self.cancelled.set()
            raise ProviderError("network", "the model hasn't given its first answer for 8 s")

    slow = Late("groq")
    r = _router("fast", slow, Model("nvidia"))
    assert _ask(r)[0].text == "nvidia"
    _settled(slow)
    time.sleep(0.05)
    assert r.available("groq:m")[0] and r.usage.today()["groq:m"]["errors"] == 0


def test_another_provider_and_a_free_one_comes_first():
    slow = Model("groq", wait=5)
    models = [slow, Model("gemini"), Model("nvidia")]
    r = _router("fast", *models)
    r.chain = lambda role: ["groq:m", "groq:other", "gemini:m", "nvidia:m"]
    assert r.second_model("fast", "groq:m", 10, False) == "nvidia:m"
    r.cooldown_until["nvidia:m"] = time.monotonic() + 60
    assert r.second_model("fast", "groq:m", 10, False) == "groq:other"
    r.config.data["routing"]["hedge_paid"] = True
    assert r.second_model("fast", "groq:m", 10, False) == "gemini:m"
    assert r.second_model("fast", "groq:m", 10**7, False) == ""


def test_nobody_to_ask_leaves_the_turn_as_it_was():
    a, paid = Model("groq", wait=0.2), Model("gemini")
    assert _ask(_router("fast", a, paid))[0].text == "groq" and paid.asked == 0


@pytest.mark.parametrize("role,after", [("fast", 0), ("fast", "soon"), ("fast", -1), ("brain", 0.05)])
def test_off_and_heavy_roles_are_as_before(role, after):
    a, b = Model("groq", wait=0.2), Model("nvidia")
    assert _ask(_router(role, a, b, after=after), role)[0].text == "groq" and b.asked == 0


def test_a_model_picked_by_hand_answers_alone_but_a_routed_turn_does_not():
    a, b = Model("groq", wait=0.2), Model("nvidia")
    r = _router("voice", a, b)
    r.role_overrides["voice"] = ["groq:m", "nvidia:m"]
    assert _ask(r, "voice")[0].text == "groq" and b.asked == 0
    r.role_overrides["route-light"] = ["groq:m", "nvidia:m"]
    a.beside, a.wait = b, 5
    assert _ask(r, "route-light")[0].text == "nvidia"


def test_a_call_without_a_stream_is_never_doubled():
    class Plain(Model):
        def chat(self, model, messages, **kw):
            time.sleep(0.15)
            self.asked += 1
            return ChatResult(normalize_message({"content": self.name}), self.name, model, {})

    a, b = Plain("groq"), Plain("nvidia")
    assert _router("fast", a, b).chat("fast", [{"role": "user", "content": "x"}]).text == "groq" and b.asked == 0


def test_the_second_failing_leaves_the_first_to_answer():
    b = Model("nvidia", error=ProviderError("server", "500"))
    a = Model("groq", until=lambda: r.usage.today().get("nvidia:m", {}).get("errors"))  # after the second has failed
    r = _router("fast", a, b)
    assert _ask(r)[0].text == "groq" and b.asked == 1
    assert r.usage.today()["nvidia:m"]["errors"] == 1  # a real failure still counts as one


def test_both_failing_is_a_failed_turn_and_no_model_is_asked_twice(monkeypatch):
    no, refused, trying = ProviderError("server", "500"), threading.Event(), Lane.trying

    def told(lane, ref):
        free = trying(lane, ref)
        if not free:
            refused.set()
        return free

    monkeypatch.setattr(Lane, "trying", told)
    b = Model("nvidia", until=refused.is_set, error=no)  # it still works when the first one's chain comes to it
    a = Model("groq", wait=0.02, error=no, beside=b)
    r = _router("fast", a, b)
    r.max_wait = 0  # no second round
    with pytest.raises(AllProvidersFailed) as e:
        _ask(r)
    assert (a.asked, b.asked) == (1, 1) and "asked beside this one already" in str(e.value)


def test_a_first_model_that_breaks_off_mid_answer_goes_on_down_the_chain():
    class Breaks(Model):
        def chat_stream(self, model, messages, on_delta, **kw):
            on_delta("half")
            raise ProviderError("network", "dropped")

    # It begins long before a second model would be asked, also on a machine that takes its time.
    res, sink = _ask(_router("fast", Breaks("groq"), Model("nvidia", says="whole"), after=5))
    assert res.text == "whole" and sink.text == ["whole"] and res.raced == ""


def test_stop_ends_both_at_once():
    a, b = Model("groq", wait=5), Model("nvidia", wait=5)
    r, sink = _router("fast", a, b), Sink()

    def stop():
        assert b.was_asked.wait(10)
        sink.stop = True

    threading.Thread(target=stop, daemon=True).start()
    began = time.monotonic()
    with pytest.raises(StreamCancelled):
        _ask(r, sink=sink)
    assert time.monotonic() - began < 2 and b.asked == 1
    _settled(a, b)


@pytest.mark.parametrize("ref,yes", [
    ("groq:x", True), ("cliproxy:claude-haiku-5-5", True), ("cliproxy-claude:x", True), ("openrouter:a/b:free", True),
    ("openrouter:a/b", False), ("gemini:gemini-3.8-flash", False), ("anthropic:claude-haiku-5-5", False),
    ("vercel:x", False), ("cohere:x", False), ("ollama:x", False), ("myserver:x", False)])
def test_which_models_cost_nothing_extra(ref, yes):
    assert may_hedge(ref, ProviderConfig(ref.partition(":")[0], "http://x")) is yes


def test_a_sign_in_is_a_subscription_and_a_server_of_the_users_own_is_not_known():
    assert may_hedge("chatgpt:gpt", ProviderConfig("chatgpt", "http://x", auth="chatgpt"))
    assert not may_hedge("groq:x", ProviderConfig("groq", "http://x", custom=True))


def test_the_defaults():
    r = default_config_dict()["routing"]
    assert r["hedge_after"] == 2.0 and r["hedge_paid"] is False
