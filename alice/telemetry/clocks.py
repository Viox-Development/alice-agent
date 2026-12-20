"""Six Clocks structured telemetry: one JSONL row per task, from request to verified end (issue #1353).

The six clocks of a task (wall-clock epoch seconds, monotonic within a row):

    t_request       the request arrived (end of speech / text submit / tool call entry)
    t_feedback      the first HUD line or audio acknowledgement
    t_first_intent  the first route or action was emitted (deterministic route, S1 or S2 model call)
    t_first_action  the first UIA/DOM/OS input was dispatched
    t_verified_done the post-action read-back confirmed the expected state
    t_total         the task ended; `status` is one of verified / unverified / failed / needs_confirmation / stopped

A stage that was never reached stays null: an instant tool call has no model intent, a task that failed before acting
has no t_first_action, a task that ended unverified has no t_verified_done.

Every row also carries:

- `cold_start`: the first task of its type in this process (caches, models and the browser are cold); later ones warm;
- the model call counts split by tier: S1 = System One decision engine (Jev), S2 = System Two (an LLM call);
- a token and USD estimate (rough default rate when the caller has no price table);
- the CPU / RAM / VRAM delta of this process and its own child processes (own PID tree only, never other processes
  matched by name);
- the per-step trace (`steps`, bounded).

Rows are appended to `default_trace_dir()/six_clocks.jsonl` (`~/.alice/tmp/traces`, or `$ALICE_TRACE_DIR`).
Serialising a row costs well under a millisecond: resource sampling never scans the process list on the hot path
(the child PID list is cached and refreshed in a background thread because a recursive scan takes ~90 ms on Windows).
"""

from __future__ import annotations

import contextvars
import functools
import inspect
import json
import os
import sys
import threading
import time
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Iterator

import psutil

TRACE_FILE = "six_clocks.jsonl"
TRACE_MAX = 4_000_000  # bytes: past this the older half of the file is dropped when a new row is written
MAX_STEPS = 200  # per-step trace lines kept in a row
CHARS_PER_TOKEN = 3.5  # same rule as providers.router.estimate_tokens
IMAGE_PART_TOKENS = 1100  # what providers.router.estimate_tokens charges for one image part
USD_PER_MTOK = 0.60  # rough blended rate (USD per million tokens) when no price table is available
TERMINAL_STATUSES = ("verified", "unverified", "failed", "needs_confirmation", "stopped")

# Status names used by the callers (ReflexResult, TaskResult, ...) mapped onto the five terminal states.
_STATUS_ALIASES = {
    "done": "verified", "ok": "verified", "success": "verified", "completed": "verified", "clicked": "verified",
    "steps_done": "verified", "likely_done": "unverified", "acted": "unverified", "running": "unverified",
    "error": "failed", "fail": "failed", "needs_help": "failed", "max_steps": "failed", "timeout": "failed",
    "needs_login": "needs_confirmation",
    "aborted": "stopped", "cancelled": "stopped", "canceled": "stopped", "durduruldu": "stopped",
}

_MB = 1024.0 * 1024.0


def default_trace_dir() -> Path:
    """Where the Six Clocks JSONL rows go: $ALICE_TRACE_DIR, else <alice home>/tmp/traces."""
    env = os.environ.get("ALICE_TRACE_DIR", "").strip()
    if env:
        return Path(env).expanduser()
    try:
        from alice.config import alice_home

        return alice_home() / "tmp" / "traces"
    except Exception:  # noqa: BLE001 - config must not be required to write telemetry
        return Path.home() / ".alice" / "tmp" / "traces"


def normalize_status(status: Any) -> str:
    """Map a caller's status name onto one of the terminal states (verified / unverified / failed /
    needs_confirmation / stopped)."""
    s = str(status or "").strip().lower()
    if s in TERMINAL_STATUSES:
        return s
    if s in _STATUS_ALIASES:
        return _STATUS_ALIASES[s]
    if "fail" in s or "error" in s:
        return "failed"
    if "stop" in s or "cancel" in s or "abort" in s:
        return "stopped"
    if "confirm" in s or "login" in s:
        return "needs_confirmation"
    return "unverified"


def usd_for_tokens(tokens: int) -> float:
    """Rough USD estimate for a token count (the default blended rate)."""
    return round(max(0, int(tokens or 0)) * USD_PER_MTOK / 1_000_000, 6)


