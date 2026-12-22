# Desktop app

Written from the "Masaüstü uygulaması" section of the Turkish guide ([docs/README.tr.md](../README.tr.md)) and checked
against `alice/cli.py`, `alice/app/host.py` and `alice/app/static/`. The interface is written in English and also
comes in Turkish: pick it in Settings → General → **Language / Dil** (`[ui] language` in `config.toml`). The names
below are the English ones.

## Opening it

`install.ps1` puts an **ALICE** shortcut on the desktop and in the Start menu (you can also press the Windows key and
type "ALICE"). Double-clicking it opens the app without a console window.

- `alice app` opens it by hand, `alice shortcut` recreates the shortcut.
- The app lives inside the background core (`alice core run`): `alice app` opens a window on the running core, and
  starts the core first if it isn't running. So the window opens at once and the chat is where you left it. Closing
  the window doesn't stop the core; when the core stops, the window closes, and when the core restarts for an update,
  the window comes back on the new core.
- `alice app --standalone` (or `[app] in_core = false` in `config.toml`) runs the app in its own process, the old way.
  `--cwd <folder>` (starting folder), `--mode` (permission mode), `--port` (fixed port) and `--window none` (only print
  the address, no window) also start it that way.
- Without a folder, ALICE opens `[app] workspace` from `config.toml`, else the last folder used, else
  `Documents\ALICE` (created if missing).

![Start screen](../screenshots/en/start.png)

## Look

Neutral surfaces, the Geist typeface for text, Source Serif 4 for page titles and large figures, and Geist Mono for
code and paths. Settings → General → Appearance sets the **Theme** (System, which follows your computer's light or dark
setting, Light or Dark) and the **Text size** of the chat. On a phone that opens the desktop address, ALICE switches to
the phone interface by itself.

## Getting started

If no key has been entered or the core is not running, an empty chat shows a three-step card: Connect a model,
Measure the models, Start the core. Each step is read from the real state, and the card disappears when all three
are done.

## Choosing a folder

Click the **Working folder** pill under the input box. The **Computer** tab has Places on the left (home, desktop,
documents, downloads, GitHub and the drives) with Recent folders below them. Click through folders and press **Work
here**; no typing of paths. The same window can search the open folder, show hidden folders and create a **New
folder**, and its **GitHub** tab can clone a repository.

## Left rail

- **Everything:** the main chat that ALICE opens at start.
- **Tasks:** standing tasks and what waits for you.
- **Create:** documents, presentations, spreadsheets, web pages, designs and data analyses that ALICE makes.
- **Memory:** ALICE's memory vault ([memory.md](memory.md)).
- **Channels:** chats with a name, a purpose and a colour; **New channel** makes one.
- **Sessions:** past chats, with **Show all** and a filter (All chats, Working now, Pinned, This folder).

The **⋯** menu on the rail opens Automations (rules, scheduled tasks, notifications), System (health, core, usage,
activity) and Connections (services and keys). The gear (Ctrl+,) opens Settings, and the account sits at the bottom.

On Settings → Automations → Rules and tasks one box takes both: write what to watch for or what to do and when, and
ALICE shows whether it understood a rule or a scheduled task before you save it. Edit on a rule or a task puts its
sentence back in that box, and Save replaces it (a task that now reads as a rule moves to the rules, and back). Settings
→ System → Usage shows today or the last 7 days, a bar per day for the week, and each subscription's quota as measured on
Model keys and accounts.

Deleting in Settings works one way everywhere. A rule, a task, a hook, a note or a report schedule goes at once, and the
message at the bottom has Undo for a few seconds, which puts it back where it was. A key, a custom server, an account
or the voiceprint can't be put back, so Settings asks first.

## Input box

- Enter sends, Shift+Enter starts a new line.
- `/` opens the command list, `@` opens file and folder suggestions. With `@src/main.py` the file's content goes to
  the model together with the message.
