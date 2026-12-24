"""Memory sync: the beyin vault (ALICE_HOME/kasa) between the user's PCs and the account's server copy, through the
account's CLOUD vault (#1050 step 8). The server holds the cloud vault's key, so cloud chats run with the same memory.

The kasa is a plain folder (not a git repository), so the sync is a content-addressed snapshot:

    mem.b.<sha256>     a file's bytes (items.write: zlib, split into parts when large). Immutable: one per content.
    mem.m.<side>       one side's manifest, JSON {"v": 1, "side", "updated", "files": {path: [sha256, size, mtime]},
                       "hist": {path: [sha256, ...]}}; hist: earlier versions the current one replaced (newest last,
                       at most HIST), so another side can tell "they built on my version" from "we both changed it"

A side is one copy of the memory: a PC ("pc:<id>", hosts.this_host()), the server ("cloud") or the account's ALICE in the
browser ("web": she has no key of the vault, the server carries it to and fro, alice/account/web_notes.py). Each side writes only
its own manifest, so two sides syncing at the same time never overwrite each other's work. In every pass a side:

  1. scans its folder (hashes cached by mtime and size);
  2. merges every other side's manifest into the folder, per path:
       - the same content on both: nothing to do;
       - their version replaced this side's (this side's is in their hist): take theirs;
       - this side's replaced theirs (theirs is in this side's hist): keep this side's;
       - that side says that it deleted the file ("gone": {path: [sha256, when]}), and what is here is that version
         and no newer: delete it here too. A path that is only missing there was not deleted: a side that begins
         again with an empty or half-filled folder lists few files, and that must never cost another side its notes;
       - otherwise both changed it: CONFLICT. The newer version (mtime) stays at the path, the other one is written
         next to it as "<name>.conflict-<side>-<YYYYMMDD-HHMMSS><ext>" and listed in the state file and the log; the
         kept version's hist names the other one, so the other side takes the result instead of a second conflict. A
         conflict file is an ordinary file: it syncs too, and the user (or ALICE) merges it and deletes it;
       - one side deleted, the other changed: the changed file stays. Nothing is ever lost silently;
     files this side deletes or replaces because of another side go to ALICE_HOME/sync/memory-trash/<date>/ first;
  3. uploads the blobs its manifest needs (at most MAX_PASS_UPLOAD bytes per pass; the rest next pass, and until then
     the manifest keeps those paths at their last synced version, so no other side reads them as deleted);
  4. writes its manifest when it changed.

What syncs is the user's memory, not beyin's engine: every side installs that itself (kasa.ensure), so its folders
(.claude, .codex, .kiro, .agents except .agents/skills-local), beyin.py, .beyin-*, AGENTS.md/CLAUDE.md/GEMINI.md at
any depth, locks, caches and temp files are skipped (SKIP_*).

Instruction notes (instructions(): .agents/skills-local, Kurallar*.md, Core.md, Soul.md) change on a PC only through
another PC's manifest, signed with the device key of one of the account's PCs as the signed device log lists them: not
the server's, not a phone's, and not one the server only says a PC wrote (MemorySync.run, #1279). A PC signs its own
manifest (sign_manifest); a manifest older than one already taken from that side is not trusted either. A file larger than MAX_FILE is skipped and listed; the whole memory is capped at
MAX_TOTAL.

A mistake of one side must not empty the others, so many deletions at once wait for a person (many()): the ones another
side asks for, and the ones this side is about to tell the others about because the files are gone from its folder. They
are kept in the state ("stopped"), every side goes on having the notes, and the Memory page asks (ask(), answer()).
Files that only moved, and what a person has said yes to ("sure" in the manifest), don't count. The server has nobody to
ask: it lets another side's deletions through after STOP_DAYS, into the trash, and fetches back what its own folder lost.

The first push of a side happens only after a dry run: the first pass merges nothing, uploads nothing and writes the
list of what it would send to the log and to ALICE_HOME/sync/memory-dry-run.txt; the next pass syncs.

Blobs no manifest names are deleted by the server (collect_garbage) a day after they were written.
"""

from __future__ import annotations

import hashlib
import json
import logging
import math
import os
import re
import secrets
import shutil
import stat
import time
from collections.abc import Iterator, Mapping
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath
from typing import Any, Callable

from alice.account import crypto
from alice.sync import items

log = logging.getLogger(__name__)

VERSION = 1
MANIFEST = "mem.m."
SIGN_CONTEXT = "memory-manifest"  # crypto.sign/verify context of a PC's signed memory manifest (#1279)
BLOB = "mem.b."
MAX_FILE = 8 * 1024 * 1024
MAX_TOTAL = 256 * 1024 * 1024
MAX_FILES = 20000
MAX_PASS_UPLOAD = 24 * 1024 * 1024  # bytes of new blobs one pass sends
MAX_PASS_DOWNLOAD = 64 * 1024 * 1024  # bytes of other sides' files one pass takes
BATCH = 8 * 1024 * 1024  # bytes of blobs asked for at once
MAX_MANIFEST = 16 * 1024 * 1024  # a manifest never opens to more than this
MAX_SIDES = 32  # other sides' manifests one pass merges
# On the server, which reads them for every account in one process, less: any device of an account can write what it
# likes into the cloud vault, and JSON takes several times its size in memory.
SERVER_MANIFEST = 4 * 1024 * 1024  # one manifest: several thousand notes with their history
SERVER_MANIFESTS = 32 * 1024 * 1024  # all of them in one pass, opened one after the other
SERVER_ENTRIES = 3 * MAX_FILES  # the files they name, all together
MAX_LISTS = 100_000  # lists and objects in one manifest (one for each file, its history and each deleted file)
MAX_COMMAS = 1_000_000  # and the values in them
GARBAGE_AGE = 86400.0
TRASH_DAYS = 30
GONE_DAYS = 365  # how long a manifest says what its side deleted: only that deletes a file on a side that comes back late
MAX_GONE = 5000
STOP = 20  # more deletions than this at once, or in an hour, wait for a person; so do STOP_FEW that are over half of all
STOP_FEW = 5
STOP_DAYS = 7  # on the server, where nobody can be asked
HIST = 16

# Compared in lower case: on Windows and macOS ".CLAUDE/x" is the same folder as ".claude/x".
SKIP_TOP = {".claude", ".codex", ".kiro", ".gemini", ".cursor", ".beyin-note-write", ".git", ".trash", ".obsidian",
            ".vscode", ".idea", "beyin.py"}
# Files coding agents load as their instructions wherever they are (a project folder's AGENTS.md too): beyin installs
# the top-level ones itself, and one synced from another side would be instructions planted on this PC (#1279).
SKIP_EVERYWHERE = {"agents.md", "agents.override.md", "claude.md", "claude.local.md", "gemini.md"}
SKIP_DIRS = {"__pycache__", ".git", "node_modules", ".pytest_cache"}
SKIP_SUFFIXES = (".pyc", ".tmp", ".lock", ".swp", ".part", ".sync-tmp")
# Files something could run: the memory is notes, and another device must never be able to drop a program here.
RUN_SUFFIXES = (".py", ".pyw", ".pyz", ".exe", ".dll", ".sys", ".bat", ".cmd", ".com", ".ps1", ".psm1", ".psd1",
                ".vbs", ".vbe", ".js", ".jse", ".mjs", ".cjs", ".wsf", ".wsh", ".hta", ".msi", ".msp", ".scr", ".cpl",
                ".lnk", ".url", ".reg", ".inf", ".jar", ".sh", ".bash", ".zsh", ".fish", ".command", ".desktop",
                ".so", ".dylib", ".appref-ms", ".scf", ".application", ".gadget", ".xll", ".pif", ".service")
