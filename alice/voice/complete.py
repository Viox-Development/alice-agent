"""Is what was said so far a whole request? (#1595)

A fixed wait after the last word is wrong both ways: after "aşağı kaydır" it only holds the command up, and after
"Spotify'ı aç ve" it cuts the user off. The words decide between two waits instead:

- ``whole``: they are a complete plain command (alice/reflex/instant.py). `WHOLE` seconds of quiet are enough.
- ``open``: the sentence stops in the middle ("... ve", "Chrome'da", "click"). `MORE` seconds are added to the wait.
- ``""``: neither can be told; the wait the user set, as before.

A shorter wait for every sentence is not the answer: Freefall found that a fixed one below 0.5 s cuts words off. So
anything that is itself the beginning of a longer everyday sentence ("tekrar" ... "dene", "biraz daha" ... "kısalt") never
counts as whole. The idea of the two waits comes from OpenSky (docs/latency.md there).
"""

from __future__ import annotations

import re

from alice.reflex.target import norm

WHOLE = 0.26  # s of quiet after a whole command
MORE = 1.0  # s on top of the usual wait after half a sentence

# A sentence doesn't end on these.
_GOES_ON = {
    "ve", "ile", "veya", "ya", "ama", "fakat", "cunku", "sonra", "ardindan", "icin", "gibi", "kadar", "bir", "bi", "bu",
    "su", "o", "sey", "yani", "iste", "hani", "mesela", "eee", "ee", "ii", "iii", "hmm", "eh", "en",
    "the", "a", "an", "and", "or", "then", "to", "of", "in", "on", "at", "for", "with", "from", "my", "this", "that",
    "but", "uh", "um"}
# A verb that needs to be told what: alone it is the start of a request.
_NEEDS_MORE = {"click", "open", "launch", "press", "close", "play", "search", "find", "tikla", "ac", "bas", "kapat", "ara",
               "bul", "yaz", "baslat"}
# "Spotify'ı", "Chrome'da", "enter'a": a Turkish sentence goes on after a noun with a case.
_CASE = re.compile(r"'(y?[iuae]|n[iuae]|n?[iu]n|[dt][ae](n|ki)?|y?l[ae])$")


def verdict(words: str) -> str:
    """"whole", "open" or "" for the words heard so far."""
    said = " ".join((words or "").replace("’", "'").split())
    if not said:
        return ""
    if said.endswith((",", "...", "…", "-")):
        return "open"  # speech recognition writes a trailing-off voice so
    low = [norm(w).strip(".,!?") for w in said.split()]
    if _whole(said, low):
        return "whole"
    half = low[-1] in _GOES_ON or _CASE.search(low[-1]) or (len(low) == 1 and low[0] in _NEEDS_MORE)
    return "open" if half else ""


def _whole(said: str, low: list[str]) -> bool:
    from alice.reflex.instant import match_instant_command

    from alice.reflex.play import moves

    if moves(said):
        return True  # "sola" with 2048 in front: a move, and the next one is a sentence of its own
    # One word can be the start of anything ("geri" ... "dönüşümü aç"), and so can "biraz daha".
    if len([w for w in low if w not in ("please", "lutfen", "alice", "hey", "hadi")]) < 2:
        return False
    plan = match_instant_command(said)
    if plan is None or plan.kind == "again" or plan.grows:  # "search youtube for lofi" ... "hip hop", "volume 4" ... "0"
        return False
    return not (plan.kind in ("open", "focus") and low[-1] in _GOES_ON)  # "open the" ... "calculator"
