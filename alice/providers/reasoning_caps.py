"""Which thinking modes and effort levels each model really accepts, detected instead of hand-listed.

alice/providers/thinking.py has a small fallback table for first-party APIs that cannot be asked (ChatGPT, the
Claude API, CLIProxy, Gemini). Everything else is read from the server itself, in this order:

1. llama.cpp (any OpenAI-compatible base_url whose GET {root}/props answers with chat_template_caps): the template's
   reasoning_effort levels, and whether it has an enable_thinking switch. These templates think at "high" when
   nothing is sent, so they get explicit defaults (thinking off; effort low when it is turned on).
2. Ollama: POST {root}/api/show -> capabilities contains "thinking".
3. OpenRouter: the models list's supported_parameters ("reasoning" / "include_reasoning"), one call for all models.
4. Last resort for an unknown OpenAI-compatible endpoint on this machine or the home network (vLLM, LM Studio,
   TGI...): a one-time probe with max_tokens 16. A made-up reasoning_effort goes first: a server that accepts it
   ignores the field, so it has no setting. Then "low" ("medium", "high", "none"); a 400 means not accepted.
   Remote hosts are never probed (it would spend the user's quota on a model the table does not know): they keep
   the old behaviour, no thinking setting.

Results are kept in ~/.alice/reasoning-caps.json. Local servers are re-read in the background after LOCAL_TTL (the
user may restart llama-server with another model or template); probe and catalog results live longer. Detection
never blocks the interface: callers get the table's answer until the result is known (wait= lets the first request
to a model wait a moment, so it does not go out without the explicit level).
"""

from __future__ import annotations

import hashlib
import json
import os
import tempfile
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

from alice.config import alice_home
from alice.providers import thinking
from alice.providers.thinking import ReasoningCaps

LOCAL_TTL = 600.0  # llama.cpp / Ollama: cheap to re-read, and the model behind the port can change
REMOTE_TTL = 86400.0  # OpenRouter catalog
PROBE_TTL = 30 * 86400.0  # probe results (each costs a few tiny requests)
RETRY_AFTER = 600.0  # a detection that failed (server down, rate limit) is not retried before this
HTTP_TIMEOUT = 4.0
BOGUS = "alice-probe-invalid"  # a reasoning_effort no server accepts


def is_local(base_url: str) -> bool:
    """This machine or a private network address: probing costs nothing there."""
    import ipaddress
    from urllib.parse import urlparse

    host = (urlparse(base_url).hostname or "").lower()
    if host in ("localhost", "") or host.endswith((".local", ".lan", ".internal")):
        return bool(host)
    try:
        ip = ipaddress.ip_address(host)
    except ValueError:
        return False
    return ip.is_loopback or ip.is_private or ip.is_link_local

_lock = threading.Lock()
_mem: dict[str, dict[str, Any]] | None = None
_running: dict[str, threading.Event] = {}
_failed: dict[str, float] = {}


def path() -> Path:
    return alice_home() / "reasoning-caps.json"


# ------------------------------------------------------------------ parsing (pure)
def from_llamacpp_props(props: dict[str, Any]) -> ReasoningCaps | None:
    """llama-server /props -> caps; None if this is not a llama.cpp server."""
    tcaps = props.get("chat_template_caps") if isinstance(props, dict) else None
    if not isinstance(tcaps, dict):
        return None
    template = str(props.get("chat_template") or "")
    switch = "enable_thinking" in template
    efforts: tuple[str, ...] = ()
    if tcaps.get("supports_reasoning_effort"):
        offered = {str(x).lower() for x in tcaps.get("reasoning_effort_levels") or []}
        efforts = tuple(e for e in thinking.EFFORTS if e in offered)
    if efforts:
        modes = ("off", "on") if switch else ()
        # Thinking off by default (fast); turned on without an effort, the lowest one rather than the template's "high".
        return ReasoningCaps(modes, efforts, "llamacpp", default_mode="off" if switch else "",
                             default_effort=efforts[0], source="llama.cpp /props")
    if switch:
        return ReasoningCaps(("off", "on"), (), "llamacpp", default_mode="off", source="llama.cpp /props")
    return ReasoningCaps(source="llama.cpp /props")


def llamacpp_signature(props: dict[str, Any]) -> str:
    """Changes when the server runs another build, model or template."""
    raw = "|".join(str(props.get(k) or "") for k in ("build_info", "model_path", "chat_template"))
    return hashlib.sha1(raw.encode("utf-8", "replace")).hexdigest()[:16]


