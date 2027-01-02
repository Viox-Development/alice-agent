# Sorun giderme

[English](../troubleshooting.md) · Türkçe

Önce bunu çalıştır. Çoğu sorunu bulur ve ne yapacağını söyler:

```bash
alice doctor
```

Aynı liste uygulamada da var: Ayarlar → Sistem → **Sağlık**, sorunlar en üstte.

## ALICE cevap vermiyor

* **"Model yok" diyor ya da bütün modeller hata veriyor.** En az bir çalışan anahtar ya da giriş gerekir:
  [Model bağla](keys.md).
* **Limit mesajıyla duruyor.** O sağlayıcının ücretsiz payı bitmiş. Söylediği saati bekle ya da ikinci bir sağlayıcı
  ekle.
* **Elle seçtiğin model sohbeti durduruyor.** Elle seçilen model tek başına kullanılır. Model menüsünden **Otomatik**
  seç ya da başka modelle devam etsin istersen `[agent] pinned_fallback = true` yaz.
* **Gemini "Set up billing" diyor.** Google'ın bugünkü ücretsiz pay bitti deme şekli bu.

## Tıklamıyor, yazmıyor

```bash
alice doctor --computer-use
```

* **Bilgisayar kontrolü** özelliği kurulu olmalı: Ayarlar → Sistem → Çekirdek → **Özellikleri yönet**.
* Ayarlar → ALICE → Bilgisayar kontrolü → **ALICE fareyi ve klavyeyi kullanabilsin** açık olmalı.
* Windows'ta yönetici olarak çalışan programlar onu duymaz, kendisi de öyle çalışmıyorsa.
* macOS ve Linux'ta [izinlere ve paketlere](platforms.md) bak.

## "Hey Alice" deyince bir şey olmuyor

1. `alice voice status` neyin eksik olduğunu gösterir.
2. Arka plan çekirdeği çalışmalı: Ayarlar → Sistem → Çekirdek.
3. Ayarlar → ALICE → Ses sayfasında **Mikrofon testi** var. Bir şey duymuyorsa sisteminin ses ayarından doğru mikrofonu
   seç.
4. ALICE Live'ın mikrofonu açıkken ya da bir arama sürerken yalnız o dinler.
5. Sesli sohbette ya da oyunda cümle "Alice" ile başlamalı.

Ses izi kaydettikten sonra seni tanımıyorsa sessiz bir anda yeniden kaydet ya da `[voice] speaker_threshold` değerini
biraz düşür.

## Telefon bağlanmıyor

* Telefon ve bilgisayar aynı Wi-Fi'da, ALICE de açık olmalı.
* Windows bir kez ALICE ağı kullansın mı diye sorar. Özel ağlara izin ver.
* **Yeni anahtar** dediysen kodu yeniden okut.
* Evden uzakta [ALICE hesabı ya da aktarma sunucusu](phone.md#evden-uzakta) gerekir.

## Kısayol çalışmıyor

Başka bir program almış olabilir. Ayarlar → ALICE → Kısayollar sayfasından, ALICE Live için Ayarlar → ALICE →
Bilgisayar kontrolü sayfasından başka bir tuş seç, sonra çekirdeği yeniden başlat.

## Ayarı değiştirdim, bir şey olmadı

Ses, ekran katmanı, hızlı çubuk, akış ve kısayollar ayarlarını çekirdek başlarken okur. Ayarlar → Sistem → Çekirdek
sayfasından yeniden başlat.

## Pencere açılmıyor

* Terminalde `alice app` nedenini gösterir.
* `alice app --standalone` uygulamayı çekirdek olmadan açar.
* `alice app --window none` adresi yazar, aynı bilgisayardaki herhangi bir tarayıcıda açabilirsin.

## ALICE bir dosyanın bozuk olduğunu söylüyor

Elektrik kesilince ya da disk dolunca ALICE'in senin için tuttuğu bir dosya bozulabilir: zamanlanmış görevler, kurallar,
uyandırmalar, izlemeler, notlar, sohbet adları ve sabitlemeler, uygulama notları, akışlar, diz tahtası notları ya da bir
sohbette Geri al için gerekenler. O zaman ALICE:

- önce dosyayı kopyalar. Kopya `~/.alice` içinde, asıl dosyanın yanında durur, örneğin `tasks.damaged-20270102-093000.json`.
  Bu kopyayı hiç silmez;
- hâlâ okunabilen kayıtlarla devam eder, hiç yoksa yeni bir liste başlatır;
- hangi dosya olduğunu ve kopyanın yerini bir kez söyler. Kopya durduğu sürece Ayarlar → Otomasyonlar → **Kurallar ve
  görevler** ile `alice doctor` da gösterir.

Listeye bak, eksik olanı yeniden ekle. Kopyaya ihtiyacın kalmayınca silebilirsin.

Sohbetler de aynı şekilde korunur. Sohbet, bozulan yerden önceki mesajlarla devam eder. İçinde bunu ve kopyanın yerini
söyleyen bir satır çıkar (`~/.alice` içinde `sessions/….json.damaged-…`). İzin modu da kaybolduysa sen bir mod seçene
kadar ALICE orada bir şey yapmadan önce sorar. Sohbeti silersen ya da boşaltırsan kopyaları da
silinir.

İki dosya bir şeyi korur. Bunlardan biri bozulursa eksik olan "hayır" sayılır:

- **ALICE'in yazdığı araçların sınırları** (`selftools.json`): Sınırları kaybolan araç her kullanımdan önce sorar. Kapatılmış
  olan da sorarak geri gelir. Yeniden sınır vermek için ALICE'e aracı kaldırtıp yeniden yazdır.
- **Buluta neyin gidebileceği** (`sync/logins-prefs.json`): Adıyla açılmamış hiçbir anahtar oraya gitmez, orada olan olduğu gibi
  kalır, yeni bir giriş yalnızca kendi cihazlarında kalır. Ayarlar → Bağlantılar → **Bulut ve telefon** sayfasında yeniden
  seç.

Sildiğin bir not ya da sohbet, bozuk kopyalardan da silinir.

Dosya yalnızca o anda açılamıyorsa, örneğin başka bir program tutuyorsa, ALICE hiçbir şeyi değiştirmez ve yeniden dener.

## Günlükler

`~/.alice` klasöründe, bilgisayarında kalırlar.

| Dosya | İçinde ne var |
|---|---|
| `core.log` | arka plan çekirdeği |
| `app.log` | uygulama penceresi |
| `voice.log` | "Hey Alice" ne duydu, ne yaptı |
| `logs/providers.log` | modellere giden istekler ve hataları |
| `logs/voice-timing.log` | bir isteğin her adımı ne kadar sürdü; sözlerin yok |

## Hata bildir

Bir [issue](https://github.com/Viox-Development/alice-agent/issues/new/choose) aç ve `alice doctor --json` çıktısını
yapıştır. İçinde anahtar olmaz. Bir günlüğü paylaşmadan önce içine bak: `voice.log` söylediklerini tutar.
