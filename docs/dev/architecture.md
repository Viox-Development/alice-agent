# Architecture

For people who work on the code. What a user should know is in [How ALICE works](../guide/architecture.md).

```
                 ┌──────────────────────── ALICE ────────────────────────┐
  you ─► app ───►│ Agent (alice/agent.py)                                 │
     terminal    │   brain model ⇄ tools (files, shell, web, browser,     │
        voice    │                 screen, git, subagents)                │
        phone    │        │                                               │
                 │        └─► reflex tool ──► screen agent                │
                 │              observe → item list → Decider → act       │
                 │                                   │                    │
                 │                    Jev ──(if not)──► fast model (JSON) │
                 │                                                        │
                 │ Router: a chain of provider:model per role, with       │
                 │ fallback                                               │
                 └────────────────────────────────────────────────────────┘
```

## Where things are

| Part | Code | Page |
|---|---|---|
| Agent loop, prompts, sessions | `alice/agent.py`, `alice/prompts.py`, `alice/session.py` | this one |
| Tools | `alice/tools/` | [Tool style](../TOOL-STYLE.md) |
| Models and providers | `alice/providers/`, `alice/decider.py` | [below](#the-router) |
| Screen work | `alice/reflex/`, `alice/modes/`, `alice/safety/` | [Computer use](computer-use.md) |
| Background core | `alice/core/` | [below](#processes) |
| App window and phone interface | `alice/app/`, `alice/app/static/` | [Design language](../DESIGN.md), [Phone app](phone-app.md) |
| Voice | `alice/voice/` | [Live](live.md), [Voice log](../VOICE-LOG.md) |
| On-screen layer | `alice/hud/` | [guide page](../guide/hud.md) |
| Projects, council, workflows | `alice/team.py`, `alice/council.py`, `alice/workflow/` | [Projects](../guide/projects.md) |
| Tasks, Focus, the day | `alice/work.py`, `alice/day.py`, `alice/kairos.py`, `alice/standing.py` | [below](#a-turn) |
| Memory | `alice/kasa.py`, `alice/kasa_care.py`, `alice/beyin/` | [beyin](../../alice/beyin/README.md) |
| Connections | `alice/connect/` | [Connect a service](../CONNECT.md) |
| Account, sync, server | `alice/account/`, `alice/sync/`, `alice/cloud.py`, `alice/workspace.py` | [Server](../SERVER.md) |
| Settings | `alice/config.py` (`DEFAULT_CONFIG_TOML`) | [reference](../reference/config.md) |
| Translations | `alice/i18n.py`, `alice/locales/` | [Contributing](../../CONTRIBUTING.md#add-a-language) |

Every feature with its code, settings and commands is in [Features](../FEATURES.md).

## Processes

- **The core** (`alice core run`) is one long-running process. It has the rules, scheduled tasks, voice, the quick bar
  and, by default, the app's server. It writes its address to `~/.alice/app.json`.
- **The window** (`alice app`) only shows a page of that server, so it opens at once and a core restart moves it to the
  new address. With `--standalone` or `[app] in_core = false` the app runs its own server instead.
- **The HUD** is a separate small process that takes short messages over local UDP. Nothing waits for it.
- **The terminal** (`alice`) runs its own agent.
- **Helpers**: the subscription proxy (CLIProxyAPI), MCP servers and the browser bridge are children of the process that
  started them.

The server listens on `127.0.0.1` with a token that changes at each start. The phone has a port of its own
([Phone app](phone-app.md)). Any program of the user can read a command line, so the token never stands on one: a
browser window gets an address with a one-time code (`alice/app/once.py`), the Live bar's process reads its address from
a pipe, and the files that hold it are hidden from sandboxed commands (`write_private` in `alice/keyfile.py`,
`SECRET_NAMES` in `alice/sandbox.py`). ALICE's own browsers have no debugging port: the core holds their pipe, and what
uses them connects to it with a key (`alice/app/cdp_pipe.py`). What a model writes is cleaned with DOMPurify before it is shown.

## A turn

1. The message, project instructions, memory context and conversation go to the first usable model of the role.
   The system prompt has one block that differs by where the chat stands (`prompts.PLACES`: the main chat, a scene, a session, a
   task), and `groups.PLACE_TOOLS` gives each its own tools. Pasted text is marked for the model, never in the chat.
2. It answers, or asks for tools. Reads that don't depend on each other run at the same time.
3. Every call goes through `alice/permissions.py`: mode, rules, risk class (`READ`, `WRITE`, `EXEC`, `COMPUTER`,
   `NETWORK`, `SEND`, `DANGER`) and whether the turn read outside content (`alice/guard.py`).
4. The result goes back. Output over `[agent] tool_output_chars` is written to disk, and the model gets its beginning,
   its end and the path (`alice/tool_results.py`). `read_file` is the exception: it ends at the last whole line that
   fits and says where to go on, and a file may be replaced only once all of it was read (`mark_read` in
   `alice/tools/files.py`).
5. When the conversation passes `[agent] compact_at_tokens`, the old part is summarized. Every request of the user is carried
   over word for word, up to a limit.
6. At the end, `verify_claims` lets a fast model check that a stated result is backed by a tool result, and
   `finish_nudges` sends an agent on that stopped in the middle.

Most tools are in groups that open by keyword or through `load_tools`; the core set and `[agent] preload_tools` are
always there.

## The router

`alice/providers/router.py` keeps an ordered list of `provider:model` for each role (`brain`, `fast`, `voice`,
`vision`) and sends a request to the first one that is usable. Errors are handled by kind:

| Error | What happens |
|---|---|
| Rate limit | the model rests for as long as the server says, and the next one is asked |
| Daily quota | it rests until the quota resets, also across restarts |
| Wrong key | the provider is skipped for the session |
| Request too large | the model is skipped for this request |
| Tools refused | the request is sent again without tools |
| Timeout, server or network error | a short rest that grows when it repeats |

With several keys for one provider, only the key rests (`alice/providers/keypool.py`). How `auto` becomes a list is on
[Choose models](../guide/models.md).

A model picked by hand is used alone, unless `[agent] pinned_fallback = true`.

## The decision engine

`alice/decider.py` answers typed questions (one of these, yes or no, a number, a box on the screen) for the screen
agent, feeds, rules and routing. `[decider] chain` is tried in order:

1. `jev`: TypeSafe's API with `TYPESAFE_API_KEY`
2. `jev-openrouter`: the same model through OpenRouter; without credit it is skipped for an hour
3. `llm:fast`: the same question as JSON to the models of the `fast` role

Why it is built this way is in [Jev](jev.md).

## Tests

The suite uses fake providers and needs no key, network, screen or microphone. How to run it, and the benchmark for
screen work, is in [Contributing](../../CONTRIBUTING.md). Real models are measured with [evals](../../evals/README.md).
