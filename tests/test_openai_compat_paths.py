"""Edge paths of the OpenAI-compatible client (alice/providers/openai_compat.py): error classification corners,
request bodies, stream callbacks, tool-call merging and message clean-up. No network: httpx.MockTransport."""

from __future__ import annotations

import json
from datetime import datetime, timezone

import httpx
import pytest

from alice.config import ProviderConfig
from alice.providers import openai_compat as oc
from alice.providers.openai_compat import ChatResult, OpenAICompatProvider, ProviderError


def sse(*chunks) -> bytes:
    return ("".join(f"data: {json.dumps(c)}\n\n" for c in chunks) + "data: [DONE]\n\n").encode()


def provider(handler, base_url="http://x") -> OpenAICompatProvider:
    return OpenAICompatProvider(
        ProviderConfig("x", base_url), client=httpx.Client(transport=httpx.MockTransport(handler))
    )


def stream_of(*chunks):
    return provider(lambda req: httpx.Response(200, content=sse(*chunks)))


# ------------------------------------------------------------------ helpers
def test_redact_and_binary_scrub():
    assert oc.redact("") == ""
    big = "QUJD" * 200
    out = json.loads(oc.redact_binary({"parts": ["ok", big, {"img": "data:image/png;base64,AAAA"}]}))
    assert out == {"parts": ["ok", "[binary data skipped]", {"img": "[binary data skipped]"}]}
    assert oc.redact_binary(None) == ""


def test_text_of_a_list_message():
    r = ChatResult({"content": [{"type": "text", "text": "a"}, "junk", {"type": "image"}, {"text": "b"}]}, "p", "m")
    assert r.text == "ab"


def test_retry_after_date_without_a_zone_is_utc():
    now = datetime(2026, 10, 21, 7, 27, 50, tzinfo=timezone.utc)
    assert oc.parse_retry_after("Wed, 21 Oct 2026 07:28:00 -0000", now=now) == 10.0


@pytest.mark.parametrize(
    "status,body,kind",
    [
        (403, "Your quota is exhausted", "quota"),
        (404, "no such route", "not_found"),
        (410, "gone", "not_found"),
        (429, "Request too large for gpt-x on tokens per minute", "too_large"),
        (413, "payload", "too_large"),
        (400, "Your credit balance is too low", "quota"),
        (302, "moved", "bad_request"),
    ],
)
def test_classify_corners(status, body, kind):
    assert oc.classify_error(status, body).kind == kind


def test_inline_error_that_is_not_json():
    e = oc._inline_error({"code": "429", "detail": object()})
    assert e.kind == "rate_limit" and e.status == 429


def test_other_transport_errors_are_network():
    e = oc._transport_error(httpx.ReadError("reset by peer"))
    assert e.kind == "network" and "ReadError: reset by peer" in str(e)


def test_first_data_limit_keeps_the_base_on_odd_messages(monkeypatch):
    from alice.providers import router

    def boom(*a, **k):
        raise TypeError("odd shape")

    monkeypatch.setattr(router, "estimate_tokens", boom)
    assert oc.first_data_limit(30.0, [{"content": object()}]) == 30.0


def test_close_ignores_errors():
    class Client:
        def close(self):
            raise RuntimeError("already closed")

    OpenAICompatProvider(ProviderConfig("x", "http://x"), client=Client()).close()


# ------------------------------------------------------------------ chat
def test_tools_and_openrouter_usage_go_into_the_body():
    seen = {}

    def handler(req):
        seen["body"] = json.loads(req.content)
        return httpx.Response(200, json={"choices": [{"message": {"content": "ok"}}]})

    tools = [{"type": "function", "function": {"name": "f", "parameters": {}}}]
    provider(handler, "https://openrouter.ai/api/v1").chat("m", [{"role": "user", "content": "hi"}], tools=tools)
    assert seen["body"]["tools"] == tools and seen["body"]["tool_choice"] == "auto"
    assert seen["body"]["usage"] == {"include": True}


def test_empty_answer_cut_by_max_tokens_is_too_large():
    p = provider(
        lambda req: httpx.Response(200, json={"choices": [{"message": {"content": ""}, "finish_reason": "length"}]})
    )
    with pytest.raises(ProviderError) as e:
        p.chat("m", [])
    assert e.value.kind == "too_large"


def test_malformed_tool_calls_in_an_answer_do_not_crash():
    msg = {
        "content": "",
        "tool_calls": [
            None,
            "x",
            {"id": "c1", "function": "not an object"},
            {"id": "c2", "function": {"name": "f", "arguments": {"a": 1}}},
        ],
    }
    p = provider(lambda req: httpx.Response(200, json={"choices": [{"message": msg}]}))
    r = p.chat("m", [])
    assert [c["id"] for c in r.tool_calls] == ["c1", "c2"]
    assert r.tool_calls[0]["function"] == {"name": "", "arguments": "{}"}
    assert json.loads(r.tool_calls[1]["function"]["arguments"]) == {"a": 1}


