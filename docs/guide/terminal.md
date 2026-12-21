# Terminal

Written from the "Terminal" section of the Turkish guide ([docs/README.tr.md](../README.tr.md)) and checked against
`alice/cli.py` and `alice/commands.py`. The Turkish section's line for `alice update --check` predates release
channels; this page describes the current behavior.

```powershell
alice                                   # interactive session
alice "find and fix the jump bug in PlayerController in this Unity project"
alice -p "list the 5 processes using the most RAM"   # one-shot: prints the result and exits
git diff | alice -p                     # with no message, -p reads it from stdin
alice -p "..." --output-format json     # for scripts: json (one object at the end) or stream-json (one event a line)
alice --yolo                            # full access without asking anything (same as --mode yolo)
alice --resume                          # continue the last session (or --resume <id>)
alice -v                                # show which model answered
alice --mode plan --cwd D:\Projects\game  # permission mode and working folder
alice --model gemini:gemini-flash-latest # pin the brain role to one model
alice --version                         # version
alice <command> --help                  # usage of every subcommand (alice voice --help, alice core --help...)
alice update --check                    # is a new version available on your update channel?
alice update --restart                  # update and open the app
alice doctor                            # test keys, models and optional packages (--json for bug reports)
alice models                            # the measured free models and the automatic order
alice config get|set|list               # read and change config.toml (secrets show as ***)
alice connect                           # service connections (Spotify, Steam, Discord, YouTube, custom APIs)
alice completion bash|zsh|powershell    # shell completion script
```

`alice --help` lists every subcommand: `init`, `setup google`, `eval`, `app`, `shortcut`, `core`, `rules`, `tasks`,
`voice`, `quick`, `feeds`, `log`, `notes`, `brief`, `report`, `phone`, `watch`, `dcs`, `plugins`, `server` and the ones
above.

If you mistype a subcommand (`alice doctr`), ALICE doesn't send it to the model; it suggests the right one. To send a
single word as a message, use `alice -p "word"`.

## Trying reflex on its own

```powershell
alice reflex "open the Settings page and switch to the Privacy tab" --target browser --url https://github.com
alice reflex "press the Save button" --target desktop --title "Notepad"
alice reflex "search for the weather" --target browser --url https://duckduckgo.com --input "search=ankara weather"
alice reflex "press the Save button" --target desktop --title "Notepad" --dry-run   # only show the plan
```

`--dry-run` plans the steps and prints them without clicking or typing anything. Set `ALICE_DRY_RUN=1` to make that the
default for scripts; then `--live` is needed to act.

`--target browser` first connects to your open browser (it must be running with `--remote-debugging-port=9222`).
Opening a separate window when that fails is off by default; to allow it, add `browser_allow_separate = true` to the
`[agent]` section of `config.toml`. `--max-steps` sets the step limit (default 25), `--close` closes the browser when
done, and `--input field=text` can be repeated.

## In the session

Answers stream in, file edits show as colored diffs, and a status bar at the bottom shows the model, the permission
mode, context used out of the model's window, today's request count, the decision engine and the working folder. For
multi-line input press **Alt+Enter** or **Ctrl+J**, or end the line with `\` and press Enter (works in every
terminal); Enter alone sends. While ALICE works, **Ctrl+C** stops the current job.

REPL commands:

| Command | What it does |
|---|---|
| `/help` | list commands |
| `/plan`, `/mode plan\|ask\|auto\|yolo` | permission mode (Shift+Tab cycles it) |
| `/model` | chain status; `/model brain groq:openai/gpt-oss-120b` pins a model, `/model brain reset` unpins |
| `/think [role] off\|low\|medium\|high\|xhigh\|max\|default` | thinking level (also `on+high` style values, see [config.md](config.md)); `/think ultracode` turns ultracode on or off (it goes with any level) |
| `/kurul <topic>` | ask the review council (critic, advocate, checker and experts debate and vote) |
| `/review [deep\|performance\|tests\|docs]`, `/security-review` | review the changes (or a given PR or branch) for bugs and risks, or for security holes; only reports |
| `/simplify [scope]` | clean up the changed code (it edits the files) |
| `/rewind` | go back to before a message, files ALICE changed included |
| `/init` | create an `ALICE.md` instruction file for this project |
| `/usage`, `/compact`, `/clear` | usage, summarize the conversation, start over |
| `/sessions`, `/resume [id]` | past sessions |
| `/cwd [path]`, `/tools`, `/mcp`, `/memory` | working folder, tools, MCP servers, memory |
| `/copy [N]`, `/export [file]`, `/rename [name]` | copy the last reply (or the Nth from the end), save the chat as Markdown, name the chat |
| `/status`, `/context`, `/diff`, `/recap` | this chat's model, mode and folder; how full the context is; the files ALICE changed; a short summary |
| `/doctor`, `/config` | check the setup; where the settings file is |
| `/stop` | stop the running job |
| `/update [apply]` | show what's new; `apply` pulls it (`/update apply --force` skips the warnings) |
| `/exit` | quit (also `/quit`, `/q`) |

Other names work too: `/cost` and `/stats` (`/usage`), `/undo` and `/checkpoint` (`/rewind`), `/effort` (`/think`),
`/cd` (`/cwd`), `/settings` (`/config`). `/btw`, `/permissions`, `/tasks` and `/theme` work only in the app window (the
terminal takes no typing while ALICE works; Ctrl+C stops the job).

Custom commands work in the terminal too: Markdown files in `~/.alice/commands/`, or `.alice/commands/` (and
`.claude/commands/`) in the project, with `$ARGUMENTS` for what you type after the name. A `phrases:` line in a
command's header (`phrases: good morning, günaydın rutini`) lets you say it in [ALICE Live](live.md). Writing `@path/to/file` in a
message adds the file's content to it.
