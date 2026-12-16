"""What the Settings audit after #1139 found and fixed: Turkish left in the built-in services' files (shown on
Connections and read by the model in English mode), measuring the free models sitting on Setup instead of Models,
and a second place to add Gmail accounts on Setup."""

from __future__ import annotations

import glob
import json
import re
import tomllib
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
STATIC = ROOT / "alice" / "app" / "static"
TR = json.loads((ROOT / "alice" / "locales" / "tr.json").read_text(encoding="utf-8"))

# Turkish letters, or a common Turkish word written without them (the texts that slipped through looked like this)
TURKISH_LETTERS = re.compile(r"[çğıöşüÇĞİÖŞÜ]")  # no re.I here: it would let "İ" match a plain "i"
TURKISH_WORDS = re.compile(r"\b(ve|ya da|en fazla|arama|ifadesi|hangi|cihazda|eyleminden|duraklat|seviyesini|ayarla|oyunun|"
                           r"oynanan|haftada|buradaki|kullaniciadi|id'si|sonucunda|etkinlik|dosya|ara|yaz)\b", re.I)


def _texts(node, path=""):
    """Every title, description, summary and help string in a service file, with where it is."""
    if isinstance(node, dict):
        for k, v in node.items():
            here = f"{path}.{k}" if path else k
            if k in {"title", "description", "summary", "help"} and isinstance(v, str):
                yield here, v
            else:
                yield from _texts(v, here)
    elif isinstance(node, list):
        for i, v in enumerate(node):
            yield from _texts(v, f"{path}[{i}]")


def _builtins():
    files = sorted(glob.glob(str(ROOT / "alice" / "connect" / "builtin" / "*.toml")))
    assert files
    return [(Path(f).name, tomllib.loads(Path(f).read_text(encoding="utf-8"))) for f in files]


def test_built_in_services_are_written_in_english():
    found = [f"{name}: {where} = {text!r}" for name, data in _builtins() for where, text in _texts(data) if TURKISH_LETTERS.search(text) or TURKISH_WORDS.search(text)]
    assert not found, "Turkish in a built-in service file:\n" + "\n".join(found)


def test_connections_shows_a_services_title_and_description_in_the_interface_language():
    src = (ROOT / "alice" / "app" / "server.py").read_text(encoding="utf-8")
    assert '"title": _(m.label)' in src
    assert '"description": _(m.description)' in src
    brands = {"Discord", "Google Calendar", "Spotify", "Steam", "YouTube"}
    for name, data in _builtins():
        assert data["description"] in TR, f"{name}: description has no Turkish translation"
        if data["title"] not in brands:
            assert data["title"] in TR, f"{name}: title has no Turkish translation"
        help_text = (data.get("auth") or {}).get("help", "")
        if help_text and not help_text.startswith("http"):
            assert help_text in TR, f"{name}: help has no Turkish translation"


def test_measuring_the_models_is_on_the_models_page_and_not_on_setup():
    alice = (STATIC / "settings-alice.js").read_text(encoding="utf-8")
    system = (STATIC / "settings-system.js").read_text(encoding="utf-8")
    models = alice[alice.index("SX_DRAW.models = "):alice.index("function sxScores")]
    assert "sxMeasure(page);" in models
    assert 'sxSetup("models_refresh")' in models and 'sxSetup("models_auto")' in models
    # Setup is gone (#1154): nothing else measures the models
    assert "SX_DRAW.setup = " not in system
    assert "models_refresh" not in system and "models_auto" not in system
    assert "System → Setup" not in alice


def test_gmail_accounts_are_added_in_one_place():
    system = (STATIC / "settings-system.js").read_text(encoding="utf-8")
    connect = (STATIC / "settings-connect.js").read_text(encoding="utf-8")
    alice = (STATIC / "settings-alice.js").read_text(encoding="utf-8")
    assert "gmail_connect" not in system and "gmail_connect" not in alice
    assert connect.count('"gmail_connect"') == 1
