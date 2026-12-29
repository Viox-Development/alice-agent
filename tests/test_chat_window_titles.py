"""Enter asks in a chat window; a file that is named like a chat app, open in an editor, is not one."""
from __future__ import annotations

import pytest

from alice.safety.gate import sends_on_enter


@pytest.mark.parametrize("title", [
    "WhatsApp", "(2) WhatsApp - Google Chrome", "web.whatsapp.com", "#genel - Discord", "genel (Channel) - Takım - Slack",
    "New chat - claude.ai", "ChatGPT - Google Chrome", "gemini.google.com", "Sohbet | Microsoft Teams", "Signal", "Claude.",
])
def test_enter_in_a_chat_window_asks(title):
    assert sends_on_enter("", "edit", title)


@pytest.mark.parametrize("title", [
    "signal.py - proje - Visual Studio Code", "CLAUDE.md - Notepad", "slack.js — editor", "test-discord.json - Notepad++",
    "gemini.txt - Notepad",
])
def test_enter_in_a_file_named_like_one_does_not(title):
    assert not sends_on_enter("", "document", title)
