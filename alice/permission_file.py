"""The permission rules in a project's .alice/permissions.toml and in config.toml [permissions], as far as they can be read.

deny and ask are limits that the user set, so a mistake may never loosen them:

- One rule that is written wrong is named and the others count. What a limit was meant to be still holds where that is
  clear (`dney`, a missing bracket); where only its tool or its pattern is clear, ALICE asks (Rules.unclear). An allow
  rule like that doesn't count.
- While the file can't be read, the rules it held before stay, for as long as ALICE runs.
- After a start there is no "before". The limits that can still be made out in the text count then (written_limits), and
  since others may be hidden in it, RuleFile.unsure makes ALICE ask before everything except reading.

Such a question (Permissions.doubt) is for the user alone, in every mode: no parent agent, hook or unattended task answers
it with yes (only_user). Asking, not refusing: the user can have the file repaired.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import Any, NamedTuple

from alice import toml_file
from alice.i18n import _
from alice.toml_file import Problem

KINDS = ("allow", "ask", "deny")
PROJECT = ".alice/permissions.toml"
MAX_PROBLEMS = 30  # named of one file
_NAME = re.compile(r"[\w*?.!\[\]-]+")
_RULE = re.compile(r"[\w*?.!\[\]-]+\(.*\)", re.S)

_only_user: ContextVar[bool] = ContextVar("only_user", default=False)


@contextmanager
def only_user(on: bool = True) -> Iterator[None]:
    """The permission question asked in here is for the user alone."""
    token = _only_user.set(on or _only_user.get())
    try:
        yield
    finally:
        _only_user.reset(token)


def for_the_user() -> bool:
    return _only_user.get()


class Rules(NamedTuple):
    allow: tuple[str, ...] = ()
    ask: tuple[str, ...] = ()
    deny: tuple[str, ...] = ()
    unclear: tuple[str, ...] = ()  # limits of which only this much can be read: asked about in every mode
    trusted: bool = False  # the allow rules of a project count only as ALICE wrote them

    def __bool__(self) -> bool:
        return bool(self.allow or self.ask or self.deny or self.unclear)


class Limits(NamedTuple):
    """What can be made out in the text of a file that can't be read."""
    ask: tuple[str, ...] = ()
    deny: tuple[str, ...] = ()
    unclear: tuple[str, ...] = ()
    any: bool = False  # is anything there that may be a limit?


@dataclass(frozen=True)
class RuleFile:
    rules: Rules = Rules()
    problems: tuple[Problem, ...] = ()
    broken: bool = False  # can't be read: rules are the ones from before, with the limits that can be made out
    unsure: bool = False  # broken, and nothing is known from before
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
    m = re.search(rf"""^[ \t]*(?:\[\[?[ \t]*)?(?:permissions\.)?["']?{re.escape(name)}["']?[ \t]*[=\].]""", text, re.M)
    return text.count("\n", 0, m.start()) + 1 if m else 0


_TOO_DEEP = "\0"  # in place of what stands deeper than anybody writes: it may be about any tool


def _texts(value: Any, depth: int = 0) -> Iterator[str]:
    """Every text in a value that should have been a list of them: {"rule" = true}, [["rule"]], {rules = ["rule"]}."""
    if isinstance(value, str):
        yield value
    if depth == 10 and isinstance(value, (list, dict)):
        yield _TOO_DEEP
    for part in value if isinstance(value, (list, dict)) and depth < 10 else ():
        yield from _texts(part, depth + 1)
        if isinstance(value, dict):
            yield from _texts(value[part], depth + 1)


def _shown(name: str) -> str:
    """A name from the file in a message: in a cloned project it could be a sentence with a link in it."""
    return re.sub(r"[^\w.-]+", " ", name[:200])[:24].strip() or "?"


def _words(text: str) -> list[str]:
    """What can be the name of a tool, or a part of one."""
    return [w for w in re.findall(r"[\w*?.-]+", text) if re.search(r"[^\W\d]", w) and w not in ("true", "false")]


