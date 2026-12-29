"""The person's own files, read and changed on ALICE's pages where no program of a computer can open them (place "web"):
the feeds, the test set, a service of their own, a plugin, a report, and what is in the folders ALICE works in.

    GET  /api/own/file?path=...    a text with its sha256, or a folder's list
    GET  /api/own/get?path=...     the file itself, or a folder as a .zip; inline=1 shows a page (sandboxed)
    POST /api/own/save             {path, text, sha256}: written only over the text that was read

Of ALICE_HOME only what is meant to be edited by hand: never .env, connect.json or anything else that holds a key. The
folders she works in are reached whole, but no link in them leads out."""

from __future__ import annotations

import hashlib
import os
import stat
import tempfile
import zipfile
from pathlib import Path
from typing import Any

from alice.config import alice_home
from alice.i18n import _

FILES = ("feeds.toml", "evals.toml")
FOLDERS = ("connect", "plugins", "reports")
TEXT_MAX = 1_000_000
GET_MAX = 200 * 1024 * 1024  # a file, or what is in a folder before it is packed
ZIP_FILES = 5000
LIST_MAX = 500
SKIP = {".git", "node_modules", "__pycache__", ".venv", "venv"}  # of a folder that is packed


class Refused(Exception):
    def __init__(self, text: str, status: int = 404):
        super().__init__(text)
        self.status = status


def find(asked: str, work: list[Path]) -> Path:
    """The real path of what was asked for. Refused when it isn't the person's to open here, or isn't there."""
    gone = Refused(_("file not found"))
    if not asked or "\0" in asked or not os.path.isabs(asked):
        raise gone
    real, home = os.path.realpath(asked), os.path.realpath(alice_home())
    for root in (home, *(os.path.realpath(w) for w in work)):
        stem = root.rstrip(os.sep)
        if real.startswith(stem) and real[len(stem):len(stem) + 1] in ("", os.sep):  # the folder itself, or in it
            if root == home:  # first, also when ALICE works in a folder around it
                inside = os.path.relpath(real, home)
                if inside not in FILES and inside.split(os.sep)[0] not in FOLDERS:
                    raise gone
            if os.path.isdir(real) or os.path.isfile(real):
                return Path(real)
            raise gone
    raise gone


def _text(path: Path) -> tuple[str, str] | None:
    """(text, sha256), or None when it isn't a text that the page can show."""
    if path.stat().st_size > TEXT_MAX:
        return None
    raw = path.read_bytes()
    try:
        return (raw.decode("utf-8"), hashlib.sha256(raw).hexdigest()) if b"\0" not in raw else None
    except UnicodeDecodeError:
        return None


def view(path: Path) -> dict[str, Any]:
    if path.is_dir():
        rows = []
        for e in sorted(os.scandir(path), key=lambda e: (not e.is_dir(), e.name.lower()))[:LIST_MAX]:
            if e.is_symlink() or e.name in SKIP:
                continue
            rows.append({"name": e.name, "path": e.path, "folder": e.is_dir(), "size": 0 if e.is_dir() else e.stat().st_size})
        return {"ok": True, "kind": "folder", "name": path.name, "path": str(path), "items": rows}
    size, found = path.stat().st_size, _text(path)
    if found is None:
        return {"ok": True, "kind": "file", "name": path.name, "path": str(path), "size": size}
    return {"ok": True, "kind": "text", "name": path.name, "path": str(path), "size": size, "text": found[0], "sha256": found[1]}


