"""Which thinking modes and effort levels each model really accepts, detected instead of hand-listed.

alice/providers/thinking.py has a small fallback table for first-party APIs that cannot be asked (ChatGPT, the
Claude API, CLIProxy, Gemini). Everything else is read from the server itself, in this order:

1. llama.cpp (any OpenAI-compatible base_url whose GET {root}/props answers with chat_template_caps): the template's
   reasoning_effort levels, and whether it has an enable_thinking switch. These templates think at "high" when
   nothing is sent, so they get explicit defaults (thinking off; effort low when it is turned on).
2. Ollama: POST {root}/api/show -> capabilities contains "thinking".
3. OpenRouter: the models list's supported_parameters ("reasoning" / "include_reasoning"), one call for all models.
4. Any other OpenAI-compatible host (#1227), layer by layer, each filling only what the one before left unknown:
   a. what the provider lists: its /models objects (context_length / context_window / max_model_len,
      Mistral's and LM Studio's capabilities, OpenRouter's supported_parameters), else LiteLLM proxy's /model/info
      or LM Studio's /api/v1/models. One call for all of the provider's models.
   b. the capability table ALICE ships (model_db.py, from LiteLLM's model list): whether the model reasons, its
      efforts, window, tools and vision. It does not know the request shape a host wants.
   c. a one-time probe with max_tokens 16, only on this machine / the home network, a server the user added, or a
      model the user picked (never for a whole catalog): a made-up reasoning_effort first (a server that takes it
      ignores unknown fields), then "low" ("medium", "high", "none"); a 400 means not accepted. When a) or b) say
      the model reasons and reasoning_effort did not work, the switches chat_template_kwargs.enable_thinking (vLLM,
      SGLang) and thinking.type (DeepSeek, Z.ai) are tried, each confirmed by reasoning in the answer with it on and
      none with it off. A 401 / 429 / 5xx means "could not tell", never "unsupported".
   A database or provider hit that could not be probed is shown as "not confirmed" and sends nothing.
5. From answers (router.py): a model that answers with reasoning while its caps say "none" gets an on/off switch
   (seen()); a model that rejected the thinking fields is remembered across restarts, with the reason (reject()).
6. The user's own settings ([models."provider:model"] thinking_style, thinking_efforts, thinking_off, context, tools,
   vision) win over all of it (override()).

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
from alice.providers import model_db, thinking
from alice.providers.thinking import EFFORTS, STYLES, ReasoningCaps

LOCAL_TTL = 600.0  # llama.cpp / Ollama: cheap to re-read, and the model behind the port can change
REMOTE_TTL = 86400.0  # OpenRouter catalog
PROBE_TTL = 30 * 86400.0  # probe results (each costs a few tiny requests)
RETRY_AFTER = 600.0  # a detection that failed (server down, rate limit) is not retried before this
HTTP_TIMEOUT = 4.0
BOGUS = "alice-probe-invalid"  # a reasoning_effort no server accepts
# Notes shown next to the thinking menu (English; the interface translates them).
# ReasoningCaps.note values; the interface words them (alice/app/server.py, translated there).
NOTE_UNCONFIRMED = "unconfirmed"  # the model thinks, but how its server takes the setting is not confirmed yet
NOTE_UNDETECTED = "undetected"  # it reasons, and no known switch turned that off and on: the user can set it by hand
NOTE_REJECTED = "rejected"  # the server answered a request with the setting with a 400
# The request fields each style sends: a host that rejected one of them never gets that style again.
STYLE_FIELDS: dict[str, tuple[str, ...]] = {
    "effort_none": ("reasoning_effort",), "effort_low": ("reasoning_effort",), "groq_qwen": ("reasoning_effort",),
    "anthropic": ("thinking", "reasoning_effort"), "openrouter": ("reasoning",),
    "template_toggle": ("chat_template_kwargs",), "llamacpp": ("chat_template_kwargs",), "thinking_type": ("thinking",),
}
# The on/off switches tried when the model reasons but reasoning_effort does not set it, most common first.
SWITCHES = ("effort_none", "template_toggle", "thinking_type")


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
_rej: dict[str, dict[str, Any]] = {}  # ref -> {"base_url", "fields", "reason", "at"}: thinking fields it rejected
_running: dict[str, threading.Event] = {}
_failed: dict[str, float] = {}
_meta: dict[str, tuple[float, str, dict[str, dict[str, Any]]]] = {}  # provider -> (time, base_url, model id -> meta)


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


def _pos(v: Any) -> int | None:
    return int(v) if isinstance(v, (int, float)) and not isinstance(v, bool) and v > 0 else None


def _litellm_info(info: dict[str, Any], meta: dict[str, Any]) -> None:
    """LiteLLM's field names (its proxy's /model/info model_info, the shipped table's source)."""
    for src, dst in (("max_input_tokens", "context"), ("max_output_tokens", "max_output")):
        if _pos(info.get(src)) and dst not in meta:
            meta[dst] = _pos(info.get(src))
    for src, dst in (("supports_reasoning", "reasoning"), ("supports_function_calling", "tools"),
                     ("supports_vision", "vision")):
        if isinstance(info.get(src), bool) and dst not in meta:
            meta[dst] = info[src]
    levels = [str(x).lower() for x in info.get("reasoning_effort_levels") or [] if str(x).lower() in EFFORTS]
    if levels:
        meta["efforts"] = tuple(e for e in EFFORTS if e in levels)
    if info.get("thinking_always_on"):
        meta["off"] = False
    elif isinstance(info.get("supports_none_reasoning_effort"), bool):
        meta["off"] = info["supports_none_reasoning_effort"]


