# How ALICE works

English · [Türkçe](tr/architecture.md)

You don't need this page to use her. It explains why she does things the way she does, and which switches there are.
The details for developers are in [Architecture](../dev/architecture.md) and [Computer use](../dev/computer-use.md).

## Asking and doing

You write something. ALICE sends it to a model together with what it needs to know: the conversation, your instructions,
what fits from her memory. The model answers with words, or asks for a tool: read this file, run this command, open this
page. ALICE checks whether that is [allowed](permissions.md), does it, and gives the result back. This repeats until the
job is done.

She has about 110 tools. Most are only loaded when a request needs them, which keeps requests small.

## More than one model

There is a list of models for each kind of work, called a role:

| Role | For |
|---|---|
| `brain` | your chats, code, planning |
| `fast` | small decisions and background work |
| `voice` | spoken answers |
| `vision` | describing a picture for a model that can't see |

If the first model in a list can't answer, the next one does. A model that is over its limit rests until it may be used
again. That is why adding a second and a third key helps. How the lists are made is on [Choose models](models.md).

## Working on the screen

Asking a big model about every click would be slow. So it only sets the goal, and a quicker part does the steps:

1. It reads the buttons, links and fields of the window, the way a screen reader does. In a browser it reads the page.
   Only when that doesn't help does it look at a picture.
2. A small, fast model picks the next step.
3. ALICE makes sure that the window is still the same one, and does the step.
4. She looks whether it worked. If not, she tries another way, and after a few tries she says so.

Short commands such as "scroll down" need no model at all, and neither does a click on something you name exactly.

Where nothing has a name, as in a game or a drawing, the model points at what it sees in the picture.

### Decisions in a moment

The small model can be Jev, by TypeSafe, which was made for such decisions and answers in a fraction of a second. It is
paid, costs very little, and is optional: add a `TYPESAFE_API_KEY`, or have credit at OpenRouter. Without it, the models
of the `fast` role decide, which takes up to a second or two.

## If a new part misbehaves

Each newer part of the screen work can be switched off by itself in `config.toml`. It counts from the next step on:

| `[computer_use]` | At first | When it is off |
|---|---|---|
| `instant_commands` | on | every command goes to a model |
| `diff_perception` | on | the whole window is read at each step |
| `guide_mode` | on | she tells you how in words, unless you choose the Guide mode yourself |
| `background_mode` | off | ALICE needs your mouse for every program |
| `drive_takeover_guard` | on | moving your mouse doesn't stop her |
| `verify_outcomes` | on | she doesn't check each step |
| `stream_commands` | off | a long screen job takes one answer of the model per step |

For example: `alice config set computer_use.diff_perception false`. If that helps, please
[report it](troubleshooting.md#report-a-bug).
