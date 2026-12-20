# Permission modes and safety

Written from the "İzin modları ve güvenlik" section of the Turkish guide ([docs/README.tr.md](../README.tr.md)) and
checked against `alice/permissions.py`, `alice/guard.py`, `alice/sandbox.py`, `alice/tools/shell.py`,
`alice/actionlog.py` and `alice/cli.py`.

- **plan:** only reads and researches. Everything that changes files, runs commands or touches the screen is refused;
  ALICE writes a plan and waits for your approval.
- **ask:** everything except reading asks for approval.
- **auto** (default): editing files, running commands and mouse/keyboard are allowed. Dangerous patterns such as
  `rm -r`, `Remove-Item -Recurse`, `del /s`, format, the registry, shutdown/reboot, `git push --force`,
  `git reset --hard`, `git clean -f` and `curl | sh` (or `irm | iex`), writing to system folders such as `C:\Windows`,
  `Program Files`, `/etc` or `/usr`, and messages to other people ask for approval. Deleting build output a project
  makes again (`build`, `dist`, `node_modules` inside the project) doesn't ask.
- **yolo:** asks nothing; `deny` rules still apply.

Switch with `--mode`, `/mode`, Shift+Tab, or `permission_mode` in `config.toml`.

In the app every chat has its own mode. The mode you pick in a chat (its pill on the computer or the phone, or `/mode`)
changes only that chat, is saved in the chat's session file and stays after a restart or an update; the computer and the
phone show and use the same mode for the same chat. The chat's tasks follow it: a task without a mode of its own has the
chat's, and one ALICE picked a mode for stays capped by it. New chats start with Settings → Permissions and safety →
Default permission mode (`default_permission_mode` under `[agent]`, kept on this computer only; when it is empty, the
older `app_permission_mode`, then `permission_mode`). Plan mode is not kept; after a restart the chat is back in the
mode it had before it. The terminal and voice keep starting with `permission_mode`.

## Messages to other people are always asked about (except in yolo)

Sending a Discord message, writing on WhatsApp, an Instagram DM or a Gmail email are in their own risk class
(`send`). Unlike a file edit, a sent message can't be taken back, so these ask for approval in `auto` mode too, are
never done in `plan` mode, and are refused in background jobs (when you are not at the computer). The approval card
says the message will go to someone else. Actions that control your own devices, like play/pause on Spotify, are not
in this class. A connection marks an action with `sends = true`, and an app recipe lists the flows that send
(`sends = ["send"]`); to turn the extra question off everywhere, set `[agent] confirm_outward = false`.

## A log of everything sent on your behalf

Every action that reaches someone else is written to `~/.alice/actions.jsonl` with the message itself: sent, rejected
by you, blocked in plan mode or failed. `alice log` shows it in the terminal, and Settings → System → Activity shows it
in the app; in a chat you can ask "who did you write to today?". The log never leaves your computer.

## Outside content

Web pages, emails and messages can carry instructions meant for ALICE. Their text reaches the model marked as outside
content, and in a turn that read such content, running commands, writing outside the working folder and sending
messages ask for approval even in `auto` (even with `confirm_outward = false`); a rule without a pattern
(`"run_command"` alone) doesn't skip that question. Your next message resets it. `[agent] taint_guard = false` turns
it off (not recommended); Settings → Permissions and safety → Outside content has the switch.

The command sandbox (`[agent] sandbox`, default `auto`) runs commands in such a turn in a sandbox instead of asking:
the command can read everywhere but writes only to its own folder and the temp folder (Windows: low integrity level;
Linux: bubblewrap; macOS: sandbox-exec). `on` sandboxes every command, `off` never; `sandbox_network = false` cuts the
network inside it on Linux and macOS.

## Approvals in the terminal

