"""#1548: names in everyday requests ("GPT", "OpenAI", the user's own) are spelled right by speech recognition."""

from __future__ import annotations

import sys
import types

import httpx
import pytest

from alice.config import Config, default_config_dict
from alice.voice import stt
from alice.voice.audio import Audio
from alice.voice.stt import (NAMES, PROMPT, ElevenScribe, GroqWhisper, LocalWhisper, STTRouter, file_prompt,
                             fix_names, is_hallucination, make_stt, user_hints)


@pytest.mark.parametrize("heard, meant", [
    ("OpenAI GPD ada videosunu aç", "OpenAI GPT ada videosunu aç"),
    ("open ai gpd'yi anlat", "open ai GPT'yi anlat"),
    ("GPD-6.3 Astra çıktı mı", "GPT-6.3 Astra çıktı mı"),
    ("GPD 5 ile yaz", "GPT 5 ile yaz"),
    ("Chat GPD'ye sor", "ChatGPT'ye sor"),
    ("chatgpd aç", "ChatGPT aç"),
])
def test_fix_names_known_mishearings(heard, meant):
    assert fix_names(heard) == meant


@pytest.mark.parametrize("text", ["GPD nedir", "GPD Win 4 aldım mı", "merhaba", "", "gpu sıcaklığı kaç"])
def test_fix_names_leaves_other_text(text):
    # "GPD" alone may be meant (a brand), so only the sure cases change.
    assert fix_names(text) == text


def test_prompt_knows_common_names_and_keeps_flight_terms_together():
    for name in ("GPT", "OpenAI", "Claude", "YouTube"):
        assert name in PROMPT
    assert "alice" not in PROMPT.lower()  # the wake path's echo guard (see the comment at PROMPT)
    assert PROMPT.endswith("War Thunder, bingo, waypoint, kneeboard.")
    # An echo of the hint in noise is still caught
    assert is_hallucination(PROMPT)
    assert is_hallucination("GPT, OpenAI, Claude, YouTube")
    assert not is_hallucination("YouTube'da GPT videosunu aç")


def test_user_hints_list_or_text_trimmed_and_unique():
    assert user_hints({"stt_hints": ["GPT-6.3 Astra", " Lumière ", "gpt-6.3 astra", "", 5]}) == ["GPT-6.3 Astra",
                                                                                                 "Lumière"]
    assert user_hints({"stt_hints": "Astra, Axiom ,Theorem"}) == ["Astra", "Axiom", "Theorem"]
    assert user_hints({}) == [] and user_hints({"stt_hints": None}) == [] and user_hints({"stt_hints": 3}) == []
    assert len(user_hints({"stt_hints": [f"n{i}" for i in range(80)]})) == stt.HINTS_MAX
    assert len(user_hints({"stt_hints": ["x" * 200]})[0]) == stt.HINT_MAX_CHARS


def test_file_prompt_puts_user_names_last_and_fits():
    assert file_prompt(PROMPT, []) == PROMPT
    assert file_prompt(PROMPT, ["GPT", "claude"]) == PROMPT  # already in the hint
    p = file_prompt(PROMPT, ["GPT-6.3 Astra", "Lumière"])
    assert p.startswith(PROMPT[:-1]) and p.endswith(", GPT-6.3 Astra, Lumière.")
    long = file_prompt(PROMPT, [f"Name{i:02d}" * 4 for i in range(50)])
    assert len(long) <= stt.FILE_PROMPT_MAX and long.endswith(".")
    assert "Name00" in long  # the first names are kept, the ones that don't fit are dropped


def _groq_client(seen: list[dict]):
    def handler(request: httpx.Request) -> httpx.Response:
        body = request.read().decode("latin-1")
        seen.append({"body": body})
        return httpx.Response(200, json={"text": "OpenAI GPD videosu"})

    return httpx.Client(transport=httpx.MockTransport(handler))


def test_groq_mic_path_sends_user_names_wake_path_does_not():
    seen: list[dict] = []
    names = ["GPT-6.3 Astra"]
    g = GroqWhisper("sk-test-0000", client=_groq_client(seen), prompt=PROMPT, hints=lambda: names)
    STTRouter([g]).transcribe_file(b"webm", "speech.webm")
    assert "GPT-6.3 Astra" in seen[-1]["body"]
    g.transcribe(Audio.silence(0.2, 16000))
    assert "GPT-6.3 Astra" not in seen[-1]["body"] and PROMPT in seen[-1]["body"]
    names.append("Lumière")  # Settings changed the list: the next recording uses it
    g.transcribe_file(b"webm", "speech.webm")
    assert "Lumi" in seen[-1]["body"]