def _rules(tables: list[tuple[dict[str, Any], bool]], text: str, file: str, problems: list[Problem]) -> Rules:
    """tables: each with whether it is surely the one for rules. In another one only the limits count."""
    out: dict[str, list[str]] = {k: [] for k in (*KINDS, "unclear")}

    def wrong(line: Callable[[], int], what: Callable[[], str]) -> None:
        if len(problems) < MAX_PROBLEMS:
            problems.append(Problem(file, line(), what))

    for table, sure in tables:
        for key, value in table.items():
            kind = key if key in KINDS else toml_file.like(key, KINDS)
            if value is None or not kind and not (sure and isinstance(value, (str, list, dict)) and value):
                continue
            here = lambda key=key: _key_line(text, key)  # noqa: E731
            if not kind:
                wrong(here, lambda key=key: _("{name} is not known here, only allow, ask and deny are", name=_shown(key)))
            elif key != kind:
                wrong(here, lambda key=key, kind=kind: (
                    _("{name} is taken as {near}", name=_shown(key), near=kind) if kind != "allow"
                    else _("{name} is not known, did you mean {near}?", name=_shown(key), near=kind)))
            limit = kind != "allow"
            if not limit and (key != kind or not sure):
                continue
            rows = [value] if isinstance(value, str) else value
            if not isinstance(rows, list) or not all(isinstance(row, str) and row.strip() for row in rows):
                wrong(here, lambda key=key, rows=rows: (
                    _("a rule in {name} is not text in quotes", name=_shown(key)) if isinstance(rows, list)
                    else _("{name} must be a list of rules in quotes", name=_shown(key))))
                rows = list(_texts(rows)) if limit else [row for row in rows if isinstance(row, str)] if isinstance(rows, list) else []
            for row in rows:
                rule = row.strip()
                if not rule:
                    continue
                if rule == _TOO_DEEP:
                    out["unclear"].append("*")
                    continue
                at = lambda row=row, here=here: _line(text, row) or here()  # noqa: E731
                name, bracket, _spec = rule.partition("(")
                if not _NAME.fullmatch(name.strip()):
                    wrong(at, lambda key=key: _("a rule in {name} is not written as tool or tool(pattern)", name=_shown(key)))
                    if limit:
                        out["unclear"] += _words(rule)[:20]
                        if rule.startswith("("):  # the tool is missing: any may be meant
                            out["unclear"].append("*" + rule.rstrip(")") + ")")
                    continue
                if bracket and not rule.endswith(")"):
                    wrong(at, lambda key=key, limit=limit: (
                        _("a rule in {name} doesn't end with a bracket; it is read as if it did", name=_shown(key)) if limit
                        else _("a rule in {name} doesn't end with a bracket, so it doesn't count", name=_shown(key))))
                    if not limit:
                        continue
                    rule, _end, more = rule.rpartition(")") if ")" in rule else (rule, "", "")
                    rule += ")"
                    out["unclear"] += _words(more)[:20]  # "a(b), c"
                out[kind or "unclear"].append(rule)
    return Rules(tuple(out["allow"]), tuple(out["ask"]), tuple(out["deny"]), tuple(out["unclear"]))


def _uncommented(line: str) -> str:
    quote = ""
    for i, c in enumerate(line):
        if c in "\"'" and quote in ("", c):
            quote = "" if quote else c
        elif c == "#" and not quote:
            return line[:i].strip()
    return line.strip()


# Each name is looked at once from its start: a long one in a cloned project's file must not take minutes.
_FULL_RULE = re.compile(r"""(?<![\w*?.-])([\w*?.-]*[\w*])\(([^()"']*)\)""")
_QUOTED_NAME = re.compile(r"""["']([\w*?.-]+)["']""")
_KEY = re.compile(r"""([\w"'.-]+)\s*(?:=|:|(?=\[))""")


