"""A login deleted on a stale device must not delete a newer copy another device wrote meanwhile (#1296)."""

from __future__ import annotations

import json
import os

from alice.sync import items
from alice.sync import logins as lg
from tests.test_sync_logins import CLAUDE, World, auth, put
from tests.test_account_client import fast_argon as fast_argon  # noqa: F401  (autouse fixture)


def test_a_delete_on_a_stale_pc_keeps_the_login_changed_elsewhere(tmp_path):
    w = World(tmp_path)
    put(w.pc1, CLAUDE, auth())
    w.everyone()
    # pc1 refreshes the token and sends it up; pc2 (not synced since) deletes its old copy
    put(w.pc1, CLAUDE, auth("rt-2", "2026-12-20T10:00:00Z"))
    w.run(w.pc1)
    os.remove(w.pc2.auths.folder / CLAUDE)
    report = w.pc2.run(w.ios(), scope="acc")
    assert report.deleted_everywhere == [] and report.taken == [CLAUDE]
    item = json.loads(items.read(w.cloud, lg.PROV + CLAUDE))
    assert not item.get("deleted")
    w.everyone()
    want = auth("rt-2", "2026-12-20T10:00:00Z")
    assert w.files(w.pc1)[CLAUDE] == w.files(w.pc2)[CLAUDE] == w.files(w.server)[CLAUDE] == want


def test_a_delete_of_the_unchanged_login_still_reaches_everyone(tmp_path):
    w = World(tmp_path)
    put(w.pc1, CLAUDE, auth())
    w.everyone()
    os.remove(w.pc2.auths.folder / CLAUDE)
    report = w.pc2.run(w.ios(), scope="acc")
    assert report.deleted_everywhere == [CLAUDE]
    w.everyone()
    assert CLAUDE not in w.files(w.pc1) and CLAUDE not in w.files(w.server)


def test_one_records_no_tombstone_for_a_changed_remote_record(tmp_path, monkeypatch):
    """The decision itself, as in the issue: previous synced revision "old", nothing here, a live remote "new"."""
    w = World(tmp_path)
    w.pc1.auths.folder.mkdir(parents=True)
    calls: list[str] = []
    monkeypatch.setattr(lg, "_tombstone", lambda *a, **k: calls.append("tombstone"))
    monkeypatch.setattr(w.pc1.auths, "write", lambda *a, **k: calls.append("write"))
    r = lg.Record(CLAUDE, "cloud", False, auth("new"), "new-remote", mtime=1.0)
    synced = {CLAUDE: "old"}
    w.pc1._one(CLAUDE, None, r, synced, w.ios(), {"moves": {}, "env": []}, {"applied": {}}, 100.0, lg.Report())
    assert calls == ["write"] and synced[CLAUDE] == "new-remote"
    # the remote copy is still the one this PC last synced: the delete goes everywhere, as before
    calls.clear()
    synced = {CLAUDE: "new-remote"}
    w.pc1._one(CLAUDE, None, r, synced, w.ios(), {"moves": {}, "env": []}, {"applied": {}}, 100.0, lg.Report())
    assert calls == ["tombstone"] and CLAUDE not in synced
