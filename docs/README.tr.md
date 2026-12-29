# ALICE Lumière

[![CI](https://github.com/Viox-Development/alice-agent/actions/workflows/ci.yml/badge.svg)](https://github.com/Viox-Development/alice-agent/actions/workflows/ci.yml) [![CodeQL](https://github.com/Viox-Development/alice-agent/actions/workflows/codeql.yml/badge.svg)](https://github.com/Viox-Development/alice-agent/actions/workflows/codeql.yml) [![Coverage](https://img.shields.io/endpoint?url=https://raw.githubusercontent.com/Viox-Development/alice-agent/coverage-badge/coverage.json)](https://github.com/Viox-Development/alice-agent/actions/workflows/ci.yml?query=branch%3Amain) [![License: AGPL v3](https://img.shields.io/badge/License-AGPL_v3-blue.svg)](../LICENSE) ![Python](https://img.shields.io/badge/python-3.11%20%7C%203.12%20%7C%203.13-blue) ![Platform](https://img.shields.io/badge/platform-Windows%20%7C%20Linux%20%7C%20macOS-lightgrey) [![PRs welcome](https://img.shields.io/badge/PRs-welcome-brightgreen.svg)](../CONTRIBUTING.md)

ALICE, bilgisayarını senin yerine kullanan bir yapay zekâ ajanı. Yazarak ya da konuşarak istersin; o da programları açar,
tıklar, yazar ve dosyalarınla çalışır.

[Windows için indir](https://github.com/Viox-Development/alice-agent/releases/latest/download/ALICE-Setup.exe) · [Linux ve macOS](#başla) ·
[Rehber](guide/tr/README.md) · [English](../README.md)

![ALICE Microsoft Paint'te kedi çiziyor](media/alice-paint-cat.gif)

ALICE Paint'te çiziyor, gerçek hızda. Çizimi önceden bir model planladı.

Zaten olan bir aboneliğinle (Claude, ChatGPT ya da Google Antigravity), ücretsiz bir API anahtarıyla ya da kendi
bilgisayarındaki bir modelle çalışır. Bir modelin kotası biterse sıradaki devralır.

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="media/focus-tr-dark.png">
  <img alt="Odak sayfası: seni bekleyen, süren ve bitmiş işler" src="media/focus-tr-light.png">
</picture>

Odak, ALICE'in neyle uğraştığını ve neyin seni beklediğini gösterir. Resimdeki işler örnektir.

## Neye yarar

* Bilgisayardaki günlük işler: "dün indirdiğim PDF'i bul, bana özetini çıkar" gibi. Bunun için her pencerenin üstünde
  duran küçük bir çubuk var: [ALICE Live](guide/tr/live.md).
* Yazmak yerine konuşmak. "Hey Alice" dersin ya da bir tuşa basılı tutarsın; sözünü kesebilirsin, "dur" deyince durur.
  [Ses](guide/tr/voice.md)
* Kod: düzenleme, komut, test, git ve pull request. Büyük işler birkaç ajanlı bir [proje](guide/tr/projects.md) olarak
  yürür. [Kodlama](guide/tr/coding.md)
* Sen başka işteyken süren işler: "GPU 80 derecenin üstünde kalırsa söyle", "her pazar gecesi D:\Unity'yi yedekle".
  [Arka plan çekirdeği](guide/tr/core.md)
* Kaldığın yerden devam etmek. [Hafızası](guide/tr/memory.md) bilgisayarında duran Markdown notları; okur, değiştirir,
  silersin.
* Aynı sohbetler ve görevler telefonda, [Android uygulamasıyla](guide/tr/phone.md).
* [DCS ve War Thunder](guide/tr/sims.md) uçuşları: sesli uyarılar, kontrol listeleri ve uçuş sonu değerlendirmesi.

Gmail, Google Takvim ve Drive, GitHub, Spotify, Steam, Discord ve [başkalarına](guide/tr/connections.md) da bağlanır.
Kendi servisini ve aracını da ekleyebilirsin.

ALICE'in açılımı Artificial Logic and Intelligence Computation Engine. Lumière uygulamanın adı.

## Başla

**Windows.**
[`ALICE-Setup.exe`](https://github.com/Viox-Development/alice-agent/releases/latest/download/ALICE-Setup.exe) dosyasını
indirip çalıştır. Yönetici izni istemez.

**Linux ve macOS.** Python 3.11 ya da üstü ve Git gerekir. Sonra:

```bash
curl -fsSL https://raw.githubusercontent.com/Viox-Development/alice-agent/main/install.sh | bash
```

İlk açılışta kısa bir kurulum dili, modeli (aboneliğinle giriş ya da ücretsiz anahtar) ve istediğin özellikleri sorar.
Sonrası kutuya ne istediğini yazmak.

Bir şey çalışmazsa `alice doctor` yaz: her parçayı dener ve ne yapacağını söyler. Öbür kurulum yolları ve hangi sistemde
nelerin çalıştığı: [Kurulum](guide/tr/install.md) ve [Sistemler](guide/tr/platforms.md).

## Kontrol sende

* ALICE tehlikeli komutlardan önce sorar, tam erişim vermediysen başka birine mesaj gitmeden önce de sorar. İstersen her şeyi sorsun,
  istersen yalnız okusun. [İzinler](guide/tr/permissions.md)
* İki kez Esc'e bas, ekranda yaptığı her şey durur; yalnız kod yazan sohbet, onun Durdur düğmesine basana kadar sürer. ALICE çalışırken kendi faren sende kalır; yalnız Sür modunda onu kullanması gerekebilir, fareni oynatınca bırakır.
* Bir web sayfasında ya da mailde okuduğu şey onun için yazıdır, emir değil.
* Sohbetlerin, hafızan ve anahtarların kendi bilgisayarında duran dosyalar. Sorduğun şey ve üzerinde çalışırken ekranın
  seçtiğin model servisine gider. ALICE hesabı kullanırsan bulut sohbetlerin, eşitleme için işaretlediklerin ve bildirdiğin
  yanıtlar onun sunucusunda da durur.

## Aradığını bul

| Ne istiyorsun | Nereye bak |
|---|---|
| ALICE'i kullanmayı öğrenmek | [Rehber](guide/tr/README.md) |
| Bir sorunu çözmek | [Sorun giderme](guide/tr/troubleshooting.md) |
| Servis bağlamak, eklenti yazmak | [Bağlantılar](CONNECT.md) · [Eklentiler](PLUGINS.md) (İngilizce) |
| Kendi ALICE sunucunu kurmak | [Sunucu](SERVER.md) (İngilizce) |
| Bir ayara ya da özelliğe bakmak | [Ayarlar](reference/config.md) · [Özellikler](FEATURES.md) (İngilizce) |
| ALICE'i geliştirmek | [Katkı](../CONTRIBUTING.md) · [Kodun yapısı](dev/architecture.md) (İngilizce) |

## Katıl

Fikirler [Discussions](https://github.com/Viox-Development/alice-agent/discussions/categories/ideas), sorular
[Q&A](https://github.com/Viox-Development/alice-agent/discussions/categories/q-a), hatalar
[Issues](https://github.com/Viox-Development/alice-agent/issues/new/choose) sayfasına. Kod yazmak istersen
[katkı sayfasından](../CONTRIBUTING.md) (İngilizce) başla. Güvenlik açıklarını [gizli olarak](../SECURITY.md) bildir.

ALICE işine yarıyorsa GitHub'da bir ⭐ ver, başkaları da bulsun.

## Lisans

[GNU AGPL v3.0](../LICENSE). Katkılar [katkı sözleşmesiyle](../CLA.md) kabul edilir.

## Star History

<a href="https://www.star-history.com/?repos=viox-development%2Falice-agent&type=date&legend=top-left">
 <picture>
   <source media="(prefers-color-scheme: dark)" srcset="https://api.star-history.com/chart?repos=viox-development/alice-agent&type=date&theme=dark&legend=top-left" />
   <source media="(prefers-color-scheme: light)" srcset="https://api.star-history.com/chart?repos=viox-development/alice-agent&type=date&legend=top-left" />
   <img alt="Star History Chart" src="https://api.star-history.com/chart?repos=viox-development/alice-agent&type=date&legend=top-left" />
 </picture>
</a>
