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

In full access (yolo) nobody has to have ordered it: the user chose the mode that asks nothing, so a send goes on, in their
chat, its tasks and its helpers alike (`full_access`). Only sending, and only while no limit of theirs stands.
"""

from __future__ import annotations

import re
import threading
import time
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
_LIFTED = re.compile(r"\b(sormadan (gönder|yolla|paylaş)(?!m[ae])\w*|sormana gerek yok|artık sorma|sorma artık|(don'?t|no need to) ask|"
                     r"without asking( me)? (again|any ?more)|stop asking)\b", re.I)
# The same said about writing to someone: "bana sormadan kimseye yazma"
_NO_WRITING = re.compile(r"\b(yaz|at|ilet)m[ae](y[ıi]n)?\b", re.I)
# "Not this one, or not yet": holds until they order a send, or for as long as _HOLDS_FOR. "Bana mesaj atma" is about reports to them
_NOT_YET = re.compile(
    r"(?<!bana )\b(gönder|yolla|(mesaj|e-?mail|mail|e-?posta) at)m[ae](y[ıi]n|den( önce)?|dan( önce)?)?\b(?! (özelli|tuş|buton|düğme|iş|hata|kısm|yer))|"
    r"\bönce (bana )?(sor|göster)\b|\b(don'?t|do not|never) (\w+ )?(send|message|e-?mail|mail|reply|text|dm|write to)\b(?! (me|files?)\b)|"
    r"\b(ask|show) (it to )?me (it )?(first|before)\b|\bbefore (you )?send|\bwait (for me|until|before)\b|\bbeni bekle\b|"
    r"\bwithout sending\b|\blet me (just )?(see|check|read|review|look|approve)\b|\bi('ll| will) send\b|"
    r"\bben (gönder(ir|ece)|yolla(r|yaca))\w*|\b(bakayım|okuyayım|göreyim|kontrol edeyim)\b|"
    r"\bdraft\b|\btasla[kğ]\w*|\b(mesaj|mail|e-?posta|cevap|yanıt)\w* hazırla(?!d)\w*", re.I)
_SENDS_DRAFT = re.compile(r"\bsend (\w+ )?(the|that|this|my) draft\b|\btasla[kğ]\w*\b[^.!?;]{0,30}\b(gönder|yolla)(?!m[ae])\w*", re.I)
_TO_ME = re.compile(r"\bsend (\w+ )?(to )?me\b|\bbana\b[^.!?;]{0,60}?\b(gönder|yolla|at)\w*", re.I)
_NO_QUESTION = re.compile(r"\b(don'?t|no need to) ask( me)?( (first|before( you send( \w+)?)?))?\b", re.I)  # takes the wait back
# The main chat never ends: "write it but don't send it" of last week is not about what is written today
_HOLDS_FOR = 12 * 3600
# A send that moves money: by the button ("Send payment", "Send $50"), or by where a plain "Send" is
_MONEY = re.compile(r"payment|money|(?<!\w)para(?!\w)|ücret|bakiye|[$€£₺₿]|\d\s*(tl|try)\b|\b(usd|eur|btc|eth|usdt|usdc|bitcoin|ethereum)\b|"
                    r"\d(usd|eur|btc|eth)\b|transfer|crypto|kripto", re.I)
_MONEY_PLACE = re.compile(
    r"\b(payments?|pay|money|transfers?|bank(ing|ası|acılık)?|banka\w*|\w+bank|wallets?|cüzdan\w*|ödeme\w*|havale|eft|iban|crypto|kripto|bitcoin|btc|"
    r"ethereum|paypal|venmo|zelle|cash ?app|revolut|western ?union|moneygram|papara|ininal|stripe|metamask|binance|coinbase|phantom|ledger live)\b|"
    r"\bwise(\.com| [-–|])|[-–|] wise$|[$€£₺₿]\s?\d", re.I)
_SEND_WORD = re.compile(r"(?<!\w)(gönder|send)\w*", re.I)
_RULE_SENDS = re.compile(
    r"\b(gönder|yolla|mesaj|mail|e-?mail|e-?posta|ilet(?!işim)|send|(?<!commit )(?<!error )messag|dm\b|write to|repl(y|ies)|"
    r"text (me|him|her|them|someone|somebody|anyone|anybody|people|my)\b)|(\b(kimseye|birine|ona|onlara)|'[yn]?[ae]) yazma", re.I)
_USER_BLOCK = re.compile(r"<user_message>\n(.*?)\n</user_message>", re.S)
_POLITE = re.compile(r"\bm[ıi]s[ıi]n\b|\b(can|could|would|will) you\b", re.I)
# The word naming a button or a feature ("the send button", "Gönder tuşu") orders nothing, unless the button is to be pressed
_NAMES = re.compile(
    r"(?P<press>\b(press|click|hit|tap)( on)? )?(\b(the|a|an) )?['\"]?\b(gönder|yolla|paylaş|yayınla|send|publish|post|share)\b['\"]?"
    r" (button|key|icon|menu|option|function|feature|tuş|buton|düğme|simge|ikon|menü|özelli|seçene)\w*(?P<then> (bas|tıkla)\w*)?", re.I)
_PASTED = re.compile(r"<pasted_content>.*?(</pasted_content>|\Z)", re.S)


def _plain(words: str) -> str:
    """Without what was pasted, on one line, with the apostrophe a phone writes made the plain one."""
    return " ".join(_PASTED.sub(" ", words or "").replace("İ", "i").replace("’", "'").split())


def ordered(words: str, category: str) -> bool:
    """Do these words order it?"""
    rx = _ORDER.get(category)
    text = _plain(words)
    text = _NAMES.sub(lambda m: m[0] if m["press"] or m["then"] else " ", text)
    if rx is None or not text or not rx.search(text) or _HOLDS.search(text):
        return False
    return "?" not in text or bool(_POLITE.search(text))


def held_back(earlier: list[str], category: str) -> bool:
    """Did the user say earlier in this chat that such a step waits for them, and not take it back since? The order in the
    last message is then no answer to that: they set the limit because they want to see each one."""
    verbs = {"send": r"gönder|yolla|mesaj|message|mail|e-?mail|send|(yaz|at|ilet)m[ae]", "publish": r"paylaş|yayınla|tweet|post|share|publish"}.get(category)
    if verbs is None:
        return False
    for words in reversed(earlier):
        text = _plain(words)
        for part in reversed(re.split(r"(?<=[.!?;])\s+", text)):
            if _LIFTED.search(part):
                return False
            if _LASTING.search(part) and (_HOLDS.search(part) or _NO_WRITING.search(part)) and re.search(rf"\b({verbs})", part, re.I):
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


def _orders_send(words: str) -> bool:
    """Do these words order a send to someone else? "Send me a summary" is about something for the user."""
    return ordered(_TO_ME.sub(" ", _plain(words)), "send")


def _not_yet(words: list[tuple[str, float]]) -> bool:
    """Is the last thing the user said about sending that it waits ("yaz ama gönderme")? words: with when each was written, 0
    where that isn't known: then it was at the latest when the next one was."""
    later = 0.0
    for w, at in reversed(words):
        later = at or later
        if later and time.time() - later > _HOLDS_FOR:
            return False
        text = _plain(w)
        if _SENDS_DRAFT.search(text) and not _NOT_YET.search(_SENDS_DRAFT.sub(" ", text)):
            return False
        if _NOT_YET.search(_NO_QUESTION.sub(" ", text)):
            return True
        if _LIFTED.search(text) or _orders_send(w):
            return False
    return False


