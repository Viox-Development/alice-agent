# Computer use

How ALICE works on the screen: which tool does what, how a step is chosen and checked, and what keeps each mode honest.
For users: [ALICE Live](../guide/live.md) and [How ALICE works](../guide/architecture.md).

## The tools

| Tool | For | Code |
|---|---|---|
| `reflex` | a goal on things that have names: read, pick, act, check, again | `alice/reflex/agent.py` |
| `hands` | up to 60 steps at points the model sees: click, drag, hold, keys, text, a beat with exact times, `follow`, `watch` | `alice/tools/hands.py` |
| `sketch` | a whole drawing as one SVG | `alice/tools/sketch.py` |
| `ui_elements`, `ui_act` | one control by its ID | `alice/tools/desktop.py` |
| `computer` | one plain action or a screenshot | `alice/tools/computer.py` |
| `computer_task` | the slower agent that works from pictures | `alice/computer_agent.py` |
| `guide` | shows the user the steps | `alice/modes/guide.py` |
| `browser` | a page in ALICE's browser or, with the extension, the user's | `alice/tools/browser.py`, `browser_ext.py` |

`alice reflex "goal"` runs the same screen agent from a terminal. `--dry-run` prints the steps, and with
`ALICE_DRY_RUN=1` that is the default until `--live`.

## A step in `reflex`

1. **Read.** The page's DOM, or the window's accessibility tree (UI Automation, AT-SPI, Accessibility API) with the text
   read from a screenshot, becomes a numbered list of items.
