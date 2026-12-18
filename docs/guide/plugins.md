# Plugins

Written from the "Eklentiler" section of the Turkish guide ([docs/README.tr.md](../README.tr.md)).

Adding a new ability doesn't need changes to the core code: put a Python file in `~/.alice/plugins/`.

```powershell
alice plugins new spotify     # template: ~/.alice/plugins/spotify.py
alice plugins                 # installed plugins, their tools and their errors
```

Plugins are loaded from three places: `*.py` files and package folders (with an `__init__.py`) in
`~/.alice/plugins/`, the files and folders listed in `[plugins] paths` in `~/.alice/config.toml`, and the
`alice.plugins` entry points of installed Python packages. A broken plugin doesn't stop ALICE; its error is listed.
`[plugins] disabled = ["name"]` turns one off, `enabled = false` turns them all off.

Plugin tools stay in their own group and are opened by keywords in your message (the plugin's `keywords`) or with
`load_tools`; a plugin with `always = True` sends its tools with every request, and with `live = True` its group is
open from the start in Gemini Live voice conversations. Details and an example: [docs/PLUGINS.md](../PLUGINS.md).

In the app, **Settings → ALICE → Tools → Plugins** lists the loaded plugins with their tools and errors, creates a
template from a name (**Create a template**) and opens the plugin folder. Changes apply when ALICE restarts.