def save(path: Path, text: Any, sha256: Any) -> dict[str, Any]:
    if not isinstance(text, str) or len(text.encode("utf-8", "replace")) > TEXT_MAX or not path.is_file():
        raise Refused(_("the file is too big"), 413)
    old = _text(path)
    if old is None or old[1] != sha256:
        raise Refused(_("This file changed since you opened it. Open it again; your text is still in the box."), 409)
    if "\r\n" in old[0] and old[0].count("\r\n") == old[0].count("\n"):  # a text box hands every line end back as LF
        text = text.replace("\r\n", "\n").replace("\n", "\r\n")
    fd, part = tempfile.mkstemp(dir=str(path.parent), prefix=".alice-", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="") as f:
            f.write(text)
        os.chmod(part, stat.S_IMODE(path.stat().st_mode))
        os.replace(part, path)
    except BaseException:
        Path(part).unlink(missing_ok=True)
        raise
    return {"ok": True, "sha256": hashlib.sha256(text.encode("utf-8")).hexdigest()}


def pack(folder: Path) -> Any:
    """The folder as a .zip in a file that is gone when it is closed."""
    from alice.tools.github import SECRET_FILES

    out = tempfile.TemporaryFile()
    try:
        size = count = 0
        with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED, strict_timestamps=False) as z:
            for where, folders, files in os.walk(folder):
                folders[:] = [f for f in sorted(folders) if f not in SKIP and f != ".alice" and not os.path.islink(os.path.join(where, f))]
                for name in sorted(files):
                    p = os.path.join(where, name)
                    if os.path.islink(p) or not os.path.isfile(p) or SECRET_FILES.search(name):  # keys stay on this computer
                        continue
                    size, count = size + os.path.getsize(p), count + 1
                    if size > GET_MAX or count > ZIP_FILES:
                        raise Refused(_("This folder is too big to download in one piece. Open it and take what you need."), 413)
                    z.write(p, os.path.join(folder.name, os.path.relpath(p, folder)))
        out.seek(0)
        return out
    except BaseException:
        out.close()
        raise


def work_folders(state: Any) -> list[Path]:
    """Where ALICE works: the folders of the open chats and the ones used before."""
    from alice.app.folders import recent_dirs

    return [*(Path(c.ctx.cwd) for c in state._open_chats()), *(Path(d) for d in recent_dirs())]


def get(h: Any, state: Any, op: str, q: dict[str, list[str]]) -> None:
    """GET /api/own/<op> (h: server.py's handler)."""
    from alice.app.server import file_get_headers

    try:
        path = find(str((q.get("path") or [""])[0]), work_folders(state))
        if op == "file":
            return h._json(view(path))
        if op != "get":
            return h._json({"ok": False, "error": _("not found")}, 404)
        if path.is_dir():
            body, name, inline = pack(path), Path(path.name + ".zip"), False
        else:
            if path.stat().st_size > GET_MAX:
                raise Refused(_("the file is too big"), 413)
            body, name, inline = path.open("rb"), path, (q.get("inline") or [""])[0] == "1"
        with body:
            kind, extra = file_get_headers(name, inline)
            size = body.seek(0, os.SEEK_END)
            body.seek(0)
            h.send_response(200)
            for k, v in {"Content-Type": kind, "Content-Length": str(size), "Cache-Control": "no-store",
                         "X-Content-Type-Options": "nosniff", "Referrer-Policy": "no-referrer", **extra}.items():
                h.send_header(k, v.replace("\r", "").replace("\n", ""))
            h.end_headers()
            while size > 0 and (part := body.read(min(size, 1 << 16))):
                h.wfile.write(part)
                size -= len(part)
        return None
    except Refused as e:
        return h._json({"ok": False, "error": str(e)}, e.status)
    except PermissionError:
        return h._json({"ok": False, "error": _("file not found")}, 404)


def post(h: Any, state: Any, op: str, d: dict[str, Any]) -> None:
    try:
        if op != "save":
            raise Refused(_("not found"))
        return h._json(save(find(str(d.get("path") or ""), work_folders(state)), d.get("text"), d.get("sha256")))
    except Refused as e:
        return h._json({"ok": False, "error": str(e)}, e.status)
    except OSError as e:
        return h._json({"ok": False, "error": e.strerror or type(e).__name__}, 500)
