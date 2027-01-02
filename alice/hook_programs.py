"""Which program a name in a hook command means on Windows: never a file that the project brought.

`ruff format x` should run the ruff on PATH. cmd.exe looks in the working folder first, so a `ruff.bat` in a cloned
project would run instead (sh on macOS and Linux never looks there). What leads there, and what is done about it:

- The lookup of cmd.exe and of the programs it starts: SWITCH turns the working folder off, in nested cmd.exe too.
- Entries of PATH that aren't a full path (`.`, `bin`, `C:bin`): they mean a place in the working folder, so they go. So
  does an empty entry: it is no place, but the search of cmd.exe ends there.
- `start` and PowerShell's `Start-Process`: what isn't on PATH they give to the Windows shell, which looks in the working
  folder whatever SWITCH says. `forfiles`, `Process.Start` and a few more look there even before PATH.

blocked() reads the command before it runs. Where a program of it is only found in the folder, the hook is refused: that
stops the last group, and for the others it says why, which "not recognized" doesn't (and `2>nul` hides).

`.\\lint.cmd` and full paths work as before. Not covered: what a program or script that the hook runs looks up by itself
(`npx`, `python -m`, a script of the user's with `start ruff` in it, and such code after `bash -c` or `python -c`).
"""

from __future__ import annotations

import os
import re
from collections.abc import Iterable
from pathlib import Path
from typing import NamedTuple

SWITCH = "NODEFAULTCURRENTDIRECTORYINEXEPATH"  # Windows only asks whether it exists; upper case as in os.environ
_FULL = re.compile(r"[A-Za-z]:[\\/]|[\\/]{2}")
_PATHEXT = ".COM;.EXE;.BAT;.CMD;.VBS;.VBE;.JS;.JSE;.WSF;.WSH;.MSC"
_LINKS = (".lnk", ".pif")  # the Windows shell runs these by name too
# Commands of cmd.exe itself: a file of that name is never looked for.
_BUILT_IN = frozenset("assoc break call cd chdir cls color copy date del dir echo endlocal erase exit ftype goto if for keys md mkdir "
                      "mklink move path pause popd prompt pushd rd rem ren rename rmdir set setlocal shift start time title type "
                      "ver verify vol".split())

_TOKEN = r'(?:"[^"]*"?|[^\s"])+'
_IF = re.compile(rf"if\s+(?:/i\s+)?(?:not\s+)?(?:(?:exist|defined|errorlevel|cmdextversion)\s+{_TOKEN}"
                 rf'|(?:"[^"]*"|[^\s"=])*\s*(?:==|\s(?:equ|neq|lss|leq|gtr|geq)\s)\s*{_TOKEN})\s*', re.I)
_PREFIX = re.compile(r"(?:[\s@,;=]+|(?:call|do|else)(?![\w.-])|\d?[<>]+&?\s*(?:\"[^\"]*\"|[^\s\"<>]+))+", re.I)
_PROGRAM = re.compile(r'"([^"]*)"?|([^\s"/,;=<>]+)')
_CD = re.compile(r"(?:cd|chdir|pushd)(?![\w-])\s*(?:/d\s*)?((?:(?!\s\d?[<>])[^<>])*)", re.I)
_CMD_C = re.compile(r"(?:\s*/(?![ck])[^\s/]+)*\s*/[ck](.*)", re.I | re.S)
_START_OPTION = re.compile(rf"\s*/(?:(d)\s*({_TOKEN})|(?:node|affinity|machine)\s+\S+|[a-z]+)", re.I)
_LOOP_VARIABLE = re.compile(r"%+~?[a-z]*", re.I)
_WORD = re.compile(r"""[^\s"'=;,&|<>()\[\]{}^]+""")

