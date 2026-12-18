# Connections

Written from the "Bağlantılar: servisleri ALICE'e öğretmek" section of the Turkish guide
([docs/README.tr.md](../README.tr.md)) and checked against `alice/connect/`. The Turkish section predates the
Google Workspace connection; this page lists it. How to write a connection yourself is in
[docs/CONNECT.md](../CONNECT.md).

Connecting a site to ALICE needs no code: you write a TOML definition, and ALICE turns it into a tool with a schema
(actions, parameters, credentials, a readable form of the response).

```powershell
alice connect                       # connections and their status
alice connect spotify               # OAuth: allow it in the browser, the token is saved
alice connect spotify --logout      # delete the stored token
alice connect steam --test library --arg steamid=7656119...
alice connect mysite --new          # template at ~/.alice/connect/mysite.toml
alice connect gmail --account personal   # a Gmail account (several: personal, school...)
alice setup google                  # the Google client for Calendar, Drive and Gmail, step by step
```

Built in:

| name | credentials | what it does |
|---|---|---|
| `steam` | `STEAM_API_KEY` | library, play time, profile, friends, who is playing what, game news |
| `youtube_api` | `YOUTUBE_API_KEY` | video/channel search, views and likes, channel info, comments |
| `discord` | `DISCORD_BOT_TOKEN` | servers, channels, recent messages, sending messages (as a bot) |
| `spotify` | OAuth2 + `SPOTIFY_CLIENT_ID` | the current track, play/pause/next/previous, volume, search, choosing a device, playlists |
| `google_calendar` | OAuth2 + `GOOGLE_CLIENT_ID`, `GOOGLE_CLIENT_SECRET` | upcoming events, search, adding in plain language ("Friday 15:00 dentist"), deleting, listing calendars. When connected, the core turns events like exams, matches and appointments into follow-ups: the next day ALICE asks how it went |
| `google_workspace` | the same Google client | Google Drive (find and read files), Docs (create, add text) and Sheets (create, read, add rows, change cells) with the same Google sign-in |

Gmail is not a definition file but its own tool: each account is signed in with `alice connect gmail --account
<name>` or in the app, and ALICE reads mail from all of them (see [Gmail with several
accounts](assistant.md#gmail-with-several-accounts)).

**Settings → Connections → Services** in the app shows each service's status, Connect / Sign out buttons for OAuth
services and a place for the key of key-based ones (keys are saved to `~/.alice/.env`). Google is one section: the
client setup steps until the client is saved, then Calendar, Drive and the Gmail accounts (**Add a Gmail account**,
Sign out per account). **Other services** holds the keys no definition names (the GitHub token, ElevenLabs,
TypeSafe), and **Add a service** writes an empty definition under `~/.alice/connect` and opens it. The feeds that
watch these services are on **Settings → Automations → Rules and tasks** (see [Feeds](feeds.md)). In the terminal the
same summary is one line of `alice doctor`.

Slowly changing data (a Steam library, YouTube video details) is remembered for a few minutes, so when the agent asks
for the same thing again the request doesn't go out; on a rate limit (429) or a gateway error it waits briefly and
retries once. Requests that send messages are never retried after a network error, so the same message can't go out
twice.

Credentials: API keys are read from `.env`; OAuth2 tokens are kept in `~/.alice/connect.json` (readable only by you)
and refreshed automatically when they expire. The OAuth flow uses PKCE, so Spotify needs no client secret.

The tools are in the `connect` group: they aren't added to every request, and open when a service's name comes up in
the message or the model calls `load_tools`. That keeps requests small even with every service connected.

**WhatsApp, Instagram, TikTok:** these have no official API usable with a personal account (the WhatsApp Cloud API
needs a business number; the Instagram and TikTok APIs need a business account and a review). They are used through
the real browser ALICE opens with a persistent profile, and reflex mode, instead of a connection: you sign in once
and the session stays open. See [apps.md](apps.md).
