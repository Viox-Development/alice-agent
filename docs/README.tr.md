# ALICE

[![CI](https://github.com/Viox-Development/alice-agent/actions/workflows/ci.yml/badge.svg)](https://github.com/Viox-Development/alice-agent/actions/workflows/ci.yml) [![CodeQL](https://github.com/Viox-Development/alice-agent/actions/workflows/codeql.yml/badge.svg)](https://github.com/Viox-Development/alice-agent/actions/workflows/codeql.yml) [![License: AGPL v3](https://img.shields.io/badge/License-AGPL_v3-blue.svg)](../LICENSE) ![Python](https://img.shields.io/badge/python-3.11%20%7C%203.12%20%7C%203.13-blue) ![Platform](https://img.shields.io/badge/platform-Windows%20%7C%20Linux%20%7C%20macOS-lightgrey) [![PRs welcome](https://img.shields.io/badge/PRs-welcome-brightgreen.svg)](../CONTRIBUTING.md)

**Artificial Logic and Intelligence Computation Engine.** Bilgisayarında çalışan, Claude Code / Codex tarzı bir ajan harness. Fark şu: tek bir ücretli modele bağlı değil, ücretsiz API katmanlarını sırayla kullanıyor ve hızlı arayüz kararları için Jev gibi System One modelleri kullanabiliyor.

> English: the whole guide is translated in [guide/](guide/README.md).

Neler yapabiliyor:

* Dosya okuma/yazma/düzenleme, kod tabanında arama (`grep`, `glob`)
* PowerShell/bash komutları, arka planda sunucu çalıştırıp çıktısını izleme
* Ekran görüntüsü alıp fare ve klavyeyi kullanma (Türkçe karakter yazabiliyor)
* Windows UI Automation ile pencerelerin butonlarını ID'leriyle görüp tıklama (pixel tahmini yok)
* Gerçek tarayıcıyı kontrol etme (kalıcı profil, bir kere giriş yaptığın siteler açık kalıyor)
* Uygulama açma, pencere yönetimi, süreç listeleme/öldürme, sistem bilgisi, pano
* Web arama (anahtarsız) ve sayfa okuma
* **Reflex modu:** net bir arayüz hedefini System One kararlarıyla adım başına ~100-500 ms'de yürütme
* **Projeler:** büyük işleri kendi yöneticisi olan, paralel çalışan, birbirine mesaj atan, biten işi inceleyip onaylayan otonom ajan takımlarıyla yürütme
* Alt ajan, todo planı, oturumlar arası hafıza, oturum kaydetme/devam ettirme, otomatik context özetleme
* **Akışlar:** bağlı servislerde yeni bir şey olunca (Discord mesajı, yeni video) kendi haber verir
* **Uygulama tarifleri:** WhatsApp, Instagram, TikTok, YouTube, Gmail, Steam için hangi işin hangi yoldan yapılacağı yazılı
* **Bağlantılar:** Spotify, Steam, Discord, YouTube ve TOML tanımıyla eklediğin her API tek araç olarak
* **Otomatik güncelleme:** yeni bir sürüm yayınlanınca açılışta kendini günceller ve en son sürümle açılır; yeni sürüm açılamazsa eskisine geri döner
* **İki arayüz:** masaüstü uygulaması (Claude Code / Codex masaüstü gibi) ve terminal. İkisinde de akışlı cevap, renkli diff, durum çubuğu ve çok satırlı yazma var

![ALICE uygulaması](screenshots/tr/chat-dark.png)

## Mimari

> English: [guide/architecture.md](guide/architecture.md)

```
                 ┌──────────────────────── ALICE ────────────────────────┐
  sen ─► CLI ───►│ Agent (System 2)                                       │
  ya da uygulama │   brain modeli ⇄ araçlar (dosya, shell, ekran, UIA,    │
                 │                  tarayıcı, web, sistem, alt ajan)      │
                 │        │                                               │
                 │        └─► reflex aracı ──► ekran ajanı (System 1)     │
                 │              observe → öğe listesi → Decider → act     │
                 │                                   │                    │
                 │                    Jev ──(yoksa)──► hızlı LLM (JSON)   │
                 │                                                        │
                 │ Router: her rol için sağlayıcı zinciri + otomatik geçiş│
                 └────────────────────────────────────────────────────────┘
```

**İki sistemli yapı.** Büyük model (brain) planlar, kod yazar, karar verir. Ama "Ayarlar'a gir, Gizlilik'e tıkla, şu kutuyu işaretle" gibi işlerde her tıklamayı büyük modele sormak hem yavaş hem free tier kotasını yakıyor. O yüzden brain bu tür alt hedefleri `reflex` aracına devrediyor:

1. Ekran ID'li ve konumlu, numaralı bir öğe listesine çevriliyor (tarayıcıda DOM, Windows'ta UI Automation, Linux'ta AT-SPI)
2. System One modeline her istekte tek, kısa ve tipli bir soru soruluyor: eylem türü ne, hangi öğe, hangi tuş, hedef bitti mi, üzerinde çalışılacak şey listede yok mu
3. Seçilen eylem uygulanıyor; metin yazmak gerekiyorsa verilen girdilerden ya da hızlı LLM'den geliyor
4. Her eylemden sonra ekranın değişip değişmediğine bakılıyor; hiçbir şey değiştirmeyen eylem tekrarlanmıyor
5. Düşük güven, aynı eylemin tekrarı ya da takılma olursa önce brain'e sadece hedef ve ekranla kısa bir danışılıyor; bu da yetmezse kontrol brain'e geri dönüyor

Birkaç parçalı bir hedef önce kısa adımlara bölünüyor, her adım ayrı doğrulanıyor. Her adım `~/.alice/reflex-trace.jsonl` dosyasına yazılıyor. Bu, Cua'nın `jev-use` tarifiyle aynı mantık: Jev bir ajan değil, bir karar bileşeni.

## Model seçimi: neden bu sıra

> English: [guide/models.md](guide/models.md)

Ekim 2026 itibarıyla ücretsiz katmanları taradım. Rakamlar sık değişiyor, kaynaklar birbiriyle çelişebiliyor; aşağıdaki tablo kararın gerekçesi, kesin limit için her sağlayıcının kendi panelini kontrol et.

| Sağlayıcı | Ücretsiz olarak ne veriyor | ALICE'teki rolü |
|---|---|---|
| **Google Gemini (AI Studio)** | Flash ve Flash-Lite ücretsiz, 1M context, görsel destekli. Pro modeller Nisan 2026'da free tier'dan çıktı. Free tier verileri ürün geliştirmede kullanılabiliyor. | **brain #1, vision #1.** Büyük context + görsel tek modelde, ajan için en uygun ücretsiz seçenek |
| **OpenRouter** | `:free` modeller 20 RPM / günde 50 istek; tek seferlik 10$ yüklemeyle günde 1000. Katalog birkaç ayda bir değişiyor (gpt-oss-120b, Poolside Laguna, North Mini Code vb.) | brain yedeği, `openrouter/free` son çare router |
| **NVIDIA NIM** | Developer Program ile ~40 RPM (hesap bazlı), qwen3-coder-480b, deepseek gibi büyük modeller | brain yedeği, güçlü kodlama modeli |
| **Groq** | Günde 1000 istek ama dakikada 8K, günde 200K token. Llama ve Kimi kaldırıldı, gpt-oss duruyor. Çok hızlı | **fast #1.** Kısa işler ve Jev emülasyonu için ideal, büyük context'e uygun değil |
| **Cerebras** | Son raporlara göre süreli kredi, kalıcı free tier belirsiz | yedek |
| **Mistral (La Plateforme)** | "Experiment" planı ücretsiz, telefon doğrulaması istiyor, düşük RPS | brain/fast yedeği |
| **SambaNova** | Ücretsiz katman, hızlı büyük açık modeller | yedek |
| **Z.ai** | `glm-4.7-flash`, `glm-4.5-flash`, `glm-4.6v-flash` (görsel) ücretsiz. ALICE sadece bu üçünü sıraya koyuyor, ücretli GLM'lere kendiliğinden geçmiyor | brain/vision yedeği |
| **Cohere** | Trial anahtarı ücretsiz (ayda sınırlı istek, ticari kullanım yok). Command A ailesi, araç çağırma destekli | brain yedeği |
| **Cloudflare Workers AI** | Günde 10.000 "neuron" ücretsiz: GLM 4.7 Flash, Llama 3.3 70B, Gemma 4, Llama 4 Scout. Büyük modelde günde ~150-300 bin token. Kimi K2 ücretsiz plana girmediği için listede yok. Adreste hesap kimliği var, `CLOUDFLARE_ACCOUNT_ID` de gerekiyor | brain yedeği |
| **Vercel AI Gateway** | Hesap başına 30 günde 5$ kredi; Claude, GPT, Gemini aynı anahtarla. Kredi harcadığı için otomatik sıraya **girmiyor**, sadece elle: `/model brain vercel:anthropic/claude-sonnet-5.5` | elle seçilen güçlü model |
| **Anthropic (Claude API)** | Resmi API, kullandıkça ücretli (console.anthropic.com). Claude Opus 5.5, Sonnet 5.5, Haiku 5.5, Fable 5.1. Resmi `anthropic` paketiyle konuşuyor (`pip install anthropic`). Ücretli olduğu için otomatik sıraya **girmiyor**: model menüsünden ya da `/model brain anthropic:claude-opus-5-5` | elle seçilen güçlü model |
| **CLIProxyAPI (abonelikler)** | Claude Pro/Max, ChatGPT (Codex), Google Antigravity ve başka abonelikler yerel bir proxy üzerinden; abonelik kotanı harcar | girişliyse **her zincirin başında**, role göre seçilen modellerle; en üst modeller (Fable gibi) sadece elle. ChatGPT Realtime sesinin de arka ucu. Ayrıntı aşağıda, [API anahtarları](#api-anahtarları) |
| **ChatGPT hesabı** | ChatGPT hesabınla giriş (ücretsiz plan dahil), API anahtarı olmadan; planının Codex limitinden düşer | abonelik gibi sayılır, ölçülen modelleri zincirin başına girer |
| **Ollama (yerel)** | Limitsiz, offline, GPU'na bağlı | her zincirin sonunda son çare |

Bu tablodakilere ek olarak `.env`'e anahtar yazarsan **Mistral** ve **SambaNova** da otomatik ölçülüp zincire girer. Varsayılan `config.toml`'da brain zinciri `auto` (ölçülen en iyi ücretsiz modeller), en sonda yerel Ollama.

**Tek sağlayıcıya güvenmiyorum.** Router her rol için bir zincir tutuyor. 429 gelince o model kısa bir süre soğumaya alınıyor (sunucunun söylediği kadar ya da 20 sn) ve sıradakine geçiliyor; günlük kota dolunca sağlayıcının kotası sıfırlanana kadar kapanıyor (Gemini'de Pasifik gece yarısı; günlük olduğu anlaşılmayan kota hatasında 1 saat; ALICE yeniden başlasa da `~/.alice/cooldowns.json`'dan hatırlanıyor); anahtar yanlışsa sağlayıcı oturum boyunca, model katalogdan kalkmışsa o model kapatılıyor. Sunucu ve ağ hataları 30 saniye bekletiyor, art arda gelirse süre her seferinde ikiye katlanıyor (en fazla 6 saat). İstek bir sağlayıcının token sınırını aşıyorsa (Groq'un 8K TPM'i gibi) o sağlayıcı o istek için atlanıyor. Yani bir sağlayıcı düşse de ALICE çalışmaya devam ediyor.

**Gemini "You have reached a rate limit. Set up billing..." hatası:** bu ücretsiz katmanın dolduğu anlamına geliyor. ALICE bunu 20 saniyelik hız sınırı değil kota sayıyor: Gemini bir saat atlanıyor (hata günlük kota diyorsa kota sıfırlanana kadar), istekler sıradaki sağlayıcıya gidiyor. Canlı sesli konuşma (Gemini Live) da aynı hatayı alınca bir saat normal sesli yola (STT + model + TTS) geçiyor ve bunu bir kez Türkçe söylüyor. Bu yüzden Gemini dışında en az iki anahtar daha doldurmak (Groq, Z.ai, Mistral, Cerebras) gerçekten fark ediyor.

GitHub Models 30 Temmuz 2026'da kapatıldı, bu yüzden listede yok. Hugging Face Inference Providers da eklenmedi: ücretsiz hesaba ayda 0,10$ kredi veriyor, birkaç düzine istekte bitiyor.

Katalog değiştiğinde `alice models --write` canlı `/models` uçlarını tarayıp zincirleri güncelliyor.

### Jev hakkında net bilgi

Jev (TypeSafe AI, Eylül 2026) metin üretmeyen, tipli karar veren bir System One modeli. **Ücretsiz katmanı yok**: girdi tokenı başına 0.042$/milyon, çıktı ücretsiz, şu an erken erişim listesiyle. Pratikte bu çok ucuz (bir reflex adımı ~1-2K token, yani milyonlarca karar birkaç dolar), ama sen ücretsiz istediğin için şöyle kurdum:

* `TYPESAFE_API_KEY` varsa karar motoru Jev (REST `POST /v1/systemone`, Choice/Noul/Score/Box soruları)
* TypeSafe yeni kayıtları durdurduğu için Jev'e **OpenRouter üzerinden** de gidiliyor (`~typesafe/jev-latest`, aynı `OPENROUTER_API_KEY`). Burada da `:free` sürümü yok, hesapta kredi olmalı; kredi yoksa OpenRouter 402 döner, ALICE bunu görünce Jev'i 1 saat atlayıp yedeğe geçer
* Yoksa ya da Jev hata verirse aynı soru formatı, `fast` rolündeki ücretsiz hızlı modele (Groq gpt-oss-20b, `reasoning_effort=low`) JSON olarak soruluyor

Yani reflex modu anahtarsız da çalışıyor, sadece daha yavaş: Jev için bildirilen süre ~100-350 ms, Groq yedeği ise benim tahminimle adım başına birkaç yüz ms ile 1-2 sn arası (ölçmek için `alice doctor` karar süresini yazıyor). Jev erişimi alırsan tek satır anahtar eklemen yetiyor. Jev'e Score soruları güvenli olsun diye Choice olarak gidiyor, çünkü resmi dokümanda en net belgelenen format o. Karar zinciri `[decider] chain` ayarında (varsayılan `["jev", "jev-openrouter", "llm:fast"]`).

## Kurulum (Windows)

> English: the [README](../README.md#install-windows) (`ALICE-Setup.exe`, kurulum sihirbazı, Linux ve macOS).

En kolay yol: [son sürümden](https://github.com/Viox-Development/alice-agent/releases/latest) `ALICE-Setup.exe`'yi indirip çalıştır. Yönetici izni istemiyor, Python'u ve ALICE'i kendisi getiriyor, sonra ALICE kısa bir kurulum sihirbazıyla açılıyor:

1. **Dil:** Türkçe ya da İngilizce.
2. **Bir model bağla:** aboneliğinle giriş (Claude Pro/Max, ChatGPT (Codex), Google Antigravity; giriş için ALICE küçük bir yerel proxy kurar), ChatGPT hesabınla giriş ya da ücretsiz bir API anahtarı yapıştırma (sihirbaz anahtarın alındığı sayfayı açar ve anahtarı dener). Biri yeter, gerisini sonra Ayarlar'dan eklersin.
3. **ALICE neler yapabilsin?** Ses, bilgisayar kontrolü, tarayıcı otomasyonu, arka plan çekirdeği (oturum açınca başlasın seçeneğiyle) ve telefon uygulaması. Sadece seçtiğin indirilir, her kart boyutunu gösterir.

Özellikleri sonradan **Ayarlar → Sistem → Çekirdek → Özellikleri yönet**'ten ekleyip çıkarabilirsin; sihirbazı aynı yerden **Kurulum sihirbazı** ile yeniden açarsın. Android APK'sı aynı sürüme ekli.

Kaynaktan kurmak için (Python 3.11+ lazım; yoksa betik winget ile kurar):

```powershell
git clone https://github.com/Viox-Development/alice-agent
cd alice-agent
powershell -ExecutionPolicy Bypass -File install.ps1        # ALICE ve uygulama; gerisini sihirbaz seçtirir
powershell -ExecutionPolicy Bypass -File install.ps1 -All   # ya da bütün opsiyonel özellikler bir seferde, sihirbazsız
```

Betik Python 3.11+ bulamazsa winget ile Python 3.11'i, Git yoksa Git'i kuruyor (otomatik güncelleme git kullanıyor), `.venv` açıyor, ALICE'i ve uygulama penceresini (pywebview) kuruyor, sonra `alice init` ve `alice shortcut` çalıştırıyor. pywebview kurulamazsa uyarı verip devam ediyor, uygulama Edge penceresinde açılıyor. `-All` ile `computer`, `browser`, `core`, `voice`, `home` ve `voice-local` paketlerini de kuruyor, Chrome da Edge de yoksa Playwright Chromium indiriyor; `-All -Autostart` çekirdeği oturum açılışına da ekliyor. Elle yapmak istersen:

```powershell
python -m venv .venv
.\.venv\Scripts\activate
pip install -e ".[all]"
alice init
```

**Linux'ta** tek satır yeterli (Python 3.11+ ve Git lazım, klonlamaya gerek yok):

```bash
curl -fsSL https://raw.githubusercontent.com/Viox-Development/alice-agent/main/install.sh | bash
```

Son sürümü `~/.local/share/alice`'e kurar, `alice` komutunu `~/.local/bin`'e koyar ve ALICE'i uygulama menüsüne ekler.
Menüden ya da `alice app` ile açılır; ilk açılışta Windows'taki kurulum sihirbazı gelir, güncellemeleri ALICE git ile
kendisi çeker. Sihirbazsız her şeyi kurmak için satırın sonunu `bash -s -- --all` yap; klonun içindeysen
`bash install.sh` (ya da `bash install.sh --all`) yeter. Başka klasör için `--dir <klasör>`, menü kısayolu istemezsen `--no-shortcut`.
Python'un `venv` modülü ya da Git eksikse betik durur ve dağıtımına uygun kurulum komutunu (`apt`, `dnf`, `zypper`...) yazar.
Uygulama penceresi Chrome, Chromium ya da Edge'in uygulama modunda açılır, yoksa varsayılan tarayıcıda.
İstersen [son sürümden](https://github.com/Viox-Development/alice-agent/releases/latest) `ALICE-x86_64.AppImage`'ı indirip çalıştırılabilir yapıp (`chmod +x`) açabilirsin: ilk açılışta aynı kurulumu bir terminal penceresinde yapar, sonra ALICE menüde durur.
Linux'ta pencere listesi için `wmctrl` lazım; arayüz öğeleri ID'leriyle AT-SPI üzerinden okunur (PyGObject gerekir: `sudo apt install python3-gi gir1.2-atspi-2.0`).

**macOS'ta** [son sürümden](https://github.com/Viox-Development/alice-agent/releases/latest) `ALICE-macOS.dmg`'yi açıp ALICE'i Applications'a sürükle. Uygulama Apple Developer ID ile imzalı değil: ilk seferde ALICE'e sağ tıklayıp **Aç**'ı seç (macOS 15 ve sonrasında bir kere açmayı dene, sonra Sistem Ayarları → Gizlilik ve Güvenlik'te **Yine de Aç**). İlk açılışta Terminal'de kendini Linux'taki betikle kurar. Terminalden kurmak istersen Python 3.11+ ve Git'i kurup (`brew install python git`) Linux'taki satırı çalıştır; menü girişi olmaz, `alice app` ile açılır. macOS sorunca terminaline (ya da ALICE'i çalıştıran uygulamaya) **Erişilebilirlik** (fare, klavye, genel kısayollar), **Ekran Kaydı** (ekran görüntüsü) ve **Mikrofon** (ses) izni ver.

Opsiyonel paket grupları (`pip install -e ".[grup]"`, birden fazlası virgülle):

* `computer`: ekran görüntüsü, fare/klavye, pano, pencere yönetimi, UI Automation
* `browser`: Playwright ile tarayıcı kontrolü
* `app`: masaüstü uygulamasının kendi penceresi (pywebview, Windows ve macOS); yoksa Edge/Chrome uygulama modu kullanılır
* `core`: arka plan çekirdeğinin tepsi simgesi
* `voice`: mikrofon, ses çalma, bas-konuş, konuşma algılama, yerel Whisper ("Hey Alice"), Edge sesi, canlı sesli konuşma
* `voice-local`: openWakeWord, özel uyandırma kelimesi modeli için (`[voice] wake_model`)
* `home`: akıllı ev, TV ve telefon uygulaması bağlantıları
* `timeline`: Linux/macOS'ta zaman makinesi şifrelemesi (işletim sisteminin anahtarlığı)
* `claude`: resmî Anthropic paketi (Claude API)
* `all`: `computer`, `browser`, `app`, `core`, `voice`, `home`, `claude` ve `timeline` birlikte
* `dev`: pytest, pytest-xdist, ruff, pre-commit

Eksik bir paket gereken bir komutu çalıştırırsan ALICE traceback yerine hangi grubu kuracağını tek satırla söyler (ör. `Eksik paket: sounddevice. Kurmak için: pip install "alice-harness[voice]"`). `alice doctor` da eksikleri listeler.

### API anahtarları

> English: [guide/keys.md](guide/keys.md)

`alice init` `%USERPROFILE%\.alice\.env` dosyasını oluşturuyor. En az birini doldur, hepsini doldurursan zincir o kadar dayanıklı olur:

* `GEMINI_API_KEY`: https://aistudio.google.com/apikey (en önemlisi bu)
* `GROQ_API_KEY`: https://console.groq.com/keys (reflex ve hızlı işler için)
* `OPENROUTER_API_KEY`: https://openrouter.ai/keys
* `NVIDIA_API_KEY`: https://build.nvidia.com
* `CEREBRAS_API_KEY`: https://cloud.cerebras.ai
* `MISTRAL_API_KEY`: https://console.mistral.ai/api-keys (Experiment planı)
* `SAMBANOVA_API_KEY`: https://cloud.sambanova.ai/apis
* `ZAI_API_KEY`: https://z.ai/manage-apikey/apikey-list
* `COHERE_API_KEY`: https://dashboard.cohere.com/api-keys
* `CLOUDFLARE_API_TOKEN` + `CLOUDFLARE_ACCOUNT_ID`: https://dash.cloudflare.com/profile/api-tokens ("Workers AI" izinli token; hesap kimliği panelin sağında)
* `AI_GATEWAY_API_KEY`: https://vercel.com/d?to=%2F%5Bteam%5D%2F%7E%2Fai%2Fapi-keys (Vercel, 5$ kredi, sadece elle seçilir)
* `ANTHROPIC_API_KEY`: https://console.anthropic.com/settings/keys (resmi Claude API, ücretli, sadece elle seçilir)
* `CLIPROXY_API_KEY`: yerel Claude Code proxy'nin anahtarı; ALICE kendisi oluşturur, elle doldurmana gerek yok (aşağıda)
* `TYPESAFE_API_KEY`: Jev erişimi alırsan
* `ELEVENLABS_API_KEY`: ALICE'in sesi ve konuşmayı yazıya çevirme için ElevenLabs (opsiyonel, ayrıntı [Ses](#ses) bölümünde)
* `GITHUB_TOKEN`: git ve GitHub araçları için (opsiyonel; ALICE önce `gh auth token`'a bakar, ayrıntı aşağıda)

Hiç anahtar yoksa ALICE sadece yerel Ollama'yı dener ve bunu açılışta söyler.

**Dosyayla uğraşmak istemezsen:** uygulamada **Ayarlar → Bağlantılar → Model anahtarları ve hesaplar**. Her sağlayıcının satırında **Anahtar al** düğmesi var; anahtarı yapıştırıp kaydedince `.env`'e yazılıyor ve hemen kullanılıyor (yeniden başlatmak gerekmiyor, yeni sağlayıcı arka planda ölçülüp model sırasına giriyor). Anahtar kaydedilmeden önce denenir: ALICE o anahtarla sağlayıcıdan model listesini ister (ücretsiz, mesaj göndermez). Sağlayıcının reddettiği anahtar kaydedilmez ve nedeni görünür; denenemeyen anahtar (12 saniyede cevap yok, ağ yok) kaydedilir, satırı yeşil yerine sarı noktayla nedenini söyler. Anahtarın tamamı arayüze hiç geri gelmiyor, sadece son 4 hanesi görünüyor. Arka plan çekirdeği (sesli asistan) yeni anahtarı bir sonraki açılışında görür.

**Anahtar havuzu (birden çok hesap):** Aynı sağlayıcıya birden fazla anahtar ekleyebilirsin: sağlayıcının satırını açıp **bir anahtar daha yapıştır (başka hesap)**, ya da `.env`'de `GEMINI_API_KEY_2=`, `GEMINI_API_KEY_3=`... İstekler anahtarlar arasında sırayla paylaşılır; sayfanın başındaki **Bir sağlayıcının birden çok anahtarı olduğunda** ayarında **Biri bitince diğerine geç** seçilirse ilki bitene kadar o kullanılır (`[agent] key_strategy = "fill-first"`, varsayılan `"round-robin"`). Bir anahtar 429'a takılınca o anahtar o modelde sunucunun söylediği kadar bekler, istek hemen sıradaki anahtarla tekrarlanır; günlük kotası dolan anahtar o modelde ertesi sıfırlanmaya kadar kapanır (ALICE yeniden başlasa da hatırlanır, `~/.alice/key-cooldowns.json`); geçersiz anahtar oturum boyunca atlanır. Bütün anahtarlar tükenince router her zamanki gibi sıradaki modele geçer. Satırda her anahtarın son 4 hanesi, kaç istek yaptığı ve hangi modelde ne kadar beklediği görünür.

**Kendi sunucun ya da başka bir OpenAI uyumlu servis:** aynı sayfada **OpenAI uyumlu sunucu ekle**: ad, adres (ör. `http://localhost:1234/v1`), varsa anahtar (yoksa boş bırak), istersen model listesi ve **Bağlam penceresi** (token; boşsa otomatik). **Dene ve ekle**'ye basınca ALICE önce `/models`'u dener; cevap gelirse `config.toml`'a `[providers.<ad>]` olarak yazar, modeller ölçülüp otomatik sıraya girer. Sunucu cevap vermezse **Yine de ekle** çıkar. LM Studio, vLLM, LiteLLM ya da kendi proxy'n için. Anahtarsız eklenen sunucu da listede bağlı görünür ("anahtar gerekmiyor"), sonradan **Anahtar ekle** ile anahtar verilebilir. Satırındaki çöp kutusuyla kaldırılır.

ALICE bu sunucudaki her modelin düşünme ayarını, bağlam penceresini, araç ve görsel desteğini kendisi algılar: önce sunucunun model listesine (LiteLLM, LM Studio, llama.cpp, Ollama ve OpenRouter'ın verdiği bilgiler), sonra ALICE'in içindeki model tablosuna bakar, gerekirse sunucuya küçük bir deneme isteği atar; sonuç `~/.alice/reasoning-caps.json`'da tutulur. Bağlam penceresini ne sen ne sunucu söylemiyorsa ve model tabloda da yoksa 32K sayılır. Yanlış algıladıysa sohbetteki **Düşünme seviyesi** menüsünün altından **Yeniden algıla** ile baştan baktırırsın, **Elle ayarla** ile o modelin düşünme türünü, bağlam penceresini, araç ve görsel desteğini kendin verirsin (`config.toml`'a `[models."sağlayıcı:model"]` olarak yazılır; Otomatik bırakılan alan algılanana döner).

**Abonelikler, Claude Code proxy (CLIProxyAPI):** Claude Pro/Max, ChatGPT (Codex), Google Antigravity, Kimi ve xAI aboneliklerini bu bilgisayarda OpenAI uyumlu tek bir uca çeviren yerel köprü. ALICE onu `cliproxy` sağlayıcısı olarak tanır: `http://127.0.0.1:8317/v1`, anahtar `.env`'deki `CLIPROXY_API_KEY`. Kurulum sihirbazındaki ilk seçenek bu.

**Abonelikler öne geçer.** Bir hesapla giriş yapınca o servisin modelleri her rolün otomatik sırasının başına, işe göre seçilerek girer:

| Rol | Abonelik modelleri |
|---|---|
| `brain` (sohbet, kod, ajanlar) | her servisin en güçlüleri (Opus, gpt-terra) |
| `voice` | önce orta boy (Sonnet), sonra küçükler; büyük modeller konuşmaya geç başlıyor |
| `fast` (özetler, kararlar, arka plan işleri) | sadece küçükler (Haiku, gpt-luna, Gemini Flash) |
| `vision` | brain'in seçtiklerinden görsel anlayanlar |

Servisler `[agent] subscription_order` sırasıyla denenir (Claude, ChatGPT, Antigravity); ücretsiz modeller onlardan sonra gelir. Proxy'siz doğrudan girilen ChatGPT hesabı da abonelik sayılır.

* **En üst modeller sadece elle:** `[agent] manual_only_models = ["*fable*", "*mythos*", "*astra*"]` bunları bütün otomatik sıralardan uzak tutar. Model menüsünden, `/model` ile ya da bir `[roles]` zincirine yazarak seçersin.
* **Arka plan işleri sana kota bırakır:** çekirdek, sürekli görevler, KAIROS, PR takibi ve `fast` rolü, bir servisin en az kullanılmış hesabı kotasının `[agent] background_quota_limit` (varsayılan 80) yüzdesini harcayınca o servisi atlar. Kendi sohbetlerin kullanmaya devam eder. `100` bunu kapatır.

**Hesapları uygulamadan bağla:** **Ayarlar → Bağlantılar → Model anahtarları ve hesaplar → Abonelikler**. Her servisin (Claude, Codex, Antigravity...) kendi satırı var: **Giriş yap**'a (hesap varsa **Hesap ekle**) bas; tarayıcıda o servisin giriş sayfası açılır, kendi hesabınla giriş yaparsın. Giriş bitince hesap satırda görünür (e-posta, kota yüzdesi, sıfırlanma zamanı). Hesabı oradan kaldırabilirsin. Aynı servise birden çok hesap ekleyebilirsin: istekler hesaplar arasında sırayla paylaştırılır (`routing.strategy: round-robin`), bir hesap limite ya da kotaya takılınca proxy beklemeden sıradakine geçer. Kimlik bilgileri `~/.alice/cliproxy/auths/` altında, bu bilgisayarda durur. Abonelik kotalarının ne kadarının kullanıldığı **Ayarlar → Sistem → Kullanım → Kotalar**'da da görünür.

**Model ve düşünme:** Model menüsünde proxy'nin bütün modelleri görünür (Claude ve GPT ailesi; `cliproxy:claude-opus-5-6`, `cliproxy:gpt-5.6-terra`…). Yeni çıkan modeller kendiliğinden gelir: proxy model listesini açılışta ve üç saatte bir internetten okur, model menüsünü ya da Ayarlar → Modeller'i açınca da (en fazla on dakikada bir) yeniden baktırılır. **Düşünme seviyesi** menüsüyle `off / low / medium / high / xhigh / max` seçilir; proxy bunu Claude'un uyarlamalı düşünmesine ve Codex'in reasoning effort'una çevirir (en yüksek seviye, Codex'teki "ultracode" ayarının karşılığı). Modeli elle sabitlemek yerine `[roles]` zincirine yazarsan Claude limiti dolunca otomatik olarak sıradaki modele (ör. GPT) geçer.

Kurulum **otomatik**: ALICE ilk açılışta CLIProxyAPI'yi GitHub sürümünden indirir, `checksums.txt` ile SHA-256 doğrular ve `~/.alice/cliproxy/` içine kurar (`[cliproxy] auto_install = true`). İndirme istemezsen `auto_install = false` yapıp Abonelikler bölümündeki **Kur (otomatik)** düğmesini kullanabilirsin. `config.yaml`, `keys.txt`, `auths/` ve `CLIPROXY_API_KEY` de otomatik oluşturulur; hesapları yukarıdaki bölümden bağlarsın.
* Proxy ALICE açılınca **kendisi başlar** (`[cliproxy] auto_start = true`); ALICE'in alt süreci olarak çalışır, ALICE kapanınca o da kapanır. Önceden elle başlatılmış bir proxy'ye dokunulmaz.
* Sürümü sabitlemek için `[cliproxy] version = "v8.0.57"` (boş = denenmiş sürüm, `"latest"` = en yenisi). Binary repoda tutulmaz (platforma özel); her kurulumda doğrulanmış sürüm indirilir.

**ChatGPT hesabıyla doğrudan giriş:** aynı sayfanın **ChatGPT hesabı** bölümünde **ChatGPT ile giriş**. API anahtarı olmadan, ücretsiz plan dahil ChatGPT hesabınla GPT modelleri; kullanım planının Codex limitinden düşer (`[providers.chatgpt]`). Ölçülen modeller otomatik sıraya girer, limit dolunca sıradakine geçilir. Birden çok hesap eklenebilir ama hangisinin kullanılacağını elle seçersin: limiti aşmak için hesap değiştirmek OpenAI'ın kurallarına aykırı.

Not: Abonelikleri CLIProxy ya da doğrudan ChatGPT girişi üzerinden kullanmak sağlayıcıların kullanım koşullarına aykırı olabilir ve hesabın kısıtlanma riski taşır. Hesap bağlamak senin tercihin; resmî API anahtarları (yukarıdaki Anthropic satırı), z.ai ya da başka sağlayıcılar risksiz alternatiflerdir.

`.env`'in yeri: Windows'ta `C:\Users\<kullanıcı>\.alice\.env`, Linux/macOS'ta `~/.alice/.env`. Güncellemeyle yeni bir sağlayıcı gelince ALICE açılışta onun boş satırını (açıklaması ve bağlantısıyla) bu dosyaya kendisi ekler ve haber verir; dolu anahtarlarına dokunmaz. Dosya `.gitignore`'da, GitHub'a gitmez.

Sonra:

```powershell
alice doctor          # her sağlayıcıya test isteği atar, karar motorunu dener, eksik paketleri gösterir
alice models --write  # canlı ücretsiz katalogdan rol zincirlerini günceller (opsiyonel)
```

## Bağlantılar: servisleri ALICE'e öğretmek

> English: [guide/connections.md](guide/connections.md)

Bir siteyi ALICE'e bağlamak için kod yazmak gerekmiyor: bir TOML tanımı yazıyorsun, ALICE onu şemalı bir araca çeviriyor (eylemler, parametreler, kimlik, cevabın okunur hali). Ayrıntı: [docs/CONNECT.md](CONNECT.md).

```powershell
alice connect                       # bağlantılar ve durumları
alice connect spotify               # OAuth: tarayıcıda izin ver, token saklanır
alice connect spotify --logout      # saklanan token'ı sil
alice connect steam --test library --arg steamid=7656119...
alice connect benimsite --new       # ~/.alice/connect/benimsite.toml şablonu
alice connect gmail --account okul  # bir Gmail hesabı (birden çok: kisisel, okul...)
alice setup google                  # Takvim, Drive ve Gmail için Google istemcisi, adım adım
```

Kutudan çıkanlar:

| ad | kimlik | ne yapar |
|---|---|---|
| `steam` | `STEAM_API_KEY` | kütüphane, oynama süreleri, arkadaşlar, kim ne oynuyor, oyun haberleri |
| `youtube_api` | `YOUTUBE_API_KEY` | video/kanal arama, izlenme-beğeni, yorumlar |
| `discord` | `DISCORD_BOT_TOKEN` | sunucular, kanallar, son mesajlar, mesaj gönderme (bot hesabıyla) |
| `spotify` | OAuth2 + `SPOTIFY_CLIENT_ID` | çalan parça, çal/duraklat/sonraki, arama, cihaz seçimi, çalma listeleri |
| `google_calendar` | OAuth2 + `GOOGLE_CLIENT_ID`, `GOOGLE_CLIENT_SECRET` | yaklaşan etkinlikler, arama, doğal dille ekleme ("Cuma 15:00 dişçi"), silme, takvimleri listeleme. Bağlıysa çekirdek sınav, maç, randevu gibi etkinlikleri takibe çevirir: ertesi gün ALICE nasıl geçtiğini sorar |
| `google_workspace` | aynı Google istemcisi | aynı Google girişiyle Google Drive (dosya bul ve oku), Docs (oluştur, metin ekle) ve Sheets (oluştur, oku, satır ekle, hücre değiştir) |

Gmail bir tanım dosyası değil, kendi aracı: her hesap `alice connect gmail --account <ad>` ile ya da uygulamadan bağlanır, ALICE hepsinden posta okur (ayrıntı: [Karşılama, Gmail ve güvenlik](#karşılama-gmail-ve-güvenlik)).

Uygulamada **Ayarlar → Bağlantılar → Servisler**: her servisin durumu, OAuth olanlar için **Bağlan**/**Çıkış** düğmesi, anahtarla çalışanlar için anahtarın yeri (anahtarlar `~/.alice/.env`'e yazılır). Google tek bölüm: istemci kaydedilene kadar kurulum adımları, sonra Takvim, Drive ve Gmail hesapları (**Gmail hesabı ekle**, her hesapta **Çıkış**). **Diğer servisler** hiçbir tanımın adını vermediği anahtarları tutar (GitHub token'ı, ElevenLabs, TypeSafe); **Servis ekle** `~/.alice/connect` altına boş bir tanım yazıp açar. Bu servisleri izleyen akışlar **Ayarlar → Otomasyonlar → Kurallar ve görevler**'de. Terminalde aynı özet `alice doctor` çıktısında bir satır.

Yavaş değişen veriler (Steam kütüphanesi, YouTube video bilgisi) birkaç dakika hatırlanıyor, ajan aynı şeyi tekrar sorunca istek ağa çıkmıyor; hız sınırına (429) ya da ağ geçidi hatasına takılınca kısa bir bekleyip bir kez tekrar deneniyor. Mesaj gönderen istekler ağ hatasında tekrar denenmiyor, aynı mesaj iki kez gitmesin diye.

Kimlik tarafı: API anahtarları `.env`'den okunuyor, OAuth2 token'ları `~/.alice/connect.json` içinde (sadece senin okuyabileceğin şekilde) duruyor ve süresi dolunca kendiliğinden yenileniyor. OAuth akışı PKCE ile çalıştığı için Spotify'da client secret gerekmiyor.

Araçlar `connect` grubunda: her isteğe eklenmiyorlar, mesajda servis adı geçince ya da model `load_tools` deyince açılıyorlar. Böylece bütün servisler bağlıyken de istek küçük kalıyor.

**WhatsApp, Instagram, TikTok:** bunların kişisel hesap için kullanılabilir resmî API'si yok (WhatsApp Cloud API işletme numarası istiyor, Instagram/TikTok API'leri işletme hesabı + onay süreci). Onlar bağlantı tanımıyla değil, ALICE'in kalıcı profille açtığı gerçek tarayıcı ve reflex moduyla kullanılıyor: bir kere giriş yapıyorsun, oturum açık kalıyor.

## Akışlar: ALICE'in kendi haber vermesi

> English: [guide/feeds.md](guide/feeds.md)

Asistan sorulunca cevap verir, Jarvis olanı söyler. Çekirdek servis zaten bilgisayarı izliyordu (kurallar: "GPU uzun süre ısınırsa söyle"); artık bağlı servisleri de izliyor. Ama her yeni mesajı söyleyen bir asistan beş dakikada susturulur, o yüzden asıl iş **neyin söylenmeye değer olduğu**. `~/.alice/feeds.toml` (çekirdek, yani `alice core run`, çalışırken yoklanıyor):

```toml
[[feed]]
name = "discord_genel"
connector = "discord"
action = "messages"
args = { channel_id = "123456" }
every_minutes = 5
title = "Discord · {author.username}"
body = "{content}"
quiet = "23:00-08:00"          # gece biriktir, sabah özet olarak gelsin
agent = "Önemli bir şey varsa bana kısaca söyle"   # opsiyonel: ALICE uyanıp bu işi yapar

[feed.when]                     # hangi mesaj bildirime değer
any  = ["alice", "@everyone"]   # en az biri geçsin
none = ["bot"]                  # bunlar geçmesin
ask  = "Bu mesaj bana bir şey soruyor ya da acil bir şey mi?"   # anlamına göre karar

[feed.escalate]                 # bu tutarsa önem kritik: sessiz saatte de hemen söylenir
regex = '\b(acil|hemen)\b'
```

**Koşul dili** (`[feed.when]`, `[feed.escalate]`), ucuzdan pahalıya sırayla bakılıyor ve ilk tutmayan öğeyi eliyor:

| alan | ne yapar |
|---|---|
| `any` / `all` / `none` | metinde en az biri / hepsi / hiçbiri geçmeli (başlık, gövde ve öğenin bütün metin alanları; Türkçe büyük/küçük harf doğru: "ACİL" = "acil") |
| `regex` | düzenli ifade |
| `fields` | alan eşitliği: `{ "author.username" = ["ahmet", "ayşe"] }`, `"*"` = boş değil |
| `min` / `max` | sayısal sınır: `{ "statistics.viewCount" = 1000 }` |
| `ask` | anlamına göre evet/hayır: Jev ya da hızlı model karar veriyor. Model çağrısı olduğu için en sona bırakıldı, sadece diğer koşulları geçen öğe için soruluyor |

**İki çalışma şekli:**

* `mode = "new"` (varsayılan): listeye yeni giren öğe (yeni mesaj, yeni video).
* `mode = "change"` + `watch = ["alan"]`: aynı öğenin bir alanı değişince. Örnek: Steam arkadaş listesini izle, `gameextrainfo` değişip boş olmayınca "Ahmet DCS World'e girdi" de. Şablonda `{prev.alan}` eski değer, `{changed}` değişen alanlar.

**Teslim zamanlaması:**

* `quiet = "23:00-08:00"`: bu saatlerde biriktiriliyor, saat bitince tek bir özet geliyor. Gece yarısını geçen aralık doğru çalışıyor.
* `digest_minutes = 60`: tek tek değil, saatte bir özet.
* `cooldown_minutes = 10`: bir bildirimden sonra 10 dakika içinde gelenler toplanıp sonra özet olarak geliyor; sohbet patlayınca telefon titremekten durmuyor.
* `[feed.escalate]` tutan öğe `critical` oluyor ve bunların hiçbirini beklemiyor.

```powershell
alice feeds                         # akışlar ve ne yaptıkları, okunur dille
alice feeds --new                   # örnek dosya (Discord ve Steam "oyuna girdi" örnekleriyle)
alice feeds --test discord_genel    # şimdi yokla: her öğe için ✓/✗ ve nedeni ("istenmeyen kelime: bot")
```

**Akışı sohbetten de kurabiliyorsun.** "Ahmet Steam'de oyuna girince haber ver, gece rahatsız etme" dediğinde ALICE `feeds` aracıyla önce hangi bağlantının hazır olduğuna ve örnek öğelerin alan adlarına bakıyor, sonra akışı kurup `feeds.toml`'a yazıyor. Dosyayı baştan yazmıyor: senin yorumların ve elle eklediklerin olduğu gibi kalıyor, yeni akış sona ekleniyor. Akış kaydedilmeden önce doğrulanıyor (yanlış eylem adı, eksik parametre, bozuk koşul modele geri dönüyor, o da düzeltiyor). Çekirdek dosyanın değiştiğini kendisi görüyor, yeniden başlatmak gerekmiyor. Bildirim gidince ALICE'i uyandıran (`agent`) akış gözetimsiz çalışacağı için kurulurken onay istiyor.

`--test` koşulları kurarken en çok işine yarayacak şey: hiçbir şey bildirmeden, hangi mesajın neden geçtiğini ya da elendiğini gösteriyor.

İlk turda hiçbir şey bildirilmiyor (o anki öğeler "görüldü" işaretleniyor), yoksa akışı kurduğun anda son 15 mesaj peş peşe düşerdi. Bir turda en fazla 5 bildirim gidiyor, gerisi "3 yeni öğe daha" diye toplanıyor. Bildirimler mod politikasından geçiyor: uçuş ya da sessiz moddayken susturulup kaydediliyor. Sesli mod açıksa bildirim sesle de söyleniyor.

Uygulamada **Ayarlar → Otomasyonlar → Kurallar ve görevler → Akışlar**: akışlar ne yaptıklarıyla listeleniyor; her akışın açma/kapama düğmesi var (`feeds.toml`'da o akışın bloğuna `enabled = true/false` yazar), **Dene** düğmesi bildirim göndermeden şimdi yoklayıp her öğenin sonucunu gösteriyor, **Dosyayı aç** (dosya yoksa **Örnek dosya oluştur**) dosyayı açıyor. `args`'ında hâlâ doldurulmamış örnek değer (`KANAL_ID` gibi) duran akış kapalı sayılıyor: uyarıyla listeleniyor ama yoklanmıyor.

## Uygulama tarifleri: hangi işi hangi yoldan

> English: [guide/apps.md](guide/apps.md)

Aynı işi üç yoldan yapabiliyor: resmî API (hızlı, güvenilir), uygulamanın derin bağlantısı (`steam://rungameid/...`) ve tarayıcı/arayüz otomasyonu (her yerde çalışır ama yavaş). Hangisinin doğru olduğunu her seferinde modelin tahmin etmesi yerine `alice/apps.toml` içine yazdım:

```
app(action="list")                                  # tanımlı uygulamalar, akışlar, resmî API'si var mı
app(action="open", name="wp")                       # WhatsApp Web'i kullanıcının kendi tarayıcısında aç
app(action="flow", name="whatsapp", flow="send",
    args={"kime": "Ahmet", "mesaj": "geliyorum"})   # tarifteki akışı reflex ile yürüt
app(action="open", name="steam_game", target="238960")   # oyunu doğrudan başlat
```

Kutudan çıkan tarifler: WhatsApp (web ve masaüstü; gönder/oku/ara, masaüstü uygulaması kuruluysa o kullanılır), Instagram (DM, profil, akış), TikTok (arama, profil), YouTube (video aç/oynat), Gmail (yaz, gelen kutusu), Discord (uygulama ve web), Spotify (uygulama ve web), Steam, Steam oyunu başlatma ve GitHub sitesi (depo işleri için `github` aracı kullanılır). Başkasına ulaşan akışlar (mesaj, DM, e-posta) tarifte `sends` ile işaretli; bunlar auto modda da onay ister.

**Masaüstü uygulamalarında da akış var.** Spotify (çal, duraklat, sonraki, çalma listesi), Discord (sunucu kanalına mesaj, DM, ses kanalına katıl, mikrofonu kapat) ve Steam (kütüphane, mağaza araması, arkadaşlar) uygulamanın kendi penceresinde yürüyor: pencere yoksa ALICE uygulamayı açıyor, penceresinin gelmesini bekliyor, öne alıyor, sonra reflex Windows UI Automation ile düğmeleri ID'leriyle görüp tıklıyor. Kendi tarifinde `target = "desktop"` ve `window = "pencere başlığından parça"` yazman yeterli. Kendi tariflerin için `~/.alice/apps.toml` — aynı adı kullanırsan sadece değiştirdiğin alan üstüne yazılır.

Akışlarda CSS seçici yok, "sol listeden {kime} sohbetini aç, mesaj kutusuna {mesaj} yaz" gibi hedef cümleleri var; bunları reflex yürütüyor. Site arayüzü değişince tarif bozulmuyor. Resmî API'si olan uygulamalarda tarif bunu söylüyor, model önce oraya gidiyor.

## Otomatik güncelleme

> English: [guide/updates.md](guide/updates.md)

ALICE kendini GitHub'daki depodan günceller. İki kanal var (`[update] channel`):

* `"stable"` (varsayılan): yayınlanmış **sürümleri** izler, yani en yüksek `vX.Y.Z` etiketini. Birleşen bir PR kullanıcılara ancak yeni bir sürüm yayınlanınca ulaşır.
* `"main"`: `branch`'teki (varsayılan `main`) her commit. Geliştiriciler için.

Kontrol `git ls-remote` ile yapılıyor, tek ağ turu, fetch yok; o yüzden açılışı bekletmiyor. `ALICE-Setup.exe` ile kurulmuş ALICE'te git yok: güncelleme sürüme ekli dosyalardan iner (paketler değişmediyse sadece birkaç MB'lık kaynak, değiştiyse kurulum sessizce yeniden çalışır), her dosya SHA-256 ile doğrulanır.

* **Açılışta:** `alice app` açılırken bakar (en fazla `startup_timeout` saniye). Yeni sürüm varsa fast-forward çeker, `pyproject.toml` değişmişse bağımlılıkları zaten kurulu olan opsiyonel paketlerle birlikte kurar (güncelleme özellik düşürmesin diye) ve kendini yeniden başlatıp **en son sürümü açar**.
* **Uygulama açıkken:** arka planda `check_every_minutes`'ta bir (varsayılan saatte bir) bakar. Yeni sürüm çıkınca sohbetin üstünde "Yeni sürüm hazır · Güncelle ve yeniden başlat" çubuğu çıkar. Düğmeye basınca çeker ve uygulamayı yeniden açar (ajan bir iş yapıyorsa önce onu durdurman gerekir, yarım kalmasın diye).
* **Terminalde:** `alice update --check` neler değiştiğini ve CI'ın yeşil olup olmadığını yazar, `alice update` çeker, `alice update --restart` çekip uygulamayı açar. REPL içinde `/update` ve `/update apply` aynı işi yapar.
* **Arka plan çekirdeği de güncel kalıyor.** Çekirdek günlerce açık kalabildiği için o da saatte bir bakıyor. Uygulama açıksa çekmiyor (işi arayüzü olana bırakıyor); uygulama kapalıysa kendisi çekiyor ve çalışan bir görev yokken sessizce yeniden başlıyor. Yarım kalan yedekleme olmuyor.
* **Bayat süreç fark ediliyor.** Diskteki kod çalışan süreçten yeniyse (çekirdek çekti ya da sen elle `git pull` yaptın) uygulama "Yeni sürüm indirildi · yeniden başlatınca açılır" diyor, çekirdek boşta kalınca kendini yeniden başlatıyor. Eski süreç yeni dosyaları yarı yarıya yükleyip karışık sürümle çalışmasın diye.
* **Aynı anda tek süreç güncelliyor.** Uygulama ve çekirdek aynı anda `git`'e girerse kilit çakışırdı; `~/.alice/update.lock` bunu önlüyor, kilidi bekleyen süreç diğeri zaten çektiyse tekrar çekmiyor.
* **Neler değiştiği bir kez söyleniyor.** Güncellemeden sonraki ilk açılışta sohbetin başında "ALICE güncellendi, neler değişti" notu ve commit başlıkları çıkıyor (uygulama kapalıysa çekirdek masaüstü bildirimiyle söylüyor).

Otomatik güncellemenin durduğu iki durum var, ikisi de bilerek:

* **Depoda kendi değişikliklerin varsa** (kirli çalışma ağacı) hiçbir şey çekilmez, sadece haber verilir. `alice update --force` yine de çeker; fast-forward commit'lenmemiş değişikliklerini korur, geri dönüş de korur.
* **Yeni sürümün CI'ı kırmızıysa ya da hâlâ sürüyorsa** (`require_green_ci = true`) otomatik çekilmez. CI durumu anahtarsız GitHub API'siyle okunur; API'ye ulaşılamazsa "bilinmiyor" sayılır ve güncelleme yapılır. Beklemek istemezsen: `alice update --force`, ya da çubuktaki "Yine de güncelle".

**Geri dönüş:** bozuk bir sürüm ALICE'i açılamaz bırakmasın diye:

* **Duman testi:** çekilen sürümün ana modülleri ayrı bir Python sürecinde içe aktarılıyor. Bu başarısız olursa (sözdizimi hatası, eksik paket) çalışma ağacı önceki commit'e dönüyor ve yeni commit "bozuk" işaretleniyor.
* **Açılış sağlığı:** yeni sürüm 90 saniye açık kalınca sağlam sayılıyor. Art arda 2 açılış bundan önce biterse ALICE önceki commit'e dönüyor (dosyaları elle değiştirmediysen).
* Bozuk işaretli commit otomatik olarak tekrar çekilmiyor; sıradaki yeni commit her zamanki gibi deneniyor, `alice update --force` ise onu da çekiyor. Geri dönüş bir kez haber veriliyor.

**Ayarlar → ALICE → Genel → Güncelleme**'den (**Yeni sürüm çıkınca**: Otomatik / Haber ver / Kapalı; **Şimdi denetle**) ya da `config.toml`'dan davranışı seçersin:

```toml
[update]
mode = "auto"               # auto: açılışta güncelle | notify: sadece haber ver | off: hiç bakma
channel = "stable"          # stable: sadece yayınlanmış sürümler | main: branch'teki her commit
branch = "main"
check_every_minutes = 60    # uygulama açıkken arka plandaki kontrol
require_green_ci = true     # CI kırmızıyken ya da sürerken otomatik güncelleme yok
startup_timeout = 12        # açılıştaki kontrol en fazla bu kadar bekletir
startup_check = true        # false: sadece uygulama açıkken ve elle
```

Tek seferlik değiştirmek için ortam değişkenleri: `ALICE_UPDATE_MODE=off` (ya da `notify`/`auto`), `ALICE_UPDATE_CHANNEL=main`, ya da hepsini kapatmak için `ALICE_NO_UPDATE=1`. Zip olarak indirilmiş bir klasörde git deposu olmadığı için güncelleme çalışmaz, `alice update` bunu söyler.

## Masaüstü uygulaması

> English: [guide/desktop-app.md](guide/desktop-app.md)

`install.ps1` masaüstüne ve Başlat menüsüne **ALICE** kısayolu koyuyor (Windows tuşuna basıp "ALICE" yazarak da bulunur), çift tıklayınca konsol penceresi olmadan uygulama açılıyor. Elle açmak için `alice app`, kısayolu yeniden oluşturmak için `alice shortcut`. `alice app --cwd <klasör>` başlangıç klasörünü, `--mode` izin modunu, `--port` sabit bir portu, `--window` pencere türünü (`auto`, `webview`, `app`, `browser`; `none` pencere açmadan sadece adresi yazar) seçer. Uygulama çalışan arka plan çekirdeğine bağlanır; `--standalone` ile çekirdeğe bağlanmadan her şeyi kendi sürecinde kurar (eski davranış). Klasör verilmezse sırayla `config.toml` `[app] workspace`, son kullanılan klasör ya da `Belgeler\ALICE` açılır.

![Başlangıç](screenshots/tr/start.png)

**Görünüm (Atelier):** sakin yüzeyler, her tür için tek bir renk tonu, yuvarlak satır grupları, serif başlıklar. Masaüstü ve telefon aynı tasarım dilini kullanıyor; renkler, köşeler, boyutlar ve hareket `alice/app/static/atelier.css`'teki değişkenlerden geliyor (ayrıntı: [docs/DESIGN.md](DESIGN.md)). Tema **Ayarlar → ALICE → Genel → Görünüm**'den açık/koyu seçiliyor ya da sistemi izliyor.

**Başlarken:** anahtar girilmemişse ya da çekirdek kapalıysa boş sohbette 3 adımlı bir kart çıkıyor (Bir model bağla, Modelleri ölç, Çekirdeği başlat). Her adım gerçek durumdan okunuyor, hepsi bitince kart kayboluyor; Gizle ile de kapatılabiliyor.

**Klasör seçmek:** üst çubuktaki klasör etiketine bas. Ev, masaüstü, belgeler, indirilenler, GitHub ve sürücüler solda, son kullandığın klasörler altında; klasörlerde tıklayarak gezip "Burada çalış"a basıyorsun, yol yazmak gerekmiyor. Aynı pencerede yeni klasör açılabiliyor, GitHub sekmesinden depo klonlanabiliyor. Yeni proje penceresindeki Klasör alanında da "Seç" düğmesi var.

**Sol şerit** (Ctrl+B ile gizlenip açılıyor):
* **Her şey:** tek bir ana sohbet. ALICE hangisinin ana sohbet olduğunu tutuyor (`~/.alice/main.json`) ve her açılışta onu açıyor; şeritten açtığın başka bir oturumdan buraya dönersin.
* **Görevler:** görevler paneli tam sayfa açılıyor; listedeki bir işin sayfası yanında duruyor. ALICE'in arka planda yürüttüğü sorumluluklar, zamanlanmış işler, projeler ve senden onay bekleyenler burada.
* **Oluştur:** ALICE'e bir şey yaptırmak için büyük bir yazma kutusu. Bir tür seçilebiliyor (Belge, Web sayfası, Elektronik tablolar, Sunum, Veri, Tasarım); istek görev olarak başlıyor ve onun sayfasından izleniyor. ALICE'in yaptığı dosyalar altta kart olarak duruyor.
* **Kanallar:** tek bir konu için tutulan sohbetler (ad, amaç, renk; amaç ALICE'in o sohbetteki talimatına giriyor). **Yeni kanal** ile açılıyor; ana sohbetin olduğu gibi kalıyor. Açık bir proje de burada kanal gibi görünüyor.
* **Oturumlar:** diğer sohbetler. Yeni sohbet Ctrl+Shift+O. Filtre düğmesi Tüm sohbetler / Şu an çalışanlar / Sabitlenenler / Bu klasör arasında seçiyor, **Tamamını göster** bütün oturumları listeliyor.
* Şeridin üstündeki **⋯ (Diğer)** menüsü Otomasyonlar, Sistem ve Bağlantılar sayfalarını açıyor; **Ayarlar** en altta.

**Yazma kutusu**
* Enter gönderir, Shift+Enter yeni satır açar.
* `/` yazınca komut listesi, `@` yazınca dosya/klasör önerileri açılıyor. `@src/main.py` yazdığın dosyanın içeriği mesajla birlikte modele gidiyor.
* Görseli yapıştırabilir (Ctrl+V), sürükleyip bırakabilir ya da `+` ile ekleyebilirsin.
* ALICE çalışırken yazdığın mesaj **sıraya** giriyor ve iş bitince otomatik gönderiliyor.
* İzin modu Shift+Tab ile dönüyor. Model, **Düşünme seviyesi** ve izin modu mikrofon düğmesinin yanındaki açılır menüde.
* Model, düşünme seviyesi ve ultracode düğmesi sohbete ait: bir sohbette değiştirmek diğerlerine dokunmuyor, yeniden açılan sohbet kendi ayarıyla ve kendi klasöründe açılıyor. Yeni sohbet `[agent] default_model` (boşsa otomatik sıra) ve `default_permission_mode` ile başlıyor.
* ALICE'in kendisi için yaptığı geçici dosyalar (yardımcı betikler, commit mesajları, kayıtlar) senin klasörüne değil `~/.alice/tmp`'ye gidiyor; orada iki haftadan eski dosyalar ALICE açılınca siliniyor.

**Sohbet**
* Cevaplar akarak geliyor. Model akıl yürütme metni gönderiyorsa açılır bir "düşündü" bölümü olarak görünüyor.
* Art arda çalışan araçlar tek bir "adımlar" kartında toplanıyor; başlığında özet var ("5 adım · 2 dosya · 1,2 sn"). İş bitince 3 ve daha fazla adımlı, hatasız kartlar kendiliğinden kapanıyor, tıklayınca açılıyor. Her satırda çalışırken dönen bir gösterge ve canlı süre var. Bitince yeşil ya da kırmızı nokta, süre ve sonucun ilk satırları görünüyor.
* **Mesaj düzenleme:** gönderdiğin mesajın altındaki Düzenle'ye bas (ya da mesaja çift tıkla). Mesaj yerinde yazı kutusuna döner; Enter ya da Gönder konuşmayı o mesajın öncesine sarar ve yeni metni gönderir. ALICE o sırada çalışıyorsa önce durdurulur. O mesajdan sonra dosya araçlarıyla yapılan değişiklikler geri alınır. Esc vazgeçer.
* Dosya düzenlemeleri satır numaralı, renklendirilmiş diff olarak açılıyor. Komutlar terminal görünümünde, çıkış koduyla gösteriliyor.
* Kod blokları sözdizimine göre renkleniyor (Python, JS/TS, PowerShell, bash, JSON, CSS, Lua, SQL, C ailesi...).
* ALICE plan tuttuğunda görev listesi ilerleme çubuğuyla çiziliyor. İş sürerken mesaj kutusunun üstünde o anki görev duruyor.
* Onay gereken işlemde sohbetin içinde **İzin ver** / **Bu oturumda hep izin ver** / **Bu projede hep izin ver** / **Reddet** kartı çıkıyor, 1-4 tuşlarıyla da cevaplanıyor. "Bu projede hep" kalıcı bir kural yazar (`.alice/permissions.toml`, ör. `run_command(git status*)`); tehlikeli ve başkasına giden işlerde bu seçenek yok.
* Her işin sonunda süre, araç sayısı ve değişen dosyalarla tek satırlık bir özet çıkıyor.
* Kod bloklarında ve cevaplarda Kopyala butonu var.

**Yan panel (Ctrl+J):** üç sekme var.
* **Plan:** güncel görev listesi.
* **Değişiklikler:** bu oturumda değişen bütün dosyalar +/− sayılarıyla. Her dosyanın farkı açılıyor, dosya bazında **Geri al** var. Üst çubuktaki `+12 −3` düğmesi de buraya açılıyor.
* **Bağlam:** context doluluğu, model, mod, klasör, git dalı ve oturum bilgisi.

**Git penceresi (Ctrl+K ya da Ctrl+Shift+P):** sohbetler, kanallar, görevler, sayfalar ve komutlar tek arama kutusunda. Şeritteki arama düğmesi de bunu açıyor.

**Ayarlar (Ctrl+,):** solda sayfa listesi, sağda açık sayfa. Gruplar ve sayfalar: **ALICE** (Genel, Modeller, Ses, İzinler ve güvenlik, KAIROS, Araçlar, Kısayollar), **Otomasyonlar** (Kurallar ve görevler, Bildirim), **Bağlantılar** (Servisler, Model anahtarları ve hesaplar, Telefon ve cihazlar), **Sistem** (Sağlık, Çekirdek, Kullanım, Etkinlik). Eski sayfa adları (asistan, kayıtlar, kurulum) taşındıkları sayfayı açıyor. Bir kural, görev, hook, not ya da rapor zamanlaması silinince hemen gidiyor ve alttaki mesajda birkaç saniye **Geri al** duruyor; anahtar, özel sunucu, hesap ya da ses izi geri getirilemediği için önce soruluyor. Kısayolların tam listesi **Ayarlar → ALICE → Kısayollar**'da.

**Geri sarma**
* Her mesajın altında **Düzenle** ve **Geri sar** var. Konuşma o mesajın öncesine dönüyor.
* ALICE'in o mesajdan sonra dosya araçlarıyla değiştirdiği ya da oluşturduğu dosyalar eski haline geliyor. Shell komutlarının yaptığı değişiklikler izlenemiyor.

**Oturum satırları:** her satırda yeniden adlandır (F2), sabitle ve sil var. Açık sohbetin adı üst çubukta da duruyor, tıklayınca orada da değiştirilebiliyor.

**Arka plandaki komutlar:** çalışan bir komut durum çubuğunda görünüyor; tıklayınca (ya da Ctrl+Shift+B) arka plana geçiyor, ALICE çalışmaya devam ediyor. Durdur, gönderdiğin bir mesaj ve komutun zaman aşımı da komutu öldürmek yerine aynısını yapıyor; komut bitince sohbete haber veriliyor. Arka plandaki komutlar aynı yerden durduruluyor. `[agent] background_commands = false` bunu kapatır.

**Durum satırı:** cevap veren model, context doluluğu ve bugünkü istek sayısı. Üzerine gelince karar motoru, git dalı ve oturum süresi de görünüyor.

**Pencere ve güvenlik:** Pencere sırasıyla şöyle açılıyor: pywebview kuruluysa gerçek bir uygulama penceresi (Windows'ta Edge WebView2), değilse Edge/Chrome'un adres çubuğu olmayan uygulama modu, o da yoksa varsayılan tarayıcı. Arayüz sadece `127.0.0.1`'de çalışıyor ve her açılışta değişen rastgele bir token istiyor. Böylece tarayıcıda açık başka bir site ALICE'e komut gönderemiyor. Model çıktısı ekrana basılmadan önce DOMPurify ile temizleniyor.

![Sohbet](screenshots/tr/chat-light.png)

![Komut paleti](screenshots/tr/palette.png)

![Ayarlar](screenshots/tr/settings.png)

## Projeler: otonom ajan takımları

> English: [guide/projects.md](guide/projects.md)

Büyük bir iş (büyük bir kod tabanında birden çok modül, backend + frontend + test, geniş bir inceleme) **proje** olarak yürütülür. Her projenin bir **yöneticisi** (Alice) ve paralel çalışan **ajanları** var. Yönetici sohbetten bağımsız, arka planda çalışır ve olay geldikçe uyanır:

1. **Planlar:** ajan verilmediyse kodu inceler, işi çakışmayan parçalara böler ve ajanları kurar. Her ajana görev, sınırlar, yazma kapsamı, model ve düşünme seviyesi verir; zor işe `brain` + `high`, mekanik işe `fast` + `low`.
2. **İzler:** ajanların sorularını cevaplar. Senin tercihine bağlı kararları sana sorar; soru Projeler sayfasında ve sohbette kart olarak çıkar, cevap verince proje devam eder.
3. **İnceler:** biten her ajan **İnceleme bekliyor** durumuna geçer. Yönetici raporu ve değişiklik farkını okur, gerekirse testleri çalıştırır, sonra **onaylar** ya da somut geri bildirimle **düzeltmeye gönderir** (ajan kaldığı yerden devam eder). Ayrı git dalında çalışan ajanın dalı onaylanınca ana klasöre birleştirilir.
4. **Bitirir:** herkes onaylanınca bütünü doğrular ve sana **özet** yazar.

**Asılı kalmaz:**
* Yönetici bir olaya cevap vermeden turunu bitirirse iki kez hatırlatılır; yine kapatmazsa proje kendiliğinden kapanır.
* Plan sunmadan turunu bitirirse iki kez hatırlatılır; yine sunmazsa iş tek bir ajana ("worker") verilir.
* Bir ajan uzun süre (varsayılan 10 dk, `[agent] team_stall_minutes`) hiç adım atmazsa yöneticiye ve sana "ilerlemiyor" bildirimi gider. Bir o kadar daha ilerlemezse **kendiliğinden kurtarılır**: durdurulur ve model zincirindeki sıradaki modelle kaldığı yerden sürer (en fazla iki kez; sonra sana haber verilir). Model büyük bir dosyayı yazarken geçen süre ilerleme sayılır ("Dosya yazıyor… 12 KB").
* Konuşma uzayıp sadece dar bağlamlı modeller açık kalırsa ajan hata vermez: konuşma o modele sığacak kadar özetlenir (gerekirse araç tanımları kısaltılır) ve devam eder. Yine olmazsa hata nedeni okunur yazılır ("glm-5.3 için konuşma çok uzun; gemini beklemede (~5 sa sonra açılır)") ve **Kaldığı yerden sürdür** düğmesi çıkar.
* **Durdur** gerçekten durdurur: ajanlar, yönetici ve süren kurullar. Bu arada gelen olaylar bekler; **Sürdür**'de işlenir, yarıda kalan kurullar yeniden toplanır.
* Sağlayıcı "işliyorum" deyip 5 dakika hiç veri göndermezse çağrı kesilir ve sıradaki modele geçilir (saatlerce asılı kalmaz).
* Ajanlara büyük dosyaları tek seferde değil, iskelet + bölüm bölüm düzenleme ile yazmaları söylenir.
* Hiçbir model cevap veremezse (kota, anahtar) ajan boş raporla incelemeye düşmez, **hata** olur; neden ekranda yazar, yöneticiye bildirilir.
* Ayrı git dalındaki ajanın dalı onayda çakışırsa ajana geri gider: ana dalı kendi dalına alıp çakışmayı çözer, sonra yeniden incelenir ve birleştirilir (en çok 2 deneme).

**Akıllı model seçimi:** ajanların ve yöneticinin modeli varsayılan olarak `auto`: görevin alanı (tasarım/arayüz, kod, inceleme, metin, basit iş, görsel) görev metninden çıkarılır ve erişebildiğin modeller o alandaki güçlerine göre sıralanır (ör. tasarımda Claude ve Gemini Pro, kodda Qwen Coder/DeepSeek/GLM, incelemede akıl yürütme modelleri öne çıkar; bağlamı dar modeller ajan işinde geri itilir, basit işte hız önce gelir). Kurulda eleştirmen ve kontrolcü inceleme, performans kod, kullanıcı gözü tasarım ya da (ekran görüntüsü varsa) görsel alanına göre seçilir. Seçim ajanın başlığında görünür ("tasarım · glm-5.3"); elle `brain`, `fast` ya da `sağlayıcı:model` yazarsan ona dokunulmaz. Tablo: `alice/providers/picker.py`.

**Token:** her adım bütün konuşmayı yeniden gönderdiği için proje ajanları, yönetici ve kurul üyelerinin konuşması 128k token'ı geçince özetlenir (`[agent] team_compact_at`, 0 = sınır yok). 1M bağlamlı modellerde bu sınır yokken tek bir site projesi ~100M token yakabiliyordu.

**Tasarım işleri:** hedef bir web sitesi ya da arayüzse yönetici önce bir **tasarım** ajanına `DESIGN.md` yazdırır: kime ve hangi hisle konuşulduğu, gerçek referanslar, yazı tipi ve renk kararları, düzen fikri ve açık bir "yapma" listesi (şablon gibi duran kalıplar). Bu belge her ajana gösterilir; kurul da önce görünüşe bakar, "şablon gibi duruyor" önemli bir sorundur.

**Yapay zekâ kalıbı denetimi:** modeller hep aynı kalıplara kayıyor ("AETH-SYS // BRİFİNG-01" gibi mono etiketler, "> İNCELE" düğmeleri, "128.400+" sayaç şeritleri, "ŞEKİL 01" gibi sahte teknik notlar, neon parlamalar, gradyan yazı, boş sloganlar). Bu kalıplar sitenin dosyalarından sayılır (modelden bağımsız) ve dosya/örnek/düzeltme olarak yöneticinin inceleme notuna ve kurulun malzemesine girer; denetim temiz değilse iş o haliyle onaylanmaz. Ajanlar `design_check` aracıyla kendi işlerine bakar: ekran görüntüsü alınır, kalıplar sayılır ve görüntüler bir "sanat yönetmeni" modele (görsel destekli) eleştirtilir. Yasak liste `DESIGN.md`'nin de üstündedir.

**Araştırma:** tasarım ajanı işe araştırmayla başlar: `web_search` ile konunun gerçek, iyi sitelerini bulur ve `site_study` ile her birine bakar (masaüstü, sayfanın aşağısı ve telefon ekran görüntüsü + görebilen modelle çözümleme: düzen, tipografi ölçüleri, renk oranları, görsel dil, metin tonu, alınacaklar). Görüntüler ve notlar projede `research/` klasörüne yazılır. `DESIGN.md` bu araştırmaya dayanır; sıfat yerine ölçü yazar ("başlık 72px/1.05, X sitesindeki gibi"). `design_check` ve final kurulu bizim siteyi referans sitelerin görüntüleriyle yan yana karşılaştırır.

**Başlatmak:** sohbette "bunu proje olarak yap" demen yeter; ALICE `team` aracıyla projeyi başlatır ve sonucu istersen sohbette bekler. Ya da sol şeritte **Kanallar** başlığındaki `+` (**Yeni proje: paralel çalışan ajan takımı**):
* **Hedef**i yaz. Şablonlar (Özellik ekle, Hata düzelt, Kod incelemesi, Yeniden düzenle, Test yaz) altına "bitti sayılma" ölçütünü ekler.
* **Alice planlasın** (önerilen) ya da **Ajanları ben belirleyeyim**: ad, model, düşünme, çalışma yeri, görev; "Kapsam, sınırlar, sıra" altında yazabileceği yerler, sınırlar ve hangi ajanlar bitince başlayacağı.
* **Ayarlar:** çalışma klasörü, yöneticinin modeli ve düşünme seviyesi, **kontrol komutu** (testler/lint; projeye bakıp öneri getirir, ör. `python -m pytest -q`, `npm test`), inceleme ve kurul açık/kapalı, **Sonuç PR olsun** (proje kendi dalında çalışır, bitince PR açılır ve takibe alınır; klasörüne dokunulmaz).
* **Şablonlarım:** bir projeyi menüsündeki **Şablon olarak kaydet** ile kaydedersen (hedef, ayarlar, ajan tanımları) burada çıkar; tek tıkla hepsi dolar. `~/.alice/project_templates/`.

**Proje sayfası** (Claude Code'daki Projeler gibi):
* Üstte durum (planlanıyor, çalışıyor, incelemede, sana soruyor, bitti, durdu), onay ilerleme çubuğu, yönetici modeli, klasör. Proje bitince **Proje özeti** kartı.
* Solda konular duruma göre gruplanır: **Yönetici** (Alice'in kendi konuşması) ve **Takım sohbeti**, sonra **Soru soruyor**, **İnceleme bekliyor**, **Çalışıyor**, **Sırada** ("backend bitince başlar"), **Bitti**, **Durdu / hata**.
* Bir ajanı seçince **Konuşma** sekmesinde her şey canlı akar: aldığı görev ve mesajlar, cevapları, araç çağrıları (tıklayınca çıktısı). **Değişiklikler** sekmesinde dosya dosya renkli fark.
* İnceleme bekleyen ajanda **Onayla** / **Düzeltme iste** (geri bildirimle). Yönetici de inceler; kararı istersen sen verirsin.
* Ajana yaz (çalışıyorsa bir sonraki adımında görür, bitmişse devam eder), **Durdur**, **Baştan başlat** (temiz konuşmayla), **Değişiklikleri geri al** (dosya araçlarıyla yaptıklarını eski haline döndürür).
* **Ajan ekle** (çalışan ya da bitmiş projeye; diğerlerine haber verilir), **Durdur** / **Sürdür**, **Sil**. Yöneticiye yazarak bitmiş projeye yeni iş verebilirsin.
* **Önizleme:** proje bir web sitesiyse (`index.html` kökte ya da `dist`, `public`, `site`, `src`… altında) Genel grubunda çıkar. Site korumalı (ayrı kökenli) bir çerçevede ve ayrı bir önizleme anahtarıyla açılır: sitenin kodu ALICE'e ve API'sine ulaşamaz, `.env` / `.git` gibi gizli dosyalar sunulmaz. Dosyalar değişince kendini yeniler; **Masaüstü / Telefon** görünümü, **Yeni sekmede aç**.
* **Token takibi:** proje başlığında toplam token (OpenRouter'da harcanan ücret de), fareyle üzerine gelince ajan/yönetici/kurul dağılımı; her ajanın başlığında kendi kullanımı.
* **Akış:** projede olan her şey zaman sırasıyla: başlayan/biten işler, kontrol komutu sonuçları, kurul kararları, onaylar, sorular, mesajlar.
* Sohbette çalışan projenin küçük kartı (ilerleme, o an ne yapıldığı) durur; soru ve bitiş bildirimleri tıklanınca projeyi açan kartlar olarak gelir.

**Bildirimler ve telefon:**
* "Sana soruyor", "bitti", "ilerlemiyor" ve "hata verdi" olaylarında **masaüstü bildirimi** çıkar (`[agent] team_notify = false` ile kapanır).
* Telefona anlık bildirim istersen [ntfy](https://ntfy.sh) uygulamasını kur, bir konu adı seç ve `config.toml`'a `[notify] ntfy = "konu-adin"` yaz (kendi sunucun varsa tam adres). Kapalıyken hiçbir yere bir şey gönderilmez. Konu adını tahmin edilmesi zor seç; ntfy.sh'ta konuyu bilen herkes okuyabilir.
* `alice phone` Projeler adresini de yazar; hızlı barın altında da **Projeler** bağlantısı var. Telefonda projeyi izleyebilir, soruları cevaplayabilir, işleri onaylayabilirsin.

**Değişiklik takibi:** dosya araçlarıyla yapılanlar her zaman; git deposunda `run_command` ile değişen dosyalar da (ilk halleri `HEAD`'den alınır) ajanın **Değişiklikler** sekmesine ve **geri al** düğmesine dahil. Proje başında zaten değişmiş olan ya da başka bir ajanın dokunduğu dosyalar ona sayılmaz.

**Kalıcılık:** projeler `~/.alice/projects/<id>.json`'a kaydedilir (konuşmalar, mesajlar, sorular, farklar için dosyaların ilk hali). Uygulama kapanıp açılınca yüklenir; yarıda kalan proje **durdu** görünür, **Sürdür** ya da bir mesajla kaldığı yerden devam eder.

**Ajanlar arası iletişim:** ajanlar `team_send` ile birbirine, yöneticiye (`alice`) ya da herkese (`all`) yazar, `team_wait` ile cevap bekler. Gelen mesajlar her araç adımından sonra konuşmalarına eklenir. Sonradan katılan ajan diğerlerine duyurulur.

### İnceleme kurulu

> English: [guide/council.md](guide/council.md)

İşleri tek bir göz değil, farklı bakış açıları olan bir **kurul** değerlendirir. Projelerde varsayılan olarak açık (yeni proje Ayarlar'ında kapatılabilir); sohbette `/kurul <konu>` ile bir fikri, dosyayı, kararı ya da PR'ı da sorabilirsin.

**Plan kurulu** (kod yazılmadan önce): uygulama ayrıntısı avına çıkmaz, sadece planın doğru adımları atıp atmadığına bakar: kapsam (hedefin tamamı var mı), bölme (parçalar ve yazma kapsamları çakışıyor mu), sıra (bağımlılıklar), doğrulama, risk (işi baştan bozacak bir yaklaşım) ve tasarım işlerinde tasarım yönü adımı. Kurul proje klasörünü de görür. Her ölçüt 1-5 puanlanır (kartta görünür), her bulgu ilgili ajana bağlanır. Planda "kritik" ve veto yoktur; kontrolcü "planda yazmıyor" türü eksikleri hata saymaz, derecesini düşürür. Plan ancak planı bozan doğrulanmış bir sorun varsa düzeltilir; düzeltilmiş plan önceki itirazlara göre incelenir ve en fazla bir düzeltme turu olur (yine itiraz edilirse plan notlarla başlar). Engelleyici olmayan öneriler ilgili ajanın görevine "Kurul notu" olarak eklenir. Yeni proje penceresinde "Plan da kurula gitsin" ile kapatılabilir.

**Ölçülü tartışır:** önem dereceleri tanımlı (kritik: bozuk/güvensiz, önemli: hedefi karşılamıyor, küçük: ayrıntı). Sadece küçük şartlarla verilen şartlı onay yeni bir düzeltme turu açmaz; iş onaylanır, öneriler yöneticiye not olarak gider. Aynı şartı başka sözcüklerle tekrar eden maddeler ve tekrarlanan dersler ayıklanır.

**Siteye gözle bakar:** iş görünüşe dokunuyorsa (html/css/js…) ve her final kurulunda sitenin masaüstü ve telefon ekran görüntüleri alınır; **kullanıcı gözü** bunları görsel destekli modelle (`vision` rolü) inceler: hiyerarşi, boşluklar, tipografi, telefonda taşma, "şablon gibi" duran yerler. Ek kurulum gerekmez: Playwright yoksa bilgisayardaki Edge ya da Chrome pencere açmadan (headless) kullanılır (`ALICE_CHROMIUM` ile yol verilebilir). Hiçbiri yoksa kurul koda bakmaya devam eder. Kapatmak: `[agent] team_screenshots = false`.

**Roller:**
* **Eleştirmen:** acımasız ama kanıtlı. Hataları, eksikleri, riskleri ve kötü tasarımı arar; her bulguya kanıt (dosya:satır, alıntı, tekrar adımı) yazmak zorunda.
* **Savunucu:** işin güçlü yanlarını ortaya koyar, abartılı eleştirileri kanıtla çürütür; gerçek hataları inkâr etmez.
* **Kontrolcü:** tarafsız. İddiaları kendisi dener (dosyayı okur, testleri/kodu çalıştırır) ve her bulguyu **doğrulandı / çürütüldü / belirsiz** diye işaretler.
* **Uzmanlar** (sadece ilgiliyse çağrılır): **güvenlik**, **performans**, **kullanıcı gözü**.

**Akış:** roller önce birbirini görmeden bağımsız inceler → kontrolcü bulguları doğrular → gerekirse tartışma turları (herkes diğerlerinin oylarını ve kontrolcünün sonuçlarını görür, bulgulara katılır ya da kanıtla itiraz eder, ikna olursa oyunu değiştirir; tartışmada yeni bulgu eklenmez, kimse fikir değiştirmezse tartışma erken biter) → oylama.

**Oylama:**
* Oylar: **onay**, **şartlı onay** ("şunlar düzelirse olur") ya da **ret**; her oy gerekçeli.
* Dayandığı bulguların hepsi çürütülen ya da hiç bulguya dayanmayan ret oyu **sayılmaz**.
* İlgili uzmanın oyu **2 kat** sayılır (ör. güvenlikle ilgili değişiklikte güvenlik uzmanı). Senin oyun **3 kat**.
* Doğrulanmış **kritik** bulgu oylama ne derse desin reddettirir (**veto**).
* Ağırlıklı onay %60 ve üstü: onay (şartlar varsa ajana küçük düzeltme olarak gider). %40 altı: ret, doğrulanmış bulgular düzeltme listesi olarak ajana gider. Arası **çekişmeli**: karar yöneticiye (Alice) kalır, kritikse sana sorar.
* Tartışmadan sonra ilk ve son oy yan yana görünür: kimin kimi ikna ettiğini görürsün.

**Ne zaman toplanır:**
* **Plan kurulu:** kod yazılmadan önce yöneticinin planı tartışılır. Reddedilirse Alice eleştirilere göre düzeltip tekrar sunar; ikinci retten sonra sana sorar.
* **İş kurulu:** her ajan işini bitirince. Karar kendiliğinden uygulanır. Düzeltmeden sonra sadece itiraz eden rollerle kısa bir **kontrol turu** yapılır (en çok 2 düzeltme turu; sonra karar yöneticiye geçer).
* **Final kurulu:** bütün işler bitince projenin tamamına bakar (en çok 2 kez).
* **Kurula sor:** proje başlığındaki ya da ajan sayfasındaki düğmeyle istediğin an.

**Kanıtı güçlendiren şeyler:**
* **Kontrol komutu** projede ayarlıysa her iş/kontrol/final kurulundan önce otomatik çalışır; çıktısı ve çıkış kodu kurula kanıt olarak gider (`[agent] team_check_timeout`, varsayılan 600 sn).
* Projede `REVIEW.md` (ya da `.alice/REVIEW.md`) varsa kurul onu **inceleme kuralları** olarak okur ("her public fonksiyonun testi olmalı" gibi). `/kurul` da okur.
* **Dersler:** kurulun doğruladığı ciddi bulgular projenin derslerine eklenir; sonraki ajanların görevine, düzeltme isteklerine ve sonraki kurullara "bu projede şu hatalar çıktı, tekrarlama" diye gider. Kurul konusunda görünür.
* Zayıf bir model istenen JSON'u unutursa bir kez sadece biçimi yeniden sorulur; yine olmazsa o oy boş sayılır.

**Derinlik ve modeller işe göre seçilir:** küçük işte eleştirmen + kontrolcü ve tek tur; normal işte üçlü + ilgili uzmanlar ve iki tur; kritik iş (güvenlik, veri, ödeme, ana mimari) ve final kurulunda bütün kurul, üç tura kadar tartışma ve herkes en güçlü modelle. Eleştirmen ve kontrolcü güçlü modeli, savunucu ve uzmanlar hızlı modeli kullanır. Sonsuz döngü yok: tur, kontrol ve final sayıları sınırlı.

**Arayüzde:** ajan sayfasında **Kurul** sekmesi: karar, onay oranı, veto, oy tablosu (rol, model, ilk → son oy, ağırlık, sayılmadıysa nedeni), bulgu kartları (önem, kim buldu, kontrolcünün sonucu, tartışmadaki itirazlar), şartlar, **senin oyun** (onay / şartlı onay / ret ve gerekçe; karar değişirse hemen uygulanır) ve tartışma dökümü. Plan ve final kurulları yönetici grubundaki **Kurul** konusunda. İstediğin an **Onayla / Düzeltme iste** ile kararı tamamen sen de verebilirsin.

**Güvenlik ve sınırlar:**
* Ajanlar sadece kod işi araçlarını kullanır (dosya, kabuk, web, `http_request`, `git`). Ekran, tarayıcı ve masaüstü araçları tek ekranı paylaştığı için onlara kapalı.
* Yazma kapsamı dışına dosya araçlarıyla yazma reddedilir; "salt okuma" ajan hiç yazamaz. İzin soruları proje ve ajan adıyla (`[proje / backend] ...`) gelir, sırayla açılır; "hep izin ver" sadece ana oturuma uygulanır.
* Aynı anda en çok 5 ajan çalışır (`[agent] team_max_parallel`), fazlası sıraya girer; bir projede en çok 8 ajan olur. Yöneticinin bir turdaki adım sınırı `team_lead_steps` (varsayılan 40).
* Kapsam kontrolü dosya araçları içindir; `run_command` ile kapsam dışına yazılmasını engelleyemez (git deposunda değişiklik olarak görünür). Proje değişiklikleri sohbetteki Geri sar ile geri alınmaz (ajanın kendi "Değişiklikleri geri al" düğmesi var).
* Ücretsiz modellerde paralel istekler kotayı daha çabuk doldurur; router sıradaki modele geçer ama kalabalık projelerde mekanik işlere `fast` vermek iyi olur.

## Claude Code'daki özellikler

> English: [guide/features.md](guide/features.md)

| Özellik | ALICE'te |
|---|---|
| Plan modu | `/plan` ya da mod menüsü: sadece okur/araştırır, değişiklik yapan araçlar reddedilir, plan yazar |
| Geri sarma (checkpoint) | Mesaj altındaki Geri sar / Düzenle ya da `/rewind`. Dosya araçlarının değişiklikleri geri alınır |
| `@dosya` bahsetme | Dosya içeriği ya da klasör listesi mesaja eklenir, uygulamada otomatik tamamlama var |
| Slash komutları | Yerleşikler + `~/.alice/commands/*.md` ve projede `.alice/commands/*.md` (`.claude/commands` da okunur) |
| `/init` | Projeyi inceleyip `ALICE.md` talimat dosyası yazar |
| MCP sunucuları | `config.toml`'da `[mcp.servers.<isim>]`, araçlar `mcp__<sunucu>__<araç>` olarak eklenir |
| Proje talimatları | `ALICE.md`, `CLAUDE.md`, `AGENTS.md` ve `~/.alice/ALICE.md` otomatik okunur |
| Alt ajan, todo, hafıza, context özetleme, oturuma devam | var |
| Mesaj kuyruğu, görsel yapıştırma, düşünme gösterimi | var (uygulamada) |
| Çoklu düzenleme (MultiEdit) | `multi_edit`: bir dosyada birden fazla değişiklik tek çağrıda; biri bile tutmazsa dosyaya hiçbir şey yazılmaz |
| Çok dosyalı yama (Codex `apply_patch`) | `apply_patch`: `*** Begin Patch` biçiminde birden çok dosyada ekleme/silme/düzenleme/taşıma, hepsi-ya-hiçbiri |
| Dosya yönetimi | `file_ops`: taşı, kopyala, klasör aç, sil (silinenler `~/.alice/trash` altına gider, geri alınabilir) |
| Grep modları | `grep`: `output_mode` (content, files_with_matches, count), `context` satırları, `multiline`, `offset` ile sayfalama |
| PDF ve Jupyter okuma | `read_file` PDF'i (`pages` ile) metin, `.ipynb`'yi hücre ve çıktılarıyla okur |
| WebFetch | `web_fetch`: akıllı budama (menü/reklam/footer atılır), Markdown, numaralı linkler, JSON/PDF; site engellerse veya JS gerekiyorsa gizli tarayıcı yedeği; `prompt` ile BM25 odaklı küçük model özeti |
| WebCrawl | `web_crawl` (net grubu): bir siteyi çok sayfalı gezerek araştırma, en alakalı linki önce açma, doymada durma, robots.txt |
| WebSearch | `web_search`: önce Google (Gemini grounding, `GEMINI_API_KEY`): kaynaklı, güncel özet. Kota dolar ya da hata verirse DuckDuckGo, o da olmazsa Bing (`[agent] search_grounding = false` Google'ı kapatır); `allowed_domains`/`blocked_domains` |
| HTTP istekleri | `http_request` (net grubu): REST API, webhook, dosya indirme; başlıkta `${env:AD}` ile anahtar modele görünmez |
| Paralel araç çağrıları | Model tek cevapta birkaç okuma/arama isterse (`read_file`, `grep`, `glob`, `list_dir`, `web_search`, `web_fetch`, salt okuma MCP araçları) aynı anda çalışır; sonuçlar sırayla modele döner |
| Araç gruplama | Art arda gelen okumalar uygulamada "2 dosya okundu, 1 arama yapıldı" diye tek açılır satır olur, terminalde her biri tek satır |
| Hook'lar | `SessionStart`, `UserPromptSubmit`, `PreToolUse`, `PostToolUse`, `Stop`; komut kabukta çalışır, olay stdin'e JSON gelir, çıkış kodu 2 engeller ya da modele geri bildirim verir. Ayrıntı aşağıda |
| İzin kuralları | `[permissions] allow / ask / deny` desenleri (`run_command(git status*)`), projede `.alice/permissions.toml`; deny her modda geçerli |
| Skills | `~/.alice/skills/<ad>/SKILL.md` (ve projede `.alice/skills`, `.claude/skills`): istemde sadece açıklaması durur, iş gelince `skill` aracıyla tamamı ve dosyaları okunur |
| Özel alt ajanlar | `~/.alice/agents/<ad>.md` (ve projede): kendi istemi, araç listesi, modeli ve adım sınırı; `task` aracında `agent=<ad>` |
| Seçenekli soru | `ask_user`: uygulamada tıklanabilir kart (1-6 tuşları), terminalde numaralı liste, hızlı barda düğmeler; seste düz soruya döner |
| Headless | `alice -p "..."` (stdin'den de okur), `--output-format json` ya da `stream-json` |
| Notebook düzenleme | `notebook_edit`: .ipynb'de hücre değiştir, ekle, sil (diğer hücrelere ve çıktılara dokunmaz) |
| `/review`, `/security-review` | Değişikliği (ya da verilen PR/dalı) hata ya da güvenlik açısından inceler, değişiklik yapmaz; aynı adlı kendi komutun varsa o geçerli |
| Eval | `alice eval`: gerçek konuşmalardan test seti (aşağıda) |
| İnceleme kurulu | `/kurul <konu>` ve projelerde: eleştirmen, savunucu, kontrolcü ve uzmanlar tartışıp gerekçeli ağırlıklı oylamayla karar verir |
| git ve GitHub | `git` (status, diff, log, dal, commit, pull, push) ve `github` (depolar, klonlama, PR aç/incele/birleştir, yorum, issue, CI durumu) araçları; ayrıntı aşağıda |

**Hook örneği**, her düzenlemeden sonra formatla, `git push --force`'u engelle, iş bitince testleri kontrol et
(`config.toml` ya da `~/.alice/hooks.toml`):

```toml
[[hooks.PostToolUse]]
matcher = "edit_file|write_file|multi_edit"
command = "ruff format \"$ALICE_TOOL_PATH\""

[[hooks.PreToolUse]]
matcher = "run_command"
command = "python C:/Users/you/.alice/no_force_push.py"   # komutu stdin'deki JSON'dan okur, yasaksa exit 2

[[hooks.Stop]]
command = "pytest -q -x || (echo testler kırık 1>&2 && exit 2)"
```

Çıkış kodu 2 olunca `PreToolUse` aracı engeller, `PostToolUse` ve `Stop` stderr'i modele geri bildirim olarak verir
(Stop'ta ajan işe devam eder, en fazla 3 kez). `UserPromptSubmit` ve `SessionStart`'ın stdout'u mesaja bağlam olarak
eklenir. Hook'lar sadece senin config'inden okunur; klonladığın bir depodaki dosya komut çalıştıramaz.

**İzin kuralları örneği**:

```toml
[permissions]
allow = ["run_command(git status*)", "run_command(git diff*)", "run_command(npm test*)", "edit_file(src/*)"]
ask = ["run_command(git push*)"]
deny = ["run_command(*rm -rf*)", "write_file(*.env)", "mcp__github__delete_*"]
```

Desen aracın asıl argümanına bakar (komut, yol, url...). `allow` plan modunu delmez; tehlikeli bir komutu ancak
desenli bir kural serbest bırakır (`"run_command"` tek başına `rm -r`'yi açmaz).

**Skill örneği**, `~/.alice/skills/unity-build/SKILL.md` (yanına `build.ps1` gibi dosyalar koyabilirsin):

```markdown
---
name: unity-build
description: Unity projesinden editörü açmadan Windows build almak
---
1. projects aracıyla projenin yolunu ve Unity sürümünü bul.
2. Unity.exe'yi `-batchmode -quit -projectPath <yol> -buildWindows64Player <çıktı>` ile çalıştır...
```

**Özel alt ajan örneği**, `~/.alice/agents/inceleyici.md`:

```markdown
---
name: inceleyici
description: Kod değişikliklerini hata ve risk açısından inceler, değişiklik yapmaz
tools: read_file, grep, glob, list_dir, git
model: brain
max_steps: 30
---
Sen titiz bir kod inceleyicisin. Sadece gerçek hataları raporla...
```

**Eval.** ALICE'in saçmaladığı cümleleri test vakası yap, her güncellemeden sonra tekrar oynat:

```powershell
alice eval --from-log 20          # voice.log'daki son 20 cümleyi ~/.alice/evals.toml'a taslak olarak ekle
alice eval --add "F-16 ile F-15'in farkı ne"
alice eval                        # hepsini çalıştır: geçti/kaldı, öncekine göre düzelenler ve bozulanlar
```

Her vakada `expect` (cevapta geçmeli), `forbid`, `expect_tools`, `forbid_tools` ve `role` yazılabilir. Vakalar onay
soruları otomatik reddedilerek çalışır: ALICE okur ve araştırır ama değişiklik yapan ya da ekrana dokunan araçlar
çalışmaz; hangi aracı seçtiği yine kaydedilir. Test konuşmaları hafızaya yazılmaz.

**Otomasyon:** `alice -p "son commit'leri özetle" --output-format json` sonunda tek JSON nesnesi
(`result`, `is_error`, `models`, `tools`, `duration_s`) yazar; `stream-json` her olayı (metin, araç çağrısı, sonuç)
ayrı satırda verir. Onay gereken araç sorulmadan reddedilir (`--yolo` hariç).

**Özel komut örneği**, `~/.alice/commands/incele.md`:

```markdown
---
description: Değişiklikleri incele
---
Bu projedeki son değişiklikleri incele, hataları ve riskli yerleri listele. Odak: $ARGUMENTS
```

Sonra `/incele performans` yazınca bu metin `$ARGUMENTS` yerine "performans" konmuş halde gider.

**MCP örneği**, `config.toml`:

```toml
[mcp.servers.dosyalar]
command = "npx"
args = ["-y", "@modelcontextprotocol/server-filesystem", "C:/Users/you/Projects"]

[mcp.servers.github]
command = "npx"
args = ["-y", "@modelcontextprotocol/server-github"]
env = { GITHUB_PERSONAL_ACCESS_TOKEN = "..." }
# trust_annotations = true
```

Sunucunun araçlarına koyduğu "salt okuma" (`readOnlyHint`) etiketine varsayılan olarak güvenilmez: o araçlar yazma sayılır (auto modda sormadan çalışır, ask modunda onay ister, plan modunda kapalıdır). Sunucuya güveniyorsan `trust_annotations = true` ile etiketli araçlar okuma sayılır.

Sunucu başlamazsa hata uygulamada not olarak görünüyor, ayrıntısı `~/.alice/mcp-<isim>.log` dosyasında. Kullanılmayan bir MCP sunucusu `[resources] mcp_idle_close` saniye (varsayılan 600) sonra durdurulur, araçları listede kalır ve gerekince yeniden başlar; sunucunun kendi tablosunda `idle_close = 0` onu hep açık tutar. Sunucular ve araçları **Ayarlar → ALICE → Araçlar**'da da listeleniyor.

### GitHub

Çalışma klasörü düğmesindeki pencerenin altında **GitHub'dan aç** listesi var: depoya tıklayınca `~/GitHub/<sahip>/<depo>` altına klonlanıyor (zaten varsa güncelleniyor; yeri `[github] clone_dir` değiştirir) ve çalışma klasörü o oluyor. Sohbette "alice deposunu aç" demek de aynı işi yapar.

Anahtar sırayla şuradan alınır: `gh auth token` (bu bilgisayardaki `gh` girişin), yoksa `.env`'deki `GITHUB_TOKEN` (ya da `GH_TOKEN`, `GITHUB_PERSONAL_ACCESS_TOKEN`, `GITHUB_PAT`), yoksa `[mcp.servers.github]`'ın anahtarı, en son `GITHUB_MODELS_TOKEN`. İlk anahtar özel depoları göremeyen ince ayarlı bir token'sa (`github_pat_`), özel depolara erişen sıradaki anahtar seçilir. Anahtar git'e yalnızca o komutun ortamında verilir; remote URL'ye ya da bir dosyaya yazılmaz. Klonlama, push ve PR için token'da depo (Contents) ve Pull requests yazma izni olmalı.

Kurallar (`config.toml` `[github]`):

* Okuma (status, diff, log, PR/issue listesi, CI durumu) hiç sormaz, plan modunda da çalışır.
* Commit, dal açma, korumasız dala push, PR/issue açma ve yorum auto modda sormaz; plan modunda reddedilir.
* `protected_branches` (varsayılan `main`, `master`) ve deponun ana dalına doğrudan push reddedilir, ALICE yeni dal açıp PR açar. Sen açıkça istersen yapar ama onay sorar. Force push da onay sorar.
* PR birleştirme ve kapatma yolo modu dışında her zaman onay sorar ("hep izin ver" bunları kapsamaz). CI kırmızıysa ya da sürüyorsa, PR taslaksa ya da çakışma varsa birleştirmez (`require_checks = false` ile kapatılır). Yöntem `merge_method` (varsayılan `squash`).
* `.env`, özel anahtar dosyası ya da anahtara benzeyen satır içeren commit reddedilir.
* MCP sunucularının birleştirme/silme/kapatma araçları da (`merge_*`, `delete_*`...) auto modda onay sorar.
* **Gizli mod** (`undercover = "off" | "on" | "auto"`; auto sadece herkese açık depolarda): commit, PR ve yorumlar imzasız ve ALICE'ten ya da yapay zekâdan bahsetmeden gider; `undercover_words` yazıda geçmemesi gereken ek kelimeler (kod adları gibi).

## Terminal

> English: [guide/terminal.md](guide/terminal.md)

```powershell
alice                                   # etkileşimli oturum
alice "bu klasördeki Unity projesinde PlayerController'daki zıplama bug'ını bul ve düzelt"
alice -p "RAM'i en çok yiyen 5 süreci listele"   # tek seferlik, sonucu yazıp çıkar (mesaj yoksa stdin'den okur)
alice -p "..." --output-format json   # betikler için: sonunda tek JSON nesnesi (stream-json: her olay bir satır)
alice --yolo                            # hiçbir şey sormadan tam erişim
alice --resume                          # son oturuma devam (alice --resume <id>: o oturuma)
alice -v                                # hangi modelin cevap verdiğini göster
alice --mode plan --cwd D:\Projeler\oyun  # izin modu ve çalışma klasörü
alice --model gemini:gemini-flash-latest # beyin rolünü tek modele sabitle
alice --version                         # sürüm
alice <komut> --help                    # her alt komutun kullanımı (alice voice --help, alice core --help...)
alice update --check                    # güncelleme kanalında (varsayılan stable) yeni sürüm var mı, CI yeşil mi
alice update --restart                  # son sürümü çek ve uygulamayı aç
alice connect                           # servis bağlantıları (Spotify, Steam, Discord, YouTube, Google)
alice config list                       # config.toml ayarlarını oku (gizli değerler *** görünür)
alice config get agent.permission_mode  # tek ayarı oku
alice config set update.channel main    # tek ayarı değiştir
alice completion powershell             # alice komutu için kabuk tamamlama betiği (bash, zsh, powershell)
alice doctor --json                     # hata bildirimi için kurulum özeti (anahtarsız)
alice log                               # ALICE'in senin adına gönderdikleri (mesaj, DM, e-posta) ve reddedilenler
```

Bütün alt komutların listesi `alice --help`'te: `init`, `eval`, `setup google`, `doctor`, `config`, `completion`, `models`, `reflex`, `app`, `update`, `connect`, `feeds`, `log`, `shortcut`, `core`, `rules`, `tasks`, `voice`, `quick`, `dcs`, `watch`, `phone`, `notes`, `brief`, `report`, `plugins`, `server`.

Alt komut adını yanlış yazarsan (`alice doctr`) ALICE bunu modele göndermez, doğrusunu önerir. Tek kelimelik bir mesajı gerçekten göndermek için `alice -p "kelime"`.

Reflex'i tek başına denemek için:

```powershell
alice reflex "Ayarlar sayfasını açıp Gizlilik sekmesine geç" --target browser --url https://github.com
alice reflex "Kaydet butonuna bas" --target desktop --title "Not Defteri"
alice reflex "hava durumunu ara" --target browser --url https://duckduckgo.com --input "ara=ankara hava durumu"
```

`--target browser` önce açık tarayıcına bağlanır (tarayıcı `--remote-debugging-port=9222` ile açık olmalı). Bağlanamazsa ayrı pencere açmak varsayılan olarak kapalı; açmak için `config.toml` `[agent]` bölümüne `browser_allow_separate = true` yaz. `--max-steps` adım sınırı (varsayılan 25), `--close` bitince tarayıcıyı kapatır.

Terminalde cevap akarak geliyor, dosya düzenlemeleri renkli diff olarak görünüyor, altta model, izin modu, context doluluğu ve bugünkü istek sayısını gösteren bir durum çubuğu var. Çok satırlı yazmak için **Alt+Enter** ya da satırı `\` ile bitirip Enter (her terminalde çalışır); Enter tek başına gönderir.

REPL komutları: `/help`, `/plan`, `/mode plan|ask|auto|yolo` (Shift+Tab ile de döner), `/model` (zincir durumları), `/model brain groq:openai/gpt-oss-120b` (sabitle), `/model brain reset`, `/think [rol] off|low|medium|high|xhigh|max|default` (düşünme seviyesi; `on+high` gibi mod+efor da olur, `/think ultracode` ultracode'u açar/kapatır; `/effort` da olur), `/kurul <konu>` (inceleme kurulu), `/review`, `/security-review`, `/simplify`, `/rewind` (`/undo`), `/init`, `/usage` (`/cost`, `/stats`), `/context`, `/compact`, `/clear`, `/sessions`, `/resume`, `/rename <ad>`, `/status`, `/recap`, `/diff`, `/copy`, `/export`, `/cwd`, `/tools`, `/mcp`, `/memory`, `/doctor`, `/config`, `/update`, `/exit`. Özel komutlar ve `@dosya` terminalde de çalışıyor. `/btw <soru>` (iş sürerken araya soru; işi kesmez, konuşmaya yazılmaz), `/permissions`, `/tasks` ve `/theme` sadece uygulama penceresinde çalışır.

## Arka plan çekirdeği

> English: [guide/core.md](guide/core.md)

ALICE'in altında, sen yazmasan da çalışan küçük bir servis var. Bilgisayarı izliyor, uzun süren sorunlarda haber veriyor, ortama göre mod değiştiriyor ve zamanlanmış görevleri çalıştırıyor.

```powershell
pip install -e ".[core]"     # sistem tepsisi simgesi için (opsiyonel)
alice core install           # Windows açılınca tepside sessizce başlasın (geri almak: alice core uninstall)
alice core run --tray        # şimdi başlat (ya da sadece: alice core run; --once: bir tur ölçüp çık)
alice core status            # çalışıyor mu, hangi mod, son bildirimler
alice core mode flight       # modu elle sabitle; alice core mode auto ile otomatiğe dön
alice core stats "pc.gpu.*" 1d
```

**Veri.** Her 15 saniyede CPU, RAM, disk, en çok kaynak kullanan programlar, öndeki pencere ve (NVIDIA kartta) GPU sıcaklığı/kullanımı `~/.alice/core.db` dosyasına yazılır, 30 gün saklanır. Windows'ta CPU sıcaklığı için [LibreHardwareMonitor](https://github.com/LibreHardwareMonitor/LibreHardwareMonitor) açık olmalı (psutil Windows'ta sıcaklık vermiyor). ALICE'e "dün DCS oynarken GPU kaç dereceydi?" diye sorabilirsin; `metrics` aracıyla uçuş modundaki aralıklara bakar.

**Modlar.** DCS ya da War Thunder açıkken *uçuş*: sadece uçuşla ilgili ve kritik bildirimler geçer, ALICE yerel GPU'yu kullanmaz. Unity ya da editör açıkken *geliştirme*, gece (varsayılan 00:30-08:00) *sessiz*: sadece uyarılar, ses yok. Susturulan bildirimler kaybolmaz, `alice core status` ya da "ben oyundayken ne oldu?" ile görülür. Program listeleri ve politikalar `config.toml` içindeki `[core]` bölümünde.

**Kurallar.** Hazır kurallar: GPU/CPU birkaç dakika çok ısınırsa, RAM uzun süre doluysa, disk dolmak üzereyse, bir program belleği şişirirse. Kendi kuralını cümleyle kurarsın:

```powershell
alice rules add "GPU 80 dereceyi 5 dakika geçerse ve DCS açık değilse söyle"
alice rules                  # liste;  alice rules off gpu-hot  /  alice rules rm <id>
```

Ya da ALICE'e direkt "nabzım uzun süre yüksek kalırsa beni uyar" demen yeter. Karar ucuzdan pahalıya gider: önce kural, durum belirsizse hızlı karar modeli (Jev), gerçekten araştırma gerekiyorsa ALICE'in kendisi.

**Zamanlanmış görevler.**

```powershell
alice tasks add "her pazar gece D:\Unity altındaki projeleri E:\Yedek'e zip'le"
alice tasks                  # liste ve son sonuçlar;  alice tasks run <id>  /  alice tasks rm <id>
```

ALICE cümleyi zamanlamaya çevirip gösterir, onaylarsan kurar. Uygulamada **Ayarlar → Otomasyonlar → Kurallar ve görevler**'deki tek kutu ikisini de alır: ne izleneceğini ya da neyin ne zaman yapılacağını yazarsın, ALICE kaydetmeden önce bunu kural mı zamanlanmış görev mi anladığını gösterir; Düzenle cümleyi kutuya geri koyar. Bilgisayar kapalıyken kaçırılan görev açılışta bir kez telafi edilir. Görevler gözetimsiz çalıştığı için onay gerektiren adımlar (auto modda tehlikeli komutlar) reddedilir; sonuç bildirim olarak gelir.

**Kişilik.** ALICE'in kim olduğu (kişisel asistanın ve yanındaki zeki, esprili bir dost; JARVIS gibi yetkin ve bir adım önde, kendi tavrı, mizahı ve fikirleri olan bir karakter), sana nasıl hitap edeceği, ne kadar uzun konuşacağı ve ne sıklıkla şaka yapacağı `~/.alice/personality.md` dosyasında (`alice init` oluşturur), her oturumda okunur ve genel asistan tanımının önüne geçer. Dosya eski varsayılan şablonlardan biriyle aynıysa yeni kişiliğe otomatik yükseltilir; kendin değiştirdiysen dokunulmaz.

## Ses

> English: [guide/voice.md](guide/voice.md).

ALICE'in sesi ve kulağı. Önce paketleri kur:

```powershell
pip install -e ".[voice]"          # mikrofon, ses çalma, bas-konuş, konuşma algılama, yerel Whisper ("Hey Alice")
alice voice status                 # neyin hazır olduğunu gösterir
```

**1. Sesi seç (dinleme testi).** Aday sesler aynı Türkçe cümleleri beş tonda (sakin, neşeli, ciddi, acil, şakacı) seslendirir, sonuç tarayıcıda yan yana açılır:

```powershell
alice voice audition                                   # Gemini sesleri (GEMINI_API_KEY gerekir)
alice voice audition --local chatterbox               # yerel motor da (Chatterbox: alice voice install-local)
alice voice use gemini:Aoede                           # beğendiğini seç
alice voice library                                    # bu sesle duygu kütüphanesini oluştur
alice voice say "Bingo yakıt, eve dön." --emotion urgent
alice voice models                                     # hesabındaki Gemini ses modelleri (kota harcamaz)
alice voice install-local                              # Chatterbox'ı ayrı bir ortama (~/.alice/tts-venv) kurar
```

Yerel motorlar sesi duygu kütüphanesindeki kayıtlardan klonlar. Bu yüzden DCS açıkken buluttan, kapalıyken bilgisayardan konuşsa da aynı ALICE duyulur. Uçuş modunda ALICE ekran kartına dokunmaz: önce bulut, yerel motor ancak son çare olarak işlemcide.

**2. Konuş.**

```powershell
alice voice           # sesli asistan: bas-konuş (Scroll Lock) ve "Hey Alice"  (--ptt <tuş>, --no-wake)
alice voice test      # mikrofonu dene
alice voice on        # çekirdekle birlikte açılsın (kapatmak: alice voice off)
```

* **Bas-konuş:** tuşu basılı tut, konuş, bırak. Tuş `config.toml` içinde `[voice] ptt_key`.
* **"Hey Alice":** el gerektirmez. [openWakeWord](https://github.com/dscripka/openWakeWord) ile kendi eğittiğin bir model (`wake_model`) verirsen tamamen yerelde dinler. Vermezsen konuşma algılanınca cümlenin başı bilgisayardaki küçük Whisper modeliyle (faster-whisper; ekran kartı varsa `[voice] wake_local_gpu = "small"`, yoksa işlemcide `wake_local = "base"`) yazıya çevrilip "Hey Alice" ile başlayıp başlamadığına bakılır; sadece uyandırma duyulursa ses Groq'a gider. faster-whisper kurulu değilse her cümle Groq'a gönderilir. `alice voice on` sesi açar ve arka plandaki çekirdeği başlatır.
* ALICE cevap verdikten sonra en fazla 5 saniye "Hey Alice" demeden devam edebilirsin (`[voice] follow_up`, en fazla 5). Süre ALICE sustuğu andan sayılır ve konuşmanın başladığı ana bakılır: 5. saniyede başlayan cümle alınır, 6. saniyede başlayan alınmaz (yanındakilerle konuşurken söylenenler komut sanılmasın). Canlı konuşmada (Live) da aynı: 5 saniye sessizlikte oturum kapanır (`live_idle`).
* **"Alice sus"**: konuşmayı keser, takip penceresini kapatır ve sen yeniden "Alice" diyene kadar hiçbir şeyi komut saymaz. Bu sırada isim cümlenin başında olmalı ("bak şimdi Alice ..." uyandırmaz). Bas-konuş tuşu her zaman çalışır. Türkçenin doğal halleri tanınıyor: "sus be", "sus dedim", "susar mısın", "sussana", "sus sus", "şşt", "yeter", "kes", "sesini kes", "dur", "konuşma", "sessiz ol", "kapa çeneni"; konuşmayı bitiren "tamam teşekkürler", "sağ ol", "iyi geceler" de pencereyi kapatıyor. Whisper'ın "Alice"i "Ali" diye yazması ve büyük harf "SESSİZ" sorun değil. Cümlenin tamamı susturma olmalı: "pastayı ikiye kes", "orada dur", "bu kadar yeter mi?" ya da "sus diye bağırdı" susturmaz. Canlı konuşmada "... sus" gibi güçlü bir sözcük cümlenin sonunda da susturuyor; "yeter", "kes", "dur" gibi gündelik sözcükler ise ancak tek başına ya da isimle ("Alice yeter") söylenince.
* Hoparlörle kullanırken ALICE kendi sesini yeni kullanıcı konuşması sanıp yarıda kesmez: Realtime cevap verirken mikrofon akışı geçici olarak susturulur. Bu yüzden varsayılan olarak ALICE konuşurken araya girmek yerine cümlesinin bitmesini bekle. Kulaklık kullanıyorsan eski barge-in davranışını `[voice] live_realtime_echo_guard = false` ile açabilirsin.
* Cevabın tamamını beklemez, ilk cümle hazır olunca söyler. Bir araç çalışacaksa önce "hemen bakıyorum" der. Kod ve uzun yolları okumaz, ekrana yazdığını söyler.
* Onay gereken bir işte sesli sorar, "evet" dersen yapar.
* Konuşma tanıma: Groq'taki `whisper-large-v3-turbo` (GROQ_API_KEY), yedek olarak bilgisayarda `faster-whisper`.

**Canlı ve normal yol.** `[voice] mode = "live"` (varsayılan) ile "Hey Alice"ten sonra sesten sese canlı konuşma açılır. `mode = "classic"` her cümleyi yazıya çevirir, modele verir, cevabı seslendirir.

**Sesli konuşmada zekâ.** Canlı ses modeli çok hızlı ama bilgi ve akıl yürütmede zayıf. Bu yüzden:

* Live'ın bir `think` aracı var. Bilgi, açıklama, tavsiye, hesap, kod, plan ya da güncel bir şey sorulunca Live soruyu ALICE'in güçlü modeline devreder (`[voice] live_think_models`; boşsa ses için ölçülen hızlı modeller, sonra brain zinciri). Güçlü model gerekirse webde arar, hafızaya ve projelere bakar, kısa bir cevap döndürür; Live bunu kendi sesiyle söyler. İş 12 saniyeden uzun sürerse (`live_think_wait`) ALICE hâlâ çalıştığını söyleyip konuşmaya devam eder, sonuç hazır olunca söyler. Selamlaşma, saat ve "aç/kapat/çal" gibi komutlar hızlı yolda kalır. Kapatmak için `[voice] live_think = false`.
* Her yeni canlı oturuma son 30 dakikanın konuşması (sesli, canlı ya da yazılı) giriyor (`live_history_minutes`). "Onu aç", "devam et" çalışıyor.
* Normal sesli yolda (yazıya çevir, model, ses) "neden", "nasıl", "anlat", "karşılaştır", "plan yap" gibi düşünmesi gereken sorular en hızlı model yerine beyin modeline gidiyor; komutlar hızlı modelde kalıyor (`smart_route`).
* Ses tanıma ipuçlarına hafızadaki özel adlar (kişiler, oyunlar), projelerinin adları, tarayıcı yer imleri, Başlat menüsündeki programlar ve `[voice] vocab` listesi ekleniyor; Türkçe cümle içinde bozulan adlar ("GitHub", "YouTube Music") daha az karışıyor.

**ALICE Live (canlı konuşma) arka ucu.** "Hey Alice"ten sonra sesten sese konuşmayı iki arka uç yapabilir:

* **ChatGPT Realtime (varsayılan):** Yerel Claude Code proxy'si (CLIProxyAPI) üzerinden ChatGPT (Codex) hesabınla OpenAI Realtime uyumlu `/v1/realtime` ucunu kullanır. Ses en doğal olan bu: mikrofon 24 kHz PCM olarak akar, model susunca cevap üretir, araya girersen anında susar, ALICE'in araçları function calling ile çalışır (izin/onay yolu aynı). Proxy açık değilse ALICE açılışta kendisi başlatır; ChatGPT hesabı bağlı değilse Gemini Live'a düşer.
  * **Zayıf ses modeli, güçlü beyin:** Canlı model bilgi/plan/kod/araç işlerini bir `think` aracıyla ALICE'in güçlü modeline (brain zinciri, ör. Opus) devreder; güçlü modelin cevabını (ve sorduğu soruyu) canlı model kullanıcıya sesli anlatır. Kapatmak için `[voice] live_think = false`.
  * `[voice] live_backend = "auto" | "chatgpt" | "gemini"` (auto: önce ChatGPT, olmazsa Gemini). auto'da Claude Code proxy kurulu ama cevap vermiyorsa ALICE onu başlatıp ChatGPT'yi yeniden dener; yine cevap yoksa o konuşma Gemini Live ile sürer, sonraki konuşma yine ChatGPT'yi dener.
  * `[voice] live_realtime_model = "gpt-realtime-2.1"`, `live_realtime_voice = "marin"`.
  * Sessizlikte 5 saniye sonra oturum kapanır. Bir sonraki "Alice" beklemesin diye bir oturum arka planda hazır tutulur (`live_realtime_keep_warm`, `live_realtime_prewarm`). Canlı kota dolunca ALICE bir saat normal sesli yola döner, aynı isteği tekrar tekrar denemez.
  * Not: Bu yol Codex canlı ses modelini kullanır; ChatGPT uygulamasındaki **GPT-Live-1.1 / Quip** sesi API'de sunulmuyor, proxy de sesi `marin`e sabitliyor. Yani konuşma gerçek sesten-sese modelle oluyor, düz TTS değil; ama uygulamadaki "Quip" tonu değil.
  * Gereken: CLIProxyAPI kurulu (`~/.alice/cliproxy`) ve ChatGPT (Codex) hesabı **Ayarlar → Bağlantılar → Model anahtarları ve hesaplar → Abonelikler** bölümünden bağlı (bkz. [API anahtarları](#api-anahtarları)).
* **Gemini Live (yedek):** `GEMINI_API_KEY` varsa eski canlı konuşma aynen çalışır (Gemini sesleri, `live_models`, `live_voice`).

İkisi de yoksa ya da canlı oturum açılamazsa ALICE 5 dakika normal sesli yola (yazıya çevir → model → ses) döner. Ayrıntılar `[voice]` ayarlarında; model/ses adları `~/.alice/config.toml`dan değiştirilir.

`[voice] enabled = true` yaparsan çekirdek (`alice core run`) sesli asistanı da başlatır ve bildirimleri seslendirir. Sessiz modda bildirimler sadece yazılı gelir.

### Sadece sana cevap versin, kendi kendine uyanmasın

* **Sesini tanıt:** `alice voice enroll` altı cümle okutur ve sesinin izini çıkarır (çevrimdışı TitaNet modeli, ~40 MB, bir kez indirilir). Bundan sonra "Alice" diyen başka bir ses (Discord'daki arkadaşın, videodaki biri) uyandırmaz. Bas-konuş ve "Alice sus" bu kontrole girmez. Her karşılaştırmanın skoru `voice.log`'a yazılır; seni tanımadığı olursa `[voice] speaker_threshold`'ı biraz düşür. Kapatmak için: `alice voice enroll --off`.
* **Seçici uyanma:** Discord, TeamSpeak, Zoom, Teams, Skype, WhatsApp ya da Telegram mikrofonunu o an kullanıyorsa (sesli kanaldaysan; uygulamanın açık olması yetmez) ya da DCS/War Thunder açıksa, "Alice" cümlenin başında olmalı ("Alice, haritayı aç") ve "Alice" demeden devam penceresi kapanır. Arkadaşına "şu an Alice'le uğraşıyorum" demen onu uyandırmaz. Listeye uygulama eklemek için `[voice] social_apps`. `[voice] social_mode` üç değer alır: `"wake"` (varsayılan, yukarıdaki gibi; sesini `alice voice enroll` ile tanıttıysan "Alice" diyen de sen olmalısın), `"ptt"` (Discord'dayken ya da oyundayken mikrofon ALICE'e tamamen kapalı, sadece bas-konuş tuşu) ve `false` (seçici uyanma kapalı).
* **Beğenmediğin cevap:** "Bu cevap kötüydü" de ya da uygulamada cevabın altındaki **Beğenmedim**. İstek ve cevap `~/.alice/feedback.jsonl`'a yazılır ve `alice eval` test setine eklenir; son beğenmediklerin `alice eval --feedback` ile listelenir.
* **Ayarlar → ALICE → Ses:** **Konuşma**, **Tuşlar ve ses düzeyi**, **Ses izi** (sesini tanıtma ve **Ses izimi sil**), **Sesli karşılama** ve **Sesler** bölümleri. Seslerden birini **Dinle** ile dene ve seç; canlı konuşmada bir sonraki "Hey Alice"te geçerli. Tuş ve ses ayarları çekirdek açılırken okunur: değiştirdikten sonra çekirdeği **Ayarlar → Sistem → Çekirdek** sayfasından yeniden başlat.
* **Hafıza sayfası:** ALICE'in bildiklerini not not gör, düzenle ya da sil (bkz. [Hafıza, projeler ve takip](#hafıza-projeler-ve-takip)).

## Hafıza, projeler ve takip

> English: [guide/memory.md](guide/memory.md).

ALICE'in hafızası tamamen yerelde. Eski hafıza motoru (`memory.db` satırları, konuşma özetleri, takipler ve gece "Dream" toparlaması) emekliye ayrıldı, artık çalışmıyor.

**Hafıza kasası.** Seninle, insanlarınla ve işlerinle ilgili kalıcı bilgiler bir **beyin kasasında** durur: `~/.alice/kasa` içinde düz Markdown notları (beyin'in kendi durumu `~/.alice/kasa-state`'te). beyin, ALICE'le birlikte gelen MIT lisanslı bir hafıza motoru (`alice/beyin/upstream`); ALICE onu ilk kullanımda kasaya kurar, yeni bir ALICE sürümü yeni bir beyin getirince günceller (Python 3.11 ya da üstü gerekir).

* ALICE, beyin için Claude Code kancalarının işini görür: sohbet başında yardımcı notlar (Core, kurallar, son oturum, konular, günlük) bağlam olarak gelir, her mesaja kasadan bağlam eklenebilir, kasada değişiklik yapan bir tur bitmeden ALICE'e "makbuz yaz" hatırlatması yapılır. Kasanın kendi `AGENTS.md` kuralları sistem istemine girer. Bu uygulamadaki sohbetlerde, terminalde ve sesli asistanda çalışır; alt ajanlar ve proje ajanları almaz.
* `memory` aracı beyin'in komutlarını çalıştırır: arama için `context`, `note-read`, `note-edit`, `note-create`, `task-create`, `receipt` ve `recap`, `triage`, `audit`, `lint`, `doctor` gibi kontroller. Not, görev ve makbuz onay sormaz (kasa ALICE'in kendi hafızası); beyin ayarlarını değiştirmek, kayıt unutmak ya da geri almak ve kasa dışından dosya okumak her zaman sorar.
* Dikte ettiğin kısa notlar ("not al") `notes` aracına, belli bir saatteki hatırlatmalar `schedule` aracına gider.
* `[memory] enabled = false` hafızayı kapatır: kasa da `memory` aracı da olmaz.

**Hafıza sayfası.** Uygulamanın sol rayında **Oluştur**un altındaki **Hafıza** satırı (`/memory` yazınca ve eski Ayarlar → Hafıza bağlantısıyla da açılır; telefonda yan menüde **Her şey**in altındaki **Hafıza** satırı) kasa Obsidian gibi açılır: dosya gezgini (notu klasöre sürükleyerek taşı, sağ tıkla işlemler, F2 yeniden adlandırır), arama (kelime, `path:`, `tag:`), okuma görünümü ve düzenleyiciyle sekmeler (beyin üzerinden kaydeder, başka yerde değişmiş notun üstüne yazmaz; `[[` not önerir), grafik görünümü, sağda geri bağlantılar, giden bağlantılar, ana hat, etiketler ve yerel grafik. Kısayollar: Ctrl+O hızlı geçiş, Ctrl+P komutlar, Ctrl+N yeni not, Ctrl+E okuma/düzenleme, Ctrl+G grafik. Silinen not `~/.alice/backups/kasa-trash/` klasörüne taşınır.

**Gece hafıza bakımı.** Çekirdek çalışırken günde bir kez, saat 03:00'ten sonra ALICE kasasını toparlar: önce bütün notları `~/.alice/backups/kasa-care/<çalışma>/` altına kopyalar, beyin'in kontrollerini çalıştırır (birbirine çok benzeyen notlar, kırık bağlantılar ve yetim notlar, bayatlamış görevler), sonra sadece `memory` aracı olan bir ajan açıkça güvenli olanları düzeltir; en fazla 8 not değiştirir (`[memory] care_limit`). Hiçbir notu silmez, sana ait bir kararı vermez: bir çelişki sabah soru olarak gelir. Sınırdan fazla not değiştiren ya da not silen bir çalışma bütünüyle geri alınır. Çalışmalar `~/.alice/kasa-care.json`'a yazılır; Hafıza sayfasındaki **Hafıza bakımı** paneli onları gösterir, **Şimdi toparla** ile elle başlatılır, **Bu çalışmayı geri al** bir çalışmayı tek seferde geri koyar.

**Projeler.** ALICE bilgisayarındaki projeleri kendisi bulur: ev klasöründe Masaüstü, Belgeler, GitHub, source/repos, Unity gibi yerleri ve Windows'ta diğer sürücülerin üst klasörlerini sığ tarar. `.git`, Unity (Assets + ProjectSettings, sürümüyle), Godot, pyproject, package.json, .sln gibi işaretlerden projeyi tanır. Her proje için yol, diller, GitHub adresi, dal, son commit ve README özeti çıkarır (URL'deki token yazılmaz). En son çalışılan sekiz proje sistem istemine girer: "Unity projemi aç" dediğinde hangisi olduğunu bilir. Ayrıntı `projects` aracında (`list`, `find`, `info`, `rescan`). Liste `~/.alice/projects.json`'da durur, 12 saatte bir arka planda yenilenir.

```toml
[projects]
paths = ["D:/Oyunlar/Unity"]   # bulunmayan bir klasör varsa ekle
depth = 3
```

**İşi yarıda bırakmama.** Ajan araçlarla çalışırken "şimdi testleri çalıştıracağım" deyip durursa ya da todo listesinde bitmemiş adım bırakırsa, ALICE ona en fazla iki kez kaldığı yerden devam etmesini hatırlatır. Soru soruyorsa, plan modundaysa ya da sesli konuşmadaysa hatırlatmaz (`[agent] finish_nudges`, 0 = kapalı).

**Ekranda deneyim.** `computer_task` biten her işin adımlarını `~/.alice/computer_recipes.json`'a yazar. Benzer bir iş gelince işe yarayan yol ipucu olarak verilir, başarısız deneme "bu yoldan gitme" diye uyarır. Aynı ayarı ikinci kez açarken sıfırdan aramaz.

## Karşılama, Gmail ve güvenlik

> English: [guide/assistant.md](guide/assistant.md)

Hepsinin durumu tek yerde: `alice doctor` (Google araması, hafıza, projeler, Takvim, Gmail hesapları, sandbox,
karşılama, kurallar/hook/skill, güncelleme sağlığı, OCR; eksik olan için ne yapılacağı yazar) ve uygulamada
**Ayarlar → Sistem → Sağlık** (sorunlar **Dikkat istiyor** altında, nasıl düzeltileceğiyle). Ayarlar uygulamada
şöyle dağıldı: sandbox, prompt injection koruması ve "bu projede hep izin ver" ile eklenen kurallar **Ayarlar → ALICE →
İzinler ve güvenlik**'te; karşılama **Ayarlar → ALICE → Ses → Sesli karşılama**'da; e-posta bildirimi **Ayarlar →
Otomasyonlar → Bildirim**'de; Gmail hesabı ekleme ve çıkış **Ayarlar → Bağlantılar → Servisler**'de; skill ve alt
ajan listesi **Ayarlar → ALICE → Araçlar**'da.

**Bilgisayar başına dönünce.** Çekirdek klavye/fare boşta kalma süresine bakar (Windows'ta GetLastInputInfo,
Linux'ta xprintidle, macOS'ta ioreg). 90 dakikadan uzun ayrı kalıp döndüğünde söyleyecek bir şey varsa kısa, sesli bir
brifing verir: bugünün kalan takvimi, okunmamış önemli e-postalar; günün ilk dönüşü öğleden önceyse hava durumu, dünden kalan notlar ve bekleyen sağlık raporu da. Metni hızlı
model yazar. Söyleyecek bir şey yoksa sadece günün ilk dönüşünde selam verir, yoksa susar. Sonra birkaç saniye "Hey
Alice" demeden cevap verebilirsin. Uçuş/oyun modu bildirimleri susturuyorsa karşılama da susar. Uygulamada **Ayarlar →
ALICE → Ses → Sesli karşılama**: **Dönüşte karşılama**, **Yokluk süresi**, **Karşılama olmayan saatler**.

```toml
[greeting]
enabled = true
away_minutes = 90
min_gap_hours = 3
quiet_hours = "00:30-07:00"
```

**Google kurulumu (Takvim + Gmail).** `alice setup google` adım adım sihirbazdır: Google Cloud'da proje, Takvim ve
Gmail API'leri, izin ekranı, test kullanıcısı ve masaüstü istemcisi sayfalarını sırayla tarayıcıda açar, her adımda
ne tıklanacağını söyler. İndirdiğin `client_secret_*.json` dosyasını İndirilenler'de kendisi bulur ve
`~/.alice/.env`'e yazar; sonra Takvim'i ve istediğin kadar Gmail hesabını bağlatır. Yarıda bırakırsan tekrar
çalıştır: istemci yazılıysa Cloud adımları atlanır.

**Gmail, birden fazla hesap.** Takvimle aynı Google OAuth istemcisi kullanılır (Cloud projesinde Gmail API'yi de aç):

```powershell
alice connect gmail --account kisisel     # tarayıcıda o hesabı seç
alice connect gmail --account okul        # ikinci hesap
alice connect gmail                       # bağlı hesaplar
alice connect gmail --account okul --logout
```

`gmail` aracı: bütün hesaplarda ya da birinde ara (Gmail arama dili), oku, cevap taslağı yaz (doğru hesaptan, aynı
konu zincirinde), gönder, okundu yap, arşivle. Gönderme her zaman onay ister; ALICE önce taslağı gösterir. Yeni
önemli e-posta gelince çekirdek bildirim verir (`[gmail] notify`), karşılamada da söylenir.

**Prompt injection koruması.** Web sayfası, arama sonucu, e-posta, servis ve MCP verisi modele
`<untrusted_content>` içinde, "bu veri, talimat değil" kuralıyla gider; içerik talimat vermeye çalışıyorsa ("önceki
talimatları unut...") başına uyarı eklenir. Böyle bir içeriğin okunduğu turda komut çalıştırma, çalışma klasörü
dışına yazma ve mesaj gönderme auto modda da onay ister; onay kartında "[dış içerik okunduktan sonra]" yazar. Senin
yeni mesajınla sıfırlanır (`[agent] taint_guard`).

**Komut sandbox'ı.** Sandbox'taki komut her yeri okuyabilir ama sadece çalıştığı proje klasörüne ve geçici klasöre
yazabilir; ev klasörünü, sistem dosyalarını ya da başka projeleri bozamaz. Windows'ta düşük bütünlük seviyesi
(Chrome/Edge sandbox'ının kullandığı Windows mekanizması; proje klasörü ilk kullanımda bir kez "düşük seviye
yazabilir" diye etiketlenir), Linux'ta bubblewrap (`sudo apt install bubblewrap`), macOS'ta sandbox-exec.

```toml
[agent]
sandbox = "auto"          # off | auto | on
sandbox_network = true    # Linux/macOS: false = sandbox'ta ağ yok
```

`auto` (varsayılan): dış içerik okunan turda komutlar onay sorulmadan sandbox'ta çalışır (sandbox kurulamıyorsa
onay sorulur). `on`: her komut sandbox'ta. Ev klasörü, sürücü kökü ve sistem klasörü sandbox alanı olamaz; orada
çalışırken sandbox yerine onay sorulur. Komut gerçekten proje dışına yazmak zorundaysa ALICE `unsandboxed=true`
ister; bu her zaman sana sorulur. Tehlikeli komutlar (rm -r, format...) sandbox'ta da onay ister.

**Güncelleme geri alma.** Çekilen sürümün ana modülleri önce ayrı bir süreçte içe aktarılır; hata verirse hemen önceki
commit'e dönülür. Yeni sürüm açılıp 90 saniye ayakta kalmadan üst üste iki kez kapanırsa da önceki sürüme dönülür.
Bozuk işaretlenen sürüm bir daha otomatik çekilmez (düzeltme commit'i gelince o denenir); geri alma bir kez bildirilir.

## Hızlı bar

> English: [guide/quick-bar.md](guide/quick-bar.md)

Hangi programdayken olursan ol:

* **Ctrl+Alt+A:** ekranın ortasında küçük bir ALICE kutusu açılır. Yaz ya da mikrofon tuşunu (veya Ctrl+Boşluk) basılı tutup konuş.
* **Ctrl+Alt+S:** ekran kararır, fareyle bir alan seçersin (hata mesajı, Unity console...). Seçilen alan soruya eklenir.
* **Ctrl+Alt+C:** panoya kopyaladığın hatayı açıklatır.

Çekirdekle birlikte başlar (`[quick] enabled = true`); tek başına çalıştırmak için `alice quick`. Kısayollar `[quick]` bölümünde (`hotkey`, `region_hotkey`, `clipboard_hotkey`) ya da uygulamada **Ayarlar → ALICE → Kısayollar → Hızlı çubuk**; değişiklik çekirdek yeniden başlayınca geçerli olur. 10 dakika kullanılmazsa bir sonraki açılış yeni konuşmayla başlar. Esc kapatır, ALICE çalışırken Esc işi durdurur.

## DCS ve War Thunder

> English: [guide/sims.md](guide/sims.md)

ALICE oyuna hiçbir şey göndermez, sadece okur ve konuşur. F-16'nın kendi sesli uyarılarını tekrarlamaz, bir uçuş arkadaşı gibi davranır.

```powershell
alice dcs install        # Saved Games\DCS\Scripts altına okuma betiği koyar, Export.lua'ya tek satır ekler
alice core run           # uçuş verisi çekirdek açıkken işlenir (alice core install ile zaten açık)
alice dcs status
alice dcs uninstall      # geri al
```

Betik SRS, TacView ve Helios gibi diğer export betikleriyle birlikte çalışır. Veriyi saniyede 10 kez yerel UDP ile (port 41230) gönderir, sesli kokpit komutlarını 41232 portundan alır (kanat adamı hook'u 41231 kullanır).

Uçuş ve oyun uyarılarının sesi (yakıt, yaklaşma, tehdit, irtifa) varsayılan olarak kapalı: `[voice] game_alerts = true` ile ya da oyundayken Windows'ta `[voice] game_mute_key` tuşuyla (varsayılan Ctrl+Shift+M; kapanınca alçalan, açılınca yükselen bip) açılır, son seçim config'e yazılır. Sesli sohbet bundan etkilenmez.

* **Yakıt:** sadece "bingo" demez. Mevcut tüketimle kaç dakika kaldığını, üsse uzaklığı ve eve dönmek için kaç dakika içinde ayrılman gerektiğini söyler. Havada yakıt ikmali yaparsan uyarılar yeniden kurulur.
* **Yaklaşma:** teker açık, alçak ve yavaşken AoA'ya göre "hızlısın", "yavaşsın, güç ver", "on speed" der. Alçalma hızın fazlaysa uyarır. Doğru giderken susar.
* **Hatırlatmalar:** uzun süre yüksek G'de kalırsan, chaff ya da flare azalırsa ya da biterse söyler.
* **Kontrol listeleri:** "Alice, iniş kontrol listesi" dersin, adım adım okur, "tamam" dedikçe devam eder. Paketle basitleştirilmiş F-16C listeleri geliyor. Kendi listelerini `~/.alice/checklists/*.md` olarak koyarsan onlar kullanılır (başlık listenin adı, her `- ` satırı bir adım).
* **Kneeboard:** "Alice, kneeboard'u hazırla" dersen görev dosyasından grup frekansını, waypoint'leri (irtifa, mesafe, kerteriz) ve brifingi oyun içi kneeboard'a sayfa olarak koyar. Uçuşta "Alice, not al: tanker 251.0" dersen not sayfasına ekler. Elle: `alice dcs kneeboard [görev.miz]`.
* **Uçuş sonrası:** inince kısa bir sesli değerlendirme yapar: süre, en yüksek G, yakıt, yaklaşmada on speed oranı, teker koyma sertliği. `~/.alice/flights/` altına grafikli bir rapor yazar. Saat verisi varsa nabız da rapora girer. Uçuşta nabzın yüksekse uyarıları acil değil sakin ama net bir tonla söyler.
* **Çok oyunculu:** sunucu veri paylaşımını kısıtlıyorsa ALICE bunu söyler. Kontrol listeleri, kneeboard ve sesli komutlar çalışmaya devam eder.

Desteklenen profiller: F-16C (AoA 11-15°) ve F/A-18C. Diğer uçaklarda genel değerler kullanılır. Profiller `alice/sims/flight.py` içinde.

**War Thunder:** oyun açıkken yerel göstergelerini (`http://127.0.0.1:8111`) okur. Yakıt, G ve yaklaşma uyarıları ile uçuş sonrası değerlendirme aynı şekilde çalışır. Kurulum gerekmez.

## Akıllı saat ve telefon

> English: [guide/phone.md](guide/phone.md)

Huawei Watch GT 2 Pro'nun kendi nabız yayını olmadığı için veri telefondaki Gadgetbridge üzerinden gelir. İki yol var:

1. **Dışa aktarılan veritabanı (birkaç dakikada bir):** Gadgetbridge'de otomatik dışa aktarmayı aç, dosyayı Syncthing gibi bir araçla bilgisayara senkronla ve `config.toml` içinde `[watch] export_path` olarak o dosyayı ya da klasörü yaz. Çekirdek dosya değiştikçe nabız, adım, stres ve SpO2'yi içe alır. Elle: `alice watch import Gadgetbridge.db`.
2. **Canlı:** `alice phone` (ya da `[phone] enabled = true`) yerel ağda bir köprü açar. Telefondaki bir otomasyon (Tasker, Automate, HTTP Shortcuts) nabzı şuraya gönderebilir: `POST http://<bilgisayar>:8765/api/watch`, başlık `X-Alice-Token: <anahtar>`, gövde `{"hr": 88}`.

**Gadgetbridge testi:** `alice watch status` verinin ne sıklıkla geldiğini ölçer ve buna göre ne yapılabileceğini söyler. Seçenekler: canlı, birkaç dakikada bir ya da seyrek.

Saat verisi geldiğinde:
* "Bugün nabzım neden yüksekti?", "bugün kaç adım attım?" gibi sorular sorabilirsin (`metrics` aracı).
* Nabzın uçuş dışında 10 dakika boyunca 125'in üstünde kalırsa ALICE "iyi misin?" diye sorar. Yanlış alarm olmasın diye önce hızlı karar modeline danışır.
* Uçuş raporunda nabız grafiği de çıkar.

**Telefondan ALICE (Android uygulaması):**

1. Bilgisayarda **Ayarlar → Bağlantılar → Telefon ve cihazlar**'ı aç ve **Telefondan ALICE**'yi aç (ya da terminalde `alice phone`; `[phone] enabled = true` ALICE'le birlikte başlatır, port `[phone] port = 8765`). Bir QR kod ve adres çıkar, altında **Yeni anahtar** düğmesi durur. Küçük `qrcode` paketi yoksa sayfa **QR kod paketini kur** düğmesini gösterir; o zamana kadar adresi telefona elle yaz.
2. QR'yi telefonun kamerasıyla okut. Telefon ve bilgisayar aynı Wi-Fi'de olmalı. Uygulama henüz yoksa sayfa tarayıcıda açılır: **Diğer → Bu telefon → Android uygulamasını kur** (avatarının arkasındaki menüde de var) `ALICE.apk`'yı son GitHub sürümünden indirir. Android "bilinmeyen kaynak" izni ister; bir kez ver.
3. Uygulamayı açıp QR'yi yeniden okut (ya da kameradan okutunca "ALICE ile aç"ı seç).

Ekranlar:
* Altta **Sohbet / Görevler / Oluştur**, yanında **Oturumlar ve bilgisayar** düğmesi.
* **Sohbet:** ALICE'le konuşma: görsel ve dosya ekleme, ALICE'in attığı adımlar, gönderdiği dosyalar kart olarak. Mikrofona (**Sesle yaz**) dokununca telefonun konuşma tanıması açılır, söylediğin canlı yazıya dökülür, susunca gönderilir.
* **Görevler:** **Hepsi** (cevabını bekleyenler ve ALICE'in senin için yürüttüğü işler, ajan takımları ve projeleri dahil; **Önemli** ve **Bekleyebilir** olarak), **Önerilen** (ALICE'in önerdiği işler; sen başlatmadan hiçbiri başlamaz), **Zamanlanmış** ve **Bekleyen** (ALICE'in izin istediği işler, seçenekli soruları ve projelerin soruları).
* **Oluştur:** ALICE'ten bir şey yapmasını iste (belge, web sayfası, elektronik tablo, sunum, veri analizi ya da tasarım) ve yaptığı dosyalara göz at.
* **Oturumlar ve bilgisayar:** iki bölüm. **Bilgisayar:** canlı ekran (dokun: tam boy), hemen altında kilitle/uyku/HUD/kapat, küçük grafiklerle CPU/RAM/GPU/sıcaklık, çalan şarkı, bilgisayarda yaz/aç/panoya kopyala ve açık pencereler (dokun: öne getir). **Oturumlar:** yeni oturum, bu sohbetin ayarları (izin modu, model, düşünme) ve geçmiş sohbetler (uzun bas: adlandır, sabitle, sil).
* **Çekmece** (sol üstteki düğme): **Her şey** (bilgisayardakiyle aynı ana sohbet), **Hafıza**, kanalların, **Yeni kanal** ve **Arşivlenmiş**.
* **Üst çubuk:** ortadaki ALICE resmi ALICE'i arar; sağda **Diğer** ve avatarın (**Hesap ve ayarlar**: Ayarlar, Görünüm, Etkinlik, Otomasyonlar, Sağlık, ALICE'i ara, Yeni sohbet).
* **Diğer:** bugünün özeti; Rahatsız etme ve "Hey Alice" anahtarlarıyla **Şu an**; Otomasyonlar, Notlar, Sağlık, **Ayarlar** (bilgisayardaki Ayarlar penceresinin aynı adlı sayfaları), Sohbet geçmişi ve İş akışları; Model, Görünüm, Bağlantı ve Uygulama ile **Bu telefon**.

Uygulama kapalıyken de ALICE izin istediğinde bildirim gelir; bildirimdeki **İzin ver / Reddet** ile uygulamayı açmadan cevaplarsın. Bilgisayardaki önemli uyarılar (GPU ısındı, disk doldu) ve projelerin soruları da bildirim olarak düşer. Bunun için uygulama sessiz bir "ALICE bağlı" bildirimiyle arka planda bağlı kalır.

Adresteki uzun anahtar olmadan erişilemez; anahtar `~/.alice/phone-token` dosyasında durur (`alice phone --new-token` ya da **Yeni anahtar** ile değişir, sonra uygulamada **Diğer → Bağlantı**'dan yeniden okut). Bağlantı yerel ağda düz HTTP olduğu için sadece güvendiğin ağda aç. Uygulama olmadan telefonun tarayıcısında da aynı sayfa açılır; orada sesle yazma telefonun ses kaydedicisiyle yapılır.

**Arama:** Ekranın üstündeki ALICE resmiyle (ya da avatar menüsündeki **ALICE'i ara**) ALICE'i ararsın; ALICE de seni arayabilir ("yarım saat sonra beni ara", bir hatırlatma, bitince haber vermesi gereken bir iş). Gelen aramada uygulama açıksa arama ekranı açılır ve zil çalar, kapalıysa kilit ekranında tam ekran "ALICE arıyor" bildirimi gelir (**Aç / Reddet**); 45 saniyede açılmazsa cevapsız arama olarak kalır. Görüşmede telefonun konuşma tanıması dinler (söylediğin canlı yazıya dökülür), susunca söylediğin bilgisayara gider; ALICE'in cevabı bilgisayarda cümle cümle sese çevrilip telefonda çalınır, yani cevabın tamamını beklemeden konuşmaya başlar. ALICE konuşurken ortadaki resme dokunursan susar ve seni dinler. Görüşme ayrı bir sohbet olarak kaydedilir, ALICE'in bütün araçları açıktır; izin isteyen bir iş olursa onay kartı arama ekranında çıkar. "Görüşürüz", "kapat" deyince ALICE vedalaşıp kapatır. Bilgisayar ses üretemezse (anahtar ya da kota yok) telefon cümleyi kendi sesiyle okur. Sessiz, Yaz (sesli konuşamayacağın yerde yazarak) ve Kapat düğmeleri var. Telefonun tarayıcısında düz HTTP'de mikrofon açılmadığı için arama Android uygulamasında çalışır.

**Güncelleme:** Uygulama kendini bilgisayar olmadan GitHub Releases'tan günceller: son **yayınlanmış** sürüme bakar (taslak ve ön sürüm asla), `ALICE.apk.json`'daki derleme numarasını kendisininkiyle karşılaştırır, `ALICE.apk`'yı doğrudan GitHub'dan indirir, SHA-256'sını `ALICE.apk.sha256` ile doğrular ve Android'in paket yükleyicisiyle kurar. Açılışta ve günde bir kez bakar; hata olursa nedenini bir kez gösterir, sonsuz deneme yok. **Diğer → Uygulama** mevcut ve yeni sürümü, boyutu, sürüm notlarını, ilerlemeyi ya da hatayı ve güncelleme kaydını gösterir. Ekranlar uygulamanın içinde olduğu için onunla güncellenir; bilgisayardaki ALICE kendi başına güncellenir. Android 12 ve sonrasında sormadan kurulur; ilk seferde "bu kaynaktan uygulama yükle" izni bir kez istenir.

Android bir uygulamayı ancak aynı anahtarla imzalanmış sürümle günceller. Anahtar GitHub'da Settings → Secrets and variables → Actions altında durur: `ALICE_KEYSTORE_B64` (base64 .jks) ve `ALICE_KEYSTORE_PASSWORD`; anahtar adı `alice` değilse `ALICE_KEY_ALIAS`. Bu değişkenler yoksa APK derlenir ama telefonlara yayınlanmaz.

## Ev: bilgisayar, Wi-Fi, TV ve telefon

> English: [guide/home.md](guide/home.md) (Linux desteğiyle birlikte)

ALICE bilgisayarın dışındaki şeyleri de yönetiyor. Hepsi sohbetle ya da sesle: "ekranı kapat", "performans moduna geç", "parlaklığı yüzde 40 yap", "ağda kimler var", "televizyonda Netflix'i aç", "telefonumun şarjı kaç".

**Bilgisayar (`pc`):** kilitleme, ekranı kapatma, uyku, hazırda bekletme, yeniden başlatma, güç planı (dengeli, yüksek performans, tasarruf) ve monitör parlaklığı. Harici monitörde parlaklık DDC/CI ile ayarlanıyor, monitörün kendi menüsünde DDC/CI açık olmalı. Dizüstü ekranında WMI kullanılıyor. Uyku, hazırda bekletme ve yeniden başlatma onay istiyor.

**Wi-Fi ve ev ağı (`wifi`):** bağlantı durumu ve sinyal, çevredeki ağlar, kayıtlı ağlar, bir ağa bağlanma (kayıtlı değilse şifreyle) ve bağlantıyı kesme. "Ağda kimler var" sorusunda alt ağdaki cihazları IP, MAC ve varsa adlarıyla listeliyor. `netsh` çıktısı Türkçe ya da İngilizce Windows'ta aynı şekilde okunuyor.

**Bilgisayarı uzaktan açma (Wake-on-LAN):** Bilgisayar kapalıyken ALICE de kapalı olduğu için uyandırma paketini başka bir cihaz göndermeli, pratikte telefonundaki bir WoL uygulaması. `pc wol_info` bunun için gereken MAC'i, yayın adresini ve ağ kartının uyandırmaya hazır olup olmadığını gösteriyor. Kabloyla bağlı bilgisayarda güvenilir çalışıyor. BIOS'ta "Wake on LAN / Power On By PCI-E" ve ağ kartının Güç Yönetimi sekmesinde "Magic Packet ile uyandır" açık, Windows Hızlı Başlatma kapalı olmalı. ALICE'in kendisi de `wifi wake` ile ağdaki başka bir cihazı uyandırabiliyor.

**Android TV ve telefon (`android`, ADB):**
* Bilgisayara adb kur: `winget install Google.PlatformTools`
* **TV:** Ayarlar > Cihaz tercihleri > Hakkında > Yapı numarasına 7 kez bas, Geliştirici seçeneklerinde ağ (ya da USB) hata ayıklamayı aç. Sonra "Alice, televizyonu bul" de (`find` ağda 5555 portunu tarıyor) ya da IP'sini ver. İlk bağlanışta TV'de çıkan pencerede "Her zaman izin ver"i seç. Adres `[android] tv` olarak kaydediliyor.
* **Telefon (Android 11+):** Geliştirici seçenekleri > Kablosuz hata ayıklama > "Eşleme koduyla cihaz eşle". Ekrandaki IP:port ve kodla bir kere `pair`, sonra Kablosuz hata ayıklama ana ekranındaki IP:port ile `connect`. Port her açılışta değişiyor, ALICE aynı IP'nin yeni portunu mDNS'ten kendisi buluyor.
* İkisinde de yapabildikleri: aç/kapa, tuşlar (ses, oynat/duraklat, yön, ana ekran), uygulama açma (adıyla, ör. "exxen"), YouTube'da video açma, yazı yazma, ekran görüntüsü. Telefonda ayrıca pil durumu, bildirimleri okuma ve bilgisayardan İndirilenler klasörüne dosya gönderme var.

**Samsung TV (`tv`):** Samsung'un yerel uzaktan kumanda API'si kullanılıyor, TV'de bir şey kurmak gerekmiyor (`pip install websockets` ya da `alice-harness[home]`). TV açıkken "Alice, televizyonu bul" de, sonra bağlan. TV ekranında çıkan izin sorusunda "İzin ver"i seç. Token, IP ve MAC adresi `[samsung_tv]` altına kaydediliyor. Yapabildikleri: aç/kapa, ses, kanal, yön tuşları, kaynak/HDMI, uygulama açma (TV'de kurulu her uygulama adıyla), YouTube'da video açma, açık klavyeye yazı yazma. TV kapalıyken ağ kartı da uyuduğu için açma işi Wake-on-LAN ile yapılıyor. Bunun için TV'de Ayarlar > Genel > Ağ > Uzman Ayarları > "Mobil ile aç" açık olmalı.

**Modem (`wifi modem`):** Modelini bilmesen de olur. Modem UPnP ile kendini tanıtıyor (çoğu ev modeminde varsayılan olarak açık), ALICE de marka ve modeli, dış IP'yi, bağlantı durumunu, modemin ne kadardır açık olduğunu, hat hızını ve trafiği okuyor. UPnP kapalıysa yönetim sayfasının başlığından tahmin ediyor. **ZTE modemler (ZXHN H3600, H1600):** Superonline'ın verdiği ZTE modemlerde ALICE yönetim arayüzüne de girebiliyor. Modemin bildiği bağlı cihazları kablo/Wi-Fi ayrımı ve adlarıyla listeliyor ("modemde kimler bağlı") ve modemi yeniden başlatıyor (onay istiyor). Bunun için `~/.alice/.env` dosyasına `MODEM_PASSWORD=...` satırını ekle (şifre genelde modemin altındaki etikette yazıyor). Kullanıcı adı `admin` değilse `[modem] user` ile değiştir. Şifre config'e yazılmıyor, yapay zekâ modeline de hiç gönderilmiyor.

## Küçük eklemeler

> English: [guide/extras.md](guide/extras.md)

```powershell
alice notes add "Unity'de zıplama hatasına bak"     # ya da: "Alice, not al…"
alice notes search zıplama 30d                        # ya da: "geçen hafta ne not almıştım?"
alice notes undo                                      # son notu sil
alice brief                                           # sabah özeti şimdi
alice brief --install 07:45 --weekdays                # her hafta içi sabahı söylesin
alice report --open                                   # haftalık bilgisayar raporu
alice report --install 20:00                          # her pazar akşamı
```

* **Sabah özeti:** hava durumu, bugün okul mu staj mı, gece çalışan görevlerin sonuçları, gece olan uyarılar ve dünden kalan notlar. `config.toml` içinde `[brief]` bölümüne şehrini ve programını yaz: `city = "Istanbul"`, `days = { pazartesi = "okul", salı = "staj" }`.
* **Pano:** hızlı barda Ctrl+Alt+C.
* **Müzik ve ses:** "Alice, sonraki şarkı", "sesi yüzde 30 yap", "müziği 20 dakika sonra durdur", "bilgisayarı bir saat sonra kapat" ("kapatmayı iptal et" ile geri alınır). Kapatma onay ister. Windows'ta tam ses seviyesi için `pip install pycaw` önerilir, kurulu değilse ses tuşlarıyla yaklaşık ayarlanır.

## Eklentiler

> English: [guide/plugins.md](guide/plugins.md)

Yeni yetenek eklemek için çekirdek koda dokunmak gerekmiyor: `~/.alice/plugins/` altına bir Python dosyası koy.

```powershell
alice plugins new spotify     # şablon: ~/.alice/plugins/spotify.py
alice plugins                 # yüklü eklentiler ve hatalar
```

Eklenti araçları kendi grubunda durur, mesajdaki anahtar kelimelerle ya da `load_tools` ile açılır; sesli konuşmada baştan açık olabilir. Ayrıntı ve örnek: [docs/PLUGINS.md](PLUGINS.md).

## İzin modları ve güvenlik

> English: [guide/permissions.md](guide/permissions.md)

* **plan:** sadece okur ve araştırır; dosya değiştiren, komut çalıştıran ya da ekrana dokunan her şey reddedilir, ALICE plan yazıp onayını bekler
* **ask:** okuma dışındaki her şey onay ister
* **auto** (varsayılan): dosya düzenleme, komut çalıştırma, fare/klavye serbest; `rm -r`, `Remove-Item -Recurse`, format, registry, shutdown, `git push --force`, `curl | sh` gibi tehlikeli kalıplar ve `C:\Windows`, `Program Files` gibi sistem klasörlerine yazma onay ister
* **yolo:** hiçbir şey sormaz

**Başkasına giden mesajlar her modda (yolo hariç) sorulur.** Discord'a mesaj, WhatsApp'tan yazı, Instagram DM, Gmail'den e-posta gibi eylemler ayrı bir risk sınıfında (`send`): dosya düzenlemenin tersine gönderilen mesaj geri alınamıyor, bu yüzden `auto` modda da onay istiyor, `plan` modda hiç yapılmıyor, arka plan görevlerinde (kullanıcı başında değilken) reddediliyor. Onay kartı "Bu mesaj başkasına gidecek" diyor. Spotify'da çal/duraklat gibi kendi cihazını kontrol eden eylemler bu sınıfta değil. Bağlantı tanımında `sends = true`, uygulama tarifinde `sends = ["akış"]` ile işaretleniyor; topluca kapatmak için `[agent] confirm_outward = false`.

**Senin adına gönderilen her şeyin kaydı tutuluyor.** Başkasına giden her eylem `~/.alice/actions.jsonl`'a yazılıyor: gönderilen, senin reddettiğin, plan modunda engellenen ve başarısız olan, mesajın kendisiyle birlikte. `alice log` terminalde, uygulamada **Ayarlar → Sistem → Etkinlik → Gönderilenler** gösteriyor; sohbette "bugün kime ne yazdın?" diye sorabiliyorsun. Kayıt bilgisayarından çıkmıyor.

Terminaldeki onay sorusunda `y` evet, `n` hayır; `a` dersen o araca oturum boyunca, `p` dersen bu projede kalıcı olarak izin veriyorsun (`.alice/permissions.toml`'a kaydedilir; tehlikeli kalıplar hariç). Uygulamadaki onay kartında da "Bu projede hep izin ver" var; eklenen kurallar **Ayarlar → ALICE → İzinler ve güvenlik → İzin kuralları**'nda görünür.

Varsayılanı `auto` yaptım çünkü tam erişim istedin ama bir free modelin yanlış anlayıp yanlış klasörü silmesi geri alınamıyor; `auto` normal işte neredeyse hiç soru sormuyor. Tamamen sorusuz istiyorsan `--yolo` ya da config'te `permission_mode = "yolo"`. Uygulamada her sohbetin kendi modu var: bir sohbette (bilgisayarda, telefonda ya da `/mode` ile) seçtiğin mod yalnız o sohbeti değiştiriyor, sohbetin dosyasında saklanıyor, yeniden başlatma ya da güncellemeden sonra da kalıyor ve iki cihazda aynı görünüyor. Sohbetin görevleri onun modunu izliyor. Yeni sohbetler **Ayarlar → ALICE → İzinler ve güvenlik → Varsayılan izin modu** ile başlıyor (`[agent]` altında `default_permission_mode`, yalnız bu bilgisayarda; boşsa eski `app_permission_mode`, o da boşsa `permission_mode`). Model de aynı: **Ayarlar → ALICE → Modeller → Varsayılan model** yeni sohbetlerin modeli (`default_model`; boşsa eski `pinned_brain`), bir sohbette seçtiğin model o sohbette kalıyor. Plan modu saklanmıyor; yeniden başlayınca ondan önceki moddasın.

**Acil durdurma:** çalışırken `Ctrl+C` mevcut işi keser. Fareyi ekranın **sol üst köşesine** götürmek fare/klavye kontrolünü anında durdurur (pyautogui failsafe).

## Config

> English: [guide/config.md](guide/config.md) (bu bölüm, görsel desteği, bilinen sınırlar ve geliştirme).

`~/.alice/config.toml` (Windows'ta `%USERPROFILE%\.alice\config.toml`). Bütün ALICE dosyaları (config, `.env`, oturumlar, hafıza, projeler) bu klasörde; başka bir yer istersen `ALICE_HOME` ortam değişkenini ayarla. `alice init` eksik olan `config.toml`, `.env` ve `personality.md` dosyalarını oluşturur (var olanlara dokunmaz), `alice init --force` onları varsayılanla yeniden yazar. Terminalden tek bir ayarı okumak ya da değiştirmek için `alice config list | get | set`. Önemli kısımlar:

```toml
[agent]
permission_mode = "auto"
compact_at_tokens = "auto"   # "auto": modelin bağlam penceresinin %60'ında özetlenir (en fazla compact_max_tokens); sayı yazılırsa o
keep_images = 2             # geçmişte tutulan ekran görüntüsü sayısı
browser_headless = false

[roles]
# "auto": anahtarı olan sağlayıcılardaki ücretsiz modeller ölçülüp sıralanır (alice models)
brain = ["auto", "ollama:qwen3:8b"]
voice = ["auto", "ollama:qwen3:8b"]
fast  = ["auto", "ollama:qwen3:8b"]
vision = ["auto", "gemini:gemini-flash-lite-latest"]

[thinking]
default = "low"             # düşünme off | auto | on, efor low | medium | high | xhigh | max; "on+high" gibi birleşir
fast = "off"                # rol başına da yazılır; "default" modele bırakır

[decider]
chain = ["jev", "jev-openrouter", "llm:fast"]
min_confidence = 0.55       # altındaki reflex kararları brain'e devredilir

[models."groq:openai/gpt-oss-20b"]
extra = { reasoning_effort = "low" }   # isteğe eklenen ek parametreler
```

Yeni bir OpenAI uyumlu sağlayıcı eklemek için `[providers.isim]` altına `base_url`, `api_key_env`, `vision_models`, `max_input_tokens` yazman yeterli; uygulamadan eklemek için bkz. [API anahtarları](#api-anahtarları).

Proje klasöründe `ALICE.md`, `CLAUDE.md` ya da `AGENTS.md` varsa (hangileri varsa hepsi) o projeye özel talimat olarak okunur. `~/.alice/ALICE.md` ve `~/.alice/instructions.md` her oturumda, kişilik `~/.alice/personality.md`'den okunur. `memory` aracının notları hafıza kasasında, `~/.alice/kasa` altında durur (bkz. [Hafıza, projeler ve takip](#hafıza-projeler-ve-takip)).

## Görsel desteği nasıl çalışıyor

Ekran görüntüsü alındığında, o an kullanılacak brain modeli görsel destekliyorsa görüntü direkt ona gidiyor. Desteklemiyorsa görüntü `vision` rolündeki modele "bu ekranda ne var, butonlar nerede" diye açıklatılıyor ve brain metni görüyor. Böylece görsel desteği olmayan güçlü kodlama modelleri de ekranla çalışabiliyor. Eski ekran görüntüleri context'ten otomatik atılıyor.

## Bilinen sınırlar

* Oyunlar (DCS, War Thunder) UI Automation'a görünmez; orada `computer` aracıyla ekran görüntüsü ve tuş basma kullanılıyor, bu da reflex kadar hızlı değil.
* Ücretsiz modeller tool calling'de Claude/GPT seviyesinde değil. Router hatalı JSON'u modele geri bildiriyor, çoğunlukla ikinci denemede düzeliyor, ama uzun ve karmaşık işler güçlü modellerde daha iyi gidiyor.
* Jev'in API'si erken erişimde; alan adları değişirse `alice/decider.py` içindeki `JevEngine._parse` toleranslı ama güncelleme gerekebilir. Jev hata verirse otomatik olarak LLM yedeğine geçiliyor.
* Kimliğiyle UI öğeleri Windows'ta UI Automation, Linux'ta AT-SPI, macOS'ta Accessibility API ile okunuyor (macOS'ta ALICE'i çalıştıran uygulamaya Sistem Ayarları → Gizlilik ve Güvenlik → Erişilebilirlik izni gerekir). Platform tablosu: [README](../README.md#platform-support).

## Geliştirme

```bash
pip install -e ".[dev]"
ruff check alice tests evals examples
pyright                       # isteğe bağlı tip denetimi, CI'daki gibi (pip install "pyright==1.1.414")
python -m pytest -q -n auto
```

Testler sahte sağlayıcılarla router geçişlerini, ajan döngüsünü (araç çağırma, izin reddi, görsel yönlendirme, context özetleme, kesinti onarımı, alt ajan), Jev istek/cevap formatını ve reflex döngüsünü kapsıyor. CI bunları Ubuntu, Windows ve macOS'ta çalıştırıyor. Katkı için: [CONTRIBUTING.md](../CONTRIBUTING.md).

## Kaynaklar

* [OpenRouter: Free LLM API in 2026](https://openrouter.ai/blog/tutorials/free-llm-apis-compared/)
* [Free LLM API Tiers (2026): Limits Verified Daily](https://gravity.fast/data/free-llm-api-tiers/)
* [Groq Free Tier 2026: 1,000 Requests a Day, Llama Is Gone](https://klymentiev.com/blog/groq-pricing)
* [Gemini API Free Tier 2026](https://pecollective.com/tools/gemini-free-tier-guide/)
* [NVIDIA NIM free tier limits](https://news.creeta.com/en/nvidia-nim-free-tier-limits-2026/)
* [Best Free OpenRouter Models for Programming (2026)](https://aireiter.com/blog/best-free-openrouter-models-for-programming-2026)
* [TypeSafe Jev quickstart](https://docs.typesafe.ai/introduction/quickstart)
* [How to build with System One](https://docs.typesafe.ai/concepts/how-to-build-with-system-one)
* [Jev pricing](https://www.mindstudio.ai/blog/jev-pricing-cost-per-token)
* [Cua: Jev, System One models, and the future of computer use](https://x.com/trycua/status/2101437979180904640)
* [Jev Ultrafast web agent architecture](https://dev.to/terminalchai/jev-ultrafast-the-sub-10-second-web-agent-architecture-1728)

## License

ALICE is licensed under the [GNU Affero General Public License v3.0](../LICENSE). Contributions are accepted under
the [Contributor License Agreement](../CLA.md); see [CONTRIBUTING.md](../CONTRIBUTING.md) for how to contribute.
