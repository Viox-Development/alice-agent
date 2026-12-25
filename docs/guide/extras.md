# Notes, morning brief, weekly report

English · [Türkçe](tr/extras.md)

## Notes

"Alice, take a note: the jump bug happens only on slopes." Later: "what did I note last week?"

```bash
alice notes add "look at the jump bug"
alice notes search jump 30d
alice notes undo                     # delete the last one
```

In the app they are under **Quick notes** on the Memory page, on the phone under More → Notes.

## Morning brief

The weather, your schedule and calendar for today, up to three tasks in Focus that wait for you or are due, what ran
overnight, and yesterday's notes. Read it with
`alice brief`, or have it told every morning: Settings → Automations → Rules and tasks → **Morning summary**.

It needs to know your city, and can know your week:

```toml
[brief]
city = "Istanbul"
days = { monday = "school", tuesday = "internship" }
```

Calendar events need a [Google connection](connections.md#google).

## Weekly report

Temperatures, disk space, the biggest users of memory, and the week's warnings, as a page. `alice report --open` makes
one now; to get it every week, use **Weekly report** on the same settings page.

## Music, volume, shutting down

"Next song", "volume to 30 percent", "stop the music in 20 minutes", "shut the computer down in an hour". She asks before
she shuts down, and "cancel the shutdown" takes it back.

For an exact volume on Windows, run `pip install pycaw`. Linux needs `playerctl`.

## Pictures

"Draw me a fox in a raincoat" makes a picture with the first image service you have: a subscription, Cloudflare or a
Gemini key with billing. They are saved in `Pictures/ALICE`. To change the order, see
[the settings](../reference/config.md#images).

This is a finished image file. To have her draw in a program on your screen, see
[ALICE Live](live.md#let-her-draw).
