"""Opt-in local traces of every model call (#1779).

A saved chat is a display format: its first message (the system prompt) is not kept, compaction keeps only the start of
long tool outputs, and nothing says which model answered after a fallback. With `[traces] enabled = true`, every chat
also gets ``ALICE_HOME/traces/<session>.jsonl``: one JSON line per event, appended as it happens.

* ``session``: written once per process: the OS and the format version.
* ``turn``: a user message started a turn.
* ``call``: one model request of a turn, with references to the system prompt and tool schemas it was sent with. The
  snapshots themselves are stored once, by the hash of their sanitized text, in ``traces/snapshots/<hash>.json``; a call
  whose prompt or tools differ from the previous call of the same turn lists what changed.
* ``attempt``: written at dispatch to one model (``status: started``), with the requested provider and model. Each
  retry and fallback is an attempt of its own, linked to its call. ``attempt_end`` closes it as success, error,
  cancelled or interrupted (the stream broke after output began), with what the provider reported serving: a value it
  did not report is ``unknown``, never a copy of the request. An attempt with no end (ALICE crashed) reads as
  ``incomplete``.
* ``skip``: a model of the order that was passed over without a request, and why.
* ``tool_result``: a tool's result, linked by the tool call's id to the call that asked for it; for shell tools also the
  shell that really ran the command.
* ``marker``: compaction or truncation; ``model_input`` says whether what the model sees changed or only the display.

Hidden reasoning, thinking blocks and their signatures are never written; of reasoning, only the effort settings ALICE
itself sent are kept. Every value goes through `Redactor` before it is written; a value that fails to redact is left
out. Tracing never breaks a model call: every hook swallows its own errors.
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
import platform
import re
import secrets as _secrets
import threading
import time
from pathlib import Path, PurePath
from typing import Any

from alice.config import alice_home

log = logging.getLogger(__name__)

FORMAT = 1
UNKNOWN = "unknown"
FIELD_LIMIT = 20_000  # characters of one text field: a trace is a record, not a copy of every download
OMITTED = "[omitted: could not be redacted]"
DEFAULT_RETENTION_DAYS = 14
STATUSES = ("success", "error", "cancelled", "interrupted")
# ToolContext.state key where a shell tool leaves the shell that really ran its command, for the trace to pick up.
SHELL_KEY = "_trace_shell"

# Message and result keys that may carry hidden reasoning (OpenAI-compatible reasoning_content, Claude thinking blocks
# and their signatures, OpenAI encrypted reasoning items). Dropped wherever they appear, at any depth.
HIDDEN_KEYS = frozenset({"reasoning", "reasoning_content", "reasoning_details", "reasoning_text", "thinking",
                         "_thinking", "thinking_blocks", "redacted_thinking", "signature", "encrypted_content"})
# Request settings kept as effort metadata (what ALICE asked for, not what the model thought).
_EFFORT_WORDS = ("effort", "thinking", "reasoning", "budget")

_EMAIL = re.compile(r"(?<![\w.+-])[\w.+-]+@[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)+")
_PHONE = re.compile(r"(?<![\w+])\+\d{1,3}[ -]?\(?\d{2,4}\)?[ -]?\d{3}[ -]?\d{2,4}(?:[ -]?\d{2,4})?(?!\w)")
_BEARER = re.compile(r"(?i)\b(bearer|basic|token)\s+[A-Za-z0-9._~+/=-]{8,}")
_ASSIGNED = re.compile(r"(?i)\b([\w-]*(?:api[_-]?key|token|secret|password|passwd|pwd|credential)[\w-]*)"
                       r"(\s*[:=]\s*)([\"']?)([^\s\"'&,;]{4,})")
_PRIVATE_KEY = re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----.*?(?:-----END [A-Z ]*PRIVATE KEY-----|$)", re.S)
_JWT = re.compile(r"\beyJ[\w-]{8,}\.[\w-]{8,}\.[\w-]{8,}")
_URL_CREDS = re.compile(r"(?i)\b([a-z][a-z0-9+.-]*://)[^/\s:@]+:[^/\s@]+@")


def settings(cfg: Any) -> tuple[bool, int]:
    """([traces] enabled, retention_days). Off unless the section says enabled = true."""
    sec = (getattr(cfg, "data", {}) or {}).get("traces") or {}
    if not isinstance(sec, dict):
        return False, DEFAULT_RETENTION_DAYS
    try:
        days = int(sec.get("retention_days", DEFAULT_RETENTION_DAYS))
    except (TypeError, ValueError):
        days = DEFAULT_RETENTION_DAYS
    return sec.get("enabled", False) is True, max(0, days)


def traces_dir() -> Path:
    return alice_home() / "traces"


def snapshots_dir() -> Path:
    return traces_dir() / "snapshots"


_SID_RX = re.compile(r"[A-Za-z0-9._-]{1,120}")


def trace_path(session_id: str) -> Path | None:
    """The trace file of a session, None for an id that is not a plain file name."""
    if not _SID_RX.fullmatch(session_id or "") or session_id in (".", ".."):
        return None
    return traces_dir() / f"{session_id}.jsonl"


def shell_label(exe: str) -> str:
    """The shell an argv[0] names: bash, sh, pwsh, powershell, git-bash, cmd, python... What ran, not a guess from the OS."""
    raw = str(exe or "")
    name = PurePath(raw.replace("\\", "/")).name.lower()
    name = name.removesuffix(".exe")
    if not name:
        return UNKNOWN
    if name in ("bash", "sh") and "git" in raw.lower().replace("\\", "/").split("/bin/")[0]:
        return "git-bash"
    if name.startswith("python"):
        return "python"
    return name


# ------------------------------------------------------------------------------------------------------ redaction
class Redactor:
    """Masks secrets and personal data in text and in nested values. Values whose key looks secret are masked whole."""

    def __init__(self, secrets: list[str] | None = None, home: str = "") -> None:
        # Short values ("1", "true") would mask ordinary words everywhere.
        self.secrets = sorted({s for s in (secrets or []) if isinstance(s, str) and len(s) >= 6}, key=len, reverse=True)
        self.home = home if home and len(home) > 1 else ""

    @classmethod
    def for_config(cls, cfg: Any) -> Redactor:
        from alice.doctor import secret_values

        try:
            found = secret_values(cfg)
        except Exception:  # noqa: BLE001 - a broken config still gets the shape-based masking
            found = []
        return cls(found, str(Path.home()))

    def text(self, value: str) -> str:
        from alice.doctor import _KEY_SHAPES

        for s in self.secrets:
            value = value.replace(s, "***")
        value = _PRIVATE_KEY.sub("[private key]", value)
        value = _URL_CREDS.sub(r"\1***@", value)
        value = _JWT.sub("***", value)
        value = _BEARER.sub(lambda m: f"{m.group(1)} ***", value)
        value = _ASSIGNED.sub(lambda m: f"{m.group(1)}{m.group(2)}{m.group(3)}***", value)
        value = _KEY_SHAPES.sub("***", value)
        value = _EMAIL.sub("[email]", value)
        value = _PHONE.sub("[phone]", value)
        if self.home:
            for h in {self.home, self.home.replace("\\", "/")}:
                value = value.replace(h, "~")
        return value

    def value(self, value: Any, key: str = "") -> Any:
        """A JSON-safe, redacted copy: hidden reasoning keys dropped, secret-named keys masked, long text cut."""
        from alice.config_cli import is_secret_key

        if isinstance(value, dict):
            out: dict[str, Any] = {}
            for k, v in value.items():
                ks = str(k)
                if ks in HIDDEN_KEYS:
                    continue
                out[self.text(ks)] = "***" if is_secret_key(ks) and isinstance(v, str) and v else self.value(v, ks)
            return out
        if isinstance(value, (list, tuple)):
            return [self.value(v, key) for v in value]
        if isinstance(value, str):
            return cut(self.text(value))
        if value is None or isinstance(value, (bool, int, float)):
            return value
        return cut(self.text(str(value)))


def cut(text: str, limit: int = FIELD_LIMIT) -> str:
    if len(text) <= limit:
        return text
    return text[:limit] + f"\n[trace: {len(text) - limit} more characters not kept]"


def safe(redactor: Redactor, value: Any) -> Any:
    """`redactor.value(value)`, or OMITTED when redaction fails: an unsafe field is left out, never written raw."""
    try:
        return redactor.value(value)
    except Exception:  # noqa: BLE001 - the field is dropped, the record is still written
        log.debug("trace field could not be redacted", exc_info=True)
        return OMITTED


def _new_id(prefix: str) -> str:
    return f"{prefix}-{_secrets.token_hex(5)}"


def _digest(body: Any) -> str:
    raw = json.dumps(body, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return "sha256:" + hashlib.sha256(raw.encode("utf-8")).hexdigest()


def os_info() -> dict[str, str]:
    return {"system": platform.system() or UNKNOWN, "release": platform.release() or UNKNOWN,
            "machine": platform.machine() or UNKNOWN}


# --------------------------------------------------------------------------------------------------------- writing
class Tracer:
    """One session's trace file. Every method is safe to call from any thread and never raises."""

    def __init__(self, session_id: str, redactor: Redactor | None = None, clock: Any = time.time) -> None:
        self.session_id = session_id
        self.path = trace_path(session_id)
        self.redactor = redactor or Redactor()
        self.clock = clock
        self._lock = threading.Lock()
        self._turn_last: dict[str, dict[str, str]] = {}  # turn id -> the snapshot refs of its previous call
        self._known: dict[str, str] = {}  # hash of a raw snapshot -> its reference, once it is on disk
        self._started = False

    # The one place a line is written; a full disk or a bad value only costs the trace.
    def _write(self, record: dict[str, Any]) -> None:
        if self.path is None:
            return
        try:
            line = json.dumps({"ts": round(self.clock(), 3), **record}, ensure_ascii=False, default=str)
            with self._lock:
                self.path.parent.mkdir(parents=True, exist_ok=True)
                if not self._started:
                    self._started = True
                    head = {"ts": round(self.clock(), 3), "t": "session", "format": FORMAT,
                            "session": self.session_id, "os": os_info()}
                    line = json.dumps(head, ensure_ascii=False) + "\n" + line
                with self.path.open("a", encoding="utf-8") as f:
                    f.write(line + "\n")
        except Exception:  # noqa: BLE001 - tracing never breaks the chat
            log.debug("trace line not written", exc_info=True)

    def _snapshot(self, kind: str, body: Any) -> str:
        """Store a sanitized snapshot once, by its hash; return its reference. The same prompt or tool list again (most
        calls of a chat) is looked up by the hash of its raw text instead of being redacted again."""
        try:
            raw = hashlib.sha256(json.dumps([kind, body], sort_keys=True, default=str).encode("utf-8")).hexdigest()
        except (TypeError, ValueError):
            raw = ""
        known = self._known.get(raw) if raw else None
        if known and (snapshots_dir() / f"{known.partition(':')[2]}.json").exists():  # a cleared chat took it away
            return known
        clean = safe(self.redactor, body)
        ref = _digest({"kind": kind, "body": clean})
        try:
            path = snapshots_dir() / f"{ref.partition(':')[2]}.json"
            if not path.exists():
                path.parent.mkdir(parents=True, exist_ok=True)
                tmp = path.with_suffix(f".{os.getpid()}.tmp")
                tmp.write_text(json.dumps({"format": FORMAT, "kind": kind, "ref": ref, "body": clean},
                                          ensure_ascii=False), encoding="utf-8")
                os.replace(tmp, path)
        except Exception:  # noqa: BLE001 - the call is still traced, its snapshot is missing
            log.debug("trace snapshot not written", exc_info=True)
            return ref
        if raw:
            self._known[raw] = ref
        return ref

    def begin_turn(self, text: str = "") -> str:
        turn = _new_id("t")
        self._write({"t": "turn", "turn": turn, "text": safe(self.redactor, text)})
        return turn

    def begin_call(self, turn: str, role: str, system: Any, tools: Any, messages: int = 0) -> CallScope:
        """A model request of the turn, with references to the system prompt and tool schemas it carries."""
        call = _new_id("c")
        refs = {"system": self._snapshot("system", system), "tools": self._snapshot("tools", tools or [])}
        before = self._turn_last.get(turn)
        changed = [k for k in ("system", "tools") if before is not None and before[k] != refs[k]]
        self._turn_last[turn] = refs
        rec: dict[str, Any] = {"t": "call", "turn": turn, "call": call, "role": role, **refs, "messages": messages}
        if changed:
            rec["changed"] = changed
        self._write(rec)
        return CallScope(self, turn, call, role)

    def tool_result(self, tool_call_id: str, name: str, text: str, is_error: bool, shell: str = "") -> None:
        rec: dict[str, Any] = {"t": "tool_result", "tool_call_id": str(tool_call_id or UNKNOWN), "name": name,
                               "status": "error" if is_error else "success", "text": safe(self.redactor, text)}
        if shell:
            rec["shell"] = shell
        self._write(rec)

    def marker(self, kind: str, model_input: bool, **detail: Any) -> None:
        """Compaction, truncation...: model_input=True when what the model is sent changed, False for display only."""
        self._write({"t": "marker", "kind": kind, "model_input": bool(model_input), **safe(self.redactor, detail)})


