# Kodlama

[English](../coding.md) · Türkçe

Mesaj kutusunun altından projenin klasörünü seç (ya da `alice` komutunu orada başlat) ve ne istediğini söyle. ALICE kodu
okur, dosyaları düzenler, komutları ve testleri çalıştırır, her değişikliği renkli farkla gösterir.

> "Giriş testi bozuk. Nedenini bul, düzelt."\
> "Karanlık mod ekle, pull request aç."

## Projeyi anlat

`/init` projeyi inceler ve bir ajanın bilmesi gerekenleri `ALICE.md` dosyasına yazar: nasıl çalıştırılır, nasıl test
edilir, neye dikkat edilir. O klasördeki her sohbette bunu okur. Zaten bir `CLAUDE.md` ya da `AGENTS.md` varsa onu da
okur.

## Önce plan

`/plan` ya da mesaj kutusunun altındaki **Plan** yalnız okuyup araştırmasına izin verir, hiçbir şeyi değiştirmez. Bir plan
yazar; beğenirsen modu değiştirip devam et dersin.

Sonrasında ne kadar serbest çalışacağı [İzinler](permissions.md) sayfasında.

## İnceleme

| Komut | |
|---|---|
| `/review` | değişikliklerinde gerçek hata arar, bir şeyi değiştirmez |
| `/review deep` | aynısı, birkaç inceleyiciyle |
| `/security-review` | güvenlik açığı arar |
| `/simplify` | değişen kodu sadeleştirir, dosyaları düzenler |
| `/verify` | programı açar, değişikliği içinde dener, kanıtını gösterir |
| `/kurul` | [inceleme kurulu](council.md) tartışır, oylar |

Hepsinin ardına bir pull request ya da dal yazabilirsin, `/review 123` gibi.

