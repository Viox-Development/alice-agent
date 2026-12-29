"""What the user says to ALICE while she works on the screen (#1582).

Until now their words waited in the turn's inbox for the running tool to return, and one `reflex` or `computer_task` call
is many steps: "no, the other one" was read after the wrong job was done. An `Interjection` belongs to each agent, and
`drive.hear_out` asks it before every input and between the steps of a loop:

- while the user speaks, no input goes out (`listen`, said again by the bar as long as it records, so a bar that is
  closed in the middle holds nothing up);
- words that ask for something else end the screen job there; the turn reads them next and goes on from what is done;
- words that change nothing ("tamam", "ne kadar kaldı?", "bir de ...") let it go on, and the turn reads them after it.

"Dur", said alone, never comes here: the app stops the chat without asking a model (`stop_words`).

Which words change nothing is decided by a short list, not a model: a word it doesn't know ends the job, which costs one
more model answer, while the other mistake would finish the wrong job.
"""

from __future__ import annotations

import re
import threading
import time
from typing import Callable

LISTEN = 4.0  # s without a new word from the bar that it still records
UNDERSTAND = 10.0  # s for speech-to-text after the user has finished

_STOP_WORD = (r"(?:dur(?:dur)?(?:sana|un)?|sus(?:sana)?|kes(?: (?:sesini|[sş]unu|[sş]una))?|b[ıi]rak|bekle|"
              r"(?:bu|bu kadar|bu kadar[ıi]|o kadar)? ?yeter(?:li)?|(?:dur|b[ıi]rak|kes|bekle)(?:y?abil|y?ebil)irsin|"
              r"(?:that'?s |that is )?enough|(?:you can|you may) stop|that will do|that'?ll do|iptal(?: et)?|"
              r"vazge[cç](?:tim)?|bo[sş] ?ver|stop(?: it| that| this)?|cancel(?: it| that)?|wait|never ?mind)")
_AROUND = r"(?:hey|hay[ıi]r|yok|ya|tamam|l[uü]tfen|art[ıi]k|please|no|ok|okay|alice)"
_STOP = re.compile(
    rf"(?:{_AROUND} ){{0,3}}{_STOP_WORD}(?: (?:{_STOP_WORD}|alice|art[ıi]k|l[uü]tfen|ya|yaa|abi|lan|be|hemen|bunu|[sş]unu|"
    r"(?:bi|bir) (?:dakika|dk|saniye|sn)|please|now)){0,4}", re.I)
_FINE = (r"(?:alice|tamam|tamamd[ıi]r|ok|okay|olur|evet|aynen|he|h[ıi] h[ıi]|g[uü]zel|s[uü]per|harika|iyi|m[uü]kemmel|do[gğ]ru|"
         r"aferin|[cç]ok (?:iyi|g[uü]zel)|aynen [oö]yle|s[uü]persin|bravo|devam|devam et|b[oö]yle devam|te[sş]ekk[uü]rler|te[sş]ekk[uü]r ederim|sa[gğ] ?ol|eyvallah|peki|anlad[ıi]m|hadi|"
         r"(?:biraz )?daha(?: da)? (?:h[ıi]zl[ıi]|yava[sş]|h[ıi]zlan|yava[sş]la)|h[ıi]zlan|yava[sş]la|(?:go )?(?:faster|slower)|"
         r"yes|yeah|yep|fine|good|great|nice|perfect|right|cool|thanks|thank you|alright|go on|carry on|continue|keep going)")
_GO_ON = re.compile(f"{_FINE}(?: {_FINE}){{0,4}}", re.I)
_LATER = re.compile(r"(bir de|ayr[ıi]ca|sonra|sonras[ıi]nda|ondan sonra|bittikten sonra|bitince|also|then|after that|afterwards|"
                    r"and then|when you'?re done|when it'?s done)\b", re.I)
_QUESTION = re.compile(r"^(ne(?!yse)|neden|niye|nas[ıi]l|nerede\w*|ka[cç]\w*|kim|hangi|what|why|how|where|when|which|who|is|are|did|does|do (?:you|i|we|they|these|those))\b|"
                       r"\bm[ıiuü]$|\b(ne kadar|ne zaman|ka[cç]ta|ne yap[ıi]yorsun)\b", re.I)