class CallScope:
    """One model call; passed to the router, which opens an attempt for every model it sends the request to."""

    def __init__(self, tracer: Tracer, turn: str, call: str, role: str) -> None:
        self.tracer, self.turn, self.call, self.role = tracer, turn, call, role
        self._n = 0
        self._lock = threading.Lock()
        self.last: Attempt | None = None

    def attempt(self, ref: str, effort: dict[str, Any] | None = None, retry_of: str = "") -> Attempt:
        with self._lock:
            self._n += 1
            n = self._n
        provider, _sep, model = str(ref).partition(":")
        att = Attempt(self, _new_id("a"), n)
        rec: dict[str, Any] = {"t": "attempt", "turn": self.turn, "call": self.call, "attempt": att.id, "seq": n,
                               "status": "started", "requested": {"provider": provider or UNKNOWN,
                                                                  "model": model or UNKNOWN}}
        if retry_of:
            rec["retry_of"] = retry_of
        kept = {k: v for k, v in (effort or {}).items() if any(w in str(k).lower() for w in _EFFORT_WORDS)}
        if kept:
            rec["effort"] = safe(self.tracer.redactor, kept)
        self.tracer._write(rec)
        self.last = att
        return att

    def skip(self, ref: str, why: str) -> None:
        self.tracer._write({"t": "skip", "call": self.call, "ref": ref, "why": safe(self.tracer.redactor, why)})

    def done(self, status: str, attempt: Attempt | None = None) -> None:
        rec: dict[str, Any] = {"t": "call_end", "call": self.call, "status": status}
        if attempt is not None:
            rec["attempt"] = attempt.id
        self.tracer._write(rec)


