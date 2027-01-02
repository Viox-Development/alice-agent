# DCS ve War Thunder

[English](../sims.md) · Türkçe

ALICE göstergeleri okuyan ve konuşan bir kanat arkadaşı gibi yanında uçar. Asla ateş etmez, bir şey bırakmaz. Yalnız
Windows'ta.

## Kur

[Arka plan çekirdeği](core.md), sesini duymak için de [Ses](voice.md) gerekir.

**DCS:** Ayarlar → ALICE → Araçlar → DCS World → **Kur** ya da `alice dcs install`. `Export.lua` dosyasına tek satır
ekler; SRS, TacView ve Helios ile yan yana çalışır. DCS'i yeniden başlat.

**War Thunder:** `config.toml` içine şunu yaz, çekirdeği yeniden başlat:

```toml
[sims]
warthunder = true
```

**Uyarıları duymak:** başta sessizdirler. **Ctrl+Shift+M** açar kapatır. Ne kadar yüksek olacakları Ayarlar → ALICE → Ses
sayfasında.

## Neler söyler

| | |
|---|---|
| **Yakıt** | kaç dakika kaldı, üsse uzaklık, en geç ne zaman dönmen gerektiği |
| **Yaklaşma** | hızlı, yavaş ya da tam hızında; çok hızlı alçalırsan uyarır, doğruysa susar |
| **Tehdit** | füzenin, kilidin ya da arkandaki düşmanın yönü |
| **Hatırlatma** | senin istediğin: "10 bin fitte söyle", "üsse 20 mil kala söyle" |

DCS'te F-16C ve F/A-18C'yi tam, öbür uçakları genel değerlerle bilir.

War Thunder'da oyunun kendi veri sayfasını okur. Füzeler orada yok, onun için ekranındaki küçük uyarı göstergesini
izler. Yerini değiştirdiysen söyle: `alice vision region X Y GENİŞLİK YÜKSEKLİK`. Oyuna dokunmaz.

## Kontrol listeleri ve dizlik (DCS)

* "İniş listesi" adım adım okur, tamam deyince devam eder. Kendi listelerin `~/.alice/checklists/` klasörüne, her adım
  bir `-` satırı olacak şekilde `.md` dosyası olarak girer.
* Listeler F-16C'nin. DCS'te F/A-18C uçururken motor çalıştırma, kalkış, iniş ve iniş sonrası için Hornet'in kendi
  listelerini okur. Kendi Hornet listelerin `~/.alice/checklists/fa18c/` klasörüne girer.
* "Dizliği hazırla" frekansları, noktaları ve brifingi yazar. "Not al: tanker 251.0" uçuşta bir satır ekler.

## Sesli komutlar (DCS)

* **Kokpit:** "iniş takımını indir", "flapları kaldır", "flare at", "telsizi 251 yap". Başkası yok, silah hiç yok.
* **Kanatlar:** "İkinci, sağdaki SAM'i bastır", "üçüncü eve dön", "hepsi toplan". Tek kişilikte ve sunucu sensen çalışır.
  Sıra sabit olsun istersen: `[sims] dcs_wingmen = ["Uzi 2", "Uzi 3"]`.

## Uçuştan sonra

Birkaç cümleyle özetler, grafikli bir raporu `~/.alice/flights/` klasörüne yazar. Birkaç uçuştan sonra seni hep neyin
düşürdüğünü fark eder, söyler ve o uyarıya bir ipucu ekler.

Çok oyunculu sunucu veri aktarımına izin vermiyorsa söyler. Kontrol listeleri, dizlik ve sesli komutlar orada da
çalışır.

`alice dcs status` veri geliyor mu gösterir, `alice dcs uninstall` betiği geri çıkarır.
