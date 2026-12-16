"""The interface languages come from alice/locales, not from code (#453)."""

from __future__ import annotations

import json
import logging
import re
import shutil
import subprocess
from pathlib import Path

import pytest

from alice import i18n

STATIC = Path(i18n.__file__).parent / "app" / "static"


@pytest.fixture
def locales(tmp_path, monkeypatch):
    """A private locales folder: languages.toml copied over, plus whatever the test adds."""
    (tmp_path / "languages.toml").write_text((i18n.LOCALES / "languages.toml").read_text(encoding="utf-8"), encoding="utf-8")
    (tmp_path / "tr.json").write_text('{"Permission needed": "İzin gerekiyor"}', encoding="utf-8")
    monkeypatch.setattr(i18n, "LOCALES", tmp_path)
    monkeypatch.delenv("ALICE_LANG", raising=False)
    monkeypatch.delenv("ALICE_SPEECH_LANG", raising=False)
    i18n.catalog.cache_clear()
    i18n._languages.cache_clear()
    i18n._told.clear()
    yield tmp_path
    i18n.catalog.cache_clear()
    i18n.set_language(None)


def _add(folder, code, toml=""):
    """Drop in a locale file (and its languages.toml entry), as a translator would."""
    (folder / f"{code}.json").write_text("{}", encoding="utf-8")
    if toml:
        with (folder / "languages.toml").open("a", encoding="utf-8") as f:
            f.write(f"\n[{code}]\n{toml}\n")
    i18n._languages.cache_clear()


def test_the_shipped_list_is_english_and_turkish():
    langs = i18n.languages()
    assert list(langs)[:2] == ["en", "tr"]
    assert langs["tr"] == {"name": "Türkçe", "english": "Turkish", "locale": "tr-TR", "voice": "tr-TR-EmelNeural"}
    assert i18n.SUPPORTED == tuple(langs)
    assert i18n.LANGUAGE_NAMES["tr"] == "Turkish" and i18n.SPEECH_TAGS["en"] == "en-US"
    assert i18n.EDGE_VOICES == {"en": "en-US-AriaNeural", "tr": "tr-TR-EmelNeural"}


def test_every_locale_file_has_an_entry_in_languages_toml():
    """A translation added without its name would show up in the picker as a bare code."""
    from alice.config import tomllib

    meta = tomllib.loads((i18n.LOCALES / "languages.toml").read_text(encoding="utf-8"))
    for p in i18n.LOCALES.glob("*.json"):
        assert p.stem in meta and meta[p.stem].get("name") and meta[p.stem].get("locale"), p.name


def test_a_new_locale_file_shows_up_and_can_be_picked(locales):
    (locales / "de.json").write_text(json.dumps({"Permission needed": "Erlaubnis nötig"}), encoding="utf-8")
    with (locales / "languages.toml").open("a", encoding="utf-8") as f:
        f.write('\n[de]\nname = "Deutsch"\nenglish = "German"\nlocale = "de-DE"\n')
    assert list(i18n.languages()) == ["en", "de", "tr"]
    assert i18n.languages()["de"]["name"] == "Deutsch"
    assert i18n.set_language("de_DE") == "de"
    assert i18n._("Permission needed") == "Erlaubnis nötig"
    assert i18n.locale() == "de-DE" and i18n.locale("en") == "en-US"


def test_a_locale_file_without_an_entry_is_listed_under_its_code(locales):
    (locales / "notes.json").write_text("{}", encoding="utf-8")  # not a language code: ignored
    _add(locales, "pt")
    assert i18n.languages()["pt"] == {"name": "pt", "english": "pt", "locale": "pt", "voice": ""}
    assert "notes" not in i18n.languages()


def test_an_unknown_code_falls_back_to_english(locales):
    assert i18n.set_language("xx") == "en"
    assert i18n.locale("xx") == "en-US"
    assert i18n._normalize("") == "en" and i18n._normalize(None) == "en"


def test_a_broken_or_missing_languages_toml_keeps_english(locales):
    (locales / "languages.toml").write_text("[tr\n", encoding="utf-8")
    i18n._languages.cache_clear()
    assert i18n.languages()["tr"]["name"] == "tr"
    (locales / "languages.toml").unlink()
    i18n._languages.cache_clear()
    assert list(i18n.languages()) == ["en", "tr"] and i18n.languages()["en"]["locale"] == "en"
    assert i18n.edge_voice("auto", "en") == "en-US-AriaNeural"


def test_a_language_without_a_voice_speaks_english(locales, caplog):
    _add(locales, "de", 'name = "Deutsch"\nenglish = "German"\nlocale = "de-DE"')
    i18n.set_language("de")
    with caplog.at_level(logging.WARNING, logger="alice.i18n"):
        assert i18n.speech_language("auto") == "en"
        assert i18n.speech_language("auto") == "en"
    assert sum("no voice for the interface language 'de'" in r.message for r in caplog.records) == 1
    assert i18n.speech_tag("auto") == "en-US" and i18n.edge_voice("auto", "auto") == "en-US-AriaNeural"
    assert i18n.speech_language("de") == "de"  # a pinned [voice] language is left alone
    assert i18n.speech_tag("de") == "de" and i18n.speech_language_name("de") == "German"


