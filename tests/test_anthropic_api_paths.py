"""The Claude API client's less travelled paths (alice/providers/anthropic_api.py): image and tool result shapes,
thinking blocks that cannot be replayed, message conversion edge cases, cache markers with nothing to mark, the
client itself, every kind of SDK error, cancelled and failing streams, early tool calls, and listing models.
The `anthropic` package is replaced by a small fake, so no request leaves the test."""

from __future__ import annotations

import base64
import sys
import types
from types import SimpleNamespace as NS

import pytest

from alice.config import ProviderConfig
from alice.providers import anthropic_api as aa
from alice.providers.openai_compat import ProviderError, StreamCancelled


class APIStatusError(Exception):
    def __init__(self, msg, response, body=None, status_code=None):
        super().__init__(msg)
        self.response, self.body = response, body
        self.status_code = status_code if status_code is not None else response.status_code


@pytest.fixture
def sdk(monkeypatch):
    """A stand-in for the anthropic package: its client class records how it was built."""
    fake = types.ModuleType("anthropic")
    fake.APITimeoutError = type("APITimeoutError", (Exception,), {})
    fake.APIConnectionError = type("APIConnectionError", (Exception,), {})
    fake.APIStatusError = APIStatusError
    fake.Timeout = lambda total, connect=None, read=None: NS(total=total, connect=connect, read=read)
    fake.built = []

    class Anthropic:
        def __init__(self, **kw):
            fake.built.append(kw)

    fake.Anthropic = Anthropic
    monkeypatch.setitem(sys.modules, "anthropic", fake)
    return fake


def provider(client=None, base_url="https://api.anthropic.com", headers=None):
    pc = ProviderConfig(name="anthropic", base_url=base_url, api_key_env="ANTHROPIC_TEST_KEY", kind="anthropic")
    if headers:
        pc.headers = headers
    return aa.AnthropicProvider(pc, client=client)


def final(content=None, stop="end_turn"):
    return NS(
        content=content if content is not None else [NS(type="text", text="ok")],
        stop_reason=stop,
        stop_details=None,
        model="claude-opus-5-5",
        usage=NS(input_tokens=1, output_tokens=1, cache_read_input_tokens=0, cache_creation_input_tokens=0),
    )


class Stream:
    def __init__(self, events=(), msg=None, error=None):
        self.events, self.msg, self.error = list(events), msg or final(), error

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def __iter__(self):
        if self.error:
            raise self.error
        return iter(self.events)

    def get_final_message(self):
        return self.msg


def streaming(stream):
    return NS(beta=NS(messages=NS(stream=lambda **kw: stream)))


USER = [{"role": "user", "content": "selam"}]


# ------------------------------------------------------------------ message conversion
def test_image_blocks_for_data_urls_web_urls_and_anything_else():
    plain = aa._image_block("data:image/svg+xml,<svg/>")
    assert plain["source"] == {
        "type": "base64",
        "media_type": "image/svg+xml",
        "data": base64.b64encode(b"<svg/>").decode(),
    }
    assert aa._image_block("data:,abc")["source"]["media_type"] == "image/png"
    assert aa._image_block("https://x.test/a.png") == {
        "type": "image",
        "source": {"type": "url", "url": "https://x.test/a.png"},
    }
    assert aa._image_block("file:///etc/passwd") is None


def test_user_content_skips_parts_that_are_not_objects_and_bad_images():
    parts = [
        "junk",
        {"type": "text", "text": "hi"},
        {"type": "image_url", "image_url": "ftp://x"},
        {"type": "image_url", "image_url": {"url": "http://x.test/i.png"}},
    ]
    assert [b["type"] for b in aa._user_content(parts)] == ["text", "image"]


def test_tool_result_lists_skip_junk_and_fall_back_to_text():
    out = aa._tool_result_content(["junk", {"type": "image", "data": "QUJD"}, {"type": "text", "text": "done"}])
    assert out == [
        {"type": "image", "source": {"type": "base64", "data": "QUJD", "media_type": "image/png"}},
        {"type": "text", "text": "done"},
    ]
    assert isinstance(aa._tool_result_content(["junk"]), str)
    assert isinstance(aa._tool_result_content({"k": 1}), str)


def test_text_of_a_list_keeps_only_text_parts():
    assert (
        aa._text([{"type": "text", "text": "a"}, "junk", {"type": "image_url"}, {"type": "text", "text": "b"}]) == "ab"
    )
    assert aa._text(None) == ""


def test_thinking_layout_gives_up_on_unsigned_thinking_and_keeps_redacted_blocks():
    assert aa.thinking_layout([NS(type="thinking", thinking="x", signature="")]) == []
    layout = aa.thinking_layout([NS(type="redacted_thinking", data="enc"), NS(type="text", text="hi")])
    assert layout == [{"type": "redacted_thinking", "data": "enc"}, {"type": "text", "len": 2}]


