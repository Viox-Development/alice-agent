"""Safety: emergency abort (double-Esc kill switch) and the tracker of held keys/mouse buttons (#1378)."""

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
    "HeldInputTracker",
    "KillSwitch",
    "abortable_sleep",
    "global_kill_switch",
    "held_tracker",
    "live_blocked_reason",
    "mouse_button_held",
    "release_all_held",
]
