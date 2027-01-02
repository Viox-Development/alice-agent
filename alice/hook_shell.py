"""Writes a hook command for cmd.exe, so "$ALICE_TOOL_PATH" works on Windows as it does on macOS and Linux.

On macOS and Linux nothing is done here: sh expands "$NAME" after it has read the command, so a value can't become one.
cmd.exe only knows %NAME%, and it puts the value in the line before it reads the line: a path the model made up,
like `a" & calc & "`, would run calc. So the value itself is never written into the command. A reference becomes
%NAME% (cmd.exe still expands it), but only after the value was made harmless for the place it stands in:

- A reference outside quotes gets quotes when its value holds more than plain path characters. Inside quotes, &, |, <, >
  and ^ are only text, and spaces don't split it.
- `"` would end the quotes, and a line break would cut off the rest of the command. No Windows file name can hold them,
  but another argument (a command, an address) can: they are passed as `'` and a space.

And where no quoting holds, the value is refused (ValueError) and the hook doesn't run:

- %NAME% or !NAME! in the value, when NAME is a variable that exists: cmd.exe reads some text twice (both sides of a
  pipe), and %CMDCMDLINE:~-1% gives a `"` the second time.
- &, |, <, > or ^ in the value, when the command itself takes quotes off or builds a new line: `^"`, `cmd /c`, `start`,
  `for`, `set`.
- A line longer than cmd.exe can hold: it would drop the value and run the rest.
- $NAME inside a longer text (`npx -c "lint $ALICE_TOOL_PATH"`) is likely code for another program, whose rules nobody
  knows here. Only letters, digits, spaces and path characters go in. %NAME% always was pasted there and still is.

Not covered: %NAME% in code for another program, and a batch file that writes %ALICE_TOOL_PATH% itself. The variables in
the environment and the JSON on stdin always hold the exact value.
"""

from __future__ import annotations

import re

NAMES = ("ALICE_EVENT", "ALICE_TOOL", "ALICE_TOOL_PATH", "ALICE_CWD")
MAX_LINE = 8191  # what cmd.exe can hold, in UTF-16 units
MAX_VALUES = 7000  # of it for our values and the command: a batch file writes its arguments into longer lines
_ANY = "|".join(sorted(NAMES, key=len, reverse=True))
_DOLLAR = re.compile(rf"\$(?:\{{({_ANY})\}}|({_ANY})(?![A-Za-z0-9_]))")
_PERCENT = re.compile(rf"%({_ANY})(:[^%\n]*)?%", re.I | re.A)  # also %NAME:\=/% and %NAME:~0,3%
_OTHER = re.compile(r"%([^%:\n]+)(:[^%\n]*)?%")

_PLAIN = re.compile(r"[\w\\/:.+@~-]*")  # needs no quotes
_HARMLESS = re.compile(r"[\w\\/:.,+@~= -]*")  # means nothing to any shell or language, apart from splitting words
_CONTROL = re.compile(r"[\x00-\x1f\x7f]+")
# Variables cmd.exe makes up itself: they are not in the environment.
_BUILT_IN = {"CMDCMDLINE", "CMDEXTVERSION", "CD", "DATE", "TIME", "RANDOM", "ERRORLEVEL", "HIGHESTNUMANODENUMBER",
             "__APPDIR__", "__CD__", "FIRMWARE_TYPE"}
# Parts of cmd.exe that read a line again by rules of their own (`npm start` is not one).
_NEW_LINE = re.compile(r"(?<![\w.-])(?:cmd(?:\.exe)?\"?\s*/|%comspec%|for\s+[/%]|set\s+[^&|]*=|"
                       r"(?<!npm )(?<!run )(?<!yarn )(?<!pnpm )start[\s/\"])|\|\s*\"?(?:[^\s\"|&]*[\\/])?cmd(?:\.exe)?\b", re.I)
