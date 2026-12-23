# 05 — Worker & Queue Mimarisi

## Kuyruk soyutlaması

Engine Redis'i doğrudan tanımaz; `modules/queue/base.py` arayüzünü kullanır. Redis Streams ilk ve tek implementasyondur; arayüz ileride RabbitMQ/SQS eklenebilmesi için vardır ([ADR-0002](adr/0002-redis-streams-queue.md)).

```python
class TaskQueue(Protocol):
    async def publish(self, stream: str, msg: Message) -> str: ...
    async def consume(self, stream: str, group: str, consumer: str,
                      count: int, block_ms: int) -> list[Delivery]: ...
    async def ack(self, stream: str, group: str, delivery_id: str) -> None: ...
    async def pending(self, stream: str, group: str,
                      min_idle_ms: int, count: int) -> list[Pending]: ...
    async def claim(self, stream: str, group: str, consumer: str,
                    pending: Sequence[Pending], min_idle_ms: int) -> list[Delivery]: ...
    async def schedule(self, msg: Message, run_at: datetime) -> None: ...   # gecikmeli
    async def dead_letter(self, delivery: Delivery, reason: str) -> None: ...
```

## Redis yapıları

| Anahtar | Tip | Consumer group | Açıklama |
|---|---|---|---|
| `fc:tasks:high` | Stream | `workers` | Yüksek öncelikli node görevleri |
| `fc:tasks:default` | Stream | `workers` | Normal görevler |
| `fc:tasks:long` | Stream | `workers-long` | `long_running` node'lar (ayrı havuz) |
| `fc:results` | Stream | `orchestrators` | Worker sonuçları |
| `fc:control` | Stream | `orchestrators` | execution.start, approval.decided, cancel |
| `fc:delayed` | Sorted set | — | score = epoch ms; retry, wait, timeout |
| ~~`fc:dlq`~~ | — | — | DLQ PostgreSQL'de `dead_letters` tablosunda tutulur (aşağıya bakın) |
| `fc:worker:{id}` | Hash, TTL 15 sn | — | Heartbeat: rol, havuz, sürüm, capacity, in_flight, cpu, mem (id = `host:pid`) |
| `fc:workers` | Sorted set | — | Worker ve orchestrator id'leri, skor = son heartbeat (ms); bir günden eski olanlar silinir |
| `fc:cancel:{execution_id}` | String, TTL | — | İptal sinyali |
| `fc:lock:scheduler` | String (SET NX PX) | — | Scheduler lider kilidi |
| `fc:events:{workspace_id}` | Pub/Sub | — | UI olayları |

Stream'ler `MAXLEN ~ 100000` ile sınırlanır. Bu sınır yalnızca Redis belleğini korur: aşıldığında en eski girdiler, okunmamış ya da ack'lenmemiş olsalar bile kırpılır. Sınır beklenen birikimin çok üstünde tutulur; stream sınıra ulaşınca `stream_at_max_length` uyarısı loglanır (stream başına dakikada en fazla bir kez).

## Worker yaşam döngüsü

```mermaid
flowchart TD
    A[Başlat] --> B[Kayıt: SADD fc:workers<br/>HSET fc:worker:id + EXPIRE]
    B --> C{Kapanış sinyali?}
    C -- hayır --> D{Boş kapasite var mı?}
    D -- hayır --> C
    D -- evet --> E[XREADGROUP<br/>high, sonra default<br/>BLOCK 2s]
    E -- mesaj yok --> F[XPENDING + XCLAIM<br/>sahibi ölmüş görevler]
    F --> C
    E -- mesaj --> G[node_run yükle]
    F -- mesaj --> G
    G --> H{attempt eşleşiyor ve<br/>durum queued/running?}
    H -- hayır, bayat --> I[XACK, atla]
    I --> C
    H -- evet --> J[node_run running<br/>worker_id = self]
    J --> K[Input hazırla<br/>expression çöz]
    K --> L[execute + timeout]
    L --> M[output / error yaz]
    M --> N[XADD fc:results]
    N --> O[XACK]
    O --> C
    C -- evet --> P[Yeni görev alma<br/>eldekileri bitir max 30s]
    P --> Q[SREM, DEL heartbeat, çık]
```

