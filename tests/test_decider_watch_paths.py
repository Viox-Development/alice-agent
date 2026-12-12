"""Edge paths of alice/decider.py and alice/health/watch.py that the older tests do not reach."""

from __future__ import annotations

import json
import os
import sqlite3
import time
from types import SimpleNamespace

import httpx
import pytest

from alice import decider as dmod
from alice.core.store import Store
from alice.decider import (
    Box,
    Choice,
    Decider,
    DeciderError,
    JevEngine,
    LLMEngine,
    Noul,
    Score,
    extract_json,
    image_check,
)
from alice.health import watch
from alice.providers.router import AllProvidersFailed
from tests.conftest import make_config


# ----------------------------------------------------------------------- helpers
def jev(handler, images: bool = False) -> JevEngine:
    client = httpx.Client(transport=httpx.MockTransport(handler))
    return JevEngine("https://jev.test/v1", "jev-latest", "k", client=client, images=images)


def answers(payload: dict) -> JevEngine:
    return jev(lambda req: httpx.Response(200, json={"answers": payload}))


class FakeRouter:
    def __init__(self, *texts: object):
        self.texts = list(texts)
        self.calls: list[dict] = []

    def chat(self, role, msgs, **kw):
        self.calls.append({"role": role, "msgs": msgs, **kw})
        item = self.texts.pop(0)
        if isinstance(item, Exception):
            raise item
        return SimpleNamespace(text=item, provider="p", model="m")


YN = {"q": Noul("?")}
AB = {"q": Choice("?", {"a": "A", "b": "B"})}


# --------------------------------------------------------------------- JevEngine
def test_jev_close_closes_its_client():
    eng = answers({})
    eng.close()
    assert eng._client.is_closed


def test_jev_network_error_is_a_decider_error():
    def boom(req):
        raise httpx.ConnectError("down")

    with pytest.raises(DeciderError, match="network error"):
        jev(boom).decide("s", YN)


def test_jev_images_off_refuses_box_questions():
    with pytest.raises(DeciderError, match="images are off") as e:
        answers({}).decide("s", {"w": Box("where")})
    assert e.value.cooldown == 0.0


def test_jev_server_error_has_short_cooldown():
    with pytest.raises(DeciderError) as e:
        jev(lambda req: httpx.Response(500, text="oops")).decide("s", YN)
    assert e.value.cooldown == 60.0


def test_jev_sends_noul_criteria_and_box_and_assets():
    seen = {}

    def handler(req):
        seen["headers"] = dict(req.headers)
        seen["body"] = json.loads(req.content)
        return httpx.Response(200, json={"answers": {
            "yes": {"value": 0.7},
            "where": {"box": {"left": -1, "top": 0.1, "right": 0.5, "bottom": 2}, "confidence": 0.9},
        }})

    png = b"\x89PNG\r\n\x1a\n" + b"0" * 8
    d = jev(handler, images=True).decide("look at img1", {
        "yes": Noul("is it there", criteria={"true": "visible", "false": "hidden"}),
        "where": Box("the thing"),
    }, images={"img1": png})
    q = seen["body"]["questions"]
    assert q["yes"]["criteria"] == {"true": "visible", "false": "hidden"}
    assert q["where"] == {"type": "box", "instructions": "the thing"}
    assert seen["body"]["assets"]["img1"]["format"] == "png"
    assert seen["headers"][dmod.IMAGES_HEADER.lower()] == "true"
    assert d["where"].value == {"left": 0.0, "top": 0.1, "right": 0.5, "bottom": 1.0}
    assert d["where"].confidence == 0.9


def test_jev_missing_answer():
    with pytest.raises(DeciderError, match="missing"):
        answers({}).decide("s", YN)


def test_jev_bad_box_answer():
    eng = jev(lambda req: httpx.Response(200, json={"answers": {"w": {"box": {"left": 0}}}}), images=True)
    with pytest.raises(DeciderError, match="box"):
        eng.decide("s", {"w": Box("where")})


