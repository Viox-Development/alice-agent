"""Edge paths in alice/providers/chatgpt.py: the account file, limit windows, the usage endpoint, refresh and sign-in
errors, request conversion and odd stream events. Every request goes to an httpx.MockTransport; no real sign-in."""
from __future__ import annotations

import json
import os
import socket
import threading
import time
from urllib.parse import parse_qs, urlparse

import httpx
import pytest

from alice.providers import chatgpt
from alice.providers.chatgpt import ChatGPTProvider
from alice.providers.openai_compat import ProviderError, StreamCancelled
from tests.test_chatgpt import jwt, pc, sse, tokens


def _client(handler) -> httpx.Client:
    return httpx.Client(transport=httpx.MockTransport(handler))


def _provider(handler) -> ChatGPTProvider:
    return ChatGPTProvider(pc(), client=_client(handler))


def _done(**resp) -> dict:
    return {"type": "response.completed", "response": resp}


# ------------------------------------------------------------------ the account file
@pytest.mark.parametrize("content", ["[1, 2]", '"text"'])
def test_a_file_that_is_not_an_object_means_no_account(content):
    chatgpt.auth_path().parent.mkdir(parents=True, exist_ok=True)
    chatgpt.auth_path().write_text(content, encoding="utf-8")
    assert chatgpt.load_auth() == {} and not chatgpt.logged_in()


@pytest.mark.parametrize("accounts", [["a", "b"], "acc1", {"acc1": "token", "acc2": None}])
def test_a_broken_account_list_means_no_account_instead_of_a_crash(accounts):
    chatgpt.auth_path().parent.mkdir(parents=True, exist_ok=True)
    chatgpt.auth_path().write_text(json.dumps({"active": "acc1", "accounts": accounts}), encoding="utf-8")
    assert chatgpt.load_auth() == {} and chatgpt.accounts() == []
    assert chatgpt.status()["logged_in"] is False


def test_a_broken_account_is_dropped_and_the_good_one_kept():
    chatgpt.auth_path().parent.mkdir(parents=True, exist_ok=True)
    chatgpt.auth_path().write_text(json.dumps({"active": "good", "accounts": {"good": {"access_token": "x"},
                                                                             "bad": ["x"]}}), encoding="utf-8")
    assert [a["key"] for a in chatgpt.accounts()] == ["good"] and chatgpt.logged_in()


def test_write_carries_on_when_permissions_and_replace_fail(monkeypatch):
    def no_chmod(path, mode):
        raise OSError("not supported")

    def no_replace(src, dst):
        raise PermissionError("file in use")

    real_unlink = type(chatgpt.auth_path()).unlink

    def no_unlink(self, *a, **k):
        if self.name.endswith(".tmp"):
            raise OSError("locked")
        return real_unlink(self, *a, **k)

    monkeypatch.setattr(os, "chmod", no_chmod)
    monkeypatch.setattr(os, "replace", no_replace)
    monkeypatch.setattr(type(chatgpt.auth_path()), "unlink", no_unlink)
    chatgpt.save_auth(tokens())
    assert chatgpt.load_auth()["email"] == "a@b.c"  # written in place when the replace failed


def test_remove_of_an_unknown_account_and_of_the_last_one(monkeypatch):
    got = chatgpt.remove("nobody")
    assert got is False
    chatgpt.save_auth(tokens())
    real_unlink = type(chatgpt.auth_path()).unlink

    def gone(self, *a, **k):
        real_unlink(self, *a, **k)
        raise FileNotFoundError("already removed")

    monkeypatch.setattr(type(chatgpt.auth_path()), "unlink", gone)
    got = chatgpt.remove()
    assert got is True and not chatgpt.logged_in()


def test_update_of_a_missing_account_changes_nothing():
    chatgpt.save_auth(tokens())
    chatgpt._update("nobody", plan="pro")
    assert chatgpt.load_auth()["plan"] == "free"


