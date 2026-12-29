"""Did the user themselves ask for this very step? Then the pill in front of it asks what they have just said (#1379).

"Gönder" pressed after "write it and send it" is their own decision; stopping there taught people to press Now without
reading, which is worse than no question. It counts only when all of this is so, and in every other case the gate asks:

- the words are the user's own last message, put there by the app: not a brief written by a model, not a result, not a
  watch, not a pasted text, not what a page says;
- they say it as an order, in a plain form ("gönder", "send it"), and nothing in them holds it back ("gönderme", "don't",
  "önce bana göster", "taslak");
- no earlier message of theirs in this chat set a limit that still stands ("never send without asking me");
- it is about sending or publishing. Paying, deleting, agreeing to terms, quitting and passwords always ask;
- once: a second send in the same turn is another one.
"""

from __future__ import annotations

import re
import threading
from typing import Any

# Sends the gate let through on this thread, until whoever saw the step succeed takes them for the action log. Tools run
# on their caller's thread, so another chat's step is never among them.
_made = threading.local()
# "Share" and "Paylaş" open a dialog; nothing has gone to anyone yet
_ONLY_OPENS = re.compile(r"(?<![\w])(share|paylaş)", re.I)

_ORDER = {
    "send": re.compile(r"\b(gönder(ir misin|ebilir misin|iver|in|elim)?|yolla(r mısın|yabilir misin|yıver)?|"
                       r"(mesaj|mail|e-?posta) at(ar mısın|abilir misin|ıver)?|send|"
                       r"enter['’]?(a|e)? bas(ar mısın|ıver)?|enter['’]?la|(press|hit) enter)\b", re.I),
    "publish": re.compile(r"\b(paylaş(ır mısın|abilir misin|ıver)?|yayınla(r mısın|yabilir misin|yıver)?|tweetle|publish|"
                          r"post (it|this|that)|share (it|this|that))\b", re.I),
}
# Anything that holds the order back, or makes it no order at all
_HOLDS = re.compile(
    r"\b(gönder|yolla|paylaş|yayınla|tweetle|at|bas)m[ae]\w*|\b(sakın|değil|hayır|dur|bekle|taslak|taslağ\w*|hazırla\w*|eğer|deme|"
    r"önce (bana|bi|bir|sor|göster|bak)|bana (sor|göster)|onay\w*|haber ver\w*|"
    r"çalışm[ıi]yor\w*|çalışmadı\w*|bozuk|bozuldu|broken|doesn'?t work|isn'?t working|stopped working|"
    r"do not|don'?t|not|never|without|wait|draft|ask me|show me|before|unless|if|until|let me|"
    r"nerede|nasıl|neden|niye|ne zaman|where|how|why|what|which|when|did|does)\b", re.I)
# A limit for more than the message it stands in: "never send without asking me", "ben bakmadan gönderme"
_LASTING = re.compile(
    r"\b(asla|hiç(bir\w*)?|bundan sonra|her zaman|bana sormadan|bana göstermeden|ben (\w+ )?\w+m[ae]dan|onaylamadan|never|always|"
    r"from now on|without (asking|showing|my|me)|until I|before I|unless I)\b", re.I)
_LIFTED = re.compile(r"\b(sormadan (gönder|yolla|paylaş)\w*|sormana gerek yok|artık sorma|sorma artık|(don'?t|no need to) ask|"
                     r"without asking( me)? (again|any ?more)|stop asking)\b", re.I)
_POLITE = re.compile(r"\bm[ıi]s[ıi]n\b|\b(can|could|would|will) you\b", re.I)
# The word naming a button or a feature ("the send button", "Gönder tuşu") orders nothing, unless the button is to be pressed
_NAMES = re.compile(
    r"(?P<press>\b(press|click|hit|tap)( on)? )?(\b(the|a|an) )?['\"]?\b(gönder|yolla|paylaş|yayınla|send|publish|post|share)\b['\"]?"
    r" (button|key|icon|menu|option|function|feature|tuş|buton|düğme|simge|ikon|menü|özelli|seçene)\w*(?P<then> (bas|tıkla)\w*)?", re.I)
_PASTED = re.compile(r"<pasted_content>.*?(</pasted_content>|\Z)", re.S)


def ordered(words: str, category: str) -> bool:
    """Do these words order it?"""
    rx = _ORDER.get(category)
    text = " ".join(_PASTED.sub(" ", words or "").replace("İ", "i").split())
    text = _NAMES.sub(lambda m: m[0] if m["press"] or m["then"] else " ", text)
    if rx is None or not text or not rx.search(text) or _HOLDS.search(text):
        return False
    return "?" not in text or bool(_POLITE.search(text))


