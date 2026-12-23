# ADR-0007: Kuyruğa yazımda transactional outbox

- **Durum:** Superseded: [ADR-0012](0012-node-runs-as-outbox.md)
- **Tarih:** 2026-12-08

## Bağlam
Orchestrator node durumunu DB'de `queued` yapıp görevi Redis'e yazmalı. İki ayrı sistem olduğundan, commit sonrası ama XADD öncesi çökme görevi kaybettirir; XADD sonrası rollback ise hayalet görev üretir.

## Karar
Görev ve olay mesajları, durum değişikliğiyle **aynı transaction'da** `outbox` tablosuna yazılır. Relay (orchestrator içinde) commit sonrası bekleyen satırları `XADD` eder ve `published_at` işaretler. Scheduler 30 sn'den eski yayınlanmamış satırları emniyet taramasıyla yeniden dener.

## Sonuçlar
- ✔ DB ve kuyruk arasında kayıp yok
- ✔ Redis kaybında kurtarma mümkün
- ✘ Relay iki kez yayınlayabilir → tüketici idempotency'si zaten var ([ADR-0003](0003-at-least-once-delivery.md))
- ✘ Küçük ek gecikme (relay döngüsü; commit sonrası hemen tetiklenerek azaltılır)

## Alternatifler
- **Doğrudan XADD:** kayıp riski.
- **CDC (Debezium):** ek altyapı.
