"""The permission rules in a project's .alice/permissions.toml and in config.toml [permissions], as far as they can be read.

deny and ask are limits that the user set, so a mistake may never loosen them:

- One rule that is written wrong is named and the others count. What a limit was meant to be still holds where that is
  clear (`dney`, a missing bracket); an allow rule like that doesn't count.
- While the file can't be read, the rules it held before stay, for as long as ALICE runs.
- After a start there is no "before". The limits that can still be made out in the text count then (written_limits), and
  since others may be hidden in it, RuleFile.unsure makes ALICE ask before everything except reading (Permissions.decide),
  in every mode. Asking, not refusing: the user can have the file repaired.
"""

from __future__ import annotations

import re
from collections.abc import Callable
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import Any, NamedTuple

from alice import toml_file
from alice.i18n import _
from alice.toml_file import Problem

KINDS = ("allow", "ask", "deny")
PROJECT = ".alice/permissions.toml"
_NAME = re.compile(r"[\w*?.!\[\]-]+")


class Rules(NamedTuple):
    allow: tuple[str, ...] = ()
    ask: tuple[str, ...] = ()
    deny: tuple[str, ...] = ()
    trusted: bool = False  # the allow rules of a project count only as ALICE wrote them

    def __bool__(self) -> bool:
        return bool(self.allow or self.ask or self.deny)


class Limits(NamedTuple):
    """What can be made out in the text of a file that can't be read."""
    ask: tuple[str, ...] = ()
    deny: tuple[str, ...] = ()
    tools: tuple[str, ...] = ()  # tools with a rule of which only the name can be read
    any: bool = False  # is anything there that may be a limit?


@dataclass(frozen=True)
class RuleFile:
    rules: Rules = Rules()
    problems: tuple[Problem, ...] = ()
    broken: bool = False  # can't be read: rules are the ones from before, with the limits that can be made out
    unsure: bool = False  # broken, and nothing is known from before
    tools: tuple[str, ...] = ()  # Limits.tools
    readable: bool = True  # its text, at least
    stamp: tuple[int, int] = (0, 0)

    def text(self) -> str:
        """What is wrong, in the language of the user; "" when all is well."""
        if not self.problems:
            return ""
        found = [p.text() for p in sorted(self.problems, key=lambda p: p.line)]
        if not self.broken:
            return _("Not every permission rule can be used as it is written:") + "".join(f"\n- {t}" for t in found)
        if not self.unsure:
            return _("Your permission rules can't be read. The ones from before stay on until ALICE restarts. Correct the file: {problem}",
                     problem=found[0])
        return _("Your permission rules can't be read, so ALICE asks before everything except reading. Correct the file: {problem}",
                 problem=found[0])


def _line(text: str, part: str) -> int:
    at = text.find(part) if part else -1
    return text.count("\n", 0, at) + 1 if at >= 0 else 0


def _key_line(text: str, name: str) -> int:
    m = re.search(rf"""^[ \t]*(?:\[[ \t]*)?["']?{re.escape(name)}["']?[ \t]*[=\]]""", text, re.M)
    return text.count("\n", 0, m.start()) + 1 if m else 0


def _rules(tables: list[tuple[dict[str, Any], bool]], text: str, file: str, problems: list[Problem]) -> Rules:
    """tables: each with whether only its limits count (a table of a wrong name)."""
    out: dict[str, list[str]] = {k: [] for k in KINDS}

    def wrong(line: int, what: Callable[[], str]) -> None:
        problems.append(Problem(file, line, what))

    for table, only_limits in tables:
        for key, value in table.items():
            kind = key if key in KINDS else toml_file.like(key, KINDS)
            if not kind or value is None or isinstance(value, dict):
                continue
            limit = kind != "allow"
            if key != kind:
                wrong(_key_line(text, key), lambda key=key, kind=kind, limit=limit: (
                    _("{name} is taken as {near}", name=key, near=kind) if limit
                    else _("{name} is not known, did you mean {near}?", name=key, near=kind)))
            if not limit and (key != kind or only_limits):
                continue
            rows = [value] if isinstance(value, str) else value
            if not isinstance(rows, list):
                wrong(_key_line(text, key), lambda key=key: _("{name} must be a list of rules in quotes", name=key))
                continue
            for row in rows:
                if not isinstance(row, str) or not row.strip():
                    wrong(_key_line(text, key), lambda key=key: _("a rule in {name} is not text in quotes", name=key))
                    continue
                rule, at = row.strip(), _line(text, row) or _key_line(text, key)
                name, bracket, _spec = rule.partition("(")
                if not _NAME.fullmatch(name.strip()):
                    wrong(at, lambda key=key: _("a rule in {name} is not written as tool or tool(pattern)", name=key))
                    if limit and (m := re.match(r"[\w*]+", name.strip())):
                        out["ask"].append(m[0])
                    continue
                if bracket and not rule.endswith(")"):
                    wrong(at, lambda key=key, limit=limit: (
                        _("a rule in {name} doesn't end with a bracket; it is read as if it did", name=key) if limit
                        else _("a rule in {name} doesn't end with a bracket, so it doesn't count", name=key)))
                    if not limit:
                        continue
                    rule = rule[:rule.rindex(")") + 1] if ")" in rule else rule + ")"
                out[kind].append(rule)
    return Rules(tuple(out["allow"]), tuple(out["ask"]), tuple(out["deny"]))