def from_models_entry(m: dict[str, Any]) -> dict[str, Any]:
    """One object of a provider's model list -> what it states: reasoning, efforts, off (can be switched off), context,
    max_output, tools, vision. A key the object does not state is left out (unknown, not False). Formats:
    OpenRouter (supported_parameters, context_length, architecture.input_modalities, top_provider), Together and
    Groq (context_length / context_window, max_completion_tokens), vLLM (max_model_len), Mistral (max_context_length,
    capabilities.{reasoning, function_calling, vision}), LM Studio /api/v1/models (max_context_length,
    capabilities.{vision, trained_for_tool_use, reasoning.allowed_options}), LiteLLM proxy /model/info (model_info)."""
    if not isinstance(m, dict):
        return {}
    meta: dict[str, Any] = {}
    top = m.get("top_provider") if isinstance(m.get("top_provider"), dict) else {}
    for k in ("context_length", "context_window", "max_model_len", "max_context_length", "max_input_tokens"):
        if _pos(m.get(k)):
            meta["context"] = _pos(m.get(k))
            break
    else:
        if _pos(top.get("context_length")):
            meta["context"] = _pos(top.get("context_length"))
    for k in ("max_completion_tokens", "max_output_tokens"):
        if _pos(m.get(k)) or _pos(top.get(k)):
            meta["max_output"] = _pos(m.get(k)) or _pos(top.get(k))
            break
    params = m.get("supported_parameters")
    if isinstance(params, list):
        meta["reasoning"] = "reasoning" in params or "include_reasoning" in params
        meta["tools"] = "tools" in params
    arch = m.get("architecture") if isinstance(m.get("architecture"), dict) else {}
    if isinstance(arch.get("input_modalities"), list):
        meta["vision"] = "image" in arch["input_modalities"]
    caps = m.get("capabilities")
    if isinstance(caps, dict):
        for k in ("function_calling", "trained_for_tool_use"):
            if isinstance(caps.get(k), bool):
                meta["tools"] = caps[k]
        if isinstance(caps.get("vision"), bool):
            meta["vision"] = caps["vision"]
        r = caps.get("reasoning")
        if isinstance(r, bool):
            meta["reasoning"] = r
        elif isinstance(r, dict):  # LM Studio: {"allowed_options": ["off", "on", "low", ...], "default": ...}
            opts = [str(x).lower() for x in r.get("allowed_options") or []]
            meta["reasoning"] = True
            meta["efforts"] = tuple(e for e in EFFORTS if e in opts)
            meta["off"] = "off" in opts
    elif isinstance(caps, list):  # Ollama-style lists, LM Studio's older /api/v0
        names = {str(x).lower() for x in caps}
        meta["tools"] = bool(names & {"tools", "tool_use"})
        meta["vision"] = "vision" in names
        if names & {"thinking", "reasoning"}:
            meta["reasoning"] = True
    if str(m.get("type") or "").lower() == "vlm":
        meta["vision"] = True
    if isinstance(m.get("model_info"), dict):
        _litellm_info(m["model_info"], meta)
    _litellm_info(m, meta)  # a server that copies LiteLLM's names straight onto the model object
    return meta


