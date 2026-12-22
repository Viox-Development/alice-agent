# Akışlar

[English](../feeds.md) · Türkçe

Akış, [bağlı bir servisi](connections.md) izler, orada yeni bir şey olunca sana söyler. İstemen yeter:

> "Ahmet Steam'de oyuna girince söyle, ama gece söyleme"\
> "Discord'da biri bana acil bir şey yazarsa haber ver"

ALICE serviste neler olduğuna bakar, akışı kurar ve ne anladığını söyler. [Arka plan çekirdeği](core.md) çalışırken işler.

Ayarlar → Otomasyonlar → Kurallar ve görevler → Akışlar hepsini listeler. **Dene** hemen bakar, her öğe için sana
söylenir miydi, neden, onu gösterir.

## Kendin yazmak

`~/.alice/feeds.toml` dosyasındalar; `alice feeds --new` örnekli bir dosya hazırlar.

```toml
[[feed]]
name = "discord_genel"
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
ask = "Bu mesaj bana bir şey soruyor ya da acil mi?"

[feed.escalate]
regex = '\b(acil|hemen)\b'
```

`title` ve `body` içine öğenin kendi alanlarını süslü parantezle yazarsın.

### Hangileri sayılır

`[feed.when]` neyi duyacağını belirler. İçindekilerin hepsi doğru olmalı:

| Anahtar | |
|---|---|
| `any`, `all`, `none` | kelimelerden biri, hepsi ya da hiçbiri geçer |
| `regex` | bir kalıba uyar |
| `fields` | alanın değeri budur: `{ "author.username" = ["ahmet"] }`; `"*"` boş değil demek |
| `min`, `max` | sayı yeterince büyük ya da küçük: `{ "statistics.viewCount" = 1000 }` |
| `ask` | küçük bir model soruna evet der; istek harcadığı için en son sorulur |

`[feed.escalate]` ile eşleşen öğe acildir, sessiz saatte bile hemen gelir.

### Yeni öğe ya da değişiklik

Akış normalde yeni öğeleri bildirir. `mode = "change"` ve `watch = ["gameextrainfo"]` ile bir öğenin o alanı değişince
bildirir, örneğin arkadaşın oyuna girince. Yazıda `{prev.field}` eski değerdir.

### Ne zaman söylenir

| Anahtar | |
|---|---|
| `every_minutes` | kaç dakikada bir bakar (10) |
| `quiet` | tutulacağı saatler; sonunda tek özet gelir |
| `digest_minutes` | tek tek yerine bu sürede bir özet |
| `cooldown_minutes` | mesajdan sonra ara; o sırada gelenler toplanır |
| `agent` | ALICE'in onunla yapacağı iş, örneğin "özetle" |
| `enabled` | `false` akışı silmeden kapatır |

İlk bakışta bir şey bildirilmez, yoksa eskilerin hepsi birden gelirdi. Her bakışta en çok beş mesaj gelir.

`alice feeds --test discord_genel` neyin geçeceğini ve nedenini kimseye haber vermeden gösterir.
