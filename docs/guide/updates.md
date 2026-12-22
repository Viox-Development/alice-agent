# Updates

English · [Türkçe](tr/updates.md)

ALICE updates herself when a new release is out. When that happens while the app is open, a bar above the chat says
**A new version is ready**: press **Update and restart**, or **Later** to be left alone until the next one.

If nobody is using her, the background core installs it and restarts quietly.

To look now: Settings → ALICE → General → **Check now**, or in a terminal:

```bash
alice update --check      # is there a new version, and what changed
alice update              # install it
alice update --restart    # install it and open the app
```

## When an update goes wrong

You don't have to do anything. A new version is tried in a separate process first. If it doesn't start there, or closes
twice in a row within 90 seconds, ALICE goes back to the version before, tells you once, and waits for the next one.

## When she doesn't update

- **You changed ALICE's own files.** She doesn't touch your changes and only tells you that a version is out.
  `alice update --force` installs it and keeps your changes.
- **The new version's tests are failing or still running.** She waits until they pass.
- **You downloaded ALICE as a zip.** Such a copy can't update. [Install](install.md) her again one of the usual ways.

## Settings

Settings → ALICE → General has **When a new version is out**: Automatic, Notify or Off. The rest is in `config.toml`:

```toml
[update]
mode = "auto"               # auto | notify | off
channel = "stable"          # stable: releases | main: every change, for developers
check_every_minutes = 60
require_green_ci = true     # wait until the tests of a version pass
```

For a single start, `ALICE_NO_UPDATE=1` skips the check.

An install from `ALICE-Setup.exe` always follows releases. The phone app updates [by itself](phone.md#updates).
