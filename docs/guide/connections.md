# Connections

English · [Türkçe](tr/connections.md)

Connect a service and ALICE can use it in any chat: "what's on Friday?", "play my workout list", "who is online on
Steam?". It is all on Settings → Connections → **Services**.

| Service | What she can do | What it needs |
|---|---|---|
| **Google Calendar** | see, search, add and delete events | [Google](#google) |
| **Google Drive, Docs, Sheets** | find and read files, write documents and tables | [Google](#google) |
| **Gmail** | search, read, draft, send, archive; several accounts | [Google](#google) |
| **Spotify** | play, pause, search, volume, playlists | a client ID from [Spotify for developers](https://developer.spotify.com/dashboard) |
| **Steam** | library, play time, friends, news | [an API key](https://steamcommunity.com/dev/apikey) |
| **YouTube** | search, numbers, comments | an API key from [Google Cloud](https://console.cloud.google.com/apis/credentials) |
| **Discord** | read channels, send messages | [a bot](https://discord.com/developers/applications) you invited to the server |
| **GitHub** | repositories, pull requests, checks | [your GitHub sign-in](coding.md#git-and-github) |

Press **Connect**, or paste the key and save. ALICE says what is missing.

In a terminal, `alice connect` lists them, `alice connect spotify` signs in, and `alice connect spotify --logout` signs
out.

## Google

If the Services page shows **Connect** under Google, press it and choose your account; that is all. ALICE then signs in with
her own Google client. Your tokens stay on your computer; ALICE's server only adds the client's key when you sign in and when
the sign-in is renewed, and keeps nothing. Google services that aren't offered there yet, ALICE in a browser and cloud chats
need a client of your own, as below.

Google wants you to make such a client once. It is free and takes about ten minutes, and ALICE walks you through
it: press **Google** on the Services page, or run

```bash
alice setup google
```

She opens each page and says what to press there. If you stop halfway, start it again; what is done stays done.

Don't skip **Publish app**: while the app is in "Testing", Google ends every sign-in after 7 days. You don't need Google's
verification, since only you use the app. That is also why the sign-in page may say "Google hasn't verified this app": press
Advanced, then **Go to ALICE**. If you set it up earlier and have to sign in every week, open
[Audience](https://console.cloud.google.com/auth/audience), press **Publish app** and connect each account once more.
If the button is grey, enter the home page `https://alicelabs.app`, the privacy policy `https://alicelabs.app/privacy` and the
authorized domain `alicelabs.app` in [Branding](https://console.cloud.google.com/auth/branding) first, without a logo.

ALICE reaches Gmail, Calendar, Drive, Docs and Sheets through Google's own servers for AI agents, which Google asks for from
1 February 2027. If you set it up before the steps mentioned them, open your client in
[Clients](https://console.cloud.google.com/auth/clients), tick **Use this client for an AI-powered agent**, turn on Google's
servers from the Services page, and connect each account once more. Until then she uses the old way, which ends on that day.
Google may ask you itself before a mail is sent or a file is shared; ALICE shows you its question and never answers it for
you.

After that, connect Calendar and Drive, and press **Add a Gmail account** for each mailbox. In a terminal:

```bash
alice connect gmail --account personal
alice connect gmail --account school
```

ALICE shows you a mail before she sends it. When an important one arrives, she tells you; which ones count is
`[gmail] notify_query`, written like a Gmail search.

**In cloud chats.** With an [ALICE account](phone.md), Settings → Connections → **Cloud and phone** has a switch for each
Gmail account, the calendar and Drive. All of them are off until you turn one on, also after **Yes, all of it**. While one is on, the
server holds its key: a cloud chat can read it and change things in it with your computer off, but it never sends mail. It
leaves a draft instead. Turn it off, or disconnect it on the computer, and it is gone from the server about a minute after the
computer is online. To end the server's access at once, remove ALICE's access in your
[Google account](https://myaccount.google.com/connections); your computer then has to sign in again too. Spotify and
connections you made yourself stay on the computer.

## Sites without a connection

WhatsApp, Instagram and TikTok offer nothing for personal accounts. ALICE uses them the way you do, in the browser:
[Apps](apps.md).

## Your own service

Most web services can be added with a short text file, without code. **Add a service** on the Services page starts one;
[Connect a service](../CONNECT.md) explains the format.

## Where the sign-ins are

Keys are in `~/.alice/.env` and sign-ins in `~/.alice/connect.json`, readable only by you. What ALICE reads in a service
counts as [outside content](permissions.md#what-she-reads-is-not-an-order), and messages she sends always need your
approval.
