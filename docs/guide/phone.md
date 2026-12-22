# Smartwatch and phone

Written from the "Akıllı saat ve telefon" section of the Turkish guide ([docs/README.tr.md](../README.tr.md)) and
checked against `alice/app/phone.py`, `android/app/src/main/java/com/hayatexe/alice/Updater.java`, `alice/app/call.py`, `alice/core/rules.py`,
`.github/workflows/android.yml`, `alice/app/apk_cert.py`, the phone interface (`alice/app/static/m.html`, `m*.js` and
`dm*.js`) and the Settings → Connections → Phone and devices page. The phone interface uses ALICE's interface
language (`[ui] language`, English or Turkish; before the first connection, the phone's own); the Android app's own
texts (notifications, setup) follow the phone's language.

## Smartwatch

The Huawei Watch GT 2 Pro has no heart rate broadcast of its own, so the data comes through Gadgetbridge on the
phone. There are two ways:

1. **Exported database (every few minutes):** turn on automatic export in Gadgetbridge, sync the file to the computer
   with a tool like Syncthing, and set that file or folder as `[watch] export_path` in `config.toml`. The core imports
   heart rate, steps, stress and SpO2 whenever the file changes. By hand: `alice watch import Gadgetbridge.db`.
2. **Live:** `alice phone` (or `[phone] enabled = true`) opens a bridge on the local network. An automation on the
   phone (Tasker, Automate, HTTP Shortcuts) can send the heart rate to `POST http://<computer>:8765/api/watch` with
   the header `X-Alice-Token: <token>` and the body `{"hr": 88}`.

`alice watch status` measures how often data arrives and says what is possible with that rate: live, every few
minutes, or rarely.

With watch data:

- You can ask "why was my heart rate high today?" or "how many steps did I take today?" (the `metrics` tool).
- If your heart rate stays above 125 for 10 minutes outside a flight, ALICE asks whether you are OK. It checks with
  the fast decision model first, to avoid false alarms.
- The flight report includes a heart rate chart.

## ALICE on the phone (Android app)

1. On the computer, open **Settings → Connections → Phone and devices** and turn on **ALICE on your phone** (or run
   `alice phone`; `[phone] enabled = true` starts it with ALICE, on port `[phone] port = 8765`). A QR code and an
   address appear, with **New key** under them. Without the small `qrcode` package the page offers **Install the QR
   code package**; until then type the address on the phone.
2. Scan the QR code with the phone's camera. The phone and the computer must be on the same Wi-Fi. If the app isn't
   installed yet, the page opens in the browser: **More → This phone → Install the Android app** (also in the menu
   behind your avatar) downloads `ALICE.apk` from the latest GitHub release
   (`https://github.com/Viox-Development/alice-agent/releases/latest/download/ALICE.apk`). Android asks for the
   "unknown sources" permission once.
3. Open the app and scan the QR code again (or choose "Open with ALICE" when the camera reads it).

The screens:

- **Chat / Tasks / Create** at the bottom, with the **Sessions and the computer** button beside them.
- **Chat:** the conversation with ALICE: adding images and files of any kind (the **+** button, or paste; a cloud
  chat too), the steps ALICE takes, files it sends as cards.
  Tapping the microphone (**Dictate**) turns on the phone's speech recognition; what you say is transcribed live and
  sent when you stop.
- **Tasks:** **All** (what waits for your reply and the work ALICE runs for you, agent teams and their projects
  included, as "Important" and "Can wait"), **Suggested** (jobs ALICE proposes; nothing starts until you start one),
  **Scheduled** (scheduled tasks) and **Waiting** (actions ALICE asks permission for, its multiple-choice questions
  and the projects' questions).
- **Create:** ask ALICE to make something (a document, a web page, a spreadsheet, a presentation, a data analysis or
  a design) and browse the files it made (sort, filter, search, list or grid).
- **Sessions and the computer:** two parts. **Computer:** live screen (tap: full size), lock/sleep/HUD/shut down
  right under it, CPU/RAM/GPU/temperature with small charts, the song playing, type/open/copy to clipboard on the
  computer and the open windows (tap: bring to front). **Sessions:** a new session, this chat's settings (permission
  mode, model, effort) and the earlier chats (long press: rename, pin, delete).
- **The drawer** (the button at the top left): **Everything** (your main chat, the same one as on the computer), your
  channels, **New channel** and **Archived** (tasks marked done).
- **The header:** ALICE's picture in the middle calls ALICE; **More** and your avatar (**Account and settings**:
  Settings, Appearance, Activity (the timeline of events on the computer), Automations, Health, Call ALICE, New chat)
  are on the right.
