# Settings and files

English · [Türkçe](tr/config.md)

Almost everything can be changed in the app's [Settings](desktop-app.md#settings). They are stored in one text file,
`config.toml`, which you can also edit yourself. [The settings reference](../reference/config.md) lists every line with
its default.

## Change a setting

In a terminal:

```bash
alice config list voice                     # one section
alice config get agent.permission_mode
alice config set core.interval 30
```

Or open the file, change it and save it. Most changes count at once. The voice, the on-screen layer, the quick bar and
the timeline read theirs when the background core starts: restart it on Settings → System → Core.

If the file has a typo, ALICE starts with the default settings and says what is wrong with it. `alice init --force`
writes a new file with the defaults.

## Where things are

All of it is in `~/.alice`, which on Windows is `C:\Users\<you>\.alice`. To use another folder, set the environment
variable `ALICE_HOME`.

| | |
|---|---|
| `config.toml` | settings |
| `.env` | keys |
| `instructions.md`, `personality.md` | [what she should know, how she talks](customize.md#instructions) |
| `sessions/` | chats, and the pictures you pasted or took (`<id>.pictures`, up to 40 MB a chat; deleted with the chat) |
| `kasa/` | [memory](memory.md) |
| `projects/` | [projects](projects.md) |
| `commands/`, `skills/`, `agents/`, `plugins/` | [your additions](customize.md) |
| `attachments/`, `tmp/` | files you attached, files she needed; cleaned up by age |
| `*.log`, `logs/` | [logs](troubleshooting.md#logs) |

To back ALICE up, copy the folder. It holds your keys, so keep the copy safe.

## Settings people ask for

```toml
[agent]
default_permission_mode = ""   # what new chats start with: ask | auto | yolo
compact_at_tokens = "auto"     # when a long chat is summarized; or a number of tokens
max_steps = 80                 # steps before she stops and asks to go on
turn_token_budget = 0          # tokens one request may use; 0 = no limit

[ui]
language = "en"                # en | tr

[thinking]
default = "low"                # off | auto | on | low | medium | high | xhigh | max
```

`[thinking]` also takes one line per role, for example `fast = "off"`. For models and roles, see
[Choose models](models.md).

## Add a provider by hand

Any service with an OpenAI-style API can be a provider:

```toml
[providers.my-server]
base_url = "http://192.168.1.20:8000/v1"
api_key_env = "MY_SERVER_API_KEY"
max_input_tokens = 32000
```

[The app does the same](keys.md#your-own-server) and finds out more by itself.

If ALICE is wrong about one model, correct her in a table of its own:

```toml
[models."my-server:some-model"]
context = 128000
tools = true
vision = false
thinking_style = "none"
```

## Without pictures

If the main model can't see pictures, ALICE has another model describe the screen and passes on the description. That is
the `vision` role in `[roles]`. Old screenshots leave the chat by themselves; `[agent] keep_images` says how many stay.
