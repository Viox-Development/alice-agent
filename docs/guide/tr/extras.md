# Notlar, sabah özeti, haftalık rapor

[English](../extras.md) · Türkçe

## Notlar

"Alice, not al: zıplama hatası yalnız eğimde oluyor." Sonra: "geçen hafta ne not almıştım?"

```bash
alice notes add "zıplama hatasına bak"
alice notes search zıplama 30d
alice notes undo                     # sonuncuyu sil
```

Uygulamada Hafıza sayfasındaki **Hızlı notlar** altında, telefonda Diğer → Notlar altında.

## Sabah özeti

Hava durumu, bugünkü programın ve takvimin, Odak'ta seni bekleyen ya da günü gelen en çok üç görev, gece çalışan işler ve
dünkü notlar. `alice brief` ile oku ya da her sabah
söylesin: Ayarlar → Otomasyonlar → Kurallar ve görevler → **Sabah özeti**.

Şehrini bilmesi gerekir, haftanı da bilebilir:

```toml
[brief]
city = "Istanbul"
days = { pazartesi = "okul", salı = "staj" }
```

Takvim için [Google bağlantısı](connections.md#google) gerekir.

## Haftalık rapor

Sıcaklıklar, disk, en çok bellek kullananlar ve haftanın uyarıları, bir sayfa olarak. `alice report --open` hemen
hazırlar; her hafta gelsin istersen aynı ayar sayfasındaki **Haftalık rapor**.

## Müzik, ses, kapatma

"Sıradaki şarkı", "sesi yüzde 30 yap", "20 dakika sonra müziği durdur", "bir saat sonra bilgisayarı kapat". Kapatmadan
önce sorar, "kapatmayı iptal et" geri alır.

Windows'ta ses düzeyi tam olsun istersen `pip install pycaw` çalıştır. Linux `playerctl` ister.

## Resim

"Bana yağmurluklu bir tilki çiz" elindeki ilk resim servisiyle bir resim yapar: abonelik, Cloudflare ya da faturalı bir
Gemini anahtarı. `Pictures/ALICE` klasörüne kaydedilir. Sırayı değiştirmek için
[ayar listesi](../../reference/config.md#images).

Bu, hazır bir resim dosyası. Ekrandaki bir programda çizmesi için [ALICE Live](live.md#çizdir).
