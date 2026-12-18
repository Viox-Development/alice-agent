# Configuration and development

Written from the "Config", "Görsel desteği nasıl çalışıyor", "Bilinen sınırlar" and "Geliştirme" sections of the
Turkish guide ([docs/README.tr.md](../README.tr.md)) and checked against `alice/config.py`, `alice/prompts.py` and
`alice/agent.py`. Several details there are out of date (compaction at 80%, notes in `memory.md`, no UI Automation on
Linux); this page describes the current behavior.

## config.toml

`~/.alice/config.toml` (`%USERPROFILE%\.alice\config.toml` on Windows). All of ALICE's files (config, `.env`,
sessions, memory, projects) live in this folder; set the `ALICE_HOME` environment variable to use another place.
`alice init --force` rewrites the files with the defaults. The important parts:

```toml
[agent]
permission_mode = "auto"      # ask | auto | yolo (terminal and voice)
default_permission_mode = ""  # new chats in the app: ask | auto | yolo; empty = last picked in the app, else the above
compact_at_tokens = "auto"   # "auto": summarize at 60% of the model's context window; or a number of tokens
keep_images = 2              # screenshots kept in the history
browser_headless = false

[roles]
# "auto": free models from the providers you have keys for, measured and ranked (alice models)
brain = ["auto", "ollama:qwen3:8b"]
voice = ["auto", "ollama:qwen3:8b"]
fast  = ["auto", "ollama:qwen3:8b"]
vision = ["auto", "gemini:gemini-flash-lite-latest"]

[thinking]
default = "low"              # thinking off | auto | on, effort low | medium | high | xhigh | max,
fast = "off"                 # or both joined with "+" ("on+high"); "default" leaves it to the model
voice = "off"

[decider]
chain = ["jev", "jev-openrouter", "llm:fast"]
min_confidence = 0.55        # reflex decisions below this go to the brain

[models."groq:openai/gpt-oss-20b"]
extra = { reasoning_effort = "low" }   # extra parameters added to the request
```

ALICE finds out how each model's thinking is set by itself: from the provider's model list, from a model table that
ships with ALICE (built from LiteLLM's, `scripts/update_model_caps.py`), from a few tiny test requests to a server on
this machine, one you added, or a model you picked, and from the answers (a model that answers with reasoning is
offered the switch; a setting the server rejects with a 400 is not sent to it again, also after a restart). When it gets
a model wrong, say it in the same table (in the app, **Set by hand** in the Thinking menu writes it for you, and
**Detect again** asks the model again; see [keys.md](keys.md)); this wins over everything it detected:

```toml
[models."my-server:deepseek-reasoner"]
thinking_style = "thinking_type"   # effort_none, effort_low, template_toggle, thinking_type, anthropic, llamacpp,
                                   # openrouter, groq_qwen, or "none" for no thinking setting
thinking_efforts = ["low", "high"] # the effort values it takes
thinking_off = true                # thinking can be switched off
context = 128000                   # its context window in tokens
tools = false                      # it can't take tools
vision = true                      # it reads pictures (false: never send it any)
```

The context window comes from the same places: the provider's model list first, then ALICE's own table of well known
models, then the model table, then the provider's `max_input_tokens`. Vision is taken from the provider's list or
`vision_models`, never from the model table alone, since a server can run a text-only build of a model. The Settings
row of a server you added shows the window its models get.

To add a new OpenAI-compatible provider, write `base_url`, `api_key_env`, `vision_models` and `max_input_tokens` under
`[providers.<name>]`; optionally `models` (a fixed list instead of the server's `/models`), `auto = false` (never in the
automatic order, only when picked by hand) and `first_data_timeout` (seconds to wait for a slow local model's first
answer). Keys and servers can also be added from Settings → Connections → Model keys and accounts in the app
([keys.md](keys.md)), which writes the same table.

Most everyday settings are also in the app's Settings window, which writes them to this file. The running core picks
up a change to KAIROS, notifications, Gmail notifications, desktop notifications and quiet hours, the welcome back
message, anticipation, the night review, the morning summary, thinking and effort per role, and the background tasks'
permission mode on its next tick (a file that no longer parses is left alone until it does). The voice, the HUD, the quick bar and the screen text timeline read their
settings when the core starts: restart the core after changing them (Settings → System → Core).

## Instructions and notes

- An `ALICE.md` (or `CLAUDE.md` / `AGENTS.md`) in the project folder is read as that project's instructions;
  `~/.alice/ALICE.md` is read in every session. `/init` creates one for the current project.
- `~/.alice/instructions.md` holds your own standing instructions (who you are, global preferences) and
  `~/.alice/personality.md` ALICE's personality (how it talks to you); both are read in every session.
- ALICE's memory is the beyin vault in `~/.alice/kasa` (Markdown notes, tasks and receipts), used through the `memory`
  tool and shown on the app's Memory page; see [memory.md](memory.md).

## How image support works

When a screenshot is taken and the brain model in use supports images, the image goes to it directly. If it doesn't,
the model in the `vision` role is asked to describe the screen (what is on it, where the buttons are) and the brain
sees the text. This way strong coding models without image support can still work with the screen. Old screenshots are
dropped from the context automatically (`keep_images`).

## Known limitations

- Games (DCS, War Thunder) are invisible to UI Automation; there the `computer` tool uses screenshots and key presses,
  which is slower than reflex.
- Free models are not at Claude/GPT level at tool calling. The router sends broken JSON back to the model, which
  usually fixes it on the second try, but long and complex jobs go better on the stronger models.
- Jev's API is in early access; if field names change, `JevEngine._parse` in `alice/decider.py` is tolerant but may
  need an update. If Jev fails, ALICE falls back to an LLM automatically.
- UI elements by ID use UI Automation on Windows, AT-SPI on Linux and the Accessibility API on macOS (ALICE needs the
  Accessibility permission there). See the platform table in the [README](../../README.md#platform-support).

## Development

```bash
pip install -e ".[dev]"
ruff check alice tests evals examples
pyright                       # optional type check, as CI (pip install "pyright==1.1.414")
python -m pytest -q -n auto
```

The tests use fake providers to cover router fallbacks, the agent loop (tool calls, permission denials, image routing,
context compaction, interruption repair, subagents), the Jev request/answer format and the reflex loop. CI runs them
on Ubuntu, Windows and macOS. See [CONTRIBUTING.md](../../CONTRIBUTING.md).
