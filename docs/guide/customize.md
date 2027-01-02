# Customize

English · [Türkçe](tr/customize.md)

Most of these are plain text files. In your own folder (`~/.alice`) they count everywhere, in a project's `.alice` folder
only there. Files in a project's `.claude` folder are read too.

| You want | Use |
|---|---|
| ALICE to always know or follow something | [Instructions](#instructions) |
| a request you often write under a short name | [Commands](#commands) |
| to teach her how a job is done | [Skills](#skills) |
| a helper with one task and few rights | [Subagents](#subagents) |
| your own program to run at a certain moment | [Hooks](#hooks) |
| tools from an MCP server | [MCP servers](#mcp-servers) |
| to add tools yourself | [Plugins](plugins.md) |

## Instructions

| File | |
|---|---|
| `~/.alice/instructions.md` | who you are, what always holds |
| `~/.alice/personality.md` | how she talks to you |
| `ALICE.md` in a project | what holds in that project; `/init` writes one |

## Commands

`~/.alice/commands/changes.md` becomes `/changes`:

```markdown
---
description: Review the changes
phrases: check my changes, look at the changes
---
Look at the latest changes in this project and list the risky spots. Focus: $ARGUMENTS
```

`/changes speed` sends the text with "speed" in place of `$ARGUMENTS`. With `phrases` you can say it in
[ALICE Live](live.md) too; that works for the commands in this folder, not for a project's.

## Skills

A skill explains how to do a job. ALICE sees only its description until she needs it.

`~/.alice/skills/unity-build/SKILL.md`:

```markdown
---
name: unity-build
description: Make a Windows build of a Unity project without opening the editor
---
1. Find the project's path and Unity version.
2. Run Unity.exe with `-batchmode -quit -projectPath <path> -buildWindows64Player <output>`.
```

Scripts and other files can lie next to it. You can also write one in Settings → ALICE → Tools → Skills and subagents,
with **New skill**, and switch each on or off there.

`/writing-style` makes one about you: ALICE reads some mails you sent, or texts you paste, and writes down how you write, so
drafts sound like you. She tells you first what she would read and waits for your yes. The skill, `my-writing-style`, holds
your style and nothing from the contents.

## Subagents

A helper with its own instructions, tools and model. `~/.alice/agents/reviewer.md`:

```markdown
---
name: reviewer
description: Reviews code changes without changing anything
tools: read_file, grep, glob, list_dir, git
model: brain
max_steps: 30
---
You are a careful code reviewer. Report only real bugs.
```

`model` is a role (`brain`, `fast`) or a model like `gemini:gemini-flash-latest`. A subagent never has more rights than
the chat that started it.

## Hooks

A hook runs a command of yours at a certain moment. Write it in `config.toml` or `~/.alice/hooks.toml`:

```toml
[[hooks.PostToolUse]]
matcher = "edit_file|write_file|multi_edit"
command = "ruff format \"$ALICE_TOOL_PATH\""

[[hooks.Stop]]
command = "pytest -q -x || (echo tests are broken 1>&2 && exit 2)"
```

| Event | When | Exit code 2 |
|---|---|---|
| `SessionStart` | a chat begins | |
| `UserPromptSubmit` | you send a message | stops the message |
| `PreToolUse` | before a tool runs | stops the tool |
| `PostToolUse` | after a tool ran | gives her your error text |
| `Stop` | she is about to finish | sends her back to work, three times at most |
| `TaskEnd` | a background command, a standing task or a task in its own chat has ended | |
| `SubagentStop` | a subagent has ended | |
| `Watch` | a [watch on a long job](coding.md#long-jobs) reports something | |
| `PermissionRequest` | you get a permission question | |
| `SessionEnd` | a chat is closed, also when ALICE quits | |

ALICE doesn't wait for hooks of the last five events and doesn't use what they print. Write `background = true` to get the
same for a `PostToolUse` or `SessionStart` hook that only logs or notifies: it then costs no time. The other three can
block, so she always waits for them. Background runs of one hook keep their order.

For example, a script that sends you a message when a long job is done. It reads what ended from standard input:

```toml
[[hooks.TaskEnd]]
command = "python C:/Users/you/notify.py"
```

`TaskEnd` gives `kind` (`command`, `standing` or `task`), `name`, `ok` and `result`, `SubagentStop` gives `name`,
`status` and `result`, and `Watch` gives `name`, `level` (`problem`, `progress`, `seen` or `end`), `ended` and `result`.

A command can use `$ALICE_TOOL_PATH` (the tool's path, command or address), `$ALICE_TOOL`, `$ALICE_EVENT` and
`$ALICE_CWD` (the working folder), written the same way on Windows, macOS and Linux. Put them in double quotes, since a
path can hold spaces. On Windows `%ALICE_TOOL_PATH%` works too.

Write each name as an argument of its own, as in the example. Don't put it inside code, as in
`python -c "open('$ALICE_TOOL_PATH')"`: there a file name can become part of the code. A script can read the variable from
the environment or the event from standard input; both hold the exact value.

On Windows hooks run in `cmd.exe`, and ALICE makes sure that no value runs as a command there:

- A `"` in the value arrives as `'` and a line break as a space. No Windows file name holds them, but a command can.
- When a value can't be passed safely, the hook doesn't run. That happens when it names a variable that exists, such as
  `%PATH%`, when it is longer than about 7000 characters, or when it holds characters like `&` and the name stands inside a
  longer text or after `cmd /c`, `start`, `for` or `set`. A `PreToolUse` hook then stops the tool, since it could not
  check it.
- Inside `bash -c`, `wsl`, `ssh` and `powershell -Command` the `$` names are left to that shell. Give it a script file
  instead: `bash check.sh "$ALICE_TOOL_PATH"`.
- A batch file must not write `%ALICE_TOOL_PATH%` itself. Pass the path to it and use `"%~1"`.

A program's name in the command means the one installed on your computer, also on Windows: a `ruff.bat` in a project you
downloaded doesn't run in place of `ruff`. So write a script of your own project with its folder, as you would on macOS and
Linux. Use single quotes around the command, since `\` has a meaning of its own in double ones:

```toml
[[hooks.PostToolUse]]
matcher = "edit_file|write_file"
command = '.\lint.cmd "$ALICE_TOOL_PATH"'
```

With `lint.cmd` alone the hook doesn't run and its error says what to write instead; a `PreToolUse` hook then stops the
tool. `.\lint.cmd` runs code of whatever project is open. For a script that should be yours in every project, write its full
path.

What a program does after it has started is up to that program. `npx` and `python -m` load things from the project, and so
can a script of yours, or code after `bash -c` or `python -c`, that uses `start`, `Start-Process` or Python's
`shutil.which`: write full paths there.

A `PreToolUse` hook that decides what is allowed should read the event from standard input: that is the exact value, whatever
it holds.

The event comes as JSON on standard input. What `SessionStart` and `UserPromptSubmit` print is added to the chat. With
exit code 0, a `PreToolUse` hook may print JSON as in Claude Code (`updatedInput`, `permissionDecision`,
`additionalContext`).

### Send an event to an address

A hook can send the event to Discord, [ntfy](https://ntfy.sh) or a server of your own, without a script. First turn on
**Send events to web addresses** in Settings → ALICE → Tools (`http_hooks = true` under `[agent]`). It is off by default,
since an event can hold private things.

```toml
[[hooks.TaskEnd]]
type = "http"
url = "${DISCORD_WEBHOOK}"
fields = ["name", "ok"]
format = "discord"
```

- `url` is the address, or a name from `~/.alice/.env`. A webhook address is a secret, so the second is better; Settings
  puts an address you type there by itself. It must be `https`; `http` works only inside your own network.
- Only the name of the event and the `fields` you list are sent. `args.path` sends one argument. Long values are cut, and
  keys and the values in your `.env` file are masked.
- `format` is `json` (the default), `text` for ntfy, or `discord`.

ALICE never waits for such a hook, doesn't read the answer and doesn't follow a redirect to another address. So it can't
block anything. Her own hooks tool can't add one, and when she tries to change the file or the switch in another way, you
are asked.

### When a hook fails

Settings → ALICE → Tools shows the last run of each hook, how long it took, its exit code and its last error.

A hook that breaks is ignored, unless it has `on_failure = "block"`. When it breaks three times in a row, ALICE says so
in the chat, at most once a day. Hooks in a repository you cloned never run.

### When the file has a mistake

ALICE says so, with the line and what is wrong, once in each chat after each change of the file. Settings → ALICE → Tools
and `alice doctor` show it until it is corrected.

- **One hook is written wrong**, such as an unknown event or no command: that hook is off, the others work.
- **The whole file can't be read:** the hooks it had before stay on until ALICE restarts. After a restart no hook in it is
  on, also none that checks what ALICE does. She keeps working, so she can help you correct the file.

Hooks in `config.toml` are read when ALICE starts, so a mistake there is told then.

Until then hooks can't be added or deleted in Settings or by ALICE, since saving would remove what couldn't be read.

## MCP servers

Settings → ALICE → Tools → MCP servers adds one from a form, starts it and shows its tools. Or in `config.toml`:

```toml
[mcp.servers.files]
command = "npx"
args = ["-y", "@modelcontextprotocol/server-filesystem", "C:/Users/you/Projects"]
```

Put a secret in `~/.alice/.env` and name it in the server's environment as `${NAME}`.

A server that runs somewhere else (Notion, Linear, GitHub...) needs only its address. If it has a sign-in page, the form
opens it in your browser; if it wants a key instead, put that in the form. In `config.toml` you sign in afterwards, with
**Sign in** on the same page:

```toml
[mcp.servers.notion]
url = "https://mcp.notion.com/mcp"

[mcp.servers.database]
url = "https://db.example.com/mcp"
headers = { Authorization = "Bearer ${DATABASE_KEY}" }
```

What ALICE asks such a server for leaves your computer. Some servers want your OK before they send or delete something:
their question comes up in the chat, and only your click answers it.

A server may call its own tools harmless. ALICE doesn't take its word for it; if you do, add
`trust_annotations = true`. When a server doesn't start, look at `~/.alice/mcp-<name>.log`.
