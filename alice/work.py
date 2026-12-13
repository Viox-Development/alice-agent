"""Duet's Tasks and Create, for ALICE.

- Tasks: a job the user gives ALICE that takes more than one answer runs in its own chat (the session tool); that chat
  is a task. Its session meta carries {"task": {"parent": <chat that started it>, "started": ts, "archived": ts}}:
  "Mark done" archives it, the list hides archived ones.
- Suggested: ALICE's proposals ("shall I do this?"). Nothing runs until the user accepts one; accepting starts it as a
  task from the main chat. Kept in ~/.alice/suggested.json.
- Create: the files ALICE made and sent to the user (send_file), newest first. Kept in ~/.alice/created.json;
  "Archive" hides one from the page, the file stays on disk.
"""

from __future__ import annotations

import json
import secrets
import threading
import time
from pathlib import Path
from typing import Any

from alice.config import alice_home

_lock = threading.Lock()
MAX_CREATED = 300
MAX_SUGGESTED = 30


def _load(name: str) -> list[dict[str, Any]]:
    try:
        data = json.loads((alice_home() / name).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    return [x for x in data if isinstance(x, dict)] if isinstance(data, list) else []


def _save(name: str, rows: list[dict[str, Any]]) -> None:
    path = alice_home() / name
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(rows, ensure_ascii=False, indent=1), encoding="utf-8")
    tmp.replace(path)


# ----------------------------------------------------------------------- Create: files ALICE made
def record_created(files: list[dict[str, Any]], sid: str = "") -> None:
    """send_file showed these files to the user: they go to the top of Create (a file sent again moves up)."""
    if not files:
        return
    now = time.time()
    list_created()  # the first file: gather the earlier ones before this one goes on top
    with _lock:
        rows = _load("created.json")
        paths = {str(f.get("path")) for f in files}
        rows = [r for r in rows if str(r.get("path")) not in paths]
        for f in files:
            rows.insert(0, {"path": str(f.get("path")), "name": str(f.get("name") or Path(str(f.get("path"))).name),
                            "size": int(f.get("size") or 0), "ts": now, "sid": sid})
        _save("created.json", rows[:MAX_CREATED])


def _backfill() -> None:
    """The first time: the files ALICE already sent in earlier chats (send_file kept them on the tool message)."""
    from alice.session import sessions_dir

    found: dict[str, dict[str, Any]] = {}
    for f in sessions_dir().glob("*.json"):
        try:
            data = json.loads(f.read_text(encoding="utf-8"))
            ts = f.stat().st_mtime
        except (OSError, ValueError):
            continue
        msgs = data.get("messages") if isinstance(data, dict) else data
        for m in msgs or []:
            for x in (m.get("_files") or []) if isinstance(m, dict) else []:
                p = str(x.get("path") or "")
                if p and (p not in found or found[p]["ts"] < ts):
                    found[p] = {"path": p, "name": str(x.get("name") or Path(p).name), "size": int(x.get("size") or 0),
                                "ts": ts, "sid": f.stem}
    _save("created.json", sorted(found.values(), key=lambda r: r["ts"], reverse=True)[:MAX_CREATED])


def list_created(include_archived: bool = False) -> list[dict[str, Any]]:
    if not (alice_home() / "created.json").exists():
        with _lock:
            if not (alice_home() / "created.json").exists():
                try:
                    _backfill()
                except OSError:
                    pass
    out = []
    for r in _load("created.json"):
        if r.get("archived") and not include_archived:
            continue
        p = Path(str(r.get("path") or ""))
        if not p.is_file():
            continue  # moved or deleted since: nothing to open
        out.append({**r, "size": p.stat().st_size})
    return out


def archive_created(path: str) -> bool:
    with _lock:
        rows = _load("created.json")
        hit = False
        for r in rows:
            if str(r.get("path")) == path:
                r["archived"] = time.time()
                hit = True
        if hit:
            _save("created.json", rows)
        return hit


# ----------------------------------------------------------------------- Suggested
def add_suggestion(title: str, prompt: str, why: str = "", source: str = "") -> dict[str, Any]:
    title = " ".join(title.split())[:120]
    prompt = prompt.strip()[:4000]
    if not title or not prompt:
        raise ValueError("a suggestion needs a title and a prompt")
    with _lock:
        rows = _load("suggested.json")
        same = next((r for r in rows if r.get("title", "").lower() == title.lower()), None)
        if same:  # the same proposal again: refresh it, don't list it twice
            same.update({"prompt": prompt, "why": why.strip()[:600], "ts": time.time()})
            _save("suggested.json", rows)
            return same
        row = {"id": secrets.token_hex(4), "title": title, "prompt": prompt, "why": why.strip()[:600],
               "source": source[:60], "ts": time.time()}
        rows.insert(0, row)
        _save("suggested.json", rows[:MAX_SUGGESTED])
        return row


def list_suggestions() -> list[dict[str, Any]]:
    return _load("suggested.json")


def take_suggestion(sid: str) -> dict[str, Any] | None:
    """Remove the suggestion and return it (accepted or dismissed)."""
    with _lock:
        rows = _load("suggested.json")
        row = next((r for r in rows if r.get("id") == sid), None)
        if row is not None:
            _save("suggested.json", [r for r in rows if r is not row])
        return row


# ----------------------------------------------------------------------- Tasks: ALICE's work chats
def task_meta(parent: str) -> dict[str, Any]:
    return {"parent": parent, "started": time.time()}


def list_tasks(meta: dict[str, dict[str, Any]], running: set[str], sessions_dir: Path,
               include_archived: bool = False) -> list[dict[str, Any]]:
    """The task chats with their state: running (working now), ready (finished, waiting for review) or done."""
    rows = []
    for sid, m in meta.items():
        t = m.get("task") if isinstance(m, dict) else None
        if not isinstance(t, dict):
            continue
        if t.get("archived") and not include_archived:
            continue
        f = sessions_dir / f"{sid}.json"
        try:
            updated = f.stat().st_mtime
        except OSError:
            updated = float(t.get("started") or 0)
        state = "done" if t.get("archived") else "running" if sid in running else "ready"
        last, steps = "", 0
        try:
            data = json.loads(f.read_text(encoding="utf-8"))
            msgs = data.get("messages") if isinstance(data, dict) else data
            for msg in msgs or []:
                if msg.get("role") == "assistant":
                    steps += len(msg.get("tool_calls") or [])
                    if isinstance(msg.get("content"), str) and msg["content"].strip():
                        last = msg["content"].strip()
        except (OSError, ValueError, AttributeError):
            pass
        rows.append({"id": sid, "title": str(m.get("title") or m.get("auto_title") or ""), "parent": t.get("parent", ""),
                     "started": t.get("started") or 0, "updated": updated, "state": state, "steps": steps,
                     "summary": " ".join(last.split())[:400], "archived": t.get("archived") or 0})
    rows.sort(key=lambda r: r["updated"], reverse=True)
    return rows
