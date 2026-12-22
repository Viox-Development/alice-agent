# ALICE Lumière

[![CI](https://github.com/Viox-Development/alice-agent/actions/workflows/ci.yml/badge.svg)](https://github.com/Viox-Development/alice-agent/actions/workflows/ci.yml) [![CodeQL](https://github.com/Viox-Development/alice-agent/actions/workflows/codeql.yml/badge.svg)](https://github.com/Viox-Development/alice-agent/actions/workflows/codeql.yml) [![Coverage](https://img.shields.io/endpoint?url=https://raw.githubusercontent.com/Viox-Development/alice-agent/coverage-badge/coverage.json)](https://github.com/Viox-Development/alice-agent/actions/workflows/ci.yml?query=branch%3Amain) [![License: AGPL v3](https://img.shields.io/badge/License-AGPL_v3-blue.svg)](../LICENSE) ![Python](https://img.shields.io/badge/python-3.11%20%7C%203.12%20%7C%203.13-blue) ![Platform](https://img.shields.io/badge/platform-Windows%20%7C%20Linux%20%7C%20macOS-lightgrey) [![PRs welcome](https://img.shields.io/badge/PRs-welcome-brightgreen.svg)](../CONTRIBUTING.md)

**Bilgisayarında iş yapan yapay zekâ ajanı: dinler, tıklar, yazar, kod yazar, hatırlar.**

![ALICE Microsoft Paint'te kedi çiziyor](media/alice-paint-cat.gif)

*Gerçek hızda, Windows'un kendi Paint'inde. Çizimi önceden bir model planladı; bu kayıtta canlı model yok.*

[**Windows için indir**](https://github.com/Viox-Development/alice-agent/releases/latest/download/ALICE-Setup.exe) ·
[Linux ve macOS](#başla) · [Rehber](guide/tr/README.md) · [English](../README.md)

ALICE Lumière uygulamanın adı, içinde konuştuğun ise ALICE: **Artificial Logic and Intelligence Computation Engine**. Ne
istediğini yazarak ya da konuşarak söylersin, o da dosyalarınla, programlarınla, tarayıcınla ve farenle yapar. Zaten
olan bir aboneliğinle (Claude, ChatGPT, Google Antigravity), ücretsiz API anahtarlarıyla ya da kendi bilgisayarındaki
bir modelle çalışır. Bir modelin kotası biterse sıradaki devralır.

## Neye yarar

* **Bilgisayarında iş yapar.** "Dün indirdiğim PDF'i bul, bana özetini çıkar." Program açar, tıklar, yazar, tarayıcıyı
  ve dosyalarını kullanır. Bunun için her pencerenin üstünde duran küçük bir çubuk var:
  [ALICE Live](guide/tr/live.md).
* **Konuşur.** "Hey Alice" dersin ya da bir tuşa basılı tutarsın. Sözünü kesebilirsin, "dur" deyince durur.
  [Ses](guide/tr/voice.md)
* **Kod yazar ve düzeltir.** Düzenleme, komut, test, git ve pull request; plan modu ve inceleme kurulu da var. Büyük
  işler birkaç ajanlı bir [proje](guide/tr/projects.md) olarak yürür. [Kodlama](guide/tr/coding.md)
* **Arkada çalışmaya devam eder.** "GPU 80 derecenin üstünde kalırsa söyle", "her pazar gecesi D:\Unity'yi yedekle".
  Sen başka işteyken [arka plan çekirdeği](guide/tr/core.md) izler ve yapar.
* **Kaldığın yerden devam eder.** [Hafızası](guide/tr/memory.md) bilgisayarında duran düz Markdown notları; okur,
  değiştirir, silersin.
* **Telefondan da kullanılır.** [Android uygulaması](guide/tr/phone.md) aynı sohbetleri ve görevleri gösterir, onayını
  sorar, seni arayabilir.
* **Uçuşta yanında olur.** [DCS ve War Thunder](guide/tr/sims.md) için sesli uyarılar, kontrol listeleri ve uçuş sonu
  değerlendirmesi.

Gmail, Google Takvim ve Drive, GitHub, Spotify, Steam, Discord ve [başkalarına](guide/tr/connections.md) da bağlanır.
Kendi servisini ve aracını da ekleyebilirsin.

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

* ALICE tehlikeli komutlardan önce sorar, başka birine mesaj gitmeden önce her zaman sorar. İstersen her şeyi sorsun,
  istersen yalnız okusun. [İzinler](guide/tr/permissions.md)
* İki kez Esc'e bas, ne yapıyorsa durur. Fareyi sen oynat, bırakır.
* Bir web sayfasında ya da mailde okuduğu şey onun için yazıdır, emir değil.
* Sohbetlerin, hafızan ve anahtarların kendi bilgisayarında duran dosyalar. Sorduğun şey ve üzerinde çalışırken ekranın
  seçtiğin model servisine gider.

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
