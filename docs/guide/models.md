# Choose models

English · [Türkçe](tr/models.md)

You don't have to choose. ALICE takes a model that fits the job from what you [connected](keys.md), and goes on with the
next one when it is at its limit.

## Which one she takes

1. **Your subscriptions**, when you signed in to one: a strong model for your chats, a quick one for voice, a small one for
   background work.
2. **Free models** of the providers you have a key for, in a fixed order.
3. **A model on your computer** through Ollama, if there is one.

Models that cost money for each request, such as the Anthropic API, are used only when you pick them. So are the biggest
models of a subscription, because they use up its limit quickly.

The order names families, not versions: a new version of a model takes the place of the old one by itself.
`alice models` shows the order on your computer.

## Pick one yourself

- **For one chat:** the model menu under the message box.
- **For a job:** Settings → ALICE → **Models** → **What each job uses**. **Back to automatic** undoes it.

| Job | |
|---|---|
| **Default model** | new chats start with it |
| **Quick tasks** | titles, summaries, small work in the background |
| **Voice** | spoken answers |
| **Images** | describes pictures for a model that can't see them |

To keep several models but change who comes first, use **Order** on the same page: move a model up or down, or add one.
**Back to ALICE's order** undoes it.

A model you picked is used alone. If it can't answer, ALICE stops and says so. With `[agent] pinned_fallback = true` she
goes on with the others.

To keep a model or a whole provider out, open it under **Providers** on the same page and switch it off, or press
**Hide**.

## How hard she thinks

The **Thinking** menu under the message box sets it for your chats. More thinking gives better answers to hard questions,
and takes longer. **Effort** on the Models page has the same for the other jobs.

## At a limit

A free plan allows only so many requests in a minute and in a day. A model at its limit rests, and ALICE takes the next
one. It rests until the time the provider names; without one it is 10 seconds, and longer each time it fails again. The
more providers you connect, the less you notice.

When a sign-in or a key is refused, ALICE tells you once and passes over that service until you sign in again.

ALICE doesn't try the free models beforehand, so your limits are not spent on that. A model that is down is found out by
the first message that reaches it, and that one answer takes a little longer.

If nothing is left, she says when it goes on. With **Wait and go on** (Models → **Usage limits**), a chat waits for a
short limit and continues by itself.

## A record of each model call

To find out which model answered after a switch, and what it was sent, turn on traces in `config.toml`:

```toml
[traces]
enabled = true
retention_days = 14
```

Each chat then gets a file in `~/.alice/traces/` with one line per event: every model request with the model that was
asked and the one the provider says answered (`unknown` when it doesn't say), each retry and switch, how it ended
(answered, error, stopped, or cut off mid-answer), the tools' results with the shell a command ran in, and where the
conversation was summarized or shortened. The system prompt and tool definitions are kept once each in
`~/.alice/traces/snapshots/`.

Keys, tokens, passwords, e-mail addresses and phone numbers are masked before anything is written, and a model's hidden
reasoning is never kept. Nothing leaves your computer. A trace not written to for `retention_days` days is deleted
(0 keeps them), and deleting or clearing a chat deletes its trace. Chats from before you turned it on have none.

## What the providers give for free

As of October 2026. Their own pages have the exact numbers.

| Provider | Free | Good to know |
|---|---|---|
| Gemini | Flash and Flash-Lite, one million tokens of context, pictures | Google may use what you send on the free plan to improve its products |
| Groq | 1000 requests a day, very fast | only 8000 tokens a minute, so ALICE sends it short jobs |
| OpenRouter | 50 requests a day, 1000 after you paid in $10 once | the free models change often |
| NVIDIA | about 40 requests a minute | large open models |
| Mistral | a plan for trying things out | wants your phone number |
| Z.ai | `glm-4.7-flash`, `glm-4.5-flash` and `glm-4.6v-flash` | ALICE never moves to its paid models by herself |
| Cloudflare | 10,000 units a day, a few hundred thousand tokens | makes pictures too |
| Cohere | a trial key with a monthly limit | not for commercial use |
| SambaNova, Cerebras | changes often | |

A picture, a very long message or the use of tools can rule a model out. ALICE knows what each one can do. When she is
wrong about one, see [When ALICE gets a model wrong](keys.md#when-alice-gets-a-model-wrong).
