# On-screen layer (HUD)

English · [Türkçe](tr/hud.md)

The HUD is a see-through layer over everything on your screen, games included. ALICE shows there what is quicker to see
than to hear. Clicks go through it, it never takes the keyboard, and it isn't in ALICE's own screenshots.

It is off at first. Settings → System → Core → **Show the HUD**, then restart the core. To see what it looks like:
`alice hud --demo`.

## What it shows

- **ALICE's pointer** on its way to where she clicks, and what she says beside it
- **Guide marks:** circles, boxes, arrows and notes that show you where to click. On Windows they stay on the thing
  when you scroll or move the window. "Clear the drawings" or Esc twice takes them off.
- **Notifications** as cards in the corner
- **Flight threats** at the edge they come from ([DCS and War Thunder](sims.md))
- **Voice:** whether she listens, thinks or speaks
- The song when it changes, and temperatures or memory when they get close to their limit

Guide and Preview in [ALICE Live](live.md#choose-how-she-works) open the layer by themselves when it is off, for as long
as they need it.

## How much it shows

| `[hud] mode` | |
|---|---|
| `"auto"` | everything on the desktop, only threats and warnings in a game (the default) |
| `"all"` | everything everywhere |
| `"game"` | only threats, warnings and game items |
| `"quiet"` | only what is critical |

On Windows there are keys for it: **Ctrl+Alt+H** hides it, **Ctrl+Alt+K** changes the mode, **Ctrl+Alt+J** brings back
the last notifications it held back.

## Change how it looks

Settings → ALICE → Computer control → **Drawings on screen** has the color of the marks, the size and background of the
labels, and whether ALICE's words stand beside her pointer.

If you have switched off animations in your system's settings, everything here appears at once instead of moving.

More settings, such as the monitor it uses, are under [`[hud]`](../reference/config.md#hud).

## When you don't see it

- A game in exclusive full screen hides it. Use a borderless window.
- Linux needs an X11 session with a compositor.
- `alice hud --demo` says why it can't open.
