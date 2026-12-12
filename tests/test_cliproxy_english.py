"""The proxy card's waiting times and fallback words are shown in the interface language: they were hardcoded
Turkish ("2 sa", "15 dk", "hata", "hesap", "bilinmeyen servis") even in English."""

from __future__ import annotations

import pytest

from alice import i18n
from alice.app import cliproxy


@pytest.mark.parametrize("seconds, text", [(2 * 3600, "2 hours"), (15 * 60, "15 min"), (20, "1 min"),
                                           (3 * 86400, "3 days")])
def test_waiting_time_in_english(seconds, text):
    assert cliproxy._cooldown_summary({"remaining_seconds": seconds}, now=0) == text


def test_fallback_words_in_english():
    acc = cliproxy._account({"id": "odd.json", "status": "error"})
    assert acc["error"] == "error" and acc["provider_name"] == "account"
    assert cliproxy.login_url("nope") == {"ok": False, "error": "unknown provider"}


@pytest.fixture
def turkish():
    i18n.set_language("tr")
    yield
    i18n.set_language(None)  # back to reading ALICE_LANG / the config


def test_turkish_interface_gets_turkish(turkish):
    assert cliproxy._cooldown_summary({"remaining_seconds": 7200}, now=0) == "2 saat"
    assert cliproxy._cooldown_summary({"remaining_seconds": 900}, now=0) == "15 dk"
    assert cliproxy.login_url("nope")["error"] == "bilinmeyen sağlayıcı"
