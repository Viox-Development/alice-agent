"""Requests share one key pool and run in parallel (subagents, team members), and the settings page reads its status
at the same time. Before the fix the pool's wait table was changed and read without a lock, so a reader could fail
with "dictionary changed size during iteration", and two providers saving key-cooldowns.json at once could wipe
each other's daily-quota waits."""

from __future__ import annotations

import json
import threading
import time

import pytest

from alice.config import ProviderConfig
from alice.providers import keypool
from alice.providers.keypool import KeyPool, fingerprint
from alice.providers.openai_compat import ProviderError


class Fake:
    def __init__(self, pc: ProviderConfig):
        self.key = pc.api_key
        self.plan: list = []

    def chat(self, model, messages, **kw):
        if self.plan:
            raise self.plan.pop(0)
        return f"{self.key}:ok"


def _pc(monkeypatch, name, env):
    monkeypatch.setenv(env, f"{name}-key-one-1111")
    monkeypatch.setenv(f"{env}_2", f"{name}-key-two-2222")
    return ProviderConfig(name=name, base_url="https://x", api_key_env=env)


@pytest.fixture
def pool(monkeypatch, tmp_path):
    return KeyPool(_pc(monkeypatch, "gemini", "PAR_GEM_KEY"), Fake, strategy="fill-first", path=tmp_path / "c.json")


def test_status_while_another_request_adds_a_wait(pool, monkeypatch):
    now = time.monotonic()
    pool.until[(pool.keys[0].fp, "a")] = now + 60
    pool.until[(pool.keys[0].fp, "b")] = now + 60
    real = keypool.fingerprint

    def busy(key):  # stands in for another thread penalising a key while status() reads the table
        pool.until[(real(key), f"m{len(pool.until)}")] = now + 60
        return real(key)

    monkeypatch.setattr(keypool, "fingerprint", busy)
    rows = pool.status()  # before the fix: RuntimeError: dictionary changed size during iteration
    assert rows[0]["state"] == "waiting"


def test_saving_while_another_request_adds_a_wait(pool):
    now = time.monotonic()
    fp = pool.keys[0].fp
    for m in ("a", "b"):
        pool.until[(fp, m)] = now + 7200
        pool.kind[(fp, m)] = "quota"

    class Busy(dict):
        def get(self, k, default=None):  # another thread adds a wait while _save() walks the table
            pool.until[(fp, f"m{len(pool.until)}")] = now + 7200
            return super().get(k, default)

    pool.kind = Busy(pool.kind)
    pool._save()  # before the fix: RuntimeError: dictionary changed size during iteration
    saved = json.loads(pool.path.read_text(encoding="utf-8"))["gemini"]
    assert {f"{fp}|a", f"{fp}|b"} <= set(saved)


def test_two_providers_saving_at_once_keep_both(monkeypatch, tmp_path):
    path = tmp_path / "key-cooldowns.json"
    path.write_text("{}", encoding="utf-8")
    gem = KeyPool(_pc(monkeypatch, "gemini", "PAR_GEM_KEY"), Fake, strategy="fill-first", path=path)
    groq = KeyPool(_pc(monkeypatch, "groq", "PAR_GROQ_KEY"), Fake, strategy="fill-first", path=path)
    reading, go_on = threading.Event(), threading.Event()
    real_loads = json.loads

    class SlowJson:
        dumps = staticmethod(json.dumps)

        @staticmethod
        def loads(s):
            out = real_loads(s)
            if threading.current_thread().name == "gemini-request":
                reading.set()  # gemini has read the file and is about to write it back
                go_on.wait(5)
            return out

    monkeypatch.setattr(keypool, "json", SlowJson)
    gem.keys[0].client.plan = [ProviderError("quota", "hourly")]
    groq.keys[0].client.plan = [ProviderError("quota", "hourly")]
    t1 = threading.Thread(target=gem.chat, args=("m", []), name="gemini-request")
    t1.start()
    assert reading.wait(5)
    t2 = threading.Thread(target=groq.chat, args=("m", []), name="groq-request")
    t2.start()
    t2.join(0.5)  # with the fix groq waits for gemini's save; before it, groq writes now and gemini overwrites it
    go_on.set()
    t1.join(5)
    t2.join(5)
    data = real_loads(path.read_text(encoding="utf-8"))
    assert list(data.get("gemini", {})) == [f"{fingerprint('gemini-key-one-1111')}|m"]
    assert list(data.get("groq", {})) == [f"{fingerprint('groq-key-one-1111')}|m"]