@lru_cache(maxsize=32)
def written_limits(text: str, config: bool = False) -> Limits:
    """The deny and ask rules that can be made out in a text that isn't valid TOML. What stands under no known name is
    unclear. config: of config.toml, where only what belongs to [permissions] counts."""
    ask: list[str] = []
    deny: list[str] = []
    unclear: list[str] = []
    seen = False
    table, kind = "", ""  # where the line stands; kind: of the list it belongs to
    mine, of_table = not config, ""  # is the table one for rules; [permissions.deny]: "deny"
    for line in text.splitlines():
        s = _uncommented(line)
        bare = re.fullmatch(r"\[{1,2}([^\[\]()=,]*)\]{0,2}", s)
        if bare and re.search(r"\w", bare[1]) and not (mine and re.search("[\"']", s) and "." not in s):
            parts = [x.strip(" \t\"'") for x in bare[1].split(".")]
            table = parts[0]
            of_table = next((k for x in parts if (k := x if x in KINDS else toml_file.like(x, KINDS) if not config else "")), "")
            kind = of_table
            mine = not config or bool(toml_file.like(table, ("permissions",))) or table in KINDS
            continue
        if (config and len(s) < 40 and re.fullmatch(r"\W*\w?\W*permissions\W*", s) and re.search(r"[\[\](){}]", s)
                and not re.search(r"""["']permissions["']""", s)):  # in quotes it is the tool of that name, in a list
            table, kind, mine, of_table = "permissions", "", True, ""  # its header, with a mistake in it
            continue
        m = _KEY.match(s)
        if m and not m[1].count('"') % 2 and not m[1].count("'") % 2 and not of_table:
            parts = [x.strip("\"'") for x in m[1].split(".")]
            inside = mine or not table and bool(toml_file.like(parts[0], ("permissions",)))
            near = toml_file.like(parts[-1], KINDS)
            # No other table of config.toml has such a list: this one's name is wrong.
            kind = near if inside else parts[0] if parts[0] in ("ask", "deny") else "-"
            s = s[m.end():]
        elif config and not mine and not kind:
            continue
        elif not of_table and re.search(r"""\b(?:deny|ask)["']?\s*[=:]""", s):
            kind = ""  # `,deny = [...]`: of which list it is isn't sure
        if kind == "-" or kind == "allow" and not re.search(r"\b(?:deny|ask)\b", s) or not re.sub(r"[\s\[\],{}]", "", s):
            continue
        seen = seen or bool(_words(s) or re.search(r"""["'\[]""", s))
        to = {"deny": deny, "ask": ask}.get(kind, unclear)

        def take(m: re.Match[str], to: list[str] = to) -> str:
            rule = f"{m[1]}({m[2]})"
            to.append(rule)
            if "\\\\" in rule:  # written twice in double quotes, and as it is in single ones
                to.append(rule.replace("\\\\", "\\"))
            return " "

        for variant in {s, re.sub(r"\\u([0-9a-fA-F]{4})", lambda m: chr(int(m[1], 16)), s)}:
            rest = _FULL_RULE.sub(take, variant)
            rest = _QUOTED_NAME.sub(lambda m, to=to: to.append(m[1]) or " ", rest)
            unclear += _words(rest)
    return Limits(*(tuple(dict.fromkeys(x)) for x in (ask, deny, unclear)), seen)


def _file(got: toml_file.Read[Rules], config: bool = False) -> RuleFile:
    if not got.broken:
        return RuleFile(got.value, got.problems, stamp=got.stamp)
    more, had = written_limits(got.text, config), got.value
    rules = had._replace(ask=tuple(dict.fromkeys(had.ask + more.ask)), deny=tuple(dict.fromkeys(had.deny + more.deny)))
    return RuleFile(rules._replace(unclear=tuple(dict.fromkeys(had.unclear + more.unclear))), got.problems, True, not had,
                    bool(got.text), got.stamp)


# ------------------------------------------------------------------------------------------------ a project
def _other_tables(data: dict[str, Any], depth: int = 0) -> Iterator[tuple[str, dict[str, Any]]]:
    """Tables with limits in them that aren't [permissions]: [permission], [project.permissions], [[permissions]]."""
    for name, value in data.items():
        for table in value if isinstance(value, list) else [value]:
            if not isinstance(table, dict) or name in KINDS or name == "permissions" and table is value and not depth:
                continue
            if any(toml_file.like(k, KINDS) for k in table):
                yield name, table
            elif depth < 3:
                yield from _other_tables(table, depth + 1)


def _others(data: dict[str, Any], text: str, file: str, problems: list[Problem]) -> list[tuple[dict[str, Any], bool]]:
    return _misplaced(list(_other_tables(data)), text, file, problems)


def _misplaced(found: list[tuple[str, dict[str, Any]]], text: str, file: str, problems: list[Problem]) -> list[tuple[dict[str, Any], bool]]:
    for name in dict.fromkeys(name for name, _table in found):
        problems.append(Problem(file, _key_line(text, name), lambda name=name: _(
            "the rules in {name} must be under [permissions]; only deny and ask count there", name=_shown(name))))
    return [(table, False) for _name, table in found]


