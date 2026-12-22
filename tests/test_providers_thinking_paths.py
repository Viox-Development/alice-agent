"""Edge paths in alice/providers/thinking.py and picker.py. No test here reaches a real provider."""
from __future__ import annotations

import pytest

from alice.providers import thinking


# ------------------------------------------------------------------ thinking
@pytest.mark.parametrize(("provider", "model", "levels", "kind"), [
    ("groq", "openai/gpt-oss-120b", ["low", "medium", "high", "default"], "graded"),
    ("cliproxy", "kimi-k3", ["off", "high", "default"], thinking.BINARY),
])
def test_levels_for_open_weight_gpt_and_kimi_behind_the_proxy(provider, model, levels, kind):
    assert thinking.legacy_levels(thinking.static_caps(provider, model)) == (levels, kind)


def test_fit_leaves_an_unknown_level_to_the_model():
    assert thinking.fit("turbo", ["off", "high", "default"]) == "default"


@pytest.mark.parametrize(("provider", "model"), [("groq", "llama-3.3-70b"), ("nvidia", "meta/llama-4-maverick"),
                                                 ("mistral", "mistral-large")])
def test_params_add_nothing_for_models_without_a_thinking_switch(provider, model):
    assert thinking.params(provider, model, "high") == {}


# ------------------------------------------------------------------ picker
