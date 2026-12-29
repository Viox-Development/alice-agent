"""The phone page: the microphone, the chat drawn again, queued messages and late answers (tests/js/phone_fixes.js)."""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import pytest

NODE = shutil.which("node")
SCRIPT = Path(__file__).resolve().parent / "js" / "phone_fixes.js"
CASES = ["cancel-before-permission", "last-piece-of-a-recording", "earlier-messages", "history-unreachable",
         "queued-first-message", "late-state-of-another-chat",
         "mute-with-speech-recognition", "her-voice-is-not-recognised-as-yours", "microphone-refused",
         "first-task-approval"]


@pytest.mark.skipif(NODE is None, reason="needs Node")
@pytest.mark.parametrize("case", CASES)
def test_phone_page(case):
    p = subprocess.run([NODE, str(SCRIPT), case], capture_output=True, text=True, encoding="utf-8", timeout=60)
    assert p.returncode == 0, p.stderr