def _parse_project(data: dict[str, Any], text: str, path: Path, problems: list[Problem]) -> Rules:
    from alice.permissions import _trusted

    table = data.get("permissions")
    top = {k: v for k, v in data.items() if k in KINDS or toml_file.like(k, KINDS)  # with or without a header
           or k != "permissions" and isinstance(v, (str, list)) and any(_RULE.fullmatch(t) for t in _texts(v))}
    tables = [(top, True), *([(table, True)] if isinstance(table, dict) else []), *_others(data, text, PROJECT, problems)]
    loose = [t.strip().replace(_TOO_DEEP, "*") for t in _texts(table)] if isinstance(table, (str, list)) and not any(isinstance(t, dict) for t in table) else []
    if table is not None and not isinstance(table, dict) and (loose or not isinstance(table, list)):
        problems.append(Problem(PROJECT, _key_line(text, "permissions"), lambda: _("the rules are written under [permissions]")))
    rules = _rules(tables, text, PROJECT, problems)
    return rules._replace(trusted=_trusted(path, text), unclear=rules.unclear + tuple(loose + [w for t in loose for w in _words(t)]))


projects: toml_file.Reader[Rules] = toml_file.Reader(Rules(), _parse_project, PROJECT)


def project(cwd: Path | None) -> RuleFile:
    return RuleFile() if cwd is None else _file(projects.read(Path(cwd) / ".alice" / "permissions.toml"))


# ------------------------------------------------------------------------------------------------ config.toml
def _config_tables(data: dict[str, Any], dropped: Any, text: str, problems: list[Problem]) -> list[tuple[dict[str, Any], bool]]:
    table = data.get("permissions")
    # No other table of config.toml has a list named ask or deny: one that does has the wrong name.
    near = {k: v for k, v in data.items() if k != "permissions" and (toml_file.like(k, ("permissions",)) or any(
        isinstance(t.get(x), list) and t[x] for t in [v, *(v.values() if isinstance(v, dict) else ())] if isinstance(t, dict) for x in ("ask", "deny")))}
    if dropped is not None:
        near["permissions"] = dropped if isinstance(dropped, list) else [dropped]
    top = {k: data[k] for k in ("ask", "deny") if data.get(k)}
    others = [*_others(near, text, "config.toml", problems),
              *_misplaced([(k, {k: v}) for k, v in top.items()], text, "config.toml", problems)]
    return [*([(table, True)] if isinstance(table, dict) else []), *others]


def _parse_config(data: dict[str, Any], text: str, path: Path, problems: list[Problem]) -> Rules:
    wrong = None if isinstance(data.get("permissions"), dict) else data.get("permissions")
    return _rules(_config_tables(data, wrong, text, problems), text, "config.toml", problems)


configs: toml_file.Reader[Rules] = toml_file.Reader(Rules(), _parse_config)


@lru_cache(maxsize=4)
def _text(path: Path, stamp: tuple[int, int]) -> str:
    try:
        return toml_file.load(path)[1]
    except (OSError, toml_file.Unreadable):
        return ""  # the lines are only a help


def config(cfg: Any) -> RuleFile:
    """The rules in config.toml, as this config was loaded. When it couldn't be read then, the file is looked at again: the
    defaults in its place know no limits."""
    path, data = getattr(cfg, "path", None), getattr(cfg, "data", None)
    if getattr(cfg, "problem", "") and path:
        got = configs.read(Path(path))
        if got.broken and got.text and not written_limits(got.text, True).any:
            return RuleFile(got.value)  # no limit in it: what the core says of the whole file is enough
        return _file(got, True)
    if not isinstance(data, dict):
        return RuleFile()
    dropped = (getattr(cfg, "dropped", None) or {}).get("permissions")
    problems: list[Problem] = []
    rules = _rules(_config_tables(data, dropped, "", problems), "", "config.toml", problems)
    if problems and path:  # once more with the text, for the lines
        try:
            st = Path(path).stat()
        except OSError:
            return RuleFile(rules, tuple(problems))
        text = _text(Path(path), (st.st_mtime_ns, st.st_size))
        problems.clear()
        _rules(_config_tables(data, dropped, text, problems), text, "config.toml", problems)
    return RuleFile(rules, tuple(problems))