def test_tool_calls_that_are_not_a_list_are_dropped():
    out = oc.normalize_message({"content": "hi", "tool_calls": {"id": "c1"}})
    assert out == {"role": "assistant", "content": "hi"}


# ------------------------------------------------------------------ stream
def test_the_line_stays_open_between_the_calls_of_a_job():
    p = OpenAICompatProvider(ProviderConfig("x", "http://x"))
    try:
        assert p._client._transport._pool._keepalive_expiry == p.IDLE_LINE == 120.0
    finally:
        p._client.close()


def test_stream_asks_openrouter_for_usage():
    seen = {}

    def handler(req):
        seen["body"] = json.loads(req.content)
        return httpx.Response(200, content=sse({"choices": [{"delta": {"content": "ok"}}]}))

    provider(handler, "https://openrouter.ai/api/v1").chat_stream("m", [], on_delta=lambda s: None)
    assert seen["body"]["usage"] == {"include": True}


def test_stream_callbacks_first_token_and_thinking():
    p = stream_of(
        {"choices": [{"delta": {"reasoning_content": "plan "}}]},
        {"choices": [{"delta": {"reasoning": "more"}}]},
        {"choices": [{"delta": {"content": "<think>hidden</think>Merhaba"}}]},
    )
    firsts, thoughts, text = [], [], []
    r = p.chat_stream("m", [], on_delta=text.append, on_reasoning=thoughts.append, on_first=lambda: firsts.append(1))
    assert firsts == [1] and thoughts == ["plan ", "more", "hidden"]
    assert r.text == "Merhaba" and text == ["Merhaba"]
    assert r.reasoned  # the router learns from this that the model thinks (#1227)
    plain = stream_of({"choices": [{"delta": {"content": "hi"}}]}).chat_stream("m", [], on_delta=lambda s: None)
    assert not plain.reasoned


def test_stream_announces_finished_calls_and_survives_a_bad_handler():
    p = stream_of(
        {"choices": [{"delta": {"tool_calls": [{"index": 0, "function": {"name": "noid", "arguments": "{}"}}]}}]},
        {
            "choices": [
                {"delta": {"tool_calls": [{"index": 1, "id": "b", "function": {"name": "bad", "arguments": "{"}}]}}
            ]
        },
        {
            "choices": [
                {
                    "delta": {
                        "tool_calls": [{"index": 2, "id": "c", "function": {"name": "good", "arguments": {"x": 1}}}]
                    }
                }
            ]
        },
        {
            "choices": [
                {"delta": {"tool_calls": [{"index": 3, "id": "d", "function": {"name": "last", "arguments": "{}"}}]}}
            ]
        },
    )
    seen = []

    def on_call(call):
        seen.append(call["id"])
        raise RuntimeError("handler broke")

    r = p.chat_stream("m", [], on_delta=lambda s: None, on_call=on_call)
    assert seen == ["c"]  # no id, broken JSON and the still-open last call are not announced
    assert [c["function"]["name"] for c in r.tool_calls] == ["noid", "bad", "good", "last"]
    assert json.loads(r.tool_calls[2]["function"]["arguments"]) == {"x": 1}


def test_empty_stream_cut_by_max_tokens_is_too_large():
    p = stream_of({"choices": [{"delta": {}, "finish_reason": "length"}]})
    with pytest.raises(ProviderError) as e:
        p.chat_stream("m", [], on_delta=lambda s: None)
    assert e.value.kind == "too_large"


@pytest.mark.parametrize("end, finish", [(b"", "cut"), (b"data: [DONE]\n\n", ""),
                                         (b'data: {"choices": [{"delta": {}, "finish_reason": "stop"}]}\n\n', "stop")])
def test_a_stream_that_just_ends_is_told_from_a_whole_one(end, finish):
    body = b'data: {"choices": [{"delta": {"content": "click 412,63"}}]}\n\n' + end
    res = provider(lambda req: httpx.Response(200, content=body)).chat_stream("m", [], on_delta=lambda s: None)
    assert res.text == "click 412,63" and res.finish == finish


def test_the_retry_without_stream_options_keeps_the_first_data_limit():
    limits = []

    def handler(req):
        limits.append(req.extensions["timeout"]["read"])
        if b"stream_options" in req.content:
            return httpx.Response(400, text="unknown field stream_options")
        return httpx.Response(200, content=sse({"choices": [{"delta": {"content": "ok"}}]}))

    p = provider(handler)
    assert p.chat_stream("m", [{"role": "user", "content": "hi"}], on_delta=lambda s: None, first_data=7).text == "ok"
    assert limits == [7, 7]
