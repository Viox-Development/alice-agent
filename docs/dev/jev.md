# Jev

Jev, by TypeSafe AI, is a small model that makes typed decisions instead of writing text: one of these, yes or no, a
score, a box in a picture. ALICE uses it as her [decision engine](architecture.md#the-decision-engine), above all for
[work on the screen](computer-use.md). It is optional; the `fast` role answers the same questions when it isn't there.

A step on the screen is about one to two thousand tokens, at $0.042 per million when it came out. It answers in 100 to 600
milliseconds, and a fast chat model in a few hundred milliseconds to two seconds. `alice doctor` prints the time on your
computer. Score questions are sent as choices, the form its documentation describes best.

## What it taught us

Jev isn't an agent. It makes a judgment, and the flow stays in code. These rules came from its documentation and from
three projects that use it.

| Rule | Where it comes from | In ALICE |
|---|---|---|
| Stay out of the big model's loop, and ask it only when stuck | jev-mcp | the screen agent asks "what is the next concrete step?" in a short call without history, twice at most, before it gives the job back |
| Don't take a step back that can't be undone | jev-mcp | send, pay, delete, buy and accept stop with `needs_confirmation`, unless the user asked for exactly that |
| Look twice when unsure | jev-mcp | below 60% with a second above 15%, the best four are asked again and the two looks are averaged |
| Don't repeat what had no effect | jev-mcp, typesafe-computer-use | an item that changed nothing isn't picked again on that screen; the model is told as a fact |
| The writer only writes | typesafe-computer-use | given text is typed by code; the decision model never picks the letters |
| Code supplies what code can know | typesafe-computer-use | dates, positions, what appeared or went away |
| Write everything down | all three | `~/.alice/reflex-trace.jsonl`: items, probabilities, times, result |

In our measurements most of the time was not Jev's but the main model's: each time it was asked, it took a full turn.
That is why the first rule brought the most.

## Sources

- [Jev with coding agents](https://docs.typesafe.ai/introduction/coding-agents.md), TypeSafe
- [jev-mcp](https://github.com/legostin/jev-mcp), a browser for coding agents
- [typesafe-computer-use](https://github.com/awlevin/typesafe-computer-use), the desktop
- [jev-code](https://github.com/FrancoisChastel/jev-code), Jev as an MCP tool

If TypeSafe changes a field name, look at `JevEngine._parse` in `alice/decider.py`.
