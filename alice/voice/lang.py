"""Language and junk filter in the voice pipeline: prevents non-Turkish or meaningless speech from becoming action or being spoken.

Gemini hears game/video/Discord audio as Spanish, German, Portuguese sentences ("Abre la canción Capiaça");
these sentences caused songs to play or Install to be clicked. The model also sometimes responds in a foreign
language or says "---".
The decision is lightweight and rule-based: writing system, characters not in Turkish, frequent foreign words.
"""

from __future__ import annotations

import re

# Non-Latin scripts (Greek, Cyrillic, Hebrew/Arabic, Indic, Thai, Japanese, Chinese, Korean)
_NON_LATIN = re.compile("[Ͱ-ӿ֐-ۿऀ-࿿぀-ヿ㐀-鿿가-힯]")
# Latin letters not in Turkish (â, î, û also exist in Turkish: not counted)
_FOREIGN_LETTERS = re.compile("[ñáéíóúàèìòùãõäëßêôœæøå¿¡]", re.I)
_TURKISH_LETTERS = re.compile("[çğışöüÇĞİŞÖÜ]")
_FOREIGN_WORDS = {
    # Spanish / Portuguese
    # Words that are also Turkish words ("el", "para", "der", "bin", "is") and those frequently spoken while speaking Turkish ("okay",
    # "yes", "sorry") are not in the list.
    "que", "los", "las", "una", "por", "con", "como", "está", "esta", "pero", "muy", "sí",
    "você", "não", "nao", "uma", "isso", "obrigado", "gracias", "hola", "bueno", "vamos", "aqui", "también",
    # German
    "die", "das", "und", "ich", "nicht", "ist", "ein", "eine", "mit", "auf", "bereit", "klar",
    "alles", "danke", "ja", "nein", "doch", "aber", "wir", "sie", "es", "gut",
    # English
    "the", "and", "you", "what", "this", "that", "with", "have", "are", "it's", "i'm",
    "please", "speech", "detected",
}
# Frequent words that are definitely Turkish: balances foreign word count ("ya", "bu", "bir")
_TURKISH_WORDS = {"bir", "bu", "şu", "ve", "ne", "mi", "mı", "mu", "mü", "ben", "sen", "var", "yok", "değil",
                  "evet", "hayır", "tamam", "aç", "kapat", "şunu", "bunu", "abi", "knk", "lan", "naber", "yap",
                  "olur", "çok", "daha", "sonra", "şimdi", "için", "gibi", "kadar", "oyun", "nasıl", "neden"}
_JUNK = re.compile(r"^[\W_]*$|no speech|speech detected|<\s*noise\s*>|^\(.*\)$", re.I)


# Common English words: in English speech mode they count for the user's language.
_ENGLISH_WORDS = {"the", "and", "you", "what", "this", "that", "with", "have", "are", "it's", "i'm", "please", "is",
                  "to", "a", "can", "open", "play", "turn", "on", "off", "yes", "no", "it", "my", "me", "for", "of",
                  "in", "how", "do", "set", "check", "show", "tell", "okay", "ok"}


def foreign(text: str, language: str | None = None) -> bool:
    """Is this utterance most likely not in the speech language (Turkish, or English when [voice] language / the
    interface is English)? False for short or uncertain text (to avoid accidentally muting)."""
    if language is None:
        from alice.i18n import speech_language

        language = speech_language()
    t = (text or "").strip()
    letters = [c for c in t if c.isalpha()]
    if len(letters) < 6:
        return False
    if sum(1 for c in letters if _NON_LATIN.match(c)) / len(letters) > 0.3:
        return True
    if language == "en":
        words = [w.lower() for w in re.findall(r"[\w']+", t)]
        alien = (sum(w in _FOREIGN_WORDS and w not in _ENGLISH_WORDS for w in words)
                 + 2 * len(_FOREIGN_LETTERS.findall(t)) + len(_TURKISH_LETTERS.findall(t))
                 + sum(w in _TURKISH_WORDS and w not in _ENGLISH_WORDS for w in words))
        native = sum(w in _ENGLISH_WORDS for w in words)
        return alien >= 2 and alien > native
    if language != "tr":
        return False  # no word lists for other languages: only the writing system is checked
    if _TURKISH_LETTERS.search(t) and not _FOREIGN_LETTERS.search(t):
        return False
    words = [w.lower() for w in re.findall(r"[\w']+", t)]  # never empty: every letter is a \w character
    alien = sum(w in _FOREIGN_WORDS for w in words) + 2 * len(_FOREIGN_LETTERS.findall(t))
    native = sum(w in _TURKISH_WORDS for w in words) + len(_TURKISH_LETTERS.findall(t))
    return alien >= 2 and alien > native


