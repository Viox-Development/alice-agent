"""Edge paths in alice/providers/thinking.py, ranking.py and picker.py. No test here reaches a real provider."""
from __future__ import annotations

import json
import os
import types

import pytest

from alice.providers import picker, ranking, thinking
from alice.providers.ranking import Probe
from alice.providers.router import Router
from tests.conftest import make_config
from tests.test_ranking import PROVIDERS, pcs


# ------------------------------------------------------------------ thinking
@pytest.mark.parametrize(("provider", "model", "levels", "kind"), [
    ("groq", "openai/gpt-oss-120b", ["low", "medium", "high", "default"], "graded"),
    ("cliproxy", "kimi-k3", ["off", "high", "default"], thinking.BINARY),
])
def test_levels_for_open_weight_gpt_and_kimi_behind_the_proxy(provider, model, levels, kind):
    assert thinking.levels_for(provider, model) == (levels, kind)


def test_fit_leaves_an_unknown_level_to_the_model():
    assert thinking.fit("turbo", ["off", "high", "default"]) == "default"


@pytest.mark.parametrize(("provider", "model"), [("groq", "llama-3.3-70b"), ("nvidia", "meta/llama-4-maverick"),
                                                 ("mistral", "mistral-large")])
def test_params_add_nothing_for_models_without_a_thinking_switch(provider, model):
    assert thinking.params(provider, model, "high") == {}


# ------------------------------------------------------------------ picker
@pytest.mark.parametrize(("text", "domain"), [
    ("rename the api endpoint", "code"),  # one light word loses the tie to code
    ("rename the css", "design"),
    ("rename and format the files", "light"),
])
def test_classify_gives_a_tie_to_the_real_domain_not_the_light_one(text, domain):
    assert picker.classify(text) == domain


# ------------------------------------------------------------------ ranking: quality and candidates
def test_table_quality_is_zero_for_an_excluded_model():
    assert ranking.table_quality(f"n:{ranking.EXCLUDE[0]}-v2") == 0


def test_candidates_remember_the_context_the_catalog_reports(monkeypatch):
    cfg = make_config({"brain": ["auto"]}, PROVIDERS)
    r = Router(cfg, provider_factory=lambda pc: None, auto_cache={})
    catalogs = {"g": [{"id": "gemini-3.8-flash", "context_window": 1048576}]}
    monkeypatch.setattr(ranking, "catalog_models", lambda router, name: catalogs.get(name, []))
    contexts: dict = {}
    refs, errors, _catalog = ranking.candidates(r, contexts=contexts)
    assert "g:gemini-3.8-flash" in refs and errors == {}
    assert contexts == {"g:gemini-3.8-flash": 1048576}


# ------------------------------------------------------------------ ranking: health record
def test_load_health_keeps_only_well_formed_rows():
    ranking.health_path().parent.mkdir(parents=True, exist_ok=True)
    ranking.health_path().write_text(json.dumps({"n:good": {"ok": 3.0}, "n:bad": 7}), encoding="utf-8")
    assert ranking.load_health() == {"n:good": {"ok": 3.0}}


def test_load_health_treats_a_list_as_empty(monkeypatch):
    ranking.health_path().parent.mkdir(parents=True, exist_ok=True)
    ranking.health_path().write_text("[1, 2]", encoding="utf-8")
    assert ranking.load_health() == {}


def test_write_health_cleans_up_when_the_replace_fails(monkeypatch):
    removed: list = []

    def no_replace(src, dst):
        raise PermissionError("locked by the antivirus")

    def unlink(path):
        removed.append(path)
        os.unlink(path)

    monkeypatch.setattr(ranking, "os", types.SimpleNamespace(fdopen=os.fdopen, replace=no_replace, unlink=unlink))
    ranking._write_health('{"n:m": {}}')
    assert len(removed) == 1 and not os.path.exists(removed[0])
    assert not ranking.health_path().exists()


def test_write_health_ignores_a_temp_file_it_cannot_remove(monkeypatch):
    def no_replace(src, dst):
        raise PermissionError("locked")

    def no_unlink(path):
        raise PermissionError("still locked")

    monkeypatch.setattr(ranking, "os", types.SimpleNamespace(fdopen=os.fdopen, replace=no_replace, unlink=no_unlink))
    ranking._write_health("{}")  # nothing raised: the record is rebuilt from the next requests


