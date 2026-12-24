"""Settings without a terminal (#1158, item 7): what the window used to send to a terminal is a button or a form now.
Services adds a service definition (it was `alice connect <name> --new`), the phone page installs the QR code package
(it was `pip install qrcode`), and Core's line no longer shows the process id."""

from __future__ import annotations

import re
from pathlib import Path

import pytest

from alice.app import system
from alice.connect import cli as ccli
from alice.connect import manifest as mf

STATIC = Path(__file__).resolve().parents[1] / "alice" / "app" / "static"
SETTINGS = {f.name: f.read_text(encoding="utf-8") for f in STATIC.glob("settings*.js")}


def test_no_settings_page_sends_you_to_a_terminal():
    for name, src in SETTINGS.items():
        for bad in ("alice connect <name> --new", "pip install", "in a terminal"):
            assert bad not in src, (name, bad)
    assert "· pid ${c.pid}" not in SETTINGS["settings-system.js"]


def test_a_new_service_definition_is_written_once(tmp_path, monkeypatch):
    monkeypatch.setattr(mf, "user_dir", lambda: tmp_path / "connect")
    p = ccli.new_definition("weather")
    assert p == (tmp_path / "connect" / "weather.toml").resolve()  # resolved: /var is /private/var on macOS
    text = p.read_text(encoding="utf-8")
    assert 'name = "weather"' in text and 'env = "WEATHER_API_KEY"' in text
    p.write_text("mine", encoding="utf-8")
    with pytest.raises(FileExistsError):
        ccli.new_definition("weather")
    assert p.read_text(encoding="utf-8") == "mine"  # never overwritten


@pytest.mark.parametrize("name", ["", "../evil", "a/b", "Weather Map", "x" * 40, ".hidden", "-x", "a\\b", "café"])
def test_a_name_that_isnt_a_plain_word_is_refused(tmp_path, monkeypatch, name):
    monkeypatch.setattr(mf, "user_dir", lambda: tmp_path / "connect")
    with pytest.raises(ValueError):
        ccli.new_definition(name)
    assert not (tmp_path / "connect").exists() or not any((tmp_path / "connect").iterdir())


def test_the_folder_check_holds_even_if_the_name_check_lets_a_path_through(tmp_path, monkeypatch):
    monkeypatch.setattr(mf, "user_dir", lambda: tmp_path / "connect")
    monkeypatch.setattr(ccli, "NAME", re.compile(r".*"))
    with pytest.raises(ValueError):
        ccli.new_definition("../evil")
    assert not (tmp_path / "evil.toml").exists()


def test_the_command_line_still_makes_one(tmp_path, monkeypatch):
    monkeypatch.setattr(mf, "user_dir", lambda: tmp_path / "connect")
    assert ccli.connect_cmd(["mysite", "--new"]) == 0
    assert (tmp_path / "connect" / "mysite.toml").is_file()
    assert ccli.connect_cmd(["mysite", "--new"]) == 1
    assert ccli.connect_cmd(["../up", "--new"]) == 2
    assert not (tmp_path / "up.toml").exists()


def test_a_definition_that_is_a_link_to_another_place_is_not_opened(tmp_path, monkeypatch):
    from alice.app import server

    home = tmp_path / "connect"
    home.mkdir()
    monkeypatch.setattr(mf, "user_dir", lambda: home)
    (tmp_path / "other.toml").write_text("x = 1", encoding="utf-8")
    try:
        (home / "notion.toml").symlink_to(tmp_path / "other.toml")
    except OSError:
        pytest.skip("no right to make links here")
    opened = []
    monkeypatch.setattr("alice.app.automations.open_file", opened.append)
    assert server.connect_new("notion")["ok"] is False and not opened
    assert (tmp_path / "other.toml").read_text(encoding="utf-8") == "x = 1"


class _State:
    """Just what the endpoint uses."""

    def __init__(self):
        self.opened = []


def test_the_services_page_adds_a_service_with_a_form_and_opens_it(tmp_path, monkeypatch):
    from alice.app import server

    monkeypatch.setattr(mf, "user_dir", lambda: tmp_path / "connect")
    opened = []
    monkeypatch.setattr("alice.app.automations.open_file", opened.append)
    r = server.connect_new("notion")
    assert r == {"ok": True, "path": str(tmp_path / "connect" / "notion.toml"), "created": True}
    assert opened == [tmp_path / "connect" / "notion.toml"]
    r = server.connect_new("notion")  # it is there: open it, don't write it again
    assert r["ok"] and r["created"] is False and len(opened) == 2
    r = server.connect_new("../x")
    assert r["ok"] is False and r["error"] and len(opened) == 2
    src = SETTINGS["settings-connect.js"]
    assert '"/api/connect/new"' in src and '_("Add a service")' in src


def test_the_qr_package_installs_from_the_phone_page_like_the_others():
    assert "qrcode" in system.PIP_NAMES and "qrcode" in {m for m, _why in system.OPTIONAL}
    src = SETTINGS["settings-connect.js"]
    assert re.search(r'api\("/api/system/action", \{ action: "install", name: "qrcode" \}\)', src)


def test_cores_process_id_is_only_in_the_tooltip():
    src = SETTINGS["settings-system.js"]
    assert re.search(r'\.title = _\("Process id: \{pid\}", \{ pid: c\.pid \}\)', src)
