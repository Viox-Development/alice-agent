"""Pre-execution safety gate and the confirmation pill (issue #1379).

Every screen action goes through one check before any OS or browser input is sent. It has to be fast, because it
sits in front of every keystroke and scroll, and strict, because a send, a payment, a delete or a closed window
cannot be taken back:

- Tier 1 (local, no model call, microseconds): observation, scrolling, waiting and Guide output pass; plain text
  typed into a field that is not a password/credential field passes. Always asked: Enter in a field that a message is
  written in (it sends as the button beside it does), quit/close/permanent-delete key
  combinations (Alt+F4, Cmd+Q, Shift+Delete...), anything typed into a credential field, a click on a button whose
  label says it sends, pays, buys, deletes, publishes, uninstalls or quits, and a dangerous shell command.
- Tier 2 (a fast System One risk check): a click that is only ambiguous (an "OK", "Yes", "Share" or "Confirm", or a
  plain button inside a dialog that talks about deleting or paying) asks a scorer how likely it is to be
  irreversible. No scorer, a failing scorer or a likely-irreversible answer asks the user: the gate fails closed.

Two things never reach the pill. What the user has just ordered in their own words (alice/safety/asked.py: sending and
publishing only) goes on, and so does a send in full access that no limit of theirs stands against; a browser's security warning and a money transfer stop here, because they are the user's to do.

A verdict that needs the user goes to the confirmation pill (`confirm`): the action, a countdown, Cancel and Now.
The countdown running out is Cancel, never Allow. Where no one can answer (a voice turn, an unattended run, an
interface without the pill), the answer is Cancel too.
"""

from __future__ import annotations

import logging
import math
import re
import threading
import time
from dataclasses import dataclass
from typing import Any, Callable

log = logging.getLogger("alice.safety.gate")

ALLOW, CONFIRM = "allow", "confirm"
HAND_OFF = "hand_off"  # the category of what no yes in the pill is enough for
CONFIRM_SECONDS = 10.0  # the pill's countdown; when it runs out the action is cancelled
TIER2_THRESHOLD = 0.5  # a Tier 2 risk at or above this asks the user

# Verbs that only look, wait, scroll or draw ALICE's own guidance: they change nothing on the user's computer.
SAFE_VERBS = frozenset({
    "screenshot", "grab_screen", "cursor_position", "wait", "scroll", "move", "hover", "observe", "read", "snapshot",
    "ui_elements", "text", "tabs", "active_window", "query", "downloads",
    "say", "point", "highlight", "circle", "arrow", "label", "clear",
})
TYPE_VERBS = frozenset({"type", "type_text", "set_text", "fill", "type_keys"})
KEY_VERBS = frozenset({"key", "press_key", "press_keys", "hold_key", "hold_keys", "hotkey"})
CLICK_VERBS = frozenset({"click", "double_click", "triple_click", "right_click", "middle_click", "drag", "submit", "press",
                         "tap", "select", "check"})
SHELL_VERBS = frozenset({"run", "run_command", "shell", "exec"})

_KEY_ALIAS = {"control": "ctrl", "cmd": "command", "meta": "command", "super": "win", "windows": "win",
              "option": "alt", "opt": "alt", "del": "delete", "esc": "escape", "return": "enter", "bksp": "backspace"}
# Key combinations that close, quit or permanently delete (compared as sets, so the order does not matter).
QUIT_COMBOS: tuple[tuple[frozenset[str], str], ...] = (
    (frozenset({"alt", "f4"}), "quit"),  # close the window / shut down from the desktop
    (frozenset({"command", "q"}), "quit"),  # quit the app (macOS)
    (frozenset({"command", "alt", "escape"}), "quit"),  # force quit (macOS)
    (frozenset({"ctrl", "q"}), "quit"),  # quit (Linux apps, Firefox)
    (frozenset({"shift", "delete"}), "delete"),  # delete without the recycle bin (Windows)
    (frozenset({"command", "shift", "delete"}), "delete"),  # empty the trash (macOS)
    (frozenset({"command", "alt", "delete"}), "delete"),  # delete at once, skipping the trash (macOS)
    (frozenset({"ctrl", "shift", "delete"}), "delete"),  # clear the browser's history and data
)

