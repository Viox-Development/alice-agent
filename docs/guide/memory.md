# Memory

English · [Türkçe](tr/memory.md)

ALICE remembers what matters about you, your people and your work. Her memory is a folder of plain Markdown notes on your
computer, `~/.alice/kasa`. She looks things up there while you talk and writes down what is worth keeping.

> "Remember that my exam is on the 14th"\
> "What did we decide about the logo?"\
> "Forget my old address"

Nothing in it is hidden: open **Memory** in the app and read, change or delete any note.

## The Memory page

- **On the left**, the notes and folders. Drag to move, F2 renames, a right-click shows the rest.
- **In the middle**, the note, to read or to edit. Typing `[[` links another note.
- **On the right**, what links here, the outline and the tags.

| Keys | |
|---|---|
| Ctrl+O | open a note by name |
| Ctrl+P | commands |
| Ctrl+N | new note |
| Ctrl+E | read or edit |
| Ctrl+G | the notes as a graph |

The search takes words, `path:` and `tag:`. Deleted notes go to `~/.alice/backups/kasa-trash/`.

Short notes you dictate ("take a note") are a separate thing: [Notes](extras.md#notes).

## The nightly tidy-up

Once a day after 03:00, while the core runs, ALICE goes through her notes and fixes what is clearly safe: doubles, broken
links, old tasks. She changes eight notes at most and deletes none. When two notes contradict each other, she asks you in
the morning.

Every note is copied before. **Memory care** on the Memory page shows what she did, and **Undo this run** takes it back.
**Tidy now** starts it by hand.

She only ever takes back what she wrote herself that night, and never deletes a note.

## When notes disappear

If a great many notes vanish from one device at once, the others keep theirs and ALICE asks you on the Memory page:
**Keep them** brings them back everywhere, **Delete them** lets them go. What a device deletes for another one stays in
`~/.alice/sync/memory-trash/` for 30 days.

To put notes back from a copy (one of `~/.alice/backups/kasa-care/`, a day of `memory-trash`, or your own):

```bash
alice memory restore FOLDER           # says what it would do
alice memory restore FOLDER --apply   # does it
```

It overwrites nothing: a note that you have in another version stays, and the copy's goes next to it.

## Your projects

ALICE also knows the code projects on your computer, so "open my Unity project" is enough. She finds them herself in the
usual places. If one is missing, add its folder:

```toml
[projects]
paths = ["D:/Games/Unity"]
```

`enabled = false` in the same place stops the search.

## Turning it off

```toml
[memory]
enabled = false
```

She then remembers nothing beyond the chat. Your notes stay where they are.

## Good to know

- The engine behind it is [beyin](../../alice/beyin/README.md), which comes with ALICE. The notes are ordinary files, so
  Obsidian and other editors can open them too. The names of its folders are Turkish; the app shows them translated.
- If you use an [ALICE account](phone.md#away-from-home), the memory goes to the server only when you tick it
  on the **Cloud and phone** page.
