"""Samsung TV remote: a valid JSON message that isn't an object (null, a list, a number) is skipped like bad JSON."""

from __future__ import annotations

import json
import sys
import types

import pytest

from alice.home import samsung


class WS:
    def __init__(self, raw):
        self.raw = list(raw)
        self.sent = []

    def recv(self, timeout=None):
        if not self.raw:
            raise TimeoutError
        return self.raw.pop(0)

    def send(self, data):
        self.sent.append(data)

    def close(self):
        pass


def use(monkeypatch, raw):
    mod = types.ModuleType("websockets.sync.client")
    mod.connect = lambda *a, **k: WS(raw)
    monkeypatch.setitem(sys.modules, "websockets.sync.client", mod)


CONNECT = json.dumps({"event": "ms.channel.connect", "data": {"token": "42"}})


@pytest.mark.parametrize("odd", ["null", "[1, 2]", "7", '"hello"'])
def test_connect_still_succeeds_after_an_odd_message(monkeypatch, odd):
    use(monkeypatch, [odd, CONNECT])
    with samsung.Remote("tv") as r:
        pass
    assert r.token == "42"


@pytest.mark.parametrize("odd", ["null", "[]"])
def test_app_list_still_arrives_after_an_odd_message(monkeypatch, odd):
    apps = [{"name": "Exxen", "appId": "e"}]
    use(monkeypatch, [CONNECT, odd, json.dumps({"event": "ed.installedApp.get", "data": {"data": apps}})])
    with samsung.Remote("tv") as r:
        assert r.installed_apps() == apps
