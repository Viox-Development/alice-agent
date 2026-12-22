# ALICE Lumière

[![CI](https://github.com/Viox-Development/alice-agent/actions/workflows/ci.yml/badge.svg)](https://github.com/Viox-Development/alice-agent/actions/workflows/ci.yml) [![CodeQL](https://github.com/Viox-Development/alice-agent/actions/workflows/codeql.yml/badge.svg)](https://github.com/Viox-Development/alice-agent/actions/workflows/codeql.yml) [![Coverage](https://img.shields.io/endpoint?url=https://raw.githubusercontent.com/Viox-Development/alice-agent/coverage-badge/coverage.json)](https://github.com/Viox-Development/alice-agent/actions/workflows/ci.yml?query=branch%3Amain) [![License: AGPL v3](https://img.shields.io/badge/License-AGPL_v3-blue.svg)](LICENSE) ![Python](https://img.shields.io/badge/python-3.11%20%7C%203.12%20%7C%203.13-blue) ![Platform](https://img.shields.io/badge/platform-Windows%20%7C%20Linux%20%7C%20macOS-lightgrey) [![PRs welcome](https://img.shields.io/badge/PRs-welcome-brightgreen.svg)](CONTRIBUTING.md)

**An AI agent that works on your computer: she listens, clicks, types, writes code and remembers.**

![ALICE draws a cat in Microsoft Paint](docs/media/alice-paint-cat.gif)

*Real time, in Windows' own Paint. The drawing was planned by a model beforehand; no live model in this clip.*

[**Download for Windows**](https://github.com/Viox-Development/alice-agent/releases/latest/download/ALICE-Setup.exe) ·
[Linux and macOS](#start) · [Guide](docs/guide/README.md) · [Türkçe](docs/README.tr.md)

ALICE Lumière is the app, and ALICE is who you talk to in it: **Artificial Logic and Intelligence Computation Engine**.
You tell her what you want, by typing or by voice, and she does it with your files, your programs, your browser and your
mouse. She works with a subscription you already have (Claude, ChatGPT, Google Antigravity), with free API keys, or with
a model on your own computer. When one model is out of quota, the next one takes over.

## What you can use her for

- **Get things done on your computer.** "Find the PDF I downloaded yesterday and send me a summary." ALICE opens
  programs, clicks, types, uses the browser and works with your files. [ALICE Live](docs/guide/live.md) is a small bar
  for this that stays on top of every window.
- **Talk.** Say "Hey Alice" or hold a key. You can interrupt her, and "stop" stops her. [Voice](docs/guide/voice.md)
- **Write and fix code.** Edits, commands, tests, git and pull requests, with a plan mode and a review council. Big
  jobs run as a [project](docs/guide/projects.md) with several agents. [Coding](docs/guide/coding.md)
- **Leave things running.** "Tell me if the GPU stays above 80°C", "every Sunday night back up D:\Unity". The
  [background core](docs/guide/core.md) watches and works while you do something else.
- **Pick up where you left off.** Her [memory](docs/guide/memory.md) is a folder of plain Markdown notes on your
  computer that you can read, edit and delete.
- **Use her from your phone.** The [Android app](docs/guide/phone.md) shows the same chats and tasks, asks for your
  approval, and can call you.
- **Fly with a wingman.** Spoken warnings, checklists and debriefs for [DCS and War Thunder](docs/guide/sims.md).

She also connects to Gmail, Google Calendar and Drive, GitHub, Spotify, Steam, Discord and
[more](docs/guide/connections.md), and you can add your own services and tools.

## Start

**Windows.** Download
[`ALICE-Setup.exe`](https://github.com/Viox-Development/alice-agent/releases/latest/download/ALICE-Setup.exe) and run it.
It needs no admin rights.

**Linux and macOS.** You need Python 3.11 or newer and Git. Then:

```bash
curl -fsSL https://raw.githubusercontent.com/Viox-Development/alice-agent/main/install.sh | bash
```

On the first start a short setup asks for the language, a model (sign in with a subscription or paste a free key) and
the features you want. After that, write what you need in the box. The app and her voice speak English and Turkish.

If something doesn't work, run `alice doctor`: it tests every part and says what to do. Other ways to install, and what
each system can do: [Install](docs/guide/install.md) and [Platforms](docs/guide/platforms.md).

## You stay in charge

- ALICE asks before dangerous commands, and always before a message goes to another person. You can make her ask about
  everything, or let her only read. [Permissions](docs/guide/permissions.md)
- Press Esc twice and she stops, whatever she is doing. Move the mouse yourself and she lets go of it.
- What she reads on a web page or in a mail is treated as text, not as instructions.
- Your chats, memory and keys are files on your own computer. What you ask, and the screen while she works on it, goes to
  the model service you chose.

## Find your way

| You want to | Go to |
|---|---|
| Learn to use ALICE | [The guide](docs/guide/README.md) · [Türkçe rehber](docs/guide/tr/README.md) |
| Fix a problem | [Troubleshooting](docs/guide/troubleshooting.md) |
| Connect a service or write a plugin | [Connections](docs/CONNECT.md) · [Plugins](docs/PLUGINS.md) |
| Run your own ALICE server | [Server](docs/SERVER.md) |
| Look up a setting or a feature | [Settings](docs/reference/config.md) · [Features](docs/FEATURES.md) |
| Work on ALICE | [Contributing](CONTRIBUTING.md) · [How the code is built](docs/dev/architecture.md) |

## Take part

Ideas go to [Discussions](https://github.com/Viox-Development/alice-agent/discussions/categories/ideas), questions to
[Q&A](https://github.com/Viox-Development/alice-agent/discussions/categories/q-a) and bugs to
[Issues](https://github.com/Viox-Development/alice-agent/issues/new/choose). If you want to write code, start with
[Contributing](CONTRIBUTING.md). Report security problems [privately](SECURITY.md).

If ALICE is useful to you, a ⭐ on GitHub helps other people find it.

## License

[GNU AGPL v3.0](LICENSE). Contributions are accepted under the [Contributor License Agreement](CLA.md).

## Star History

<a href="https://www.star-history.com/?repos=viox-development%2Falice-agent&type=date&legend=top-left">
 <picture>
   <source media="(prefers-color-scheme: dark)" srcset="https://api.star-history.com/chart?repos=viox-development/alice-agent&type=date&theme=dark&legend=top-left" />
   <source media="(prefers-color-scheme: light)" srcset="https://api.star-history.com/chart?repos=viox-development/alice-agent&type=date&legend=top-left" />
   <img alt="Star History Chart" src="https://api.star-history.com/chart?repos=viox-development/alice-agent&type=date&legend=top-left" />
 </picture>
</a>
