# Telefon

[English](../phone.md) · Türkçe

Android uygulamasıyla bilgisayarındaki ALICE ile konuşur, ne yaptığını görür, onay verir, bildirimlerini alırsın. iPhone
uygulaması yok; aynı sayfa telefonun tarayıcısında da açılır ama daha azını yapar.

## Bağla

1. Bilgisayarda: Ayarlar → Bağlantılar → **Telefon ve cihazlar** → **Telefondan ALICE** düğmesini aç. Bir QR kod çıkar.
2. Telefonda [`ALICE.apk`](https://github.com/Viox-Development/alice-agent/releases/latest/download/ALICE.apk) dosyasını
   indirip aç. Android bir kez oradan uygulama kurulsun mu diye sorar.
3. Uygulamada **QR kodu okut** düğmesine bas.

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

**ALICE hesabı.** Bilgisayarda (Ayarlar → Bağlantılar → Telefon ve cihazlar) ve uygulamada aynı hesaba giriş yap.
Telefon bilgisayara her yerden, uçtan uca şifreli ulaşır. **Bulutu** da kullanabilir: sunucuda, bütün bilgisayarlar
kapalıyken de çalışan ikinci bir ALICE. Bulut sohbetinde dosyalar, kod ve web var, bilgisayarın yok. Notların ve
girişlerin sunucuya yalnız **Yükle** dediğinde gider, neyin gideceğini önceden görürsün.

Yeni cihaz, zaten kullandığın birinden onaylanır. İkisinin gösterdiği parmak izini karşılaştır.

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
