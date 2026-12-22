"""Which model does which job (alice/providers/order.py): one short order per job, written down. Nothing is measured or
scored; the providers' own model lists say what is there. No test here reaches a provider."""

from __future__ import annotations

import json
import threading
import time
from types import SimpleNamespace

import httpx
import pytest

from alice.app.server import AppServer, AppState
from alice.config import alice_home, default_config_dict, load_config
from alice.providers import order
from alice.providers.openai_compat import ProviderError
from alice.providers.router import ChatRouter, Router
from tests.conftest import FakeProvider, make_config

LOCAL = "ollama:qwen3:8b"
ROLES = {"brain": ["auto", LOCAL], "voice": ["auto"], "fast": ["auto"], "vision": ["auto"]}
FREE_KEYS = {n: default_config_dict()["providers"][n] for n in ("gemini", "groq", "openrouter", "mistral", "ollama")}

TWO = {n: FREE_KEYS[n] for n in ("gemini", "mistral", "ollama")}


def make(lists=None, providers=None, roles=None, replies=None, **agent) -> Router:
    providers = {n: {**p, "api_key_env": ""} for n, p in (providers or FREE_KEYS).items()}
    cfg = make_config(roles or ROLES, providers=providers, **agent)
    fakes = {n: FakeProvider(n, (replies or {}).get(n, [])) for n in providers}
    r = Router(cfg, provider_factory=lambda pc: fakes[pc.name], sleep=lambda s: None,
               lists={"read_ts": time.time(), "catalog": lists} if lists else {}, max_wait=0)
    r.fakes = fakes
    return r


def ask(r, role="brain"):
    return r.chat(role, [{"role": "user", "content": "x"}]).text


# ------------------------------------------------------------------------------------------ names and families
def test_a_family_name_takes_the_newest_version_and_the_plain_name_first():
    offered = ["claude-opus-5", "claude-opus-5-6-20261201", "claude-opus-5-6", "claude-opus-4-8", "claude-sonnet-5-6"]
    assert order.of_family("claude-opus", offered) == ["claude-opus-5-6", "claude-opus-5-6-20261201", "claude-opus-5",
                                                       "claude-opus-4-8"]
    assert order.of_family("claude-haiku", offered) == []


def test_a_size_in_the_name_means_that_size_and_none_means_any():
    offered = ["openai/gpt-oss-20b", "openai/gpt-oss-120b"]
    assert order.of_family("gpt-oss-20b", offered) == ["openai/gpt-oss-20b"]
    assert order.of_family("nemotron-super", ["nvidia/nemotron-3-super-120b-a12b:free"]) == [
        "nvidia/nemotron-3-super-120b-a12b:free"]


def test_a_service_that_renamed_its_models_still_gets_an_order():
    offered = ["zeta-large-7", "zeta-mini-7", "zeta-mini-6"]
    assert order.of_service("brain", offered) == ["zeta-large-7", "zeta-mini-7"]
    assert order.of_service("fast", offered) == ["zeta-mini-7"]


@pytest.mark.parametrize("ref", ["gemini:gemini-embedding-001", "groq:whisper-large-v3", "gemini:gemini-3-banana",
                                 *order.RANDOM_ROUTERS])
def test_what_cannot_chat_is_in_no_order(ref):
    assert not order.suitable(ref)


# ------------------------------------------------------------------------------------------- free keys
def test_free_keys_have_an_order_before_any_list_was_read():
    r = make()
    brain = r.chain("brain")
    assert brain[:2] == ["gemini:gemini-3.8-flash", "gemini:gemini-3.6-flash"] and brain[-1] == "ollama:qwen3:8b"
    assert r.chain("fast")[0].startswith("groq:qwen")
    assert all(r.supports_vision(m) for m in r.chain("vision"))


def test_the_order_follows_what_the_providers_list_now():
    r = make({"gemini": ["gemini-4-flash", "gemini-3.8-flash", "gemini-4-pro"], "groq": ["qwen/qwen4-32b"]})
    assert r.chain("brain")[:2] == ["gemini:gemini-4-flash", "gemini:gemini-3.8-flash"]
    assert r.chain("fast")[0] == "groq:qwen/qwen4-32b"
    assert not any("3.6" in m for m in r.chain("brain"))  # no longer offered


def test_openrouter_gives_only_free_models():
    r = make({"openrouter": ["nvidia/nemotron-4-ultra", "nvidia/nemotron-3-ultra-550b:free"]})
    assert [m for m in r.chain("brain") if m.startswith("openrouter:")] == [
        "openrouter:nvidia/nemotron-3-ultra-550b:free"]


