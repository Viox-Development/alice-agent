# Hard requests to ALICE Live

[evals/screen](../screen/README.md) asks whether a job on the screen got done. This asks whether the one live model
**understood and remembered**: vague words, several steps, a correction midway, "which one of these", something said ten
minutes ago, Turkish as people speak it.

```bash
python -m evals.mind             # without a model or a key, about a minute
alice eval --live                # the real models with your own Gemini key; it says the price and asks before it starts
```

```bash
python -m evals.mind --gemini --tools both --times 3    # the 22 tools of ALICE Live against the 13 of [live] short_tools
```

**The first one** plays a long talk against a stand-in that forgets the oldest part of a session, as the service does. It counts
which of eight things said earlier are still in front of the model, and how much it has to read for each answer. It can't say
whether a model understands: a stand-in understands nothing.

**The second one** asks the 25 requests of `cases.py` in three ways and puts them side by side:

| Way | |
|---|---|
| `before` | the instructions, tools and memory of 23 December 2026 (`before.json`) |
| `now` | today's |
| `now+low` | today's, with `[live] one_model_thinking = "low"` |

`--tools short` asks with the short list instead (`now/13`), `--tools both` with each, and names the requests that came out
differently with the tools that were called. The six requests of the kind "what a shortcut does too" (a video, a song, pause and
volume, the weather, a note, a form) are there for that. Handing the note over to the main model counts as right.

Seven requests were written last and kept apart (`--list` says only how many), to see whether a change helps more than the ones it was made
with. The report says how many of each kind came out right, how long the first answer took, and whether thinking is worth its time.

Nothing of yours is used: the windows are drawn, nobody clicks, and neither the key nor the requests are written anywhere but
`evals/results/mind/` on your computer (the key not even there). `--only`, `--way`, `--model` and `--times` narrow it or repeat it.
