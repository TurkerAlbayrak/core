# ADR-0004: UUIDv7 birincil anahtarlar

- **Durum:** Kabul edildi
- **Tarih:** 2026-12-08

## Bağlam
Kimlikler URL'lerde ve API'de görünür; ardışık sayılar workspace hacmini sızdırır ve tahmin edilebilir. Rastgele UUIDv4 ise B-tree index'lerde yerellik kaybına yol açar.

## Karar
Tüm birincil anahtarlar UUIDv7; uygulama tarafında üretilir (`uuid6`/`uuid-utils`). `outbox` gibi yalnızca iç kullanımlı tablolarda `bigint identity`.

## Sonuçlar
- ✔ Zaman sıralı → index dostu, `ORDER BY id` ≈ oluşturulma sırası (cursor pagination basitleşir)
- ✔ Tahmin edilemez, birleştirilebilir
- ✘ 16 bayt; bigint'ten büyük

## Alternatifler
- **bigserial:** bilgi sızdırır.
- **UUIDv4:** index parçalanması.
- **ULID:** benzer; ancak UUID tipinde native destek yok.
