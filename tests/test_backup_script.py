"""The server's backup script (scripts/server/alice-backup, #1280) in its test mode: consistent SQLite copies of live
databases without their -wal/-shm files, the restore check, local retention and the optional off-box copy. Linux only;
a stand-in zstd is used when the real one isn't installed."""
from __future__ import annotations

import os
import shutil
import sqlite3
import subprocess
import sys
import tarfile
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[1]
SCRIPT = REPO / "scripts" / "server" / "alice-backup"

pytestmark = pytest.mark.skipif(not sys.platform.startswith("linux") or shutil.which("openssl") is None,
                                reason="the backup script runs on the Linux server (bash, openssl, GNU tar)")

# zstd's command lines as the script uses them, for machines without zstd: the "compression" is a copy.
FAKE_ZSTD = r"""#!/bin/bash
if [[ " $* " == *" -d "* ]]; then exec cat; fi
in=${@: -3:1} out=${@: -1}
exec cp -- "$in" "$out"
"""

FAKE_RCLONE = r"""#!/bin/bash
echo "$*" >>"$RCLONE_LOG"
[[ -z ${RCLONE_FAIL:-} ]]
"""


@pytest.fixture
def box(tmp_path):
    home, etc, backups, bin_ = (tmp_path / n for n in ("home", "etc", "backups", "bin"))
    for d in (home, etc, backups, bin_):
        d.mkdir()
    (etc / "device.key").write_bytes(os.urandom(32))
    (etc / "backup.key").write_text("test-backup-key-0000\n", encoding="utf-8")
    if shutil.which("zstd") is None:
        (bin_ / "zstd").write_text(FAKE_ZSTD, encoding="utf-8")
        (bin_ / "zstd").chmod(0o755)
    (bin_ / "rclone").write_text(FAKE_RCLONE, encoding="utf-8")
    (bin_ / "rclone").chmod(0o755)
    env = {**os.environ, "ALICE_BACKUP_TEST": "1", "ALICE_BACKUP_HOME": str(home), "ALICE_BACKUP_ETC": str(etc),
           "ALICE_BACKUP_DIR": str(backups), "ALICE_BACKUP_DATE": "2026-12-19", "RCLONE_LOG": str(tmp_path / "rclone"),
           "PATH": f"{bin_}{os.pathsep}{os.environ.get('PATH', '')}"}

    def run(*args, **extra):
        return subprocess.run(["bash", str(SCRIPT), *args], env={**env, **extra}, capture_output=True, text=True,
                              timeout=120)

    run.home, run.etc, run.backups, run.tmp = home, etc, backups, tmp_path  # type: ignore[attr-defined]
    return run


def live_db(path: Path, rows: int) -> sqlite3.Connection:
    """A WAL database whose last rows are only in its -wal file, held open like an account core holds it."""
    path.parent.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(path)
    con.execute("PRAGMA journal_mode=WAL")
    con.execute("PRAGMA wal_autocheckpoint=0")
    con.execute("CREATE TABLE t (n INTEGER)")
    con.executemany("INSERT INTO t VALUES (?)", [(i,) for i in range(rows)])
    con.commit()
    return con


def unpack(box, name="alice-2026-12-19.tar.zst.enc") -> Path:
    out = box.tmp / "restored"
    out.mkdir()
    enc = subprocess.run(["openssl", "enc", "-d", "-aes-256-cbc", "-pbkdf2", "-iter", "200000", "-pass",
                          f"file:{box.etc / 'backup.key'}", "-in", str(box.backups / name)], capture_output=True,
                         check=True).stdout
    zstd = shutil.which("zstd")
    raw = subprocess.run([zstd, "-q", "-d", "-c"], input=enc, capture_output=True, check=True).stdout if zstd else enc
    (box.tmp / "data.tar").write_bytes(raw)
    with tarfile.open(box.tmp / "data.tar") as tar:
        tar.extractall(out, filter="data")
    return out


def test_live_databases_are_copied_consistently_without_their_wal(box):
    acc = box.home / "accounts" / "acc_1"
    cores = [live_db(acc / "core.db", 300), live_db(acc / "cloud-chats.sqlite3", 5),
             live_db(box.home / "server" / "accounts.sqlite3", 2)]
    assert (acc / "core.db-wal").stat().st_size > 0  # the rows are still in the WAL
    (acc / "notes.txt").write_text("kept", encoding="utf-8")
    (acc / "odd.db").write_text("not a database", encoding="utf-8")
    (acc / "cache").mkdir()
    (acc / "cache" / "big.bin").write_bytes(b"x" * 100)
    try:
        r = box()
        assert r.returncode == 0, r.stderr
        assert "restore-checked" in r.stdout
    finally:
        for c in cores:
            c.close()
    out = unpack(box)
    names = {p.relative_to(out).as_posix() for p in out.rglob("*") if p.is_file()}
    assert {"accounts/acc_1/core.db", "accounts/acc_1/cloud-chats.sqlite3", "server/accounts.sqlite3",
            "accounts/acc_1/notes.txt", "accounts/acc_1/odd.db", "device.key"} <= names
    assert not [n for n in names if n.endswith(("-wal", "-shm", "-journal")) or "/cache/" in n], names
    assert (out / "device.key").read_bytes() == (box.etc / "device.key").read_bytes()
    con = sqlite3.connect(out / "accounts" / "acc_1" / "core.db")
    assert con.execute("SELECT count(*) FROM t").fetchone() == (300,)  # the WAL's rows are in the copy
    assert con.execute("PRAGMA integrity_check").fetchone() == ("ok",)
    con.close()
    assert (out / "accounts" / "acc_1" / "odd.db").read_text(encoding="utf-8") == "not a database"


