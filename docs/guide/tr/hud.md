# Ekran katmanı (HUD)

[English](../hud.md) · Türkçe

HUD, oyunlar dahil ekrandaki her şeyin üstünde duran saydam bir katman. ALICE duymaktan çok görmenin kolay olduğu şeyleri
orada gösterir. Tıklamalar içinden geçer, klavyeyi almaz, ALICE'in kendi ekran görüntülerinde çıkmaz.

Başta kapalı. Ayarlar → Sistem → Çekirdek → **HUD'ı göster**, sonra çekirdeği yeniden başlat. Nasıl göründüğünü görmek
için: `alice hud --demo`.

## Neler gösterir

* **ALICE'in imleci**, tıklayacağı yere giderken; yanında da söylediği
* **Rehber işaretleri:** nereye tıklayacağını gösteren daireler, kutular, oklar, notlar. Windows'ta kaydırsan
  ya da pencereyi taşısan da o şeyin üstünde kalırlar. "Çizimleri temizle" ya da iki kez Esc siler.
* **Bildirimler**, köşede kart olarak
* **Uçuş tehditleri**, geldikleri kenarda ([DCS ve War Thunder](sims.md))
* **Ses:** dinliyor mu, düşünüyor mu, konuşuyor mu
* Değişince şarkı, sınıra yaklaşınca sıcaklık ve bellek

[ALICE Live](live.md#nasıl-çalışacağını-seç) içindeki Rehber ve Önizleme, katman kapalıysa lazım olduğu sürece kendileri
açar.

## Ne kadar göstersin

| `[hud] mode` | |
|---|---|
| `"auto"` | masaüstünde her şey, oyunda yalnız tehdit ve uyarı (varsayılan) |
| `"all"` | her yerde her şey |
| `"game"` | yalnız tehditler, uyarılar ve oyunla ilgili olanlar |
| `"quiet"` | yalnız kritik olanlar |

Windows'ta tuşları da var: **Ctrl+Alt+H** gizler, **Ctrl+Alt+K** modu değiştirir, **Ctrl+Alt+J** tuttuğu son bildirimleri
getirir.

## Görünüşü

Ayarlar → ALICE → Bilgisayar kontrolü → **Ekrandaki çizimler** bölümünde işaretlerin rengi, etiketlerin boyu ve zemini,
ALICE'in sözleri imlecinin yanında dursun mu seçenekleri var.

Sisteminin ayarlarından animasyonları kapattıysan burada her şey hareket etmeden, bir anda belirir.

Hangi monitör gibi başka ayarlar [`[hud]`](../../reference/config.md#hud) bölümünde.

## Görünmüyorsa

* Tam ekran (exclusive) oyun onu gizler. Kenarlıksız pencere kullan.
* Linux compositor'lı bir X11 oturumu ister.
* `alice hud --demo` neden açılamadığını söyler.
