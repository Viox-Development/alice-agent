# Choose models

English · [Türkçe](tr/models.md)

You don't have to choose. ALICE takes a model that fits the job from what you [connected](keys.md), and goes on with the
next one when it is at its limit.

## Which one she takes

1. **Your subscriptions**, when you signed in to one: a strong model for your chats, a quick one for voice, a small one for
   background work.
2. **Free models** of the providers you have a key for, the stronger ones first.
3. **A model on your computer** through Ollama, if there is one.

Models that cost money for each request, such as the Anthropic API, are used only when you pick them. So are the biggest
models of a subscription, because they use up its limit quickly.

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

A model you picked is used alone. If it can't answer, ALICE stops and says so. With `[agent] pinned_fallback = true` she
goes on with the others.

To keep a model or a whole provider out, open it under **Providers** on the same page and switch it off, or press
**Hide**.

## How hard she thinks

The **Thinking** menu under the message box sets it for your chats. More thinking gives better answers to hard questions,
and takes longer. **Effort** on the Models page has the same for the other jobs.

## At a limit

A free plan allows only so many requests in a minute and in a day. A model at its limit rests, and ALICE takes the next
one. The more providers you connect, the less you notice.

If nothing is left, she says when it goes on. With **Wait and go on** (Models → **Usage limits**), a chat waits for a
short limit and continues by itself.

A small model would do long work badly. So for your chats ALICE stops, rather than hand the work to one.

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
