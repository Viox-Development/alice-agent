# Anticipation

ALICE learns a few habits from its own records and gets ready before you need it: the flight sounds and the game's
update before your usual War Thunder session, Windows' Do Not Disturb during a match, and the answers to what you
usually ask first in the morning. It also keeps one "now" picture of you (mode, game, today's flights, heart rate)
and notices when a session is going badly.

Code: [alice/anticipate.py](../../alice/anticipate.py) (game update, Do Not Disturb, morning),
[alice/now.py](../../alice/now.py) (the "now" state and the game guess), [alice/mood.py](../../alice/mood.py) (tilt).
It runs inside the [background core](core.md); with the core off, nothing here happens.

## What it does

**Before a game.** The core records every 15 seconds whether War Thunder (`aces.exe`) is open. From at least three
past sessions it guesses when you usually start, and about 20 minutes before that, once a day, it runs the
preparation:

- The [voice](voice.md) generates the flight callout sounds in advance, so the first callout plays without waiting.
- With `game_update` on, it reads the game's Steam manifest. If an update is pending, Steam is started in the
  background (`-silent`, no window) so it can download. If the game is set to "only update when launched" in Steam,
  Steam won't download it early: ALICE says so once and does not change the setting for you.

Nothing is guessed while you are already playing or played in the last hour. The Activity list gets an
"Anticipation" entry when the preparation runs.

**In a match.** When the mode switches to flight, Windows' Do Not Disturb is turned on (alarms only), so notification
pop-ups from every app, Discord included, stay quiet; voice chat is not affected. When the flight ends it goes back
to how it was, and if it was already on, it is left alone. Windows has no official API for this: ALICE writes the
focus assist state directly, and if that doesn't work it gives up silently.

**In the morning.** From the voice log and the first message of your typed chats over recent weeks, ALICE finds the
first thing you ask each morning (between 5:00 and 12:00): the weather, your schedule, your mail, or a game update.
A topic needs at least three days of history. About 20 minutes before the time you usually start, it prepares those
answers once (weather and schedule from the [morning brief](extras.md) settings, important unread mail, the Steam
update state). The voice assistant gets them as "ready answers" and can say them without looking anything up; they
count as stale from 13:00. The Activity list shows "Anticipation: morning answers ready" with the answers.

**The "now" state and tilt.** The `now` tool and the voice assistant read one short status: the mode, the app in
front, the game and today's flights (how many, how long, whether an enemy was behind you before you went down), the
heart rate from a connected watch, and when you usually start playing. "How am I?" gets the detailed version with
advice. During a game ALICE also reads quick crashes one after another, angry words in what it heard from you and a
high heart rate over the last 15 minutes. At tilt it talks less (threat sounds further apart, unimportant
announcements silenced) and once between matches suggests a break.

## Turning it on and off

Anticipation is on when the background core runs. Each part can be switched off in `config.toml`:

```toml
[anticipate]
quiet_notifications = true   # Windows Do Not Disturb during a match, restored afterwards
game_update = true           # check for a Steam update before the game, open Steam in the background if needed
morning = true               # prepare the answers to what you usually ask first in the morning
```

The core reads these when it starts: restart it after a change. The flight sound preparation is part of the [voice](voice.md) and runs only when the
voice is on. The state (the morning answers, whether Do Not Disturb was on before, the last update
told) is kept in `~/.alice/anticipate.json`. Every setting with its default:
[reference/config.md](../reference/config.md).

## Platform limits

- Do Not Disturb is Windows only; elsewhere it does nothing. The Steam update check finds Steam through the registry on
  Windows and in its usual folders on Linux and macOS.
- The game guess and the flight data follow War Thunder (`aces.exe`); other games don't feed it.
- The morning topics are matched in Turkish and English. With fewer than three days of history nothing is prepared.
- On the cloud server (`alice server`) the game preparation and the morning answers are skipped: they are for the PC.
