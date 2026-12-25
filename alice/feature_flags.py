"""Computer-use feature flags (#1383): every new screen-control subsystem can be turned off on its own.

Fast perception, verification, Guide, Background and Drive takeover land together, so a regression on one platform
(a Windows UIA quirk, a HUD overlay issue) must be switchable off in the config without reverting unrelated work:

    [computer_use]
    instant_commands = true      # zero-model-call fast path for "scroll down", "open Notepad" (#1357)
    diff_perception = true       # dirty-region perception and settle (#1358)
    guide_mode = true            # "how do I ...?" is shown on the screen (#1367); off: told in words (#1753)
    background_mode = false      # background actions without stealing focus; opt-in until its gate passes
    drive_takeover_guard = true  # Drive mode takeover guard
    verify_outcomes = true       # post-action verification and the no-false-done gate (#1362)
    stream_commands = false      # computer_task: each line of the model's answer is done as it arrives (alice/flow.py)

Every subsystem asks `enabled(name)` at its entry; False sends it down the legacy path (the plain ScreenAgent /
ComputerAgent behaviour from before the subsystem existed). tests/test_feature_flags.py fails for a flag nobody asks.

Guide mode's own gate (alice/modes/policy.py: no click, no key) has no flag: it is what keeps Guide from acting.

Rollback without a restart: the flags are read from config.toml on disk, re-read whenever the file changes, so
`alice config set computer_use.diff_perception false` (or an edit by hand) applies to the next step of a running core.
"""

from __future__ import annotations

import threading
import tomllib
from contextlib import contextmanager
from dataclasses import dataclass, fields
from pathlib import Path
from typing import Any, Iterator

SECTION = "computer_use"

# The defaults; DEFAULT_CONFIG_TOML in alice/config.py carries the same values with a comment for each.
DEFAULTS: dict[str, bool] = {
    "instant_commands": True,
    "diff_perception": True,
    "guide_mode": True,
    "background_mode": False,
    "drive_takeover_guard": True,
    "verify_outcomes": True,
    "stream_commands": False,
}


@dataclass(frozen=True)
class ComputerUseFlags:
    instant_commands: bool = True
    diff_perception: bool = True
    guide_mode: bool = True
    background_mode: bool = False
    drive_takeover_guard: bool = True
    verify_outcomes: bool = True
    stream_commands: bool = False

    @classmethod
    def from_section(cls, section: Any) -> "ComputerUseFlags":
        sec = section if isinstance(section, dict) else {}
        return cls(**{f.name: _as_bool(sec.get(f.name), DEFAULTS[f.name]) for f in fields(cls)})

    def as_dict(self) -> dict[str, bool]:
        return {f.name: getattr(self, f.name) for f in fields(self)}


def _as_bool(value: Any, default: bool) -> bool:
    if value is None:
        return default
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return bool(value)
    text = str(value).strip().lower()
    if text in ("1", "true", "yes", "on", "evet", "açık", "acik"):
        return True
    if text in ("0", "false", "no", "off", "hayır", "hayir", "kapalı", "kapali"):
        return False
    return default  # a value nobody can read keeps the safe default instead of silently turning a path off


# ------------------------------------------------------------------ live read of config.toml
_lock = threading.Lock()
_file_cache: dict[str, tuple[float, int, ComputerUseFlags]] = {}
_overrides: dict[str, bool] = {}


def _config_file() -> Path:
    from alice.config import alice_home

    return alice_home() / "config.toml"


def _from_file(path: Path) -> ComputerUseFlags:
    """The flags in this config file, re-read only when its modification time or size changed."""
    key = str(path)
    try:
        st = path.stat()
    except OSError:
        return ComputerUseFlags()
    with _lock:
        hit = _file_cache.get(key)
        if hit is not None and hit[0] == st.st_mtime and hit[1] == st.st_size:
            return hit[2]
    try:
        data = tomllib.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, UnicodeDecodeError, tomllib.TOMLDecodeError):
        # A half-written or broken file: keep what was read last (a typo must not flip every flag to its default).
        with _lock:
            return hit[2] if hit is not None else ComputerUseFlags()
    flags = ComputerUseFlags.from_section(data.get(SECTION))
    with _lock:
        _file_cache[key] = (st.st_mtime, st.st_size, flags)
    return flags


def load_flags(cfg: Any = None) -> ComputerUseFlags:
    """The flags in effect now. cfg loaded from a file: that file, read live (so an edit applies at once); cfg built
    in memory (tests, defaults): its own data; no cfg: ~/.alice/config.toml, read live."""
    path = getattr(cfg, "path", None) if cfg is not None else None
    if cfg is None:
        flags = _from_file(_config_file())
    elif isinstance(path, (str, Path)) and Path(path).is_file():
        flags = _from_file(Path(path))
    else:
        data = getattr(cfg, "data", cfg)
        flags = ComputerUseFlags.from_section((data or {}).get(SECTION) if isinstance(data, dict) else None)
    if _overrides:
        flags = ComputerUseFlags(**{**flags.as_dict(), **_overrides})
    return flags


def enabled(name: str, cfg: Any = None) -> bool:
    """Is this computer-use subsystem on? Unknown names raise: a typo must not silently read as off."""
    if name not in DEFAULTS:
        raise KeyError(f"unknown computer_use flag: {name}")
    return bool(getattr(load_flags(cfg), name))


@contextmanager
def override(**flags: bool) -> Iterator[None]:
    """Set flags for the duration of a block (tests, benchmarks), whatever the config says."""
    unknown = set(flags) - set(DEFAULTS)
    if unknown:
        raise KeyError(f"unknown computer_use flag(s): {', '.join(sorted(unknown))}")
    with _lock:
        saved = dict(_overrides)
        _overrides.update({k: bool(v) for k, v in flags.items()})
    try:
        yield
    finally:
        with _lock:
            _overrides.clear()
            _overrides.update(saved)


def clear_cache() -> None:
    with _lock:
        _file_cache.clear()
