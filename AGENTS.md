# Notes for AI coding agents

This file is for coding agents (Claude Code, Codex, Copilot, Cursor, Devin, OpenHands, ...) working on ALICE. People
can read [CONTRIBUTING.md](CONTRIBUTING.md); everything here applies to them too.

## Pick a task

- Issues labeled **good first issue** and **help wanted** are written to be picked up as they are: each names the
  files, what to change and what "done" means. If there are none, take another open issue, or fix something you can
  show is broken.
- **Claim the issue before you write any code.** Read its assignees and comments first: if it is assigned, or
  someone has commented that they're working on it, pick another issue. Otherwise comment that you're taking it (or
  which part) and wait to be assigned. A pull request for an issue someone else claimed is closed as a duplicate,
  however good it is. A claim with no pull request or update after a week is free to take again.
- One issue per pull request. Anything you notice on the way goes in a new issue, not in the same pull request.

## Set up and check

Python 3.11+. Linux, macOS and Windows all work for development; nothing needs a GPU, an API key or the network.

```bash
pip install -e ".[dev]" pytest-cov
ruff check alice tests evals examples         # lint (CI fails on any finding)
pyright                                       # type check (alice/core only, see [tool.pyright])
python -m pytest -q -n auto                   # the whole suite, ~2 minutes in parallel
python -m pytest tests/test_router.py -q      # or the tests for the part you changed
```

Coverage of one module: `python -m pytest tests/test_x.py --cov=alice.x --cov-report=term-missing`.

## Rules the tests and CI enforce

- **Tests never touch the real machine.** `tests/conftest.py` points `ALICE_HOME` and the temp folder to one that is
  removed after the run, fails a test that opens a browser or another program, and blocks project scans. Use `tmp_path`
  and `monkeypatch`; fake network calls, subprocesses, models (`FakeProvider`, `make_config` in `conftest.py`) and OS
  APIs. A test must pass offline on all three platforms.
- **User-facing text is translated.** Write it in English wrapped in `_()` (`from alice.i18n import _`), and add the
  Turkish translation to `alice/locales/tr.json` with the same `{placeholders}`. Keep the file's key order sorted and
  its format (`json.dumps(..., ensure_ascii=False, indent=1)`), or the diff touches every line.
  `tests/test_i18n.py` checks this, also for strings in `alice/app/static/*.js`.
- **Model-facing text** (prompts, tool descriptions, tool results) is English and not translated.
- **Config defaults** live in `DEFAULT_CONFIG_TOML` in `alice/config.py`, with a comment for each new setting.
- **Docs follow the code.** A new or changed feature, config section, `alice` command or Settings page gets its
  entry in [docs/features.toml](docs/features.toml) and its guide page updated, in English (`docs/guide/`) and in
  Turkish (`docs/guide/tr/`, same file name, headings and commands). Then run `python scripts/docs_check.py --write`.
  `tests/test_docs.py` fails on a section or command that belongs to no feature, a stale generated page, a broken link,
  two languages that don't match, or a README that lost one of its fixed parts (badges, the name, Star History). How to write: [CONTRIBUTING.md](CONTRIBUTING.md#documentation). Internals go in
  `docs/dev/`, not in the guide.
- **Security-sensitive files** (see [CONTRIBUTING.md](CONTRIBUTING.md#security-sensitive-areas)) get a stricter
  review: keep changes small and add tests for the failure paths.
- No secrets anywhere, not even in tests: use obviously fake values like `sk-test-0000`.
- **voice.log lines are parsed by code.** Before changing a `voice_log(...)` line, or the Live sessions' log lines,
  read [docs/VOICE-LOG.md](docs/VOICE-LOG.md): it lists the markers each reader depends on.

## Style

- English for code, comments, commit messages, issues and pull requests.
- Comments say why, not what. Match the surrounding code; ruff's line length is 120.
- Fix the cause, not the symptom: never skip or loosen a test to make CI green.
- **Interface: one design language.** A new screen, or a screen you change, on the desktop or the phone, is built with
  the tokens and components in `alice/app/static/atelier.css` and follows [docs/DESIGN.md](docs/DESIGN.md): no
  hard-coded colours, radii or durations where a token exists. `tests/test_design_language.py` checks it.

## Pull request

- Fill in the template (`.github/pull_request_template.md`): what and why, how you tested it, the checklist.
- Link the issue (`Fixes #123`).
- The first pull request of every author is asked to sign the [CLA](CLA.md) with a one-line comment. If an agent
  opened the pull request for you, you (the person) sign it.