def from_meta(meta: dict[str, Any], source: str) -> ReasoningCaps | None:
    """A model list's or the table's word on reasoning -> caps with the most likely shape; None when it says nothing.
    Whether the host takes that shape is not known yet (the probe confirms it)."""
    r = meta.get("reasoning")
    if r is None:
        return None
    if not r:
        return ReasoningCaps(source=source)
    efforts = tuple(meta.get("efforts") or ())
    if meta.get("off") is False:  # thinks whatever is sent: effort only, at least the lowest
        return ReasoningCaps((), efforts or ("low", "medium", "high"), "effort_low", source=source)
    return ReasoningCaps(("off", "on"), efforts, "effort_none", source=source)


def from_probe(accepted: dict[str, bool]) -> ReasoningCaps:
    """Probe answers ({"low": True, "none": False, ...}) -> caps for the plain reasoning_effort field."""
    efforts = tuple(e for e in ("low", "medium", "high") if accepted.get(e))
    if not efforts:
        return ReasoningCaps(source="probe")
    return ReasoningCaps(("off", "on") if accepted.get("none") else (), efforts,
                         "effort_none" if accepted.get("none") else "effort_low", source="probe")


# ------------------------------------------------------------------ cache
INFO_KEYS = ("context", "max_output", "tools", "vision")


def _load() -> dict[str, dict[str, Any]]:
    global _mem, _rej
    if _mem is None:
        try:
            data = json.loads(path().read_text(encoding="utf-8"))
            _mem = {k: v for k, v in (data.get("refs") or {}).items() if isinstance(v, dict)}
            _rej = {k: v for k, v in (data.get("rejected") or {}).items() if isinstance(v, dict)}
        except (OSError, ValueError, AttributeError):
            _mem, _rej = {}, {}
    return _mem


def _save() -> None:
    p = path()
    try:
        p.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp = tempfile.mkstemp(dir=p.parent, prefix=".reasoning-caps.", suffix=".tmp")
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump({"version": 1, "refs": _mem or {}, "rejected": _rej}, f, indent=1, sort_keys=True)
        os.replace(tmp, p)
    except OSError:
        pass  # only a cache: detected again next time


def remember(ref: str, caps: ReasoningCaps, base_url: str, ttl: float, sig: str = "",
             info: dict[str, Any] | None = None, seen: bool = False, unconfirmed: bool = False) -> None:
    """Store a detection. `seen` (the model answered with reasoning) outlives later detections of the same server:
    a probe that cannot find the switch does not make the model "not thinking" again."""
    with _lock:
        old = _load().get(ref) or {}
        row: dict[str, Any] = {**caps.to_json(), "base_url": base_url, "checked": time.time(), "ttl": ttl, "sig": sig}
        if seen or (old.get("seen") and old.get("base_url") == base_url):
            row["seen"] = True
        if unconfirmed:
            row["unconfirmed"] = True
        for k, v in (info or {}).items():
            if v is not None and (k in INFO_KEYS or k == "info_source"):
                row[k] = v
        _load()[ref] = row
        _save()


def _row(ref: str, base_url: str) -> dict[str, Any]:
    with _lock:
        row = _load().get(ref)
    return dict(row) if row and row.get("base_url") == base_url else {}


def cached(ref: str, base_url: str) -> tuple[ReasoningCaps | None, bool]:
    """(caps, fresh) from the cache; (None, False) when unknown or written for another server address."""
    row = _row(ref, base_url)
    if not row:
        return None, False
    caps = ReasoningCaps.from_json(row)
    try:
        fresh = time.time() - float(row.get("checked") or 0) < float(row.get("ttl") or LOCAL_TTL)
    except (TypeError, ValueError):
        fresh = False
    return caps, fresh