SKIP_NAMES = {".ds_store", "thumbs.db", "desktop.ini", "workspace.json", "workspace-mobile.json"}
KEEP_UNDER_AGENTS = {"skills-local"}  # the user's own skill notes; .agents/skills is beyin's
# Notes the agent on a PC reads as its rules, identity or skills (kasa.py's chat start, beyin's skills): a PC takes
# changes to them only from another of the user's PCs (see instructions() and MemorySync.run).
INSTRUCTION_NAMES = {"core.md", "soul.md"}
_RESERVED = re.compile(r"(con|prn|aux|nul|com[0-9¹²³]|lpt[0-9¹²³]|conin\$|conout\$|clock\$)(\..*)?", re.I)
_BAD_CHARS = set('<>:"|?*\\')
_SIDE = re.compile(r"cloud|web|pc:[0-9a-f]{12}")  # alice.hosts: the server, ALICE in the browser, or a PC
_SHA = re.compile(r"[0-9a-f]{64}")

# What is in the notes a new memory begins with (the engine makes them; tests/test_web_notes.py asks it). Nobody wrote
# them, so they never stand against a note of another side, however new the folder they are in.
STARTING = frozenset({
    "68732bf9766f6fe0e8ebe6223bb00e235f10cb060980f494fbf675767426364f",  # Kisi.md
    "410e5ce54c37b906fb3427f99cd1213ed861f56c6687a339ab47fd7043fa8303",  # Core.md
    "5dbe8ba65a7a7d7a7842e295b8a76621ae714ca7cd0f9707025ff40573162731",  # Journal.md
    "d7d4f5722a0e86bf2c1fe9e8916624fc43195e1bd6d7b2aa4c50c6b95025681c",  # Kurallar-Detay.md
    "aeb2313506525b68297b25c2bcbc6ab8b05d4522922de73facf145be40a46a74",  # Kurallar.md
    "578ab92cb7f7b4e050b834b7c7f6b85efbf1ec447f01a7d11f8a939d8e0ddd2d",  # Last-Session.md
    "e2cc8ad943a457eaee6ff93706926cf744bcac4dbcc5f6304cf30d9ccabe3c9e",  # Threads.md
    # the same ones as Windows writes them, with its line ends
    "7f9e2c8e74d08ec6306d75b33500de1cc83eb30f18d2bd6a214b4380481de1cb",  # Core.md
    "4ce73123ecd833a334a18a9fe31ae1fda4b9f5087ff956e65e99bb707fdd1514",  # Journal.md
    "002644cad88490d7d098c74f15f62484e290612f592216c57c12f8a862515ffd",  # Kurallar-Detay.md
    "df7d17450ab015e7ac9765e7405defb2c5a01862aa933ee96999cf6e0cea406e",  # Kurallar.md
    "faaff82829d48541b723901438f3438d34e43f040c779e8c97e3d85731fd8e8c",  # Last-Session.md
    "77a1769f9e2fb4adc2dad5ec801af302474f8c76cf329a7773a132c0edde5d82",  # Threads.md
})

ANSWER = "memory-answer.json"
Entry = tuple[str, int, float]  # (sha256, size, mtime)
_CONFLICT = re.compile(r"\.conflict-[\w-]+-\d{8}-\d{6}(-\d+)?")


def skipped(rel: str) -> bool:
    """Whether a path (relative, with /) is left out of the sync. Compared in lower case, as Windows and macOS
    open the files."""
    parts = rel.lower().split("/")
    top = parts[0]
    if top in SKIP_TOP or top.startswith(".beyin-"):
        return True
    if top == ".agents" and (len(parts) < 2 or parts[1] not in KEEP_UNDER_AGENTS):
        return True
    if any(p in SKIP_DIRS for p in parts[:-1]):
        return True
    name = parts[-1]
    return (name in SKIP_NAMES or name in SKIP_EVERYWHERE or name.endswith(SKIP_SUFFIXES)
            or name.endswith(RUN_SUFFIXES) or name.startswith("~$"))


def instructions(rel: str) -> bool:
    """Whether a path that syncs is one the agent follows as instructions: .agents/skills-local/*, Kurallar*.md (the
    companion's and every project's), Core.md and Soul.md, and conflict copies of them. Compared in lower case."""
    parts = rel.lower().split("/")
    if len(parts) > 2 and parts[0] == ".agents" and parts[1] in KEEP_UNDER_AGENTS:
        return True
    name = _CONFLICT.sub("", parts[-1])
    return name in INSTRUCTION_NAMES or (name.startswith("kurallar") and name.endswith(".md"))


def skipped_dir(rel: str) -> bool:
    """Whether a folder (relative, with /) holds nothing that syncs, so the scan doesn't walk into it."""
    parts = rel.lower().split("/")
    top = parts[0]
    if top in SKIP_TOP or top.startswith(".beyin-") or any(p in SKIP_DIRS for p in parts):
        return True
    return top == ".agents" and len(parts) >= 2 and parts[1] not in KEEP_UNDER_AGENTS


def _safe_part(part: str) -> bool:
    """One name of a path that opens as itself on Windows, macOS and Linux alike: no "..", no characters Windows
    refuses or reads as a stream (":"), no trailing dot or space (Windows drops them, so "x." would be "x"), no
    device name (CON, NUL, COM1...), no 8.3 short name (".CLAUDE~1" can be another name of ".claude")."""
    if part in ("", ".", "..") or len(part.encode("utf-8", "surrogatepass")) > 255:
        return False
    if part[-1] in ". " or part[0] == " " or any(c in _BAD_CHARS or ord(c) < 32 or c == "\x7f" for c in part):
        return False
    if _RESERVED.fullmatch(part) or re.search(r"~\d", part):
        return False
    return True


def safe_rel(rel: Any) -> str | None:
    """A path from a manifest if it is a plain relative path inside the folder, else None: never absolute, no drive
    letter, no "..", no backslash, nothing a file system reads as another path than the one written (see _safe_part)."""
    if not isinstance(rel, str) or not rel or len(rel) > 400 or rel.startswith("/"):
        return None
    try:
        rel.encode("utf-8")
    except UnicodeEncodeError:  # a lone surrogate
        return None
    parts = rel.split("/")
    if len(parts) > 32 or not all(_safe_part(p) for p in parts):
        return None
    return rel


def safe_side(side: Any) -> bool:
    return isinstance(side, str) and bool(_SIDE.fullmatch(side))


def side_label(side: str) -> str:
    return re.sub(r"[^\w-]", "-", side)[:20]


@dataclass
class Report:
    side: str
    dry_run: bool = False
    uploaded: int = 0
    uploaded_bytes: int = 0
    pending: int = 0
    taken: list[str] = field(default_factory=list)
    deleted: list[str] = field(default_factory=list)
    conflicts: list[str] = field(default_factory=list)
    too_large: list[str] = field(default_factory=list)
    refused: list[str] = field(default_factory=list)  # other sides' files that would pass MAX_TOTAL / MAX_FILES
    held: list[str] = field(default_factory=list)  # instruction notes changed by a side whose manifest no PC signed
    stopped: list[str] = field(default_factory=list)  # deletions that wait for a person
    wrote_manifest: bool = False

    def changed(self) -> bool:
        return bool(self.uploaded or self.taken or self.deleted or self.conflicts or self.wrote_manifest)

    def as_dict(self) -> dict[str, Any]:
        return {k: getattr(self, k) for k in ("side", "dry_run", "uploaded", "uploaded_bytes", "pending", "taken",
                                              "deleted", "conflicts", "too_large", "refused", "held", "stopped",
                                              "wrote_manifest")}


def _key(e: Entry | None) -> str | None:
    return e[0] if e else None


