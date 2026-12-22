# Architecture

Written from the "Mimari" and "Jev hakkında net bilgi" sections of the Turkish guide
([docs/README.tr.md](../README.tr.md)) and checked against `alice/reflex/`, `alice/decider.py` and
`alice/providers/router.py`. The reflex steps here follow the current screen agent (`alice/reflex/agent.py`), which
asks Jev one question at a time instead of a single combined question.

```
                 ┌──────────────────────── ALICE ────────────────────────┐
  you ─► CLI ───►│ Agent (System 2)                                       │
   or app        │   brain model ⇄ tools (files, shell, screen, UIA,      │
                 │                 browser, web, system, subagents)       │
                 │        │                                               │
                 │        └─► reflex tool ──► screen agent (System 1)     │
                 │              observe → item list → Decider → act       │
                 │                                   │                    │
                 │                    Jev ──(if not)──► fast LLM (JSON)   │
                 │                                                        │
                 │ Router: a provider chain per role + automatic fallback │
                 └────────────────────────────────────────────────────────┘
```

## Two systems

The big model (brain) plans, writes code and decides. But for jobs like "go to Settings, click Privacy, tick that
box", asking the big model about every click is slow and burns free-tier quota. So the brain hands such sub-goals to
the `reflex` tool:

1. The screen is read into a numbered list of items with IDs and positions: the DOM in a browser; on the desktop, the
   window's accessibility tree (UI Automation on Windows, AT-SPI on Linux, the Accessibility API on macOS) plus the
   text read from a screenshot (OCR).
2. A System One model is asked short typed questions, one per request: what kind of action, which item, which key,
   where to drop a dragged item, whether the goal is done, and whether what to work on is missing from the list.
3. The chosen action is applied; if text has to be typed, it comes from the given inputs or the fast LLM. Right
   before the input is sent, ALICE checks that the process, window and page it read are still the target
   (`alice/reflex/guards.py`): a restarted app or a page that navigated away stops the step as `stale_target`, and
   keys are never sent when another window took the focus (`off_target_window`). An element that moved since it was
   read is located again before a pixel click.
4. After every action ALICE checks whether the screen changed; an action that did nothing is not repeated.
5. On low confidence, a repeated action or being stuck, it first consults the brain briefly with only the goal and
   the screen (at most twice); if that doesn't help, control returns to the brain. An action that did not verify
   climbs a bounded recovery ladder instead of being repeated (`alice/reflex/recovery.py`): read again, deliver it
   another way (a real click instead of UI Automation's Invoke; select all and type instead of setting the value, so
   a field that still held old text is fixed), consult with the exact evidence, stop and say what failed where. An
   action the execution mode refused is never retried.

Before any of this, a one-step command that its words fully determine (`scroll down`, `page up`, `next tab`,
`previous tab`, `close tab`, `volume up`, `open Notepad`, `switch to Chrome`, `what window is active`, and their
Turkish forms) skips the decision engine: `alice/reflex/instant.py` matches it with a strict grammar and runs it with
zero model calls. Politeness ("aşağı kaydırır mısın", "could you ..."), small and large amounts ("biraz", "a lot") and
missing Turkish letters don't stand in its way, and it also knows back, forward, reload, undo, the top and bottom of a
page, full screen, Enter / Escape / Space / Tab / arrow keys, minimize, maximize and close window, the desktop, and
pause, resume, next and previous for what is playing. "Biraz daha" and "tekrar" repeat the last scroll or volume
change for 15 seconds. Anything with a second job or a qualifier ("open the report inside Notion and delete row 2") goes
through the loop as usual. A command also takes the fast path only when it can be done without guessing: `open` /
`switch to` for a real app or an open window, back and reload with a browser in front, pause while something plays. Guide
mode refuses the acting commands, Background mode too, a dry run only describes them, "Ask before each step" asks, and
closing a tab or a window waits for **Confirm** (without anyone to ask it stops, unless the user asked for it).

In a game that is played with the arrow keys the directions are moves: with 2048 in front, "aşağı kaydır", "sağa" or
"sola, sonra iki kere yukarı" press those keys instead of turning the wheel (`alice/reflex/play.py`). A window counts as
such a game by its title, or for ten minutes after ALICE sent it arrow keys both along and across.

In ALICE Live these commands, typed or spoken, run before any model is asked, and the turn ends without one:
`alice voice latency` lists them as `instant`.

