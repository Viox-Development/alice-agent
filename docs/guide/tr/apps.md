# Uygulamalar

[English](../apps.md) · Türkçe

ALICE bazı uygulama ve sitelerin yolunu bilir, "WhatsApp'tan Ahmet'e geliyorum yaz" demen yeter.

| Uygulama | Ne yapabilir |
|---|---|
| WhatsApp | gönderir, okur, arar; webde ya da masaüstü uygulamasında |
| Instagram | mesajlar, profiller, akış |
| TikTok | arama, profiller |
| YouTube | arar ve oynatır |
| Gmail | yazar, gelen kutusunu açar |
| Discord | mesajlar, ses kanalları, mikrofonu kapatma |
| Spotify | çalar, durdurur, geçer, listeler |
| Steam | kütüphane, mağaza, arkadaşlar, oyun başlatma |

Web için girişleri hatırlayan kendi tarayıcı penceresini kullanır: bir kez giriş yaparsın, kalır. Programlarda onların
kendi penceresini kullanır. [Bağlantısı](connections.md) varsa onu seçer, daha hızlıdır.

Başkasına giden mesajı her zaman önce sana sorar.

## Kendi tarayıcın

ALICE her gün kullandığın tarayıcıda, açık sekmelerinle de çalışabilir. Bunun için eklentisi gerekir:

1. Chrome, Edge ya da Opera'nın uzantılar sayfasını aç, geliştirici modunu aç.
2. **Paketlenmemiş öğe yükle** de ve ALICE'in kurulu olduğu klasördeki `alice/extension` klasörünü seç.

Bağlıyken o tarayıcıyı kullanır. Kalan her şey kendi penceresinde sürer.

## Başka bir uygulama öğret

`~/.alice/apps.toml` dosyasına bir tarif yaz. Uygulamanın yerini ve her işi bir cümleyle anlatır:

```toml
[trello]
kind = "web"
url = "https://trello.com"
keywords = "trello|pano"
sends = ["yorum"]

[trello.flows]
yeni_kart = "Açık panoda {liste} listesine {baslik} adında bir kart ekle"
yorum = "{baslik} kartını aç, {metin} yorumunu yaz"
```

`kind`, `url` ile `"web"`, `exe` ile `"app"` ya da derin bağlantı için `"protocol"` olur. Program için
`target = "desktop"` ve başlığının bir parçasıyla `window` ekle. `sends` içindeki iş başkalarına gider, hep sorar.

Hazır bir tarifle aynı adı verirsen yalnız yazdığın alanlar değişir. Hazır olanlar
[alice/apps.toml](../../../alice/apps.toml) dosyasında.
