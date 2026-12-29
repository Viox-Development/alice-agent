# Connect a model

English · [Türkçe](tr/keys.md)

ALICE needs at least one model. There are four ways to give her one, and you can mix them. Everything is on
Settings → Connections → **Model keys and accounts**.

| Way | Good for |
|---|---|
| [A subscription](#subscriptions) | higher limits and stronger models, if you already pay for one |
| [Your ChatGPT account](#chatgpt-account) | no key needed, works with the free plan too |
| [API keys](#api-keys) | free, from several providers |
| [Your own server](#your-own-server) | LM Studio, vLLM, Ollama and others on your computer or network |

Connect more than one. When one runs out, ALICE goes on with the next. Which one she takes first is on
[Choose models](models.md).

## Subscriptions

Claude Pro or Max, ChatGPT (Codex), Google Antigravity, Kimi and Grok can be used with the plan you have.

1. In the **Subscriptions** section press **Sign in** next to the service.
2. Sign in on its page in your browser.

The account then shows its email, its state and how much of its limit is used. You can add several accounts of the same
service; ALICE uses them in turn and moves on when one is full.

The sign-in goes through [CLIProxyAPI](https://github.com/router-for-me/CLIProxyAPI), a small program that runs only on
your computer. ALICE downloads it on the first start, checks it and starts it together with herself. The sign-in data
stays in `~/.alice/cliproxy/auths/`.

Background work leaves something for you: once 80% of a subscription is used, scheduled tasks and quick jobs skip it,
and your own chats can use the rest. Change that number with `[agent] background_quota_limit`.

Using a subscription this way is your decision. Check the provider's terms.

| Setting | What it does |
|---|---|
| `[cliproxy] auto_install` | `false`: don't download the program by itself; an **Install** button does it |
| `[cliproxy] auto_start` | `false`: don't start it with ALICE |
| `[cliproxy] version` | keep one version, for example `"v8.0.57"` |

## ChatGPT account

**ChatGPT account** → **Sign in** connects a ChatGPT account without a key and without the program above. It uses your
plan's Codex limit and shows how much is left. With several accounts you choose the one in use yourself; ALICE doesn't
switch between them to get around a limit, because OpenAI's rules don't allow that.

## API keys

Press **Get a key** next to a provider, copy the key from its page, then **Add** it. ALICE tries the key before she
saves it, which costs nothing. It works at once, without a restart, and only its last four characters are shown again.

OpenRouter needs no copying: press **Sign in with OpenRouter**, allow it on their page, and ALICE has a key of yours. You
see it, limit it or delete it on [their keys page](https://openrouter.ai/keys).

Start with Gemini, and add one or two others so that she has somewhere to go when it runs out.

| Provider | Variable | What it is good for |
|---|---|---|
| [Google Gemini](https://aistudio.google.com/apikey) | `GEMINI_API_KEY` | the best start: large context, sees pictures, live voice, web search |
| [Groq](https://console.groq.com/keys) | `GROQ_API_KEY` | very fast; short jobs and speech recognition |
| [OpenRouter](https://openrouter.ai/keys) | `OPENROUTER_API_KEY` | many free models with a daily limit |
| [NVIDIA](https://build.nvidia.com) | `NVIDIA_API_KEY` | large open models, good at code |
| [Mistral](https://console.mistral.ai/api-keys) | `MISTRAL_API_KEY` | free plan |
| [SambaNova](https://cloud.sambanova.ai/apis) | `SAMBANOVA_API_KEY` | large open models |
| [Z.ai](https://z.ai/manage-apikey/apikey-list) | `ZAI_API_KEY` | free GLM models |
| [Cohere](https://dashboard.cohere.com/api-keys) | `COHERE_API_KEY` | trial key |
| [Cerebras](https://cloud.cerebras.ai) | `CEREBRAS_API_KEY` | fast |
| [Cloudflare](https://dash.cloudflare.com/profile/api-tokens) | `CLOUDFLARE_API_TOKEN`, `CLOUDFLARE_ACCOUNT_ID` | a daily free amount, pictures too |
| [Anthropic](https://console.anthropic.com/settings/keys) | `ANTHROPIC_API_KEY` | paid, only used when you pick it |
| [Vercel AI Gateway](https://vercel.com/ai-gateway) | `AI_GATEWAY_API_KEY` | paid from credit, only used when you pick it |

A key can also go into `~/.alice/.env` by hand, one `NAME=value` per line. The file stays on your computer; keys go to your
[ALICE account](phone.md#away-from-home) only when you tick them there.

These are not for models but live in the same place: `ELEVENLABS_API_KEY` (a voice), `GITHUB_TOKEN` (GitHub),
`BRAVE_SEARCH_API_KEY` (web search) and `TYPESAFE_API_KEY` (a fast [decision model](architecture.md#decisions-in-a-moment)).

### Several keys for one provider

Press **Change** on the provider's line and paste another key, or add `GEMINI_API_KEY_2=` and so on to `.env`. ALICE
takes them in turn. To use one until it is empty, choose **Switch when one runs out** at the top of the page. A key that
is used up rests until its limit resets.

## Your own server

Any server that speaks the OpenAI API works: LM Studio, vLLM, LiteLLM, llama.cpp, or Ollama on another computer. Ollama
on this computer needs nothing: ALICE finds it herself.

Press **Add an OpenAI-compatible server** and fill in:

- **Name**: lowercase, for example `lmstudio`
- **Address**: for example `http://localhost:1234/v1`
- **Key**: empty if it needs none
- **Models** and **Context window**: optional, she asks the server

**Try and add** checks that it answers, then saves it.

### When ALICE gets a model wrong

She finds out by herself whether a model can think, use tools and see pictures, and how much it can read at once. If she
is wrong, open the **Thinking** menu under the chat while that model is in use:

- **Detect again** asks the model once more.
- **Set by hand** lets you enter the values. What you enter always wins.

## Check it

```bash
alice doctor     # tries every key
alice models     # shows the order she uses them in
```
