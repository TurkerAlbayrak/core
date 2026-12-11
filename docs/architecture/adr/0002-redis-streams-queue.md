# ADR-0002: Kuyruk olarak Redis Streams

- **Durum:** Kabul edildi
- **Tarih:** 2026-12-08

## Bağlam
Node görevlerinin worker'lara dağıtılması, ack, çöken worker'ın görevlerinin devralınması ve öncelik gerekiyor. Redis zaten pub/sub, rate limit ve kilit için sistemde.

## Karar
Redis Streams + consumer group. `XREADGROUP` ile tüketim, `XACK` ile onay, pending entries list + `XAUTOCLAIM` ile kurtarma. Gecikmeli işler için sorted set. Engine, `TaskQueue` arayüzüne bağımlıdır; Redis bir implementasyondur.

## Sonuçlar
- ✔ Ek altyapı yok
- ✔ Çökme kurtarma yerleşik (pending list)
- ✔ Engine'in teslim semantiği üzerinde tam kontrol (Celery gibi bir çerçeveye gömülmez)
- ✘ Gecikmeli kuyruk, DLQ, öncelik elle yazılır
- ✘ Redis kalıcılığı sınırlı → doğruluk kaynağı PostgreSQL ([ADR-0007](0007-transactional-outbox.md))

## Alternatifler
- **RabbitMQ:** zengin yönlendirme, gecikmeli mesaj eklentisi; ama ek bileşen ve operasyon.
- **Celery:** hızlı başlangıç; ancak engine durum makinesi ve retry'ı kendi modelinde yönetmek ister, at-least-once ayrıntıları gizlenir.
- **PostgreSQL `SKIP LOCKED` kuyruğu:** basit ve işlemsel; ancak yüksek frekanslı polling DB'ye yük bindirir. Yedek seçenek olarak arayüz arkasında eklenebilir.
