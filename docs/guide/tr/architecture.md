# ALICE nasıl çalışır

[English](../architecture.md) · Türkçe

Kullanmak için bu sayfaya ihtiyacın yok. İşleri neden böyle yaptığını ve hangi düğmelerin olduğunu anlatır.
Geliştiriciler için ayrıntılar [Architecture](../../dev/architecture.md) ve
[Computer use](../../dev/computer-use.md) sayfalarında (İngilizce).

## Sormak ve yapmak

Bir şey yazarsın. ALICE onu bir modele, bilmesi gerekenlerle birlikte gönderir: konuşma, talimatların, hafızasından uyan
notlar. Model ya sözle cevap verir ya da bir araç ister: şu dosyayı oku, şu komutu çalıştır, şu sayfayı aç. ALICE buna
[izin var mı](permissions.md) bakar, yapar, sonucu geri verir. İş bitene kadar böyle sürer.

110 kadar aracı var. Çoğu yalnız istek gerektirince yüklenir, istekler böylece küçük kalır.

## Birden fazla model

Her iş türü için bir model listesi var, buna rol denir:

| Rol | Ne için |
|---|---|
| `brain` | sohbetlerin, kod, planlama |
| `fast` | küçük kararlar ve arka plan işleri |
| `voice` | sesli cevaplar |
| `vision` | göremeyen bir modele resmi anlatmak |

Listedeki ilk model cevap veremezse sıradaki verir. Limiti dolan model yeniden kullanılabilene kadar dinlenir. İkinci ve
üçüncü anahtarın işe yaraması bundan. Listelerin nasıl oluştuğu [Model seçimi](models.md) sayfasında.

## Ekranda çalışmak

Her tıklamayı büyük bir modele sormak yavaş olurdu. O yüzden büyük model yalnız hedefi söyler, adımları daha hızlı bir
parça yapar:

1. Pencerenin düğmelerini, bağlantılarını ve alanlarını ekran okuyucular gibi okur. Tarayıcıda sayfayı okur. Ancak bu
   yetmezse görüntüye bakar.
2. Küçük, hızlı bir model sıradaki adımı seçer.
3. ALICE pencerenin hâlâ aynı pencere olduğuna bakar ve adımı yapar.
4. Oldu mu diye bakar. Olmadıysa başka bir yol dener, birkaç denemeden sonra olmadığını söyler.

"Aşağı kaydır" gibi kısa komutlar ve adını tam söylediğin bir şeye tıklamak model bile istemez.

Oyun ya da çizim gibi hiçbir şeyin adının olmadığı yerde model görüntüde gördüğünü gösterir.

### Anında kararlar

Küçük model TypeSafe'in Jev'i olabilir; tam bu tür kararlar için yapılmış, saniyenin küçük bir parçasında cevap verir.
Ücretli ama çok ucuz ve isteğe bağlı: bir `TYPESAFE_API_KEY` ekle ya da OpenRouter'da kredin olsun. Yoksa `fast` rolünün
modelleri karar verir, bu bir iki saniyeyi bulabilir.

## Yeni bir parça sorun çıkarırsa

Ekran işinin yeni parçaları `config.toml` içinden tek tek kapatılır. Bir sonraki adımdan itibaren geçerli olur:

| `[computer_use]` | Başta | Kapalıyken |
|---|---|---|
| `instant_commands` | açık | her komut modele gider |
| `diff_perception` | açık | her adımda pencerenin tamamı okunur |
| `guide_mode` | açık | nasıl yapıldığını yazıyla anlatır; Rehber modunu kendin seçersen yine gösterir |
| `background_mode` | kapalı | ALICE her program için fareni ister |
| `drive_takeover_guard` | açık | fareyi oynatman onu durdurmaz |
| `verify_outcomes` | açık | her adımı denetlemez |
| `stream_commands` | kapalı | uzun ekran işinde modelin her cevabı bir adımdır |

Örneğin: `alice config set computer_use.diff_perception false`. İşe yararsa lütfen
[bildir](troubleshooting.md#hata-bildir).
