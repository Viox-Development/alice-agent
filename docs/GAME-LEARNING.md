# A session that learns the game by itself: research and design

Goal: whatever game you open, ALICE learns it while it plays. No game-specific knowledge goes into the code. Facts like
"the turn button is top right" or "Pick a construction is only a heading" were written by hand for the first Unciv
attempt; they are useless in any other game.

## Research

| Work | What it does | What we take from it |
|---|---|---|
| [Cradle](https://arxiv.org/abs/2403.03186) (RDR2, Cities: Skylines, Stardew Valley, Dealer's Life 2) | After every action it looks at the frame before and after and asks "did the action work, is the task done, and if not, why?"; the answers go into memory and a skill library. | Reflection also works per turn, not only per action. But Cradle's prompts are game-specific: moving to a new game means writing prompts by hand. We won't do that. Reported weakness: seeing unusual icons and art styles. |
| [ExpeL](https://arxiv.org/abs/2308.10144) | Extracts a list of natural-language "insights" from successful and failed attempts, and updates the list with ADD / EDIT / UPVOTE / DOWNVOTE operations. Model weights don't change. | Notes are not rewritten from scratch each time; they are updated with operations, and a wrong note drops out through votes. |
| [Experiential Reflective Learning](https://www.alphaxiv.org/abs/2603.24639) (2026) | After every attempt (successful or not) it extracts heuristics in the form "trigger condition + instruction", and during a task retrieves only the relevant ones. Better than ExpeL (56.1% vs 50.9%). Giving raw attempt logs as examples scores below even the baseline (46.4%). Heuristics drawn from failures help more. | A lesson = `when` (what is on screen) + `do`. At each step only the lessons that match the screen are sent. Distilled lessons, not raw traces. A failed turn yields lessons too. |
| [Cogito, Ergo Ludo](https://arxiv.org/abs/2509.25052) | Starts knowing no rules; after each episode it looks at the trajectory and updates a "rules knowledge base" and a "strategy playbook" (Minesweeper, Frozen Lake, Sokoban). | Rules (how the interface and the game work) and strategy are kept apart. |
| [AppAgent](https://arxiv.org/abs/2312.13771) / [v2](https://arxiv.org/abs/2408.11824) | In an unknown app it taps elements and compares the screen before and after to document what each element does; then it works from that document. | Exploration = a record of "what happened when I clicked this text". The code already keeps this in the trace; it is given to the LLM as evidence. |
| [Mobile-Agent-E](https://arxiv.org/abs/2501.11733) | After each task an "Experience Reflector" updates its Tips; when they pile up, a retriever picks only the relevant ones. | The same: tips that persist across sessions, plus selective retrieval. |
| [Voyager](https://arxiv.org/abs/2305.16291) | Grows a skill library from environment feedback and self-verification. | A "done" claim has to rest on evidence from the environment. |
| [Evidence-First Reflection](https://arxiv.org/abs/2608.24015) (2026) | Before reflecting it locates the action and the changed regions and filters out changes unrelated to the action; then it decides. +5.9 points on OSWorld. | The code extracts the evidence first (what appeared, what disappeared, which number changed), and the model looks at that. |
| Step verification ([EchoPath](https://arxiv.org/abs/2609.16635), [VLAA-GUI](https://www.emergentmind.com/topics/vlaa-gui)) | Saying "done" too early is the main failure; completion is tied to evidence visible on screen. Not every action makes a visible change. | The "done?" question is given what has changed since the start of the turn. No change is not an error by itself (there is already a two-repeat rule). |

The TypeSafe guide (`.claude/skills/typesafe-ai`): give Jev the facts your code already knows ("state facts your code
already knows"), keep unrelated fields out of the state, and keep the decision in code.

## Design

### 1. It writes its own notes (reflection)
At the end of every `turn`:
- **The code extracts evidence** (no LLM): for each step, the action, whether the screen changed, and the text that
  appeared and disappeared at that step; wasted actions (ones that changed nothing twice) and loops. These are hard facts.
- **The model updates the lessons**: it gets the current lessons plus the evidence, and returns ExpeL-style operations:
  `add` (trigger, do, kind; at most 3 a turn), `edit`, `confirm`, `contradict`. A lesson must rest on the evidence; the
  model can't make up a game event it didn't see, and a new lesson whose trigger isn't text seen on screen this turn is
  not taken.
- Lessons live in `~/.alice/games/<game>/lessons.jsonl`: `trigger` (text visible on screen when it applies, or empty
  for a general lesson), `do`, `kind` (ui | rule | strategy), `score` (an observed lesson starts at 1, a prior one at 0;
  confirm +1, contradict −2; it drops out below 0), `source` (seen | prior). At most 80 are kept; the lowest scored,
  oldest ones go first.
- A lesson that would have the game sign in, accept terms or consent, buy something or watch an ad is never saved; a
  game session leaves those screens to the user.
- After each turn a short summary goes to `turns.jsonl`; `notes.md` in the same folder holds notes written by the user
  or the brain model, always sent.

### 2. No ready-made notes; explore on the first launch
In a game with no notes, `start` gives the model the text on the first screen (OCR) and the game's name; the model writes
starting lessons from what it knows about the game and from the screen. These are marked `source: prior` (unverified);
they get stronger with `confirm` when the game bears them out, and drop out when it contradicts them. The Unciv notes are
gone from the code: `alice/reflex/game.py` holds no game knowledge.

### 3. Tell "done?" from what changed
In diff mode the agent compares the screen at the start of the step or turn with the current one, and adds a
code-computed field to Jev's state: `changes_since_start: {appeared: [...], disappeared: [...]}` (short, numbers
included). A turn counter, a year or the gold count shows up there whatever the game. The criterion for the `done`
question refers to this field.

### Selective retrieval
At each step the `notes` sent to Jev are: lessons whose `trigger` matches the text on screen (at least 60% of its words
visible), plus general (trigger-free) lessons, highest score first, at most 10. The next turn also gets a summary of the last three turns.

### Change without text (after Solitaire)
The first version answered "did the screen change?" from the text it read alone. In Solitaire it clicked the right spot
on the deck and a card turned over, but OCR doesn't read card faces, so it said "no change"; the repeat guard stopped it,
and reflection made up a wrong lesson ("you got lost in the menus"). The fixes:
- change is measured from the text **or** the picture (`image_changed`, at least 0.1% of the frame; a blinking cursor
  doesn't count);
- a coarse fingerprint of the picture goes into the loop key (drawing from the deck several times in a row is not a loop);
- the evidence says where a change without text happened ("picture changed at: top-middle");
- Jev gets the screen from the start of the turn and **a before/after crop of the largest changed region** (as in EFR;
  small changes such as a clock are filtered out), and instead of the abstract "is it completely done?" it is asked a
  single observable judgement: "is the requested change absent before and present now?". Live, after a card was drawn,
  this judgement went from 0.36 to 0.80; the threshold is 0.75.

### Learning the rules by playing (the Cogito, Ergo Ludo loop)
Jev is a judgement model, not a rules engine: "which card can be played?" needs rule knowledge and reasoning (in
Solitaire it clicked the 7♣ when the playable card was the 4♣). The brain model's general screenshot also scaled 3440
pixels down to 1366, so it misread the board ("we're still in the menu"). So the `game` tool was split into layers:
- `look`: the game window is read at full resolution by the image model (the vision role), which turns the board into text
  (card values, columns, numbers). The known rules go into the prompt so it knows what to watch for; no game knowledge is
  written into the code.
- `play`: board + rules + recent turns -> the planner (the brain role) picks a single legal move: what to do on screen,
  why (which rule), and what should change. If the move rests on a rule that isn't a lesson yet, it says so with
  `rules_new`; that is written as an unverified rule. Exploration may not get the rules from the game's name ("Microsoft
  Solitaire Collection" is a collection); the rules come from the board.
- Jev makes the move and stops after the first action that changes the screen (`stop_after_change`). For things that are
  not in the list there is visual dragging (boxes for the thing to drag and the place to drop it, each checked with "is it
  there?").
- Verification comes from the board: after the move it runs `look` again; reflection compares what was expected with what
  happened and returns `expected_happened`. The turn result is recorded from that (not from the number of clicks). If it
  happened, the rules it rested on are confirmed; if nothing changed, the move was illegal and the rule is corrected or
  dropped; if something else changed, the click missed, the rule stays and a UI lesson is written.

The main model recognises the game (the user's suggestion): at `start`, and at the first `play` when there are no rules
yet, the image model reads the window and the main model (the brain role) works out from that reading exactly which game
or mode is open ("Microsoft Solitaire Collection" is a collection; once the table is seen, it is clearly Klondike), and
writes the rules and the interface as unverified lessons. The recognised game goes into the notes; the rules go to Jev
first at every step and are confirmed or corrected while playing.

Live: in Solitaire, 3 of 4 `play` calls made a successful move (6♥ -> 7♣, 5♣ -> 6♥, A♠ to the foundation); the fourth
(4♣ -> 5♦) had in fact worked on the first click, but the old flow counted it as "couldn't do it" and wrote a wrong rule
("you have to drag"); verification from the board was added for that.

### Measurement
Verification is not done by looking at Unciv but with a second game and no notes at all.