def test_ensure_models_runs_once_at_a_time(monkeypatch):
    chatgpt.save_auth(tokens())
    started: list = []
    monkeypatch.setattr(chatgpt.threading, "Thread", lambda *a, **k: started.append(k) or pytest.fail("no thread"))
    assert chatgpt._fetching.acquire(blocking=False)
    try:
        chatgpt.ensure_models(pc())
    finally:
        chatgpt._fetching.release()
    assert started == []


def test_retry_models_forgets_the_last_error(monkeypatch):
    chatgpt.save_auth(tokens())
    chatgpt._update_active(models_tried=time.time(), models_error="404")
    seen: list = []
    monkeypatch.setattr(chatgpt, "ensure_models", lambda p: seen.append(chatgpt.load_auth()))
    chatgpt.retry_models(pc())
    assert seen[0]["models_tried"] == 0 and seen[0]["models_error"] == ""


def test_models_state_and_error_without_an_account():
    assert chatgpt.models_state() == "" and chatgpt.models_error() == ""


def test_add_model_ignores_a_blank_name():
    chatgpt.save_auth(tokens())
    assert chatgpt.add_model("   ") == []


# ------------------------------------------------------------------ limit windows
@pytest.mark.parametrize("raw", [None, "50", {"window_minutes": 300}])
def test_window_needs_an_object_with_a_used_percent(raw):
    assert chatgpt._window(raw) is None


@pytest.mark.parametrize("raw", [{"used_percent": "n/a"}, {"used_percent": 10, "reset_after_seconds": "soon"},
                                 {"used_percent": 10, "reset_at": "2026-12-12T10:00:00Z"}])
def test_window_with_a_field_that_is_not_a_number_is_skipped(raw):
    assert chatgpt._window(raw) is None


def test_limits_from_headers_skip_a_window_with_a_bad_number():
    headers = {"x-codex-primary-used-percent": "lots", "x-codex-secondary-used-percent": "12",
               "x-codex-secondary-window-minutes": "10080"}
    lim = chatgpt.limits_from_headers(headers)
    assert set(lim) == {"secondary"} and lim["secondary"]["used_percent"] == 12.0


def test_limit_note_names_each_window_by_its_length():
    chatgpt.save_auth(tokens())
    chatgpt.save_limits({"primary": {"used_percent": 40, "window_minutes": 30},
                         "secondary": {"used_percent": 12.4, "window_minutes": 300}})
    assert chatgpt.limit_note() == "30 min: 40% · 5 h: 12%"


def test_mark_exhausted_keeps_a_reset_time_that_is_still_ahead():
    chatgpt.save_auth(tokens())
    ahead = time.time() + 5000
    chatgpt.save_limits({"primary": {"used_percent": 70, "reset_at": ahead}})
    chatgpt._mark_exhausted()
    w = chatgpt.load_auth()["limits"]["primary"]
    assert w["used_percent"] == 100.0 and w["reset_at"] == ahead


# ------------------------------------------------------------------ the usage limit reply
def test_limit_error_passes_other_statuses_and_bodies_through():
    assert chatgpt._limit_error(500, "oops", {}).kind == "server"
    assert chatgpt._limit_error(429, "not json", {}).kind == "rate_limit"
    assert chatgpt._limit_error(429, json.dumps({"error": "slow down"}), {}).kind == "rate_limit"
    assert chatgpt._limit_error(429, json.dumps({"error": {"type": "rate_limit"}}), {}).kind == "rate_limit"


def test_limit_error_reads_resets_at_and_a_bad_number():
    e = chatgpt._limit_error(429, json.dumps({"error": {"type": "usage_limit_reached", "resets_at": time.time() + 7200,
                                                        "plan_type": "plus"}}), {})
    assert e.kind == "quota" and 7100 < e.retry_after <= 7200 and "(plus)" in str(e)
    e = chatgpt._limit_error(429, json.dumps({"error": {"type": "usage_limit_reached", "resets_in_seconds": "x"}}), {})
    assert e.kind == "quota" and e.retry_after is None