def estimate_text_tokens(*texts: Any) -> int:
    """Rough token count of the given texts (chars / 3.5, the router's rule)."""
    chars = sum(len(t) for t in texts if t)
    return int(chars / CHARS_PER_TOKEN) if chars else 0


def estimate_messages_tokens(messages: Any, tools: Any = None) -> int:
    """Token estimate for chat messages: the router's own estimator when it can be imported (it counts an image
    part as 1100 tokens instead of its base64 size), otherwise a plain character count."""
    try:
        from alice.providers.router import estimate_tokens

        return int(estimate_tokens(messages, tools))
    except Exception:  # noqa: BLE001 - telemetry must never fail a task
        try:
            total = 0
            for m in messages or []:
                if not isinstance(m, dict):
                    continue
                content = m.get("content")
                if isinstance(content, str):
                    total += estimate_text_tokens(content)
                elif isinstance(content, list):
                    # multimodal (vision) messages: text parts by size, an image part at the router's fixed rate
                    for part in content:
                        if isinstance(part, dict):
                            if part.get("type") == "text" or isinstance(part.get("text"), str):
                                total += estimate_text_tokens(part.get("text") or "")
                            elif part.get("type") in ("image_url", "image", "input_image"):
                                total += IMAGE_PART_TOKENS
            return total
        except Exception:
            return 0


def _brief(value: Any, limit: int = 300) -> str:
    text = " ".join(str(value or "").split())
    return text if len(text) <= limit else text[: limit - 1] + "…"


def _r(value: float | None, digits: int = 6) -> float | None:
    return None if value is None else round(float(value), digits)


def exception_status(exc: BaseException) -> str:
    """The terminal status for a raised error: `stopped` when the tool/agent reports a user stop, else `failed`."""
    if isinstance(exc, KeyboardInterrupt):
        return "stopped"
    text = str(exc).lower()
    # only an explicit user stop counts: a network error such as "request cancelled by server" is a failure
    if any(phrase in text for phrase in ("durduruldu", "user stopped", "stopped by user", "user interrupt",
                                         "interrupted by user", "user cancelled", "user canceled",
                                         "cancelled by user", "canceled by user", "kullanıcı durdurdu")):
        return "stopped"
    return "failed"


# ----------------------------------------------------------------------------- cold / warm runs
_warmed: set[str] = set()
_warm_lock = threading.Lock()


def claim_cold(task_type: str) -> bool:
    """True for the first task of its type in this process; marks the type warm for the following ones."""
    with _warm_lock:
        if task_type in _warmed:
            return False
        _warmed.add(task_type)
        return True


def reset_warm_state(task_type: str | None = None) -> None:
    """Forget which task types ran already (tests; a fresh start of the process)."""
    with _warm_lock:
        if task_type is None:
            _warmed.clear()
        else:
            _warmed.discard(task_type)


# ----------------------------------------------------------------------------- own PID tree resources
_tree_cache: dict[int, tuple[float, tuple[int, ...]]] = {}
_tree_scanning: set[int] = set()
_tree_lock = threading.Lock()
_TREE_TTL = 3.0  # seconds: how long a scanned child PID list is reused
_self_proc: psutil.Process | None = None


def _scan_children(root_pid: int) -> tuple[int, ...]:
    try:
        return tuple(p.pid for p in psutil.Process(root_pid).children(recursive=True))
    except Exception:  # noqa: BLE001 - the process is gone or its children are not readable
        return ()


def tree_pids(root_pid: int | None = None, *, wait: bool = False) -> tuple[int, ...]:
    """Child PIDs of this process (its own tree only). A recursive scan takes ~90 ms on Windows, so the result is
    cached and refreshed in a background thread; the hot path never blocks on it. `wait=True` scans right now (the
    end sample of a task, off the hot path) so children spawned during the task are counted."""
    root = int(root_pid or os.getpid())
    now = time.monotonic()
    with _tree_lock:
        cached = _tree_cache.get(root)
        fresh = cached is not None and now - cached[0] < _TREE_TTL
        if fresh or not wait:
            if not fresh and root not in _tree_scanning:
                _tree_scanning.add(root)
                threading.Thread(target=_refresh_tree, args=(root,), name="six-clocks-tree", daemon=True).start()
            return cached[1] if cached else ()
    pids = _scan_children(root)
    with _tree_lock:
        _tree_cache[root] = (time.monotonic(), pids)
        _tree_scanning.discard(root)
    return pids


