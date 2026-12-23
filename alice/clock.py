"""The person's time zone, where the machine's own isn't it: ALICE on the web runs on a server, in UTC.

Their page says it (POST /api/here), [ui] time_zone keeps it, and the whole process takes it on: dates, schedules, quiet
hours and the programs ALICE starts all use the local time."""

from __future__ import annotations

import os
import re
import time
import zoneinfo
from pathlib import Path
from typing import Any

_NAME = re.compile(r"[A-Za-z][A-Za-z0-9_+-]{0,30}(/[A-Za-z0-9_+-]{1,30}){0,2}")

_PARTS = frozenset({"Africa", "America", "Antarctica", "Arctic", "Asia", "Atlantic", "Australia", "Europe", "Indian", "Pacific"})
_zone = ""  # what apply() took on


def check(name: Any) -> str:
    """The zone's name when it is one that this machine knows, else ""."""
    if not isinstance(name, str) or not _NAME.fullmatch(name):
        return ""
    try:
        zoneinfo.ZoneInfo(name)
    except (OSError, ValueError, KeyError):  # KeyError: ZoneInfoNotFoundError
        return ""
    return name


def _value(name: str) -> str:
    """For TZ. The C library reads the system's files; a machine without them has Python's package."""
    if any((Path(folder) / name).is_file() for folder in zoneinfo.TZPATH):
        return name
    try:
        import tzdata
    except ImportError:
        return ""
    file = Path(tzdata.__file__).parent / "zoneinfo" / name
    return f":{file}" if file.is_file() else ""


def city() -> str:
    """The city that the person's zone is named after ("Istanbul"), or "" when nobody said a zone or it names none."""
    area, _sep, place = _zone.partition("/")
    return place.rsplit("/", 1)[-1].replace("_", " ") if area in _PARTS else ""


def apply(name: Any) -> bool:
    """Local time is this zone's from now on. False when nothing was changed."""
    name = check(name)
    value = _value(name) if name and hasattr(time, "tzset") else ""
    if not value:
        return False
    global _zone
    _zone = name
    os.environ["TZ"] = value
    time.tzset()  # type: ignore[attr-defined, unused-ignore]
    return True
