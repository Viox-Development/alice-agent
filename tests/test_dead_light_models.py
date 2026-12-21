"""Dead or resting models no longer stall a routed turn (#1549).

A one-word Live question took 82 s: the light chain waited on a slow model, then asked a model that NVIDIA had already
retired (410 "end of life"), because the routing chain counted as hand-picked and its models were tried even while
known to be gone or resting. A fresh start also asked the retired model again."""

from __future__ import annotations

import json
import time

import pytest

from alice.providers.openai_compat import ProviderError, classify_error
from alice.providers.router import AUTOMATIC_ROLES, GONE_SECONDS, AllProvidersFailed, Router
from tests.conftest import FakeProvider, make_config

END_OF_LIFE = '{"error": {"message": "Model nvidia/nemotron-3-super-120b-a12b reached its end of life on 2026-10-03"}}'


def _router(tmp_path, providers, roles=None, **kw) -> Router:
    cfg = make_config(roles or {"brain": ["a:m", "b:m"]})
    return Router(cfg, provider_factory=lambda pc: providers[pc.name], sleep=lambda s: None,
                  usage_path=tmp_path / "usage.json", **kw)


def _ask(r: Router, role: str):
    return r.chat(role, [{"role": "user", "content": "naber"}])


@pytest.mark.parametrize("role", AUTOMATIC_ROLES)
def test_a_gone_model_is_skipped_in_a_routed_chain(tmp_path, role):
    a, b = FakeProvider("a", []), FakeProvider("b", ["selam", "selam"])
    r = _router(tmp_path, {"a": a, "b": b})
    r.role_overrides[role] = ["a:m", "b:m"]  # how the agent and the voice think install their chain
    r.dead_models.add("a:m")
    assert _ask(r, role).text == "selam"
    assert a.calls == []  # it used to be asked again because the chain counted as hand-picked


@pytest.mark.parametrize("role", AUTOMATIC_ROLES)
def test_a_resting_model_is_skipped_in_a_routed_chain(tmp_path, role):
    a, b = FakeProvider("a", []), FakeProvider("b", ["selam"])
    r = _router(tmp_path, {"a": a, "b": b})
    r.role_overrides[role] = ["a:m", "b:m"]
    r.cooldown_until["a:m"], r.cooldown_kind["a:m"] = time.monotonic() + 600, "network"
    assert _ask(r, role).text == "selam" and a.calls == []


def test_a_routed_chain_of_resting_models_still_answers(tmp_path):
    """Skipping resting models must not fail a turn that the old behaviour would have answered."""
    a, b = FakeProvider("a", ["selam"]), FakeProvider("b", [])
    r = _router(tmp_path, {"a": a, "b": b})
    r.role_overrides["route-light"] = ["a:m", "b:m"]
    for ref in ("a:m", "b:m"):
        r.cooldown_until[ref], r.cooldown_kind[ref] = time.monotonic() + 600, "network"
    assert _ask(r, "route-light").text == "selam"


def test_a_routed_chain_of_gone_models_fails_without_asking_them(tmp_path):
    a, b = FakeProvider("a", []), FakeProvider("b", [])
    r = _router(tmp_path, {"a": a, "b": b})
    r.role_overrides["route-light"] = ["a:m", "b:m"]
    r.dead_models.update({"a:m", "b:m"})
    with pytest.raises(AllProvidersFailed):
        _ask(r, "route-light")
    assert a.calls == [] and b.calls == []


def test_a_model_picked_by_hand_is_still_tried_while_resting(tmp_path):
    a = FakeProvider("a", ["ok"])
    r = _router(tmp_path, {"a": a, "b": FakeProvider("b", [])})
    r.role_overrides["brain"] = ["a:m"]
    r.cooldown_until["a:m"], r.cooldown_kind["a:m"] = time.monotonic() + 600, "network"
    assert _ask(r, "brain").text == "ok"


def test_end_of_life_is_remembered_across_a_restart(tmp_path):
    err = classify_error(410, END_OF_LIFE, {})
    assert err.kind == "not_found"
    a, b = FakeProvider("a", [err]), FakeProvider("b", ["selam", "selam"])
    r = _router(tmp_path, {"a": a, "b": b})
    assert _ask(r, "brain").text == "selam" and len(a.calls) == 1
    saved = json.loads((tmp_path / "cooldowns.json").read_text(encoding="utf-8"))
    assert saved["a:m"]["kind"] == "gone"
    assert saved["a:m"]["until"] == pytest.approx(time.time() + GONE_SECONDS, abs=60)

    a2 = FakeProvider("a", [])
    fresh = _router(tmp_path, {"a": a2, "b": FakeProvider("b", ["selam"])})
    assert "a:m" in fresh.dead_models
    assert _ask(fresh, "brain").text == "selam" and a2.calls == []  # not asked again after the restart


def test_end_of_life_text_without_410_is_remembered(tmp_path):
    a = FakeProvider("a", [ProviderError("not_found", "model was decommissioned", 404)])
    r = _router(tmp_path, {"a": a, "b": FakeProvider("b", ["ok"])})
    _ask(r, "brain")
    assert r.cooldown_kind["a:m"] == "gone"


def test_a_plain_404_is_closed_for_the_session_only(tmp_path):
    a = FakeProvider("a", [ProviderError("not_found", "model not found", 404)])
    r = _router(tmp_path, {"a": a, "b": FakeProvider("b", ["ok"])})
    _ask(r, "brain")
    assert "a:m" in r.dead_models and "a:m" not in r.cooldown_kind
    assert not (tmp_path / "cooldowns.json").exists()


def test_a_gone_entry_that_ran_out_is_forgotten(tmp_path):
    (tmp_path / "cooldowns.json").write_text(json.dumps({"a:m": {"until": time.time() - 5, "kind": "gone"}}),
                                             encoding="utf-8")
    r = _router(tmp_path, {"a": FakeProvider("a", ["ok"]), "b": FakeProvider("b", [])})
    assert "a:m" not in r.dead_models and _ask(r, "brain").text == "ok"


def test_quota_and_gone_entries_are_saved_side_by_side(tmp_path):
    r = _router(tmp_path, {"a": FakeProvider("a", []), "b": FakeProvider("b", [])})
    now = time.monotonic()
    r.cooldown_until.update({"a:m": now + 3600, "b:m": now + 3600})
    r.cooldown_kind.update({"a:m": "quota", "b:m": "gone"})
    r._save_cooldowns()
    saved = json.loads((tmp_path / "cooldowns.json").read_text(encoding="utf-8"))
    assert isinstance(saved["a:m"], int) and saved["b:m"]["kind"] == "gone"
    again = _router(tmp_path, {"a": FakeProvider("a", []), "b": FakeProvider("b", [])})
    assert again.cooldown_kind == {"a:m": "quota", "b:m": "gone"} and again.dead_models == {"b:m"}


def test_unknown_kind_in_an_object_entry_is_read_as_a_quota_wait(tmp_path):
    (tmp_path / "cooldowns.json").write_text(json.dumps({"a:m": {"until": time.time() + 3600, "kind": "odd"}}),
                                             encoding="utf-8")
    r = _router(tmp_path, {"a": FakeProvider("a", []), "b": FakeProvider("b", [])})
    assert r.cooldown_kind["a:m"] == "quota" and "a:m" not in r.dead_models
