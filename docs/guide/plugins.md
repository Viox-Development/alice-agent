# Plugins

English · [Türkçe](tr/plugins.md)

A plugin gives ALICE a new tool. It is one Python file.

Put it in `~/.alice/plugins/` and restart ALICE. Settings → ALICE → Tools → Plugins shows it with its tools, or says what
is wrong with it. `alice plugins` shows the same in a terminal.

A plugin is a program that runs with your rights. Only use one you trust.

To turn one off, or all of them:

```toml
[plugins]
disabled = ["spotify"]
# enabled = false
```

`paths` in the same section adds files or folders from other places.

## Write one

**Create a template** on the same page, or `alice plugins new <name>`, gives you a working start.
[Write a plugin](../PLUGINS.md) explains the rest, and there are [examples](../../examples/plugins/README.md).

## Tools ALICE writes herself

When she has no tool for a job, ALICE can write one. She tells you what it does and which addresses, folders and programs
it uses, tests it in a sandbox, and asks you. Without your approval nothing is added.

"Which tools did you write yourself?" lists them. A tool that fails three times switches itself off. One that sends
messages, spends money or deletes things asks again each time.