def test_jev_box_without_confidence():
    eng = jev(lambda req: httpx.Response(200, json={"answers": {"w": {
        "box": {"left": 0, "top": 0, "right": 1, "bottom": 1}, "confidence": "high"}}}), images=True)
    assert eng.decide("s", {"w": Box("where")})["w"].confidence == 0.0


@pytest.mark.parametrize("raw, p", [(0.25, 0.25), (1, 1.0), ({"probability": 0.4}, 0.4),
                                    ({"answer": "0.6"}, 0.6), ("0.83", 0.83), ({"noul": 1.5}, 1.0),
                                    (-0.2, 0.0)])
def test_jev_noul_shapes(raw, p):
    a = answers({"q": raw}).decide("s", YN)["q"]
    assert a.value == pytest.approx(p)
    assert a.probabilities["yes"] == pytest.approx(p)


@pytest.mark.parametrize("raw", [{"confidence": 0.9}, "yes", [0.5], "nan"])
def test_jev_noul_unparseable_is_a_decider_error(raw):
    # A dict with none of the known keys raised StopIteration, and a string was searched as a substring.
    with pytest.raises(DeciderError, match="noul"):
        answers({"q": raw}).decide("s", YN)


def test_jev_choice_from_plain_string_and_label_key():
    assert answers({"q": "b"}).decide("s", AB)["q"].value == "b"
    a = answers({"q": {"label": "a", "confidence": 0.7}}).decide("s", AB)["q"]
    assert (a.value, a.confidence) == ("a", 0.7)


def test_jev_choice_unparseable():
    with pytest.raises(DeciderError, match="could not parse"):
        answers({"q": {"choice": ["a"]}}).decide("s", AB)


def test_jev_score_from_label_without_probs():
    a = answers({"q": {"choice": "4"}}).decide("s", {"q": Score("?", {1: "low", 4: "high"})})["q"]
    assert a.type == "score" and a.value == 4.0


def test_jev_answers_at_top_level():
    eng = jev(lambda req: httpx.Response(200, json={"q": 0.3}))
    assert eng.decide("s", YN)["q"].value == pytest.approx(0.3)


# --------------------------------------------------------------------- LLMEngine
def test_llm_refuses_images():
    with pytest.raises(DeciderError, match="not supported"):
        LLMEngine(FakeRouter()).decide("s", YN, images={"x": b"1"})


def test_llm_prompt_has_state_json_levels_and_noul_criteria():
    router = FakeRouter('{"s": {"score": 3, "confidence": 0.9}, "n": {"yes_probability": true}}')
    d = LLMEngine(router).decide({"screen": "x"}, {
        "s": Score("how bad", {3: "bad", 1: "fine"}),
        "n": Noul("is it on", criteria={"true": "lit"}),
    })
    user = router.calls[0]["msgs"][1]["content"]
    assert '"screen": "x"' in user
    assert user.index("1: fine") < user.index("3: bad")
    assert "true: lit" in user
    assert d["s"].value == 3.0 and d["s"].confidence == 0.9
    assert d["n"].value == 1.0
    assert d.engine == "llm:fast (p:m)"


def test_llm_retries_without_response_format():
    router = FakeRouter(AllProvidersFailed("fast", ["no json mode"]), '{"q": {"yes_probability": 0.2}}')
    d = LLMEngine(router).decide("s", YN)
    assert "response_format" in router.calls[0] and "response_format" not in router.calls[1]
    assert d["q"].value == pytest.approx(0.2)


def test_llm_non_json_reply():
    with pytest.raises(DeciderError, match="JSON"):
        LLMEngine(FakeRouter("I think yes")).decide("s", YN)


def test_llm_parse_paths():
    p = LLMEngine._parse
    assert p(Noul("?"), False).value == 0.0
    assert p(Noul("?"), "junk").value == 0.5
    assert p(Noul("?"), {"value": 7}).value == 1.0
    assert p(AB["q"], "B").value == "b"  # case-insensitive match
    assert p(AB["q"], '"a"').value == "a"
    assert p(Score("?", {1: "x"}), 2).value == 2.0
    with pytest.raises(DeciderError, match="score"):
        p(Score("?", {1: "x"}), {"score": "high"})
    with pytest.raises(DeciderError, match="invalid option"):
        p(AB["q"], None)


