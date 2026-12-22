# Contributing to ALICE Lumière

Bug fixes, tests, docs, translations and new tools are all welcome. You need no API key and no GPU, and any of Windows,
Linux and macOS will do.

## Your first pull request

1. Find something to do: an [open issue](https://github.com/Viox-Development/alice-agent/issues), or a problem you ran
   into yourself. **help wanted** and **good first issue** mark the ones that are ready to be picked up.
2. **Say so on the issue before you start**, and we assign it to you. If somebody is already on it, take another one: of
   two pull requests that do the same, we can only merge one. After a week without news an issue is free again.
3. Fork, clone and set up:

   ```bash
   pip install -e ".[dev]"
   python -m pytest -q -n auto
   ```

4. Make the change, with a test that fails without it.
5. Open the pull request and fill in the template. A bot asks you to sign the CLA with one comment, once.

For something big, open an issue first and say what you plan. Issues, pull requests, commit messages and code comments
are in English.

If a coding agent helps you, point it at [AGENTS.md](AGENTS.md).

## Set up

```bash
pip install -e ".[dev]"
pre-commit install                    # ruff and gitleaks on every commit
ruff check alice tests evals examples
pyright                               # type check, for the packages under [tool.pyright]
python -m pytest -q -n auto
```

CI runs the same: lint and types, and the tests on Linux (Python 3.11 and 3.13), Windows and macOS (3.12). macOS has a run
of its own (`ci-macos.yml`): GitHub cancels it when no Mac is free, and that says nothing about the change.

The repository has a [dev container](.devcontainer/devcontainer.json), so **Code → Codespaces → Create codespace** gives
you a ready machine. In VS Code, **Dev Containers: Reopen in Container** does the same.

[How the code is laid out](docs/dev/architecture.md) shows which folder does what.

### With real models

The tests use a fake model. To see how well ALICE does with real ones, run the [agent evals](evals/README.md). They need
API keys and use quota, so CI doesn't run them.

### Screen work

Changes to computer use are measured on a small local app, `tests/fixtures/fixture_app.py`, instead of real programs:

```bash
python -m tests.bench.bench_speed -n 30 --out results.json --trace-dir traces   # offline, scripted model
python -m alice.telemetry.replay traces/six_clocks.jsonl                         # where the time of each step went
python -m tests.bench.bench_accuracy -n 3                                        # real models, needs API keys
```

`bench_speed` fails when a run fails or when the agent says it is done and it isn't. On pull requests that touch computer
use, CI runs `python -m tests.bench.gate` and compares it with `tests/bench/baseline_speed.json`: slower, one more model
call, a false "done" or too much memory fails. If the change is intended, refresh the numbers with
`python -m tests.bench.gate --update-baseline`.

## Before you open the pull request

- It does one thing. Other cleanups go in a pull request of their own.
- `ruff check alice tests evals examples` and the tests of what you touched pass.
- The description says what changed, why, and how you tried it.
- There are no keys, tokens, `.env` files, cookies or personal data in it, also not in tests. Use obviously fake values
  like `sk-test-0000`.
- If people will notice the change, the docs say so too.

## Documentation

| | For whom |
|---|---|
| [README.md](README.md), [docs/README.tr.md](docs/README.tr.md) | someone who sees ALICE for the first time |
| [docs/guide/](docs/guide/README.md) and [docs/guide/tr/](docs/guide/tr/README.md) | people who use ALICE, one page per topic |
| [docs/dev/](docs/README.md#work-on-the-code) | people who work on the code |
| [CONNECT.md](docs/CONNECT.md), [PLUGINS.md](docs/PLUGINS.md), [SERVER.md](docs/SERVER.md) | people who extend or host ALICE |

Each fact has one place, and other pages link to it. Write what ALICE does now, in short sentences and simple words. Name
buttons and pages the way the app shows them.

### What stays in the README

These are fixed parts of both READMEs. A rewrite keeps them, and `tests/test_docs.py` checks it:

- the whole row of badges under the title
- what the name stands for: Artificial Logic and Intelligence Computation Engine
- the line that asks for a ⭐
- the **Star History** section at the very end, with its dark and light picture

### When a feature changes

1. Change its entry in [docs/features.toml](docs/features.toml), or add one. It lists each feature with its code,
   settings, commands and pages.
2. Change its page in `docs/guide/`, and the same page in `docs/guide/tr/`.
3. Run `python scripts/docs_check.py --write`.

[FEATURES.md](docs/FEATURES.md) and [reference/config.md](docs/reference/config.md) are made by that command. Don't edit
them by hand. The comments in `config.md` come from `DEFAULT_CONFIG_TOML` in `alice/config.py`.

The check fails on a broken link, on a setting, command or page that belongs to no feature, and when the two languages of
the guide drift apart. CI runs it too.

### English and Turkish

Every guide page exists in both languages under the same file name. The Turkish page is written to read well in Turkish,
not word for word, but it has the same headings in the same order and the same commands, settings and paths. That is what
the check compares.

You don't write Turkish? Change the English page, bring headings and commands over to the Turkish one, and say so in the
pull request. We do the sentences. `python scripts/docs_check.py --stale` lists the pages whose English text changed after
the Turkish one.

## Security-sensitive areas

ALICE runs commands and holds sign-ins on people's computers. Changes to these parts get a stricter review, so keep them
small:

- `alice/permissions.py`, `alice/sandbox.py`, `alice/sandbox_run.py`, `alice/guard.py`
- `alice/gitsafe.py`, `alice/tools/shell.py`, `alice/tools/github.py`
- `alice/tools/browser_ext.py`, `alice/extension/`, `alice/connect/`
- anything that reads, stores or sends tokens, passwords or cookies

Found a vulnerability? Please don't open an issue. [SECURITY.md](SECURITY.md) says how to report it privately.

## Add a language

The app is written in English and translated from JSON files in `alice/locales/`. A new language needs no code:

1. Copy `alice/locales/tr.json` to `alice/locales/<code>.json`, with the two-letter code of the language (`de`, `es`,
   `fr`), and translate the values. Leave the keys and every `{placeholder}` as they are. A line you leave out shows in
   English.
2. Add it to `alice/locales/languages.toml`:

   ```toml
   [de]
   name = "Deutsch"        # the language's own name, shown in the language picker
   english = "German"      # its English name
   locale = "de-DE"        # for dates and numbers in the app
   voice = "de-DE-KatjaNeural"  # optional: an Edge voice; without one, ALICE speaks English
   ```
3. Run `python -m pytest tests/test_i18n.py tests/test_i18n_languages.py -q`.

It then shows up in Settings → General and in the setup.

## License and CLA

ALICE is under the [GNU Affero General Public License v3.0](LICENSE). Before your first pull request is merged, you sign
the [Contributor License Agreement](CLA.md) with one comment. You keep the copyright to your work; the agreement lets the
maintainer manage the project's license.
