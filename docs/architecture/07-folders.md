# 07 — Klasör Yapısı

## Repo kökü

```
core/
├── backend/                 # Python paketi: API, orchestrator, worker, scheduler
├── frontend/                # React uygulaması
├── sandbox/                 # Code node çalıştırıcı imajı
├── deploy/                  # compose, prometheus, grafana yapılandırması
├── docs/                    # roadmap, plan, mimari, ADR
├── .github/                 # CI, CODEOWNERS, şablonlar
├── .editorconfig
├── .gitattributes           # LF satır sonu (Windows geliştirme ortamı)
├── .pre-commit-config.yaml
├── docker-compose.yml       # deploy/ altındakini include eder
├── CONTRIBUTING.md
└── README.md
```

## Backend

```
backend/
├── pyproject.toml           # uv, ruff, mypy, pytest, import-linter
├── uv.lock
├── Dockerfile               # tek imaj, süreç komutla seçilir
├── alembic.ini
├── alembic/versions/
├── src/flowcore/
│   ├── main.py              # create_app(): router'lar, middleware, handler'lar
│   ├── config.py            # Settings (pydantic-settings, FLOWCORE_ öneki)
│   ├── orchestrator/__main__.py
│   ├── worker/__main__.py   # modules/worker'ı çalıştıran giriş noktası
│   ├── scheduler/__main__.py
│   ├── core/
│   │   ├── db.py            # engine, async_sessionmaker, Base, UUIDv7 mixin
│   │   ├── redis.py
│   │   ├── logging.py
│   │   ├── errors.py        # AppError hiyerarşisi + exception handler
│   │   ├── responses.py     # Envelope[T], CursorPage[T]
│   │   ├── security.py      # argon2, JWT, AES-GCM, HMAC
│   │   ├── context.py       # request_id, workspace_id contextvars
│   │   └── deps.py          # get_session, current_user, require_role
│   └── modules/
│       ├── auth/            ┐
│       ├── workspaces/      │ her modül:
│       ├── workflows/       │   models.py   SQLAlchemy modelleri
│       ├── executions/      │   schemas.py  Pydantic istek/yanıt
│       ├── approvals/       │   service.py  iş kuralları (tek giriş noktası)
│       ├── triggers/        │   repository.py  sorgular
│       ├── monitoring/      │   router.py   FastAPI endpoint'leri
│       ├── notifications/   ┘
│       ├── nodes/
│       │   ├── base.py      # Node, NodeContext, NodeResult, Item
│       │   ├── registry.py
│       │   └── builtin/
│       │       ├── trigger/     # manual, webhook, schedule
│       │       ├── logic/       # if, switch, filter, merge, loop, parallel, approval, wait
│       │       ├── data/        # transform, json, csv, mapper, validator
│       │       └── integration/ # http, postgres, redis, smtp, code
│       ├── queue/           # base.py, redis_streams.py, delayed.py, dlq.py, outbox.py, lua/
│       ├── worker/          # runner.py, heartbeat.py, executor.py
│       ├── scheduler/       # leader.py, cron.py, jobs.py
│       ├── events/          # bus.py (Redis Pub/Sub), router.py (WebSocket)
│       └── insights/        # dashboard istatistikleri, son aktiviteler
└── tests/
    ├── conftest.py
    ├── factories.py
    ├── unit/                # modül yapısını aynalar
    ├── integration/
    └── e2e/
```

### Bağımlılık kuralları

```mermaid
flowchart TD
    router --> service
    service --> repository
    service --> other_service[başka modülün service'i]
    repository --> models
    service --> core
    router --> schemas
    core -.->|bağımlı değil| modules
```

- `router` yalnızca kendi modülünün `service`'ini çağırır; iş kuralı içermez.
- Modüller arası erişim **yalnızca service** üzerinden. Başka modülün `models`/`repository`'sine import yasak.
- `core` hiçbir `modules/*` paketine bağımlı olamaz.
- `nodes/builtin` engine'e bağımlı değildir; yalnızca `nodes/base` arayüzünü bilir.
- Kurallar `import-linter` sözleşmeleriyle CI'da zorlanır.

## Frontend

```
frontend/
├── package.json             # pnpm
├── vite.config.ts
├── tsconfig.json            # strict
├── src/
│   ├── main.tsx
│   ├── app/                 # router, providers, layout
│   ├── api/
│   │   ├── schema.d.ts      # openapi-typescript çıktısı (üretilir, elle düzenlenmez)
│   │   ├── client.ts        # fetch sarmalayıcı, token yenileme
│   │   └── ws.ts
│   ├── features/
│   │   ├── auth/
│   │   ├── dashboard/
│   │   ├── workflows/       # liste
│   │   ├── editor/          # React Flow canvas, palette, config panel, store
│   │   ├── executions/      # explorer, time travel, diff
│   │   ├── workers/
│   │   ├── versions/
│   │   ├── approvals/
│   │   └── settings/
│   ├── components/ui/       # buton, tablo, modal, form elemanları
│   ├── hooks/
│   └── lib/
└── tests/
```

Her `features/<x>/` kendi `api.ts` (TanStack Query hook'ları), `components/`, `routes.tsx` dosyalarını içerir.

## Deploy ve dokümanlar

```
deploy/
├── compose.base.yml         # postgres, redis
├── compose.app.yml          # api, orchestrator, worker, worker-long, scheduler, frontend
├── compose.observability.yml
├── prometheus/prometheus.yml
└── grafana/dashboards/flowcore.json

docs/
├── ROADMAP.md
├── implementation_plan.md
├── KNOWN_GAPS.md
├── PERFORMANCE.md           # Gün 22
└── architecture/
    ├── README.md
    ├── 01-system.md … 08-risks.md
    └── adr/NNNN-başlık.md
```

## İsimlendirme

| Öğe | Kural | Örnek |
|---|---|---|
| Python modül/fonksiyon | `snake_case` | `compile_dag` |
| Sınıf | `PascalCase` | `ExecutionService` |
| Node tipi | `kategori.ad` | `logic.if`, `integration.http_request` |
| Tablo | Çoğul `snake_case` | `node_runs` |
| Redis anahtarı | `fc:` öneki, `:` ayırıcı | `fc:tasks:default` |
| Env değişkeni | `FLOWCORE_` öneki | `FLOWCORE_DATABASE_URL` |
| React bileşeni | `PascalCase.tsx` | `NodePalette.tsx` |
| Branch | `type/kapsam` | `feat/engine-dag` |
