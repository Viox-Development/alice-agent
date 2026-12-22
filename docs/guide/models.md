# Choosing models

Written from the "Model seçimi: neden bu sıra" section of the Turkish guide ([docs/README.tr.md](../README.tr.md)) and
checked against the `[providers]` and `[roles]` sections of `alice/config.py` and `alice/providers/router.py`. Free
tiers change often and sources can disagree; the table explains the reasoning as of October 2026. Check each
provider's own dashboard for exact limits.

| Provider | What it gives for free | Role in ALICE |
|---|---|---|
| **Google Gemini (AI Studio)** | Flash and Flash-Lite free, 1M context, images. Pro models left the free tier in April 2026. Free-tier data may be used for product development. | The first free models for every job: large context and images in one model, the best free option for an agent. `gemini-flash-lite-latest` is the fixed last entry of the vision chain. Also web search grounding (`[agent] grounding_model`), Gemini Live voice and Gemini speech |
| **OpenRouter** | `:free` models at 20 requests per minute / 50 per day; 1000 per day after a one-time $10 top-up. The catalog changes every few months (gpt-oss-120b, Poolside Laguna, North Mini Code...) | brain fallback, `openrouter/free` as the last-resort router |
| **NVIDIA NIM** | About 40 requests per minute (per account) with the Developer Program; big models like qwen3-coder-480b and deepseek | brain fallback, strong coding model |
| **Groq** | 1000 requests per day but 8K tokens per minute and 200K per day. Llama and Kimi were removed, gpt-oss stays. Very fast | Short jobs: its `max_input_tokens` is 8000, so the router only sends it small requests. Also the first speech-to-text engine of the voice assistant (`whisper-large-v3-turbo`) |
| **Cerebras** | Time-limited credit according to recent reports; a lasting free tier is unclear | fallback |
| **Mistral (La Plateforme)** | The "Experiment" plan is free, needs phone verification, low requests per second | brain/fast fallback |
| **SambaNova** | Free tier, fast large open models | fallback |
| **Z.ai** | `glm-4.7-flash`, `glm-4.5-flash` and `glm-4.6v-flash` (images) are free. ALICE only puts these three in the chain and never moves to paid GLM models by itself | brain/vision fallback |
| **Cohere** | Free trial key (limited requests per month, no commercial use). The Command A family, with tool calling | brain fallback |
| **Cloudflare Workers AI** | 10,000 "neurons" per day for free; ALICE lists GLM 4.7 Flash, Llama 3.3 70B, Gemma 4 26B and Llama 4 Scout (Kimi K2.5 now redirects to a paid model, so it was dropped). About 150-300K tokens per day on a big model. The URL contains the account ID, so `CLOUDFLARE_ACCOUNT_ID` is needed too. Also an image generation option (FLUX.2 klein) | brain fallback |
| **Vercel AI Gateway** | $5 of credit per account every 30 days; Claude, GPT and Gemini with one key. It spends credit, so it is **not** added to the chains automatically, only by hand: `/model brain vercel:anthropic/claude-sonnet-5.5` | strong model chosen by hand |
| **Anthropic (Claude API)** | The official API, pay as you go (console.anthropic.com): every Claude model your key can use, read from the API, through the official `anthropic` package (`pip install anthropic`). It is paid, so it is **not** added automatically: pick it from the model menu or with `/model brain anthropic:claude-opus-5-6` | strong model chosen by hand |
| **CLIProxyAPI (subscriptions)** | Claude Pro/Max, ChatGPT (Codex), Google Antigravity and other subscriptions through a local proxy; spends your subscription quota | **first in every chain** when signed in, with models picked per role; top-tier models (Fable and the like) by hand only (`[agent] manual_only_models`). Also the ChatGPT Realtime voice backend. See [keys.md](keys.md) |
| **ChatGPT (signed in directly)** | A ChatGPT account, the free plan included, within its Codex limit; no key | joins the subscription models at the head of the order. See [keys.md](keys.md#signing-in-with-chatgpt) |
| **Ollama (local)** | Unlimited, offline, depends on your GPU | the last resort at the end of the brain, voice and fast chains (`ollama:qwen3:8b`) |

A provider joins by itself once its key is in `.env`. In the default `config.toml` every job (`[roles]`) is `auto`,
ALICE's own order below, followed by one fixed last resort: local Ollama for brain, voice and fast, Gemini Flash-Lite
for vision.

## The order

Each job has one short order of models, written down in `alice/providers/order.py`. ALICE asks the first one that is
ready and goes down the list when it is at its limit or doesn't answer. Nothing is measured or scored. Settings →
Models → **Order** shows it for each job, with what each model is doing now; move a model up or down, add one, or go
back to ALICE's order there. `alice models` prints the same.

* **Subscriptions first.** When you are signed in to a subscription (through CLIProxyAPI or ChatGPT directly), its
  models head every job: Claude, then ChatGPT, then Antigravity (`[agent] subscription_order`). The strongest for the
  main model, quick ones for voice, only small ones for quick tasks. Background work and quick tasks skip a service
  whose quota is used past `[agent] background_quota_limit` percent.
* **Then your free keys,** in a fixed order for each job, then the servers you added yourself (two models of each).
* **New models come by themselves.** The order names families, not versions: "claude-opus" is the newest Claude Opus
  your account offers. ALICE reads the providers' own model lists once a day in the background, which costs nothing,
  and keeps them in `~/.alice/models.json`. A family it has never heard of has to be added once, in Order.
* **What that means with free keys only.** ALICE no longer tries every free model beforehand, so your limits are not
  spent on trying them. In return a free model that is down is found out by the first request that reaches it: that
  one answer takes a little longer, then the model is left alone for a while.
* **Your own chains.** With `[agent] auto_models = true` (the default), ALICE's order follows a list
  you wrote by hand, so it never ends early. `[agent] hidden_models` keeps a provider or model out of automatic
  chains.
* **Routing.** With a TypeSafe key, `[routing]` lets Jev sort each message into strong, light or normal work; strong
  work tries `[routing] strong` first (see [config.md](config.md)). A name there without a version, like
  `cliproxy:claude-opus`, is the newest of that family your account offers; with a version it stays on that one.
* **A second model beside a slow one.** When the model of a light turn (a short question, voice, the Live bar's easy
  requests) has sent nothing for `[routing] hedge_after` seconds (2; 0 turns it off), the next usable model of the chain is
  asked beside it. The first to answer has the turn, the other is cancelled, and only one answer ever reaches you. It
  costs one more request then, so the second model is one that is free or part of a subscription; `hedge_paid = true`
  lets it be any. Models you picked by hand and heavier work are asked one at a time, as before.
* **A model picked from the menu.** It is used alone; if it can't answer, ALICE stops, unless
  `[agent] pinned_fallback = true`, which continues with the job's order.

## Thinking, context window and tools per model

ALICE has to know how each model takes a thinking level, how big its context window is, and whether it can use tools
and images. It reads this from the provider's model list where the provider gives it, from a table of known models,
and by trying the model itself (for local servers and servers you add); the results are kept in
`~/.alice/reasoning-caps.json`. In the app the model's line in the Thinking menu has **Detect again**, which asks the
model again, and **Set by hand**, which writes thinking style, context window, tools and images for that one model to
a `[models."provider:model"]` table in `config.toml` ([config.md](config.md)). A value set by hand always wins.

## Not relying on one provider

A model that couldn't answer rests, and the next one in the order is asked at once:

* **The provider said when it is free again:** until then. That can be days, and it is remembered over a restart.
* **It didn't say:** 10 seconds, then twice as long each time it fails again, six hours at most. Where trying again
  soon would only make you wait (no answer in time, server not reachable, daily limit used up) it starts at 10 minutes.
* **Behind the subscription proxy:** a quarter of an hour at most, because another account there may be free by then.
* **The sign-in or key was refused:** the whole service is skipped, and ALICE tells you once. Signing in again or
  saving the key opens it at once; a service of the proxy is also tried again after an hour.
* **The provider no longer has the model:** it leaves the order.

One answer ends the rest. A model you picked by hand is asked every time, resting or not. A request that is too big
for a model (Groq takes 8K tokens a minute) goes to the next one without any rest.

**Gemini's "You have reached a rate limit. Set up billing..." error** means the free tier is used up. ALICE treats it
as a quota, not a 20-second rate limit: Gemini is skipped and requests go to the next provider. Live voice
conversation (Gemini Live) switches to the regular voice path (speech-to-text + model + speech) for an hour on the
same error and says so once. That is why filling in at least two keys besides Gemini (Groq, Z.ai, Mistral, Cerebras)
really makes a difference.

GitHub Models was shut down on 30 July 2026, so it isn't listed. Hugging Face Inference Providers wasn't added
either: a free account gets $0.10 of credit a month, which runs out after a few dozen requests.

`alice models --refresh` reads the providers' model lists again now. `alice models --write` sets the orders in your
`config.toml` back to ALICE's own, for a file that still has an old hand-written list.