# A wish in the form of a question ("şuna tıklar mısın", "can you open the other one"), or a correction inside one.
_WISH = re.compile(r"\bm[ıiuü]s[ıiuü]n\w*|\b(can|could|would|will) you\b|\bhow about\b|"
                   r"\b(hay[ıi]r|yok|de[gğ]il|[oö]b[uü]r\w*|di[gğ]er\w*|ba[sş]ka\w*|yanl[ıi][sş]\w*|onu|[sş]unu|bunu|[sş]una|buna|ona|yerine|"
                   r"no|not|don'?t|instead|other|another|wrong|rather)\b", re.I)


def _words(text: str) -> str:
    text = text or ""
    return " ".join(re.findall(r"[\w']+", text.replace("İ", "i").replace("I", "ı" if "ı" in text else "i").lower()))


def stop_words(text: str) -> bool:
    """"Dur", "vazgeç", "Alice stop": the whole of what was said. "Durdurulan videoyu aç" is not one."""
    return bool(_STOP.fullmatch(_words(text)))


def changes(text: str) -> bool:
    """Do these words, said while ALICE works, ask for something else than what she is doing?"""
    words = _words(text)
    if not words or _GO_ON.fullmatch(words):
        return False
    if _WISH.search(words):
        return True
    if _LATER.match(words):
        return False
    return not (_QUESTION.search(words) or text.rstrip().endswith("?"))


_CORRECTS = re.compile(r"\b(hay[ıi]r|yok|dur|bekle|de[gğ]il|yanl[ıi][sş]\w*|[oö]b[uü]r\w*|di[gğ]er\w*|geri al|b[ıi]rak|no|not|don'?t|wait|stop|wrong|other|"
                       r"instead|undo)\b", re.I)


def corrects(text: str) -> bool:
    """Do these words turn down what is being done ("hayır, öbürü"), however many others there are?"""
    return bool(_CORRECTS.search(_words(text)))


class Interjection:
    def __init__(self, waiting: Callable[[], list[str]]):
        self._waiting = waiting  # the user's messages the turn has not read yet
        self._until = 0.0
        self.halted = False  # "dur" for the step that runs in a voice conversation, which has no turn to stop
        self._last_word = 0.0
        self._lock = threading.Lock()

    @property
    def speaking(self) -> bool:
        return time.monotonic() < self._until

    def listen(self, on: bool, words: bool = False) -> None:
        """on: the user is speaking. Off with `words`: they have finished and the words are on their way."""
        self._until = time.monotonic() + (LISTEN if on else UNDERSTAND) if on or words else 0.0

    def wait(self, seconds: float) -> None:
        """A voice has just begun, in a live conversation (#1635): no input for this long, or until it is said again."""
        self._until = time.monotonic() + seconds if seconds > 0 else 0.0

    def over(self) -> None:
        """The words are here, or there were none."""
        self._until = 0.0

    def said(self, ms_ago: float) -> None:
        """When the user's last word was, for the time it took to have an effect."""
        self._last_word = time.monotonic() - max(0.0, min(ms_ago, 60_000.0)) / 1000

    def redirected(self) -> bool:
        if not any(changes(t) for t in self._waiting()):
            return False
        self.took_effect("change")
        return True

    def took_effect(self, what: str) -> None:
        """One line in logs/voice-timing.log for the words that stopped or turned a job: only how long it took."""
        with self._lock:
            at, self._last_word = self._last_word, 0.0
        if not at:
            return
        try:
            from alice.config import alice_home

            folder = alice_home() / "logs"
            folder.mkdir(parents=True, exist_ok=True)
            with open(folder / "voice-timing.log", "a", encoding="utf-8") as f:
                f.write(f"{time.strftime('%Y-%m-%d %H:%M:%S')} source=live {what}_ms={round((time.monotonic() - at) * 1000)}\n")
        except OSError:
            pass  # a log that can't be written never holds the user's words up