def test_verify_restores_the_newest_backup_and_catches_damage(box):
    live_db(box.home / "accounts" / "a" / "core.db", 10).close()
    assert box().returncode == 0
    r = box("verify")
    assert r.returncode == 0, r.stderr
    assert "1 databases ok" in r.stdout
    bad = box.backups / "alice-2026-12-18.tar.zst.enc"
    bad.write_bytes(b"Salted__" + os.urandom(64))
    os.utime(bad, (2_000_000_000, 2_000_000_000))  # now the newest
    r = box("verify")
    assert r.returncode == 2 and "can't be decrypted" in r.stderr
    assert box("verify", str(box.backups / "alice-2026-12-19.tar.zst.enc")).returncode == 0
    assert box("verify", str(box.tmp / "missing")).returncode == 2


def test_a_damaged_database_is_reported_but_backed_up(box):
    db = box.home / "accounts" / "a" / "core.db"
    live_db(db, 2000).close()
    con = sqlite3.connect(db)
    con.execute("PRAGMA journal_mode=DELETE")
    con.close()
    data = bytearray(db.read_bytes())
    data[4096 + 3:4096 + 5] = b"\xff\xff"  # page 2 (the table's rows): a cell count far past the page
    db.write_bytes(bytes(data))
    r = box()
    assert r.returncode == 1 and "integrity_check" in r.stderr
    assert (box.backups / "alice-2026-12-19.tar.zst.enc").exists()  # one bad account doesn't stop the backups


def test_a_new_backup_that_cant_be_restored_keeps_the_old_ones(box):
    old = box.backups / "alice-2026-12-18.tar.zst.enc"
    old.write_bytes(b"older backup")
    (box.tmp / "bin" / "openssl").write_text('#!/bin/bash\n[[ " $* " == *" -d "* ]] && exit 1\n'
                                             f'exec {shutil.which("openssl")} "$@"\n', encoding="utf-8")
    (box.tmp / "bin" / "openssl").chmod(0o755)
    r = box()
    assert r.returncode == 2 and "older backups are kept" in r.stderr
    assert old.read_bytes() == b"older backup"
    assert sorted(p.name for p in box.backups.iterdir()) == [old.name]


def test_old_local_backups_are_pruned(box):
    old, recent = box.backups / "alice-2026-12-01.tar.zst.enc", box.backups / "alice-2026-12-15.tar.zst.enc"
    for p, age in ((old, 8), (recent, 4)):
        p.write_bytes(b"x")
        t = p.stat().st_mtime - age * 86400
        os.utime(p, (t, t))
    assert box().returncode == 0
    assert not old.exists() and recent.exists()


def test_the_off_box_copy_is_off_unless_configured(box):
    assert box().returncode == 0
    assert not (box.tmp / "rclone").exists()
    (box.etc / "backup.conf").write_text("# off-box copy\nrclone_remote = oci:alice-backups\nkeep_days=21\n",
                                         encoding="utf-8")
    r = box()
    assert r.returncode == 0, r.stderr
    calls = (box.tmp / "rclone").read_text(encoding="utf-8").splitlines()
    assert calls[0] == f"--config {box.etc / 'rclone.conf'} copy {box.backups / 'alice-2026-12-19.tar.zst.enc'} " \
                       "oci:alice-backups"
    assert calls[1].endswith("delete oci:alice-backups --min-age 21d --include alice-*.tar.zst.enc")
    r = box(RCLONE_FAIL="1")
    assert r.returncode == 2 and "off-box copy" in r.stderr
    assert (box.backups / "alice-2026-12-19.tar.zst.enc").exists()  # the local backup is there anyway


@pytest.mark.parametrize("line", ["rclone_remote=$(id):x", "keep_days=0", "nope=1", "rclone_config=relative",
                                  "just text"])
def test_a_bad_config_line_stops_the_run(box, line):
    (box.etc / "backup.conf").write_text(line + "\n", encoding="utf-8")
    r = box()
    assert r.returncode == 2 and "backup.conf" in r.stderr
    assert not list(box.backups.iterdir())
