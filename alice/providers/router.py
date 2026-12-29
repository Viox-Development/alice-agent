"""Role-based model router.

Each role (brain, voice, fast, vision) has an ordered list of "provider:model" entries. A request goes to the first
model of the list that can take it; when one fails, the next has its turn. What happens to the one that failed:

  it is resting   the provider said when it opens again (a retry time, a daily quota): until then. It said nothing: 10
                  seconds, or 10 minutes when a try costs the user a long wait (it hung, its server is off, its quota is
                  full); twice as long each time it fails in a row, at most 6 hours, forgotten with the first answer.
                  Waits for a full quota are kept in ~/.alice/cooldowns.json, so a restart doesn't try them in vain.
  signed out      a refused sign-in or key closes the whole service, not one model after the other, and the user is
                  told once. It opens again with a new sign-in or key.
  gone            a model the provider no longer has is closed until ALICE starts again; after a 410 or "end of life"
                  for a week, also across restarts (#1549).

Some errors are about the request and not the model: too large, a picture it can't read, a tool parameter it refuses.
They are remembered for such requests and the model stays in the order.

The order itself is in order.py.
"""

from __future__ import annotations

import json
import os
import re
import threading
import time
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable, Protocol
from urllib.parse import urlsplit

from alice import traces
from alice.config import Config, ProviderConfig, alice_home
from alice.i18n import _
from alice.notes import Note
from alice.mediatype import fit_messages, fix_messages, is_size_error, is_type_mismatch
from alice.providers import context, menu, order, reasoning_caps, thinking
from alice.providers.anthropic_api import THINKING_KEY
from alice.providers.chatgpt import make_client
from alice.providers.openai_compat import (ChatResult, OpenAICompatProvider, ProviderError, StreamCancelled,
                                            redact)

REST = 10.0  # s a model that failed rests, when nobody said for how long
REST_LONG = 600.0  # s, when trying it again soon would only make the user wait: see _penalize
REST_MOST = 6 * 3600.0  # s, however often it fails in a row
REST_POOL = 900.0  # s at most behind the subscription proxy: another account there may be free long before
SIGNED_OUT = 3600.0  # s a signed-out service of the proxy is left alone: the sign-in may be renewed outside ALICE
# Letter ranges: if three of these are well represented in a reply, the model has collapsed and is producing
# nonsense text (e.g. glm-4.7-flash, in long contexts, started mixing up and inventing Turkish, Chinese and
# Greek words).
SCRIPTS = (("latin", 0x0041, 0x024F), ("latin", 0x1E00, 0x1EFF), ("greek", 0x0370, 0x03FF),
           ("cyrillic", 0x0400, 0x04FF), ("hebrew", 0x0590, 0x05FF), ("arabic", 0x0600, 0x06FF),
           ("devanagari", 0x0900, 0x097F), ("thai", 0x0E00, 0x0E7F), ("cjk", 0x3040, 0x30FF),
           ("cjk", 0x4E00, 0x9FFF), ("hangul", 0xAC00, 0xD7AF))
SCRIPT_MIN = 8  # letters needed for an alphabet to count as "present" (so stray symbols or names don't count)


def looks_garbled(text: str) -> bool:
    """Returns True if the reply mixes three or more alphabets (code blocks are not counted)."""
    plain = re.sub(r"```.*?(```|$)|`[^`]*`|https?://\S+", " ", text, flags=re.S)
    counts: dict[str, int] = {}
    for ch in plain:
        if not ch.isalpha():
            continue
        o = ord(ch)
        for name, lo, hi in SCRIPTS:
            if lo <= o <= hi:
                counts[name] = counts.get(name, 0) + 1
                break
    return sum(n >= SCRIPT_MIN for n in counts.values()) >= 3


GEMINI_HOST = "generativelanguage.googleapis.com"


def is_gemini_url(url: str) -> bool:
    """Is this address Google's Gemini API? Decided by the host: a proxy that merely names Google's host in its path or
    query, or a look-alike host, is not Gemini."""
    try:
        return (urlsplit(url).hostname or "") == GEMINI_HOST
    except ValueError:  # a malformed address (an unclosed IPv6 bracket) is not Gemini either
        return False


def seconds_until_reset(provider: str, base_url: str = "", now: datetime | None = None) -> float:
    """Seconds left until the daily free quota resets. Gemini quotas reset at midnight Pacific time,
    OpenRouter and others at midnight UTC. If timezone data is unavailable (no tzdata on Windows), UTC-8 is used
    for Pacific: at most one extra hour is waited."""
    now = now or datetime.now(timezone.utc)
    tz: Any = timezone.utc
    if provider == "gemini" or is_gemini_url(base_url):
        try:
            from zoneinfo import ZoneInfo

            tz = ZoneInfo("America/Los_Angeles")
        except Exception:  # noqa: BLE001 - tzdata yok
            tz = timezone(timedelta(hours=-8))
    local = now.astimezone(tz)
    midnight = (local + timedelta(days=1)).replace(hour=0, minute=0, second=0, microsecond=0)
    return max(60.0, (midnight - local).total_seconds() + 60)


# Why a model can't be used right now. The reasons go into errors the model and logs see, so they are English;
# older builds wrote them in Turkish ("soğumada (N sn)"), and parsers accept both.
READY = ("ready", "ready (chosen by hand)")
COOLING_RX = re.compile(r"(?:cooling down|soğumada) \((\d+) (?:s|sn)\)")


def is_ready(why: str) -> bool:
    return why in READY or why in ("hazır", "hazır (elle seçildi)")


def reason_text(why: str) -> str:
    """A reason from Router.available in the interface language, for the UI and the terminal."""
    if m := COOLING_RX.search(why):
        if int(m.group(1)) >= REST_LONG:
            opens = datetime.now() + timedelta(seconds=int(m.group(1)))
            return _("resting until {time}", time=opens.strftime("%H:%M" if opens.date() == date.today() else "%d.%m %H:%M"))
        return _("cooling down ({secs} s)", secs=m.group(1))
    if why.startswith("no ") and " " not in why[3:]:
        return _("no {key}", key=why[3:])
    return {"ready": _("ready"), "ready (chosen by hand)": _("ready (chosen by hand)"), "unknown provider": _("unknown provider"),
            "provider off (auth)": _("provider off (auth)"), "model not found": _("model not found")}.get(why, why)


def account_key(provider: str) -> str:
    """Rest key for the account-wide daily quota (all of OpenRouter's :free models share one)."""
    return f"{provider}:*:free"


def _proxied(provider: str) -> bool:
    """The subscription proxy: many services and accounts behind one address."""
    return provider == "cliproxy" or provider.startswith("cliproxy-")


def service_key(ref: str) -> str:
    """What one sign-in opens: the provider, or behind the subscription proxy the service (all Claude models, on either
    of the proxy's endpoints)."""
    provider, _sep, model = ref.partition(":")
    if not _proxied(provider):
        return provider
    from alice.app.cliproxy import model_group

    return f"cliproxy:{model_group(model)[0]}:*"


def _hidden_match(ref: str, hidden: set[str]) -> bool:
    """Whether it is hidden: full name, provider name, or pattern ("cliproxy:kimi-*": all Kimi models on the proxy)."""
    if ref in hidden or ref.partition(":")[0] in hidden:
        return True
    from fnmatch import fnmatchcase

    return any("*" in h and fnmatchcase(ref, h) for h in hidden)


def _short_error(err: str) -> str:
    """The readable part of a provider error: '[quota] {"error":{"message":"…"}}' -> the message."""
    m = re.search(r'\\?"message\\?"\s*:\s*\\?"((?:[^"\\]|\\[^"])*)', err)  # the record may be truncated
    if m:
        try:
            return json.loads(f'"{m.group(1)}"')[:300]
        except ValueError:
            return m.group(1)[:300]
    return re.sub(r"^\[\w+\]\s*", "", err).strip()[:300]


def _shown_first(ref: str) -> tuple[Any, ...]:
    """The order of a long list of models: ALICE's own order, then the newest."""
    return order.place(ref), order.newness(ref), ref


PINNABLE_ROLES = ("brain", "voice", "fast", "vision")

# Roles whose turns should feel instant (a Live or voice question, a quick summary). Each model in their chain but the
# last gets [routing] light_first_data seconds for its first answer instead of the usual 30 s or more (#1551).
LIGHT_ROLES = ("route-light", "fast", "voice", "live-think")
# Temporary roles whose chain the code builds from the role orders for one turn (Jev routing, the voice think): their
# models were not picked by hand, so a model that is gone or resting is skipped like in any role. They used to count as
# hand-picked, and a light turn waited on a model that had answered 410 "end of life" the turn before (#1549).
AUTOMATIC_ROLES = ("route-light", "route-strong", "live-think")
# How long a model that answered 410 / "end of life" stays closed, also across restarts. A week, not forever: a
# provider may bring a name back, and its model list settles it.
GONE_SECONDS = 7 * 24 * 3600
_GONE_HINTS = ("end of life", "end-of-life", "decommissioned", "deprecated", "no longer available",
               "has been removed", "retired")


def _shipped_roles() -> dict[str, list[str]]:
    from alice.config import default_config_dict

    return default_config_dict()["roles"]


def pin_key(role: str) -> str:
    """The [agent] setting that keeps a role's hand-picked model across restarts ("" for roles that are not kept)."""
    return f"pinned_{role}" if role in PINNABLE_ROLES else ""


# The model new chats start with (#1213). Each chat keeps its own model in its session file; this is only the default.
DEFAULT_MODEL_KEY = "default_model"


def default_model(agent_cfg: dict[str, Any]) -> str:
    """The default model for new chats: [agent] default_model, else the older pinned_brain (read as the default, never
    rewritten: before #1213 a pick in any chat wrote it). "auto" means the automatic order; returns "" for it."""
    value = str(agent_cfg.get(DEFAULT_MODEL_KEY) or "").strip()
    if not value:
        value = str(agent_cfg.get(pin_key("brain")) or "").strip()
    return value if ":" in value and value.partition(":")[2] else ""


def parse_ref(ref: str) -> tuple[str, str]:
    provider, sep, model = ref.partition(":")
    if not sep or not model:
        raise ValueError(f"invalid model reference: {ref!r} (expected 'provider:model')")
    return provider, model


def estimate_tokens(messages: list[dict[str, Any]], tools: list[dict[str, Any]] | None = None) -> int:
    chars = 0
    images = 0
    for m in messages:
        c = m.get("content")
        if isinstance(c, str):
            chars += len(c)
        elif isinstance(c, list):
            for p in c:
                if p.get("type") == "text":
                    chars += len(p.get("text", ""))
                elif p.get("type") == "image_url":
                    images += 1
        for tc in m.get("tool_calls") or []:
            chars += len(tc["function"].get("arguments", "")) + 30
    if tools:
        chars += len(json.dumps(tools))
    return int(chars / 3.5) + images * 1100


# The agent once described pictures it had never been given (#966): the note says plainly that it did not see one.
NO_VISION_IMAGE = "[image: not shown to you, this model cannot see pictures; you have not seen it, so do not describe it]"
# Saved chats (session files, archives, subagents, teams) leave images out to stay small. The model reads this when the
# chat is opened again: it once read the line above and said the pictures "never reached it" (2026-12-14).
SAVED_IMAGE = "[image: not kept when the chat was saved; open its file again (read_file) to look at it]"