def reject(ref: str, base_url: str, fields: list[str], reason: str) -> None:
    """The server answered a request with these thinking fields with a 400 and took it without them: never send them
    to this model again, also after a restart, and say why next to the menu."""
    with _lock:
        _load()
        old = _rej.get(ref) or {}
        had = old.get("fields") if old.get("base_url") == base_url else []
        _rej[ref] = {"base_url": base_url, "fields": sorted({*map(str, had or []), *map(str, fields)}),
                     "reason": " ".join(str(reason).split())[:200], "at": time.time()}
        _save()


def rejected(ref: str, base_url: str) -> dict[str, Any] | None:
    with _lock:
        _load()
        r = _rej.get(ref)
    return dict(r) if r and r.get("base_url") == base_url else None


def _apply_rejection(c: ReasoningCaps, rej: dict[str, Any] | None) -> ReasoningCaps:
    if rej and c.style == "anthropic" and rej.get("fields") == ["thinking"]:  # only "off" was refused: its effort still counts
        from dataclasses import replace

        return replace(c, modes=tuple(m for m in c.modes if m != "off"))
    if rej and set(STYLE_FIELDS.get(c.style, ())) & set(rej.get("fields") or []):
        return ReasoningCaps(source="rejected", note=NOTE_REJECTED)
    return c


def forget() -> None:
    """Drop the in-memory copy (tests; a config reload)."""
    global _mem, _rej
    with _lock:
        _mem, _rej = None, {}
        _running.clear()
        _failed.clear()
        _meta.clear()


def clear(ref: str) -> None:
    """Detect again: drop what was detected, seen or rejected for this model."""
    with _lock:
        _load().pop(ref, None)
        _rej.pop(ref, None)
        _failed.pop(ref, None)
        _meta.pop(ref.partition(":")[0], None)
        _save()


# ------------------------------------------------------------------ the user's own settings
def override(router: Any, ref: str) -> dict[str, Any]:
    """[models."provider:model"] in config.toml (the same table that holds a model's `extra` request fields)."""
    data = getattr(getattr(router, "config", None), "data", None)
    row = ((data or {}).get("models") or {}).get(ref) if isinstance(data, dict) else None
    return dict(row) if isinstance(row, dict) else {}


def override_caps(o: dict[str, Any]) -> ReasoningCaps | None:
    """thinking_style (one of thinking.STYLES; "none" hides the setting), thinking_efforts, thinking_off -> caps."""
    style = str(o.get("thinking_style") or "").strip().lower()
    if style not in STYLES:
        return None
    if style == "none":
        return ReasoningCaps(source="manual")
    asked = {str(x).lower() for x in o.get("thinking_efforts") or [] if isinstance(x, str)}
    efforts = tuple(e for e in EFFORTS if e in asked)
    off = o.get("thinking_off")
    off = off if isinstance(off, bool) else style != "effort_low"
    if style == "anthropic":
        return ReasoningCaps(("off", "auto") if off else ("auto",), efforts or ("low", "medium", "high"), style,
                             default_mode="auto", effort_when_off=True, source="manual")
    if style == "effort_low":
        return ReasoningCaps((), efforts or ("low", "medium", "high"), style, source="manual")
    if style == "llamacpp":
        return ReasoningCaps(("off", "on"), efforts, style, default_mode="off",
                             default_effort=efforts[0] if efforts else "", source="manual")
    if style in ("groq_qwen", "template_toggle", "thinking_type"):
        efforts = ()  # on/off switches: there is no effort to send
    return ReasoningCaps(("off", "on") if off else (), efforts, style, source="manual")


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


def _picked(router: Any, ref: str) -> bool:
    """The user chose this model: for a chat, a role, or as the default."""
    for refs in (getattr(router, "role_overrides", None) or {}).values():
        if ref in (refs or []):
            return True
    agent = getattr(getattr(router, "config", None), "agent", None)
    return isinstance(agent, dict) and any(
        str(v) == ref for k, v in agent.items() if k == "default_model" or str(k).startswith("pinned_"))


