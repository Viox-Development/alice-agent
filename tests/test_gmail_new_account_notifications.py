"""Gmail notifications: an account connected later only has its mail recorded on its first check, like the very
first check does, instead of reporting every important mail already in it."""

from __future__ import annotations

import json
import time

from alice.connect import store
from alice.tools import gmail
from tests.conftest import make_config


class Resp:
    def __init__(self, data):
        self._data, self.status_code = data, 200
        self.content = json.dumps(data).encode()
        self.text = json.dumps(data)

    def json(self):
        return self._data


class Client:
    def __init__(self):
        self.boxes = {}

    def request(self, method, url, headers=None, timeout=None, params=None, json=None):
        box = self.boxes[headers["Authorization"].split()[-1]]
        path = url.split("/users/me", 1)[1]
        if path == "/messages":
            return Resp({"messages": [{"id": m} for m in box]})
        mid = path.split("/")[2]
        return Resp({"id": mid, "payload": {"headers": [{"name": "From", "value": "Biri <b@x.com>"},
                                                        {"name": "Subject", "value": box[mid]}]}})


def connect(name, client, box):
    store.save("gmail:" + name, access_token="tok-" + name, expires_at=time.time() + 3600)
    client.boxes["tok-" + name] = box


def cfg():
    return make_config({"brain": ["a:m"]})


def test_a_new_account_is_only_recorded_on_its_first_check():
    client = Client()
    connect("kisisel", client, {"k1": "Eski"})
    assert gmail.new_important(cfg(), client) == []  # very first check: only remember
    connect("okul", client, {"o1": "Dünkü duyuru", "o2": "Geçen haftaki"})
    assert gmail.new_important(cfg(), client) == []  # okul's existing mail is not news
    client.boxes["tok-okul"]["o3"] = "Yeni"
    assert gmail.new_important(cfg(), client) == ["okul: Biri — Yeni"]


def test_an_account_whose_first_search_fails_is_recorded_when_it_works():
    client = Client()
    connect("kisisel", client, {"k1": "Eski"})
    gmail.new_important(cfg(), client)
    connect("okul", client, {"o1": "Eski okul"})
    real = client.request

    def failing(method, url, headers=None, **kw):
        if headers["Authorization"] == "Bearer tok-okul":
            raise RuntimeError("offline")
        return real(method, url, headers=headers, **kw)

    client.request = failing
    assert gmail.new_important(cfg(), client) == []
    client.request = real
    assert gmail.new_important(cfg(), client) == []  # first successful check of okul only records
    client.boxes["tok-kisisel"]["k2"] = "Yeni kişisel"
    assert gmail.new_important(cfg(), client) == ["kisisel: Biri — Yeni kişisel"]
