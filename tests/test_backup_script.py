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


# ---------------------------------------------------------------------------------- ALICE in the browser: people's homes
@pytest.fixture
def web(box):
    """Two people's homes, and the root helper in its test mode as what puts one back."""
    root, tmp = box.tmp / "ws", box.tmp
    for name, value in {"root": root, "run_dir": tmp / "run", "podman": "/bin/true", "quota": "none", "app_slots": 3,
                        "app_seccomp": tmp / "none"}.items():
        with open(tmp / "ws.conf", "a", encoding="utf-8") as f:
            f.write(f"{name}={value}\n")
    helper = tmp / "helper"
    helper.write_text(f'#!/bin/bash\nALICE_WS_TEST=1 ALICE_WS_CONF={tmp / "ws.conf"} exec bash '
                      f'{REPO / "scripts" / "server" / "alice-ws"} "$@"\n', encoding="utf-8")
    helper.chmod(0o755)

    def run(*args, **extra):
        return box(*args, ALICE_BACKUP_WEB=str(root), ALICE_BACKUP_HELPER=str(helper), **extra)

    for acc in ("ada", "bo-b"):
        (root / f"app.{acc}" / ".alice").mkdir(parents=True)
        (root / f"app.{acc}" / "report.txt").write_text(acc, encoding="utf-8")
    run.root, run.box = root, box  # type: ignore[attr-defined]
    return run


not_root = pytest.mark.skipif(getattr(os, "geteuid", lambda: 1)() == 0, reason="alice-ws's test mode isn't for root")


@not_root
def test_a_persons_home_comes_back_as_it_was(web):
    home = web.root / "app.ada"
    con = live_db(home / ".alice" / "core.db", 300)
    (home / "notes").mkdir()
    (home / "notes" / "a b\n.txt").write_text("ğüş", encoding="utf-8")
    (home / "run.sh").write_text("#!/bin/sh\n", encoding="utf-8")
    (home / "run.sh").chmod(0o750)
    (home / "link").symlink_to("report.txt")
    for left_out in (".cache/x", "app/node_modules/y", ".alice/cache/z"):
        (home / left_out).parent.mkdir(parents=True)
        (home / left_out).write_text("again", encoding="utf-8")
    r = web("web")
    con.close()
    assert r.returncode == 0 and "2 backed up" in r.stdout, r.stderr
    file = web.box.backups / "web-ada-2026-12-19.tar.zst.age"
    assert file.stat().st_mode & 0o077 == 0 and b"SQLite" not in file.read_bytes()[4:20]
    assert "1 databases ok" in web("verify", str(file)).stdout

    (home / "report.txt").write_text("spoiled", encoding="utf-8")
    (home / "new").write_text("made after the backup", encoding="utf-8")
    (web.root / "app.bo-b" / "report.txt").write_text("not touched", encoding="utf-8")
    r = web("restore-web", str(file))
    assert r.returncode == 0 and "restored the app of ada" in r.stdout, r.stderr
    assert (home / "report.txt").read_text() == "ada" and (home / "notes" / "a b\n.txt").read_text(encoding="utf-8") == "ğüş"
    assert (home / "run.sh").stat().st_mode & 0o777 == 0o750 and os.readlink(home / "link") == "report.txt"
    assert home.stat().st_mode & 0o777 == 0o700
    con = sqlite3.connect(home / ".alice" / "core.db")
    assert con.execute("SELECT count(*) FROM t").fetchone() == (300,)
    con.close()
    names = {p.name for p in home.rglob("*")}
    assert not names & {"new", "x", "y", "z", "core.db-wal"}
    assert (web.root / "app.bo-b" / "report.txt").read_text() == "not touched"


@not_root
def test_a_backup_that_doesnt_open_changes_nothing(web):
    assert web("web").returncode == 0
    file = web.box.backups / "web-bo-b-2026-12-19.tar.zst.age"
    file.write_bytes(os.urandom(200))
    r = web("restore-web", str(file))
    assert r.returncode == 2 and "nothing was changed" in r.stderr
    assert (web.root / "app.bo-b" / "report.txt").read_text() == "bo-b"
    assert web("restore-web", str(web.box.backups / "alice-2026-12-19.tar.zst.age")).returncode == 2


def test_a_home_over_the_limit_keeps_what_alice_knows(web):
    (web.box.etc / "backup.conf").write_text("web_account_mb=2\n", encoding="utf-8")
    home = web.root / "app.ada"
    live_db(home / ".alice" / "core.db", 10).close()
    with open(home / "film.bin", "wb") as f:
        f.truncate(3 * 1024 ** 4)  # says 3 TB, takes nothing
    r = web("web")
    assert r.returncode == 3 and "ada has more than 2 MB" in r.stderr and "2 backed up" in r.stdout
    out = web.box.tmp / "out"
    assert web("unpack", str(web.box.backups / "web-ada-2026-12-19.tar.zst.age"), str(out)).returncode == 0
    assert (out / ".alice" / "core.db").exists() and not (out / "film.bin").exists()
    with open(home / ".alice" / "huge.db", "wb") as f:
        f.write(b"SQLite format 3\0")
        f.truncate(3 * 1024 ** 4)
    r = web("web")
    assert r.returncode == 3 and "no backup of ada" in r.stderr and "1 backed up" in r.stdout


def test_all_homes_together_take_a_limited_space(web):
    (web.box.etc / "backup.conf").write_text("web_total_mb=1\n", encoding="utf-8")
    for n, name in enumerate(("web-ada-2026-12-17", "web-bo-b-2026-12-17", "web-ada-2026-12-18", "web-gone-2026-12-18")):
        p = web.box.backups / f"{name}.tar.zst.age"
        p.write_bytes(b"x" * 500_000)
        t = p.stat().st_mtime - 86400 + n
        os.utime(p, (t, t))
    r = web("web")
    assert r.returncode == 0, r.stderr
    left = {p.name.removesuffix(".tar.zst.age") for p in web.box.backups.iterdir()}
    # the two oldest went; "gone" is that account's newest
    assert left == {"web-ada-2026-12-18", "web-gone-2026-12-18", "web-ada-2026-12-19", "web-bo-b-2026-12-19"}


def test_the_nightly_run_does_both_and_says_when_one_failed(web):
    assert web("nightly").returncode == 0
    assert {p.name for p in web.box.backups.iterdir()} == {
        "alice-2026-12-19.tar.zst.age", "web-ada-2026-12-19.tar.zst.age", "web-bo-b-2026-12-19.tar.zst.age"}
    (web.box.etc / "backup.conf").write_text("rclone_remote=oci:b\n", encoding="utf-8")
    r = web("nightly", RCLONE_FAIL="1")
    assert r.returncode == 2 and len(list(web.box.backups.glob("web-ada-*"))) == 2  # the first failure doesn't keep the second away