- **Eşzamanlılık:** worker tek süreçte `asyncio` ile `concurrency` (varsayılan 10) görev çalıştırır. CPU-yoğun node'lar `long` havuzuna yönlendirilir ve process pool kullanır.
- **Heartbeat:** 5 sn'de bir `HSET` + `EXPIRE 15`. Heartbeat'i olmayan worker `GET /api/v1/system/workers`'da `offline` görünür.
- **Lease:** okuyucu 5 sn'de bir grubun en az 15 sn (heartbeat TTL'i) ack'lenmemiş mesajlarını `XPENDING` ile listeler; sahibinin heartbeat'i yoksa (ya da sahibi kendisiyse ve mesajı şu an işlemiyorsa) `XCLAIM` ile alır. `XAUTOCLAIM` yerine bu yol seçildi: süreye bakan `XAUTOCLAIM`, timeout'u uzun bir node'u çalıştıran canlı worker'ın görevini de alırdı. İki okuyucu aynı mesajı isterse `XCLAIM`'in `min_idle` kontrolü yalnızca birine verir.
- **Devralma:** devralınan görevin node run'ı `running` ise aynı attempt yeni worker'da baştan çalışır (`worker_id` güncellenir, `idempotency_key` aynı kalır). Teslim sayısı 3'ü aşan görev çalıştırılmaz; `transient` hata olarak kaydedilir, böylece retry politikası ve DLQ devreye girer (worker'ı her seferinde düşüren zehirli görev sonsuza dek dönmez).
- **Bayat görev kontrolü:** worker görevi almadan önce `node_runs` satırının `attempt`'i ve durumu mesajla eşleşiyor mu bakar; eşleşmiyorsa (iptal, daha yeni attempt, zaten tamamlanmış; devralma değilse `running`) ack'leyip atlar.

## Teslim garantisi ve idempotency

FlowCore **at-least-once** teslim eder ([ADR-0003](adr/0003-at-least-once-delivery.md)). Aynı görevin iki kez çalıştırılabileceği durumlar:

| Durum | Önlem |
|---|---|
| Worker execute bitirdi, ack'ten önce öldü | Sonuç yazımı `UPDATE … WHERE status = 'running' AND attempt = :a`; ikinci çalıştırma yazmaya çalışınca 0 satır → sonucu yok sayar |
| Result mesajı iki kez işlendi | Orchestrator `node_runs.handled_at` dolu ise yok sayar |
| Trigger iki kez geldi (webhook tekrarı) | `executions (workspace_id, idempotency_key)` unique |
| Yan etkili node (HTTP POST, e-posta) iki kez çalıştı | Node'a `ctx.idempotency_key = f"{execution_id}:{node_id}:{attempt}"` verilir; destekleyen sistemlere header olarak iletilir. Garanti edilemeyen durumlar belgelenir |

## Retry, gecikmeli kuyruk ve DLQ

```mermaid
flowchart LR
    F[node failed] --> C{error.kind}
    C -- transient --> R{Deneme hakkı kaldı mı?}
    C -- permanent / user --> X[execution failed]
    R -- evet --> Z[ZADD fc:delayed<br/>now + backoff]
    R -- hayır --> D[INSERT dead_letters]
    D --> X
    Z --> S[scheduler: zamanı gelenleri<br/>Lua ile ZREM + XADD]
    S --> T[fc:tasks:*]
```

