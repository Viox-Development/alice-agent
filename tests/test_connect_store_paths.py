"""The connection store's write failures (alice/connect/store.py): a failed replace leaves no temporary file
and keeps the old file, and a file system without permissions still saves."""

from __future__ import annotations

import pytest


def test_store_write_that_fails_leaves_no_temporary_file_and_keeps_the_old_one(monkeypatch):
    from alice.connect import store

    store.save("svc", token="old")
    monkeypatch.setattr(store.os, "replace", lambda a, b: (_ for _ in ()).throw(OSError("disk full")))
    with pytest.raises(OSError, match="disk full"):
        store.save("svc", token="new")
    assert store.get("svc") == {"token": "old"}
    assert [p.name for p in store.path().parent.glob(".connect-*")] == []


def test_store_write_survives_a_file_system_without_permissions(monkeypatch):
    from pathlib import Path

    from alice.connect import store

    def no_chmod(self, mode):
        raise OSError("not supported")

    monkeypatch.setattr(Path, "chmod", no_chmod)
    store.save("svc", token="t")
    assert store.get("svc") == {"token": "t"}
