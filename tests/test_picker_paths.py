"""picker: the model order by task domain, on the paths the main picker test doesn't take."""

from __future__ import annotations

import pytest

from alice.providers import picker, ranking


class FakeRouter:
    """Just the router surface the picker reads."""

    def __init__(self, chains=None, *, available=None, ctx=None, cache=None, providers=None, **extra):
        self.chains = chains or {}
        self._available = available or {}
        self._ctx = ctx or {}
        if cache is not None:
            self.auto_cache = {"results": cache}
        if providers is not None:
            self.providers_cfg = providers
        for k, v in extra.items():
            setattr(self, k, v)

    def chain(self, role):
        return list(self.chains[role])  # KeyError for a role that isn't set up, like the real router

    def available(self, ref):
        got = self._available.get(ref, (True, ""))
        if isinstance(got, Exception):
            raise got
        return got

    def context_limit(self, ref):
        got = self._ctx.get(ref, 200_000)
        if isinstance(got, Exception):
            raise got
        return got


class VisionCfg:
    def __init__(self, models, boom=False):
        self.models, self.boom = set(models), boom

    def supports_vision(self, model):
        if self.boom:
            raise RuntimeError("bad config")
        return model in self.models


@pytest.fixture
def table(monkeypatch):
    """A measurement table we control: refs in it get that quality, others 0."""
    scores: dict[str, int] = {}
    monkeypatch.setattr(ranking, "quality", lambda ref: scores.get(ref, 0))
    monkeypatch.setattr(ranking, "_table_offset", lambda: 0)
    monkeypatch.setattr(ranking, "excluded", lambda ref: False)
    return scores


# ------------------------------------------------------------------------------------ classify
def test_one_light_word_loses_to_code_or_design():
    assert picker.classify("format the api endpoint") == "code"
    assert picker.classify("format the css") == "design"


def test_a_light_word_on_a_tie_goes_to_design():
    assert picker.classify("typo in css and the api") == "design"


def test_two_light_words_stay_light():
    assert picker.classify("rename and format the api") == "light"


def test_none_text_is_code():
    assert picker.classify(None) == "code"  # type: ignore[arg-type]


# -------------------------------------------------------------------------- quality and bonus
def test_base_quality_reads_the_paid_family():
    assert picker.base_quality("openai:GPT-5-mini") == 88
    assert picker.base_quality("anthropic:claude-opus-5") == 99
    assert picker.base_quality("x:unknown-model") == 0


def test_quality_prefers_the_measurement_table(table):
    table["p:glm-5"] = 70
    assert picker.quality("p:glm-5") == 70


def test_quality_falls_back_to_the_paid_estimate_with_the_offset(table, monkeypatch):
    assert picker.quality("openai:gpt-5") == 97
    monkeypatch.setattr(ranking, "_table_offset", lambda: -10)
    assert picker.quality("openai:gpt-5") == 87
    monkeypatch.setattr(ranking, "_table_offset", lambda: 50)
    assert picker.quality("openai:gpt-5") == 100
    monkeypatch.setattr(ranking, "_table_offset", lambda: -200)
    assert picker.quality("openai:gpt-5") == 1


def test_quality_of_an_unknown_model_is_zero(table):
    assert picker.quality("x:mystery") == 0


def test_bonus_takes_the_first_matching_family():
    assert picker.bonus("p:gemini-2.5-flash-lite", "light") == 6  # flash-lite comes before gemini
    assert picker.bonus("p:gemini-2.5-flash", "light") == 4
    assert picker.bonus("p:claude-sonnet", "light") == 0
    assert picker.bonus("p:mystery", "code") == 0


# ---------------------------------------------------------------------------------------- pool
def test_pool_skips_missing_roles_and_reads_the_auto_cache(table):
    r = FakeRouter({"brain": ["p:a"]}, cache={"p:b": {"ok": True}, "p:c": {"ever_ok": True}, "p:d": {"ok": False},
                                               "p:e": "junk"})
    assert picker.pool(r) == ["p:a", "p:b", "p:c"]


def test_pool_drops_duplicates_and_random_routers(table):
    r = FakeRouter({"brain": ["p:a", ranking.RANDOM_ROUTERS[0]], "fast": ["p:a"], "vision": ["p:a"]})
    assert picker.pool(r) == ["p:a"]


def test_pool_drops_no_tools_excluded_and_manual_only(table, monkeypatch):
    monkeypatch.setattr(ranking, "excluded", lambda ref: ref == "p:old")
    r = FakeRouter({"brain": ["p:a", "p:nt", "p:old", "p:top"]}, no_tools={"p:nt"}, manual_only=lambda ref: ref == "p:top")
    assert picker.pool(r) == ["p:a"]


def test_pool_ignores_a_manual_only_that_is_not_callable(table):
    r = FakeRouter({"brain": ["p:a"]}, manual_only={"p:a"})
    assert picker.pool(r) == ["p:a"]


