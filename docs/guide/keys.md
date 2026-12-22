# API keys and model access

This page is the detailed version of the "Install" and "API keys" parts of the [README](../../README.md). It is
translated from the Turkish guide, [docs/README.tr.md](../README.tr.md).

## Where keys live

`alice init` creates the `.env` file in the ALICE folder: `C:\Users\<user>\.alice\.env` on Windows, `~/.alice/.env` on
Linux and macOS. The file is in `.gitignore` and never goes to GitHub. When an update adds a new provider, ALICE adds
its empty line (with a comment and a link) to this file at startup and tells you; it doesn't touch keys you filled in.

Fill in at least one key. The more you fill in, the more resilient the model chain is:

| Variable | Where to get it |
|---|---|
| `GEMINI_API_KEY` | https://aistudio.google.com/apikey (the most important one) |
| `GROQ_API_KEY` | https://console.groq.com/keys (reflex and quick jobs) |
| `OPENROUTER_API_KEY` | https://openrouter.ai/keys |
| `NVIDIA_API_KEY` | https://build.nvidia.com |
| `CEREBRAS_API_KEY` | https://cloud.cerebras.ai |
| `MISTRAL_API_KEY` | https://console.mistral.ai/api-keys (Experiment plan) |
| `SAMBANOVA_API_KEY` | https://cloud.sambanova.ai/apis |
| `ZAI_API_KEY` | https://z.ai/manage-apikey/apikey-list |
| `COHERE_API_KEY` | https://dashboard.cohere.com/api-keys |
| `CLOUDFLARE_API_TOKEN` + `CLOUDFLARE_ACCOUNT_ID` | https://dash.cloudflare.com/profile/api-tokens (a token allowed to use "Workers AI"; the account id is on the right of the dashboard) |
| `AI_GATEWAY_API_KEY` | https://vercel.com/d?to=%2F%5Bteam%5D%2F%7E%2Fai%2Fapi-keys (Vercel, $5 credit; only used when you pick it) |
| `ANTHROPIC_API_KEY` | https://console.anthropic.com/settings/keys (the official Claude API, paid; only used when you pick it) |
| `CLIPROXY_API_KEY` | written by ALICE when it installs the local subscription proxy (see below); you don't fill it in |
| `TYPESAFE_API_KEY` | https://typesafe.ai, if you have Jev access |
| `ELEVENLABS_API_KEY` | optional, https://elevenlabs.io/app/settings/api-keys (ALICE's voice and speech to text) |
| `GITHUB_TOKEN` | optional, https://github.com/settings/tokens, for the git and GitHub tools |
| `BRAVE_SEARCH_API_KEY` | optional, to use Brave for web search |

A ChatGPT account can stand in for a key too: see [Signing in with ChatGPT](#signing-in-with-chatgpt). With no key
and no sign-in at all, the terminal says that only a local Ollama will be tried.

Then check the setup:

```powershell
alice doctor          # sends a test request to every provider, tries the decision engine, lists missing packages
alice models          # the measured free models and the automatic order (--refresh measures them again now)
alice models --write  # sets the brain, fast and vision chains in config.toml to "auto" (optional)
```

## Adding keys in the app

If you'd rather not edit the file, use **Settings → Connections → Model keys and accounts** in the app (on the phone,
the same page is under More). Each provider has a line with a **Get a key** button that opens its key page; **Add**
opens a field under the line. Paste the key and press Save: it is written to `.env` and used right away. No restart is
needed; a new provider is measured in the background and joins the model order. The full key never comes back to the
interface; only its last 4 characters are shown. The app runs inside the background core by default
([desktop-app.md](desktop-app.md)), so the core's process has the key at once too; with an app started on its own
(`alice app --standalone`), the core sees a new key the next time it starts.

A model key is tried before it is saved: ALICE asks the provider for its model list with that key, which costs nothing
and sends no message. A key the provider turns away is not saved, and the reason is shown. A key that works says
"works" on its line; one that couldn't be tried (no answer within 12 seconds, no network) is saved and its line says
why, with a yellow dot instead of a green one.

## Several keys for one provider (key pool)