MAX_MTIME = 2.0 ** 34  # year 2514; JSON from another side may say anything, os.utime must not choke on it


def _entry(v: Any) -> Entry | None:
    if isinstance(v, list) and len(v) == 3 and isinstance(v[0], str) and _SHA.fullmatch(v[0]) \
            and type(v[1]) is int and 0 <= v[1] <= MAX_FILE and type(v[2]) in (int, float) \
            and math.isfinite(v[2]) and 0 <= v[2] <= MAX_MTIME:
        return (v[0], v[1], float(v[2]))
    return None


def parse_manifest(value: Any) -> dict[str, Entry] | None:
    """A manifest's files, or None when it isn't one. Entries that aren't a safe path with a well-formed entry are
    left out; a manifest with more than MAX_FILES files is refused whole."""
    if not isinstance(value, dict) or value.get("v") != VERSION or not isinstance(value.get("files"), dict):
        return None
    if len(value["files"]) > MAX_FILES:
        return None
    out: dict[str, Entry] = {}
    for rel, v in value["files"].items():
        rel, e = safe_rel(rel), _entry(v)
        if rel is not None and e is not None and not skipped(rel):
            out[rel] = e
    return out


def manifest_message(name: str, scope: str | None, value: dict[str, Any]) -> bytes:
    """What a PC signs: the manifest without its signature, bound to the item it is stored as and to the account, so
    a signed manifest can't be replayed under another side's name or in another account's vault."""
    body = {k: v for k, v in value.items() if k != "sig"}
    return json.dumps({"name": name, "scope": scope or "", "manifest": body}, sort_keys=True, separators=(",", ":"),
                      ensure_ascii=False).encode("utf-8")


def sign_manifest(signer: Any, name: str, scope: str | None, value: dict[str, Any]) -> dict[str, Any]:
    """value with the signature of signer (crypto.DeviceKeys) added."""
    sig = signer.sign(SIGN_CONTEXT, manifest_message(name, scope, value))
    return {**value, "sig": {"device": signer.device_id, "sig": crypto.b64(sig)}}


def signed_by_pc(name: str, scope: str | None, value: Any, pcs: Mapping[str, Any]) -> str:
    """The device id of the account PC whose key signed this manifest, or "" when it isn't signed by one of pcs
    ({device id: crypto.PublicKeys}, from the signed device log)."""
    sig = value.get("sig") if isinstance(value, dict) else None
    if not isinstance(sig, dict) or not isinstance(sig.get("device"), str) or not isinstance(sig.get("sig"), str):
        return ""
    keys = pcs.get(sig["device"])
    if keys is None:
        return ""
    try:
        crypto.verify(keys, SIGN_CONTEXT, manifest_message(name, scope, value), crypto.unb64(sig["sig"]))
    except (crypto.CryptoError, ValueError, TypeError):
        return ""
    return sig["device"]


def each_manifest(io: items.VaultIO, names: list[str], listing: dict[str, int], server: bool) -> Iterator[tuple[str, Any]]:
    """(item name, manifest) one at a time, so only one is ever open in memory; None for one that doesn't read or is too
    large. server: with the server's own, lower limits; past the limit for all of them the rest is None."""
    left = SERVER_MANIFESTS if server else MAX_SIDES * MAX_MANIFEST
    for name in names:
        value = None
        limit = min(SERVER_MANIFEST if server else MAX_MANIFEST, left)
        raw = items.read_many(io, [name], listing, limit).get(name) if limit > 0 else None
        if raw is not None:
            left -= len(raw)
            if raw.count(b"[") + raw.count(b"{") <= MAX_LISTS and raw.count(b",") <= MAX_COMMAS:
                try:
                    value = json.loads(raw)
                except (ValueError, RecursionError):
                    pass  # not JSON: passed on as None, like one that is missing
        yield name, value


def parse_hist(value: Any) -> dict[str, list[str]]:
    raw = value.get("hist") if isinstance(value, dict) else None
    if not isinstance(raw, dict):
        return {}
    return {k: [h for h in v if isinstance(h, str) and _SHA.fullmatch(h)][-HIST:] for k, v in raw.items()
            if isinstance(k, str) and isinstance(v, list)}


def parse_gone(value: Any) -> dict[str, tuple[str, float]]:
    """{path: (sha256, when)}: files a side deleted (see MemorySync._gone)."""
    raw = value.get("gone") if isinstance(value, dict) else None
    if not isinstance(raw, dict) or len(raw) > MAX_FILES:
        return {}
    return {rel: (v[0], float(v[1])) for k, v in raw.items()
            if (rel := safe_rel(k)) is not None and isinstance(v, list) and len(v) == 2 and isinstance(v[0], str)
            and _SHA.fullmatch(v[0]) and type(v[1]) in (int, float) and math.isfinite(v[1])}


def parse_sure(value: Any) -> set[str]:
    """The paths among a manifest's gone that a person said may go."""
    raw = value.get("sure") if isinstance(value, dict) else None
    if not isinstance(raw, list) or len(raw) > MAX_FILES:
        return set()
    return {rel for r in raw if (rel := safe_rel(r)) is not None}


def many(n: int, total: int) -> bool:
    """Too many deletions to be let through unasked, of so many notes."""
    return n > STOP or (n >= STOP_FEW and 2 * n > total)


def ask(home: Path) -> dict[str, Any] | None:
    """The deletions that wait for a person on this side: {"id", "notes": [path]}; None when there are none."""
    try:
        state = json.loads((Path(home) / "memory.json").read_text(encoding="utf-8"))
        stopped = state.get("stopped") or {}
        paths = set(stopped.get("out") or {}).union(*(stopped.get("in") or {}).values())
        return {"id": str(stopped.get("id") or ""), "notes": sorted(paths)} if paths else None
    except (OSError, ValueError, AttributeError, TypeError):
        return None


def answer(home: Path, which: str, keep: bool) -> bool:
    """What the person said to ask(): the next pass does it. False when that isn't what is being asked any more."""
    asked = ask(home)
    if asked is None or asked["id"] != which:
        return False
    _write_atomic(Path(home) / ANSWER, json.dumps({"id": which, "keep": bool(keep)}).encode())
    return True


def _joined(*hists: list[str]) -> list[str]:
    out: list[str] = []
    for h in hists:
        for x in h:
            if x in out:
                out.remove(x)
            out.append(x)
    return out[-HIST:]


def _sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


_POSIX = os.name == "posix"


def _make_dirs(folder: Path, private: bool) -> None:
    """folder and its missing parents; private: only the owner may open the new ones (the server's copy)."""
    if folder.is_dir():
        return
    missing = []
    while not folder.exists() and folder.parent != folder:
        missing.append(folder)
        folder = folder.parent
    for d in reversed(missing):
        try:
            d.mkdir(mode=0o700 if private else 0o777)
        except FileExistsError:
            pass  # made by someone else in the meantime
        if private and _POSIX:
            os.chmod(d, 0o700)


def _write_atomic(path: Path, data: bytes, mtime: float | None = None, private: bool = False) -> None:
    """Write path whole or not at all: into a new temporary file next to it (made exclusively, never through a link
    someone put there), then renamed over it. The name starts with "." and ends with .sync-tmp: the scan skips it."""
    _make_dirs(path.parent, private)
    tmp = path.with_name(f".{secrets.token_hex(8)}.sync-tmp")
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_BINARY", 0) | getattr(os, "O_NOFOLLOW", 0)
    fd = os.open(tmp, flags, 0o600)  # the user's memory and logins: the owner's only, on every side
    try:
        with os.fdopen(fd, "wb") as fh:
            fh.write(data)
        if mtime:
            os.utime(tmp, (mtime, mtime))
        os.replace(tmp, path)
    finally:
        if os.path.lexists(tmp):
            os.unlink(tmp)


