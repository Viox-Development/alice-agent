"""picker.classify: how single words weigh."""

from __future__ import annotations

from alice.providers import picker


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


# ---------------------------------------------------------------------------------------- pool
# ----------------------------------------------------------------------------------- chain_for