def test_limit_error_with_a_date_string_is_still_a_usage_limit():
    body = json.dumps({"error": {"type": "usage_limit_reached", "resets_at": "2026-12-13T08:00:00Z"}})
    e = chatgpt._limit_error(429, body, {})
    assert e.kind == "quota" and e.retry_after is None


# ------------------------------------------------------------------ usage endpoint, refresh, access
def test_fetch_usage_reports_a_network_error_and_an_error_status():
    chatgpt.save_auth(tokens())

    def down(req):
        raise httpx.ConnectError("no route")

    with pytest.raises(ProviderError) as ei:
        chatgpt.fetch_usage(_client(down))
    assert ei.value.kind == "unreachable"
    with pytest.raises(ProviderError) as ei:
        chatgpt.fetch_usage(_client(lambda r: httpx.Response(401, text="expired")))
    assert ei.value.kind == "auth"


def test_fetch_usage_with_an_empty_answer_saves_nothing():
    chatgpt.save_auth(tokens())
    assert chatgpt.fetch_usage(_client(lambda r: httpx.Response(200))) == {}
    assert "limits" not in chatgpt.load_auth()


def test_fetch_usage_opens_and_closes_its_own_client(monkeypatch):
    chatgpt.save_auth(tokens())
    closed: list = []

    class Own(httpx.Client):
        def __init__(self, timeout=None):
            super().__init__(transport=httpx.MockTransport(lambda r: httpx.Response(200, json={
                "plan_type": "pro", "rate_limit": {"primary_window": {"used_percent": 5, "limit_window_seconds": 18000}}})))

        def close(self):
            closed.append(1)
            super().close()

    monkeypatch.setattr(chatgpt.httpx, "Client", Own)
    lim = chatgpt.fetch_usage()
    assert lim["primary"]["window_minutes"] == 300 and closed and chatgpt.load_auth()["plan"] == "pro"


def test_fetch_usage_keeps_the_readable_window_when_the_other_is_broken():
    chatgpt.save_auth(tokens())
    data = {"rate_limit": {"primary_window": {"used_percent": "n/a"},
                           "secondary_window": {"used_percent": 3, "limit_window_seconds": 604800}}}
    lim = chatgpt.fetch_usage(_client(lambda r: httpx.Response(200, json=data)))
    assert set(lim) == {"secondary"}


@pytest.mark.parametrize(("status", "kind"), [(401, "auth"), (502, "server")])
def test_only_a_refused_refresh_asks_to_sign_in_again(status, kind):
    chatgpt.save_auth(tokens())
    with pytest.raises(ProviderError) as ei:
        chatgpt.refresh(_client(lambda r: httpx.Response(status)))
    assert ei.value.kind == kind and ("sign in again" in str(ei.value)) == (kind == "auth")


def test_refresh_needs_a_refresh_token_and_a_network():
    with pytest.raises(ProviderError) as ei:
        chatgpt.refresh(_client(lambda r: httpx.Response(200)))
    assert ei.value.kind == "auth"
    chatgpt.save_auth(tokens())

    def down(req):
        raise httpx.ConnectError("no route")

    with pytest.raises(ProviderError) as ei:
        chatgpt.refresh(_client(down))
    assert ei.value.kind == "unreachable"


def test_refresh_opens_and_closes_its_own_client(monkeypatch):
    chatgpt.save_auth(tokens(exp_in=-10))
    closed: list = []

    class Own(httpx.Client):
        def __init__(self, timeout=None):
            super().__init__(transport=httpx.MockTransport(lambda r: httpx.Response(200, json=tokens())))

        def close(self):
            closed.append(1)
            super().close()

    monkeypatch.setattr(chatgpt.httpx, "Client", Own)
    assert chatgpt.refresh()["expires_at"] > time.time() and closed