def test_pool_skips_a_provider_that_raises(table):
    r = FakeRouter({"brain": ["p:a", "q:b"]}, available={"q:b": KeyError("q")})
    assert picker.pool(r) == ["p:a"]


def test_pool_keeps_a_cooling_model_but_drops_an_unusable_one(table):
    r = FakeRouter({"brain": ["p:cool", "p:old", "p:nokey"]},
                   available={"p:cool": (False, "cooling down (30 s)"), "p:old": (False, "soğumada (5 sn)"),
                              "p:nokey": (False, "no API key")})
    assert picker.pool(r) == ["p:cool", "p:old"]


# --------------------------------------------------------------------------------------- score
def test_score_of_an_unknown_model_starts_at_sixty(table):
    assert picker.score(FakeRouter(), "p:mystery", "code") == 60


def test_score_pushes_back_a_narrow_context_but_not_for_light_work(table):
    r = FakeRouter(ctx={"p:small": 8_000})
    assert picker.score(r, "p:small", "code") == 35
    assert picker.score(r, "p:small", "light") == 60


def test_score_treats_a_failing_context_limit_as_enough(table):
    r = FakeRouter(ctx={"p:x": RuntimeError("no info")})
    assert picker.score(r, "p:x", "code") == 60


def test_light_work_is_slowed_by_measured_latency_up_to_twenty(table):
    r = FakeRouter(cache={"p:slow": {"latency": 2.5}, "p:snail": {"latency": 40}, "p:none": {"latency": None}})
    assert picker.score(r, "p:slow", "light") == 52.5
    assert picker.score(r, "p:snail", "light") == 40
    assert picker.score(r, "p:none", "light") == 60
    assert picker.score(FakeRouter(), "p:slow", "light") == 60  # no cache at all


# ----------------------------------------------------------------------------------- chain_for
def test_chain_for_vision_keeps_only_vision_models(table):
    table.update({"p:see": 80, "p:blind": 95})
    r = FakeRouter({"brain": ["p:blind", "p:see"]}, providers={"p": VisionCfg({"see"})})
    assert picker.chain_for(r, "vision") == ["p:see", "p:blind"]  # p:blind only comes back from the fallback chain


def test_chain_for_vision_honours_no_vision(table):
    r = FakeRouter({"brain": ["p:see"]}, providers={"p": VisionCfg({"see"})}, no_vision={"p:see"})
    assert picker.chain_for(r, "vision", fallback="none") == []


def test_chain_for_vision_survives_a_bad_provider_config(table):
    r = FakeRouter({"brain": ["p:see", "q:x"]}, providers={"p": VisionCfg({"see"}, boom=True)})
    assert picker.chain_for(r, "vision", fallback="none") == []


def test_vision_needs_a_configured_provider():
    assert picker._vision(FakeRouter(), "p:see") is False
    assert picker._vision(FakeRouter(providers={"p": VisionCfg({"see"})}), "nocolon") is False


def test_chain_for_passes_main_work_through_strong_enough(table):
    table.update({"p:big": 90, "p:tiny": 50})
    seen: list[list[str]] = []

    def strong(refs):
        seen.append(list(refs))
        return [r for r in refs if r != "p:tiny"]

    r = FakeRouter({"brain": ["p:tiny", "p:big"]}, strong_enough=strong)
    assert picker.chain_for(r, "code", fallback="none") == ["p:big"]
    assert picker.chain_for(r, "light", fallback="none") == ["p:big", "p:tiny"]  # light work skips it
    assert seen == [["p:big", "p:tiny"]]


def test_chain_for_without_the_fallback_role(table):
    table.update({"p:a": 90})
    assert picker.chain_for(FakeRouter({"fast": ["p:a"]}), "code") == ["p:a"]


# ------------------------------------------------------------------------- pick, explain, table
def test_pick_uses_the_fast_chain_for_light_work(table):
    table.update({"p:big": 90, "p:quick": 50})
    r = FakeRouter({"brain": ["p:big"], "fast": ["p:quick"]})
    domain, order = picker.pick(r, "rename and format these files")
    assert domain == "light" and order == ["p:big", "p:quick"]
    domain, order = picker.pick(r, "debug the backend", fallback="fast")
    assert domain == "code" and order[-1] == "p:quick"


def test_explain_keeps_an_unknown_domain_and_a_bare_ref():
    assert picker.explain("glm-5", "other") == "other · glm-5"
    assert picker.explain("p:a/b/c", "light") == "simple job · c"


def test_table_has_every_domain_with_the_top_three(table):
    table.update({f"p:m{i}": 90 - i for i in range(5)})
    r = FakeRouter({"brain": [f"p:m{i}" for i in range(5)]}, providers={"p": VisionCfg({"m4"})})
    rows = picker.table(r)
    assert [row["domain"] for row in rows] == list(picker.DOMAINS)
    assert rows[0]["label"] == "design" and rows[4]["label"] == "simple job"
    assert rows[1]["models"] == ["p:m0", "p:m1", "p:m2"]
    assert rows[5]["models"][0] == "p:m4"
