# Terminal

[English](../terminal.md) · Türkçe

ALICE uygulamada ne yapıyorsa kabukta da yapar.

```bash
alice                                         # sohbet başlat
alice "PlayerController'daki zıplama hatasını bul"  # bir istekle başlat
alice -p "en çok belleği ne kullanıyor?"      # bir kez cevapla ve çık
alice --resume                                # son sohbete devam et
alice --mode plan --cwd ~/projects/game       # bu klasörde, yalnız okuyarak
```

`alice --help` bütün komutları ve seçenekleri listeler, `alice <komut> --help` birini açıklar.

## Betiklerde

`-p` cevabı yazar ve çıkar. Başka bir programın çıktısını da okur:

```bash
git diff | alice -p "commit mesajı yaz"
alice -p "son commit'leri özetle" --output-format json
```

`json` sonda tek bir nesne, `stream-json` her adım için bir satır yazar. Onay isteyen şey reddedilir, çünkü soracak kimse
yok; `--yolo` her şeye izin verir.

## Sohbetteki komutlar

Terminalde de uygulamada da çalışırlar.

| Komut | |
|---|---|
| `/help` | bütün komutlar |
| `/plan`, `/mode` | izin modu; Shift+Tab sırayla gezer |
| `/model` | hangi modeller kullanılıyor; birini seçmek için `/model brain groq:openai/gpt-oss-120b`, geri dönmek için `/model brain reset` |
| `/think` | ne kadar düşünsün: `off`, `low`, `medium`, `high`, `xhigh`, `max` |
| `/rewind` | bir mesajdan öncesine dön, dosyalarla birlikte |
| `/compact`, `/clear` | konuşmayı kısalt, baştan başla |
| `/sessions`, `/resume` | eski sohbetler |
| `/writing-style` | ALICE [nasıl yazdığını](customize.md#skilller) öğrensin |
| `/deep-research` | bir soruyu çok ajanla [araştır](coding.md#derin-araştırma) |
| `/review`, `/security-review`, `/simplify`, `/verify` | değişiklikleri [incele, sadeleştir ya da dene](coding.md#inceleme) |
| `/kurul` | [inceleme kuruluna](council.md) sor |
| `/init` | bu projeye `ALICE.md` yaz |
| `/usage`, `/context`, `/status`, `/diff`, `/recap` | ne kullanıldı, bağlam ne kadar dolu, neredesin, ne değişti, özet |
| `/memory`, `/mcp`, `/tools` | hatırladıkları, MCP sunucuları, araçlar |
| `/copy`, `/export`, `/rename` | cevabı kopyala, sohbeti kaydet, adlandır |
| `/cwd` | klasörü değiştir |
| `/doctor`, `/config`, `/update` | kurulumu dene, ayar dosyasını bul, güncelle |
| `/free` | [oyundan önce](core.md#oyundan-önce) bellek boşalt |
| `/exit` | çık; `exit` ve `quit` de aynı işi görür |

`/btw`, `/permissions`, `/tasks` ve `/theme` yalnız uygulamada var. [Kendi komutunu](customize.md#komutlar) da
ekleyebilirsin.

Açılış ekranı son sohbetlerini ve klasörün durumunu gösterir, cevap verebilecek model yoksa bunu söyler. Işık (`✦`)
ALICE çalışırken yanıp söner, seni beklerken altın sarısı, hatadan sonra kırmızı olur.

`/` yazınca uyan komutlar giriş satırının altında listelenir: Tab ya da ok tuşlarıyla seç, Enter ile çalıştır. Alttaki
satır izin modunu, modeli, bağlamın ne kadar dolu olduğunu ve klasörü gösterir.

Mesajın içinde `@path/to/file` o dosyayı ekler. Alt+Enter ya da Ctrl+J alt satıra geçer. Ctrl+C işi durdurur.

Onay isterken `a` o araca bu sohbette, `p` bu projede hep izin verir.

## Öbür komutlar

| Komut | |
|---|---|
| `alice app`, `alice shortcut` | uygulama penceresi, simgeleri |
| `alice doctor` | anahtarları, modelleri ve parçaları dene |
| `alice models` | kullandığı sırayla modeller |
| `alice config get`, `set`, `list` | ayar oku, değiştir |
| `alice core`, `alice rules`, `alice tasks` | [arka plan çekirdeği](core.md) |
| `alice voice` | [ses](voice.md) |
| `alice connect`, `alice setup google`, `alice feeds` | [bağlantılar](connections.md) ve [akışlar](feeds.md) |
| `alice phone`, `alice relay`, `alice watch` | [telefon ve saat](phone.md) |
| `alice notes`, `alice brief`, `alice report` | [notlar, özet, rapor](extras.md) |
| `alice log` | başkalarına neler gönderdi |
| `alice reflex "press Save" --target desktop --title Notepad` | ekranda tek bir iş; `--dry-run` yalnız adımları gösterir |

## Tamamlama

Tab tuşu `alice` komutlarını tamamlasın istersen kabuğunun açılış dosyasına şunlardan birini ekle:

```bash
eval "$(alice completion bash)"                               # ~/.bashrc
source <(alice completion zsh)                                # ~/.zshrc, compinit'ten sonra
alice completion fish | source                                # ~/.config/fish/config.fish
alice completion powershell | Out-String | Invoke-Expression  # $PROFILE
```