def test_a_provider_without_a_key_or_on_credit_is_left_out(monkeypatch):
    monkeypatch.delenv("NO_SUCH_KEY", raising=False)
    r = make(providers={"gemini": {**FREE_KEYS["gemini"], "auto": False}, "mistral": FREE_KEYS["mistral"]})
    r.providers_cfg["mistral"].api_key_env = "NO_SUCH_KEY"
    assert r.auto_chain("brain") == []


def test_a_server_the_user_added_joins_with_what_it_has():
    mine = {"mine": {"base_url": "http://m", "custom": True, "models": ["house-model", "claude-opus-5-6", "third"]},
            "own": {"base_url": "http://o", "custom": True, "models": ["one", "two", "three"]}}
    assert make(providers=mine).auto_chain("brain") == ["mine:claude-opus-5-6", "own:one", "own:two"]


def test_a_random_router_only_ever_comes_last():
    r = make({"openrouter": ["openrouter/free"], "gemini": ["gemini-3.8-flash"]}, TWO,
             roles={"brain": ["openrouter:openrouter/free", "auto"]})
    assert r.chain("brain") == ["gemini:gemini-3.8-flash", "mistral:mistral-large-latest", "openrouter:openrouter/free"]


def test_a_failing_model_is_found_when_it_is_asked_and_the_next_one_answers():
    """What free keys lose without the daily measurement: the first request to a dead model costs that one try."""
    r = make({"gemini": ["gemini-4-flash", "gemini-3.8-flash"]}, providers={"gemini": FREE_KEYS["gemini"]},
             roles={"brain": ["auto"]}, replies={"gemini": [ProviderError("not_found", "no such model", 404), "ok", "ok"]})
    assert ask(r) == "ok" and ask(r) == "ok"
    assert [c["model"] for c in r.fakes["gemini"].calls] == ["gemini-4-flash", "gemini-3.8-flash", "gemini-3.8-flash"]


# ------------------------------------------------------------------------------------------- the user's own order
def test_an_order_written_by_hand_goes_on_with_alices_own():
    lists = {"gemini": ["gemini-4-flash"], "mistral": ["mistral-large-4"]}
    roles = {"brain": ["mistral:mistral-large"]}
    assert make(lists, TWO, roles).chain("brain") == ["mistral:mistral-large-4", "gemini:gemini-4-flash"]
    assert make(lists, TWO, roles=roles, auto_models=False).chain("brain") == ["mistral:mistral-large-4"]


def test_a_name_alice_does_not_know_is_asked_as_it_is_written():
    r = make(roles={"brain": ["groq:compound"]}, auto_models=False)
    assert r.chain("brain") == ["groq:compound"]  # Groq's list hasn't been read: it may well be there


def test_moving_a_model_up_is_saved_without_its_version_and_can_be_undone():
    r = make({"gemini": ["gemini-4-flash", "gemini-3.8-flash"], "mistral": ["mistral-large-4"]}, TWO)
    assert r.orders()["brain"]["own"] is False
    r.set_order("brain", ["mistral:mistral-large-4", "gemini:gemini-3.8-flash", "ollama:qwen3:8b"])
    saved = load_config(alice_home() / "config.toml").roles["brain"]
    # the newest of its family goes without a version; an older one is meant as it is; "auto" stays before the local one
    assert saved == ["mistral:mistral-large", "gemini:gemini-3.8-flash", "auto", "ollama:qwen3:8b"]
    assert r.chain("brain") == ["mistral:mistral-large-4", "gemini:gemini-3.8-flash", "gemini:gemini-4-flash",
                                "ollama:qwen3:8b"]
    assert r.orders()["brain"]["own"] is True
    r.set_order("brain", None)
    assert r.orders()["brain"]["own"] is False and r.chain("brain")[0] == "gemini:gemini-4-flash"


@pytest.mark.parametrize(("job", "refs"), [("nothing", ["gemini:x"]), ("brain", ["elsewhere:x"]), ("brain", ["plain"])])
def test_an_order_with_an_unknown_job_or_provider_is_refused(job, refs):
    r = make()
    with pytest.raises(ValueError):
        r.set_order(job, refs)
    assert r.config.roles["brain"] == ROLES["brain"]


