# Kurulum

[English](../install.md) · Türkçe

Uygulamanın adı ALICE Lumière. Kurulum dosyasında, simgede ve pencerede şimdilik ALICE yazıyor.

## Windows

1. [Son sürümden](https://github.com/Viox-Development/alice-agent/releases/latest) `ALICE-Setup.exe` dosyasını indir.
2. Çalıştır. Yönetici izni istemez, Python'u içinde gelir.
3. ALICE kısa bir [kurulumla](#ilk-açılış) açılır.

Sonra masaüstünden ya da Windows tuşuna basıp "ALICE" yazarak açarsın.

## Linux

Python 3.11 ya da üstü ve Git gerekir. Sonra şunu çalıştır:

```bash
curl -fsSL https://raw.githubusercontent.com/Viox-Development/alice-agent/main/install.sh | bash
```

Eksik bir sistem paketi varsa betik onu kuran tek komutu yazıp durur. O komutu, ardından yukarıdaki satırı yeniden
çalıştır. ALICE `~/.local/share/alice` klasörüne, `alice` komutu `~/.local/bin` klasörüne gider, uygulama menüne de
eklenir.

Terminal kullanmadan: [son sürümden](https://github.com/Viox-Development/alice-agent/releases/latest)
`ALICE-x86_64.AppImage` dosyasını indir, çalıştırılabilir yap ve aç. Aynı kurulumu bir kez yapar; sonra ALICE'i menüden
açarsın, dosyayı silebilirsin.

## macOS

Önce Python 3.11 ya da üstünü ve Git'i kur, örneğin `brew install python git` ile. Sonra Linux'taki satırı çalıştır ve
ALICE'i `alice app` ile aç.

macOS sorunca Sistem Ayarları, Gizlilik ve Güvenlik altında terminaline şu üçünü ver:

* **Erişilebilirlik**: fare, klavye ve genel kısayollar için
* **Ekran Kaydı**: ekran görüntüsü için
* **Mikrofon**: ses için

Bazı sürümlerde `ALICE-macOS.dmg` de olur. ALICE'i Uygulamalar'a sürükle, sağ tıklayıp **Aç** ile aç; çünkü uygulama
Apple tarafından imzalı değil. macOS 15 ve sonrasında bir kez açmayı dene, sonra Sistem Ayarları, Gizlilik ve Güvenlik
altında **Yine de Aç** düğmesine bas.

## İlk açılış

Kısa bir kurulum adım adım götürür. Dil dışında her adımı geçebilirsin, hepsi sonra Ayarlar'da da var.

1. **Dil**: Türkçe ya da İngilizce.
2. **Bir model bağla**: olan bir aboneliğinle giriş yap ya da ücretsiz bir API anahtarı yapıştır. Ayrıntısı
   [Model bağla](keys.md) sayfasında.
3. **ALICE neler yapabilsin?**: aşağıdaki tablo. Yalnız seçtiklerin indirilir.
4. **ALICE hesabı** (isteğe bağlı): bilgisayar kapalıyken telefondan kullanmak için.

## Seçmeli özellikler

| Özellik | Ne ekler | İndirme |
|---|---|---|
| Ses | "Hey Alice", bas konuş, sesli cevap | 150 MB kadar |
| Bilgisayar kontrolü | ekran görüntüsü, fare ve klavye, program pencereleri | 40 MB kadar |
| Tarayıcı otomasyonu | ALICE'in kendi tarayıcı penceresi | 60 MB kadar |
| Arka plan çekirdeği | kurallar, zamanlanmış görevler, bildirimler, bilgisayarla birlikte açılma | 5 MB kadar |
| Telefon uygulaması | aynı Wi-Fi'daki Android telefonun | 5 MB kadar |

Ses ve telefon uygulaması arka plan çekirdeğine ihtiyaç duyar, onları seçince o da seçilir. Sonradan eklemek ya da
çıkarmak için: Ayarlar → Sistem → Çekirdek → **Özellikleri yönet**.

## Kaynaktan

ALICE'i geliştirmek ya da kodu elinin altında tutmak istersen:

```bash
git clone https://github.com/Viox-Development/alice-agent
cd alice-agent
bash install.sh
```

Windows'ta son satır `powershell -ExecutionPolicy Bypass -File install.ps1` olur. Python ve Git yoksa winget ile kurar.

| Seçenek | Ne yapar |
|---|---|
| `bash install.sh --all`, `install.ps1 -All` | bütün seçmeli özellikleri sormadan kurar |
| `bash install.sh --dir <klasör>` | başka bir klasöre kurar |
| `bash install.sh --no-shortcut` | menüye eklemez |
| `bash` öncesinde `ALICE_REF=v0.8.0` | o sürümü ya da dalı kurar |

### pip ile

```bash
python -m venv .venv
. .venv/bin/activate            # Windows: .\.venv\Scripts\activate
pip install -e ".[all]"
alice init
alice app
```

`all` yerine yalnız istediğin parçaları yazabilirsin, örneğin `".[app,core,voice]"`:

| Parça | Ne için |
|---|---|
| `app` | ALICE'in kendi penceresi; yoksa Edge ya da Chrome'da açılır |
| `computer` | ekran görüntüsü, fare, klavye, pano, pencereler |
| `browser` | kontrol ettiği tarayıcı |
| `core` | tepsi simgesi |
| `voice` | mikrofon, bu bilgisayarda ses tanıma, sesler |
| `voice-local` | kendi eğittiğin uyandırma modeli |
| `home` | Samsung televizyonlar ve telefon bağlantısı |
| `timeline` | Linux ve macOS'ta ekran yazısı akışının şifrelenmesi |
| `claude` | resmi Claude API'si |
| `dev` | testler ve lint |

Eksik bir parça isteyen komut onun adını söyler.

## Kurulumu dene

```bash
alice doctor
```

Bütün modelleri, anahtarları ve parçaları dener, çalışmayan için ne yapacağını söyler. Devamı
[Sorun giderme](troubleshooting.md) sayfasında.

## Kaldırma

* **Windows:** Ayarlar, Uygulamalar, ALICE, Kaldır.
* **Linux ve macOS:** önce `alice core uninstall`, sonra `~/.local/share/alice` ve `~/.local/bin/alice` silinir.

Sohbetlerin, hafızan ve anahtarların `~/.alice` klasöründe, sen silene kadar kalır.