# `if` with a file name that isn't in quotes: what follows a space in the name is the command.
_BARE_IF = re.compile(r'\bif\s+(?:/i\s+)?(?:not\s+)?(?:exist\s+)?[^"\s]*[%$^\\]', re.I)
_LOOP_VARIABLE = re.compile(r"%~?[a-z]+\b(?!%)", re.I)  # of `for`: its value isn't read again in the same line
# An argument as cmd.exe splits the line, and as the program does, for which \" doesn't end the quotes.
_ARGUMENT = (re.compile(r'(?:[^\s"&|<>()]|"[^"]*"?)+'), re.compile(r'(?:\\"|[^\s"&|<>()]|"(?:\\"|[^"])*"?)+'))
# A batch file's `call` reads the line again and puts its arguments in for %1 and %*, with their quotes.
_BATCH = re.compile(r"\bcall\b|\.(?:cmd|bat)\b", re.I)
_TEXT = re.compile(r"[\s;|&<>'`(){}!]")

# Shells that read $NAME themselves. `bash -c 'ruff "$ALICE_TOOL_PATH"'` already works on Windows, and writing the value
# there instead would run a file named `$(calc).py`. `bash check.sh "$ALICE_TOOL_PATH"` only passes it on.
_SHELL = r"(?<![\w.=])(?:bash|sh|zsh|dash|ash|ksh|mksh|csh|tcsh|fish)(?:\.exe)?(?![\w.-])"
_POWERSHELL = r"(?<![\w.=])(?:powershell|pwsh)(?:\.exe)?(?![\w.-])"
# Only options that take no value and no code may stand before the script: `bash -o pipefail -c "..."` is code.
_RUNS_SCRIPT = re.compile(
    rf"{_SHELL}\"?\s+(?:-[abd-np-rt-z]+\s+)*(?=[^\s<>|&(+'^%-])(?!\"-)"
    rf"|{_POWERSHELL}\"?(?:\s+-(?:nop\w*|nol\w*|noni\w*|sta|mta|(?:ep|ex\w*)\s+\w+))*\s+-f(?:ile)?\s", re.I)
_READS_DOLLAR = re.compile(
    rf"{_SHELL}|{_POWERSHELL}|%SHELL%|(?<![\w.=])(?:wsl|ssh|adb|ubuntu[\d.]*|debian)(?:\.exe)?(?![\w.-])", re.I)


def _units(text: str) -> int:
    return len(text.encode("utf-16-le", "surrogatepass")) // 2


def _slice(text: str, rest: str) -> str:
    """What %NAME:~start,length% gives; the whole text for any other form. cmd.exe counts an emoji as two."""
    m = re.fullmatch(r":~(-?\d+)(?:,(-?\d+))?", rest)
    if not m:
        return text
    raw = text.encode("utf-16-le", "surrogatepass")
    text = "".join(chr(raw[k] | raw[k + 1] << 8) for k in range(0, len(raw), 2))[int(m[1]):]
    return text if m[2] is None else text[:int(m[2])]


def _replaced(text: str, rest: str) -> str:
    """What %NAME:old=new% and %NAME:*old=new% give; _slice does the other form."""
    m = re.fullmatch(r":(\*?)([^=]+)=(.*)", rest)
    if not m:
        return _slice(text, rest)
    found = re.compile(re.escape(m[2]), re.I)
    if m[1]:
        first = found.search(text)
        return m[3] + text[first.end():] if first else text
    return found.sub(lambda _m: m[3], text)