# Labels that say the button does something that cannot be undone (only the start of a word is matched, so Turkish
# suffixes match too: "gönder" in "Gönderilsin", "sil" in "Silinsin").
IRREVERSIBLE_RX = re.compile(
    r"(?<![\w])(?:(gönder|send)|(sil\b|sil(?:in|me)|delete|remove|kaldır|erase|wipe|empty trash|çöpü boşalt|boşalt|"
    r"format|uninstall)|(satın|buy|purchase|öde\b|ödeme|pay\b|pay now|place order|sipariş|order|checkout|"
    r"transfer|bağış|donate)|(yayınla|publish|post\b|paylaş|share|tweet)|(kabul|accept|agree|onayla|confirm|abone|"
    r"subscribe)|(quit|shut ?down|restart|yeniden başlat|log ?out|sign ?out|oturumu kapat|çıkış yap))",
    re.I)
# The same words where they name a thing or tell what was done, and order nothing: "Gönderilenler", "Order history", "Deleted
# items", "Transfer hızı". A question before each of them taught people to press Now without reading.
_NAMES_A_THING = re.compile(
    r"gönder(?:i(?:l(?:en|di|m[iı]ş)\w*|ler\w*|m\w*|ci\w*)?|en\w*|ece\w*|di\w*|m[iı]ş\w*)|sen(?:der|ding|ds)\w*|"
    r"silin(?:en|di|m[iı]ş)\w*|deleted|removed|kaldırıl(?:an|dı|mış)\w*|erased|wiped|boşaltıl(?:an|dı|mış)\w*|formatt\w+|formatı\w*|uninstalled|"
    r"satın al(?:ın(?:an|dı|mış)|ma |dık)\w*|buyers?|purchase[sd]|ödemeler\w*|orders|ordered|siparişler\w*|siparişim\w*|transferler\w*|"
    r"transfers|transferred|bağış(?:ık|ç|lar\b)\w*|donated|donations?|yayınlan(?:an|dı|mış)\w*|publishe[rd]\w*|paylaşı(?:m|l(?:an|dı|mış))\w*|"
    r"paylaşan\w*|shared|shares|sharing|sharepoint|shareholders?|tweets|tweeted|accepted|acceptab\w+|agreed|agreements?|onaylan(?:an|dı|mış)\w*|confirmed|"
    r"confirmations?|abonelik\w*|aboneler\w*|subscribe[rd]\w*|restarted", re.I)
_OF_IT = (r"(?:geçmiş|ayar|hız|detay|ayrıntı|durum|bilgi|yöntem|seçenek|taki[pb]|numara|tarih|özet|tutar|rapor)\w*|histor(?:y|ies)|settings?|options?|"
          r"preferences|permissions|speed|rate|details|status|info|information|summary|numbers?|tracking|methods?|reports?")
# ...and with what comes behind them: "Sipariş geçmişi", "Order details (3)", "Format painter", "Restart later"
_AND_ITS = {
    "pay": re.compile(rf"\W+(?:{_OF_IT})[\W\d]*$", re.I),
    "publish": re.compile(r"\W+(?:ayar\w*|seçenek\w*|settings|options|preferences|permissions)[\W\d]*$", re.I),
    "delete": re.compile(r"\W+(?:painter|boyacısı|ayar\w*|seçenek\w*|settings|options)[\W\d]*$", re.I),
    "quit": re.compile(r"\W+(?:\w+\W+)?(?:later|daha sonra|sonra)\W*$", re.I),
}
_TWO_WAYS = re.compile(r"sipariş|order|ödeme|transfer|bağış|purchase|checkout|format|share|paylaş|quit|shut ?down|restart|yeniden başlat", re.I)
_CALLS_OFF = re.compile(r"(?<![\w])(?:iptal|cancel|sonlandır|terminate|bitir|end)(?![\w])", re.I)  # "Aboneliği iptal et"
# What a click on puts the caret in, whatever its name says ("Göndereceğiniz mesajı yazın")
FIELD_ROLES = frozenset({"edit", "textbox", "searchbox", "textarea", "textfield", "axtextfield", "axtextarea", "axsearchfield", "entry"})
# Where Enter sends: the field a message is written in, by its name, else by the window it is in
_MESSAGE_FIELD = re.compile(
    r"(?<![\w])(?:mesaj|ileti\b|yanıt|cevap|yorum|istem|prompt|message|reply|comment|chat with|ask (?!before)|write to|talk to|send a|"
    r"sohbet|(?:bir )?şey(?:ler)? sor|soru sor)|göndereceğiniz|(?:'|’)[ae] (?:yaz|sor)\b", re.I)
