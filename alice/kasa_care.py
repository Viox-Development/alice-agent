"""Night care of the memory vault (alice/kasa.py): ALICE tidies its own beyin vault while the user is away.

beyin ships the checks (audit: near-duplicate notes, lint: broken links and orphans, triage: stale tasks) but on
purpose no model calls: deciding and editing is the running agent's job. This module is that agent's night shift:

1. A full copy of every note goes to ~/.alice/backups/kasa-care/<run>/ before anything changes.
2. beyin's checks run; with nothing to fix, the run ends there (no model call).
3. An agent with only the `memory` tool fixes what is clearly safe, through beyin's note-edit (which refuses to
   overwrite a note changed since it was read). It decides nothing that needs the user: a contradiction, or which of
   two facts is right, comes back as a question for the morning card.
4. What changed is measured against the copy, not taken from the agent's word. A run that changed more notes than
   the limit, or deleted a note, is rolled back whole.
5. Every run is logged (~/.alice/kasa-care.json) and can be undone in one go: a note edited again since the run is
   left alone and reported.
"""

from __future__ import annotations

import hashlib
import json
import logging
import shutil
import time
from pathlib import Path
from typing import Any, Callable

from alice import kasa
from alice.config import alice_home

log = logging.getLogger(__name__)

LIMIT = 8  # notes one night may change; [memory] care_limit
KEEP = 14  # snapshots kept
QUESTIONS = 3  # morning questions at most

PROMPT = """You are ALICE, doing the night care of your own memory vault while the user sleeps. Use only the `memory`
tool (beyin.py commands). beyin's checks found the items below.

Rules, all of them hard:
- Change at most {limit} notes in total. Fewer is better; skip anything you are not sure about.
- Read a note with note-read before you edit it, and edit with note-edit (expected_sha256 from that read).
- Never delete a note and never remove something the user wrote. To shorten, move old parts to an archive note and
  leave a link.
- Safe fixes: a broken [[link]] whose right target is clear; a missing link between two notes that are clearly about
  the same thing; merging a near-duplicate note into the older one when they say the same thing (keep the other note,
  with a one-line pointer to the merged one); a stale task or thread line that the vault itself shows is done.
- Not your decision: two notes that disagree, a fact that may have changed, anything about the user's life you would
  have to guess. Ask instead (below), one short question each, at most {questions}.
- Write the summary and the questions in the language the user writes their own notes in (their Core and session
  notes show it), not the app's language; only if the notes do not show one, use {lang}.
- Write no receipt and no session card: this run is logged by the app.

When done, answer with JSON only:
{{"summary": "one or two plain sentences in the user's notes' language: what you fixed", "questions": ["..."]}}

Findings:
{findings}
"""


def log_path() -> Path:
    return alice_home() / "kasa-care.json"


def backups_dir() -> Path:
    return alice_home() / "backups" / "kasa-care"


