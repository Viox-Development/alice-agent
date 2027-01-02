"""What a wake has to look for itself (alice/core/wakes.py, #1970): nobody tells when a file arrives, a program starts, a
measurement passes a limit or the checks of a pull request are through. No model is asked here.

Each look gets the wake, a place to remember what it saw (saved with the wake) and the time, and returns what happened since
the last look. The first look at a program only remembers; one at a measurement or a pull request tells at once what is so
already: "when my tests fail" also means the ones that have failed."""

from __future__ import annotations

import fnmatch
import glob
import os
import re
import time
from datetime import datetime
from typing import TYPE_CHECKING, Any

from alice.happened import Happening

if TYPE_CHECKING:
    from alice.core.wakes import Wake

UNFINISHED = (".crdownload", ".part", ".partial", ".tmp", ".download")
PR_RX = re.compile(r"([\w.-]+/[\w.-]+)#(\d+)")
# s between two looks of a wake; what isn't named here is looked for in every round
EVERY = {"program_starts": 5.0, "program_ends": 5.0, "measure": 20.0, "pr": 120.0}


# ------------------------------------------------------------------------------------------- time and files
def times(w: Wake, seen: dict[str, Any], now: float) -> list[Happening]:
    from alice.core.schedule import Cron

    due = Cron(w.target).next_after(datetime.fromtimestamp(float(seen.get("looked") or w.created))).timestamp()
    if due > now:
        return []
    seen["looked"] = now
    return [Happening("time", datetime.fromtimestamp(due).strftime("%Y-%m-%d %H:%M"),
                      "It is late: ALICE was not running at that time." if now - due > 600 else "")]


def files(w: Wake, seen: dict[str, Any], now: float) -> list[Happening]:
    new = look_at(w.target)
    if "files" not in seen:
        seen["files"] = new  # what is there now is no news
        return []
    old, settling = seen["files"], seen.get("settling") or {}
    if old and not new and not os.path.isdir(os.path.dirname(next(iter(old)))):
        return []  # the drive or the share is away: when it is back, its old files are no news
    changed = {p: sig for p, sig in new.items() if old.get(p) != sig}
    ready = [p for p, sig in changed.items() if settling.get(p) == sig]  # the same at two looks: written to the end
    if changed or settling or new != old:
        seen["settling"] = {p: sig for p, sig in changed.items() if p not in ready}
        seen["files"] = {p: new[p] if p in ready or p not in changed else old[p] for p in new if p in old or p in ready}
    return [Happening("file", p, "changed" if p in old else "new") for p in ready]


def look_at(pattern: str) -> dict[str, list[float]]:
    """The files of a path or pattern with when and how large they were written. A folder: what is in it."""
    path = os.path.expanduser(pattern)
    if os.path.isdir(path):
        names = glob.glob(os.path.join(glob.escape(path), "*"))
    elif os.path.exists(path) or not re.search(r"[*?]", path):  # the brackets in "report [final].txt" are its name
        names = [path]
    else:
        names = glob.glob(path, recursive=True)
    out: dict[str, list[float]] = {}
    for name in sorted(names):
        if name.lower().endswith(UNFINISHED) or os.path.basename(name).startswith("~$"):
            continue
        try:
            st = os.stat(name)
        except OSError:
            continue
        if not os.path.isdir(name) and (st.st_size or not _coming(name)):
            out[name] = [st.st_mtime, float(st.st_size)]
    return out


def _coming(name: str) -> bool:
    """An empty file whose content is still on its way: Firefox writes game.zip (empty) next to game.x1y2.zip.part."""
    folder, base = os.path.split(name)
    return any(n.lower().endswith(UNFINISHED) for n in glob.glob(os.path.join(glob.escape(folder), glob.escape(base.split(".")[0]) + "*")))


# ------------------------------------------------------------------------------------------- programs
def plain(name: str) -> str:
    """blender, Blender and blender.exe are one program."""
    name = os.path.basename(name.replace("\\", "/")).strip().lower()
    return name[:-4] if name.endswith((".exe", ".app")) else name


def running_programs() -> set[str]:
    import psutil

    return {plain(p.info.get("name") or "") for p in psutil.process_iter(["name"])}


