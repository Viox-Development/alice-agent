"""Background mode backends (issue #1369): act on a bound app without stealing the user's focus or pointer.

Each OS gets its own executor; all of them fail closed: an action that would move the real pointer, take the
foreground or that the app silently drops returns `background_unsupported` / `requires_drive_mode`, never "ok".
"""

from __future__ import annotations

from dataclasses import dataclass

OK = "ok"
UNSUPPORTED = "background_unsupported"
REQUIRES_DRIVE = "requires_drive_mode"
FOCUS_STOLEN = "focus_stolen"
TARGET_GONE = "target_gone"


@dataclass(frozen=True)
class BackgroundResult:
    status: str  # OK | UNSUPPORTED | REQUIRES_DRIVE | FOCUS_STOLEN | TARGET_GONE
    how: str = ""  # msaa:<action> | message:<kind> | ax:, atspi: ...
    detail: str = ""
    done: bool | None = None  # did the action take effect? None: nothing could be read back to tell (#1832)

    @property
    def ok(self) -> bool:
        return self.status == OK

    def text(self) -> str:
        return self.status + (f" ({self.how})" if self.how else "") + (f": {self.detail}" if self.detail else "")
