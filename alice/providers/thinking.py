"""Thinking (reasoning) setting: translated to each provider's own parameter.

Thinking models (GLM, Qwen3, gpt-oss, Gemini 3, Nemotron...) can think for minutes even on simple tasks.
Level per role: off | low | medium | high | xhigh | max ("default" = leave to model). xhigh and max only exist in
ChatGPT input (Extra High, Max); other providers go to high. Ultracode is not a level: it is a switch
next to it (Router.ultracode, on until ALICE restarts) that makes substantive work run as workflows (alice/workflow;
ULTRACODE_NOTE, added by the agent) at whatever level is set. config.toml:

    [thinking]
    default = "low"
    brain = "low"
    fast = "off"

If the provider does not recognize the parameter, the router retries the request once without settings and never
sends it to that model again.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any

LEVELS = ("off", "low", "medium", "high", "xhigh", "max", "default")
ULTRACODE_NOTE = (
    "\n\n[ultracode: the user wants the most thorough result for this request and accepts that it costs more. If the "
    "request is a question or a small job, just do it. Otherwise use the workflow tool: first scout inline (list the "
    "files, find the parts, read what decides the split), then run a workflow for each phase (understand, design, "
    "change, verify) with the work list you found, read its result and decide the next phase yourself. Two agents "
    "running at the same time never write to the same files (or use isolation='worktree'); every prompt is a complete "
    "brief. Verify adversarially: separate agents try to prove each finding or change wrong, what they confirm is "
    "fixed, and you check the whole yourself before you report. If you limited the coverage, say so. Not every agent "
    "needs this model or effort: give mechanical stages a cheaper model or effort='low'.{models}]")
DEFAULTS = {"default": "low", "fast": "off", "voice": "off", "live-think": "medium"}


_TARGET_RX = re.compile(r"(?<![\w.+])\+\s?(\d{1,6}(?:[.,]\d{1,3})?)\s?([km])\b", re.I)
# Messages ALICE's own background work sends to the chat: their text is a result, not something the user typed.
BACKGROUND_HEADS = ("[Workflow ", "[Subagent ", "[Session finished]", "[Command ", "[Watch #", "[Wake #")


def from_background(text: str) -> bool:
    return (text or "").startswith(BACKGROUND_HEADS)


def _own(text: str) -> str:
    """Without the outside content it carries: a word in a log or a mail is no wish of the user."""
    return re.sub(r"<untrusted_content.*?(</untrusted_content>|\Z)", "", text or "", flags=re.S)


def wants_ultracode(text: str) -> bool:
    """The user wrote the word in this message."""
    return not from_background(text) and bool(re.search(r"\bultracode\b", _own(text), re.I))


def token_target(text: str) -> int | None:
    """The "+500k" / "+2m" token target in the user's message (the budget of workflows started in that turn)."""
    m = None if from_background(text) else _TARGET_RX.search(_own(text))
    if m is None:
        return None
    return int(float(m.group(1).replace(",", ".")) * (1_000 if m.group(2).lower() == "k" else 1_000_000)) or None


def level_for(config_data: dict[str, Any], role: str) -> str:
    t = config_data.get("thinking", {}) or {}
    lvl = str(t.get(role) or t.get("default") or DEFAULTS.get(role) or DEFAULTS["default"]).lower()
    return lvl if valid(lvl) else "default"


BINARY = "binary"  # binary only: interface shows "off / on" (off and high)

# Thinking and effort are two settings. MODES: whether the model thinks (auto = adaptive, the model decides);
# EFFORTS: how much it spends (thinking depth, and on Claude also how thorough the answer and tool use are).
MODES = ("off", "auto", "on")
EFFORTS = ("low", "medium", "high", "xhigh", "max")
_ORDER = ["off", "low", "medium", "high", "xhigh", "max"]


def split(value: str) -> tuple[str, str]:
    """A stored thinking value -> (mode, effort), each "default" when not chosen.

    The single setting older versions stored stays valid: "off" -> thinking off; "low".."max" -> that effort with the
    model's own thinking mode (adaptive on Claude, on for single-knob APIs, off for local llama.cpp models whose
    template would otherwise think at "high"); "default" -> both default. New values: "auto", "on", "on+high"..."""
    v = str(value or "default").lower()
    mode, plus, effort = v.partition("+")
    if not plus:
        if v in MODES:
            return v, "default"
        if v in EFFORTS:
            return "default", v
        return "default", "default"
    return (mode if mode in MODES else "default"), (effort if effort in EFFORTS else "default")


