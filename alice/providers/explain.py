"""Provider failures in words the user understands (#1034).

The router collects one raw line per model it tried ("cliproxy-claude:claude-opus-5-5: [auth] {"error": ...}"). Those
lines are right for the log, but in the chat they read as a JSON dump, and they used to be cut at 140 characters, so
a CLIProxy failure ended mid-word ("no auth available (provide"). Here each line becomes one sentence that says what
happened and what to do; the raw lines stay whole in a collapsed "Technical details" block (and in the log).
"""

from __future__ import annotations

import re

from alice.i18n import _
from alice.providers.router import COOLING_RX, _short_error

_KIND_RX = re.compile(r"^\[(\w+)\]\s*")
_TOO_BIG_RX = re.compile(r"request ~\d+ tokens, (?:model limit|this model earlier rejected)")
_BANNED = ("violation of terms of service", "disabled in this account", "account has been disabled",
           "account is disabled", "account suspended", "submit an appeal", "has disabled this account")
_RATE = ("rate_limit", "rate limit", "quota", "resource_exhausted", "429")
_DAILY = ("per day", "daily", "rpd", "tokens per day", "free-models-per-day")
MAX_GROUPS = 6  # a long fallback chain would otherwise fill the screen; the details block still lists every line


def model_label(ref: str) -> str:
    """'cliproxy-claude:claude-opus-5-5' -> 'claude-opus-5-5 (cliproxy-claude)': the model first, its service after."""
    provider, sep, model = ref.partition(":")
    return f"{model} ({provider})" if sep and model and provider else ref


def _detail(text: str, limit: int = 160) -> str:
    """The readable part of a raw error, shortened at a word, never mid-word."""
    d = " ".join(_short_error(text).split())
    if len(d) <= limit:
        return d
    cut = d[:limit].rsplit(" ", 1)[0].rstrip(" ,;:(")
    return (cut or d[:limit]) + "…"


def explain(why: str) -> str:
    """One sentence for one router reason (the part after 'ref: '): what happened, then what to do."""
    why = why.strip()
    low = why.lower()
    m = _KIND_RX.match(why)
    kind = m.group(1) if m else ""
    if c := COOLING_RX.search(why):
        return _("paused after an earlier error; it will be tried again in {secs} s.", secs=c.group(1))
    if low.startswith("no ") and " " not in why[3:] and why[3:].isupper():
        return _("no API key is set ({key}). Add one in Connections.", key=why[3:])
    if low == "provider off (auth)":
        return _("this service was turned off after a sign-in error. Sign in again in Connections.")
    if low in ("model not found", "unknown provider"):
        return _("your accounts don't offer this model. Pick another one from the model menu.")
    if low == "does not support tools":
        return _("this model can't use tools, so it was skipped.")
    if _TOO_BIG_RX.search(low) or kind == "too_large":
        return _("the conversation is too long for this model. Start a new chat, or pick a model with a larger "
                 "context.")
    if any(h in low for h in _BANNED):
        return _("the service has disabled this account. Sign in with another account, or remove it in "
                 "Connections.")
    if "auth_unavailable" in low or "no auth available" in low:
        # CLIProxyAPI: none of the accounts behind the proxy can take a request; "last upstream error" says why.
        if any(h in low for h in _RATE):
            return _("every account of this service has reached its usage limit. Wait for it to reset, or add "
                     "another account in Connections.")
        return _("none of this service's accounts can take requests (signed out, expired or blocked). Sign in again "
                 "in Connections.")
    if kind == "auth":
        return _("the service rejected the sign-in or the API key. Check the key, or sign in again in Connections.")
    if kind == "quota":
        if any(h in low for h in _DAILY):
            return _("the daily limit is used up; it resets tomorrow. Pick another model for today.")
        return _("the usage limit or the credit is used up. Wait for it to reset, or add credit.")
    if kind == "rate_limit":
        return _("too many requests in a short time; it will be free again in a moment.")
    if kind == "not_found":
        return _("your accounts don't offer this model. Pick another one from the model menu.")
    if kind == "server":
        return _("the service had an error on its side. This usually passes; try again in a little while.")
    if kind == "network":
        return _("the connection timed out or was cut off. Check the internet connection and try again.")
    if kind == "unreachable":
        return _("the service could not be reached. Check the internet connection; a local service (CLIProxy, "
                 "Ollama) has to be running.")
    if kind == "garbled":
        return _("the model answered with garbled text, so the answer was dropped.")
    if kind == "bad_request":
        return _("the service refused the request: {detail}", detail=_detail(why))
    return _detail(why) or _("unknown error")


def reasons(errors: list[str]) -> str:
    """The router's lines as a markdown list, one line per reason; models that failed the same way share a line."""
    groups: dict[str, list[str]] = {}
    for line in errors:
        ref, sep, why = line.partition(": ")
        if not sep:
            ref, why = "", line
        names = groups.setdefault(explain(why), [])
        label = model_label(ref) if ref else ""
        if label and label not in names:
            names.append(label)
    rows = [f"* {', '.join(names)}: {text}" if names else f"* {text}" for text, names in groups.items()]
    if len(rows) > MAX_GROUPS:
        rows = rows[:MAX_GROUPS] + ["* " + _("and {n} more, see the technical details", n=len(rows) - MAX_GROUPS)]
    return "\n".join(rows) or "* " + _("no model could answer")


def details(errors: list[str]) -> str:
    """The raw lines, whole, in a block that the chat shows folded (HTML details: the app's markdown keeps it; the
    terminal shows the code block). Backticks inside are broken up so the fence can't be closed early."""
    if not errors:
        return ""
    body = "\n".join(" ".join(e.split()).replace("```", "`\u200b``") for e in errors)
    return (f"<details><summary>{_('Technical details')}</summary>\n\n```text\n{body}\n```\n\n</details>")


_DETAILS_RX = re.compile(r"\s*<details>.*?</details>\s*", re.S)


def strip_details(text: str) -> str:
    """The text without its folded details block, for plain surfaces (an info line, a notification, speech)."""
    return _DETAILS_RX.sub("\n\n", text or "").strip()


def reasons_text(errors: list[str]) -> str:
    """'Why:' and the readable list as one paragraph (callers split the notice at blank lines)."""
    return _("Why:") + "\n" + reasons(errors)


def failure_text(errors: list[str]) -> str:
    """The why part of a failure notice: the readable list, then the technical details."""
    d = details(errors)
    return reasons_text(errors) + ("\n\n" + d if d else "")


def one_line(errors: list[str]) -> str:
    """Plain text for places with no room for a list (a form's error): the first two reasons, each with its model."""
    seen: list[str] = []
    for line in errors:
        ref, sep, why = line.partition(": ")
        text = f"{model_label(ref)}: {explain(why)}" if sep else explain(line)
        if text not in seen:
            seen.append(text)
    return " ".join(seen[:2]) or _("no model could answer")
