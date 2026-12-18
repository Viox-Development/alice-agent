# ALICE: what comes next

This document is a roadmap, not a contract. As we go we'll see what works and what doesn't, and change it.

---

## ALICE today

Everything in the first plan has been built and is used every day. Details are in the README.

* **Core:** starts in the system tray when you sign in (`alice core install`: Windows, macOS and Linux). It watches the computer, the games and the connected services, decides with rules, and switches mode to fit what's going on (in flight it only talks about the flight, and it leaves the local graphics card to the game). It writes its own health report and a weekly summary.
* **Voice:** wakes on "Hey Alice", recognises your voice (it doesn't answer anyone else), talks live through Gemini Live, and goes quiet when you interrupt. Cloud and local voice engines, speech that follows the tone.
* **War Thunder:** fuel, G, ground proximity, enemy bearing and distance, an enemy pointing its nose at you, SAM range, kill and hit callouts, a flight report. Used over hundreds of flights.
* **DCS:** the same flight companion, plus RWR, checklists, kneeboard and approach feedback. Tried less.
* **Computer:** temperature, memory, disk and program monitoring. In a game it only warns at critical levels. Clicking and typing on screen, using a browser.
* **Daily life:** morning summary, voice notes, reminders, email and calendar tracking, service feeds, access from the phone.

---

## One level up: the assistant we dream of

Everything so far is "a good assistant". What follows is the part that sets ALICE apart from an ordinary agent. The difference isn't a smarter model: it's that ALICE keeps getting to know you, improves itself, and really gets things done in the world.

### Near goals (doable with the parts we have)

* **A single "right now" state.** Mode, the open program, the game and match state, heart rate, the calendar, recent conversations and mood are gathered into one live state. Every answer and every decision looks at it. To "how am I?" it can say "you've been shot from behind three matches in a row and your heart rate is 130, take a break." **Built** (`alice/now.py` and the `now` tool).
* **Self-improvement (the night loop).** Every night ALICE reads its own logs and finds repeated errors, needless callouts and false wake-ups. It writes the fix itself, runs the tests, and in the morning asks "I fixed these, do you approve?" Nothing is merged without your approval. **Built:** the night report includes the connections it found and a fix proposal for each finding (`alice/night.py`).
* **Wingman coaching.** Death patterns are drawn from flight logs: "7 of your last 10 deaths came from behind while you were turning low." It reminds you during a match too: "On this map a SAM got you here last time." Coaching, not callouts. **Built** (`alice/sims/coach.py`).
* **Computer use that keeps its word.** Learned recipes are kept per app. Failed attempts are saved as recipes, and click and type jobs finish without running into the step limit. **Built:** learned app recipes (`alice/apps.py`).

### The horizon (futuristic, but the way there is visible)

* **Seeing missiles on screen.** War Thunder doesn't give missile and RWR data, but it shows them on screen. ALICE watches the RWR and missile-warning area of the game picture with a small image recognizer on the CPU, and says a real "Missile! 4 o'clock". The graphics card is never touched in flight. **Built** (`alice/sims/vision.py`; see the status table below).
* **An on-screen HUD, almost everywhere.** A transparent layer over the screen that lets clicks through. ALICE doesn't only talk, it shows. There is one HUD engine (arrow, frame, label, small card, progress bar), and everything uses it:
  * **In a game:** an arrow and distance toward the threat, a SAM range warning, fuel in minutes, an edge glow for "behind you", a small confirmation when you get a kill. It stays simple in flight and doesn't tire the eyes.
  * **On the desktop:** when ALICE explains something it draws a frame around the button ("click this"). When it works on screen it shows beforehand where it will click. You see what it does and can stop it if you want. **Built:** HUD click targets.
  * **In the browser:** it marks the important spot on the page and shows a summary of a long page as a card at the side.
  * **While talking:** a short written version of what it says, a number or a list, appears in a corner and fades. A spoken answer doesn't read a long list out, it shows it.
  * **For notifications:** ALICE's own neat card instead of the Windows balloon. It is coloured by importance, and in a game it sits in a corner where it won't interrupt.
  * **For the system:** states like a critical temperature or RAM show as a small gauge, no talking needed.

  Rules: it never captures clicks or the keyboard, never steals focus (the game never drops to the background), uses a borderless window if it can't work over a fullscreen game, and hides completely with one key.

  **Built** (`alice/hud/`, `alice hud --demo`): the Island, the edge light, the cursor and click targets, game threats and warnings, notifications. It draws on Windows, on Linux with X11 and on macOS; a Wayland session without XWayland gets no HUD.
* **An anticipation engine.** ALICE predicts what you'll do from your habits and gets it ready:
  * you'll open War Thunder at 9 pm: its update is already downloaded
  * it mutes Discord before a match
  * the answer to the first thing you'll ask in the morning is waiting

  **Built** (`alice/anticipate.py`): the Steam update and voice warm-up before a game, Windows "Do not disturb" during a match, the first morning answer.
* **Dream mode.** At night it replays the day. It tidies memory, rehearses tomorrow's tasks and draws out connections you can't see: "On the day after a late night you die twice as often in matches." **Built** (`alice/night.py`, with the night loop).
* **ALICE that writes its own tools.** When it has no tool for a job, instead of saying "I can't do that" it writes the tool itself. The flow:
  1. It says what is missing ("I have no tool to add to a Spotify playlist, shall I write one?").
  2. It writes the tool and its test, and tries them in the sandbox (network and file access restricted).
  3. It explains in one sentence what the tool does and what it will access, and asks for your approval.
  4. If you approve, it is added to the toolbox and used right away. It's ready for next time.

  The night loop notices tools that go unused or break, and fixes them or suggests removing them. Over time the list of abilities grows by itself, to fit your needs. **Built** (`make_tool`, `alice/selftools.py`, [PLUGINS.md](PLUGINS.md)).
* **The same ALICE everywhere.** The computer, phone, watch and home become parts of the same conversation. When you leave the room the conversation carries on from the phone or the watch. When you get home, the home is ready. **Partly built:** the phone app (Android, with its own interface), the ALICE account with encrypted sync between devices, and cloud chats on the ALICE server that answer with every PC off ([SERVER.md](SERVER.md)). The watch side is on hold: heart rate comes only from a Gadgetbridge export (`[watch] export_path`).
* **Emotional intelligence.** Heart rate, tone of voice and game events are read together. It notices when you're getting angry (tilt) and adjusts its voice and how often it talks. If needed it says "take a break for one match." **Built:** talking less on tilt (`alice/mood.py`).
* **Time-machine memory.** Everything you see on screen is written to a local, encrypted, searchable timeline: "Find that link someone shared on Discord last week." It stays on your computer only and can be deleted whenever you want. **Built** (`alice/timeline.py`, off by default: `[timeline] enabled = true`).
* **Voice-commanded AI wingmen in DCS.** In single-player missions ALICE gives AI aircraft orders in plain language through the mission script: "Two, suppress the SAM on the right." **Built** (`alice/sims/wingmen.py` and a DCS hook file), not yet tried in DCS.

### Order

1. **The on-screen HUD engine:** first in games (threat arrow, warnings), then the desktop, speech and notifications. Most of the other ideas will show their results in this layer.
2. **Seeing missiles on screen:** so the HUD's threat arrow is fed by real missile warnings.
3. **ALICE that writes its own tools**
4. **The night loop (self-improvement) and dream mode:** two faces of the same night job.
5. **The single "right now" state and the anticipation engine**
6. **Wingman coaching, emotional intelligence**
7. **The same ALICE everywhere, time-machine memory, DCS wingmen**

How to do the first three items is written below. Details for the others are added when their turn comes. All
seven have been built since (see the status sections); the DCS wingmen and the watch are the parts still waiting on
a real try.

### Status (3 November 2026)

#157-#174 are on main. The work of 2-3 November (HUD, phone, anticipation, browser extension, observation and evidence
checks, missile seeing, night loop) is in #172; 12 fixes to voice conversation are in #173; the real voice corpus is in #174.

