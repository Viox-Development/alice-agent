# Background core

English · [Türkçe](tr/core.md)

The core is the part of ALICE that keeps running when no window is open. It watches the computer, tells you when
something is wrong, does scheduled work and listens for "Hey Alice". You see it as a small icon next to the clock.

Settings → System → **Core** shows whether it runs, and starts, stops and restarts it. Switch on **Start when I log in**
so that it is always there. In a terminal: `alice core status`, `alice core run`, `alice core install`.

## Be told when something happens

Some warnings are there from the start: the processor or graphics card is too hot, memory stays full, a disk is nearly
full, a program keeps growing.

Add your own in plain words, in a chat or on Settings → Automations → **Rules and tasks**:

> "Tell me if the GPU stays above 80 degrees for 5 minutes"\
> "Warn me when drive D has less than 20 GB left"

ALICE shows how she understood it before it is saved. In a terminal:

```bash
alice rules add "tell me if the CPU stays over 90% for ten minutes"
alice rules            # list them; "alice rules off <id>" turns one off
```

## Scheduled tasks

The same box takes work with a time:

> "Every Sunday night zip D:\Unity into E:\Backup"\
> "Every weekday at 9 tell me what changed in the repository"

The result comes as a notification. A task that was missed because the computer was off runs once at the next start.
Nobody is there to approve things, so a dangerous step is refused; `[core] task_permission_mode` changes that.

A reminder ("remind me at 7 tomorrow to take my medicine") is shown when it is due, also at night and during a game, on
the computer and in the phone app. If no model answers then, you still get its words. Other one-time work is tried again
three times, and stays in the list if it can't be done.

```bash
alice tasks                # the list, with the last results
alice tasks run <id>       # now
```

## Modes

The core notices what you are doing and keeps quiet when it should.

| Mode | When | What it does |
|---|---|---|
| **flight** | DCS or War Thunder is open | only flight and critical messages; leaves the graphics card alone |
| **quiet** | 00:30 to 08:00 | only warnings and what you asked to be reminded of, no speech |
| **dev** | an editor or Unity is open | |

What was held back comes afterwards. To lock a mode, use **Focus** on the Core page or
`alice core mode quiet`; `alice core mode auto` goes back. The hours and the programs are in the `[core]` section of
[the settings](../reference/config.md#core).

## Before a game

`/free` gives back the memory ALICE holds and doesn't use right now, and says how much it was. Do it before a game or
a local model; the same button is **Free up memory** on the Core page, or say "free up memory, I'm going to play". She
closes her browser (logins stay, open tabs don't), idle MCP servers and the voice models. What is in use stays: a
running job, a page she works in, someone speaking. "Hey Alice" goes on listening and loads its model again when
someone speaks.

The rest comes back by itself too. The open window keeps its memory; minimize it within ten minutes and it rests at
once, unless the settings are open or something in it is unsent or running. Without `/free` most of this happens after
some idle minutes, set in [`[resources]`](../reference/config.md#resources).

## When you come back

After more than 90 minutes away, ALICE greets you if there is something to say: what is left on today's calendar, and
unread important mail. The first time in the morning she adds the weather and your schedule. You can answer without
"Hey Alice". The switch and the times are on Settings → ALICE → Voice.

## KAIROS: she looks around by herself

Off at first. When on, ALICE wakes up now and then, looks at your calendar, mail, GitHub and memory, and tells you only
what is really useful. She also knows your open tasks in Focus and looks when one is due. She only reads and changes nothing, and
sends one message at most each time. What can wait she leaves as a proposal under Focus → **Suggested**.

Switch it on at Settings → ALICE → **KAIROS**. There you also set how often she may wake in a day, how many tokens she
may use, when she must stay quiet and where she may look. **Wake now** tries it.

## At night

Between 03:00 and 07:00 she reads her own logs and looks for errors that keep coming back, messages that came too often
and tools that broke. In the morning she tells you what she found and offers to fix it; she changes nothing without your
yes. The report is in `~/.alice/night/`.

She also [tidies her memory](memory.md#the-nightly-tidy-up) then.

## What it writes down

Every 15 seconds the core saves processor, memory, disk and temperatures, and which programs use the most, for 30 days.
So you can ask "how hot was the GPU while I was playing yesterday?" It stays on your computer.

On Windows, the processor's temperature needs
[LibreHardwareMonitor](https://github.com/LibreHardwareMonitor/LibreHardwareMonitor) to be running.
