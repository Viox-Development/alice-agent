"""`alice vision test` checks samples with the configured method; the default is the RWR text reader, not the old
red marker."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from alice.sims import vision
from alice.sims.vision import TextDetection

np = pytest.importorskip("numpy")


def sample(tmp_path: Path, name: str = "s.png") -> Path:
    from PIL import Image

    p = tmp_path / name
    a = np.zeros((40, 40, 3), dtype=np.uint8)
    a[18:23, 32:37] = (255, 0, 0)   # a red marker the old detector would report at 3 o'clock
    Image.fromarray(a).save(p)
    return p


@pytest.mark.parametrize("found, line", [
    (TextDetection(clock=4, launch=True, track=True), "Missile! 4 o'clock. Chaff, turn!"),
    (TextDetection(clock=None, launch=True, track=False), "Missile launched! Chaff, turn!"),
    (TextDetection(clock=9, launch=False, track=True), "Locked from 9 o'clock."),
    (TextDetection(clock=None, launch=False, track=True), "You're locked!"),
    (None, "no mark"),
])
def test_default_method_reads_the_rwr_text(monkeypatch, tmp_path, found, line):
    seen: list[Any] = []
    monkeypatch.setattr(vision, "read_rwr", lambda a, cfg: seen.append(a.shape) or found)
    monkeypatch.setattr(vision, "detect", lambda *a: pytest.fail("red detector used"))
    assert vision.test_files([sample(tmp_path)], None, dict(vision.DEFAULTS)) == [f"s.png: {line}"]
    assert seen == [(40, 40, 3)]


def test_text_method_gets_the_cropped_region(monkeypatch, tmp_path):
    from PIL import Image

    full = tmp_path / "full.png"
    Image.fromarray(np.zeros((100, 120, 3), dtype=np.uint8)).save(full)
    seen: list[Any] = []
    monkeypatch.setattr(vision, "read_rwr", lambda a, cfg: seen.append(a.shape))
    vision.test_files([full], (60, 40, 40, 30), {"method": "text"})
    assert seen == [(30, 40, 3)]


def test_vision_test_command_uses_the_text_reader_by_default(monkeypatch, tmp_path, capsys):
    import alice.config

    monkeypatch.setattr(alice.config, "load_config", lambda: type("C", (), {"data": {"sims": {}}})())
    monkeypatch.setattr(vision, "read_rwr", lambda a, cfg: TextDetection(clock=2, launch=True, track=False))
    monkeypatch.setattr(vision, "detect", lambda *a: pytest.fail("red detector used"))
    assert vision.vision_cmd(["test", str(sample(tmp_path))]) == 0
    assert capsys.readouterr().out.strip() == "s.png: Missile! 2 o'clock. Chaff, turn!"


def test_settings_without_a_method_keep_the_marker(monkeypatch, tmp_path):
    monkeypatch.setattr(vision, "read_rwr", lambda *a: pytest.fail("text reader used"))
    assert vision.test_files([sample(tmp_path)], None, {}) == ["s.png: mark found, 3 o'clock (25 pixels)"]


def test_red_method_still_uses_the_marker(monkeypatch, tmp_path):
    monkeypatch.setattr(vision, "read_rwr", lambda *a: pytest.fail("text reader used"))
    assert vision.test_files([sample(tmp_path)], None, {**vision.DEFAULTS, "method": "red"}) == [
        "s.png: mark found, 3 o'clock (25 pixels)"]