def test_a_model_picked_by_hand_stays_picked_while_it_rests():
    r = make({"gemini": ["gemini-4-flash", "gemini-3.8-flash"]})
    r.role_overrides["brain"] = ["gemini:gemini-3.8-flash"]
    r._penalize("gemini:gemini-3.8-flash", "gemini", ProviderError("rate_limit", "429", 429), False, False)
    assert r.first_available("brain") == "gemini:gemini-3.8-flash"
    # several models are an order that ALICE's code built for a turn: there a full one is passed over
    r.role_overrides["brain"] = ["gemini:gemini-3.8-flash", "gemini:gemini-4-flash"]
    assert r.first_available("brain") == "gemini:gemini-4-flash"


# ------------------------------------------------------------------------------------------- older files
def test_settings_of_an_alice_that_measured_still_load(tmp_path):
    p = tmp_path / "config.toml"
    p.write_text('[agent]\nmin_brain_quality = 60\npinned_brain = "gemini:gemini-3.8-flash"\n'
                 '[roles]\nbrain = ["auto", "ollama:qwen3:8b"]\n', encoding="utf-8")
    cfg = load_config(p)
    assert cfg.agent["pinned_brain"] == "gemini:gemini-3.8-flash"
    assert Router(cfg, provider_factory=lambda pc: None, lists={}).chain("brain")


def test_the_file_of_the_last_measurement_gives_its_model_lists(tmp_path):
    p = tmp_path / "models.json"
    p.write_text(json.dumps({"probed_ts": 5.0, "results": {"a:m": {"ok": True}}, "chains": {"brain": ["a:m"]},
                             "catalog": {"gemini": ["gemini-4-flash"], "bad": 3}}), encoding="utf-8")
    assert order.load_lists(p) == {"read_ts": 5.0, "catalog": {"gemini": ["gemini-4-flash"]}}
    for text in ("not json", "[1]", '{"catalog": []}'):
        p.write_text(text, encoding="utf-8")
        assert order.load_lists(p) == {}
    assert order.load_lists(tmp_path / "none.json") == {} and order.age({"read_ts": "x"}) == float("inf")


def test_lists_read_in_the_background_are_kept_for_the_next_start(monkeypatch):
    monkeypatch.setattr(Router, "_fetch_catalog", lambda self, name: [{"id": "models/gemini-4-flash"}])
    r = make(providers={"gemini": FREE_KEYS["gemini"]})
    r._real_clients = True
    r.read_lists()
    r.wait_catalogs()
    assert order.load_lists()["catalog"] == {"gemini": ["gemini-4-flash"]}
    assert order.age(order.load_lists()) < 60


def test_lists_that_cannot_be_written_stay_in_memory(tmp_path):
    (tmp_path / "file").write_text("", encoding="utf-8")
    order.save_lists({"a": ["m"]}, tmp_path / "file" / "models.json")  # no error


# ------------------------------------------------------------------------------------------- a dead sign-in
PROXY = {"cliproxy": {"base_url": "http://p", "max_input_tokens": 200000},
         "a": {"base_url": "http://a", "custom": True, "models": ["x"]}}


def _signed_out():
    return ProviderError("auth", "token expired", 401)


def test_a_dead_sign_in_is_skipped_and_told_once():
    r = make(providers=PROXY, roles={"brain": ["auto"]}, replies={"cliproxy": [_signed_out()], "a": ["one", "two"]})
    r._subscription_models = ["claude-opus-5-6", "claude-sonnet-5-6"]
    said = []
    r.on_event = said.append
    assert ask(r) == "one" and ask(r) == "two"
    assert len(r.fakes["cliproxy"].calls) == 1  # its other model has the same sign-in: not asked either
    assert len([s for s in said if "refused the sign-in" in s]) == 1
    assert not r.available("cliproxy:claude-sonnet-5-6")[0]


def test_the_other_services_of_the_proxy_go_on():
    r = make(providers=PROXY, roles={"brain": ["auto"]}, replies={"cliproxy": [_signed_out(), "gpt"], "a": []})
    r._subscription_models = ["claude-opus-5-6", "gpt-6.1-terra"]
    assert ask(r) == "gpt"


def test_signing_in_again_opens_the_service_at_once():
    r = make(providers=PROXY, roles={"brain": ["auto"]}, replies={"cliproxy": [_signed_out(), "back"], "a": ["one"]})
    r._subscription_models = ["claude-opus-5-6"]
    ask(r)
    r.reopen("cliproxy")
    assert ask(r) == "back"


def test_a_chat_shares_what_rests_with_the_other_chats():
    r = make(providers=PROXY, roles={"brain": ["auto"]}, replies={"cliproxy": [_signed_out()], "a": ["one", "two"]})
    r._subscription_models = ["claude-opus-5-6"]
    assert ask(ChatRouter(r)) == "one" and ask(ChatRouter(r)) == "two"
    assert len(r.fakes["cliproxy"].calls) == 1


