"""Key pool: use multiple API keys of one provider together.

If GEMINI_API_KEY, GEMINI_API_KEY_2, GEMINI_API_KEY_3 ... exist in .env, requests are shared between them in turn
([agent] key_strategy = "round-robin", the default), or the first one is used until it runs out ("fill-first").
When a key returns an error:
  rate_limit (429) -> that key waits on that model for retry-after seconds (20 sec if none), and the same request
                      is tried with the next key
  quota            -> if it is a daily quota, that key is closed on that model until the reset (also written to
                      disk), otherwise 1 hour
  auth             -> the key is closed for this session (wrong or revoked), and work continues with the others
When all keys are used up, the router gets an error that says when the soonest key opens; it puts that model in
cooldown as usual.
Once the stream has started (the user has started seeing the text), the key is not changed;
the error goes to the router.
"""

from __future__ import annotations

import hashlib
import json
import threading
import time
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any, Callable

from alice.config import ProviderConfig, alice_home
from alice.providers.openai_compat import ProviderError

ROTATE = ("rate_limit", "quota", "auth")
COOLDOWN = {"rate_limit": 20.0, "quota": 3600.0}
# Every provider's pool shares key-cooldowns.json: one pool's read-modify-write must not overwrite another's.
_FILE_LOCK = threading.Lock()


def fingerprint(key: str) -> str:
    return hashlib.sha256(key.encode("utf-8")).hexdigest()[:12]


@dataclass
class KeyState:
    key: str
    client: Any
    dead: str = ""  # auth error: reason
    uses: int = 0
    errors: int = 0
    last_error: str = ""

    @property
    def fp(self) -> str:
        return fingerprint(self.key)


