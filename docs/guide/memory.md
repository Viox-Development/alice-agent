# Memory and projects

Written from the "Hafıza, projeler ve takip" section of the Turkish guide ([docs/README.tr.md](../README.tr.md)) and
checked against `alice/kasa.py`, `alice/kasa_care.py`, `alice/tools/meta.py`, `alice/projects.py`,
`alice/app/static/kasa.js` and `alice/config.py`. The Turkish section predates the memory vault: the older memory
engine (rows in `memory.db`, conversation summaries, follow-ups and the daily "Dream" pass) is retired and no longer
runs. This page describes the current layout.

ALICE's memory stays on your computer.

## The memory vault

Lasting information about you, your people and your work is kept in a **beyin vault**: plain Markdown notes in
`~/.alice/kasa` (beyin's own state is in `~/.alice/kasa-state`). beyin is a bundled, MIT-licensed memory engine
(`alice/beyin/upstream`, see its [README](../../alice/beyin/README.md)); ALICE installs it into the vault on first use
and updates it when a new ALICE ships a new version (it needs Python 3.11 or newer).

- ALICE plays the part Claude Code's hooks play for beyin: at the start of a chat the companion notes (Core, rules,
  last session, threads, journal) arrive as context, every message can get context from the vault, an edit in the
  vault opens a "write a receipt" window, and at the end of a turn that changed the vault without a receipt, ALICE is
  reminded to write one before it finishes. The vault's own `AGENTS.md` protocol goes into the system prompt. This
  works in the app's chats, the terminal and the voice assistant; subagents and project agents don't get it.
- The `memory` tool runs beyin's commands: `context` to search, `note-read`, `note-edit`, `note-create`,
  `task-create`, `receipt`, and checks like `recap`, `triage`, `audit`, `lint`, `doctor`. Notes, tasks and receipts
  don't ask for approval (the vault is ALICE's own memory); changing beyin's settings, forgetting or undoing records,
  changing project scopes and reading a file from outside the vault always ask.
- Short notes you dictate ("take a note") go to the `notes` tool instead, and reminders at a set time to `schedule`.
- `[memory] enabled = false` turns it off: no vault and no `memory` tool.

## The Memory page

**Memory** in the app's side rail (under Create; `/memory` and an old link to Settings → Memory open it too, and the
phone has its own Memory view) opens the vault like Obsidian: a file explorer (drag a note onto a folder to move it,
right-click for actions, F2 renames), search (words, `path:`, `tag:`), tabs with a reading view and an editor (it saves
through beyin, which refuses to overwrite a note changed elsewhere; `[[` suggests notes), a graph view, and on the right
backlinks, outgoing links, the outline, tags and the local graph. Keys: Ctrl+O quick switcher, Ctrl+P commands, Ctrl+N
new note, Ctrl+E reading/editing, Ctrl+G graph. Renaming a note rewrites the `[[links]]` to it. A deleted note is moved
to `~/.alice/backups/kasa-trash/`. A ```` ```chartsview ```` block in a note is drawn as a chart.

## Memory care at night

While the core runs, once a day after 03:00 ALICE tidies its vault: it copies every note to
`~/.alice/backups/kasa-care/<run>/`, runs beyin's checks (near-duplicate notes, broken links and orphans, stale
tasks), and an agent with only the `memory` tool fixes what is clearly safe, changing at most 8 notes
(`[memory] care_limit`). It never deletes a note and decides nothing that needs you: a contradiction comes back as a
question (at most 3) in the morning. A run that changed more notes than the limit or deleted one is rolled back whole.
Runs are logged in `~/.alice/kasa-care.json`; the Memory page's **Memory care** panel shows them, has **Tidy now**,
and **Undo this run** puts a run back in one go.

## Projects

ALICE finds the projects on your computer by itself. It shallowly scans places in your home folder such as Desktop,
Documents, GitHub, source/repos and Unity, and on Windows the top folders of the other drives. It recognizes a project
from markers like `.git`, Unity (Assets + ProjectSettings, with its version), Godot, pyproject, package.json or .sln.
For each project it records the path, languages, GitHub address, branch, last commit and a README summary (tokens in
URLs are not written), so "open my Unity project" knows which one: the `projects` tool lists them, most recently
worked-on first (`list`, `find`, `info`, `rescan`). The list is in `~/.alice/projects.json` and is refreshed in the
background every 12 hours.

```toml
[projects]
paths = ["D:/Games/Unity"]     # add a folder it doesn't find
depth = 3                      # how many levels to descend below the roots
# other_drives = false         # Windows: don't scan the top folders of the other drives
# enabled = false              # no scanning at all
```

## Not leaving a job half done

If the agent stops while working with tools after saying "now I'll run the tests", or leaves unfinished steps on its
todo list, ALICE reminds it to carry on at most twice. It doesn't when the agent is asking a question, is in plan mode
or is in a voice conversation (`[agent] finish_nudges`, 0 = off).

## Experience on screen

`computer_task` writes the steps of each finished job to `~/.alice/computer_recipes.json`. When a similar job comes
up, the path that worked is given as a hint, and a failed attempt warns "don't go this way". Opening the same setting
a second time doesn't start the search from scratch.
