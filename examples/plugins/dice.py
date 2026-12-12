"""Example ALICE plugin: dice rolls and random picks. No API key, no network. Details: docs/PLUGINS.md"""

from __future__ import annotations

import random
import re

from alice.plugins import Plugin
from alice.tools.base import READ, Tool, ToolContext, ToolError, ToolResult, obj

_DICE = re.compile(r"^\s*(\d*)\s*d\s*(\d+)\s*(?:([+-])\s*(\d+))?\s*$", re.IGNORECASE)
MAX_DICE = 100
MAX_SIDES = 1000


class DiceRoll(Tool):
    name = "dice_roll"
    description = (
        "Rolls dice written in tabletop notation and returns each die and the total, e.g. '2d6+1' -> "
        "'2d6+1: 4 + 2 + 1 = 7'.\n"
        "- Use it when the user asks to roll dice or wants a random number in a range (1d20 is 1 to 20).\n"
        "- To choose among named options, use pick_random instead.\n"
        f"- At most {MAX_DICE} dice with at most {MAX_SIDES} sides each."
    )
    parameters = obj({
        "dice": {"type": "string",
                 "description": "Tabletop notation: count, 'd', sides, optional + or - bonus. E.g. 'd20', '3d6', "
                                "'2d8-1'. The count defaults to 1."},
    }, ["dice"])
    risk = READ
    parallel_safe = True

    def run(self, ctx: ToolContext, dice: str) -> ToolResult:
        m = _DICE.match(dice or "")
        if not m:
            raise ToolError(f"could not read {dice!r} as dice; write it like '2d6', 'd20' or '3d6+2'")
        count = int(m.group(1) or 1)
        sides = int(m.group(2))
        if not 1 <= count <= MAX_DICE:
            raise ToolError(f"roll between 1 and {MAX_DICE} dice at a time; {count} were asked for")
        if not 2 <= sides <= MAX_SIDES:
            raise ToolError(f"a die has 2 to {MAX_SIDES} sides; {sides} were asked for")
        bonus = int(m.group(4) or 0) * (-1 if m.group(3) == "-" else 1)
        rolls = [random.randint(1, sides) for _ in range(count)]
        parts = " + ".join(map(str, rolls))
        if bonus:
            parts += f" {'+' if bonus > 0 else '-'} {abs(bonus)}"
        label = f"{count}d{sides}" + (f"{bonus:+d}" if bonus else "")
        return ToolResult(f"{label}: {parts} = {sum(rolls) + bonus}")


class PickRandom(Tool):
    name = "pick_random"
    description = (
        "Picks one or more options at random from a list the user gives and returns them in the order picked.\n"
        "- Use it for 'pick a movie for tonight', 'who goes first', 'choose two of these'.\n"
        "- Each option is picked at most once. For numbers or dice, use dice_roll instead.\n"
        "- Empty options are ignored; at least one option is needed."
    )
    parameters = obj({
        "options": {"type": "array", "items": {"type": "string"},
                    "description": "The options to choose from, e.g. ['pizza', 'sushi', 'kebab']."},
        "count": {"type": "integer",
                  "description": "How many to pick, without repeats. Default 1, at most the number of options."},
    }, ["options"])
    risk = READ
    parallel_safe = True

    def run(self, ctx: ToolContext, options: list[str], count: int = 1) -> ToolResult:
        items = [str(o).strip() for o in options or [] if str(o).strip()]
        if not items:
            raise ToolError("no options to pick from; pass the choices in options, e.g. ['a', 'b']")
        if not 1 <= count <= len(items):
            raise ToolError(f"count must be between 1 and {len(items)} (the number of options)")
        return ToolResult(", ".join(random.sample(items, count)))


PLUGIN = Plugin(
    name="dice",
    tools=[DiceRoll(), PickRandom()],
    description="roll dice, pick at random from a list",
    keywords=r"\bdice\b|\broll\b|\bd\d+\b|random|zar|rastgele|kura",
    version="1.0",
)