def strip_images(messages: list[dict[str, Any]], note: str = NO_VISION_IMAGE) -> list[dict[str, Any]]:
    """Messages with their images turned into a text note: `note` says why (no vision, or a saved chat)."""
    out = []
    for m in messages:
        c = m.get("content")
        if isinstance(c, list):
            texts = []
            for p in c:
                if p.get("type") == "text":
                    texts.append(p.get("text", ""))
                elif p.get("type") == "image_url":
                    texts.append(note)
            m = {**m, "content": "\n".join(texts)}
        out.append(m)
    return out


# Gemini's documented placeholder signature: for calls made by another model or whose signature was lost.
GEMINI_DUMMY_SIGNATURE = "skip_thought_signature_validator"


def is_gemini(pc: ProviderConfig) -> bool:
    return is_gemini_url(pc.base_url) or pc.name == "gemini"


_ACCEPTS: dict[tuple[Any, str], bool] = {}
# Request fields that change the provider's prompt cache key (thinking / effort settings of every provider).
CACHE_KEY_SETTINGS = ("reasoning_effort", "output_config", "reasoning", "chat_template_kwargs", "thinking")


def _accepts(fn: Any, name: str) -> bool:
    """Does fn accept this keyword argument (or everything via **kw)? Don't send an argument unknown to
    fake/old clients."""
    key = (getattr(fn, "__func__", fn), name)
    if key not in _ACCEPTS:
        import inspect

        try:
            params = inspect.signature(fn).parameters
            _ACCEPTS[key] = name in params or any(p.kind is p.VAR_KEYWORD for p in params.values())
        except (TypeError, ValueError):
            _ACCEPTS[key] = False
    return _ACCEPTS[key]


NOT_ANSWERED = ("[No model could answer here, so this request was not finished. Don't take it up again unless the user asks for "
                "it or writes \"continue\".]")


def clean_messages(messages: list[dict[str, Any]], gemini: bool = False, claude: bool = False) -> list[dict[str, Any]]:
    """Strip ALICE's internal markers (keys starting with "_") before sending to the provider. The Claude API client
    (claude=True) also gets the thinking blocks it has to send back.
    When sending to Gemini, a thought_signature is added to each tool_call
    (otherwise Gemini 3 rejects the request with 400)."""
    out = []
    for m in messages:
        if m.get("_error") and m.get("role") == "assistant":
            # The provider error shown to the user ("Seçtiğin model cevap veremedi…") is not part of the conversation, but
            # that the request came to nothing is: without it the next message was read as one more to an open one.
            m = {"role": "assistant", "content": NOT_ANSWERED}
        if m.get("_error") or m.get("_display_only"):
            continue
        m2 = {k: v for k, v in m.items() if not k.startswith("_") or (claude and k == THINKING_KEY)}
        if m.get("tool_calls"):
            calls = []
            for tc in m["tool_calls"]:
                tc2 = {k: v for k, v in tc.items() if not k.startswith("_")}
                if gemini:
                    tc2["extra_content"] = tc.get("_extra_content") or {
                        "google": {"thought_signature": GEMINI_DUMMY_SIGNATURE}}
                calls.append(tc2)
            m2["tool_calls"] = calls
        out.append(m2)
    return out


def _has_images(messages: list[dict[str, Any]]) -> bool:
    return any(isinstance(m.get("content"), list) and any(p.get("type") == "image_url" for p in m["content"])
               for m in messages)


class StreamSink(Protocol):
    def on_delta(self, text: str) -> None: ...
    def on_reset(self) -> None: ...
    def cancelled(self) -> bool: ...


class AllProvidersFailed(Exception):
    def __init__(self, role: str, errors: list[str], pinned: bool = False):
        head = (_("The model you chose couldn't answer; I didn't switch because you picked it by hand. "
                  "Pick another model from the model menu, or choose Auto:") if pinned
                else _("No model for the '{role}' role could answer:", role=role))
        if not errors and not pinned:  # nothing to ask: no key yet
            head = _("No model is available. Enter an API key in Connections → Model keys and accounts (e.g. Gemini, free); no restart is needed.")
        super().__init__("\n  ".join([head, *errors]))
        self.errors = errors
        self.pinned = pinned


def cached_tokens(usage: dict[str, Any]) -> int:
    """Input tokens read from the cache; providers report them under different names."""
    for path in (("prompt_tokens_details", "cached_tokens"), ("input_tokens_details", "cached_tokens"),
                 ("cached_tokens",), ("cache_read_input_tokens",), ("prompt_cache_hit_tokens",)):
        v: Any = usage
        for k in path:
            v = v.get(k) if isinstance(v, dict) else None
        if isinstance(v, (int, float)) and v:
            return int(v)
    return 0


def cache_write_tokens(usage: dict[str, Any]) -> int:
    """Input tokens written to the cache (Anthropic: cache_creation_input_tokens; cliproxy: cache_write_tokens)."""
    d = usage.get("prompt_tokens_details") if isinstance(usage.get("prompt_tokens_details"), dict) else {}
    for v in (usage.get("cache_creation_input_tokens"), d.get("cache_write_tokens"), d.get("cached_creation_tokens")):
        if isinstance(v, (int, float)) and v:
            return int(v)
    return 0


@dataclass
class UsageTracker:
    path: Path
    data: dict[str, Any] = field(default_factory=dict)
    _lock: threading.Lock = field(default_factory=threading.Lock)

    def __post_init__(self) -> None:
        try:
            self.data = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            self.data = {}
        if not isinstance(self.data, dict):  # JSON but not an object: record() would fail on every request
            self.data = {}

    def _reread(self) -> None:
        """The core and the app write the same file: each used to put its own count over the other's."""
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return  # not there or broken: what is known here
        if isinstance(data, dict):
            self.data = data

    def record(self, ref: str, usage: dict[str, Any], ok: bool) -> None:
        from alice.filelock import file_lock

        with self._lock, file_lock(self.path.with_suffix(".lock")):
            self._reread()
            day = self.data.setdefault(date.today().isoformat(), {})
            if not isinstance(day, dict):
                day = self.data[date.today().isoformat()] = {}
            row = day.setdefault(ref, {"requests": 0, "errors": 0, "prompt_tokens": 0, "completion_tokens": 0})
            if ok:
                row["requests"] += 1
                row["prompt_tokens"] += int(usage.get("prompt_tokens") or usage.get("input_tokens") or 0)
                row["completion_tokens"] += int(usage.get("completion_tokens") or usage.get("output_tokens") or 0)
                # Show cache hits in daily usage too (which model reads how much from the cache).
                row["cached_tokens"] = row.get("cached_tokens", 0) + cached_tokens(usage)
                row["cache_write_tokens"] = row.get("cache_write_tokens", 0) + cache_write_tokens(usage)
            else:
                row["errors"] += 1
            # Keep only the last 14 days.
            for k in sorted(self.data)[:-14]:
                del self.data[k]
            try:
                self.path.parent.mkdir(parents=True, exist_ok=True)
                tmp = self.path.with_name(f"{self.path.name}.{os.getpid()}.tmp")
                tmp.write_text(json.dumps(self.data, indent=1), encoding="utf-8")
                tmp.replace(self.path)
            except OSError:
                pass  # usage is kept in memory and saved on the next call

    def _refresh(self) -> None:
        """Before showing counts: the other process may have added to them since this one last wrote."""
        with self._lock:
            self._reread()

    def today(self) -> dict[str, Any]:
        self._refresh()
        return self.data.get(date.today().isoformat(), {})

    def _rows(self, n: int) -> list[tuple[str, dict[str, Any]]]:
        """(day, {model: row}) for the last n days, today last. A day or a row that isn't an object (a file edited by
        hand) is skipped, a field that isn't a number counts as 0: Settings → Usage must still open."""
        self._refresh()
        out = []
        for i in range(n - 1, -1, -1):
            key = (date.today() - timedelta(days=i)).isoformat()
            day = self.data.get(key)
            out.append((key, {m: r for m, r in day.items() if isinstance(r, dict)} if isinstance(day, dict) else {}))
        return out

    def period(self, n: int) -> dict[str, Any]:
        """Each model's rows of the last n days added up (Settings → Usage, this week; #1158)."""
        out: dict[str, dict[str, int]] = {}
        for _day, models in self._rows(n):
            for ref, row in models.items():
                acc = out.setdefault(ref, {})
                for k, v in row.items():
                    acc[k] = acc.get(k, 0) + _count(v)
        return out

    def days(self, n: int) -> list[dict[str, Any]]:
        """One line per day for the last n days, oldest first: requests, errors and tokens over every model."""
        fields = ("requests", "errors", "prompt_tokens", "completion_tokens")
        return [{"day": key, **{f: sum(_count(r.get(f)) for r in models.values()) for f in fields}}
                for key, models in self._rows(n)]


def _count(v: Any) -> int:
    return int(v) if isinstance(v, (int, float)) and not isinstance(v, bool) else 0