def _refresh_tree(root: int) -> None:
    try:
        pids = _scan_children(root)
        with _tree_lock:
            _tree_cache[root] = (time.monotonic(), pids)
    except Exception:  # noqa: BLE001
        pass
    finally:
        with _tree_lock:
            _tree_scanning.discard(root)


def _this_process() -> psutil.Process:
    global _self_proc
    pid = os.getpid()
    if _self_proc is None or _self_proc.pid != pid:
        _self_proc = psutil.Process(pid)
    return _self_proc


def sample_resources(vram_sampler: Callable[[], dict[int, float]] | None = None, *,
                     wait: bool = False) -> tuple[float, float, float]:
    """(cpu_percent, rss_mb, vram_mb) for this process and its own child processes. Costs well under a millisecond:
    one memory_info/cpu_percent read per already-known PID and no process-list scan (unless `wait=True`)."""
    try:
        me = os.getpid()
        cpu = 0.0
        rss = 0.0
        pids = [me, *tree_pids(me, wait=wait)]
        for pid in pids:
            try:
                proc = _this_process() if pid == me else psutil.Process(pid)
                cpu += proc.cpu_percent(interval=None)
                rss += proc.memory_info().rss
            except (psutil.Error, OSError):
                continue
        vram = 0.0
        if vram_sampler is not None:
            try:
                usage = vram_sampler() or {}
                wanted = set(pids)
                vram = sum(float(v) for pid, v in usage.items() if int(pid) in wanted) / _MB
            except Exception:  # noqa: BLE001 - VRAM is an optional, best-effort sample
                vram = 0.0
        return cpu, rss / _MB, vram
    except Exception:  # noqa: BLE001 - telemetry must not fail a task
        return 0.0, 0.0, 0.0


# ----------------------------------------------------------------------------- the clocks
@dataclass
class SixClocks:
    """The six timestamps and counters of one task. Null timestamps = the stage was not reached."""

    t_request: float = 0.0
    t_feedback: float | None = None
    t_first_intent: float | None = None
    t_first_action: float | None = None
    t_verified_done: float | None = None
    t_total: float | None = None
    cold_start: bool = False
    llm_calls: int = 0
    s1_calls: int = 0
    s2_calls: int = 0
    token_est: int = 0
    usd_est: float = 0.0
    cpu_percent_delta: float = 0.0
    rss_mb_delta: float = 0.0
    vram_mb_delta: float = 0.0
    status: str = "running"
    task_type: str = "reflex"
    goal: str = ""
    # not part of the serialised clocks
    _unused: list[Any] = field(default_factory=list, repr=False, compare=False)

    def to_dict(self) -> dict[str, Any]:
        return {
            "task_type": self.task_type,
            "goal": self.goal,
            "status": self.status,
            "cold_start": bool(self.cold_start),
            "t_request": _r(self.t_request),
            "t_feedback": _r(self.t_feedback),
            "t_first_intent": _r(self.t_first_intent),
            "t_first_action": _r(self.t_first_action),
            "t_verified_done": _r(self.t_verified_done),
            "t_total": _r(self.t_total),
            "llm_calls": int(self.llm_calls),
            "s1_calls": int(self.s1_calls),
            "s2_calls": int(self.s2_calls),
            "token_est": int(self.token_est),
            "usd_est": round(float(self.usd_est), 6),
            "cpu_percent_delta": round(float(self.cpu_percent_delta), 2),
            "rss_mb_delta": round(float(self.rss_mb_delta), 2),
            "vram_mb_delta": round(float(self.vram_mb_delta), 2),
        }


def _enforce_monotonic(c: SixClocks) -> None:
    """t_request <= t_feedback <= t_first_intent <= t_first_action <= t_verified_done <= t_total for the stages
    that exist. An out-of-order reading (e.g. feedback arriving after the action) is raised to the stage before it;
    clocks were built on the same monotonic base, so this only guards against caller-supplied wall-clock values."""
    prev = c.t_request
    for name in ("t_feedback", "t_first_intent", "t_first_action", "t_verified_done", "t_total"):
        cur = getattr(c, name)
        if cur is None:
            continue
        if cur < prev:
            cur = prev
            setattr(c, name, cur)
        prev = cur