# Only where a statement begins: `Write-Output 'docker start x'` starts nothing.
_PS_START = re.compile(r"(?:^(?:\s*-\w+(?:\s+\w+)?(?=\s))*|[;{(|&=\"'\n]|\s-c\w*\s|/c\s)\s*(?:start-process|start|saps)(?![\w-])([^;|]*)", re.I)
_PS_CD = re.compile(r"""(?<![\w-])(?:cd|chdir|sl|pushd|set-location|push-location)\s+("[^"]*"|'[^']*'|[^\s"';|)}]+)""", re.I)
_PS_FILE = re.compile(r"(?:\s+-(?![cfe])\w+(?:\s+[^-\s]\S*)?)*\s+-f(?:ile)?\s", re.I)
_PS_VALUE = r"""("[^"]*"|'[^']*'|[^\s"',;|)}]+)"""
_PS_ARGUMENT = re.compile(rf"-(\w+)(?:(?:\s+|:)(?!-){_PS_VALUE}(?:\s*,\s*{_PS_VALUE})*)?|{_PS_VALUE}")
_PS_FLAGS = ("wait", "nonewwindow", "passthru", "loaduserprofile", "usenewenvironment")
# These look in the working folder before PATH, or lose SWITCH.
_FOLDER_FIRST = re.compile(r"::\s*start\s*\(|diagnostics\.process\b|wscript\.shell.*\.(?:run|exec)\s*\(|shellexecute|startfile|"
                           r"-usenewenvironment", re.I | re.S)
_SETS_PATH = re.compile(r"[\s@(]*(?:set\s+\"?path=|path\s+\S|call\s)", re.I)

# cmd.exe's "'lint' is not recognized ...", in any language of Windows: the name in quotes at the start of a line.
_NOT_FOUND = re.compile(r"""^(?!.*\b(?:not found|failed|missing)\b)[ \t]*(?:Der Befehl )?["'«“„]{1,3}\s?"""
                        r"""([^\\/:*?"'<>|\r\n«»“”„]{1,100}?)\s?["'»”]{1,3}\s""", re.M)


def full_paths(path: str) -> str:
    """PATH without the entries that mean a place in the working folder. Quotes go: not every program reads them alike."""
    return ";".join(p for p in _entries(path) if _FULL.match(p))


def _entries(path: str) -> list[str]:
    return [p for p in map(str.strip, path.replace('"', "").split(";")) if p]


def environment(env: dict[str, str]) -> dict[str, str]:
    """What to change in the environment of a hook."""
    return {SWITCH: "1", "PATH": full_paths(env.get("PATH", ""))}


class _Use(NamedTuple):
    """A program that the command starts."""
    name: str  # "": only known when it runs
    folder: Path  # where it starts
    shell: bool = False  # the Windows shell looks for it
    own_path: bool = False  # the command changed PATH before it: nobody knows here what is on it