def probe_allowed(router: Any, ref: str) -> bool:
    """A probe spends a few tiny requests: only for a server on this machine or the home network, one the user added,
    or a model they picked; never for every model a catalog lists."""
    pc = getattr(router, "providers_cfg", {}).get(ref.partition(":")[0])
    if pc is None:
        return False
    return is_local(str(getattr(pc, "base_url", "") or "")) or bool(getattr(pc, "custom", False)) or _picked(router, ref)


def _ask(client: Any, model: str, extra: dict[str, Any]) -> str:
    """One tiny request: "rejected" (400), "unknown" (network, quota, server error), "reasoned" (the answer carried
    reasoning, or the 16 tokens all went to thinking) or "ok"."""
    from alice.providers.openai_compat import ProviderError

    try:
        r = client.chat(model, [{"role": "user", "content": "Reply with OK."}], max_tokens=16, extra=extra)
    except ProviderError as e:
        if e.kind == "bad_request":
            return "rejected"
        if e.kind == "too_large" and "no content" in str(e):
            return "reasoned"  # accepted, and it spent the whole budget before answering
        return "unknown"
    except Exception:  # noqa: BLE001 - a client without chat(), a broken endpoint: unknown, not "unsupported"
        return "unknown"
    return "reasoned" if getattr(r, "reasoned", False) else "ok"


def _probe(router: Any, provider: str, model: str) -> dict[str, bool] | None:
    """Ask the endpoint which reasoning_effort values it accepts. None: could not tell (network, quota).
    "_any": it took a made-up value (ignores unknown fields); "_reasoned": an answer carried reasoning."""
    client = router.client(provider)
    accepted: dict[str, bool] = {}
    for value in (BOGUS, "low", "medium", "high", "none"):
        got = _ask(client, model, {"reasoning_effort": value})
        if got == "unknown":
            return None
        if got == "reasoned":
            accepted["_reasoned"] = True
        accepted[value] = got != "rejected"
        if value == BOGUS and accepted[value]:
            return {"_any": True, **({"_reasoned": True} if accepted.get("_reasoned") else {})}
        if value == "low" and not accepted[value]:
            break  # no reasoning_effort at all
    return accepted


def _switch_caps(style: str, efforts: tuple[str, ...] = ()) -> ReasoningCaps:
    if style == "effort_none":
        return ReasoningCaps(("off", "on"), efforts or ("low", "medium", "high"), style, source="probe")
    return ReasoningCaps(("off", "on"), (), style, source="probe")


def _try_switch(client: Any, model: str, style: str) -> bool | None:
    """Does this on/off shape work? Yes when the answer reasons with it on and not with it off (a server that ignores
    unknown fields takes both, so only the answers tell). None: could not tell."""
    c = _switch_caps(style, ("high",))
    off = _ask(client, model, thinking.request_fields(c, "off", ""))
    if off == "unknown":
        return None
    if off == "rejected":
        return False
    on = _ask(client, model, thinking.request_fields(c, "on", "high" if style == "effort_none" else ""))
    if on == "unknown":
        return None
    return on == "reasoned" and off != "reasoned"


def probe(router: Any, provider: str, model: str, hint: ReasoningCaps | None = None) -> ReasoningCaps | None:
    """The probe: reasoning_effort first; when the model reasons (hint, or an answer showed it) and that did not set
    it, the other switches. None: could not tell now."""
    accepted = _probe(router, provider, model)
    if accepted is None:
        return None
    caps = from_probe(accepted)
    if not caps.none:
        return caps
    if not ((hint is not None and not hint.none) or accepted.get("_reasoned")):
        return caps
    order = [hint.style] if hint is not None and hint.style in SWITCHES else []
    order += [st for st in SWITCHES if st not in order]
    if not accepted.get("_any"):
        order.remove("effort_none")  # the server checks reasoning_effort and refused it already
    client = router.client(provider)
    for style in order:
        got = _try_switch(client, model, style)
        if got is None:
            return None
        if got:
            return _switch_caps(style, tuple(hint.efforts) if hint is not None else ())
    return ReasoningCaps(source="probe", note=NOTE_UNDETECTED)


