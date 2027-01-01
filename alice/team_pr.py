"""The project's result is a PR: it runs on its own branch in a separate worktree, not in the user's copy.
When it is done, the branch is pushed, a PR is opened and handed to PR tracking (alice/prwatch.py). Red CI and review
comments reach the chat that started the project this way.

At project start, branch `alice/proje-<id>` is created from the user's current HEAD, in ~/.alice/worktrees/proje-<id>.
All of the project's agents work there (worktree agents also branch from there and are merged there once approved).
The user's uncommitted changes do not enter the project; the working folder is not touched.
"""

from __future__ import annotations

import subprocess
from pathlib import Path
from typing import Any

from alice import worktree_care
from alice.config import alice_home
from alice.tools.base import ToolError


def _git(cwd: Path, *args: str, timeout: int = 60) -> subprocess.CompletedProcess:
    from alice.gitsafe import harden
    from alice.tools.github import NO_WINDOW
    from alice.tools.shell import hidden_startupinfo

    return subprocess.run(["git", *harden(args, cwd)], cwd=cwd, capture_output=True, text=True, encoding="utf-8",
                          errors="replace", timeout=timeout, stdin=subprocess.DEVNULL, creationflags=NO_WINDOW,
                          startupinfo=hidden_startupinfo())


def prepare(team: Any) -> str:
    """Open the project's branch and worktree, and move team.cwd there. Returns a note line."""
    from alice.tools.github import current_branch, origin_repo

    top = team._repo_top()
    repo = origin_repo(top)
    if not repo:
        raise ToolError("for a PR the project folder must be a git repository connected to GitHub (origin)")
    base = current_branch(top) or ""
    branch = f"alice/proje-{team.id}"
    wt = alice_home() / "worktrees" / f"proje-{team.id}"
    wt.parent.mkdir(parents=True, exist_ok=True)
    if not (wt / ".git").exists():
        _git(top, "worktree", "prune")
        r = _git(top, "worktree", "add", "-b", branch, str(wt), "HEAD", timeout=300)
        if r.returncode != 0:
            raise ToolError(f"could not create the project branch: {(r.stderr or r.stdout).strip()[:300]}")
        worktree_care.record(wt, "team PR")
    rel = Path(team.cwd).resolve().relative_to(top.resolve()) if Path(team.cwd).resolve() != top.resolve() else Path()
    team.pr_repo, team.pr_base, team.pr_branch, team.pr_top = repo, base, branch, str(top)
    team.pr_sha = _git(wt, "rev-parse", "HEAD").stdout.strip()
    # Capture the starting chat now: by the end, parent_ctx may point to a different chat.
    team.pr_session = str(team.parent_ctx.state.get("session_id") or "")
    team.cwd = wt / rel
    dirty = _git(top, "status", "--porcelain").stdout.strip()
    return (f"the project works on its own branch: {branch} ({wt})"
            + ("; uncommitted changes in the working folder did not go into the project" if dirty else ""))


def open_pr(team: Any) -> str:
    """Commit the project's branch, push it, open a PR and track it. Returns a result line (errors as text too)."""
    from alice import prwatch, undercover
    from alice.tools.github import GitHubAPI, diff_secrets, github_token, repo_root, run_git

    try:
        wt = repo_root(Path(team.cwd))
        cfg = team.parent_ctx.config
        hidden = undercover.active(cfg, team.pr_repo)
        if _git(wt, "status", "--porcelain").stdout.strip():
            # Keep agents' worktrees out of the PR. Where .gitignore already does, naming the folder makes git add fail.
            ignored = _git(wt, "check-ignore", "-q", ".alice-team").returncode == 0
            r = _git(wt, "add", "-A", "--", ".", *([] if ignored else [":(exclude).alice-team"]))
            if r.returncode != 0:  # going on would push without this work, or say there is none
                return f"could not open the PR: git add failed ({(r.stderr or r.stdout).strip()[:200]})"
            # Only agents' worktrees in .alice-team may be dirty: then nothing is staged and the commits the agents
            # already made still go into the PR.
            if _git(wt, "diff", "--cached", "--quiet").returncode != 0:
                r = _git(wt, *undercover.ident(cfg, team.pr_repo, wt), "commit", "-q", "-m",
                         team.title[:60] if hidden else f"ALICE projesi: {team.title[:60]}")
                if r.returncode != 0:
                    return f"could not open the PR: commit failed ({(r.stderr or r.stdout).strip()[:200]})"
        ahead = _git(wt, "rev-list", "--count", f"{team.pr_sha}..HEAD").stdout.strip()
        if ahead in ("", "0"):
            return "PR not opened: no changes in the project"
        # Agents commit with `add -A`: a key or .env added to the project is stopped before it reaches GitHub.
        # The whole range is scanned (commits the agents made earlier on their own branches also go into the push).
        leaks = diff_secrets(wt, [f"{team.pr_sha}..HEAD"])
        if leaks:
            return ("PR not opened: the project has a key or secret file, nothing was sent to GitHub: " + ", ".join(leaks[:8])
                    + ". Remove the file, add it to .gitignore and clean it from the commit history too.")
        token = github_token(team.parent_ctx.config)
        run_git(["push", "-u", "origin", team.pr_branch], wt, token, timeout=300)
        api = GitHubAPI(token)
        body = ((f"{team.summary or team.goal}\n\n---\nALICE project `{team.id}` ({len(team.members)} agents). "
                "This PR is being watched: red CI and review comments go to the chat that started the project."))
        if hidden:  # a text that still names ALICE or an AI is not sent: the title alone is
            body = undercover.scrub(str(team.summary or team.goal))
            if undercover.tells(body, undercover.settings(cfg).get("undercover_words") or []):
                body = ""
        data = {"title": team.title[:200], "head": team.pr_branch, "body": body[:60000]}
        try:
            p = api.post(f"/repos/{team.pr_repo}/pulls", {**data, "base": team.pr_base or "main"})
        except ToolError:
            default = api.get(f"/repos/{team.pr_repo}").get("default_branch", "main")
            if default == team.pr_base:
                raise
            team.pr_base = default  # the starting branch is not on GitHub: open against the default branch
            p = api.post(f"/repos/{team.pr_repo}/pulls", {**data, "base": default})
        team.pr_url, team.pr_number = str(p.get("html_url") or ""), int(p.get("number") or 0)
        session = str(getattr(team, "pr_session", "") or team.parent_ctx.state.get("session_id") or "")
        prwatch.watch(team.pr_repo, team.pr_number, team.pr_top, session=session)
        return f"PR #{team.pr_number} opened and being watched: {team.pr_url}"
    except (ToolError, OSError, subprocess.SubprocessError) as e:
        return f"could not open the PR: {str(e)[:300]}"