def junk(text: str) -> bool:
    """Is it output without content ("---", "...", "<no speech detected>")?"""
    return bool(_JUNK.search((text or "").strip()))


# Words where the user corrects the previous turn: the most reliable sign of failure. That turn enters the test set.
_CORRECTION = re.compile(
    r"\b(demedim|söylemedim|seslenmedim|yanlış anla\w*|yanlış duy\w*|anlamad[ıi]n|saçmal\w*|ne alaka|"
    r"öyle de(me|mi)\w*|onu demi\w*|bunu demi\w*|sana de(me|mi)\w*|yapmad[ıi]n ki|olmad[ıi] ki)\b|^\s*hayır\b",
    re.I)


# The same corrections in English, for an English speech language. "n't" also matches "nt", "n’t" and " not".
_NT = r"(?:n['’]?t|\s+not)"
_NOT_FOR_ME_EN = re.compile(
    rf"\b(i\s+was{_NT}\s+(?:talking|speaking)\s+to\s+you|i['’]?m\s+not\s+(?:talking|speaking)\s+to\s+you|"
    rf"i\s+did{_NT}\s+(?:call|ask|mean)\s+you|(?:that|this|it)\s+was{_NT}\s+(?:for|to)\s+you)\b", re.I)
_MISHEARD_EN = re.compile(
    rf"\b(you\s+(?:misunderstood|misheard)|you\s+heard\s+(?:me\s+|that\s+|it\s+)?wrong|"
    rf"you\s+got\s+(?:it|that|me)\s+wrong|you\s+did{_NT}\s+(?:understand|hear\s+me)|"
    rf"i\s+did{_NT}\s+say\s+(?:that|this)|(?:that|this)(?:['’]?s|\s+is){_NT}\s+what\s+i\s+(?:said|meant))\b", re.I)
_CORRECTION_EN = re.compile(
    rf"\b(nonsense|that\s+makes\s+no\s+sense|you\s+did{_NT}\s+do\s+it|it\s+did{_NT}\s+work|"
    rf"(?:that|this)(?:['’]?s|\s+is){_NT}\s+what\s+i\s+asked)\b|^\s*no\s*[,.!]", re.I)


def correction(text: str) -> bool:
    """"Is this a correction like "I didn't tell you", "you misunderstood", "you're talking nonsense", "no, ..."?
    Turkish or English."""
    t = text or ""
    return bool(_CORRECTION.search(t) or _CORRECTION_EN.search(t) or _NOT_FOR_ME_EN.search(t)
                or _MISHEARD_EN.search(t))


# Narrow classes for corpus labeling (see corpus.correction_label)
# Only the negative: "sana demedim", "sana söylemiyorum". "Sana söylemiştim", "bunu sana söylemek istedim" are said to
# ALICE, and so is "sana demedim mi" (didn't I tell you).
_NOT_FOR_ME = re.compile(
    r"\b(sana ((?:de|söyle)(?:me(?:di\w*|m|z\w*)|mi?yor\w*)|konuşm(?:uyor\w*|ad\w*|am)|değil)|seslenmedim|seni çağırmadım)\b"
    r"(?!\s+m[ıiuü]\b)", re.I)
_MISHEARD = re.compile(r"\b(yanlış anla\w*|yanlış duy\w*|anlamad[ıi]n|onu demedim|bunu demedim|öyle demedim)\b", re.I)


def not_for_me(text: str) -> bool:
    """"I didn't say to you", "I didn't call": wasn't addressed to ALICE (false wake-up). Turkish or English."""
    t = text or ""
    return bool(_NOT_FOR_ME.search(t) or _NOT_FOR_ME_EN.search(t))


def misheard(text: str) -> bool:
    """"You misunderstood", "I didn't say that": was addressed to ALICE but misheard. Turkish or English."""
    t = text or ""
    return bool(_MISHEARD.search(t) or _MISHEARD_EN.search(t)) and not not_for_me(t)