def test_access_does_not_refresh_twice_when_another_request_already_did(monkeypatch):
    chatgpt.save_auth(tokens(exp_in=-10))
    real_load = chatgpt.load_auth
    calls = {"n": 0}

    def load(key=None):
        calls["n"] += 1
        if calls["n"] == 2:  # while waiting for the lock, another request refreshed the key
            chatgpt.save_auth(tokens(), key=chatgpt._store()["active"])
        return real_load(key)

    monkeypatch.setattr(chatgpt, "load_auth", load)
    monkeypatch.setattr(chatgpt, "refresh", lambda *a, **k: pytest.fail("refreshed twice"))
    assert chatgpt.access()["expires_at"] > time.time()


# ------------------------------------------------------------------ browser sign-in
def test_exchange_reports_a_rejected_code_and_closes_its_own_client(monkeypatch):
    closed: list = []

    class Own(httpx.Client):
        def __init__(self, timeout=None):
            super().__init__(transport=httpx.MockTransport(lambda r: httpx.Response(400, text="invalid_grant")))

        def close(self):
            closed.append(1)
            super().close()

    monkeypatch.setattr(chatgpt.httpx, "Client", Own)
    with pytest.raises(ProviderError, match="invalid_grant") as ei:
        chatgpt.exchange("code", "verifier")
    assert ei.value.kind == "auth" and closed


def _login_with(monkeypatch, visit_path):
    """Run login() with a browser that visits `visit_path(state)` on the loopback server. Returns the pages seen and
    open_url; open_url.wait() waits for the browser, since login() can return before the page reaches it."""
    monkeypatch.setattr(socket, "getfqdn", lambda *a, **k: pytest.fail("no reverse lookup"))
    real = chatgpt.LocalHTTPServer
    ports: dict = {}
    pages: list = []

    class Server(real):
        def __init__(self, addr, handler):
            super().__init__(("127.0.0.1", 0), handler)
            ports["p"] = self.server_address[1]

    monkeypatch.setattr(chatgpt, "LocalHTTPServer", Server)
    monkeypatch.setattr(chatgpt, "exchange", lambda code, verifier, client=None: {"code": code})

    browsers: list[threading.Thread] = []

    def open_url(url):
        state = parse_qs(urlparse(url).query)["state"][0]

        def visit():
            for path in visit_path(state):
                pages.append(httpx.get(f"http://127.0.0.1:{ports['p']}{path}"))
        browsers.append(threading.Thread(target=visit))
        browsers[-1].start()

    def wait():
        for t in browsers:
            t.join(10)

    open_url.wait = wait
    return pages, open_url


def test_login_ignores_other_paths_and_reports_a_state_mismatch(monkeypatch):
    pages, open_url = _login_with(monkeypatch, lambda state: ["/favicon.ico", "/auth/callback?code=x&state=forged"])
    with pytest.raises(ProviderError, match="security check") as ei:
        chatgpt.login(open_url=open_url, timeout=10)
    open_url.wait()
    assert ei.value.kind == "auth" and pages[0].status_code == 404


def test_login_shows_the_providers_error_escaped(monkeypatch):
    pages, open_url = _login_with(monkeypatch, lambda state: [
        f"/auth/callback?state={state}&error=access_denied&error_description=%3Cscript%3Ealert(1)%3C/script%3E"])
    with pytest.raises(ProviderError, match="sign-in failed"):
        chatgpt.login(open_url=open_url, timeout=10)
    open_url.wait()
    assert "<script>" not in pages[0].text and "&lt;script&gt;" in pages[0].text


def test_login_times_out_when_the_browser_never_comes_back(monkeypatch):
    _login_with(monkeypatch, lambda state: [])
    with pytest.raises(ProviderError, match="timed out"):
        chatgpt.login(open_url=lambda url: None, timeout=0.05)


