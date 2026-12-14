from __future__ import annotations

from pathlib import Path

import pytest

from alice import session


def temp_files(directory: Path) -> list[Path]:
    return [p for p in directory.iterdir() if p.name.endswith(".tmp")]


def test_atomic_write_normal_write_leaves_no_temp_file(tmp_path):
    path = tmp_path / "chat.json"
    session._atomic_write(path, '{"a": 1}')
    assert path.read_text(encoding="utf-8") == '{"a": 1}'
    assert temp_files(tmp_path) == []


def test_atomic_write_replace_failure_keeps_old_file_and_removes_temp(tmp_path, monkeypatch):
    path = tmp_path / "chat.json"
    path.write_text("old content", encoding="utf-8")

    def fail_replace(self, target):
        raise OSError("simulated replace failure")

    monkeypatch.setattr(Path, "replace", fail_replace)
    with pytest.raises(OSError, match="simulated replace failure"):
        session._atomic_write(path, "new content")

    assert path.read_text(encoding="utf-8") == "old content"
    assert temp_files(tmp_path) == []


def test_a_saved_chat_says_its_images_were_not_kept_not_that_the_model_is_blind():
    from alice.providers.router import NO_VISION_IMAGE, SAVED_IMAGE

    shot = {"role": "user", "_image": True, "content": [
        {"type": "text", "text": "[image returned by the generate_image tool]"},
        {"type": "image_url", "image_url": {"url": "data:image/png;base64,AAAA"}}]}
    msgs = [{"role": "system", "content": "sys"}, {"role": "user", "content": "draw a boat"}, shot]
    session.save("img-chat-1", msgs, Path("."))
    _sid, loaded = session.load("img-chat-1")
    assert loaded[-1]["content"] == f"[image returned by the generate_image tool]\n{SAVED_IMAGE}"
    assert loaded[-1]["_image"] is True
    # a chat saved before the change: its old note is read as what it was
    old = {"role": "user", "_image": True, "content": f"[image returned by the read_file tool]\n{NO_VISION_IMAGE}"}
    session.save("img-chat-2", [msgs[0], old], Path("."))
    assert NO_VISION_IMAGE not in session.load("img-chat-2")[1][-1]["content"]