def test_extract_json_fenced_and_embedded():
    assert extract_json('```json\n{"a": 1}\n```') == {"a": 1}
    assert extract_json('sure: {"a": 2} done') == {"a": 2}
    assert extract_json("text {not json} end") is None
    assert extract_json("nothing") is None


# ------------------------------------------------------------------------- Decider
def test_decider_needs_an_engine():
    with pytest.raises(ValueError):
        Decider([])


def test_choice_needs_two_options():
    with pytest.raises(ValueError, match="2 options"):
        Decider([SimpleNamespace(name="x")]).decide("s", {"q": Choice("?", {"only": "one"})})


def test_from_config_falls_back_to_llm(monkeypatch):
    cfg = make_config({"fast": []})
    cfg.data["decider"]["chain"] = ["jev", "jev-openrouter", "unknown"]
    monkeypatch.delenv("TYPESAFE_API_KEY", raising=False)
    monkeypatch.delenv("OPENROUTER_API_KEY", raising=False)
    d = Decider.from_config(cfg, router=None)
    assert d.names == ["llm:fast"]


def test_from_config_builds_jev_engines(monkeypatch):
    cfg = make_config({"fast": []})
    cfg.data["decider"]["chain"] = ["jev", "jev-openrouter", "llm:smart"]
    monkeypatch.setenv("TYPESAFE_API_KEY", "a")
    monkeypatch.setenv("OPENROUTER_API_KEY", "b")
    d = Decider.from_config(cfg, router=None)
    try:
        assert d.names == ["jev", "jev-openrouter", "llm:smart"]
        assert d.supports_images
    finally:
        d.close()


def test_close_swallows_engine_errors():
    class Bad:
        name = "bad"

        def close(self):
            raise RuntimeError("x")

    Decider([Bad(), SimpleNamespace(name="plain")]).close()


def test_image_cooldown_skips_engine_and_reports():
    calls = []

    class Img:
        name = "img"
        images = True

        def decide(self, state, questions, images=None):
            calls.append(1)
            raise DeciderError("img HTTP 400: no images")

    d = Decider([Img()])
    with pytest.raises(DeciderError, match="HTTP 400"):
        d.decide("s", {"w": Box("where")})
    assert not d.supports_images
    # The image part is cooling down: the engine is skipped, not asked again.
    with pytest.raises(DeciderError, match="TypeSafe key"):
        d.decide("s", {"w": Box("where")})
    assert len(calls) == 1
    assert d._broken.get("img", 0) == 0


def test_no_engine_available_message():
    class Down:
        name = "down"

        def decide(self, state, questions, images=None):
            raise DeciderError("x")

    d = Decider([Down()])
    with pytest.raises(DeciderError):
        d.decide("s", YN)
    with pytest.raises(DeciderError, match="no decision engine available"):
        d.decide("s", YN)


def test_image_check_reports_fail():
    class Img:
        name = "img"
        images = True

        def decide(self, state, questions, images=None):
            raise DeciderError("boom")

    assert image_check(Decider([Img()])) == {"status": "fail", "detail": "img: boom"}


# ----------------------------------------------------------------------- watch.py
def make_db(path, rows):
    con = sqlite3.connect(path)
    con.execute("CREATE TABLE SAMPLE (TIMESTAMP INTEGER, HEART_RATE INTEGER, RAW_STRESS INTEGER, SPO INTEGER, "
                "STRESS_TIME INTEGER)")
    con.execute("CREATE TABLE META (NAME TEXT)")
    con.executemany("INSERT INTO SAMPLE VALUES (?, ?, ?, ?, ?)", rows)
    con.commit()
    con.close()


def test_number():
    assert watch._number("3.5") == 3.5
    assert watch._number(True) is None
    assert watch._number(float("nan")) is None
    assert watch._number(None) is None