def programs(w: Wake, seen: dict[str, Any], names: set[str]) -> list[Happening]:
    on, was = any(fnmatch.fnmatchcase(n, plain(w.target)) for n in names), seen.get("runs_now")
    if was is None or on == was:
        seen["runs_now"] = on
        seen.pop("away", None)
        return []
    if was and not seen.get("away"):
        seen["away"] = True  # gone at two looks: a program that restarts itself has not ended
        return []
    seen["runs_now"] = on
    seen.pop("away", None)
    return [Happening(w.on, w.target, "")] if on == (w.on == "program_starts") else []


# ------------------------------------------------------------------------------------------- measurements
class Measured:
    """What the core measured (alice/core/store.py), read as a rule reads it."""

    def __init__(self) -> None:
        self._store: Any = None

    def store(self) -> Any:
        from alice.core.store import Store

        if self._store is None:
            self._store = Store()
        return self._store

    def keys(self, pattern: str = "*") -> list[str]:
        return [k for k in self.store().keys(since=time.time() - 3600) if fnmatch.fnmatchcase(k, pattern)]

    def __call__(self, w: Wake, now: float) -> dict[str, float | None]:
        """The measurements that are past the limit, and have been for so long; None for one that is not past it. One that
        was not measured lately (ALICE was off, the computer slept) is left out: nothing can be said of it."""
        from alice.core.rules import FRESH, OPS, Rule, holds

        store = self.store()
        limits = [(">", w.number["above"])] if w.number.get("above") is not None else []
        limits += [("<", w.number["below"])] if w.number.get("below") is not None else []
        keys = [k for k in store.keys(since=now - 3600) if fnmatch.fnmatchcase(k, w.target)] if re.search(r"[*?[]", w.target) else [w.target]
        out: dict[str, float | None] = {}
        for key in keys:
            found = [holds(store, Rule(key, op, limit, "x", duration=w.minutes * 60), key, now) for op, limit in limits]
            if found and all(v is not None for v in found):
                out[key] = float(found[0] or 0.0)
            elif (last := store.last(key)) and last[1] is not None and now - last[0] <= FRESH and not all(OPS[op](last[1], x) for op, x in limits):
                out[key] = None
        return out

    def close(self) -> None:
        if self._store is not None:
            self._store.close()
            self._store = None


def measures(w: Wake, seen: dict[str, Any], past: dict[str, float | None]) -> list[Happening]:
    """Told once when it passes the limit, and again only after it was seen to be back."""
    before = seen.get("past") or []
    seen["past"] = sorted({k for k in before if k not in past} | {k for k, v in past.items() if v is not None})
    for_long = f" for {w.minutes:g} minutes" if w.minutes else ""
    return [Happening("measure", k, f"{k} = {v:g}{for_long}", key=k) for k, v in past.items() if v is not None and k not in before]


# ------------------------------------------------------------------------------------------- pull requests
def pull(target: str, api: Any = None) -> dict[str, str]:
    """{title, sha, state: open | merged | closed, checks: success | failure | pending | cancelled | none, failed}"""
    from alice.tools.github import GitHubAPI, github_token

    m = PR_RX.fullmatch(target)
    if m is None:
        raise ValueError(f"a pull request looks like owner/repo#12: {target}")
    if api is None:
        from alice.config import load_config

        api = GitHubAPI(github_token(load_config()))
    pr = api.get(f"/repos/{m[1]}/pulls/{m[2]}")
    sha = str(pr["head"]["sha"])
    state = "merged" if pr.get("merged") else str(pr.get("state") or "open")
    checks = api.checks(m[1], sha) if state == "open" else {"state": "none", "failed": []}
    return {"title": str(pr.get("title") or ""), "sha": sha, "state": state, "checks": checks["state"], "failed": ", ".join(checks["failed"][:20])}


def pulls(w: Wake, seen: dict[str, Any], row: dict[str, str]) -> list[Happening]:
    """The checks of each commit once, and the end of the pull request."""
    what = row["checks"] if row["state"] == "open" else row["state"]
    if what not in ("success", "failure", "merged", "closed"):
        seen.pop("green", None)
        return []  # they still run, or were cancelled by a newer commit
    if seen.get("told") == [row["sha"], what]:
        return []
    if what == "success" and seen.get("green") != row["sha"]:
        seen["green"] = row["sha"]  # green at two looks: at the start not all checks are there yet
        return []
    seen["told"] = [row["sha"], what]
    text = f"the checks failed: {row['failed']}" if what == "failure" else "the checks passed" if what == "success" else f"the pull request was {what}"
    return [Happening("pr", f"{w.target} {row['title']}".strip(), f"{text} (commit {row['sha'][:8]})", key=w.target, ok=what in ("success", "merged"))]