2. **Decide.** The [decision engine](architecture.md#the-decision-engine) gets short typed questions, one per request:
   which kind of action, which item, which key, is the goal done, is the target missing from the list.
3. **Guard.** Right before the input, `guards.py` checks that process, window and page are still the ones that were
   read. Otherwise the step ends as `stale_target` or `off_target_window`. An element that moved is located again.
4. **Act**, then **verify** (`verify.py`): did the expected thing change?
5. **Recover** (`recovery.py`): read again, deliver it another way, ask the brain with the evidence (twice at most), stop
   and say what failed. What a mode refused is never tried again.

The cheapest route wins (`router.py`): native command, then the named items without a picture, and a screenshot only when
no item fits, the decision was unsure, or an action didn't work. A decision is kept for 20 seconds for the same screen
and goal.

A goal with several parts is split into at most eight steps that are verified one by one. The state of a job
(`alice/modes/state_machine.py`) is explicit, and a pause keeps a checkpoint, so it goes on at the step it stopped at.
Each step is a line in `~/.alice/reflex-trace.jsonl`.

### Without a model

| | |
|---|---|
| `instant.py` | commands whose words say everything: "scroll down", "aşağı kaydırır mısın", "next tab", "open Notepad". Anything with a second job goes to the loop. "Biraz daha" repeats for 15 seconds. |
| `places.py` | what "open" may name besides an app: a folder, a site, a page of Windows' settings, a search on a site. The target comes from a fixed list, a plain host name or a quoted search. In a turn that has read something from outside, no address opens this way. |
| `play.py` | directions in a game played with the arrow keys |
| `target.py` | one click on something you name: by name, kind, place ("the second") or the pointer. If two fit, it answers `needs_choice`. |
| `chain.py` | several such steps in one sentence, if all of them are on the screen now |

### Small and nameless things

A picture of the whole screen is smaller than the screen. `close_up.py` is the one place that turns a point in an
enlarged part back into screen pixels. `hands` takes the points a model sees. Its helpers keep them steady in any program:

| | |
|---|---|
| `mouse.py` | all five buttons, the wheel sideways, and moves by an amount, for games and 3D programs that catch the pointer |
| `held.py` | keys and buttons that stay down over several steps. A stop, an error, the user's hand and the end of the call lift everything. |
| `until.py` | `wait` goes on when a window or a thing is there or gone, when something changed, or when the screen rests. If that never comes, the steps after it aren't sent. |
| `stale.py` | right before a click, the spot is compared with the picture the model answered from. A row of a list that has slid is pressed where it is now; if another thing is there, the call ends and the model looks again. It looks once more right before the press, while her own mouse's button is down (then it is let go beside the thing) and after it, and says so when another row may have been hit. With the user's pointer over the same window, the look in the middle is made only in a browser for a button that others look like, and elsewhere once something has been seen to slide: a map takes a held button for a drag, and a menu that the pointer holds open would close. |
| `typed.py` | text goes only into the field that was clicked, and is read back where Windows allows it. Password fields are never read, and their text isn't logged. |
| `why.py` | one word for each failure in `logs/tools.log`, such as `wrong_target`, `screen_changed` or `not_typed` |

`sketch` keeps the proportions on any canvas, leaves out what lies behind something else (`penplan.py`), writes in single
lines (`lettering.py`) and fills with the bucket, or with the pen. The first line is looked at before the second is
drawn, and a bucket that runs over is undone.

## Modes

`alice/modes/policy.py` enforces the mode in code, not in the prompt. The tool dispatcher asks it, and each tool asks
again before any input call.

| Mode | What is enforced |
|---|---|
| Drive | the takeover guard and the kill switch must be there |
| Guide | everything that writes, runs, sends or touches the screen is refused with `guide_mode_refusal` |
| Preview (`dry_run`) | the same tools record each step in a `PreviewPlan` right before the input call instead of making it (`dry_run.py`) |
| Background | only actions that need no focus, pointer or keyboard of the user's; anything else is `background_mode_refusal`. On Windows, macOS and Linux X11 `hands`, `sketch` and a click on a point use ALICE's own hand |

### Drive

`alice/modes/drive.py` watches the physical mouse and keyboard while ALICE works and for up to 15 seconds between two
inputs. A move past `[drive] takeover_tolerance` pixels, a click or a key stops her like a double Esc: everything held is
let go. While she uses a mouse of her own, nothing the user does with theirs counts, in any window; Esc twice, "dur" and Stop end her job. Her own events don't count, and neither does the user answering her question. What the user says is heard before
the next input (`alice/modes/interject.py`).

Before a step that can't be undone, `alice/safety/` shows the confirmation pill. `killswitch.py` is the double Esc.
`gate.py` lets the labels of cookie banners, filters and sorting pass, and never offers a pill for what is the user's own to do
(`HAND_OFF`). `asked.py` lets one send or post go when the user's own last message orders it. It reads that message from the
chat, never a brief, a result or a pasted text, and anything it isn't sure of asks.

### Commands as a stream

With `[computer_use] stream_commands`, `computer_task` runs `alice/flow.py` instead of `alice/computer_agent.py`, and the
bar's live model may give it a long job. The model writes one command per line (`click 412,630`, `text Hello`, `enter`), and
`Lines` hands each complete line to a thread that runs it through `hands` while the rest is still coming in. An empty reply
asks for the next picture.

- Before a click, the place is compared with the picture the reply was written for. If it looks different, nothing is pressed.
- The first line that fails drops the rest of the reply. The next picture says what was done and what wasn't.
- If the answer breaks off after a line was done and another model begins again, the second answer is thrown away.
- `stop` in the same reply as a step doesn't count: it has to be said after a picture that shows the result.

The pictures go only to the model of the vision role. `tests/test_flow.py` runs it on a fake screen; how well a model writes
the commands has to be measured on a real one.

### Her own mouse and keyboard

On Windows `drive.driving(ctx)` picks a hand of ALICE's own (`alice/modes/own/`, `[drive] own_pointer`), and
`alice/tools/computer.py` sends through it. Windows has one pointer and one keyboard focus for a desktop, and `SendInput`
drives those, so the hand gives each input to the window it is meant for:

| Way | For |
|---|---|
| window messages, the button or modifier held in that window's own thread only | Chrome, Edge, Electron, classic windows |
| a finger of her own (`InjectSyntheticPointerInput`) | WinUI and Store apps, such as Paint and Settings of Windows 11, and WPF |
| UI Automation | buttons, scrolling and fields the other two don't reach |

The window is kept from coming to the front, and one that does goes back. A way that shows nothing on the screen twice is
followed by the next. `NotOwn` is raised for what can't be hers: drag and drop between two things (Windows carries it with
its one pointer), dragging in WPF and Tk, a full-screen game, side buttons, keys held through other steps, the Windows key.
Drive then uses the real mouse for that stroke and gives it back; Background refuses with the reason. All the checks lie in front of both.