def from_ollama_show(show: dict[str, Any]) -> ReasoningCaps | None:
    caps = show.get("capabilities") if isinstance(show, dict) else None
    if not isinstance(caps, list):
        return None
    if "thinking" in caps:
        # Ollama's OpenAI endpoint maps reasoning_effort none/low/medium/high to its "think" option.
        return ReasoningCaps(("off", "on"), ("low", "medium", "high"), "effort_none", source="ollama /api/show")
    return ReasoningCaps(source="ollama /api/show")


def from_openrouter_model(model: dict[str, Any]) -> ReasoningCaps:
    params = model.get("supported_parameters") or []
    if "reasoning" in params or "include_reasoning" in params:
        return ReasoningCaps(("off", "on"), ("low", "medium", "high"), "openrouter", source="openrouter catalog")
    return ReasoningCaps(source="openrouter catalog")


def from_probe(accepted: dict[str, bool]) -> ReasoningCaps:
    """Probe answers ({"low": True, "none": False, ...}) -> caps for the plain reasoning_effort field."""
    efforts = tuple(e for e in ("low", "medium", "high") if accepted.get(e))
    if not efforts:
        return ReasoningCaps(source="probe")
    return ReasoningCaps(("off", "on") if accepted.get("none") else (), efforts,
                         "effort_none" if accepted.get("none") else "effort_low", source="probe")


# ------------------------------------------------------------------ cache
def _load() -> dict[str, dict[str, Any]]:
    global _mem
    if _mem is None:
        try:
            data = json.loads(path().read_text(encoding="utf-8"))
            _mem = {k: v for k, v in (data.get("refs") or {}).items() if isinstance(v, dict)}
        except (OSError, ValueError, AttributeError):
            _mem = {}
    return _mem


def _save() -> None:
    p = path()
    try:
        p.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp = tempfile.mkstemp(dir=p.parent, prefix=".reasoning-caps.", suffix=".tmp")
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump({"version": 1, "refs": _mem or {}}, f, indent=1, sort_keys=True)
        os.replace(tmp, p)
    except OSError:
        pass  # only a cache: detected again next time


def remember(ref: str, caps: ReasoningCaps, base_url: str, ttl: float, sig: str = "") -> None:
    with _lock:
        _load()[ref] = {**caps.to_json(), "base_url": base_url, "checked": time.time(), "ttl": ttl, "sig": sig}
        _save()


def cached(ref: str, base_url: str) -> tuple[ReasoningCaps | None, bool]:
    """(caps, fresh) from the cache; (None, False) when unknown or written for another server address."""
    with _lock:
        row = _load().get(ref)
    if not row or row.get("base_url") != base_url:
        return None, False
    caps = ReasoningCaps.from_json(row)
    try:
        fresh = time.time() - float(row.get("checked") or 0) < float(row.get("ttl") or LOCAL_TTL)
    except (TypeError, ValueError):
        fresh = False
    return caps, fresh


def forget() -> None:
    """Drop the in-memory copy (tests; a config reload)."""
    global _mem
    with _lock:
        _mem = None
        _running.clear()
        _failed.clear()


# ------------------------------------------------------------------ detection
def _root(base_url: str) -> str:
    root = base_url.rstrip("/")
    for tail in ("/v1", "/api"):
        if root.endswith(tail):
            return root[: -len(tail)]
    return root


def _http_json(url: str, body: dict[str, Any] | None = None, key: str | None = None) -> Any:
    headers = {"Content-Type": "application/json"} if body is not None else {}
    if key:
        headers["Authorization"] = f"Bearer {key}"
    req = urllib.request.Request(url, data=json.dumps(body).encode() if body is not None else None, headers=headers)
    with urllib.request.urlopen(req, timeout=HTTP_TIMEOUT) as r:  # noqa: S310 - the user's configured provider
        return json.loads(r.read().decode("utf-8", "replace"))


def _probe(router: Any, provider: str, model: str) -> dict[str, bool] | None:
    """Ask the endpoint which reasoning_effort values it accepts. None: could not tell (network, quota)."""
    from alice.providers.openai_compat import ProviderError

    client = router.client(provider)
    accepted: dict[str, bool] = {}
    for value in (BOGUS, "low", "medium", "high", "none"):
        try:
            client.chat(model, [{"role": "user", "content": "Reply with OK."}], max_tokens=16,
                        extra={"reasoning_effort": value})
            accepted[value] = True
            if value == BOGUS:
                return {}  # takes anything: the field is ignored, there is nothing to set
        except ProviderError as e:
            if e.kind != "bad_request":
                return None
            accepted[value] = False
            if value == "low":
                break  # no reasoning_effort at all
        except Exception:  # noqa: BLE001 - a client without chat(), a broken endpoint: unknown, not "unsupported"
            return None
    return accepted


