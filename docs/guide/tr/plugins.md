# Eklentiler

[English](../plugins.md) · Türkçe

Eklenti ALICE'e yeni bir araç verir. Tek bir Python dosyasıdır.

`~/.alice/plugins/` klasörüne koy, ALICE'i yeniden başlat. Ayarlar → ALICE → Araçlar → Eklentiler onu araçlarıyla
gösterir ya da neyin yanlış olduğunu söyler. Terminalde `alice plugins` aynısını gösterir.

Eklenti senin yetkinle çalışan bir programdır. Yalnız güvendiğini kullan.

Birini ya da hepsini kapatmak için:

```toml
[plugins]
disabled = ["spotify"]
# enabled = false
```

Aynı bölümdeki `paths` başka yerlerden dosya ya da klasör ekler.

## Kendin yaz

Aynı sayfadaki **Şablon oluştur** ya da `alice plugins new <ad>` çalışan bir başlangıç verir. Gerisini
[Write a plugin](../../PLUGINS.md) (İngilizce) anlatır, [örnekler](../../../examples/plugins/README.md) de var.

## ALICE'in kendi yazdığı araçlar

Bir iş için aracı yoksa ALICE kendisi yazabilir. Ne yaptığını, hangi adresleri, klasörleri ve programları kullandığını
söyler, sandbox'ta dener ve sana sorar. Onayın olmadan bir şey eklenmez.

"Hangi araçları kendin yazdın?" deyince listeler. Üç kez hata veren araç kendini kapatır. Mesaj gönderen, para harcayan
ya da silen araç her seferinde yeniden sorar.
