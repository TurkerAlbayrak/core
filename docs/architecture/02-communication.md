# 02 — Bileşenler Arası İletişim

## İletişim kanalları

| Kanal | Teknoloji | Yön | Kullanım | Garanti |
|---|---|---|---|---|
| Senkron | REST (JSON, HTTP/1.1) | UI/harici → api | CRUD, trigger, sorgu | İstek/yanıt |
| Asenkron görev | Redis Streams `fc:tasks:*` | orchestrator → worker | Node çalıştırma görevi | At-least-once (ack + pending list) |
| Asenkron sonuç | Redis Streams `fc:results` | worker → orchestrator | Node sonucu | At-least-once |
| Gecikmeli iş | Redis ZSET `fc:delayed` | orchestrator/scheduler | Retry backoff, wait node | Scheduler taşıyana kadar kalıcı |
| Olay yayını | Redis Pub/Sub `fc:events:{ws}` | orchestrator → api → UI | Canlı izleme | Best-effort (kaçan olay DB'den okunur) |
| Gerçek zaman | WebSocket | api → UI | Execution/node durum değişimi | Best-effort |
| Kalıcı durum | PostgreSQL | hepsi | Tek doğruluk kaynağı | ACID |

**Kural:** Redis yalnızca *taşıma*dır; doğruluk kaynağı PostgreSQL'dir. Redis tamamen silinse bile bekleyen işler `executions` ve `node_runs` tablolarından yeniden üretilebilir ([ADR-0012](adr/0012-node-runs-as-outbox.md)).

## Mesaj formatları

**Task** (`fc:tasks:{priority}`):
```json
{
  "v": 1,
  "task_id": "0190f3…",
  "execution_id": "0190f2…",
  "workspace_id": "0190a1…",
  "node_id": "fetch",
  "attempt": 2,
  "workflow_version_id": "0190b7…",
  "deadline_ms": 30000,
  "enqueued_at": "2026-12-15T10:00:00Z"
}
```
Node input'u mesaja **gömülmez**; worker, `node_runs` ve ata çıktılarından okur (mesaj küçük kalır, büyük veri Redis'e taşınmaz).

**Result** (`fc:results`):
```json
{
  "v": 1,
  "task_id": "0190f3…",
  "execution_id": "0190f2…",
  "node_id": "fetch",
  "attempt": 2,
  "status": "succeeded",
  "error": null,
  "worker_id": "worker-7f2c",
  "duration_ms": 412
}
```
Çıktının kendisi worker tarafından doğrudan `node_runs.output`'a yazılır; result mesajı yalnızca orchestrator'ı uyandırır.

**Event** (`fc:events:{workspace_id}`):
```json
{ "type": "node.succeeded", "execution_id": "…", "node_id": "fetch", "at": "…" }
```
Olay tipleri: `execution.started|succeeded|failed|waiting|cancelled`, `node.queued|running|succeeded|failed|skipped|waiting`.

## Akış 1 — Manuel çalıştırma (mutlu yol)

```mermaid
sequenceDiagram
    autonumber
    participant UI
    participant API as api
    participant DB as PostgreSQL
    participant O as orchestrator
    participant R as Redis
    participant W as worker

    UI->>API: POST /workflows/{id}/execute (Idempotency-Key)
    API->>DB: INSERT executions (pending) + outbox(control: execution.start)
    API-->>UI: 202 Accepted {execution_id}
    O->>R: relay XADD fc:control, XREADGROUP orchestrators
    O->>DB: BEGIN, SELECT execution FOR UPDATE
    O->>DB: hazır node_runs → queued + outbox(task)
    O->>DB: COMMIT
    O->>R: XADD fc:tasks:default (relay)
    O->>R: PUBLISH node.queued
    W->>R: XREADGROUP workers
    W->>DB: node_run → running (attempt kontrolü)
    W->>W: input hazırla, execute (timeout)
    W->>DB: node_run.output yaz, status=succeeded
    W->>R: XADD fc:results
    W->>R: XACK fc:tasks:default
    O->>R: XREADGROUP orchestrators
    O->>DB: BEGIN, FOR UPDATE, sonraki hazır node'lar, COMMIT
    O->>R: XACK fc:results
    Note over O: Tüm node'lar terminal → execution succeeded
    O->>R: PUBLISH execution.succeeded
```

## Akış 2 — Retry

```mermaid
sequenceDiagram
    participant W as worker
    participant DB as PostgreSQL
    participant R as Redis
    participant O as orchestrator
    participant S as scheduler

    W->>DB: node_run(attempt=1) failed, error.kind=transient
    W->>R: XADD fc:results
    O->>DB: retry politikası: attempt < max → node_run(attempt=2, pending)
    O->>R: ZADD fc:delayed score=now+backoff
    S->>R: ZRANGEBYSCORE fc:delayed -inf now
    S->>R: XADD fc:tasks:default + ZREM (Lua, atomik)
    Note over W: attempt=2 normal akışla işlenir
```

## Akış 3 — Worker çökmesi

```mermaid
sequenceDiagram
    participant W1 as worker-1
    participant W2 as worker-2
    participant R as Redis
    participant DB as PostgreSQL

    W1->>R: XREADGROUP (task T)
    W1->>DB: node_run running, worker_id=w1
    Note over W1: Süreç ölür, ack yok
    Note over R: T pending list'te kalır, heartbeat TTL dolar
    W2->>R: XAUTOCLAIM min-idle=lease
    R-->>W2: T
    W2->>DB: node_run.worker_id=w2, yeniden çalıştır
    W2->>R: XADD fc:results + XACK
```

## Akış 4 — Canlı izleme

```mermaid
sequenceDiagram
    participant UI
    participant API as api (WS hub)
    participant R as Redis
    participant O as orchestrator

    UI->>API: WS /ws, ilk mesajda access token
    API->>API: token + workspace üyeliği doğrula
    API-->>UI: ready
    Note over API,R: Her API süreci tek bağlantıyla PSUBSCRIBE fc:events:* dinler
    O->>R: PUBLISH node.running (commit'ten sonra)
    R-->>API: event
    API-->>UI: event (JSON)
    UI->>API: GET /executions/{id} ve /nodes
    Note over UI: Bağlantı kopup geri gelince de tam durumu çeker
```

## Zaman aşımı ve hata sınırları

| Çağrı | Timeout | Hata durumunda |
|---|---|---|
| REST isteği | 30 sn (sunucu) | 504, request_id ile log |
| DB sorgusu | 10 sn statement_timeout | İşlem rollback, mesaj ack edilmez → tekrar işlenir |
| Redis komutu | 2 sn | Exponential retry (3 kez), sonra süreç sağlıksız → `/ready` false |
| Node execute | Node config / varsayılan 60 sn | `asyncio.timeout` → transient hata |
| Task lease | 2 × heartbeat aralığı + node timeout | XAUTOCLAIM ile devralınır |
