# Projeler

[English](../projects.md) · Türkçe

Proje, tek sohbete sığmayan işler için: arka yüzü ve ön yüzü olan bir uygulama, bütün kodu gezen bir değişiklik,
sıfırdan bir web sitesi. ALICE yönetir, birkaç ajan aynı anda çalışır, her parça sayılmadan önce incelenir.

Bir sohbetin birkaç katı token harcar. Sıradan bir iş için sohbette istemen yeter.

## Başlat

Sohbette "bunu proje olarak yap" de ya da soldaki sohbet listesinin üstündeki **+** (Yeni proje) düğmesine bas. Sonra:

1. **Hedefi** yaz. Yeni özellik, hata, inceleme, yeniden düzenleme ve test için şablonlar var.
2. **Alice planlasın** ya da her ajanın işini, modelini ve klasörünü kendin yazmak için **Ajanları ben
   belirleyeyim**.
3. Ayarlardan klasörü ve **kontrol komutunu** seç, örneğin `npm test`. **Sonuç PR olsun** dersen her şey ayrı bir dalda
   olur ve bir pull request ile biter; senin kopyan olduğu gibi kalır.

## Sonra ne olur

1. **Plan.** ALICE kodu okur, işi birbirine karışmayan parçalara böler, planı [kurula](council.md) gösterir.
2. **Çalışma.** Aynı anda en çok beş ajan çalışır (`[agent] team_max_parallel`), öbürleri sırasını bekler. Birbirlerine
   ve ALICE'e soru sorabilirler. Yalnız senin bileceğin soru kart olarak gelir.
3. **İnceleme.** Biten her parça denenir ve değerlendirilir. Ya onaylanır ya da ne düzelteceğiyle geri döner.
4. **Son.** Bütün bir kez daha denetlenir, sana özet yazılır.

Takılan ajan başka bir modelle yeniden başlatılır. Pencereyi kapatabilirsin, proje sürer; yeniden başlatınca **Sürdür**
ile devam ettirirsin.

## Proje sayfası

* **Solda:** ne yaptıklarına göre gruplanmış ajanlar, aralarındaki konuşma, akış ve kurul.
* **Ajanın sayfası:** konuşması canlı olarak, **Değişiklikler** ve bitince **Onayla** ya da **Düzeltme iste**. Ona
  yazabilir, durdurabilir, yaptığını geri alabilirsin.
* **Önizleme:** iş bir web sitesiyse sitenin kendisi, masaüstü ve telefon görünümüyle.
* Üstte ilerleme ve o ana kadar harcanan token.

İnceleyenler ne derse desin senin onayın geçerli olur.

## Web siteleri ve tasarım

İnsanların bakacağı her işte bir ajan önce konudaki iyi siteleri inceler ve `DESIGN.md` yazar: kime sesleniyor, yazı
tipi, renkler, nelerden kaçınılacak. Öbürleri buna uyar. Biten sayfalara masaüstü ve telefon görüntüleriyle bakılır,
siteyi makine yapımı gösteren kalıplar aranır.

## Haber alma

Proje bir şey sorunca, bitince ya da takılınca masaüstü bildirimi gelir; `[agent] team_notify = false` kapatır.
[Telefon uygulaması](phone.md) projeleri de gösterir. Uygulama yoksa bildirimleri [ntfy](https://ntfy.sh) getirebilir:
`[notify] ntfy` içine kimsenin tahmin edemeyeceği bir konu adı yaz.

## Ajanlar ne yapabilir

Dosya okur, yazar, komut çalıştırır, web'i kullanırlar. Ekranını kullanamazlar, dosya araçları verilen klasörün dışına yazamaz.
Onay isterken projenin ve ajanın adı yazar. Sana ne sıklıkta soracakları [İzinler](permissions.md) sayfasında.