def join(mode: str, effort: str) -> str:
    mode = mode if mode in MODES else "default"
    effort = effort if effort in EFFORTS else "default"
    if effort == "default":
        return mode
    return effort if mode == "default" else f"{mode}+{effort}"


def valid(value: str) -> bool:
    """A value /think, the chat menu or a saved chat may store (legacy levels and mode+effort pairs)."""
    v = str(value or "").lower()
    return v in LEVELS or join(*split(v)) == v


@dataclass(frozen=True)
class ReasoningCaps:
    """What one model accepts, and how to send it.

    modes: thinking modes it can be switched to ([] = no switch). efforts: effort levels it accepts ([] = none).
    style: request shape (see params). default_mode / default_effort: what to send when the user leaves the setting
    on "default" ("" = send nothing, the model's own default). effort_when_off: effort still applies with thinking
    off (Claude: output_config.effort also sets how thorough the answer is). source: where this came from."""
    modes: tuple[str, ...] = ()
    efforts: tuple[str, ...] = ()
    style: str = "none"
    default_mode: str = ""
    default_effort: str = ""
    effort_when_off: bool = False
    source: str = "table"
    detect: bool = False  # the table is only a guess: detect the real capabilities (reasoning_caps.py)
    note: str = ""  # why there is no setting, or that it could not be confirmed (shown next to the menu)

    @property
    def none(self) -> bool:
        return not self.modes and not self.efforts

    def to_json(self) -> dict[str, Any]:
        return {"modes": list(self.modes), "efforts": list(self.efforts), "style": self.style,
                "default_mode": self.default_mode, "default_effort": self.default_effort,
                "effort_when_off": self.effort_when_off, "source": self.source, "note": self.note}

    @classmethod
    def from_json(cls, d: dict[str, Any]) -> "ReasoningCaps | None":
        try:
            modes = tuple(m for m in d.get("modes") or () if m in MODES)
            efforts = tuple(e for e in d.get("efforts") or () if e in EFFORTS)
            style = str(d.get("style") or "none")
            if style not in STYLES:
                return None
            return cls(modes, efforts, style, str(d.get("default_mode") or ""), str(d.get("default_effort") or ""),
                       bool(d.get("effort_when_off")), str(d.get("source") or "cache"), note=str(d.get("note") or ""))
        except (AttributeError, TypeError):
            return None


@dataclass(frozen=True)
class _Rule:
    providers: tuple[str, ...]  # () = any provider
    caps: ReasoningCaps
    prefixes: tuple[str, ...] = ()  # model id starts with one of these; () = any
    contains: tuple[str, ...] = ()  # model id contains one of these; () = any


def _c(modes: str, efforts: str, style: str, **kw: Any) -> ReasoningCaps:
    return ReasoningCaps(tuple(modes.split()), tuple(efforts.split()), style, **kw)


