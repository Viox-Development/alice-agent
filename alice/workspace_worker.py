"""One tool call, or one attached file (put()), inside the read-only workspace image. No account config, secrets or host mounts."""
from __future__ import annotations

import json
import os
import sys
from dataclasses import asdict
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


PICTURES = 2_500_000  # characters of base64 in one answer: the server takes at most 4 MB (alice/workspace.py MAX_BYTES)


def put(name: str, size: int, src, cwd: Path) -> dict:
    """Write an attached file, whose bytes come on stdin, to the chat's attachments folder, and read what is in it."""
    from alice import docread
    from alice.app.attachments import MAX_CHARS

    if not name or name in (".", "..") or "/" in name or "\\" in name or "\0" in name:
        raise ToolError("bad file name")
    folder = cwd / "attachments"
    folder.mkdir(mode=0o700, exist_ok=True)
    stem, ext = os.path.splitext(name)
    for n in range(1, 1000):
        target = folder / (name if n == 1 else f"{stem} ({n}){ext}")
        try:
            fd = os.open(target, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
            break
        except FileExistsError:
            continue
    else:
        raise ToolError("too many files with this name")
    got = 0
    try:
        with os.fdopen(fd, "wb") as f:
            while chunk := src.read(1 << 20):
                got += len(chunk)
                f.write(chunk)
        if got != size:
            raise OSError("the file did not arrive whole")
    except OSError:
        target.unlink(missing_ok=True)
        raise
    doc = docread.read(target, MAX_CHARS)
    room, kept = PICTURES, []
    for picture in doc.images:
        room -= len(picture)
        if room < 0:
            break
        kept.append(picture)
    doc.images = kept
    return {"path": f"attachments/{target.name}", "doc": asdict(doc)}


def main() -> None:
    if os.environ.get("ALICE_HOST") or os.environ.get("ALICE_SERVER_ROOT") or not os.environ.get("ALICE_CHAT"):
        raise SystemExit("workspace image only")
    try:
        if sys.argv[1:2] == ["put"]:
            result = put(sys.argv[2], int(sys.argv[3]), sys.stdin.buffer, Path.cwd())
        else:
            result = execute(json.load(sys.stdin), Path("/ws"), Path.cwd())
    except (ToolError, OSError, ValueError, TypeError) as e:
        result = {"error": True, "text": str(e)}
    print(json.dumps(result, ensure_ascii=False))


if __name__ == "__main__":
    main()
