"""The installed faster-whisper and PyAV must work together: with PyAV 19 local Whisper could transcribe nothing, "Hey
Alice" included, and no test noticed because every other one fakes both (#1829). Runs where they are installed; the
"voice-packages" job in ci.yml installs what the voice extra asks for and runs it."""

from __future__ import annotations

import io
import os

import pytest

from alice.voice.audio import Audio


def test_local_whisper_reads_a_wav_with_the_installed_pyav():
    if os.environ.get("ALICE_TEST_VOICE_PACKAGES"):  # there it may not be skipped
        import faster_whisper.audio as fw
    else:
        fw = pytest.importorskip("faster_whisper.audio")
    wav = Audio(bytes(2 * 16000), 16000).to_wav()  # one second of silence
    assert fw.decode_audio(io.BytesIO(wav)).shape == (16000,)
