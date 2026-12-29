"""What ALICE writes for the user is in the user's language, not in Turkish whatever is set (audit of Dec 28)."""

from __future__ import annotations

import json
import re
from pathlib import Path

import pytest

from alice import config, council, design_check, i18n, multistep, quota_watch
from alice.app import tasks_panel
from alice.core import rules, tasks
from alice.voice import live
from tests.test_slash_commands_pages import _function, _run, _src, needs_node

ALICE = Path(config.__file__).parent


@pytest.mark.parametrize("prompt", [multistep.PLANNER, tasks.PROMPT, tasks.FOLLOWUP, rules.PARSE_PROMPT, tasks_panel.PARSE_PROMPT,
                                    live.THINK_PROMPT, design_check.STUDY_PROMPT, design_check.CRITIC_PROMPT])
def test_no_prompt_asks_for_turkish_by_itself(prompt):
    assert "Turkish" not in prompt and "{lang}" in prompt


def test_the_language_is_the_interfaces(monkeypatch):
    monkeypatch.setenv("ALICE_LANG", "en")
    assert i18n.language_name() == "English" and tasks.describe_trigger({"type": "event", "kind": "x"}) == "event: x"
    monkeypatch.setenv("ALICE_LANG", "tr")
    assert i18n.language_name() == "Turkish" and tasks.describe_trigger({"type": "manual"}) == "elle"
    assert "in {language_name()}" in Path(council.__file__).read_text(encoding="utf-8")


def test_the_first_personality_is_about_nobody_in_particular():
    assert "personality" in config.PERSONALITY_TEMPLATE and "kişiliği" in config.PERSONALITY_TEMPLATE_TR
    for text in (config.PERSONALITY_TEMPLATE, config.PERSONALITY_TEMPLATE_TR):
        assert not re.search(r"mommy|sevgili|Eskiden|Unity", text)


@needs_node
@pytest.mark.parametrize("lang", ["en", "tr"])
def test_the_quota_line_is_short_in_both_languages(lang, monkeypatch, tmp_path):
    monkeypatch.setenv("ALICE_LANG", lang)
    acc = {"provider": "c", "provider_name": "Claude (Pro / Max)", "email": "a@b.example"}
    other = {"provider": "c", "ready": True, "email": "o@b.example"}
    text = quota_watch.QuotaWatch._message(acc, {"label": "5h", "reset": 1_800_000_000}, 100, [acc, other])
    table = i18n.catalog(lang)
    out = _run(tmp_path, "", f"""
      const T = {json.dumps(table, ensure_ascii=False)};
      const _ = (s, v) => (T[s] || s).replace(/\\{{(\\w+)\\}}/g, (all, k) => (v && k in v ? v[k] : all));
      {_function(_src("lumiere.js"), "luQuotaShort")}
      calls.push(luQuotaShort({json.dumps(text, ensure_ascii=False)}));""")
    out = out[0]
    assert "a@b" not in json.dumps(out) and "Claude" in out and "100" in out and out.count("·") == 3, out


def test_the_extension_speaks_the_browsers_language():
    ext = ALICE / "extension"
    en, tr = (json.loads((ext / "_locales" / x / "messages.json").read_text(encoding="utf-8")) for x in ("en", "tr"))
    assert en.keys() == tr.keys() and json.loads((ext / "manifest.json").read_text(encoding="utf-8"))["default_locale"] == "en"
    assert not re.search("[ığşçöüİ]", "".join((ext / f).read_text(encoding="utf-8") for f in ("background.js", "popup.js", "popup.html")))
