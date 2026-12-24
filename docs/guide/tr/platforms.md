# Hangi sistemde ne çalışır

[English](../platforms.md) · Türkçe

ALICE Windows'ta yazılıyor, orada her şey çalışır. Linux'ta her gün kullanılıyor. macOS'ta her sürümün testleri
çalıştırılıyor ama kullananı az; pürüz çıkabilir, en çok da seste.

| | Windows | Linux | macOS |
|---|---|---|---|
| Sohbet, kod, web, hafıza, projeler | var | var | var |
| ALICE'in kendi tarayıcısı | var | var | var |
| Programlardaki düğme ve alanları bulma | var | var, AT-SPI ister | var, Erişilebilirlik ister |
| Fare ve klavye, ALICE Live | var | X11'de var | var, Erişilebilirlik ister |
| ALICE Live'da Arka plan modu | var | yalnız X11 | var, daha az işlem |
| Kendi faresi ve klavyesi | var | X11, Arka plan modunda | Arka plan modunda: tuşlar, düğmeler ve alanlar |
| Ses ve "Hey Alice" | var | var | denenmedi ([#549](https://github.com/Viox-Development/alice-agent/issues/549)) |
| Genel kısayollar | var | X11; Wayland için aşağıya bak | var, Erişilebilirlik ister |
| Ekran katmanı (HUD) | var | compositor'lı X11 | var |
| Ekran yazısı akışı: kaydetme | var | yok | yok |
| Komut sandbox'ı | var | bubblewrap ister | var |
| Oyunda Rahatsız Etmeyin | var | yok | yok |
| DCS ve War Thunder | var | yok ([#550](https://github.com/Viox-Development/alice-agent/issues/550)) | yok |

## Linux

* **Düğme ve alanları bulma:** `sudo apt install python3-gi gir1.2-atspi-2.0`. Ekrandan yazı okumak için
  `tesseract-ocr` kur.
* **Sandbox:** `sudo apt install bubblewrap`.
* **Kendi faresi** Arka plan modunda XInput 2 olan bir X sunucusu ve `xkbcomp` programı ister. X11 kullanan her
  masaüstünde ikisi de var.
* **Wayland** bir programın genel kısayol dinlemesine ve öndeki pencereyi görmesine izin vermez.
  [Hızlı çubuk](quick-bar.md) için masaüstünün bir kısayolunu `alice quick --open` komutuna bağla. ALICE Live için X11
  oturumu aç. Wayland'de tek fare ve tek klavye var, bu yüzden ALICE orada senin yanında çalışamaz.

## macOS

ALICE, Sistem Ayarları, Gizlilik ve Güvenlik altında **Erişilebilirlik**, **Ekran Kaydı** ve **Mikrofon** ister. İzinleri
onu başlatan programa, yani çoğunlukla terminaline ver. Ekrandan yazı okumak için: `brew install tesseract`.

## Oyunlar

* Oyun ALICE'e düğme ya da alan göstermez, orada ekran görüntüsüyle çalışır, bu daha yavaştır.
* Tam ekran (exclusive) çalışan oyun ekran katmanını gizler. Oyunun ayarından kenarlıksız pencereyi seç.

`alice doctor --computer-use` ekran işleri için sisteminde ne gerektiğine bakar, eksik olanın nereden açılacağını söyler.