class SixClocksTracker:
    """One task: stamp the stages as they happen, then `finalize(status)` writes the JSONL row.

    Timestamps are built from wall clock + perf_counter so stages are ordered at sub-millisecond precision even
    though time.time() ticks in ~15 ms steps on Windows."""

    def __init__(self, task_type: str = "reflex", goal: str = "", trace_dir: Any = None, *,
                 cold_start: bool | None = None, measure_resources: bool = True,
                 vram_sampler: Callable[[], dict[int, float]] | None = None, t_request: float | None = None):
        wall, perf = time.time(), time.perf_counter()
        self._t0_wall, self._t0_perf = wall, perf
        if cold_start is None:
            cold = claim_cold(task_type)
        else:
            cold = bool(cold_start)
            with _warm_lock:
                _warmed.add(task_type)
        self.clocks = SixClocks(t_request=float(t_request) if t_request is not None else wall, cold_start=cold,
                                task_type=task_type, goal=_brief(goal))
        self.trace_dir = Path(trace_dir) if trace_dir is not None else default_trace_dir()
        self._lock = threading.Lock()
        self._steps: list[dict[str, Any]] = []
        self._dropped = 0
        self._meta: dict[str, Any] = {}
        self._error = ""
        self._finalized = False
        self._row: dict[str, Any] | None = None
        self._measure = measure_resources
        self._vram_sampler = vram_sampler
        self._start = sample_resources(vram_sampler) if measure_resources else (0.0, 0.0, 0.0)

    # ------------------------------------------------------------------ basics
    @property
    def finalized(self) -> bool:
        return self._finalized

    def _now(self) -> float:
        return self._t0_wall + (time.perf_counter() - self._t0_perf)

    def _stamp(self, name: str, t: float | None) -> float:
        """Set a clock once (the first event wins) and return its value."""
        with self._lock:
            cur = getattr(self.clocks, name)
            if cur is None:
                cur = float(t) if t is not None else self._now()
                setattr(self.clocks, name, cur)
            return cur

    # ------------------------------------------------------------------ clocks
    def mark_feedback(self, t: float | None = None) -> float:
        """The first HUD line or audio acknowledgement."""
        return self._stamp("t_feedback", t)

    def mark_intent(self, tier: str | None = None, t: float | None = None, tokens: int = 0,
                    usd: float | None = None) -> float:
        """The first route or action was emitted. `tier` says where it came from: None for a deterministic route
        (no model call), "s1" for the System One decision engine, "s2" for a System Two LLM call. Every call with a
        tier is counted against that tier, together with its token/USD estimate."""
        at = self._stamp("t_first_intent", t)
        if tier:
            tier = str(tier).lower()
            with self._lock:
                self.clocks.llm_calls += 1
                if tier == "s1":
                    self.clocks.s1_calls += 1
                elif tier == "s2":
                    self.clocks.s2_calls += 1
                self.clocks.token_est += max(0, int(tokens or 0))
                cost = usd if usd is not None else usd_for_tokens(tokens)
                self.clocks.usd_est = round(self.clocks.usd_est + float(cost), 6)
        return at

    def mark_first_action(self, t: float | None = None) -> float:
        """The first UIA/DOM/OS input was dispatched."""
        return self._stamp("t_first_action", t)

    def mark_verified_done(self, t: float | None = None) -> float:
        """The post-action read-back confirmed the expected state."""
        return self._stamp("t_verified_done", t)

    # ------------------------------------------------------------------ per-step trace
    def add_step(self, name: Any, ms: float | None = None, **fields: Any) -> dict[str, Any]:
        """One line of the per-step trace: what happened at step `name` (an index, an action, a phase), how long it
        took and any facts worth keeping. The oldest lines are dropped past MAX_STEPS and counted."""
        row: dict[str, Any] = {"step": name, "ts": round(self._now(), 3)}
        if ms is not None:
            row["ms"] = round(float(ms), 1)
        for k, v in fields.items():
            if v is None or v == "":
                continue
            row[k] = round(v, 3) if isinstance(v, float) else v
        with self._lock:
            self._steps.append(row)
            if len(self._steps) > MAX_STEPS:
                self._dropped += len(self._steps) - MAX_STEPS
                del self._steps[: len(self._steps) - MAX_STEPS]
            row["n"] = len(self._steps) + self._dropped
        return row

    @property
    def steps(self) -> list[dict[str, Any]]:
        return list(self._steps)

    def set_meta(self, **fields: Any) -> None:
        """Extra facts for the row's `meta` object."""
        with self._lock:
            self._meta.update(fields)

    # ------------------------------------------------------------------ finish
    def finish(self, status: str = "unverified", **kw: Any) -> dict[str, Any]:
        return self.finalize(status, **kw)

    def finalize(self, status: str = "unverified", *, token_est: int | None = None, usd_est: float | None = None,
                 error: str = "", meta: dict[str, Any] | None = None,
                 t_total: float | None = None) -> dict[str, Any]:
        """Close the task: fill the monotonic chain and the resource deltas, append the JSONL row, return it.
        One task = one row: calling it again returns the first row without writing twice."""
        with self._lock:
            if self._row is not None:
                return self._row
            c = self.clocks
            c.status = normalize_status(status)
            c.t_total = float(t_total) if t_total is not None else self._now()
            if token_est is not None:
                c.token_est = max(0, int(token_est))
            if usd_est is not None:
                c.usd_est = round(float(usd_est), 6)
            end_cpu, end_rss, end_vram = (sample_resources(self._vram_sampler, wait=True) if self._measure
                                           else (0.0, 0.0, 0.0))
            c.cpu_percent_delta = max(0.0, end_cpu - self._start[0]) if self._measure else 0.0
            c.rss_mb_delta = (end_rss - self._start[1]) if self._measure else 0.0
            c.vram_mb_delta = (end_vram - self._start[2]) if self._measure else 0.0
            _enforce_monotonic(c)
            data = c.to_dict()
            row: dict[str, Any] = {"trace": "six_clocks", "v": 1, "ts": round(c.t_request, 3), **data,
                                   "duration_ms": round((c.t_total - c.t_request) * 1000, 3)}
            err = _brief(error) or self._error
            if err:
                row["error"] = err
            all_meta = {**self._meta, **(meta or {})}
            if all_meta:
                row["meta"] = all_meta
            row["steps"] = list(self._steps)
            row["step_count"] = len(self._steps) + self._dropped
            if self._dropped:
                row["steps_dropped"] = self._dropped
            self._row = row
            self._finalized = True
        _append(self.trace_dir, row)
        return row

    def fail(self, error: Any, status: str = "failed", **kw: Any) -> dict[str, Any]:
        """finalize as failed (or stopped) with an error message."""
        return self.finalize(normalize_status(status), error=_brief(error), **kw)