You can add more than one key for the same provider: press **Change** on the provider's line under Model keys and
accounts and use the "paste another key (another account)" field, or add `GEMINI_API_KEY_2=`, `GEMINI_API_KEY_3=`...
to `.env`.

- Requests are shared among the keys in turn (`[agent] key_strategy = "round-robin"`, the default, "Use them in turn"
  on the page). With `"fill-first"` ("Switch when one runs out") the first key is used until it runs out. The choice
  is the "When a provider has more than one key" line at the top of the page.
- When a key hits 429, that key waits on that model for as long as the server says, and the request is retried at
  once with the next key.
- A key whose daily quota is used up is closed on that model until the next reset. This is remembered across restarts
  in `~/.alice/key-cooldowns.json`.
- An invalid key is skipped for the rest of the session.
- When every key is used up, the router moves on to the next model as usual.

Under the provider's line each key shows its last 4 characters, its state (ready, waiting, off), how many requests it
made and how long it is waiting on which model.

## Your own server or another OpenAI-compatible service

Model keys and accounts → **Add an OpenAI-compatible server** → Add. The form asks for:

- **Name**: lowercase letters, digits, `-` or `_` (e.g. `lmstudio`). It can't be the name of a built-in provider.
- **Address**: e.g. `http://localhost:1234/v1`.
- **Key**: leave it empty if the server needs none.
- **Models**: optional, comma-separated; when empty they are read from the server.
- **Context window**: optional, in tokens (e.g. `128000`). Left empty, models ALICE knows get their own window and
  the others get 32,000 tokens. A number is saved as the server's `max_input_tokens`.

**Try and add** asks the server for `/models` first. If it doesn't answer, nothing is saved and the button turns into
**Add anyway**. A saved server goes into `config.toml` as `[providers.<name>]` (with `custom = true`), its key into
`.env` as `<NAME>_API_KEY` (`LMSTUDIO_API_KEY` for `lmstudio`), and its models are measured and join the automatic
order. Use it for LM Studio, vLLM, LiteLLM, llama.cpp, Ollama on another machine or your own proxy. **Remove** on its
line takes it out again.

**A server without a key** still gets its own line, marked "no key needed", so you can see it is connected. If it
needs a key later, **Add a key** on that line saves one and the server uses it from then on.

**What ALICE finds out about its models.** For each model of an added server ALICE detects how its thinking is set,
its context window, and whether it takes tools and pictures. It reads what the server lists (its `/models` answer,
LiteLLM's `/model/info` or LM Studio's model list), then the model table that ships with ALICE, then sends a few tiny
test requests (only to a server on this computer or your network, a server you added, or a model you picked). The
server's line shows the context window its models get ("context 128k"). When a model of that server is the chat's
model, the **Thinking** menu under the chat says where its setting came from and has two more entries:

- **Detect again** looks at the model's thinking setting once more (after you changed the model or template behind
  the address, for example).
- **Set by hand** is for when ALICE got the model wrong: thinking style, context window, tools and vision. Each field
  left on Automatic keeps what ALICE detects; what you set is written to `config.toml` as `[models."<name>:<model>"]`
  and wins over the detection. The keys are listed in [config.md](config.md).

## Signing in with ChatGPT

Model keys and accounts → **ChatGPT account** → **Sign in**: GPT models with your ChatGPT account (the free plan
included), without an API key. The sign-in opens in the browser; usage counts against your plan's Codex limit. The
section shows the limit's windows with how much is used and when they reset. You can add more accounts there, but the
account in use is picked by hand: ALICE doesn't switch accounts at the limit, because switching to get around a limit
is against OpenAI's rules. Once measured, the models join the automatic order as a subscription (below). If a ChatGPT
account is also connected through the proxy, the direct sign-in doesn't enter the order a second time.

## Subscriptions through a local proxy (CLIProxyAPI)

CLIProxyAPI is a local bridge that turns Claude Pro/Max, ChatGPT (Codex), Google Antigravity, Kimi and xAI
subscriptions into a single OpenAI-compatible endpoint on this computer. ALICE knows it as the `cliproxy` provider:
`http://127.0.0.1:8317/v1`, with the key `CLIPROXY_API_KEY` from `.env`. It is the first option in the setup wizard.

