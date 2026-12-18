"""One tool call inside the read-only workspace image. No account config, secrets or host mounts."""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path

from alice.config import Config
from alice.tools import ToolContext, ToolError, ToolResult, builtin_tools
from alice.tools.placement import WORKER_TOOLS


def execute(request: dict, root: Path, cwd: Path) -> dict:
    name, args = request["name"], request["args"]
    if name not in WORKER_TOOLS or not cwd.resolve().is_relative_to(root):
        raise ToolError("invalid workspace operation")
    cfg = Config({"agent": {"tool_output_chars": request["limit"]}, "github": {"clone_dir": str(cwd)}})
    reads = {k: tuple(v) for k, v in request["reads"].items()}
    ctx = ToolContext(cwd=cwd, config=cfg, state={"workspace_root": root, "read_files": reads})
    if name == "github":
        # No ambient host credentials. Until a repo-scoped grant broker exists,
        # support only public clone/fetch; never fall back to the server's gh.
        from alice.tools.github import clone_or_update

        if args.get("action") != "clone":
            raise ToolError("GitHub API needs a repo-scoped cloud grant; public clone only")
        path, note = clone_or_update(cfg, args.get("repo", ""), args.get("branch", ""), token="")
        res = ToolResult(f"{note}: {path}; use this folder with run_command cwd (relative to the chat)")
    else:
        tool = next(t for t in builtin_tools() if t.name == name)
        res = tool.run(ctx, **args)
    return {"text": res.text, "diff": res.diff, "images": res.images, "failed": res.is_error,
            "reads": {k: v for k, v in reads.items() if tuple(request["reads"].get(k, ())) != v}}


def main() -> None:
    if os.environ.get("ALICE_HOST") or os.environ.get("ALICE_SERVER_ROOT") or not os.environ.get("ALICE_CHAT"):
        raise SystemExit("workspace image only")
    try:
        result = execute(json.load(sys.stdin), Path("/ws"), Path.cwd())
    except (ToolError, OSError, ValueError, TypeError) as e:
        result = {"error": True, "text": str(e)}
    print(json.dumps(result, ensure_ascii=False))


if __name__ == "__main__":
    main()