def test_a_voiced_language_speaks_itself(locales):
    i18n.set_language("tr")
    assert i18n.speech_language("auto") == "tr" and i18n.speech_tag("auto") == "tr-TR"
    assert i18n.edge_voice("auto", "auto") == "tr-TR-EmelNeural" and i18n.speech_language_name("auto") == "Turkish"


def test_unknown_module_attribute_still_raises():
    with pytest.raises(AttributeError):
        i18n.NOT_A_TABLE  # noqa: B018


def test_the_app_pages_carry_the_list_and_locale(locales, monkeypatch):
    from alice.app import server

    _add(locales, "de", 'name = "Deutsch"\nlocale = "de-DE"')
    i18n.set_language("de")
    page = server._page("index.html", "tok")
    start = page.index('id="alice-i18n">') + len('id="alice-i18n">')
    data = json.loads(page[start:page.index("</script>", start)])
    assert data["lang"] == "de" and data["locale"] == "de-DE"
    # The third field says whether the language has a voice: Deutsch has none in languages.toml, so it speaks English.
    assert ["de", "Deutsch", False] in data["languages"] and ["tr", "Türkçe", True] in data["languages"]
    assert data["languages"][0][:2] == ["en", "English"]


def test_the_language_action_accepts_any_listed_language(locales, monkeypatch):
    from alice.app import features_panel

    _add(locales, "de")
    saved = {}
    monkeypatch.setattr("alice.config.set_config_value", lambda t, k, v: saved.update({(t, k): v}))
    monkeypatch.setattr(features_panel.features, "set_wizard_state", lambda **kw: saved.update(kw))
    panel = features_panel.FeaturesPanel.__new__(features_panel.FeaturesPanel)
    panel.cfg = type("C", (), {"data": {}})()
    assert panel.action("lang", {"lang": "de"}) == {"ok": True}
    assert saved[("ui", "language")] == "de" and i18n.language() == "de"
    assert panel.action("lang", {"lang": "xx"})["ok"] is False


@pytest.mark.parametrize("name", ["settings-alice.js", "wizard.js"])
def test_the_pickers_use_the_list(name):
    src = (STATIC / name).read_text(encoding="utf-8")
    assert "ALICE_LANGUAGES" in src and '["tr", "Türkçe"]' not in src


def test_the_front_end_has_no_hard_coded_turkish_locale():
    assert '"tr-TR"' not in (STATIC / "i18n.js").read_text(encoding="utf-8")
    assert 'ALICE_LANG === "tr"' not in (STATIC / "app.js").read_text(encoding="utf-8")


def test_the_wizard_text_goes_through_the_catalog():
    """The wizard had its own English and Turkish tables, so a new locale file left it in English."""
    src = (STATIC / "wizard.js").read_text(encoding="utf-8")
    table = src[src.index("const WZ_T = {"):src.index("};", src.index("const WZ_T = {"))]
    assert "en: {" not in table and "tr: {" not in table
    keys = re.findall(r"^  (\w+): _\(", table, re.M)
    assert len(keys) == table.count("\n") - 1  # every entry is an English key for _()
    used = set(re.findall(r'\bwt\("(\w+)"\)', src))
    assert used and used <= set(keys), used - set(keys)


def test_the_turkish_wizard_reads_the_way_it_did():
    cat = json.loads((i18n.LOCALES / "tr.json").read_text(encoding="utf-8"))
    assert cat["Welcome to ALICE"] == "ALICE'e hoş geldin" and cat["To remove"] == "Kaldırılacak"
    assert cat["ALICE speaks English for now: there is no {name} voice yet."].count("{name}") == 1


@pytest.mark.skipif(shutil.which("node") is None, reason="node yok")
def test_the_pickers_note_a_language_without_a_voice():
    data = {"lang": "en", "languages": [["en", "English", True], ["de", "Deutsch", False]]}
    js = ("global.window = global; global.document = {getElementById: () => ({textContent: process.argv[2]}),"
          " addEventListener() {}}; require(process.argv[1]);"
          "console.log(JSON.stringify([voiceNote('de'), voiceNote('en'), voiceNote('xx')]));")
    p = subprocess.run(["node", "-e", js, str(STATIC / "i18n.js"), json.dumps(data)], capture_output=True, text=True,
                       encoding="utf-8")
    assert p.returncode == 0, p.stderr[-800:]
    assert json.loads(p.stdout) == ["ALICE speaks English for now: there is no Deutsch voice yet.", "", ""]
