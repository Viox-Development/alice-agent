# ALICE Lumière docs

| | |
|---|---|
| **[Guide](guide/README.md)** | How to install and use ALICE, one page per topic |
| **[Rehber](guide/tr/README.md)** | The same guide in Turkish |

## Look something up

- [Features](FEATURES.md): every feature, with its code, settings and page
- [Settings](reference/config.md): every line of `config.toml` with its default
- [Roadmap](ROADMAP.md): what is still open, and what ALICE will not do

## Extend ALICE

- [Connect a service](CONNECT.md): describe a web API in a TOML file and ALICE can use it
- [Write a plugin](PLUGINS.md): add a tool with one Python file ([examples](../examples/plugins/README.md))
- [Run a server](SERVER.md): accounts and cloud chats on your own Linux machine

## Work on the code

Start with [CONTRIBUTING.md](../CONTRIBUTING.md).

- [Architecture](dev/architecture.md): the agent, the router, the decision engine, the processes
- [Computer use](dev/computer-use.md): the screen loop, the modes and their guards
- [Live](dev/live.md): the bar, the live model and the timing log
- [Phone app](dev/phone-app.md): the bundled interface, the API, releases and signing
- [Jev](dev/jev.md): how the decision model is wired in, and where the ideas came from
- [Design language](DESIGN.md), [tool style](TOOL-STYLE.md), [voice log](VOICE-LOG.md),
  [game learning](GAME-LEARNING.md)