def test_login_reports_a_busy_port(monkeypatch):
    def busy(addr, handler):
        raise OSError("address in use")

    monkeypatch.setattr(chatgpt, "LocalHTTPServer", busy)
    with pytest.raises(ProviderError, match="could not open localhost") as ei:
        chatgpt.login(open_url=lambda url: None, timeout=1)
    assert ei.value.kind == "network"


# ------------------------------------------------------------------ request conversion
def test_system_text_of_an_unknown_content_is_empty():
    assert chatgpt._system_text(None) == "" and chatgpt._system_text(42) == ""


def test_to_responses_skips_stray_parts_and_keeps_image_urls():
    instructions, items = chatgpt.to_responses([
        {"role": "user", "content": ["stray", None, {"type": "text", "text": "look"},
                                     {"type": "image_url", "image_url": "data:image/png;base64,AA"}]},
        {"role": "assistant", "content": [{"type": "image_url", "image_url": {"url": "x"}}]},
    ])
    assert instructions == ""
    assert items == [{"type": "message", "role": "user", "content": [
        {"type": "input_text", "text": "look"}, {"type": "input_image", "image_url": "data:image/png;base64,AA"}]}]


def test_tool_output_of_odd_results():
    assert chatgpt._tool_output({"ok": True}) == ('{"ok": true}', [])
    assert chatgpt._tool_output(["x", {"type": "unknown"}]) == ('["x", {"type": "unknown"}]', [])
    text, imgs = chatgpt._tool_output([{"type": "image_url", "image_url": "data:image/png;base64,AA"},
                                       {"type": "image_url", "image_url": {}},
                                       {"type": "image", "data": "BB"}])
    assert imgs == [{"type": "input_image", "image_url": "data:image/png;base64,AA"},
                    {"type": "input_image", "image_url": "data:image/png;base64,BB"}]
    assert text == "[the tool returned 2 images; the images are in the next message]"


def test_text_format_of_each_kind():
    assert chatgpt.text_format(None) is None
    assert chatgpt.text_format({"type": "json_schema", "json_schema": {"schema": "x"}}) is None
    assert chatgpt.text_format({"type": "json_schema", "json_schema": {"name": "o", "schema": {}, "strict": 1}}) == \
        {"type": "json_schema", "name": "o", "schema": {}, "strict": True}
    assert chatgpt.text_format({"type": "json_object"}) == {"type": "json_object"}
    assert chatgpt.text_format({"type": "text"}) is None


def test_codex_prompt_is_read_from_disk_then_kept_in_memory(monkeypatch):
    monkeypatch.setattr(chatgpt, "_codex_prompt", None)
    p = chatgpt.alice_home() / "codex-prompt.md"
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text("You are Codex.", encoding="utf-8")
    client = _client(lambda r: pytest.fail("no download expected"))
    assert chatgpt.codex_prompt(client) == "You are Codex."
    p.unlink()
    assert chatgpt.codex_prompt(client) == "You are Codex."


def test_codex_prompt_tries_the_next_address_and_survives_a_read_only_home(monkeypatch):
    monkeypatch.setattr(chatgpt, "_codex_prompt", None)
    urls: list = []

    def handler(req):
        urls.append(str(req.url))
        if len(urls) == 1:
            raise httpx.ConnectError("no route")
        return httpx.Response(200, text="Codex prompt")

    real_write = type(chatgpt.alice_home()).write_text

    def no_write(self, *a, **k):
        if self.name == "codex-prompt.md":
            raise OSError("read-only")
        return real_write(self, *a, **k)

    monkeypatch.setattr(type(chatgpt.alice_home()), "write_text", no_write)
    assert chatgpt.codex_prompt(_client(handler)) == "Codex prompt"
    assert urls == list(chatgpt.CODEX_PROMPT_URLS)


