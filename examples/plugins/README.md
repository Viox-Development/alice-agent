# Example plugins

Small, complete plugins to read or copy. None of them needs an API key or the network. Each follows
[docs/TOOL-STYLE.md](../../docs/TOOL-STYLE.md): the first sentence says what the tool does, the description says when
to use another tool instead, every parameter has a description with an example, and errors say what to do next.

| plugin | tools | what it shows |
|---|---|---|
| [dice.py](dice.py) | `dice_roll`, `pick_random` | Two tools in one plugin that point to each other; parsing a small text format; limits in the description. |
| [units.py](units.py) | `unit_convert` | A table-driven tool with several required parameters; refusing a request that cannot be answered (currencies). |
| [word_of_the_day/](word_of_the_day/__init__.py) | `word_of_the_day` | A folder plugin that reads a data file (`words.txt`) next to its code; an optional parameter with a default. |

## Try one

Copy a file, or the whole folder for `word_of_the_day`, into your plugin folder and restart ALICE (core, app or
voice):

```
cp examples/plugins/dice.py ~/.alice/plugins/
cp -r examples/plugins/word_of_the_day ~/.alice/plugins/
alice plugins            # lists the loaded plugins and any errors
```

On Windows the folder is `%USERPROFILE%\.alice\plugins\`. Then ask ALICE something like "roll 2d6", "convert 5 miles
to km" or "what's the word of the day?".

To load one without copying it, add its path to the config instead:

```toml
[plugins]
paths = ["/path/to/alice-agent/examples/plugins/units.py"]
```

`tests/test_example_plugins.py` loads each example through the plugin loader and calls its tools.