Answering `a` to an approval question allows that tool for the rest of the session (except dangerous patterns);
`p` (and "Always allow in this project" on the desktop app's approval card) writes a rule to the project's
`.alice/permissions.toml`. The allow rules in that file count only while it is as ALICE wrote it: a file changed by hand
or by a cloned repository keeps its `ask` and `deny` rules, but its `allow` rules are ignored until you approve them
again. Settings → Permissions and safety → Permission rules lists them, approves such a file and deletes rules.

## Agents ALICE starts ask ALICE first

Subagents (`task`), project agents (`team`) and workflow agents bring their permission questions to ALICE before they
come to you, so background work doesn't stop while you are away:

| ALICE's mode | A child's question |
|---|---|
| `yolo` | passes (deny rules still apply); a child ALICE started in `ask` on purpose goes to ALICE's model |
| `auto` | ALICE's model answers allow or deny with a reason, and shows it in the chat; a step that can't be undone or goes outward and that you didn't ask for comes to you |
| `ask`, `plan` | comes to you |

If no model can answer, the question comes to you. `child_permissions = "user"` under `[agent]` sends every question to
you, as before. A child's own `permission_mode` (see the `task` tool) is never more permissive than ALICE's current mode,
and follows it when you lower it.

## Irreversible screen actions wait for your Now

When ALICE works on the screen, every click, key and typed text passes a safety gate first. Scrolling, reading and
plain typing go through at once. A step that cannot be taken back stops and shows a confirmation pill: a click on
**Send**, **Pay**, **Buy**, **Delete**, **Publish**, **Accept** or **Sign out**, keys that close or delete for good
(Alt+F4, Cmd+Q, Shift+Delete, Ctrl+Shift+Delete), text typed into a password, PIN or card field, and a plain **OK**
or **Yes** in a dialog about deleting, paying or sending (a quick System One check decides those).

The pill names the step, frames its target on the HUD and counts down from 10 seconds. **Now** does it, **Cancel**
stops it, and when the countdown runs out the step is cancelled, never done. This holds in every permission mode,
yolo included; it is skipped only when you yourself asked for the step ("send the message", the reflex tool's
`allow_irreversible`). Where nobody can answer (a voice turn, a run you started and left), the step is cancelled and
ALICE tells you what it was about to do.

## Why auto is the default

Full access is convenient, but a free model that misunderstands and deletes the wrong folder can't be undone; `auto`
almost never asks during normal work. For no questions at all, use `--yolo` or `permission_mode = "yolo"`.

## Emergency stop

`Ctrl+C` stops the current job. Moving the mouse to the **top-left corner** of the screen stops mouse/keyboard
control at once (pyautogui failsafe).
Pressing **Esc twice within a second** stops screen work everywhere and lifts every key and mouse button ALICE holds
(`[safety] kill_switch`).

## Before screen work: readiness

`alice doctor --computer-use` (and the **Computer use** row on Settings → System → **Health**) checks what screen
control needs on this machine and says where to turn on what is missing: Screen Recording, Accessibility and
Microphone on macOS; UI Automation, an "as administrator" window ALICE cannot type into, and microphone access on
Windows; an X11/Wayland session, AT-SPI and the GlobalShortcuts portal on Linux; plus the kill switch, whether the
chat model sees screenshots, the HUD and the app exclusions below. Reflex and `computer_task` run the same check
before they start (well under 200 ms) and stop with the fix instead of failing halfway. `--json` prints it for a bug
report; the exit code is 1 when something is missing.

## Apps ALICE never sees

```toml
[safety]
never_capture_apps = ["1Password", "KeePass"]   # blacked out of every screenshot, screen tasks on them are refused
private_target_only = ["Signal"]                # seen only when the task names it ("reply in Signal")
debug_trace = false                             # true: keep raw recordings (recent voice audio) for debugging
```

A name matches part of the window title or the program name. Every screenshot ALICE takes passes one place that
paints these windows black before anything else sees the picture (computer use, Reflex, live voice, the HUD, the
timeline). Where the windows on screen cannot be listed (Linux without `wmctrl`, macOS without pyobjc), only the
window in front is checked and the whole picture is blacked out when it is excluded; the readiness check says so.
The first screenshot that goes to a model provider shows which provider receives it.

Raw audio and screenshots are not written to disk unless `debug_trace = true` (or `[voice] keep_recent_audio` /
`corpus` are turned on by hand).