def held_back(earlier: list[str], category: str) -> bool:
    """Did the user say earlier in this chat that such a step waits for them, and not take it back since? The order in the
    last message is then no answer to that: they set the limit because they want to see each one."""
    verbs = {"send": r"gönder|yolla|mesaj|mail|send", "publish": r"paylaş|yayınla|tweet|post|share|publish"}.get(category)
    if verbs is None:
        return False
    for words in reversed(earlier):
        text = " ".join(_PASTED.sub(" ", words or "").replace("İ", "i").split())
        for part in reversed(re.split(r"(?<=[.!?;])\s+", text)):
            if _LIFTED.search(part):
                return False
            if _LASTING.search(part) and _HOLDS.search(part) and re.search(rf"\b({verbs})", part, re.I):
                return True
    return False


def _earlier(messages: list[dict[str, Any]]) -> list[str]:
    """What the user wrote before the last message, also what is only left in a summary. Pasted text isn't marked there, so
    nothing in it takes a limit back: at worst the user is asked once more."""
    from alice.agent import EARLIER_HEAD, is_summary, user_words

    kept = [str(m.get("content")).split(EARLIER_HEAD, 1)[1].split("\n## ", 1)[0] for m in messages
            if m.get("role") == "user" and is_summary(m.get("content")) and EARLIER_HEAD in str(m.get("content"))]
    return [_LIFTED.sub(" ", k) for k in kept] + user_words(messages, 200)[:-1]


def last_words(ctx: Any) -> str:
    """The user's own message that this turn answers, "" when there is none: a task's brief, a subagent, a scheduled run,
    a turn that a result began. Those have nobody's order in them, whatever they say."""
    state = getattr(ctx, "state", None)
    if not isinstance(state, dict) or state.get("report_to") or state.get("place") == "task":
        return ""
    agent = state.get("agent")
    msgs = getattr(agent, "messages", None)
    if not isinstance(msgs, list) or getattr(agent, "is_child", True):
        return ""
    from alice.agent import user_words
    from alice.safety.gate import context_asker

    if context_asker(ctx) is None:  # nobody is there: an unattended run's prompt is no word said now
        return ""
    last = next((m for m in reversed(msgs) if isinstance(m, dict) and m.get("role") == "user"
                 and not m.get("_nudge") and not m.get("_image")), {})
    if last.get("_kind"):
        return ""
    words = user_words(msgs, 1)
    return words[-1] if words else ""


def by_the_user(ctx: Any, verdict: Any) -> bool:
    """May this step go without the pill? Uses the order up."""
    if getattr(verdict, "tier", 0) != 1 or getattr(verdict, "category", "") not in _ORDER:
        return False
    try:
        words = last_words(ctx)
        if not ordered(words, verdict.category):
            return False
        if held_back(_earlier(ctx.state["agent"].messages), verdict.category):
            return False
        key = (verdict.category, sum(1 for m in ctx.state["agent"].messages if m.get("role") == "user"), words)
        if ctx.state.get("order_used") == key:
            return False
        ctx.state["order_used"] = key
        return True
    except Exception:  # noqa: BLE001 - when in doubt the user is asked
        return False


def note_send(verdict: Any, where: str = "") -> None:
    """A send button or a sending Enter, as the gate recognised it: which control and where, never what was written."""
    action = getattr(verdict, "action", None)
    category = getattr(verdict, "category", "")
    if action is None or category not in ("send", "publish") or category == "publish" and _ONLY_OPENS.search(action.label):
        return
    what = action.keys or f"'{action.label[:60]}'"
    place = " ".join((where or action.context).split())[:80]
    said = f"{category}: {what}" + (f" in '{action.label[:60]}'" if action.keys and action.label else "") + (
        f" ({place})" if place else "")
    _made.sends = [*getattr(_made, "sends", ()), said]


def take_sends() -> list[str]:
    """What was noted on this thread since the last take."""
    sends, _made.sends = list(getattr(_made, "sends", ())), []
    return sends


def must_pass(ctx: Any, verdict: Any, where: str = "") -> None:
    """Every way of clicking and typing goes through here: a step that needs the user's yes gets it, or is not done and
    the ToolError says so. One place, because a tool that forgot to ask was a way round the question for the others."""
    from alice.safety.gate import confirm, context_asker, stopped_text
    from alice.tools.base import ToolError

    if verdict.needs_confirmation and not by_the_user(ctx, verdict):
        answer = confirm(verdict, context_asker(ctx))
        if not answer.confirmed:
            raise ToolError(stopped_text(verdict, answer))
    note_send(verdict, where)
