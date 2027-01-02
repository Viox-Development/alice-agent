"""ALICE takes away the worktrees it opened once their work is merged, and nothing else.

Ownership is a mark in the worktree's own git folder (.git/worktrees/<name>/alice-worktree): it goes when the worktree
goes, so one somebody else opens later at the same path is not ALICE's. ~/.alice/worktrees.json only says where to look.

A worktree goes when all of this holds, and stays when any of it can't be told:
ALICE opened it; it is not the main copy and not locked; nothing in it is changed or untracked, ignored files are caches
only; nothing is using it; its pull request is merged and holds the commit that is checked out; and removing it loses no
commit. `git worktree remove` runs without --force, and the branch stays."""

from __future__ import annotations

import contextlib
import json
import logging
import os
import re
import secrets
import shlex
import stat
import threading
import time
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any

from alice.config import alice_home
from alice.core.store import Store
from alice.filelock import file_lock
from alice.i18n import _

MARK = "alice-worktree"
IDLE = 3600.0  # seconds without a turn or a command in it
ASK_AGAIN = 3600.0  # seconds before GitHub is asked again about a worktree whose commit has not moved
# Ignored files that running things leave behind. Anything else that is ignored (.env, a database, a model) keeps it.
CACHE_RX = re.compile(r"(^|/)(__pycache__|\.pytest_cache|\.ruff_cache|\.mypy_cache|node_modules)/|\.pyc$")
_SHA = re.compile(r"[0-9a-f]{40,64}")
_ADD = re.compile(r"\bworktree['\",\s]+add\b")
_MOVES = re.compile(r"""(?:(?<![\w-])-C|\b(?:cd|chdir|pushd|sl|Set-Location|Push-Location)\b(?:\s+-(?:Literal)?Path)?)
                        [\s(,'"]*?\s*(?:"([^"]+)"|'([^']+)'|([^\s;&|"'(),]+))""", re.X)
_lock = threading.RLock()
_running: dict[int, Any] = {}  # agents in a turn in this process
_sweeping = threading.Lock()
log = logging.getLogger(__name__)


def enabled(cfg: Any) -> bool:
    from alice.tools.github import settings

    return settings(cfg).get("worktree_cleanup", True) is not False


def _git(args: list[str], cwd: Path) -> tuple[int, str]:
    from alice.tools.github import run_git

    return run_git(args, cwd, check=False)


def _key(path: Path | str) -> str:
    return os.path.normcase(os.path.realpath(path))


def _inside(path: Path | str, root: Path | str) -> bool:
    p, r = _key(path), _key(root)
    return p == r or p.startswith(r.rstrip(os.sep) + os.sep)


# ---------------------------------------------------------------------- the list
def _registry() -> Path:
    return alice_home() / "worktrees.json"


def removed_log() -> Path:
    return alice_home() / "worktrees-removed.jsonl"