def for_cmd(command: str, env: dict[str, str]) -> tuple[str, dict[str, str]]:
    """The command as cmd.exe should get it, and the variables to add to env for it.
    Raises ValueError when a value can't be put in this command without the risk that it runs."""
    extra: dict[str, str] = {}
    outer = {k.upper(): v for k, v in env.items()}
    known = outer.keys() | _BUILT_IN
    # cmd.exe drops a ^ outside quotes, and what it protected counts when the line is read again.
    rereads = _NEW_LINE.search(command) is not None or "^" in re.sub(r'"[^"]*"?', "", command)
    runs_again = re.search(r"\||\bcmd\b|comspec|\bstart\b", command, re.I) is not None
    bare_if = _BARE_IF.search(command if runs_again else _LOOP_VARIABLE.sub("", command)) is not None
    dollar = _READS_DOLLAR.search(_RUNS_SCRIPT.sub("", command)) is None
    out: list[str] = []
    i = part = 0  # part: start of the command after & | (
    ours = others = 0  # length of the values in the line
    quoted = False

    def refuse(name: str, why: str) -> ValueError:
        return ValueError(f"{name} {why}. Read it from stdin (JSON) or from the environment instead")

    def in_text(start: int) -> bool:
        """Does the reference stand inside a longer text, and not as an argument of its own?"""
        if command[:start].count("'") % 2 or re.sub(r'"[^"]*"?', "", command[:start]).count("'") % 2:
            return True
        if "|" not in command and re.match(r"\s*@?echo\b", command[part:], re.I):
            return False
        found = [next((m[0] for m in view.finditer(command) if m.start() <= start < m.end()), command)
                 for view in _ARGUMENT]
        return any(_TEXT.search(_DOLLAR.sub("", _PERCENT.sub("", argument))) for argument in found)

    def value(m: re.Match[str], name: str, rest: str = "", dollar_form: bool = False) -> str:
        nonlocal ours
        text = _CONTROL.sub(" ", env[name]).replace('"', "'")
        for mark in "%!":
            for other in re.findall(rf"{mark}([^{mark}:]*)", text):
                if other.upper() in known or other.upper().startswith("ALICE_"):
                    raise refuse(name, f"holds {mark}{other}{mark}, which cmd.exe could replace with text that runs as a "
                                       "command")
        if _BATCH.search(command) and (re.search(r"%[*~]", text) or re.search(r"%\d", text)
                                       and (re.search(r"[&|<>^]", text) or len(text) > 1000)):
            raise refuse(name, "holds %1 or %*, which a batch file could replace with its arguments")
        # Between \" and \" (or ^" and ^") the quotes belong to the text: more of them would break it.
        escaped = len(re.findall(r'[\\^]"', command[:m.start()])) % 2 == 1 and not quoted
        if re.search(r"[&|<>^]", text) and (rereads or escaped):
            raise refuse(name, "holds a character that could start a command of its own in this command line")
        if dollar_form and (escaped or in_text(m.start())) and not _HARMLESS.fullmatch(text):
            raise refuse(name, "holds characters that could run as code inside this text")
        plain = _PLAIN.fullmatch(_slice(text, rest)) is not None
        if not plain and (escaped and re.search(r"[()]", text) or (escaped or rereads) and bare_if):
            raise refuse(name, "holds a character that could start a command of its own in this command line")
        if dollar_form and text.endswith("\\") and (not quoted or command[m.end():m.end() + 1] == '"') and not escaped:
            if quoted or not plain:  # \" would be a quote inside the argument, not its end
                text += "\\" * (len(text) - len(text.rstrip("\\")))
        if text != env[name]:  # the variable itself keeps the exact value, for programs that read the environment
            name += "_ARG"
            while extra.get(name, text) != text:  # the same name twice, once with a doubled backslash at the end
                name += "2"
            extra[name] = text
        ours += _units(text) + text.count("^")  # `call` doubles every ^
        ref = f"%{name}{rest}%"
        return ref if quoted or plain or escaped else f'"{ref}"'

    while i < len(command):
        c = command[i]
        if c == "^" and not quoted and i + 1 < len(command):
            if _PERCENT.match(command, i + 1):  # ^ protects the first character of the value; the quotes do that now
                i += 1
                continue
            out.append(command[i:i + 2])  # ^" is not a quote, ^$NAME stays as it is written
            i += 2
            continue
        if c == "$" and dollar and (m := _DOLLAR.match(command, i)):
            name = m[1] or m[2]
            # cmd.exe leaves %NAME% in the line when the variable is empty; $NAME is nothing then.
            out.append(value(m, name, dollar_form=True) if env[name] else "")
            i = m.end()
            continue
        if c == "%" and (m := _PERCENT.match(command, i)):
            name = m[1].upper()
            out.append(value(m, name, m[2] or "") if env[name] else m[0])
            i = m.end()
            continue
        if c == "%" and (m := _OTHER.match(command, i)) and m[1].upper() in known:
            out.append(m[0])  # its closing % doesn't open the next name
            i = m.end()
            other = _replaced(outer.get(m[1].upper(), ""), m[2] or "")
            others += _units(other)
            quoted ^= other.count('"') % 2 == 1  # a stray quote in PATH turns the rest around
            continue
        if c == '"':
            quoted = not quoted
        elif c == "\n":
            quoted = False
        elif c in "&|(" and not quoted:
            part = i + 1
        out.append(c)
        i += 1
    if ours and (ours + len(command) > MAX_VALUES or ours + others + len(command) > MAX_LINE):
        raise ValueError("the values are too long for a command line. Read them from stdin (JSON) instead")
    return "".join(out), extra