class Attempt:
    def __init__(self, scope: CallScope, attempt_id: str, seq: int) -> None:
        self.scope, self.id, self.seq = scope, attempt_id, seq

    def end(self, status: str, result: Any = None, error: Any = None, note: str = "") -> None:
        """Close the attempt. A second end (an answer rejected after it arrived) overrides the first when read."""
        r = self.scope.tracer.redactor
        rec: dict[str, Any] = {"t": "attempt_end", "call": self.scope.call, "attempt": self.id,
                               "status": status if status in STATUSES else "error"}
        if result is not None:
            rec["served"] = {"endpoint": str(getattr(result, "provider", "") or UNKNOWN),
                             "provider": str(getattr(result, "reported_provider", "") or UNKNOWN),
                             "model": str(getattr(result, "reported_model", "") or UNKNOWN)}
            msg = getattr(result, "message", None) or {}
            rec["text"] = safe(r, msg.get("content") if isinstance(msg.get("content"), str) else
                               getattr(result, "text", ""))
            calls = []
            for tc in msg.get("tool_calls") or []:
                fn = tc.get("function") or {} if isinstance(tc, dict) else {}
                calls.append({"id": str(tc.get("id") or UNKNOWN) if isinstance(tc, dict) else UNKNOWN,
                              "name": str(fn.get("name") or ""), "arguments": safe(r, fn.get("arguments") or "")})
            if calls:
                rec["tool_calls"] = calls
            rec["usage"] = safe(r, getattr(result, "usage", None) or {})
            rec["finish"] = str(getattr(result, "finish", "") or "")
            rec["reasoned"] = bool(getattr(result, "reasoned", False))  # that it reasoned, never what
        if error is not None:
            rec["error"] = safe(r, f"{type(error).__name__}: {error}")
        if note:
            rec["note"] = note
        self.scope.tracer._write(rec)


