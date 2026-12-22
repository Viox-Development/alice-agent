# Choosing models

Written from the "Model seçimi: neden bu sıra" section of the Turkish guide ([docs/README.tr.md](../README.tr.md)) and
checked against the `[providers]` and `[roles]` sections of `alice/config.py` and `alice/providers/router.py`. Free
tiers change often and sources can disagree; the table explains the reasoning as of October 2026. Check each
provider's own dashboard for exact limits.

| Provider | What it gives for free | Role in ALICE |
|---|---|---|
| **Google Gemini (AI Studio)** | Flash and Flash-Lite free, 1M context, images. Pro models left the free tier in April 2026. Free-tier data may be used for product development. | Usually near the top of the measured order for every role: large context and images in one model, the best free option for an agent. `gemini-flash-lite-latest` is the fixed last entry of the vision chain. Also web search grounding (`[agent] grounding_model`), Gemini Live voice and Gemini speech |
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

With a key in `.env`, **Mistral**, **SambaNova**, **Z.ai** and **Cohere** are measured and added to the chains
automatically as well. Your own OpenAI-compatible servers (see [keys.md](keys.md)) are measured with them. In the
default `config.toml` every role is `auto` (the best measured models) followed by one fixed fallback: local Ollama for
brain, voice and fast, Gemini Flash-Lite for vision.

## How the automatic order is built

`auto` in a role's list means the measured order. ALICE tries the candidate models of every provider you have a key
for with a real tool-call request, ranks them by an intelligence score first and speed second, and keeps the result in
`~/.alice/models.json`; when that is older than a day it is measured again in the background. `alice models` shows the
order (`--refresh` measures again now).

* **Subscriptions first.** When you are signed in to a subscription (through CLIProxyAPI or ChatGPT directly), its
  models head every role, picked per role: the strongest for brain, mid-size then small for voice, only small ones
  for fast work. `[agent] subscription_order` decides which service comes first. Background work and quick jobs skip a
  service whose quota is used past `[agent] background_quota_limit` percent.
* **A floor for the brain.** Models below `[agent] min_brain_quality` (60 out of 100) don't enter the brain's automatic
  order: when the strong models run out, ALICE stops and says so instead of handing long agent work to a small model.
  Models you write or pick yourself are not filtered.
* **Your own chains.** With `[agent] auto_models = true` (the default), the measured models are appended to a role
  chain you wrote by hand, so it never ends early. `[agent] hidden_models` keeps a provider or model out of automatic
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
  `[agent] pinned_fallback = true`, which continues with the role's automatic order.

## Thinking, context window and tools per model

ALICE has to know how each model takes a thinking level, how big its context window is, and whether it can use tools
and images. It reads this from the provider's model list where the provider gives it, from a table of known models,
and by trying the model itself (for local servers and servers you add); the results are kept in
`~/.alice/reasoning-caps.json`. In the app the model's line in the Thinking menu has **Detect again**, which asks the
model again, and **Set by hand**, which writes thinking style, context window, tools and images for that one model to
a `[models."provider:model"]` table in `config.toml` ([config.md](config.md)). A value set by hand always wins.

## Not relying on one provider

The router keeps a chain per role. On a 429 the model is cooled down and the next one is used; when a daily quota runs
out it waits until the quota resets (an hour if the reset time is unknown); a wrong key closes the provider for the
session; a model removed from the catalog is closed. If a request exceeds a provider's token limit (like Groq's 8K
tokens per minute), that provider is skipped for that request. So ALICE keeps working when a provider goes down. The
details are in [architecture.md](architecture.md).

**Gemini's "You have reached a rate limit. Set up billing..." error** means the free tier is used up. ALICE treats it
as a quota, not a 20-second rate limit: Gemini is skipped and requests go to the next provider. Live voice
conversation (Gemini Live) switches to the regular voice path (speech-to-text + model + speech) for an hour on the
same error and says so once. That is why filling in at least two keys besides Gemini (Groq, Z.ai, Mistral, Cerebras)
really makes a difference.

GitHub Models was shut down on 30 July 2026, so it isn't listed. Hugging Face Inference Providers wasn't added
either: a free account gets $0.10 of credit a month, which runs out after a few dozen requests.

When the catalogs change there is nothing to edit: the next measurement reads the live `/models` endpoints again.
`alice models --write` sets the brain, fast and vision chains in your `config.toml` back to `auto`, for a file that
still has an old hand-written list.
