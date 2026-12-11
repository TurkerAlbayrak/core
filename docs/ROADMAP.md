# FlowCore — Geliştirme Yol Haritası

**Süre:** 23 iş günü · 8 Aralık 2026 – 8 Ocak 2027
**Çalışma günleri:** Pazartesi – Cuma (1 Ocak resmi tatil)

Bu belge günlük hedefleri, teslim çıktılarını ve gün sonu rutinini tanımlar. Her gün test edilebilir, çalışan bir sistemle kapanır.

---

## Çalışma kuralları

### Commit standardı
- [Conventional Commits](https://www.conventionalcommits.org/): `feat`, `fix`, `refactor`, `test`, `docs`, `chore`, `build`, `ci`
- Format: `type(scope): kısa açıklama`, İngilizce, emir kipinde, 72 karakteri geçmez
  - `feat(auth): add JWT refresh token rotation`
  - `test(engine): cover parallel branch execution`
- **Atomik:** her commit tek bir mantıksal değişiklik içerir, kendi başına derlenir ve testleri geçer
- Migration, model ve endpoint gerekiyorsa ayrı commit'lerde, bağımlılık sırasıyla

### Branch stratejisi
- `main` her zaman çalışır durumda
- Her iş paketi için kısa ömürlü branch: `feat/auth`, `feat/engine-dag`, `fix/worker-ack`
- PR ile birleştirme, **rebase merge** (atomik commit geçmişi korunur, squash yok)
- CI (lint + type check + test) geçmeden merge edilmez

### Tamamlandı tanımı (Definition of Done)
- Kod çalışıyor ve testleri var
- `ruff`, `mypy`, `pytest` (frontend için `eslint`, `tsc`, `vitest`) temiz
- Mock veya eksik kısımlar açıkça `TODO` / belgede "bilinen eksikler" olarak işaretli
- İlgili doküman güncel

---

## Gün sonu rutini (her gün, ~45 dk)

1. **Teknik inceleme**
   - Günün `git log`'u: commit'ler atomik ve açıklayıcı mı?
   - Test / lint / type check sonuçları, coverage değişimi
   - Çalışan özelliğin kısa demosu (API çağrısı veya ekran)
   - Bilinen eksikler ve ertesi güne devreden işler
2. **Staj defteri girişi** (aşağıdaki şablonla)
3. Ertesi günün planını gözden geçirme

### Staj defteri şablonu

```
Tarih: GG.AA.YYYY            Gün: N / 23
Konu: <günün başlığı>

Yapılan çalışmalar:
- ...

Kullanılan teknolojiler / araçlar:
- ...

Karşılaşılan sorunlar ve çözümleri:
- ...

Öğrenilenler:
- ...

Sonraki gün planı:
- ...
```

---

## Faz özeti

| Faz | Günler | Tarih |
|---|---|---|
| 0 — Mimari tasarım | 1 | 8 Ara |
| 1 — Foundation | 2–5 | 9–14 Ara |
| 2 — Execution Engine | 6–8 | 15–17 Ara |
| 3 — Distributed Processing | 9–12 | 18–23 Ara |
| 4 — Visual Builder | 13–15 | 24–28 Ara |
| 5 — Advanced Features | 16–20 | 29 Ara – 5 Oca |
| 6 — Production Readiness | 21–23 | 6–8 Oca |

---

## Günlük plan

### Hafta 1 · 8–11 Aralık

#### Gün 1 — 8 Aralık Salı · Mimari tasarım
Kod yazılmaz; yalnızca tasarım dokümanları.
- `docs/architecture/` altında:
  1. Sistem mimarisi (modüler monolith, bileşen sorumlulukları)
  2. Bileşenler arası iletişim şeması (senkron REST, asenkron queue, event akışı)
  3. Database ER diyagramı
  4. Execution Engine algoritması (DAG derleme, zamanlama, durum makinesi)
  5. Worker & Queue mimarisi (Redis Streams, consumer group, DLQ)
  6. API endpoint listesi
  7. Klasör yapısı
  8. Riskler ve teknik kararlar (ADR formatında)
- Diyagramlar Mermaid ile, repoda render edilebilir
- **Çıktı:** onaya hazır mimari doküman seti
- **Gün sonu:** mimari onayı → Faz 1'e geçiş

#### Gün 2 — 9 Aralık Çarşamba · Proje iskeleti
- Backend: FastAPI, `uv` ile bağımlılık yönetimi, `ruff`, `mypy --strict`, `pytest`
- Ayarlar (`pydantic-settings`), yapılandırılmış logging, `/health` ve `/ready` endpoint'leri
- `docker-compose.yml`: PostgreSQL, Redis, API
- GitHub Actions CI: lint + type check + test
- `pre-commit`, `.editorconfig`, `CONTRIBUTING.md`
- **Çıktı:** `docker compose up` ile ayağa kalkan, CI'ı yeşil boş servis

#### Gün 3 — 10 Aralık Perşembe · Veritabanı ve API temeli
- SQLAlchemy 2.0 (async) + Alembic migration altyapısı
- Çekirdek modeller: `users`, `workspaces`, `workspace_members`, `workflows`, `workflow_versions`
- Standart response zarfı, hata modeli, cursor pagination
- Global exception handler, request ID middleware
- Test altyapısı: test DB, fixture'lar, transaction rollback
- **Çıktı:** migration'ları çalışan, test edilebilir veri katmanı

#### Gün 4 — 11 Aralık Cuma · Authentication & Workspace
- Kayıt / giriş, Argon2 parola hash
- JWT access + refresh token (rotation, revocation)
- RBAC: `owner`, `admin`, `editor`, `viewer`, `approver`
- Workspace izolasyonu (her sorgu workspace kapsamlı)
- API key yönetimi (hash'lenmiş saklama, prefix ile tanıma)
- **Çıktı:** yetki kontrollü API, auth ve izolasyon testleri

### Hafta 2 · 14–18 Aralık

#### Gün 5 — 14 Aralık Pazartesi · Workflow CRUD & Node sistemi
- Workflow CRUD, her kayıtta değişmez `workflow_version` snapshot'ı
- Node arayüzü: input / output / config şemaları (Pydantic → JSON Schema), execute, validate, error handler, timeout
- Node registry (çekirdeği değiştirmeden plugin olarak node ekleme)
- İlk node'lar: Manual Trigger, If/Else, Transform, HTTP Request
- Workflow tanım doğrulama: döngü tespiti, eksik bağlantı, şema uyumu
- `GET /api/v1/nodes` — node kataloğu
- **Çıktı:** Faz 1 tamam; workflow oluşturulup doğrulanabiliyor

#### Gün 6 — 15 Aralık Salı · DAG derleyici & execution state
- Workflow tanımından DAG derleme, topolojik sıralama (Kahn)
- Modeller: `executions`, `node_runs` (her denemenin input/output'u saklanır)
- Execution ve node durum makineleri (`pending → running → succeeded/failed/skipped/waiting`)
- Node'lar arası standart veri sözleşmesi (item listesi + metadata)
- Basit expression çözümleme (önceki node çıktısına referans)
- Eşzamanlılık test düzeni: her test tek transaction'da çalıştığı için kilit ve yarış hataları görünmez; orchestrator'dan önce ayrı bağlantılarla çalışan küçük bir fixture seti (ör. iki oturumun aynı execution satırını kilitlemesi)
- **Çıktı:** DAG ve durum geçişleri birim testleriyle doğrulanmış

#### Gün 7 — 16 Aralık Çarşamba · Execution orchestrator
- Hazır node'ları belirleyip zamanlayan orchestrator (in-process ilk sürüm)
- Bağımsız node'ların paralel çalışması (`asyncio`)
- Koşullu dallanma: seçilmeyen kolların `skipped` yayılımı
- Kalıcı durum: her adım sonrası DB'ye yazım
- `POST /workflows/{id}/execute`, `GET /executions`, `GET /executions/{id}`
- **Çıktı:** uçtan uca çalışan workflow execution

#### Gün 8 — 17 Aralık Perşembe · Node kütüphanesi
- Logic: Switch, Filter, Merge, Loop, Parallel
- Data: JSON Parser, CSV Parser, Data Mapper, Data Validator
- Integration: REST API, PostgreSQL, Redis, SMTP Email
- Node bazlı timeout ve concurrency limiti
- **Çıktı:** Faz 2 tamam; her node için birim testi

#### Gün 9 — 18 Aralık Cuma · Queue & Worker
- Queue soyutlaması + Redis Streams implementasyonu (consumer group)
- Orchestrator / worker ayrımı: orchestrator node görevini kuyruğa atar, worker çalıştırır
- Ayrı worker süreci (`python -m flowcore.worker`), compose'da ölçeklenebilir servis
- Ack sonrası durum güncellemesi, sonuç event'leri
- **Çıktı:** birden fazla worker ile dağıtık execution

### Hafta 3 · 21–25 Aralık

#### Gün 10 — 21 Aralık Pazartesi · Retry, timeout, idempotency, DLQ
- Hata sınıflandırması (geçici / kalıcı / kullanıcı hatası) → strateji eşleme
- Exponential backoff + jitter, gecikmeli kuyruk (Redis sorted set)
- Node timeout zorlaması
- Idempotency: trigger seviyesinde `idempotency_key`, node seviyesinde `(execution_id, node_id, attempt)`
- Dead Letter Queue + `GET /dlq`, DLQ'dan yeniden kuyruğa alma
- `POST /executions/{id}/retry` (tüm veya belirli node'lar)
- **Çıktı:** hata senaryoları için integration testleri

#### Gün 11 — 22 Aralık Salı · Dayanıklılık & trigger'lar
- Worker çökmesi kurtarma: heartbeat, lease, `XAUTOCLAIM` ile sahipsiz görev geri alma
- Worker registry, öncelikli kuyruklar, ayrı uzun iş havuzu
- Scheduler servisi (cron, tek lider kilidi)
- Webhook trigger + HMAC imza doğrulama, HTTP Event trigger
- `GET /workers`, `GET /queues`
- **Çıktı:** worker öldürülüp execution'ın devam ettiği test

#### Gün 12 — 23 Aralık Çarşamba · Backend stabilizasyon
- Faz 1–3 integration test boşluklarının kapatılması, coverage hedefi
- Uçtan uca senaryolar: webhook → dağıtık execution → retry → DLQ
- Biriken teknik borç, refactor, dokümantasyon güncellemesi
- Ara değerlendirme: plan ile gerçekleşen karşılaştırması
- **Çıktı:** Faz 3 tamam; frontend'e sağlam bir API

#### Gün 13 — 24 Aralık Perşembe · Frontend iskeleti
- Vite + React + TypeScript (strict), Tailwind, React Router, TanStack Query
- OpenAPI'den tip üretimi, API istemcisi, token yönetimi
- Uygulama düzeni, giriş / kayıt, workspace seçimi, dark / light mode
- **Çıktı:** backend'e bağlı, giriş yapılabilen arayüz

#### Gün 14 — 25 Aralık Cuma · Workflow Editor
- React Flow entegrasyonu, node paleti (node kataloğundan)
- Sürükle-bırak, bağlantı yönetimi, bağlantı geçerlilik kontrolü
- JSON Schema'dan otomatik node yapılandırma paneli
- Kaydetme, istemci tarafı doğrulama
- **Çıktı:** arayüzden workflow oluşturulup kaydedilebiliyor

### Hafta 4 · 28–31 Aralık

#### Gün 15 — 28 Aralık Pazartesi · Canlı execution & Dashboard
- WebSocket kanalı (Redis pub/sub → WS), workspace kapsamlı yetki
- Editörde canlı execution animasyonu, node input/output görüntüleyici
- Dashboard: workflow / execution istatistikleri, son aktiviteler
- **Çıktı:** Faz 4 tamam

#### Gün 16 — 29 Aralık Salı · Time Travel Debugging
- Belirli bir node'dan yeni execution başlatma (önceki çıktılar tohum olarak)
- İki execution arası node bazlı fark (input / output / süre / durum)
- Execution Explorer: geçmiş, hata detayları, node performansı, tekrar çalıştırma, zaman çizelgesi
- **Çıktı:** geçmiş adımdan replay ve diff çalışıyor

#### Gün 17 — 30 Aralık Çarşamba · Human-in-the-Loop
- Approval node: execution `waiting` durumuna geçer, worker serbest kalır
- `approvals` modeli, onay / ret API'si, rol kontrolü (`approver`)
- Süre aşımı politikaları (scheduler ile), ret durumunda alternatif kol
- Wait node (zamanlı uyandırma, worker tüketmeden)
- Bekleyen onaylar paneli ve geçmiş
- **Çıktı:** onay bekleyen ödeme senaryosu uçtan uca çalışıyor

#### Gün 18 — 31 Aralık Perşembe · Version Control
- Workflow branch'leri, sürüm geçmişi
- İki sürüm arası yapısal diff (node / bağlantı / config)
- Rollback, ortamlar (development / staging / production) ve ortam başına aktif sürüm
- Version Control ekranı (geçmiş, diff, branch, rollback)
- **Çıktı:** prod'a almadan test edilebilen branch akışı

### Hafta 5 · 4–8 Ocak

#### Gün 19 — 4 Ocak Pazartesi · Simulation Engine
- Statik analiz: eksik bağlantı, hatalı yapılandırma, erişilemeyen node
- Olası execution yollarının çıkarılması ve görselleştirilmesi
- Çıktı şemalarından örnek veri üretimi, tahmini node çıktıları
- Olası hata noktası raporu, `POST /workflows/{id}/simulate`
- **Çıktı:** editörden simülasyon çalıştırılabiliyor

#### Gün 20 — 5 Ocak Salı · Resource-aware execution & Intelligence
- Workspace bazlı eşzamanlı execution limiti ve kota
- Worker kapasite yönetimi, öncelik kuyrukları ile adil dağıtım
- Intelligence: en yavaş node'lar, en çok hata veren adımlar, süre karşılaştırma, kural tabanlı öneriler
- Worker Monitoring ekranı (worker'lar, kuyruk uzunlukları, kapasite, CPU/RAM)
- **Çıktı:** Faz 5 tamam

#### Gün 21 — 6 Ocak Çarşamba · Güvenlik
- Credential şifreleme (AES-GCM, anahtar ortam değişkeninden), secret yönetimi
- Rate limiting, audit log
- `X-Request-Id`'yi yalnızca güvenilir proxy'den kabul eden ayar (şu an her istemciden kabul ediliyor)
- Code Execution node: ayrı sandbox konteyner, CPU / bellek / süre limiti, ağ kısıtı
- Güvenlik kontrol listesi ve gözden geçirme
- **Çıktı:** güvenlik testleri geçiyor

#### Gün 22 — 7 Ocak Perşembe · Monitoring & performans
- Prometheus metrikleri (execution, node, kuyruk, worker) + Grafana dashboard
- Yapılandırılmış log'ların korelasyonu (request / execution ID)
- Yük testi (k6 veya Locust), darboğaz analizi ve iyileştirme
- **Çıktı:** performans raporu

#### Gün 23 — 8 Ocak Cuma · Teslim
- Tam `docker compose` ortamı, uçtan uca testler
- README, kurulum, mimari ve API dokümantasyonu, bilinen eksikler
- Staj sonu genel değerlendirme ve sunum
- **Çıktı:** teslim edilebilir sürüm (`v0.1.0` tag)

---

## Kapsam notları

23 iş günü bu kapsam için sıkıdır. Öncelik sırası: **çekirdek engine ve dağıtık işleme > advanced features > entegrasyon çeşitliliği**. Gün 12 tampon olarak ayrılmıştır; gecikme olursa ilk burası kullanılır.

Zaman yetmezse ertelenecekler (yarım bırakılmaz, belgede açıkça listelenir):
- Telegram, Google Sheets, MySQL node'ları
- Otomatik worker ölçeklendirme (yalnızca tasarım + manuel ölçekleme)
- AI destekli optimizasyon önerileri (opsiyonel, platform AI olmadan tam çalışır)
