# Connect a service

This page is for adding a web service that ALICE doesn't know yet. For the ones she does know, see
[Connections](guide/connections.md).

You describe the service in a TOML file, without code. ALICE makes a tool of it, adds the key to each request, and
shows the model the answer in a readable form.

```bash
alice connect mysite --new                               # writes a template: ~/.alice/connect/mysite.toml
alice connect mysite --test search --arg q=hello         # runs one action and prints what the model would see
alice connect                                            # lists the services and what is missing
```

**Settings → Connections → Services → Add a service** writes the same template.

Your files are in `~/.alice/connect/`. The [built-in ones](../alice/connect/builtin/) are good examples; a file of yours
with the same name replaces one. In `config.toml`:

```toml
[connect]
disabled = ["discord"]             # turn a service off
paths = ["D:/my-connections"]      # one more folder
```

The tools of a service go to the model only when its keywords come up in a message, or when the model asks for the
`connect` group.

## The file

```toml
name = "steam"                 # tool name: lowercase letters, digits, underscores
title = "Steam"
description = "The description the model reads: what this service is for."
base_url = "https://api.steampowered.com"
keywords = "steam|game|library"        # words that open the tool, as a regular expression
docs = "https://steamcommunity.com/dev"
```

### Credentials: `[auth]`

| kind | what it does | required fields |
|---|---|---|
| `none` | open API without credentials | |
| `api_key` | puts the key in the query or a header | `env`, `place` (query/header), `name`, `prefix` |
| `bearer` | `Authorization: Bearer <key>` | `env` |
| `oauth2` | consent in the browser, token storage and refresh | `client_id_env`, `authorize_url`, `token_url`; optional `scopes`, `redirect_port`, `client_secret_env`, `extra_authorize` |

Keys are read from `.env` (`env = "STEAM_API_KEY"`) and are not copied anywhere. Put where to get the key in the
`help` field; ALICE shows it when the key is missing.

With `oauth2`, ALICE opens the consent page in the browser and keeps the token in `~/.alice/connect.json`.

- Most services need no client secret, because ALICE uses PKCE. For one that does (Google), name its variable in
  `client_secret_env`.
- If the service wants the return address registered first (Spotify), set `redirect_port` and register
  `http://127.0.0.1:<port>/callback` there.

### Actions: `[actions.<name>]`

```toml
[actions.library]
summary = "Games in the library"          # one-line description sent to the model
method = "GET"                            # GET | POST | PUT | PATCH | DELETE
path = "/IPlayerService/GetOwnedGames/v1/"   # {param} placeholders can be used
query = { format = "json" }               # fixed query sent with every request
headers = { X-Thing = "1" }
body = { fixed = true }                   # fixed body for POST/PUT
pick = "response.games"                   # which branch of the response to show
fields = ["name", "playtime_forever"]     # fields to show in lists (nested: "snippet.title")
limit = 40                                # at most this many rows
writes = true                             # the permission system counts it as a "write" (default true except GET)
sends = true                              # goes to someone else (message, post): asks for approval even in auto mode
cache_seconds = 300                       # a reading action's response is remembered this many seconds (0: never)

[actions.library.params.steamid]
type = "string"        # string | integer | number | boolean | array
required = true
description = "SteamID64"
into = "query"         # query | path | body | header | template (empty: query for GET, body for POST)
enum = ["a", "b"]
default = "a"
```

`into = "template"` fills a `"{name}"` placeholder inside the fixed `body` (for nested bodies), keeping the value's
type.

The model calls the tool with the `action` parameter: `steam(action="library", steamid="765...")`.

## Make it work well

- Set `fields`. Without them the whole JSON goes to the model, which is slow and uses quota.
- Set `cache_seconds` for things that change slowly. Actions that write or send are never answered from the cache.
- Mark an action that reaches another person with `sends = true`. ALICE then always asks first.
- A broken file is skipped, and `alice connect` says why.

ALICE retries once: after a 429 with a short wait, and after a network error or a 502, 503 or 504 only when the action
reads. A message is never sent twice.

To be told when something new shows up in a service, write a [feed](guide/feeds.md). A site without an API is used in
the browser: [Apps](guide/apps.md).
