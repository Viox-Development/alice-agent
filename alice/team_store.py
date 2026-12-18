"""Project store: on-disk locations, lists and helpers for saved projects and project templates."""

from __future__ import annotations

import json
import re
import time
from pathlib import Path
from typing import Any

from alice.tools.base import ToolError


# What a project list row keeps of each agent: enough for the screens to count who works now, name each agent's model and
# say why an ended one ended (#1223).
ROW_FIELDS = ("name", "status", "model", "picked", "replaces", "replaced_by")


def projects_dir() -> Path:
    from alice.config import alice_home

    d = alice_home() / "projects"
    d.mkdir(parents=True, exist_ok=True)
    return d


def _read_saved(f: Path, tries: int = 10) -> str:
    """Read the saved file. On Windows, trying to open it while another thread is replacing it with a new version
    (replace) raises PermissionError; wait briefly and retry."""
    for i in range(tries):
        try:
            return f.read_text(encoding="utf-8")
        except PermissionError:
            if i == tries - 1:
                raise
            time.sleep(0.05)
    return ""


def _slim(messages: list[dict[str, Any]], limit: int = 6000) -> list[dict[str, Any]]:
    """Conversation to be written to disk: images are dropped and very long tool outputs are truncated."""
    from alice.providers.router import SAVED_IMAGE, strip_images

    out = []
    for m in strip_images(messages, SAVED_IMAGE):
        m = dict(m)
        if isinstance(m.get("content"), str) and len(m["content"]) > limit:
            m["content"] = m["content"][:limit] + f"\n... [{len(m['content']) - limit} karakter kaydedilmedi]"
        out.append(m)
    return out


# list_projects cache: path -> ((mtime, size), row). Project files with logs can run to several MB; the Projects
# page used to read and parse all of them from scratch on every open. An unchanged file's row is reused.
_list_cache: dict[str, tuple[tuple[int, int], dict[str, Any]]] = {}


def list_projects() -> list[dict[str, Any]]:
    out = []
    for f in projects_dir().glob("*.json"):
        try:
            st = f.stat()
            sig = (st.st_mtime_ns, st.st_size)
        except OSError:
            continue
        hit = _list_cache.get(str(f))
        if hit is not None and hit[0] == sig:
            out.append(dict(hit[1]))
            continue
        try:
            # If the project was being saved at that moment (Windows replace), a plain read raised PermissionError,
            # and the project dropped out of the list: a finished project looked "yok" (missing).
            data = json.loads(_read_saved(f))
        except (OSError, json.JSONDecodeError):
            continue
        if not isinstance(data, dict):
            continue  # not a project: one such file used to take the whole Projects page down
        members = [m for m in _list(data.get("members")) if isinstance(m, dict)]
        questions = [q for q in _list(data.get("questions")) if isinstance(q, dict)]
        status = data.get("status") or "stopped"
        out.append({"id": data.get("id") or f.stem, "title": data.get("title") or "", "goal": data.get("goal", ""),
                    "created": data.get("created", 0), "updated": data.get("updated", 0),
                    "origin": data.get("origin", "alice"), "cwd": data.get("cwd", ""),
                    "status": status if status in ("done", "stopped") else "stopped",
                    "questions": sum(1 for q in questions if not q.get("answer")),
                    "members": [_member_row(m) for m in members]})
        _list_cache[str(f)] = (sig, dict(out[-1]))
    return sorted(out, key=lambda x: -_stamp(x.get("updated") or x.get("created")))


def _member_row(m: dict[str, Any]) -> dict[str, Any]:
    """An agent as a list row; a project saved before #1223 has no model fields: they read as empty."""
    return {"name": m.get("name"), "status": m.get("status"),
            **{k: str(m.get(k) or "") for k in ROW_FIELDS if k not in ("name", "status")}}


def _list(value: Any) -> list[Any]:
    return value if isinstance(value, list) else []


def _stamp(value: Any) -> float:
    """A saved time as a number for sorting; a value that is not a number sorts as oldest."""
    try:
        return float(value or 0)
    except (TypeError, ValueError):
        return 0.0


def guess_check(cwd: Path) -> str:
    """Guess the project's test command (offered as a suggestion in the new project window)."""
    try:
        if (cwd / "package.json").is_file():
            data = json.loads((cwd / "package.json").read_text(encoding="utf-8"))
            scripts = data.get("scripts") if isinstance(data, dict) else None
            if isinstance(scripts, dict) and scripts.get("test"):
                return "npm test"
        if any((cwd / f).is_file() for f in ("pytest.ini", "tox.ini")) or (cwd / "tests").is_dir() or \
                "pytest" in ((cwd / "pyproject.toml").read_text(encoding="utf-8")
                             if (cwd / "pyproject.toml").is_file() else ""):
            return "python -m pytest -q"
        if (cwd / "Cargo.toml").is_file():
            return "cargo test"
        if (cwd / "go.mod").is_file():
            return "go test ./..."
    except (OSError, ValueError):
        pass  # no test command guessed
    return ""


def templates_dir() -> Path:
    from alice.config import alice_home

    d = alice_home() / "project_templates"
    d.mkdir(parents=True, exist_ok=True)
    return d


def _tpl_file(name: str) -> Path:
    slug = re.sub(r"[^a-z0-9_-]+", "-", name.strip().lower().replace("ı", "i").replace("ş", "s").replace("ğ", "g")
                  .replace("ü", "u").replace("ö", "o").replace("ç", "c")).strip("-")[:40]
    if not slug:
        raise ToolError("the template name is empty")
    return templates_dir() / f"{slug}.json"


def list_templates() -> list[dict[str, Any]]:
    out = []
    for f in sorted(templates_dir().glob("*.json")):
        try:
            out.append(json.loads(f.read_text(encoding="utf-8")))
        except (OSError, json.JSONDecodeError):
            continue
    return out


def delete_template(name: str) -> None:
    _tpl_file(name).unlink(missing_ok=True)