class Router:
    def __init__(
        self,
        config: Config,
        provider_factory: Callable[[ProviderConfig], Any] | None = None,
        usage_path: Path | None = None,
        sleep: Callable[[float], None] = time.sleep,
        max_wait: float = 65.0,
        on_event: Callable[[str], None] | None = None,
        lists: dict[str, Any] | None = None,
        background: bool = False,
    ):
        self.config = config
        # Background work (core, standing tasks, KAIROS, PR watch): leaves subscription quota for the user's own work.
        self.background = background
        self._subscription_used: dict[str, int] | None = None  # used in tests instead of the proxy's quota data
        self.providers_cfg = config.providers()
        self._factory = provider_factory or make_client
        self._real_clients = provider_factory is None
        self._subscription_models: list[str] | None = None  # used in tests instead of the proxy's model list
        self._lists_checked = False
        self._clients: dict[str, Any] = {}
        self._catalog_cache: dict[str, tuple[float, set[str]]] = {}  # provider -> (time, chat model refs)
        self._catalog_ids: dict[str, set[str]] = {}  # provider -> every model id its live catalog listed
        self._catalog_error: dict[str, str] = {}  # provider -> why its model list couldn't be read
        self._catalog_busy: set[str] = set()  # providers whose catalog is being read in the background
        self._catalog_lock = threading.Lock()
        self.cooldown_until: dict[str, float] = {}
        self.cooldown_kind: dict[str, str] = {}
        self.dead_models: set[str] = set()
        self.dead_providers: set[str] = set()  # their sign-in or key was refused
        self._told: set[str] = set()  # services whose lost sign-in the user has been told about
        self.no_tools: set[str] = set()
        self.no_thinking: set[str] = set()  # models that reject the thinking parameter
        self.thinking_overrides: dict[str, str] = {}  # per-session level set with /think
        self.ultracode = False  # substantive work runs as workflows; until ALICE restarts (not saved)
        self.size_limit: dict[str, int] = {}
        self.strikes: dict[str, int] = {}  # consecutive errors: so we don't wait on the same model in vain
        self.out_floor: dict[str, int] = {}  # minimum output budget for a model that exhausts max_tokens while thinking
        self.usage = UsageTracker(usage_path or alice_home() / "usage.json")
        self.sleep = sleep
        self.max_wait = max_wait
        self.on_event = on_event or (lambda s: None)
        self.last_ref: dict[str, str] = {}
        self.last_settings: dict[str, dict[str, Any]] = {}
        self.role_overrides: dict[str, list[str]] = {}
        self.log_path: Path | None = (usage_path.parent if usage_path else alice_home()) / "logs" / "providers.log"
        # The providers' model lists as last read (order.load_lists), until they have been read in this run.
        self.lists_path: Path = order.lists_path()  # decided now, not when a background read ends
        self.lists: dict[str, Any] = order.load_lists(self.lists_path) if lists is None else lists
        self.no_vision: set[str] = set()  # models assumed to support vision that rejected an image
        self.cooldown_path: Path = (usage_path.parent if usage_path else alice_home()) / "cooldowns.json"
        # what this process last shared with the file: only what it changed since then is written over another's
        self._synced: dict[str, tuple[float, str]] = {}
        self._load_cooldowns()

    def _load_cooldowns(self) -> None:
        """Models whose daily quota ran out in a previous session: if the time has not passed,
        they start closed again."""
        try:
            saved = json.loads(self.cooldown_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return
        if not isinstance(saved, dict):  # JSON but not an object: used to stop the router from starting
            return
        wall, mono = time.time(), time.monotonic()
        for ref, until in saved.items():
            kind = "quota"
            if isinstance(until, dict):  # {"until": ..., "kind": "gone"}: a model that answered 410 / end of life
                kind = "gone" if until.get("kind") == "gone" else "quota"
                until = until.get("until")
            try:
                left = float(until) - wall
            except (TypeError, ValueError):
                continue
            if left > 0:
                self.cooldown_until[ref] = mono + left
                self.cooldown_kind[ref] = kind
                self._synced[ref] = (mono + left, kind)
                if kind == "gone":
                    self.dead_models.add(ref)

    def _save_cooldowns(self, lifted: tuple[str, ...] = ()) -> None:
        """The core and the app share the file: merge under a lock. `lifted`: prefixes whose quota waits are over."""
        from alice.filelock import file_lock

        wall, mono = time.time(), time.monotonic()
        data: dict[str, Any] = {ref: round(wall + (until - mono)) for ref, until in self.cooldown_until.items()
                                if self.cooldown_kind.get(ref) == "quota" and until - mono > 600}
        # A gone model is written as an object: an older ALICE reading the file skips it instead of taking it for a
        # quota wait.
        data.update({ref: {"until": round(wall + (until - mono)), "kind": "gone"}
                     for ref, until in self.cooldown_until.items()
                     if self.cooldown_kind.get(ref) == "gone" and until > mono})
        try:
            self.cooldown_path.parent.mkdir(parents=True, exist_ok=True)
            with file_lock(self.cooldown_path.with_suffix(".lock")):
                try:
                    disk = json.loads(self.cooldown_path.read_text(encoding="utf-8"))
                except (OSError, ValueError):
                    disk = {}
                if not isinstance(disk, dict):
                    disk = {}
                now = {ref: (u, self.cooldown_kind.get(ref, "")) for ref, u in list(self.cooldown_until.items())}
                for ref in set(now) | set(self._synced):
                    if now.get(ref) != self._synced.get(ref):
                        if ref in data:
                            disk[ref] = data[ref]
                        elif self._synced.get(ref, (0, ""))[1] in ("quota", "gone"):
                            disk.pop(ref, None)  # a saved wait that is over here; a short rest says nothing about it
                for ref in [r for r, v in disk.items() if r.startswith(lifted) and not isinstance(v, dict)]:
                    del disk[ref]
                self.cooldown_path.write_text(json.dumps(disk, indent=1), encoding="utf-8")
                self._synced.clear()
                self._synced.update(now)
        except OSError:
            pass  # cooldowns are kept in memory for this process

    def thinking_level(self, role: str) -> str:
        return self.thinking_overrides.get(role) or self.thinking_overrides.get("*") or thinking.level_for(
            self.config.data, role)

    # ------------------------------------------------------------------ helpers
    def chain(self, role: str) -> list[str]:
        """The model order for a role: the user's own list, with ALICE's order (order.py) in place of "auto"."""
        if role in self.role_overrides:
            pinned = self.role_overrides[role]
            if role not in self.config.roles or not self.config.agent.get("pinned_fallback", False):
                # If the manually chosen model cannot answer, ALICE stops and says why. It used to silently fall
                # back to the role's chain: with Opus selected, the work went on with a very weak model like flash-lite.
                return pinned
            # [agent] pinned_fallback = true: try the chosen model first; if it fails, continue with the role's chain.
            return pinned + [r for r in self._role_chain(role) if r not in pinned]
        return self._role_chain(role)

    def _role_chain(self, role: str) -> list[str]:
        if ":" in role and role.split(":", 1)[0] in self.providers_cfg:
            return [role]  # direct model reference
        raw = self.config.roles.get(role)
        if raw is None:
            raise KeyError(f"undefined role: {role}")
        if "auto" not in raw and self.config.agent.get("auto_models", True):
            raw = list(raw) + ["auto"]  # an order written by hand goes on with ALICE's own, so it never ends early
        expanded: list[str | None] = []
        for ref in raw:
            expanded += self.auto_chain(role) if ref == "auto" else [self.newest(ref)]
        out = [r for r in dict.fromkeys(expanded) if r and not self.retired(r)]
        shown = [r for r in out if not self.is_hidden(r)]
        out = shown or out  # if all are hidden, the role must not become completely unusable
        return [r for r in out if r not in order.RANDOM_ROUTERS] + [r for r in out if r in order.RANDOM_ROUTERS]

    def names(self, refs: list[str]) -> list[str]:
        """An order as it is written to the settings: a model that is the newest of its family goes without its version,
        so the order moves on to the next one by itself."""
        out = []
        for ref in refs:
            provider, _sep, model = ref.partition(":")
            name = f"{provider}:{menu.family(model)[0].replace(' ', '-')}"
            out.append(name if self.newest(name) == ref else ref)
        return out

    def orders(self) -> dict[str, dict[str, Any]]:
        """Each job's order as it stands, for Settings → Models and `alice models`: the models with their state, and
        whether it is ALICE's own or changed by the user."""
        out = {}
        for job in order.JOBS:
            if job not in self.config.roles:
                continue
            rows = [{"ref": r, "model": r.partition(":")[2], "provider": r.partition(":")[0], "ok": ok,
                     "status": reason_text(why)} for r in self._role_chain(job)
                    if r.partition(":")[0] in self.providers_cfg for ok, why in [self.available(r)]]
            out[job] = {"rows": rows, "own": list(self.config.roles[job]) != _shipped_roles().get(job)}
        return out

    def set_order(self, job: str, refs: list[str] | None) -> None:
        """Save the order the user made for a job; None goes back to ALICE's own. "auto" stays in it, before a local
        last resort, so the models of a key added later still find their place."""
        if job not in order.JOBS:
            raise ValueError(_("unknown role: {role}", role=job))
        if refs is None:
            new = list(_shipped_roles()[job])
        else:
            for ref in refs:
                if parse_ref(ref)[0] not in self.providers_cfg:
                    raise ValueError(_("unknown model or provider"))
            new = [r for r in self.names(list(dict.fromkeys(refs))) if r != "auto"]
            at = len(new)
            while at and new[at - 1].startswith("ollama:"):
                at -= 1
            new.insert(at, "auto")
        from alice.config import set_config_value

        set_config_value("roles", job, new)
        self.config.roles[job] = new

    def auto_chain(self, role: str) -> list[str]:
        """ALICE's own order for a role (order.py) with what the user's accounts and keys offer now: subscriptions
        first, then the free keys."""
        job = role if role in order.JOBS else "brain"
        subs = self.subscription_chain(job)
        free = order.of_free(job, self._free_models, [
            n for n, pc in self.providers_cfg.items() if pc.custom and pc.enabled and pc.auto])
        out = [r for r in dict.fromkeys(subs + free) if self._fits(r, job)]
        if not out and job == "brain":
            return self.auto_chain("fast")  # only small models here: better than none
        return out

    def _fits(self, ref: str, job: str) -> bool:
        return order.suitable(ref) and not self.manual_only(ref) and (job != "vision" or self.supports_vision(ref))

    def _free_models(self, provider: str) -> list[str]:
        """What a provider with a free key offers now. Nothing without a key, or when the user keeps it for picking by
        hand (it runs on credit)."""
        pc = self.providers_cfg.get(provider)
        if pc is None or not pc.enabled or not pc.auto:
            return []
        models = list(pc.models) or sorted(self.current_models(provider) or ()) or list(order.KNOWN.get(provider, ()))
        if provider == "openrouter":
            models = [m for m in models if m.endswith(":free")]
        return [m for m in models if self._fits(f"{provider}:{m}", "") and not self.is_hidden(f"{provider}:{m}")]

    # Top-tier models that are only ever picked by hand: never in an automatic order ([agent] manual_only_models).
    MANUAL_ONLY = ("*fable*", "*mythos*", "*astra*")

    def manual_only(self, ref: str) -> bool:
        """Is this model for picking by hand only? Patterns match the model name, case ignored ("*fable*")."""
        from fnmatch import fnmatchcase

        pats = self.config.agent.get("manual_only_models")
        pats = self.MANUAL_ONLY if pats is None else pats
        model = ref.partition(":")[2].lower() or ref.lower()
        return any(fnmatchcase(model, str(p).lower()) or fnmatchcase(ref.lower(), str(p).lower()) for p in pats)

    def subscription_chain(self, role: str = "brain") -> list[str]:
        """The subscriptions' models for a job, service by service ([agent] subscription_order). The proxy
        (CLIProxyAPI) itself switches between accounts of one service; a service with no usable account is skipped, and
        background work and quick jobs skip one whose quota is nearly spent (#459). What an Antigravity account serves
        counts as Antigravity's, whatever the model is called: it has its own limits."""
        out: list[str] = []
        services = [str(x) for x in self.config.agent.get("subscription_order") or order.SERVICES]
        cp = self.providers_cfg.get("cliproxy")
        if cp is not None and cp.enabled and (self._real_clients or self._subscription_models is not None):
            from alice.app import cliproxy

            try:
                known = self._subscription_models is not None
                models = self._subscription_models if known else cliproxy.tidy_models(cliproxy.live_models())
                ready = {} if known else cliproxy.groups_ready()
                spare = self.background or role == "fast"
                used = ({} if not spare else self._subscription_used if self._subscription_used is not None
                        else cliproxy.groups_used())
            except Exception:  # noqa: BLE001 - proxy is off: no proxy models in the order
                models, ready, used = [], {}, {}
            for gid in services:
                if ready.get(gid) is False or used.get(gid, 0) >= self.background_quota_limit():
                    continue
                per = order.PER_ANTIGRAVITY if gid == "antigravity" else order.PER_SERVICE
                out += self._of_service(role, "cliproxy", [m for m in models or [] if cliproxy.model_group(m)[0] == gid], per)
        gpt = self.providers_cfg.get("chatgpt")
        if gpt is not None and gpt.enabled and not any(r.startswith("cliproxy:gpt-") for r in out):
            # ChatGPT signed in directly, unless the proxy has the account already: one plan must not enter twice
            out += self._of_service(role, "chatgpt", self.current_models("chatgpt") or [], order.PER_SERVICE)
        return out

    def _of_service(self, role: str, provider: str, models: Any, per: int) -> list[str]:
        fit = [m for m in models if self._fits(f"{provider}:{m}", role) and not self.is_hidden(f"{provider}:{m}")]
        return [f"{provider}:{m}" for m in order.of_service(role, fit, per)]

    def background_quota_limit(self) -> int:
        """Quota use (percent) above which background work and quick jobs skip a subscription service
        ([agent] background_quota_limit, default 80; 100 = never skip)."""
        try:
            return int(self.config.agent.get("background_quota_limit", 80))
        except (TypeError, ValueError):
            return 80

    def current_models(self, provider: str) -> set[str] | None:
        """The model ids the provider offers now, if known: its model list as read in this run, else as last saved (up
        to a week old), and for the proxy and a ChatGPT sign-in their own model lists. None when unknown: nothing can be
        called retired then (a provider that is off, a local server)."""
        live = self._catalog_ids.get(provider)
        if live:
            if provider.startswith("cliproxy-") and self._real_clients:
                # The same proxy's other endpoint: a model the proxy has just added is not in this catalog yet.
                return live | set(self._proxy_models())
            return live
        if provider == "cliproxy":
            if not self._real_clients:
                return None
            try:
                from alice.app.cliproxy import live_models

                return set(live_models()) or None
            except Exception:  # noqa: BLE001 - proxy off: unknown
                return None
        if provider == "chatgpt":
            pc = self.providers_cfg.get("chatgpt")
            if pc is None or pc.auth != "chatgpt" or not pc.enabled or not self._real_clients:
                return None
            from alice.providers.chatgpt import cached_models

            return set(cached_models()) or None
        if order.age(self.lists) > order.FORGET:
            return None
        return set((self.lists.get("catalog") or {}).get(provider) or ()) or None

    @staticmethod
    def _proxy_models() -> list[str]:
        """What the subscription proxy offers now; empty when it is off."""
        try:
            from alice.app.cliproxy import live_models

            return live_models()
        except Exception:  # noqa: BLE001 - proxy off: unknown
            return []

    def retired(self, ref: str) -> bool:
        """Has the provider stopped offering this model: is it missing from its current model list? Fixed model lists
        (paid or custom providers) are the user's own and never count as retired."""
        provider, _sep, model = ref.partition(":")
        pc = self.providers_cfg.get(provider)
        if pc is None or not model:
            return False
        if getattr(pc, "models", None) and provider != "cliproxy":
            return False
        known = self.current_models(provider)
        return known is not None and model not in known

    def replacement(self, ref: str, role: str = "brain") -> str | None:
        """What to use instead of a retired model: the newest model of the same family from the same provider, else
        the first ready model of the role's automatic order."""
        provider, _sep, model = ref.partition(":")
        fam = menu.family(model)[0]
        offered = {f"{provider}:{m}" for m in self.current_models(provider) or ()}
        offered |= self._catalog_cache.get(provider, (0.0, set()))[1]
        same = [r for r in offered if r != ref and menu.chat_model(r.partition(":")[2])
                and menu.family(r.partition(":")[2])[0] == fam and not self.retired(r)]
        if same:
            return max(same, key=lambda r: (menu.family(r.partition(":")[2])[1], -len(r)))
        try:
            auto = self._role_chain(role)
        except KeyError:
            auto = []
        for r in auto:
            if r != ref and self.available(r)[0] and not self.retired(r):
                return r
        return None

    def newest(self, ref: str) -> str | None:
        """A name without a version ("cliproxy:claude-opus") -> the newest of that family the provider offers now, so a
        setting doesn't stay on the version that was new when it was written (#1657). A name with a version, or one the
        provider has as it is, is returned as written. None: the provider has nothing of the family."""
        provider, _sep, model = ref.partition(":")
        fam, version, _variants = menu.family(model)
        if version or not fam:
            return ref
        offered = self.current_models(provider)
        nothing = None
        if offered is None:  # not known yet (the proxy is still starting): the names in the config stand in
            offered = set(getattr(self.providers_cfg.get(provider), "models", None) or ())
            if not offered:  # nor those: a name ALICE doesn't know may well be there, so it is asked as it is written
                offered, nothing = set(order.KNOWN.get(provider, ())), ref
        if model in offered:
            return ref
        if provider == "openrouter":  # a name stands for the free one; a paid model is written out
            offered = {m for m in offered if m.endswith(":free")}
        for m in order.of_family(model, offered):
            r = f"{provider}:{m}"
            if menu.chat_model(m) and not menu.disguised(m) and not self.is_hidden(r) and not self.retired(r):
                return r
        return nothing

    def hidden(self) -> set[str]:
        """Models and providers hidden from the UI ([agent] hidden_models): not used in automatic chains."""
        return {str(x) for x in self.config.agent.get("hidden_models") or []}

    def is_hidden(self, ref: str) -> bool:
        return _hidden_match(ref, self.hidden())

    def set_hidden(self, name: str, hidden: bool) -> list[str]:
        cur = [str(x) for x in self.config.agent.get("hidden_models") or []]
        cur = [x for x in cur if x != name] + ([name] if hidden else [])
        self.config.data.setdefault("agent", {})["hidden_models"] = cur
        return cur

    CATALOG_TTL = 600.0  # live catalog cache: opening the menu must not hit every provider
    CATALOG_RETRY = 60.0  # an unreadable catalog is tried again after this long, not on every menu open
    CATALOG_TIMEOUT = 8.0  # a stuck provider must not hold the menu for minutes

    def _fetch_catalog(self, name: str) -> list[dict[str, Any]]:
        """The catalog is read on a throwaway client with a short timeout, not on the shared chat client: on a
        timeout the request is really cut off instead of trailing behind and keeping the chat client busy. The
        provider's own API style is used (including ones that are not OpenAI-compatible, like Anthropic)."""

        pc = self.providers_cfg[name]
        if pc.kind == "anthropic":
            from alice.providers.anthropic_api import AnthropicProvider

            client = AnthropicProvider(pc, timeout=self.CATALOG_TIMEOUT)
        else:
            client = OpenAICompatProvider(pc, timeout=self.CATALOG_TIMEOUT)
        try:
            return client.list_models()
        finally:
            close = getattr(client, "close", None)
            if close:
                close()

    def usable(self) -> list[str]:
        """The models of every job's order that can take an agent's work now; one that rests for a moment counts."""
        out: list[str] = []
        for job in order.JOBS:
            try:
                out += self._role_chain(job)
            except KeyError:
                continue
        return [r for r in dict.fromkeys(out) if r not in order.RANDOM_ROUTERS and r not in self.no_tools
                and not self.manual_only(r) and ((why := self.available(r))[0] or COOLING_RX.search(why[1]))]

    def worker_models(self, ref: str, most: int = 4) -> list[str]:
        """Other current models of the same provider, for the cheaper stages of a workflow. Only from the catalog that
        was already read: this runs while a message is being sent."""
        provider, _sep, model = ref.partition(":")
        rows = [{"ref": r, "model": r.partition(":")[2], "ok": self.available(r)[0], "hidden": self.is_hidden(r)}
                for r in sorted((self._catalog_cache.get(provider) or (0, ()))[1], key=_shown_first)
                if not menu.disguised(r.partition(":")[2])]
        entry = {"name": provider, "enabled": True, "hidden": False, "models": rows,
                 "native": getattr(self.providers_cfg.get(provider), "kind", "") == "anthropic"}
        menu.mark([entry])
        return [r["ref"] for r in rows if r["main"] and r["ok"] and r["model"] != model][:most]

    def _catalog_refs(self, names: list[str]) -> set[str]:
        """The providers' chat models from cache. A catalog that was never read is read now, in parallel (the first
        open after start); a stale one is used as it is and read again in the background, so opening the model menu
        or Settings → Models never waits on a provider. If one cannot be read the error goes to the log and a later
        open retries."""
        now = time.monotonic()
        refs: set[str] = set()
        missing, stale = [], []
        for name in names:
            hit = self._catalog_cache.get(name)
            if hit is None:
                missing.append(name)
                continue
            refs.update(hit[1])
            if now - hit[0] >= self.CATALOG_TTL:
                stale.append(name)
        if stale:
            self._refresh_catalogs_later(stale)
        if missing:
            refs.update(self._read_catalogs(missing))
        return refs

    def _refresh_catalogs_later(self, names: list[str]) -> None:
        with self._catalog_lock:
            names = [n for n in names if n not in self._catalog_busy]
            self._catalog_busy.update(names)
        if not names:
            return

        def run() -> None:
            try:
                self._read_catalogs(names)
            finally:
                with self._catalog_lock:
                    self._catalog_busy.difference_update(names)

        threading.Thread(target=run, daemon=True, name="alice-catalogs").start()

    def catalogs_refreshing(self) -> bool:
        """Is a provider catalog being read in the background? The Models page asks again once it is done."""
        from alice.app.cliproxy import catalog_refreshing

        return bool(self._catalog_busy) or catalog_refreshing()

    def wait_catalogs(self, timeout: float = 5.0) -> None:
        """Wait for background catalog reads to finish (tests, and a caller that wants the fresh list)."""
        end = time.monotonic() + timeout
        while self._catalog_busy and time.monotonic() < end:
            time.sleep(0.01)

    def _listed(self) -> list[str]:
        """The providers whose model list ALICE reads: they have a key and no fixed list."""
        return [name for name, pc in self.providers_cfg.items()
                if pc.enabled and not pc.models and name not in ("ollama", "cliproxy", "chatgpt")]

    def read_lists(self, names: list[str] | None = None) -> None:
        """Read the providers' model lists in the background: once a day, and when a key or a server is added."""
        self._refresh_catalogs_later(self._listed() if names is None else [n for n in names if n in self._listed()])

    def catalog_errors(self) -> dict[str, str]:
        """The providers whose model list couldn't be read, and why."""
        return dict(self._catalog_error)

    def _read_catalogs(self, names: list[str]) -> set[str]:
        """Read the given providers' catalogs in parallel with a short timeout and cache them."""
        import concurrent.futures

        now = time.monotonic()
        refs: set[str] = set()
        pool = concurrent.futures.ThreadPoolExecutor(max_workers=len(names))
        futs = {pool.submit(self._fetch_catalog, name): name for name in names}
        try:
            done, not_done = concurrent.futures.wait(futs, timeout=self.CATALOG_TIMEOUT + 2)
        finally:
            pool.shutdown(wait=False, cancel_futures=True)
        # An unreadable catalog is remembered for a minute: a local server that is off (llama.cpp) is refused only
        # after ~2 s on Windows, and the model menu waited that long on every open.
        miss_until = now - self.CATALOG_TTL + self.CATALOG_RETRY
        for fut in not_done:
            name = futs[fut]
            self._log(f"catalog unreadable ({name}): timeout")
            self._catalog_error[name] = _("no answer")
            self._catalog_cache[name] = (miss_until, self._catalog_cache.get(name, (0.0, set()))[1])
        for fut in done:
            name = futs[fut]
            try:
                models = fut.result()
            except Exception as e:  # noqa: BLE001 - an unreadable catalog must not close the menu
                self._log(f"catalog unreadable ({name}): {e}")
                self._catalog_error[name] = _short_error(str(e))
                self._catalog_cache[name] = (miss_until, self._catalog_cache.get(name, (0.0, set()))[1])
                continue
            self._catalog_error.pop(name, None)
            got = {f"{name}:{m}" for m in order.listed(name, models)}
            ids = {str(m.get("id") or m.get("name") or "").removeprefix("models/") for m in models
                   if isinstance(m, dict)} - {""}
            self._catalog_cache[name] = (now, got)
            if ids:
                self._catalog_ids[name] = ids  # what retired() checks: everything listed, not only chat models
            refs.update(got)
        if self._real_clients and self._catalog_ids:
            saved = {} if order.age(self.lists) > order.FORGET else dict(self.lists.get("catalog") or {})
            self.lists = {"read_ts": time.time(), "catalog": {**saved, **{k: sorted(v) for k, v in self._catalog_ids.items()}}}
            order.save_lists(self.lists["catalog"], self.lists_path)
        return refs

    def catalog_view(self) -> list[dict[str, Any]]:  # noqa: C901
        """All known models grouped by provider: what each one lists, and what the orders and the user's picks name."""
        refs: set[str] = {r for chain in self.role_overrides.values() for r in chain}  # mark chosen model
        for name, pc in self.providers_cfg.items():
            # Paid/manual models (Claude API) and user-added custom providers (e.g. 'evren') with an explicit models list
            if (not pc.auto or pc.custom) and pc.enabled and pc.models:
                models = list(pc.models)
                if (name == "cliproxy" or name.startswith("cliproxy-")) and getattr(self, "_real_clients", False):
                    # config lists a few proxy models by name; an account may not have them (gpt-6.1-terra on a plan
                    # without it): offering them ended in "unknown provider for model". The proxy's list decides.
                    served = set(self._proxy_models())
                    if served:  # empty: the proxy is off, keep the configured list
                        models = [m for m in models if m in served]
                refs.update(f"{name}:{m}" for m in models)
        if getattr(self, "_real_clients", False):
            # Every provider without a fixed model list contributes its live catalog, read again after a while and not
            # on every open. Of OpenRouter's hundreds of models only the free ones.
            refs.update(self._catalog_refs(self._listed()))
        proxies = [name for name, pc in self.providers_cfg.items()
                   if pc.enabled and (name == "cliproxy" or name.startswith("cliproxy-"))]
        if proxies and getattr(self, "_real_clients", False):
            # real model list of the accounts connected to the proxy (Kimi, Antigravity, new accounts), and a request
            # to the proxy to look for models released since it last read its catalog
            from alice.app import cliproxy

            cliproxy.refresh_catalog()
            offered = cliproxy.tidy_models(self._proxy_models())
            for name in proxies:
                # The proxy's native Claude endpoint (kind = "anthropic") serves the Claude accounts' models.
                native = self.providers_cfg[name].kind == "anthropic"
                refs.update(f"{name}:{m}" for m in offered if not native or cliproxy.model_group(m)[0] == "claude")
        cg = self.providers_cfg.get("chatgpt")
        if cg is not None and cg.auth == "chatgpt" and cg.enabled:
            from alice.providers.chatgpt import cached_models, ensure_models

            ensure_models(cg)  # read in background if missing or old; menu shows it on next open
            refs.update(f"chatgpt:{m}" for m in cached_models())
        for role in self.config.roles:
            refs.update(self._role_chain(role))  # also where a model is picked by hand: it is one click away again
        hidden = self.hidden()
        pins = {r for chain in self.role_overrides.values() for r in chain}
        refs = {r for r in refs if not menu.disguised(r.partition(":")[2])}
        out: list[dict[str, Any]] = []
        for name, pc in sorted(self.providers_cfg.items()):
            rows = []
            for ref in refs:
                if ref.partition(":")[0] != name:
                    continue
                gone = ref in self.dead_models or self.retired(ref)
                if gone and ref not in pins:
                    continue  # the provider no longer offers it: not a choice any more
                ok, why = self.available(ref)
                rows.append({"ref": ref, "model": ref.partition(":")[2],
                             "status": _("no longer offered") if gone else reason_text(why), "ok": ok and not gone,
                             "hidden": ref in hidden or (_hidden_match(ref, hidden) and name == "cliproxy"),
                             "retired": gone, "vision": self.supports_vision(ref)})
            rows.sort(key=lambda x: _shown_first(x["ref"]))
            entry = {"name": name, "enabled": bool(pc.enabled), "hidden": name in hidden,
                     "key": pc.api_key_env, "models": rows, "native": pc.kind == "anthropic"}
            if not rows and pc.enabled:
                # Added, but its models can't be listed: say why instead of leaving it out.
                if self._catalog_error.get(name):
                    entry["error"] = self._catalog_error[name]
            if pc.auth == "chatgpt":
                from alice.providers.chatgpt import limit_note, models_error, models_state

                # State is read first, then the error. If the background list request finished between the two reads
                # (used to read the error first), both looked empty: the menu showed neither models nor error.
                state = models_state() if pc.enabled and not rows else ""
                entry.update(key=_("ChatGPT sign-in"), note=limit_note() if pc.enabled else "",
                             error=models_error() if pc.enabled and not rows else "",
                             loading=state == "loading")
            out.append(entry)
        out = self._split_proxy(out, hidden)
        menu.mark(out, keep=set(self.role_overrides.get("brain") or ()))
        return out

    @staticmethod
    def _split_proxy(out: list[dict[str, Any]], hidden: set[str] | None = None) -> list[dict[str, Any]]:
        """Split the Claude Code proxy's models by provider (Claude, ChatGPT, Kimi, Gemini, Antigravity...)
        instead of one single "cliproxy" pile. If the proxy has a standalone ChatGPT (codex) account, the group
        of the direct ChatGPT login is not shown in the menu: the same account used to appear under two separate
        "ChatGPT" headings, half under one and half under the other.

        Antigravity accounts may expose Claude & GPT models under Antigravity's own quota; model_group() uses
        the owned_by mapping to attribute those to the "antigravity" group, so they are not mixed with separate
        Claude/ChatGPT subscriptions."""
        idx = next((i for i, e in enumerate(out) if e["name"] == "cliproxy"), None)
        if idx is None or not out[idx]["models"]:
            return out
        from alice.app.cliproxy import model_group

        proxy = out.pop(idx)
        # Only hide the direct ChatGPT login group when a standalone codex subscription exists
        # (not when Claude/GPT models come from Antigravity).
        if any(model_group(row["model"])[0] == "codex" for row in proxy["models"]):
            out[:] = [e for e in out if e["name"] != "chatgpt"]
            idx = min(idx, len(out))
        groups: dict[str, dict[str, Any]] = {}
        for row in proxy["models"]:
            gid, label, pattern = model_group(row["model"])
            g = groups.setdefault(gid, {**{k: v for k, v in proxy.items() if k not in ("models", "error")},
                                         "name": pattern or "cliproxy", "label": label, "via": "cliproxy",
                                         "models": []})
            g["models"].append(row)
        for g in groups.values():
            g["hidden"] = bool(proxy["hidden"] or g["name"] in (hidden or set()))
        out[idx:idx] = list(groups.values())
        return out

    def retired_pins(self) -> list[dict[str, Any]]:
        """Models picked by hand that the provider no longer offers, each with a suggested replacement: the Models page
        warns about them instead of letting the next message fail."""
        out = []
        for role, chain in sorted(self.role_overrides.items()):
            ref = (chain or [None])[0]
            if ref and (ref in self.dead_models or self.retired(ref)):
                out.append({"role": role, "ref": ref, "suggest": self.replacement(ref, role)})
        return out

    def _log(self, line: str) -> None:
        """Write provider errors to ~/.alice/providers.log (once it passes 1 MB, one old copy is kept)."""
        if self.log_path is None:
            return
        try:
            self.log_path.parent.mkdir(parents=True, exist_ok=True)
            if self.log_path.exists() and self.log_path.stat().st_size > 1_000_000:
                self.log_path.replace(self.log_path.with_suffix(".log.1"))
            with open(self.log_path, "a", encoding="utf-8") as f:
                # Provider keys must never end up in the log file (the error text may have echoed them).
                keys = [k for pc in self.providers_cfg.values() for k in getattr(pc, "api_keys", None) or []]
                f.write(f"{time.strftime('%Y-%m-%d %H:%M:%S')} {' '.join(redact(line, *keys).split())}\n")
        except OSError:
            pass  # logging must not break a request

    def _log_cache(self, role: str, ref: str, usage: dict[str, Any] | None, messages: list[dict[str, Any]],
                   tools: list[dict[str, Any]] | None) -> None:
        """One line per successful request in ~/.alice/logs/cache.log: how much of the prompt was read from / written
        to the cache. providers.log only kept errors, so prefix breaks (whole context rewritten) were invisible.
        Columns: time role ref prompt cached write msgs tools tools_hash system_hash."""
        if self.log_path is None:
            return
        try:
            import hashlib

            u = usage or {}
            prompt = int(u.get("prompt_tokens") or u.get("input_tokens") or 0)
            names = ",".join(str((t.get("function") or t).get("name") or "") for t in tools or [])
            sys0 = messages[0].get("content") if messages and messages[0].get("role") == "system" else ""
            h = lambda s: hashlib.sha1(str(s).encode("utf-8", "replace")).hexdigest()[:8]  # noqa: E731
            path = self.log_path.parent / "cache.log"
            path.parent.mkdir(parents=True, exist_ok=True)
            if path.exists() and path.stat().st_size > 2_000_000:
                path.replace(path.with_suffix(".log.1"))
            with open(path, "a", encoding="utf-8") as f:
                f.write(f"{time.strftime('%Y-%m-%d %H:%M:%S')} {role} {ref} prompt={prompt} "
                        f"cached={cached_tokens(u)} write={cache_write_tokens(u)} msgs={len(messages)} "
                        f"tools={len(tools or [])} th={h(names)} sh={h(sys0)}\n")
        except (OSError, TypeError, ValueError, AttributeError):
            pass  # cache diagnostics must not break a request

    def client(self, provider: str) -> Any:
        if provider not in self._clients:
            from alice.providers.keypool import client_for

            self._clients[provider] = client_for(self.providers_cfg[provider], self._factory,
                                                 str(self.config.agent.get("key_strategy") or "round-robin"))
        return self._clients[provider]

    def warm_up(self, chain: list[str]) -> str:
        """Open the connection of the first model in `chain` that can be used now, ahead of its request (#1600). Sends
        nothing and counts as no use; a model that rests or is out of quota is passed over. The model, "" if none."""
        for ref in chain:
            if self.available(ref)[0]:
                p, model = parse_ref(ref)
                warm = getattr(self.client(p), "warm_up", None)
                return ref if callable(warm) and warm(model) else ""
        return ""

    def warmed(self, provider: str, since: float) -> bool:
        """Did a request to `provider` start on a connection opened ahead, since the monotonic time `since`?"""
        return float(getattr(self._clients.get(provider), "warmed_at", 0.0) or 0.0) >= since

    def client_with_key(self, provider: str, key: str) -> Any:
        """A client of its own for one key, outside the pool, so a key can be tried before it is saved (#1147)."""
        import dataclasses

        return self._factory(dataclasses.replace(self.providers_cfg[provider], key_override=key))

    def key_status(self) -> dict[str, list[dict[str, Any]]]:
        """Key status of providers with more than one key (for the Anahtarlar (Keys) page in the UI)."""
        from alice.config import mask_secret
        from alice.providers.keypool import is_pool

        out: dict[str, list[dict[str, Any]]] = {}
        for name, pc in self.providers_cfg.items():
            keys = pc.api_keys
            if len(keys) < 2:
                continue
            c = self._clients.get(name)
            if is_pool(c) and len(c.keys) == len(keys):
                out[name] = c.status()
            else:
                out[name] = [{"index": i + 1, "preview": mask_secret(k), "state": "ready", "uses": 0, "errors": 0,
                              "waiting": {}, "error": ""} for i, k in enumerate(keys)]
        return out

    def reload_providers(self, name: str | None = None) -> None:
        """When a key or provider is added or removed: re-read the settings and rebuild the client from scratch."""
        self.providers_cfg = self.config.providers()
        for n in [name] if name else list(self._clients):
            c = self._clients.pop(n, None) if n else None
            close = getattr(c, "close", None)
            if callable(close):
                try:
                    close()
                except Exception:  # noqa: BLE001
                    pass
            if n:
                self.reopen(n)

    def reopen(self, provider: str) -> None:
        """A new key, or another sign-in: what its models rested for no longer counts."""
        self.dead_providers.discard(provider)
        mine = (provider + ":", provider + "-") if provider == "cliproxy" else (provider + ":",)
        for ref in [r for r in self.cooldown_until if r.startswith(mine) and self.cooldown_kind.get(r) != "gone"]:
            self.cooldown_until.pop(ref, None)
            self.cooldown_kind.pop(ref, None)
            self.strikes.pop(ref, None)
        self._save_cooldowns(mine)  # or a restart read the old wait back and closed the model again
        self._told = {s for s in self._told if s != provider and not s.startswith(mine)}

    def close(self) -> None:
        """Close the opened provider clients (their HTTP connection pools). They are reopened if used later."""
        while self._clients:
            _name, c = self._clients.popitem()
            close = getattr(c, "close", None)
            if callable(close):
                try:
                    close()
                except Exception:  # noqa: BLE001 - errors on close do not matter
                    pass

    def supports_vision(self, ref: str) -> bool:
        p, m = parse_ref(ref)
        pc = self.providers_cfg.get(p)
        if pc is None or ref in self.no_vision:
            return False
        known = reasoning_caps.info(self, ref)
        if known.get("vision_source") == "manual":
            return bool(known["vision"])  # the user's [models."ref"] vision wins over the patterns
        # vision_models patterns, or the provider's own model list (#1227). The shipped table alone is not enough:
        # it knows the model, and a server can run a text-only build of it.
        return pc.supports_vision(m) or (known.get("vision_source") == "server" and bool(known.get("vision")))

    def available(self, ref: str, now: float | None = None, pinned: bool = False) -> tuple[bool, str]:
        """pinned: the user picked this model by hand. Cooldown and per-session disabling only affect the automatic
        order; a manually chosen model is still tried on every request (timeouts used to block it for minutes)."""
        now = time.monotonic() if now is None else now
        try:
            p, _model = parse_ref(ref)
        except ValueError as e:
            return False, str(e)
        pc = self.providers_cfg.get(p)
        if pc is None:
            return False, "unknown provider"
        if not pc.enabled:
            return False, f"no {pc.api_key_env}"
        if pinned:
            return True, "ready (chosen by hand)"
        if p in self.dead_providers:
            return False, "provider off (auth)"
        if ref in self.dead_models:
            return False, "model not found"
        until, _kind = self.rest(ref)
        if until > now:
            return False, f"cooling down ({int(until - now)} s)"
        return True, "ready"

    def rest(self, ref: str) -> tuple[float, str]:
        """(until when the model rests (monotonic), why): its own rest or that of its account or sign-in."""
        keys = [ref, service_key(ref)] + ([account_key(ref.partition(":")[0])] if ref.endswith(":free") else [])
        key = max(keys, key=lambda k: self.cooldown_until.get(k, 0.0))
        return self.cooldown_until.get(key, 0.0), self.cooldown_kind.get(key, "")

    def context_limit(self, ref: str) -> int:
        """The model's context window: its own value if known, else the provider setting (see context.py)."""
        p, model = parse_ref(ref)
        pc = self.providers_cfg.get(p)
        known = reasoning_caps.info(self, ref)  # detected from the provider's model list, or the shipped table (#1227)
        size = {known.get("context_source"): known.get("context")}
        return context.context_limit(pc.max_input_tokens if pc else 32000, model, self.size_limit.get(ref),
                                     provider_set=pc.max_input_tokens_set if pc else True, listed=size.get("server"),
                                     table=size.get("database"), manual=size.get("manual"))

    def tools_off(self, ref: str) -> bool:
        """The model can't take tools: it rejected them this session, or the user said so ([models."ref"] tools)."""
        return ref in self.no_tools or reasoning_caps.override(self, ref).get("tools") is False

    def light_first_data(self, role: str) -> float:
        """The shorter first-data limit for a light role's models, 0 for any other role or when it is turned off."""
        if role not in LIGHT_ROLES:
            return 0.0
        try:
            secs = float((self.config.data.get("routing", {}) or {}).get("light_first_data", 0) or 0)
        except (TypeError, ValueError):
            return 0.0
        return max(secs, 0.0)

    def first_available(self, role: str) -> str | None:
        # The model picked for this chat counts even while it cools down, as in chat(): otherwise a vision check
        # could look at a fallback (e.g. a local model without vision) instead of the model that will answer.
        chosen = self._picked(role)
        for ref in self.chain(role):
            if self.available(ref, pinned=ref in chosen)[0]:
                return ref
        return None

    def _picked(self, role: str) -> set[str]:
        """The model picked by hand for a role: it is asked even while it rests. A longer override is an order the code
        built (a routed turn, a project agent's), and its models rest like in any other: they used to count as picked,
        so an agent's every step tried the same full or signed-out models again."""
        refs = self.role_overrides.get(role) or []
        return set(refs) if len(refs) == 1 and role not in AUTOMATIC_ROLES else set()

    def model_for(self, role: str = "brain") -> str:
        """The model that serves `role` here (#1213): the one picked for it (in a chat, the chat's own model), else the
        one that answered last, else the first ready one of its order. Whatever asks "which model serves this chat"
        (the vision check, the context limit, the effort levels, the prompt budget) reads this."""
        try:
            picked = self.role_overrides.get(role)
            if picked:
                return picked[0]
            return self.last_ref.get(role) or self.first_available(role) or ""
        except KeyError:
            return ""

    # --------------------------------------------------------------------- chat
    def chat(
        self,
        role: str,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]] | None = None,
        temperature: float | None = None,
        max_tokens: int | None = None,
        response_format: dict[str, Any] | None = None,
        stream: "StreamSink | None" = None,
        gemini_extra: dict[str, Any] | None = None,
        cache: dict[str, Any] | None = None,
        trace: Any = None,
    ) -> ChatResult:
        """If stream is given, the reply flows piece by piece into stream.on_delta. If a model fails mid-stream,
        stream.on_reset() is called and the next model starts over.
        cache: prompt cache hints for clients that place markers themselves (Claude API): {"ttl": "5m"|"1h",
        "mode": "write"|"read_only"|"none"}. Other providers ignore them.
        A streamed light turn asks a second model beside a slow first one ([routing] hedge_after, #1585).
        trace: a traces.CallScope ([traces] on): every model the request goes to is recorded as an attempt (#1779)."""
        kw: dict[str, Any] = dict(tools=tools, temperature=temperature, max_tokens=max_tokens,
                                  response_format=response_format, gemini_extra=gemini_extra, cache=cache)
        if trace is not None:
            kw["trace"] = trace
        after = self.hedge_after(role) if stream is not None else 0.0
        if not after or stream is None:
            return self._ask_chain(role, messages, stream=stream, **kw)
        from alice.providers.race import Race

        est = estimate_tokens(messages, tools)

        def second(silent: str) -> Callable[[Any], ChatResult] | None:
            ref = self.second_model(role, silent, est, bool(tools), _has_images(messages))
            if not ref:
                return None
            self._log(f"{role} {silent}: nothing for {after:g} s, asking {ref} beside it")
            return lambda lane: self._ask_chain(role, messages, stream=lane, only=ref, **kw)

        def lost(ref: str, winner: str) -> None:
            # The request was made, so it counts; the model did nothing wrong, so it gets no strike and no rest.
            self.usage.record(ref, {"prompt_tokens": est}, ok=True)
            self._log(f"{role} {ref}: cancelled, {winner} answered first")

        return Race(stream, after).run(lambda lane: self._ask_chain(role, messages, stream=lane, **kw), second, lost)

    def hedge_after(self, role: str) -> float:
        """Seconds of silence after which a light role's turn asks a second model, 0 = never. A model picked by hand
        for the role answers alone."""
        if role not in LIGHT_ROLES or (role not in AUTOMATIC_ROLES and self.role_overrides.get(role)):
            return 0.0
        try:
            secs = float((self.config.data.get("routing", {}) or {}).get("hedge_after", 0) or 0)
        except (TypeError, ValueError):
            return 0.0
        return secs if 0 < secs < 60 else 0.0

    def second_model(self, role: str, silent: str, est: int, tools: bool, images: bool = False) -> str:
        """The model to ask beside `silent`: the next of the chain that can take the request now, another provider's
        first, and only one that costs nothing extra unless [routing] hedge_paid is on. "" = none."""
        from alice.providers.race import may_hedge

        paid = (self.config.data.get("routing", {}) or {}).get("hedge_paid", False) is True
        chain = self.chain(role)
        later = chain[chain.index(silent) + 1:] if silent in chain else chain
        fits = [r for r in later if r != silent and self.available(r)[0]
                and (paid or may_hedge(r, self.providers_cfg.get(r.partition(":")[0])))
                and est <= min(self.context_limit(r), self.size_limit.get(r, 10**9)) and not (tools and self.tools_off(r))
                and not (images and not self.supports_vision(r))]
        other = [r for r in fits if r.partition(":")[0] != silent.partition(":")[0]]
        return (other or fits or [""])[0]

    def _ask_chain(
        self,
        role: str,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]] | None = None,
        temperature: float | None = None,
        max_tokens: int | None = None,
        response_format: dict[str, Any] | None = None,
        stream: Any = None,
        gemini_extra: dict[str, Any] | None = None,
        cache: dict[str, Any] | None = None,
        only: str = "",
        trace: Any = None,
    ) -> ChatResult:
        """chat() without the second model: the models of the chain one after another. `only`: that model, once."""
        if not self._lists_checked:
            self._lists_checked = True
            if self._real_clients and order.age(self.lists) > order.MAX_AGE:
                self.read_lists()
        chain = [only] if only else self.chain(role)
        trying = getattr(stream, "trying", None)  # one of two lanes (alice/providers/race.py)
        chosen = self._picked(role)
        built = not chosen and bool(self.role_overrides.get(role))
        est = estimate_tokens(messages, tools)
        light = self.light_first_data(role)
        attempts = 0
        failed: list[str] = []
        relaxed = False  # every model of a built chain was resting: try the resting ones once anyway
        while True:
            errors: list[str] = []
            tried = False
            now = time.monotonic()
            for i, ref in enumerate(chain):
                if stream is not None and stream.cancelled():
                    traces.done(trace, "cancelled")
                    raise StreamCancelled()
                ok, why = self.available(ref, now, pinned=ref in chosen)
                if not ok and relaxed and why.startswith("cooling down"):
                    ok = True
                if not ok:
                    errors.append(f"{ref}: {why}")
                    traces.skip(trace, ref, why)
                    continue
                tried = True
                p, model = parse_ref(ref)
                pc = self.providers_cfg[p]
                limit = self.context_limit(ref)
                if est > limit:
                    errors.append(f"{ref}: request ~{est} tokens, model limit {limit}")
                    traces.skip(trace, ref, errors[-1].partition(": ")[2])
                    continue
                if tools and self.tools_off(ref):
                    errors.append(f"{ref}: does not support tools")
                    traces.skip(trace, ref, errors[-1].partition(": ")[2])
                    continue
                if est > self.size_limit.get(ref, 10**9):
                    errors.append(f"{ref}: request ~{est} tokens, this model earlier rejected anything over "
                                  f"~{self.size_limit[ref]}")
                    traces.skip(trace, ref, errors[-1].partition(": ")[2])
                    continue
                if trying is not None and not trying(ref):
                    errors.append(f"{ref}: asked beside this one already")
                    traces.skip(trace, ref, errors[-1].partition(": ")[2])
                    continue
                vision = self.supports_vision(ref)
                if not vision and _has_images(messages):
                    # Say why pictures were left out: a whole day of "I can't see it" went unexplained (#1211).
                    why = ("rejected an image earlier this session" if ref in self.no_vision
                           else "not in vision_models")
                    self._log(f"{role} {ref}: images dropped ({why})")
                msgs = clean_messages(fit_messages(fix_messages(messages)) if vision else strip_images(messages),
                                      gemini=is_gemini(pc), claude=pc.kind == "anthropic")
                client = self.client(p)
                # If the model lacks the selected level, use the nearest supported one (survives a model switch).
                # Thinking rules follow the API format, not the provider's name: a second Claude endpoint
                # ([providers.cliproxy-claude] kind = "anthropic") speaks output_config.effort like the Claude API.
                # Capabilities are detected per model (reasoning_caps.py); the first request to a model waits a moment
                # for them, so a local template that thinks at "high" by default never gets a request without them.
                rcaps = reasoning_caps.caps(self, ref, wait=2.0)
                think = ({} if ref in self.no_thinking
                         else thinking.request_fields(rcaps, *thinking.resolve(rcaps, self.thinking_level(role))))
                extra = {**think, **(self.config.model_extra(ref) or {})}  # hand-written model settings come first
                if gemini_extra and is_gemini(pc):  # e.g. reasoning_effort: only settings Gemini understands
                    extra.update(gemini_extra)
                latch = (cache or {}).get("latch")
                if isinstance(latch, dict) and ref in self.no_thinking:
                    latch.pop(ref, None)  # the model rejected the thinking settings: never put them back
                elif isinstance(latch, dict):
                    # Sticky effort: the thinking/effort settings are part of the prompt cache key (Claude renders them
                    # into the prompt; changing output_config.effort invalidates the message cache, on some models the
                    # tool and system cache too). Once a conversation has sent them to a model, it keeps sending the
                    # same values to that model, even if routing moves the turn to a role with another level. The agent
                    # clears the latch when the user changes the level or the conversation is compacted.
                    keys = [k for k in CACHE_KEY_SETTINGS if k in extra or k in latch.get(ref, {})]
                    if ref in latch:
                        for k in keys:
                            if k in latch[ref]:
                                extra[k] = latch[ref][k]
                            else:
                                extra.pop(k, None)
                    else:
                        latch[ref] = {k: extra[k] for k in keys if k in extra}
                if cache and pc.kind == "anthropic":
                    if cache.get("ttl"):
                        extra["_cache_ttl"] = cache["ttl"]
                    if cache.get("mode"):
                        extra["_cache_mode"] = cache["mode"]
                    if cache.get("context_edit"):
                        extra["_context_edit"] = cache["context_edit"]
                # Request settings that are part of the cache key (for the cache break detector).
                self.last_settings[role] = {k: v for k, v in extra.items() if not str(k).startswith("_")}
                out = max(max_tokens, self.out_floor.get(ref, 0)) if max_tokens else None
                kw = dict(tools=tools, temperature=temperature, max_tokens=out,
                          response_format=response_format, extra=extra or None)
                emitted = [False]
                # A light turn moves on from a model that is slow to start (#1551). The last model that can still be
                # tried keeps the usual limit, so a chain of slow models still answers; a provider's own
                # first_data_timeout (local servers) is left alone.
                cap = 0.0
                if light and not pc.first_data_timeout and any(
                        self.available(r, now, pinned=r in chosen)[0] for r in chain[i + 1:]):
                    cap = light

                def call(kw=kw, client=client, model=model, msgs=msgs, emitted=emitted, cap=cap):
                    if stream is not None and hasattr(client, "chat_stream"):
                        def on_delta(piece: str, _flag=emitted, _sink=stream) -> None:
                            _flag[0] = True
                            _sink.on_delta(piece)

                        extra_kw = {"on_tool": stream.on_tool} if hasattr(stream, "on_tool") else {}
                        if hasattr(stream, "on_call") and _accepts(client.chat_stream, "on_call"):
                            extra_kw["on_call"] = stream.on_call  # finished tool call reported before the reply ends
                        if cap and _accepts(client.chat_stream, "first_data"):
                            extra_kw["first_data"] = cap
                        r = client.chat_stream(model, msgs, on_delta, cancel=stream.cancelled,
                                               on_reasoning=getattr(stream, "on_reasoning", None), **extra_kw, **kw)
                        if not r.usage:
                            r.usage = {"prompt_tokens": est, "completion_tokens": int(len(r.text) / 3.5)}
                        return r
                    r = client.chat(model, msgs, **kw)
                    if stream is not None and r.text:
                        stream.on_delta(r.text)
                    return r

                # Each request to a model is one traced attempt, the same model's retry included (#1779). The box holds
                # the open attempt and whether it ended in an answer (one rejected later is closed again as an error).
                box: list[Any] = [None, False]
                run: Callable[..., ChatResult] = call
                if trace is not None:
                    def traced(retry: bool = False, _call=call, _ref=ref, _kw=kw, _box=box, _emitted=emitted) -> ChatResult:
                        prev = _box[0]
                        effort = {k: v for k, v in (_kw.get("extra") or {}).items() if not str(k).startswith("_")}
                        att = _box[0] = traces.start(trace, _ref, effort, prev.id if retry and prev is not None else "")
                        _box[1] = False
                        try:
                            r = _call()
                        except ProviderError as e:
                            traces.end(att, "interrupted" if _emitted[0] else "error", error=e)
                            raise
                        except BaseException as e:
                            gone = isinstance(e, StreamCancelled) or (stream is not None and stream.cancelled())
                            traces.end(att, "cancelled" if gone else "error", error=e)
                            raise
                        traces.end(att, "success", r)
                        _box[1] = True
                        return r

                    run = traced

                refused: tuple[list[str], str] | None = None
                try:
                    try:
                        res = run()
                    except ProviderError as e:
                        if emitted[0]:
                            raise
                        if think and e.kind == "bad_request" and "refused the request" not in str(e):  # a refusal is about the words
                            # Provider rejected the thinking parameter: don't send it again, retry without it.
                            refused = (list(think), str(e).removeprefix(f"[{e.kind}] "))
                            self._log(f"{ref} rejected the thinking setting ({e}); retrying without it")
                            kw["extra"] = {k: v for k, v in extra.items() if k not in think} or None
                        elif (e.kind == "too_large" and "max_tokens" in str(e) and out
                              and min(8192, max(out * 4, 1024)) > out):
                            # Cerebras qwen (thinking model) used up the small output budget and came back empty;
                            # the input isn't large, so widen the budget, retry this model once more, and remember it.
                            self.out_floor[ref] = min(8192, max(out * 4, 1024))
                            kw["max_tokens"] = self.out_floor[ref]
                            self._log(f"{ref} could not finish within max_tokens={out}; retrying with "
                                      f"{kw['max_tokens']}")
                        else:
                            raise
                        res = run(True) if trace is not None else run()
                        if refused:  # not before: a 400 about the tools or a picture isn't about the thinking setting
                            self.no_thinking.add(ref)
                        if refused and self._real_clients:
                            # The same request without the fields went through: it was the setting, not the input.
                            # Remember that past a restart, so a model behind a strict server is not asked again.
                            reasoning_caps.reject(ref, pc.base_url, *refused)
                    if (self._real_clients and getattr(res, "reasoned", False) and rcaps.none
                            and not rcaps.note and ref not in self.no_thinking):
                        reasoning_caps.seen(self, ref)  # it thinks after all: offer the switch, find out how it works
                    if looks_garbled(res.text):
                        raise ProviderError("garbled", "the model produced garbled text mixing several languages")
                except ProviderError as e:
                    if box[1]:  # an answer arrived and was rejected (garbled text)
                        traces.end(box[0], "error", error=e, note="answer rejected after it arrived")
                    if getattr(stream, "lost", False):  # the other lane has the turn: whatever ended this one is no failure
                        raise StreamCancelled() from e
                    if emitted[0]:
                        stream.on_reset()
                    self.usage.record(ref, {}, ok=False)
                    errors.append(f"{ref}: {e}")
                    self._penalize(ref, p, e, tools is not None, response_format is not None, est,
                                   images=vision and _has_images(msgs))
                    self._log(f"{role} {ref} ~{est}tk HATA {e}")
                    failed.append(f"{ref} ({e.status or e.kind})")
                    if e.kind == "auth" and ref not in chosen:  # a model picked by hand says it in the chat itself
                        self._tell_signed_out(ref)
                    continue
                if getattr(stream, "lost", False):
                    traces.end(box[0], "cancelled", note="another model answered first")
                    raise StreamCancelled()  # answered, but too late: the turn belongs to the other lane
                self.usage.record(ref, res.usage, ok=True)
                self._log_cache(role, ref, res.usage, msgs, tools)
                self._answered(ref)
                # A retried same model used to be logged as "X hata verdi, X modeline geçildi" (X failed, moved to X).
                others = [f for f in failed if f.rpartition(" (")[0] != ref]
                if others:
                    # The UI shows this as a note: which model failed, and who took over.
                    msg = Note(_("{role}: {failed} failed, switched to {ref}", role=role, failed=", ".join(others[-3:]), ref=ref), "warn")
                    self.on_event(msg)
                    self._log(msg)
                self._tell_switched(ref, getattr(res, "switched", ""))
                if self.last_ref.get(role) != ref and not role.startswith(("team:", "council:")):  # the panel shows this
                    self.on_event(f"{role} -> {ref}")
                self.last_ref[role] = ref
                traces.done(trace, "success", box[0])
                return res

            if only or getattr(stream, "lost", False):
                traces.done(trace, "cancelled" if getattr(stream, "lost", False) else "error")
                raise AllProvidersFailed(role, errors)
            # All failed. Wait only if a model is paused briefly by a rate limit.
            # Pinned models (e.g. pinned_brain) or proxy pools should wait longer rather than bailing immediately.
            is_pinned = role in self.role_overrides and role in self.config.roles
            waits = [u - time.monotonic() for r, u in self.cooldown_until.items()
                     if r in chain and self.cooldown_kind.get(r) in ("rate_limit", "quota")]
            waits = [w for w in waits if w > 0]
            attempts += 1
            max_attempts = 5 if is_pinned else 3
            wait_limit = max(self.max_wait, 60.0) if is_pinned else self.max_wait
            if waits and min(waits) <= wait_limit and attempts <= max_attempts:
                w = min(waits) + 0.5
                self.on_event(Note(_("all models are busy, waiting {s} s", s=f"{w:.0f}"), "warn"))
                self.sleep(w)
                continue
            if built and not tried and not relaxed:
                # Rather than fail a turn that has resting models left, give them one more pass; gone models and
                # signed-out providers stay skipped.
                relaxed = True
                continue
            gone = [r for r in chosen if r in self.dead_models]
            if is_pinned and chosen and len(gone) == len(chosen) and self.role_overrides.get(role):
                # The hand-picked model does not exist for these accounts (CLIProxy: "unknown provider for model",
                # model_not_found): stopping with "pick another model" helped nobody. The choice is dropped and the
                # turn goes on with the automatic order; the note says why.
                self.role_overrides.pop(role, None)
                self._forget_pin(role, gone[0])
                msg = Note(_("{ref} is not offered by your accounts; switched to Automatic", ref=gone[0]), "warn")
                self.on_event(msg)
                self._log(msg)
                chain = [r for r in self.chain(role) if r not in gone]
                chosen = set()
                attempts = 0
                if chain:
                    continue
            self._log(f"{role} ALL MODELS FAILED: " + " | ".join(errors))
            traces.done(trace, "error")
            pinned_only = (is_pinned and not self.config.agent.get("pinned_fallback", False)
                           and not (role == "brain" and getattr(self, "task_fallback", False)))
            raise AllProvidersFailed(role, errors, pinned=pinned_only)

    def _forget_pin(self, role: str, ref: str) -> None:
        """A hand-picked model that the accounts don't have is forgotten everywhere: the shared router (new chats copy
        it) and [agent] pinned_<role> (the next start would pick it again)."""
        base = self.__dict__.get("_base")
        if base is not None and (base.role_overrides.get(role) or [None])[0] == ref:
            base.role_overrides.pop(role, None)
        keys = [pin_key(role)] + ([DEFAULT_MODEL_KEY] if role == "brain" else [])
        for key in keys:
            if not key or str(self.config.agent.get(key) or "") != ref:
                continue
            # the default model goes to Automatic in so many words: "" would fall back to the older pinned_brain
            value = "auto" if key == DEFAULT_MODEL_KEY else ""
            self.config.agent[key] = value
            if self._real_clients:
                try:
                    from alice.config import set_config_value

                    set_config_value("agent", key, value)
                except OSError:
                    pass  # the config file can't be written: forgotten for this run only

    def _penalize(self, ref: str, provider: str, e: ProviderError, had_tools: bool, had_format: bool,
                  est: int = 0, images: bool = False) -> None:
        """What a failure means for the next requests (the module's docstring has the rules)."""
        low = str(e).lower()
        # ---- about this request, not the model
        if e.kind == "bad_request" and images:
            if is_type_mismatch(low) or is_size_error(low):
                return  # the model can see: only the picture's label was wrong (#966), or it was too big (#1211)
            if any(w in low for w in ("image", "vision", "multimodal", "modality")):
                self.no_vision.add(ref)
                return
        if e.kind == "bad_request" and had_tools and "thought_signature" not in low and ("tool" in low or "function" in low):
            self.no_tools.add(ref)
            return
        if e.kind == "bad_request" and had_format and not had_tools:
            return
        if e.kind == "bad_request" and "refused the request" in low:
            return  # about the words
        if e.kind == "too_large" and "max_tokens" not in low:
            # e.g. Groq's free tier allows 8K tokens per minute: don't send requests this size to this model again.
            if est:
                self.size_limit[ref] = min(self.size_limit.get(ref, 10**9), int(est * 0.9))
            return
        # ---- signed out, or gone
        if e.kind == "auth":
            if _proxied(provider):
                self._rest(service_key(ref), SIGNED_OUT, "auth")
            else:
                self.dead_providers.add(provider)
            return
        if e.kind == "not_found":
            self.dead_models.add(ref)
            if e.status == 410 or any(h in low for h in _GONE_HINTS):
                self._rest(ref, GONE_SECONDS, "gone")
            return
        # ---- resting
        if e.kind == "bad_request" and not e.retry_after:
            self._rest(ref, REST, e.kind)  # likely this request's fault: a moment, and no strike
            return
        n = self.strikes[ref] = self.strikes.get(ref, 0) + 1
        long = (e.kind in ("unreachable", "garbled", "too_large") or "timed out" in low or "zaman aşımı" in low
                or (e.kind == "quota" and not _proxied(provider)))
        own = min((REST_LONG if long else REST) * 2 ** min(n - 1, 20), REST_MOST)
        pc = self.providers_cfg.get(provider)
        daily = e.kind == "quota" and getattr(e, "daily", False)
        given = seconds_until_reset(provider, pc.base_url if pc else "") if daily else e.retry_after
        # The provider's own time counts, up to a month (ChatGPT: "resets in 15 days"). One that names the same short
        # time over and over (Gemini with its quota gone: "retry in 23 s") is believed twice.
        wait = own if not given else max(float(given), 1.0, own if n > 2 else 0.0)
        self._rest(ref, min(wait, REST_POOL if _proxied(provider) else 30 * 86400), e.kind)
        if daily and provider == "openrouter" and ref.endswith(":free"):
            self._rest(account_key(provider), wait, "quota")

    def _rest(self, key: str, seconds: float, kind: str) -> None:
        self.cooldown_until[key] = time.monotonic() + seconds
        self.cooldown_kind[key] = kind
        if kind == "gone" or (kind == "quota" and seconds > REST_LONG):
            self._save_cooldowns()

    def _answered(self, ref: str) -> None:
        """It works: whatever it rested for is over, also for a model picked by hand that was tried all the same."""
        self.strikes.pop(ref, None)
        saved = False
        for key in (ref, service_key(ref)):
            self.cooldown_until.pop(key, None)
            saved = self.cooldown_kind.pop(key, None) in ("quota", "gone") or saved
            self._told.discard(key)
        self.dead_providers.discard(ref.partition(":")[0])
        if saved:
            self._save_cooldowns()

    def _tell_switched(self, ref: str, served: str) -> None:
        """Say once, until the asked model answers again, that the service answered with another one."""
        key = f"switched:{ref}"
        if not served:
            self._told.discard(key)
        elif key not in self._told:
            self._told.add(key)
            msg = Note(_("{ref} was asked, but the service answered with {served}", ref=ref, served=served), "warn")
            self.on_event(msg)
            self._log(msg)

    def _tell_signed_out(self, ref: str) -> None:
        """Say once, until it works again, that a service needs a new sign-in: its models are skipped from here on."""
        key = service_key(ref)
        if key in self._told:
            return
        self._told.add(key)
        if _proxied(ref.partition(":")[0]):
            from alice.app.cliproxy import model_group

            name = model_group(ref.partition(":")[2])[1]
        else:
            name = ref.partition(":")[0]
        msg = Note(_("{service} refused the sign-in, so its models are skipped. Sign in again, or check the key, in "
                     "Settings → Model keys and accounts.", service=name), "warn")
        self.on_event(msg)
        self._log(msg)

    def status(self) -> dict[str, list[tuple[str, str]]]:
        roles = set(self.config.roles) | set(self.role_overrides)
        return {role: [(ref, self.available(ref)[1]) for ref in self.chain(role)] for role in sorted(roles)}


