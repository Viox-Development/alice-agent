"""What a live model says about its own doing, held against what was done.

A live model talks as easily as it acts. On the user's PC it answered five requests in a row with a sentence ("açıyorum",
"yaptım") and no tool call, and nothing happened. It also ended a game after a few moves although it had been told to play
until "dur". Asking another model to judge its answers took up to 25 s with the turn still open, and changed nothing the
user saw. These rules are read from the words at once:

- `says_it_acts`: the answer tells of something done or being done. Without any step behind it, it goes back to the model
  before the user sees it (`nothing_done`); if it does no better, the user is told the truth (`honest`).
- `failed`: a step's result says that it didn't work. "Yaptım" on top of that goes back once as well.
- `loose_ends`: every step worked, but was that all they asked for? "Yaptım" after the first of three steps was the lie that
  the rules above let through. What the steps were about is held against the words of the request, and what no step has
  touched goes back once to be looked for on the screen (`look_over`). It costs nothing where the steps cover the request.
- `says_it_did_not`: "yapamadım" on top of steps that worked goes back once as well (`look_again`): it was often there.
- `until_stop`: "ben dur diyene kadar devam et". The turn doesn't end on a sentence then (alice/agent.py).
"""

from __future__ import annotations

import re

from alice.modes.interject import _QUESTION, _words

# Turkish: the first person of the past and of the present, "-ildi", and "-ecek". Many of these say nothing of an action.
_DID = re.compile(r"\b\w{1,}?[dt][ıiuü]m\b|\b(oldu|tamamland[ıi]|bitti|[çc]izildi|a[çc][ıi]ld[ıi]|se[çc]ildi|kapand[ıi]|ba[şs]lad[ıi]|"
                  r"t[ıi]kland[ıi]|kaydedildi|g[öo]nderildi|yaz[ıi]ld[ıi]|haz[ıi]r)\b", re.I)
_DOES = re.compile(r"\b\w{1,}?[ıiuü]yorum\b|\b\w{2,}(aca[ğg][ıi]m|ece[ğg]im|[ıi]cam|[iı]cem|uca[mğ]\w*)\b", re.I)
_NO_DEED = re.compile(
    r"^(anla\w*|g[öo]r\w*|duy\w*|bil\w*|bekl\w*|dinl\w*|d[üu][şs][üu]n\w*|iste\w*|san\w*|sev\w*|be[ğg]en\w*|umu\w*|hat[ıi]rl\w*|fark\w*|"
    r"tan[ıi]\w*|inan\w*|merak\w*|[öo]zle\w*|[öo][ğg]ren\w*|di(yor|ye)\w*|dedi\w*|s[öo]yl\w*|konu[şs]\w*|kal\w*|yard[ıi]m|ad[ıi]m|kad[ıi]m|bur\w*|"
    r"et(tim|iyorum)|ediyorum|ol(du|uyor)\w*|"  # "teşekkür ederim", "rica ediyorum": with a noun that says what (below)
    r"\w*(m[ıiuü]yorum|mad[ıi]m|medim|emem|amam|amayaca\w*|emeyece\w*|mayaca\w*|meyece\w*))$", re.I)
_WITH_NOUN = re.compile(r"\b(devam|kay[ıi]t|tercih|hareket|kontrol|iptal|test|not|teslim|y[üu]kle\w*) (ettim|ediyorum|edece[ğg]im)\b", re.I)
_EN = re.compile(r"\b(i'?ve|i have|i|it'?s|it is|now|just)\s+(\w+\s)?(\w+ed|did|done|drew|drawn|chose|chosen|wrote|written|made|put|set|opened|opening|"
                 r"clicking|pressing|playing|drawing|selecting|typing|closing|starting|going to)\b|\bdone\b|^(ok(ay)?[,.]? )?(opening|clicking|pressing|playing|drawing|selecting|typing|closing|starting)\b|\bi'?ll\s+(?!be\b)\w+|\blet me\b", re.I)
_NO_DEED_EN = re.compile(r"\bi (liked|loved|wanted|needed|noticed|heard|understood|guessed|assumed|believed|hoped)\b", re.I)

# What the user asks for when they ask for something to be done
_ORDER = re.compile(
    r"\b(a[çc]|kapat|t[ıi]kla|bas|yaz|[çc]iz|se[çc]|git|gir|ge[çc]|oyna|oynat|ba[şs]la|ba[şs]lat|durdur|kayd[ıi]r|sil|kaydet|g[öo]nder|[çc]al|bul|ara|getir|"
    r"yap|devam et|de[ğg]i[şs]tir|indir|kur|koy|ta[şs][ıi]|s[üu]r[üu]kle|b[üu]y[üu]t|k[üu][çc][üu]lt|k[ıi]s|y[üu]kselt|al|boya|ekle|temizle|yenile|"
    r"be[ğg]en|g[öo]ster|kapa|payla[şs]|izlet|dinlet|atla|ilerlet|kopyala|yap[ıi][şs]t[ıi]r|kes|d[öo]nd[üu]r|uygula|[çc]ek|abone ol|"
    r"open|close|click|press|tap|play|pause|draw|type|write|select|choose|pick|go to|start|scroll|move|drag|delete|save|send|find|search|make|put|turn)"
    r"(ar m[ıi]s[ıi]n|er misin|[ıi]r m[ıi]s[ıi]n|ur musun|[üu]r m[üu]s[üu]n|sana|sene|abilir misin|ebilir misin|[ıiuü]n|y[ıiuü]n)?\b", re.I)

