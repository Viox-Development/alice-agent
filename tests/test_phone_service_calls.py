"""Android: notifications, the status line and calls. Java isn't built here, so this reads the source."""

from __future__ import annotations

from pathlib import Path

APP = Path(__file__).resolve().parents[1] / "android/app/src/main/java/com/hayatexe/alice"


def read(name: str) -> str:
    return (APP / name).read_text(encoding="utf-8")


def method(name: str, start: str) -> str:
    return read(name).split(start)[1].split("\n    }")[0]


def test_the_questions_seen_outlive_the_service():
    poll = method("EventService.java", "private void pollLoop() {")
    assert "Prefs.seenQuestions(this)" in poll and "Prefs.setSeenQuestions(this, open);" in poll
    assert "putStringSet(\"seen_questions\"" in read("Prefs.java")
    assert "Set<String> seenQuestions" not in read("EventService.java")
