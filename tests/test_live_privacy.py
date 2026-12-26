"""What ALICE Live sends and keeps (#1559): read from this computer's setup, shown once in the bar and always in the
menu and Settings, with the OS permissions it needs."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

import pytest

from alice import session as sess
from alice.app import live
from alice.safety import readiness

STATIC = Path(__file__).resolve().parents[1] / "alice" / "app" / "static"
JS = (STATIC / "live.js").read_text(encoding="utf-8") + (STATIC / "live-view.js").read_text(encoding="utf-8")


class Router:
    def __init__(self, chains):
        self.chains = chains

    def chain(self, role):
        if role not in self.chains:
            raise KeyError(role)
        return self.chains[role]


def fake(cfg_data=None, chains=None):
    return SimpleNamespace(cfg=SimpleNamespace(data=cfg_data or {}),
                           router=Router(chains if chains is not None else {"brain": ["chatgpt:gpt-x"],
                                                                            "fast": ["nvidia:small"],
                                                                            "vision": ["gemini:flash"]}))


@pytest.fixture(autouse=True)
def no_permissions(monkeypatch):
    report = readiness.ReadinessReport("win32", [
        readiness.ReadinessCheck("uia", "UI Automation", readiness.OK, "available"),
        readiness.ReadinessCheck("microphone", "Microphone", readiness.MISSING, "blocked", "turn it on in Settings"),
        readiness.ReadinessCheck("kill_switch", "Esc twice", readiness.OK, "on"),
        readiness.ReadinessCheck("display", "Display", readiness.SKIP, "")])
    monkeypatch.setattr(readiness, "check_computer_use_readiness", lambda *a, **k: report)


def test_it_names_the_models_and_speech_services_set_up_here(monkeypatch):
    monkeypatch.setenv("GROQ_API_KEY", "x")
    monkeypatch.delenv("ELEVENLABS_API_KEY", raising=False)
    p = live.privacy(fake())
    assert p["models"] == ["chatgpt:gpt-x", "nvidia:small"] and p["vision"] == "gemini:flash"
    assert p["speech"] == ["Groq", "local"]


def test_a_service_without_its_key_is_not_named(monkeypatch):
    monkeypatch.delenv("GROQ_API_KEY", raising=False)
    monkeypatch.setenv("ELEVENLABS_API_KEY", "y")
    assert live.privacy(fake())["speech"] == ["local", "ElevenLabs"]
    monkeypatch.delenv("ELEVENLABS_API_KEY")
    assert live.privacy(fake({"voice": {"stt": ["groq:whisper"]}}))["speech"] == []


def test_a_role_that_cant_be_read_is_left_out():
    p = live.privacy(fake(chains={"brain": ["chatgpt:gpt-x"]}))
    assert p["models"] == ["chatgpt:gpt-x"] and p["vision"] == ""


def test_only_the_permissions_and_never_skipped_ones():
    perms = live.privacy(fake())["permissions"]
    assert [c["name"] for c in perms] == ["uia", "microphone"]
    assert perms[1]["status"] == "missing" and perms[1]["fix"] == "turn it on in Settings"


def test_the_first_start_shows_it_once():
    assert live.privacy(fake())["seen"] is False
    st = SimpleNamespace(cfg=SimpleNamespace(data={}), ctx=SimpleNamespace(state={}), agent=SimpleNamespace(busy=False),
                         live=None)
    assert live.live_state(st)["privacy_seen"] is False
    live.privacy_seen()
    assert live.privacy(fake())["seen"] is True and live.live_state(st)["privacy_seen"] is True
    assert sess.load_meta()[sess.LIVE_SID]["privacy_seen"] is True


def test_the_bar_and_settings_show_it():
    html = (STATIC / "live.html").read_text(encoding="utf-8")
    assert 'id="privacy"' in html and 'el("div", "lv-priv-grid")' in JS  # the chevron closes it and marks it read
    assert "ALICE saves no audio and no screenshots." in html
    assert 'else if (ls && ls.privacy_seen === false) openPrivacy();' in JS
    assert '_("What ALICE Live sends and keeps")' in JS and 'api("/api/live/privacy", {})' in JS
    js = (STATIC / "settings-alice.js").read_text(encoding="utf-8")
    page = js[js.index("SX_DRAW.computer"):js.index("/* ================================================================== Tools")]
    assert 'api("/api/live/privacy")' in page and '_("What ALICE Live sends and keeps")' in page


def test_the_model_that_looks_for_a_thing_is_named_too():
    chains = {"brain": ["a:claude-opus-5-6"], "fast": ["a:small"], "vision": ["a:claude-opus-5-6", "a:claude-sonnet-5-6"]}
    assert live.privacy(fake(chains=chains))["vision"] == "a:claude-sonnet-5-6"
    assert live.privacy(fake({"reflex": {"eye": "off"}}, chains))["vision"] == ""