def limits_in(words: str) -> str:
    """The sentences that set a lasting limit on sending or publishing, for a summary that has no room for the rest."""
    parts = re.split(r"(?<=[.!?;])\s+", _plain(words))
    return " ".join(p[:300] for p in parts if held_back([p], "send") or held_back([p], "publish"))


def _said(m: Any) -> list[tuple[str, float]]:
    """What the user wrote in this message, or what a summary kept of it, one by one. In a summary pasted text isn't marked, so
    nothing there takes a limit back; what another chat's model wrote is left out."""
    from alice.agent import BRIEF_MARK, EARLIER_HEAD, answered, is_summary, user_words

    if not isinstance(m, dict) or m.get("_from") in ("brief", "chat"):
        return []
    if answer := answered(m):
        return [(answer, 0.0)]
    if m.get("role") != "user":
        return []
    if m.get("_from") == "mixed":
        return [(str(m.get("_own") or ""), float(m.get("_sent_at") or 0))]
    content = m.get("content")
    if is_summary(content):
        if EARLIER_HEAD not in str(content):
            return []
        kept = str(content).split(EARLIER_HEAD, 1)[1].split("\n## ", 1)[0].strip().removeprefix("- ")
        return [(_LIFTED.sub(" ", k), float(m.get("_asked_at") or 0)) for k in kept.split("\n- ")
                if k.strip() and not k.startswith(BRIEF_MARK)]
    return [(w, float(m.get("_sent_at") or 0)) for w in user_words([m], 1)]


