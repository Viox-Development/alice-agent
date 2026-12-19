"""An incoming tombstone deletes only the revision it deleted, never a newer local sign-in because of the clocks
(#1297)."""

from __future__ import annotations

import json
import os
import shutil
import time

from alice.sync import items
from alice.sync import logins as lg
from tests.test_sync_logins import CLAUDE, World, auth, put
from tests.test_account_client import fast_argon as fast_argon  # noqa: F401  (autouse fixture)


def _local(data: bytes, mtime: float) -> lg.Local:
    return lg.Local(lg._sha(lg.portable(data)), data, mtime, lg.expiry_of(data))


def test_one_keeps_a_changed_local_record_against_a_tombstone_from_a_faster_clock(tmp_path, monkeypatch):
    """The decision as in the issue: local revision differs from the synced one, local mtime 9600 and now 9610, a
    remote tombstone at 10000 from a peer whose clock runs ahead."""
    w = World(tmp_path)
    w.pc1.auths.folder.mkdir(parents=True)
    calls: list[str] = []
    monkeypatch.setattr(w.pc1.auths, "delete", lambda name: calls.append("delete here"))
    monkeypatch.setattr(lg, "_put", lambda *a, **k: calls.append("send"))
    old = lg._sha(auth())
    mine = _local(auth("fresh"), 9600)
    tomb = lg.Record(CLAUDE, "cloud", True, at=10000, base=old)
    synced = {CLAUDE: old}
    w.pc1._one(CLAUDE, mine, tomb, synced, w.ios(), {"moves": {}, "env": []}, {"applied": {}}, 9610, lg.Report())
    assert calls == ["send"] and synced[CLAUDE] == mine.sha


def test_a_sign_in_whose_sync_was_delayed_survives_a_later_delete(tmp_path):
    w = World(tmp_path)
    put(w.pc1, CLAUDE, auth())
    w.everyone()
    # pc1 signs in again, but its sync does not run for a while (asleep, offline): the file is older than the delete
    put(w.pc1, CLAUDE, auth("again"), mtime=time.time() - 3600)
    os.remove(w.pc2.auths.folder / CLAUDE)
    w.run(w.pc2)  # pc2 deletes the old login: a tombstone naming its revision
    item = json.loads(items.read(w.cloud, lg.PROV + CLAUDE))
    assert item["deleted"] is True and item["base"] == lg._sha(auth())
    w.run(w.pc1, w.server, w.pc2)
    assert w.files(w.pc1)[CLAUDE] == w.files(w.server)[CLAUDE] == w.files(w.pc2)[CLAUDE] == auth("again")


def test_the_deleted_revision_goes_even_where_nothing_was_synced(tmp_path):
    w = World(tmp_path)
    put(w.pc1, CLAUDE, auth())
    w.everyone()
    os.remove(w.pc2.auths.folder / CLAUDE)
    w.run(w.pc2)
    shutil.rmtree(w.pc1.home)  # pc1 lost its sync state: its copy counts as not synced, but it is the deleted one
    w.run(w.pc1)
    assert CLAUDE not in w.files(w.pc1)
    assert json.loads(items.read(w.cloud, lg.PROV + CLAUDE))["deleted"] is True


def test_a_tombstone_written_before_base_still_goes_by_the_times(tmp_path):
    w = World(tmp_path)
    put(w.pc1, CLAUDE, auth("x"), mtime=time.time() - 3600)
    w.run(w.pc1)
    now = time.time()
    items.write_json(w.cloud, lg.PROV + CLAUDE, {"v": 1, "name": CLAUDE, "deleted": True, "at": now, "by": "pc:old"})
    put(w.pc1, CLAUDE, auth("y"), mtime=now - 3600)  # changed here, but long before the delete
    w.run(w.pc1)
    assert CLAUDE not in w.files(w.pc1)


def test_a_malformed_base_is_ignored():
    rec = lg.parse_record(lg.PROV + CLAUDE, "cloud", {"v": 1, "name": CLAUDE, "deleted": True, "at": 5,
                                                      "base": "../not-a-sha"}, now=10)
    assert rec is not None and rec.deleted and rec.base == ""
    sha = lg._sha(auth())
    rec = lg.parse_record(lg.PROV + CLAUDE, "cloud", {"v": 1, "name": CLAUDE, "deleted": True, "at": 5,
                                                      "base": sha}, now=10)
    assert rec is not None and rec.base == sha
