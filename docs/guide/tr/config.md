# Ayarlar ve dosyalar

[English](../config.md) · Türkçe

Neredeyse her şey uygulamanın [Ayarlar](desktop-app.md#ayarlar) penceresinden değişir. Hepsi tek bir metin dosyasında,
`config.toml` içinde durur, elle de düzenleyebilirsin. Her satır varsayılanıyla
[ayar listesinde](../../reference/config.md) (İngilizce).

## Ayar değiştir

Terminalde:

```bash
alice config list voice                     # bir bölüm
alice config get agent.permission_mode
alice config set core.interval 30
```

Ya da dosyayı aç, değiştir, kaydet. Çoğu hemen geçerli olur. Ses, ekran katmanı, hızlı çubuk ve akış kendi ayarını arka
plan çekirdeği başlarken okur: Ayarlar → Sistem → Çekirdek sayfasından yeniden başlat.

Dosyada yazım hatası varsa ALICE varsayılan ayarlarla açılır ve neyin yanlış olduğunu söyler. `alice init --force`
varsayılanlarla yeni bir dosya yazar.

## Ne nerede

Hepsi `~/.alice` klasöründe, Windows'ta `C:\Users\<sen>\.alice`. Başka bir klasör için `ALICE_HOME` ortam değişkenini
ayarla.

| | |
|---|---|
| `config.toml` | ayarlar |
| `.env` | anahtarlar |
| `instructions.md`, `personality.md` | [ne bilsin, nasıl konuşsun](customize.md#talimatlar) |
| `sessions/` | sohbetler ve yapıştırdığın ya da çektiğin resimler (`<id>.pictures`, sohbet başına en çok 40 MB; sohbetle birlikte silinir) |
| `kasa/` | [hafıza](memory.md) |
| `projects/` | [projeler](projects.md) |
| `commands/`, `skills/`, `agents/`, `plugins/` | [senin eklediklerin](customize.md) |
| `attachments/`, `tmp/` | eklediğin dosyalar, ona lazım olanlar; eskiyince silinir |
| `*.log`, `logs/` | [günlükler](troubleshooting.md#günlükler) |

ALICE'i yedeklemek için klasörü kopyala. İçinde anahtarların var, kopyayı güvenli bir yerde tut.

## En çok sorulan ayarlar

```toml
[agent]
default_permission_mode = ""   # yeni sohbetler neyle başlasın: ask | auto | yolo
compact_at_tokens = "auto"     # uzun sohbet ne zaman özetlensin; ya da token sayısı
max_steps = 80                 # durup devam edeyim mi diye sorana kadar kaç adım
turn_token_budget = 0          # bir isteğin harcayabileceği token; 0 = sınırsız

[ui]
language = "tr"                # en | tr

[thinking]
default = "low"                # off | auto | on | low | medium | high | xhigh | max
```

`[thinking]` her rol için de bir satır alır, örneğin `fast = "off"`. Modeller ve roller [Model seçimi](models.md)
sayfasında.

## Elle sağlayıcı ekle

OpenAI tarzı API'si olan her servis sağlayıcı olabilir:

```toml
[providers.my-server]
base_url = "http://192.168.1.20:8000/v1"
api_key_env = "MY_SERVER_API_KEY"
max_input_tokens = 32000
```

[Uygulama da aynısını yapar](keys.md#kendi-sunucun), gerisini kendisi bulur.

ALICE bir modeli yanlış tanıyorsa ona ayrı bir tabloda doğrusunu yaz:

```toml
[models."my-server:some-model"]
context = 128000
tools = true
vision = false
thinking_style = "none"
```

## Resim görmeyen model

Ana model resim göremiyorsa ALICE ekranı başka bir modele anlattırır, anlatımı ona verir. Bu, `[roles]` içindeki
`vision` rolüdür. Eski ekran görüntüleri sohbetten kendiliğinden çıkar; kaç tanesinin kalacağını
`[agent] keep_images` belirler.
