# Telefon

[English](../phone.md) · Türkçe

Android uygulamasıyla bilgisayarındaki ALICE ile konuşur, ne yaptığını görür, onay verir, bildirimlerini alırsın. iPhone
uygulaması yok; aynı sayfa telefonun tarayıcısında da açılır ama daha azını yapar.

## Bağla

1. Bilgisayarda: Ayarlar → Bağlantılar → **Bulut ve telefon** → **Telefondan ALICE** düğmesini aç. Bir QR kod çıkar.
2. Telefonda [`ALICE.apk`](https://github.com/Viox-Development/alice-agent/releases/latest/download/ALICE.apk) dosyasını
   indirip aç. Android bir kez oradan uygulama kurulsun mu diye sorar.
3. Uygulamada **Bilgisayarımdaki kareyi okut** düğmesine bas.

Bunun için telefon ve bilgisayar aynı Wi-Fi'da olmalı. Kod ALICE'inin anahtarını taşır, başkasına gösterme. **Yeni
anahtar** eskisini geçersiz yapar.

Uygulama bir Wi-Fi ağında önce kendi bilgisayarınla konuştuğundan emin olur. Ondan önce hiçbir şey göndermez, anahtarın
kendisini hiç göndermez. ALICE 0.10.0 ve öncesi bu kontrole cevap veremez: ona ulaşmanın başka yolu yoksa uygulama bu
bilgisayarın senin olup olmadığını sorar. Evet dersen anahtar oraya gider: bunu yalnız evdeyken yap ya da bilgisayardaki
ALICE'i güncelle.

Wi-Fi'daki bağlantı şifreli değildir. Aynı ağda dinleyen biri yazılanları okuyabilir, duyduğuyla orada on dakika senin
yerine iş yaptırabilir. Telefonun tarayıcısında bu süre sen yeni anahtar yapana kadar sürer, tarayıcı hangi bilgisayarın
cevap verdiğine de bakamaz. Güvenmediğin bir ağda hesabı ya da kendi aktarma sunucunu kullan (aşağıda).

## Uygulamada neler var

| | |
|---|---|
| **ALICE** | bilgisayardaki sohbetler; resim, dosya ve sesle yazma |
| **Odak** | seni bekleyenler, çalışanlar, zamanlanmış olanlar |
| **Prizma** | hazırladığı belgeler, sayfalar, resimler ve yenileri |
| **Bilgisayar** | ekranı, açık pencereler, sıcaklıklar, müzik; kilitle, uyut, kapat; [ALICE Live](live.md) |
| **Diğer** | bütün ayarlar, notlar, sağlık, uygulamanın kendisi |

ALICE onay isteyince uygulamayı açmadan bildirimdeki **İzin ver** ya da **Reddet** ile cevap verebilirsin. Android 12'den
beri **İzin ver** için telefonun kilidi açık olmalı.

Bilgisayara ulaşılamazken yazdığın telefonda bekler, sonra kendiliğinden gider. Açtığın sohbetler okunur kalır.

## Bir yanıtı bildir

Yanıtın altındaki bayrak **Bu yanıtı bildir** kutusunu açar: bir sebep seç, istersen not ekle, yanıtın metni de gitsin
istiyorsan kutuyu işaretli bırak. Göndermeden önce neyin gideceğini görürsün. Hesap sunucunu işleten kişiye gider (bulut
sohbetlerinde ve tarayıcıda da); kimse alamıyorsa ALICE gönderilmediğini söyler.

## Aramalar

Aramak için üstteki ALICE resmine bas. O da seni arayabilir: "yarım saat sonra beni ara", "bitince ara". Telefon
kilitliyken de çalar. Resme dokunup sözünü kesersin, vedalaşınca kapatır.

## Evden uzakta

Wi-Fi'nın dışından ALICE'e ulaşmanın iki yolu var.

**ALICE hesabı.** Hesapla birlikte **bulutta ALICE** de gelir: bir sunucuda çalışan, bütün bilgisayarların kapalıyken de
cevap veren ikinci bir ALICE.

1. Bilgisayarda kenar çubuğundaki **Bulut**'a tıkla ve **Hesabınla devam et**'e bas. Tarayıcın açılır. Google'ı seç ya da
   mail adresini yazıp gelen kodu gir. Henüz hesabın yoksa sayfa bir kez açılsın mı diye sorar. ALICE kendiliğinden devam
   eder.
2. Gösterdiği kurtarma kodunu sakla: dosya olarak kaydet ya da bir yere yaz. Bütün cihazlarını kaybedersen hesaptaki
   şifreli bilgileri yalnız bu kod açar.
3. ALICE bir kez hepsi bulutta da çalışsın mı diye sorar ve ne gideceğini söyler: API anahtarların adlarıyla, senin
   hakkında tuttuğu notlar sayısıyla. **Evet, hepsi** dersen sonradan eklediğin anahtarlar ve notlar da kendiliğinden
   gider. Gideni sunucu okuyabilir, çünkü bilgisayarın olmadan cevap vermesi gerekiyor. **Şimdi değil** hiçbir şey
   göndermez. Yapay zeka hesapların bu evete dahil değildir: **Kendim seçeyim** bir liste açar, orada her hesabı, anahtarı
   ve notları kendin işaretleyip **Başla**'ya basarsın.
4. İlk bulut sohbetin açılır. Yazı kutusunun üstündeki satır bulutta olduğunu söyler. Bilgisayar kapalıyken de sürer,
   telefonunda da görünür. Yenisini **Yeni bulut sohbeti** ile açarsın. Modelin adının yazdığı düğme bu sohbetin
   modelini seçer, telefonda da. Orada anlattıkların ALICE'in her yerdeki hafızasına girer.
5. Telefon için **Telefonumu ekle**'ye bas. Uygulamada **Bilgisayarımdaki kareyi okut**'u seç, sonra bilgisayarda
   **Ekle**'ye bas.

Google ile de gelsen kodla da gelsen bir mail adresi bir hesaptır. Parolayı ya da parmak izini sonradan **Nasıl giriş
yapıyorsun** altından eklersin, onlar var olan hesabını açar. Telefon uygulamasında bu telefonun parmak izini, yüzünü ya
da ekran kilidini **Giriş yolların** altından uygulamadan çıkmadan ekler, ilk ekranda da onunla giriş yaparsın. Bunu
yapamayan telefon tarayıcıda devam eder.

Telefondan da başlayabilirsin: **Hesabınla devam et**, bilgisayar gerekmez. Yalnız bulutun modeli bir bilgisayardan gelir,
çünkü yapay zeka hesapların orada.

Hesapla telefon bilgisayarına da her yerden, uçtan uca şifreli ulaşır: aynı sayfada **Bu bilgisayarı öbür cihazlarımdan
kullan**'ı aç. Bulut sohbetinde dosyalar, internet ve
[onun için açtığın Google bağlantıları](connections.md#google) vardır ama bilgisayarın yoktur. Komutları da yalnız sunucuyu
çalıştıran kişi hesabın için açarsa çalıştırır. Tarih ve saatte, bulut sohbetlerini en son açtığın cihazın saat dilimini
kullanır.

**Bir sohbet taşınabilir.** Bir sohbetin menüsünde **Bulutta devam et**'e bas, örneğin bilgisayarı kapatmadan önce. Bulut
sohbetinin menüsünde de **Bu bilgisayarda devam et** vardır. Yalnız konuşma taşınır: mesajları, özeti, planı ve başlığı.
Dosyalar olduğu yerde kalır, taşındıktan sonraki ilk mesaj ALICE'in çalıştığı dosyaları adlarıyla söyler. Eski sohbet
artık yalnızca okunabilir ve üstünde yenisini açan bir düğme vardır. Buluta taşımadan önce sorar, çünkü sunucu mesajları
bundan sonra okuyabilir. ALICE bir sohbette çalışırken ya da cevabını beklerken o sohbet taşınmaz. Ana sohbeti, sahneler ve
görev sohbetleri bilgisayarda kalır. Taşımayı bilgisayar yapar: telefonda, uygulama bilgisayara bağlıyken **Sohbetler**'de
bir sohbete uzun basıp buluta gönder ya da oradaki **Bulut sohbetleri**'nden birini bilgisayara al.

ALICE bunu sormadan önce hesabına girmiş bir bilgisayar soruyu bir kez görür, açılışta ya da **Bulut ve telefon**
sayfasında. Sen cevap verene kadar önceki seçimlerin durur.

Bir şeyi geri almak için o sayfada **Yeniden seç**'e bas ve işaretini kaldır. İşaretini kaldırdığın anahtar **Evet,
hepsi** dedikten sonra da kapalı kalır. Bütün anahtarların işaretini kaldırırsan sonradan eklenenler de artık gitmez. Daha önce gönderilen notlar, orada
**Buluttaki notları sil**'i işaretleyene kadar sunucuda kalır. Bilgisayarındaki notlar durur.

Yeni bir cihaz için her zaman kullandığın cihazlardan birinin onayı gerekir, mailine giren biri sohbetlerine giremesin
diye. Yeni bilgisayar bir kare gösterir: telefonda hesabını aç, **Cihaz ekle**'ye bas ve onu okut. Kodu elle yazdıysan iki
ekranda da hesabın parmak izi çıkar, aynı olduğuna bak. Yanında başka cihaz yoksa kurtarma kodu içeri alır. İkisi
de yoksa bir hafta sonra hesabı boşaltıp baştan başlayabilirsin. Aynı sayfadaki **Hesabı sil** içindeki her şeyi siler.
Başkası hesabının boşaltılmasını istediyse sayfa bunu tarayıcıda da söyler; **Durdur** isteği sona erdirir.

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

Bir uygulamanın kurulup kurulmayacağına Android karar verir ve sana kendisi sorar, bazen iki kez: dosya denetlensin mi,
kurulsun mu. Sen cevap verene kadar uygulama **Android onayı bekleniyor** der ve ikinci bir güncelleme başlatmaz; **Yeniden
göster** soruyu geri getirir. İptal'e basarsan ya da telefonun kendi denetimi (Play Protect gibi) sürümü reddederse hiçbir
şey değişmez; uygulama hangisi olduğunu söyler.

## Akıllı saat

ALICE nabzını, adımlarını, stresini ve kan oksijenini kullanabilir; "bugün ne kadar yürüdüm?" gibi sorularda ve
[uçuş raporunda](sims.md). Saat telefondaki [Gadgetbridge](https://gadgetbridge.org) uygulamasına bağlı olmalı.

* **Birkaç dakikada bir:** Gadgetbridge veritabanını kendiliğinden dışa aktarsın, dosyayı Syncthing gibi bir programla
  bilgisayara kopyala, yolunu `[watch] export_path` içine yaz.
* **Canlı:** telefondaki bir otomasyon uygulaması nabzı ALICE'e yollar. `alice phone` adresi ve ne gönderileceğini
  gösterir.

`alice watch status` verinin ne sıklıkta geldiğini gösterir.
