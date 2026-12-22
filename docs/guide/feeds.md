# Feeds

English · [Türkçe](tr/feeds.md)

A feed watches a [connected service](connections.md) and tells you when something new happens there. Just ask for one:

> "Tell me when Ahmet starts a game on Steam, but not at night"\
> "Let me know when someone writes to me on Discord and it's urgent"

ALICE looks at what the service offers, sets it up and says what she understood. It works while the
[background core](core.md) runs.

Settings → Automations → Rules and tasks → Feeds lists them. **Try** looks right now and shows for each item whether you
would have been told, and why.

## Writing one yourself

They are in `~/.alice/feeds.toml`; `alice feeds --new` makes a file with examples.

```toml
[[feed]]
name = "discord_general"
connector = "discord"
action = "messages"
args = { channel_id = "123456" }
every_minutes = 5
title = "Discord · {author.username}"
body = "{content}"
quiet = "23:00-08:00"

[feed.when]
any = ["alice", "@everyone"]
none = ["bot"]
ask = "Is this message asking me something, or is it urgent?"

[feed.escalate]
regex = '\b(urgent|now)\b'
```

`title` and `body` take the item's own fields in braces.

### Which items count

`[feed.when]` decides what you hear about. Everything in it must be true:

| Key | |
|---|---|
| `any`, `all`, `none` | one, all or none of the words appear |
| `regex` | a pattern matches |
| `fields` | a field has a value: `{ "author.username" = ["ahmet"] }`; `"*"` means not empty |
| `min`, `max` | a number is large or small enough: `{ "statistics.viewCount" = 1000 }` |
| `ask` | a small model answers yes to your question; asked last, because it costs a request |

An item that matches `[feed.escalate]` is urgent and comes through at once, even in quiet hours.

### New items or changes

Normally a feed reports new items. With `mode = "change"` and `watch = ["gameextrainfo"]` it reports when that field of an
item changes, for example when a friend starts a game. In the text, `{prev.field}` is the old value.

### When you are told

| Key | |
|---|---|
| `every_minutes` | how often it looks (10) |
| `quiet` | hours to hold items back; one summary comes afterwards |
| `digest_minutes` | one summary in this time instead of single messages |
| `cooldown_minutes` | a pause after a message; what comes meanwhile is collected |
| `agent` | a job for ALICE to do with it, for example "summarize it" |
| `enabled` | `false` keeps the feed without using it |

The first look reports nothing, so that you don't get everything old at once. At most five messages come per look.

`alice feeds --test discord_general` shows what would pass and why, without telling anyone.