#### Linux X11

In Background mode the X server gives her a second pointer and a second keyboard (XInput 2, `XIChangeHierarchy`), with a
place, a focus and grabs of their own. `x11_api.py` has the calls, `x11.py` the hand, `base.py` what it shares with the
Windows one. Drive uses the user's mouse there, as before. What was measured decides how it is done:

- **A press is replayed from the window it is for.** A window manager listens for presses in every window that isn't in
  front and brings it there, and the user's typing goes with it. ALICE catches her own press first and lets it on with
  `ReplayPointer`, which passes over everything above that window.
- **Her keys go to the window under her pointer,** so her keyboard takes no window's focus. The app alone is told that it
  has the keyboard; Qt asks to be brought to the front at every press otherwise. A window that others cover completely
  gets no keys, and the answer says so.
- **An app keeps the user's pair as its own** (`XISetClientPointer` is used for ALICE's connection only). Xlib and GTK 3
  would remember her keyboard by its number and be ended by an X error once it is gone.
- **Letters the layout lacks** are put on keys that aren't in use, and stay there until ALICE closes: a window manager reads
  its shortcuts anew at every change.
- **The pair goes** at the end of the turn, at Stop, after 20 seconds without an input and when ALICE closes; `own.clean()`
  removes one that a crash left at the next start. Before that her pointer is parked in a window nobody sees and every app
  has answered a ping: GTK ends an app that still asks for a pointer that has gone. If an app hangs, the pair waits for it.

- **Her pointer leaves a window once between a press and the wheel.** Firefox hears no wheel after a press until it has. A window
  nobody sees comes under it for that. The pointer itself stays: KWin pushes the user's when hers comes to a corner of the screen.

Refused with the reason: menus of Qt, GTK 4, Tk and Chrome, which catch every pointer on the screen or the user's (she closes them
within a tenth of a second), a stroke or a drag in Chrome and Electron, which hold every pointer while a button is down (it is let
go at once), title bars, and the desktop's shortcuts (Win, Alt+Tab, Alt+F4, Ctrl+Alt combinations and any the
window manager has registered). When her click opens a new window, the window manager puts it in front; the user's comes back
at once, but a letter typed in that moment can be lost.

#### macOS

`mac.py`, in Background mode. macOS gives a mouse event only to the app under the one system pointer. Posted to one process
(`CGEventPostToPid`) while another app was in front, measured on macOS 26 with a simulated user typing and moving the mouse:

| Input | An app behind |
|---|---|
| characters, Turkish letters and emoji too; Enter, Tab, Backspace, arrows, Shift with an arrow | arrive |
| Command shortcuts | the menu's own item may hear them, the field doesn't: Cmd+A then typing replaced nothing, in TextEdit neither |
| click, double and right click, wheel, stroke, simply posted | nothing arrives |
| `AXPress` on what lies at a point, `AXFocused` on a text field | work, and the app stays behind |

Chrome names no `AXPress` for the things on a page until all of its accessibility is on, and until then answers a press with success
and does nothing. So it is turned on (`AXEnhancedUserInterface`) before the first press and off again when her turn ends. Chrome
also drops an emoji that comes as a key, and Safari doesn't tell where the caret of a page is. Firefox names its whole window as what
has the caret, so the field she clicked counts until she presses Tab.

A canvas or a large picture names one press for all of it: Chrome and Electron then put it at its corner, Firefox in its middle. A
click at a point in one is never done that way.

What accessibility can't press at a point, a click into a field, a double or middle click, the wheel, hovering, drags and Command shortcuts are real
events (`mac_events.py`). A process takes them when the event carries the number of its window and the point inside it
(`CGEventSetWindowLocation`), and when it takes itself for the active app and that window for the key window. Three records from
SkyLight say so (`SLPSPostEventRecordTo`), and one takes it back a tenth of a second after the input. The app in front hears nothing
of it: in the runs on macOS every letter the user typed meanwhile arrived in their own window.

