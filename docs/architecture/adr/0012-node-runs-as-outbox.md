# ADR-0012: Outbox olarak node run'lar

- **Durum:** Kabul edildi ([ADR-0007](0007-transactional-outbox.md)'nin yerine)
- **Tarih:** 2026-12-23

## Bağlam
ADR-0007 mesajları ayrı bir `outbox` tablosuna yazıp bir relay ile yayınlamayı öngörüyordu. Uygulamada görev mesajı yalnızca kimliklerden oluşuyor (execution, node, attempt); yani `queued` node run satırı mesajı üretmek için gereken her şeyi zaten taşıyor. `pending` execution da `execution.start` için aynı durumda.

## Karar
Ayrı `outbox` tablosu yoktur. Durum commit edilir, mesaj hemen ardından yayınlanır. Scheduler 30 sn'de bir, 60 sn'den uzun süredir `pending` duran execution'ları ve `queued` duran node run'ları bulup yeniden yayınlar (`executions/sweep.py`). Hedef stream'de okunmamış mesaj varsa o stream'e yayın yapılmaz; yeniden yayınlanan node run'ın `scheduled_at` değeri şimdiye çekilir.

## Sonuçlar
- ✔ Commit ile yayın arasında çöken süreç iş kaybettirmez; Redis verisi kaybolsa da kuyruktaki işler yeniden üretilir
- ✔ Her görev için ek satır yazımı ve ayrı relay yok
- ✘ Kaybolan mesaj hemen değil, yaklaşık 60–90 sn sonra yayınlanır
- ✘ Uzun bekleyen görev iki kez yayınlanabilir → tüketici idempotency'si zaten var ([ADR-0003](0003-at-least-once-delivery.md))
- ✘ Worker'ı yokken kaybolan mesaj, o stream'in okunmamış mesajları bitene kadar bekler

## Alternatifler
- **`outbox` tablosu + relay (ADR-0007):** aynı garanti, görev başına ek yazım ve ek bileşen.
- **Doğrudan XADD, tarama yok:** kayıp riski.
