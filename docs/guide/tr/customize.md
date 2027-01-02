# Özelleştir

[English](../customize.md) · Türkçe

Çoğu düz metin dosyası. Kendi klasöründe (`~/.alice`) her yerde, projenin `.alice` klasöründe yalnız orada geçerli
olurlar. Projenin `.claude` klasöründeki dosyalar da okunur.

| Ne istiyorsun | Ne kullan |
|---|---|
| ALICE bir şeyi hep bilsin ya da yapsın | [Talimatlar](#talimatlar) |
| sık yazdığın isteğin kısa bir adı olsun | [Komutlar](#komutlar) |
| bir işin nasıl yapıldığını öğretmek | [Skill'ler](#skilller) |
| tek işi, az yetkisi olan bir yardımcı | [Alt ajanlar](#alt-ajanlar) |
| belli bir anda kendi programın çalışsın | [Hook'lar](#hooklar) |
| bir MCP sunucusunun araçları | [MCP sunucuları](#mcp-sunucuları) |
| kendin araç eklemek | [Eklentiler](plugins.md) |

## Talimatlar

| Dosya | |
|---|---|
| `~/.alice/instructions.md` | sen kimsin, ne her zaman geçerli |
| `~/.alice/personality.md` | seninle nasıl konuşsun |
| projedeki `ALICE.md` | o projede geçerli olanlar; `/init` yazar |

## Komutlar

`~/.alice/commands/changes.md` dosyası `/changes` komutu olur:

```markdown
---
description: Değişiklikleri incele
phrases: değişikliklere bak, değişiklikleri incele
---
Bu projedeki son değişikliklere bak, riskli yerleri listele. Odak: $ARGUMENTS
```

`/changes hız` bu metni `$ARGUMENTS` yerine "hız" yazarak gönderir. `phrases` varsa [ALICE Live](live.md) içinde
söyleyebilirsin de; bu yalnız bu klasördeki komutlarda çalışır, projelerin kendi komutlarında çalışmaz.

## Skill'ler

Skill bir işin nasıl yapıldığını anlatır. ALICE lazım olana kadar yalnız açıklamasını görür.

`~/.alice/skills/unity-build/SKILL.md`:

```markdown
---
name: unity-build
description: Unity projesinden editörü açmadan Windows sürümü al
---
1. Projenin yolunu ve Unity sürümünü bul.
2. Unity.exe'yi `-batchmode -quit -projectPath <yol> -buildWindows64Player <çıktı>` ile çalıştır.
```

Yanına betik ve başka dosyalar koyabilirsin. Ayarlar → ALICE → Araçlar → Skill'ler ve alt ajanlar bölümünde
**Yeni skill** ile de yazılır, her biri oradan açılıp kapanır.

`/writing-style` senin için bir tane yapar: ALICE gönderdiğin bazı mailleri ya da yapıştırdığın yazıları okur, nasıl
yazdığını not eder, taslaklar sana benzer. Önce ne okuyacağını söyler ve onayını bekler. `my-writing-style` adlı skill
yalnız üslubunu tutar, yazdıklarının içeriğini tutmaz.

## Alt ajanlar

Kendi talimatı, araçları ve modeli olan yardımcı. `~/.alice/agents/reviewer.md`:

```markdown
---
name: reviewer
description: Kod değişikliklerini bir şeyi değiştirmeden inceler
tools: read_file, grep, glob, list_dir, git
model: brain
max_steps: 30
---
Dikkatli bir kod inceleyicisisin. Yalnız gerçek hataları bildir.
```

`model` bir rol (`brain`, `fast`) ya da `gemini:gemini-flash-latest` gibi bir model olur. Alt ajanın yetkisi onu başlatan
sohbetten fazla olamaz.

## Hook'lar

Hook belli bir anda senin komutunu çalıştırır. `config.toml` ya da `~/.alice/hooks.toml` içine yaz:

```toml
[[hooks.PostToolUse]]
matcher = "edit_file|write_file|multi_edit"
command = "ruff format \"$ALICE_TOOL_PATH\""

[[hooks.Stop]]
command = "pytest -q -x || (echo testler bozuk 1>&2 && exit 2)"
```

| Olay | Ne zaman | Çıkış kodu 2 olursa |
|---|---|---|
| `SessionStart` | sohbet başlarken | |
| `UserPromptSubmit` | mesaj gönderince | mesajı durdurur |
| `PreToolUse` | araç çalışmadan önce | aracı durdurur |
| `PostToolUse` | araç çalıştıktan sonra | hata yazını ona verir |
| `Stop` | bitirmek üzereyken | işe geri yollar, en çok üç kez |
| `TaskEnd` | arka plandaki bir komut, sürekli görev ya da kendi sohbetindeki görev bitince | |
| `SubagentStop` | bir alt ajan bitince | |
| `Watch` | [uzun bir işin izlemesi](coding.md#uzun-işler) haber verince | |
| `PermissionRequest` | sana bir izin sorusu gelince | |
| `SessionEnd` | bir sohbet kapanınca, ALICE kapanırken de | |

ALICE son beş olayın hook'larını beklemez ve yazdıklarını kullanmaz. Yalnızca kayıt tutan ya da haber veren bir
`PostToolUse` veya `SessionStart` hook'u için de `background = true` yazabilirsin: o zaman hiç zaman almaz. Diğer üçü
durdurabildiği için ALICE onları her zaman bekler. Bir hook'un arka plandaki çalışmaları sırasını korur.

Örneğin uzun bir iş bitince sana mesaj gönderen bir betik. Neyin bittiğini standart girdiden okur:

```toml
[[hooks.TaskEnd]]
command = "python C:/Users/you/notify.py"
```

`TaskEnd` şunları verir: `kind` (`command`, `standing` ya da `task`), `name`, `ok` ve `result`. `SubagentStop` ise `name`,
`status` ve `result`, `Watch` ise `name`, `level` (`problem`, `progress`, `seen` ya da `end`), `ended` ve `result` verir.

Komutta `$ALICE_TOOL_PATH` (aracın yolu, komutu ya da adresi), `$ALICE_TOOL`, `$ALICE_EVENT` ve `$ALICE_CWD` (çalışma
klasörü) kullanabilirsin; Windows, macOS ve Linux'ta aynı yazılır. Yolda boşluk olabileceği için çift tırnak içine al.
Windows'ta `%ALICE_TOOL_PATH%` da çalışır.

Her adı örnekteki gibi tek başına bir argüman olarak yaz. `python -c "open('$ALICE_TOOL_PATH')"` gibi kodun içine koyma:
orada dosya adı kodun parçası olabilir. Bir betik değişkeni ortamdan ya da olayı standart girdiden okuyabilir; ikisinde de
değer olduğu gibidir.

Windows'ta hook'lar `cmd.exe` ile çalışır ve ALICE orada hiçbir değerin komut olarak çalışmamasını sağlar:

- Değerdeki `"` işareti `'` olarak, satır sonu boşluk olarak gelir. Windows'ta dosya adında bunlar olamaz, ama bir
  komutta olabilir.
- Değer güvenle verilemiyorsa hook çalışmaz. Bu, değerde `%PATH%` gibi var olan bir değişkenin adı geçtiğinde, değer
  yaklaşık 7000 karakterden uzun olduğunda ya da değerde `&` gibi işaretler varken ad daha uzun bir metnin içinde veya
  `cmd /c`, `start`, `for`, `set` sonrasında durduğunda olur. `PreToolUse` hook'u bu durumda aracı durdurur, çünkü onu
  denetleyememiştir.
- `bash -c`, `wsl`, `ssh` ve `powershell -Command` içinde `$` ile yazılan adlar o kabuğa bırakılır. Onun yerine betik
  dosyası ver: `bash check.sh "$ALICE_TOOL_PATH"`.
- Batch dosyası `%ALICE_TOOL_PATH%` yazmamalı. Yolu ona argüman olarak ver, içinde `"%~1"` kullan.

Komuttaki bir program adı, Windows'ta da bilgisayarında kurulu olan programdır: indirdiğin bir projedeki `ruff.bat`,
`ruff` yerine çalışmaz. Bu yüzden kendi projendeki bir betiği, macOS ve Linux'taki gibi klasörüyle yaz. Komutu tek tırnak
içine al, çünkü çift tırnakta `\` işaretinin ayrı bir anlamı vardır:

```toml
[[hooks.PostToolUse]]
matcher = "edit_file|write_file"
command = '.\lint.cmd "$ALICE_TOOL_PATH"'
```

Yalnızca `lint.cmd` yazarsan hook çalışmaz ve hatasında ne yazman gerektiğini söyler; `PreToolUse` hook'u bu durumda aracı
durdurur. `.\lint.cmd`, açık olan proje hangisiyse onun kodunu çalıştırır. Her projede kendi betiğinin çalışmasını
istiyorsan tam yolunu yaz.

Bir programın başladıktan sonra ne yaptığı o programa bağlıdır. `npx` ve `python -m` projeden bir şeyler yükler. İçinde
`start`, `Start-Process` ya da Python'un `shutil.which` işlevi geçen bir betiğin, ya da `bash -c` veya `python -c`
sonrasındaki böyle bir kod da bunu yapabilir: orada tam yol yaz.

Neye izin verileceğine karar veren bir `PreToolUse` hook'u olayı standart girdiden okumalı: içinde ne olursa olsun, değer
orada olduğu gibidir.

Olay standart girdiden JSON olarak gelir. `SessionStart` ve `UserPromptSubmit` ne yazarsa sohbete eklenir. Çıkış kodu 0
olan bir `PreToolUse` hook'u Claude Code'daki gibi JSON yazabilir (`updatedInput`, `permissionDecision`,
`additionalContext`).

### Olayı bir adrese gönder

Bir hook olayı betik olmadan Discord'a, [ntfy](https://ntfy.sh)'ye ya da kendi sunucuna gönderebilir. Önce Ayarlar → ALICE →
Araçlar içinde **Olayları web adreslerine gönder** seçeneğini aç (`[agent]` altında `http_hooks = true`). Olayda özel
bilgiler olabileceği için baştan kapalıdır.

```toml
[[hooks.TaskEnd]]
type = "http"
url = "${DISCORD_WEBHOOK}"
fields = ["name", "ok"]
format = "discord"
```

- `url` adresin kendisi ya da `~/.alice/.env` içindeki bir addır. Webhook adresi gizli olduğu için ikincisi daha iyidir;
  Ayarlar'a yazdığın adresi ALICE oraya kendisi koyar. Adres `https` olmalı; `http` yalnızca kendi ağının içinde çalışır.
- Yalnızca olayın adı ve yazdığın `fields` alanları gönderilir. `args.path` tek bir argümanı gönderir. Uzun değerler
  kısaltılır, anahtarlar ve `.env` dosyandaki değerler gizlenir.
- `format` şunlardan biridir: `json` (varsayılan), ntfy için `text` ya da `discord`.

ALICE böyle bir hook'u beklemez, gelen cevabı okumaz ve başka adrese yönlendirmeyi izlemez. Bu yüzden hiçbir şeyi
durduramaz. ALICE'in kendi hook aracı böyle bir hook ekleyemez; dosyayı ya da bu ayarı başka yoldan değiştirmek isterse
sana sorulur.

### Hook bozulunca

Ayarlar → ALICE → Araçlar her hook'un son çalışmasını, ne kadar sürdüğünü, çıkış kodunu ve son hatasını gösterir.

Bozulan hook atlanır, `on_failure = "block"` yazmadıysan. Üst üste üç kez bozulursa ALICE bunu sohbette söyler, en çok
günde bir kez. Klonladığın bir depodaki hook'lar asla çalışmaz.

### Dosyada hata olunca

ALICE bunu satırı ve nedeniyle birlikte söyler: dosya her değiştiğinde, her sohbette bir kez. Ayarlar → ALICE → Araçlar ve
`alice doctor` hatayı düzeltilene kadar gösterir.

- **Tek bir hook yanlış yazılmışsa**, örneğin olay bilinmiyorsa ya da komut yoksa: o hook kapalıdır, diğerleri çalışır.
- **Dosyanın tamamı okunamıyorsa:** önceki hook'lar ALICE yeniden başlayana kadar açık kalır. Yeniden başladıktan sonra
  içindeki hiçbir hook açık değildir, ALICE'in yaptıklarını denetleyenler de. ALICE çalışmayı sürdürür, böylece dosyayı
  düzeltmene yardım edebilir.

`config.toml` içindeki hook'lar ALICE başlarken okunur, bu yüzden oradaki bir hata da o zaman söylenir.

O zamana kadar Ayarlar'dan ya da ALICE ile hook eklenemez ve silinemez, çünkü kaydetmek okunamayan kısmı silerdi.

## MCP sunucuları

Ayarlar → ALICE → Araçlar → MCP sunucuları bir formla ekler, başlatır, araçlarını gösterir. Ya da `config.toml` içine:

```toml
[mcp.servers.files]
command = "npx"
args = ["-y", "@modelcontextprotocol/server-filesystem", "C:/Users/you/Projects"]
```

Gizli bilgiyi `~/.alice/.env` dosyasına koy, sunucunun ortamında `${AD}` diye an.

Başka yerde çalışan bir sunucunun (Notion, Linear, GitHub...) yalnızca adresi gerekir. Giriş sayfası varsa form onu
tarayıcında açar; onun yerine anahtar istiyorsa anahtarı forma yaz. `config.toml` ile eklersen girişi sonradan, aynı
sayfadaki **Giriş yap** ile yaparsın:

```toml
[mcp.servers.notion]
url = "https://mcp.notion.com/mcp"

[mcp.servers.database]
url = "https://db.example.com/mcp"
headers = { Authorization = "Bearer ${DATABASE_KEY}" }
```

ALICE'in böyle bir sunucudan istedikleri bilgisayarından dışarı gider. Bazı sunucular bir şey göndermeden ya da silmeden
önce onayını ister: sorusu sohbette çıkar ve onu yalnızca senin tıklaman cevaplar.

Sunucu kendi araçlarına zararsız diyebilir. ALICE buna güvenmez; sen güveniyorsan `trust_annotations = true` ekle.
Sunucu başlamıyorsa `~/.alice/mcp-<ad>.log` dosyasına bak.
