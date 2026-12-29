"""code_review tool: an independent, clean-context reviewer (not this chat) reviews the change (alice/review.py)."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from alice.i18n import _
from alice.tools import elsewhere
from alice.tools.base import READ, SEND, Tool, ToolContext, ToolError, ToolResult, obj, stopping


class CodeReview(Tool):
    name = "code_review"
    description = (
        "Has the change reviewed by a reviewer INDEPENDENT of this conversation: a separate agent that cannot see the "
        "conversation and has only read tools reads the diff and the related code, and finds real bugs with a "
        "concrete failure scenario; a second agent verifies each finding in the code, and refuted ones are dropped. "
        "Use it when you finish code you wrote, before opening a PR, or when the user says 'review this'.\n"
        "target=local: changes in a folder's repo since it branched off the main branch, uncommitted ones "
        "included. target=pr: a GitHub PR (number). post=true: write the findings to the PR as a review with line "
        "comments.\n"
        "Show the findings to the user before fixing them yourself; don't apply a finding you are not sure is real.")
    parameters = obj({
        "target": {"type": "string", "enum": ["local", "pr"], "description": "What to review. If number is given, pr."},
        "number": {"type": "integer", "description": "target=pr: PR number."},
        "repo": {"type": "string", "description": "pr: 'owner/repo'; local: the folder. Empty: the working folder's."},
        "base": {"type": "string", "description": "target=local: branch to compare against (e.g. origin/main). Empty: "
                                                  "the repo's main branch."},
        "focus": {"type": "string", "enum": ["bugs", "security", "performance", "tests", "docs", "all", "deep"],
                  "description": "bugs (default): correctness bugs. security: security. performance: measurable "
                                 "slowness/resource leaks. tests: untested paths, tests that check nothing. docs: "
                                 "comments/docs that are now wrong. all: bugs+security in one agent. deep: bugs, "
                                 "security, performance and tests with separate agents at the same time (more "
                                 "expensive; for big changes or before a PR). If .github/workflows changes, the "
                                 "workflow security rules are checked automatically with every focus."},
        "post": {"type": "boolean", "description": "target=pr: write the findings to the PR as a review."},
        "verify": {"type": "boolean", "description": "Verify the findings with a separate agent. Default true."},
    }, [])
    risk = READ
    parallel_safe = False

    def risk_for(self, args: dict[str, Any]) -> str:
        return SEND if args.get("post") else READ

    def summary(self, args: dict[str, Any]) -> str:
        what = f"PR #{args['number']}" if args.get("number") else _("local changes")
        return f"{what} ({args.get('focus') or 'bugs'})" + (_(", post to the PR") if args.get("post") else "")

    def run(self, ctx: ToolContext, target: str = "", number: int = 0, repo: str = "", base: str = "",
            focus: str = "bugs", post: bool = False, verify: bool = True) -> ToolResult:
        from alice import review, undercover
        from alice.tools.github import GitHub, _api

        if ctx.router is None:
            raise ToolError("no model router: the review can't run in this context")
        target = target or ("pr" if number else "local")
        sha, folder = "", ctx.cwd
        if target == "pr":
            if not number:
                raise ToolError("target=pr needs number")
            api = _api(ctx)
            repo = GitHub()._repo(ctx, repo)
            title, diff, sha = review.pr_diff(api, repo, int(number))
        else:
            if post:
                raise ToolError("post only with target=pr")
            folder, title, diff = self._local_diff(ctx, repo, base)
        ctx.emit(_("independent review started: {title}", title=title))
        try:
            live: list[Any] = []  # the reviewers at work
            with stopping(ctx, lambda: [a.stop() for a in list(live)]):
                findings = review.review(ctx.config, ctx.router, folder, title, diff, focus, verify, live)
            if ctx.cancelled():
                raise ToolError("the user stopped the review: it says nothing about the change, and nothing was posted")
        except review.NoAnswer as e:
            if ctx.cancelled():
                raise ToolError("the user stopped the review") from None
            raise ToolError(f"NOT reviewed: no model answered ({e}). This says nothing about the change; try again later.") from None
        text = review.report(findings)
        if post and undercover.active(ctx.config, repo, ctx.state.get("github_api")):
            text += "\n\nNOT posted to the PR: undercover mode is on, and a review from the user's account would read as their own request."
        elif post:
            url = review.post(_api(ctx), repo, int(number), sha, findings, diff)
            text += f"\n\nPosted to the PR as a review: {url}"
        ctx.emit(_("independent review finished"))
        return ToolResult(text)

    @staticmethod
    def _local_diff(ctx: ToolContext, repo: str, base: str) -> tuple[Path, str, str]:
        """(folder, title, diff) of the folder `repo` names, else of the working folder."""
        from alice import review

        folder = ctx.resolve(repo) if repo else ctx.cwd
        if not folder.is_dir():
            folder = ctx.cwd  # "owner/name" says which project is meant, not where it is
        try:
            return folder, *review.local_diff(folder, base)
        except ToolError as e:
            if "is not a git repository" not in str(e):
                raise
            worked = ", ".join(str(p.parent) for p in elsewhere.found(ctx, ".git"))
            raise ToolError(f"{folder} is not a git repository. Give the project's folder in repo"
                            + (f", e.g. {worked}" if worked else "") + ".") from None


TOOLS: list[Tool] = [CodeReview()]