def detect(router: Any, ref: str) -> ReasoningCaps | None:
    """Ask the provider; stores and returns the result, None when it could not be found out now."""
    provider, _sep, model = ref.partition(":")
    pc = router.providers_cfg.get(provider)
    if pc is None:
        return None
    base = str(getattr(pc, "base_url", "") or "")
    key = getattr(pc, "api_key", None)
    root = _root(base)
    if provider == "openrouter" or "openrouter.ai" in base:
        try:
            models = router.client(provider).list_models()
        except Exception:  # noqa: BLE001 - offline, no key
            return None
        found = None
        for m in models or []:
            mid = str(m.get("id") or "")
            if not mid:
                continue
            caps = from_openrouter_model(m)
            with _lock:
                _load()[f"{provider}:{mid}"] = {**caps.to_json(), "base_url": base, "checked": time.time(),
                                                "ttl": REMOTE_TTL, "sig": ""}
            if mid == model:
                found = caps
        with _lock:
            _save()
        return found
    if getattr(pc, "kind", "") == "anthropic" or provider == "chatgpt":
        return None  # first-party APIs: the table is the answer
    try:
        props = _http_json(f"{root}/props", key=key)
    except (OSError, ValueError, urllib.error.URLError):
        props = None
    caps = from_llamacpp_props(props) if isinstance(props, dict) else None
    if caps is not None:
        remember(ref, caps, base, LOCAL_TTL, llamacpp_signature(props or {}))
        return caps
    try:
        show = _http_json(f"{root}/api/show", {"model": model}, key=key)
    except (OSError, ValueError, urllib.error.URLError):
        show = None
    caps = from_ollama_show(show) if isinstance(show, dict) else None
    if caps is not None:
        remember(ref, caps, base, LOCAL_TTL)
        return caps
    if not is_local(base):
        remember(ref, ReasoningCaps(source="remote, not probed"), base, PROBE_TTL)
        return None
    accepted = _probe(router, provider, model)
    if accepted is None:
        return None
    caps = from_probe(accepted)
    remember(ref, caps, base, PROBE_TTL)
    return caps


def _start(router: Any, ref: str) -> threading.Event:
    with _lock:
        ev = _running.get(ref)
        if ev is not None:
            return ev
        ev = _running[ref] = threading.Event()

    def run() -> None:
        try:
            if detect(router, ref) is None:
                _failed[ref] = time.monotonic()
        except Exception:  # noqa: BLE001 - detection must never break a request
            _failed[ref] = time.monotonic()
        finally:
            with _lock:
                _running.pop(ref, None)
            ev.set()

    threading.Thread(target=run, name=f"reasoning-caps {ref}", daemon=True).start()
    return ev


def caps(router: Any, ref: str, wait: float = 0.0) -> ReasoningCaps:
    """Capabilities of ref ("provider:model"). Never raises; waits at most `wait` seconds for a detection it starts."""
    provider, _sep, model = ref.partition(":")
    pc = getattr(router, "providers_cfg", {}).get(provider)
    kind_provider = "anthropic" if pc is not None and getattr(pc, "kind", "") == "anthropic" else provider
    table = thinking.static_caps(kind_provider, model)
    if not table.detect or pc is None or not getattr(router, "_real_clients", False):
        return table  # authoritative row, or a test router with fake clients
    base = str(getattr(pc, "base_url", "") or "")
    found, fresh = cached(ref, base)
    if found is not None and fresh:
        return found
    recently_failed = time.monotonic() - _failed.get(ref, -1e9) < RETRY_AFTER
    if not recently_failed:
        ev = _start(router, ref)
        if found is None and wait > 0 and ev.wait(wait):
            found, _fresh = cached(ref, base)
    return found or table


def describe(c: ReasoningCaps) -> dict[str, Any]:
    """What the interface needs: the choices on each axis ("default" first)."""
    return {"modes": (["default"] + list(c.modes)) if c.modes else [],
            "efforts": (["default"] + list(c.efforts)) if c.efforts else [],
            "effort_when_off": c.effort_when_off, "source": c.source}