_FAILED = re.compile(r"^ERROR\b|NOT DONE|NOT CONFIRMED|NOT RUN|NOT TYPED|the goal was NOT done|nothing was (clicked|sent|done)|REFUSED|SKIPPED|mode_refusal|"
                     r"approval needed|^not run\b|\(unverified\)|\(failed\)|did not finish|no new window appeared|safety gate")

NOTHING_DONE = ("[A note, not the user: you said \"{said}\", but you called no tool, so nothing happened on their computer. If they asked "
                "for something to be done, do it now: answer with the tool call and no words. If they didn't, give your answer again.]")
IT_FAILED = ("[A note, not the user: you said \"{said}\", but the last step's result says: {result}\nLook at the newest picture, it decides. "
             "If it shows what they asked for, it is done: say so, and don't do it again. If it isn't there, do it another way now, with a "
             "tool call and no words. If it can't be done, say so plainly.]")
LOOK_OVER = ("[A note, not the user: you said \"{said}\". They asked: \"{asked}\". {left}Hold the newest picture against their words, part by "
             "part. If anything they asked for is not there yet, it is not done: take the next step now, a tool call and no words. If all of it "
             "is there, say so again in one short sentence. If a part of it can't be done, say which.]")
LOOK_AGAIN = ("[A note, not the user: you said \"{said}\", but your steps worked, as far as can be told; the last one: {result}\nThey asked: \"{asked}\". "
              "Look at the newest picture again. If what they asked for is there, it is done: say so in one short sentence and do nothing more. If "
              "only a part is missing, take the step for it now, a tool call and no words. If it really can't be done, say what is in the way.]")
GO_ON = ("[A note, not the user: they said \"{words}\" and have not said stop, so this is not over. Take the next step now: a tool call, no "
         "words, several moves in it if you can. Never ask whether to go on. Only if it can't go on at all, say in one sentence why.]")


def _short(text: str, n: int) -> str:
    text = " ".join(text.split())
    return text if len(text) <= n else text[:n - 1] + "…"


_LIKE = re.compile(r"\bbe[ğg]en(i[rl]\w*|di\w*|iyor\w*|ece\w*)?\b", re.I)


def says_it_acts(text: str, asked: str = "") -> bool:
    """"Tıkladım", "Hemen açıyorum", "Done": does this answer tell of something being done on the computer? `asked`: the user's
    words. "Beğendim" is an opinion, unless they said "videoyu beğen"."""
    text = " ".join((text or "").split())
    if not text or text.endswith("?"):
        return False
    if asked and _LIKE.search(text) and _LIKE.search(asked) and order(asked):
        return True
    if _WITH_NOUN.search(text) or (_EN.search(text) and not _NO_DEED_EN.search(text)):
        return True
    return any(not _NO_DEED.match(m.group(0)) for rx in (_DID, _DOES) for m in rx.finditer(text))


# "Açamadım", "olmadı", "I couldn't": not "anlamadım" or "bulamıyorum, hangisi?", which tell of no deed
_DID_NOT = re.compile(r"\b\w{2,}[ae]m[ae]d[ıi]m\b|\b\w{2,}[ae]m[ıi]yorum\b|\b(ol|[çc]al[ıi][şs]|a[çc][ıi]l|kaydedil|de[ğg]i[şs])m[ae]d[ıi]\b|\bba[şs]ar[ıi]s[ıi]z\b|"
                      r"\bi (could ?n'?t|could not|was(n'?t| not) able|failed)\b|\b(did ?n'?t|did not) (work|open|change|save)\b", re.I)
_NOT_ABOUT_IT = re.compile(r"\b(anla|duy|g[öo]r|bil|bul|oku|hat[ıi]rla|emin ol|understand|hear|see|find|read)\w*[ae]m[ae]d[ıi]m\b|"
                           r"\b(anla|duy|g[öo]r|bul|oku|hat[ıi]rla)\w*[ae]m[ıi]yorum\b|\bi (could ?n'?t|could not) (understand|hear|see|find|read)\b", re.I)


def says_it_did_not(text: str) -> bool:
    """Does this answer say that what was asked for did not work, and nothing more? One that says what is in the way
    ("olmadı: bağlantı kurulamadı") has looked, and is taken at its word."""
    text = " ".join((text or "").split())
    if len(text.split()) > 6 or ":" in text or re.search(r"\b([çc][üu]nk[üu]|because|since)\b", text, re.I):
        return False
    return bool(_DID_NOT.search(text)) and not text.endswith("?") and not _NOT_ABOUT_IT.search(text)


def question(words: str) -> bool:
    said = _words(words)
    return (words or "").rstrip().endswith("?") and not _ORDER.search(said) or bool(_QUESTION.search(said)) and not _ORDER.search(said)


