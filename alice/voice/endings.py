"""The line a live model hangs on its answers: "... ne zaman istersen buradayım."

The instructions forbid it (live_mind.TALK), and with them it still came with 9 of 42 answers of a real model (2026-12-26), always
at the end and nearly always in the same words. The bar shows words and no voice, so there it can be left out. What is cut is only
the end of an answer that has said something already: "Buradayım." alone may be the answer to "orada mısın?".
"""

from __future__ import annotations

import re

from alice.reflex.target import norm

_CLAUSE = re.compile(r"[^,;.!?…\n]*(?:[,;.!?…\n]+\s*|$)")
_OFFER = r"(seslen\w*|soyle\w*|haber ver\w*|sor|sorabilirsin|yaz|cagir\w*|yeter|yardim\w*|bura(da|lar)\w*)"
_STOCK = re.compile("|".join((
    r"\b(buradayim|buralardayim|buralarda olacagim|emrindeyim|tetikteyim|gozum uzerinde)\b",
    r"^(her zaman|ne zaman istersen|istedigin zaman|her zaman hazirim|hazirim)$",
    rf"\b(istersen|istedigin zaman|olursa|lazimsa|gerekirse)\b.*\b{_OFFER}$",
    r"^baska (bir )?(sey\w*|istegin|arzun|sorun)\b.*\b(olursa|lazimsa|varsa|var mi|lazim mi|ister misin)$",
    r"\b(komut\w*|haber\w*|hamle\w*|seni|ekraninin basinda) bekliyorum$", r"^seni izliyorum$",
    r"^(sana |size )?(baska )?nasil yardimci olabilirim$",
    r"^(just )?(let me know|give me a shout)\b", r"^i am here|^i'?m here|^im here", r"^(is there )?anything else\b", r"^if you need (anything|me)\b",
)))
MOST = 11  # words: a longer clause says something of its own
# What such a line begins with: only then its words wait until it is known what it is
_BEGINS = ("baska", "ne", "her", "istedigin", "ihtiyac", "bura", "ben", "seni", "senden", "bir", "lazim", "emrinde", "tetik", "gozum", "komut", "sonraki",
           "hazir", "nasil", "sana", "let", "just", "i", "im", "is", "anything", "if")


def stock(clause: str) -> bool:
    words = re.sub(r"[^\w' ]+", " ", norm(clause)).split()
    return 0 < len(words) <= MOST and bool(_STOCK.search(" ".join(words)))


def shown(text: str, whole: bool = True) -> str:
    """The answer without such an end. Not `whole` yet: as much of it as is sure to stay."""
    parts = [p for p in _CLAUSE.findall(text) if p]
    if not whole and len(parts) > 1 and not re.search(r"[,;.!?…\n]\s*$", parts[-1]):
        begins = norm(parts[-1]).split()
        if not begins or any(begins[0].startswith(b) or b.startswith(begins[0]) for b in _BEGINS):
            parts.pop()
    cut = False
    while len(parts) > 1 and (stock(parts[-1]) or not parts[-1].strip()):
        cut = bool(parts.pop().strip()) or cut
    out = "".join(parts)
    if whole and cut:
        out = out.rstrip()
        out = out[:-1] + "." if out.endswith((",", ";")) else out
    elif not whole and re.search(r"[,;]\s*$", out):  # it ends there if nothing but such a line follows
        out = re.sub(r"[,;]\s*$", "", out)
    return out


def open_end(text: str) -> bool:
    """It breaks off in the middle of a sentence."""
    return bool(text.strip()) and not re.search(r"[.!?…:)\"”'’*`]\s*$", text)


def joined(text: str, piece: str) -> str:
    """The next words of an answer. Two sentences that came from two steps had no space between them: "deniyorum.Oldu."."""
    return text + (" " if re.search(r"[a-zçğıöşü]{2}[.!?…]$", text) and piece[:1].isupper() else "") + piece