def _provider_meta(router: Any, provider: str, base: str, key: str | None) -> dict[str, dict[str, Any]]:
    """What the provider's model list says about each model (one call for all of them, kept REMOTE_TTL). A plain
    /models with ids only falls back to LiteLLM proxy's /model/info and, on this machine, LM Studio's /api/v1/models."""
    hit = _meta.get(provider)
    if hit and hit[1] == base and time.time() - hit[0] < REMOTE_TTL:
        return hit[2]
    found: dict[str, dict[str, Any]] = {}
    listed = False
    try:
        for m in router.client(provider).list_models() or []:
            if isinstance(m, dict) and m.get("id"):
                found[str(m["id"])] = from_models_entry(m)
        listed = True
    except Exception:  # noqa: BLE001 - offline, no key, no /models
        pass
    if not any(found.values()):
        root = _root(base)
        extra = [(f"{root}/model/info", "data", "model_name")]
        if is_local(base):
            extra.append((f"{root}/api/v1/models", "models", "key"))
        for url, items_key, id_key in extra:
            try:
                data = _http_json(url, key=key)
            except (OSError, ValueError, urllib.error.URLError):
                continue
            items = data.get(items_key) if isinstance(data, dict) else None
            for m in items if isinstance(items, list) else []:
                if isinstance(m, dict) and m.get(id_key):
                    found[str(m[id_key])] = {**found.get(str(m[id_key]), {}), **from_models_entry(m)}
            if any(found.values()):
                break
    if listed:
        _meta[provider] = (time.time(), base, found)
    return found


def _info(listed: dict[str, Any], table: dict[str, Any]) -> dict[str, Any]:
    """Context window, output limit, tools, vision: the provider's own list first, the shipped table for the rest."""
    out: dict[str, Any] = {}
    for k in INFO_KEYS:
        if listed.get(k) is not None:
            out[k] = listed[k]
        elif table.get(k) is not None:
            out[k] = table[k]
    if out:
        out["info_source"] = "server" if any(listed.get(k) is not None for k in INFO_KEYS) else "database"
    return out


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
                                                "ttl": REMOTE_TTL, "sig": "", **_info(from_models_entry(m), {})}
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
    listed = _provider_meta(router, provider, base, key).get(model) or {}
    table = model_db.meta(model)
    info = _info(listed, table)
    # The provider's own list first; then a table row written for this host (it knows the host's request shape);
    # then the model table, which knows the model but not how this host takes the setting.
    static = thinking.static_caps(provider, model)
    hint = from_meta(listed, "server") or (None if static.none else static) or from_meta(table, "database")
    if hint is None and any(t in model.lower() for t in thinking.OPEN_THINKERS):
        # The open thinkers' switch is a property of their chat template, so it holds on any vLLM / SGLang / NIM style
        # host, whatever the provider is called. Only a guess for the probe to try first, never sent unconfirmed.
        hint = ReasoningCaps(("off", "on"), (), "template_toggle", source="model family")
    seen = bool(_row(ref, base).get("seen"))
    if seen and (hint is None or hint.none):
        hint = ReasoningCaps(("off", "on"), (), "effort_none", source="seen in answer")
    if probe_allowed(router, ref):
        caps = probe(router, provider, model, hint)
        if caps is None:
            return None
        remember(ref, caps, base, PROBE_TTL, info=info)
        return caps
    if hint is static:
        caps = static  # this host's shape is known: the table row stands, as it did before the detection
        remember(ref, caps, base, REMOTE_TTL, info=info)
        return caps
    if hint is not None and not hint.none:
        # The model reasons, but nobody confirmed how this host takes the setting: show that, send nothing. Looked at
        # again once the user picks the model (then it may be probed).
        caps = ReasoningCaps(source=hint.source, note=NOTE_UNCONFIRMED)
        remember(ref, caps, base, REMOTE_TTL, info=info, unconfirmed=True)
        return caps
    caps = hint if hint is not None else ReasoningCaps(source="remote, not probed")
    remember(ref, caps, base, PROBE_TTL, info=info)
    return caps


