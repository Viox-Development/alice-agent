# Uygulama

[English](../desktop-app.md) · Türkçe

ALICE'i simgesinden ya da `alice app` ile aç. Pencereyi kapatsan da arkada çalışmaya devam eder, sohbetin bıraktığın
yerdedir.

## Pencerede neler var

**Solda** gideceğin yerler:

| | |
|---|---|
| **ALICE** | ALICE ile ana sohbetin |
| **Odak** | üzerinde çalıştıkları, seni bekleyenler, zamanlanmış olanlar |
| **Prizma** | hazırladığı belgeler, sunumlar, tablolar, web sayfaları, tasarımlar ve resimler |
| **Hafıza** | [hatırladıkları](memory.md) |
| **Sahneler** | tek bir konuya ayrılmış, adı ve amacı olan sohbetler |
| **Oturumlar** | eski sohbetler |

**Sağda** Ctrl+J iki sekmeli bir bölme açar. **Odak** işleri listeler. **Bu sohbet** planı, değişen her dosyayı
farklarıyla, bağlamın ne kadar dolduğunu ve tarayıcıyı gösterir.

**Ctrl+K** her şeyi bulur: sohbetler, görevler, ayarlar, komutlar.

## Ona yaz

Enter gönderir, Shift+Enter alt satıra geçer.

* **`@`** dosya ya da klasör ekler: `@src/main.py`.
* **`/`** komutları listeler, örneğin `/plan`, `/model`, `/compact`. Hepsi
  [Terminal](terminal.md#sohbetteki-komutlar) sayfasında.
* **Dosyalar:** pencereye bırak, yapıştır ya da `+` düğmesine bas. Hemen her tür olur: PDF, Office, resim, arşiv, ses,
  video. Bir seferde en çok 20 tane, her biri 512 MB. Klasörü önce zip yap. Eklediklerin 30 gün
  `~/.alice/attachments` klasöründe durur; toplamı 5 GB'ı geçerse en eskiler daha erken silinir.
* **Mikrofon** söylediğini yazıya döker.

Kutunun altında çalışacağı **klasörü**, **modeli**, ne kadar **düşüneceğini** ve [**izinlerini**](permissions.md)
seçersin. Her sohbet kendininkini tutar.

### O çalışırken

Yazmaya devam et. Mesajını bir sonraki adımda okur ve hesaba katar. `/btw` işe dokunmadan araya bir soru sokar.
**Durdur** işi bitirir.

Birkaç adımlık işlerde adımların altında bir **görev listesi** tutar ve ilerledikçe işaretler. "Görev eklendi",
"Göreve başlandı" ve "Görev bitti" adımların arasında birer satırdır: tıklayınca açıklaması ve saatleri açılır. Liste
uygulamayı kapatınca da uzun sohbet özetlenince de sohbetle birlikte kalır.

Mesajının altında durumunu görürsün: **Sırada**, **İletildi** ya da **Okundu**.

## Cevaplarını oku

* Yaptıkları "6 adım" gibi tek satıra katlanır. Tıklayınca tek tek görünür. Ctrl+O hep açık tutar.
* Dosya değişiklikleri renkli farklarla, komutlar çıktısıyla görünür.
* Onayın gerekince bir kart sorar. 1'den 4'e tuşlarla cevap verebilirsin.
* Cevabın altındaki **Beğenmedim** onu bir [test](coding.md#hataları-teste-çevir) olarak saklar.
* **Bu yanıtı bildir** (bayrak) rahatsız edici ya da yanlış bir yanıt içindir. Bir sebep seçer, gönderilecek olanı
  görür ve onaylarsın; hesap sunucunu işleten kişiye gider. Öyle bir sunucu yoksa bu bilgisayarda kalır, ALICE de bunu söyler.

## Geri al

Mesajını değiştirip yeniden göndermek için altındaki **Düzenle**, ondan öncesine dönmek için **Geri sar** düğmesine bas.
O zamandan beri dosya araçlarıyla değiştirdiği dosyalar eski haline döner. Kabuk komutunun değiştirdiği böyle geri
gelmez.

## Odak

Görevler **Odak**'ta durur. Listenin üstündeki satıra bir iş yaz, ALICE yandan halletsin. Her işin durumu ve neden beklediği yazar: onayın,
bir cevap, limit, hata ya da önce başkasının yapması gereken bir şey. İş bitince kanıtını yazar, bitti diye sen işaretlersin.
**Önerilen** onun fikirleri; sen başlatmadan hiçbiri başlamaz, kapattığın öneri iki hafta geri gelmez.

Ana sohbette "görevlerim ne durumda?" diye sor, hepsini anlatır. "Geçen hafta ne konuşmuştuk?" dersen eski sohbetlerine
bakar.

İçinde zaman geçen her iş ("her sabah 9'da") [zamanlanmış görev](core.md#zamanlanmış-görevler) olur.

## Ayarlar

Ctrl+, ile açılır. Dört grup var:

| Grup | Sayfalar |
|---|---|
| **ALICE** | Genel, Modeller, Ses, İzinler ve güvenlik, Bilgisayar kontrolü, KAIROS, Araçlar, Kısayollar |
| **Otomasyonlar** | Kurallar ve görevler, Bildirim |
| **Bağlantılar** | Servisler, Model anahtarları ve hesaplar, Bulut ve telefon |
| **Sistem** | Sağlık, Çekirdek, Kullanım, Etkinlik |

Dil, tema ve yazı boyutu **Genel** sayfasında. Sildiğini birkaç saniye içinde **Geri al** ile getirebilirsin; geri
gelmeyecek olanı silmeden önce ALICE sorar.

## Tuşlar

| Tuşlar | |
|---|---|
| Ctrl+K | her şeyi bul |
| Ctrl+, | Ayarlar |
| Ctrl+Shift+O | yeni sohbet |
| Ctrl+B, Ctrl+J | sol taraf, sağ bölme |
| Shift+Tab | sıradaki izin modu |
| Ctrl+O | bütün adımları göster |
| Ctrl+Shift+B | çalışan komut arkada sürsün |
| Ctrl ile + ya da − | büyüt, küçült |
| boş kutuda ↑ | önceki mesajların |
| Esc | durdur ya da açık olanı kapat |

Tam liste Ayarlar → ALICE → **Kısayollar** sayfasında.

## Başka türlü açmak

| Komut | |
|---|---|
| `alice app --cwd <klasör>` | bir klasörde başlat |
| `alice app --standalone` | arka plan çekirdeği olmadan |
| `alice app --window none` | yalnız adresi yaz |
| `alice shortcut` | masaüstü ve menü simgelerini yeniden yap |

Pencere yalnız kendi bilgisayarınla konuşur: `127.0.0.1` üzerinde, her açılışta değişen bir anahtarla çalışır.
