# Live and the live voice

What is behind the [ALICE Live](../guide/live.md) bar and "Hey Alice". The bar itself is `alice/app/live.py` with
`live.html`, `live.css`, `live-view.js` (what it looks like) and `live.js`; the voice side is in `alice/voice/`.

## How a request runs

The bar has a chat of its own with a short prompt and only the tools that work on a screen needs; other tools open by
name. A request can take four ways, the quickest first:

1. **No model.** `alice/voice/live_command.py` recognizes commands such as "aşağı kaydır", and `alice/reflex/target.py` a
   click on a named thing. The time and the date come from the computer's clock.
2. **The live voice model** (`[live] direct_voice`). While you talk, the sound goes to ChatGPT's live model, which picks
   the first step itself. The recording goes on beside it. With no answer within 4 seconds it is transcribed instead.
3. **The chat model** after speech-to-text. The connection to it is opened while you talk.
4. **The one live model** (`[live] one_model`), below.

A stop ("dur", "stop") is recognized without a model, and counts for the bar, a call and "Hey Alice" alike. Only one of
the three listens at a time.

## The one live model

One Gemini Live session gets the microphone as 16 kHz sound and the screen as pictures, and calls the tools
(`one_model.py`, `one_model_bar.py`; `one_alice.py` joins it with "Hey Alice").

- **Pictures** (`screen_feed.py`): at most one a second, only when something changed, and right after each step. After
  15 seconds of quiet none go out. For small text the model asks for a close-up with `look`.
- **What "that one" means** (`moment.py`): the names on the window are read when you begin to speak. If something else is
  in that place by the time of the click, the thing is looked for again.
- **"Done" needs a deed** (`deeds.py`): she says beforehand what should be there after a step and is held to it. A claim
  without a step behind it goes back to her before you see it.
- **Sessions** (`renew.py`, `kept_line.py`): Google ends a connection after 10 to 60 minutes and says so before. The next
  one opens in a quiet moment and the conversation goes on; the old one is closed first, as a session has one connection. A silent connection is kept for two minutes, because a free
  key counts sessions.
- **What it knows** (`live_mind.py`): one text of instructions, without the parts for tools it hasn't got. The service drops the
  oldest part of a session on its own, so what was asked, done and still open goes along with the next picture after that.
- **Thinking** (`live_mind.py`): `[live] one_model_thinking` sets the level for the models that take one. Such a session
  answers in several turns, and is over only when the service says it is idle.
- **A stronger model beside it**: in the bar it may ask a second Gemini model of the same key (`[live] one_model_advisor`) for a
  plan or a close read. The conversation doesn't wait for it, and after 12 seconds it goes on without.
- **Which tools** (`one_model.py`): the bar has `TOOLS`, plus `hand_over`, `rule`, `jobs` and `think`, 23 in all. With `[live] short_tools`
  it has `SHORT_TOOLS` and those four, 14: no internal browser, no `ui_elements`/`ui_act`, no shortcuts for YouTube, Spotify,
  media, weather, notes and `now`. `one_model_bar.py` then tells it to use the user's own browser and apps, the media keys, and
  `hand_over` for the rest. "Hey Alice" has a list of its own (`VOICE_TOOLS`) that this doesn't touch. `tests/test_short_tools.py` pins all three.
- **What waits and what lasts** (`one_model_bar.py`): `jobs` keeps requests that nobody has begun and goes along with each
  result, so an end with work left goes back to the model. `rule` needs the user's own words; the rules are kept in
  `~/.alice/standing_rules.json`. "Dur" clears the jobs and rests the rules until the next start.
- **The short list in Background**: a mouse of ALICE's own exists on Windows only. Elsewhere a `reflex`, `hands` or page step is handed
  over in code (`BarSession._for_main`), because the main model still has `ui_act` and `browser`. The mode belongs to the chat, so it holds for that model too.
- **Which model** (`live_models.py`): the newest one the key has that hears, sees and uses tools; at its limit, the next
  newest. `[live] one_model_name` fixes one.
- **Usage** (`live_usage.py`): `~/.alice/voice/live-usage.jsonl`, numbers only.

Work that isn't about the screen goes to the chat model.

`python scripts/live_screen_check.py` tests Google's models with drawn pictures: whether each one sees what a step
changed. It says first how many sessions it needs, and starts with `--yes`.

`python -m evals.mind` measures how much it understands and keeps in mind ([evals/mind](../../evals/mind/README.md)).

The two lists of tools are compared with `python -m evals.mind --gemini --tools both --times 3` (made-up windows, nothing is
clicked) and `python -m evals.screen --gemini --tools both --times 2` (Windows, it takes your mouse). No screen job has a Background case yet.

## "Hey Alice"

The wake word is found on the computer: speech detection, then a small Whisper model checks for the name. A model of your
own for [openWakeWord](https://github.com/dscripka/openWakeWord) can do it instead (`[voice] wake_model`). When a short
sentence has no name in it, Groq is asked once. `[voice] live_backend` picks ChatGPT's realtime model (through the
subscription proxy) or Gemini Live. When neither connects, the classic way (transcribe, model, speech) is used for five
minutes, and after a limit for an hour.

The live models are quick but weak at knowledge, so they have a `think` tool that asks the `brain` role. Which tools they
call themselves is in `[voice] live_tools` and `live_realtime_tools`.

ALICE tells her own voice from yours by comparing the microphone with what she plays (barge-in). `voice.log` says how
fast she went quiet. The format of that file is in [Voice log](../VOICE-LOG.md).

## Measuring

Each request is one line in `~/.alice/logs/voice-timing.log`. It holds times and model names, never words.

| Field | |
|---|---|
| `*_ms` | how long something took: upload, speech-to-text, the choice of a step |
| `*_at` | when something first happened after your last word: first data, first tool, first click, first words, the end |
| `see_act_ms` | from looking at the screen to the click that followed |
| `warm=1` | the connection was ready beforehand |
| `raced=` | a second model was asked beside a slow one, and which answered |

`alice voice latency` shows the median and the slowest tenth of each step, for the last 7 days or `--days N`.

## The user's own commands

A command file with a `phrases:` line can be said in the bar ([Customize](../guide/customize.md#commands)). What follows
the phrase becomes `$ARGUMENTS`.