_LOOKS_FOR = re.compile(r"(?<![\w])(?:ara(?:ma|yın|t)?\b|bul\b|search|find\b|filter|filtre)", re.I)
# Says outright that a message is written there, whatever the name of who gets it: "Message Ara Güler", "Message #search"
_TO_SOMEONE = re.compile(r"^\s*(?i:message|reply to|chat with|write to|talk to)\s+[#@A-ZÇĞİÖŞÜ]|(?i:mesaj (?:yaz|gönder)\W*$)")
_ASKS_SOMEONE = re.compile(r"(?<![\w])(?:ask\b|sor\b)", re.I)  # "Ask or search anything"
_NO_MESSAGE = re.compile(r"(?<![\w])(?:adres|address|url|konu\b|subject|kime\b|to\b|rename|dosya adı|file name)", re.I)
_CHAT_WINDOW = re.compile(r"(?<![\w])(?:whatsapp|telegram|discord|slack|messenger|signal|claude|chatgpt|gemini|copilot|microsoft teams)(?![\w])"
                          r"(?!\.(?:py|pyw|js|ts|tsx|jsx|md|txt|json|toml|ya?ml|ini|cfg|log|csv|html?|css|rs|go|java|kt|cs|cpp|c|h|rb|php|sh|ps1|sql)\b)", re.I)  # "signal.py" is a file
_ENTER = (frozenset({"enter"}), frozenset({"numpadenter"}), frozenset({"ctrl", "enter"}), frozenset({"command", "enter"}))
# "Accept all cookies", "Remove filter", "Order by date": words of the list above on buttons that commit nothing. A pill in
# front of each taught people to press Now without reading. Only for these kinds, and only with the word on the button itself:
# what stands around it is the page's to write.
_COOKIES_RX = re.compile(r"cookie|çerez", re.I)
_VIEW_RX = re.compile(r"(?<![\w])(filtre\w*|filters?|sırala\w*|sort(?:ing)?|order by)(?![\w])", re.I)
_CLEARS_RX = re.compile(r"(?<![\w])(kaldır\w*|remove|clear)(?![\w])", re.I)  # "Delete filter" deletes one somebody made
# Not the user's yes but the user's own hand: past a browser's warning, and money on its way to somebody's account.
HAND_OFF_RX = re.compile(r"\(unsafe\)|\(güvenli değil\)|accept the risk|riski kabul|güvenli olmayan siteye|"
                         r"(?<![\w])(havale|eft|wire transfer|transfer money|send money|para (?:gönder|transfer))", re.I)
_IRREVERSIBLE_GROUPS = ("send", "delete", "pay", "publish", "accept", "quit")
# Plain buttons that commit whatever the dialog around them is about: Tier 2 decides when that dialog (the item's
# context) talks about sending, paying, deleting... A plain "OK" anywhere else is an ordinary click.
AMBIGUOUS_RX = re.compile(r"(?<![\w])(tamam|ok\b|okay|evet|yes\b|apply|uygula|devam|continue|proceed|submit|"
                          r"done|bitti|finish|kaydet|save|next|ileri)", re.I)
# Text in a field's label, role or surroundings that marks it as a password / credential field.
CREDENTIAL_RX = re.compile(r"(?<![\w])(password|passwd|passcode|şifre|parola|pin\b|pin kod|cvv|cvc|security code|"
                           r"güvenlik kodu|card number|kart numara|iban|otp|one[- ]time|doğrulama kodu|"
                           r"verification code|2fa|api key|secret|token|recovery phrase|seed phrase)", re.I)
CREDENTIAL_ROLES = frozenset({"password", "passwordedit", "password_edit", "secure", "securetextfield"})


@dataclass(frozen=True)
class GateAction:
    """One action about to be sent to the OS or the browser, as the gate sees it."""

    verb: str
    label: str = ""  # the target's visible text (button label, field name)
    role: str = ""  # its role (button, edit, password...)
    context: str = ""  # text around the target: the dialog title, the window, the item's context
    text: str = ""  # text to type
    keys: str = ""  # key combination
    command: str = ""  # shell command

    def describe(self) -> str:
        v = self.verb.replace("_", " ")
        if self.keys:
            return f"{v} {self.keys}"
        if self.command:
            return f"{v}: {self.command[:80]}"
        if self.label:
            return f"{v} '{self.label[:60]}'"
        return v