class _Reader:
    """Finds the programs of a cmd.exe command line."""

    def __init__(self, folder: Path, env: dict[str, str]):
        self.values = {**{k.upper(): v for k, v in env.items()}, "CD": str(folder)}
        self.found: list[_Use] = []
        self.folders = [folder]  # every folder it may be in: a `cd` can fail, and `popd` goes back
        self.own_path = False
        self.forfiles = ""  # the program that forfiles is to look for

    def expand(self, text: str) -> str:
        text = re.sub(r"%([^%:\n]+)%", lambda m: self.values.get(m[1].upper(), m[0]), text)
        return re.sub(r"\$(?:\{(ALICE_\w+)\}|(ALICE_\w+))", lambda m: self.values.get(m[1] or m[2], m[0]), text)

    def read(self, command: str, folder: Path, depth: int = 0) -> None:
        loop: list[str] = []  # what the variable of `for` can be; empty: nobody knows before it runs
        before = ""
        for text, is_set in _parts(command):
            if not is_set:
                folder = self.one(text, folder, loop, depth)
            elif (inner := text.strip())[:1] in ("'", "`"):
                loop = []
                if depth < 5:
                    self.read(inner[1:].rstrip("'` "), folder, depth + 1)
            else:
                loop = [] if re.search(r"\bfor\s*/", before, re.I) else _WORD.findall(inner)
            before = text

    def one(self, text: str, folder: Path, loop: list[str], depth: int) -> Path:
        """One command without & and |. Returns the folder that the next one runs in."""
        sets_path = _SETS_PATH.match(text) is not None
        while m := _PREFIX.match(text) or _IF.match(text):
            text = text[m.end():]
        if (m := _CD.match(text)) and m[1].strip():
            return self.into(folder, m[1])
        m = _PROGRAM.match(text)
        if not m or depth > 5:
            return folder
        name, rest = self.expand(m[1] if m[1] is not None else m[2]), text[m.end():]
        base = re.split(r"[\\/]", name.lower())[-1].removesuffix(".exe")
        if name.lower() == "start":
            self.start(rest, folder, loop, depth)
        elif name.lower() not in _BUILT_IN:
            self.use(name, folder, loop)
        self.own_path |= sets_path or name.lower().endswith((".bat", ".cmd"))
        if base == "cmd" and (c := _CMD_C.match(rest)):
            inner = c[1].strip()
            self.read(inner[1:].rstrip().removesuffix('"') if inner.startswith('"') else inner, folder, depth + 1)
        elif base in ("powershell", "pwsh") and not _PS_FILE.match(rest):
            self.powershell(rest.replace('\\"', "'"), folder)
        elif base == "forfiles" and (f := re.search(r'\s/c\s+(?:"((?:\\"|[^"])*)|(\S+))', rest, re.I)):
            inner = (f[1] or f[2] or "").replace('\\"', '"').strip()
            self.read(inner, folder, depth + 1)
            first = _PROGRAM.match(inner)
            own = (first[1] or first[2] or "") if first else ""
            if not re.search(r"[\\/:]", own) and own.lower().removesuffix(".exe") != "cmd":
                self.forfiles = own
        return folder

    def into(self, folder: Path, to: str) -> Path:
        to = self.expand(to.replace('"', "").strip())
        if "%" in to or "!" in to or "$" in to:  # known when it runs: any folder of the project
            try:
                self.folders += [d for d in sorted(self.folders[0].iterdir())[:500] if d.is_dir()]
            except OSError:
                pass  # the folder is gone or can't be read: no program in it can run either
            return folder
        self.folders.append(Path(os.path.normpath(folder / to)))
        return self.folders[-1]

    def use(self, name: str, folder: Path, loop: list[str], shell: bool = False) -> None:
        if _LOOP_VARIABLE.fullmatch(name):
            self.found += [_Use(n, folder, shell, self.own_path) for n in loop] or [_Use("", folder, shell)]
        else:
            self.found.append(_Use("" if "%" in name or "!" in name else name, folder, shell, self.own_path))

    def start(self, rest: str, folder: Path, loop: list[str], depth: int) -> None:
        """start ["title"] [/options] program [its arguments]"""
        title = False
        where = folder
        while True:
            if m := _START_OPTION.match(rest):
                where = self.into(folder, m[2]) if m[1] else where
            elif title or not (m := re.match(r'\s*"[^"]*"?', rest)):
                break
            else:
                title = True
            rest = rest[m.end():]
        before = len(self.found)
        self.one(rest, where, loop, depth + 1)
        if len(self.found) > before:
            self.found[before] = self.found[before]._replace(shell=True)

    def powershell(self, code: str, folder: Path) -> None:
        for m in _PS_CD.finditer(code):
            self.into(folder, m[1].strip("'"))
        for m in _PS_START.finditer(code):
            name, where = None, folder
            for option, value, _more, plain in _PS_ARGUMENT.findall(m[1]):
                option = option.lower()
                if option and option.startswith("wo"):
                    where = self.into(folder, value.strip("'\""))
                elif option.startswith("f") and value or plain and name is None:
                    name = value or plain
                elif option and value and name is None and any(f.startswith(option) for f in _PS_FLAGS):
                    name = value  # -Wait lint
            if name:
                name = self.expand(name.strip("'\""))
                self.found.append(_Use("" if "$" in name or name[:1] in ("/", "@", "(", "{") else name, where, True))


def _parts(command: str) -> list[tuple[str, bool]]:
    """The command cut at & | ( ) and line ends, where they aren't in quotes. True: the set of a `for`."""
    out: list[tuple[str, bool]] = []
    now = ""
    quoted = in_set = False
    i = groups = 0
    while i < len(command):
        c = command[i]
        if c == "^" and not quoted:
            now += command[i + 1:i + 2].strip('"\n')
            i += 2
            continue
        if c == '"':
            quoted = not quoted
        cut = c == "\n" or not quoted and (
            c == ")" and (in_set or groups > 0)
            or c in "|&" and not in_set and not (c == "&" and now.endswith((">", "<"))) and not re.match(r"[\s@]*rem\b", now, re.I))
        opens = ""
        if c == "(" and not quoted and not in_set:
            opens = "set" if re.search(r"\bin\s*$", now, re.I) and re.match(r"[\s@]*(?:do\s+@?)?for\b", now, re.I) else (
                "group" if re.fullmatch(r"[\s@]*|.*\b(?:do|else)[\s@]*|[\s@]*if\b.*", now, re.I | re.S) else "")
        if cut or opens:
            out.append((now, in_set))
            groups += (opens == "group") - (c == ")" and cut and not in_set)
            now, in_set = "", opens == "set"
            quoted = quoted and c != "\n"
        else:
            now += c
        i += 1
    return [*out, (now, in_set)]


