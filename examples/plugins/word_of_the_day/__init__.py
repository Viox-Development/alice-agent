"""Example ALICE plugin in a folder: a word of the day read from words.txt next to this file.

A folder plugin keeps its data beside its code: copy the whole folder to ~/.alice/plugins/. Details: docs/PLUGINS.md"""

from __future__ import annotations

import datetime as dt
from pathlib import Path

from alice.plugins import Plugin
from alice.tools.base import READ, Tool, ToolContext, ToolError, ToolResult, obj

WORDS = Path(__file__).with_name("words.txt")


def load_words(path: Path = WORDS) -> list[tuple[str, str]]:
    """Lines of 'word: meaning'. Blank lines and lines starting with # are skipped."""
    words = []
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or ":" not in line:
            continue
        word, meaning = line.split(":", 1)
        words.append((word.strip(), meaning.strip()))
    return words


class WordOfTheDay(Tool):
    name = "word_of_the_day"
    description = (
        "Returns the word of the day and its meaning from the plugin's own words.txt list; the same date always "
        "gives the same word.\n"
        "- Use it when the user asks for the word of the day or a new word to learn.\n"
        "- It does not look words up: for the meaning of a word the user names, answer yourself or use web_search.\n"
        "- Edit words.txt (one 'word: meaning' per line) to change the list."
    )
    parameters = obj({
        "date": {"type": "string",
                 "description": "Day in YYYY-MM-DD format, e.g. '2026-12-31'. Default: today on this computer."},
    })
    risk = READ
    parallel_safe = True

    def run(self, ctx: ToolContext, date: str = "") -> ToolResult:
        try:
            day = dt.date.fromisoformat(date) if date else dt.date.today()
        except ValueError:
            raise ToolError(f"date must look like 2026-12-31, got {date!r}") from None
        try:
            words = load_words()
        except OSError as e:
            raise ToolError(f"could not read the word list {WORDS}: {e}") from None
        if not words:
            raise ToolError(f"the word list {WORDS} is empty; add lines like 'serendipity: a happy accident'")
        word, meaning = words[day.toordinal() % len(words)]
        return ToolResult(f"{day.isoformat()}: {word}, {meaning}")


PLUGIN = Plugin(
    name="word_of_the_day",
    tools=[WordOfTheDay()],
    description="a word of the day from a local list",
    keywords=r"word of the day|new word|günün kelimesi",
    version="1.0",
)
