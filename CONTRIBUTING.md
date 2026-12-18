# Contributing to ALICE

Thanks for your interest in ALICE! Bug fixes, tests, documentation, and new tools are all welcome. If you enjoy
working on it, starring the repository helps other contributors find the project.

## Your first pull request in a few steps

1. Pick an issue labeled [good first issue](https://github.com/Viox-Development/alice-agent/issues?q=is%3Aissue+is%3Aopen+label%3A%22good+first+issue%22)
   that nobody has claimed yet, and **comment that you're on it before you start**. Each one names the files, what
   to change and when it's done.
2. Fork, clone and set up (any of Windows, Linux or macOS; no API key needed for the tests):
   `pip install -e ".[dev]"`, then `python -m pytest -q -n auto` should pass.
3. Make the change with a test, run `ruff check alice tests evals examples` and the related tests.
4. Open the pull request with the template filled in. A bot asks you to sign the CLA with one comment (once, ever).

Working with an AI coding agent? Point it at [AGENTS.md](AGENTS.md): setup, checks and the rules CI enforces.

**Open in a dev container or Codespaces.** The repository has a [dev container](.devcontainer/devcontainer.json)
(Python 3.12, the dev dependencies, ripgrep, and the Python and Ruff extensions). On the repository page choose
**Code → Codespaces → Create codespace**, or in VS Code with the Dev Containers extension run **Dev Containers: Reopen
in Container**. Once it has been created, `ruff check alice tests evals examples` and `python -m pytest -q -n auto` work
straight away.
It needs no GPU, microphone or API key; the tests that need a display or audio skip, as they do in CI.

## Before you start

- Look for issues labeled **good first issue** or **help wanted**.
- **Claim the issue first.** Comment on it ("I'll take this", or which part you take if it is split), and we'll
  assign it to you. Before you claim one, check that it isn't assigned to someone and that nobody has commented
  that they're on it. If two pull requests do the same work, we can only merge one, and the other person's time is
  lost. A claim with no pull request or update after a week is free to take again.
- For larger changes, open an issue first and describe what you plan to do. This avoids work that cannot be merged.
- Please write issues, pull requests, commit messages, and new code comments in English.

## License and CLA

ALICE is licensed under the [GNU Affero General Public License v3.0](LICENSE).

Before your first pull request can be merged, you need to sign the
[Contributor License Agreement](CLA.md). You keep the copyright to your work; the agreement lets the maintainer
manage the project's license over time. The CLA check on your pull request explains how to sign with a single
comment. You only sign once.

## Development setup

```bash
pip install -e ".[dev]"
pre-commit install                    # ruff and gitleaks on every commit
ruff check alice tests evals examples
pyright                               # type check (`pip install "pyright==1.1.414"`, as CI): packages under [tool.pyright]
python -m pytest -q -n auto
```

CI runs the same lint, the type check and the tests: the tests on Windows and macOS with Python 3.12 and on Linux
with Python 3.11 and 3.13.

The tests use a fake model. To see how well ALICE actually solves tasks with real models, and whether the review
council helps, run the agent evals: `python -m evals --models <provider:model,...>`. They need API keys, use model
quota and are not part of CI. See [evals/README.md](evals/README.md).

## Pull request checklist

- The change is focused on one thing. Unrelated cleanups go in a separate pull request.
- New behavior and bug fixes come with a test that fails without the change.
- `ruff check alice tests evals examples` and the related tests pass locally.
- The pull request description says what changed, why, and how you tested it.
- No secrets: never commit API keys, tokens, `.env` files, cookies, or personal data, not even in tests. Use
  obviously fake values such as `sk-test-0000`.

## Security-sensitive areas

Changes to these parts get a stricter review, because ALICE runs commands and handles credentials on the user's
computer:

- `alice/permissions.py`, `alice/sandbox.py`, `alice/sandbox_run.py`, `alice/guard.py`
- `alice/gitsafe.py`, `alice/tools/shell.py`, `alice/tools/github.py`
- `alice/tools/browser_ext.py`, `alice/extension/`, `alice/connect/`
- anything that reads, stores, or sends tokens, passwords, or cookies

If you find a security vulnerability, please do **not** open a public issue. Report it privately through
GitHub's "Report a vulnerability" button on the Security tab.

## Add a language

The app, the CLI and ALICE's messages are written in English and translated from JSON files in `alice/locales/`.
A new interface language needs no code change:

1. Copy `alice/locales/tr.json` to `alice/locales/<code>.json`, where `<code>` is the two-letter ISO 639-1 code
   (`de`, `es`, `fr`), and translate the values. Keep the keys (the English text) as they are, and keep every
   `{placeholder}` with the same name. A line you leave out is shown in English.
2. Add an entry for it to `alice/locales/languages.toml`:

   ```toml
   [de]
   name = "Deutsch"        # the language's own name, shown in the language picker
   english = "German"      # its English name
   locale = "de-DE"        # for dates and numbers in the app
   voice = "de-DE-KatjaNeural"  # optional: an Edge voice; without one, ALICE speaks English
   ```
3. Run `python -m pytest tests/test_i18n.py tests/test_i18n_languages.py -q`.

The language then shows up in Settings → General (Language) and in the setup wizard; the wizard's texts are
translated from the same file.