- **A left press brings the window up,** as a click does anywhere. What lay over it is put back at once, the user's window last.
- **A menu takes the user's keyboard** as long as it is open. Some open only after a second or more, and letters the user typed then
  went into TextEdit's selected text. So a right click is refused, and a menu that a left click opens is closed with Escape and said.
- **In the app the user is in** there are no real events: it has one window with the keyboard, and that is theirs.
- **A drag** moves in web pages as a pointer without a button (`buttons` is 0): Chromium and Firefox ask the system what is pressed.
  A page that remembers its own `mousedown` draws, one that looks at `buttons` doesn't.

Neither call is documented by Apple and SkyLight is a private framework, so an update of macOS can end this. Each call is looked up
first, and whether the app takes itself for the active one (`AXFrontmost`) is asked before anything is pressed. Without that,
these inputs are refused with the reason (`NotOwn`) and the rest works as before.

#### Games

`play` stays off in Background mode on every system. It presses keys at an exact moment and watches what comes of it, and
most games read the keyboard and mouse themselves, from the devices, so input meant for one window doesn't reach them. On
X11 they would also see the user's own mouse. Use Drive mode for a game.

### Guide

The loop circles the control, waits until the user has done the step (it reads the window every 100 ms through a
read-only observer), then shows the next. It ends with Stop, Esc twice, or ten minutes without the last step.

### Background

The executor is bound to one program: its process, the process's start time and its window. It reads the front window and
the pointer around every step. A change is `focus_stolen`: the user's window comes back, Background stops for that
program, and the chat offers to switch the mode. An action the program ignores is `background_unsupported`, never a false
"ok".

Whether the step took effect is asked separately, from the element's own state (`BackgroundResult.done`). A step that was
done is told as done even when the window came to the front, with the word not to repeat it. One that can't be read back
"may have been done". "Was not done" is only said when nothing happened, or a button would be pressed twice.

On Windows UI Automation gives an element the keyboard before each Invoke, Toggle or SetValue, and its window comes to
the front with it. `UiaElement` reads there what the element can do, and does it through its accessible object
(LegacyIAccessible), which leaves the window where it is. A classic button gets a posted `BM_CLICK`. A call that hasn't
come back after 2 seconds (the button opened a dialog) counts as "may have been done". An element without an accessible
object is refused before anything is sent. Chromium takes nothing for a page that other windows cover completely, and
the answer says that.

What each system can do (`alice/modes/background/capabilities.py`; a test keeps this table equal to the code):

| Action | windows | macos | linux-x11 | linux-wayland |
|---|---|---|---|---|
| press a button, link or menu item | MSAA default action | AXPress | AT-SPI Action | no |
| switch a check box or toggle | MSAA default action | AXPress | AT-SPI Action | no |
| select a list or tab item | MSAA Select | AXPick | AT-SPI Selection | no |
| set a field's text | MSAA value | AXValue | AT-SPI EditableText | no |
| type into a field with no settable value | WM_CHAR to the target's own window | CGEventPostToPid, focused element only | a keyboard of her own | no |
| click at a position in the window | WM_LBUTTONDOWN/UP to the target's window | AXPress or the caret, on what lies there; else a real click | a pointer of her own (XInput 2) | no |
| scroll the wheel | WM_MOUSEWHEEL to the target's window | a real wheel event to the window | a pointer of her own | no |
| press keys | no | CGEventPostToPid | a keyboard of her own | no |
| shortcuts with Ctrl, Alt, Command or Win | no | with Shift, Option, Control or Command; not macOS' own | a keyboard of her own; not the desktop's shortcuts | no |

- **windows:** Modern apps that drop posted messages (the Windows 11 Notepad) return background_unsupported, and so does a browser's page while other windows cover all of it.
- **macos:** ALICE needs the Accessibility permission. Clicks at a position, keys and shortcuts are the hands tool (`alice/modes/own/mac.py`), not ui_act. Real clicks, the wheel, drags and Command rest on calls Apple doesn't document (`alice/modes/own/mac_events.py`); where a macOS lacks them they are refused and the rest works.
- **linux-x11:** GTK4 apps can show an empty accessibility tree: nothing to act on by name. The last five rows are the hands and sketch tools (`alice/modes/own/x11.py`), not ui_act. An app whose menus catch every mouse on the screen (Qt, GTK4, Tk) has them closed again and refused.
- **linux-wayland:** No way to check the front window or to stop ALICE with a global shortcut without a portal.

