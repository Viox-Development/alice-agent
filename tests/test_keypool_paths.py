"""Key pool paths the provider tests miss: a broken cooldown file, a save that cannot write, every key revoked,
streaming (a key is never changed once text has reached the user), the model list, closing, the UI status and the
one-key shortcut. Clients are fakes; nothing goes over the network."""

from __future__ import annotations

import json
import time

import pytest

from alice.config import ProviderConfig
from alice.providers import keypool
from alice.providers.keypool import KeyPool, client_for, fingerprint, is_pool
from alice.providers.openai_compat import ProviderError

KEYS = ["key-alpha-1111", "key-beta-2222"]


class Fake:
    def __init__(self, pc: ProviderConfig):
        self.key = pc.api_key
        self.plan: list = []
        self.closed = 0

    def _step(self):
        step = self.plan.pop(0) if self.plan else "ok"
        if isinstance(step, Exception):
            raise step
        return f"{self.key}:{step}"

    def chat(self, model, messages, **kw):
        return self._step()

    def chat_stream(self, model, messages, on_delta, **kw):
        step = self.plan.pop(0) if self.plan else "ok"
        if isinstance(step, tuple):  # (text sent before the error, error)
            on_delta(step[0])
            raise step[1]
        if isinstance(step, Exception):
            raise step
        on_delta(f"{self.key}:{step}")
        return f"{self.key}:{step}"

    def list_models(self):
        return self._step()

    def close(self):
        self.closed += 1


@pytest.fixture
def pc(monkeypatch):
    monkeypatch.setenv("POOL_TEST_KEY", KEYS[0])
    monkeypatch.setenv("POOL_TEST_KEY_2", KEYS[1])
    return ProviderConfig(name="gemini", base_url="https://x", api_key_env="POOL_TEST_KEY")


def _pool(pc, tmp_path, **kw):
    return KeyPool(pc, Fake, path=tmp_path / "cooldowns.json", **kw)


# ---------- persistent cooldowns ----------

def test_load_skips_entries_that_are_not_times(pc, tmp_path):
    fp = fingerprint(KEYS[0])
    future = time.time() + 7200
    (tmp_path / "cooldowns.json").write_text(json.dumps({"gemini": {
        f"{fp}|m1": "soon", f"{fp}|m2": None, f"{fp}|m3": future, f"{fp}|m4": time.time() - 5}}), encoding="utf-8")
    pool = _pool(pc, tmp_path)
    assert set(pool.until) == {(fp, "m3")}
    assert pool.kind[(fp, "m3")] == "quota"


@pytest.mark.parametrize("raw", ["[1, 2]", "{not json", '"text"'])
def test_load_ignores_an_unreadable_file(pc, tmp_path, raw):
    (tmp_path / "cooldowns.json").write_text(raw, encoding="utf-8")
    assert _pool(pc, tmp_path).until == {}


def test_save_replaces_a_file_that_is_not_a_dict(pc, tmp_path):
    path = tmp_path / "cooldowns.json"
    pool = _pool(pc, tmp_path, strategy="fill-first")
    path.write_text("[1, 2]", encoding="utf-8")
    pool.keys[0].client.plan = [ProviderError("quota", "hourly")]
    assert pool.chat("m", []) == f"{KEYS[1]}:ok"
    assert list(json.loads(path.read_text(encoding="utf-8"))) == ["gemini"]


def test_save_keeps_other_providers_and_only_long_quota_waits(pc, tmp_path):
    path = tmp_path / "cooldowns.json"
    path.write_text(json.dumps({"groq": {"abc|x": time.time() + 9999}}), encoding="utf-8")
    pool = _pool(pc, tmp_path, strategy="fill-first")
    pool.keys[0].client.plan = [ProviderError("rate_limit", "slow down", retry_after=30)]
    pool.chat("n", [])  # a rate limit is not written to disk
    pool.keys[0].client.plan = [ProviderError("quota", "hourly")]
    pool.chat("m", [])
    data = json.loads(path.read_text(encoding="utf-8"))
    assert "abc|x" in data["groq"]
    assert list(data["gemini"]) == [f"{fingerprint(KEYS[0])}|m"]


def test_save_survives_a_folder_it_cannot_write(pc, tmp_path):
    blocker = tmp_path / "file"
    blocker.write_text("x", encoding="utf-8")
    pool = KeyPool(pc, Fake, strategy="fill-first", path=blocker / "sub" / "cooldowns.json")
    pool.keys[0].client.plan = [ProviderError("quota", "hourly")]
    assert pool.chat("m", []) == f"{KEYS[1]}:ok"
    assert pool.kind[(fingerprint(KEYS[0]), "m")] == "quota"


# ---------- every key off ----------

def test_all_keys_revoked_is_an_auth_error(pc, tmp_path):
    pool = _pool(pc, tmp_path)
    for ks in pool.keys:
        ks.client.plan = [ProviderError("auth", "bad key")]
    with pytest.raises(ProviderError) as e:
        pool.chat("m", [])
    assert e.value.kind == "auth"
    with pytest.raises(ProviderError, match="all keys are invalid") as e:
        pool.chat("m", [])
    assert e.value.kind == "auth"


def test_all_keys_waiting_on_a_daily_quota(pc, tmp_path):
    pool = _pool(pc, tmp_path)
    now = time.monotonic()
    for ks in pool.keys:
        pool.until[(ks.fp, "m")] = now + 5 * 3600
        pool.kind[(ks.fp, "m")] = "quota"
    with pytest.raises(ProviderError, match="all 2 keys are waiting") as e:
        pool.chat("m", [])
    assert e.value.kind == "quota" and e.value.daily is True and e.value.retry_after > 3600


