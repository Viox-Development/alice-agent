# İnceleme kurulu

[English](../council.md) · Türkçe

Tek görüş yerine birbirleriyle tartışan birkaç görüş alırsın. Kurul bir fikre, karara, dosyaya, pull request'e ya da
biten işe bakar ve oylar.

Sohbette: `/kurul PostgreSQL'e geçelim mi?` (ya da "kurula sor" de). [Projede](projects.md) kendiliğinden toplanır.

## Kimler var

| | |
|---|---|
| **Eleştirmen** | hata, eksik ve risk arar, kanıt göstermek zorunda |
| **Savunucu** | iyi olanı gösterir, abartılanı çürütür |
| **Kontrolcü** | iddiaları dener: dosyayı okur, testi çalıştırır, her birini doğrulandı, çürütüldü ya da belirsiz diye işaretler |
| **Uzmanlar** | güvenlik, hız ya da kullanıcı gözü; yalnız konu gerektirirse |

## Nasıl karar verir

Önce herkes tek başına inceler. Sonra kontrolcü bulguları sınar, kimse fikrini değiştirmeyene kadar tartışırlar. Herkes
onay, şartlı onay ya da ret oyu verir.

* Çürütülen itiraz sayılmaz.
* Uzmanın oyu kendi konusunda iki, **seninki üç sayılır.**
* Doğrulanmış kritik bir bulgu, oylar ne derse desin işi durdurur.

%60 ve üstünde iş onaylanır, %40'ın altında düzeltme listesiyle geri döner. Arada kalırsa ALICE karar verir, önemliyse
sana sorar.

Küçük konuya iki inceleyici ve bir tur yeter. Güvenlik, veri ya da ödeme gibi kritik konularda hepsi gelir, üç tur olur.

## Kendi kuralların

Projeye her zaman geçerli olanları yazdığın bir `REVIEW.md` koy, örneğin "her açık fonksiyonun testi olsun". Kurul buna
uyar.

Projenin kontrol komutu varsa her incelemeden önce çalışır, sonucu kanıt sayılır.

## Projelerde

Plana, biten her parçaya ve bütüne bakar. Plan en çok bir kez düzeltilir, parça en çok iki kez geri döner; sonra ALICE
karar verir. Web sitelerinde inceleyenler sayfaların görüntülerine de bakar (`[agent] team_screenshots = false` kapatır).
Her bulguyu, oyu ve tartışmayı **Kurul** sekmesinde görür, kendin de oy verebilirsin.

Projeyi başlatırken kurulu kapatabilirsin.