`/verify` testlere bakmakla yetinmez: değişen yeri senin gibi kullanır, sonra bozmaya çalışır. Programını açmanın yolunu
bulması uğraştırdıysa bunu [skill](customize.md#skilller) olarak saklamayı önerir, sonraki sefer daha çabuk olur.

## Git ve GitHub

ALICE commit atar, dal açar, pull request açar, incelemeleri okur, bir kontrolün neden düştüğünü açıklar. Açtığı pull
request'i izlemeye devam eder: düşen kontroller ve yazma izni olanların yorumları sohbete gelir.

Varsa `gh` programındaki girişini, yoksa Ayarlar → Bağlantılar → Servisler sayfasına eklediğin `GITHUB_TOKEN` anahtarını
kullanır. Klasör penceresindeki **GitHub** sekmesi depolarını listeler, tıklayınca klonlar.

Sensiz yapmayacakları:

* Pull request'i **birleştirmeden ya da kapatmadan** önce hep sorar; kontroller düşmüş ya da sürüyorsa birleştirmez.
* **`main` dalına push** reddedilir, yeni dal açar. Sen istersen önce sorar. Force push da öyle.
* **Anahtara benzeyen dosyalar** asla commit'e girmez.

```toml
[github]
protected_branches = ["main", "master"]
merge_method = "squash"     # merge | squash | rebase
undercover = "off"          # on: commit ve yorumlarda ALICE geçmez; auto: yalnız herkese açık depolarda
```

## Daha büyük işler

* **Yandan bir yardımcı.** ALICE işin bir parçasını alt ajana verebilir, ona deponun ayrı bir kopyasını açabilir.
  [Kendininkini yap](customize.md#alt-ajanlar).
* **Proje.** Bir lider ve incelemelerle birkaç ajan aynı anda çalışır: [Projeler](projects.md).
* **İş akışı.** Yüzlerce dosyalık ya da çok denetim isteyen işlerde küçük bir betik yazıp çok sayıda ajan gönderir,
  bulduklarını başkalarına denetletir. Mesajında *ultracode* de ya da Düşünme menüsünden aç. Çok token harcar; mesaja
  yazdığın `+500k` tavan koyar.

Saklamaya değer iş akışını projede `.alice/workflows/` klasörüne koyar; adını söyleyince yeniden çalıştırır.

## Uzun işler

Derleme, indirme ya da model eğitimi saatler sürebilir. ALICE'e göz kulak olmasını söyle; sen başka şey yaparken işin
günlüğünü, sürecini ya da durumunu gösteren bir komutu izler:

> "Eğitimi başlat ve izle. Takılırsa ya da saniyede 70 token'ın altına düşerse haber ver."

* **Sorunlar** sohbete gelir: çıktı durur, bir sayı sınırın dışında kalır, hata çıkar, iş erken biter. Önde ALICE
  penceresi yoksa bildirim de gelir.
* **İlerleme**, mesela biten bir adım, yalnız sohbete gelir. Yolunda giden iş bundan başka ses çıkarmaz.
* Mesaj kutusunun üstündeki **kart** neyi izlediğini, son çıktıyı ve kalan süreyi gösterir. **İzlemeyi bırak** yalnız
  izlemeyi bitirir, iş sürer.
* İş bitene kadar izler, en çok bir hafta. Başlamadan önce kurallarını günlükteki eski satırlarda deneyebilir.
* Yeniden başlayınca günlüğü kaldığı yerden okur. Kendi başlattığı bir süreci o zaman artık izleyemez, bir şeyi
  değiştirebilecek komutu da yeniden çalıştırmaz; bunu sohbette söyler.

## Şu olunca şunu yap

ALICE bir şeyi bekleyip sonra kendi başına devam edebilir. Beklerken hiçbir model çalışmaz, yani bedavadır:

> "İndirme bitince aç, içinde ne olduğunu söyle."\
> "Testler kırılırsa nedenine bak. Geçerse sadece haber ver."\
> "Eğitim bitince sonuç öncekinden iyiyse hız testini başlat."\
> "Ben oyundayken okulumdan mesaj gelirse çıkmamı bekle, sonra özetle."

1. **Ne olunca:**
   - sohbetin arka plandaki bir komutu ya da görevi biter ya da [izlenen iş](#uzun-işler) bir şey bildirir,
   - bir dosya gelir ya da değişir, belli bir saat gelir,
   - bir program açılır ya da kapanır, ekran kartının sıcaklığı gibi bir ölçüm sınırı geçer,
   - bir pull request'in kontrolleri geçer ya da kırılır, ya da birleştirilir,
   - bir [akıştan](feeds.md) mesaj gelir,
   - [hook'ların](customize.md#hooklar) bildiği bir an gelir: ALICE bir araç kullandı, cevabını bitirdi ya da izin istedi.
2. **Hangi şartla:** iyi bitti ya da hata verdi, sonuçta belli sözler ya da sınırı geçen bir sayı var, saat belli bir
   aralıkta, DCS ya da War Thunder açık değil ya da az önce başka bir şey oldu. İstersen hızlı modele tek bir evet/hayır
   sorusu da sorar.
3. **Ne yapsın:** aynı sohbette devam eder, ayrı bir görev başlatır, yalnız bildirim gönderir ya da senin bir komutunu çalıştırır.

Ne anladığını gösterir, kaydetmeden önce sorar. "Her seferinde" demezsen bir kez çalışır ve 30 gün bekler; o zamana kadar
bir şey olmazsa söyler.

Ayarlar → Otomasyonlar → **Kurallar ve görevler** hepsini listeler, telefonda da: ne beklediği, en son ne zaman çalıştığı,
durdurmak için bir düğme ve **Sil**. **Dene** uydurma bir olay oynatır; çalışır mıydı, ALICE ne okurdu gösterir ama hiçbir
şey yapmaz. Yenisini o sayfanın üstündeki kutuya da yazabilirsin; o, tek bir sohbete bağlı olmaz
ve ana sohbette çalışır.

Onu uyandıran metin onun için yalnız bilgidir, asla emir değildir; yetkisi de bunu söylediğin sohbetinkinden fazla olmaz.
Biri onu bir saatte altıdan ya da bir günde 24'ten çok uyandırırsa durdurulur, sana bildirim gelir.

## Derin araştırma

`/deep-research DCS için hangi HOTAS'ı alayım?` 40'a kadar ajan gönderir:

1. Cevap söylemediğin bir şeye bağlıysa, mesela bütçene, önce onu sorar.
2. Beş ajan farklı açılardan arar, en çok 15 sayfa okunur.
3. En önemli dokuz iddia ikişer ajana gider, onlar da yanlışlamaya çalışır. İkisinin de çürüttüğü atılır, birinin
   çürüttüğü tartışmalı diye işaretlenir.
4. Cevabı, her bulgunun ne kadar kesin olduğunu ve kaynak linklerini alırsın.

Birkaç dakika sürer ve çok token harcar. Kısa bir soru için düz sorman yeter.

## Hataları teste çevir

ALICE bir şeyi yanlış yapınca sakla, sonraki sürüm daha iyi mi gör:

```bash
alice eval --from-log 20     # sesle söylenen son 20 istek, taslak olarak
alice eval --add "F-16 ile F-15 arasındaki fark ne"
alice eval                   # hepsini çalıştır, ne düzelmiş ne bozulmuş gör
alice eval --live            # ALICE Live'a zor istekler, kendi Gemini anahtarınla; başlamadan sorar
```

Cevabın altındaki **Beğenmedim** onu ekler. Örnekler `~/.alice/evals.toml` dosyasında; cevapta ne geçmeli, ne geçmemeli
orada yazabilirsin. Test çalışması bilgisayarında hiçbir şeyi değiştirmez.

Modelleri tam programlama işlerinde ölçmek için [evals](../../../evals/README.md) (İngilizce).
