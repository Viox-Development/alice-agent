# ALICE Live

Checked against `alice/app/live.py`, `alice/app/static/live.html`, `live.css`, `live.js` and the `[live]` defaults in
`alice/config.py` (#1538).

ALICE Live is a small bar that stays on top of every window at the bottom of the screen while ALICE uses the computer.
Open it with **Ctrl+Alt+Space** (whatever program you are in), or the pointer button next to Settings at the bottom of
the sidebar.

- **The field:** type what ALICE should do and press Enter, or press the microphone (or hold Ctrl+Space) and speak.
- **The mode** (the coloured chip): how ALICE works this time.
  - **Drive:** ALICE uses the mouse and keyboard. Moving the mouse yourself stops her at once ("You have control").
    Needs Drive mode on in Settings → ALICE → Computer control.
  - **Guide:** ALICE only shows you the way on the screen; she never clicks or types.
  - **Preview:** ALICE plans the steps and lists them. Nothing runs until you press **Run live**.
  - **Background:** ALICE works without taking your screen, pointer or focus; the bar only shows what she is doing.
    Needs Background actions on in Settings → ALICE → Computer control.
- **Stop:** while ALICE works, the red Stop button (or Esc twice) stops her.

Above the bar a card opens when there is something to see: the steps ALICE has taken and the one she is on, her
answer, or a question that waits for you. Before a step that can't be undone (sending, deleting, paying) ALICE asks
in the card with a 10 second countdown: **Confirm** goes ahead, **Cancel** or the end of the countdown doesn't.

The mode belongs to the chat in front in the ALICE window, so a chat you open elsewhere keeps its own. The shortcut is
in the `[live]` section (`hotkey`); it works wherever the quick bar's shortcuts work (see [Quick bar](quick-bar.md)).

On Windows and macOS the bar is its own small window without a frame (it needs the app extra's pywebview); elsewhere
it opens as an app window of Edge or Chrome.
