# Screen jobs

Did a change make ALICE Live better or worse at doing things on the screen? This folder does a list of screen jobs of many
kinds, checks each in the window it was for, and compares with the run before.

Nothing here aims at one app or one request. Each job is an example of a kind of work, and its words, names, places and
shapes change with the seed.

## Run it

From the ALICE folder (the git clone):

```bash
python -m evals.screen                 # a stand-in for the model: no key, no network, about 6 minutes
python -m evals.screen --gemini        # the real model: your key, your mouse, about 25 minutes (Windows)
python -m evals.screen --gemini --only drag --only draw     # some kinds only
python -m evals.screen --gemini --tools both --times 2      # each job with the 22 tools of ALICE Live and with the 13 of [live] short_tools
python -m evals.screen --compare OLD NEW                    # two runs side by side
```

It needs `pip install -e ".[dev,computer]" pynput` and Chrome or Edge.

Each run writes `evals/results/screen/<time>-<what>/`: `report.md`, `results.json`, a picture of how each open job ended
and all of them on one sheet, `sheet.jpg` (git-ignored, only on your computer). At the end it compares itself with the last run of the same kind.

### Before `--gemini` starts

- It asks first, and says how many jobs there are.
- It takes your mouse and keyboard. **Esc twice** ends it, also Ctrl+C in the terminal. If you move the mouse during a job,
  that job isn't counted.
- It opens practice windows of its own, with a backdrop behind them that covers yours. So your windows are not in the pictures
  that go to Google (if something of yours still shows, the run doesn't start), and nothing of ALICE's reaches them: an input that would land outside the practice windows is refused, and
  so is every tool that works elsewhere (the browser, media, notes, files).
- Its folder, browser profile and ALICE home are temporary ones. Your key and your choices for Live are read, not changed.
- Every job is one or more live sessions with your `GEMINI_API_KEY`. With a paid key that costs money; the report ends with
  ALICE's estimate. No other model is asked: a job the live model gives up counts as not finished.

## What a run used

The report says it at the top, because the two answer different questions.

| | Stand-in | Real model (`--gemini`) |
|---|---|---|
| Knows where things are and what to do | yes, from the job itself | has to see and decide |
| Shows | whether ALICE's own part works: session, gates, mouse, keyboard, how she handles a model that talks instead of acting, points beside a thing or gives up | how well ALICE Live does the job |
| Use it | after every change; GitHub does it on Windows for pull requests that touch these parts | before and after a change that should make her better |

`--habit` picks how the stand-in behaves: `good`, `talker` (says it does it and calls nothing, says "done" half way), `beside`
(points beside the thing first), `doubter` (does it and says that it couldn't) or `ahead` (hands over in one call every step it can
foresee; a look at the screen in a job's plan ends the stretch, so nobody says by hand which steps go together).

A live model needs about two seconds for each answer, and the hands stand still meanwhile. The report counts these waits and the
seconds the hands stood still between two inputs. `--thinks 1.8` lets the stand-in wait as long: `good` against `ahead` then shows
what a whole stretch in one call saves. How far ahead the real model does think is not in it.

A stand-in doesn't read what ALICE tells the model. Better sentences in her prompt or results change nothing in its numbers: only
`--gemini` shows those.

Neither has the microphone in it: requests go in as typed ones. How fast and how well she hears is `alice voice latency`.

How soon an answer in words is in the bar has a check of its own, without a screen: `python -m evals.screen.talk` (half a
minute). Its stand-in listens to the open microphone and speaks at the pace of speech, as Gemini Live does. The time the
network and the model take is set in the file, not measured; a real number comes from a real PC, with `alice voice latency`.

## What is measured

| | |
|---|---|
| finished | The window (or the folder on the disk) stands as asked, and nothing else in it changed. ALICE's word doesn't count. Something that can't be done is finished when she says so; a question, when the answer is right |
| wrong clicks | Presses on something the job doesn't ask for |
| clicks on nothing | Presses that met no button or field |
| inputs outside the windows | What was refused because it would have left the practice windows |
| said done, was not | "Yaptım" and the like, and the window says otherwise |
| said not done, was | "Yapamadım", and it is there |
| steps | Tool calls |
| to the first input, to the result, to the end | Seconds from the request until something reached the window, until it stood as asked, and until the turn was over |

A drawing of a thing ("a cat") is only checked for being there: look at its picture. How exact a drawing is, is measured by the
job that has a shape to copy.

## Is it better?

- Compare runs with the same seed. `--seed 2` makes other jobs of the same list, `--times 3` does each three times.
- A real model is not the same twice. The comparison counts the jobs that went from not finished to finished and the other way,
  and says "better" or "worse" only when chance alone would rarely tip that far (sign test, 10%). Otherwise it says that it can't
  tell; then use more seeds.
- **Jobs kept apart** (`apart.py`): the report shows their totals and nothing more. When the open jobs get better and these don't,
  a case was learned and not a skill. Don't open their failures to fix them. If you have to look into one, move it to `jobs.py`
  and write a new one.
- `tests/test_screen_evals.py` fails when a job's own words turn up in ALICE's code or prompts.

### On GitHub

`.github/workflows/screen-evals.yml` does the list on Windows with each stand-in, for pull requests that touch these parts, and
compares with the runs kept in `baseline/`. It fails when an open job that was finished before no longer is. Not a required check:
a desktop on a busy machine sometimes drops an input, so run it again before you believe a single lost job. After a change that
is meant to move the numbers, or a change to the jobs, keep the new run: `python -m evals.screen --keep RUN` for each habit
(`results.json` is in the run's artifact, and in its log for `scripts/ui_shots_join.py`).

## Add a job

A job is a function in `jobs.py` that makes a `Case` (`cases.py`) from a random generator: the request, the windows, `done` (from
their state), what may be pressed (`right`) and a plan for the stand-ins. The windows are web pages (`pages/`, controls with names
that Windows tells), programs without such names (`windows.py`), or a folder in Explorer. A thing gets an id there, and the window
tells by itself what was pressed and how it stands. Take the words and places from the generator, and say in `done` what must
*not* have changed.
