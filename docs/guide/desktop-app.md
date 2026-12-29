# The app

English · [Türkçe](tr/desktop-app.md)

Open ALICE from her icon or with `alice app`. She keeps running in the background when you close the window, so your
chat is where you left it.

## Around the window

**On the left** is where you go:

| | |
|---|---|
| **ALICE** | your main chat with ALICE |
| **Focus** | what she is working on, what waits for you, what is scheduled |
| **Prism** | documents, presentations, spreadsheets, web pages, designs and pictures she makes |
| **Memory** | [what she remembers](memory.md) |
| **Scenes** | chats of their own for one subject, with a name and a purpose |
| **Sessions** | earlier chats |

**On the right**, Ctrl+J opens a pane with two tabs. **Focus** lists the work. **This chat** shows the plan, every file
changed with its differences, how full the model's context is, and the browser.

**Ctrl+K** finds everything: chats, tasks, settings and commands.

## Write to her

Enter sends, Shift+Enter starts a new line.

- **`@`** adds a file or folder: `@src/main.py`.
- **`/`** lists the commands, for example `/plan`, `/model` or `/compact`. All of them are in
  [Terminal](terminal.md#commands-in-a-chat).
- **Files:** drop them on the window, paste them or press `+`. Nearly any kind works: PDF, Office, pictures, archives,
  sound, video. Up to 20 at a time, 512 MB each. Zip a folder first. Attached files stay in `~/.alice/attachments` for
  30 days, less if together they pass 5 GB (the oldest go first).
- **The microphone** writes down what you say.

Under the box you choose the **folder** she works in, the **model**, how much she **thinks**, and her
[**permissions**](permissions.md). Each chat keeps its own.

### While she is working

Keep writing. She reads your message at the next step and takes it into account. `/btw` asks something on the side
without touching the job. **Stop** ends it.

For work with several steps she keeps a **task list** under the steps and ticks it off as she goes. "Added task",
"Started task" and "Completed task" each get a line among the steps: click one for its description and its times. The
list stays with the chat when you close the app, and when a long chat is summarized.

Under your message you see whether it is **Queued**, **Delivered** or **Read**.

## Read her answers

- What she does is folded into one line, such as "6 steps". Click it to see each one. Ctrl+O always shows them.
- File changes appear as colored differences, commands with their output.
- When she needs your approval, a card asks. The keys 1 to 4 answer it.
- **Didn't like it** under an answer saves it as a [test case](coding.md#turn-mistakes-into-tests).
- **Report this answer** (the flag) is for an answer that is offensive or wrong. You choose a reason, see what will be
  sent and confirm; it goes to whoever runs your account server. Without one it stays on this computer, and ALICE says so.

## Go back

Press **Edit** under one of your messages to change it and send it again, or **Rewind** to go back to before it. Files
she changed with her file tools since then return to how they were. What a shell command changed can't be undone this
way.

## Focus

**Focus** is where the tasks are. Write a job in the line over the list and ALICE does it on the side. Each one shows its state and why it waits: your
approval, an answer, a limit, an error, or somebody else who has to act first. When a task is finished she says what proves it; you mark it
done. **Suggested** holds ideas of hers; nothing there starts until you start it, and one you dismiss stays away for two weeks.

Ask in the main chat "where do my tasks stand?" and she answers for all of them. "What did we talk about last week?" looks
through your earlier chats.

Anything with a time in it ("every morning at 9") becomes a [scheduled task](core.md#scheduled-tasks).

## Settings

Ctrl+, opens them. There are four groups:

| Group | Pages |
|---|---|
| **ALICE** | General, Models, Voice, Permissions and safety, Computer control, KAIROS, Tools, Shortcuts |
| **Automations** | Rules and tasks, Notifications |
| **Connections** | Services, Model keys and accounts, Cloud and phone |
| **System** | Health, Core, Usage, Activity |

Language, theme and text size are on **General**. Something you delete can be brought back with **Undo** for a few
seconds; for what can't be brought back, ALICE asks first.

## Keys

| Keys | |
|---|---|
| Ctrl+K | find anything |
| Ctrl+, | Settings |
| Ctrl+Shift+O | new chat |
| Ctrl+B, Ctrl+J | left side, right pane |
| Shift+Tab | next permission mode |
| Ctrl+O | show every step |
| Ctrl+Shift+B | let a running command go on in the background |
| Ctrl and + or − | larger, smaller |
| ↑ in an empty box | your earlier messages |
| Esc | stop, or close what is open |

Settings → ALICE → **Shortcuts** has the full list.

## Starting it another way

| Command | |
|---|---|
| `alice app --cwd <folder>` | start in a folder |
| `alice app --standalone` | without the background core |
| `alice app --window none` | only print the address |
| `alice shortcut` | make the desktop and menu entries again |

The window only talks to your own computer: it runs on `127.0.0.1` with a key that changes at every start.
