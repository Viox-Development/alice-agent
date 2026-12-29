"""Converts numbers and units into plain Turkish text to be read aloud.

Speech models (especially local ones) can mess up expressions like "3.5", "%40", "14:05", "9,843 ft";
everything to be spoken is first converted to plain Turkish words:
  "GPU 78°C, %40"      -> "GPU seventy eight degrees, percent forty"
  "3.5 G", "3,5"        -> "three point five g"
  "1.200 kg", "9,843 ft"-> "one thousand two hundred kilos", "nine thousand eight hundred forty three feet"
  "14:05"               -> "fourteen oh five"
  "3'te", "-5"          -> "at three", "minus five"
  "15.10.2026"          -> "fifteenth october two thousand twenty six"
  "15. yüzyıl"          -> "fifteenth century"
  "3.12.1", "1.234,56"  -> "three dot twelve dot one", "one thousand two hundred thirty four point fifty six"
"""

from __future__ import annotations

import re

ONES = ["", "bir", "iki", "üç", "dört", "beş", "altı", "yedi", "sekiz", "dokuz"]
TENS = ["", "on", "yirmi", "otuz", "kırk", "elli", "altmış", "yetmiş", "seksen", "doksan"]
SCALES = [(10 ** 12, "trilyon"), (10 ** 9, "milyar"), (10 ** 6, "milyon"), (1000, "bin")]

UNITS = {
    "°c": "derece", "°": "derece", "kg": "kilo", "km": "kilometre", "nm": "deniz mili", "kt": "knot",
    "kts": "knot", "ft": "feet", "fpm": "feet dakika", "m/s": "metre bölü saniye", "km/h": "kilometre saat",
    "mb": "megabayt", "gb": "gigabayt", "tb": "terabayt", "mhz": "megahertz", "ghz": "gigahertz",
    "sn": "saniye", "dk": "dakika", "sa": "saat", "ms": "milisaniye", "g": "ge", "w": "vat", "rpm": "devir",
    "mm": "milimetre", "cm": "santimetre", "m²": "metrekare",
}
MONEY = {"$": "dolar", "€": "euro", "£": "sterlin", "₺": "lira"}
_SCALE = r"(\s(?:bin|milyon|milyar|trilyon)\b)?"