- Gecikmeli kuyruğu taşıyan Lua betiği `ZRANGEBYSCORE` + `ZREM` + `XADD`'i atomik yapar; iki scheduler aynı işi iki kez taşıyamaz.
- Taşıma işini scheduler servisi 500 ms'de bir yapar (Gün 10'da geçici olarak her API sürecindeydi). Skor ve "şimdi" Redis'in saatinden (`TIME`) okunur.
- **DLQ kaydı:** `dead_letters` tablosu (PostgreSQL), node run'ı `failed` yapan transaction'da yazılır: sebep (`retries_exhausted` | `engine_error`), son hata, node'un tüm attempt'lerinin özeti, son worker, zaman. Redis stream yerine tablo seçildi: kayıtlar workspace kapsamlı listelenir, stream kırpmasından (`MAXLEN`) etkilenmez ve execution ile ilişkilidir. `GET /dlq` listeler; `POST /dlq/{id}/requeue` execution'ı retry eder (yeni attempt'ler, kayıt `requeued`); `DELETE /dlq/{id}` kaydı kapatır (`closed`).
- `permanent` / `user` hatalar DLQ'ya girmez: tekrar denense aynı şekilde düşer; execution'ın `error` alanı ve node run'lar yeterli kayıttır.
- **Zehirli mesaj:** ayrıştırılamayan mesaj doğrudan DLQ'ya gider, worker'ı çökertmez.

## Öncelik ve adil dağıtım

- Önceliği 5 ve üstü olan execution'ların görevleri `high`'a, `long_running` node tipleri `long`'a, diğerleri `default`'a gider.
- Worker her döngüde önce `high`'tan beklemeden okur; boşsa `default`'tan okur ve yalnızca orada `BLOCK` ile bekler (bekleme sırasında gelen `high` mesajı en fazla bir okuma süresi, 2 sn, gecikir). Açlığı önlemek için her 10 okumadan 1'i `default`'tan başlar.
- `long` şeridini yalnızca `FLOWCORE_WORKER_POOL=long` ile başlayan worker'lar (`workers-long` grubu) okur.
- Workspace kotası (Faz 5): orchestrator, workspace'in `running` execution sayısı `concurrency_limit`'e ulaştıysa yeni execution'ı `pending`'de tutar; biri bittiğinde sıradakini başlatır.

## Scheduler

- Lider seçimi: `SET fc:lock:scheduler <id> NX PX 10000`, her 3 sn yenilenir (yalnızca sahibi yenileyebilir — Lua). Lider ölürse ≤ 10 sn içinde yedek devralır.
- Görevler (yalnızca lider):
  - `fc:delayed` taşıma (her 500 ms)
  - Cron (her 1 sn): `enabled AND next_run_at <= now()` satırları `FOR UPDATE SKIP LOCKED` ile alınır → aktif workflow ise execution oluştur (idempotency_key = `schedule:{id}:{planlanan_zaman}`) → `next_run_at` = şimdiden sonraki ilk zaman (kaçan çalıştırmalar tekrar oynatılmaz) → commit sonrası `fc:control`'e `execution.start`
  - Onay süre aşımı: `approvals.status = pending AND expires_at <= now()`
  - Yayımlanmamış iş taraması (her 30 sn): 60 sn'den uzun süredir `pending` execution'lar ve `queued` node run'lar yeniden yayımlanır; hedef stream'de okunmamış mesaj varken yayımlanmaz ([ADR-0012](adr/0012-node-runs-as-outbox.md))

## Ölçekleme

| Bileşen | Nasıl | Sınır |
|---|---|---|
| worker | `docker compose up --scale worker=N` | Redis throughput, DB bağlantı havuzu |
| worker-long | Ayrı servis, ayrı ölçek | — |
| orchestrator | N kopya, consumer group paylaşımı | Execution satır kilidi çakışması (aynı execution) |
| scheduler | 2 kopya (aktif/yedek) | Tek aktif |

Otomatik ölçekleme kapsam dışıdır; `GET /api/v1/system/queues` kuyruk uzunluğu ve bekleme süresi metriği sağlar, ölçekleme kararı için temel oluşturur.