def test_a_wildcard_wait_covers_every_model(pc, tmp_path):
    pool = _pool(pc, tmp_path, strategy="fill-first")
    pool.until[(pool.keys[0].fp, "*")] = time.monotonic() + 60
    assert [k.key for k in pool.order("any")] == [KEYS[1]]


def test_unknown_strategy_falls_back_to_round_robin(pc, tmp_path):
    assert _pool(pc, tmp_path, strategy="random").strategy == "round-robin"


# ---------- streaming ----------

def test_stream_moves_to_the_next_key_before_any_text(pc, tmp_path):
    pool = _pool(pc, tmp_path, strategy="fill-first")
    pool.keys[0].client.plan = [ProviderError("rate_limit", "429", retry_after=5)]
    seen = []
    assert pool.chat_stream("m", [], seen.append) == f"{KEYS[1]}:ok"
    assert seen == [f"{KEYS[1]}:ok"]
    assert pool.keys[0].errors == 1 and pool.keys[1].uses == 1


def test_stream_keeps_the_key_once_text_was_shown(pc, tmp_path):
    pool = _pool(pc, tmp_path, strategy="fill-first")
    pool.keys[0].client.plan = [("Hel", ProviderError("rate_limit", "429 mid stream"))]
    seen = []
    with pytest.raises(ProviderError, match="mid stream"):
        pool.chat_stream("m", [], seen.append)
    assert seen == ["Hel"]
    assert pool.keys[0].errors == 0  # the router handles it; the key is not penalised


def test_a_non_rotating_error_is_raised_at_once(pc, tmp_path):
    pool = _pool(pc, tmp_path, strategy="fill-first")
    pool.keys[0].client.plan = [ProviderError("bad_request", "too long")]
    with pytest.raises(ProviderError, match="too long"):
        pool.chat("m", [])
    assert pool.keys[1].client.plan == [] and pool.keys[1].uses == 0


# ---------- model list, close, status ----------

def test_list_models_uses_its_own_cooldown_slot(pc, tmp_path):
    pool = _pool(pc, tmp_path, strategy="fill-first")
    pool.keys[0].client.plan = [ProviderError("rate_limit", "429")]
    assert pool.list_models() == f"{KEYS[1]}:ok"
    assert (pool.keys[0].fp, "*models*") in pool.until
    assert [k.key for k in pool.order("chat-model")] == KEYS


def test_close_closes_every_client_and_ignores_errors(pc, tmp_path):
    pool = _pool(pc, tmp_path)

    def boom():
        raise RuntimeError("already closed")
    pool.keys[0].client.close = boom
    pool.keys[1].client.close = "not callable"
    pool.close()  # no error

    pool2 = _pool(pc, tmp_path)
    pool2.close()
    assert [ks.client.closed for ks in pool2.keys] == [1, 1]


def test_status_never_shows_a_whole_key(pc, tmp_path):
    pool = _pool(pc, tmp_path, strategy="fill-first")
    pool.keys[0].client.plan = [ProviderError("rate_limit", "429", retry_after=120)]
    pool.chat("m", [])
    pool.keys[1].dead = "revoked"
    rows = pool.status()
    assert [r["state"] for r in rows] == ["waiting", "off"]
    assert rows[0]["waiting"].keys() == {"m"} and 100 < rows[0]["waiting"]["m"] <= 120
    assert rows[1]["error"] == "revoked" and rows[0]["uses"] == 0 and rows[1]["uses"] == 1
    text = json.dumps(rows)
    assert KEYS[0] not in text and KEYS[1] not in text


# ---------- factory ----------

def test_client_for_one_key_is_a_plain_client(monkeypatch):
    monkeypatch.setenv("ONE_TEST_KEY", "only-key-123456")
    pc = ProviderConfig(name="groq", base_url="https://x", api_key_env="ONE_TEST_KEY")
    c = client_for(pc, Fake)
    assert isinstance(c, Fake) and not is_pool(c) and c.key == "only-key-123456"


def test_client_for_several_keys_is_a_pool(pc, monkeypatch, tmp_path):
    monkeypatch.setattr(keypool, "alice_home", lambda: tmp_path)
    c = client_for(pc, Fake, "fill-first")
    assert is_pool(c) and c.strategy == "fill-first" and c.path == tmp_path / "key-cooldowns.json"


def test_the_router_hears_when_the_soonest_key_opens_not_the_last_error(pc, tmp_path):
    pool = _pool(pc, tmp_path, strategy="fill-first")
    pool.keys[0].client.plan = [ProviderError("rate_limit", "slow down", 429, retry_after=20)]
    pool.keys[1].client.plan = [ProviderError("quota", "used up", 429, retry_after=5 * 3600)]
    with pytest.raises(ProviderError) as e:
        pool.chat("m", [])
    assert e.value.kind == "rate_limit" and e.value.retry_after <= 20 and not e.value.daily


def test_a_revoked_key_does_not_sign_out_a_pool_with_a_waiting_key(pc, tmp_path):
    pool = _pool(pc, tmp_path, strategy="fill-first")
    pool.until[(pool.keys[0].fp, "m")] = time.monotonic() + 30
    pool.kind[(pool.keys[0].fp, "m")] = "rate_limit"
    pool.keys[1].client.plan = [ProviderError("auth", "revoked", 401)]
    with pytest.raises(ProviderError) as e:
        pool.chat("m", [])
    assert e.value.kind == "rate_limit" and e.value.retry_after <= 30