def order(words: str) -> bool:
    """Did the user ask for something to be done? (Not whether it was.)"""
    said = _words(words)
    return bool(_ORDER.search(said)) and not re.search(r"\b\w+[dt][ıiuü]n? m[ıiuü]\b|\bne yapt[ıi]n\b|\bdid you\b", said)


def failed(result: str) -> bool:
    """Does a step's result say that it did not do what it was for?"""
    return bool(_FAILED.search(result or ""))


ON_SCREEN = ("reflex", "hands", "sketch", "ui_act")  # steps on what is on the screen; the other tools do a whole thing by themselves


def loose_ends(asked: str, steps: list[tuple[str, str, str]], left: str = "") -> str:
    """What of the request no step of the turn was about, "" when the steps cover it. `steps`: the tool of each, the words it was
    given, and the first line of what came of it. `left`: what the model itself said was still to come after its last step."""
    from alice.reflex.target import _KINDS, same_word, tokens
    from alice.tools.pointed import meant_words

    if left.strip(" .-"):
        return " ".join(left.split())[:200]
    if not steps:
        return ""
    touched = {t for step in steps for t in tokens(" ".join(step))}
    wanted = [w for w in dict.fromkeys([*meant_words(asked), *(t for t in tokens(asked) if t.isdigit())])
              if not _ORDER.fullmatch(w) and not any(rx.match(w) for _kind, rx in _KINDS)]
    open_ = [w for w in wanted if not any(same_word(w, t) or same_word(t, w) for t in touched)]
    if open_ and any(name in ON_SCREEN for name, _given, _came in steps):
        return ", ".join(open_[:8])
    verbs = {v for m in _ORDER.finditer(_words(asked)) for v in tokens(m.group(1))} - touched  # ("Kaydet'e bas": one of them is a name)
    return _short(asked, 200) if len(verbs) > len(steps) else ""


def look_over(said: str, asked: str, left: str) -> str:
    return LOOK_OVER.format(said=_short(said, 160), asked=_short(asked, 400),
                            left=f"None of your steps was about this yet, as far as can be told: {_short(left, 200)}. " if left else "")


def look_again(said: str, asked: str, result: str) -> str:
    return LOOK_AGAIN.format(said=_short(said, 160), asked=_short(asked, 400), result=_short(result, 300))


def nothing_done(said: str) -> str:
    return NOTHING_DONE.format(said=_short(said, 160))


def honest() -> str:
    """Instead of a second "yaptım" with nothing behind it."""
    from alice.i18n import _

    return _("I couldn't do that: I haven't touched anything on the screen. Tell me once more what to do?")


def it_failed(said: str, result: str) -> str:
    return IT_FAILED.format(said=_short(said, 160), result=_short(result, 400))


# ------------------------------------------------------------------ "until I say stop"
_UNTIL = re.compile(
    r"\b(dur\w* (di|de)\w* (kadar|dek)|dur (de|di)me\w*|durdur\w*a (kadar|dek)|(hi[çc] )?durma(dan)?|aral[ıi]ks[ıi]z|sonsuza (kadar|dek)|s[üu]rekli\w*|"
    r"ben (di|de)\w* kadar|(until|till|til) i (say|tell|stop)\w*|(don'?t|do not|never) stop|non ?stop|keep (going|playing|doing|drawing|clicking)|"
    r"without stopping)\b", re.I)
_ALSO_SAID = re.compile(r"(s[üu]rekli|aral[ıi]ks[ıi]z|durmadan)", re.I)  # "bilgisayarım sürekli donuyor" asks for nothing
_RESUMES = re.compile(r"\b(devam|niye dur\w*|neden dur\w*|dur ?m[ae]\w*|continue|go on|carry on|why did you stop|keep going)\b", re.I)
# A sentence that says it goes on, or asks whether it should: never the end of such a job
_ON = re.compile(r"\b(devam|s[üu]rd[üu]r\w*|s[ıi]rada|s[ıi]radaki|[şs]imdi|ba[şs]ka|isterse\w*|istersen|continu\w*|going on|keep\w*|next|more|let me know)\b", re.I)


def until_stop(words: str) -> bool:
    """"Ben dur diyene kadar devam et", "hiç durma", "until I say stop"."""
    m = _UNTIL.search(_words(words))
    return m is not None and (not _ALSO_SAID.match(m.group(0)) or order(words))


def resumes(words: str) -> bool:
    """"Devam et", "niye durdun": the job of before, on the same terms."""
    said = _words(words)
    return bool(_RESUMES.search(said)) and len(said.split()) <= 6


def with_more(job: str, words: str) -> str:
    """The job as it is now: "bırak onu, Paint'i aç" or "daha hızlı oyna" said into it counts from then on."""
    words = " ".join(words.split())
    return f"{job[:150]} / {words[:120]}" if order(words) else job


def goes_on(text: str) -> bool:
    """An answer in a job that lasts until "dur" which is no reason to end it."""
    text = (text or "").strip()
    return not text or text.endswith("?") or bool(_ON.search(text)) or says_it_acts(text)


def go_on(words: str) -> str:
    return GO_ON.format(words=_short(words, 300))
