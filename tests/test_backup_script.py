"""The server's backup script (scripts/server/alice-backup, #1280) in its test mode: consistent SQLite copies of live
databases without their -wal/-shm files, the restore check, local retention and the optional off-box copy. Linux only;
stand-ins for zstd and age are used when the real ones aren't installed."""
from __future__ import annotations

import os
import shutil
import sqlite3
import subprocess
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[1]
SCRIPT = REPO / "scripts" / "server" / "alice-backup"

pytestmark = pytest.mark.skipif(not sys.platform.startswith("linux") ,
                                reason="the backup script runs on the Linux server (bash, age, GNU tar)")

# zstd's command lines as the script uses them, for machines without zstd: the "compression" is a copy.
FAKE_ZSTD = r"""#!/bin/bash
if [[ " $* " == *" -d "* ]]; then exec cat; fi
in=${@: -3:1} out=${@: -1}
exec cp -- "$in" "$out"
"""

# age and age-keygen, as the script calls them, for machines without them: the "encryption" is a header.
FAKE_AGE = r"""#!/bin/bash
if [[ $1 == -d ]]; then [[ $(head -c 4 "$4") == AGE: ]] || exit 1; exec tail -c +5 "$4"; fi
{ printf AGE:; cat "$6"; } >"$5"
"""
FAKE_KEYGEN = r"""#!/bin/bash
echo age1standin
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
    if shutil.which("age") and shutil.which("age-keygen"):
        subprocess.run(["age-keygen", "-o", str(etc / "backup.identity")], check=True, capture_output=True)
    else:
        (etc / "backup.identity").write_text("AGE-SECRET-KEY-1STANDIN\n", encoding="utf-8")
        for name, text in (("age", FAKE_AGE), ("age-keygen", FAKE_KEYGEN)):
            (bin_ / name).write_text(text, encoding="utf-8")
            (bin_ / name).chmod(0o755)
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


def unpack(box, name="alice-2026-12-19.tar.zst.age") -> Path:
    out = box.tmp / "restored"
    r = box("unpack", str(box.backups / name), str(out))
    assert r.returncode == 0, r.stderr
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
            "accounts/acc_1/notes.txt", "accounts/acc_1/odd.db"} <= names
    assert not [n for n in names if n.endswith(("-wal", "-shm", "-journal")) or "/cache/" in n], names
    key = (box.etc / "device.key").read_bytes()
    assert not [p for p in out.rglob("*") if p.is_file() and key in p.read_bytes()]  # never beside what it opens
    assert box("unpack", str(box.backups / "alice-2026-12-19.tar.zst.age"), str(out)).returncode == 2  # not over a folder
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
    bad = box.backups / "alice-2026-12-18.tar.zst.age"
    bad.write_bytes(b"age-encryption.org/v1\n" + os.urandom(64))
    os.utime(bad, (2_000_000_000, 2_000_000_000))  # now the newest
    r = box("verify")
    assert r.returncode == 2 and "can't be decrypted" in r.stderr
    assert box("verify", str(box.backups / "alice-2026-12-19.tar.zst.age")).returncode == 0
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
    assert r.returncode == 3 and "integrity_check" in r.stderr
    assert (box.backups / "alice-2026-12-19.tar.zst.age").exists()  # one bad account doesn't stop the backups


def test_a_new_backup_that_cant_be_restored_keeps_the_old_ones(box):
    old = box.backups / "alice-2026-12-18.tar.zst.age"
    old.write_bytes(b"older backup")
    real = shutil.which("age", path=f"{box.tmp / 'bin'}{os.pathsep}{os.environ.get('PATH', '')}")
    if Path(real).parent == box.tmp / "bin":
        real = str(Path(real).rename(box.tmp / "real-age"))
    (box.tmp / "bin" / "age").write_text(f'#!/bin/bash\n[[ $1 == -d ]] && exit 1\nexec {real} "$@"\n', encoding="utf-8")
    (box.tmp / "bin" / "age").chmod(0o755)
    r = box()
    assert r.returncode == 2 and "older backups are kept" in r.stderr
    assert old.read_bytes() == b"older backup"
    assert sorted(p.name for p in box.backups.iterdir()) == [old.name]


def test_old_local_backups_are_pruned(box):
    old, recent = box.backups / "alice-2026-12-01.tar.zst.age", box.backups / "alice-2026-12-15.tar.zst.age"
    for p, age in ((old, 8), (recent, 4)):
        p.write_bytes(b"x")
        t = p.stat().st_mtime - age * 86400
        os.utime(p, (t, t))
    assert box().returncode == 0
    assert not old.exists() and recent.exists()


@pytest.mark.skipif(shutil.which("age") is None, reason="needs the real age")
def test_a_changed_backup_doesnt_open(box):
    live_db(box.home / "accounts" / "a" / "core.db", 500).close()
    assert box().returncode == 0
    file = box.backups / "alice-2026-12-19.tar.zst.age"
    whole = file.read_bytes()
    for at in (len(whole) // 2, len(whole) - 1):
        file.write_bytes(whole[:at] + bytes([whole[at] ^ 1]) + whole[at + 1:])
        assert box("verify").returncode == 2
    file.write_bytes(whole[:-40])  # cut off
    assert box("verify").returncode == 2


def test_the_kit_brings_both_keys_to_a_new_machine(box):
    live_db(box.home / "accounts" / "a" / "core.db", 10).close()
    assert box().returncode == 0
    kit = box("kit")
    assert kit.returncode == 0, kit.stderr
    assert (box.etc / "kit-shown").exists()
    (box.tmp / "kit.txt").write_text(kit.stdout.replace("\n", "\r\n"), encoding="utf-8")  # saved on a Windows PC
    keys = [(box.etc / n).read_bytes() for n in ("device.key", "backup.identity")]
    (box.etc / "backup.identity").unlink()
    (box.etc / "device.key").chmod(0o600)
    (box.etc / "device.key").write_bytes(os.urandom(32))  # what a first deploy on the new machine made
    assert box("verify").returncode == 2
    r = box("load-kit", str(box.tmp / "kit.txt"))
    assert r.returncode == 0, r.stderr
    assert (box.etc / "device.key").read_bytes() == keys[0]
    assert (box.etc / "backup.identity").read_bytes().split()[-1:] == keys[1].split()[-1:]
    assert len(list(box.etc.glob("device.key.before-kit-*"))) == 1  # set aside, not lost
    assert box("verify").returncode == 0
    (box.tmp / "other.txt").write_text("hello\n", encoding="utf-8")
    assert box("load-kit", str(box.tmp / "other.txt")).returncode == 2


def test_the_off_box_copy_is_off_unless_configured(box):
    assert box().returncode == 0
    assert not (box.tmp / "rclone").exists()
    (box.etc / "backup.conf").write_text("# off-box copy\nrclone_remote = oci:alice-backups\nkeep_days=21\n",
                                         encoding="utf-8")
    r = box()
    assert r.returncode == 0, r.stderr
    calls = (box.tmp / "rclone").read_text(encoding="utf-8").splitlines()
    second = next(p for p in box.backups.iterdir() if p.name.startswith("alice-2026-12-19-"))
    assert calls[0] == f"--config {box.etc / 'rclone.conf'} copy {second} " \
                       "oci:alice-backups"
    assert calls[1].endswith("delete oci:alice-backups --min-age 21d --include alice-*.tar.zst.{age,enc}")
    r = box(RCLONE_FAIL="1")
    assert r.returncode == 2 and "off-box copy" in r.stderr
    assert (box.backups / "alice-2026-12-19.tar.zst.age").exists()  # the local backup is there anyway


@pytest.mark.parametrize("line", ["rclone_remote=$(id):x", "keep_days=0", "nope=1", "rclone_config=relative",
                                  "just text"])
def test_a_bad_config_line_stops_the_run(box, line):
    (box.etc / "backup.conf").write_text(line + "\n", encoding="utf-8")
    r = box()
    assert r.returncode == 2 and "backup.conf" in r.stderr
    assert not list(box.backups.iterdir())


def test_a_second_backup_of_a_day_never_replaces_the_first(box):
    live_db(box.home / "accounts" / "a" / "core.db", 10).close()
    assert box().returncode == 0
    first = (box.backups / "alice-2026-12-19.tar.zst.age").read_bytes()
    assert box().returncode == 0
    names = sorted(p.name for p in box.backups.iterdir())
    assert len(names) == 2 and names[1] == "alice-2026-12-19.tar.zst.age" and names[0].startswith("alice-2026-12-19-")
    assert (box.backups / names[1]).read_bytes() == first


def test_files_being_written_dont_stop_the_backup(box):
    log = box.home / "accounts" / "a" / "tools.log"
    log.parent.mkdir(parents=True)
    log.write_bytes(b"x" * 30_000_000)
    (log.parent / "core.log").write_text("left out", encoding="utf-8")
    writer = subprocess.Popen(["bash", "-c", f"while :; do printf xxxxxxxxxxxxxxxx >>'{log}'; done"])
    try:
        for _ in range(3):
            r = box()
            assert r.returncode == 0, r.stderr
    finally:
        writer.kill()
        writer.wait()
    out = unpack(box)
    assert (out / "accounts" / "a" / "tools.log").stat().st_size >= 30_000_000
    assert not (out / "accounts" / "a" / "core.log").exists()


def test_an_attached_file_is_never_taken_for_a_database(box):
    f = box.home / "accounts" / "a" / "attachments" / "x.db"
    f.parent.mkdir(parents=True)
    f.write_bytes(b"SQLite format 3\0" + os.urandom(5000))
    r = box()
    assert r.returncode == 0, r.stderr
    assert (unpack(box) / "accounts" / "a" / "attachments" / "x.db").read_bytes() == f.read_bytes()


@pytest.mark.parametrize("how", ["utf-16", "utf-8-sig", "utf-16-be"])
def test_a_kit_saved_by_windows_powershell_loads(box, how):
    kit = box("kit").stdout.replace("\n", "\r\n")
    key = (box.etc / "device.key").read_bytes()
    (box.tmp / "kit.txt").write_bytes((b"\xfe\xff" if how == "utf-16-be" else b"") + kit.encode(how))
    (box.etc / "device.key").chmod(0o600)
    (box.etc / "device.key").write_bytes(os.urandom(32))
    r = box("load-kit", str(box.tmp / "kit.txt"))
    assert r.returncode == 0, r.stderr
    assert (box.etc / "device.key").read_bytes() == key


def test_what_a_cut_off_run_left_goes_and_nothing_stays_behind(box):
    (box.backups / ".work-old").mkdir()
    (box.backups / ".work-old" / "data.tar").write_bytes(b"x")
    assert box().returncode == 0
    assert [p.name for p in box.backups.iterdir()] == ["alice-2026-12-19.tar.zst.age"]