**Subscriptions come first.** Once an account is signed in, its models head every role's automatic order, picked for
the job (#459):

| Role | Subscription models |
|---|---|
| `brain` (chat, code, agents) | the strongest of each service (Opus, gpt-terra) |
| `voice` | mid-size first (Sonnet), then small; large models are slow to start speaking |
| `fast` (summaries, decisions, background jobs) | small ones only (Haiku, gpt-luna, Gemini Flash) |
| `vision` | the brain's picks that understand images |

Up to two models of each service enter a role's order (four for Antigravity, which serves several families).
Services are tried in `[agent] subscription_order` (Claude, ChatGPT, Antigravity); a service whose accounts are all
off, full or asking for a new sign-in is skipped, and free models follow. ChatGPT signed in directly (without the
proxy) counts as a subscription too.

- **Top-tier models are picked by hand only:** `[agent] manual_only_models = ["*fable*", "*mythos*", "*astra*"]` keeps
  them out of every automatic order. Pick them from the model menu, with `/model`, or write them in a `[roles]` chain.
- **Background work leaves quota for you:** the core, standing tasks, KAIROS, PR watch and the `fast` role skip a
  service once its least-used account has spent `[agent] background_quota_limit` (default 80) percent of its quota.
  Your own chats still use it. `100` turns this off.

Connecting an account is your choice; check the provider's terms. Without a subscription everything works with API
keys as before.

**Setup is automatic.** On first start ALICE downloads CLIProxyAPI from its GitHub release, verifies its SHA-256 with
`checksums.txt` and installs it under `~/.alice/cliproxy/` (`[cliproxy] auto_install = true`). If you don't want the
download, set `auto_install = false` and use the **Install (automatic)** button in the Subscriptions section of Model
keys and accounts instead. `config.yaml`, `keys.txt`, `auths/` and `CLIPROXY_API_KEY` are created automatically too.

- The proxy **starts by itself** when ALICE opens (`[cliproxy] auto_start = true`) and runs as ALICE's child
  process, so it stops when ALICE closes. A proxy you started yourself is used as it is and left running.
- To pin a version, set `[cliproxy] version = "v8.0.57"` (empty = the tested version, `"latest"` = the newest). The
  binary isn't kept in the repository (about 77 MB, platform-specific); a verified release is downloaded at install.

**Connect accounts from the app:** Settings → Connections → Model keys and accounts → the **Subscriptions** section.
Each service the proxy can sign in to has its own line: Claude (Pro / Max), ChatGPT (Codex), Google Antigravity, Kimi
and xAI (Grok). Press **Sign in** on a service's line (**Add an account** once it has one); its sign-in page opens in
the browser and you sign in with your own account. When sign-in finishes, the account shows under the service with
its email, its state and a bar per quota window (Claude: 5 hours and 7 days) with the time it resets; **Remove**
takes it out, and an account that needs a new sign-in gets a **Sign in** button.
You can add several accounts for the same service: requests are shared among them in turn
(`routing.strategy: round-robin`), and when an account hits a limit or its quota, the proxy moves to the next one
without waiting. The credentials stay on this computer, under `~/.alice/cliproxy/auths/`.

**Models and thinking:** the model menu shows all of the proxy's models, grouped by service (e.g.
`cliproxy:claude-opus-5-6`, `cliproxy:gpt-5.6-terra`). New models show up by themselves: the proxy reads its model
catalog from the internet when it starts and every three hours, and opening the model menu or Settings → Models has it
look again (at most every ten minutes). A model that was just released appears once that catalog lists it. The **Thinking** menu under the chat sets the effort, up to
`xhigh` and `max` where the model takes them (`/think` in the terminal); the proxy turns this into Claude's adaptive
thinking and Codex's reasoning effort. Ultracode is a separate switch in the same menu, not a level. A model you pick
from the menu stays with that chat; if it can't answer, ALICE stops and says so (`[agent] pinned_fallback = true`
continues with the role's automatic order instead). If you write the model into a `[roles]` chain instead, ALICE
moves on to the next model in the chain (e.g. GPT) when the Claude limit is reached.
