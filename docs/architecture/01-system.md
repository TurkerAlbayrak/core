# 01 — Sistem Mimarisi

## Mimari stil

FlowCore **modüler monolith** olarak geliştirilir: tek repo, tek Python paketi (`flowcore`), sınırları net modüller. Çalışma zamanında ise aynı kod tabanından **dört ayrı süreç** başlatılır ve her biri bağımsız ölçeklenir:

| Süreç | Komut | Ölçekleme | Görev |
|---|---|---|---|
| `api` | `uvicorn flowcore.main:app` | Yatay (stateless) | REST + WebSocket girişi, auth, CRUD, trigger kabulü |
| `orchestrator` | `python -m flowcore.orchestrator` | Yatay (execution satır kilidiyle) | DAG ilerletme, durum geçişleri, outbox relay |
| `worker` | `python -m flowcore.worker` | Yatay (consumer group) | Node görevlerini çalıştırma |
| `scheduler` | `python -m flowcore.scheduler` | 1 aktif lider + yedek | Cron, gecikmeli işler, onay süre aşımları |

Gerekçe: [ADR-0001](adr/0001-modular-monolith.md).

## Bileşen görünümü

```mermaid
flowchart TB
    subgraph Clients
        UI[React UI]
        EXT[Harici sistemler<br/>webhook / API key]
    end

    subgraph API_Process[api süreci]
        GW[API Gateway<br/>FastAPI router'ları]
        AUTH[Auth & Workspace]
        WFM[Workflow Management]
        EXQ[Execution sorguları]
        WS[WebSocket hub]
    end

    subgraph Orch_Process[orchestrator süreci]
        ORCH[Execution Orchestrator]
        RELAY[Outbox Relay]
    end

    subgraph Worker_Process[worker süreçleri]
        W[Worker runner]
        REG[Node Registry]
    end

    subgraph Sched_Process[scheduler süreci]
        SCH[Cron & Delayed jobs]
    end

    PG[(PostgreSQL 16)]
    RS[(Redis 7<br/>Streams / ZSET / PubSub)]
    SB[Code Sandbox<br/>izole konteyner]

    UI -->|REST| GW
    UI <-->|WebSocket| WS
    EXT -->|webhook / REST| GW
    GW --> AUTH
    GW --> WFM
    GW --> EXQ
    GW -->|execution oluştur| PG
    AUTH --> PG
    WFM --> PG
    ORCH -->|FOR UPDATE| PG
    RELAY -->|XADD tasks| RS
    ORCH -->|XREADGROUP results| RS
    W -->|XREADGROUP tasks / XADD results| RS
    W --> REG
    W --> SB
    SCH -->|ZRANGEBYSCORE / lider kilidi| RS
    SCH --> PG
    ORCH -->|PUBLISH events| RS
    RS -->|SUBSCRIBE| WS
```

## Bileşen sorumlulukları

| Bileşen | Modül | Sorumluluk | Sahip olduğu veri |
|---|---|---|---|
| API Gateway | `flowcore.main`, `*/router.py` | HTTP/WS girişi, şema doğrulama, rate limit, response zarfı | — |
| Auth & Workspace | `modules/auth`, `modules/workspaces` | Kayıt, giriş, JWT, refresh rotation, API key, RBAC, workspace kapsamı | users, refresh_tokens, api_keys, workspaces, workspace_members |
| Workflow Management | `modules/workflows` | CRUD, değişmez sürümler, doğrulama, diff, branch, simülasyon | workflows, workflow_versions, workflow_environments |
| Node Registry | `modules/nodes` | Node tiplerinin kaydı, katalog, config şemaları | — (kod) |
| Execution Orchestrator | `modules/executions` | DAG derleme, hazır node tespiti, durum makinesi, retry kararı | executions, node_runs, outbox |
| Queue Manager | `modules/queue` | Kuyruk soyutlaması, Redis Streams, gecikmeli kuyruk, DLQ | Redis anahtarları |
| Worker | `modules/worker` | Görev tüketme, expression çözme, node çalıştırma, heartbeat | `fc:worker:*` |
| Scheduler | `modules/scheduler` | Cron tetikleme, gecikmeli işleri serbest bırakma, onay süre aşımı | schedules |
| Triggers | `modules/triggers` | Webhook (HMAC), HTTP event | webhooks |
| Approvals | `modules/approvals` | Onay kayıtları, karar API'si | approvals |
| Event Manager | `modules/events` | Execution olaylarını pub/sub ile yayma, WS'e iletme | — |
| Monitoring | `modules/monitoring` | Prometheus metrikleri, worker/kuyruk durumu, intelligence | — |
| Insights | `modules/insights` | Dashboard istatistikleri ve son aktiviteler (salt okunur) | — |
| Notification | `modules/notifications` | E-posta bildirimleri (SMTP) | — |

## Dağıtım görünümü (docker compose)

```mermaid
flowchart LR
    subgraph compose[docker compose ağı]
        web[frontend<br/>nginx :5173]
        api[api :8000<br/>x N]
        orch[orchestrator<br/>x N]
        worker[worker<br/>x N]
        wlong[worker-long<br/>x N]
        sched[scheduler<br/>x 2]
        pg[(postgres :5432)]
        redis[(redis :6379)]
        sandbox[sandbox runner]
        prom[prometheus]
        graf[grafana]
    end
    web --> api
    api --> pg & redis
    orch --> pg & redis
    worker --> pg & redis
    wlong --> pg & redis
    sched --> pg & redis
    worker --> sandbox
    prom --> api & orch & worker
    graf --> prom
```

## Kalite nitelikleri

| Nitelik | Hedef | Mekanizma |
|---|---|---|
| Güvenilirlik | Worker çökmesi execution'ı kaybettirmez | Kalıcı durum, XAUTOCLAIM, outbox |
| Tutarlılık | Bir node attempt'i en fazla bir kez "sonuçlanır" | `(execution_id, node_id, attempt)` unique, idempotent sonuç yazımı |
| Ölçeklenebilirlik | Worker sayısıyla doğrusal throughput | Consumer group, stateless worker |
| Güvenlik | Workspace'ler birbirini göremez | Her sorgu `workspace_id` filtreli, servis katmanında zorunlu |
| Gözlemlenebilirlik | Her log satırı request/execution ID taşır | structlog contextvars, Prometheus |
| Genişletilebilirlik | Yeni node çekirdeği değiştirmeden eklenir | Registry + `entry_points` |
