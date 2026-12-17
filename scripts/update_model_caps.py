"""Rebuild alice/providers/data/model-caps.json from LiteLLM's model_prices_and_context_window.json (#1227).

ALICE ships this table and refreshes it with app updates: nothing is fetched from a third party on the user's machine.
The table only answers "does this model think, which efforts does it take, how big is its window, does it take tools
and images"; the request shape a given host wants is still confirmed by the probe (alice/providers/reasoning_caps.py).

    python scripts/update_model_caps.py path/to/model_prices_and_context_window.json

The source is https://github.com/BerriAI/litellm (MIT licence, see the "license" field the output keeps).
"""

from __future__ import annotations

import json
import sys
from collections import Counter, defaultdict
from datetime import date
from pathlib import Path
from typing import Any

OUT = Path(__file__).resolve().parent.parent / "alice" / "providers" / "data" / "model-caps.json"
EFFORTS = ("low", "medium", "high", "xhigh", "max")
LICENSE = ("Model data from LiteLLM's model_prices_and_context_window.json, https://github.com/BerriAI/litellm, "
           "Copyright (c) 2023 Berri AI, MIT License.")


def key(model_id: str) -> str:
    """The model name without host prefixes ("deepseek/", "accounts/fireworks/models/", "Qwen/")."""
    return model_id.strip().lower().rsplit("/", 1)[-1]


def _efforts(e: dict[str, Any]) -> set[str]:
    out = {str(x).lower() for x in e.get("reasoning_effort_levels") or [] if str(x).lower() in EFFORTS}
    for level in ("low", "xhigh", "max"):
        if e.get(f"supports_{level}_reasoning_effort"):
            out.add(level)
    return out


def merge(entries: list[dict[str, Any]]) -> dict[str, Any]:
    """One row for every host that serves the model. A capability counts when any host reports it; the window is the
    value most hosts report (a host's own cap is not the model's), the larger one on a tie."""
    row: dict[str, Any] = {}
    for field, name in (("max_input_tokens", "in"), ("max_output_tokens", "out")):
        seen = Counter(int(e[field]) for e in entries if isinstance(e.get(field), (int, float)) and e[field] > 0)
        if seen:
            row[name] = max(seen, key=lambda n: (seen[n], n))
    for field, name in (("supports_function_calling", "tools"), ("supports_vision", "vision"),
                        ("supports_reasoning", "reasoning")):
        said = [bool(e[field]) for e in entries if isinstance(e.get(field), bool)]
        if said:
            row[name] = any(said)
    efforts = set().union(*(_efforts(e) for e in entries))
    if row.get("reasoning") and efforts:
        row["efforts"] = [x for x in EFFORTS if x in efforts]
    if any(e.get("supports_none_reasoning_effort") is True for e in entries):
        row["none"] = True
    elif any(e.get("supports_none_reasoning_effort") is False for e in entries):
        row["none"] = False
    if any(e.get("thinking_always_on") for e in entries):
        row["always"] = True
    return row


def build(src: dict[str, Any]) -> dict[str, Any]:
    groups: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for name, entry in src.items():
        if isinstance(entry, dict) and entry.get("mode") in ("chat", "responses") and key(name):
            groups[key(name)].append(entry)
    models = {k: row for k, rows in sorted(groups.items()) if (row := merge(rows))}
    return {"source": "litellm model_prices_and_context_window.json", "license": LICENSE,
            "generated": date.today().isoformat(), "models": models}


def dump(data: dict[str, Any]) -> str:
    """One model per line: an update's diff shows which models changed."""
    head = {k: v for k, v in data.items() if k != "models"}
    lines = [json.dumps(k) + ":" + json.dumps(v, separators=(",", ":"), sort_keys=True)
             for k, v in data["models"].items()]
    return ("{" + ",\n".join(f"{json.dumps(k)}:{json.dumps(v)}" for k, v in head.items())
            + ',\n"models":{\n' + ",\n".join(lines) + "\n}}\n")


def main(argv: list[str]) -> int:
    if len(argv) != 2:
        print(__doc__)
        return 2
    data = build(json.loads(Path(argv[1]).read_text(encoding="utf-8")))
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(dump(data), encoding="utf-8")
    print(f"{len(data['models'])} models -> {OUT}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
