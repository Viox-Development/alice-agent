"""What a model can do, from the capability table ALICE ships (#1227 layer 2).

alice/providers/data/model-caps.json is built from LiteLLM's model_prices_and_context_window.json by
scripts/update_model_caps.py and refreshed with app updates, never fetched at runtime. It says whether a model reasons,
which efforts it takes, its context window and output limit, and whether it takes tools and images. It does not say
which request shape a given host wants: reasoning_caps.py confirms that with a probe before it trusts it.
"""

from __future__ import annotations

import json
import re
from functools import lru_cache
from pathlib import Path
from typing import Any

PATH = Path(__file__).resolve().parent / "data" / "model-caps.json"
_DATE = re.compile(r"-(?:\d{8}|\d{4}-\d{2}-\d{2}|\d{4})$")


@lru_cache(maxsize=1)
def _table() -> dict[str, dict[str, Any]]:
    try:
        models = json.loads(PATH.read_text(encoding="utf-8")).get("models") or {}
    except (OSError, ValueError, AttributeError):
        return {}
    return {str(k): v for k, v in models.items() if isinstance(v, dict)}


def candidates(model: str) -> list[str]:
    """Names to look the model up by: without host prefixes ("deepseek/", "accounts/fireworks/models/", "Qwen/"),
    tags (":free", ":latest") or a release date, in that order."""
    name = model.strip().lower().rsplit("/", 1)[-1]
    out = [name]
    for tail in (":free", ":latest", "-latest"):
        if name.endswith(tail):
            out.append(name[: -len(tail)])
    out += [_DATE.sub("", n) for n in list(out) if _DATE.search(n)]
    seen: list[str] = []
    for n in out:
        if n and n not in seen:
            seen.append(n)
    return seen


def lookup(model: str) -> dict[str, Any] | None:
    """The table's row for a model id as a host names it, None when the table does not know it."""
    table = _table()
    for name in candidates(model):
        row = table.get(name)
        if row:
            return row
    return None


def meta(model: str) -> dict[str, Any]:
    """The row in the shape reasoning_caps reads ({} when unknown): reasoning, efforts, off, context, max_output, tools,
    vision."""
    row = lookup(model)
    if not row:
        return {}
    out: dict[str, Any] = {}
    for src, dst in (("in", "context"), ("out", "max_output")):
        if isinstance(row.get(src), int) and row[src] > 0:
            out[dst] = row[src]
    for k in ("tools", "vision", "reasoning"):
        if isinstance(row.get(k), bool):
            out[k] = row[k]
    if row.get("efforts"):
        efforts = {str(e) for e in row["efforts"]}
        if not efforts & {"medium", "high"}:  # the list marks only what goes beyond the usual three, which it takes for granted
            efforts |= {"low", "medium", "high"}
        out["efforts"] = tuple(e for e in ("low", "medium", "high", "xhigh", "max") if e in efforts)
    if row.get("always"):
        out["off"] = False
    elif isinstance(row.get("none"), bool):
        out["off"] = row["none"]
    return out
