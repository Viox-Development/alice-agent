# Güncellemeler

[English](../updates.md) · Türkçe

Yeni sürüm çıkınca ALICE kendini günceller. Uygulama açıkken çıkarsa sohbetin üstünde **Yeni sürüm hazır** diyen bir
çubuk belirir: **Güncelle ve yeniden başlat** ya da bir sonrakine kadar rahat bırakması için **Sonra**.

Kullanan yoksa arka plan çekirdeği kurar ve sessizce yeniden başlar.

Hemen bakmak için: Ayarlar → ALICE → Genel → **Şimdi denetle** ya da terminalde:

```bash
alice update --check      # yeni sürüm var mı, ne değişmiş
alice update              # kur
alice update --restart    # kur ve uygulamayı aç
```

## Güncelleme bozuk çıkarsa

Bir şey yapman gerekmez. Yeni sürüm önce ayrı bir süreçte denenir. Orada açılmazsa ya da 90 saniye dolmadan üst üste iki
kez kapanırsa ALICE önceki sürüme döner, sana bir kez söyler ve bir sonrakini bekler.

## Güncellemiyorsa

* **ALICE'in kendi dosyalarını değiştirdin.** Değişikliklerine dokunmaz, yalnız yeni sürüm çıktığını söyler.
  `alice update --force` kurar, değişikliklerin de kalır.
* **Yeni sürümün testleri bozuk ya da sürüyor.** Geçene kadar bekler.
* **ALICE'i zip olarak indirdin.** Böyle bir kopya güncellenemez. Bilinen yollardan biriyle yeniden
  [kur](install.md).

## Ayarlar

Ayarlar → ALICE → Genel sayfasında **Yeni sürüm çıkınca** seçeneği var: Otomatik, Haber ver ya da Kapalı. Gerisi
`config.toml` içinde:

```toml
[update]
mode = "auto"               # auto | notify | off
channel = "stable"          # stable: sürümler | main: her değişiklik, geliştiriciler için
check_every_minutes = 60
require_green_ci = true     # sürümün testleri geçene kadar bekle
```

Tek bir açılış için `ALICE_NO_UPDATE=1` denetimi atlar.

`ALICE-Setup.exe` ile kurulan ALICE hep sürümleri izler. Telefon uygulaması [kendi kendine](phone.md#güncellemeler)
güncellenir.