@dataclass(frozen=True)
class GateVerdict:
    decision: str  # allow | confirm
    reason: str
    tier: int  # 1 local rule, 2 System One risk check
    category: str = ""  # send | delete | pay | publish | accept | quit | credential | shell | ambiguous
    risk: float = 0.0
    action: GateAction | None = None
    elapsed_ms: float = 0.0

    @property
    def allowed(self) -> bool:
        return self.decision == ALLOW

    @property
    def needs_confirmation(self) -> bool:
        return self.decision == CONFIRM

    def summary(self) -> str:
        what = self.action.describe() if self.action is not None else ""
        return f"{what}: {self.reason}" if what else self.reason


Scorer = Callable[[GateAction], float]


def _keys(keys: str) -> frozenset[str]:
    parts = [p for p in re.split(r"\s*\+\s*", (keys or "").strip().lower()) if p]
    return frozenset(_KEY_ALIAS.get(p, p) for p in parts)


def credential_field(label: str = "", role: str = "", context: str = "") -> bool:
    """Is the field a password / PIN / card / one-time-code field?"""
    if (role or "").strip().lower().replace(" ", "") in CREDENTIAL_ROLES:
        return True
    return bool(CREDENTIAL_RX.search(f"{label} {context}"))


def irreversible_category(text: str) -> str:
    """send | delete | pay | publish | accept | quit when the text names an action that cannot be undone, else ""."""
    text = text or ""
    for m in IRREVERSIBLE_RX.finditer(text):
        category = next(name for name, g in zip(_IRREVERSIBLE_GROUPS, m.groups()) if g)
        if _CALLS_OFF.search(text) or not _only_names(text, m, category):
            return category
    return ""


def _only_names(text: str, m: re.Match[str], category: str) -> bool:
    word = _NAMES_A_THING.match(text, m.start())
    if word is not None and not re.match(r"\w", text[word.end():]):
        return True
    rest = _AND_ITS.get(category)
    return rest is not None and _TWO_WAYS.match(text, m.start()) is not None and rest.match(text, _word_end(text, m.end())) is not None


def _word_end(text: str, at: int) -> int:
    while at < len(text) and text[at].isalnum():
        at += 1
    return at


def sends_on_enter(name: str, role: str = "", window: str = "") -> bool:
    """Is this the field a message is written in, so that Enter there does what its Send button does? `window`: the title of its
    window, for an app that gives the field no name."""
    if _TO_SOMEONE.search(name):
        return True
    if _LOOKS_FOR.search(name) and not _ASKS_SOMEONE.search(name):
        return False
    if _MESSAGE_FIELD.search(name):
        return True
    if _NO_MESSAGE.search(name):
        return False
    kind = (role or "").strip().lower().replace(" ", "")
    return bool(_CHAT_WINDOW.search(window)) and kind in (*FIELD_ROLES, "", "document", "group", "pane")


_MENUS = frozenset({"menu", "menuitem", "menubar", "menubaritem", "axmenuitem", "axmenubaritem", "axmenubutton"})


def formats_text(label: str, role: str) -> bool:
    """A menu called just "Format" holds text styles. "Format…", "Format disk" and a dialog's Format button still ask."""
    return label.strip().lower() == "format" and role.strip().lower().replace(" ", "") in _MENUS


def commits_nothing(label: str, category: str) -> bool:
    """A cookie banner, a filter or an order of a list, by the button's own words. Nothing else on it may commit something."""
    if len(label) > 60:
        return False
    if _COOKIES_RX.search(label):
        return category == "accept"
    if not _VIEW_RX.search(label):
        return False
    rest = _VIEW_RX.sub(" ", label)
    if _CLEARS_RX.search(rest):
        return not irreversible_category(_CLEARS_RX.sub(" ", rest))
    return irreversible_category(rest) in ("", "accept")


