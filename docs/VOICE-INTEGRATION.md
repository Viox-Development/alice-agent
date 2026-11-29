# Wiring Jev into agent harnesses: what others do and what ALICE took from them

## Sources
- **TypeSafe, [Jev with coding agents](https://docs.typesafe.ai/introduction/coding-agents.md)**: Jev is not the agent's model;
  it writes no prose or code and does not chat. It returns fast, calibrated probabilistic judgments; the decision and the
  flow stay in code. Patterns: routing, pre-action checks (gating), scoring, and typed answers instead of "return JSON"
  prompts.
- **[jev-mcp](https://github.com/legostin/jev-mcp)** (a browser for Claude Code / Codex):
  - it sits outside the main model's step loop: `jev_task` starts a task; the main model is involved at the start, when
    it gets stuck (`consult`) and at the end;
  - one batched Jev call per step (page type, overlay, whether the goal was reached, 0-4 progress, status);
  - routine sub-steps are code rules; Jev is consulted only where code cannot decide;
  - `act` and `escalate` thresholds per decision; answers in between get a second look (top candidates, average of the
    two looks); a reversible step that has no effect is undone and the next candidate is tried;
  - irreversible steps (pay, order, send, delete) are never taken without confirmation; Jev never sees secret values;
  - every step, probability and duration is traced; `jev calibrate` suggests thresholds. Measured: 4-7 step tasks take
    10-17 s.
- **[typesafe-computer-use](https://github.com/awlevin/typesafe-computer-use)** (desktop): one request per step carrying
  3 Choice fields (action type, element, location). The code computes and supplies facts such as the date, a row, the
  focused field and "actions already tried on this screen". The writing model only writes free text; it does not pick
  actions. It stops on low confidence, when stuck or at the step limit. About 1.5 s per step.
- **[jev-code](https://github.com/FrancoisChastel/jev-code)**: exposes Jev to Claude Code / Codex / OpenCode as an MCP
  tool (classify, check, score, rank, ask). The result is an `auto | review` decision computed from probability, margin
  and thresholds. The policy (thresholds) belongs to the user.

## What is different in ALICE and what was corrected
In the general task benchmark (Calculator, Notepad, Explorer, Settings, browser, Paint), most of the time was spent not in
Jev but in the main model's turns (Jev takes 0.23-0.6 s per step). Every time the main model got stuck it ran a full
reasoning turn and started a new reflex.

| Principle (source) | In ALICE |
|---|---|
| Outside the main model loop, consult when stuck (jev-mcp `consult`) | When a reflex sets `needs_help` it first **consults internally**: a short, history-free call asks "what is the next concrete step?", performs that step and returns to the original goal (at most twice). The main model is used only if that cannot resolve it. |
| Confirm irreversible steps (jev-mcp safety gate) | If the selected element is send, pay, delete, buy or approve/accept, the reflex stops (`needs_confirmation`). The main model sets `allow_irreversible=true` only when the user explicitly asked. |
| Second look on uncertainty (jev-mcp) | If the top candidate is below 60% and the second is above 15%, a second question is asked for the top 4 candidates; the score is the average of the two looks. |
| Do not retry what had no effect; move on (jev-mcp, typesafe-computer-use) | An element that changed nothing on a screen is not selected again on that screen; `tried_here_without_effect` is passed to Jev as a fact computed by code. |
| The writer only writes text (typesafe-computer-use) | When `text` is given, code types it with the keyboard on the first step (Jev had picked a key press); long or multi-line text goes through the clipboard, with Unicode marks. |
| Code supplies facts it can compute | In reports and in the game: text that appears or disappears relative to the beginning, and regions that changed. |
| Trace | `~/.alice/reflex-trace.jsonl`: per step, the element list, probabilities, duration and result. |
