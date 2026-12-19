# ALICE guide

The detailed guide, in English. Each page was written from a section of the Turkish guide
([docs/README.tr.md](../README.tr.md)) and checked against the code; where the Turkish text was out of date, the page
describes the current behavior and the Turkish section has a note. The short overview is the
[README](../../README.md).

Every feature in one list, with where it lives in the code, its settings and commands: [FEATURES.md](../FEATURES.md).
Every `config.toml` setting with its default: [reference/config.md](../reference/config.md). How the docs are kept in
step with the code: [CONTRIBUTING.md](../../CONTRIBUTING.md#documentation).

**Getting started**
- Install: the [README](../../README.md#install-windows) (Windows installer, Linux, macOS)
- [API keys and providers](keys.md)
- [Choosing models](models.md)
- [Architecture: the agent, reflex and the router](architecture.md)
- [Automatic updates](updates.md)

**Using ALICE**
- [Desktop app](desktop-app.md)
- [Terminal](terminal.md)
- [Claude Code-style features](features.md): plan mode, hooks, permission rules, skills, subagents, MCP, eval, GitHub
- [Projects: autonomous agent teams](projects.md) and the [review council](council.md)
- [Permission modes and safety](permissions.md)
- [Quick bar](quick-bar.md)
- [Configuration, image support, limitations and development](config.md)

**Always on**
- [Background core](core.md): data, modes, rules, scheduled jobs, KAIROS
- [Memory and projects](memory.md): the memory vault, the Memory page, projects
- [Welcome back, Gmail and protection](assistant.md): `alice doctor`, sandbox, prompt injection protection
- [Voice](voice.md): choosing a voice, talking, live backends, voiceprint

**Connecting things**
- [Connections](connections.md) (writing your own: [docs/CONNECT.md](../CONNECT.md))
- [Feeds](feeds.md): ALICE speaking up when a connection has news
- [App recipes](apps.md): which way (API, web, desktop app) to do which job
- [Plugins](plugins.md) (writing your own: [docs/PLUGINS.md](../PLUGINS.md))
- [Smartwatch and phone](phone.md): the Android app, phone interface, calls, watch
- [Home: computer, Wi-Fi, TV and phone](home.md)
- [DCS and War Thunder](sims.md): flight callouts, checklists, kneeboard, DCS voice commands
- [Small extras](extras.md): notes, morning brief, weekly report, music and volume
- [Anticipation](anticipation.md): getting ready before a game and for the morning, Do Not Disturb in a match
- [On-screen HUD](hud.md): arrows, cards and frames over games, the desktop and the browser
- [Timeline memory](timeline.md): the text you saw on screen, encrypted and searchable
