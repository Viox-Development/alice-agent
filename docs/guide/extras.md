# Small extras

Written from the "Küçük eklemeler" section of the Turkish guide ([docs/README.tr.md](../README.tr.md)) and checked
against `alice/extras/`, `alice/tools/extras.py` and Settings → Automations → Rules and tasks.

```powershell
alice notes add "look at the jump bug in Unity"     # or: "Alice, take a note…"
alice notes search jump 30d                          # or: "what did I note last week?"
alice notes undo                                     # delete the last note
alice brief                                          # the morning brief now
alice brief --install 07:45 --weekdays               # say it every weekday morning (default time 08:00)
alice report --open                                  # weekly computer report (--days 7 by default)
alice report --install 20:00                         # every Sunday evening
```

- **Notes:** kept in `~/.alice/notes.jsonl`. In the desktop app they are under Quick notes on the Memory page; on the
  phone, under More → Notes.
- **Morning brief:** the weather, what is on your schedule today, today's Google Calendar events (when Google
  Calendar is connected, `alice connect google_calendar`), the results of jobs that ran overnight, warnings from the
  night and notes left from yesterday. Put your city and schedule in the `[brief]` section of `config.toml`:
  `city = "Istanbul"`, `days = { pazartesi = "okul", salı = "staj" }` (Turkish day names, or English ones such as
  `monday`; the value is any text, here school and internship). Without a city the brief leaves the weather out.
- **Weekly report:** temperatures, disk, the biggest memory users and warnings, saved as a page you can open.
- **In the app:** Settings → Automations → Rules and tasks has a row for the morning summary and one for the weekly
  report, each with its time, Install / Update / Remove and Show now, and a "Weather for" box for the city.
- **Clipboard:** Ctrl+Alt+C in the quick bar (`[quick] clipboard_hotkey`).
- **Music and volume:** "Alice, next song", "set the volume to 30 percent", "stop the music in 20 minutes", "shut the
  computer down in an hour" ("cancel the shutdown" undoes it). Shutting down asks for approval. On Windows,
  `pip install pycaw` is recommended for exact volume; without it the volume keys set it approximately. Linux uses
  playerctl and pactl, macOS osascript.
