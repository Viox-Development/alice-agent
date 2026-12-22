# Telefon

[English](../phone.md) · Türkçe

Android uygulamasıyla bilgisayarındaki ALICE ile konuşur, ne yaptığını görür, onay verir, bildirimlerini alırsın. iPhone
uygulaması yok; aynı sayfa telefonun tarayıcısında da açılır ama daha azını yapar.

## Bağla

1. Bilgisayarda: Ayarlar → Bağlantılar → **Bulut ve telefon** → **Telefondan ALICE** düğmesini aç. Bir QR kod çıkar.
2. Telefonda [`ALICE.apk`](https://github.com/Viox-Development/alice-agent/releases/latest/download/ALICE.apk) dosyasını
   indirip aç. Android bir kez oradan uygulama kurulsun mu diye sorar.
3. Uygulamada **Bilgisayarımdaki kodu tara** düğmesine bas.

Bunun için telefon ve bilgisayar aynı Wi-Fi'da olmalı. Kod ALICE'inin anahtarını taşır, başkasına gösterme. **Yeni
anahtar** eskisini geçersiz yapar.

## Uygulamada neler var

| | |
|---|---|
| **Sohbet** | bilgisayardaki sohbetler; resim, dosya ve sesle yazma |
| **Görevler** | seni bekleyenler, çalışanlar, zamanlanmış olanlar |
| **Oluştur** | hazırladığı belgeler, sayfalar, resimler ve yenileri |
| **Bilgisayar** | ekranı, açık pencereler, sıcaklıklar, müzik; kilitle, uyut, kapat; [ALICE Live](live.md) |
| **Diğer** | bütün ayarlar, notlar, sağlık, uygulamanın kendisi |

ALICE onay isteyince uygulamayı açmadan bildirimdeki **İzin ver** ya da **Reddet** ile cevap verebilirsin.

Bilgisayara ulaşılamazken yazdığın telefonda bekler, sonra kendiliğinden gider. Açtığın sohbetler okunur kalır.

## Aramalar

Aramak için üstteki ALICE resmine bas. O da seni arayabilir: "yarım saat sonra beni ara", "bitince ara". Telefon
kilitliyken de çalar. Resme dokunup sözünü kesersin, vedalaşınca kapatır.

## Evden uzakta

Wi-Fi'nın dışından ALICE'e ulaşmanın iki yolu var.

**ALICE hesabı.** Hesapla birlikte **bulutta ALICE** de gelir: bir sunucuda çalışan, bütün bilgisayarların kapalıyken de
cevap veren ikinci bir ALICE.

1. Bilgisayarda kenar çubuğundaki **Bulut**'a tıkla ve **Hesabınla devam et**'e bas. Tarayıcın açılır. Orada giriş yap ya da
   hesap aç, ikisi de aynı sayfa. ALICE kendiliğinden devam eder.
2. Gösterdiği kurtarma kodunu bir yere yaz. Bütün cihazlarını kaybedersen hesaptakilere dönmenin tek yolu o.
3. **Seç**'e bas ve bulutun neleri kullanabileceğini işaretle: yapay zeka hesaplarından ya da anahtarlarından biri,
   istersen notların da. İşaretlediklerini sunucu okuyabilir, çünkü bilgisayarın olmadan cevap vermesi gerekiyor.
   İşaretlemediklerinin hiçbirini okuyamaz.
4. **Yeni bulut sohbeti**'ne bas. Yazı kutusunun üstündeki satır sohbetin bulutta olduğunu söyler. Bilgisayar kapalıyken
   de sürer, telefonunda da görünür.
5. Telefon için **Telefonunu ekle** satırındaki **Kodu göster**'e bas. Uygulamada **Bilgisayarımdaki kodu tara**'yı seç,
   sonra bilgisayarda **İçeri al**'a bas.

Telefondan da başlayabilirsin: **Hesabınla devam et**, bilgisayar gerekmez. Yalnız bulutun modeli bir bilgisayardan gelir,
çünkü yapay zeka hesapların orada.

Hesapla telefon bilgisayarına da her yerden, uçtan uca şifreli ulaşır: aynı sayfada **Bu bilgisayarı öbür cihazlarımdan
kullan**'ı aç. Bulut sohbetinde dosyalar ve internet vardır ama bilgisayarın yoktur. Komutları da yalnız sunucuyu
çalıştıran kişi hesabın için açarsa çalıştırır.

Bir şeyi geri almak için o sayfada **Yeniden seç**'e bas ve işaretini kaldır. Daha önce gönderilen notlar, orada
**Buluttaki notları sil**'i işaretleyene kadar sunucuda kalır. Bilgisayarındaki notlar durur.

Yeni bir cihaz için her zaman kullandığın cihazlardan birinin onayı gerekir. Kodu okutmadan onayladıysan iki ekranda da
hesabın parmak izi çıkar, aynı olduğuna bak. Yanında başka cihaz yoksa kurtarma kodu içeri alır. İkisi
de yoksa bir hafta sonra hesabı boşaltıp baştan başlayabilirsin. Aynı sayfadaki **Hesabı sil** içindeki her şeyi siler.

**Kendi aktarma sunucun.** Hesap olmadan, kendi ücretsiz Cloudflare hesabındaki küçük bir program mesajları aktarabilir.
Node.js gerekir:

```bash
npx wrangler login       # bir kez
alice relay deploy
```

ALICE'i yeniden başlat, kodu yeniden okut. `alice relay` durumu gösterir, `alice relay off` kapatır.

Hesap sunucusunu kendin çalıştırmak istersen [Server](../../SERVER.md) (İngilizce).

## Güncellemeler

Uygulama kendini GitHub'dan günceller, bilgisayar kapalıyken de. Elle bakmak için Diğer → **Uygulama**.

## Akıllı saat

ALICE nabzını, adımlarını, stresini ve kan oksijenini kullanabilir; "bugün ne kadar yürüdüm?" gibi sorularda ve
[uçuş raporunda](sims.md). Saat telefondaki [Gadgetbridge](https://gadgetbridge.org) uygulamasına bağlı olmalı.

* **Birkaç dakikada bir:** Gadgetbridge veritabanını kendiliğinden dışa aktarsın, dosyayı Syncthing gibi bir programla
  bilgisayara kopyala, yolunu `[watch] export_path` içine yaz.
* **Canlı:** telefondaki bir otomasyon uygulaması nabzı ALICE'e yollar. `alice phone` adresi ve ne gönderileceğini
  gösterir.

`alice watch status` verinin ne sıklıkta geldiğini gösterir.
