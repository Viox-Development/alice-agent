# Ekran yazısı akışı

[English](../timeline.md) · Türkçe

Akış açıkken ALICE ekranında gördüğün yazıları saklar, sonra sorabilirsin:

> "Geçen hafta Discord'da birinin attığı bağlantıyı bul"\
> "Dünkü hata mesajı neydi?"

Başta kapalı. Şimdilik yalnız Windows'ta kaydeder.

## Aç

Ayarlar → Sistem → Çekirdek → **Akış tut**, sonra çekirdeği yeniden başlat.

ALICE 30 saniyede bir öndeki pencere değiştiyse yazısını okur. Yazıyı, programın adını ve pencere başlığını saklar. Resim
saklamaz.

## Neleri almaz

* oyunlar, parola yöneticileri, gizli tarayıcı pencereleri
* Windows'un oturum açma ve izin pencereleri
* başlığında "parola", "banka" ve benzeri kelimeler olan pencereler

Kendininkini ekle:

```toml
[timeline]
enabled = true
exclude = ["whatsapp"]   # program adı ya da başlıktan bir kelime
keep_days = 30
```

## Nerede duruyor

`~/.alice/timeline.db` dosyasında, yalnız bu bilgisayardaki hesabının okuyabileceği şekilde şifreli. Hiçbir yere
yüklenmez. Sorduğunda buldukları, sana cevap veren modele gider.

```bash
alice timeline status
alice timeline search "discord bağlantı"
alice timeline wipe                    # hepsini sil
```
