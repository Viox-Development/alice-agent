# Model bağla

[English](../keys.md) · Türkçe

ALICE'e en az bir model lazım. Dört yolu var, hepsini bir arada kullanabilirsin. Yeri: Ayarlar → Bağlantılar →
**Model anahtarları ve hesaplar**.

| Yol | Kime uygun |
|---|---|
| [Abonelik](#abonelikler) | zaten ödüyorsan: daha yüksek limit, daha güçlü modeller |
| [ChatGPT hesabın](#chatgpt-hesabı) | anahtar istemez, ücretsiz planla da olur |
| [API anahtarları](#api-anahtarları) | ücretsiz, birkaç sağlayıcıdan |
| [Kendi sunucun](#kendi-sunucun) | bilgisayarındaki ya da ağındaki LM Studio, vLLM, Ollama ve benzerleri |

Birden fazlasını bağla. Biri biterse ALICE sıradakiyle devam eder. Hangisini önce kullandığı
[Model seçimi](models.md) sayfasında.

## Abonelikler

Claude Pro ya da Max, ChatGPT (Codex), Google Antigravity, Kimi ve Grok elindeki planla kullanılabilir.

1. **Abonelikler** bölümünde servisin yanındaki **Giriş yap** düğmesine bas.
2. Tarayıcıda açılan kendi sayfasında giriş yap.

Hesap sonra e-postasıyla, durumuyla ve limitinin ne kadarının dolduğuyla görünür. Aynı servisten birkaç hesap
ekleyebilirsin; ALICE sırayla kullanır, dolanı atlar.

Giriş [CLIProxyAPI](https://github.com/router-for-me/CLIProxyAPI) üzerinden olur; yalnız senin bilgisayarında çalışan
küçük bir program. ALICE ilk açılışta indirir, doğrular ve kendisiyle birlikte başlatır. Giriş bilgileri
`~/.alice/cliproxy/auths/` klasöründe kalır.

Arka plan işleri sana pay bırakır: bir aboneliğin %80'i dolunca zamanlanmış görevler ve küçük işler onu atlar, kalanı
senin sohbetlerine kalır. Bu sayıyı `[agent] background_quota_limit` değiştirir.

Aboneliği böyle kullanmak senin kararın. Sağlayıcının şartlarına bak.

| Ayar | Ne yapar |
|---|---|
| `[cliproxy] auto_install` | `false`: programı kendiliğinden indirmez; **Kur** düğmesiyle kurarsın |
| `[cliproxy] auto_start` | `false`: ALICE ile birlikte başlatmaz |
| `[cliproxy] version` | tek bir sürümde tutar, örneğin `"v8.0.57"` |

## ChatGPT hesabı

**ChatGPT hesabı** → **Giriş yap**, ChatGPT hesabını anahtarsız ve yukarıdaki program olmadan bağlar. Planının Codex
limitini kullanır, ne kadar kaldığını gösterir. Birkaç hesabın varsa hangisinin kullanılacağını sen seçersin; ALICE
limiti aşmak için hesap değiştirmez, OpenAI'ın kuralları buna izin vermiyor.

## API anahtarları

Sağlayıcının yanındaki **Anahtar al** düğmesine bas, sayfasından anahtarı kopyala, **Ekle** ile yapıştır. ALICE
kaydetmeden önce dener, bunun ücreti yok. Yeniden başlatmadan hemen çalışır, bir daha yalnız son dört karakteri görünür.

OpenRouter'da kopyalamaya gerek yok: **OpenRouter ile giriş yap** düğmesine bas, sayfalarında izin ver, ALICE'in senin
adına bir anahtarı olur. Onu [anahtar sayfalarında](https://openrouter.ai/keys) görür, sınırlar ya da silersin.

Gemini ile başla, bir iki tane daha ekle ki o bitince gidecek yeri olsun.

| Sağlayıcı | Değişken | Neye iyi |
|---|---|---|
| [Google Gemini](https://aistudio.google.com/apikey) | `GEMINI_API_KEY` | en iyi başlangıç: uzun bağlam, resim görür, canlı ses, web araması |
| [Groq](https://console.groq.com/keys) | `GROQ_API_KEY` | çok hızlı; kısa işler ve ses tanıma |
| [OpenRouter](https://openrouter.ai/keys) | `OPENROUTER_API_KEY` | günlük limitli birçok ücretsiz model |
| [NVIDIA](https://build.nvidia.com) | `NVIDIA_API_KEY` | büyük açık modeller, kodda iyi |
| [Mistral](https://console.mistral.ai/api-keys) | `MISTRAL_API_KEY` | ücretsiz plan |
| [SambaNova](https://cloud.sambanova.ai/apis) | `SAMBANOVA_API_KEY` | büyük açık modeller |
| [Z.ai](https://z.ai/manage-apikey/apikey-list) | `ZAI_API_KEY` | ücretsiz GLM modelleri |
| [Cohere](https://dashboard.cohere.com/api-keys) | `COHERE_API_KEY` | deneme anahtarı |
| [Cerebras](https://cloud.cerebras.ai) | `CEREBRAS_API_KEY` | hızlı |
| [Cloudflare](https://dash.cloudflare.com/profile/api-tokens) | `CLOUDFLARE_API_TOKEN`, `CLOUDFLARE_ACCOUNT_ID` | her gün ücretsiz bir miktar, resim de yapar |
| [Anthropic](https://console.anthropic.com/settings/keys) | `ANTHROPIC_API_KEY` | ücretli, yalnız sen seçersen |
| [Vercel AI Gateway](https://vercel.com/ai-gateway) | `AI_GATEWAY_API_KEY` | krediyle, yalnız sen seçersen |

Anahtarı `~/.alice/.env` dosyasına elle de yazabilirsin, her satıra bir `AD=değer`. Dosya
bilgisayarında kalır; anahtarlar [ALICE hesabına](phone.md#evden-uzakta) yalnız orada işaretlersen gider.

Şunlar model için değil ama yerleri aynı: `ELEVENLABS_API_KEY` (bir ses), `GITHUB_TOKEN` (GitHub),
`BRAVE_SEARCH_API_KEY` (web araması) ve `TYPESAFE_API_KEY` (hızlı bir [karar modeli](architecture.md#anında-kararlar)).

### Bir sağlayıcıya birkaç anahtar

Sağlayıcının satırında **Değiştir** düğmesine basıp bir anahtar daha yapıştır ya da `.env` dosyasına `GEMINI_API_KEY_2=`
diye ekle. ALICE sırayla kullanır. Birini bitirip ötekine geçsin istersen sayfanın başındaki **Biri bitince diğerine geç**
seçeneğini seç. Biten anahtar limiti yenilenene kadar dinlenir.

## Kendi sunucun

OpenAI API'siyle konuşan her sunucu olur: LM Studio, vLLM, LiteLLM, llama.cpp ya da başka bir bilgisayardaki Ollama. Bu
bilgisayardaki Ollama için bir şey yapman gerekmez, ALICE kendisi bulur.

**OpenAI uyumlu sunucu ekle** düğmesine bas ve doldur:

* **Ad**: küçük harfle, örneğin `lmstudio`
* **Adres**: örneğin `http://localhost:1234/v1`
* **Anahtar**: istemiyorsa boş
* **Modeller** ve **Bağlam penceresi**: boş bırakabilirsin, sunucuya kendisi sorar

**Dene ve ekle** önce cevap veriyor mu diye bakar, sonra kaydeder.

### ALICE bir modeli yanlış tanırsa

Bir modelin düşünebildiğini, araç kullanabildiğini, resim gördüğünü ve bir seferde ne kadar okuyabildiğini kendisi
bulur. Yanılırsa o model kullanılırken sohbetin altındaki **Düşünme** menüsünü aç:

* **Yeniden algıla** modele bir kez daha sorar.
* **Elle ayarla** değerleri sana yazdırır. Yazdığın her zaman geçerli olur.

## Dene

```bash
alice doctor     # bütün anahtarları dener
alice models     # hangi sırayla kullandığını gösterir
```
