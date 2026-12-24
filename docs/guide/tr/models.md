# Model seçimi

[English](../models.md) · Türkçe

Seçmek zorunda değilsin. ALICE [bağladıkların](keys.md) arasından işe uygun bir model alır, limiti dolunca sıradakiyle
devam eder.

## Hangisini alır

1. **Aboneliklerin**, giriş yaptıysan: sohbetlerin için güçlü, ses için hızlı, arka plan için küçük bir model.
2. Anahtarı olan sağlayıcıların **ücretsiz modelleri**, sabit bir sırayla.
3. Varsa Ollama ile **bilgisayarındaki model**.

Anthropic API gibi her istek için para isteyen modelleri yalnız sen seçersen kullanır. Bir aboneliğin en büyük modelleri
de öyle, çünkü limiti çabuk bitirirler.

Sırada sürüm değil aile adı yazar: bir modelin yenisi çıkınca eskisinin yerine kendiliğinden geçer. Senin
bilgisayarındaki sırayı `alice models` gösterir.

## Kendin seç

* **Tek sohbet için:** mesaj kutusunun altındaki model menüsü.
* **Bir iş türü için:** Ayarlar → ALICE → **Modeller** → **Her iş hangi modeli kullanıyor**. **Otomatiğe dön** geri alır.

| İş | |
|---|---|
| **Varsayılan model** | yeni sohbetler bununla başlar |
| **Hızlı işler** | başlıklar, özetler, arka plandaki küçük işler |
| **Ses** | sesli cevaplar |
| **Görsel** | resmi göremeyen modele anlatır |

Birkaç model kalsın ama öncelik değişsin istersen aynı sayfadaki **Sıra** bölümünü kullan: bir modeli yukarı ya da
aşağı al, yenisini ekle. **ALICE'in sırasına dön** geri alır.

Seçtiğin model tek başına kullanılır. Cevap veremezse ALICE durup söyler. `[agent] pinned_fallback = true` yaparsan
ötekilerle devam eder.

Bir modeli ya da sağlayıcının tamamını dışarıda bırakmak için aynı sayfada **Sağlayıcılar** altında açıp düğmesini kapat
ya da **Gizle** de.

## Ne kadar düşünsün

Sohbetlerin için mesaj kutusunun altındaki **Düşünme** menüsünden ayarlanır. Çok düşünmek zor soruda daha iyi cevap verir
ama uzun sürer. Öteki işler için aynısı Modeller sayfasındaki **Çaba** bölümünde.

## Limit dolunca

Ücretsiz planların dakikada ve günde bir istek sınırı var. Limiti dolan model dinlenir, ALICE sıradakini alır.
Sağlayıcı bir saat söylediyse o saate kadar dinlenir; söylemediyse 10 saniye, yine olmazsa her seferinde daha uzun. Ne
kadar çok sağlayıcı bağlarsan bunu o kadar az fark edersin.

Bir giriş ya da anahtar reddedilirse ALICE bunu bir kez söyler ve sen yeniden girene kadar o servisi atlar.

ALICE ücretsiz modelleri önceden denemez, limitin buna gitmez. Çalışmayan model ona giden ilk mesajda anlaşılır, o cevap
biraz uzun sürer.

Hiçbiri kalmazsa ne zaman devam edebileceğini söyler. **Bekle ve devam et** açıksa (Modeller → **Kullanım sınırları**)
sohbet kısa bir limiti bekler, sonra kendiliğinden sürer.

## Her model çağrısının kaydı

Bir geçişten sonra hangi modelin cevap verdiğini ve ona ne gönderildiğini görmek için `config.toml` içinde kaydı aç:

```toml
[traces]
enabled = true
retention_days = 14
```

Her sohbetin `~/.alice/traces/` içinde bir dosyası olur, her olay bir satır: istenen model ve sağlayıcının cevap verdi
dediği model (söylemezse `unknown`), her yeniden deneme ve geçiş, nasıl bittiği (cevap, hata, durduruldu ya da cevabın
ortasında kesildi), araçların sonuçları ve bir komutun çalıştığı kabuk, sohbetin özetlendiği ya da kısaltıldığı yerler.
Sistem istemi ve araç tanımları `~/.alice/traces/snapshots/` içinde birer kez saklanır.

Anahtarlar, tokenlar, şifreler, e-posta adresleri ve telefon numaraları yazılmadan önce gizlenir; modelin gizli
düşünmesi hiç saklanmaz. Hiçbir şey bilgisayarından çıkmaz. `retention_days` gün yazılmayan kayıt silinir (0 hepsini
tutar), bir sohbeti silmek ya da temizlemek onun kaydını da siler. Açmadan önceki sohbetlerin kaydı yoktur.

## Sağlayıcılar ücretsiz ne veriyor

Ekim 2026'daki durum. Kesin sayılar kendi sayfalarında.

| Sağlayıcı | Ücretsiz | Bilmen iyi olur |
|---|---|---|
| Gemini | Flash ve Flash-Lite, bir milyon token bağlam, resim | Google ücretsiz planda gönderdiklerini ürünlerini geliştirmek için kullanabilir |
| Groq | günde 1000 istek, çok hızlı | dakikada yalnız 8000 token, o yüzden ALICE kısa işleri gönderir |
| OpenRouter | günde 50 istek, bir kez 10 dolar yatırınca 1000 | ücretsiz modeller sık değişir |
| NVIDIA | dakikada yaklaşık 40 istek | büyük açık modeller |
| Mistral | deneme planı | telefon numaranı ister |
| Z.ai | `glm-4.7-flash`, `glm-4.5-flash` ve `glm-4.6v-flash` | ALICE ücretli modellerine kendiliğinden geçmez |
| Cloudflare | günde 10.000 birim, birkaç yüz bin token | resim de yapar |
| Cohere | aylık sınırı olan deneme anahtarı | ticari kullanım yok |
| SambaNova, Cerebras | sık değişiyor | |

Resim, çok uzun bir mesaj ya da araç kullanımı bir modeli eleyebilir. ALICE hangisinin ne yapabildiğini bilir. Birinde
yanılıyorsa [ALICE bir modeli yanlış tanırsa](keys.md#alice-bir-modeli-yanlış-tanırsa) bölümüne bak.