@lru_cache(maxsize=32)
def written_limits(text: str) -> Limits:
    """The deny and ask rules that can be made out in a text that isn't valid TOML. What stands under no known name counts
    as ask."""
    ask: list[str] = []
    deny: list[str] = []
    tools: list[str] = []
    kind, seen = "", False
    for line in text.splitlines():
        s = line.strip()
        for m in re.finditer("#", s):  # a comment, unless the # is in quotes
            if s.count('"', 0, m.start()) % 2 == 0 and s.count("'", 0, m.start()) % 2 == 0:
                s = s[:m.start()].rstrip()
                break
        if re.fullmatch(r"""\[+[^"'(,]*\w[^"'(,]*""", s):
            kind = ""  # a table of its own
            continue
        if m := re.match(r"""["']?(\w+)["']?\s*(?:=|:|(?=\[))""", s):
            kind, s = toml_file.like(m[1], KINDS), s[m.end():]
        if kind == "allow" and not re.search(r"\b(?:deny|ask)\b", s) or not re.sub(r"[\s\[\],]", "", s):
            continue
        seen = True
        to = deny if kind == "deny" else ask
        rest = s
        for m in re.finditer(r"""([\w*?.-]*[\w*])\(([^()"']*)\)""", s):
            to.append(f"{m[1]}({m[2]})".replace("\\\\", "\\"))
            rest = rest.replace(m[0], " ", 1)
        tools += re.findall(r"([\w*?.-]*[\w*])\s*\(", rest)
        to += re.findall(r"""["']([\w*?.-]+)["']""", rest)
    return Limits(tuple(ask), tuple(deny), tuple(tools), seen)


def _file(got: toml_file.Read[Rules]) -> RuleFile:
    if not got.broken:
        return RuleFile(got.value, got.problems, stamp=got.stamp)
    more, had = written_limits(got.text), got.value
    rules = had._replace(ask=tuple(dict.fromkeys(had.ask + more.ask)), deny=tuple(dict.fromkeys(had.deny + more.deny)))
    return RuleFile(rules, got.problems, True, not had, more.tools, bool(got.text), got.stamp)


# ------------------------------------------------------------------------------------------------ a project
def _parse_project(data: dict[str, Any], text: str, path: Path, problems: list[Problem]) -> Rules:
    from alice.permissions import _trusted

    tables = [(data, False)]  # with or without a [permissions] header
    for name, table in data.items():
        if name == "permissions" and not isinstance(table, dict):
            problems.append(Problem(PROJECT, _key_line(text, name), lambda: _("the rules are written under [permissions]")))
        elif name == "permissions":
            tables.append((table, False))
        elif isinstance(table, dict) and any(toml_file.like(k, KINDS) for k in table):
            problems.append(Problem(PROJECT, _key_line(text, name), lambda name=name: _(
                "[{name}] must be [permissions]; only its deny and ask rules count", name=name)))
            tables.append((table, True))
    return _rules(tables, text, PROJECT, problems)._replace(trusted=_trusted(path, text))


projects: toml_file.Reader[Rules] = toml_file.Reader(Rules(), _parse_project, PROJECT)


def project(cwd: Path | None) -> RuleFile:
    return RuleFile() if cwd is None else _file(projects.read(Path(cwd) / ".alice" / "permissions.toml"))


# ------------------------------------------------------------------------------------------------ config.toml
def _parse_config(data: dict[str, Any], text: str, path: Path, problems: list[Problem]) -> Rules:
    table = data.get("permissions")
    return _rules([(table, False)], _section(text), "config.toml", problems) if isinstance(table, dict) else Rules()


configs: toml_file.Reader[Rules] = toml_file.Reader(Rules(), _parse_config)


def _section(text: str) -> str:
    """The text with only the lines of [permissions] left, each in its place."""
    lines, inside = text.split("\n"), False
    for i, line in enumerate(lines):
        if re.match(r"""\s*\[*\s*["']?permissions\b""", line):
            inside = True
        elif inside and re.match(r"""\s*\[+\s*["'\w][\w.\- "']*\]""", line) and "(" not in line:
            inside = False
        if not inside:
            lines[i] = ""
    return "\n".join(lines)


def config(cfg: Any) -> RuleFile:
    """The rules in config.toml, as this config was loaded. When it couldn't be read then, the file is looked at again: the
    defaults in its place know no limits."""
    path, data = getattr(cfg, "path", None), getattr(cfg, "data", None)
    if getattr(cfg, "problem", "") and path:
        got = configs.read(Path(path))
        if got.broken:
            part = _section(got.text)
            if got.text and not written_limits(part).any:
                return RuleFile(got.value)  # no limit in it: what the core says of the whole file is enough
            got = toml_file.Read(got.value, got.problems, True, got.stamp, part)
        return _file(got)
    table = data.get("permissions") if isinstance(data, dict) else None
    if not isinstance(table, dict):
        return RuleFile()
    problems: list[Problem] = []
    rules = _rules([(table, False)], "", "config.toml", problems)
    if problems and path:  # once more with the text, for the lines
        try:
            text = _section(toml_file.load(Path(path))[1])
        except (OSError, toml_file.Unreadable):
            text = ""
        problems.clear()
        _rules([(table, False)], text, "config.toml", problems)
    return RuleFile(rules, tuple(problems))