- Attach files with `+`, by dragging them in or by pasting them (Ctrl+V): nearly any kind, up to 20 with one message
  and 512 MB each. ALICE sees pictures; reads what is inside PDF, Word, Excel, PowerPoint (also the old `.doc`, `.xls`
  and `.ppt`), OpenDocument, RTF, EPUB, e-mail, notebooks and text in any encoding; and gets the list of files in an
  archive. She gets the path of any other file (sound, video, a database, a program) and works on it with her tools.
  A scanned PDF goes as pictures of its first pages. A folder has to be zipped first.
- An attached file is copied to `~/.alice/attachments` and kept for 30 days (at most 5 GB in all, the oldest go first).
  Attaching never runs, opens or unpacks it. Its content counts as coming from outside: in that turn ALICE asks before
  she runs a command, sends something or writes outside the working folder, as after reading a web page
  ([permissions.md](permissions.md)).
- A message written while ALICE is working goes into the running job: ALICE reads it at its next step, without
  stopping, and answers at once with a short reply (`[agent] quick_replies`). A slash command or a file waits until
  the job is done. `/btw <question>` asks a side question that neither interrupts the job nor goes into the chat.
- Under the box sit the **Working folder**, **Model**, **Thinking** and **Permissions** pills (Shift+Tab cycles the
  permission mode: Plan, Ask, Automatic, Full access), and the microphone for dictation.
- In the Thinking menu, the line of the model in use has **Detect again** and **Set by hand** for that model's
  thinking, context window, tools and images ([keys.md](keys.md)).
- The model, the effort and the ultracode switch belong to the chat: changing them in one chat leaves the others
  as they are, and a reopened chat gets its own back, in its own folder. A new chat starts with the **Default model**
  (Settings → Models, `[agent] default_model`; empty means the automatic order) and the permission mode in
  `[agent] default_permission_mode`, in the folder the previous chat was in. ALICE Live has no model menu: it always
  answers with the models of Settings as they are now, and with another one when that model can't.
- A model picked for a task while it is working waits for its current turn to end, so no model call or tool step is
  cut in half: the task's chat says the change is pending, a later pick replaces it, and the same task goes on with the
  new model from its next turn. ALICE does the same when she moves a running task to another model. A change still
  waiting when the app closes is applied when the task is opened again.
- Throwaway files ALICE makes for itself (helper scripts, commit messages, logs) go to `~/.alice/tmp`, not your
  folder; files there older than two weeks are deleted when ALICE starts.

## Chat

- Answers stream in. If the model sends reasoning text, it appears as a collapsible "Thinking" section.
- Tools that run one after another are grouped under a single "N steps" line; click it to open the steps. Ctrl+O
  shows tool details expanded (also in Settings → General → Chat).
- **Editing a message:** press Edit under a message you sent, or double-click it. The message turns back
  into an input box; Enter or Send rewinds the conversation to before that message and sends the new text. If ALICE
  is working, it is stopped first. Changes made by the file tools after that message are undone. Esc cancels.
- A message you send while ALICE works, in a chat or to a task, shows its state under it, on the computer and the
  phone: **Queued** while it waits for the running step, **Delivered** once it is in the conversation the model is
  sent, **Read** once a model answer that included it has come back, and **Not delivered: the work stopped first** when
  the work stopped before taking it in. Read means the model has seen it, not that it has done what it says. A page
  opened later shows the same states; a message resent by the phone after a lost connection is not added twice.
- File edits open as colored diffs with line numbers. Commands are shown in a terminal view with their exit code.
- Code blocks are syntax highlighted (Python, JS/TS, PowerShell, bash, JSON, CSS, Lua, SQL, the C family...).
- When ALICE keeps a plan, the task list is drawn with a progress bar, and the current task sits above the input box
  while the job runs.
