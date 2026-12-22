# Anticipation

English · [Türkçe](tr/anticipation.md)

ALICE notices a few habits and gets things ready before you ask. It happens while the [background core](core.md) runs,
from records that stay on your computer.

## Before a game

After she has seen you play War Thunder at least three times, she knows when you usually start. About 20 minutes before,
she prepares the voice for the [flight calls](sims.md) and looks whether the game has an update in Steam. If it does,
Steam opens quietly in the background and downloads it. If Steam is set to update only at the start of the game, she
tells you once and leaves the setting alone.

## During a match

On Windows, Do Not Disturb goes on when a match begins and back to how it was when it ends. Voice chat isn't affected.

If you go down several times in a row, sound annoyed and your heart is beating fast (with a [watch](phone.md#smartwatch)),
she talks less, and once between two matches she suggests a break.

## In the morning

If you ask the same thing on most mornings, such as the weather, your schedule or your mail, she has the answer ready
about 20 minutes before you usually start. It needs three days of history.

## Ask how it's going

"How am I?" tells you what she sees at the moment: what you are doing, today's flights, your heart rate, when you usually
begin to play.

## Turn parts off

```toml
[anticipate]
quiet_notifications = true   # Do Not Disturb during a match
game_update = true           # look for a Steam update
morning = true               # prepare the morning answers
```

Restart the core after a change.
