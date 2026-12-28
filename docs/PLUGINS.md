# Write a plugin

A plugin gives ALICE new tools. One Python file is enough. To install, turn off or remove plugins, see
[Plugins](guide/plugins.md); for a plain web API you may not need code at all, see [Connect a service](CONNECT.md).

```bash
alice plugins new spotify     # writes a template: ~/.alice/plugins/spotify.py
alice plugins                 # lists plugins and their errors
```

Edit the file and restart ALICE. [examples/plugins/](../examples/plugins/README.md) has complete ones to copy.

A plugin runs with your rights, like any program. Install only those you trust.

## The file

```python
from alice.plugins import Plugin
from alice.tools.base import NETWORK, Tool, ToolContext, ToolError, ToolResult, obj


class SpotifyPlay(Tool):
    name = "spotify_play"                       # unique across all tools
    description = ("Searches for and plays a song, album or playlist in the Spotify desktop app. "
                   "Use the media tool for pause/resume and volume.")  # the model reads this to decide when to call it
    parameters = obj({"query": {"type": "string", "description": "Song or artist, e.g. 'Coldplay Yellow'."}},
                     ["query"])
    risk = NETWORK                              # permission system: READ, WRITE, EXEC, COMPUTER, NETWORK, SEND, DANGER

    def run(self, ctx: ToolContext, query: str) -> ToolResult:
        if not query:
            raise ToolError("song name is empty")  # returns a meaningful error to the model
        ...
        return ToolResult(f"playing: {query}")


PLUGIN = Plugin(
    name="spotify",                             # also the group name: load_tools(["spotify"])
    tools=[SpotifyPlay()],
    description="Spotify play, pause",          # shown in the load_tools list
    keywords=r"spotify|şarkı çal",              # if a message matches this, the group opens by itself
    live=True,                                  # on from the start in voice (Gemini Live) conversations
    cleanup=None,                               # called when the session closes: cleanup(ctx)
)
```

`Plugin` fields:

| field | meaning |
|---|---|
| `name` | Lowercase letters, digits, `-`, `_`; starts with a letter, at most 40 characters. It is the group name. |
| `tools` | `Tool` objects. |
| `description`, `keywords` | By default tools sit in a group and are sent to the model only when needed; this keeps requests small and the model focused. |
| `always` | `True`: the tools are sent with every request (no group). For a few, frequently used tools. |
| `live` | Open the group from the start in voice conversations. |
| `cleanup` | Closing open connections/processes. |
| `version` | Informational. |

## Describe the tool well

The model chooses by the name and the descriptions alone, so they matter more than the code.

- The first sentence says what the tool does.
- Then say when to use it and when not to, and name the tool to use instead.
- Every parameter has a `description` with its unit, its default and a short example. For an `enum`, say what each value
  does.
- Stay under 1000 characters. Gemini Live cuts the rest off.
- An error says what was wrong and what to do: `"element not found; refresh with browser action=snapshot"`.

Give every tool a `risk`. One without it is treated as a program that runs (`EXEC`), and what it returns as outside content:
ALICE then asks more often than your tool needs.

A missing parameter or a wrong enum value goes back to the model before your code runs.
[Tool style](TOOL-STYLE.md) has the rules for the built-in tools.

## While it runs

Use `ctx.state` (a dict) for state shared between tools, `ctx.config.data` for settings, and `ctx.emit("...")` for
short messages to the user. Long loops should check `ctx.cancelled()`.

A module defines `PLUGIN` for a single plugin, `PLUGINS = [...]` for several, or a `register()` that returns them.

## Where plugins are loaded from

1. `~/.alice/plugins/*.py` and `~/.alice/plugins/<folder>/__init__.py` (names starting with `_` or `.` are skipped),
2. `[plugins] paths = ["C:/path/plugin.py"]` in the config,
3. pip packages: `[project.entry-points."alice.plugins"] spotify = "package.module"` in `pyproject.toml`.

## Turning plugins off, and errors

```toml
[plugins]
enabled = true        # false: no plugin is loaded
disabled = ["spotify"]
```

A broken plugin does not stop ALICE: it is skipped, and its error shows up in the `alice plugins` output and in the
startup messages. A plugin whose name clashes with a built-in tool or group is skipped too.

## Tools ALICE writes herself

When ALICE has no tool for a job, she can write one with `make_tool` ([alice/selftools.py](../alice/selftools.py)).

1. She writes the plugin, a test and a **manifest**: which addresses, folders and programs the tool will use. Code that
   uses anything else is refused, and so are `eval`, `exec`, `compile`, `__import__`, `ctypes`, `winreg`, `importlib`,
   `marshal` and `pickle`.
2. The test runs in a sandbox with a time limit. On Windows it can write only to a temporary folder.
3. She says what the tool does and what it will reach, and always asks. Without your yes, no file is saved.
4. The tool goes to `~/.alice/plugins/<name>.py` and works in the same chat.

`~/.alice/selftools.json` keeps when and why each was written, how often it ran and its last error. A tool that fails
three times turns itself off. One with `asks_each_time` in its manifest asks on every use. A removed tool moves to
`~/.alice/plugins/_kaldirilan/`.

The manifest is checked by reading the code. While the tool runs, the operating system doesn't enforce it.
