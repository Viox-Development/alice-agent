# Quick bar

English · [Türkçe](tr/quick-bar.md)

A small box for asking something without leaving the program you are in.

| Shortcut | |
|---|---|
| **Ctrl+Alt+A** | opens the box: type, or hold Ctrl+Space and speak |
| **Ctrl+Alt+S** | draw a box round part of the screen and ask about it |
| **Ctrl+Alt+C** | explains what you copied, for example an error message |

Drop or paste a file into the box to ask about it. Ctrl+N starts a new conversation, and after ten minutes it does so by
itself. Esc stops ALICE, and closes the box when she isn't working.

It runs with the [background core](core.md). To change the shortcuts or turn it off: Settings → ALICE → **Shortcuts**,
then restart the core. `alice quick` starts it on its own.

For work **on** the screen, not questions about it, use [ALICE Live](live.md).

On Linux with Wayland, bind a shortcut of your desktop to `alice quick --open`. On macOS, the shortcuts need the
Accessibility permission. See [Platforms](platforms.md).
