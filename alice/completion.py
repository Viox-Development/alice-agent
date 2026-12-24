"""`alice completion <bash|zsh|fish|powershell>`: a shell completion script for the alice command.

The script is built from the real lists (SUBCOMMANDS and the main parser's options in alice/cli.py), so it can't drift
from the commands that exist. It completes the sub-command names and the main options, and the second word of the
few sub-commands whose actions are fixed words (`alice completion <shell>`, `alice config get|set|list`).
"""

from __future__ import annotations

from typing import Iterable, Mapping

SHELLS = ("bash", "zsh", "fish", "powershell")


def _words(items: Iterable[str]) -> str:
    return " ".join(sorted(dict.fromkeys(items)))


def bash(commands: Iterable[str], options: Iterable[str], second: Mapping[str, Iterable[str]]) -> str:
    cases = "\n".join(f"        {cmd}) [ \"$COMP_CWORD\" -eq 2 ] && "
                      f"COMPREPLY=( $(compgen -W \"{_words(words)}\" -- \"$cur\") ) ;;"
                      for cmd, words in sorted(second.items()))
    return f"""# alice bash completion: eval "$(alice completion bash)"
_alice_complete() {{
    local cur="${{COMP_WORDS[COMP_CWORD]}}"
    COMPREPLY=()
    if [ "$COMP_CWORD" -eq 1 ]; then
        COMPREPLY=( $(compgen -W "{_words(commands)} {_words(options)}" -- "$cur") )
        return 0
    fi
    case "${{COMP_WORDS[1]}}" in
{cases}
    esac
    return 0
}}
complete -o default -F _alice_complete alice
"""


def zsh(commands: Iterable[str], options: Iterable[str], second: Mapping[str, Iterable[str]]) -> str:
    cases = "\n".join(f"    {cmd}) (( CURRENT == 3 )) && compadd -- {_words(words)} ;;"
                      for cmd, words in sorted(second.items()))
    return f"""#compdef alice
# alice zsh completion: source <(alice completion zsh)   (after compinit)
_alice() {{
  if (( CURRENT == 2 )); then
    compadd -- {_words(commands)} {_words(options)}
    return
  fi
  case "$words[2]" in
{cases}
  esac
}}
compdef _alice alice
"""


def fish(commands: Iterable[str], options: Iterable[str], second: Mapping[str, Iterable[str]]) -> str:
    # Own helpers instead of __fish_use_subcommand / __fish_seen_subcommand_from: those also fire after options and
    # further words, while the other shells complete exactly the first and the second word. Past those, fish falls
    # back to file names, like bash's `-o default`.
    lines = "\n".join(f"complete -c alice -n '__alice_second {cmd}' -f -a '{_words(words)}'"
                       for cmd, words in sorted(second.items()))
    return f"""# alice fish completion: alice completion fish | source
function __alice_first
    test (count (commandline -opc)) -eq 1
end
function __alice_second -a cmd
    set -l tokens (commandline -opc)
    test (count $tokens) -eq 2; and test "$tokens[2]" = "$cmd"
end
complete -c alice -e
complete -c alice -n __alice_first -f -a '{_words(commands)} {_words(options)}'
{lines}
"""


def _ps_list(items: Iterable[str]) -> str:
    return "@(" + ", ".join(f"'{w}'" for w in sorted(dict.fromkeys(items))) + ")"


def powershell(commands: Iterable[str], options: Iterable[str], second: Mapping[str, Iterable[str]]) -> str:
    table = "; ".join(f"'{cmd}' = {_ps_list(words)}" for cmd, words in sorted(second.items()))
    first = _ps_list([*commands, *options])
    return f"""# alice PowerShell completion: alice completion powershell | Out-String | Invoke-Expression
Register-ArgumentCompleter -Native -CommandName alice, alice.exe -ScriptBlock {{
    param($wordToComplete, $commandAst, $cursorPosition)
    $words = @($commandAst.CommandElements | ForEach-Object {{ $_.ToString() }})
    $second = @{{ {table} }}
    # The word being typed is already in $words, unless the cursor sits after a space.
    $index = if ($wordToComplete) {{ $words.Count - 1 }} else {{ $words.Count }}
    if ($index -le 1) {{
        $candidates = {first}
    }} elseif ($index -eq 2 -and $second.ContainsKey($words[1])) {{
        $candidates = $second[$words[1]]
    }} else {{
        return
    }}
    $candidates | Where-Object {{ $_ -like "$wordToComplete*" }} | ForEach-Object {{
        [System.Management.Automation.CompletionResult]::new($_, $_, 'ParameterValue', $_)
    }}
}}
"""


def script(shell: str, commands: Iterable[str], options: Iterable[str],
           second: Mapping[str, Iterable[str]]) -> str:
    """The completion script for `shell`. ValueError for a shell it doesn't know."""
    makers = {"bash": bash, "zsh": zsh, "fish": fish, "powershell": powershell}
    if shell not in makers:
        raise ValueError(shell)
    return makers[shell](list(commands), list(options), {k: list(v) for k, v in second.items()})
