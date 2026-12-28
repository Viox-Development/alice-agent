# ALICE Live

[English](../live.md) · Türkçe

ALICE Live ekranın altında duran küçük bir çubuk. Her pencerenin üstünde kalır, ALICE oradan gördüğün şeyin üzerinde
çalışır: tıklar, yazar, kaydırır, program açar, form doldurur.

Hangi programda olursan ol **Ctrl+Alt+Space** ile ya da ALICE'in sol tarafının altındaki imleç düğmesiyle aç.
**Bilgisayar kontrolü** özelliği kurulu olmalı ([Kurulum](install.md#seçmeli-özellikler)).

Çubuğu farenin sağ tuşuyla taşı: çubuğun ya da üstünde açık olan şeyin neresinden istersen basılı tut. Sol tuş da taşır, yalnız
yazıların üstünde taşımaz.

## Ne yapacağını söyle

Çubuğa yazıp Enter'a bas ya da mikrofona basıp konuş. Bitirdiğini kendisi anlar.
Canlı ses modeliyle (ChatGPT ya da Gemini) mikrofon, yeniden basana kadar ya da bir dakika hiç konuşmazsan kapanana kadar
sonraki isteğin için açık kalır. Aramada ya da videoda başkasına söylenen şey bir şey yaptırmaz.

> "Spotify'ı aç, sakin bir şey çal"\
> "İkinci videoya tıkla"\
> "Bu formu adresimle doldur"\
> "Bu hata ne demek?"

"Aşağı kaydır", "sonraki sekme", "sesi aç", "sekmeyi kapat" gibi kısa komutlar modele sorulmadan hemen olur. "Biraz
daha" deyince sonuncuyu tekrarlar.

Yalnız açılacak ya da ayarlanacak şeyler de öyle: "Downloads klasörünü aç", "masaüstündeki İş klasörünü aç", "YouTube'u aç",
"YouTube'da lofi ara", "Bluetooth ayarlarını aç", "sesi yüzde 30 yap". Hangi modeli kullanırsan kullan çalışır, normal
sohbette de. Bir klasör adıyla ancak o addan tek bir tane varsa açılır.

Son yaptığını aklında tutar. "YouTube'u aç" dedikten sonra "lofi ara" yeter, ardından "bir de Minecraft" da; "sesi 50 yap"
dedikten sonra "70 yap"; "Spotify'ı aç" dedikten sonra "onu sağa yasla". Az önce açtığın klasörün içindeki klasör de adıyla açılır.
Ekranındaki artık buna uymuyorsa tahmin etmez, modele sorar.

Üç şey daha modelsiz olur: "bu pencereyi sola yasla" (sağa ya da öbür ekrana), bulunduğun alana "şunu yaz: beşte oradayım" ve
"Kaydet düğmesi nerede?"; onu ekranında daire içine alır.

Bir metin seçip "seçtiğimi çevir" ya da "bunu kısalt" de: seçili metni okur, değişmesini istersen yenisini onun yerine yazar. Ctrl+Z
eskisini geri getirir.

Yalnız bir uygulamada istediğin şeyi o uygulama için saklar: "Outlook'ta hep 'Sevgiler, K.' diye imzala". O uygulama öne gelince
hatırlar.

"Şuna tıkla" ve "ikinci bağlantı", konuşmaya başladığın anda ekranında ne varsa onu anlatır. İki şey uyuyorsa hangisi
diye sorar.

### Düzelt ya da durdur

Çalışırken konuş ya da yaz. "O değil, öbürü" yaptığı işi değiştirir. **"Dur"**, yuvarlak düğme ya da iki kez Esc hemen
bitirir.

Bir şeye oldu demeden önce ekrana bakar, yapamadıysa yapamadığını söyler.

"Ben dur diyene kadar devam et" dersen sen durdurana kadar sürdürür.

## Nasıl çalışacağını seç

Çubukta ALICE'in resmine tıkla: seçilecek her şey o menüde, en üstte mod var. Sür dışındaki modlarda işareti resmin
üstünde durur.

| Mod | Ne yapar |
|---|---|
| **Sür** | tıklar, yazar, çizer; Windows'ta kendi faresi ve klavyesiyle |
| **Rehber** | yalnız nereye tıklayacağını gösterir, kendisi tıklamaz |
| **Önizleme** | önce adımları listeler; **Gerçekten yap** demeden bir şey olmaz |
| **Arka plan** | fareni ve pencereni almadan bir programda çalışır; önce ayarlardan **Arka plan işlemleri** açılır |

Rehber'de adımlar çubukta tek tek durur ("Adım 2 / 4"), yeri de ekranında daire içindedir. Birini yapınca sıradaki kendiliğinden
gelir; **Sonraki** düğmesi ya da "yaptım" hemen geçer, **Durdur** bitirir.

Aynı menüdeki **Her adımdan önce sor** açıkken Sür ve Arka plan her tıklama ve tuştan önce **İzin ver** demeni
bekler.

### Faren sende kalır

Windows'ta ALICE'in kendi faresi ve klavyesi var. O bir pencerede tıklayıp yazarken sen başka bir pencerede çalışmaya
devam et. Bazı adımlarda kısa süre seninkini kullanır: bir dosyayı ya da kartı sürüklemek, çoğu oyun, Windows tuşu.
Hemen ardından fareni ve pencereni geri verir. Arka planda seninkini hiç almaz, yapamadığı adımı söyler. Üstü başka
pencerelerle tamamen örtülü bir web sayfası hiçbir şey kabul etmez, o yüzden tarayıcının bir köşesi görünsün.

X11 kullanan Linux'ta bunlar Arka planda var: O çalışırken ekranda ikinci bir imleç görünür, işi bitince gider. Bu
yolla her programın menüsünü açamaz, Chrome'da çizemez ve sürükleyemez, pencerelerin başlık çubuğuna basamaz ve
masaüstünün kısayollarını kullanamaz. Bir program ona yine de menü açarsa kapatıp sana söyler. Arka planda oyun oynamaz,
onun için Sür moduna geç.

macOS'ta da Arka planda bunlar var: senin pencerenin arkasındaki pencerede tıklar, kaydırır, çizer, yazar ve kısayol
kullanır. O pencere bir an seninkinin üstünde görünebilir. Menüler klavyeni alacağı için orada sağ tıklamaz, açılan bir
listeyi de kapatıp sana söyler.
Senin de içinde olduğun programın başka bir penceresinde yalnız düğmeye basar ve alan doldurur. Bir macOS güncellemesinden
sonra fare bu yolla çalışmayabilir; o zaman sana söyler, Sür modunda yine çalışır.

Her şeyde senin fareni kullansın istersen Ayarlar → ALICE → Bilgisayar kontrolü içinde **Kendi faresi ve klavyesi**
seçeneğini kapat.

### Arka planda site ve müzik

Hiçbir pencere öne gelmez, senin penceren yerinde kalır.

* **Bir site**, Windows'ta ve macOS'ta tarayıcında, pencerenin arkasında açılır. O sırada tarayıcıda sen çalışıyorsan bunu
  söyler ve dokunmaz.
* **Duraklat, sonraki, önceki ve ses** hangi pencerede olursan ol çalışır.
* **Bir pencereyi öne getirecek işi** yapmaz, örneğin Windows'ta program başlatmaz. Bunu sana söyler.
* **Linux'ta** Wayland kullanıyorsan Arka plan kapalıdır.

### Kontrolü al

ALICE'in çalıştığı pencerede bir yere tıkla ya da bir tuşa bas, bırakır. Senin fareni kullanırken fareyi oynatman yeter. 2,5 saniye bir şeye dokunmazsan ekrana yeniden bakıp devam
eder. Devam mı etsin dursun mu, ne kadar beklesin, sen seçersin: ayarlarda **Kontrolü aldığında** ve **Devam etmeden
önce**.

### Geri alınamayacak bir şeyden önce

Göndermeden, silmeden ya da ödemeden önce bir kart 10 saniyeden geri sayar. Yalnız **Onayla** dersen yapar. Hiçbir şeye
basmazsan bir şey olmaz. Az önce "yaz ve gönder" dediysen kart çıkarmadan bir kez gönderir. Ayrıntısı
[İzinler ve güvenlik](permissions.md#geri-alınamayacak-bir-şeyden-önce) sayfasında.

## Ona bir şey göster

Hepsi ALICE'in resmine tıklayınca açılan menüde (**Mesajına ekle**), sonraki mesajınla gider:

* **Dosya ekle** ya da dosyayı çubuğa bırak
* **Kullandığın pencereyi ekle** (Ctrl+Shift+A). İçinde seçili yazı varsa yalnız o yazı gider.
* **Ekranın bir parçasını ekle** (Ctrl+Shift+S), fareyle çizersin

Bilgisayarda çalan sesi de dinleyebilir: "bu videoda ne diyor, yazıya dök" (Windows ve Linux).

## Çizdir

Paint, bir beyaz tahta ya da tuvali olan başka bir program açıkken "bir kedi çiz", "akış şeması çiz" ya da "el yazısıyla
doğum günün kutlu olsun yaz" de. Resmin tamamını önceden planlar, sonra çizer.

![ALICE Microsoft Paint'te kedi çiziyor](../../media/alice-paint-cat.gif)

## Tek canlı model

Normalde işi birkaç model paylaşır: biri duyar, biri karar verir, biri ekrana bakar. **Her işi tek canlı model yapsın**
(Ayarlar → ALICE → Bilgisayar kontrolü) açıkken seni tek bir Gemini Live modeli duyar, ekranı izler ve tıklar. Daha
hızlıdır, çalışırken onunla konuşabilirsin. Gemini API anahtarı ister, ücretsizi yeter.

Birkaç model birlikte çalışırken ekranda adı olmayan bir şeyi, örneğin bir simgeyi, gören bir sohbet modeli bulur: ona o
pencerenin tek bir resmi gider. Bu, bağladıklarından Claude Sonnet, Claude Haiku ya da GPT-6.1 Terra olur. config.toml'da
`[reflex]` altındaki `eye = "off"` bunu kapatır.

Senin için ne değişir:

* Bir basış mikrofonu açar; yeniden basana kadar ya da bir dakika hiç konuşmazsan kapanana kadar açık kalır.
* Yuvarlak düğmede kare, yanında dört çizgi varsa seni dinliyordur. Çizgiler turuncuysa o an ses gelmiyordur; nedenini çubukta yazar, ses gelince kendiliğinden düzelir.
* Bazı girişlerde senin sesinin yanında bilgisayarın kendi sesi de olur: yayın mikserinin karışımı, "Stereo Mix", sanal kablo. ALICE müziği, videoyu ve aramadaki sesleri oradan ayıklar, yalnız seni duyar (Windows ve Linux). Ayırt edemezse çubukta bir kez söyler ve daha iyi bir mikrofonun adını verir. "Hey Alice" da aynısını yapar.
* Kalıcı bir isteği tutar: "bundan sonra her parmak şıklattığımda Gönder'e bas". Dur diyene ya da geri alana kadar geçerlidir, yeniden başlatsan da unutmaz.
* Birkaç şeyi birden iste ya da çalışırken bir şey daha söyle: kalanları aklında tutar, sırayla yapar.
* **Mikrofon açıkken sesin, o dinlerken ya da çalışırken de ekranın Google'a gider**, saniyede en çok bir görüntü.
  Ücretsiz anahtarda Google ikisini de ürünlerini geliştirmek için kullanabilir.

İkinci bir düğme, **"Hey Alice" ve çubuk tek ALICE olsun**, ikisini birleştirir: birine söylediğini öteki de bilir.
Çubuk yazıyla, "Hey Alice" pencere açmadan sesle cevap verir. Birine "dur" dersen ikisi de durur.

Düğmeyi kapatırsan sonraki isteğinden itibaren her şey eskisi gibi olur.

Bir de deneme var: `alice config set live.short_tools true` dersen canlı model yalnız bir insan gibi çalışır, gözle, fareyle
ve klavyeyle, senin tarayıcında ve uygulamalarında. Not almak, sesi tam bir değere getirmek gibi düğmesi olmayan işler ana
modele gider, bu biraz daha uzun sürer. "Hey Alice" aynı kalır. Bugünkü yolla karşılaştırılana kadar kapalıdır.

### Akıcı uzun işler

**Akıcı ekran işi** (Ayarlar → ALICE → Bilgisayar kontrolü) yeni ve kapalı. Açarsan uzun bir ekran işi, kısa komutlar yazan bir
modele gider; her komut, sonraki yazılırken yapılır, adımlar arasında durmaz. Görüntü gören bir model ister. Tıklamadan
önceki denetimler aynıdır.

## Ayarlar

Yeri Ayarlar → ALICE → **Bilgisayar kontrolü**. En çok sorulanlar:

| Ayar | |
|---|---|
| **ALICE Live'ı aç** | kısayol |
| **Basılı tut, konuş** | basılı tuttuğun sürece dinleyen tuş, her programda |
| **Sessizlikte dinlemeyi bırak** | ne kadar susarsan cümlen bitmiş sayılır |
| **Ben konuşurken başla** | sen konuşurken hazırlanır, bitirince yapar |
| **Önceden hazırla** | sen konuşurken penceredeki adları okur, tıklama daha çabuk gelir; bilgisayarından çıkmaz |
| **ALICE bilgisayarını nasıl kullansın** | kendi sözlerinle, örneğin "tarayıcı sekmelerimi hiç kapatma" |
| **Yapmadan önce düşünsün** | tek canlı modelin önce ne kadar düşüneceği: uzun ve belirsiz isteklerde daha iyi, biraz daha yavaş |
| **Hız** | tıklamadan önce yerini ne kadar göstersin |
| **ALICE'in görmediği uygulamalar** | aldığı her görüntüde pencereleri siyah çıkar |

Kısayolu değiştirince çekirdeği yeniden başlat (Ayarlar → Sistem → Çekirdek).

## Neyi gönderir, neyi saklar

Çubuğun menüsündeki **Gizlilik**, neyin gönderilip neyin saklandığını kullandığın servislerin adlarıyla gösterir. Kısaca:

* Söylediğin ses ya da yazıya dökme servisine, yazdığın sohbet modeline, ekran da ona bakan modele gider.
* Bilgisayarında **Yeni konuşma** diyene kadar konuşmanın yazısı, resimsiz küçük bir adım kaydı ve işlerin ne kadar
  sürdüğü kalır.
* ALICE ses de ekran görüntüsü de saklamaz. Mikrofon açıkken bilgisayarın çaldığını da dinler, mikrofona karışanı ayıklamak
  için. Bunun son 8 saniyesi bellekte durur, hiçbir yere gitmez.

## Telefondan

[Telefon uygulaması](phone.md) ALICE'in bilgisayarda ne yaptığını gösterir; oradan durdurabilir, yeni bir iş
verebilirsin.

## Bir şey ters giderse

* Bir şey yapmıyor: `alice doctor --computer-use` neyin eksik olduğunu söyler.
* Yavaş: `alice voice latency` hangi adımın zaman aldığını gösterir.
* Devamı [Sorun giderme](troubleshooting.md#tıklamıyor-yazmıyor) sayfasında. Aradığını nasıl bulup denetlediği
  [ALICE nasıl çalışır](architecture.md) sayfasında.
