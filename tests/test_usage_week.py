"""Settings → Usage shows today or the last seven days (#1158, item 40): usage.json keeps a row per model per day, and
the week is those rows added up, model by model, with a line per day for the bars."""

from __future__ import annotations

import json
from datetime import date, timedelta

import httpx
import pytest

from alice.app.server import AppServer, AppState
from alice.providers.router import UsageTracker
from tests.conftest import FakeProvider, make_config


def day(n: int) -> str:
    return (date.today() - timedelta(days=n)).isoformat()


def tracker(tmp_path, data):
    p = tmp_path / "usage.json"
    p.write_text(json.dumps(data), encoding="utf-8")
    return UsageTracker(p)


ROW = {"requests": 2, "errors": 1, "prompt_tokens": 100, "completion_tokens": 10, "cached_tokens": 40}


def test_the_week_adds_up_the_last_seven_days_model_by_model(tmp_path):
    t = tracker(tmp_path, {day(0): {"a:m": ROW}, day(3): {"a:m": ROW, "b:n": {"requests": 5, "errors": 0}},
                           day(6): {"b:n": {"requests": 1, "errors": 0, "prompt_tokens": 7}},
                           day(7): {"a:m": {"requests": 100, "errors": 0}}})  # eight days ago: outside the week
    week = t.period(7)
    assert week["a:m"] == {"requests": 4, "errors": 2, "prompt_tokens": 200, "completion_tokens": 20, "cached_tokens": 80}
    assert week["b:n"] == {"requests": 6, "errors": 0, "prompt_tokens": 7}
    assert t.period(1) == t.today() == {"a:m": ROW}


def test_each_day_of_the_week_has_its_totals_oldest_first(tmp_path):
    t = tracker(tmp_path, {day(0): {"a:m": ROW, "b:n": {"requests": 3, "errors": 0}}, day(2): {"a:m": ROW}})
    days = t.days(7)
    assert [d["day"] for d in days] == [day(n) for n in range(6, -1, -1)]
    assert days[-1] == {"day": day(0), "requests": 5, "errors": 1, "prompt_tokens": 100, "completion_tokens": 10}
    assert days[-3]["requests"] == 2 and days[0]["requests"] == 0


def test_a_hand_broken_file_counts_what_it_can(tmp_path):
    t = tracker(tmp_path, {day(0): {"a:m": {"requests": "x", "errors": None, "prompt_tokens": 5}, "b:n": "junk"},
                           day(1): ["not", "a", "day"], "note": 3})
    assert t.period(7) == {"a:m": {"requests": 0, "errors": 0, "prompt_tokens": 5}}
    assert t.days(2)[-1]["prompt_tokens"] == 5


@pytest.fixture
def client(workdir):
    cfg = make_config({"brain": ["a:m"], "fast": ["a:m"], "vision": ["a:m"]})
    prov = FakeProvider("a", lambda *a, **k: "ok")
    state = AppState(cfg, workdir, "auto", provider_factory=lambda pc: prov)
    srv = AppServer(state, owns_state=False).start()
    c = httpx.Client(base_url=srv.url.split("/?")[0], headers={"X-Alice-Token": state.token}, timeout=10)
    state.router.usage.data = {day(0): {"a:m": ROW}, day(1): {"a:m": ROW}}
    yield c
    c.close()
    srv.stop()
    state.shutdown()


def test_the_endpoint_sends_today_the_week_and_the_days(client):
    d = client.get("/api/usage").json()
    assert d["today"] == {"a:m": ROW}
    assert d["week"]["a:m"]["requests"] == 4 and len(d["days"]) == 7 and d["days"][-2]["requests"] == 2
