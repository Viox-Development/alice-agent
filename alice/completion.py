"""Shell completion scripts for the `alice` command.

The scripts are generated from the real sub-command list (``SUBCOMMANDS`` in
``alice.cli``), so a new sub-command shows up in completion without anyone
having to remember to update the scripts by hand. Only the sub-command names
are completed; each sub-command's own options are left to its ``--help``.
"""

from __future__ import annotations

from alice.i18n import _

SHELLS = ("bash", "zsh", "powershell")


def generate_bash(commands: tuple[str, ...]) -> str:
    """Bash completion: complete the first argument with the sub-command names."""
    names = " ".join(commands)
    return (
        "# bash completion for alice: source <(alice completion bash)\n"
        "_alice() {\n"
        "    local cur cmds\n"
        '    cur="${COMP_WORDS[COMP_CWORD]}"\n'
        f'    cmds="{names}"\n'
        '    if [ "$COMP_CWORD" -eq 1 ]; then\n'
        '        COMPREPLY=( $(compgen -W "$cmds" -- "$cur") )\n'
        "    fi\n"
        "    return 0\n"
        "}\n"
        "complete -F _alice alice\n"
    )


def generate_zsh(commands: tuple[str, ...]) -> str:
    """Zsh completion: complete the first argument with the sub-command names."""
    names = "\n".join(f"        {name}" for name in commands)
    return (
        "#compdef alice\n"
        "# zsh completion for alice: alice completion zsh > ~/.zsh/completions/_alice\n"
        "# (add that folder to fpath, then run compinit)\n"
        "_alice() {\n"
        "    local -a commands\n"
        "    commands=(\n"
        f"{names}\n"
        "    )\n"
        "    _arguments '1:subcommand:->subcommand' '*::arg:->args'\n"
        '    case "$state" in\n'
        "        subcommand) _describe 'alice subcommand' commands ;;\n"
        "    esac\n"
        "}\n"
        "(( $+functions[compdef] )) && compdef _alice alice\n"
    )


def generate_powershell(commands: tuple[str, ...]) -> str:
    """PowerShell completion: complete the first argument with the sub-command names."""
    names = "\n".join(f"        '{name}'," for name in commands)
    return (
        "# PowerShell completion for alice: alice completion powershell | Out-String | Invoke-Expression\n"
        "Register-ArgumentCompleter -Native -CommandName 'alice' -ScriptBlock {\n"
        "    param($wordToComplete, $commandAst, $cursorPosition)\n"
        "    if ($commandAst.CommandElements.Count -gt 2) { return }\n"
        "    $commands = @(\n"
        f"{names}\n"
        "    )\n"
        '    $commands | Where-Object { $_ -like "$wordToComplete*" } | ForEach-Object {\n'
        "        [System.Management.Automation.CompletionResult]::new($_, $_, 'ParameterValue', $_)\n"
        "    }\n"
        "}\n"
    )


def completion_cmd(argv: list[str]) -> int:
    """Print the completion script for one shell (`alice completion <shell>`)."""
    from alice.cli import SUBCOMMANDS, TrArgumentParser

    parser = TrArgumentParser(
        prog="alice completion", description=_("Print a shell completion script for bash, zsh or PowerShell.")
    )
    parser.add_argument("shell", choices=SHELLS, help=_("which shell to print a script for"))
    args = parser.parse_args(argv)
    generate = {"bash": generate_bash, "zsh": generate_zsh, "powershell": generate_powershell}[args.shell]
    print(generate(SUBCOMMANDS), end="")
    return 0