One plain click on something you can see ("click the video on the screen", "ikinci bağlantıya tıkla", "press Save",
"şuna tıkla") is found by rules too, in about a millisecond (`alice/reflex/target.py`): by its name (Turkish suffixes
and one misheard letter included), its kind (video, link, button, tab, picture), its place ("the second", "on the
right") or the mouse pointer ("this"). A video is recognized by its length or view count, its length badge, or the
player's own play button. When the window in front doesn't have it, the other windows you can see are read too (another
monitor, the window behind the ALICE Live bar). If several things fit equally, or the decision engine itself is torn
between two, nothing is clicked: the tool answers `needs_choice` with the candidates and you are asked which one. A click
that changed nothing is tried once more with the real mouse, then reported. The confirmation for steps that can't be
undone, Guide mode and dry run apply as in the loop.

Several such steps in one sentence ("arama kutusuna tıkla, lofi yaz ve Enter'a bas") run in one go, without a decision
between them (`alice/reflex/chain.py`), when the words say every step completely and everything they name is on the screen
now. Before each step the screen is read again; if the window changed, or the next thing moved or is gone, the rest goes
step by step through the loop. Each step passes its own confirmation and "ask before each step"; Esc twice and taking the
mouse stop between two of them.

Each step picks the cheapest route that can do it (`alice/reflex/router.py`): a native route (the instant path
above), then the structured candidates from the page's DOM or the window's accessibility tree, decided by System One
without a screenshot. The screenshot (vision) is added only when no structured candidate matches the goal, when System
One was unsure or said the target is not in the list, or after one of its actions did not work. A System One decision
is kept for 20 seconds, keyed by the screen, the goal and the recent actions, so the same goal on the same screen is not
asked again; a decision whose action did not work is dropped at once.

Guide mode (show only, zero actuation) is enforced in code, not in the prompt (`alice/modes/policy.py`): while
`execution_mode` is `guide`, the tool dispatcher refuses every call that would write, run, send or touch the screen,
and `computer`, `ui_act`, `browser`, `computer_task`, `reflex` and the reflex observers check the verb again before
any input API. Only observation and guidance (`point`, `highlight`, `say`, ...) pass; a refused call returns a
`guide_mode_refusal` error that is never retried, and reading the screen never brings a window to the front.

For a task of several steps the `guide` tool runs a coaching loop (`alice/modes/guide.py`): it circles the control of
step 1 and shows its instruction on the HUD, reads the window again every 100 ms through a read-only observer (in Guide
mode, whatever mode the chat is in), and once the user has done the step (the control holds text, a text appears on
screen, or the screen changed) it clears the ink and shows step 2. When the user changes another control instead, the
step is explained and circled again. Next skips a step; Stop, Esc twice or ten minutes without the last step end the guide and clear the
HUD. The loop never clicks, types or moves the mouse.

Chats that run at the same time share the machine through a resource-scoped lock (`alice/tools/scoped_lock.py`). The
real mouse, keyboard and foreground focus (`physical_hid`), each browser profile (`browser_profile:<name>`) and each
Background target app (`app_target:<id>`) have one owner at a time, and HUD overlays (`hud_guide:<id>`) are shared. A
tool call takes the keys it needs all at once and keeps them until the chat's turn ends; a tool that says nothing takes
the whole desktop, as before. So a chat in the app's built-in or a headless browser runs while another chat drives the
mouse, while two chats that both need the mouse still go one after the other. A request that would close a wait cycle
between two chats is refused with an error instead of waiting forever.

A dry run (`execution_mode = dry_run`, or the reflex tool's `dry_run=true` when the user wants to see the plan first)
plans the real acting steps but sends nothing (`alice/modes/dry_run.py`). The same tools record each step at the same
boundary, right before any mouse, keyboard, UI Automation or Playwright call, into a `PreviewPlan`, and the HUD shows
where each click or typed text would land; any other call that would write, run or send is recorded by the tool
dispatcher instead of run. The reflex loop decides one step for each part of the goal on the current screen (a part
whose target only appears after an earlier step is listed as not planned from this screen), and the chat shows the
steps with **Run live** and **Cancel**: Run live runs the same goal for real.

While `execution_mode` is `background` (and `[computer_use] background_mode` is on), `ui_act` acts only through
the OS's Background executor, under that check, on the app the element list was read from
(`alice/modes/background/runtime.py`): click, toggle and select through the element's own actions, set_text through
its value, holding only that app in the desktop lock. Anything that needs the real pointer or keyboard (a double or
right click, typing at the cursor, `computer`, `computer_task`, an acting `reflex` step) is refused with
`background_mode_refusal`, which is never retried and never falls back to a real click. With the flag off, every
acting step is refused with that reason.

Whichever OS runs it, a Background step goes through a focus-preservation check
(`alice/modes/background/guard.py`): ALICE reads the front window and the pointer itself around every step, whatever
the backend reports. The first unexpected change stops Background mode on that app for the rest of the session, gives
the user's window back where the OS allows it, and offers **Switch to Drive**, **Guide me** or **Cancel** in the chat
instead of an error in a loop; a press sends its label as the user's own message, so the switch is always the user's.

Background mode acts on one app while the user keeps working in another. On Windows the executor
(`alice/modes/background/win32.py`) is bound to one target, its process id, the process's start time and its window,
so a closed window or a reused process id ends the run as `target_gone`. It uses UI Automation patterns that do not
activate a window (Invoke, Toggle, Value, SelectionItem), and for a click, typed characters or the wheel it posts
messages only to windows of the target's own process; the real pointer is never moved. Shortcuts with Ctrl, Alt or the
Windows key are refused as `requires_drive_mode`. Every action reads the foreground window and the cursor before and
after (a change is `focus_stolen`, and the user's window is given back) and reads the target's state back: an app that
ignores background input, like the Windows 11 Notepad, returns `background_unsupported`, never a false "ok".

macOS (`alice/modes/background/macos.py`) works the same way with Accessibility actions (`AXPress`, `AXPick`, setting
`AXValue`), keys posted to the target's process only (`CGEventPostToPid`) and the frontmost app checked around every
action. Linux (`alice/modes/background/linux.py`) uses AT-SPI actions and editable text under X11; under Wayland ALICE
can't see which window is in front or be stopped with a global shortcut, so every Background action is refused at once
with that reason. What each OS supports (`alice/modes/background/capabilities.py`, also read at run time):

| Action | windows | macos | linux-x11 | linux-wayland |
|---|---|---|---|---|
| press a button, link or menu item | UIA Invoke | AXPress | AT-SPI Action | no |
| switch a check box or toggle | UIA Toggle | AXPress | AT-SPI Action | no |
| select a list or tab item | UIA SelectionItem | AXPick | AT-SPI Selection | no |
| set a field's text | UIA Value | AXValue | AT-SPI EditableText | no |
| type into a field with no settable value | WM_CHAR to the target's own window | CGEventPostToPid, focused element only | no | no |
| click at a position in the window | WM_LBUTTONDOWN/UP to the target's window | no | no | no |
| scroll the wheel | WM_MOUSEWHEEL to the target's window | no | no | no |
| press keys | no | no | no | no |
| shortcuts with Ctrl, Alt, Command or Win | no | no | no | no |

- **windows:** Modern apps that drop posted messages (the Windows 11 Notepad) return background_unsupported.
- **macos:** ALICE needs the Accessibility permission.
- **linux-x11:** GTK4 apps can show an empty accessibility tree: nothing to act on.
- **linux-wayland:** No way to check the front window or to stop ALICE with a global shortcut without a portal.

A goal with several parts is first split into short steps (up to eight), each verified on its own. Every step is written to
`~/.alice/reflex-trace.jsonl`. A task moves through explicit states (`alice/modes/state_machine.py`: queued, planning,
acting, verifying, then a pause or an end); a pause (a confirmation, a sign-in screen, the user taking over) is never
shown as finished. At a pause the chat keeps a checkpoint (goal, plan, done steps, pending step, target window), and
running the same goal again, for example after the user confirms, continues at the pending step without repeating the
steps already done. This is the same idea as Cua's `jev-use` recipe: Jev is not an agent but a decision
component.

`alice reflex "goal"` runs the same screen agent from the command line, set up the same way as the tool, so you can
try a goal without a chat: `--target browser --url ...` or `--target desktop --title ...`, `--input field=text` for
fields to fill, and `--allow-irreversible` to let it press send, pay or delete (without it, it stops at such a button).
`--dry-run` only prints the planned steps and clicks or types nothing; with `ALICE_DRY_RUN=1` in the environment,
scripts preview by default and act only with `--live`.

Drive mode, where ALICE uses the real mouse and keyboard (`computer`, the reflex loop on a desktop window), keeps the
user in charge (`alice/modes/drive.py`). `[drive] allow_drive_mode = false` makes every such input refuse before
anything moves. While ALICE drives, and between two inputs of a job for up to 15 seconds (never past the end of the turn), a listener watches the physical mouse and
keyboard: a move of more than `takeover_tolerance` pixels from where ALICE left the pointer (so a head pointer's or a
gamepad's drift does not count), a click or a key press stops ALICE at once, with the same abort as the double Esc
(held keys and buttons are let go, the loops stop), and the next input refuses until the user's next message. ALICE's
own events never count: the OS marks them injected where it can, and the ones during and right after its own input are
hers, and neither do the ones the user answers her own question with. What the user says to her while she works, and Stop,
count before the next input of every screen job (`drive.hear_out`, `alice/modes/interject.py`). `[drive] speed` (`deliberate`, `balanced`, `fast`) sets how long the HUD shows where a click will land and the
pause between typed characters. The pointer goes to the target as soon as it is known, while the checks before the click run, and only
what is missing of that time is waited (`hud/views.py` `Aim`); a click that is not sent takes the pointer off again.
The browser extension's real clicks and keys go through the same checks; with Drive off they are done inside the page.

Small targets: the picture a model gets of the whole screen is smaller than the screen. `reflex` looks at an enlarged part
before a click by sight, the slower screen agent (`computer_task`) can ask for a close-up up to three times per job, and the
one-model mode has the `look` tool. `alice/reflex/close_up.py` is the one place that turns a close-up's points back into
screen pixels, on any monitor. A close-up clicks nothing, excluded apps are black in it, and the slower agent looks at the
spot once more before it clicks: if something else is there now, it doesn't.

Things without a name: `reflex` finds its target by name, so it can't sort eight cards or play 2048. `hands`
(`alice/tools/hands.py`) takes the points the model sees, up to 60 steps in one call: one, two or three clicks with any of the
five buttons, drag (also along a curve), press and release as steps of their own, the wheel up, down and sideways, a move to a
point or by an amount (for a game or a 3D program that catches the pointer, `alice/tools/mouse.py`), keys, text, a beat with exact times, `follow` for something that moves and `watch` for something that shows only briefly.
Each step passes the mode, "ask before each step", the safety gate, the excluded apps, Stop, double Esc and the takeover.
`scripts/hands_check.py` tries all of it on a real desktop (the "Hands on Windows" workflow runs it).

What keeps those hands steady, in any app:

- **Held meanwhile** (`alice/tools/held.py`): a step can `hold` keys or a mouse button, and steps after each other that name the
  same don't let go in between. Stop, double Esc, an error, the user's hand and the end of the call lift everything.
- **Waiting for a thing** (`until.py`): `wait` with `until` goes on when a window or a thing is there or gone, when something
  changed, or when the screen rests. If it never is so, the steps after it are not sent.
- **An old picture** (`stale.py`): right before a click or a drag the small part of the screen round the point is compared with
  the picture the model answered from. Another window or another thing there ends the call, and the model looks again. A video, a
  caret, a button that lit up, and what ALICE did there herself don't count. The same place is refused only once.
- **Text** (`typed.py`): a button or another field than the one just clicked gets no text, and afterwards the field is read back
  where Windows allows it. A password field is never read, and a call that types into one is logged without its arguments.
- **Why it failed** (`why.py`): `logs/tools.log` has one word for it in `why`: `wrong_target`, `wrong_window`, `screen_changed`,
  `too_early`, `wrong_field`, `not_typed`, `not_confirmed`, `unclear`, `user_stepped_in`, `user_said_else`, `stopped`,
  `needs_a_yes`, `not_allowed`, `own_window`, `emergency_corner`, `bad_call` or `error`.

`scripts/steady_check.py` tries these on a real desktop and measures what the checks cost.

Drawings: `sketch` (`alice/tools/sketch.py`) takes a whole picture as one SVG, with the places of the pen, the bucket and the
colours the model sees, and puts it into whatever is open: a paint program, a whiteboard, a page with a canvas. It keeps the
proportions on any screen, leaves out what lies behind something else (`penplan.py`), writes text in single lines
(`lettering.py`) and fills with the bucket, or with the pen where there is none. The first line is looked at before the
second one is drawn, and a bucket that runs over is undone. Everything goes out through `hands`. With "ask before each step"
the drawing is one step. `scripts/sketch_check.py` draws seven different pictures in Paint and three on a page.

### Feature flags and rollback

Each newer part of screen control can be turned off on its own in `[computer_use]`, so a regression on one system
does not mean reverting unrelated work (`alice/feature_flags.py`):

| flag | default | off means |
|---|---|---|
| `instant_commands` | on | every goal goes through the decision loop, no fast path |
| `diff_perception` | on | every step reads the whole frame and walks the whole tree; fixed wait after an action |
| `guide_mode` | on | the Guide mode gate is not used |
| `background_mode` | off | stays off until it passes its tests on your system |
| `drive_takeover_guard` | on | Drive mode starts without the takeover guard |
| `verify_outcomes` | on | no check after an action; `done` is the loop's own judgment, as before |
| `streaming_prep` | off | stays off until it passes its tests on your system |

To roll back a part, turn its flag off: `alice config set computer_use.diff_perception false`, or edit
`config.toml`. The flags are read from the file on disk and re-read when it changes, so the next step of a running
core already takes the older path; no restart is needed. Turn it back on the same way.

How the model sees the screen while it acts is `[agent] screen_context`. `"step"` (the default) sends a screenshot
only when the model asks for one. `"change"` makes every click, key and typing step wait for the screen to settle
(the same settle as `diff_perception`) and add a fresh screenshot to the step's result when the screen changed; when
nothing changed the result says so and no image is sent. That saves the model the round trip of asking for a
screenshot after each action.

The chat models take no video, so a feed of the screen for as long as the work lasts is the live model's: with
`[live] one_model` on, one Gemini Live session gets the screen up to once a second when something changed, and right
after each step (`alice/voice/screen_feed.py`). See [ALICE Live](live.md) for what that sends and to whom.

## The router

Each role (brain, fast, vision, voice) has an ordered chain of `provider:model` entries, and a request goes to the
first suitable one. Depending on the error: a rate limit cools the model down briefly (retry-after or 20 s); a daily
quota closes it until the provider's quota resets (saved to `~/.alice/cooldowns.json`, otherwise one hour); a wrong
key closes the provider for the session; a model removed from the catalog is closed; a request too large for a
provider (like Groq's 8K tokens per minute) skips that provider for that request only; a request a model rejects
because of its tools is retried without tools; a model that times out or a server that can't be reached rests for 10
minutes; server and network errors get 30 seconds, doubling on repeated errors up to 6 hours. So ALICE keeps working
when a provider goes down.

The chains themselves are mostly `auto`: subscription models first when you are signed in, then the best measured free
models, then a fixed fallback. A chain you write by hand gets the measured models appended (`[agent] auto_models`).
With a TypeSafe key, `[routing]` asks Jev to sort each message into strong, light or normal work before the chain is
picked. ALICE Live doesn't wait for that answer: it starts on the light tier at once and Jev is asked meanwhile. Work Jev
calls strong moves to a strong model right away if the first model hasn't said anything yet, and otherwise from the next
step on. `alice voice latency` lists how long Jev took as `routing`. See [models.md](models.md) for the providers and how the order is built.

## About Jev

Jev (TypeSafe AI, September 2026) is a System One model that makes typed decisions instead of generating text. **It
has no free tier**: $0.042 per million input tokens, output free, currently with an early access list. In practice
that is very cheap (a reflex step is about 1-2K tokens, so millions of decisions cost a few dollars), but ALICE is set
up to work without paying:

- With `TYPESAFE_API_KEY`, the decision engine is Jev (REST `POST /v1/systemone`, Choice / Noul / Score / Box
  questions).
- Because TypeSafe paused new sign-ups, Jev is also reached **through OpenRouter** (`~typesafe/jev-latest`, the same
  `OPENROUTER_API_KEY`). There is no `:free` version there either, so the account needs credit; without credit
  OpenRouter returns 402, and ALICE skips Jev for an hour and uses the fallback.
- Without Jev, or if it fails, the same question format goes as JSON to the models of the `fast` role (`llm:fast`),
  in that role's order.

So reflex mode works without any key, just slower: Jev is reported at about 100-350 ms, the Groq fallback at a few
hundred ms to 1-2 s per step (`alice doctor` prints the decision time). If you get Jev access, one key line is enough.
Score questions are sent to Jev as Choice questions, because that is the format the official documentation describes
most clearly.

The decision chain is set in `[decider] chain` (default `["jev", "jev-openrouter", "llm:fast"]`).
