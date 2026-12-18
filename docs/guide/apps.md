# App recipes: which way to do which job

Translated from the "Uygulama tarifleri" section of the Turkish guide, [docs/README.tr.md](../README.tr.md).

ALICE can do the same job three ways: an official API (fast and reliable), the app's deep link
(`steam://rungameid/...`), or browser/interface automation (works everywhere but is slow). Instead of letting the
model guess which is right each time, the choice is written down in `alice/apps.toml`, and the `app` tool uses it:

```
app(action="list")                                  # defined apps and flows, and whether there is an official API
app(action="open", name="wp")                       # open WhatsApp Web in the user's own browser
app(action="flow", name="whatsapp", flow="send",
    args={"kime": "Ahmet", "mesaj": "geliyorum"})   # run the recipe's flow with reflex
app(action="open", name="steam_game", target="238960")   # start a game directly
```

`name` matches an app's name or its `keywords` (so `wp` finds WhatsApp). The flow arguments are the recipe's own
placeholders; the built-in recipes use Turkish names such as `kime` (to whom) and `mesaj` (message).

Built-in recipes: WhatsApp (send/read/search, on the web or in the desktop app), Instagram (DMs, profile, feed), TikTok
(search, profile), YouTube (search and play a video, open a video by id), Gmail (write, inbox), Discord (desktop app and
web), Spotify (desktop app and web), Steam, starting a Steam game, and GitHub (only to browse the site; repository work
goes through the `github` tool).

When an app has an official connection (`api`, for example `spotify` or `steam`), `app(action="list")` says so and the
model is told to prefer it: it is faster. A web recipe can name a desktop counterpart (`desktop =
"whatsapp_desktop"`): when that app is installed, its flows are used instead (usually already signed in, no QR code).

Flows listed in a recipe's `sends` (a WhatsApp message, an Instagram or Discord DM, a Gmail email) reach someone else,
so the permission system asks before them even in auto mode.

## Desktop apps

Desktop apps have flows too. Spotify (play, pause, next, playlist), Discord (message a server channel, DM, join a voice
channel, mute the microphone) and Steam (library, store search, friends) run in the app's own window: if there is no
window, ALICE starts the app, waits for its window, brings it to the front, and then reflex reads the window's
accessibility items (Windows UI Automation) and its on-screen text (OCR) and clicks them. In your own recipe, `target = "desktop"` and
`window = "part of the window title"` are enough.

## Your own recipes

Put them in `~/.alice/apps.toml`. If you use the same name as a built-in recipe, only the fields you change are
overridden (flows are merged one by one). A recipe has `kind = "web"` (with `url`), `"app"` (with `exe`) or
`"protocol"` (a deep link with a `{field}` placeholder), plus optional `keywords`, `note`, `api`, `sends`, `target`
and `window`; `[name.flows]` holds the flows as plain-language goals with `{field}` placeholders.

Sites without an official API for personal accounts (WhatsApp, Instagram, TikTok) are used this way, through the real
browser ALICE opens with a persistent profile: you sign in once and the session stays open. See
[docs/CONNECT.md](../CONNECT.md#sites-without-an-official-api).
