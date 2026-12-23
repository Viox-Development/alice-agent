"""alice memory restore <folder> [--apply]: put notes from a copy back into ALICE's memory.

The folder is any copy of the vault's notes: one of ~/.alice/backups/kasa-care, a day of ~/.alice/sync/memory-trash, or
one made by hand. Without --apply it only says what it would do. Nothing in the memory is overwritten or deleted:

  back      the note isn't in the memory: it comes back
  same      it is there as it was: nothing to do
  begun     only the empty note that every new memory begins with is there: the copy's takes its place
  beside    another version is there: it stays, and the copy's goes next to it as <name>.conflict-copy-<time>.md

With --apply the memory as it is now and the folder are copied to ~/.alice/backups/before-restore-<time>/ first; when
that can't be done nothing is written. A note that is put back counts as written now, so a deletion that another device
of the account still lists isn't about it any more (alice/sync/memory.py), and it goes to all of them again.
"""

from __future__ import annotations

import os
import shutil
import sys
import time
from pathlib import Path
from typing import Any

from alice import kasa
from alice.config import alice_home
from alice.i18n import _
from alice.sync import memory as mem


def _files(folder: Path) -> dict[str, Path]:
    """The notes of a folder, by their path in it. Raises ValueError for one that can't be read whole."""
    out: dict[str, Path] = {}

    def unread(e: OSError) -> None:
        raise ValueError(f"can't read {e.filename}")

    for here, dirs, names in os.walk(folder, onerror=unread):
        base = Path(here)
        for d in list(dirs):
            rel = (base / d).relative_to(folder).as_posix()
            if (base / d).is_symlink() or mem.skipped_dir(rel):
                dirs.remove(d)
        for name in names:
            path = base / name
            rel = path.relative_to(folder).as_posix()
            if not path.is_symlink() and not mem.skipped(rel) and mem.safe_rel(rel) is not None:
                out[rel] = path
    return out


def plan(folder: Path) -> dict[str, list[str]]:
    """What would become of each note of the folder. Raises ValueError when it is no such folder."""
    folder, vault = Path(folder).expanduser().resolve(), kasa.vault_dir().resolve()
    if not folder.is_dir():
        raise ValueError(_("There is no such folder: {folder}", folder=folder))
    if folder == vault or folder.is_relative_to(vault) or vault.is_relative_to(folder):
        raise ValueError(_("That is the memory itself, not a copy of it."))
    out: dict[str, list[str]] = {"back": [], "same": [], "begun": [], "beside": []}
    there = {rel.lower(): p for rel, p in _files(vault).items()} if vault.is_dir() else {}
    for rel, path in sorted(_files(folder).items()):
        now = there.get(rel.lower())
        if now is None:
            out["back"].append(rel)
            continue
        theirs, mine = mem._sha(path.read_bytes()), mem._sha(now.read_bytes())
        out["same" if theirs == mine or theirs in mem.STARTING else "begun" if mine in mem.STARTING else "beside"].append(rel)
    if not any(out.values()):
        raise ValueError(_("There are no notes in that folder."))
    return out


def _copy(files: dict[str, Path], to: Path) -> None:
    for rel, path in files.items():
        dest = to / rel
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(path, dest)
        if mem._sha(dest.read_bytes()) != mem._sha(path.read_bytes()):
            raise OSError(f"{rel} changed while it was copied")


def apply(folder: Path) -> dict[str, Any]:
    """Do what plan() says. {"done": {...}, "copy": where both were copied to first}"""
    from alice import kasa_care

    folder = Path(folder).expanduser().resolve()
    if mem.ask(alice_home() / "sync"):
        raise ValueError(_("The memory waits for your answer about deleted notes. Answer on the Memory page first."))
    if not kasa.ensure():
        raise ValueError(_("Memory is off"))
    todo, vault = plan(folder), kasa.vault_dir()
    now = time.time()
    copy = alice_home() / "backups" / time.strftime("before-restore-%Y%m%d-%H%M%S", time.localtime(now))
    source = _files(folder)
    _copy(_files(vault), copy / "memory")
    _copy(source, copy / "folder")
    done: dict[str, list[str]] = {k: [] for k in todo}
    done["same"] = todo["same"]
    for how in ("back", "begun", "beside"):
        for rel in todo[how]:
            data = (copy / "folder" / rel).read_bytes()
            to = rel if how != "beside" else mem.conflict_name(rel, "copy", now)
            path = vault / to
            if how != "begun" and os.path.lexists(path):
                continue  # written meanwhile: what is there stays, and the next run says so
            if how == "begun" and kasa_care._sha(path) not in mem.STARTING:
                continue
            mem._write_atomic(path, data, now)
            done[how].append(to)
    kasa.cli(["sync"])
    left = sum(len(todo[k]) - len(done[k]) for k in todo)
    return {"done": done, "copy": str(copy), "left": left}


def _say(what: dict[str, list[str]], names: bool) -> None:
    words = {"back": _("come back"), "begun": _("take the place of an empty note"),
             "beside": _("go next to another version that stays"), "same": _("are there already")}
    for how, text in words.items():
        print(f"{len(what[how]):>5}  {text}")
        if names and how in ("begun", "beside"):
            for rel in what[how]:
                print(f"         {rel}")


def memory_cmd(argv: list[str]) -> int:
    """alice memory restore <folder> [--apply]

    Put notes from a copy back into ALICE's memory. Without --apply it only says what it would do.
    Nothing in the memory is overwritten: a note that is there in another version stays, and the copy's goes next to it."""
    args = [a for a in argv if a != "--apply"]
    if len(args) != 2 or args[0] != "restore":
        print(_("usage: alice memory restore <folder> [--apply]"), file=sys.stderr)
        return 2
    try:
        if "--apply" not in argv:
            _say(plan(Path(args[1])), names=True)
            print(_("Nothing was changed. Run it again with --apply to do it."))
            return 0
        r = apply(Path(args[1]))
    except (ValueError, OSError) as e:
        print(_("Nothing was put back: {error}", error=e) if isinstance(e, ValueError) else
              _("Stopped: {error}. The memory as it was is in ~/.alice/backups.", error=e), file=sys.stderr)
        return 1
    _say(r["done"], names=True)
    if r["left"]:
        print(_("{n} notes changed meanwhile and were left as they are. Run it again.", n=r["left"]))
    print(_("Both as they were before: {folder}", folder=r["copy"]))
    return 0