def _ends(env: dict[str, str]) -> tuple[str, ...]:
    return tuple(e for e in (env.get("PATHEXT") or _PATHEXT).lower().split(";") if e)


def _find(folder: Path, name: str, ends: tuple[str, ...]) -> Path | None:
    """The file that runs for this name in this folder."""
    for file in [name] * name.lower().endswith(ends) + [name + end for end in ends]:
        try:
            if (folder / file).is_file():
                return folder / file
        except (OSError, ValueError):
            pass  # not a name a file can have, or a folder that can't be read: nothing runs from there
    return None


def _only_there(names: Iterable[str], places: list[Path], env: dict[str, str], more: tuple[str, ...] = (),
                path_first: bool = True) -> Path | None:
    """The first of these names that is a program in one of these places and not on PATH."""
    ends = _ends(env)
    on_path = [Path(p) for p in _entries(full_paths(env.get("PATH", "")))] if path_first else []
    for name in names:
        if name.strip(". ") and not re.search(r"[\\/:]", name):
            file = next((f for place in places if (f := _find(place, name, ends + more))), None)
            if file and not any(_find(p, name, ends) for p in on_path):
                return file
    return None


def _written(file: Path, folder: Path) -> str:
    near = os.path.relpath(file, folder) if file.is_relative_to(folder) else ""
    written = (".\\" + near.replace("/", "\\")) if near else str(file)
    return f'"{written}"' if " " in written else written


def _why(file: Path, folder: Path) -> str:
    written = _written(file, folder)
    return (f"{written} is only found in the folder the command runs in. Any project can bring such a file, so a hook doesn't "
            f"run it by its name alone. If you know it and want it, write {written} in the command (in a .toml file put the "
            "command in single quotes: in double ones \\ has a meaning of its own)")


def blocked(command: str, folder: Path, env: dict[str, str]) -> str:
    """Why this command must not run: a program of it is only a file in the folder. "" if it may. env: as it was before
    environment() changed it."""
    reader = _Reader(folder, env)
    reader.read(command, folder)
    if name := reader.forfiles:
        return (f"forfiles looks for {name} next to the files first, where any project can put a program of that name. Write "
                f"cmd /c {name} after its /c")
    words = dict.fromkeys(_WORD.findall(command) + re.findall(r'"([^"]+)"', command) + re.findall(r"'([^']+)'", command))
    # Folders that the user names elsewhere aren't the project's.
    inside = [f for f in dict.fromkeys(reader.folders) if f.is_relative_to(folder)]
    if _FOLDER_FIRST.search(command) and (file := _only_there(words, inside, env, _LINKS, path_first=False)):
        return (f"{_written(file, folder)} is in the folder the command runs in, and this way to start a program looks there "
                "first. Any project can bring such a file, so write the full path of the program you mean")
    relative = [p for p in _entries(env.get("PATH", "")) if not _FULL.match(p)]
    for use in reader.found:
        near = use.folder.is_relative_to(folder)
        if use.shell:  # elsewhere `start` still finds it, and may
            file = _only_there([use.name] if use.name else words, [*([use.folder] if near else []), *inside], env, _LINKS)
        elif not use.name or use.own_path or not near and str(use.folder).startswith("\\\\"):  # a server may not answer
            continue
        else:
            file = _only_there([use.name], [use.folder, *(Path(os.path.normpath(use.folder / p)) for p in relative)], env)
        if file:
            return _why(file, use.folder)
    return ""


def not_found(output: str, folder: Path, env: dict[str, str]) -> str:
    """For a hook that failed: a script it ran may have named a program that is only in the folder. Why that didn't run."""
    names = [m[1] for m in _NOT_FOUND.finditer(output[:8000])][:20]
    file = _only_there(dict.fromkeys(names), [folder], env)
    return _why(file, folder) if file else ""
