# On-screen HUD

The HUD is a see-through layer over everything on the screen: games, the desktop and the browser. ALICE draws on it
what is faster to see than to hear: threat arrows and an edge glow during a flight, notification cards, where it is
about to click, what it is doing by voice, and short summaries. Clicks go through it, it never takes focus, and it
shows neither on the taskbar nor in ALICE's own screenshots.

Code: [alice/hud/](../../alice/hud/). The HUD is a separate small process; the rest of ALICE only sends it short
messages ([alice/hud/client.py](../../alice/hud/client.py)) and never waits for it. It does not inject anything into
games or read their memory: it only draws its own window, like the Discord or OBS overlays.

## What it shows

- **Notifications** as ALICE's own card in the corner, in place of the desktop's notification balloons. If the HUD
  has stopped and is restarting, the notification falls back to the desktop's balloon, so nothing is lost.
- **Flight threats** from [DCS and War Thunder](sims.md): an arrow at the clock position of the threat and a glow on
  that edge of the screen, next to the spoken callout.
- **Computer use**: ALICE's cursor slides to the target and a ring spreads where it clicks, a short moment before the
  real click, and a "Screen task · step N" label while a screen task runs.
- **The browser**: a frame around the element ALICE works on, and a summary card beside a long page it read.
- **Guide**: when you ask ALICE to show you how instead of doing it, its `guide` tool glides ALICE's pointer to the
  control, rings it with a circle or a box, or draws a curved arrow from the step to it, with a short label. The
  position is read again from the window or the page right before drawing, so it stays on the control after the
  window moved or at another display scale; nothing is drawn off the screen, and your own mouse pointer never moves.
  The marks fade after a few seconds, and double Esc takes them all off at once. Guide and Preview don't need
  `[hud] enabled`: when no HUD is running, the first drawing opens one, which closes again after 10 minutes with
  nothing drawn (Settings → Computer control → Drawings on screen, `[hud] start_for_guide`). Such a HUD shows only the
  pointer and the drawings: notifications stay where they are, and no click waits for its preview. The colour is
  set there too (`guide_tint`, aqua by default), and so is the label: its text size (`guide_label_size`, normal or
  large), what it sits on (`guide_label_background`: see-through glass, or solid light or dark) and whether it is also
  written beside the shape (`guide_label_near`, off by default: only at the top of the screen). A change shows at the
  next drawing. With it off and no HUD, ALICE says the steps in words.
- **ALICE's own pointer, and her words beside it**: what ALICE says in [ALICE Live](live.md) and "Hey Alice" is written
  next to her pointer while she says it. If the pointer isn't on the screen it comes to yours; if she is pointing at
  something the words stand there. They stay as long as they take to read, a long answer goes on page after page, and at
  the screen's edge they change sides. While she has heard you and is thinking, three dots stand there instead.
  `[hud] pointer_text = false` turns the words off (Settings → Computer control → Drawings on screen).
- **Her drawings**: the live model has a `draw` tool: a circle, a box, an arrow, a line, a highlighter, a freehand pen,
  numbers, notes with a checklist, and her pointer. A mark goes on the control under it and moves along when the page is
  scrolled or the window dragged; when that thing is covered, closed or replaced the mark goes away. On Windows the
  controls are found through UI Automation; where there is none (a picture, a game, macOS, Linux) a mark is taken off
  when what is under it changes. A mark comes with the name of its thing ("the YouTube tab"): on Windows it goes on the
  thing that has this name, also when the model points at the one next door, as happens with small tabs on a wide screen.
  Where nothing can tell the name, the live model is shown a close-up with its own mark in it and puts it right. "Sil", "çizimleri temizle", "dur", the Stop button and double Esc take everything off.
  They have the colour of her pointer, or the one chosen for drawings in Settings, and are white where that colour would
  not be seen.
- **Voice**: "I'm listening", "I'm thinking", "I'm speaking" or "I'm working" while a [voice](voice.md) session runs,
  and a written card for a spoken answer that holds a list or several numbers.
- **Now playing**: the song and artist for a few seconds when the track changes.
- **System gauges**: a small bar when the CPU or GPU temperature, RAM or graphics memory gets close to its limit,
  without speaking.

- **What ALICE writes appears as it is written**: the letters of a note, of a label, of Guide's sentence and of the words
  beside her pointer come one after the other, with her colour in the newest ones. The card has its final size and place
  from the first moment, a word takes a third of a second and the longest note 1.2 s, and ALICE goes on meanwhile. With
  animations switched off in the system's own settings (Windows: Accessibility → Visual effects → Animation effects;
  macOS: Accessibility → Display → Reduce motion; GNOME: Accessibility → Reduce Animation), all of it is there at once.
  Then her marks are not drawn on either, her pointer does not glide, and the Island changes its size without a spring:
  things only fade in and out.

At most six items are on the screen at once, and 24 drawings beside them; each disappears after its time.

## How much it shows

`mode` sets how much is drawn: `auto` (the default) shows only threats and warnings in a game and everything on the
desktop; `all` shows everything; `game` shows only threats, warnings and game items everywhere; `quiet` shows only
critical items. Notifications it doesn't show are kept, and the history hotkey brings back the last ones.

## Turning it on

The HUD is off by default. Turn it on in Settings → System → Core ("Show the HUD"), or in `config.toml`:

```toml
[hud]
enabled = true                      # the core starts it and starts it again if it stops
port = 41240                        # local UDP port the HUD listens on (127.0.0.1 only)
monitor = 0                         # 0 the main monitor, 1 the next...
opacity = 0.92
hotkey = "<ctrl>+<alt>+h"           # hide or bring back the HUD
mode = "auto"                       # auto | all | game | quiet
mode_hotkey = "<ctrl>+<alt>+k"      # go through the modes
history_hotkey = "<ctrl>+<alt>+j"   # show the last notifications it didn't show
```

The core reads these when it starts: restart it after a change. If the HUD process crashes, the core starts it again
(after five crashes within a minute it waits 30 seconds before the next try). Every setting with its default:
[reference/config.md](../reference/config.md).

From the command line:

```bash
alice hud                   # start the HUD by hand (the core does this when [hud] enabled = true)
alice hud --demo            # draw an arrow, an edge glow, a card and a gauge for 30 seconds
alice hud --preview hud.png # save the demo as a picture without opening a window
```

If the HUD is already running, `alice hud --demo` sends the demo to it.

## Platform limits

- **Windows**: works as described. A game in exclusive fullscreen hides the HUD: use a borderless window.
- **Linux**: needs an X11 session (or XWayland) with `libX11` and `libXext`, and a compositor for the see-through
  items. A Wayland session without XWayland has no HUD.
- **macOS**: drawn with AppKit.
- The three hotkeys work on Windows only; elsewhere use the settings.
- When the HUD can't open, the core writes the reason once to the Activity list ("The HUD is not available") and
  notifications stay the desktop's own. `alice hud --demo` shows the reason too.
