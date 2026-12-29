"""Pictures of an opened chat: only the user's own, only from the chat itself."""

from __future__ import annotations

import base64

from alice.app import attachments, chat_pictures
from alice.app.server import display_history

PNG = b"\x89PNG\r\n\x1a\ninvented"
URL = "data:image/png;base64," + base64.b64encode(PNG).decode()


def _said(content, **more):
    return {"role": "user", "content": content, "_display": "look", **more}


def test_a_chat_in_memory_shows_the_picture_and_a_screenshot_never():
    said = _said([{"type": "text", "text": "look"}, {"type": "image_url", "image_url": {"url": URL}}], _user_images=1)
    assert display_history([{"role": "system"}, said])[0]["pictures"] == {"at": 1, "n": 1}
    assert chat_pictures.data_url(said, 0) == URL
    assert chat_pictures.data_url(said, 1) == chat_pictures.data_url(said, -1) == ""
    screenshot = {"role": "user", "content": said["content"], "_image": True}
    assert chat_pictures.sources(screenshot) == []


def test_a_saved_chat_shows_only_kept_picture_files(tmp_path, monkeypatch):
    monkeypatch.setenv("ALICE_HOME", str(tmp_path))
    kept = attachments.keep("cat.png", PNG)
    outside = tmp_path / "cat.png"
    outside.write_bytes(PNG)
    said = _said("look\n[image]", _user_images=1, _pictures=[str(outside), str(kept)])
    assert chat_pictures.sources(said) == [kept]
    assert chat_pictures.data_url(said, 0) == URL
    kept.write_bytes(b"<svg/>")  # not a picture by its bytes: not handed out
    assert chat_pictures.data_url(said, 0) == ""
    gone = _said("look\n[image]", _user_images=1)
    item = display_history([{"role": "system"}, gone])[0]
    assert item["n_images"] == 1 and "pictures" not in item
