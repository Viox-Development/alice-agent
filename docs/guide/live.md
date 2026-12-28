# ALICE Live

English · [Türkçe](tr/live.md)

ALICE Live is a small dark bar at the bottom of the screen. It stays on top of every window, and from there ALICE works on
what you see: she clicks, types, scrolls, opens programs and fills forms.

Open it with **Ctrl+Alt+Space** in any program, or with the pointer button at the bottom of ALICE's left side. It needs
the **Computer control** feature ([Install](install.md#optional-features)).

Move the bar with the right mouse button: hold it anywhere on the bar, or on what is open above it. The left button does it too,
except on text.

## Tell her what to do

Type in the bar and press Enter, or press the microphone and speak. She notices when you are done.
With a live voice model (ChatGPT's or Gemini's) the microphone stays open for the next request until you press it again, or
after a minute without a word. What is plainly said to somebody else, in a call or a video, does nothing.

> "Open Spotify and play something calm"\
> "Click the second video"\
> "Fill in this form with my address"\
> "What does this error mean?"

Short commands such as "scroll down", "next tab", "volume up" or "close the tab" happen at once, without asking a
model. Say "a bit more" to repeat one.

So do things that only have to be opened or set: "open my Downloads folder", "open the Work folder on my desktop", "open
YouTube", "search YouTube for lofi", "open Bluetooth settings", "set the volume to 30". This works with every model, and in
an ordinary chat too. A folder opens by its name only if there is just one like it.

She keeps the last thing in mind. After "open YouTube", "search lofi" is enough, and "search Minecraft" after that; after "set the
volume to 50", "make it 70"; after "open Spotify", "close it". A folder inside the one you just opened opens by its name. When
what is on your screen doesn't fit any more, she thinks about it instead of guessing.

Three more need no model: "move this window to the left" (or to the right, or to the other screen), "type: I'll be there at
five" into the field you are in, and "where is the Save button?", which she circles on your screen.

Select a text and say "translate what I selected" or "make this shorter": she reads the selection and, if you want it changed,
writes the new text in its place. Ctrl+Z brings the old one back.

What you want only in one app she keeps for that app: "in Outlook always sign with 'Best, K.'". She gets it back when that app is in
front.

"Click that" and "the second link" mean what is on your screen when you begin to speak. If two things fit, she asks
which one.

### Correct or stop her

Speak or type while she works. "Not that one, the other" changes what she is doing. **"Stop"**, the round button, or Esc
twice ends it at once.

She looks at the screen before she says that something is done, and tells you when she couldn't do it.

"Keep going until I say stop" makes her go on until you do.

## Choose how she works

Click ALICE's picture in the bar: everything there is to choose is in that menu, the mode first. In another mode than Drive
its sign stands on her picture.

| Mode | What she does |
|---|---|
| **Drive** | clicks, types and draws; on Windows with a mouse and a keyboard of her own |
| **Guide** | only shows you where to click, never clicks herself |
| **Preview mode** | lists the steps first; nothing happens until you press **Run live** |
| **Background** | works in a program without taking your mouse or your window; turn it on first with **Background actions** in the settings |

In Guide the steps stand in the bar, one at a time ("Step 2 of 4"), with the place circled on your screen. When you have done
one, the next comes by itself; **Next** or "done" goes on at once, **Stop** ends it.

With **Ask before each step** in the same menu, Drive and Background wait for your **Allow** before every click and key.

### Your mouse stays yours

On Windows ALICE has her own mouse and keyboard. Go on working in another window while she clicks and types in hers. For
some steps she needs yours for a moment: dragging a file or a card, many games, the Windows key. She gives the mouse and
your window back right after. In Background she never takes them, and tells you which step she couldn't do. A web page
takes nothing while other windows cover all of it, so leave a corner of the browser in sight for her.

On Linux with X11 she has them in Background: a second pointer shows on the screen while she works, and goes when she is
done. She can't open the menus of every program that way, draw or drag in Chrome, press the title bar of a window or use
your desktop's shortcuts. If a program has already shown her a menu, she closes it and tells you. She doesn't play games
in Background; switch to Drive for that.

On macOS she has them in Background too: she clicks, scrolls, draws, types and uses shortcuts in a window behind yours. That
window may show over yours for an instant. A menu would take your keyboard, so she makes no right click there and closes a
list that drops down. In another window of the program you are in yourself, she only presses buttons and fills in fields.
After an update of macOS the mouse may stop working this way; then she says so and Drive still has it.

To use your mouse for everything, turn off **A mouse and keyboard of her own** in Settings → ALICE → Computer control.

### What Background does with a site or a song

No window comes to the front, so your own stays where it is.

- **A site** opens in your browser behind your window, on Windows and macOS. If you are in the browser yourself, she says
  so and leaves it alone.
- **Pause, next, previous and volume** work, whichever window you are in.
- **What would bring a window to the front** she doesn't do, for example starting a program on Windows. She tells you.
- **On Linux** with Wayland, Background is off.

### Take over

Click or press a key in the window ALICE works in and she lets go. While she uses your mouse, moving it is enough. When you have been still for 2.5 seconds, she looks at the
screen again and continues. Whether she continues or stops, and after how long, is up to you: **When you take over** and
**Go on after** in the settings.

### Before something that can't be undone

Before she sends, deletes or pays, a card counts down from 10 seconds. Only **Confirm** goes ahead. If you do nothing,
nothing happens. When you have just said "write it and send it", she sends it without the card, once. More on this is in
[Permissions and safety](permissions.md#before-something-that-cant-be-undone).

## Show her something

All of these are in the menu behind ALICE's picture (**Add to your message**), and go with your next message:

- **Attach files**, or drop them on the bar
- **Attach the window you were using** (Ctrl+Shift+A). If text is selected in it, only the text goes.
- **Attach a part of the screen** (Ctrl+Shift+S), drawn with the mouse

She can also listen to what the computer plays: "write down what this video says" (Windows and Linux).

## Let her draw

With Paint, a whiteboard or another program with a canvas open, say "draw a cat", "draw a flow chart" or "write happy
birthday by hand". She plans the whole picture first, then draws it.

![ALICE draws a cat in Microsoft Paint](../media/alice-paint-cat.gif)

## One live model

Normally several models share the work: one hears you, one decides, one looks at the screen. With **One live model does
it all** (Settings → ALICE → Computer control), a single Gemini Live model hears you, watches the screen and clicks. It
is faster and you can talk to her while she works. You need a Gemini API key; a free one is enough.

With several models, a thing that has no name on the screen, such as an icon, is found by a chat model that sees: she sends it
one picture of that window. That is Claude Sonnet, Claude Haiku or GPT-6.1 Terra, whichever you have connected. `eye = "off"`
under `[reflex]` in config.toml turns it off.

What changes for you:

- One press opens the microphone and it stays open until you press again, or after a minute without a word.
- With a square in the round button and four strokes beside it, ALICE is listening to you. Orange strokes mean that no sound comes
  in just now; the bar says why, and it goes on by itself once there is sound.
- Some inputs carry the computer's own sound as well as your voice: a streaming mixer's mix, "Stereo Mix", a virtual cable.
  ALICE takes music, videos and the voices of a call out of it and hears only you (Windows and Linux). When she can't tell
  them apart, the bar says so once and names a better microphone. "Hey Alice" does the same.
- She follows a standing order: "from now on, press Send whenever I snap my fingers". It holds until you say stop, or
  until you take it back, also after a restart.
- Ask for several things at once, or for one more while she works: she keeps the rest and does them in turn.
- **Your voice goes to Google while the microphone is on, and your screen does while she listens or works**, up to one
  picture a second. On a free key Google may use both to improve its products.

A second switch, **"Hey Alice" and the bar are one**, joins the two: what you say to one, the other knows. The bar writes,
"Hey Alice" answers aloud and opens no window. "Stop" to either stops both.

Turn a switch off and everything is as before from your next request on.

There is also a trial: with `alice config set live.short_tools true` the live model works only as a person does, by eye,
mouse and keyboard, in your own browser and apps. Notes, an exact volume and other things without a button go to
the main model, which takes a little longer. "Hey Alice" stays as it is. It is off until it has been compared with today's way.

### Long jobs that flow

**Flowing screen work** (Settings → ALICE → Computer control) is new and off. With it, a long job on the screen goes to a
model that writes short commands, and each one is done while the next is being written, so it moves without a pause
between the steps. It needs a model that sees pictures. The checks before a click are the same.

## Settings

They are on Settings → ALICE → **Computer control**. The ones people ask for:

| Setting | |
|---|---|
| **Open ALICE Live** | the shortcut |
| **Hold to talk** | a key that listens for as long as you hold it, in any program |
| **Stop listening after a pause** | how long a silence ends your sentence |
| **Start while I'm still talking** | she gets ready while you speak, and acts when you finish |
| **Prepare ahead** | while you speak she reads the names on your window, so a click comes sooner; it stays on your computer |
| **How ALICE should use your computer** | your own words, for example "never close my browser tabs" |
| **Think before acting** | how long the one live model thinks first: better with long and vague requests, a little slower |
| **Speed** | how long she shows a click before she makes it |
| **Apps ALICE doesn't see** | their windows are black in every picture she takes |

After you change a shortcut, restart the core (Settings → System → Core).

## What it sends and keeps

**Privacy** in the bar's menu shows what ALICE Live sends and keeps, with the names of the services you use. In short:

- What you say goes to the voice or speech service, what you type to the chat model, and the screen to the model that
  looks at it.
- On your computer stay the text of the conversation until you press **New conversation**, a small log of her steps
  without pictures, and how long things took.
- ALICE saves no sound and no pictures of your screen. While the microphone is open she also listens to what the computer
  plays, to take it out of what the microphone hears. The last 8 seconds of it are in memory and go nowhere.

## On the phone

The [phone app](phone.md) shows what ALICE is doing on the computer, lets you stop her and give her something new to do
there.

## When something is off

- She does nothing: `alice doctor --computer-use` says what is missing.
- She is slow: `alice voice latency` shows which step takes the time.
- More in [Troubleshooting](troubleshooting.md#she-cant-click-or-type). How she finds and checks things is in
  [How ALICE works](architecture.md).
