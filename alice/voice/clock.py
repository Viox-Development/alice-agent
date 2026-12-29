"""The time and the date, answered from this computer's clock with no model at all (#1586).

"Saat kaç?" went to a model, which could even run a tool to learn the time. ALICE Live answers it here, before any model
is asked. Only a sentence that is nothing but the question counts: "saat kaçta", another city, "Friday's date" and
anything longer go to the model, which has the clock at the end of the user's message (alice/selfaware.py).
"""

from __future__ import annotations

import re
from datetime import datetime, timedelta

from alice.reflex.target import norm
from alice.voice.spoken_numbers import MONTHS

DAYS_TR = ("Pazartesi", "Salı", "Çarşamba", "Perşembe", "Cuma", "Cumartesi", "Pazar")
DAYS_EN = ("Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday")
MONTHS_EN = ("January", "February", "March", "April", "May", "June", "July", "August", "September", "October",
             "November", "December")

# On normalised words (lower case, Turkish letters to plain ones; dotless ı becomes i).
_BEFORE = r"(?:(?:hey |ok |okay )?alice )?(?:(?:pardon|peki|ya|bi|bir|su an|simdi|acaba|hey|so|please|can you tell me|" \
          r"could you tell me|tell me|do you know) )*"
_AFTER_TR = r"(?: (?:acaba|su an|simdi|su anda|soyle|soyler misin|soylesene|lutfen|alice|ya))*"
_AFTER_EN = r"(?: (?:now|right now|please|alice|today|currently))*"
_TIME_TR = re.compile(rf"{_BEFORE}(?:saat kac(?: oldu)?|saati soyle|saati soyler misin|saat ne){_AFTER_TR}")
_TIME_EN = re.compile(rf"{_BEFORE}(?:what time is it|what time it is|what is the time|whats the time|"
                      rf"what the time is){_AFTER_EN}")
_DAY_TR = re.compile(rf"{_BEFORE}(bugun|yarin|dun|bugunun|yarinin|dunun)? ?(?:gunlerden ne(?:ydi)?|"
                     rf"(?:hangi|ne) gun(?:u|deyiz)?(?:ydu)?|ayin kaci(?:ydi)?|tarih ne(?:ydi)?|tarihi ne(?:ydi)?|"
                     rf"ayin kacindayiz){_AFTER_TR}")
_DAY_EN = re.compile(rf"{_BEFORE}(?:what day is (?:it(?: (today|tomorrow))?|(today|tomorrow))|"
                     rf"(?:what is|whats) (?:the date|todays date|tomorrows date|the date for)(?: (today|tomorrow))?|"
                     rf"what date is (?:it(?: (today|tomorrow))?|(today|tomorrow))){_AFTER_EN}")


def _said(words: str) -> str:
    text = norm((words or "").replace("’", "'"))
    return " ".join(re.sub(r"[^\w\s]", " ", text.replace("'", "")).split())


def answer(words: str, now: datetime | None = None) -> str:
    """The answer to a plain question about the time or the date, in the language it was asked in; "" otherwise."""
    said = _said(words)
    if not said or len(said) > 80:
        return ""
    now = now or datetime.now()
    if _TIME_TR.fullmatch(said):
        return f"Saat {now:%H:%M}."
    if _TIME_EN.fullmatch(said):
        return f"It's {now:%H:%M}."
    m = _DAY_TR.fullmatch(said)
    if m:
        which = m.group(1) or "bugun"
        shift, name = (1, "Yarın") if which.startswith("yarin") else (-1, "Dün") if which.startswith("dun") else (0, "Bugün")
        day = now + timedelta(days=shift)
        return f"{name} {day.day} {MONTHS[day.month - 1].capitalize()} {day.year}, {DAYS_TR[day.weekday()]}."
    m = _DAY_EN.fullmatch(said)
    if m:
        ahead = "tomorrow" in said.split() or "tomorrows" in said.split()
        day = now + timedelta(days=1 if ahead else 0)
        return (f"{'Tomorrow' if ahead else 'Today'} is {DAYS_EN[day.weekday()]}, {MONTHS_EN[day.month - 1]} {day.day}, "
                f"{day.year}.")
    return ""