# ----------------------------------------------------------------------------- JSONL sink
_file_lock = threading.Lock()


@contextmanager
def _trace_lock(trace_dir: Path) -> Iterator[None]:
    """Cross-process lock around the trace file: two Alice processes may append to it at the same time (#1353
    review). Best effort — if the lock file cannot be opened or taken, the write still happens."""
    f = None
    try:
        f = (trace_dir / ".six_clocks.lock").open("a+b")
    except OSError:
        f = None
    locked = False
    if f is not None:
        try:
            if sys.platform == "win32":
                import msvcrt

                if f.seek(0, os.SEEK_END) == 0:
                    f.write(b"0")
                    f.flush()
                for _ in range(300):  # up to ~3 s, then go on without the lock rather than drop the row
                    try:
                        f.seek(0)
                        msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, 1)
                        locked = True
                        break
                    except OSError:
                        time.sleep(0.01)
            else:
                import fcntl

                fcntl.flock(f.fileno(), fcntl.LOCK_EX)
                locked = True
        except Exception:  # noqa: BLE001 - a lock problem must not lose the row
            locked = False
    try:
        yield
    finally:
        if f is not None:
            try:
                if locked:
                    if sys.platform == "win32":
                        import msvcrt

                        f.seek(0)
                        msvcrt.locking(f.fileno(), msvcrt.LK_UNLCK, 1)
                    else:
                        import fcntl

                        fcntl.flock(f.fileno(), fcntl.LOCK_UN)
            except Exception:  # noqa: BLE001
                pass
            try:
                f.close()
            except Exception:  # noqa: BLE001
                pass