def _unread(agent: Any) -> list[tuple[str, float]]:
    """What the user wrote while the turn works and it has not read yet: a "don't send it" that came a moment ago."""
    from alice.voice.live import LiveUI

    if isinstance(getattr(agent, "ui", None), LiveUI):
        raise LookupError("a voice conversation: what was just said is not in the chat yet")
    waiting = getattr(agent, "_user_waiting", None)
    words = list(waiting()) if callable(waiting) else []
    words += [str(q.answer) for q in list(getattr(agent, "open_questions", None) or []) if q.done.is_set() and q.answer]
    words += list(getattr(agent, "fresh_answers", None) or [])
    return [(w, time.time()) for w in words]


def _chat_said(agent: Any) -> list[tuple[str, float]]:
    unread = _unread(agent)  # first: one that is read meanwhile is then seen twice, not missed
    return [w for m in list(agent.messages) for w in _said(m)] + unread


def _task_said(messages: list[Any], alone: bool) -> list[tuple[str, float]]:
    """What the user wrote in a task's own chat. Its brief and what the other chat sends were written by a model (`_from`).
    alone: the chat it came from is gone, so the user's words that were put beside the brief, or copied with a fork, count."""
    from alice.agent import is_summary
    from alice.app.server import FOCUS_NOTE

    msgs = [m for m in messages if isinstance(m, dict) and m.get("role") in ("user", "tool")]
    brief = next((i for i, m in enumerate(msgs) if m.get("_from") == "brief"), -1)
    if alone and any(is_summary(m.get("content")) for m in msgs):
        raise LookupError("the user's words beside the brief are not in the summary")
    out: list[tuple[str, float]] = []
    for i, m in enumerate(msgs):
        content = m.get("content")
        if isinstance(content, list):
            content = next((p.get("text", "") for p in content if isinstance(p, dict) and p.get("type") == "text"), "")
        if alone and m.get("role") == "user":
            out += [(w, float(m.get("_sent_at") or 0)) for w in _USER_BLOCK.findall(str(content))]
        if FOCUS_NOTE in str(content) and m.get("_from") != "mixed":
            continue
        if i > brief or alone:  # before the brief: a fork's copy of what is read in the other chat itself
            out += _said(m)
    return out


def _task(state: dict[str, Any]) -> dict[str, Any]:
    """What is kept of this chat as a task: it is one also where it was opened without its link."""
    from alice import session

    sid = str(state.get("session_id") or "")
    task = (session.load_meta().get(sid) or {}).get("task") if sid else None
    return task if isinstance(task, dict) and task.get("parent") != sid else {}


