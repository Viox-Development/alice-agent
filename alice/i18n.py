"""Text shown to the user, in the user's language (#214).

Source strings are English and are written in the code wrapped in `_()`:

    console.print(_("Session loaded: {sid} ({n} messages)", sid=sid, n=len(msgs)))

Translations live in `alice/locales/<lang>.json` as {"English text": "translated text"}; a string without a
translation is shown in English. Placeholders use `str.format` names, and a translation must keep the same names
(tests/test_i18n.py checks this, and that every `_()` string in the code has a Turkish translation).

The language is `[ui] language` in config.toml (a code from languages(), default "en"; the setup wizard and Settings
write it). The ALICE_LANG environment variable overrides it, for scripts and tests.

The list of languages is data (#453): English plus every `alice/locales/<code>.json`, with its name, locale and Edge
voice from `alice/locales/languages.toml`. Adding a language is adding those two, see CONTRIBUTING.md.

Speech follows it too: `[voice] language` is the language that is recognised and spoken; "auto" (the default) means
the interface language, a code like "tr" or "en" pins it (speech_language()). ALICE_SPEECH_LANG overrides "auto".
An interface language without a voice in languages.toml speaks English under "auto", rather than an unknown tag.
"""

from __future__ import annotations

import json
import logging
import os
import re
import threading
from collections.abc import Callable
from contextvars import ContextVar
from functools import lru_cache
from pathlib import Path
from typing import Any

DEFAULT = "en"
LOCALES = Path(__file__).with_name("locales")
_CODE = re.compile(r"^[a-z]{2,3}$")
log = logging.getLogger(__name__)

_lock = threading.Lock()
_current: str | None = None
_voice: str | None = None