# ------------------------------------------------------------------------------------------- over a real connection
ORADA = [{"role": "user", "content": "orada mısın"}]


class Service:
    """A provider on this computer. `says`: the status and the body of every answer."""

    def __init__(self, status, body):
        from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

        self.asked = 0
        me = self

        class H(BaseHTTPRequestHandler):
            def do_POST(self):
                sent = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                stream = sent.get("stream")
                # not what ALICE asks a server of the user's own once, to know whether it can think (reasoning_caps.py)
                me.asked += sent.get("messages") == ORADA
                data = json.dumps(body).encode()
                if status == 200 and stream:
                    piece = {"id": "1", "model": "m", "choices": [{"index": 0, "delta": {"content": body["choices"][0]["message"]["content"]},
                                                                   "finish_reason": "stop"}]}
                    data = f"data: {json.dumps(piece)}\n\ndata: [DONE]\n\n".encode()
                self.send_response(status)
                self.send_header("Content-Type", "text/event-stream" if status == 200 and stream else "application/json")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def log_message(self, *a):
                pass

        self.http = ThreadingHTTPServer(("127.0.0.1", 0), H)
        threading.Thread(target=self.http.serve_forever, daemon=True).start()
        self.url = f"http://127.0.0.1:{self.http.server_port}/v1"


@pytest.mark.parametrize("streamed", [False, True])
def test_a_used_up_model_and_a_dead_sign_in_cost_one_try_each(streamed):
    """The first in the order is out of quota, the second's sign-in is dead: the third answers, and the next request goes there at once."""
    said = {"id": "1", "model": "m", "choices": [{"index": 0, "message": {"role": "assistant", "content": "buradayım"}, "finish_reason": "stop"}],
            "usage": {"prompt_tokens": 1, "completion_tokens": 1}}
    services = [Service(429, {"error": {"message": "You exceeded your current quota, please check your plan", "code": "insufficient_quota"}}),
                Service(401, {"error": {"message": "invalid or expired token", "code": "invalid_api_key"}}), Service(200, said)]
    try:
        cfg = make_config({"brain": [f"s{i}:m" for i in range(3)]}, auto_models=False,
                          providers={f"s{i}": {"base_url": s.url, "api_key_env": "", "custom": True, "models": ["m"]} for i, s in enumerate(services)})
        r, told, pieces = Router(cfg, max_wait=0), [], []
        r.on_event = told.append
        sink = SimpleNamespace(on_delta=pieces.append, on_reset=pieces.clear, on_reasoning=lambda t: None, cancelled=lambda: False) if streamed else None
        start = time.monotonic()
        for n in (1, 2):
            pieces.clear()
            assert r.chat("brain", ORADA, stream=sink).text == "buradayım"
            assert not streamed or "".join(pieces) == "buradayım"
            assert [s.asked for s in services] == [1, 1, n], told
        assert time.monotonic() - start < 6
    finally:
        for s in services:
            s.http.shutdown()
            s.http.server_close()


# ------------------------------------------------------------------------------------------- the settings page
@pytest.fixture
def app(workdir):
    cfg = make_config(ROLES,
                      providers={"a": {"base_url": "http://a", "api_key_env": "", "custom": True, "models": ["x", "y"]}})
    state = AppState(cfg, workdir, "auto", provider_factory=lambda pc: FakeProvider("a", []))
    srv = AppServer(state).start()
    client = httpx.Client(base_url=srv.url.split("/?")[0], headers={"X-Alice-Token": state.token}, timeout=10)
    yield state, client
    srv.stop()


def test_the_page_reads_and_changes_an_order(app):
    """The local model of the default order belongs to a server that isn't set up here: it is no line on the page."""
    state, client = app
    got = client.get("/api/models/order").json()
    assert [r["ref"] for r in got["brain"]["rows"]] == ["a:x", "a:y"] and got["brain"]["own"] is False
    out = client.post("/api/models/order", json={"role": "brain", "refs": ["a:y", "a:x"]}).json()
    assert out["ok"] and [r["ref"] for r in out["orders"]["brain"]["rows"]] == ["a:y", "a:x"]
    assert state.router.chain("brain") == ["a:y", "a:x"]
    bad = client.post("/api/models/order", json={"role": "brain", "refs": ["nowhere:y"]})
    assert bad.status_code == 400 and not bad.json()["ok"]
    out = client.post("/api/models/order", json={"role": "brain", "refs": None}).json()
    assert out["orders"]["brain"]["own"] is False