def _prune(path: Path) -> bool:
    """Drop the older half of the trace file. Written to a temp file and swapped in, so a reader never sees half
    a file; when the swap fails (Windows: the file is open elsewhere) the prune is left to the next row."""
    lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
    tmp = path.with_name(f"{path.name}.{os.getpid()}.tmp")
    try:
        tmp.write_text("\n".join(lines[len(lines) // 2:]) + "\n", encoding="utf-8")
        os.replace(tmp, path)
        return True
    except OSError:
        try:
            tmp.unlink()
        except OSError:
            pass
        return False


def _append(trace_dir: Path, row: dict[str, Any]) -> None:
    """Append one row to <trace_dir>/six_clocks.jsonl. A write error never fails the task."""
    try:
        path = trace_dir / TRACE_FILE
        trace_dir.mkdir(parents=True, exist_ok=True)
        line = json.dumps(row, ensure_ascii=False, separators=(",", ":"), default=str)
        with _file_lock:
            with _trace_lock(trace_dir):
                with path.open("a", encoding="utf-8") as f:
                    f.write(line + "\n")
                try:
                    if path.stat().st_size > TRACE_MAX:
                        _prune(path)
                except OSError:
                    pass  # the row is already written; pruning is retried on the next one
    except OSError:
        pass  # telemetry must not break the task


def load_traces(trace_dir: Any = None, task_type: str | None = None) -> list[dict[str, Any]]:
    """The Six Clocks rows written so far (optionally only one task type); unreadable lines are skipped."""
    path = (Path(trace_dir) if trace_dir is not None else default_trace_dir()) / TRACE_FILE
    try:
        text = path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return []
    rows: list[dict[str, Any]] = []
    for line in text.splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            row = json.loads(line)
        except ValueError:
            continue
        if isinstance(row, dict) and (task_type is None or row.get("task_type") == task_type):
            rows.append(row)
    return rows


# ----------------------------------------------------------------------------- wiring helpers
_current: contextvars.ContextVar["SixClocksTracker | None"] = contextvars.ContextVar("alice_six_clocks", default=None)


def current_tracker() -> SixClocksTracker | None:
    """The tracker of the task running in this context (None outside a `tracing` block)."""
    return _current.get()


@contextmanager
def tracing(task_type: str, goal: str = "", *, trace_dir: Any = None, cold_start: bool | None = None,
            measure_resources: bool = True,
            vram_sampler: Callable[[], dict[int, float]] | None = None) -> Iterator[SixClocksTracker]:
    """`with tracing("browser", "browser scroll") as clocks:` - one task for the block.

    The block may finalize the tracker itself (the status it gives is kept). Otherwise the block's end finalizes
    it: `unverified` on a normal exit, `failed` / `stopped` when it raises."""
    tracker = SixClocksTracker(task_type, goal, trace_dir=trace_dir, cold_start=cold_start,
                               measure_resources=measure_resources, vram_sampler=vram_sampler)
    token = _current.set(tracker)
    try:
        yield tracker
    except BaseException as e:
        if not tracker.finalized:
            tracker.finalize(status=exception_status(e), error=_brief(f"{type(e).__name__}: {e}"))
        raise
    else:
        if not tracker.finalized:
            tracker.finalize(status="unverified")
    finally:
        _current.reset(token)


def traced_tool(task_type: str) -> Callable[[Callable[..., Any]], Callable[..., Any]]:
    """Decorator for a deterministic synchronous tool `run()` method (desktop tools).

    One call is one task: t_request at entry, t_feedback (the call is accepted), t_first_intent (the route is
    emitted deterministically, no model call), t_first_action (the body starts dispatching to UIA/DOM/OS),
    t_verified_done (the call returned successfully: its result is the read-back), t_total at exit. An exception or
    an error result is recorded as `failed` (or `stopped` when the tool reports a user stop)."""

    def deco(fn: Callable[..., Any]) -> Callable[..., Any]:
        try:
            sig: inspect.Signature | None = inspect.signature(fn)
        except (TypeError, ValueError):
            sig = None

        @functools.wraps(fn)
        def wrapper(self: Any, *args: Any, **kwargs: Any) -> Any:
            action = ""
            if sig is not None:
                try:
                    action = str(sig.bind_partial(self, *args, **kwargs).arguments.get("action") or "")
                except Exception:  # noqa: BLE001 - the goal text is only a label
                    action = ""
            task = str(getattr(self, "name", task_type))
            clocks = SixClocksTracker(task_type, f"{task} {action}".strip())
            clocks.mark_feedback()
            clocks.mark_intent()
            clocks.mark_first_action()
            try:
                res = fn(self, *args, **kwargs)
            except BaseException as e:
                clocks.finalize(status=exception_status(e), error=_brief(f"{type(e).__name__}: {e}"))
                raise
            if getattr(res, "is_error", False):
                clocks.finalize(status="failed", error=_brief(getattr(res, "text", "")))
            else:
                clocks.mark_verified_done()
                clocks.finalize(status="verified")
            return res

        return wrapper

    return deco