def _all_words(state: dict[str, Any]) -> list[list[tuple[str, float]]]:
    """What the user wrote, by chat: the one this work belongs to first and, for a task, the one that started it. Apart from
    each other, so that nothing in a task takes back a limit set in the chat it came from."""
    agent = state["agent"]
    parent = str(state.get("report_to") or _task(state).get("parent") or "")
    if not parent:
        return [_chat_said(agent)]
    app = getattr(state.get("sessions"), "app", None)
    live = app.find_chat(parent) if app is not None else None
    above: list[tuple[str, float]] | None = None
    if live is not None:
        above = _chat_said(live.agent)
    else:
        from alice import session

        try:
            saved = session.load(parent)
        except OSError:  # can't be opened now: as if there were none, so only what stands here counts
            saved = None
        if saved:
            above = [w for m in saved[1] for w in _said(m)]
    unread = _unread(agent)
    own = _task_said(list(agent.messages), alone=above is None) + unread
    return [own] if above is None else [own, above]


def _only_sends(action: Any, place: str) -> bool:
    """Nothing but a message goes out with it: no other word on the button, and no money, there or in the window it is in."""
    from alice.safety.gate import irreversible_category

    if action is None or not action.keys and not f"{action.context}{place}".strip():
        return False  # a bare "Send" in a window nobody can name may be a wallet's
    if _MONEY_PLACE.search(f"{action.context} \n {place}"):
        return False
    if action.keys:  # Enter in the field of a message
        return True
    rest = _SEND_WORD.sub(" ", action.label)
    return not irreversible_category(rest) and not _MONEY.search(rest)


def full_access(ctx: Any, verdict: Any, place: str = "") -> bool:
    """Is this a send in full access, with no limit of the user's against it? The mode is the one the agent at work has now: a
    task's or a helper's own, never above its chat's. place: the title or the address of where it happens."""
    if getattr(verdict, "tier", 0) != 1 or getattr(verdict, "category", "") != "send":
        return False
    try:
        if ctx.state["agent"].permissions.mode != "yolo" or not _only_sends(verdict.action, place):
            return False
        from alice import standing

        if standing.limits(_RULE_SENDS):
            return False
        from alice.modes.policy import PARENT_KEY

        root = ctx.state.get(PARENT_KEY)
        root = root if isinstance(root, dict) else ctx.state  # a helper's own messages were written by a model
        said = _all_words(root)
        if (root.get("proposed") or _task(root).get("proposed")) and not any(_orders_send(w) for w, _at in said[0]):
            return False  # ALICE's own proposal, accepted with a button: that was no yes to a send (ACCEPTED_NOTE)
        return not any(held_back([w for w, _at in words], "send") or _not_yet(words) for words in said)
    except Exception:  # noqa: BLE001 - when in doubt the user is asked
        return False


def may_pass(ctx: Any, verdict: Any, place: str = "") -> str:
    """Why this step goes on without the pill, "" when the user is asked."""
    if full_access(ctx, verdict, place):
        return "full access"
    mode = getattr(getattr((getattr(ctx, "state", None) or {}).get("agent"), "permissions", None), "mode", "")
    if mode == "yolo" and getattr(verdict, "category", "") == "send" and not _orders_send(last_words(ctx)):
        return ""  # it was held back just now, and "send me a summary" doesn't take that back
    return "the user asked for it themselves" if by_the_user(ctx, verdict) else ""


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


def must_pass(ctx: Any, verdict: Any, where: str = "", place: str = "") -> None:
    """Every way of clicking and typing goes through here: a step that needs the user's yes gets it, or is not done and
    the ToolError says so. One place, because a tool that forgot to ask was a way round the question for the others.
    where: for the action log. place: what else is known of where it happens, for the question alone."""
    from alice.safety.gate import confirm, context_asker, stopped_text
    from alice.tools.base import ToolError

    if verdict.needs_confirmation and not may_pass(ctx, verdict, f"{where} \n {place}"):
        answer = confirm(verdict, context_asker(ctx))
        if not answer.confirmed:
            raise ToolError(stopped_text(verdict, answer))
    note_send(verdict, where)