class ChatRouter(Router):
    """One chat's view of the shared router. The model, effort and ultracode choices (and the model that last served,
    shown in the status bar) belong to the chat; everything else (clients, health, cooldowns, quota, catalogs) is the
    shared router's, read and written through. Before this, every chat used the app's router, so a model or effort
    picked in one chat changed all of them.

    A copy (copy.copy, as subagents and workflow agents make) stays a view of the same shared router."""

    OWN = frozenset({"role_overrides", "thinking_overrides", "ultracode", "last_ref", "last_settings", "on_event",
                     "turn_brain", "task_fallback"})
    # Why a chat's model can't serve a turn, beyond a missing provider or key (#1213): its server is down, its sign-in
    # failed, or its quota is spent. A short rate limit is not on the list: a model picked by hand is retried.
    UNAVAILABLE_KINDS = frozenset({"unreachable", "auth", "quota"})

    def __init__(self, base: Router) -> None:  # noqa: D107 - the shared router is not built again
        self.__dict__["_base"] = base
        self.__dict__["on_event"] = base.on_event
        self.reset()

    def reset(self) -> None:
        """Back to the defaults for a new chat: the shared router's choices (the default model, #1213)."""
        base = self.__dict__["_base"]
        d = self.__dict__
        d["role_overrides"] = {k: list(v) for k, v in base.role_overrides.items()}
        d["thinking_overrides"] = dict(base.thinking_overrides)
        d["ultracode"] = bool(base.ultracode)
        d["last_ref"] = {}
        d["last_settings"] = {}
        # The model that stands in for this turn when the chat's own one is unavailable (begin_turn): None = none, a
        # list = the default model's order ([] = the automatic order). The chat's choice itself is never overwritten.
        d["turn_brain"] = None
        d["task_fallback"] = False

    def chain(self, role: str) -> list[str]:
        if role == "brain" and self.turn_brain is not None:
            base = list(self.turn_brain) or self._role_chain(role)
            if self.task_fallback and role in self.config.roles:
                return base + [r for r in self._role_chain(role) if r not in base]
            return base
        if role == "brain" and self.task_fallback and role in self.role_overrides and role in self.config.roles:
            pinned = self.role_overrides[role]
            return pinned + [r for r in self._role_chain(role) if r not in pinned]
        return Router.chain(self, role)

    def model_for(self, role: str = "brain") -> str:
        if role == "brain" and self.turn_brain is not None:
            return self.turn_brain[0] if self.turn_brain else (self.first_available(role) or "")
        return Router.model_for(self, role)

    def unavailable(self, ref: str) -> str:
        """Why `ref` can't serve a turn now (unknown provider, no key, sign-in failed, server down, quota spent); "" if
        it can."""
        ok, why = self.available(ref, pinned=True)
        if not ok:
            return reason_text(why)
        provider = ref.partition(":")[0]
        if provider in self.dead_providers:
            return reason_text("provider off (auth)")
        if ref in self.dead_models:
            return reason_text("model not found")
        until, kind = self.rest(ref)
        left = until - time.monotonic()
        if left > 0 and kind in self.UNAVAILABLE_KINDS:
            return reason_text(f"cooling down ({int(left)} s)")
        return ""

    def begin_turn(self) -> str:
        """Before a turn: when the chat's own model is unavailable, the default model serves this turn and the chat
        keeps its choice (#1213). Returns the one line the chat shows then, else ""."""
        self.turn_brain = None
        picked = (self.role_overrides.get("brain") or [""])[0]
        why = self.unavailable(picked) if picked else ""
        if not why:
            return ""
        default = [r for r in (self.__dict__["_base"].role_overrides.get("brain") or []) if r != picked]
        if default and self.unavailable(default[0]):
            return ""  # the default can't answer either: the chat's model is tried and the error says why
        self.turn_brain = default
        return _("This chat's model {model} isn't available ({why}); {other} answers this turn. The chat keeps "
                 "{model}.", model=picked, why=why, other=default[0] if default else _("the automatic choice"))

    def end_turn(self) -> None:
        self.turn_brain = None

    def __getattr__(self, name: str) -> Any:
        base = self.__dict__.get("_base")
        if base is None or name.startswith("__"):  # copy.copy probes __setstate__ on an empty instance
            raise AttributeError(name)
        return getattr(base, name)

    def __setattr__(self, name: str, value: Any) -> None:
        if name in self.OWN or name in self.__dict__:
            self.__dict__[name] = value
        else:
            setattr(self.__dict__["_base"], name, value)

    def export(self) -> dict[str, Any]:
        """The chat's own choices, saved with the chat."""
        return {"model": list(self.role_overrides.get("brain") or []),
                "thinking": self.thinking_overrides.get("brain", ""), "ultracode": bool(self.ultracode)}

    def restore(self, saved: Any) -> None:
        """A reopened chat gets its own choices back; a chat saved before they were kept uses the defaults."""
        if not isinstance(saved, dict):
            return
        from alice.providers import thinking

        model = [str(r) for r in saved.get("model") or [] if isinstance(r, str) and ":" in r]
        if "model" in saved:
            if model:
                # Kept even when its provider is gone now (a key removed, a server off): the chat's choice stays, and
                # a turn it can't serve goes to the default model with a note (begin_turn, #1213).
                self.role_overrides["brain"] = model[:1]
            elif not saved.get("model"):
                self.role_overrides.pop("brain", None)  # Automatic was picked in this chat
        level = str(saved.get("thinking") or "")
        if level and thinking.valid(level):
            self.thinking_overrides["brain"] = level
        self.ultracode = bool(saved.get("ultracode"))