### Status (6 November 2026)

#175-#178: the Graphite desktop interface (#177), the phone app (a new `/m` interface, an Android WebView app, voice
typing, permission and question notifications) (#178), the app updating itself and its signing key, the key pool, the
official Claude API and an OpenAI-compatible server from the interface. In-app calling (the user calls ALICE, ALICE calls
the user; on the PC side `alice/app/call.py` and the `phone_call` tool, on the phone a call screen and a notification
while locked) and the local Claude Code proxy (the `cliproxy` provider, CLIProxyAPI). Proxy accounts are connected from
the app (Connections → Keys → "Claude Code proxy"; today Settings → Connections → Model keys and accounts): Claude, ChatGPT (Codex), Antigravity, Kimi, xAI; with several
accounts, requests are shared in turn, and when one hits its limit the next one takes over automatically. Details are in
the README.

ALICE Live (live conversation) now has two back ends: **ChatGPT Realtime** by default (over the same local proxy at
`/v1/realtime`; the most natural voice, tools through function calling) and **Gemini Live** as the fallback. `[voice]
live_backend = "auto"` tries ChatGPT first and falls back to Gemini.

| Item | Status | What we need from you |
|---|---|---|
| HUD engine (the Island) | A single "Island" following Apple's Dynamic Island rules (light frosted glass, brand blue, a fixed corner, spring animation); an edge light. ALICE's cursor glides to the target and a ring spreads on the click; a wave and a blue glow while listening; in a game only threats and warnings (`[hud] mode`, Ctrl+Alt+K); Ctrl+Alt+J for recent notifications; a radar icon for a threat with no bearing; the song that's playing. Tried in War Thunder in a borderless window, no effect on FPS | — |
| Seeing missiles on screen (#159) | From 344 War Thunder clips on Medal: the RWR is turquoise and warns in text (TRACK for a lock, LAUNCH for a missile, MSL on the circle for the bearing). A turquoise mask and word-level OCR; a missile was caught in 28 of 40 clips, every sampled frame was a real LAUNCH, ~8-15 ms per frame. The region follows the screen height by itself; on by default | Listen for the "Missile!" and "You're locked!" callouts in a match; tell us if they come late or wrong |
| ALICE that writes its own tools (#160) | Four bugs in the plumbing were fixed (sandbox output was lost, the `from __future__` order, a folder with doubled backslashes, tmp_path in a user folder that shows under two names). The Steam tool (`steam_recent_list`) was fixed to sort by last played (the `localconfig.vdf` of every account) and installed; on real data War Thunder and Deadlock are at the top | — |
| Night loop and dream mode (#161) | Night report, morning question, connections. One-off thread deaths and stuck conversations (repeating the same step, pressing the same key over and over in a screen job, interrupted work, "it talked nonsense again") now go into the report along with their request; it never changes code by itself | Yes or no to the morning question |
| Right-now state and anticipation (#162, done) | Voice warm-up and the Steam update before a game, Windows "Do not disturb" during a match, the answer to the first morning question ready. "What's playing": the Windows media session (Spotify, Sonora, the browser), pause and skip go to the app that is actually playing | Set War Thunder to "always keep this game updated" in Steam |
| Coaching and emotional intelligence (#163) | Death patterns, in-match advice, talking less on tilt, break suggestions | — |
| Time-machine memory | An encrypted (DPAPI) local timeline, search, delete; on in your settings | — |
| The same ALICE everywhere | The phone app (`/m`) was tried: chat, computer status and controls, the song that's playing on the media card, the live screen, feeds | Open the `alice phone` address on your phone and add it to the home screen. The watch is on hold for now |
| Computer use that keeps its word | Screen jobs go to reflex first (~1 s per step), with the screen task as the fallback; the screen task is fast with JPEG and "continue once the screen settles". After every action that affects the screen, a new window, error box or UAC prompt is added to the result; an answer that says "done / downloaded / not there" without support from the tool results is sent for verification once. A file that doesn't exist isn't opened, and downloads go straight to Downloads without the Save As dialog | Try a download-and-install job like Sonora from start to finish |
| Browser extension | An ALICE extension for Opera: no remote debugging and no permission window, downloads and themes are left alone; tabs, reading, typing, clicking, screenshots, the download list. Installed in Opera and reading was tried | Try a real click or typing job in Opera |
| A single Python environment | ALICE's Python is recorded, and a core started from another Python restarts with the recorded one; at startup it installs missing packages itself | — |
| Voice conversation (#173) | 12 items from voice.log: "Alış-" and "Alice'e" with a suffix (Turkish near-misses of the wake word) don't wake it, and in Discord Gemini also has to hear "Alice"; no work is done on a request that isn't Turkish, and a foreign or empty answer is silenced; an unsupported "done" is corrected and doesn't go into memory as a fact; a confirmation is taken from what is said after the question, and nothing is typed into the wrong window; a deaf microphone, an old sentence queue, the voiceprint grey zone, cutting itself off with its own voice, background results, latency measurement, fixes added to the test set | Voice recordings to refresh your own "Alice" wake model and voiceprint profile with a game or Discord open |
| Real voice corpus (#174) | Wake-ups and corrections collect in `~/.alice/voice/corpus`; `alice voice replay` measures false and missed wake-ups with real Whisper and the voiceprint; `alice voice corpus label` plays them for labelling. 0 false wake-ups in 30 recordings; 10 TTS sentences with no user voice in the repo | Use it normally, say "Alice ..." 20-30 times in a game; after a few days, `alice voice corpus label` |
| DCS wingmen (#170) | By voice, AI groups attack, join up, hold and return to base. `MissionScripting.lua` is unchanged; a DCS hook file that accepts fixed commands is used, and the core installs it at startup. Not tried in DCS | Try the first command in a single-player mission; if it doesn't work, the `ALICE` lines in `dcs.log` |

### Status (18 December 2026)

Since November, ALICE grew past the PC:

* **Settings** was rebuilt as one window in four groups: ALICE (General, Models, Voice, Permissions and safety,
  KAIROS, Tools, Shortcuts), Automations (Rules and tasks, Notifications), Connections (Services, Model keys and
  accounts, Phone and devices) and System (Health, Core, Usage, Activity). The phone shows the same pages in its More
  screen.
* **The phone app** carries its own interface inside the Android app (#1214) and reaches the computer through the
  versioned API, at home or through the relay.
* **The ALICE account and server** (#1050, #1054): devices, passkeys, end-to-end encrypted vaults, sync of memory and
  provider logins, cloud chats that answer with every PC off, and a cloud workspace per account for files and
  commands (#1052). How it runs: [SERVER.md](SERVER.md).
* **Memory** is a beyin vault (`~/.alice/kasa`, `alice/kasa.py`).
* **OpenAI-compatible servers** get their model settings detected (thinking, context window, tools, vision), with
  "Detect again" and "Set by hand" when the detection is wrong (#1227).
* **Interface languages** come from JSON files in `alice/locales/` (#453); English and Turkish ship.

### 1. The on-screen HUD engine

**How.**
* **A separate process:** the HUD is a separate, small process (`alice hud`). The core starts it and restarts it if it crashes. If the HUD crashes, ALICE keeps talking.
* **Window:** a transparent, frameless, always-on-top window drawn with tkinter. Win32 settings pass clicks through to the window below (`WS_EX_TRANSPARENT`, `WS_EX_LAYERED`), it takes no focus and doesn't show in the taskbar (`WS_EX_NOACTIVATE`, `WS_EX_TOOLWINDOW`). No new package needed.
* **Kept out of screenshots:** `SetWindowDisplayAffinity(WDA_EXCLUDEFROMCAPTURE)` keeps it out of screenshots. Otherwise, when ALICE looks at the screen it would see the arrow it drew and take it for a threat.
* **Messaging:** the core and voice mode send the HUD short commands over a local socket: `{"kind": "arrow", "clock": 4, "text": "SAM 12 km", "ttl": 3}`. The rest of the code only says "show"; the HUD knows how to draw it.
* **Elements:** arrow (clock direction), edge glow, label, card, frame (in screen coordinates), progress bar. Every element has a lifetime (ttl) and disappears when it runs out. Only a few elements show at once.
* **Settings and shortcut:** one shortcut hides it completely. The `[hud]` settings turn it on and off and choose which screen it draws on and how transparent it is.

**First step.** A test that draws a fixed arrow and card on the desktop. Then the same test with War Thunder in a borderless window, measuring focus and FPS.

**Done when.**
* In War Thunder, in a borderless window, the threat arrow shows at most 0.3 seconds after the data arrives.
* The game's FPS drops by no more than 2 percent, and focus never moves in an hour.
* The HUD doesn't show in ALICE's own screenshots.
* When the HUD crashes, the core restarts it within 5 seconds.

**Risks.**
* In exclusive fullscreen no window can be drawn over the game. The fix is to run the game in a borderless window. ALICE notices and says so once. If that's not possible, it stays voice-only in the game.
* Anti-cheat: ALICE doesn't inject code into the game or read its memory. It only draws its own window, like the Discord or OBS overlay. This line is firm.
* Several monitors and DPI scaling: coordinates have to be computed with Windows DPI awareness (this was already solved in the computer-use code).

### 2. Seeing missiles on screen

**How.**
* **Capture:** only in flight mode, only the small relevant area of the screen (the RWR display and the missile warning) is captured on the CPU 10 times a second (`mss`). The whole screen is never captured.
* **Recognition:** done with rules first: colour thresholds and template matching (`numpy`, OpenCV if needed; both are installed). The clock direction comes from the angle of the mark on the RWR circle. A blinking warning is confirmed over a few frames, so there's no single-frame false alarm.
* **Result:** added to the existing contact list as `missile: True`. That way today's "Missile! 4 o'clock, chaff" callout and the HUD arrow work without any change.
* **Settings:** the region's coordinates and colours may differ by aircraft or HUD layout. There's a one-off "calibration" command: ALICE shows the region on a screenshot and you confirm it.

**First step (done, 3 November).** Measured from Medal clips: War Thunder's RWR is turquoise, not red, and it warns in text (TRACK, LAUNCH, MSL on the circle). Instead of a colour threshold it uses a turquoise mask and word-level Windows OCR; since LAUNCH blinks about twice a second, capture is 6 frames per second.

**Done when.**
* At least 90 percent of missile warnings in recorded gameplay are caught.
* At most one false "Missile!" in an hour of normal flying.
* It is spoken at most 0.3 seconds after the warning shows on screen.
* It uses less than 3 percent of one CPU core and never touches the graphics card.

**Risks.**
* In exclusive fullscreen the capture may return a black picture. The fix is a borderless window, as for the HUD.
* If a game update changes how the HUD looks, recognition breaks. The night loop catches inconsistencies such as "I saw no missile in this match but the death log has one" and suggests recalibrating.
* The cockpit view and the external view use different displays. The first version starts with one view.

### 3. ALICE that writes its own tools

**How.**
* **The tool:** ALICE already has a plugin system (`~/.alice/plugins/`, see `docs/PLUGINS.md`). A tool it writes lands there as a plugin; the core code isn't touched. The new tool is `make_tool`: it takes the need and writes the plugin and its test.
* **Trial:** the test it wrote runs in the existing sandbox (a low integrity level on Windows): it can only write to a temporary folder, and it has a time limit.
* **Manifest:** the top of every plugin says what it will access (web addresses, folders, which app). ALICE shows that and a short summary of the code and asks for approval. Code that accesses something not in the manifest is rejected.
* **After approval:** the plugin is loaded. Its first uses are checked. A tool that fails three times switches itself off and goes to the night loop.
* **Record:** every tool it wrote stays on a list: when it was written, how many times it was used, its last error. You can ask "which tools did you write yourself?"

**First step.** An end-to-end trial with a small, harmless goal, for example "a tool that lists the games played last on Steam": the need, writing, testing, approval, loading and use.

**Done when.**
* ALICE notices a job it can't do, proposes a tool, writes it and passes its test in the sandbox.
* After approval it uses the tool in the same conversation and finishes the job.
* Without approval, no file enters the plugin folder.
* A broken tool doesn't crash ALICE.

**Risks.**
* This is the most sensitive item: an approved plugin runs inside ALICE with ALICE's permissions. So the approval screen has to be short and clear. Tools that change code, spend money, send messages or delete something ask for approval again on every use.
* The network is open in the Windows sandbox. So that no data is sent out during a test, tests are written with fake services wherever possible. A test that needs the network says so.
* The model may write a wrong or needless tool. If an existing tool or connection (connect) already does the job, no new one is written.

### Limits

* The data War Thunder gives is limited. Without reading the screen, "a missile is coming" is never certain.
* Every step that changes code, spends money, sends a message or deletes something happens with your approval. ALICE suggests, you decide.
* Features like screen recording and memory run only locally and under your control.

---

## Waiting on you (as of 6 November)

Kept as it was written on 6 November; some of these may have been done since.


* **The Google connections broke.** Permission for Google Calendar and 4 Gmail accounts expired, and the health report says so every day. `alice connect google_calendar`, and Settings → Setup → Add Gmail (with the same name). (Today both are in the Google
section of Settings → Connections → Services.)
* **Listen to missile seeing in a match:** "Missile! 4 o'clock", "Missile launched!", "You're locked!". Tell us if they come late, are missing or are wrong.
* **Speak for the real voice corpus:** use it normally for a few days and say "Alice ..." 20-30 times in a game; then `alice voice corpus label` (the unclear ones are played, y/n/m). Only then can the missed wake-up rate be measured.
* **A real click or typing job in Opera, and one download-and-install job from start to finish:** give it to ALICE by voice or in writing; tell us if something goes wrong.
* **Smartwatch:** the Gadgetbridge export still isn't connected (`[watch] export_path` is empty). Heart rate for the flight reports and the emotional-intelligence idea will come from it.
* **Discord feed:** the unfilled `ornek` ("example") feed from the template no longer runs (it errored every 5 minutes). If you want to watch a channel, give the channel ID and `DISCORD_BOT_TOKEN` in `~/.alice/feeds.toml`.

Vercel in the model list (it asks for a credit card) is in no chain and is only picked by hand; Ollama is only tried when everything else fails, and is skipped at once when it's off. Neither makes anything wait for nothing, so they were left alone.

---

<details>
<summary>Sources used in the research</summary>

* [Gemini TTS](https://ai.google.dev/gemini-api/docs/speech-generation) and the [style prompting guide](https://docs.cloud.google.com/gemini-enterprise-agent-platform/models/text-to-speech/prompting-guide)
* [Local TTS latency benchmarks](https://gigagpu.com/tts-latency-benchmarks/), [XTTS v2 emotion control](https://huggingface.co/coqui/XTTS-v2/discussions/19), [Chatterbox](https://github.com/devnen/Chatterbox-TTS-Server)
* [A guide to open-source Turkish TTS](https://www.ablt.dev/blog/turkish-tts/)
* [Groq Whisper free limits](https://spokenly.app/blog/free-speech-to-text-apis)
* [Training a custom openWakeWord word](https://github.com/briankelley/atlas-voice-training)
* [Gadgetbridge Huawei support](https://gadgetbridge.org/basics/topics/huawei-honor/) and the [Intent API](https://gadgetbridge.org/internals/automations/intents/)
* [DCS forum: multiplayer export](https://forum.dcs.world/topic/232566-multiplayer-export/)

</details>