def test_match_columns():
    assert watch._match("heart_rate") == "HEART_RATE"
    assert watch._match("RAW_STRESS") == "STRESS"
    assert watch._match("STRESS_TIME") is None
    assert watch._match("spo") == "SPO2"
    assert watch._match("other") is None


def test_import_skips_text_cells_and_keeps_going(tmp_path):
    db = tmp_path / "gb.db"
    # Text in an INTEGER column (SQLite allows it) used to stop the whole import with a TypeError.
    make_db(db, [(1_700_000_000_000, 80, 40, 97, 5), (1_700_000_060, "bad", "x", 98, 6),
                 ("later", 90, 50, 99, 7)])
    with Store(tmp_path / "s.db") as store:
        added = watch.import_gadgetbridge(db, store)
        assert added == {"watch.hr": 1, "watch.stress": 1, "watch.spo2": 2}
        assert store.last("watch.spo2")[0] == pytest.approx(1_700_000_060)
        assert store.series("watch.hr")[0][0] == pytest.approx(1_700_000_000)
    st = json.loads(watch.state_path().read_text(encoding="utf-8"))
    assert st["marks"]["SAMPLE.HEART_RATE"] == 1_700_000_000_000


def test_import_survives_a_corrupt_state(tmp_path):
    db = tmp_path / "gb.db"
    make_db(db, [(1_700_000_000, 80, None, None, None)])
    watch.state_path().parent.mkdir(parents=True, exist_ok=True)
    for bad in ("[1, 2]", '{"marks": [1]}', '{"marks": {"SAMPLE.HEART_RATE": "x"}}'):
        watch.state_path().write_text(bad, encoding="utf-8")
        with Store(tmp_path / f"s{len(bad)}.db") as store:
            assert watch.import_gadgetbridge(db, store) == {"watch.hr": 1}


def test_ingest_edge_cases():
    with Store(":memory:") as store:
        assert watch.ingest(store, ["not", "a", "dict"]) == 0
        n = watch.ingest(store, {"samples": ["x", {"hr": 70, "ts": "soon"}, {"spo2": "97", "ts": 1_700_000_000_000},
                                             {"steps": None, "stress": 200}]})
        assert n == 2
        assert store.last("watch.spo2")[0] == pytest.approx(1_700_000_000)


def test_cadence_verdicts():
    with Store(":memory:") as store:
        assert "too little" in watch.cadence(store)["verdict"]
        now = time.time()
        for i in range(4):
            store.add("watch.hr", 70, ts=now - 3000 + i * 1000)
        out = watch.cadence(store)
        assert out["count"] == 4 and out["median_gap_s"] == pytest.approx(1000)
        assert "sparse" in out["verdict"]


def test_find_export(tmp_path):
    assert watch.find_export("") is None
    assert watch.find_export(str(tmp_path / "missing")) is None
    assert watch.find_export(str(tmp_path)) is None
    old, new = tmp_path / "a.db", tmp_path / "b.sqlite"
    old.write_bytes(b"")
    new.write_bytes(b"")
    os.utime(old, (1, 1))
    assert watch.find_export(str(tmp_path)) == new
    assert watch.find_export(str(old)) == old


def test_watch_monitor_waits_for_a_settled_new_file(tmp_path, monkeypatch):
    db = tmp_path / "gb.db"
    make_db(db, [(1_700_000_000, 80, None, None, None)])
    imported = []
    monkeypatch.setattr(watch, "import_gadgetbridge", lambda path, store: imported.append(path))
    mon = watch.WatchMonitor(store=None, export_path=str(tmp_path / "none"))
    assert mon.collect() == [] and imported == []
    mon.export_path = str(db)
    assert mon.collect() == [] and imported == []  # written less than 10 s ago
    os.utime(db, (time.time() - 60, time.time() - 60))
    assert mon.collect() == [] and imported == [db]
    assert mon.collect() == [] and imported == [db]  # unchanged since the last import