def test_thinking_is_not_replayed_for_a_call_that_is_no_longer_there():
    layout = [{"type": "thinking", "thinking": "t", "signature": "s"}, {"type": "tool_use", "id": "gone"}]
    assert aa._with_thinking(layout, "", [{"type": "tool_use", "id": "other"}]) is None


def test_to_messages_edge_cases():
    messages = [
        {
            "role": "assistant",
            "content": "",
            "tool_calls": [
                {"id": "a.b:1", "function": {"name": "read", "arguments": "{not json"}},
                {"id": "c", "function": {"name": "list", "arguments": "[1, 2]"}},
            ],
        },
        {"role": "user", "content": ""},
        {"role": "tool", "tool_call_id": "a.b:1", "content": "text"},
    ]
    system, out = aa.to_messages(messages)
    assert system == ""
    assert out[0] == {"role": "user", "content": [{"type": "text", "text": "(devam)"}]}
    calls = out[1]["content"]
    assert calls[0]["id"] == "a_b_1" and calls[0]["input"] == {}
    assert calls[1]["input"] == {"value": [1, 2]}
    assert out[2]["content"] == [{"type": "tool_result", "tool_use_id": "a_b_1", "content": "text"}]


def test_to_tools_skips_entries_without_a_name_and_fills_in_a_schema():
    tools = [
        {"type": "function", "function": {"description": "nameless"}},
        {"type": "function", "function": "x"},
        {"name": "bare"},
    ]
    assert aa.to_tools(tools) == [
        {"name": "bare", "description": "", "input_schema": {"type": "object", "properties": {}}}
    ]


# ------------------------------------------------------------------ cache markers
def test_mark_cache_without_markers_drops_an_empty_system():
    kw = {"system": "  ", "messages": USER}
    aa.mark_cache(kw, mode="none")
    assert "system" not in kw


def test_mark_cache_with_no_messages_marks_only_the_system():
    kw = {"system": "rules", "messages": []}
    aa.mark_cache(kw)
    assert kw["system"][0]["cache_control"] == {"type": "ephemeral"} and kw["messages"] == []


def test_mark_cache_read_only_with_nothing_to_mark_leaves_the_messages_alone():
    msgs = [
        {"role": "user", "content": "  "},
        {"role": "assistant", "content": [{"type": "tool_use"}]},
        {"role": "user", "content": "last"},
    ]
    kw = {"messages": msgs}
    aa.mark_cache(kw, mode="read_only")
    assert msgs[0]["content"] == "  " and "cache_control" not in msgs[1]["content"][-1]
    assert msgs[2]["content"] == "last"


# ------------------------------------------------------------------ the client
def test_the_client_is_built_once_with_retries_off(sdk, monkeypatch):
    monkeypatch.setenv("ANTHROPIC_TEST_KEY", "sk-ant-1")
    p = provider(base_url="https://proxy.test/", headers={"x-team": "a"})
    first = p.client
    assert p.client is first  # built on first use, then reused
    [kw] = sdk.built
    assert kw["api_key"] == "sk-ant-1" and kw["max_retries"] == 0 and kw["base_url"] == "https://proxy.test"
    assert kw["default_headers"] == {"x-team": "a"} and kw["timeout"].read == p.STREAM_READ


def test_the_official_address_is_left_to_the_package(sdk):
    _ = provider().client
    assert sdk.built[0]["base_url"] is None and sdk.built[0]["default_headers"] is None


def test_close_ignores_errors_and_does_nothing_without_a_client():
    provider().close()

    def boom():
        raise OSError("already closed")

    closed: list = []
    provider(NS(close=boom)).close()
    provider(NS(close=lambda: closed.append(1))).close()
    assert closed == [1]


def test_json_object_answers_are_asked_for_in_the_system_prompt():
    sent: dict = {}
    p = provider(NS(beta=NS(messages=NS(create=lambda **kw: sent.update(kw) or final()))))
    p.chat("claude-opus-5-5", USER, response_format={"type": "json_object"})
    assert sent["system"][-1]["text"].endswith("Give the answer only as a valid JSON object.")
    sent.clear()
    p.chat(
        "claude-opus-5-5", [{"role": "system", "content": "Be brief."}, *USER], response_format={"type": "json_object"}
    )
    assert "Be brief.\n\nGive the answer only" in "".join(b["text"] for b in sent["system"])


