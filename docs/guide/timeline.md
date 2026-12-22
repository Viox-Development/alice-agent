# Screen text timeline

English · [Türkçe](tr/timeline.md)

With the timeline on, ALICE keeps the text you see on your screen, so you can ask later:

> "Find the link someone posted on Discord last week"\
> "What was that error message yesterday?"

It is off at first. Today it records on Windows only.

## Turn it on

Settings → System → Core → **Keep a timeline**, then restart the core.

Every 30 seconds ALICE reads the text of the window in front, if it changed. She keeps the text, the program's name and
the window's title. She keeps no pictures.

## What she leaves out

- games, password managers, and private browser windows
- Windows' sign-in and permission windows
- windows with "password", "bank" and similar words in the title

Add your own:

```toml
[timeline]
enabled = true
exclude = ["whatsapp"]   # program names or words in the title
keep_days = 30
```

## Where it is

In `~/.alice/timeline.db`, encrypted so that only your account on this computer can read it. It is never uploaded. When
you ask about it, what she finds goes to the model that answers you.

```bash
alice timeline status
alice timeline search "discord link"
alice timeline wipe                    # delete everything
```