# Router hooks: `trace` is a CallScope or None; tracing can never break a model call.
def start(trace: Any, ref: str, effort: dict[str, Any] | None = None, retry_of: str = "") -> Attempt | None:
    if trace is None:
        return None
    try:
        return trace.attempt(ref, effort, retry_of)
    except Exception:  # noqa: BLE001
        log.debug("trace attempt not opened", exc_info=True)
        return None


def end(att: Attempt | None, status: str, result: Any = None, error: Any = None, note: str = "") -> None:
    if att is None:
        return
    try:
        att.end(status, result, error, note)
    except Exception:  # noqa: BLE001
        log.debug("trace attempt not closed", exc_info=True)


def skip(trace: Any, ref: str, why: str) -> None:
    if trace is None:
        return
    try:
        trace.skip(ref, why)
    except Exception:  # noqa: BLE001
        log.debug("trace skip not written", exc_info=True)


def done(trace: Any, status: str, att: Attempt | None = None) -> None:
    if trace is None:
        return
    try:
        trace.done(status, att)
    except Exception:  # noqa: BLE001
        log.debug("trace call end not written", exc_info=True)


# --------------------------------------------------------------------------------------------------------- reading
def read(session_id: str) -> list[dict[str, Any]]:
    """The session's records; [] for a session without a trace (chats from before tracing, or with it off). A line cut
    short by a crash is skipped."""
    path = trace_path(session_id)
    if path is None or not path.exists():
        return []
    out: list[dict[str, Any]] = []
    try:
        text = path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return []
    for line in text.splitlines():
        try:
            rec = json.loads(line)
        except ValueError:
            continue
        if isinstance(rec, dict):
            out.append(rec)
    return out