def _read_local(path: Path) -> bytes:
    """A file of the folder, never through a link (on POSIX not even one swapped in after the scan looked), and
    only a plain file with a single name: a hard link to a file outside (the server's key, say) is refused."""
    if path.is_symlink():
        raise OSError(f"{path.name} is a link")
    fd = os.open(path, os.O_RDONLY | getattr(os, "O_BINARY", 0) | getattr(os, "O_NOFOLLOW", 0))
    with os.fdopen(fd, "rb") as fh:
        st = os.fstat(fh.fileno())
        if not stat.S_ISREG(st.st_mode) or st.st_size > MAX_FILE or (_POSIX and st.st_nlink > 1):
            raise OSError(f"{path.name} isn't a plain file")
        data = fh.read(MAX_FILE + 1)
    if len(data) > MAX_FILE:
        raise OSError(f"{path.name} is too large")
    return data


def conflict_name(rel: str, side: str, when: float, n: int = 1) -> str:
    p = PurePosixPath(rel)
    stamp = time.strftime("%Y%m%d-%H%M%S", time.localtime(when))
    more = f"-{n}" if n > 1 else ""
    return str(p.with_name(f"{p.stem}.conflict-{side_label(side)}-{stamp}{more}{p.suffix}"))


class MemorySync:
    """One side's sync of one folder. folder: the kasa; home: where its state goes (ALICE_HOME/sync)."""

    def __init__(self, folder: Path, home: Path, side: str, clock: Callable[[], float] = time.time,
                 max_pass_upload: int = MAX_PASS_UPLOAD, max_pass_download: int = MAX_PASS_DOWNLOAD,
                 private: bool = False):
        if not safe_side(side):
            raise ValueError(f"invalid memory sync side: {side!r}")
        self.folder, self.home, self.side, self.clock = Path(folder), Path(home), side, clock
        self.max_pass_upload, self.max_pass_download = max_pass_upload, max_pass_download
        self.private = private  # the server's copy: folders 0700, files 0600 (POSIX)
        self.state_path = self.home / "memory.json"
        self.state = self._load()
        self._begun: dict[str, Entry] = {}  # in the browser: the files that are still STARTING ones; they aren't sent
        self._held: set[str] = set()  # files this side has but can't send now (too large, unreadable)
        self._missing: dict[str, Entry] = {}  # files gone from the folder that no other side is told about yet
        self._download_left = max_pass_download

    # ------------------------------------------------------------------------------------------------- state
    def _load(self) -> dict[str, Any]:
        try:
            data = json.loads(self.state_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            data = None
        if not isinstance(data, dict) or data.get("v") != VERSION or data.get("side") != self.side:
            data = {"v": VERSION, "side": self.side, "dry_run": 0, "hashes": {}, "bases": {}, "own": None,
                    "hist": {}, "own_hist": {}, "conflicts": []}
        data.setdefault("hist", {})
        return data

    def _name(self, rel: str) -> str:
        """A note's name for the log. The server's log is read by its owner, not by the note's: no names there."""
        return "a note" if self.private else rel

    def _why(self, e: Exception) -> str:
        return type(e).__name__ if self.private else str(e)  # an OSError's text repeats the path

    def _hist(self, rel: str) -> list[str]:
        h = self.state["hist"].get(rel)
        return h if isinstance(h, list) else []

    def _save(self) -> None:
        _write_atomic(self.state_path, json.dumps(self.state, ensure_ascii=False).encode(), private=self.private)

    def _base(self, side: str) -> dict[str, Entry]:
        raw = (self.state.get("bases") or {}).get(side) or {}
        return {k: e for k, v in raw.items() if (e := _entry(v)) is not None}

    def _own(self) -> dict[str, Entry] | None:
        raw = self.state.get("own")
        return None if raw is None else {k: e for k, v in raw.items() if (e := _entry(v)) is not None}

    # -------------------------------------------------------------------------------------------------- scan
    def scan(self) -> tuple[dict[str, Entry], list[str]]:
        """{path: entry} of the files that sync, and the paths left out for being too large."""
        cache = self.state.setdefault("hashes", {})
        seen: dict[str, Entry] = {}
        lowered: set[str] = set()
        too_large: list[str] = []
        self._held = set()
        total = 0
        own = self.state.get("own") or {}
        if not self.folder.is_dir():
            self._held |= set(own)  # a folder that isn't there (a drive, a move) says nothing about its files
            return seen, too_large

        def unread(e: OSError) -> None:
            try:
                rel = Path(str(e.filename)).relative_to(self.folder).as_posix()
            except ValueError:
                rel = "."
            self._held.update(own if rel == "." else (r for r in own if r.startswith(rel + "/")))

        for dirpath, dirnames, filenames in os.walk(self.folder, onerror=unread):
            base = Path(dirpath)
            rel_dir = base.relative_to(self.folder).as_posix()
            rel_dir = "" if rel_dir == "." else rel_dir + "/"
            dirnames[:] = sorted(d for d in dirnames if not (base / d).is_symlink()
                                 and not skipped_dir(rel_dir + d))
            for name in sorted(filenames):
                rel = rel_dir + name
                path = base / name
                if skipped(rel) or path.is_symlink() or safe_rel(rel) is None or name.endswith(".sync-tmp"):
                    continue
                try:
                    st = path.stat()
                except FileNotFoundError:
                    continue
                except OSError:
                    self._held.add(rel)
                    continue
                if st.st_size > MAX_FILE or len(seen) >= MAX_FILES or total + st.st_size > MAX_TOTAL \
                        or rel.lower() in lowered:
                    too_large.append(rel)
                    self._held.add(rel)
                    continue
                hit = cache.get(rel)
                if isinstance(hit, list) and len(hit) == 3 and hit[0] == st.st_mtime_ns and hit[1] == st.st_size:
                    sha = hit[2]
                else:
                    try:
                        sha = _sha(_read_local(path))
                    except OSError:
                        self._held.add(rel)
                        continue
                    if isinstance(hit, list) and len(hit) == 3 and hit[2] != sha:  # edited here since the last look
                        self.state["hist"][rel] = _joined(self._hist(rel), [hit[2]])
                    cache[rel] = [st.st_mtime_ns, st.st_size, sha]
                seen[rel] = (sha, st.st_size, round(st.st_mtime, 3))
                lowered.add(rel.lower())
                total += st.st_size
        for rel in [r for r in cache if r not in seen]:
            del cache[rel]
        for rel in [r for r in self.state["hist"] if r not in seen]:
            del self.state["hist"][rel]
        return seen, too_large

    # ---------------------------------------------------------------------------------------------- local files
    def _unchanged(self, rel: str, m: Entry | None) -> bool:
        """The file is still what the scan saw (beyin may have written it since)."""
        path = self.folder / rel
        m = m or self._begun.get(rel)
        if m is None:
            return not path.exists()
        try:
            st = path.stat()
        except OSError:
            return False
        hit = self.state["hashes"].get(rel)
        return st.st_size == m[1] and isinstance(hit, list) and hit[0] == st.st_mtime_ns

    def _inside(self, rel: str) -> Path:
        """folder/rel, refused when a link inside the folder would take it somewhere else."""
        path = self.folder / rel
        root = self.folder.resolve()
        if not path.resolve().is_relative_to(root) or not path.parent.resolve().is_relative_to(root):
            raise OSError(f"{rel} leads out of the memory folder")
        return path

    def _trash(self, rel: str) -> None:
        """Move a file this side deletes or replaces because of another side to ALICE_HOME/sync/memory-trash/<day>/
        (never over an earlier one); TRASH_DAYS later it goes for good (prune_trash)."""
        path = self._inside(rel)
        if not os.path.lexists(path):
            return
        day = self.home / "memory-trash" / time.strftime("%Y%m%d", time.localtime(self.clock()))
        dest = day / rel
        n = 1
        while os.path.lexists(dest):
            n += 1
            dest = (day / rel).with_name(f"{PurePosixPath(rel).stem}.{n}{PurePosixPath(rel).suffix}")
        _make_dirs(dest.parent, self.private)
        shutil.move(str(path), str(dest))  # a rename, or a copy and delete when the kasa is on another drive
        self.state["hashes"].pop(rel, None)
        self.state["hist"].pop(rel, None)

    def prune_trash(self) -> int:
        """Delete trash days older than TRASH_DAYS. Returns how many."""
        trash = self.home / "memory-trash"
        cutoff = time.strftime("%Y%m%d", time.localtime(self.clock() - TRASH_DAYS * 86400))
        gone = 0
        try:
            days = [d for d in trash.iterdir() if re.fullmatch(r"\d{8}", d.name) and d.name < cutoff
                    and d.is_dir() and not d.is_symlink()]
        except OSError:
            return 0
        for d in days:
            shutil.rmtree(d, ignore_errors=True)
            gone += 1
        return gone

    def _free(self, rel: str, side: str) -> str:
        """A conflict name for rel that no file has yet."""
        now = self.clock()
        for n in range(1, 100):
            name = conflict_name(rel, side, now, n)
            if not os.path.lexists(self.folder / name):
                return name
        raise OSError(f"no free conflict name for {rel}")

    def _put_local(self, rel: str, data: bytes, mtime: float, hist: list[str]) -> Entry:
        path = self._inside(rel)
        _write_atomic(path, data, mtime, self.private)
        st = path.stat()
        sha = _sha(data)
        self.state["hashes"][rel] = [st.st_mtime_ns, st.st_size, sha]
        self.state["hist"][rel] = [h for h in hist if h != sha][-HIST:]
        return (sha, st.st_size, round(st.st_mtime, 3))

    # ------------------------------------------------------------------------------------------------- merge
    def _merge(self, io: items.VaultIO, side: str, theirs: dict[str, Entry], their_hist: dict[str, list[str]],
               mine: dict[str, Entry], sizes: dict[str, int], report: Report,
               their_gone: dict[str, tuple[str, float]] | None = None, trusted: bool = True,
               sure: set[str] | None = None) -> None:
        """trusted: the manifest may change instruction notes (written by one of the user's PCs, see run)."""
        base = self._base(side)
        new_base = dict(base)
        gone = {k: v for k, v in (their_gone or {}).items() if k not in theirs}
        own_gone = self.state.get("own_gone") or {}
        deleted = {rel: m for rel, g in gone.items() if (m := mine.get(rel)) is not None and m[0] == g[0]
                   and (m[2] <= g[1] or (b := base.get(rel)) is not None and b[0] == m[0] and m[2] <= b[2])
                   and (trusted or not instructions(rel))}
        for rel in (sure or set()) & set(gone):  # said on that side, so it needs no asking here or further on
            self._agree(rel, gone[rel][0])
        stop = self._stop_in(side, deleted, {t[0] for t in theirs.values()}, len(mine))
        report.stopped += [rel for rel in stop if rel not in report.stopped]
        take: list[tuple[str, Entry, str]] = []  # (path, their entry, how: "take" | "conflict")
        for rel in sorted(set(base) | set(theirs) | (set(gone) & set(mine))):
            b, t, m = base.get(rel), theirs.get(rel), mine.get(rel)
            kb, kt, km = _key(b), _key(t), _key(m)
            if not trusted and kt != km and instructions(rel):
                # Not taken, deleted or kept as a conflict copy here, and the base stays: the day a PC writes the
                # same version, it is merged as usual.
                report.held.append(rel)
                continue
            if t is None:  # not there: deleted when that side says so, in a version this side has unchanged since
                if rel in stop:
                    continue  # the base stays too: it is looked at again when the person has answered
                if m is not None and rel in deleted and self._unchanged(rel, m):
                    try:
                        self._trash(rel)
                    except (OSError, RuntimeError) as e:
                        log.warning("memory sync: can't remove %s: %s", self._name(rel), self._why(e))
                        continue
                    mine.pop(rel, None)
                    report.deleted.append(rel)
                self._set_base(new_base, rel, None)
                continue
            if m is not None and kt == km:
                if t[2] > m[2]:  # put back or saved again there: an older deletion isn't about it here either
                    mine[rel] = self._touch(rel, m, t[2])
                self.state["hist"][rel] = _joined(self._hist(rel), their_hist.get(rel, []))
                self._set_base(new_base, rel, t)
                continue
            if t[0] in STARTING and (rel in self._begun or km is not None and km not in STARTING):  # nothing yet there
                self._set_base(new_base, rel, t)
                continue
            if m is None:
                g = own_gone.get(rel)
                g = g if isinstance(g, list) and len(g) == 2 and g[0] == kt else None
                again = b is not None and g is not None and t[2] > b[2] and t[2] > g[1]  # put back there since
                late = g is not None and t[2] <= g[1]  # that side got it from another one, after it was deleted here
                if rel not in self._begun and (late or kt == kb and not again):  # deleted here, unchanged there: stays deleted
                    self._set_base(new_base, rel, t)
                    continue
                take.append((rel, t, "take"))  # new there, or changed there after this side deleted it
                continue
            if kt == kb:  # nothing new there: what is here was written after it, even when it is what it once was again
                self._set_base(new_base, rel, t)
            elif km in their_hist.get(rel, []) or km in STARTING and kt not in STARTING:
                take.append((rel, t, "take"))
            elif kt in self._hist(rel):
                self._set_base(new_base, rel, t)  # this side's version replaced theirs
            else:
                take.append((rel, t, "conflict"))
        queue: list[tuple[str, Entry, str]] = []
        total = sum(e[1] for e in mine.values())
        count = len(mine)
        # Paths that differ only in case are one file on Windows and macOS: taking "Notes.md" next to a "notes.md"
        # here, or both "a.md" and "A.md" from another side, wrote one file over the other (#1284). The local scan
        # already holds such a second file back; a download of one is refused the same way.
        cased = {r.lower(): r for r in mine}
        for rel, t, how in take:
            if rel not in mine and cased.setdefault(rel.lower(), rel) != rel:
                report.refused.append(rel)
                continue
            # Caps on what other sides can make this side write: one 8 MB blob named by 20,000 paths would
            # otherwise be 160 GB on this disk. What doesn't fit stays out (its base too, so it's tried again).
            new_file = how == "conflict" or rel not in mine
            grow = t[1] if new_file else t[1] - mine[rel][1]
            if total + grow > MAX_TOTAL or (new_file and count >= MAX_FILES):
                report.refused.append(rel)
                continue
            if t[1] > self._download_left:
                report.pending += 1
                continue  # next pass
            self._download_left -= t[1]
            total += grow
            count += new_file
            queue.append((rel, t, how))
        batch: list[tuple[str, Entry, str]] = []
        for i, job in enumerate(queue):
            batch.append(job)
            if i == len(queue) - 1 or sum(t[1] for _, t, _ in batch) >= BATCH:
                self._take(io, side, batch, their_hist, mine, sizes, report, new_base)
                batch = []
        self.state.setdefault("bases", {})[side] = {k: list(v) for k, v in new_base.items()}

    def _take(self, io: items.VaultIO, side: str, batch: list[tuple[str, Entry, str]],
              their_hist: dict[str, list[str]], mine: dict[str, Entry], sizes: dict[str, int], report: Report,
              new_base: dict[str, Entry]) -> None:
        blobs = items.read_many(io, sorted({BLOB + t[0] for _, t, _ in batch}), sizes, limit=MAX_FILE)
        for rel, t, how in batch:
            data = blobs.get(BLOB + t[0])
            if data is None or _sha(data) != t[0]:
                continue  # not there (yet): the base stays, so it is tried again next pass
            m = mine.get(rel)
            try:
                if not self._unchanged(rel, m):
                    continue  # written here meanwhile: the next pass sees it as a change of this side
                if how == "take" or m is None:
                    if m is not None:
                        self._trash(rel)
                    mine[rel] = self._put_local(rel, data, t[2], _joined(their_hist.get(rel, [])))
                    report.taken.append(rel)
                else:
                    mine.update(self._conflict(rel, m, t, side, data, their_hist.get(rel, []), report))
            except (OSError, RuntimeError, ValueError) as e:  # RuntimeError: a link loop in resolve()
                log.warning("memory sync: can't write %s: %s", self._name(rel), self._why(e))
                continue
            self._set_base(new_base, rel, t)

    def _touch(self, rel: str, m: Entry, mtime: float) -> Entry:
        """The same file with a newer time, which is when it was last meant to be there."""
        mtime = min(mtime, self.clock() + 86400)  # another side's clock may be off, or lie
        path = self.folder / rel
        if mtime <= m[2] or not self._unchanged(rel, m):
            return m
        try:
            os.utime(self._inside(rel), (mtime, mtime))
            st = path.stat()
        except (OSError, RuntimeError):
            return m
        self.state["hashes"][rel] = [st.st_mtime_ns, st.st_size, m[0]]
        return (m[0], st.st_size, round(st.st_mtime, 3))

    # ----------------------------------------------------------------------------------------- many deletions at once
    def _stopped(self) -> dict[str, Any]:
        s = self.state.get("stopped")
        return s if isinstance(s, dict) else {}

    def _agree(self, rel: str, sha: str) -> None:
        self.state.setdefault("agreed", {})[rel] = [sha, self.clock()]

    def _agreed(self, rel: str, sha: str) -> bool:
        a = (self.state.get("agreed") or {}).get(rel)
        return isinstance(a, list) and a[0] == sha

    def _too_many(self, way: str, n: int, total: int) -> bool:
        """n more deletions on top of the ones of the last hour; counts them when they may pass."""
        now, lately = self.clock(), self.state.setdefault("lately", {})
        lately[way] = [x for x in lately.get(way) or [] if 0 <= now - x[0] < 3600]
        before = sum(x[1] for x in lately[way])
        if n and many(n + before, total + before):
            return True
        if n:
            lately[way].append([now, n])
        return False

    def _stop_in(self, side: str, deleted: dict[str, Entry], still: set[str], total: int) -> set[str]:
        """Which of a side's deletions wait. still: the contents that side has, under whatever name."""
        real = {rel: m for rel, m in deleted.items() if m[0] not in still and not self._agreed(rel, m[0])}
        stopped = self._stopped()
        was = (stopped.get("in") or {}).get(side) or {}
        since = (stopped.get("since") or {}).get(side)
        if self.private and was and self.clock() - float(since or 0) > STOP_DAYS * 86400:
            was, new = {}, {}  # nobody on another device has said keep them; what comes on top now goes with them only
            real = {rel: m for rel, m in real.items() if rel in ((stopped.get("in") or {}).get(side) or {})}
        else:
            new = {rel: m for rel, m in real.items() if rel not in was}
            if new and not self._too_many("in " + side, len(new), total):
                new = {}
        self._waits.setdefault("in", {})[side] = out = {rel: m for rel, m in real.items() if rel in was or rel in new}
        return set(out)

    def _stop_out(self, mine: dict[str, Entry]) -> dict[str, Entry]:
        """Files that were in the folder at the last pass and aren't now, when they are too many to tell the others."""
        own, have = self._own() or {}, {e[0] for e in mine.values()}
        lost = {rel: e for rel, e in own.items() if rel not in mine and rel not in self._held and rel not in self._begun
                and not skipped(rel) and e[0] not in have and not self._agreed(rel, e[0])}
        was = self._stopped().get("out") or {}
        new = {rel: e for rel, e in lost.items() if rel not in was}
        if self.private and new and 2 * len(new) <= len(own):
            new = {}  # a cloud chat was asked to; the person's own devices ask them when there are many
        elif new and not self._too_many("out", len(new), len(own)):
            new = {}
        return {rel: e for rel, e in lost.items() if rel in was or rel in new}

    def _answered(self, mine: dict[str, Entry]) -> None:
        """Do what the person said about the deletions that waited."""
        path = self.home / ANSWER
        try:
            said = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return
        path.unlink(missing_ok=True)
        stopped = self._stopped()
        if not isinstance(said, dict) or not stopped or said.get("id") != stopped.get("id"):
            return
        out = {k: e for k, v in (stopped.get("out") or {}).items() if (e := _entry(v)) is not None}
        there = {k: e for x in (stopped.get("in") or {}).values() for k, v in x.items() if (e := _entry(v)) is not None}
        if said.get("keep") is True:
            self.state["fetch"] = {**(self.state.get("fetch") or {}), **{k: list(e) for k, e in out.items()}}
            for rel in there:
                if rel in mine:  # newer than every deletion that was asked for
                    mine[rel] = self._touch(rel, mine[rel], self.clock())
                for base in (self.state.get("bases") or {}).values():
                    base.pop(rel, None)
        else:
            for rel, e in {**out, **there}.items():
                self._agree(rel, e[0])
        self.state["stopped"] = None

    def _fetch(self, io: items.VaultIO, mine: dict[str, Entry], sizes: dict[str, int], report: Report) -> None:
        """Bring files that this folder lost back from the vault, as many as fit in one pass."""
        want = {k: e for k, v in (self.state.get("fetch") or {}).items() if (e := _entry(v)) is not None and k not in mine}
        left = dict(want)
        for rel, e in sorted(want.items()):
            if e[1] > self._download_left:
                break
            data = items.read_many(io, [BLOB + e[0]], sizes, limit=MAX_FILE).get(BLOB + e[0])
            if data is None or _sha(data) != e[0]:
                if BLOB + e[0] not in sizes and not any(n.startswith(BLOB + e[0]) for n in sizes):
                    del left[rel]  # the vault has it no more
                continue
            self._download_left -= e[1]
            try:
                if not os.path.lexists(self.folder / rel):
                    mine[rel] = self._put_local(rel, data, self.clock(), self._hist(rel))
                    report.taken.append(rel)
                del left[rel]
            except (OSError, RuntimeError, ValueError) as err:
                log.warning("memory sync: can't write %s: %s", self._name(rel), self._why(err))
        self.state["fetch"] = {k: list(e) for k, e in left.items()}
        report.pending += len(left)

    @staticmethod
    def _set_base(base: dict[str, Entry], rel: str, e: Entry | None) -> None:
        if e is None:
            base.pop(rel, None)
        else:
            base[rel] = e

    def _conflict(self, rel: str, m: Entry, t: Entry, side: str, data: bytes, their_hist: list[str],
                  report: Report) -> dict[str, Entry]:
        """Both sides changed rel: the newer version stays at rel, the other goes next to it. The one that stays
        lists both as replaced, so the other side takes it rather than seeing a conflict again."""
        now = self.clock()
        both = _joined(self._hist(rel), their_hist, [m[0], t[0]])
        if t[2] > m[2]:  # theirs is newer: this side's file moves aside
            loser = self._free(rel, self.side)
            os.replace(self._inside(rel), self._inside(loser))
            self.state["hashes"].pop(rel, None)
            st = (self.folder / loser).stat()
            moved = (m[0], st.st_size, round(st.st_mtime, 3))
            self.state["hashes"][loser] = [st.st_mtime_ns, st.st_size, m[0]]
            out = {loser: moved, rel: self._put_local(rel, data, t[2], both)}
        else:
            loser = self._free(rel, side)
            out = {loser: self._put_local(loser, data, t[2], [])}
            self.state["hist"][rel] = [h for h in both if h != m[0]][-HIST:]
        report.conflicts.append(loser)
        entry = {"path": rel, "kept": loser, "other": side, "at": now}
        self.state["conflicts"] = (self.state.get("conflicts") or [])[-199:] + [entry]
        log.warning("memory sync: %s changed on both %s and %s; the other version is kept as %s",
                    self._name(rel), self.side, side, self._name(loser))
        return out

    # ------------------------------------------------------------------------------------------------ upload
    def _upload(self, io: items.VaultIO, mine: dict[str, Entry], listing: dict[str, int],
                report: Report) -> dict[str, Entry]:
        """The manifest to write: every file whose blob is in the vault (uploaded now if the pass budget allows),
        and for the rest the version last synced. A file this side still has but can't send (it grew past MAX_FILE,
        it can't be read now) also keeps its last synced version, so no other side reads it as deleted; so does a
        file an earlier version synced and this one skips (a project's AGENTS.md, #1279), so a side still on that
        version doesn't delete its copy."""
        own = self._own() or {}
        have = {n[len(BLOB):] for n in listing if n.startswith(BLOB) and not items.is_part(n)}
        files: dict[str, Entry] = {rel: e for rel, e in own.items()
                                   if (rel in self._held or rel in self._missing or skipped(rel)) and rel not in mine}
        budget = self.max_pass_upload
        for rel, e in sorted(mine.items()):
            if e[0] not in have and budget > 0:
                try:
                    data: bytes | None = _read_local(self.folder / rel)
                except OSError:
                    data = None
                if data is not None and _sha(data) == e[0]:
                    items.write(io, BLOB + e[0], data, listing)
                    have.add(e[0])
                    budget -= len(data)
                    report.uploaded += 1
                    report.uploaded_bytes += len(data)
            if e[0] in have:
                files[rel] = e
            else:
                report.pending += 1
                if rel in own:
                    files[rel] = own[rel]
        for rel, v in (self.state.get("fetch") or {}).items():  # on its way back here: not gone
            if rel not in files and (e := _entry(v)) is not None and e[0] in have:
                files[rel] = e
        return files

    # ---------------------------------------------------------------------------------------------------- run
    def _rescope(self, scope: str) -> None:
        """The state is about one account's vault: another account (signed out and into another one, an account
        made again) starts from nothing but the hash cache, with a dry run, so the old account's bases never read
        as deletes in the new one."""
        if self.state.get("scope") == scope:
            return
        if self.state.get("scope") is not None or self.state.get("own") is not None:
            log.info("memory sync (%s): another account than last time, starting over", self.side)
        self.state = {"v": VERSION, "side": self.side, "scope": scope, "dry_run": 0,
                      "hashes": self.state.get("hashes") or {}, "bases": {}, "own": None,
                      "hist": self.state.get("hist") or {}, "own_hist": {}, "conflicts": []}

    def run(self, io: items.VaultIO, scope: str | None = None, pcs: Mapping[str, Any] | None = None,
            signer: Any = None) -> Report:
        """One pass. scope: the account the vault belongs to (see _rescope). pcs: on a PC, {device id: public keys}
        of the account's PCs as its signed device log says; then the instruction notes (instructions()) change here
        only through a PC side's manifest signed with one of those keys, and not older than the last one taken from
        that side. The server can write any item of the cloud vault, and so can every other device of the account:
        without this, either could plant rules or skills that the PC's agent, which has a shell, follows; the
        signature means the server's own record of who wrote an item isn't trusted for it (#1279). None (the
        server's own copy, tests): every side may change every note. signer: this PC's device keys; its manifest is
        signed with them, so the other PCs take its rules and skills."""
        report = Report(self.side)
        if scope is not None:
            self._rescope(scope)
        if self.private:
            _make_dirs(self.folder, True)
            if _POSIX:
                os.chmod(self.folder, 0o700)
        mine, too_large = self.scan()
        report.too_large = too_large
        self._begun = {rel: e for rel, e in mine.items() if e[0] in STARTING} if self.side == "web" else {}
        mine = {rel: e for rel, e in mine.items() if rel not in self._begun}
        listing = io.list()
        own_name = MANIFEST + self.side
        if not self.state.get("dry_run"):
            self._dry_run(mine, too_large, listing)
            report.dry_run = True
            self.state["moved"] = self.clock()
            self._save()
            return report
        today = time.strftime("%Y%m%d", time.localtime(self.clock()))
        if self.state.get("pruned") != today:
            self.prune_trash()
            self.state["pruned"] = today
        self._download_left = self.max_pass_download
        told = self.state.get("own_gone") or {}  # what this side's list in the vault says
        self._waits: dict[str, Any] = {}
        now = self.clock()
        self.state["agreed"] = {k: v for k, v in (self.state.get("agreed") or {}).items()
                                if isinstance(v, list) and now - v[1] < TRASH_DAYS * 86400}
        if self.state.get("own") is None and own_name in listing:
            # This side begins again, but its last list is still in the vault: what is in it may be nowhere else yet.
            for _name, value in each_manifest(io, [own_name], listing, self.private):
                last = parse_manifest(value) or {}
                if value and value.get("side") == self.side and (pcs is None or signer is not None
                                                                 and signed_by_pc(own_name, scope, value, pcs) == signer.device_id):
                    self.state["fetch"] = {k: list(e) for k, e in last.items() if k not in mine}
                    self.state["own_gone"] = {k: list(g) for k, g in parse_gone(value).items() if k not in last}
        self._answered(mine)
        self._missing = self._stop_out(mine)
        if self._missing and self.private:
            self.state["fetch"] = {**(self.state.get("fetch") or {}), **{k: list(e) for k, e in self._missing.items()}}
        if self.state.get("fetch"):
            self._fetch(io, mine, listing, report)
            self._missing = {k: e for k, e in self._missing.items() if k not in mine}
        # What was deleted here since the last pass, before the others' lists are read: a side that got the note late, and
        # lists it only now, must not bring it back.
        self.state["own_gone"] = {**(self.state.get("own_gone") or {}), **{
            rel: [e[0], now] for rel, e in (self._own() or {}).items()
            if rel not in mine and rel not in self._missing and rel not in self._held and rel not in self._begun
            and not skipped(rel) and rel not in (self.state.get("fetch") or {})}}
        # Any device of the account can write any item of the cloud vault, so every manifest is read as hostile:
        # only well-formed side names, at most MAX_SIDES of them, each at most MAX_MANIFEST once opened.
        names = sorted(n for n in listing if n.startswith(MANIFEST) and not items.is_part(n) and n != own_name
                       and safe_side(n[len(MANIFEST):]))[:MAX_SIDES]
        if self.private:  # what this side remembers of a side whose manifest is gone would only pile up here
            self.state["bases"] = {k: v for k, v in (self.state.get("bases") or {}).items() if MANIFEST + k in names}
        entries = 0
        for name, value in each_manifest(io, names, listing, self.private):
            theirs = parse_manifest(value)
            side = name[len(MANIFEST):]
            if theirs is None or value.get("side") != side:
                continue
            entries += len(theirs)
            if self.private and entries > SERVER_ENTRIES:
                break
            trusted = pcs is None or self._trusted(name, side, scope, value, pcs)
            self._merge(io, side, theirs, parse_hist(value), mine, listing, report, parse_gone(value), trusted,
                        parse_sure(value))
        self._wait(report, mine)
        files = self._upload(io, mine, listing, report)
        own_hist = self.state.get("own_hist") or {}
        hist = {rel: own_hist.get(rel, []) if e != mine.get(rel) else self._hist(rel) for rel, e in files.items()}
        hist = {k: v for k, v in hist.items() if v}
        gone = self._gone(files)
        sure = sorted(rel for rel, v in gone.items() if self._agreed(rel, v[0]))
        signed = signer is not None
        if files != self._own() or hist != own_hist or gone != told \
                or sure != self.state.get("own_sure", []) \
                or own_name not in listing or signed != bool(self.state.get("own_signed")):
            value: dict[str, Any] = {"v": VERSION, "side": self.side, "updated": self.clock(),
                                     "files": {k: list(v) for k, v in files.items()}, "hist": hist, "gone": gone}
            if sure:
                value["sure"] = sure
            if signer is not None:
                value = sign_manifest(signer, own_name, scope, value)
            items.write_json(io, own_name, value, listing)
            self.state["own_signed"] = signed
            self.state["own"] = {k: list(v) for k, v in files.items()}
            self.state["own_hist"] = hist
            self.state["own_gone"] = gone
            self.state["own_sure"] = sure
            report.wrote_manifest = True
        held = sorted(set(report.held))
        if held and held != self.state.get("held"):  # once per change, not every minute
            log.warning("memory sync (%s): %d instruction notes changed by a side that isn't one of your PCs were "
                        "not applied: %s", self.side, len(held), ", ".join(self._name(h) for h in held[:20]))
        self.state["held"] = held
        self.state["pending"] = report.pending
        if report.taken or report.deleted:
            self.state["moved"] = self.clock()  # the night care waits until nothing comes in (kasa_care.settled)
        self._save()
        if report.changed():
            log.info("memory sync (%s): %d taken, %d deleted, %d conflicts, %d blobs up (%d bytes), %d pending",
                     self.side, len(report.taken), len(report.deleted), len(report.conflicts), report.uploaded,
                     report.uploaded_bytes, report.pending)
        return report

    def _wait(self, report: Report, mine: dict[str, Entry]) -> None:
        """Keep what waits for a person, under one id for as long as it is the same or less."""
        out = {k: list(e) for k, e in self._missing.items() if k not in mine} if not self.private else {}
        there = {side: {k: list(e) for k, e in x.items()} for side, x in self._waits.get("in", {}).items() if x}
        report.stopped = sorted({*out, *(k for x in there.values() for k in x)})
        if not report.stopped:
            self.state["stopped"] = None
            return
        was = self._stopped()
        known = set(was.get("out") or {}).union(*(was.get("in") or {}).values())
        before, since = was.get("since") or {}, {}
        for side, x in there.items():
            same = set(x) <= set((was.get("in") or {}).get(side) or {})
            since[side] = before[side] if same and side in before else self.clock()
        new = not set(report.stopped) <= known
        self.state["stopped"] = {"id": secrets.token_hex(8) if new else was["id"], "since": since, "out": out, "in": there}
        if new:
            log.warning("memory sync (%s): %d notes are about to be deleted at once; nothing is deleted until you say so "
                        "on the Memory page", self.side, len(report.stopped))

    def _trusted(self, name: str, side: str, scope: str | None, value: dict[str, Any],
                 pcs: Mapping[str, Any]) -> bool:
        """May this manifest change instruction notes here? Only a PC side's, signed by one of the account's PCs, and
        not older than the last one taken from that side (the server could serve an old signed one again, #1279)."""
        if not side.startswith("pc:") or not signed_by_pc(name, scope, value, pcs):
            return False
        updated = value.get("updated")
        if not isinstance(updated, (int, float)) or isinstance(updated, bool) or not math.isfinite(updated):
            return False
        seen = self.state.setdefault("signed_seen", {})
        if updated < seen.get(side, 0):
            return False
        seen[side] = updated
        return True

    def _gone(self, files: dict[str, Entry]) -> dict[str, list[Any]]:
        """{path: [sha256, when]} of the files this side's manifest named before and no longer does, for GONE_DAYS.
        Only this deletes a file on another side (see _merge)."""
        now = self.clock()
        old = self.state.get("own_gone") or {}
        out = {k: v for k, v in old.items() if k not in files and isinstance(v, list) and len(v) == 2
               and isinstance(v[1], (int, float)) and now - v[1] < GONE_DAYS * 86400}
        for rel, e in (self._own() or {}).items():
            if rel not in files:
                out[rel] = [e[0], now]
        return dict(sorted(out.items(), key=lambda x: -x[1][1])[:MAX_GONE])

    def _dry_run(self, mine: dict[str, Entry], too_large: list[str], listing: dict[str, int]) -> None:
        have = {n[len(BLOB):] for n in listing if n.startswith(BLOB)}
        new = {rel: e for rel, e in mine.items() if e[0] not in have}
        lines = [f"memory sync dry run ({self.side}): {len(mine)} files, {sum(e[1] for e in mine.values())} bytes; "
                 f"{len(new)} files ({sum(e[1] for e in new.values())} bytes) not in the vault yet; "
                 f"{len(too_large)} left out (too large)"]
        lines += [f"  send {e[1]:>9}  {rel}" for rel, e in sorted(new.items())]
        lines += [f"  skip {'':>9}  {rel}" for rel in too_large]
        self.home.mkdir(parents=True, exist_ok=True)
        (self.home / "memory-dry-run.txt").write_text("\n".join(lines) + "\n", encoding="utf-8")
        log.info("%s; the list is in %s, the sync starts on the next pass", lines[0], self.home / "memory-dry-run.txt")
        for line in lines[1:201] if not self.private else ():
            log.info("%s", line)
        self.state["dry_run"] = self.clock()

    # ------------------------------------------------------------------------------------------------- status
    def status(self) -> dict[str, Any]:
        """For Settings → Connections → Cloud and phone: the conflict files still in the folder (the user merges and
        deletes them)."""
        open_ = []
        for dirpath, dirnames, filenames in os.walk(self.folder):  # never into links
            rel_dir = Path(dirpath).relative_to(self.folder).as_posix()
            rel_dir = "" if rel_dir == "." else rel_dir + "/"
            dirnames[:] = [d for d in dirnames if not skipped_dir(rel_dir + d)]
            open_ += [rel_dir + n for n in filenames if _CONFLICT.search(n) and not skipped(rel_dir + n)]
        own = self._own()
        return {"side": self.side, "dry_run_done": bool(self.state.get("dry_run")), "files": len(own or {}),
                "conflicts": sorted(open_)}


def collect_garbage(io: items.VaultIO, updated: dict[str, float], now: float) -> int:
    """Delete blobs no manifest names that were written more than GARBAGE_AGE ago (server side: it alone knows
    when items were written). Returns how many. An item that isn't a side's manifest (safe_side) names nothing."""
    listing = io.list()
    names = sorted(n for n in listing if n.startswith(MANIFEST) and not items.is_part(n) and safe_side(n[len(MANIFEST):]))
    if len(names) > MAX_SIDES + 1:
        return 0
    used: set[str] = set()
    for _name, value in each_manifest(io, names, listing, True):
        files = parse_manifest(value)
        if files is None:
            return 0  # a manifest didn't read: don't guess what it names
        used.update(e[0] for e in files.values())
    gone = 0
    for name in listing:
        if name.startswith(BLOB) and not items.is_part(name) and name[len(BLOB):] not in used \
                and now - updated.get(name, now) > GARBAGE_AGE:
            items.remove(io, name, listing)
            gone += 1
    return gone
