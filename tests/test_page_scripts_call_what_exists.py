"""The page's scripts share one scope, so a function renamed in one file is missed in another until someone gets there:
"This chat" called dChatPage after it had become luChatPage, and an open page stopped following the chat."""
import re

from alice.app.server import STATIC

# the families of names that are this app's own; anything else may be the browser's or a library's
OWN = r"(?:lu|ld|d|dm|dmw|dmc|mx|sx|tp|pr|kasa|wv)[A-Z]\w*"


def test_every_own_function_a_script_calls_is_there():
    scripts = {p.name: p.read_text(encoding="utf-8") for p in STATIC.glob("*.js") if not p.name.endswith(".min.js")}
    everything = "\n".join(scripts.values())
    there = set(re.findall(rf"\bfunction\s*\*?\s*({OWN})\b", everything))
    there |= set(re.findall(rf"\b({OWN})\s*=(?!=)", everything))
    there |= set(re.findall(rf"[(,]\s*({OWN})\s*(?=[,)])", everything))  # a parameter
    called = {(name, call) for name, text in scripts.items()
              for call in re.findall(rf"(?<![\w.$]){OWN}(?=\()", re.sub(r"(?m)^\s*(?://|\*).*$", "", text))}
    assert {c for c in called if c[1] not in there} == set()
