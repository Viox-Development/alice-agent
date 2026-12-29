# Hafıza

[English](../memory.md) · Türkçe

ALICE senin, çevrenin ve işlerinin önemli yanlarını hatırlar. Hafızası bilgisayarında bir klasör dolusu düz Markdown notu:
`~/.alice/kasa`. Siz konuşurken oraya bakar, saklamaya değer olanı yazar.

> "Sınavımın ayın 14'ünde olduğunu hatırla"\
> "Logo için ne karar vermiştik?"\
> "Eski adresimi unut"

Hiçbir şey gizli değil: uygulamada **Hafıza** sayfasını aç, istediğin notu oku, değiştir, sil.

## Hafıza sayfası

* **Solda** notlar ve klasörler. Sürükleyip taşırsın, F2 adını değiştirir, sağ tık gerisini gösterir.
* **Ortada** not; okur ya da düzenlersin. `[[` yazınca başka bir nota bağlanır.
* **Sağda** buraya bağlananlar, başlıklar ve etiketler.

| Tuşlar | |
|---|---|
| Ctrl+O | adıyla not aç |
| Ctrl+P | komutlar |
| Ctrl+N | yeni not |
| Ctrl+E | oku ya da düzenle |
| Ctrl+G | notları ağ olarak göster |

Arama kelime, `path:` ve `tag:` alır. Silinen notlar `~/.alice/backups/kasa-trash/` klasörüne gider.

"Not al" diyerek yazdırdığın kısa notlar ayrı bir şey: [Notlar](extras.md#notlar).

## Gece toparlaması

Çekirdek çalışıyorsa her gün 03:00'ten sonra ALICE notlarını gözden geçirir, güvenle düzeltilebilecekleri düzeltir:
tekrarlar, kopuk bağlantılar, eskimiş görevler. En çok sekiz not değiştirir, hiçbirini silmez. İki not birbiriyle
çelişiyorsa sabah sana sorar.

Her not önceden kopyalanır. Hafıza sayfasındaki **Hafıza bakımı** ne yaptığını gösterir, **Bu çalışmayı geri al** eski
haline döndürür. **Şimdi toparla** elle başlatır.

Yalnız o gece kendi yazdığını geri alır, hiçbir notu silmez.

## Notlar kaybolursa

Bir cihazdan çok sayıda not birden kaybolursa öbür cihazlar kendilerininkini saklar ve ALICE Hafıza sayfasında sana sorar:
**Kalsın** dersen her yere geri gelirler, **Sil** dersen giderler. Bir cihazın başka bir cihaz için sildiği notlar
`~/.alice/sync/memory-trash/` içinde 30 gün durur.

Notları bir kopyadan geri koymak için (`~/.alice/backups/kasa-care/` içinden biri, `memory-trash` içinden bir gün ya da
kendi kopyan):

```bash
alice memory restore KLASÖR           # ne yapacağını söyler
alice memory restore KLASÖR --apply   # yapar
```

Hiçbir şeyin üstüne yazmaz: sende başka bir hali olan not kalır, kopyadaki onun yanına konur.

## Projelerin

ALICE bilgisayarındaki kod projelerini de bilir, "Unity projemi aç" demen yeter. Onları bilinen yerlerde kendisi bulur.
Eksik varsa klasörünü ekle:

```toml
[projects]
paths = ["D:/Games/Unity"]
```

Aynı yerde `enabled = false` aramayı durdurur.

## Kapatmak

```toml
[memory]
enabled = false
```

O zaman sohbetin dışında bir şey hatırlamaz. Notların yerinde kalır.

## Bilmekte fayda var

* Altındaki motor ALICE ile gelen [beyin](../../../alice/beyin/README.md). Notlar sıradan dosyalar, Obsidian ve başka
  editörler de açar.
* [ALICE hesabı](phone.md#evden-uzakta) kullanıyorsan hafıza sunucuya yalnız **Bulut ve telefon** sayfasında
  işaretlersen gider.
