# DCS and War Thunder

Written from the "DCS ve War Thunder" section of the Turkish guide ([docs/README.tr.md](../README.tr.md)) and checked
against `alice/sims/`, `alice/tools/flight.py` and the `[sims]` section of the default config. Spoken calls use the
speech language (`[voice] language`); the voice command examples below are given in Turkish with their meaning.

ALICE mostly reads and talks. It doesn't repeat the F-16's own voice warnings; it acts like a wingman. In DCS it can
also do a short, fixed list of things by voice (see "Voice commands in DCS" below); it never fires or releases weapons.

Both games are off by default. For DCS, `alice dcs install` (or Install in Settings) turns `[sims] dcs` on for you,
and `alice dcs uninstall` (or Remove) turns it off; Settings restarts a running core, the command line tells you to.
War Thunder, or DCS by hand: turn them on in `config.toml` and restart the core:

```toml
[sims]
dcs = true          # listen for DCS flight data
warthunder = true   # read War Thunder's local indicators while the game runs
```

```powershell
alice dcs install        # puts the data script in Saved Games\DCS\Scripts (one line added to Export.lua),
                         # the wingman hook in Scripts\Hooks, and sets [sims] dcs = true
alice core run           # flight data is processed while the core runs (already on with alice core install)
alice dcs status
alice dcs uninstall      # undo
```

The same Install / Remove and "Write the kneeboard" buttons are in Settings → ALICE → Tools → DCS World. With
`[sims] dcs = true` the core also installs or updates the script by itself when it starts (restart DCS afterwards).

The script works alongside other export scripts such as SRS, TacView and Helios. It sends the data 10 times a second
over local UDP (port `[sims] dcs_port`, 41230) and takes voice cockpit commands on the port after next (`dcs_port` + 2,
41232).

- **Fuel:** not just "bingo". It says how many minutes are left at the current burn, the distance to base and within
  how many minutes you must leave to make it home. After air-to-air refueling the warnings are set up again.
- **Approach:** with the gear down, low and slow, it calls "fast", "slow, power" or "on speed" by AoA, and warns if
  the sink rate is too high. When you are doing it right it stays quiet.
- **Reminders:** it tells you if you stay at high G for long, or when chaff or flares run low or out. You can also ask
  for your own: "tell me at 10,000 feet", "tell me when fuel drops to 1500 kg", "tell me 20 miles from base".
- **Threats:** from the DCS RWR and the War Thunder mini map it says what the aircraft's own warnings don't: the clock
  direction of a missile or lock, the radar's name, an enemy behind you.
- **Checklists:** say "Alice, landing checklist" and it reads it step by step, moving on each time you say OK ("tamam"
  or "devam"). Simplified F-16C lists ship with ALICE (Turkish, and English ones used when the speech language is
  English). Lists you put in `~/.alice/checklists/*.md` are used instead (the heading is the list's name, each `- `
  line is a step).
- **Kneeboard:** "Alice, prepare the kneeboard" puts the flight's frequency, the waypoints (altitude, distance,
  bearing) and the briefing from the mission file on the in-game kneeboard as pages. In flight, "Alice, take a note:
  tanker 251.0" adds it to the notes page. By hand: `alice dcs kneeboard [mission.miz]`. When a new DCS mission starts
  on the ground, ALICE gives a short spoken briefing and updates the kneeboard by itself.
- **After the flight:** after landing it gives a short spoken debrief: duration, peak G, fuel, the on-speed share of
  the approach and how hard the touchdown was. It writes a report with charts to `~/.alice/flights/`. With watch data
  the heart rate goes into the report too; when your heart rate is high in flight, it gives warnings in a calm but
  clear tone instead of an urgent one.
- **Coaching:** from flights that ended without a landing it looks for patterns (low, hard turning, enemy behind, SAM
  range, who shot you). When a pattern keeps coming back it tells you, and in a match it adds a short tip to the
  matching threat call once.
- **Multiplayer:** if the server restricts data export, ALICE says so. Checklists, the kneeboard and voice commands
  keep working.

**Hearing the callouts:** spoken flight and game callouts are muted by default (`[voice] game_alerts = false`).
`[voice] game_mute_key` (default Ctrl+Shift+M) turns them on and off and saves the choice; the key works on Windows
while voice runs in the core. Their loudness is `[voice] alert_volume` (Settings → ALICE → Voice).

## Voice commands in DCS

- **Cockpit:** "gear down", "drop flares", "set the radio to 251": gear, flaps, airbrake, hook, chaff, flare and radio
  frequency only. The script accepts these from 127.0.0.1 only and has no command to fire or release weapons. The gear
  is not raised on the ground.
- **Wingmen:** "İkinci, sağdaki SAM'i bastır" (Two, suppress the SAM on the right), "Üçüncü eve dön" (Three, go home),
  "hepsi toplan" (all, rejoin): attack, rejoin, hold and return to base, against SAMs, aircraft, ground targets or
  ships. The hook listens on 127.0.0.1 on `[sims] dcs_wingmen_port` (41231) and works only in single player or when
  you are the server. Two is the nearest friendly AI flight, Three the next; for a fixed order list the group names in
  `[sims] dcs_wingmen = ["Uzi 2", "Uzi 3"]`.

Supported profiles: F-16C (on-speed AoA 11-15°) and F/A-18C (7.4-8.8°). Other aircraft use general values. The
profiles are in `alice/sims/flight.py`.

**War Thunder:** with `[sims] warthunder = true`, while the game is open ALICE reads its local indicators
(`http://127.0.0.1:8111`). Fuel, G and approach warnings and the post-flight debrief work the same way. War Thunder
doesn't give missiles in that API, so with `[sims] missile_vision = true` (the default) ALICE watches the small RWR
area of the screen in flight to see locks and missile launches; it takes screenshots of that area only and doesn't
touch the game. If you moved the HUD, set the area with `alice vision region X Y WIDTH HEIGHT` and try it with
`alice vision test <files>`.
