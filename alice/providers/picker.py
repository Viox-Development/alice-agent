"""Which model a subagent gets when its parent asked for a size: one from the parent's own family (#1006)."""

from __future__ import annotations

import re

from alice.providers import order

# Model family by name, whatever service serves it (claude:..., cliproxy:claude-..., openrouter:anthropic/claude-...).
# The first match wins: specific families come first.
FAMILIES: list[tuple[str, str]] = [
    ("claude", r"claude|opus|sonnet|haiku|fable|mythos"),
    ("gpt", r"gpt|codex|\bo[134](?:-|\b)|chatgpt"),
    ("gemini", r"gemini"),
    ("gemma", r"gemma"),
    ("grok", r"grok"),
    ("kimi", r"kimi|moonshot"),
    ("glm", r"glm|zhipu"),
    ("deepseek", r"deepseek"),
    ("qwen", r"qwen|qwq"),
    ("llama", r"llama"),
    ("mistral", r"mistral|codestral|devstral|magistral"),
]
SIZES = {"small": 0, "medium": 1, "large": 2}


def family(ref: str) -> str:
    """The model family of a reference ("claude", "gpt", ...); for an unknown family, the first word of its name."""
    name = ref.partition(":")[2] or ref
    name = name.lower().rsplit("/", 1)[-1]
    for fam, rx in FAMILIES:
        if re.search(rx, name):
            return fam
    return re.split(r"[-_.:\d]", name, maxsplit=1)[0] or name


def family_chain(router, parent_ref: str, want: str, fallback: list[str] | None = None) -> list[str]:
    """Model order for a subagent of size `want` (small | medium | large) in the family of the parent's model: the
    right size first, then the nearest size (the larger one on a tie), the newer model first within a size; the parent's
    own model and `fallback` (the parent's order) close the list, so the child is never left without a model."""
    fam, goal = family(parent_ref), SIZES.get(want, 2)
    same = [r for r in dict.fromkeys([*router.usable(), parent_ref]) if family(r) == fam]
    same.sort(key=lambda r: (abs(order.size(r) - goal), -order.size(r), order.newness(r)))
    return list(dict.fromkeys(same + [parent_ref] + list(fallback or [])))