# ------------------------------------------------------------------ ranking: scores and order
def test_get_reads_a_bad_value_as_zero():
    assert ranking._get({"latency": "slow"}, "latency") == 0.0
    assert ranking._get(types.SimpleNamespace(latency=None), "latency") == 0.0


def test_diversify_lets_another_provider_in_after_two_in_a_row():
    ranked = [Probe("n:a", True, 90), Probe("n:b", True, 89), Probe("n:c", True, 88), Probe("g:d", True, 85)]
    score = {"n:a": 90, "n:b": 89, "n:c": 88, "g:d": 85}
    out = ranking._diversify(ranked, lambda p: score[p.ref])
    assert [p.ref for p in out] == ["n:a", "n:b", "g:d", "n:c"]


def test_diversify_keeps_the_order_when_the_other_provider_is_far_behind():
    ranked = [Probe("n:a", True, 90), Probe("n:b", True, 89), Probe("n:c", True, 88), Probe("g:d", True, 40)]
    score = {"n:a": 90, "n:b": 89, "n:c": 88, "g:d": 40}
    out = ranking._diversify(ranked, lambda p: score[p.ref])
    assert [p.ref for p in out] == ["n:a", "n:b", "n:c", "g:d"]


# ------------------------------------------------------------------ ranking: refresh and rebuild
def test_refresh_still_returns_the_ranking_when_the_cache_cannot_be_written(monkeypatch, tmp_path):
    cfg = make_config({"brain": ["auto"]}, PROVIDERS)
    r = Router(cfg, provider_factory=lambda pc: None, auto_cache={})
    monkeypatch.setattr(ranking, "candidates", lambda router, per_provider=15, contexts=None:
                        (["g:gemini-3.8-flash"], {}, {}))
    monkeypatch.setattr(ranking, "probe", lambda router, ref, specs=None, timeout=45:
                        Probe(ref, True, 93, latency=3, ttft=1, tokens=20, tps=10))
    monkeypatch.setattr(ranking, "_probe_specs", lambda: [])
    folder = tmp_path / "models.json"
    folder.mkdir()  # a folder where the cache file should be: writing fails
    cache = ranking.refresh(r, path=folder)
    assert cache["chains"]["brain"] == ["g:gemini-3.8-flash"]


def test_rebuild_skips_broken_results_and_keeps_an_empty_cache(tmp_path):
    cfg = make_config({"brain": ["auto"]}, PROVIDERS)
    r = Router(cfg, provider_factory=lambda pc: None, auto_cache={})
    path = tmp_path / "models.json"
    cache = {"results": {"n:x": {"ref": "n:x", "latency": 2}}, "chains": {"brain": ["n:x"]}}  # no ok/quality
    path.write_text(json.dumps(cache), encoding="utf-8")
    assert ranking.rebuild(r, path=path) == cache


def test_rebuild_still_reloads_the_router_when_the_cache_cannot_be_written(monkeypatch, tmp_path):
    cfg = make_config({"brain": ["auto"]}, PROVIDERS)
    r = Router(cfg, provider_factory=lambda pc: None, auto_cache={})
    cache = {"results": {"g:gemini-3.8-flash": {"ref": "g:gemini-3.8-flash", "ok": True, "quality": 93,
                                                "latency": 3, "ttft": 1}}}
    monkeypatch.setattr(ranking, "load_cache", lambda path=None: json.loads(json.dumps(cache)))
    reloaded: list = []
    monkeypatch.setattr(r, "reload_auto", reloaded.append)
    folder = tmp_path / "models.json"
    folder.mkdir()
    out = ranking.rebuild(r, path=folder)
    assert out["chains"]["brain"] == ["g:gemini-3.8-flash"] and reloaded == [out]


# ------------------------------------------------------------------ ranking: why a model is left out
@pytest.mark.parametrize(("row", "role", "why"), [
    ({"ref": "g:gemini-3.8-flash", "quality": 50}, "brain", "intelligence below 60"),
    ({"ref": "g:gemini-3.8-flash", "quality": 90, "latency": 30}, "fast", "not good or fast enough"),
])
def test_left_out_explains_a_weak_brain_and_a_slow_fast_model(row, role, why):
    assert ranking.left_out(row, role, pcs()) == why
