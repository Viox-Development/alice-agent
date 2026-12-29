# ALICE Lumière

[![CI](https://github.com/Viox-Development/alice-agent/actions/workflows/ci.yml/badge.svg)](https://github.com/Viox-Development/alice-agent/actions/workflows/ci.yml) [![CodeQL](https://github.com/Viox-Development/alice-agent/actions/workflows/codeql.yml/badge.svg)](https://github.com/Viox-Development/alice-agent/actions/workflows/codeql.yml) [![Coverage](https://img.shields.io/endpoint?url=https://raw.githubusercontent.com/Viox-Development/alice-agent/coverage-badge/coverage.json)](https://github.com/Viox-Development/alice-agent/actions/workflows/ci.yml?query=branch%3Amain) [![License: AGPL v3](https://img.shields.io/badge/License-AGPL_v3-blue.svg)](LICENSE) ![Python](https://img.shields.io/badge/python-3.11%20%7C%203.12%20%7C%203.13-blue) ![Platform](https://img.shields.io/badge/platform-Windows%20%7C%20Linux%20%7C%20macOS-lightgrey) [![PRs welcome](https://img.shields.io/badge/PRs-welcome-brightgreen.svg)](CONTRIBUTING.md)

ALICE is an AI agent that uses your computer for you. You ask by typing or talking, and she opens the programs, clicks,
types and works with your files.

[Download for Windows](https://github.com/Viox-Development/alice-agent/releases/latest/download/ALICE-Setup.exe) · [Linux and macOS](#start) ·
[Guide](docs/guide/README.md) · [Türkçe](docs/README.tr.md)

![ALICE draws a cat in Microsoft Paint](docs/media/alice-paint-cat.gif)

ALICE drawing in Paint, in real time. A model planned the drawing beforehand.

She works with a subscription you already have (Claude, ChatGPT or Google Antigravity), with a free API key, or with a
model on your own computer. When one model is out of quota, the next one takes over.

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/media/focus-dark.png">
  <img alt="The Focus page: jobs waiting for you, jobs in progress and a finished one opened" src="docs/media/focus-light.png">
</picture>

Focus lists what ALICE is working on and what waits for you. The jobs in this picture are examples.

## What you can use her for

- Everyday jobs on the computer, like "find the PDF I downloaded yesterday and send me a summary".
  [ALICE Live](docs/guide/live.md) is a small bar for this that stays on top of every window.
- Talking instead of typing. Say "Hey Alice" or hold a key; you can interrupt her, and "stop" stops her.
  [Voice](docs/guide/voice.md)
- Code: edits, commands, tests, git and pull requests. Bigger jobs run as a [project](docs/guide/projects.md) with
  several agents. [Coding](docs/guide/coding.md)
- Jobs that keep running while you do something else, like "tell me if the GPU stays above 80°C" or "every Sunday night
  back up D:\Unity". [Background core](docs/guide/core.md)
- Picking up where you left off. Her [memory](docs/guide/memory.md) is a folder of Markdown notes on your computer that
  you can read, edit and delete.
- The same chats and tasks on your phone, with the [Android app](docs/guide/phone.md).
- Flying in [DCS and War Thunder](docs/guide/sims.md), with spoken warnings, checklists and a debrief.

She also connects to Gmail, Google Calendar and Drive, GitHub, Spotify, Steam, Discord and
[more](docs/guide/connections.md), and you can add your own services and tools.

ALICE stands for Artificial Logic and Intelligence Computation Engine. Lumière is the name of the app.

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

- ALICE asks before dangerous commands and, unless you give her full access, before a message goes to another person. You
  can make her ask about everything, or let her only read. [Permissions](docs/guide/permissions.md)
- Press Esc twice and everything she is doing on the screen stops; a chat that only writes code goes on until you press its Stop button. Your own mouse stays yours while she works; only in Drive mode may she have to use it, and moving it makes her let go.
- What she reads on a web page or in a mail is treated as text, not as instructions.
- Your chats, memory and keys are files on your own computer. What you ask, and the screen while she works on it, goes to
  the model service you chose. With an ALICE account, its server also keeps your cloud chats, what you tick for sync and the
  answers you report.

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
