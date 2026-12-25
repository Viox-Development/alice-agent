# Bağlantılar

[English](../connections.md) · Türkçe

Bir servisi bağla, ALICE her sohbette kullansın: "cuma günü ne var?", "spor listemi çal", "Steam'de kim açık?". Hepsi
Ayarlar → Bağlantılar → **Servisler** sayfasında.

| Servis | Ne yapabilir | Ne gerekir |
|---|---|---|
| **Google Takvim** | etkinlikleri görür, arar, ekler, siler | [Google](#google) |
| **Google Drive, Dokümanlar, E-Tablolar** | dosya bulur, okur, belge ve tablo yazar | [Google](#google) |
| **Gmail** | arar, okur, taslak yazar, gönderir, arşivler; birkaç hesap | [Google](#google) |
| **Spotify** | çalar, durdurur, arar, ses, listeler | [Spotify geliştirici sayfasından](https://developer.spotify.com/dashboard) istemci kimliği |
| **Steam** | kütüphane, oynama süresi, arkadaşlar, haberler | [API anahtarı](https://steamcommunity.com/dev/apikey) |
| **YouTube** | arama, sayılar, yorumlar | [Google Cloud'dan](https://console.cloud.google.com/apis/credentials) API anahtarı |
| **Discord** | kanalları okur, mesaj gönderir | sunucuna eklediğin [bir bot](https://discord.com/developers/applications) |
| **GitHub** | depolar, pull request'ler, kontroller | [GitHub girişin](coding.md#git-ve-github) |

**Bağlan** düğmesine bas ya da anahtarı yapıştırıp kaydet. Eksik olanı ALICE söyler.

Terminalde `alice connect` hepsini listeler, `alice connect spotify` giriş yapar, `alice connect spotify --logout` çıkar.

## Google

Servisler sayfasında Google'ın altında **Bağlan** görüyorsan bas, hesabını seç, bu kadar. ALICE o zaman kendi Google
istemcisiyle giriş yapar. Tokenların bilgisayarında kalır; ALICE'in sunucusu yalnız giriş yaparken ve giriş yenilenirken
istemcinin anahtarını ekler, hiçbir şey saklamaz. Orada henüz olmayan Google servisleri, tarayıcıdaki ALICE ve bulut
sohbetleri için aşağıdaki gibi kendi istemcin gerekir.

Google böyle bir istemciyi bir kereliğine oluşturmanı ister. Ücretsiz, on dakika kadar sürer, ALICE adım adım götürür:
Servisler sayfasında **Google** bölümünü aç ya da şunu çalıştır:

```bash
alice setup google
```

Her sayfayı açar, orada nereye basacağını söyler. Yarıda bırakırsan yeniden başlat, yapılanlar kalır.

**Publish app** adımını atlama: uygulama "Testing" durumundayken Google her girişi 7 gün sonra bitirir. Google'ın onayına
gerek yok, uygulamayı yalnız sen kullanıyorsun. Giriş sayfası bu yüzden "Google hasn't verified this app" diyebilir:
Advanced'e, sonra **Go to ALICE**'e bas. Daha önce kurduysan ve her hafta yeniden giriş yapıyorsan
[Audience](https://console.cloud.google.com/auth/audience) sayfasını aç, **Publish app** düğmesine bas ve her hesabı bir kez
daha bağla. Düğme griyse önce [Branding](https://console.cloud.google.com/auth/branding) sayfasına ana sayfayı
(`https://alicelabs.app`), gizlilik politikasını (`https://alicelabs.app/privacy`) ve authorized domain olarak
`alicelabs.app` yaz, logo yükleme.

ALICE Gmail'e, Takvim'e, Drive'a, Docs'a ve Sheets'e Google'ın yapay zeka ajanları için açtığı kendi sunucularından ulaşır;
Google 1 Şubat 2027'den itibaren bunu istiyor. Kurulumu adımlarda bunlar yokken yaptıysan
[Clients](https://console.cloud.google.com/auth/clients) sayfasında istemcini aç, **Use this client for an AI-powered agent**
kutusunu işaretle, Servisler sayfasından Google'ın sunucularını aç ve her hesabı bir kez daha bağla. O zamana kadar eski yolu
kullanır, o yol o gün kapanır. Mail gitmeden ya da dosya paylaşılmadan önce Google kendisi de sorabilir; ALICE sorusunu sana
gösterir, senin yerine asla cevaplamaz.

Sonra Takvim'i ve Drive'ı bağla, her posta kutusu için **Gmail hesabı ekle** düğmesine bas. Terminalde:

```bash
alice connect gmail --account personal
alice connect gmail --account school
```

ALICE maili göndermeden önce sana gösterir. Önemli bir mail gelince söyler; hangisinin önemli sayılacağını
`[gmail] notify_query` belirler, Gmail araması gibi yazılır.

**Bulut sohbetlerinde.** [ALICE hesabın](phone.md) varsa Ayarlar → Bağlantılar → **Bulut ve telefon** sayfasında her Gmail
hesabının, takvimin ve Drive'ın bir anahtarı vardır. Sen açana kadar hepsi kapalıdır, **Evet, hepsi** dedikten sonra da.
Açık olanın anahtarı sunucuda durur: bilgisayarın kapalıyken de bulut sohbeti onu okur ve içinde değişiklik yapar ama
mail göndermez, taslak bırakır. Kapatırsan ya da bilgisayarda bağlantıyı kesersen, bilgisayar çevrimiçiyken bir dakika kadar
sonra sunucudan silinir. Sunucunun erişimini hemen bitirmek için
[Google hesabından](https://myaccount.google.com/connections) ALICE'in erişimini kaldır; o zaman bilgisayarında da yeniden
giriş yaparsın. Spotify ve kendi yazdığın bağlantılar bilgisayarda kalır.

## Bağlantısı olmayan siteler

WhatsApp, Instagram ve TikTok kişisel hesaplar için bir şey sunmuyor. ALICE onları senin gibi tarayıcıdan kullanır:
[Uygulamalar](apps.md).

## Kendi servisin

Çoğu web servisi kod yazmadan, kısa bir metin dosyasıyla eklenir. Servisler sayfasındaki **Servis ekle** bir tane
başlatır; biçimini [Connect a service](../../CONNECT.md) (İngilizce) anlatır.

## Girişler nerede

Anahtarlar `~/.alice/.env`, girişler `~/.alice/connect.json` dosyasında, yalnız sen okuyabilirsin. ALICE'in bir serviste
okuduğu [dış içerik](permissions.md#okuduğu-şey-emir-değil) sayılır, gönderdiği mesajlar hep onayını ister.
