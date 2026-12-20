"""Safety: emergency abort (double-Esc kill switch), the tracker of held keys/mouse buttons (#1378) and the
pre-execution safety gate with its confirmation pill (#1379)."""

from alice.safety.gate import GateVerdict, SafetyGate, confirm
from alice.safety.killswitch import (
    HeldInputTracker,
    KillSwitch,
    abortable_sleep,
    global_kill_switch,
    held_tracker,
    live_blocked_reason,
    mouse_button_held,
    release_all_held,
)

__all__ = [
    "GateVerdict",
    "HeldInputTracker",
    "KillSwitch",
    "SafetyGate",
    "abortable_sleep",
    "confirm",
    "global_kill_switch",
    "held_tracker",
    "live_blocked_reason",
    "mouse_button_held",
    "release_all_held",
]
