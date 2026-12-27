"""Where a relative path that isn't under the working folder probably is.

The working folder is often not where the work is (the memory vault, while the project is elsewhere): the model reads
"alice/cli.py" after a `cd` into the project, is told only that it isn't there, and searches the disk for it. The
error names the folders of this chat that do hold that path. Nothing is opened for it: the model has to ask again with
the full path, so it never gets another copy of a file without knowing.
"""

from __future__ import annotations

import os
import re
from pathlib import Path

from alice.tools.base import ToolContext

_KEY = "work_dirs"
_CD = re.compile(r"""(?:^|[;&|\n])\s*(?:cd|Set-Location|pushd)\s+(?:/d\s+)?(?:"([^"\n]+)"|'([^'\n]+)'|([^\s;&|"']+))""",
                 re.I)


def worked_in(ctx: ToolContext, command: str, cwd: Path) -> None:
    """Remember the folders a command runs in: its cwd, and those it changes into."""
    seen: list[str] = ctx.state.setdefault(_KEY, [])
    for folder in [cwd, *(Path(os.path.expanduser(a or b or c)) for a, b, c in _CD.findall(command))]:
        try:
            if not folder.is_absolute() or folder == ctx.cwd or not folder.is_dir():
                continue
        except OSError:  # a folder this user may not look at: the command still runs
            continue
        if str(folder) in seen:
            seen.remove(str(folder))
        seen.append(str(folder))
    del seen[:-8]


def found(ctx: ToolContext, rel: str, limit: int = 3) -> list[Path]:
    """Places outside the working folder, among the folders of this chat and their parents, that hold `rel`."""
    if not rel or Path(rel).expanduser().is_absolute() or rel in (".", ".."):
        return []
    root, home = ctx.state.get("workspace_root"), Path.home()
    starts = [Path(p) for p in reversed(ctx.state.get(_KEY, []))]
    starts += [Path(p).parent for p in reversed(list(ctx.state.get("read_files", {})))]
    out: list[Path] = []
    tried: set[Path] = set()
    for start in starts:
        for base in (start, *start.parents):
            if base in tried or base == home or base == base.parent:
                break
            tried.add(base)
            path = base / rel
            try:
                if base == ctx.cwd or not path.exists() or (root is not None and not path.resolve().is_relative_to(root)):
                    continue
            except OSError:
                continue
            out.append(path)
            break
        if len(out) >= limit:
            break
    return out


def hint(ctx: ToolContext, rel: str) -> str:
    places = found(ctx, rel)
    if not places:
        return ""
    return (f"\nThe working folder is {ctx.cwd}, but this chat has also worked where that path exists: "
            f"{', '.join(map(str, places))}. Give the full path.")
