# Automatic updates

The detailed version of the "Updates" part of the [README](../../README.md), written from the "Otomatik güncelleme"
section of the Turkish guide ([docs/README.tr.md](../README.tr.md)) and checked against `alice/updater.py`. The
Turkish section predates update channels; this page describes the current behavior.

ALICE updates itself from its GitHub repository. How depends on how it was installed:

- **`git clone`** (the install scripts do this): updates are pulled with git, as described below.
- **ALICE-Setup.exe (Windows):** an install that carries its own Python and packages has no git; it follows releases
  and updates from the release's files. See [Installs from ALICE-Setup.exe](#installs-from-alice-setupexe).
- **A zip download** has no git repository and can't update; `alice update` says so and points you to `git clone` or
  the latest ALICE-Setup.exe.

## Channels

- `channel = "stable"` (default): ALICE follows **releases**, the highest `vX.Y.Z` tag. A merged pull request reaches
  users only after a maintainer publishes a release.
- `channel = "main"`: every commit on the `branch` (default `main`). For developers.

The check is a single `git ls-remote` round trip with no fetch, so it doesn't hold up startup.

## When ALICE updates

An update is a fast-forward pull; if `pyproject.toml` (or another dependency file) changed, dependencies are installed
too, and then ALICE restarts on the new version.

- **The app (default: inside the core).** `alice app` runs inside the background core ([desktop-app.md](desktop-app.md)).
  The window checks about 10 seconds after it opens and then every `check_every_minutes`. When a new version is out, an
  "A new version is ready · N changes" bar appears above the chat with **Update and restart** and **Later**; a version
  you put off with Later doesn't come back until a newer one is out. Update and restart pulls and restarts the core,
  and the window moves to the new core. If the agent is in the middle of a job, stop it first so nothing is left half
  done.
- **The core.** With `mode = "auto"` and `startup_check = true` it checks about 30 seconds after it starts, so an
  ALICE whose app runs in the core updates on start too; after that (and in the other modes, first one interval after
  it starts) it checks every `check_every_minutes`, since it can run for days. With `mode = "auto"` it pulls by itself
  and restarts quietly when no task is running; the window moves to the new core. A core that was just restarted by an
  update, or started with `ALICE_NO_UPDATE=1`, skips the check on start.
- **An app started on its own** (`alice app --standalone`, `[app] in_core = false`, or `alice app` with `--cwd`,
  `--port`, `--mode` or `--window none`) checks before it opens: with
  `mode = "auto"` it pulls a new version, restarts itself and opens the new version, waiting at most
  `startup_timeout` seconds for the check. While it is open, the core leaves the update to it. Both kinds of app mark
  themselves open in `~/.alice/app.pid`; a core that serves the app itself does the update.
- **In the terminal:** `alice update --check` shows what changed and whether CI is green, `alice update` pulls, and
  `alice update --restart` pulls and opens the app. In the REPL, `/update` shows what's new and `/update apply` pulls
  (`/update apply --force` skips the warnings).

Dependencies are installed with the same optional extras that are already installed (detected from the installed
packages), so an update doesn't drop features.

## Safety rules

- **Your own changes come first.** If the working tree is dirty, nothing is pulled automatically; you are only told.
  `alice update --force` pulls anyway; the fast-forward keeps your uncommitted changes, and a rollback keeps them too.
- **Red CI blocks automatic updates.** With `require_green_ci = true`, a version whose CI is red or still running isn't
  pulled automatically. CI status is read with the keyless GitHub API; if the API can't be reached, the status counts
  as unknown and the update goes ahead. To skip the wait: `alice update --force`, or **Update anyway** on the bar.
- **One process updates at a time.** `~/.alice/update.lock` keeps the app and the core from running git at the same
  time; a process that waited for the lock doesn't pull again if the other already did.
- **A stale process notices.** If the code on disk is newer than the running process (the core pulled it, or you ran
  `git pull` by hand), the app shows "New version downloaded · it opens after a restart" with a **Restart** button, so
  an old process doesn't run a mix of old and new files. An idle core restarts itself after an update ALICE pulled;
  after a `git pull` or branch switch by hand, restarting is left to you.
- **What changed is told once.** After an update the core sends a desktop notification with the commit titles; an
  app started on its own shows them as a note at the top of the chat instead.

## Rollback

A broken version must not leave ALICE unable to start:

- **Smoke test:** after a pull, the main modules of the new version are imported in a separate Python process. If
  that fails (a syntax error, a missing package), the working tree goes back to the previous commit, and the new
  commit is marked broken.
- **Boot health:** a new version counts as healthy once it stays up for 90 seconds. If 2 boots in a row end before
  that, ALICE goes back to the previous commit (unless you changed files by hand).
- A commit marked broken isn't pulled again automatically; the next new commit is tried as usual, and `alice update
  --force` still pulls it. The rollback is reported once.

## Installs from ALICE-Setup.exe

ALICE-Setup.exe installs the source together with its own Python and packages. Such an install has no git and needs
nothing installed on your PC to update: it always follows published releases (the stable channel). Each release
carries a small `alice-update.json`, the source as `alice-src.zip` and the full `ALICE-Setup.exe`. If no package
changed since your version, only the source is downloaded and swapped in; if packages changed, the new installer is
downloaded and run silently, and it reopens ALICE. Every download is checked against the SHA-256 in
`alice-update.json`, and a source update gets the same smoke test and boot-health rollback as a git update.

An older install from the exe that has a `.alice-build` file but no `.git` folder re-creates its git history from
that commit the first time it updates (your files are not touched) and then updates with git. If Git is missing, ALICE
installs it for you with `winget` in the background (at most one try a day).

## Settings

Settings → General → Updates in the app ("When a new version is out": Automatic, Notify or Off, plus the current
version and **Check now**), or `config.toml`; the channel is set only in the file:

```toml
[update]
mode = "auto"               # auto: update by itself | notify: only tell me | off: never check
channel = "stable"          # stable: releases only | main: every commit on branch
branch = "main"
check_every_minutes = 60    # background check by the core and the open app
require_green_ci = true     # no automatic update while CI is red or running
startup_timeout = 12        # the startup check (app started on its own) waits at most this many seconds
startup_check = true        # false: no update on start (core or app started on its own), only the background checks
```

For a single run, set `ALICE_UPDATE_MODE=off` (or `notify`/`auto`) or `ALICE_UPDATE_CHANNEL=main`;
`ALICE_NO_UPDATE=1` skips only the check on start.
