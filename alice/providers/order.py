"""Which model does which job: one short order per job, written down here.

`[roles]` in config.toml says what each job tries, from left to right; "auto" there stands for the order below. Nothing
is measured or scored. ALICE knows which models are there from the providers' own model lists (reading one costs
nothing), and finds out that one doesn't answer when it is asked: the router rests it and takes the next.

A name without a version is the newest one of that family the provider offers now ("claude-opus" is claude-opus-5-6
today), so a new version needs no change here. A new family does: one word in a list below, or in the user's own order
(Settings → Models).
"""

from __future__ import annotations

import json
import re
import time
from functools import lru_cache
from pathlib import Path
from typing import Any, Iterable

from alice.config import alice_home
from alice.providers import menu

JOBS = ("brain", "voice", "fast", "vision")

# Subscriptions come first, service by service ([agent] subscription_order), a few models of each.
# brain: the strongest. voice: capable but quick to start speaking. fast: only small ones, so summaries and background
# work don't use up the limit of the large ones. vision: the brain's.
SUBSCRIPTIONS: dict[str, tuple[str, ...]] = {
    "brain": ("claude-opus", "claude-sonnet", "gpt-terra", "gpt", "gemini-pro", "kimi-k", "grok", "gemini-flash"),
    "voice": ("claude-sonnet", "claude-haiku", "gpt-luna", "gpt-mini", "gemini-flash", "gemini-flash-lite"),
    "fast": ("claude-haiku", "gpt-luna", "gpt-mini", "gemini-flash-lite", "gemini-flash"),
}
SUBSCRIPTIONS["vision"] = SUBSCRIPTIONS["brain"]
SERVICES = ("claude", "codex", "antigravity")
PER_SERVICE = 2
PER_ANTIGRAVITY = 4  # one Antigravity account serves several families (Gemini, Claude, GPT)

# Then the free keys. A name written twice is the next newest one: Gemini counts its free quota per model, so an older
# Flash still answers when the newest is used up. Groq's free tier takes 8K tokens a minute: only for small requests.
_FLASH = ("gemini:gemini-flash",) * 3
FREE: dict[str, tuple[str, ...]] = {
    "brain": (*_FLASH, "openrouter:nemotron-ultra", "openrouter:nemotron-super", "nvidia:nemotron-ultra",
              "nvidia:nemotron-super", "mistral:mistral-large", "sambanova:deepseek-v", "cerebras:gpt-oss-120b",
              "cohere:command-a-plus", "openrouter:dots-note", "openrouter:north-mini-code", "zai:glm-flash",
              "cloudflare:glm-flash"),
    "voice": ("groq:qwen", "gemini:gemini-flash", "gemini:gemini-flash-lite", "groq:gpt-oss-120b",
              "cerebras:gpt-oss-120b", "mistral:mistral-medium", "openrouter:nemotron-super", "zai:glm-flash"),
    "fast": ("groq:qwen", "gemini:gemini-flash-lite", "groq:gpt-oss-20b", "cerebras:gpt-oss-120b",
             "mistral:mistral-small", "nvidia:laguna-xs", "openrouter:nemotron-super", "zai:glm-flash"),
    "vision": (*_FLASH, "mistral:mistral-medium", "zai:glm-4.6v-flash", "cohere:command-a-vision", "openrouter:gemma"),
}
PER_CUSTOM = 2  # models of a server the user added

# What a provider offered when this was written: used until its own list has been read once (the first minute).
KNOWN: dict[str, tuple[str, ...]] = {
    "gemini": ("gemini-3.8-flash", "gemini-3.6-flash", "gemini-3-flash-preview", "gemini-flash-lite-latest"),
    "openrouter": ("nvidia/nemotron-3-super-120b-a12b:free", "dots-studio/dots-3-note-preview:free",
                   "cohere/north-mini-code:free"),
    "groq": ("qwen/qwen3.8-27b", "openai/gpt-oss-20b", "openai/gpt-oss-120b"),
    "nvidia": ("poolside/laguna-xs-2.1",),
    "cerebras": ("gpt-oss-120b",),
    "mistral": ("mistral-large-latest", "mistral-medium-latest", "mistral-small-latest"),
}

# Models that send a request on to a random other one: only ever at the very end of an order.
RANDOM_ROUTERS = ("openrouter:openrouter/free", "openrouter:openrouter/auto")
# Not for chat or tools, beyond what menu.chat_model already leaves out.
_UNSUITABLE = ("banana", "omni", "antigravity", "orpheus", "inkling", "vision-instruct", "parse", "kosmos", "fuyu",
               "deplot", "vila", "neva")
SMALL = ("haiku", "luna", "flash", "mini", "nano", "lite")
MIDDLE = ("sonnet",)
_SIZE_WORD = re.compile(r"a?\d+[bt]|\d+x\d+b")


def suitable(ref: str) -> bool:
    """Can this model do ALICE's work at all (chat, not speech or pictures)? Only the model's name counts, not the
    provider's: "clip" is in "cliproxy"."""
    low = ref.lower()
    model = low.partition(":")[2] or low
    return low not in RANDOM_ROUTERS and menu.chat_model(model) and not any(x in model for x in _UNSUITABLE)


def listed(provider: str, models: list[dict[str, Any]]) -> list[str]:
    """The chat models in a provider's own model list. Of OpenRouter's hundreds only the free ones."""
    out = []
    for m in models:
        name = str(m.get("id") or m.get("name") or "").removeprefix("models/")
        price = m.get("pricing") or {}
        if not name or m.get("active") is False or not menu.chat_model(name):
            continue
        if provider == "openrouter" and any(str(price.get(k, "1")) not in ("0", "0.0") for k in ("prompt", "completion")):
            continue
        out.append(name)
    return out