Two things pass without a hand of ALICE's own (`alice/modes/background/quiet.py`):

- **Media keys**: play and pause, next, previous, stop, mute, volume. A `reflex` or `hands` call that is nothing else goes to
  `alice/extras/media.py`: virtual keys on Windows, the Mac's own media keys and `osascript` for the volume, `playerctl` and `pactl`
  on Linux. None of them reaches a window.
- **`windows`**, as long as nothing comes to the front:

| Action | windows | macos | linux |
|---|---|---|---|
| list, find, minimize, close, a download | as ever | as ever | as ever |
| navigate, open a page | a new tab by her own keyboard, in a browser window that is open and isn't the user's; else refused | `open -g`, unless the user is in the browser | refused |
| open a program that runs | says that it is open, leaves it where it is | the same | the same |
| open another program or a file | refused | `open -g` | refused |
| focus, maximize, restore, switch_tab | refused | refused | refused |

On Windows the address is typed only after the new tab has shown in the window's title, and the page counts as open only when the
title has changed again.

**Why there is no mouse of her own on Wayland.** A program may send input there only through the compositor, and it adds
what comes in to the one pointer and the one keyboard of the session. Measured with a script that played both the user and
ALICE, each over a session of its own, with two GTK 4 windows and no screen:

| | GNOME (Mutter 46.2) | KDE (KWin 5.27) |
|---|---|---|
| sent through | `org.gnome.Mutter.RemoteDesktop`, which the portal uses | `org_kde_kwin_fake_input`, which the portal uses |
| pointers and keyboards a program sees | 1 | 1 |
| ALICE moves by 60 px | the user's pointer moves by 60 px, and their next move goes on from there | the same |
| ALICE types | the letter lands in the user's text | the same |
| ALICE clicks in another window | that window is in front, and the user's next letter lands there | the same, also with a finger |

So Background stays off on Wayland, and ALICE says so instead of taking the user's mouse. Newer versions and other
compositors were not tried.

## Several chats at once

`alice/tools/scoped_lock.py` gives each resource one owner: the real mouse, keyboard and focus (`physical_hid`), each
browser profile, each Background program. A tool takes all it needs at once and keeps it until the turn ends. A request
that would make two chats wait for each other is refused.

## What the model sees

With `[agent] screen_context = "step"` a screenshot is sent only when the model asks. With `"change"` each action waits
for the screen to settle and adds a new picture if something changed. Excluded programs (`[safety] never_capture_apps`)
are painted black in one place, before anyone sees the picture (`alice/safety/privacy.py`).

## Switches

The flags in `[computer_use]` (`alice/feature_flags.py`) turn the newer parts off one by one. They are read again when the
file changes, so the next step already takes the older path. What each one does is in
[How ALICE works](../guide/architecture.md#if-a-new-part-misbehaves).

## Trying it on a real desktop

These need a real Windows screen. All but the ones marked *by hand* also run as workflows:

| Script | |
|---|---|
| `scripts/hands_check.py` | every kind of step `hands` can do |
| `scripts/background_check.py` | Background mode in Chrome, Edge and Firefox: open a site, fill in its form, scroll and press, while a user types in another window. Every letter of theirs, the front window and the pointer are watched |
| `scripts/steady_check.py` | the helpers above, and what they cost in time |
| `scripts/aim_check.py` | where a press lands when a list slides in that moment, or the user's pointer lies on the same window; `ALICE_FROM` puts an older version beside it, *by hand* |
| `scripts/screens_check.py` | whether she stays on the monitor of the job; needs two monitors, *by hand* |
| `scripts/sketch_check.py` | seven pictures in Paint and three on a page |
| `scripts/live_screen_check.py` | whether Google's live models really use the pictures; needs a key |
| [evals/screen](../../evals/screen/README.md) | whole jobs, to compare before and after a change |

The offline benchmark that guards pull requests is in [Contributing](../../CONTRIBUTING.md#screen-work).
