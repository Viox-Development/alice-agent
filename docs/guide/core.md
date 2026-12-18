# Background core

Written from the "Arka plan çekirdeği" section of the Turkish guide ([docs/README.tr.md](../README.tr.md)) and checked
against `alice/core/` and the `[core]` defaults in `alice/config.py`.

Under ALICE runs a small service that keeps working when you are not typing. It watches the computer, tells you about
problems that last, switches modes to fit what you are doing and runs scheduled jobs.

```powershell
pip install -e ".[core]"     # for the system tray icon (optional)
alice core install           # start quietly in the tray when you log in (undo: alice core uninstall)
alice core run --tray        # start now (or just: alice core run; --once: measure one round and exit)
alice core status            # is it running, which mode, recent notifications
alice core mode flight       # lock a mode by hand (normal, dev, flight, quiet); alice core mode auto returns to automatic
alice core stats "pc.gpu.*" 1d
```

`alice core install` sets up a login item on Windows (Startup folder), macOS (LaunchAgent) and Linux (XDG autostart).
In the app, Settings → System → Core shows whether it runs, starts, stops and restarts it, has **Start when I log in**
for the same login item, and a **Focus** choice for the mode (automatic or one locked by hand).

## Data

Every 15 seconds (`[core] interval`) the CPU, RAM, disks, the programs using the most resources, the foreground
window and, on NVIDIA cards, GPU temperature and load are written to `~/.alice/core.db` and kept for 30 days
(`retention_days`). On Windows, CPU temperature needs
[LibreHardwareMonitor](https://github.com/LibreHardwareMonitor/LibreHardwareMonitor) running (psutil doesn't report
temperatures on Windows). You can ask ALICE "how hot was the GPU while I was playing DCS yesterday?"; it looks at the
flight-mode periods with the `metrics` tool.

## Modes

- **flight** while DCS or War Thunder is open: only flight-related and critical notifications get through, and ALICE
  doesn't use the local GPU.
- **dev** while Unity or an editor is open.
- **quiet** at night (default `00:30-08:00`, `[core] quiet_hours`): warnings only, no speech; a reply you wait for
  still shows.

Muted notifications are not lost: `alice core status` or "what happened while I was in the game?" shows them, and when
flight mode ends one notification lists what it muted (`muted_summary_modes`). The program lists and policies are in
`[core.modes.flight]`, `[core.modes.dev]` and the `[core]` section of `config.toml`.

## Rules

Built-in rules: the GPU or CPU stays very hot for a few minutes, RAM stays full for a long time, a disk is about to fill
up or has less than 10 GB free, a program keeps growing its memory, and (with a smartwatch) your heart rate stays high
for a long time. They are kept in `~/.alice/rules.json`. Set up your own with a sentence:

```powershell
alice rules add "tell me if the GPU goes over 80 degrees for 5 minutes and DCS isn't open"
alice rules                  # list;  alice rules off gpu-hot  /  alice rules on gpu-hot  /  alice rules rm <id>
```

Or just tell ALICE "warn me if the CPU stays over 90% for ten minutes". Decisions go from cheap to expensive: first
the rule, then the fast decision model (Jev) when the situation is unclear, and ALICE itself only when it really needs
research.

## Scheduled jobs

```powershell
alice tasks add "every Sunday night zip the projects under D:\Unity into E:\Backup"
alice tasks                  # list and last results;  alice tasks run <id>  /  alice tasks rm <id>
```

ALICE turns the sentence into a schedule and shows it; it is set up if you confirm. Jobs are kept in
`~/.alice/tasks.json`. A job missed while the computer was off is made up once at startup. Jobs run unattended, so
steps that need approval (dangerous commands in auto mode, `[core] task_permission_mode`) are refused; the result
arrives as a notification. `alice tasks run <id>` runs the job on the core's next round.

## KAIROS: the background watch

KAIROS (off by default, `[kairos] enabled`, or the switch on Settings → ALICE → KAIROS) lets ALICE wake up by itself
while the core runs, look at your sources and tell you only what is really useful. A free check every 15 minutes
(`check_minutes`, no model call) looks for new signals such as a new warning from the core or a change on a watched
PR; a **sweep** (a model run) happens when the check found something, when the time the model picked last time comes
(between `min_minutes` 20 and `max_minutes` 240), or when you press **Wake now**. A sweep only reads (the calendar,
mail, GitHub, memory and the web, as `sources` allows) and changes nothing; it sends at most one notification, and
the same thing isn't repeated for a day. It stops for the day at `daily_wakes` (16) sweeps or `daily_tokens` (400000)
tokens, a single sweep at `wake_tokens` (60000), and it sleeps through `quiet_hours` (default `00:30-07:00`) and
waits while flight mode mutes notifications. Its state is in `~/.alice/kairos.json`; the KAIROS page shows the last
wake-ups.

## At night

Once a night between 03:00 and 07:00 (`[night] enabled`), the core reads ALICE's own logs for repeated errors,
callouts repeated too often, false wakes and its own broken tools, and looks for connections in your flight history
when there is enough data. The report goes to `~/.alice/night/<date>.md` and is announced once at the first suitable
moment after 08:00; ALICE changes nothing by itself, it offers the fixes and makes them only if you say yes.
`alice night` runs it now. The memory vault is tidied at night too ([memory.md](memory.md)).
