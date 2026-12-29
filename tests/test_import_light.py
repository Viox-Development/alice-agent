"""What ALICE loads at start stays small (#1175): the heavy libraries come in where they are used.

A fresh process per module, so nothing another test imported counts. Importing only: nothing is started.
"""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
HEAVY = ("numpy", "PIL", "sounddevice", "faster_whisper", "ctranslate2", "onnxruntime", "torch", "playwright",
         "cryptography", "anthropic", "openai")


@pytest.mark.parametrize("module", ["alice.core.cli", "alice.cli", "alice.app.server", "alice.voice.assistant",
                                    "alice.voice.live", "alice.voice.stt", "alice.voice.tts"])
def test_heavy_libraries_stay_out_of_the_import(tmp_path, module):
    code = f"import sys, {module}; print([m for m in {HEAVY!r} if m in sys.modules])"
    env = {**os.environ, "ALICE_HOME": str(tmp_path), "PYTHONUTF8": "1"}
    p = subprocess.run([sys.executable, "-c", code], cwd=ROOT, capture_output=True, text=True, encoding="utf-8",
                       env=env, timeout=120)
    assert p.returncode == 0, p.stderr[-2000:]
    assert p.stdout.strip() == "[]"