def test_router_fixes_names_in_every_engine_answer():
    g = GroqWhisper("sk-test-0000", client=_groq_client([]), prompt=PROMPT)
    assert STTRouter([g]).transcribe_file(b"webm", "speech.webm") == "OpenAI GPT videosu"


@pytest.fixture
def fake_fw(monkeypatch):
    calls: list[dict] = []

    class Model:
        def __init__(self, *a, **kw):
            pass

        def transcribe(self, f, **kw):
            calls.append(kw)
            return iter([types.SimpleNamespace(text=" chat gpd ")]), None

    mod = types.ModuleType("faster_whisper")
    mod.WhisperModel = Model
    monkeypatch.setitem(sys.modules, "faster_whisper", mod)
    ct2 = types.ModuleType("ctranslate2")
    ct2.get_cuda_device_count = lambda: 0
    monkeypatch.setitem(sys.modules, "ctranslate2", ct2)
    return calls


def test_local_whisper_mic_path_gets_user_names(fake_fw):
    lw = LocalWhisper(prompt=PROMPT, hints=lambda: ["Lumière"])
    assert STTRouter([lw]).transcribe_file(b"wav", "speech.webm") == "ChatGPT"
    assert fake_fw[-1]["initial_prompt"].endswith(", Lumière.")
    lw.transcribe(Audio.silence(0.2, 16000))
    assert fake_fw[-1]["initial_prompt"] == PROMPT


def test_scribe_keyterms_have_names_and_user_hints():
    sent: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        sent.append(request.read().decode("utf-8", "replace"))
        return httpx.Response(200, json={"text": "GPD-6.3 Astra"})

    s = ElevenScribe("sk-test-0000", client=httpx.Client(transport=httpx.MockTransport(handler)),
                     hints=lambda: ["Lumière", "alice"])
    terms = s.keyterms()
    assert terms[:len(ElevenScribe.KEYTERMS)] == ElevenScribe.KEYTERMS
    assert all(n in terms for n in NAMES) and "Lumière" in terms
    assert sum(1 for t in terms if t.lower() == "alice") == 1
    assert s.transcribe(Audio.silence(0.2, 16000)) == "GPT-6.3 Astra"
    assert "Lumi" in sent[-1]
    many = ElevenScribe("sk-test-0000", hints=lambda: [f"n{i}" for i in range(200)])
    assert len(many.keyterms()) == ElevenScribe.MAX_KEYTERMS
    forty = ElevenScribe("sk-test-0000", hints=lambda: [f"n{i}" for i in range(40)])
    assert "n39" in forty.keyterms()  # the user's own words are not the ones left out


def test_make_stt_reads_hints_from_config_on_every_call(monkeypatch):
    monkeypatch.setattr("alice.voice.tts.core_policy", lambda: {})
    monkeypatch.setenv("GROQ_API_KEY", "sk-test-0000")
    monkeypatch.setenv("ELEVENLABS_API_KEY", "sk-test-0000")
    data = default_config_dict()
    assert data["voice"]["stt_hints"] == []
    cfg = Config(data)
    r = make_stt(cfg)
    g, lw = r.engines[0], r.engines[-1]  # Scribe stands between them (#1550)
    assert g.hints() == [] and lw.hints() == [] and r.second_ear.hints() == []
    cfg.data["voice"]["stt_hints"] = ["GPT-6.3 Astra"]  # what Settings → Voice does
    assert g.hints() == lw.hints() == r.second_ear.hints() == ["GPT-6.3 Astra"]


def test_settings_accepts_the_names_list():
    from alice.app import setting_kinds
    from alice.app.server import AppState

    assert AppState.ASSISTANT_SETTINGS[("voice", "stt_hints")] == setting_kinds.NAMES
    assert setting_kinds.check(setting_kinds.NAMES, "GPT-6.3 Astra, Lumière") == ["GPT-6.3 Astra", "Lumière"]
