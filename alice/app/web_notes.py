"""The memory of ALICE in the browser, kept the same as on the person's other devices.

She is one side ("web") of the memory sync (alice/sync/memory.py) and merges like a computer does. But she has no key of
the account's vault: the account server, which has one, brings her the other sides' lists and the notes she asks for, and
takes hers (alice/account/web_notes.py). It asks at /api/web/notes, one step to a request:

    look     is the memory on here, and has it changed? {"on", "rev"}
    merge    the other sides' lists -> the notes she still needs ("wants"), or her own list when it is a new one
    send     some of her notes, by the hash of what is in them
    forget   the person had the notes in the cloud deleted: hers go too
"""

from __future__ import annotations

import base64
import binascii
import hashlib
import json
import logging
import shutil
import threading
from typing import Any

from alice.sync import items
from alice.sync import memory as mem

log = logging.getLogger(__name__)

SIDE = "web"
PIECE = 6 * 1024 * 1024  # bytes of notes in one answer
WANTS = 2000  # notes asked for at once


class _Brought:
    """The vault as far as the server has brought it: the lists, some notes, and the names of all."""

    vault = "cloud"

    def __init__(self, names: list[str]):
        self.items: dict[str, bytes] = {}
        self.names = set(names)
        self.wants: set[str] = set()

    def list(self) -> dict[str, int]:
        return dict.fromkeys(self.names | set(self.items), 0)

    def get(self, names: list[str], sizes: dict[str, int] | None = None) -> dict[str, bytes]:
        self.wants |= {n for n in names if n not in self.items and n.startswith(mem.BLOB) and not items.is_part(n)}
        return {n: self.items[n] for n in names if n in self.items}

    def put(self, name: str, value: bytes) -> None:
        self.names.add(name)
        if not name.startswith(mem.BLOB):  # her own note is on the disk here: read again when the server wants it
            self.items[name] = value

    def delete(self, name: str) -> None:
        self.names.discard(name)
        self.items.pop(name, None)


class WebNotes:
    def __init__(self, cfg: Any):
        self.cfg = cfg
        self._lock = threading.Lock()

    def take(self, d: Any) -> dict[str, Any]:
        """One step. Never raises for what is in d."""
        from alice import kasa

        do = d.get("do") if isinstance(d, dict) else None
        act = {"look": self._look, "merge": self._merge, "send": self._send, "forget": self._forget}.get(do)
        if act is None:
            return {"ok": False}
        with self._lock:
            if not kasa.enabled(self.cfg) or not kasa.ensure():
                return {"ok": do != "forget", "on": False}
            try:
                return {"ok": True, "on": True, **act(d)}
            except (OSError, ValueError, TypeError, AttributeError, KeyError, RuntimeError, items.SyncError) as e:
                log.warning("memory with the other devices: %s failed: %s", do, e)
                return {"ok": False, "on": True}

    # ------------------------------------------------------------------------------------------------- the steps
    @staticmethod
    def _sync() -> mem.MemorySync:
        from alice import kasa
        from alice.config import alice_home

        return mem.MemorySync(kasa.vault_dir(), alice_home() / "sync", SIDE)

    @staticmethod
    def _rev(files: dict[str, mem.Entry]) -> str:
        return hashlib.sha256(json.dumps(sorted((rel, e[0]) for rel, e in files.items())).encode()).hexdigest()

    def _look(self, d: dict[str, Any]) -> dict[str, Any]:
        sync = self._sync()
        files, _large = sync.scan()
        sync._save()  # the hashes it worked out
        said = "+" if (sync.home / mem.ANSWER).exists() else ""  # an answer of hers is something to do too
        return {"rev": said + self._rev(files)}

    def _merge(self, d: dict[str, Any]) -> dict[str, Any]:
        from alice.config import alice_home

        account, lists, notes = str(d.get("account") or ""), d.get("lists") or {}, d.get("notes") or {}
        io = _Brought([mem.BLOB + s for s in d.get("have") or [] if isinstance(s, str) and mem._SHA.fullmatch(s)])
        for side, value in lists.items():
            if mem.safe_side(side) and side != SIDE:
                items.write_json(io, mem.MANIFEST + side, value, ())
        for sha, text in notes.items():
            data = base64.b64decode(text, validate=True)
            if hashlib.sha256(data).hexdigest() == sha:
                packed = _Brought([])
                items.write(packed, "note", data, ())
                io.items.update({mem.BLOB + sha + n[len("note"):]: v for n, v in packed.items.items()})
        own, sent = mem.MANIFEST + SIDE, alice_home() / "sync" / "web-sent.json"
        if d.get("stamp") is not None and d["stamp"] == _read(sent):  # the server has her last one
            io.names.add(own)
        sync = self._sync()
        report = sync.run(io, scope=account)
        if report.dry_run:  # that shows a person what would go up; here their yes was the account's
            report = sync.run(io, scope=account)
        out: dict[str, Any] = {"wants": sorted(n[len(mem.BLOB):] for n in io.wants)[:WANTS], "more": report.pending > 0,
                               "rev": self._rev(sync.scan()[0])}
        if own in io.items:
            value = items.read_json(io, [own])[own]
            mem._write_atomic(sent, json.dumps(value["updated"]).encode())
            out["list"] = json.dumps(value, ensure_ascii=False)
        return out

    def _send(self, d: dict[str, Any]) -> dict[str, Any]:
        wanted = {s for s in d.get("of") or [] if isinstance(s, str)}
        sync, out, size = self._sync(), {}, 0
        for rel, e in sync.scan()[0].items():
            if e[0] in wanted and e[0] not in out and (not out or size + e[1] <= PIECE):
                data = mem._read_local(sync.folder / rel)
                if hashlib.sha256(data).hexdigest() == e[0]:
                    out[e[0]] = base64.b64encode(data).decode("ascii")
                    size += len(data)
        return {"notes": out}

    def _forget(self, d: dict[str, Any]) -> dict[str, Any]:
        from alice import kasa, kasa_care
        from alice.config import alice_home

        home = alice_home() / "sync"
        copies = kasa_care.backups_dir()  # the night care's, whole notes too
        for folder in (kasa.vault_dir(), kasa.state_dir(), home / "memory-trash", copies):
            shutil.rmtree(folder, ignore_errors=True)
        kasa_care.log_path().unlink(missing_ok=True)
        for name in ("memory.json", "memory-dry-run.txt", "web-sent.json", mem.ANSWER):
            (home / name).unlink(missing_ok=True)
        left = [p for p in (kasa.vault_dir(), kasa.state_dir(), copies) if p.exists()]
        if left:
            raise OSError("not all of the notes could be deleted")
        kasa.ensure()
        return {}


def _read(path: Any) -> Any:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError, binascii.Error):
        return None
