# ADR-0008: Kısıtlı expression dili

- **Durum:** Kabul edildi
- **Tarih:** 2026-12-08

## Bağlam
Node config'leri önceki node çıktılarına referans vermeli (`{{ $node.fetch.output… }}`). Kullanıcı girdisi sunucuda değerlendirilecek; keyfi kod çalıştırma riski var.

## Karar
Kendi küçük gramerimiz (Lark veya el yazımı ayrıştırıcı): değişken yolu erişimi, literal'ler, karşılaştırma, `and/or/not`, sınırlı fonksiyon listesi (`len`, `lower`, `upper`, `now`). `eval`, attribute erişimi (`__class__`), Jinja yok. Referanslar yalnızca ata node'lara; derleme anında doğrulanır. Karmaşık mantık için Code node (sandbox) kullanılır.

## Sonuçlar
- ✔ Güvenli, deterministik, statik doğrulanabilir (Simulation için şart)
- ✘ İfade gücü sınırlı → Transform / Code node ile telafi

## Alternatifler
- **Python `eval` / `simpleeval`:** kaçış yüzeyi geniş.
- **Jinja2 sandbox:** tarihsel kaçış açıkları, gereğinden güçlü.
- **JMESPath:** yalnız sorgu; koşul ve şablon için yetersiz.
