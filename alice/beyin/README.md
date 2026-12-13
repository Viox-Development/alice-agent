# beyin: ALICE's memory engine

`upstream/` is [avenoxai/avenoxbeyin](https://github.com/avenoxai/avenoxbeyin) release **3.26.0**
(commit `9daa634`), copied **unchanged**: the installer (`scripts/install_v3.py`, `scripts/beyin_entry.py`,
`scripts/beyin_v3.py`), the vault template with its runtime (`template/`), `VERSION` and `LICENSE`.
It is MIT licensed; `upstream/LICENSE` is its copyright notice and must stay with it.

ALICE does not change these files. It installs the engine into its own vault (`~/.alice/kasa`, state in
`~/.alice/kasa-state`) with the upstream installer and talks to it the way Claude Code does: the lifecycle hook
(`.claude/scripts/beyin_v3_hook.py`) at chat start, on every message, after file edits and at the end of a turn,
and the vault's `beyin.py` commands as tools. The glue is `alice/kasa.py`.

To update: replace `upstream/` with the new release's files (same list), update the version above, run the tests.