- **More:** today's summary; **Right now** with the Do Not Disturb and "Hey Alice" switches; **ALICE** with
  Automations, Notes, Health, **Settings** (the same pages as the computer's Settings window, with the same names),
  Chat history and Workflows; **This phone** with Model, Appearance, Connection and App.

Even when the app is closed, you get a notification when ALICE asks for permission, and **Allow / Deny** in the
notification answers it without opening the app. Important warnings from the computer (GPU too hot, disk full) and
projects' questions arrive as notifications too. For this the app stays connected in the background with a quiet
notification ("Connected · approvals and alerts show up here").

The address can't be used without its long token, which is kept in `~/.alice/phone-token` (`alice phone --new-token`
changes it; then scan again from **More → Connection** in the app). The connection is plain HTTP on the local
network, so open it only on a network you trust. Without the app the same page opens in the phone's browser; there,
voice input uses the phone's recorder.

### The interface inside the app

The app carries the phone interface itself (`scripts/bundle_phone_ui.py` copies `m.html`, its scripts, styles, fonts
and translations into the APK when it is built), so it opens at once, even with the computer off. It loads from the
app's own origin `https://appassets.androidplatform.net` and reaches its data through one `Backend` object
(`alice/app/static/backend.js`): ALICE on the computer, at home directly and away through the relay, or the ALICE
cloud (below), without changing the screens. The chat list, the chats you opened and the last state are kept on the
phone, so they stay readable when the backend can't be reached ("Not connected to the PC" / "...the cloud"). A text
message written then waits in the phone's outbox ("queued · will be sent", with a Cancel) and goes out by itself, once
and in order, when the backend is back; each carries a `client_message_id` so the server never takes it twice.
Signing out of the ALICE account, or pairing the app with another computer, deletes all of this from the phone (the kept
chats and any message still waiting in the outbox). When the
computer's ALICE is older than the versioned API below, or the phone goes through the ALICE account to a computer, the
app opens the computer's page as before.

### The cloud

After signing in to the ALICE account and being approved, the phone asks which to use: "Cloud — works with every
computer off" or one of the account's computers (the cloud is the default when the account has no computer yet; the
choice is in Account → Choose the computer). The bundled UI then gets `window.ALICE_BACKEND = {kind: "cloud", ...}` and
asks `https://cloud.alice.invalid/api/v1/<op>`, an address the app answers itself (`CloudWeb.java`): it signs each
request with the phone's device keys, like every account call, and sends it to `<server>/v1/app/api/v1/<op>`
(`hello`, `sessions`, `state`, `history`, `events`; `new`, `resume`, `send`, `stop`, `upload`, `session/delete`). The keys and tokens never reach the
page. Messages can carry pictures (up to four, each scaled down on the phone to fit 700 KB) and files of any kind (up to 20, 100 MB each); projects, calls and the computer's other pages aren't in the cloud yet.
With the app closed, a cloud reply comes as a notification, and so does a cloud turn that failed (no model set up,
no model could answer, an error on the server), in the reply's place.

A file attached to a cloud chat goes to the account's server and from there into the chat's own folder (`attachments/`),
where ALICE reads it and works on it with her tools; a file whose message is never sent goes after 3 days.

