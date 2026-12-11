# FlowCore — Implementation Plan

Bu belge FlowCore'un **nasıl** inşa edileceğini tanımlar: teknik kararlar, modül sınırları, veri modeli, çekirdek algoritmalar, iş paketleri ve her paketin kabul kriterleri. **Ne zaman** yapılacağı [ROADMAP.md](ROADMAP.md)'dedir; bu belge her ROADMAP gününü uygulanabilir adımlara böler.

| | |
|---|---|
| Süre | 23 iş günü · 8 Aralık 2026 – 8 Ocak 2027 |
| Repo | `github.com/TurkerAlbayrak/core` |
| Geliştirici | Türker Albayrak |
| Staj sorumlusu / reviewer | Berkay Çaltı (`berkaycalti`, GitHub collaborator — Write, PR onayı) |
| Durum | Taslak — Gün 1 sonunda mimari onayıyla kesinleşir |

---

## İçindekiler

1. [Hedef ve kapsam](#1-hedef-ve-kapsam)
2. [Çalışma modeli ve iş birliği](#2-çalışma-modeli-ve-iş-birliği)
3. [Temel teknik kararlar](#3-temel-teknik-kararlar)
4. [Klasör yapısı](#4-klasör-yapısı)
5. [Veri modeli](#5-veri-modeli)
6. [Workflow tanım formatı](#6-workflow-tanım-formatı)
7. [Node sistemi](#7-node-sistemi)
8. [Execution engine](#8-execution-engine)
9. [Queue ve worker tasarımı](#9-queue-ve-worker-tasarımı)
10. [API tasarımı](#10-api-tasarımı)
11. [Frontend tasarımı](#11-frontend-tasarımı)
12. [Test stratejisi](#12-test-stratejisi)
13. [Faz faz iş paketleri](#13-faz-faz-iş-paketleri)
14. [Riskler ve önlemler](#14-riskler-ve-önlemler)
15. [Açık sorular](#15-açık-sorular)

---

## 1. Hedef ve kapsam

**Hedef:** Workflow'ları DAG olarak tanımlayan, dağıtık worker'larda güvenilir şekilde çalıştıran, görsel editörü ve gelişmiş hata ayıklama özellikleri olan bir orkestrasyon platformu.

**Başarı ölçütleri (staj sonu):**

- `docker compose up` ile tüm sistem tek komutta ayağa kalkar
- Arayüzden oluşturulan workflow, birden fazla worker'da çalışır; bir worker öldürüldüğünde execution kaldığı yerden tamamlanır
- Retry, timeout, DLQ, idempotency integration testleriyle kanıtlanmış
- En az bir gelişmiş özellik (Time Travel, HITL, Version Control) uçtan uca çalışır
- Backend coverage ≥ %80 (engine ve queue modüllerinde ≥ %90)
- Eksik veya mock kısımlar `docs/KNOWN_GAPS.md`'de açıkça listelenir

**Kapsam dışı:** çok kiracılı faturalandırma, Kubernetes dağıtımı, otomatik worker ölçeklendirme (yalnızca tasarım), üçüncü parti OAuth entegrasyonları.

**Öncelik sırası** (zaman daralırsa bu sırayla korunur):
1. Çekirdek engine + dağıtık işleme (Faz 1–3)
2. Görsel editör (Faz 4)
3. Gelişmiş özellikler (Faz 5) — kendi içinde: HITL > Time Travel > Version Control > Simulation > Resource-aware
4. Entegrasyon node çeşitliliği

---

## 2. Çalışma modeli ve iş birliği

### Roller

| Rol | Kişi | Sorumluluk |
|---|---|---|
| Geliştirici | Türker | Tasarım, geliştirme, test, dokümantasyon, günlük rapor |
| Staj sorumlusu / reviewer | Berkay Çaltı (`berkaycalti`) | PR incelemesi ve onayı, mimari geri bildirim, faz sonu değerlendirme |

### GitHub kurulumu (Gün 1–2)

- `berkaycalti` repoya **collaborator** (Write) olarak eklenir
- `main` branch koruması:
  - PR zorunlu, en az **1 onay**
  - CI (`lint`, `typecheck`, `test`) zorunlu status check
  - Linear history (rebase merge), force push kapalı
- `.github/CODEOWNERS` → tüm dosyalar için reviewer otomatik atanır
- `.github/pull_request_template.md`: ne / neden / nasıl test edildi / bilinen eksikler
- Issue şablonları: `feature`, `bug`, `task`
- **Milestone'lar:** her faz bir milestone (`Faz 0 — Mimari`, …, `Faz 6 — Production`)
- **Label'lar:** `area:api`, `area:engine`, `area:queue`, `area:worker`, `area:frontend`, `area:infra`, `area:docs`, `type:feat`, `type:bug`, `type:debt`, `priority:high`
- **GitHub Projects** panosu: `Backlog → Today → In Progress → In Review → Done`

### Günlük akış

```
09:00  Günün ROADMAP maddesi → issue'lar Today kolonuna
       Branch: feat/<kapsam>
       Atomik commit'ler (her biri derlenir, testleri geçer)
~16:00 PR açılır → CI yeşil → reviewer atanır
       Review yorumları ayrı commit ile düzeltilir (fixup yok, geçmiş okunur kalır)
       Onay → rebase merge → branch silinir
~17:15 Gün sonu rutini (ROADMAP.md): teknik inceleme + staj defteri
```

**PR kuralları:**
- Bir PR ≤ ~600 satır değişiklik; büyükse bölünür (ör. model + migration ayrı PR, endpoint ayrı PR)
- PR açıklamasında demo komutu (curl / ekran görüntüsü)
- Reviewer gün içinde dönemezse PR açık kalır; ertesi günün işi `main`'den yeni branch'te başlar. Bekleyen PR'a bağımlıysa o branch'in üzerine açılır (stacked PR)

**Haftalık:** Cuma gün sonu kısa senkron — haftanın demo'su, plan/gerçekleşen karşılaştırması, ertesi hafta riskleri.

---

## 3. Temel teknik kararlar

Her karar `docs/architecture/adr/` altında ADR olarak kayıt altına alınır (Gün 1).

| # | Karar | Seçim | Gerekçe | Alternatif |
|---|---|---|---|---|
| ADR-001 | Mimari stil | Modüler monolith, ayrı süreçler (api, orchestrator, worker, scheduler) | Tek kod tabanı, bağımsız ölçekleme | Mikroservis — operasyonel yük çok fazla |
| ADR-002 | Queue | Redis Streams + consumer group | Ack, pending list, `XAUTOCLAIM` ile çökme kurtarma; ek altyapı yok | RabbitMQ, Celery — ek bileşen, engine kontrolü azalır |
| ADR-003 | Teslim garantisi | At-least-once + idempotency | Exactly-once dağıtık sistemde dürüstçe vaat edilemez | — |
| ADR-004 | Kimlikler | UUIDv7 | Zaman sıralı, index dostu, tahmin edilemez | Serial ID — workspace sızıntısı riski |
| ADR-005 | Workflow tanımı | JSONB, değişmez `workflow_versions` snapshot | Execution her zaman çalıştığı sürüme bağlı | Normalize node/edge tabloları — sürümleme zorlaşır |
| ADR-006 | Orchestrator eşzamanlılığı | Execution başına `SELECT … FOR UPDATE` satır kilidi | Birden fazla orchestrator aynı execution'ı bozmaz | Tek orchestrator — SPOF |
| ADR-007 | Kuyruğa yazma | Transactional outbox (`outbox` tablosu → relay) | DB commit ile kuyruk yazımı arasında kayıp olmaz | Doğrudan XADD — commit sonrası çökme = kayıp görev |
| ADR-008 | Expression dili | Kısıtlı JSONPath benzeri `{{ $node.<id>.output.<yol> }}` | Güvenli, `eval` yok | Jinja / Python eval — güvenlik riski |
| ADR-009 | Auth | JWT access (15 dk) + opak refresh token (DB'de hash, rotation) | Refresh iptal edilebilir | Sadece JWT — iptal edilemez |
| ADR-010 | Sandbox | Ayrı Docker konteyneri, ağ kapalı, CPU/RAM/süre limiti | Kullanıcı kodu ana süreçten izole | Subprocess — izolasyon yetersiz |
| ADR-011 | Frontend tipleri | OpenAPI → `openapi-typescript` | Backend ile tip uyumu otomatik | Elle yazılmış tipler |

---

## 4. Klasör yapısı

```
core/
├── backend/
│   ├── pyproject.toml              # uv, ruff, mypy, pytest ayarları
│   ├── alembic/                    # migration'lar
│   ├── src/flowcore/
│   │   ├── main.py                 # FastAPI app factory
│   │   ├── config.py               # pydantic-settings
│   │   ├── core/                   # paylaşılan altyapı
│   │   │   ├── db.py               # async engine, session, Base
│   │   │   ├── logging.py          # structlog, request/execution ID korelasyonu
│   │   │   ├── errors.py           # hata hiyerarşisi + handler'lar
│   │   │   ├── responses.py        # response zarfı, cursor pagination
│   │   │   ├── security.py         # hash, JWT, AES-GCM
│   │   │   └── redis.py
│   │   ├── modules/
│   │   │   ├── auth/               # models, schemas, service, router, deps
│   │   │   ├── workspaces/
│   │   │   ├── workflows/          # CRUD, versions, validation, diff, simulation
│   │   │   ├── nodes/
│   │   │   │   ├── base.py         # Node arayüzü
│   │   │   │   ├── registry.py
│   │   │   │   └── builtin/        # logic/, data/, integration/, trigger/
│   │   │   ├── executions/
│   │   │   │   ├── dag.py          # derleme, topolojik sıralama
│   │   │   │   ├── state.py        # durum makineleri
│   │   │   │   ├── expressions.py
│   │   │   │   ├── orchestrator.py
│   │   │   │   └── router.py
│   │   │   ├── queue/              # base.py, redis_streams.py, delayed.py, dlq.py, outbox.py
│   │   │   ├── worker/             # __main__.py, runner.py, heartbeat.py
│   │   │   ├── scheduler/          # __main__.py, cron.py, leader.py
│   │   │   ├── triggers/           # webhook, http event
│   │   │   ├── approvals/
│   │   │   ├── events/             # pub/sub, websocket
│   │   │   └── monitoring/         # metrics, intelligence
│   └── tests/
│       ├── unit/
│       ├── integration/            # gerçek Postgres + Redis
│       └── e2e/                    # compose üzerinde senaryolar
├── frontend/
│   ├── src/
│   │   ├── api/                    # üretilmiş tipler + istemci
│   │   ├── features/               # auth, dashboard, editor, executions, workers, versions, approvals
│   │   ├── components/             # ortak UI
│   │   └── lib/
│   └── package.json
├── sandbox/                        # code node runner imajı
├── deploy/
│   ├── docker-compose.yml
│   ├── prometheus/
│   └── grafana/
├── docs/
│   ├── ROADMAP.md
│   ├── implementation_plan.md
│   ├── KNOWN_GAPS.md
│   └── architecture/
│       ├── 01-system.md … 08-risks.md
│       └── adr/
└── .github/
    ├── workflows/ci.yml
    ├── CODEOWNERS
    └── pull_request_template.md
```

**Modül kuralı:** bir modül başka bir modülün yalnızca `service` katmanını çağırır; başka modülün `models`'ına doğrudan sorgu atmaz. `import-linter` ile CI'da zorlanır (Gün 2).

---

## 5. Veri modeli

Tüm tablolarda `id UUID (v7)`, `created_at`, `updated_at timestamptz`. Workspace'e ait her tabloda `workspace_id` + index.

| Tablo | Önemli alanlar | Not |
|---|---|---|
| `users` | email (unique), password_hash, is_active | Argon2id |
| `refresh_tokens` | user_id, token_hash, family_id, expires_at, revoked_at | Rotation + yeniden kullanım tespiti (family iptali) |
| `api_keys` | workspace_id, prefix, key_hash, scopes, last_used_at | Ham anahtar yalnızca oluşturulurken gösterilir |
| `workspaces` | name, slug, concurrency_limit | |
| `workspace_members` | workspace_id, user_id, role | (workspace_id, user_id) unique |
| `workflows` | workspace_id, name, active_version_id, is_active | |
| `workflow_versions` | workflow_id, number, branch, parent_version_id, definition JSONB, checksum | **Değişmez**; update = yeni satır |
| `workflow_environments` | workflow_id, env (dev/staging/prod), version_id | Faz 5 |
| `executions` | workspace_id, workflow_version_id, status, trigger_type, idempotency_key, input JSONB, parent_execution_id, started_at, finished_at | (workspace_id, idempotency_key) unique |
| `node_runs` | execution_id, node_id, attempt, status, input JSONB, output JSONB, error JSONB, worker_id, started_at, finished_at | (execution_id, node_id, attempt) unique — idempotency anahtarı |
| `outbox` | topic, payload JSONB, published_at | ADR-007 |
| `approvals` | execution_id, node_id, status, decided_by, decided_at, expires_at | |
| `credentials` | workspace_id, type, ciphertext, nonce | AES-GCM |
| `webhooks` | workflow_id, path_token, secret_hash | |
| `schedules` | workflow_id, cron, next_run_at, enabled | |
| `audit_logs` | workspace_id, actor_id, action, target, metadata JSONB | Append-only |

ER diyagramı Gün 1'de `docs/architecture/03-er.md` içinde Mermaid `erDiagram` olarak çizilir.

---

## 6. Workflow tanım formatı

```json
{
  "schema_version": 1,
  "nodes": [
    { "id": "trigger", "type": "trigger.manual", "config": {} },
    { "id": "fetch", "type": "integration.http_request",
      "config": { "method": "GET", "url": "https://api.example.com/orders" },
      "retry": { "max_attempts": 3, "backoff": "exponential" },
      "timeout_seconds": 30 },
    { "id": "check", "type": "logic.if",
      "config": { "condition": "{{ $node.fetch.output.status }} == 200" } },
    { "id": "notify", "type": "integration.smtp_email", "config": { "...": "..." } }
  ],
  "edges": [
    { "from": "trigger", "to": "fetch" },
    { "from": "fetch", "to": "check" },
    { "from": "check", "from_port": "true", "to": "notify" }
  ],
  "ui": { "positions": { "trigger": [0, 0], "fetch": [240, 0] } }
}
```

**Doğrulama kuralları (`workflows/validation.py`):**
- Node id'leri benzersiz, tipleri registry'de kayıtlı
- Tam olarak bir trigger node
- Döngü yok (Loop node kendi alt akışını içerir, kenar döngüsü değildir)
- Kenarlar var olan node/port'lara işaret eder
- `config`, node'un config şemasına uyar
- Expression'lar yalnızca o node'un atalarına referans verir

---

## 7. Node sistemi

```python
class Node(ABC, Generic[ConfigT, InputT, OutputT]):
    type: ClassVar[str]                     # "logic.if"
    category: ClassVar[NodeCategory]
    config_model: ClassVar[type[ConfigT]]   # Pydantic → JSON Schema
    output_ports: ClassVar[tuple[str, ...]] = ("main",)
    default_timeout: ClassVar[int] = 60
    long_running: ClassVar[bool] = False    # uzun iş havuzuna yönlendirilir

    def validate(self, config: ConfigT) -> list[ValidationIssue]: ...
    async def execute(self, ctx: NodeContext, items: list[Item]) -> NodeResult: ...
    def classify_error(self, exc: Exception) -> ErrorKind: ...   # transient / permanent / user
```

- `NodeResult`: port bazında çıktı item'ları (`{"true": [...], "false": [...]}`) + metadata
- `NodeContext`: execution/node id, attempt, credential erişimi, logger, iptal sinyali
- **Registry:** `@register_node` dekoratörü + `entry_points` (`flowcore.nodes`) ile plugin olarak dış paketlerden yükleme
- `GET /api/v1/nodes` katalogu registry'den üretir (tip, kategori, config JSON Schema, portlar)

---

## 8. Execution engine

### Durum makineleri

```
Execution:  pending → running → succeeded
                             ↘ failed
                             ↘ waiting ⇄ running    (approval / wait node)
                             ↘ cancelled

NodeRun:    pending → queued → running → succeeded
                                       ↘ failed → (retry) yeni attempt satırı
                                       ↘ waiting
            pending → skipped
```

Geçersiz geçişler `IllegalTransition` fırlatır; geçiş tablosu tek yerde (`state.py`), %100 birim testli.

### Orchestrator döngüsü

```
on execution_started(exec) / on node_result(exec, node, result):
    BEGIN; SELECT executions WHERE id = exec FOR UPDATE
    node_run sonucunu yaz (idempotent: aynı (exec,node,attempt) ikinci kez gelirse yok say)
    if failed and retry kaldı:
        yeni attempt → delayed queue (backoff + jitter)
    elif failed:
        execution = failed; downstream = skipped; DLQ'ya kayıt
    else:
        seçilmeyen portların alt ağacını skipped olarak yay
        ready = tüm ebeveynleri terminal ve en az biri succeeded olan node'lar
        for n in ready: node_run(pending→queued) + outbox(task)
    tüm node'lar terminal ise execution = succeeded/failed
    COMMIT
outbox relay: published_at IS NULL satırları → XADD → published_at = now()
```

- **Paralellik:** bağımsız node'lar aynı anda kuyruğa düşer; worker sayısı paralelliği belirler
- **Merge:** tüm gelen kenarlar terminal olana kadar beklenir; `skipped` kenarlar beklemeyi bitirir
- **Expression çözümleme:** worker tarafında, node'un `input`'u hazırlanırken; çözülen input `node_runs.input`'a yazılır (Time Travel için)

### Faz 2 vs Faz 3

Gün 7'de orchestrator node'ları **in-process** (`asyncio.TaskGroup`) çalıştırır; aynı `TaskDispatcher` arayüzü Gün 9'da `QueueDispatcher` ile değiştirilir. Engine kodu değişmez.

---

## 9. Queue ve worker tasarımı

### Redis anahtarları

| Anahtar | Tip | Amaç |
|---|---|---|
| `fc:tasks:high` / `fc:tasks:default` / `fc:tasks:long` | Stream | Görevler, consumer group `workers` |
| `fc:results` | Stream | Worker sonuçları, consumer group `orchestrators` |
| `fc:delayed` | Sorted set | Retry ve wait; score = çalışma zamanı |
| `fc:dlq` | Stream | Tükenen görevler |
| `fc:worker:{id}` | Hash + TTL | Heartbeat, kapasite, CPU/RAM |
| `fc:lock:scheduler` | String (SET NX PX) | Scheduler lider kilidi |
| `fc:events:{workspace_id}` | Pub/Sub | Canlı UI olayları |

### Worker yaşam döngüsü

1. Kayıt: `fc:worker:{id}` (TTL 15 sn, her 5 sn yenilenir)
2. `XREADGROUP` (önce `high`, sonra `default`; `long` ayrı havuz)
3. Görev → `node_runs` durumunu `running` yap (attempt eşleşmiyorsa görev bayat, ack + atla)
4. Timeout ile `execute` → sonucu `fc:results`'a yaz → `XACK`
5. **Kurtarma:** her worker periyodik `XAUTOCLAIM min-idle=lease` ile ölü worker'ların görevlerini devralır
6. Graceful shutdown: SIGTERM → yeni görev alma, eldekini bitir, çık

### Hata sınıflandırması → strateji

| Tür | Örnek | Strateji |
|---|---|---|
| Transient | timeout, 5xx, bağlantı hatası | Exponential backoff + jitter, `max_attempts` |
| Permanent | 4xx, şema hatası | Retry yok → fail → DLQ |
| User | yanlış config, expression hatası | Retry yok, kullanıcıya anlaşılır mesaj |

---

## 10. API tasarımı

**Kurallar:** `/api/v1` öneki · response zarfı `{ "data": ..., "meta": ... }` · hata `{ "error": { "code", "message", "details", "request_id" } }` · cursor pagination (`?cursor=&limit=`) · workspace kapsamı path ile: workspace'e ait uçlar `/workspaces/{ws}/…` altındadır (tablo kısalık için öneki yazmaz).

| Grup | Endpoint'ler | Gün |
|---|---|---|
| Sistem | `GET /health`, `GET /ready`, `GET /metrics` | 2, 22 |
| Auth | `POST /auth/register`, `/auth/login`, `/auth/refresh`, `/auth/logout`, `GET /me` | 4 |
| Workspace | `GET/POST /workspaces`, `GET/POST/PATCH/DELETE /workspaces/{id}/members` | 4 |
| API key | `GET/POST/DELETE /api-keys` | 4 |
| Node | `GET /nodes` | 5 |
| Workflow | `GET/POST /workflows`, `GET/PATCH/DELETE /workflows/{id}`, `GET /workflows/{id}/versions`, `POST /workflows/validate` | 5 |
| Execution | `POST /workflows/{id}/execute`, `GET /executions`, `GET /executions/{id}`, `GET /executions/{id}/nodes`, `POST /executions/{id}/cancel`, `POST /executions/{id}/retry` | 7, 10 |
| Queue/Worker | `GET /queues`, `GET /workers`, `GET /dlq`, `POST /dlq/{id}/requeue` | 10, 11 |
| Trigger | `POST /hooks/{token}`, `GET/POST /workflows/{id}/schedules` | 11 |
| Realtime | `WS /workspaces/{ws}/ws` | 15 |
| Time Travel | `POST /executions/{id}/replay`, `GET /executions/{a}/diff/{b}` | 16 |
| Approval | `GET /approvals`, `POST /approvals/{id}/approve`, `/reject` | 17 |
| Version | `GET /workflows/{id}/branches`, `GET /workflows/{id}/versions/{a}/diff/{b}`, `POST /workflows/{id}/rollback`, `PUT /workflows/{id}/environments/{env}` | 18 |
| Simulation | `POST /workflows/{id}/simulate` | 19 |
| Intelligence | `GET /insights/workflows/{id}` | 20 |

Tam liste ve şemalar Gün 1'de `docs/architecture/06-api.md`'de; sonrasında kaynak gerçek OpenAPI (`/docs`).

---

## 11. Frontend tasarımı

- **Stack:** Vite, React 18, TypeScript strict, Tailwind, React Router, TanStack Query, React Flow, Zustand (yalnızca editör durumu)
- **Veri:** sunucu durumu yalnızca TanStack Query'de; WS olayları ilgili query cache'ini günceller
- **Auth:** access token bellekte, refresh token `httpOnly` cookie; 401'de tek seferlik sessiz yenileme
- **Editör:** node paleti `GET /nodes`'tan, config formu JSON Schema'dan (`@rjsf/core`), kaydetmeden önce istemci doğrulaması + sunucu `validate`
- **Ekranlar:** Login/Register · Dashboard · Workflow listesi · Editor · Execution Explorer · Worker Monitoring · Version Control · Approvals · Settings (üyeler, API key, credential)

---

## 12. Test stratejisi

| Seviye | Kapsam | Araç | Ne zaman |
|---|---|---|---|
| Unit | DAG, durum makinesi, expression, node'lar, backoff hesabı | pytest | Her commit |
| Integration | Repository, API, queue, worker (gerçek Postgres + Redis) | pytest + compose servisleri / testcontainers | Her PR (CI) |
| Chaos | Worker öldürme, Redis bağlantı kopması, duplicate mesaj | pytest + docker kill | Gün 11–12 |
| E2E | Webhook → dağıtık execution → retry → DLQ | pytest, compose | Gün 12, 23 |
| Frontend | Bileşen ve hook testleri | vitest + Testing Library | Faz 4+ |
| Yük | Eşzamanlı execution, kuyruk gecikmesi | k6 veya Locust | Gün 22 |

**Test verisi:** `factory-boy` benzeri fabrikalar; her test kendi transaction'ında, sonunda rollback.

**CI (`.github/workflows/ci.yml`):** `ruff check` · `ruff format --check` · `mypy --strict` · `pytest --cov` (Postgres + Redis service container) · frontend: `eslint`, `tsc --noEmit`, `vitest`. Coverage raporu PR'a yorum olarak.

---

## 13. Faz faz iş paketleri

Her gün için: **branch**, planlanan **atomik commit sırası**, **kabul kriteri**. Commit sırası rehberdir; iş sırasında bölünebilir ama birleştirilmez.

### Faz 0 — Mimari tasarım

**Gün 1 · 8 Ara · `docs/architecture`**
```
docs: add implementation plan
docs(architecture): add system architecture overview
docs(architecture): add component communication diagram
docs(architecture): add database ER diagram
docs(architecture): describe execution engine algorithm
docs(architecture): describe worker and queue design
docs(architecture): add API endpoint list
docs(architecture): add folder structure
docs(adr): record initial architecture decisions
```
✅ Tüm Mermaid diyagramları GitHub'da render oluyor · reviewer onayı · repo ayarları (collaborator, branch koruması) yapılmış

### Faz 1 — Foundation

**Gün 2 · 9 Ara · `chore/scaffold`**
```
build: initialize backend with uv and FastAPI
chore: configure ruff, mypy and pytest
feat(core): add settings and structured logging
feat(api): add health and readiness endpoints
build: add docker compose with postgres and redis
ci: add lint, typecheck and test workflow
chore: add pre-commit, editorconfig and contributing guide
chore(github): add CODEOWNERS and PR template
```
✅ `docker compose up` → `/health` 200, `/ready` DB+Redis kontrol ediyor · CI yeşil

**Gün 3 · 10 Ara · `feat/data-layer`**
```
feat(db): add async SQLAlchemy session and base model
build(db): set up alembic migrations
feat(db): add user and workspace models
feat(db): add workflow and workflow version models
feat(api): add response envelope and error model
feat(api): add cursor pagination
feat(api): add request id middleware and exception handlers
test: add database fixtures with transaction rollback
```
✅ `alembic upgrade head` / `downgrade base` temiz · fixture'lar ile model testleri geçiyor

**Gün 4 · 11 Ara · `feat/auth`**
```
feat(auth): add argon2 password hashing
feat(auth): add register and login endpoints
feat(auth): add JWT access and rotating refresh tokens
feat(workspaces): add workspace and membership endpoints
feat(auth): add role-based permission dependency
feat(auth): add API key management
test(auth): cover token rotation, reuse detection and RBAC
test(workspaces): verify cross-workspace isolation
```
✅ Başka workspace'in kaynağına erişim 404 · refresh token yeniden kullanımı tüm aileyi iptal ediyor

**Gün 5 · 14 Ara · `feat/workflows-nodes`**
```
feat(nodes): define node interface and registry
feat(nodes): add manual trigger, if/else, transform and http request
feat(workflows): add workflow CRUD with immutable versions
feat(workflows): validate definitions (cycles, ports, schemas)
feat(nodes): expose node catalog endpoint
test(workflows): cover validation rules
```
✅ Geçersiz tanımlar anlamlı hata koduyla reddediliyor · her güncelleme yeni sürüm · **Faz 1 demo**

### Faz 2 — Execution Engine

**Gün 6 · 15 Ara · `feat/engine-dag`**
```
feat(engine): compile workflow definition to DAG
feat(engine): add execution and node run models
feat(engine): add execution and node state machines
feat(engine): add item-based node data contract
feat(engine): resolve node output expressions
test(engine): cover topological order and state transitions
```
✅ Durum makinesi %100 dal coverage · expression güvenlik testleri (eval yok)

**Gün 7 · 16 Ara · `feat/engine-orchestrator`**
```
feat(engine): add in-process orchestrator
feat(engine): run independent nodes in parallel
feat(engine): propagate skipped state on unselected branches
feat(engine): persist state after every node
feat(api): add execute and execution query endpoints
test(engine): run branching and parallel workflows end to end
```
✅ HTTP → If → iki kol senaryosu uçtan uca çalışıyor, tüm node input/output'ları DB'de

**Gün 8 · 17 Ara · `feat/node-library`**
```
feat(nodes): add switch, filter, merge, loop and parallel
feat(nodes): add json, csv, mapper and validator nodes
feat(nodes): add postgres, redis and smtp nodes
feat(nodes): enforce per-node timeout and concurrency
test(nodes): cover every built-in node
```
✅ Her node için birim testi · **Faz 2 demo**

### Faz 3 — Distributed Processing

**Gün 9 · 18 Ara · `feat/queue-worker`**
```
feat(queue): define queue abstraction
feat(queue): implement redis streams backend
feat(queue): add transactional outbox relay
feat(worker): add standalone worker process
feat(engine): dispatch node tasks through queue
build: add scalable worker service to compose
test(queue): run execution across multiple workers
```
✅ `docker compose up --scale worker=3` ile execution görevleri worker'lara dağılıyor

**Gün 10 · 21 Ara · `feat/retry-dlq`**
```
feat(engine): classify node errors
feat(queue): add delayed queue with backoff and jitter
feat(worker): enforce node timeouts
feat(engine): add trigger and node level idempotency
feat(queue): add dead letter queue and requeue endpoint
feat(api): add execution retry endpoint
test: cover retry, timeout, duplicate delivery and DLQ
```
✅ Aynı mesaj iki kez teslim edildiğinde node bir kez işleniyor (test ile)

**Gün 11 · 22 Ara · `feat/resilience-triggers`**
```
feat(worker): add heartbeat and worker registry
feat(worker): reclaim orphaned tasks with XAUTOCLAIM
feat(queue): add priority and long-running pools
feat(scheduler): add cron scheduler with leader lock
feat(triggers): add webhook trigger with HMAC verification
feat(api): add workers and queues endpoints
test: kill worker mid-execution and verify completion
```
✅ Chaos testi: çalışan worker `docker kill` → execution başka worker'da tamamlanıyor

**Gün 12 · 23 Ara · `chore/stabilize`** (tampon gün)
- Coverage boşlukları, E2E senaryo, teknik borç, `KNOWN_GAPS.md` güncellemesi
- Ara değerlendirme: plan vs gerçekleşen (reviewer ile)
✅ Backend coverage ≥ %80 · **Faz 3 demo**

### Faz 4 — Visual Builder

**Gün 13 · 24 Ara · `feat/frontend-shell`**
```
build(frontend): initialize vite react typescript app
chore(frontend): configure eslint, vitest and tailwind
feat(frontend): generate api types from openapi
feat(frontend): add auth flow and token refresh
feat(frontend): add app layout, workspace switcher and theme
ci: add frontend checks
```
✅ Arayüzden kayıt/giriş, workspace seçimi

**Gün 14 · 25 Ara · `feat/editor`**
```
feat(editor): add react flow canvas and node palette
feat(editor): manage connections with validity checks
feat(editor): render node config forms from JSON schema
feat(editor): save workflows with client-side validation
```
✅ Arayüzde oluşturulan workflow API'den çalıştırılabiliyor

**Gün 15 · 28 Ara · `feat/realtime-dashboard`**
```
feat(events): publish execution events via redis pub/sub
feat(api): add workspace-scoped websocket endpoint
feat(editor): animate live execution and show node io
feat(frontend): add dashboard stats and recent activity
```
✅ Çalışan execution editörde canlı izleniyor · **Faz 4 demo**

### Faz 5 — Advanced Features

| Gün | Branch | Ana commit'ler | Kabul kriteri |
|---|---|---|---|
| 16 · 29 Ara | `feat/time-travel` | replay from node · execution diff · execution explorer | Ara node'dan replay, önceki çıktılar tohum |
| 17 · 30 Ara | `feat/hitl` | approval node + model · approve/reject API · timeout policy · wait node · approvals UI | Onay bekleyen execution worker tutmuyor |
| 18 · 31 Ara | `feat/versioning` | branches · structural diff · rollback · environments · version UI | Branch'te test, prod'a terfi |
| 19 · 4 Oca | `feat/simulation` | static analysis · path enumeration · sample data · simulate endpoint | Editörden simülasyon raporu |
| 20 · 5 Oca | `feat/resource-aware` | workspace quotas · fair scheduling · insights · worker monitoring UI | Kota aşımında execution kuyrukta bekliyor · **Faz 5 demo** |

### Faz 6 — Production Readiness

| Gün | Branch | Ana commit'ler | Kabul kriteri |
|---|---|---|---|
| 21 · 6 Oca | `feat/security` | credential encryption · rate limiting · audit log · code sandbox | Sandbox ağ erişemiyor, limit aşımında öldürülüyor |
| 22 · 7 Oca | `feat/observability` | prometheus metrics · grafana dashboard · log correlation · load test | Performans raporu `docs/PERFORMANCE.md` |
| 23 · 8 Oca | `release/v0.1.0` | e2e suite · docs · `v0.1.0` tag | Temiz klondan `docker compose up` ile çalışan demo |

---

## 14. Riskler ve önlemler

| Risk | Olasılık | Etki | Önlem |
|---|---|---|---|
| Kapsam 23 güne sığmaz | Yüksek | Yüksek | Öncelik sırası (§1); Gün 12 tampon; Faz 5 özellikleri bağımsız, kesilebilir |
| Dağıtık hata senaryoları (duplicate, kayıp görev) | Orta | Yüksek | Outbox + idempotent sonuç yazımı + chaos testleri Gün 11'de |
| Orchestrator yarış durumları | Orta | Yüksek | Execution satır kilidi; tek geçiş fonksiyonu; eşzamanlı sonuç testleri |
| Review gecikmesi akışı durdurur | Orta | Orta | Küçük PR'lar; stacked PR; reviewer ile sabit review saati |
| Frontend süresinin hafife alınması | Yüksek | Orta | JSON Schema form üretimi, hazır bileşenler; görsel cila Faz 6'ya |
| Sandbox güvenliği | Orta | Yüksek | Ağ kapalı konteyner, read-only FS, seccomp default; tam güvenlik garanti edilmez, belgelenir |
| Windows geliştirme ortamı farkları | Orta | Düşük | Her şey Docker içinde; CI Linux; satır sonu `.gitattributes` |

---

## 15. Açık sorular

Gün 1 mimari onayında netleşecekler:

1. ~~Reviewer kod katkısı yapacak mı?~~ Hayır: Berkay Çaltı şirketteki staj sorumlusu; rolü PR incelemesi ve onayı.
2. Faz 5'te zaman daralırsa hangi özellik önce kesilir? (Öneri: Simulation → Resource-aware.)
3. Demo/sunum formatı: canlı demo mu, kayıt mı?
4. Staj defteri dijital mi teslim edilecek, el yazısı mı? (Şablon buna göre uyarlanır.)
