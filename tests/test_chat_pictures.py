"""Pictures of an opened chat: only the user's own, only from the chat itself."""

from __future__ import annotations

import base64
import os

import pytest

from alice import hosts
from alice import session as sess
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


def test_pasted_pictures_stay_with_the_chat_and_go_with_it(tmp_path, monkeypatch):
    monkeypatch.setenv("ALICE_HOME", str(tmp_path))
    [path] = chat_pictures.keep("s1", [URL, "data:image/png;base64," + base64.b64encode(b"<svg/>").decode()])
    said = _said("look\n[image]", _user_images=1, _pictures=[path])  # as the message is after a restart
    assert chat_pictures.data_url(said, 0) == URL
    sess.delete_pictures("s1")
    assert chat_pictures.sources(said) == [] and not sess.pictures_path("s1").exists()


def test_a_chat_keeps_only_so_many_bytes_of_pictures(tmp_path, monkeypatch):
    monkeypatch.setenv("ALICE_HOME", str(tmp_path))
    monkeypatch.setattr(chat_pictures, "CHAT_MOST", len(PNG) + 2)
    [first] = chat_pictures.keep("s1", [URL])
    os.utime(first, (1, 1))
    other = "data:image/png;base64," + base64.b64encode(PNG + b"2").decode()
    [second] = chat_pictures.keep("s1", [other])
    assert [str(f) for f in sess.pictures_path("s1").iterdir()] == [second]


@pytest.mark.parametrize("name, value", [("place", hosts.WEB), ("this_host", hosts.CLOUD)])
def test_a_server_keeps_no_pasted_pictures(tmp_path, monkeypatch, name, value):
    monkeypatch.setenv("ALICE_HOME", str(tmp_path))
    monkeypatch.setattr(hosts, name, lambda: value)
    assert chat_pictures.keep("s1", [URL]) == [] and not sess.pictures_path("s1").exists()