def size(ref: str) -> int:
    """0 = small and fast, 1 = middle, 2 = large. Whole words of the name only: "mini" is in "gemini" too."""
    words = set(re.split(r"[^a-z0-9]+", (ref.partition(":")[2] or ref).lower()))
    return 0 if words & set(SMALL) else 1 if words & set(MIDDLE) else 2


@lru_cache(maxsize=4096)
def _parts(model: str) -> tuple[str, str, tuple[float, ...], int]:
    """(family, the same without its size words, version, number of variant words)."""
    fam, version, variants = menu.family(model)
    return fam, " ".join(w for w in fam.split() if not _SIZE_WORD.fullmatch(w)), version, variants


def of_family(name: str, models: Iterable[str]) -> list[str]:
    """The models of the family `name` stands for, the newest first and the plain name before its variants and dated
    copies. "nemotron-super" is any size of it, "gpt-oss-20b" only that one."""
    want, bare, _version, _variants = _parts(name)
    sized = want != bare
    hits = [m for m in dict.fromkeys(models) if (_parts(m)[0] == want if sized else _parts(m)[1] == want)]
    if any(_parts(m)[2] for m in hits):
        hits = [m for m in hits if _parts(m)[2]]  # "gemini-flash-latest" is one of the numbered ones once more
    return sorted(hits, key=lambda m: (newness(m), _parts(m)[3], len(m), m))


def _pick(names: Iterable[str], models: Iterable[str]) -> list[str]:
    """One model for each name, in the order of the names; a name that comes again takes the next newest."""
    offered = list(models)
    out: list[str] = []
    for name in names:
        hit = next((m for m in of_family(name, offered) if m not in out), "")
        if hit:
            out.append(hit)
    return out


def of_service(job: str, models: Iterable[str], per: int = PER_SERVICE) -> list[str]:
    """A subscription's models for a job. When it offers none of the names above (the service renamed its models), its
    newest ones of the size that fits the job."""
    models = list(models)
    named = _pick(SUBSCRIPTIONS.get(job, SUBSCRIPTIONS["brain"]), models)
    if named:
        return named[:per]
    newest = [hits[0] for hits in {_parts(m)[0]: of_family(m, models) for m in models}.values() if hits]
    fits = [m for m in newest if job not in ("fast", "voice") or size(m) < (1 if job == "fast" else 2)]
    return sorted(fits, key=lambda m: (-size(m), newness(m), m))[:per]


def of_free(job: str, offers: Any, custom: Iterable[str] = ()) -> list[str]:
    """The free keys' models for a job: `offers(provider)` gives what a provider has now. `custom`: servers the user
    added, which follow with models of the families above, or with the first ones it lists."""
    names = FREE.get(job, FREE["brain"])
    by_provider: dict[str, list[str]] = {}
    out: list[str] = []
    for entry in names:
        provider, _sep, name = entry.partition(":")
        taken = by_provider.setdefault(provider, [])
        hit = next((m for m in of_family(name, offers(provider)) if m not in taken), "")
        if hit:
            taken.append(hit)
            out.append(f"{provider}:{hit}")
    families = [n.partition(":")[2] for n in dict.fromkeys(names)] + list(SUBSCRIPTIONS.get(job, ()))
    for provider in custom:
        has = list(offers(provider))
        out += [f"{provider}:{m}" for m in (_pick(families, has) or has)[:PER_CUSTOM]]
    return out


def place(ref: str) -> int:
    """Where a model stands in the brain's order, for lists that show many models: the lower the better."""
    bare = _parts(ref.partition(":")[2] or ref)[1]
    return _places().get(bare, 99)


@lru_cache(maxsize=1)
def _places() -> dict[str, int]:
    names = [*SUBSCRIPTIONS["brain"], *(n.partition(":")[2] for n in FREE["brain"])]
    return {bare: i for i, bare in reversed(list(enumerate(_parts(n)[1] for n in dict.fromkeys(names))))}


def newness(ref: str) -> tuple[float, ...]:
    """Sort key: newer versions first. The 1 at the end puts 5 after 5.6."""
    return (*(-v for v in _parts(ref.partition(":")[2] or ref)[2]), 1)


# ------------------------------------------------------------------ the providers' model lists, kept between starts
MAX_AGE = 24 * 3600  # read again in the background after a day
FORGET = 7 * 24 * 3600  # older than this it says nothing about what a provider has


def lists_path() -> Path:
    return alice_home() / "models.json"


def load_lists(path: Path | None = None) -> dict[str, Any]:
    """{"read_ts": when, "catalog": {provider: [model ids]}}. The file of an ALICE that measured its models holds the
    same lists under the same name."""
    try:
        data = json.loads((path or lists_path()).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    if not isinstance(data, dict) or not isinstance(data.get("catalog"), dict):
        return {}
    lists = {str(k): [str(m) for m in v] for k, v in data["catalog"].items() if isinstance(v, list)}
    return {"read_ts": data.get("read_ts") or data.get("probed_ts") or 0, "catalog": lists}


def save_lists(catalog: dict[str, Iterable[str]], path: Path | None = None) -> None:
    p = path or lists_path()
    data = {"read_ts": time.time(), "catalog": {k: sorted(v) for k, v in sorted(catalog.items())}}
    try:
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
    except OSError:
        pass  # the lists are in memory; they are written the next time


def age(lists: dict[str, Any]) -> float:
    try:
        return time.time() - float(lists.get("read_ts") or 0)
    except (TypeError, ValueError):
        return float("inf")
