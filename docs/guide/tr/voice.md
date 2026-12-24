# Ses

[English](../voice.md) · Türkçe

ALICE ile odanın neresinden olursa konuş. Arkada dinler, sesli cevap verir, istediğini yapar.

## Aç

1. **Ses** özelliğini kur: Ayarlar → Sistem → Çekirdek → **Özellikleri yönet**.
2. Ayarlar → ALICE → Ses → **"Hey Alice" ile konuş** düğmesini aç.
3. Aynı sayfadaki **Mikrofon testi** ile dene.

Terminalde `alice voice on` aynı işi yapar, `alice voice status` neyin hazır olduğunu gösterir.

## Konuş

* **"Hey Alice" de** ve ne istediğini söyle, tek nefeste ya da ara vererek.
* **Ya da Scroll Lock tuşuna basılı tut** ve konuş. Başka bir tuş seçebilirsin. Mac'te Scroll Lock yok, orada önce bir tuş seç.
* Cevabından sonra birkaç saniye "Hey Alice" demeden **devam et**.
* İstediğin an **sözünü kes**. Susar ve dinler.

Onayın gerekirse sesli sorar, "evet" demeni bekler.

Uygulamanın dilinde konuşur. Yalnız konuşma dilini değiştirmek için `[voice] language` değerini `"en"` ya da `"tr"` yap.

### Sustur

Tek başına ya da adıyla "dur", "sus", "yeter", "tamam teşekkürler" de. Konuşmayı keser, sohbet biter. Yaptığı iş sürer;
onu da durdurmak için iki kez Esc'e bas.

"Müziğin sesini kıs" bir istektir, susturma sayılmaz.

## Sesini tanısın

Normalde onu herkes uyandırabilir. **Ses izi** varsa yalnız sana cevap verir:

Ayarlar → ALICE → Ses → **Sesimi tanıt**. Altı cümle okursun, bir dakika sürer. İz bilgisayarında kalır, aynı sayfadan
silebilirsin.

Sesli sohbette (Discord, Zoom, Teams, WhatsApp) ya da oyunda cümle "Alice" ile başlamalı ki ondan söz edince uyanmasın.
`[voice] social_mode = "ptt"` yaparsan orada yalnız tuş çalışır.

## Sesini seç

Ayarlar → ALICE → Ses → **Sesler** altında **Dinle** her birini çalar, **Seç** dediğin kalır. Gemini anahtarı ister.

Terminalden yan yana dinleyebilir ya da bir örnekten ses yaptırabilirsin:

| Komut | |
|---|---|
| `alice voice audition` | sesleri yan yana dinle |
| `alice voice use gemini:Aoede` | birini al |
| `alice voice install-local` | kendi bilgisayarında üretilen bir ses |
| `alice voice say "Günaydın"` | dene |

`ELEVENLABS_API_KEY` ve `[voice] tts_eleven` içinde bir ses varsa önce onu kullanır. Hiç anahtar yoksa ücretsiz bir
Microsoft sesiyle konuşur.

## İki konuşma yolu

**Canlı** (varsayılan) gerçek bir konuşma: sesin doğrudan bir ses modeline gider, o da kendi sesiyle cevap verir.

**Klasik** söylediğini yazıya döker, bir modele sorar, cevabı okur. Canlı yoksa ALICE buna kendisi geçer. Hep bunu
kullansın istersen: `[voice] mode = "classic"`.

Canlı iki servisten birini kullanır, `[voice] live_backend` seçer:

| | Ne ister | |
|---|---|---|
| `"chatgpt"` | [ChatGPT aboneliğiyle giriş](keys.md#abonelikler) | en doğal duyulan |
| `"gemini"` | Gemini anahtarı, ücretsizi yeter | |
| `"auto"` | ikisinden biri | önce ChatGPT, sonra Gemini |

Ses modeli hızlıdır ama az bilir. Düşünmek isteyen sorularda, araştırmada ve işlerde ALICE'in ana modeline sorar, cevabı
sana söyler.

Seni duyan **ve** ekranda çalışan tek model [ALICE Live](live.md#tek-canlı-model) sayfasında.

## Yanlış duyarsa

Yanlış yazdığı adları Ses sayfasındaki **Doğru yazılacak adlar** kutusuna ekle.

Ses tanıma anahtar varsa Groq'u, yoksa bilgisayarındaki Whisper modelini kullanır. "Hey Alice" bilgisayarında tanınır.
İçinde adını duyamadığı kısa bir cümle için bir kez Groq'a da sorulur.

## Neyi saklar

`~/.alice/voice.log` duyulanı ve cevabı yazı olarak tutar. Sesin kendisi saklanmaz.

## Başka ayarlar

| Ayar | Varsayılan | |
|---|---|---|
| `[voice] follow_up` | `5` | "Hey Alice" demeden kaç saniye devam edebilirsin |
| `[voice] end_silence` | `0.5` | ne kadar susarsan cümlen bitmiş sayılır |
| `[voice] barge_in` | `true` | sözünü kesebilir misin |
| `[voice] volume` | `1.0` | ne kadar yüksek konuşsun |

Gerisi [ayar listesinde](../../reference/config.md#voice). Değiştirince çekirdeği yeniden başlat.

`alice voice latency` cevabın ne kadar sürdüğünü ve zamanın nereye gittiğini gösterir. Geliştiriciler için günlüğün
biçimi [VOICE-LOG](../../VOICE-LOG.md) sayfasında.
