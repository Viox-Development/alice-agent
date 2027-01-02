# DCS and War Thunder

English · [Türkçe](tr/sims.md)

ALICE flies with you as a wingman who reads the instruments and talks. She never fires and never drops anything. Windows
only.

## Set it up

You need the [background core](core.md) and, to hear her, [Voice](voice.md).

**DCS:** Settings → ALICE → Tools → DCS World → **Install**, or `alice dcs install`. It adds one line to `Export.lua` and
works beside SRS, TacView and Helios. Restart DCS.

**War Thunder:** write this in `config.toml` and restart the core:

```toml
[sims]
warthunder = true
```

**Hearing the calls:** they are muted at first. **Ctrl+Shift+M** turns them on and off. How loud they are is on Settings →
ALICE → Voice.

## What she tells you

| | |
|---|---|
| **Fuel** | minutes left, the distance to base, and by when you have to turn back |
| **Approach** | fast, slow or on speed, and when you sink too quickly; quiet when it's right |
| **Threats** | the direction of a missile, a lock or an enemy behind you |
| **Reminders** | your own: "tell me at 10,000 feet", "tell me 20 miles from base" |

In DCS she knows the F-16C and the F/A-18C exactly, and other aircraft in general terms.

In War Thunder she reads the game's own data page. Missiles aren't in there, so she watches the small warning display on
your screen. If you moved it, tell her where: `alice vision region X Y WIDTH HEIGHT`. She doesn't touch the game.

## Checklists and the kneeboard (DCS)

- "Landing checklist" reads it step by step and goes on when you say OK. Your own lists go in `~/.alice/checklists/` as
  `.md` files with one `-` line for each step.
- The lists are the F-16C's. When you fly the F/A-18C in DCS, she reads the Hornet's own for engine start, takeoff,
  landing and after landing. Your own Hornet lists go in `~/.alice/checklists/fa18c/`.
- "Prepare the kneeboard" puts frequencies, waypoints and the briefing on it. "Take a note: tanker 251.0" adds a line in
  flight.

## Voice commands (DCS)

- **Cockpit:** "gear down", "flaps up", "drop flares", "radio to 251". Nothing else, and no weapons.
- **Wingmen:** "two, suppress the SAM on the right", "three, go home", "all, rejoin". This works in single player and
  when you are the server. For a fixed order: `[sims] dcs_wingmen = ["Uzi 2", "Uzi 3"]`.

## After the flight

She sums it up in a few sentences, and writes a report with charts to `~/.alice/flights/`. After several flights she
notices what keeps bringing you down, says so, and adds a tip to the matching warning.

If a multiplayer server doesn't allow data export, she tells you. Checklists, the kneeboard and voice commands still
work there.

`alice dcs status` shows whether data arrives, `alice dcs uninstall` takes the script out again.