def test_codex_prompt_fails_when_no_address_has_it(monkeypatch):
    monkeypatch.setattr(chatgpt, "_codex_prompt", None)
    with pytest.raises(ProviderError) as ei:
        chatgpt.codex_prompt(_client(lambda r: httpx.Response(404)))
    assert ei.value.kind == "bad_request"


# ------------------------------------------------------------------ the provider
def test_list_models_from_the_config_and_its_errors(monkeypatch):
    chatgpt.save_auth(tokens())
    p = pc()
    p.models = ["gpt-x"]
    assert ChatGPTProvider(p, client=_client(lambda r: pytest.fail("no request"))).list_models() == [{"id": "gpt-x"}]

    def down(req):
        raise httpx.ConnectError("no route")

    with pytest.raises(ProviderError) as ei:
        _provider(down).list_models()
    assert ei.value.kind == "unreachable"
    with pytest.raises(ProviderError) as ei:
        _provider(lambda r: httpx.Response(401, text="no")).list_models()
    assert ei.value.kind == "auth"
    with pytest.raises(ProviderError, match="could not read the model list"):
        _provider(lambda r: httpx.Response(200, text="<html>")).list_models()


def test_auth_headers_leave_out_a_missing_account_id():
    chatgpt.save_auth({"access_token": jwt({"exp": time.time() + 3600}), "refresh_token": "r"})
    h = _provider(lambda r: httpx.Response(200))._auth_headers()
    assert "chatgpt-account-id" not in h


def test_a_known_full_account_is_skipped_before_any_request():
    chatgpt.save_auth(tokens(acc="full", email="f@x"))
    chatgpt._mark_exhausted(3600, "full")
    chatgpt.save_auth(tokens(acc="free", email="g@x"))
    chatgpt.use("full")
    seen: list = []

    def handler(req):
        seen.append(req.headers["chatgpt-account-id"])
        return httpx.Response(200, content=sse({"type": "response.output_text.delta", "delta": "hi"}, _done()))

    assert _provider(handler).chat("gpt-5.5", [{"role": "user", "content": "x"}]).text == "hi"
    assert seen == ["free"] and chatgpt._store()["active"] == "free"


def test_stream_adds_a_json_hint_for_json_object(monkeypatch):
    chatgpt.save_auth(tokens())
    bodies: list = []

    def handler(req):
        bodies.append(json.loads(req.content))
        return httpx.Response(200, content=sse({"type": "response.output_text.delta", "delta": "{}"}, _done()))

    _provider(handler).chat("gpt-5.5", [{"role": "user", "content": "list"}], response_format={"type": "json_object"})
    assert bodies[0]["input"][-1]["content"][0]["text"] == "Give the answer as JSON."


def test_stream_skips_odd_lines_and_events():
    chatgpt.save_auth(tokens())
    body = (b": keep-alive\n\ndata: not json\n\ndata: [1]\n\n" + sse(
        {"type": "response.output_item.added", "item": "text"},
        {"type": "response.output_text.delta", "delta": "ok"},
        {"type": "response.completed", "response": "done"}))
    r = _provider(lambda req: httpx.Response(200, content=body)).chat("gpt-5.5", [{"role": "user", "content": "x"}])
    assert r.text == "ok" and r.usage == {"prompt_tokens": 0, "completion_tokens": 0, "cached_tokens": 0}


def test_stream_reports_a_cut_answer_as_length():
    chatgpt.save_auth(tokens())
    body = sse({"type": "response.output_text.delta", "delta": "half"},
               {"type": "response.incomplete", "response": {"incomplete_details": {"reason": "max_output_tokens"},
                                                            "usage": {"input_tokens": 3, "output_tokens": 4,
                                                                      "input_tokens_details": {"cached_tokens": 2}}}})
    r = _provider(lambda req: httpx.Response(200, content=body)).chat("gpt-5.5", [{"role": "user", "content": "x"}])
    assert r.finish == "length" and r.usage["cached_tokens"] == 2