# ------------------------------------------------------------------ errors
def test_every_kind_of_sdk_error_becomes_a_provider_error(sdk, monkeypatch):
    monkeypatch.setenv("ANTHROPIC_TEST_KEY", "sk-ant-secret")
    p = provider()
    assert p._error(sdk.APITimeoutError("slow")).kind == "network"
    conn = p._error(sdk.APIConnectionError("refused sk-ant-secret"))
    assert conn.kind == "network" and "sk-ant-secret" not in str(conn)

    class Unreadable:
        status_code, headers = 500, {}

        @property
        def text(self):
            raise RuntimeError("body already read")

    err = p._error(APIStatusError("server blew up", Unreadable()))
    assert err.kind == "server" and "server blew up" in str(err)
    other = p._error(ValueError("odd"))
    assert other.kind == "server" and "odd" in str(other)


def test_a_provider_error_from_create_is_not_wrapped_again():
    def create(**kw):
        raise ProviderError("auth", "no key")

    with pytest.raises(ProviderError, match="no key") as e:
        provider(NS(beta=NS(messages=NS(create=create)))).chat("claude-opus-5-5", USER)
    assert e.value.kind == "auth"


# ------------------------------------------------------------------ streaming
def test_a_cancelled_stream_stops_at_the_next_event():
    events = [NS(type="content_block_start", content_block=NS(type="text"))]
    with pytest.raises(StreamCancelled):
        provider(streaming(Stream(events))).chat_stream("claude-opus-5-5", USER, lambda d: None, cancel=lambda: True)


def test_a_provider_error_inside_the_stream_is_raised_as_is():
    stream = Stream(error=ProviderError("rate_limit", "slow down", 429))
    with pytest.raises(ProviderError, match="slow down"):
        provider(streaming(stream)).chat_stream("claude-opus-5-5", USER, lambda d: None)


def test_finished_tool_blocks_are_handed_over_early_and_a_failing_handler_is_ignored():
    tool = NS(type="tool_use", id="t1", name="search", input={"q": "ş"})
    events = [
        NS(type="content_block_stop", content_block=NS(type="text")),
        NS(type="content_block_stop", content_block=tool),
        NS(type="content_block_stop"),
    ]
    seen: list = []
    p = provider(streaming(Stream(events, final([tool], stop="tool_use"))))
    res = p.chat_stream("claude-opus-5-5", USER, lambda d: None, on_call=seen.append)
    assert seen == [{"id": "t1", "type": "function", "function": {"name": "search", "arguments": '{"q": "ş"}'}}]
    assert res.tool_calls[0]["id"] == "t1"

    def boom(call):
        raise RuntimeError("handler broke")

    p = provider(streaming(Stream(events, final([tool], stop="tool_use"))))
    assert p.chat_stream("claude-opus-5-5", USER, lambda d: None, on_call=boom).tool_calls


def test_a_tool_block_with_no_input_is_handed_over_as_an_empty_object():
    tool = NS(type="tool_use", id="t2", name="now", input=None)
    seen: list = []
    p = provider(streaming(Stream([NS(type="content_block_stop", content_block=tool)], final())))
    p.chat_stream("claude-opus-5-5", USER, lambda d: None, on_call=seen.append)
    assert seen[0]["function"]["arguments"] == "{}"


# ------------------------------------------------------------------ list_models
def test_list_models_reads_ids_and_context_lengths():
    models = [NS(id="claude-opus-5-5", max_input_tokens=1_000_000), NS(id="claude-haiku-5-5")]
    rows = provider(NS(models=NS(list=lambda: models))).list_models()
    assert rows == [
        {"id": "claude-opus-5-5", "context_length": 1_000_000},
        {"id": "claude-haiku-5-5", "context_length": None},
    ]


def test_list_models_errors(sdk):
    def auth():
        raise ProviderError("auth", "no key")

    with pytest.raises(ProviderError, match="no key"):
        provider(NS(models=NS(list=auth))).list_models()

    def down():
        raise sdk.APIConnectionError("dns")

    with pytest.raises(ProviderError) as e:
        provider(NS(models=NS(list=down))).list_models()
    assert e.value.kind == "network"


@pytest.mark.parametrize("model", ["claude-opus-4-1-20250805", "claude-opus-4-20250514", "claude-sonnet-4-20250514"])
def test_models_without_adaptive_thinking_are_not_asked_for_it(model):
    kw = provider()._params(model, [{"role": "user", "content": "hi"}], None, None, None, {}, False)
    assert "thinking" not in kw


@pytest.mark.parametrize(("asked", "served", "switched"), [
    ("claude-opus-5-5", "claude-opus-5-5", ""), ("claude-haiku-4-5", "claude-haiku-4-5-20251001", ""),
    ("claude-3-7-sonnet-latest", "claude-3-7-sonnet-20250219", ""),
    ("claude-fable-5-1", "claude-opus-4-8", "claude-opus-4-8")])
def test_another_model_answering_is_reported(asked, served, switched):
    assert aa.switched_model(asked, served) == switched