_GPT = ("gpt-", "codex", "o3", "o4")
ALWAYS_THINK = ("opus-5-5", "opus-5-6", "sonnet-5-5", "sonnet-5-6", "fable-", "mythos-")
OPEN_THINKERS = ("glm", "qwen3", "deepseek", "nemotron", "kimi", "magistral")
# Fallback capabilities, first match wins. Only first-party APIs whose capabilities cannot be queried are
# authoritative here (ChatGPT/Codex, the Claude API, CLIProxy's Claude/GPT/Gemini/Kimi, Gemini, and hosted families
# whose switch is known); rows with detect=True are a starting guess until reasoning_caps.py reads the provider's
# own data (Ollama /api/show, OpenRouter supported_parameters). Anything else is detected (llama.cpp /props, probe).
RULES: tuple[_Rule, ...] = (
    # ChatGPT / Codex: one knob, reasoning.effort; "none" is thinking off. gpt-6 adds "max".
    _Rule(("chatgpt",), _c("off on", "low medium high xhigh max", "effort_none"), contains=("gpt-6",)),
    _Rule(("chatgpt",), _c("off on", "low medium high xhigh", "effort_none")),
    _Rule(("cliproxy",), _c("off on", "low medium high xhigh max", "effort_none"), prefixes=_GPT, contains=("gpt-6",)),
    _Rule(("cliproxy",), _c("off on", "low medium high xhigh", "effort_none"), prefixes=_GPT),
    # Claude API: thinking adaptive or disabled (forced "enabled" needs a token budget, deprecated on adaptive
    # models) and a separate output_config.effort, which also counts with thinking off. 4.6 has no xhigh. The newer ones
    # always think and answer "disabled" with a 400 (platform.claude.com, thinking configuration, 2026-12): for them the
    # nearest to "off" is the lowest effort.
    _Rule(("anthropic",), _c("auto", "low medium high xhigh max", "anthropic", default_mode="auto"), contains=ALWAYS_THINK),
    _Rule(("cliproxy",), _c("auto", "low medium high xhigh max", "effort_none"), prefixes=("claude-",), contains=ALWAYS_THINK),
    # No effort and no adaptive thinking there (platform.claude.com, effort, 2026-12): nothing to choose, nothing is sent.
    _Rule(("anthropic",), _c("", "", "none"), contains=("claude-3", "haiku-4", "sonnet-4-5", "sonnet-4-2", "opus-4-1", "opus-4-2")),
    _Rule(("anthropic",), _c("off auto", "low medium high max", "anthropic", default_mode="auto",
                             effort_when_off=True), contains=("opus-4-6", "sonnet-4-6")),
    _Rule(("anthropic",), _c("off auto", "low medium high xhigh max", "anthropic", default_mode="auto",
                             effort_when_off=True)),
    # CLIProxy's OpenAI-compatible endpoint turns reasoning_effort into Claude's adaptive thinking; "none" = off.
    _Rule(("cliproxy",), _c("off auto", "low medium high max", "effort_none"), prefixes=("claude-",),
          contains=("haiku",)),
    _Rule(("cliproxy",), _c("off auto", "low medium high xhigh max", "effort_none"), prefixes=("claude-",)),
    # OpenAI open-weight models always think, at least "low".
    _Rule((), _c("", "low medium high", "effort_low"), contains=("gpt-oss",)),
    _Rule(("gemini",), _c("", "", "none"), contains=("flash-lite",)),  # rejects the setting with 400 (Nov 11 log)
    _Rule(("gemini",), _c("off on", "low medium high", "effort_none")),
    _Rule(("cliproxy",), _c("", "", "none"), prefixes=("gemini-",), contains=("flash-lite",)),
    _Rule(("cliproxy",), _c("off on", "low medium high", "effort_none"), prefixes=("gemini-",)),
    _Rule(("openrouter",), _c("off on", "low medium high", "openrouter", detect=True)),
    _Rule(("ollama",), _c("off on", "low medium high", "effort_none", detect=True)),
    _Rule(("groq",), _c("off on", "", "groq_qwen"), contains=("qwen",)),
    _Rule(("nvidia", "sambanova", "cerebras"), _c("off on", "", "template_toggle"), contains=OPEN_THINKERS),
    _Rule(("cliproxy",), _c("off on", "", "effort_none"), prefixes=("kimi-",)),
    # Z.ai's own API switches GLM's thinking with thinking.type, like DeepSeek's (#1227).
    _Rule(("zai",), _c("off on", "", "thinking_type", detect=True), contains=("glm",)),
)
STYLES = ("none", "effort_none", "effort_low", "anthropic", "openrouter", "groq_qwen", "template_toggle", "llamacpp",
          "thinking_type")
UNKNOWN = ReasoningCaps(detect=True)


def static_caps(provider: str, model: str) -> ReasoningCaps:
    """Capabilities from the table above; UNKNOWN (no setting, detect) when no row matches."""
    m = model.lower()
    for r in RULES:
        if (r.providers and provider not in r.providers):
            continue
        if r.prefixes and not m.startswith(r.prefixes):
            continue
        if r.contains and not any(k in m for k in r.contains):
            continue
        return r.caps
    return UNKNOWN


def legacy_levels(caps: ReasoningCaps) -> tuple[list[str], str]:
    """The single-axis view older clients (phone app, settings page) show: levels and "graded" | "binary" | "none"."""
    if not caps.efforts:
        return (["off", "high", "default"], BINARY) if "off" in caps.modes else (["default"], "none")
    return (["off"] if "off" in caps.modes else []) + list(caps.efforts) + ["default"], "graded"


def fit(level: str, levels: list[str]) -> str:
    """Nearest supported level if the selected level is not in this model (so settings don't silently break on model change)."""
    if level in levels:
        return level
    order = _ORDER
    if level not in order:
        return "default"
    i = order.index(level)
    for d in range(1, len(order)):
        for j in (i - d, i + d):  # first one below (faster), then one above
            if 0 <= j < len(order) and order[j] in levels:
                return order[j]
    return "default"