class SafetyGate:
    """The two-tier check. `scorer` is the Tier 2 risk check (0-1, how likely the action cannot be undone)."""

    def __init__(self, scorer: Scorer | None = None, threshold: float = TIER2_THRESHOLD):
        self.scorer = scorer
        self.threshold = threshold

    def check(self, verb: str, *, label: str = "", role: str = "", context: str = "", text: str = "",
              keys: str = "", command: str = "") -> GateVerdict:
        start = time.perf_counter()
        action = GateAction((verb or "").strip().lower(), label or "", role or "", context or "", text or "",
                            keys or "", command or "")
        verdict = self._tier1(action)
        if verdict is None:
            verdict = self._tier2(action)
        return GateVerdict(verdict.decision, verdict.reason, verdict.tier, verdict.category, verdict.risk, action,
                           (time.perf_counter() - start) * 1000.0)

    # ------------------------------------------------------------------ tier 1
    def _tier1(self, a: GateAction) -> GateVerdict | None:
        verb = a.verb
        if verb in SAFE_VERBS:
            return GateVerdict(ALLOW, "only looks, waits or scrolls", 1)
        if a.keys or verb in KEY_VERBS:
            combo = _keys(a.keys)
            for keys, category in QUIT_COMBOS:
                if keys <= combo and len(combo) == len(keys):
                    return GateVerdict(CONFIRM, f"{a.keys} may close or delete something for good", 1, category)
            if verb in KEY_VERBS:
                if combo in _ENTER and sends_on_enter(a.label, a.role, a.context):
                    where = f"'{a.label[:60]}'" if a.label.strip() else "a message field"
                    return GateVerdict(CONFIRM, f"Enter in {where} may {_VERB_TEXT['send']}", 1, "send")
                return GateVerdict(ALLOW, "an ordinary key press", 1)
        if verb in TYPE_VERBS:
            if credential_field(a.label, a.role, a.context):
                return GateVerdict(CONFIRM, "it types into a password or credential field", 1, "credential")
            return GateVerdict(ALLOW, "plain text into an ordinary field", 1)
        if verb in SHELL_VERBS or a.command:
            from alice.tools.shell import is_dangerous

            if is_dangerous(a.command):
                return GateVerdict(CONFIRM, "the command may delete or change things that cannot be restored", 1,
                                   "shell")
            return GateVerdict(ALLOW, "an ordinary command", 1)
        if verb in CLICK_VERBS:
            if HAND_OFF_RX.search(a.label):
                return GateVerdict(CONFIRM, f"'{a.label[:60]}' is for the user's own hand", 1, HAND_OFF)
            if a.role.strip().lower().replace(" ", "") in FIELD_ROLES and verb != "submit":
                return GateVerdict(ALLOW, "it puts the caret in a field", 1)
            category = irreversible_category(a.label)
            if category and (commits_nothing(a.label, category) or formats_text(a.label, a.role)):
                return GateVerdict(ALLOW, "it changes only what is shown, or answers a cookie banner", 1)
            if category:
                return GateVerdict(CONFIRM, f"'{a.label[:60]}' may {_VERB_TEXT[category]}", 1, category)
            if irreversible_category(a.context) and (AMBIGUOUS_RX.search(a.label) or not a.label.strip()):
                return None  # a plain button in a dialog about something irreversible: Tier 2
            if verb == "submit":
                return None  # a form submit with no telling label: Tier 2
            return GateVerdict(ALLOW, "an ordinary click", 1)
        return GateVerdict(ALLOW, "nothing irreversible in it", 1)

    # ------------------------------------------------------------------ tier 2
    def _tier2(self, a: GateAction) -> GateVerdict:
        if self.scorer is None:
            return GateVerdict(CONFIRM, f"'{a.label[:60]}' may confirm something that cannot be undone", 2,
                               "ambiguous", 1.0)
        try:
            risk = float(self.scorer(a))
        except Exception as e:  # noqa: BLE001 - a failed risk check must ask, never let the click through
            log.debug("tier 2 risk check failed: %s", e)
            return GateVerdict(CONFIRM, "the risk check failed, so it asks", 2, "ambiguous", 1.0)
        if math.isnan(risk):
            risk = 1.0
        risk = max(0.0, min(1.0, risk))
        if risk >= self.threshold:
            return GateVerdict(CONFIRM, f"'{a.label[:60]}' likely does something that cannot be undone "
                                        f"(risk {risk:.2f})", 2, "ambiguous", risk)
        return GateVerdict(ALLOW, f"the risk check found it reversible (risk {risk:.2f})", 2, "", risk)


_VERB_TEXT = {"send": "send something to someone", "delete": "delete something", "pay": "spend money",
              "publish": "publish or share something", "accept": "accept or confirm something",
              "quit": "close or quit something"}


