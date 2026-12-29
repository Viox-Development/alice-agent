# Arka plan çekirdeği

[English](../core.md) · Türkçe

Çekirdek, ALICE'in açık pencere yokken de çalışan parçası. Bilgisayarı izler, bir şey ters gidince söyler, zamanlanmış
işleri yapar, "Hey Alice" demeni dinler. Saatin yanında küçük bir simge olarak görünür.

Ayarlar → Sistem → **Çekirdek** çalışıp çalışmadığını gösterir; oradan başlatır, durdurur, yeniden başlatırsın. Hep orada
olsun istersen **Windows açılınca başlasın** düğmesini aç. Terminalde: `alice core status`, `alice core run`,
`alice core install`.

## Bir şey olunca söylesin

Bazı uyarılar baştan var: işlemci ya da ekran kartı çok ısınmış, bellek hep dolu, disk dolmak üzere, bir program durmadan
büyüyor.

Kendininkini düz cümleyle ekle, sohbette ya da Ayarlar → Otomasyonlar → **Kurallar ve görevler** sayfasında:

> "GPU 5 dakika 80 derecenin üstünde kalırsa söyle"\
> "D diskinde 20 GB'tan az kalınca uyar"

ALICE kaydetmeden önce nasıl anladığını gösterir. Terminalde:

```bash
alice rules add "CPU on dakika %90'ın üstünde kalırsa söyle"
alice rules            # listele; "alice rules off <id>" birini kapatır
```

## Zamanlanmış görevler

Aynı kutu zamanı olan işleri de alır:

> "Her pazar gecesi D:\Unity'yi E:\Yedek içine ziple"\
> "Hafta içi her gün 9'da depoda ne değişmiş söyle"

Sonuç bildirim olarak gelir. Bilgisayar kapalı olduğu için kaçan görev bir sonraki açılışta bir kez yapılır. Onay verecek
kimse olmadığından tehlikeli adım reddedilir; bunu `[core] task_permission_mode` değiştirir.

Hatırlatıcı ("yarın 7'de ilacımı hatırlat") saati gelince gösterilir; gece ve oyun sırasında da, hem bilgisayarda hem
telefon uygulamasında. O an hiçbir model cevap vermezse yazdığın sözler yine gelir. Tek seferlik başka işler üç kez daha
denenir, yapılamazsa listede kalır.

```bash
alice tasks                # son sonuçlarıyla liste
alice tasks run <id>       # şimdi yap
```

## Modlar

Çekirdek ne yaptığını fark eder, gerektiğinde sessiz kalır.

| Mod | Ne zaman | Ne yapar |
|---|---|---|
| **flight** | DCS ya da War Thunder açıkken | yalnız uçuş ve kritik mesajlar; ekran kartına dokunmaz |
| **quiet** | 00:30 ile 08:00 arası | yalnız uyarılar ve hatırlatmamı istediklerin, konuşma yok |
| **dev** | bir editör ya da Unity açıkken | |

Tuttukları sonra gelir. Bir modu sabitlemek için Çekirdek sayfasındaki **Odak** ya da
`alice core mode quiet`; `alice core mode auto` geri alır. Saatler ve programlar [ayar
listesinde](../../reference/config.md#core), `[core]` bölümünde.

## Oyundan önce

`/free`, ALICE'in tuttuğu ama şu an kullanmadığı belleği boşaltır ve ne kadar olduğunu söyler. Oyundan ya da yerel bir
modelden önce kullan; aynı düğme Çekirdek sayfasında **Bellek boşalt** adıyla var, ya da "bellek boşalt, oyun
oynayacağım" de. Tarayıcısını (girişler kalır, açık sekmeler kapanır), boştaki MCP sunucularını ve ses modellerini
kapatır. Kullanımda olan kalır: süren bir iş, üzerinde çalıştığı bir sayfa, konuşan biri. "Hey Alice" dinlemeye devam
eder ve biri konuşunca modelini yeniden yükler.

Gerisi de kendiliğinden geri gelir. Açık pencere belleğini tutar; on dakika içinde simge durumuna küçültürsen, ayarlar
kapalıysa ve içinde gönderilmemiş ya da süren bir şey yoksa hemen boşaltır. `/free` olmadan da bunların çoğu birkaç
boş dakikadan sonra olur; süreler [`[resources]`](../../reference/config.md#resources) bölümünde.

## Bilgisayara dönünce

90 dakikadan uzun ayrı kalıp dönersen, söyleyecek bir şey varsa ALICE seni karşılar: bugünkü takvimden kalanlar ve
okunmamış önemli mailler. Sabahın ilk dönüşünde hava durumunu ve programını da ekler. "Hey Alice" demeden cevap
verebilirsin. Düğmesi ve saatleri Ayarlar → ALICE → Ses sayfasında.

## KAIROS: kendi kendine göz atar

Başta kapalı. Açıkken ALICE ara ara uyanır, takvimine, maillerine, GitHub'a ve hafızasına bakar, yalnız gerçekten işe
yarayacak olanı söyler. Odak'taki açık görevlerini de bilir, günü gelene bakar. Yalnız okur, bir şey değiştirmez, her
seferinde en çok bir mesaj atar. Acelesi olmayanı Odak → **Önerilen** altına bırakır.

Ayarlar → ALICE → **KAIROS** sayfasından aç. Günde kaç kez uyanabileceği, kaç token harcayabileceği, ne zaman susacağı ve
nereye bakabileceği de orada. **Şimdi uyandır** ile denersin.

## Geceleri

03:00 ile 07:00 arasında kendi günlüklerini okur; tekrar eden hataları, fazla sık gelen mesajları, bozulan araçları arar.
Sabah ne bulduğunu söyler, düzeltmeyi önerir; sen evet demeden bir şey değiştirmez. Rapor `~/.alice/night/` klasöründe.

[Hafızasını da](memory.md#gece-toparlaması) o sırada toparlar.

## Neyi kaydeder

Çekirdek 15 saniyede bir işlemciyi, belleği, diski, sıcaklıkları ve en çok kaynak kullanan programları kaydeder, 30 gün
tutar. Böylece "dün oynarken GPU kaç dereceydi?" diye sorabilirsin. Bilgisayarından çıkmaz.

Windows'ta işlemci sıcaklığı için
[LibreHardwareMonitor](https://github.com/LibreHardwareMonitor/LibreHardwareMonitor) çalışıyor olmalı.
