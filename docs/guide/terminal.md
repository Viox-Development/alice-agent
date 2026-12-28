# Terminal

English · [Türkçe](tr/terminal.md)

Everything ALICE does in the app she also does in a shell.

```bash
alice                                         # start a chat
alice "find the jump bug in PlayerController"  # start with a request
alice -p "what is using the most memory?"     # answer once and exit
alice --resume                                # go on with the last chat
alice --mode plan --cwd ~/projects/game       # only read, in this folder
```

`alice --help` lists every command and option, and `alice <command> --help` explains one.

## In scripts

`-p` prints the answer and exits. It also reads from another program:

```bash
git diff | alice -p "write a commit message"
alice -p "summarize the last commits" --output-format json
```

`json` prints one object at the end, `stream-json` one line for every step. What needs an approval is refused, because
nobody is there to ask; `--yolo` allows everything.

## Commands in a chat

These work in the terminal and in the app.

| Command | |
|---|---|
| `/help` | all commands |
| `/plan`, `/mode` | permission mode; Shift+Tab goes through them |
| `/model` | which models are in use, or pick one: `/model brain groq:openai/gpt-oss-120b`; `/model brain reset` goes back |
| `/think` | how much she thinks: `off`, `low`, `medium`, `high`, `xhigh`, `max` |
| `/rewind` | go back to before a message, with the files |
| `/compact`, `/clear` | shorten the conversation, start over |
| `/sessions`, `/resume` | earlier chats |
| `/writing-style` | let ALICE learn [how you write](customize.md#skills) |
| `/deep-research` | [research a question](coding.md#deep-research) with many agents |
| `/review`, `/security-review`, `/simplify`, `/verify` | [review, clean up or try out](coding.md#reviews) the changes |
| `/kurul` | ask the [review council](council.md) |
| `/init` | write an `ALICE.md` for this project |
| `/usage`, `/context`, `/status`, `/diff`, `/recap` | what was used, how full the context is, where you are, what changed, a summary |
| `/memory`, `/mcp`, `/tools` | what she remembers, MCP servers, tools |
| `/copy`, `/export`, `/rename` | copy the answer, save the chat, name it |
| `/cwd` | change the folder |
| `/doctor`, `/config`, `/update` | check the setup, find the settings file, update |
| `/free` | give back memory [before a game](core.md#before-a-game) |
| `/exit` | quit; `exit` and `quit` do the same |

`/btw`, `/permissions`, `/tasks` and `/theme` are only in the app. You can [add your own](customize.md#commands).

The first screen shows your last chats and the state of the folder, and says so when no model can answer. The light
(`✦`) twinkles while she works, is gold when she waits for you and red after an error.

Type `/` and the matching commands are listed under the input: Tab or the arrow keys pick one, Enter runs it. The line
below shows the permission mode, the model, how full the context is and the folder.

`@path/to/file` in a message adds that file. Alt+Enter or Ctrl+J starts a new line. Ctrl+C stops the job.

When she asks for approval, `a` allows that tool for this chat and `p` for this project.

## Other commands

| Command | |
|---|---|
| `alice app`, `alice shortcut` | the app window, its icons |
| `alice doctor` | check keys, models and parts |
| `alice models` | the models in the order she uses them |
| `alice config get`, `set`, `list` | read and change settings |
| `alice core`, `alice rules`, `alice tasks` | [the background core](core.md) |
| `alice voice` | [voice](voice.md) |
| `alice connect`, `alice setup google`, `alice feeds` | [connections](connections.md) and [feeds](feeds.md) |
| `alice phone`, `alice relay`, `alice watch` | [the phone and the watch](phone.md) |
| `alice notes`, `alice brief`, `alice report` | [notes, brief, report](extras.md) |
| `alice log` | what she sent to other people |
| `alice reflex "press Save" --target desktop --title Notepad` | one job on the screen; add `--dry-run` to only see the steps |

## Completion

So that Tab completes `alice` commands, add one of these to your shell's start file:

```bash
eval "$(alice completion bash)"                               # ~/.bashrc
source <(alice completion zsh)                                # ~/.zshrc, after compinit
alice completion fish | source                                # ~/.config/fish/config.fish
alice completion powershell | Out-String | Invoke-Expression  # $PROFILE
```