def attempts(records: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Every attempt with its final state: the dispatch record merged with its last end. No end = "incomplete"."""
    by_id: dict[str, dict[str, Any]] = {}
    for rec in records:
        if rec.get("t") == "attempt":
            by_id[rec["attempt"]] = {**rec, "status": "incomplete"}
        elif rec.get("t") == "attempt_end" and rec.get("attempt") in by_id:
            row = by_id[rec["attempt"]]
            row.update({k: v for k, v in rec.items() if k not in ("t", "ts")})
            row["ended"] = rec.get("ts")
    return list(by_id.values())


def _referenced(path: Path) -> set[str]:
    refs: set[str] = set()
    try:
        text = path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return refs
    for line in text.splitlines():
        try:
            rec = json.loads(line)
        except ValueError:
            continue
        if isinstance(rec, dict) and rec.get("t") == "call":
            refs.update(str(rec.get(k) or "").partition(":")[2] for k in ("system", "tools"))
    return refs


def collect_snapshots() -> int:
    """Delete snapshots no remaining trace refers to. Returns how many went."""
    d, snaps = traces_dir(), snapshots_dir()
    if not snaps.is_dir():
        return 0
    used: set[str] = set()
    for f in d.glob("*.jsonl"):
        used |= _referenced(f)
    gone = 0
    for s in snaps.glob("*.json"):
        if s.stem not in used:
            s.unlink(missing_ok=True)
            gone += 1
    return gone


def delete(session_id: str) -> bool:
    """Delete one session's trace and the snapshots only it used."""
    path = trace_path(session_id)
    if path is None or not path.exists():
        return False
    try:
        path.unlink(missing_ok=True)
        collect_snapshots()
    except OSError:
        log.debug("trace not deleted", exc_info=True)
        return False
    return True


def delete_all() -> int:
    """Delete every trace and snapshot. Returns how many sessions' traces went."""
    d = traces_dir()
    n = 0
    for f in d.glob("*.jsonl"):
        f.unlink(missing_ok=True)
        n += 1
    collect_snapshots()
    return n


def expire(days: int, now: float | None = None) -> int:
    """Delete traces untouched for more than `days` days (0 = keep forever), then their unused snapshots."""
    if days <= 0:
        return 0
    limit = (time.time() if now is None else now) - days * 86400
    n = 0
    for f in traces_dir().glob("*.jsonl"):
        try:
            if f.stat().st_mtime < limit:
                f.unlink(missing_ok=True)
                n += 1
        except OSError:
            continue
    if n:
        collect_snapshots()
    return n


_expired_once = False


def open_tracer(cfg: Any, session_id: str) -> Tracer | None:
    """The session's tracer when [traces] is on, else None. The first one of a process also deletes expired traces."""
    global _expired_once
    try:
        on, days = settings(cfg)
        if not on or trace_path(session_id) is None:
            return None
        if not _expired_once:
            _expired_once = True
            expire(days)
        return Tracer(session_id, Redactor.for_config(cfg))
    except Exception:  # noqa: BLE001 - a broken setup means no trace, never a broken chat
        log.debug("tracer not opened", exc_info=True)
        return None
