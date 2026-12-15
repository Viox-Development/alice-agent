"""Live voice, speech recognition and call failures reach the user as a sentence, not as exception text (#1047)."""

from __future__ import annotations

import pytest

from alice import i18n
from alice.providers.openai_compat import ProviderError
from alice.providers.router import AllProvidersFailed
from alice.voice.errors import describe, limited
from alice.voice.live import LiveError
from alice.voice.stt import STTError

LIMIT = "the usage limit or quota is reached; it resets on its own."
AUTH = "the sign-in or the API key was rejected. Sign in again in Connections."
NET = "the connection was lost. Check the internet connection."


@pytest.mark.parametrize("error, said", [
    # the realtime session's own messages (alice/voice/live_chatgpt.py)
    (LiveError("realtime quota/rate limit: insufficient_quota. You exceeded your current quota"), LIMIT),
    (LiveError("realtime session is not valid: invalid_api_key. Incorrect API key provided"), AUTH),
    (LiveError("realtime connection dropped: received 1006 (abnormal closure)"), NET),
    (LiveError("realtime could not connect: [Errno 11001] getaddrinfo failed"), NET),
    (LiveError("the local Claude Code proxy (CLIProxyAPI) is not set up"),
     "it is not set up on this computer. Run alice doctor to see what is missing."),
    (LiveError("realtime model is not supported: gpt-x"),
     "the voice model is not available on this account. Pick another one in Settings."),
    # Gemini Live
    (LiveError("could not connect: timed out during opening handshake"), NET),
    (LiveError("You have reached a rate limit. Set up billing to continue"), LIMIT),
    # speech recognition engines (alice/voice/stt.py)
    (STTError('groq 401: {"error": {"message": "Invalid API Key"}}'), AUTH),
    (STTError("groq connection error: [Errno 104] Connection reset by peer"), NET),
    (STTError("elevenlabs 503: upstream busy"),
     "the service had an error on its side. This usually passes; try again in a little while."),
    (STTError("faster-whisper is not installed: pip install faster-whisper"),
     "it is not set up on this computer. Run alice doctor to see what is missing."),
    (RuntimeError("something odd"), "an unexpected error happened. The details are in voice.log."),
])
def test_each_failure_says_what_happened_and_what_to_do(error, said):
    assert describe(error) == said


def test_model_failures_use_the_chat_s_explanations():
    assert describe(ProviderError("quota", "credit balance is too low")) == \
        "the usage limit or the credit is used up. Wait for it to reset, or add credit."
    failed = AllProvidersFailed("brain", ["a:m: [auth] bad key", "b:n: [network] timed out"])
    assert describe(failed).startswith("the service rejected the sign-in or the API key.")
    assert describe(AllProvidersFailed("brain", [])) == "no model could answer."


def test_raw_text_never_reaches_the_sentence():
    raw = 'groq 401: {"error": {"message": "Invalid API Key sk-test-0000"}}'
    assert "sk-test" not in describe(STTError(raw)) and "{" not in describe(STTError(raw))


def test_limits_are_told_from_other_errors():
    assert limited(LiveError("realtime quota/rate limit: x")) and limited("HTTP 429")
    assert not limited(LiveError("realtime connection dropped"))


def test_the_sentences_follow_the_interface_language():
    i18n.set_language("tr")
    assert describe(LiveError("realtime connection dropped")) == "bağlantı koptu. İnternet bağlantısını kontrol et."
    assert describe(LiveError("quota")) == "kullanım sınırına ya da kotaya ulaşıldı; kendiliğinden sıfırlanır."


def test_live_voice_that_cannot_open_says_why_and_what_comes_next():
    from tests.test_voice_assistant_paths import FakeLive, FakeSTT, make, speech

    shown: list[str] = []
    va, agent, _sp = make(stt=FakeSTT("YouTube'u aç"), live=FakeLive(error=LiveError("realtime connection dropped: 1006")),
                          emit=shown.append)
    va._handle_job(speech())
    assert ("Live voice could not open: the connection was lost. Check the internet connection. For 5 minutes I'll "
            "use the normal voice path.") in shown
    assert not any("1006" in s for s in shown)
    assert agent.turns == ["YouTube'u aç"]  # the normal voice path still answers