def say_int(n: int) -> str:
    if n == 0:
        return "sıfır"
    if n < 0:
        return "eksi " + say_int(-n)
    words: list[str] = []
    for value, name in SCALES:
        if n >= value:
            q, n = divmod(n, value)
            # "bin" is said alone, "bir bin" is not said
            words += ([name] if (q == 1 and name == "bin") else [say_int(q), name])
    if n >= 100:
        q, n = divmod(n, 100)
        words += (["yüz"] if q == 1 else [ONES[q], "yüz"])
    if n >= 10:
        words.append(TENS[n // 10])
        n %= 10
    if n:
        words.append(ONES[n])
    return " ".join(w for w in words if w)


# Ordinal number: ordinal form of the last word ("on beş" -> "on beşinci").
_ORD = {"sıfır": "sıfırıncı", "bir": "birinci", "iki": "ikinci", "üç": "üçüncü", "dört": "dördüncü",
        "beş": "beşinci", "altı": "altıncı", "yedi": "yedinci", "sekiz": "sekizinci", "dokuz": "dokuzuncu",
        "on": "onuncu", "yirmi": "yirminci", "otuz": "otuzuncu", "kırk": "kırkıncı", "elli": "ellinci",
        "altmış": "altmışıncı", "yetmiş": "yetmişinci", "seksen": "sekseninci", "doksan": "doksanıncı",
        "yüz": "yüzüncü", "bin": "bininci", "milyon": "milyonuncu", "milyar": "milyarıncı",
        "trilyon": "trilyonuncu"}

MONTHS = ["ocak", "şubat", "mart", "nisan", "mayıs", "haziran", "temmuz", "ağustos", "eylül", "ekim", "kasım",
          "aralık"]


def say_ordinal(n: int) -> str:
    words = say_int(n).split()
    words[-1] = _ORD.get(words[-1], words[-1])
    return " ".join(words)


def say_digits(s: str) -> str:
    """Decimal part: "05" -> "sıfır beş", "5" -> "beş", "25" -> "yirmi beş"."""
    if s.startswith("0"):
        return " ".join(say_int(int(c)) for c in s)
    return say_int(int(s))


def _number(raw: str) -> str:
    """Single number expression (with separators) -> words."""
    sign = {"-": "eksi ", "+": "artı "}.get(raw[:1], "")
    s = raw.lstrip("-+")
    if re.fullmatch(r"\d{1,3}([.,]\d{3})+", s) and not s.startswith("0"):
        # Thousand separator: 1.200 / 1.200.000 / 9,843 (exactly 3-digit groups)
        out = say_int(int(re.sub(r"[.,]", "", s)))
    elif m := (re.fullmatch(r"(\d{1,3}(?:\.\d{3})+),(\d+)", s) or re.fullmatch(r"(\d{1,3}(?:,\d{3})+)\.(\d+)", s)):
        # Thousand + decimal: 1.234,56 (Turkish) / 1,234.56 (English). Used to be read as "one hundred twenty three thousand...".
        out = f"{say_int(int(re.sub(r'[.,]', '', m.group(1))))} virgül {say_digits(m.group(2))}"
    elif re.fullmatch(r"\d+(?:\.\d+){2,}", s):
        # Multi-dot like version/IP: 3.12.1 -> "üç nokta on iki nokta bir" (used to be a single large number)
        out = " nokta ".join(say_int(int(x)) for x in s.split("."))
    elif re.fullmatch(r"\d+[.,]\d+", s):
        whole, frac = re.split(r"[.,]", s)
        out = f"{say_int(int(whole))} virgül {say_digits(frac)}"
    elif re.search(r"[.,]", s):
        # A list such as "1,2,3" or "3,5,7" used to be glued into one number ("yüz yirmi üç"): read each part.
        out = re.sub(r"\d+", lambda d: _number(d.group()), s).replace(",", ", ").replace(".", " nokta ")
    elif len(s) > 1 and s.startswith("0"):
        # A code or a phone number: "007" used to be read as "yedi", "0532" as "beş yüz otuz iki".
        rest = s.lstrip("0")
        out = " ".join(["sıfır"] * (len(s) - len(rest)) + ([say_int(int(rest))] if rest else []))
    else:
        out = say_int(int(s))
    return sign + out


_UNIT_RE = "|".join(sorted((re.escape(u) for u in UNITS), key=len, reverse=True))
_NUM = r"[-+]?\d+(?:[.,]\d+)*"

def _date(m: re.Match) -> str:
    return f"{say_int(int(m.group(1)))} {MONTHS[int(m.group(2)) - 1]} {say_int(int(m.group(3)))}"


def _clock(*parts: str) -> str:
    """Minutes and seconds keep their leading zero ("sıfır beş"); a full hour says only the hour."""
    if all(p == "00" for p in parts[1:]):
        return say_int(int(parts[0]))
    return " ".join([say_int(int(parts[0]))] + [say_digits(p) for p in parts[1:]])


_PATTERNS = [
    # ISO date: 2026-12-29 (used to be read as three numbers with dashes)
    (re.compile(r"(?<![\w.,/-])(\d{4})-(0[1-9]|1[0-2])-(0[1-9]|[12]\d|3[01])(?![\w-]|[.,]\d)"),
     lambda m: f"{say_int(int(m.group(3)))} {MONTHS[int(m.group(2)) - 1]} {say_int(int(m.group(1)))}"),
    # money: $5, ₺1.250, 5€, $2 milyon (the sign used to stay where it was written: "$beş")
    (re.compile(r"([$€£₺])\s?(\d+(?:[.,]\d+)*)" + _SCALE + r"(?![\w'’])"),
     lambda m: f"{_number(m.group(2))}{m.group(3) or ''} {MONEY[m.group(1)]}"),
    (re.compile(r"(?<![\w.,])(\d+(?:[.,]\d+)*)\s?([$€£₺])(?![\w'’])"),
     lambda m: f"{_number(m.group(1))} {MONEY[m.group(2)]}"),
    # date: 15.10.2026 / 5.1.2025 (used to be read as "fifteen million one hundred two thousand...")
    (re.compile(r"(?<![\w.,])(0?[1-9]|[12]\d|3[01])[./](0?[1-9]|1[0-2])[./](\d{4})(?![\w.,]\d)"), _date),
    # time: 12:30:45, 14:05, 24:00
    (re.compile(r"\b([01]?\d|2[0-3]):([0-5]\d):([0-5]\d)\b"), lambda m: _clock(*m.groups())),
    (re.compile(r"\b([01]?\d|2[0-3]|24(?=:00)):([0-5]\d)\b"), lambda m: _clock(*m.groups())),
    # "7/24" is said as two numbers, any other "a/b" as a fraction
    (re.compile(r"(?<![\w.,/])(7/24|24/7)(?![\w/]|[.,]\d)"),
     lambda m: " ".join(say_int(int(x)) for x in m.group(1).split("/"))),
    (re.compile(r"(?<![\w.,/])(\d+)/(\d+)(?![\w/]|[.,]\d)"),
     lambda m: f"{_number(m.group(1))} bölü {_number(m.group(2))}"),
    # percentage: %40 / % 40 / 40%
    (re.compile(r"%\s?(" + _NUM + r")"), lambda m: f"yüzde {_number(m.group(1))}"),
    (re.compile(r"(" + _NUM + r")\s?%"), lambda m: f"yüzde {_number(m.group(1))}"),
    # number + unit: 78°C, 3.5 G, 1200 kg
    (re.compile(r"(?<![\w.,])(" + _NUM + r")\s?(" + _UNIT_RE + r")(?![\w])", re.I),
     lambda m: f"{_number(m.group(1))} {UNITS[m.group(2).lower()]}"),
    # number + suffixed with apostrophe: 3'te, 1990'larda
    (re.compile(r"(?<![\w.,])(" + _NUM + r")['’](\w+)"), lambda m: f"{_number(m.group(1))}{m.group(2)}"),
    # ordinal number: "15. yüzyıl", "3. kez" (followed by lowercase letters: not end of sentence)
    (re.compile(r"(?<![\w.,])(\d{1,9})\.(?=[ \t]+[a-zçğıöşü])"), lambda m: say_ordinal(int(m.group(1)))),
    # street and floor names are written with a capital: "3. Cadde"
    (re.compile(r"(?<![\w.,])(\d{1,9})\.(?=[ \t]+(?:Cadde|Sokak|Sokağı|Bulvarı?|Kat\b|Blok\b|Etap\b|Cad\.|Sok\.))"),
     lambda m: say_ordinal(int(m.group(1)))),
    # bare number
    (re.compile(r"(?<![\w.,])(" + _NUM + r")(?![\w])"), lambda m: _number(m.group(1))),
]


# Links and file names are left as written: a number read out inside them breaks the address or the name.
_KEEP = re.compile(r"((?:https?://|www\.)\S+|[^\s()\[\]\"']*\.(?:pdf|txt|md|docx?|xlsx?|pptx?|csv|json|zip|png|jpe?g|gif|"
                   r"mp[34]|wav|exe|py|html?|log)\b)", re.I)


def normalize(text: str) -> str:
    parts = _KEEP.split(text)  # the odd ones are what is kept
    for i in range(0, len(parts), 2):
        for rx, fn in _PATTERNS:
            parts[i] = rx.sub(fn, parts[i])
    return re.sub(r"[ \t]+", " ", "".join(parts))
