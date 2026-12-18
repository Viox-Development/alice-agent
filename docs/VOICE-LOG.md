# voice.log line format

`~/.alice/voice.log` is the voice assistant's diary: what was heard, whether ALICE woke up, what it answered and
what went wrong. People read it to debug misunderstandings, and some code parses it. This page lists the parts of a
line that code depends on, so a change to a log line doesn't quietly break a reader.

**If you change a log line that contains one of the markers below, or add a new line that could contain one by
accident, read the reader that uses it and run its tests.**

## The file

- Written by `voice_log()` in `alice/voice/assistant.py`. A few writers append to the same file directly or through a
  `log=` callback: `alice/computer_agent.py` (`log_line`), the Live sessions in `alice/voice/live.py` and
  `alice/voice/live_chatgpt.py`, phone calls in `alice/app/call.py`, and the voice start-up in `alice/core/cli.py` and `alice/voice/cli.py`.
- UTF-8, one event per line, appended. When the file passes 2 MB it is renamed to `voice.log.1` (the previous
  `voice.log.1` is replaced) and a new file starts. Readers only look at `voice.log`.
- Logging never raises: an `OSError` while writing is ignored, so the assistant keeps running.
- Log lines are plain English and are **not** passed through `_()`: the readers below match fixed words, and a
  translated line would stop matching.

## Line format

```text
2026-11-02 07:45:12 heard [groq] (direct): what is the weather today
└─── timestamp ───┘ └────────────── message ──────────────────────┘
```

- **Timestamp:** local time, `%Y-%m-%d %H:%M:%S`, then one space. Readers that filter by time or day parse the first
  19 characters, or match the date at the start of the line.
- **Message:** free text. Most messages start with where they came from (`live [model]`, `realtime`,
  `computer_task`, `call:`), or with the marker itself for the assistant's own lines (`heard`, `woke`, `no wake`).
- A tag in square brackets after the marker says which engine or model was involved: the speech-to-text engine
  (`heard [groq]`), the wake model and how long it took (`woke [base 0.42s, 0.80 wait]`), or the Live model
  (`live [gemini-...]`).
- `: ` (colon and space) separates the marker part from the spoken text. Text the user said comes after the first
  `: ` or the first `]: `, so keep any colon you add **after** the spoken text, never before it.
- ` | answer: ` separates what was heard from what ALICE said, on Live lines.

## Markers and the lines that carry them

| Line (current English form) | Written by | Read by |
| --- | --- | --- |
| `live [model] heard: TEXT \| answer: REPLY[ (tools)]` | `alice/voice/live.py` | evals, mood, anticipate |
| `realtime heard: TEXT \| answer: REPLY[ (tools)]` | `alice/voice/live_chatgpt.py` | mood, anticipate |
| `heard [stt]: TEXT` | `assistant.py`, after speech-to-text | evals, anticipate |
| `heard [stt] (direct): TEXT` (the wake model heard "Hey Alice") | `assistant.py` | evals |
| `heard (counted as noise) [stt]: TEXT` (a known hallucination) | `assistant.py` | evals (skips it) |
| `woke [wake model time]: TEXT` | `assistant.py`, wake word heard with Live ready | mood, night |
| `no wake [wake model time]: TEXT` | `assistant.py`, sentence without the wake word | mood |
| `chat heard: TEXT` | not written to the file: built in memory from typed chats | anticipate |

Phone calls pass the realtime session's lines through with a prefix (`call: realtime heard: ...`; `arama: ` in old
logs), so they are read like `realtime` lines.

## The readers

### `alice/evals.py`: `sayings_from_log()` (`alice eval --from-log N`, Settings → System → Activity → Advanced: the test set → "Add from voice.log")

Reads the whole file from the end and keeps sentences of at least two words, using `_LOG_RX`:

- `live \[[^\]]*\] (?:duyulan|heard): (.*?) \|(?: cevap:| answer:)`: the Gemini Live line. Only lines that start with
  `live [` match, so `realtime heard:` lines are not read.
- `(?:duyulan|heard) \[[^\]]*\](?: \((?:doğrudan|direct)\))?: (.*)$`: the assistant's speech-to-text line, with or
  without `(direct)`.
- A line containing `counted as noise` (or `gürültü sayıldı`) is skipped before the patterns are tried.

### `alice/mood.py`: `heard_lines()` (the player's mood, used by the sim hub in `alice/sims/hub.py`)

Reads the last 3000 lines and keeps those from the last 15 minutes (timestamp parsed from the first 19 characters):

- a line containing `heard:` (or `duyulan:`): the text between the marker and the first `|`;
- otherwise a line containing `no wake`, ` woke ` (or `uyandırma yok`, ` uyandı `): the text after the first `]:`.

`heard [stt]: TEXT` does not contain `heard:` (the tag sits between them), so mood reads the wake lines for those
sentences instead.

### `alice/night.py`: `false_wakes()` (the night report)

Reads the last 20000 lines and, for yesterday and today, counts lines that start with the day and contain ` woke `
(or ` uyandı `, both with spaces around them) where the text after the first `]:` doesn't contain a form of "Alice".
`FALSE_WAKES` (5) or more become a "false wake-ups" finding.

### `alice/anticipate.py`: `morning_habits()` (morning preparation)

Reads the last 4 MB together with the typed chats (`session_lines()`, which builds `chat heard:` lines), and matches
`_LINE`:

```text
^(\d{4}-\d{2}-\d{2}) (\d{2}):(\d{2}):\d{2} .*?(?:duyulan|heard)(?: \[[^\]]*\])?: (.*?)(?: \|(?: cevap:| answer:)|$)
```

The first sentence of each morning is sorted into topics. `heard [stt] (direct): ...` and
`heard (counted as noise) [...]: ...` don't match, because something other than the tag or the colon follows `heard`.

## Old Turkish markers

Lines written before #480 are in Turkish. The readers above still accept these forms, so an old `voice.log` keeps
working; new code writes only the English ones.

| English | Old Turkish |
| --- | --- |
| `heard:`, `heard [stt]:` | `duyulan:`, `duyulan [stt]:` |
| ` \| answer: ` | ` \| cevap: ` |
| `(direct)` | `(doğrudan)` |
| `counted as noise` | `gürültü sayıldı` |
| ` woke ` | ` uyandı ` |
| `no wake` | `uyandırma yok` |

## Words to keep out of other lines

Because the readers match substrings, a new line that happens to contain one of these is read as speech:

- `heard:` or `duyulan:` anywhere in the line (mood, anticipate). Write `transcript:` or `heard (...)` instead, as
  `realtime transcript:` in `live_chatgpt.py` does.
- ` woke ` with spaces around it, `no wake`, `uyandı`, `uyandırma yok` (mood, night).
- ` | answer: ` after a `heard:` marker (evals, anticipate use it to end the spoken text).

`tests/test_voice_log_readers.py` checks that each reader accepts both the English and the Turkish markers;
`tests/test_live.py` and `tests/test_live_chatgpt.py` check that the lines the Live sessions write are still read
(evals, mood and anticipate for Gemini Live; mood and anticipate for realtime).
