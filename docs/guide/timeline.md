# Timeline memory

With the timeline on, ALICE keeps the text you see on your screen in a local, encrypted, searchable record, so you can
ask "find the link someone shared on Discord last week" or "what was that error message yesterday". No pictures are
kept, only the text, the program name and the window title. It is off by default.

Code: [alice/timeline.py](../../alice/timeline.py) (recording, storage, the command) and
[alice/tools/timelinetool.py](../../alice/tools/timelinetool.py) (the `timeline` tool the agent searches with).

## How it works

- Every `every` seconds (30 by default) the [background core](core.md) captures the window in front. If it looks
  noticeably different from the last capture, its text is read with OCR and saved with the time, the program and
  the title. An unchanged screen or the same text again is not saved twice.
- The text and the title are encrypted in `~/.alice/timeline.db`: on Windows with DPAPI, so only your Windows
  account can read them; on Linux and macOS with a random key kept in the system keyring (Secret Service or KWallet,
  the macOS Keychain) and Fernet, which needs the `timeline` extra: `pip install "alice-harness[timeline]"`.
- Nothing is recorded in games (flight or quiet mode, War Thunder or DCS in front), in password managers (KeePass,
  KeePassXC, 1Password, Bitwarden, LastPass, Dashlane), in Windows sign-in and permission prompts, in private or
  incognito browser windows, or in windows whose title has "password", "bank" or similar words in it. Add your own
  program names or title words with `exclude`.
- Records older than `keep_days` are deleted once an hour.
- The agent searches it with the `timeline` tool when you ask about something you saw. All the words you give must
  appear in a record. What it finds is treated as untrusted data, since text on a screen can hold instructions.
  Deleting everything from the agent always asks you first.

## Turning it on

In Settings → System → Core ("Keep a timeline"), or in `config.toml`:

```toml
[timeline]
enabled = true
every = 30          # seconds between two reads of the screen (at least 5)
keep_days = 30      # older text is deleted
exclude = ["whatsapp", "bank"]   # program names or words in the title
```

The core reads these when it starts: restart it after a change. Every setting with its default:
[reference/config.md](../reference/config.md).

From the command line:

```bash
alice timeline status            # on or off, how many records, how much space
alice timeline search "discord link"   # search the last 30 days
alice timeline wipe              # delete everything
```

## Platform limits

- Recording reads the window in front with Windows calls, so today it records on Windows only (#1326). The search,
  `status` and `wipe` work everywhere.
- The text is read with Windows' built-in OCR (Tesseract on Linux and macOS).
- On Linux and macOS the encryption needs the `timeline` extra and a working keyring; without them nothing can be
  saved.