def seen(router: Any, ref: str) -> None:
    """The model answered with reasoning while its caps say it has no setting (router.py): offer at least on/off, and
    look again (a probe, where one may run) to learn how the server takes it."""
    provider, _sep, model = ref.partition(":")
    pc = getattr(router, "providers_cfg", {}).get(provider)
    if pc is None or override_caps(override(router, ref)) is not None:
        return
    base = str(getattr(pc, "base_url", "") or "")
    if _row(ref, base).get("seen"):
        return
    guess = thinking.static_caps(provider, model)
    style = guess.style if guess.style in SWITCHES else "effort_none"
    caps = ReasoningCaps(("off", "on"), (), style, source="seen in answer", note=NOTE_UNCONFIRMED)
    remember(ref, caps, base, 0.0 if probe_allowed(router, ref) else PROBE_TTL, seen=True)
    _failed.pop(ref, None)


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


def checking(ref: str) -> bool:
    """A detection of this model is running (the interface says "checking what this model supports")."""
    with _lock:
        return ref in _running


def caps(router: Any, ref: str, wait: float = 0.0) -> ReasoningCaps:
    """Capabilities of ref ("provider:model"). Never raises; waits at most `wait` seconds for a detection it starts."""
    manual = override_caps(override(router, ref))
    if manual is not None:
        return manual  # the user's own setting wins over the table and every detection
    provider, _sep, model = ref.partition(":")
    pc = getattr(router, "providers_cfg", {}).get(provider)
    kind_provider = "anthropic" if pc is not None and getattr(pc, "kind", "") == "anthropic" else provider
    table = thinking.static_caps(kind_provider, model)
    if pc is None or not getattr(router, "_real_clients", False):
        return table  # a test router with fake clients
    base = str(getattr(pc, "base_url", "") or "")
    rej = rejected(ref, base)
    if not table.detect:
        return _apply_rejection(table, rej)  # authoritative row
    found, fresh = cached(ref, base)
    if fresh and _row(ref, base).get("unconfirmed") and probe_allowed(router, ref):
        fresh = False  # the user picked it since: now it may be probed
    if found is not None and fresh:
        return _apply_rejection(found, rej)
    recently_failed = time.monotonic() - _failed.get(ref, -1e9) < RETRY_AFTER
    if not recently_failed:
        ev = _start(router, ref)
        if found is None and wait > 0 and ev.wait(wait):
            found, _fresh = cached(ref, base)
    return _apply_rejection(found or table, rej)


def info(router: Any, ref: str) -> dict[str, Any]:
    """Context window, output limit, tools and vision as far as known, each with "<key>_source" (manual, server,
    database). The user's [models."ref"] context / tools / vision win. A key that is missing is unknown."""
    provider, _sep, model = ref.partition(":")
    pc = getattr(router, "providers_cfg", {}).get(provider)
    row = _row(ref, str(getattr(pc, "base_url", "") or "")) if pc is not None else {}
    out: dict[str, Any] = {}
    table = model_db.meta(model)
    for k in INFO_KEYS:
        if row.get(k) is not None:
            out[k], out[f"{k}_source"] = row[k], str(row.get("info_source") or "server")
        elif table.get(k) is not None:
            out[k], out[f"{k}_source"] = table[k], "database"
    o = override(router, ref)
    if _pos(o.get("context")):
        out["context"], out["context_source"] = _pos(o.get("context")), "manual"
    for k in ("tools", "vision"):
        if isinstance(o.get(k), bool):
            out[k], out[f"{k}_source"] = o[k], "manual"
    return out


def describe(c: ReasoningCaps) -> dict[str, Any]:
    """What the interface needs: the choices on each axis ("default" first)."""
    return {"modes": (["default"] + list(c.modes)) if c.modes else [],
            "efforts": (["default"] + list(c.efforts)) if c.efforts else [],
            "effort_when_off": c.effort_when_off, "source": c.source, "note": c.note}