def _meta() -> dict[str, Any]:
    """alice/locales/languages.toml, or {} when it is missing or broken (the codes then stand for their names)."""
    try:
        from alice.config import tomllib

        data = tomllib.loads((LOCALES / "languages.toml").read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001 - a broken list must not take the interface down; English still works
        return {}
    return data if isinstance(data, dict) else {}


@lru_cache(maxsize=8)
def _languages(folder: str) -> dict[str, dict[str, str]]:
    meta = _meta()
    codes = [DEFAULT] + sorted(p.stem for p in Path(folder).glob("*.json") if _CODE.match(p.stem) and p.stem != DEFAULT)
    out: dict[str, dict[str, str]] = {}
    for code in codes:
        m = meta.get(code)
        m = m if isinstance(m, dict) else {}
        name = str(m.get("name") or code)
        out[code] = {"name": name, "english": str(m.get("english") or name), "locale": str(m.get("locale") or code),
                     "voice": str(m.get("voice") or "")}
    return out


def languages() -> dict[str, dict[str, str]]:
    """The interface languages: {code: {"name", "english", "locale", "voice"}}, English first, then the locale files."""
    return _languages(str(LOCALES))


def __getattr__(name: str) -> Any:
    # SUPPORTED, LANGUAGE_NAMES, SPEECH_TAGS and EDGE_VOICES used to be fixed tables; they now follow languages().
    langs = languages()
    if name == "SUPPORTED":
        return tuple(langs)
    if name == "LANGUAGE_NAMES":
        return {c: m["english"] for c, m in langs.items()}
    if name == "SPEECH_TAGS":
        return {c: m["locale"] for c, m in langs.items() if m["voice"]}
    if name == "EDGE_VOICES":
        return {c: m["voice"] for c, m in langs.items() if m["voice"]}
    raise AttributeError(name)


def locale(lang: str | None = None) -> str:
    """BCP-47 locale of a language (the current one when None), for dates and numbers: "tr-TR"."""
    code = language() if lang is None else lang
    return languages().get(code, languages()[DEFAULT])["locale"]


def _normalize(value: Any) -> str:
    v = str(value or "").strip().lower().replace("_", "-").split("-")[0]
    return v if v in languages() else DEFAULT


def _table(data: Any, name: str) -> dict[str, Any]:
    """A config table, or {} when config.toml has something else there (`ui = "tr"` instead of `[ui]`)."""
    t = data.get(name) if isinstance(data, dict) else None
    return t if isinstance(t, dict) else {}


def _from_config() -> str:
    """[ui] language from config.toml, read directly so that importing this module stays cheap."""
    try:
        from alice.config import alice_home, tomllib

        path = alice_home() / "config.toml"
        data = tomllib.loads(path.read_text(encoding="utf-8-sig")) if path.is_file() else {}
    except Exception:  # noqa: BLE001 - a broken config must not break every message; load_config reports it
        data = {}
    return _normalize(_table(data, "ui").get("language"))


def _voice_from_config() -> str:
    """[voice] language from config.toml ("auto" when missing)."""
    try:
        from alice.config import alice_home, tomllib

        path = alice_home() / "config.toml"
        data = tomllib.loads(path.read_text(encoding="utf-8-sig")) if path.is_file() else {}
    except Exception:  # noqa: BLE001 - a broken config must not break speech; load_config reports it
        data = {}
    return str(_table(data, "voice").get("language") or "auto")


def language() -> str:
    """The current language code, one of languages() ("en", "tr", ...)."""
    global _current
    env = os.environ.get("ALICE_LANG")
    if env:
        return _normalize(env)
    with _lock:
        if _current is None:
            _current = _from_config()
        return _current


def set_language(value: str | None) -> str:
    """Switch the language for this process (Settings calls it after writing the config). None: read it again."""
    global _current
    global _voice
    _languages.cache_clear()  # a locale file added since start shows up on the next switch
    with _lock:
        _current = _normalize(value) if value is not None else None
        _voice = None
    return language()


@lru_cache(maxsize=None)
def catalog(lang: str) -> dict[str, str]:
    """{English: translation} for a language; {} for English or a missing file."""
    if lang == DEFAULT:
        return {}
    try:
        data = json.loads((LOCALES / f"{lang}.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return {str(k): str(v) for k, v in data.items()} if isinstance(data, dict) else {}


# English says "3 errors" and "1 error"; the texts are written for many, and one is put right as the numbers go in (#1763).
# A translation is left as it is: Turkish counts without a plural. alice/app/static/i18n.js has the same words.
COUNTED = (
    "accounts agents answers attempts calls cases changes characters chats checks commands comments commits days deaths "
    "degrees e-mails emails errors files findings folders hours images items jobs keys kilometres kilos knots "
    "landings lines members messages metres miles minutes models names notes notifications pages pictures pixels "
    "points problems projects queries questions recordings records requests results rules samples screenshots "
    "searches sentences sources starts steps tabs tasks things times tokens tools turns versions wake-ups wakes "
    "warnings words workflows"
).split()
_ONE = {"queries": "query", "searches": "search", "are": "is", "were": "was", "have": "has", "need": "needs"}
_MANY = re.compile(r"\{(\w+)[^{}]*\} (?:((?:[A-Za-z-]+ ){0,2}?)(" + "|".join(COUNTED) + r")\b( (?:are|were|have|need)\b)?|(agree|disagree|meet)\b)")


def _one(text: str, values: dict[str, Any]) -> str:
    """The English `text` with "{n} errors" as "{n} error" where n is 1."""
    def put(m: re.Match[str]) -> str:
        if str(values.get(m[1])) != "1":
            return m[0]
        lead = m[0][:m[0].index("} ") + 2]
        if m[5]:
            return f"{lead}{m[5]}s"
        verb = m[4].strip() if m[4] else ""
        return f"{lead}{m[2]}{_ONE.get(m[3], m[3][:-1])}" + (f" {_ONE[verb]}" if verb else "")
    return _MANY.sub(put, text)


def _fill(text: str, out: str, values: dict[str, Any]) -> str:
    if not values:
        return out
    try:
        return (_one(text, values) if out == text else out).format(**values)
    except (KeyError, IndexError, ValueError):
        return text.format(**values)  # a broken translation falls back to English rather than failing


def _(text: str, /, **values: Any) -> str:
    """`text` in the user's language, with `values` filled in."""
    return _fill(text, text if _in_english.get() else catalog(language()).get(text, text), values)


_in_english: ContextVar[bool] = ContextVar("in_english", default=False)


def english(say: Callable[[], str]) -> str:
    """What say() gives with every _() in it left in English: for a text that the user and the model both get."""
    token = _in_english.set(True)
    try:
        return say()
    finally:
        _in_english.reset(token)


# Speech: BCP-47 tags for the speech services and the free Edge voice used as the last fallback, per language, come
# from languages.toml (SPEECH_TAGS, EDGE_VOICES and LANGUAGE_NAMES above).
_told: set[str] = set()


def _voiced(lang: str) -> str:
    """`lang` when it has a voice in languages.toml, otherwise English (once logged, so the fallback is visible)."""
    if languages().get(lang, {}).get("voice"):
        return lang
    if lang not in _told:
        _told.add(lang)
        log.warning("no voice for the interface language %r yet (alice/locales/languages.toml); ALICE speaks English. "
                    "Set [voice] language to pin another one.", lang)
    return DEFAULT


def speech_language(value: Any = None) -> str:
    """The language for speech recognition and synthesis: `[voice] language` when it names one, otherwise ("auto" or
    empty) the interface language. None reads `[voice] language` from config.toml."""
    global _voice
    if value is None:
        with _lock:
            if _voice is None:
                _voice = _voice_from_config()
            value = _voice
    v = str(value or "").strip().lower()
    if v and v != "auto":
        return v
    return str(os.environ.get("ALICE_SPEECH_LANG") or "").strip().lower() or _voiced(language())


def speech_tag(value: Any = None) -> str:
    """BCP-47 tag of the speech language ("tr-TR"), for services that want one."""
    lang = speech_language(value)
    m = languages().get(lang)
    return m["locale"] if m and m["voice"] else lang


def edge_voice(setting: Any, value: Any = None) -> str:
    """[voice] tts_edge: "auto" picks the Edge voice of the speech language, empty turns it off, a name is used as is."""
    v = str(setting or "").strip()
    if v.lower() != "auto":
        return v
    return languages().get(speech_language(value), {}).get("voice") or languages()[DEFAULT]["voice"] or "en-US-AriaNeural"


def speech_language_name(value: Any = None) -> str:
    """English name of the speech language ("Turkish"), for prompts."""
    lang = speech_language(value)
    m = languages().get(lang)
    return m["english"] if m else lang


def language_name() -> str:
    """English name of the interface language ("Turkish"), for prompts whose answer the user reads."""
    m = languages().get(language())
    return m["english"] if m else "English"


def spoken(text: str, /, **values: Any) -> str:
    """`text` in the speech language, with `values` filled in: for what ALICE says aloud (flight callouts), which
    follows [voice] language rather than the interface."""
    return _fill(text, catalog(speech_language()).get(text, text), values)


def pick(en: str, tr: str) -> str:
    """For the rare text that is built in code instead of looked up: the English or the Turkish one."""
    return tr if language() == "tr" else en