- An action that needs approval shows a card in the chat: **Allow**, **Always allow in this session**, **Always allow
  in this project** and **Deny**; keys 1-4 answer it too. A question card's answers take keys 1-6.
  "Always in this project" writes a lasting rule (`.alice/permissions.toml`, e.g. `run_command(git status*)`); it is
  not offered for dangerous actions or ones that reach other people.
- Every job ends with a one-line summary: duration, number of tools and changed files.
- Code blocks and answers have a copy button; an answer also has "Didn't like it".

## Right pane

The pane on the right has two tabs; Ctrl+J shows or hides it on the tab used last.

- **Tasks:** All, Suggested and Scheduled tasks, with "Add a task, ALICE handles it" at the bottom. Each task ALICE
  runs shows its state and, under it, why it waits or stopped (your approval, an answer, its usage limit, the step
  limit, an error) or else the last thing it really did and when. A running task with no step for 15 minutes says so
  and stays Working; a task whose end was never recorded says "Ended, outcome not recorded" instead of Ready for
  review. The phone's Tasks page shows the same.
- **This chat:** the plan, **Changes** (every file changed in this session with its +/− counts; each file's
  diff can be opened and undone file by file), **Context** (how full the model's window is, model, mode, folder, git
  branch), the browser, pull requests and the agents working in the chat.

## Go to (Ctrl+K)

One search window for chats, channels, tasks and pages, Settings pages included; once you type, it also finds
commands (theme, model, permission mode, compact and the like). Ctrl+Shift+P opens the same window.

## Settings (Ctrl+,)

The Settings window has four groups:

- **ALICE:** General (language, theme, text size, working folder, tool details, side panel, BUDDY, updates), Models,
  Voice, Permissions and safety, KAIROS, Tools and Shortcuts.
- **Automations:** Rules and tasks, Notifications.
- **Connections:** Services, Model keys and accounts ([keys.md](keys.md)), Phone and devices.
- **System:** Health, Core, Usage, Activity.

On the phone, the same pages are under More.

## Shortcuts

Ctrl+K or Ctrl+Shift+P Go to, Ctrl+, Settings, Ctrl+B sidebar, Ctrl+Shift+O new chat, Ctrl+J right pane, Ctrl+O tool
details, Ctrl+Shift+E widen or narrow the chat, Ctrl+Shift+B move the running command to the background, Ctrl +/−
zoom (Ctrl+0 resets; ALICE's window remembers it, a browser does its own), ↑/↓ earlier messages when the box is empty, Esc stop or close a menu. Settings → Shortcuts lists
them with the quick bar's keys and every slash command.

## Rewinding

- Every message has **Edit** and **Rewind** under it. The conversation goes back to before that
  message.
- Files ALICE changed or created with its file tools after that message return to their earlier state. Changes made
  by shell commands can't be tracked.

## Sidebar

New chat (Ctrl+Shift+O), search and the Sessions list. Each chat's "⋯" menu can rename (F2 or double-click), pin or
unpin, export as Markdown and delete. Ctrl+B hides and shows the sidebar.

A running command shows up in the status bar: a click (or Ctrl+Shift+B) moves it to the background, and ALICE goes on
working. Stop, a message you send and the command's timeout do the same instead of killing it; the chat is told when the
command ends. Commands in the background are stopped from the same place. `[agent] background_commands = false` turns
this off.

## Status line

The model that answered, context usage and today's request count. Hovering shows the decision engine, the git branch
and the session time as well.

## Window and security

The window opens with the first of these that works: a real app window with pywebview (Edge WebView2 on Windows),
else Edge or Chrome in app mode without an address bar, else the default browser. The interface runs only on
`127.0.0.1` and requires a random token that changes on every start, so another site open in the browser can't send
ALICE commands. Model output is cleaned with DOMPurify before it is shown.

![Chat: ALICE runs a failing test, fixes the code and runs it again](../screenshots/en/chat-light.png)

![Command palette](../screenshots/en/palette.png)

![Settings](../screenshots/en/settings.png)