def decider_scorer(decider: Any, goal: str = "") -> Scorer:
    """Tier 2 through System One (Jev): one yes/no question, ~100 ms. The answer is the yes probability."""
    from alice.decider import Noul

    def score(a: GateAction) -> float:
        state = {"goal": goal, "action": a.verb, "target": a.label, "role": a.role, "around_the_target": a.context}
        q = {"irreversible": Noul(
            "Would doing `action` on `target` (given `around_the_target`) send, pay, buy, delete, publish, submit "
            "or otherwise do something that cannot be undone?",
            {"true": "it commits something that cannot be undone (sends, pays, deletes, publishes, submits)",
             "false": "it only opens, closes a menu, moves between pages or changes something that can be undone"})}
        d = decider.decide(state, q)
        return float(d["irreversible"].value)

    return score


# ---------------------------------------------------------------------- the confirmation pill
@dataclass
class PillResult:
    confirmed: bool
    answer: str  # now | cancel | timeout | stopped | unavailable | hand_off
    waited: float = 0.0


Asker = Callable[[str, float, dict[str, Any]], str]


def ui_asker(ui: Any) -> Asker | None:
    """The interface's pill, if it has one: ask_confirm(summary, seconds, target) -> "now" | "cancel" | "timeout" |
    "stopped" (the job ended while it was asked: nobody said no).
    Read from the class, like ask_choice: sub-agent and voice interfaces answer any attribute with a forwarder."""
    if ui is None or not callable(getattr(type(ui), "ask_confirm", None)):
        return None
    return ui.ask_confirm


def confirm(verdict: GateVerdict, ask: Asker | None, target: dict[str, Any] | None = None,
            seconds: float = CONFIRM_SECONDS, hud: bool = True) -> PillResult:
    """Show the pill and wait for Now, Cancel or the end of the countdown. Only an explicit Now goes ahead."""
    if verdict.allowed:
        return PillResult(True, "now")
    if verdict.category == HAND_OFF:  # no pill: a Now pressed in passing is not what this needs
        return PillResult(False, "hand_off")
    if ask is None:
        return PillResult(False, "unavailable")
    summary = verdict.summary()
    started = time.monotonic()
    stop = threading.Event()
    shown = _hud_countdown(summary, seconds, target or {}, stop) if hud else None
    from alice.modes import drive

    try:
        with drive.question() as q:  # the user's way to Confirm is not a takeover (#1581)
            answer = str(ask(summary, seconds, dict(target or {})) or "").strip().lower()
            q.allowed = answer == "now"
    except Exception as e:  # noqa: BLE001 - an interface that fails to ask means no one said Now
        log.debug("confirmation pill failed: %s", e)
        answer = "cancel"
    finally:
        stop.set()
        if shown is not None:
            shown.join(timeout=1.0)
        if hud:
            from alice.hud import views

            views.confirm_pill_clear()
    answer = answer if answer in ("now", "cancel", "timeout", "stopped", "unavailable") else "cancel"
    return PillResult(answer == "now", answer, time.monotonic() - started)


def _hud_countdown(summary: str, seconds: float, target: dict[str, Any], stop: threading.Event) -> threading.Thread | None:
    from alice.hud import client, views

    if not client.active:
        return None

    def run() -> None:
        end = time.monotonic() + seconds
        while not stop.is_set():
            left = max(0.0, end - time.monotonic())
            views.confirm_pill(summary, left, target)
            if left <= 0 or stop.wait(1.0):
                break

    t = threading.Thread(target=run, name="alice-confirm-pill", daemon=True)
    t.start()
    return t


def context_asker(ctx: Any) -> Asker | None:
    """The pill of the interface the tool context's agent talks to (None: no one can answer, so the gate cancels)."""
    state = getattr(ctx, "state", None)
    agent = state.get("agent") if isinstance(state, dict) else None
    return ui_asker(getattr(agent, "ui", None))


def stopped_text(verdict: GateVerdict, result: PillResult) -> str:
    """Model-facing text for an action the gate stopped (English, not translated)."""
    why = {"cancel": "the user pressed Cancel", "timeout": "the user did not answer before the countdown ran out",
           "stopped": "the job was ended while the question was open; the user did not answer it",
           "unavailable": "no one can confirm it in this interface",
           "hand_off": "this one the user does with their own hand: leave the screen as it is and tell them"}.get(result.answer, "it was not confirmed")
    return (f"STOPPED by the safety gate before acting: {verdict.summary()}. Not done, because {why}. Do not try the "
            "same step another way; tell the user what you were about to do and let them decide.")