class KeyPool:
    def __init__(self, pc: ProviderConfig, make: Callable[[ProviderConfig], Any], strategy: str = "round-robin",
                 path: Path | None = None):
        self.pc = pc
        self.name = pc.name
        self.cfg = pc
        self.strategy = strategy if strategy in ("round-robin", "fill-first") else "round-robin"
        self.keys = [KeyState(k, make(replace(pc, key_override=k))) for k in pc.api_keys]
        self.until: dict[tuple[str, str], float] = {}  # (key fingerprint, model) -> monotonic
        self.kind: dict[tuple[str, str], str] = {}
        self._next = 0
        self._lock = threading.Lock()
        self.path = path or alice_home() / "key-cooldowns.json"
        self._load()

    # ------------------------------------------------------------------------------- persistent daily quota
    def _load(self) -> None:
        try:
            saved = json.loads(self.path.read_text(encoding="utf-8")).get(self.name) or {}
        except (OSError, ValueError, AttributeError):
            return
        wall, mono = time.time(), time.monotonic()
        for k, until in saved.items():
            fp, _, model = k.partition("|")
            try:
                left = float(until) - wall
            except (TypeError, ValueError):
                continue
            if left > 0:
                self.until[(fp, model)] = mono + left
                self.kind[(fp, model)] = "quota"

    def _save(self) -> None:
        from alice.filelock import file_lock

        wall, mono = time.time(), time.monotonic()
        with self._lock:  # requests run in parallel: another one may be adding a wait right now
            until, kind = dict(self.until), dict(self.kind)
        mine = {f"{fp}|{model}": round(wall + (u - mono)) for (fp, model), u in until.items()
                if kind.get((fp, model)) == "quota" and u - mono > 600}
        with _FILE_LOCK, file_lock(self.path.with_suffix(".lock")):  # the core and the app share the file
            try:
                data = json.loads(self.path.read_text(encoding="utf-8"))
                if not isinstance(data, dict):
                    data = {}
            except (OSError, ValueError):
                data = {}
            saved = data.get(self.name)
            for k, v in (saved.items() if isinstance(saved, dict) else ()):
                if isinstance(v, (int, float)) and v > wall:  # another process's wait: a pool never lifts one
                    mine[k] = max(v, mine.get(k, 0))
            data[self.name] = mine
            try:
                self.path.parent.mkdir(parents=True, exist_ok=True)
                self.path.write_text(json.dumps(data, indent=1), encoding="utf-8")
            except OSError:
                pass  # key state is a convenience; it is rebuilt from the next requests

    # --------------------------------------------------------------------------------------- selection
    def _waiting(self, ks: KeyState, model: str, now: float) -> float:
        return max(self.until.get((ks.fp, model), 0.0), self.until.get((ks.fp, "*"), 0.0)) - now

    def order(self, model: str, now: float | None = None) -> list[KeyState]:
        now = time.monotonic() if now is None else now
        with self._lock:
            n = len(self.keys)
            start = self._next % n if self.strategy == "round-robin" and n else 0
            if self.strategy == "round-robin":
                self._next += 1
        ring = self.keys[start:] + self.keys[:start]
        return [k for k in ring if not k.dead and self._waiting(k, model, now) <= 0]

    def _penalize(self, ks: KeyState, model: str, e: ProviderError) -> None:
        from alice.providers.router import seconds_until_reset

        ks.errors += 1
        ks.last_error = str(e)[:200]
        if e.kind == "auth":
            ks.dead = ks.last_error
            return
        if e.kind == "quota":
            wait = seconds_until_reset(self.name, self.pc.base_url) if getattr(e, "daily", False) else (
                e.retry_after or COOLDOWN["quota"])  # what the provider said, as the router does
        else:
            wait = e.retry_after or COOLDOWN["rate_limit"]
        with self._lock:
            self.until[(ks.fp, model)] = time.monotonic() + max(1.0, min(wait, 36 * 3600))
            self.kind[(ks.fp, model)] = e.kind
        if e.kind == "quota":
            self._save()

    def _run(self, model: str, call: Callable[[Any, list[bool]], Any]) -> Any:
        keys = self.order(model)
        if not keys:
            now = time.monotonic()
            live = [k for k in self.keys if not k.dead]
            if not live:
                raise ProviderError("auth", f"{self.name}: all keys are invalid")
            wait = min(self._waiting(k, model, now) for k in live)
            kinds = {self.kind.get((k.fp, model)) for k in live}
            kind = "quota" if kinds == {"quota"} else "rate_limit"
            raise ProviderError(kind, f"{self.name}: all {len(live)} keys are waiting ({int(wait)} s)",
                                retry_after=wait, daily=kind == "quota" and wait > 3600)
        last: ProviderError | None = None
        for ks in keys:
            emitted = [False]
            try:
                res = call(ks.client, emitted)
            except ProviderError as e:
                if e.kind not in ROTATE or emitted[0]:
                    raise
                self._penalize(ks, model, e)
                last = e
                continue
            ks.uses += 1
            return res
        assert last is not None
        raise self._all_failed(model, last)

    def _all_failed(self, model: str, last: ProviderError) -> ProviderError:
        """The router rests the model by this error: it must say when the soonest key opens, not the last one."""
        from alice.providers.router import seconds_until_reset

        live = [k for k in self.keys if not k.dead]
        if not live:
            return last
        now = time.monotonic()
        wait = max(1.0, min(self._waiting(k, model, now) for k in live))
        kind = "quota" if {self.kind.get((k.fp, model)) for k in live} == {"quota"} else "rate_limit"
        daily = kind == "quota" and last.daily and wait >= seconds_until_reset(self.name, self.pc.base_url) - 60
        err = ProviderError(kind, str(last).removeprefix(f"[{last.kind}] "), last.status, retry_after=wait, daily=daily)
        err.usage_limit = getattr(last, "usage_limit", False)
        return err

    # ----------------------------------------------------------------------- provider interface
    def chat(self, model: str, messages: list[dict[str, Any]], **kw: Any) -> Any:
        return self._run(model, lambda c, _e: c.chat(model, messages, **kw))

    def chat_stream(self, model: str, messages: list[dict[str, Any]], on_delta: Callable[[str], None],
                    **kw: Any) -> Any:
        def call(c: Any, emitted: list[bool]) -> Any:
            def delta(piece: str) -> None:
                emitted[0] = True
                on_delta(piece)

            return c.chat_stream(model, messages, delta, **kw)

        return self._run(model, call)

    def warm_up(self, model: str = "") -> bool:
        """The client whose turn is next opens its connection now (#1600); the turn itself stays where it is."""
        now = time.monotonic()
        with self._lock:
            start = self._next % len(self.keys) if self.strategy == "round-robin" and self.keys else 0
            ring = self.keys[start:] + self.keys[:start]
        ks = next((k for k in ring if not k.dead and self._waiting(k, model, now) <= 0), None)
        warm = getattr(ks.client, "warm_up", None) if ks is not None else None
        return bool(callable(warm) and warm(model))

    @property
    def warmed_at(self) -> float:
        return max((float(getattr(k.client, "warmed_at", 0.0) or 0.0) for k in self.keys), default=0.0)

    def list_models(self) -> list[dict[str, Any]]:
        return self._run("*models*", lambda c, _e: c.list_models())

    def close(self) -> None:
        for ks in self.keys:
            close = getattr(ks.client, "close", None)
            if callable(close):
                try:
                    close()
                except Exception:  # noqa: BLE001
                    pass

    def status(self) -> list[dict[str, Any]]:
        """For the UI: last 4 characters of each key, its state (ready / waiting / off), usage and waiting models (the key
        itself is not included)."""
        from alice.config import mask_secret

        now = time.monotonic()
        with self._lock:  # the settings page asks while requests may be adding waits
            until = list(self.until.items())
        rows = []
        for i, ks in enumerate(self.keys):
            key_fp = ks.fp
            waits = {m: int(u - now) for (fp, m), u in until if fp == key_fp and u > now}
            state = "off" if ks.dead else ("waiting" if waits else "ready")
            rows.append({"index": i + 1, "preview": mask_secret(ks.key), "state": state, "uses": ks.uses,
                         "errors": ks.errors, "waiting": waits, "error": ks.dead or ks.last_error})
        return rows


def is_pool(client: Any) -> bool:
    return isinstance(client, KeyPool)


def client_for(pc: ProviderConfig, make: Callable[[ProviderConfig], Any], strategy: str = "round-robin") -> Any:
    """A plain client for a provider with one key (or no key); a pool when there are several keys."""
    if len(pc.api_keys) > 1:
        return KeyPool(pc, make, strategy)
    return make(pc)