def _sha(p: Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest()


def _load() -> list[dict[str, Any]]:
    try:
        data = json.loads(log_path().read_text(encoding="utf-8"))
        return data if isinstance(data, list) else []
    except (OSError, ValueError):
        return []


def _save(runs: list[dict[str, Any]]) -> None:
    p = log_path()
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(".tmp")
    tmp.write_text(json.dumps(runs[-60:], ensure_ascii=False, indent=1), encoding="utf-8")
    tmp.replace(p)


def runs(n: int = 20) -> list[dict[str, Any]]:
    """Newest first."""
    return list(reversed(_load()))[:n]


def _manifest() -> dict[str, str]:
    vault = kasa.vault_dir()
    return {p.relative_to(vault).as_posix(): _sha(p) for p in kasa._notes()}


def snapshot(run_id: str) -> Path:
    """Copies every note (not beyin's hidden state) and writes their hashes next to them."""
    vault, dest = kasa.vault_dir(), backups_dir() / run_id
    dest.mkdir(parents=True, exist_ok=True)
    man = {}
    for p in kasa._notes():
        rel = p.relative_to(vault).as_posix()
        (dest / rel).parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(p, dest / rel)
        man[rel] = _sha(p)
    (dest / ".manifest.json").write_text(json.dumps(man, ensure_ascii=False), encoding="utf-8")
    return dest


def _prune() -> None:
    root = backups_dir()
    if not root.is_dir():
        return
    olds = sorted((d for d in root.iterdir() if d.is_dir()), key=lambda d: d.name)
    for d in olds[:-KEEP]:
        shutil.rmtree(d, ignore_errors=True)


def changes(snap: Path) -> list[dict[str, Any]]:
    """What differs between the snapshot and the vault now: changed, created, deleted notes."""
    before = json.loads((snap / ".manifest.json").read_text(encoding="utf-8"))
    after = _manifest()
    out = []
    for rel in sorted(set(before) | set(after)):
        b, a = before.get(rel), after.get(rel)
        if b == a:
            continue
        kind = "created" if b is None else "deleted" if a is None else "changed"
        out.append({"path": rel, "kind": kind, "before": b, "after": a})
    return out


def _restore(snap: Path, change: dict[str, Any]) -> None:
    target = kasa.vault_dir() / change["path"]
    if change["kind"] == "created":
        target.unlink(missing_ok=True)
    else:
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(snap / change["path"], target)


def findings() -> dict[str, Any]:
    """beyin's checks, cut down to what the agent can act on."""
    out: dict[str, Any] = {}
    code, text = kasa.cli(["audit", "--limit", "8"])
    if code == 0:
        data = kasa._last_json(text)
        out["near_duplicates"] = [
            {k: f.get(k) for k in ("type", "older_note", "newer_note", "overlap")}
            for f in data.get("findings") or [] if isinstance(f, dict)][:8]
    code, text = kasa.cli(["lint"])
    if code == 0:
        data = kasa._last_json(text)
        out["broken_links"] = [{k: b.get(k) for k in ("source", "line", "raw")}
                               for b in data.get("broken_links") or [] if isinstance(b, dict)][:10]
        out["orphans"] = list(data.get("orphans") or [])[:10]
        out["unlinked"] = list(data.get("unlinked") or [])[:10]
    code, text = kasa.cli(["triage"])
    if code == 0:
        data = kasa._last_json(text)
        tasks = data.get("tasks") or {}
        out["stale_tasks"] = list(tasks.get("stale_tasks") or [])[:8]
        threads = data.get("threads") or {}
        out["stale_threads"] = list(threads.get("stale_threads") or [])[:8]
    return {k: v for k, v in out.items() if v}


def _limit(cfg: Any) -> int:
    try:
        return max(1, int(((cfg.data.get("memory") or {}) if cfg else {}).get("care_limit", LIMIT)))
    except (TypeError, ValueError, AttributeError):
        return LIMIT


def make_agent(cfg: Any, session_id: str) -> Callable[[str], str]:
    """An unattended agent that has the memory tool and nothing else: night care cannot touch files, mail or the web."""

    def run(prompt: str) -> str:
        from alice.agent import Agent, NullUI
        from alice.decider import Decider
        from alice.permissions import Permissions
        from alice.providers.router import Router
        from alice.tools import ToolContext, cleanup
        from alice.tools.meta import Memory

        router = Router(cfg, background=True)
        decider = Decider.from_config(cfg, router)
        ctx = ToolContext(cwd=kasa.vault_dir(), config=cfg, router=router, decider=decider)
        ctx.state["session_id"] = session_id  # beyin ties the night's writes to this run
        agent = Agent(cfg, router, [Memory()], ctx, Permissions("auto"), NullUI(approve="n"), decider)
        try:
            return agent.run_turn(prompt) or ""
        finally:
            cleanup(ctx)
            decider.close()
            router.close()

    return run


def _answer(text: str) -> tuple[str, list[str]]:
    text = text or ""
    data = kasa._last_json(text)
    if not data and "{" in text:  # a model may wrap the JSON in a code fence or spread it over lines
        try:
            data = json.loads(text[text.find("{"): text.rfind("}") + 1])
        except ValueError:
            data = {}
        data = data if isinstance(data, dict) else {}
    summary = " ".join(str(data.get("summary") or "").split())[:400]
    qs = [" ".join(str(q).split())[:300] for q in data.get("questions") or [] if str(q).strip()][:QUESTIONS]
    return summary, qs


def due(now: float | None = None) -> bool:
    """Once a day."""
    last = _load()
    if not last:
        return True
    day = time.strftime("%Y-%m-%d", time.localtime(now or time.time()))
    return time.strftime("%Y-%m-%d", time.localtime(float(last[-1].get("at") or 0))) != day


def run(cfg: Any, agent: Callable[[str], str] | None = None, force: bool = False) -> dict[str, Any] | None:
    """One night's care. None when it is not due or memory is off."""
    if not kasa.enabled(cfg) or not kasa.vault_dir().is_dir() or not (force or due()):
        return None
    from alice import i18n

    run_id = time.strftime("%Y%m%d-%H%M%S")
    record: dict[str, Any] = {"id": run_id, "at": time.time(), "changes": [], "questions": [], "summary": "",
                              "status": "clean", "undone": False}
    found = findings()
    record["found"] = {k: len(v) for k, v in found.items()}
    if not found:
        _save(_load() + [record])
        return record
    limit = _limit(cfg)
    snap = snapshot(run_id)
    lang = i18n.LANGUAGE_NAMES.get(i18n.language(), i18n.language())
    prompt = PROMPT.format(limit=limit, lang=lang, questions=QUESTIONS,
                           findings=json.dumps(found, ensure_ascii=False, indent=1))
    try:
        text = (agent or make_agent(cfg, f"care-{run_id}"))(prompt)
    except Exception as e:  # noqa: BLE001 - a failed night is logged; whatever it wrote is checked below
        log.warning("memory care failed: %s", e)
        text, record["error"] = "", str(e)[:300]
    record["summary"], record["questions"] = _answer(text)
    found_changes = changes(snap)
    deleted = [c for c in found_changes if c["kind"] == "deleted"]
    if len(found_changes) > limit or deleted:
        for c in found_changes:
            _restore(snap, c)
        record["status"] = "rolled_back"
        record["reason"] = "deleted a note" if deleted else f"changed {len(found_changes)} notes (limit {limit})"
        record["changes"] = []
    else:
        record["changes"] = found_changes
        record["status"] = "changed" if found_changes else "nothing_changed"
    kasa.cli(["sync"])
    _save(_load() + [record])
    _prune()
    return record


def undo(run_id: str) -> dict[str, Any]:
    """Puts back what a run changed. A note edited again since the run is skipped, not overwritten."""
    all_runs = _load()
    rec = next((r for r in all_runs if r.get("id") == run_id), None)
    if rec is None:
        return {"ok": False, "error": "no such run"}
    if rec.get("undone"):
        return {"ok": True, "restored": [], "skipped": [], "already": True}
    snap = backups_dir() / run_id
    if rec.get("changes") and not snap.is_dir():
        return {"ok": False, "error": "the backup of this run is gone"}
    vault = kasa.vault_dir()
    restored, skipped = [], []
    for c in rec.get("changes") or []:
        cur = vault / c["path"]
        now = _sha(cur) if cur.is_file() else None
        if now != c.get("after"):
            skipped.append(c["path"])
            continue
        _restore(snap, c)
        restored.append(c["path"])
    rec["undone"] = True
    rec["undone_at"] = time.time()
    rec["undo_skipped"] = skipped
    _save(all_runs)
    kasa.cli(["sync"])
    return {"ok": True, "restored": restored, "skipped": skipped}


def for_brief(now: float | None = None) -> dict[str, Any] | None:
    """The last day's care for the morning card: what was fixed and what to ask."""
    now = now or time.time()
    for r in runs(3):
        if now - float(r.get("at") or 0) > 86400:
            break
        if r.get("undone") or r.get("status") == "clean":
            continue
        out = {"fixed_notes": len(r.get("changes") or []), "summary": r.get("summary") or "",
               "questions": r.get("questions") or []}
        if r.get("status") == "rolled_back":
            out["rolled_back"] = True
        if out["fixed_notes"] or out["questions"] or out.get("rolled_back"):
            return out
    return None
