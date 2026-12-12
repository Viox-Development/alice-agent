"""Example ALICE plugin: converts between common units. No API key, no network. Details: docs/PLUGINS.md"""

from __future__ import annotations

from alice.plugins import Plugin
from alice.tools.base import READ, Tool, ToolContext, ToolError, ToolResult, obj

# Each unit: (kind, how many base units one of it is). Base units: metre, kilogram, litre, metre per second.
UNITS: dict[str, tuple[str, float]] = {
    "mm": ("length", 0.001), "cm": ("length", 0.01), "m": ("length", 1.0), "km": ("length", 1000.0),
    "in": ("length", 0.0254), "ft": ("length", 0.3048), "yd": ("length", 0.9144), "mi": ("length", 1609.344),
    "nmi": ("length", 1852.0),
    "g": ("mass", 0.001), "kg": ("mass", 1.0), "t": ("mass", 1000.0), "oz": ("mass", 0.028349523125),
    "lb": ("mass", 0.45359237),
    "ml": ("volume", 0.001), "l": ("volume", 1.0), "gal": ("volume", 3.785411784), "floz": ("volume", 0.0295735295625),
    "m/s": ("speed", 1.0), "km/h": ("speed", 1 / 3.6), "mph": ("speed", 0.44704), "kn": ("speed", 1852 / 3600),
}
TEMPERATURE = ("c", "f", "k")


def _to_kelvin(value: float, unit: str) -> float:
    return {"c": value + 273.15, "f": (value - 32) * 5 / 9 + 273.15, "k": value}[unit]


def _from_kelvin(value: float, unit: str) -> float:
    return {"c": value - 273.15, "f": (value - 273.15) * 9 / 5 + 32, "k": value}[unit]


def convert(value: float, from_unit: str, to_unit: str) -> float:
    a, b = from_unit.strip().lower(), to_unit.strip().lower()
    if a in TEMPERATURE and b in TEMPERATURE:
        return _from_kelvin(_to_kelvin(value, a), b)
    if a not in UNITS and a not in TEMPERATURE:
        raise ToolError(f"unknown unit {from_unit!r}; supported: {', '.join([*UNITS, *TEMPERATURE])}")
    if b not in UNITS and b not in TEMPERATURE:
        raise ToolError(f"unknown unit {to_unit!r}; supported: {', '.join([*UNITS, *TEMPERATURE])}")
    kind_a = UNITS[a][0] if a in UNITS else "temperature"
    kind_b = UNITS[b][0] if b in UNITS else "temperature"
    if kind_a != kind_b:
        raise ToolError(f"cannot convert {kind_a} ({from_unit}) to {kind_b} ({to_unit}); pick two units of the same kind")
    return value * UNITS[a][1] / UNITS[b][1]


class UnitConvert(Tool):
    name = "unit_convert"
    description = (
        "Converts a number between units of length, mass, volume, speed or temperature and returns the result "
        "rounded to 6 significant digits, e.g. '5 mi = 8.04672 km'.\n"
        "- Length: mm, cm, m, km, in, ft, yd, mi, nmi. Mass: g, kg, t, oz, lb. Volume: ml, l, gal (US), floz (US).\n"
        "- Speed: m/s, km/h, mph, kn. Temperature: c, f, k (Celsius, Fahrenheit, Kelvin).\n"
        "- Both units must be of the same kind. Currencies are not supported: they need live rates."
    )
    parameters = obj({
        "value": {"type": "number", "description": "The amount to convert, e.g. 5 or -40.5."},
        "from_unit": {"type": "string", "description": "Unit of value, as listed in the description, e.g. 'mi'."},
        "to_unit": {"type": "string", "description": "Unit to convert to, of the same kind, e.g. 'km'."},
    }, ["value", "from_unit", "to_unit"])
    risk = READ
    parallel_safe = True

    def run(self, ctx: ToolContext, value: float, from_unit: str, to_unit: str) -> ToolResult:
        try:
            number = float(value)
        except (TypeError, ValueError):
            raise ToolError(f"value must be a number, got {value!r}") from None
        result = convert(number, from_unit, to_unit)
        return ToolResult(f"{number:g} {from_unit} = {result:.6g} {to_unit}")


PLUGIN = Plugin(
    name="units",
    tools=[UnitConvert()],
    description="convert length, mass, volume, speed and temperature units",
    keywords=r"convert|\bunits?\b|\bkm\b|\bmiles?\b|fahrenheit|celsius|\blbs?\b|çevir|kaç km|kaç derece",
    version="1.0",
)
