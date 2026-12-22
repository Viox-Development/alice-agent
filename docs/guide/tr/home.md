# Ev

[English](../home.md) · Türkçe

> "Ekranı kapat"\
> "Ağda kim var?"\
> "Televizyonda Netflix'i aç"\
> "Telefonumun şarjı kaç?"

## Bilgisayar

Kilitle, ekranı kapat, uyut, hazırda beklet, yeniden başlat, güç planı ve parlaklık. Uyutmadan, bekletmeden ve yeniden
başlatmadan önce sorar.

* Harici monitörün parlaklığı için monitörün kendi menüsünde DDC/CI açık olmalı.
* Linux'ta masaüstünde ne varsa onu kullanır, `brightnessctl` ve `powerprofilesctl` gibi.
* macOS'ta parlaklık `brew install brightness` ister. Güç planı yok.

### Uyandırmak

ALICE üzerinde çalıştığı bilgisayarı uyandıramaz ama telefonundaki bir Wake-on-LAN uygulaması uyandırır. "Wake-on-LAN
için ne lazım?" diye sor; adresi ve neyin açılması gerektiğini gösterir. Evdeki başka bilgisayarları uyandırabilir.

## Wi-Fi ve ağ

Bağlantı ve gücü, çevredeki ağlar, birine bağlanmak ve ağda kimlerin olduğu.

Modeminde UPnP açıksa modelini, hızını ve internetteki adresini de okur. Bazı ZTE modemler (ZXHN H3600, H1600) bağlı
cihazlarını da listeler ve yeniden başlatılabilir: `~/.alice/.env` dosyasına `MODEM_PASSWORD=...` ekle. Parola hiçbir
modele gönderilmez.

## Android televizyon ve telefon

ALICE bunun için Google'ın aracı ADB'yi kullanır. Windows'ta: `winget install Google.PlatformTools`.

1. **Televizyonda:** Ayarlar, Cihaz Tercihleri, Hakkında, **Derleme** satırına yedi kez bas. Sonra geliştirici
   seçeneklerinden ağ üzerinden hata ayıklamayı aç. **Telefonda** (Android 11 ve sonrası): geliştirici seçenekleri,
   **Kablosuz hata ayıklama**.
2. "Televizyonu bul" de ya da "telefonumu eşle" deyip ekrandaki kodu söyle.
3. Cihazda bağlantıya izin ver.

Sonra açar kapatır, tuşlara basar, uygulama ve video açar, yazı yazar, ekranın resmini alır. Telefonda şarjı ve
bildirimleri de okur, dosya gönderir.

## Samsung televizyon

Televizyona bir şey kurmak gerekmez. Açıkken "televizyonu bul" de, televizyonda **İzin ver** seçeneğine bas. ALICE sesi,
kanalı, kaynağı değiştirir, uygulama ve YouTube videosu açar.

Açabilmesi için televizyonda Ayarlar, Genel, Ağ, Uzman Ayarları altındaki **Mobil ile Aç** açık olmalı.

Telefon uygulaması özelliğini ya da `home` parçasını ister ([Kurulum](install.md#pip-ile)).