A cloud chat's files live in its own folder on the server. The folder stays while the chat does: deleting the chat
(long press, Delete) deletes its folder too, and a chat that has had no command or file step for the server's
`workspace_keep` time (3 days by default) loses its folder while the chat itself stays in the list. Push work that
should stay longer with git; when a later message finds the folder emptied, ALICE is told and says so instead of
building on files that are gone. See [the server's cloud workspaces](../SERVER.md#cloud-workspaces).

### The app's API

The app talks to the computer through a versioned API: `/api/v1/<name>` answers exactly as `/api/<name>` and adds an
`X-Alice-Api-Version` header. `GET /api/v1/hello` is the handshake: `api_version`, `api_versions`, `min_app_version`
(the oldest app this ALICE works with), `core_version` and the interface language. An app older than
`min_app_version`, or one that speaks none of `api_versions`, asks to be updated instead of failing. The app's own
interface (`https://appassets.androidplatform.net`) may call `/api/v1` across origins with its key in a header
(`X-Alice-Token` or `Authorization: Bearer`); other sites can't, even with the key, and the unversioned `/api` stays
same-origin, for the computer's own pages. `ALICE_APP_ORIGINS` (comma separated) allows more origins, for a
development copy of the bundled interface.

## Calls

ALICE's picture at the top of the screen (or **Call ALICE** in the avatar menu) calls ALICE, and ALICE can call you too ("call me in half an hour", a
reminder, a job it should tell you about when done). On an incoming call, if the app is open, the call screen opens
and rings; if it is closed, a full-screen "ALICE is calling" notification appears on the lock screen (**Answer /
Decline**); unanswered after 45 seconds, it becomes a missed call. During the call the phone's speech recognition
listens (your words are transcribed live) and sends what you said to the computer when you stop; ALICE's answer is
turned into speech on the computer sentence by sentence and played on the phone, so it starts talking before the
whole answer is ready. Tapping the picture in the middle while ALICE is talking makes it stop and listen. The call is
saved as a separate chat with all of ALICE's tools available; if something needs permission, the approval card
appears on the call screen. Saying "görüşürüz" or "kapat" (bye, hang up) makes ALICE say goodbye and hang up. If the
computer can't produce speech (no key or quota), the phone reads the sentence with its own voice. There are Mute,
Type (for places where you can't talk) and Hang up buttons. The phone's browser doesn't allow the microphone over
plain HTTP, so calls work in the Android app.

## Updates

The app updates itself from GitHub Releases, without the computer: it reads the latest **published** release (never a
draft or a pre-release), compares its build number (`ALICE.apk.json`) with its own, downloads `ALICE.apk` straight
from GitHub, checks its SHA-256 against `ALICE.apk.sha256` (and GitHub's own checksum) and installs it with Android's
package installer. It looks when it starts and once a day; a failure is kept with its reason and shown once, and the
next look is the next day (no retry loop). **More → App** shows the current and the new version, the size, a link to
the release notes, the download's progress or the error, a button to update or try again, and the update log. On
Android 12 and later it installs without asking; the first time, the "install apps from this source" permission is
asked once (the button opens that setting). The screens are inside the app, so they update with it; ALICE on the
computer updates on its own, and says through its hello (`min_app_version`) when it needs a newer app.

The release workflow (`.github/workflows/android.yml`) attaches `ALICE.apk`, `ALICE.apk.sha256` and `ALICE.apk.json`
to every published `vX.Y.Z` release (also `-alpha.N`, `-beta.N`, `-rc.N`; apps only take the latest release that
isn't a pre-release); pull requests that touch the app, the phone interface or its translations only build and test
it. Before attaching, it checks with `python -m alice.app.apk_cert` that the new APK is signed by the same key as the
published one, so phones can't be handed an update they would refuse. For the latest release it still writes the
`android-apk` branch for apps from before this change, which read it, so they reach the first app that updates itself
from Releases. The computer no longer serves the APK.

Android updates an app only with a version signed by the same key. The key lives in GitHub under Settings → Secrets and
variables → Actions: `ALICE_KEYSTORE_B64` (base64 .jks) and `ALICE_KEYSTORE_PASSWORD`, plus `ALICE_KEY_ALIAS` if the
key name isn't `alice`. Without these the APK is built but not published to phones.