def test_stream_passes_reasoning_and_survives_a_broken_call_callback():
    chatgpt.save_auth(tokens())
    body = sse({"type": "response.reasoning_summary_text.delta", "delta": "thinking"},
               {"type": "response.output_item.added", "item": {"type": "function_call", "id": "it1", "name": "f"}},
               {"type": "response.output_item.done", "item": {"type": "function_call", "id": "it1", "call_id": "c1",
                                                              "name": "f", "arguments": "{}"}},
               _done())
    thoughts: list = []

    def broken(call):
        raise RuntimeError("agent busy")

    r = _provider(lambda req: httpx.Response(200, content=body)).chat_stream(
        "gpt-5.5", [{"role": "user", "content": "x"}], lambda t: None, on_reasoning=thoughts.append, on_call=broken)
    assert thoughts == ["thinking"] and [c["id"] for c in r.message["tool_calls"]] == ["c1"]


@pytest.mark.parametrize(("event", "kind", "text"), [
    ({"type": "response.failed", "response": {"error": {"code": "context_length_exceeded", "message": "too long"}}},
     "too_large", "ChatGPT: too long"),
    ({"type": "error", "error": "boom"}, "server", "ChatGPT: boom"),
    ({"type": "response.failed", "response": {"error": {"code": "usage_limit_reached", "message": "full"}}},
     "rate_limit", "ChatGPT usage limit reached: full"),
])
def test_stream_failures_by_kind(event, kind, text):
    chatgpt.save_auth(tokens())
    with pytest.raises(ProviderError) as ei:
        _provider(lambda req: httpx.Response(200, content=sse(event))).chat("gpt-5.5", [{"role": "user", "content": "x"}])
    assert ei.value.kind == kind and text in str(ei.value)


def test_stream_with_nothing_in_it_is_an_empty_answer():
    chatgpt.save_auth(tokens())
    with pytest.raises(ProviderError, match="empty answer"):
        _provider(lambda req: httpx.Response(200, content=sse(_done()))).chat("gpt-5.5", [{"role": "user", "content": "x"}])


def test_stream_network_error_mid_answer():
    chatgpt.save_auth(tokens())

    class Broken(httpx.SyncByteStream):
        def __iter__(self):
            yield sse({"type": "response.output_text.delta", "delta": "par"})
            raise httpx.ReadError("connection reset")

    with pytest.raises(ProviderError) as ei:
        _provider(lambda req: httpx.Response(200, stream=Broken())).chat("gpt-5.5", [{"role": "user", "content": "x"}])
    assert ei.value.kind == "network"


def test_stream_cancelled_while_reading():
    chatgpt.save_auth(tokens())
    flag = {"stop": False}

    def on_delta(t):
        flag["stop"] = True

    body = sse({"type": "response.output_text.delta", "delta": "a"}, {"type": "response.output_text.delta", "delta": "b"})
    with pytest.raises(StreamCancelled):
        _provider(lambda req: httpx.Response(200, content=body)).chat_stream(
            "gpt-5.5", [{"role": "user", "content": "x"}], on_delta, cancel=lambda: flag["stop"])


class _Silent(httpx.SyncByteStream):
    """A server that sends nothing until it is closed."""

    def __init__(self):
        self.closed = threading.Event()

    def __iter__(self):
        self.closed.wait(10)
        raise httpx.ReadError("closed")
        yield b""  # pragma: no cover

    def close(self):
        self.closed.set()


def test_watchdog_cancels_a_silent_stream():
    chatgpt.save_auth(tokens())
    p = _provider(lambda req: httpx.Response(200, stream=_Silent()))
    p.WATCH_TICK = 0.01
    t0 = time.monotonic()
    with pytest.raises(StreamCancelled):
        p.chat_stream("gpt-5.5", [{"role": "user", "content": "x"}], lambda t: None, cancel=lambda: True)
    assert time.monotonic() - t0 < 5