def resolve(caps: ReasoningCaps, value: str) -> tuple[str, str]:
    """The (mode, effort) actually sent for a stored value: defaults filled in, unsupported choices moved to the
    nearest supported one. "" = nothing to send for that axis."""
    mode, effort = split(value)
    if mode == "default":
        mode = caps.default_mode
    if effort == "default":
        effort = caps.default_effort
    if mode and mode not in caps.modes:
        if mode == "off":
            # No off switch (gpt-oss, Claude without "disabled"): the closest is the lowest effort.
            mode, effort = "", (caps.efforts[0] if caps.efforts else effort)
        elif mode in ("on", "auto"):
            other = "auto" if mode == "on" else "on"
            mode = other if other in caps.modes else ""
    if not mode and effort and not caps.efforts and caps.modes:
        # A single-axis level on an on/off model: low means "answer fast" (off), medium and up mean thinking on.
        mode = "on" if effort != "low" else ("off" if "off" in caps.modes else "")
        mode = mode if mode in caps.modes else ("auto" if mode == "on" and "auto" in caps.modes else mode)
    if effort:
        effort = fit(effort, list(caps.efforts)) if caps.efforts else ""
        effort = "" if effort == "default" else effort
    if mode == "off" and not caps.effort_when_off:
        effort = ""
    return mode, effort


def chosen(caps: ReasoningCaps, value: str) -> str:
    """What a user's explicit pick of a lone effort means: on a model whose thinking is off unless asked (local
    llama.cpp), picking "high" is "think at high", not "stay off". Config defaults are not passed through this, so
    the [thinking] default ("low") keeps the local model fast."""
    if value in EFFORTS and caps.default_mode == "off" and "on" in caps.modes:
        return join("on", value)
    return value


def effective(caps: ReasoningCaps, value: str) -> str:
    """The stored-value form of what is actually sent (for the interface)."""
    mode, effort = resolve(caps, value)
    return join(mode or "default", effort or "default")


def request_fields(caps: ReasoningCaps, mode: str, effort: str) -> dict[str, Any]:
    """Resolved (mode, effort) -> fields to add to the request body."""
    s = caps.style
    if s == "none" or (not mode and not effort):
        return {}
    if s == "anthropic":  # alice/providers/anthropic_api.py reads both
        out: dict[str, Any] = {}
        if mode == "off":
            out["thinking"] = {"type": "disabled"}
            effort = "high" if effort in ("xhigh", "max") else effort  # Opus 5 and Haiku 5.5 take "off" up to high only
        if effort:
            out["reasoning_effort"] = effort
        return out
    if s == "effort_none":  # one knob: "none" is off, an effort level means thinking on
        if mode == "off":
            return {"reasoning_effort": "none"}
        if effort:
            return {"reasoning_effort": effort}
        return {"reasoning_effort": "high"} if mode == "on" and not caps.efforts else {}
    if s == "effort_low":  # cannot be switched off: at least "low"
        return {"reasoning_effort": effort or "low"} if (effort or mode == "off") else {}
    if s == "openrouter":
        if mode == "off":
            return {"reasoning": {"enabled": False}}
        return {"reasoning": {"effort": effort}} if effort else {"reasoning": {"enabled": True}}
    if s == "groq_qwen":
        return {"reasoning_effort": "none" if mode == "off" else "default"} if mode else {}
    if s == "template_toggle":
        if not mode:
            return {}
        on = mode != "off"
        return {"chat_template_kwargs": {"enable_thinking": on, "thinking": on}}
    if s == "thinking_type":  # DeepSeek, Z.ai: thinking.type "enabled" / "disabled"
        if not mode:
            return {}
        return {"thinking": {"type": "disabled" if mode == "off" else "enabled"}}
    if s == "llamacpp":
        # llama-server passes chat_template_kwargs to the jinja template as is and they win over the server's
        # --reasoning flag; a top-level reasoning_effort with --reasoning off makes the template raise (HTTP 500).
        if mode == "off":
            return {"chat_template_kwargs": {"enable_thinking": False}}
        kw: dict[str, Any] = {"enable_thinking": True}
        if effort:
            kw["reasoning_effort"] = effort
        return {"chat_template_kwargs": kw}
    return {}


def params(provider: str, model: str, level: str, caps: ReasoningCaps | None = None) -> dict[str, Any]:
    """Stored thinking value -> fields to add to the request body. Empty for an unknown provider/model."""
    caps = caps or static_caps(provider, model)
    return request_fields(caps, *resolve(caps, level))
