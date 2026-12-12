"""Leftover Turkish text in the home tools: the TV search result and the android device parameter read in English."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

from alice.home import net, samsung
from alice.tools.base import ToolContext
from alice.tools.home import Android, SamsungTV


def test_tv_find_result_is_english(monkeypatch, tmp_path):
    monkeypatch.setattr(net, "scan_port", lambda port: ["192.168.1.30"])
    monkeypatch.setattr(samsung, "info", lambda ip, timeout=3: {"device": {"name": "Living room"}})
    monkeypatch.setattr(samsung, "is_samsung", lambda d: True)
    ctx = ToolContext(cwd=Path(tmp_path), config=SimpleNamespace(data={}))
    out = SamsungTV().run(ctx, "find").text
    assert out.startswith("Samsung TVs found: 192.168.1.30 (Living room).")
    assert "Bulunan" not in out


def test_android_device_parameter_description_is_english():
    assert Android().parameters["properties"]["device"]["description"] == "Which device."
