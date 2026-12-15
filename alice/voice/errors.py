"""Voice and call failures in words the user understands (#1047).

Live sessions, speech recognition and phone calls fail with exception text such as "realtime quota/rate limit:
insufficient_quota. You exceeded your current quota..." or "groq 401: {"error": ...}". That text is right for
voice.log and wrong for the screen: the user sees what happened and what to do, and the raw line stays in the log.
"""

from __future__ import annotations

from alice.i18n import _

# The same hints LiveError.limited and the realtime session use to tell a quota or rate limit.
_LIMIT = ("rate limit", "rate_limit", "quota", "exhausted", "billing", "429")
_AUTH = ("invalid_api_key", "session is not valid", "session_expired", "401", "403", "unauthorized",
         "unauthenticated", "permission denied", "api key", "api_key")
_SETUP = ("not set up", "not installed", "no speech recognition engine")
_MODEL = ("model is not supported", "invalid_model", "model not found", "no live model")
_SERVER = ("500", "502", "503", "504", "server error", "internal error", "service unavailable", "overloaded")
_NETWORK = ("connect", "connection", "timed out", "timeout", "could not send", "dropped", "network", "unreachable",
            "closed", "eof", "reset by peer", "name resolution", "ssl")


def describe(error: BaseException | str) -> str:
    """One or two sentences for a voice failure: what happened and what to do, without the raw error text."""
    from alice.providers.explain import explain
    from alice.providers.openai_compat import ProviderError
    from alice.providers.router import AllProvidersFailed

    if isinstance(error, AllProvidersFailed):
        return explain(error.errors[0].partition(": ")[2] or error.errors[0]) if error.errors \
            else _("no model could answer.")
    if isinstance(error, ProviderError):
        return explain(str(error))
    low = str(error).lower()
    if any(h in low for h in _LIMIT):
        return _("the usage limit or quota is reached; it resets on its own.")
    if any(h in low for h in _AUTH):
        return _("the sign-in or the API key was rejected. Sign in again in Connections.")
    if any(h in low for h in _SETUP):
        return _("it is not set up on this computer. Run alice doctor to see what is missing.")
    if any(h in low for h in _MODEL):
        return _("the voice model is not available on this account. Pick another one in Settings.")
    if any(h in low for h in _SERVER):
        return _("the service had an error on its side. This usually passes; try again in a little while.")
    if any(h in low for h in _NETWORK):
        return _("the connection was lost. Check the internet connection.")
    return _("an unexpected error happened. The details are in voice.log.")


def limited(error: BaseException | str) -> bool:
    """A quota or rate limit: retrying right away gives the same error."""
    low = str(error).lower()
    return any(h in low for h in _LIMIT)
