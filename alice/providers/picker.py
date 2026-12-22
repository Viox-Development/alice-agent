"""Which model an agent gets when nobody named one: by the kind of its task, or by size from its parent's family.

The orders themselves are the jobs' orders (order.py, [roles]). A project agent, council member or subagent whose model
is "auto" takes one of those: small jobs the quick one, pictures the images one, everything else the main one.
"""

from __future__ import annotations

import re

from alice.providers import order

DOMAINS = ("design", "code", "review", "writing", "light", "vision")

# Patterns that extract the task domain from the task text (not the first match: the one with the most matches wins).
KEYWORDS: dict[str, str] = {
    "design": r"tasarım|arayüz|\bui\b|\bux\b|frontend|ön ?yüz|css|html|sayfa|site|landing|görsel kimlik|tipografi|"
              r"animasyon|responsive|mobil görünüm|tema|renk|layout|düzen|bileşen|component|figma|stil",
    "code": r"backend|api|sunucu|server|veritabanı|database|algoritma|fonksiyon|sınıf|refactor|yeniden düzenle|"
            r"hata ayıkla|debug|bug|performans|python|typescript|javascript|\.py\b|\.ts\b|\.js\b|modül|entegrasyon|"
            r"script|test yaz|birim test|unit test|cli|endpoint|şema|migration|servis|katman|uygula|implement",
    "review": r"incele|denetle|gözden geçir|review|audit|qa\b|kalite kontrol|doğrula|analiz|mimari|plan|risk|"
              r"güvenlik|security|kök neden",
    "writing": r"readme|doküman|dokümantasyon|metin|içerik|yazı|makale|blog|çeviri|açıklama yaz|kullanım kılavuzu|"
               r"copy|slogan|e-?posta|rapor yaz",
    "light": r"yeniden adlandır|rename|biçimlendir|format|dosyaları taşı|kopyala|küçük düzeltme|yazım hatası|typo|sil\b|"
             r"basit|mekanik|toplu değişiklik",
}


def classify(text: str) -> str:
    """The task domain from the task text. If nothing matches, code (most agent work is code)."""
    low = (text or "").lower()
    hits = {d: len(re.findall(rx, low)) for d, rx in KEYWORDS.items()}
    # A tie goes to the domain listed first; light is listed last, so one light word ("rename") in a code or design
    # task never makes it a light job.
    best = max(hits, key=lambda d: hits[d])
    if not hits[best]:
        return "code"
    return best


def chain_for(router, domain: str) -> list[str]:
    """The model order for a task domain."""
    first = {"light": "fast", "vision": "vision"}.get(domain, "brain")
    out: list[str] = []
    for role in dict.fromkeys((first, "brain")):
        try:
            out += router.chain(role)
        except KeyError:
            continue
    return list(dict.fromkeys(out))


# ---------------------------------------------------------------- a subagent's model, from its parent's family (#1006)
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
