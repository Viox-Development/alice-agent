"""Small text helpers shared across ALICE: Turkish-aware folding and search terms, a JSON object out of a model's
reply, and "N days ago". They lived in the retired memory engine (alice/memory.py); the beyin vault (alice.kasa)
is ALICE's memory now."""

from __future__ import annotations

import json
import re
import time
import unicodedata
from typing import Any

_FOLD = str.maketrans({"ç": "c", "ğ": "g", "ı": "i", "ö": "o", "ş": "s", "ü": "u", "â": "a", "î": "i", "û": "u"})
_STOP = set("""
ve veya ile ama fakat ki de da mi mı mu mü bu şu o bir iki çok daha en gibi için icin kadar sonra önce once ne neden
nasil nasıl nerede hangi her hiç hic var yok evet hayır hayir tamam şey sey ben sen biz siz onlar bana sana beni seni
benim senin bunu şunu onu ise ya hem diye olan olarak oldu olur olsun misin musun mısın müsün lütfen lutfen alice
hey merhaba selam acar acabilir yapar yapabilir eder edebilir şimdi simdi biraz artık neydi nedir hangisi hangisiydi
kadardı miydi mıydı ediyor ettim dedim demiştim kullanıcı kullanıcının alıce the a an to of and or is are i you it in
on for
""".split())
_STOP = {w.translate(_FOLD) for w in _STOP}


def fold(text: str) -> str:
    return text.replace("İ", "i").replace("I", "ı").lower().translate(_FOLD)


def plain(text: str) -> str:
    """For finding what was typed: "istanbul" finds "İstanbul" and "ışık" finds "IŞIK", decomposed letters too. Every İ, I and ı
    counts as i, and the length stays that of the composed text, so a place found in it is the place in the text."""
    return unicodedata.normalize("NFC", text).replace("İ", "i").replace("ı", "i").lower()


def terms(text: str) -> list[str]:
    out = []
    for w in re.findall(r"[a-z0-9]+", fold(text)):
        if (len(w) < 3 and not w.isdigit()) or w in _STOP:
            continue
        out.append(w[:4])  # let Turkish suffixes drop: kahveyi/kahvemi -> kahv, filmini/film -> film
    return out


def ago(ts: float, now: float | None = None) -> str:
    d = ((now or time.time()) - ts) / 86400
    if d < 1:
        return "today"
    if d < 2:
        return "yesterday"
    if d < 30:
        return f"{int(d)} days ago"
    if d < 365:
        return f"{int(d // 30)} months ago"
    return f"{int(d // 365)} years ago"


def parse_json(raw: str) -> dict[str, Any]:
    raw = (raw or "").strip()
    m = re.search(r"\{.*\}", raw, re.S)
    if not m:
        return {}
    try:
        data = json.loads(m.group(0))
    except json.JSONDecodeError:
        return {}
    return data if isinstance(data, dict) else {}