def test_watchdog_gives_up_when_the_first_data_never_comes():
    chatgpt.save_auth(tokens())
    p = _provider(lambda req: httpx.Response(200, stream=_Silent()))
    p.WATCH_TICK, p.FIRST_DATA = 0.01, 0.05
    with pytest.raises(ProviderError, match="first answer") as ei:
        p.chat("gpt-5.5", [{"role": "user", "content": "x"}])
    assert ei.value.kind == "network"


def test_first_data_limit_is_checked_between_lines(monkeypatch):
    chatgpt.save_auth(tokens())
    p = _provider(lambda req: httpx.Response(200, content=sse({"type": "response.created"}, _done())))
    p.FIRST_DATA = -1.0  # already past: the first line that is not data ends the stream
    with pytest.raises(ProviderError, match="first answer"):
        p.chat("gpt-5.5", [{"role": "user", "content": "x"}])


# ------------------------------------------------------------------ waking a blocked read
class _Sock:
    def __init__(self, close_fails=False):
        self.closed = False
        self.close_fails = close_fails

    def close(self):
        if self.close_fails:
            raise OSError("bad fd")
        self.closed = True


class _Resp:
    def __init__(self, stream):
        self.extensions = {"network_stream": stream} if stream is not None else {}
        self.closed = False

    def close(self):
        self.closed = True


def test_abort_stream_closes_the_socket(monkeypatch):
    sock = _Sock()
    shut: list = []
    monkeypatch.setattr(chatgpt.socket.socket, "shutdown", lambda s, how: shut.append(how))
    r = _Resp(type("S", (), {"get_extra_info": lambda self, k: sock})())
    chatgpt._abort_stream(r)
    assert shut == [socket.SHUT_RDWR] and sock.closed and not r.closed


def test_abort_stream_falls_back_to_closing_the_response(monkeypatch):
    def no_shutdown(s, how):
        raise OSError("not connected")

    monkeypatch.setattr(chatgpt.socket.socket, "shutdown", no_shutdown)
    r = _Resp(type("S", (), {"get_extra_info": lambda self, k: _Sock(close_fails=True)})())
    chatgpt._abort_stream(r)
    assert r.closed
    broken = _Resp(type("S", (), {"get_extra_info": lambda self, k: 1 / 0})())
    chatgpt._abort_stream(broken)
    assert broken.closed

    class Stubborn(_Resp):
        def close(self):
            raise RuntimeError("already closed")

    chatgpt._abort_stream(Stubborn(None))  # must not raise


def test_make_client_for_an_anthropic_provider():
    from alice.providers.anthropic_api import AnthropicProvider

    p = pc()
    p.auth, p.kind = "", "anthropic"
    assert isinstance(chatgpt.make_client(p, timeout=5), AnthropicProvider)


def test_exchange_saves_the_new_account():
    client = _client(lambda r: httpx.Response(200, json=tokens(email="new@x")))
    assert chatgpt.exchange("code", "verifier", client)["email"] == "new@x"
    assert chatgpt.load_auth()["email"] == "new@x"


def test_stream_tells_the_screen_a_tool_call_is_being_written():
    chatgpt.save_auth(tokens())
    body = sse({"type": "response.output_item.added", "item": {"type": "function_call", "call_id": "c1", "name": "f"}},
               {"type": "response.output_item.done", "item": {"type": "function_call", "call_id": "c1", "name": "f",
                                                              "arguments": '{"a": 1}'}},
               _done())
    seen: list = []
    _provider(lambda req: httpx.Response(200, content=body)).chat_stream(
        "gpt-5.5", [{"role": "user", "content": "x"}], lambda t: None, on_tool=lambda name, n: seen.append((name, n)))
    assert seen == [("f", 0), ("f", 8)]


def test_make_client_for_a_chatgpt_sign_in():
    assert isinstance(chatgpt.make_client(pc(), timeout=5), ChatGPTProvider)