def _load() -> dict[str, dict[str, Any]]:
    try:
        data = json.loads(_registry().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return {k: v for k, v in data.items() if isinstance(v, dict)} if isinstance(data, dict) else {}


def _change(change: Callable[[dict[str, dict[str, Any]]], None]) -> None:
    with _lock:
        _registry().parent.mkdir(parents=True, exist_ok=True)
        with file_lock(_registry().with_suffix(".lock")):
            data = _load()
            change(data)
            tmp = _registry().with_suffix(f".{os.getpid()}.tmp")
            tmp.write_text(json.dumps(data, indent=1), encoding="utf-8")
            os.replace(tmp, _registry())


# ---------------------------------------------------------------------- the mark
def admin_dir(path: Path | str) -> Path | None:
    """The git folder of the linked worktree that holds `path`; None in a main copy or outside a repository.
    Read from the files, without running git."""
    p = Path(path)
    for folder in (p, *p.parents):
        dot = folder / ".git"
        try:
            if dot.is_dir():
                return None
            if dot.is_file():
                text = dot.read_text(encoding="utf-8", errors="replace").strip()
                if not text.startswith("gitdir:"):
                    return None
                admin = Path(text[7:].strip())
                admin = admin if admin.is_absolute() else folder / admin
                return admin if (admin / "commondir").is_file() else None  # a submodule has none
        except OSError:
            return None
    return None


def _mark(admin: Path) -> dict[str, Any] | None:
    try:
        data = json.loads((admin / MARK).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) and data.get("id") else None


def record(path: Path | str, by: str, base: str | None = None, created: float = 0) -> None:
    """Note that ALICE opened the worktree at `path`. base: the commit it started on (None: read from its reflog).
    Never raises: a worktree that could not be noted simply stays for ever."""
    try:
        path = Path(os.path.realpath(path))
        admin = admin_dir(path)
        if admin is None:
            return
        mark = _mark(admin)
        if mark is None:
            first, started = _start(path)
            mark = {"id": secrets.token_hex(8), "by": by, "base": base or first, "created": created or started}
            (admin / MARK).write_text(json.dumps(mark), encoding="utf-8")
        common = (admin / (admin / "commondir").read_text(encoding="utf-8").strip()).resolve()
        _change(lambda d: d.__setitem__(str(path), {"id": mark["id"], "repo": str(common)}))
    except Exception:  # noqa: BLE001 - bookkeeping must not break what opened the worktree
        log.warning("could not note the worktree %s", path, exc_info=True)


def _start(path: Path) -> tuple[str, float]:
    """The commit the worktree was opened on and when: the oldest entry of its own reflog ("", now without one)."""
    code, out = _git(["reflog", "show", "--date=unix", "--format=%H %gd", "HEAD"], path)
    m = re.match(r"([0-9a-f]{40,64}) HEAD@\{(\d+)", out.splitlines()[-1]) if code == 0 and out else None
    return (m[1], float(m[2])) if m else ("", time.time())


# ---------------------------------------------------------------------- in use
def touch(path: Path | str) -> None:
    admin = admin_dir(path)
    if admin is not None:
        with contextlib.suppress(OSError):
            os.utime(admin / MARK)


@contextlib.contextmanager
def using(agent: Any) -> Iterator[None]:
    """Round a turn of `agent`: its working folder is in use, for this process and for the others."""
    lease = None
    try:
        reopen(agent.ctx.cwd)
        admin = admin_dir(agent.ctx.cwd)
        if admin is not None and (admin / MARK).exists():
            lease = admin / f"{MARK}-busy-{os.getpid()}-{id(agent)}"
            lease.write_text("", encoding="utf-8")
    except Exception:  # noqa: BLE001 - never in the way of a turn
        log.debug("worktree lease", exc_info=True)
    _running[id(agent)] = agent
    try:
        yield
    finally:
        _running.pop(id(agent), None)
        with contextlib.suppress(Exception):
            if lease is not None:
                lease.unlink(missing_ok=True)
            touch(agent.ctx.cwd)


def _in_use(path: Path, admin: Path) -> str:
    for agent in list(_running.values()):
        cwd = getattr(getattr(agent, "ctx", None), "cwd", None)
        if cwd is not None and _inside(cwd, path):
            return "a chat or task is working in it"
    try:
        import psutil

        for lease in admin.glob(f"{MARK}-busy-*"):
            pid = int(lease.name.split("-busy-")[1].split("-")[0])
            if pid != os.getpid() and psutil.pid_exists(pid):
                return "a chat or task is working in it"
            if pid != os.getpid():
                lease.unlink(missing_ok=True)  # left by a process that is gone
        # The path as a whole word of a command line: .../wt does not match .../wt-2.
        named = re.compile(re.escape(_key(path).replace("\\", "/")) + r"(?![\w.-])")
        for proc in psutil.process_iter():
            with contextlib.suppress(psutil.Error, OSError):  # another user's: not ALICE's work
                if _inside(proc.cwd(), path) or named.search(os.path.normcase(" ".join(proc.cmdline())).replace("\\", "/")):
                    return f"process {proc.pid} is using it"
    except Exception:  # noqa: BLE001
        return "could not tell whether a process is using it"
    return ""


# ---------------------------------------------------------------------- is it finished?
@dataclass
class Tree:
    path: Path
    head: str
    branch: str  # "" when detached
    locked: bool


def listed(repo: Path) -> list[Tree] | None:
    """The linked worktrees of `repo` (the main copy left out), or None when git could not say."""
    code, out = _git(["-c", "core.quotepath=false", "worktree", "list", "--porcelain"], repo)
    if code != 0:
        return None
    trees = []
    for block in out.replace("\r", "").split("\n\n")[1:]:  # the first one is the main copy
        rows = dict(line.partition(" ")[::2] for line in block.splitlines())
        if "worktree" in rows:
            trees.append(Tree(Path(rows["worktree"]), rows.get("HEAD", ""),
                              rows.get("branch", "").removeprefix("refs/heads/"), "locked" in rows))
    return trees


def _junction(path: Path) -> bool:
    """A Windows junction anywhere in it: git could delete what it leads to."""
    if os.name != "nt":
        return False

    def fail(e: OSError) -> None:
        raise e

    for root, dirs, _files in os.walk(path, onerror=fail):
        for name in dirs:
            st = os.lstat(os.path.join(root, name))
            if getattr(st, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT:  # type: ignore[attr-defined]
                return True
    return False


def _unsaved(tree: Tree) -> str:
    code, out = _git(["ls-files", "-v"], tree.path)  # S, lower case: edits git was told not to look at
    if code != 0 or any(row[:1] == "S" or row[:1].islower() for row in out.splitlines()):
        return "files in it are hidden from git status"
    code, out = _git(["-c", "core.quotepath=false", "status", "--porcelain", "--ignored", "--untracked-files=all"],
                     tree.path)
    if code != 0:
        return "git status failed"
    for row in out.splitlines():
        if not row.strip():
            continue
        # run_git strips the output, so the first row may have lost a leading space: only "!!" is trusted.
        if not (row.startswith("!! ") and CACHE_RX.search(row[3:].strip('"'))):
            return f"it holds {row[3:].strip()}"
    try:
        if _junction(tree.path):
            return "it holds a junction"
    except OSError:
        return "a folder in it could not be read"
    # Commits only the worktree's own HEAD reflog still names (made on a detached HEAD and left there).
    code, out = _git(["reflog", "show", "--format=%H", "HEAD"], tree.path)
    if code != 0:
        return "its reflog could not be read"
    seen = [h for h in dict.fromkeys(out.split()) if _SHA.fullmatch(h)]
    if len(seen) > 300:  # more than a command line takes
        return "its history is too long to check"
    code, out = _git(["log", "--walk-reflogs", "--format=%H", "--branches"], tree.path)  # stay with their branches
    kept = [h for h in dict.fromkeys(out.split()) if _SHA.fullmatch(h)][:300] if code == 0 else []
    if seen:
        code, out = _git(["rev-list", "--max-count=1", *seen, "--not", *kept, "--branches", "--tags", "--remotes"],
                         tree.path)
        if code != 0 or out.strip():
            return "it holds commits that no branch has"
    return ""


def merged_pr(api: Any, repo: Path, tree: Tree, base: str, created: float = 0) -> int:
    """The number of the merged pull request that holds this worktree's work, 0 when there is none. base: the commit the
    worktree started on (at `created`). One that has not moved from it counts only when it is the head of a pull request
    merged after that: opened on work already merged, it is there for something new."""
    from alice.tools.github import origin_repo

    slug = origin_repo(repo)
    if not slug or not _SHA.fullmatch(tree.head):
        return 0
    owner = slug.split("/")[0]
    names = [slug]
    info = api.get(f"/repos/{slug}")
    default = info.get("default_branch", "")
    if info.get("fork") and (info.get("parent") or {}).get("full_name"):
        names.append(info["parent"]["full_name"])
    branch = tree.branch
    if branch:
        code, out = _git(["config", "--get", f"branch.{branch}.merge"], repo)
        upstream = out.strip().removeprefix("refs/heads/") if code == 0 else ""
        if upstream and upstream != default:
            branch = upstream
        if branch == default:
            return 0
    found = 0
    for name in names:
        if branch:
            prs = api.get(f"/repos/{name}/pulls", head=f"{owner}:{branch}", state="all", per_page=50)
        else:  # detached: only the pull request whose head this very commit is
            prs = [p for p in api.get(f"/repos/{name}/commits/{tree.head}/pulls")
                   if (p.get("head") or {}).get("sha") == tree.head]
        for p in prs:
            if p.get("state") == "open":
                return 0  # the branch is still being worked on
            if found or not p.get("merged_at"):
                continue
            sha = (p.get("head") or {}).get("sha") or ""
            if sha == tree.head:
                if tree.head == base and created > _when(p["merged_at"]):
                    continue
                found = int(p["number"])
            elif branch and base and tree.head != base and _SHA.fullmatch(sha):
                # Is the local commit an ancestor of the merged head? GitHub answers without a fetch.
                if api.get(f"/repos/{name}/compare/{tree.head}...{sha}").get("status") in ("ahead", "identical"):
                    found = int(p["number"])
    return found


def _when(iso: str) -> float:
    return datetime.fromisoformat(iso.replace("Z", "+00:00")).timestamp()


def _api(cfg: Any) -> Any:
    from alice.tools.github import GitHubAPI, github_token

    return GitHubAPI(github_token(cfg))


# ---------------------------------------------------------------------- cleanup
def _adopt(known: dict[str, dict[str, Any]]) -> None:
    """Worktrees in ALICE's own folder are ALICE's, also the ones opened before they were noted."""
    have = {_key(p) for p in known}
    with contextlib.suppress(OSError):
        for folder in (alice_home() / "worktrees").iterdir():
            if _key(folder) not in have and (folder / ".git").is_file():
                record(folder, "earlier")


def sweep(cfg: Any, api: Any = None, now: float | None = None, idle: float = IDLE, again: float = ASK_AGAIN) -> list[str]:
    """Remove the finished worktrees ALICE opened. One line for each that went."""
    if not enabled(cfg) or os.environ.get("ALICE_HOST") or os.environ.get("ALICE_SERVER_ROOT"):
        return []
    if not _sweeping.acquire(blocking=False):
        return []
    try:
        _adopt(_load())
        done: list[str] = []
        for raw, entry in _load().items():
            try:
                api = api or _none_if_no_key(cfg)
                line = _consider(api, Path(raw), entry, time.time() if now is None else now, idle, again)
            except Exception as e:  # noqa: BLE001 - no network, a broken repository: it stays
                log.info("worktree %s stays: %s", raw, e)
                continue
            if line:
                done.append(line)
        return done
    finally:
        _sweeping.release()


def _none_if_no_key(cfg: Any) -> Any:
    try:
        return _api(cfg)
    except Exception:  # noqa: BLE001 - no key: nothing can be told to be merged
        return None


def _forget(raw: str) -> None:
    _change(lambda d: d.pop(raw, None))


def _consider(api: Any, path: Path, entry: dict[str, Any], now: float, idle: float, again: float) -> str:
    common = Path(entry.get("repo", ""))
    if not common.is_dir():
        if not path.exists():
            _forget(str(path))
        return ""
    repo = common.parent if common.name == ".git" else common
    trees = listed(repo)
    if trees is None:
        return ""
    tree = next((t for t in trees if _key(t.path) == _key(path)), None)
    if tree is None:
        _forget(str(path))  # removed by somebody
        return ""
    if tree.locked or not path.is_dir():
        return ""
    admin = admin_dir(path)
    mark = _mark(admin) if admin is not None else None
    if admin is None or mark is None or mark["id"] != entry.get("id"):
        _forget(str(path))  # not the one ALICE opened
        return ""
    # Without a time to wait nothing is compared: on Windows a file stamped in the same tick of the clock can read as a
    # fraction of a microsecond later than now, and the worktree of a pull request merged just now stayed.
    if idle > 0 and now - (admin / MARK).stat().st_mtime < idle:
        return ""
    if entry.get("head") == tree.head and now - float(entry.get("asked", 0)) < again:
        return ""
    if api is None or _unsaved(tree) or _in_use(path, admin):
        return ""
    number = merged_pr(api, repo, tree, str(mark.get("base", "")), float(mark.get("created", 0)))
    _change(lambda d: d.get(str(path), {}).update(head=tree.head, asked=now))
    if not number:
        return ""
    # Asking GitHub takes a moment: look once more right before removing.
    again_tree = next((t for t in listed(repo) or [] if _key(t.path) == _key(path)), None)
    if again_tree is None or again_tree.locked or again_tree.head != tree.head or _unsaved(again_tree) \
            or _in_use(path, admin):
        return ""
    code, out = _git(["worktree", "remove", str(path)], repo)
    if code != 0:
        log.info("worktree %s stays: %s", path, out)
        return ""
    _forget(str(path))
    what = tree.branch or f"--detach {tree.head}"
    reopen_with = shlex.join(["git", "-C", repo.as_posix(), "worktree", "add",
                              *(["--detach"] if not tree.branch else []), path.as_posix(), tree.branch or tree.head])
    row = {"at": time.strftime("%Y-%m-%d %H:%M:%S"), "path": str(path), "repo": str(repo), "branch": tree.branch,
           "head": tree.head, "pr": number, "reopen": reopen_with,
           "base": mark.get("base", ""), "created": mark.get("created", 0)}
    with contextlib.suppress(OSError):
        with removed_log().open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(row) + "\n")
    return _("Removed the finished worktree {path} (PR #{number} merged, branch {branch} kept). To open it again: "
             "{command}", path=path, number=number, branch=what, command=reopen_with)


def kick(cfg: Any) -> None:
    """A pull request was just merged: look now, without making the chat wait."""
    def run() -> None:
        for line in sweep(cfg, idle=0, again=0):
            with contextlib.suppress(Exception):
                Store().add_event("info", _("Worktree cleanup"), line, topic="github")

    if enabled(cfg):
        threading.Thread(target=run, daemon=True, name="alice-worktrees").start()


def removed(limit: int = 20) -> list[dict[str, Any]]:
    try:
        lines = removed_log().read_text(encoding="utf-8").splitlines()
    except OSError:
        return []
    rows = []
    for line in lines[-limit:]:
        with contextlib.suppress(ValueError):
            rows.append(json.loads(line))
    return rows


def reopen(cwd: Path) -> None:
    """A chat comes back to a folder that was cleaned up: put the worktree back, rather than let the chat lose its
    folder or move to the user's own copy."""
    if Path(cwd).exists() or not removed_log().exists():
        return
    for row in reversed(removed(500)):
        path, repo = Path(row.get("path", "")), Path(row.get("repo", ""))
        if row.get("path") and _inside(cwd, path):
            if not path.exists() and repo.is_dir():
                what = [row["branch"]] if row.get("branch") else [row["head"]]
                detach = [] if row.get("branch") else ["--detach"]
                if _git(["worktree", "add", *detach, str(path), *what], repo)[0] == 0:
                    record(path, "reopened", base=row.get("base") or None, created=float(row.get("created") or 0))
            return


# ---------------------------------------------------------------------- git action=worktrees
def describe(cfg: Any, repo: Path, api: Any = None) -> str:
    """What `git action=worktrees` adds: which of the others are finished (ALICE leaves them), and what was cleaned up."""
    rows: list[str] = []
    ours = {_key(p) for p in _load()}
    home = alice_home() / "worktrees"
    with contextlib.suppress(Exception):
        api = api or _api(cfg)
        for tree in (listed(repo) or [])[:30]:
            if tree.locked or not tree.path.is_dir() or _key(tree.path) in ours or _inside(tree.path, home):
                continue
            with contextlib.suppress(Exception):
                if not _unsaved(tree) and (number := merged_pr(api, repo, tree, "")):
                    rows.append(f"{tree.path}: finished (PR #{number} merged, nothing unsaved). ALICE did not open it, so "
                                "it stays; worktree_remove removes it.")
    gone = [r for r in removed(5) if _key(r.get("repo", "")) == _key(repo)]
    rows += [f"cleaned up {r['at']}: {r['path']} (PR #{r['pr']}); open again: {r['reopen']}" for r in gone]
    return "\n".join(rows)


# ---------------------------------------------------------------------- run_command
class Watch:
    """`git worktree add` typed into the shell: what is there before the command and not after it."""

    def __init__(self, command: str, wd: Path):
        self.command = command
        self.before: dict[Path, set[str]] = {}
        here = wd
        places = [wd]
        for m in _MOVES.finditer(command):
            raw = next(g for g in m.groups() if g)
            raw = re.sub(r"^(\$env:USERPROFILE|\$env:HOME|\$HOME|%USERPROFILE%|~)", lambda _m: str(Path.home()), raw)
            folder = Path(raw) if Path(raw).is_absolute() else here / raw
            if not m.group(0).startswith("-C"):
                here = folder
            places.append(folder)
        for folder in places:
            if folder.is_dir() and (trees := listed(folder)) is not None:
                self.before[folder] = {_key(t.path) for t in trees}

    def settle(self) -> list[Path]:
        """Note the new ones whose folder the command names. Returns them."""
        new: dict[str, Path] = {}
        for repo, old in self.before.items():
            for tree in listed(repo) or []:
                if _key(tree.path) not in old and tree.path.name.lower() in self.command.lower():
                    new[_key(tree.path)] = tree.path
        for path in new.values():
            record(path, "run_command")
        return list(new.values())


def watch(command: str, wd: Path) -> Watch | None:
    if not _ADD.search(command):
        return None
    try:
        return Watch(command, wd)
    except Exception:  # noqa: BLE001 - never in the way of the command
        log.debug("worktree watch", exc_info=True)
        return None


def noted(w: Watch | None) -> str:
    """After the command: note what it opened; a hint for the model when it was opened beside the user's folders."""
    if w is None:
        return ""
    try:
        outside = [p for p in w.settle() if not _inside(p, alice_home())]
    except Exception:  # noqa: BLE001
        return ""
    return (f"\n[note: {', '.join(map(str, outside))} is a worktree in the user's folders. Next time use "
            "`git action=worktree`: it opens the copy under ~/.alice/worktrees.]") if outside else ""


def follow(w: Watch | None, popen: Any) -> None:
    """A command that is still running: note what it opened when it ends."""
    if w is None:
        return

    def run() -> None:
        popen.wait()
        noted(w)

    threading.Thread(target=run, daemon=True, name="alice-worktree-watch").start()
