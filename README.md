# FlowCore

**Yeni nesil workflow otomasyon ve orkestrasyon platformu.**

FlowCore, iş süreçlerini görsel bir editörde node'lar ve bağlantılarla tasarlamayı, bu süreçleri dağıtık worker'lar üzerinde güvenilir şekilde çalıştırmayı ve her adımı izleyip geriye dönük incelemeyi sağlayan bir platformdur. n8n ve Temporal gibi araçlardan ilham alır; görsel tasarımın kolaylığını, dayanıklı bir execution motorunun güvenilirliğiyle birleştirir.

> **Durum:** Tasarım aşaması. Geliştirme planı için [docs/ROADMAP.md](docs/ROADMAP.md).
> Trunçgil Teknoloji bünyesinde staj projesi olarak geliştirilmektedir.

---

## İçindekiler

- [Ne işe yarar?](#ne-işe-yarar)
- [Örnek senaryolar](#örnek-senaryolar)
- [Temel kavramlar](#temel-kavramlar)
- [Nasıl çalışır?](#nasıl-çalışır)
- [Öne çıkan özellikler](#öne-çıkan-özellikler)
- [Node kütüphanesi](#node-kütüphanesi)
- [Mimari](#mimari)
- [Teknoloji yığını](#teknoloji-yığını)
- [Arayüz](#arayüz)
- [Güvenlik](#güvenlik)
- [Tasarım ilkeleri](#tasarım-ilkeleri)
- [Hızlı başlangıç](#hızlı-başlangıç)
- [Yol haritası](#yol-haritası)
- [Katkı kuralları](#katkı-kuralları)

---

## Ne işe yarar?

Şirketlerde birçok iş, farklı sistemler arasında veri taşıyan, koşullara göre karar veren ve zaman zaman insan onayı bekleyen adımlardan oluşur. Bu süreçler genellikle ya elle yapılır ya da her biri için ayrı, bakımı zor script'ler yazılır.

FlowCore bu süreçleri **tek bir platformda** tanımlamayı ve yönetmeyi sağlar:

- **Tasarla:** Kod yazmadan, sürükle-bırak editörde akışı oluştur.
- **Çalıştır:** Akış bir webhook, zamanlayıcı veya manuel tetikleme ile başlar; adımlar worker'larda paralel ve dayanıklı şekilde çalışır.
- **İzle:** Her adımın girdisi, çıktısı, süresi ve hatası kaydedilir; canlı olarak görülebilir.
- **Toparla:** Hatalar türüne göre otomatik tekrar denenir; kurtarılamayanlar ayrı bir kuyrukta manuel müdahaleye bekletilir.
- **Geliştir:** Akışlar Git benzeri sürümlenir; değişiklikler canlıya alınmadan önce simüle edilir ve test ortamında denenir.

Basit bir "A olunca B'yi yap" aracından farkı: FlowCore yalnızca adımları birbirine bağlamaz, **bu adımların nasıl çalışacağını, kaynakların nasıl paylaşılacağını ve hata durumunda sistemin nasıl toparlanacağını** da yönetir.

---

## Örnek senaryolar

**Ödeme onay süreci**
Bir sipariş webhook'u gelir → tutar kontrol edilir → 10.000 TL üzerindeyse yöneticiye onay isteği düşer → onaylanırsa ödeme API'si çağrılır ve müşteriye e-posta gider; reddedilirse sipariş iptal edilir. Onay beklerken hiçbir worker meşgul edilmez; 24 saat içinde yanıt gelmezse süre aşımı politikası devreye girer.

**Veri senkronizasyonu**
Her gece 02:00'de CRM'den yeni müşteriler çekilir → CSV'ye dönüştürülür → doğrulanır → PostgreSQL'e yazılır. Hatalı kayıtlar ayrılır, rapor e-posta ile gönderilir.

**Olay tabanlı bildirim**
Bir izleme sisteminden gelen alarm → önceliğe göre Switch → kritikse Telegram'a anlık mesaj, değilse günlük özete eklenir.

**API entegrasyonu**
Üç farklı servisten paralel veri çekilir → Merge ile birleştirilir → dönüştürülüp tek bir yanıt olarak dış sisteme iletilir. Servislerden biri geçici hata verirse yalnızca o adım tekrar denenir.

---

## Temel kavramlar

| Kavram | Açıklama |
|---|---|
| **Workspace** | Kullanıcıların, workflow'ların ve kimlik bilgilerinin izole edildiği çalışma alanı. Bir ekip veya proje. |
| **Workflow** | Node'lar ve aralarındaki bağlantılardan oluşan iş akışı. Yönlü, döngüsüz bir graf (DAG). |
| **Workflow Version** | Workflow'un değişmez bir anlık görüntüsü. Her execution belirli bir sürüme bağlıdır. |
| **Node** | Akıştaki tek bir adım: HTTP isteği, koşul, veri dönüşümü, onay bekleme vb. |
| **Trigger** | Workflow'u başlatan özel node: manuel, webhook, zamanlayıcı, HTTP event. |
| **Execution** | Bir workflow'un tek bir çalıştırılması. Benzersiz ID, durum ve tam geçmiş taşır. |
| **Node Run** | Bir node'un bir execution içindeki tek bir denemesi; girdi, çıktı, süre ve hata kaydıyla. |
| **Worker** | Node görevlerini kuyruktan alıp çalıştıran bağımsız süreç. Yatay olarak ölçeklenir. |

---

## Nasıl çalışır?

```mermaid
sequenceDiagram
    participant T as Trigger (Webhook / Cron / Manuel)
    participant API as API
    participant O as Orchestrator
    participant Q as Queue (Redis Streams)
    participant W as Worker
    participant DB as PostgreSQL

    T->>API: Olay gelir
    API->>DB: Execution oluştur (idempotency kontrolü)
    API->>O: Execution başlat
    O->>O: DAG'ı derle, hazır node'ları bul
    O->>Q: Hazır node görevlerini kuyruğa at
    Q->>W: Görevi teslim et
    W->>W: Node'u çalıştır (timeout, retry politikası)
    W->>DB: Node Run sonucunu kaydet
    W->>Q: Sonuç event'i + ack
    Q->>O: Sonuç event'i
    O->>O: Bağımlılıkları çözülen yeni node'ları bul
    O->>Q: Sonraki görevler...
    O->>DB: Execution tamamlandı
```

1. **Tetikleme:** Bir olay geldiğinde execution oluşturulur. Aynı olay tekrar gelirse idempotency anahtarı sayesinde ikinci execution açılmaz.
2. **Derleme:** Workflow tanımı DAG'a dönüştürülür, bağımlılıklar çıkarılır.
3. **Zamanlama:** Orchestrator, bütün bağımlılıkları tamamlanmış node'ları kuyruğa atar. Birbirinden bağımsız node'lar aynı anda çalışır.
4. **Çalıştırma:** Worker görevi alır, node'u timeout ve kaynak limitleri içinde çalıştırır, sonucu kalıcı olarak yazar.
5. **İlerleme:** Her sonuç yeni node'ların önünü açar. Koşullu dallarda seçilmeyen kollar `skipped` olarak işaretlenir.
6. **Bekleme:** Onay veya zamanlı bekleme gereken node'larda execution `waiting` durumuna geçer ve worker serbest bırakılır; olay geldiğinde kaldığı yerden devam eder.
7. **Hata:** Hata türüne göre tekrar denenir (exponential backoff); deneme hakkı biterse görev Dead Letter Queue'ya düşer.

**Teslim garantisi:** Sistem *at-least-once* (en az bir kez) teslimat üzerine kuruludur. Bir görev nadiren de olsa iki kez çalışabilir; bu durum idempotency mekanizmalarıyla güvenli hâle getirilir. *Exactly-once* garantisi verilmez, verilmiş gibi davranılmaz.

---

## Öne çıkan özellikler

### Time Travel Debugging
Her node'un girdi ve çıktısı saklanır. Geçmişteki bir execution açılıp herhangi bir adımına gidilebilir, o adımdan itibaren **önceki verilerle yeni bir execution** başlatılabilir ve iki execution arasındaki farklar node bazında karşılaştırılabilir. Hatayı yeniden üretmek için olayın tekrar gelmesini beklemek gerekmez.

### Intelligent Retry & Recovery
Her hata aynı muamele görmez. Ağ zaman aşımı gibi geçici hatalar artan aralıklarla tekrar denenir; yetkisiz erişim gibi kalıcı hatalarda boşuna denenmez. Başarısız bir execution'da yalnızca hatalı node'lar yeniden çalıştırılabilir. Kurtarılamayan görevler Dead Letter Queue'da toplanır, buradan incelenip yeniden kuyruğa alınabilir.

### Workflow Branching & Version Control
Workflow'lar Git mantığıyla yönetilir: sürüm geçmişi, iki sürüm arası yapısal fark (eklenen / silinen / değişen node ve bağlantılar), branch açma ve eski sürüme dönme. Development, staging ve production ortamlarının her biri farklı bir sürümü çalıştırabilir; değişiklik canlıya alınmadan önce test ortamında denenir.

### Human-in-the-Loop
Approval node'u, akışı bir insan kararına kadar durdurur. Yetkili kullanıcılar bekleyen onaylar panelinden onaylar veya reddeder; karara göre akış farklı kollara ayrılır. Süre aşımı politikaları ve tam karar geçmişi tutulur.

### Workflow Simulation
Workflow gerçekten çalıştırılmadan önce analiz edilir: eksik bağlantılar, hatalı yapılandırmalar ve ulaşılamayan node'lar tespit edilir; olası execution yolları çıkarılır; node şemalarından örnek veri üretilerek tahmini çıktılar gösterilir.

### Resource-Aware Execution
Workspace bazlı eşzamanlı execution limitleri, öncelikli kuyruklar ve uzun süren işler için ayrı worker havuzları. Tek bir kullanıcının ağır işleri diğerlerini bekletmez.

### Workflow Intelligence
Execution geçmişinden performans analizi: en yavaş node'lar, en sık hata veren adımlar, süre eğilimleri ve kural tabanlı optimizasyon önerileri. AI entegrasyonu opsiyoneldir; platformun hiçbir temel özelliği AI'ya bağımlı değildir.

---

## Node kütüphanesi

| Kategori | Node'lar |
|---|---|
| **Trigger** | Manual Trigger, Webhook Trigger, Schedule Trigger, HTTP Event Trigger |
| **Logic** | If / Else, Switch, Filter, Merge, Loop, Parallel Execution, Wait, Approval |
| **Data** | JSON Parser, CSV Parser, Data Mapper, Data Validator, Transform, Code Execution |
| **Integration** | HTTP Request, REST API, PostgreSQL, MySQL, Redis, SMTP Email, Telegram, Google Sheets |

Her node aynı standart arayüzü uygular:

- **Input / Output / Configuration Schema:** Pydantic modelleri. Bunlardan otomatik olarak JSON Schema üretilir; arayüzdeki yapılandırma formları bu şemadan oluşturulur.
- **Execution Handler:** Node'un asıl işi.
- **Validation Handler:** Çalıştırmadan önce yapılandırma kontrolü.
- **Error Handler:** Hataların sınıflandırılması (geçici / kalıcı).
- **Timeout, retry ve concurrency politikası.**

Yeni bir node eklemek, çekirdek motora dokunmadan yeni bir sınıf yazıp registry'ye kaydetmekten ibarettir.

---

## Mimari

FlowCore **modüler monolith** olarak başlar: tek bir kod tabanı, net sınırlarla ayrılmış modüller. Ancak API, orchestrator, worker ve scheduler **ayrı süreçler** olarak çalışır ve bağımsız ölçeklenir. Mikroservislerin operasyonel yükü olmadan ölçeklenebilirliğin en kritik kısmı elde edilir.

```mermaid
flowchart LR
    UI[React UI] -->|REST / WebSocket| API

    subgraph Backend
        API[API Gateway<br/>FastAPI]
        AUTH[Auth & Workspace]
        WFM[Workflow Management]
        ORCH[Execution Orchestrator]
        SCH[Scheduler]
        EVT[Event Manager]
        MON[Monitoring]
        NOTIF[Notification]
    end

    API --- AUTH
    API --- WFM
    API --> ORCH
    SCH --> ORCH
    ORCH <-->|görevler / sonuçlar| Q[(Redis Streams)]
    Q <--> W1[Worker]
    Q <--> W2[Worker]
    Q <--> WL[Uzun iş worker havuzu]
    W1 --> SB[Code Sandbox]
    ORCH --> DB[(PostgreSQL)]
    W1 --> DB
    W2 --> DB
    EVT -->|pub/sub| API
    MON --> PROM[Prometheus] --> GRAF[Grafana]
```

| Bileşen | Sorumluluk |
|---|---|
| **API Gateway** | HTTP ve WebSocket girişi, doğrulama, rate limiting, yönlendirme |
| **Auth & Workspace** | JWT, API key, RBAC, workspace izolasyonu |
| **Workflow Management** | Workflow CRUD, sürümleme, branch, doğrulama, simülasyon |
| **Execution Orchestrator** | DAG derleme, zamanlama, durum makinesi, kurtarma |
| **Scheduler** | Cron tetikleyicileri, gecikmeli işler, onay süre aşımları |
| **Worker** | Node görevlerini çalıştırma, heartbeat, kapasite bildirimi |
| **Queue Manager** | Kuyruk soyutlaması, öncelik, gecikmeli kuyruk, DLQ |
| **Event Manager** | Execution olaylarını yayma (canlı izleme, bildirimler) |
| **Monitoring** | Metrikler, worker ve kuyruk durumu, performans analizi |
| **Notification** | E-posta ve diğer kanallardan bildirim |

Ayrıntılı mimari dokümanları: [docs/architecture](docs/architecture/README.md)

---

## Teknoloji yığını

| Katman | Teknoloji | Neden |
|---|---|---|
| Backend | **Python 3.12 + FastAPI** | Async I/O, Pydantic ile tip güvenli şemalar, otomatik OpenAPI |
| ORM | **SQLAlchemy 2.0 (async)** | Olgun, tip destekli, karmaşık sorgulara uygun |
| Migration | **Alembic** | SQLAlchemy ile yerleşik uyum, sürümlü şema değişiklikleri |
| Veritabanı | **PostgreSQL 16** | İşlemsel tutarlılık, JSONB ile esnek node verisi, `SKIP LOCKED` |
| Queue | **Redis Streams** | Consumer group, ack, pending list ile çökme kurtarma; ek altyapı gerektirmez |
| Önbellek / Pub-Sub | **Redis** | Canlı event dağıtımı, rate limiting, dağıtık kilit |
| Frontend | **React + TypeScript** | Tip güvenliği, geniş ekosistem |
| Workflow Editor | **React Flow** | Node tabanlı editörler için olgun kütüphane |
| UI | **Tailwind CSS, TanStack Query** | Hızlı ve tutarlı arayüz, sunucu durumu yönetimi |
| Real-time | **WebSocket** | Canlı execution izleme |
| Sandbox | **İzole Docker konteyneri** | Code node'u ana süreçten ayrı, kaynak limitli çalışır |
| Container | **Docker + Docker Compose** | Tek komutla tüm ortam |
| Monitoring | **Prometheus + Grafana** | Standart metrik toplama ve görselleştirme |
| Kalite | **ruff, mypy (strict), pytest, eslint, vitest** | Lint, tip kontrolü, test |
| CI | **GitHub Actions** | Her PR'da otomatik kontrol |
| Paket yönetimi | **uv** (backend), **pnpm** (frontend) | Hızlı, tekrarlanabilir kurulum |

---

## Arayüz

Minimalist, teknik ve sade bir SaaS paneli; dark ve light mode.

- **Dashboard:** Toplam ve aktif workflow sayısı, başarılı / başarısız execution, ortalama süre, son aktiviteler.
- **Workflow Editor:** Sürükle-bırak node editörü, yapılandırma paneli, bağlantı yönetimi, çalıştırma kontrolü, canlı execution animasyonu, girdi / çıktı görüntüleyici.
- **Execution Explorer:** Execution geçmişi, hata detayları, node bazlı performans, tekrar çalıştırma, Time Travel Debugging.
- **Worker Monitoring:** Aktif worker'lar, kuyruk uzunlukları, kapasite, CPU / RAM, bekleyen görevler.
- **Version Control:** Sürüm geçmişi, değişiklik karşılaştırma, branch yönetimi, rollback.
- **Approvals:** Bekleyen onaylar ve karar geçmişi.

---

## Güvenlik

- JWT access + refresh token, API key yönetimi
- Rol tabanlı erişim kontrolü (owner, admin, editor, viewer, approver)
- Workspace izolasyonu: her sorgu workspace kapsamındadır
- Kimlik bilgileri veritabanında şifreli saklanır (AES-GCM)
- Rate limiting, audit log, girdi doğrulama
- Webhook'larda HMAC imza doğrulaması
- Kullanıcı kodu ana süreçte **asla** çalıştırılmaz; CPU, bellek, süre ve ağ kısıtlı sandbox kullanılır

---

## Tasarım ilkeleri

- **Önce güvenilirlik:** Execution durumu her adımda kalıcıdır; bir worker çökerse görev başka bir worker tarafından devralınır.
- **Dürüst garantiler:** At-least-once teslimat + idempotency. Olmayan bir garanti varmış gibi sunulmaz.
- **Bekleyen iş kaynak tüketmez:** Onay veya zaman bekleyen execution'lar worker tutmaz.
- **Genişletilebilirlik:** Yeni node, yeni kuyruk implementasyonu veya yeni trigger çekirdeği değiştirmeden eklenir.
- **Gereksiz karmaşıklık yok:** Mikroservis yerine modüler monolith; ihtiyaç doğduğunda ayrıştırılabilir sınırlar.
- **Çalışmayan özellik tamamlanmış sayılmaz:** Eksikler belgelerde açıkça listelenir.

---

## Hızlı başlangıç

Gereksinimler: Docker Desktop, [uv](https://docs.astral.sh/uv/).

```powershell
Copy-Item .env.example .env
docker compose up -d --build --wait
Invoke-RestMethod http://localhost:8000/health   # {"status":"ok", ...}
Invoke-RestMethod http://localhost:8000/ready    # PostgreSQL + Redis kontrolü
```

Web arayüzü ayrı çalışır (Node.js 22.12+), API açıkken http://localhost:5173:

```powershell
cd frontend
npm ci
npm run dev
```

API dokümantasyonu: http://localhost:8000/docs · Geliştirme ortamı ve kontroller: [CONTRIBUTING.md](CONTRIBUTING.md)

### Kimlik doğrulama

```powershell
$api  = "http://localhost:8000/api/v1"
$body = @{ email = "ada@example.com"; password = "correct horse battery"; display_name = "Ada" } | ConvertTo-Json
Invoke-RestMethod "$api/auth/register" -Method Post -ContentType "application/json" -Body $body

$login = Invoke-RestMethod "$api/auth/login" -Method Post -ContentType "application/json" `
  -Body (@{ email = "ada@example.com"; password = "correct horse battery" } | ConvertTo-Json)
$auth = @{ Authorization = "Bearer $($login.data.access_token)" }

$ws = Invoke-RestMethod "$api/workspaces" -Method Post -Headers $auth -ContentType "application/json" `
  -Body (@{ name = "Ops" } | ConvertTo-Json)
Invoke-RestMethod "$api/me" -Headers $auth
```

| Konu | Davranış |
|---|---|
| Access token | JWT (HS256), 15 dk; `Authorization: Bearer …` |
| Refresh token | Opak, 14 gün, DB'de SHA-256 hash; her `/auth/refresh` yenisini verir. Kullanılmış token tekrar gelirse o oturum ailesinin tamamı iptal edilir |
| Refresh taşıma | Yalnızca `httpOnly`, `SameSite=Strict` cookie (yol `/api/v1/auth`); yanıt gövdesinde dönmez, gövdeyle gönderilen token kabul edilmez. Tarayıcı dışı istemciler API key kullanır |
| Workspace kapsamı | Workspace'e ait her uç `/api/v1/workspaces/{id}/…` altında (ör. `/workspaces/{id}/api-keys`); üye olunmayan workspace **404** döner |
| API key | `X-API-Key: fc_<prefix>_<secret>`; yalnızca oluşturulduğunda bir kez gösterilir, kendi rolüyle (owner hariç) tek workspace'te çalışır; üye/anahtar yönetemez |
| Production | `FLOWCORE_JWT_SECRET` en az 32 karakter olmalı, aksi halde uygulama başlamaz |

### Workflow ve node'lar

```powershell
$wsUrl = "$api/workspaces/$($ws.data.workspace.id)"
Invoke-RestMethod "$api/nodes" -Headers $auth          # node kataloğu (portlar, JSON Schema)
$definition = @{
  nodes = @(
    @{ id = "start"; type = "trigger.manual" },
    @{ id = "fetch"; type = "integration.http_request"; config = @{ url = "https://httpbin.org/json" } }
  )
  edges = @(@{ from = "start"; to = "fetch" })
}
Invoke-RestMethod "$wsUrl/workflows/validate" -Method Post -Headers $auth -ContentType "application/json" `
  -Body (@{ definition = $definition } | ConvertTo-Json -Depth 10)
Invoke-RestMethod "$wsUrl/workflows" -Method Post -Headers $auth -ContentType "application/json" `
  -Body (@{ name = "Demo"; definition = $definition } | ConvertTo-Json -Depth 10)
```

| Konu | Davranış |
|---|---|
| Node'lar | Logic: `logic.if` (`true`/`false`), `logic.switch` (her kural kendi portu + `fallback`; `first`/`all` modu), `logic.filter`, `logic.merge` (`a`/`b` girişleri; `append`, `by_index`, `by_key` inner/left join), `logic.approval` (`approved`/`rejected`; süre sınırı ve `on_timeout`), `logic.wait` (en fazla 30 gün), `logic.loop` / `logic.parallel` (config'teki `steps` alt akışını item başına çalıştırır; Parallel `concurrency` kadar aynı anda; en fazla 3 seviye iç içe). Data: `data.transform`, `data.json_parse` (parse/stringify), `data.csv_parse` (header, `columns`, `infer_types`), `data.map` (hedef ← kaynak yol), `data.validate` (`required`, `type`, `min`/`max`, `format`, `enum` → `valid`/`invalid`; ReDoS riski yüzünden serbest regex yok). Integration: `integration.http_request` (REST API node'u), `integration.postgres` (parametreli SQL, `rows`/`execute`, `read_only`), `integration.redis` (get/set/delete/incr/lpush/rpop/publish), `integration.smtp_email` (STARTTLS/TLS). Node süre sınırı workflow'daki `timeout_seconds`, yoksa node'un varsayılanı. Yeni node `flowcore.nodes` entry point'i ile çekirdeğe dokunmadan eklenir |
| Doğrulama | Benzersiz id, kayıtlı tip, config şeması, tek trigger, var olan node/port'lara kenar, döngü yok (döngü yolu raporlanır), bağlantısız/erişilemeyen node yok, item şeması uyumu, expression sözdizimi, yalnızca `$node`, `$input`, `$execution` değişkenleri ve `{{ $node.<id> }}` yalnızca ata node'lara. Tüm sorunlar tek seferde döner |
| Expression'lar | Config içindeki `{{ … }}` kısıtlı bir dilde yazılır (ADR-0008): `$node.<id>.output.<alan>`, `$input.items[0]`, `$execution.id`, literal'ler, `== != < <= > >=`, `and / or / not`, `len lower upper now`. `eval`, aritmetik, attribute erişimi yok. Tek bir `{{ }}` olan metin değerin tipini korur, karışık metinde değerler yazıya çevrilir; olmayan yol `null` döner |
| Sürümler | Her geçerli kayıt değişmez bir `workflow_version` olur (`number`, `parent_version_id`, SHA-256 `checksum`); aynı tanım tekrar kaydedilirse yeni sürüm açılmaz. `base_version_id` eski kalmışsa **409** |
| Branch'ler | `POST /workflows/{id}/branches` `{"name": "dev", "from_version_id": …}` seçilen (varsayılan: aktif) sürümün kopyasıyla branch açar; `POST /workflows/{id}/versions` `{"branch": "dev", "definition": …}` o branch'e kaydeder. `main`'in son sürümü her zaman workflow'un aktif sürümüdür |
| Diff | `GET /workflows/{id}/versions/{a}/diff/{b}`: eklenen, silinen ve değişen node'lar (tip, ad, config, retry, timeout) ve bağlantılar. Node'lar id ile eşleşir; yalnızca tuvaldeki yer değiştiyse `layout_changed` |
| Rollback | `POST /workflows/{id}/rollback` `{"version_id": …, "branch": "main"}` eski bir sürümü yeni sürüm olarak kaydeder, geçmiş silinmez. Başka bir branch'in sürümünü `main`'e almak da aynı uçtur: içerik birleştirilmez, yerine geçer. `base_version_id` eskiyse **409** |
| Ortamlar | `PUT` / `DELETE /workflows/{id}/environments/{env}` (`development`, `staging`, `production`) ortama bir sürüm atar / ortamı boşaltır; production için admin yetkisi gerekir |
| Silme | Soft delete; sürümler saklanır |
| Ağ güvenliği (SSRF) | Ağa çıkan node'lar (HTTP, PostgreSQL, Redis, SMTP) yalnızca genel internet adreslerine gider: loopback, özel ağ, link-local (metadata servisi `169.254.169.254` dahil), IPv6 karşılıkları ve IPv4-mapped adresler reddedilir. Kontrol host adının çözüldüğü IP'lere yapılır ve bağlantı kontrol edilen IP'ye kurulur (DNS rebinding); HTTP'de `Host` başlığı ve TLS adı, SMTP'de sertifika adı korunur. PostgreSQL/Redis IP'ye bağlandığı için TLS sunucu adını doğrulamaz (`sslmode=require` gibi). Redirect izlenmez, ortamdaki proxy ayarı kullanılmaz. Yerel geliştirmede `FLOWCORE_HTTP_NODE_ALLOWED_NETWORKS='["127.0.0.1/32"]'` ile seçilen ağlar açılır |
| Bilinen eksikler | HTTP, PostgreSQL, Redis ve SMTP node'ları item başına değil çalıştırma başına bir kez çalışır (item başına için Loop); şifreler config'te duruyor, şifreli credential'lar Gün 21'de. Loop adımlarında `$node` yok, yalnızca `$input` ve `$loop` |

### Çalıştırma

```powershell
$wf = Invoke-RestMethod "$wsUrl/workflows" -Method Post -Headers $auth -ContentType "application/json" `
  -Body (@{ name = "Selam"; definition = @{
    nodes = @(
      @{ id = "start"; type = "trigger.manual" },
      @{ id = "greet"; type = "data.transform"; config = @{ set = @{ text = "Merhaba {{ `$node.start.output.name }}" } } }
    )
    edges = @(@{ from = "start"; to = "greet" })
  } } | ConvertTo-Json -Depth 10)
$run = Invoke-RestMethod "$wsUrl/workflows/$($wf.data.id)/execute" -Method Post -Headers ($auth + @{ "Idempotency-Key" = "demo-1" }) `
  -ContentType "application/json" -Body (@{ input = @{ name = "Ada" } } | ConvertTo-Json)
Invoke-RestMethod "$wsUrl/executions/$($run.data.id)" -Headers $auth               # status: succeeded
(Invoke-RestMethod "$wsUrl/executions/$($run.data.id)/nodes/greet" -Headers $auth).data.output
```

| Uç | Davranış |
|---|---|
| `POST /workflows/{id}/execute` | Aktif sürümü, `env` verilirse o ortamın, `version_id` verilirse o sürümü arka planda çalıştırır, **202** ve `pending` execution döner. `Idempotency-Key` ile aynı istek tekrar gelirse aynı execution **200** ile döner (execution hâlâ `pending` ise, örneğin ilk istekte kuyruğa iletilemediyse, yeniden başlatılır); anahtar farklı bir istekle kullanılırsa **409** `conflict.idempotency`. Yetki: editor ve üstü |
| `GET /executions` | Yeniden eskiye, cursor sayfalı; `workflow_id` ve `status` filtresi |
| `GET /executions/{id}` | Durum, input, hata, zaman damgaları |
| `GET /executions/{id}/nodes` | Bütün node run'lar (retry denemeleri dahil), veri olmadan |
| `GET /executions/{id}/nodes/{node_id}` | O node'un her denemesi; çözülmüş input, output ve hata ile |
| `POST /executions/{id}/retry` | Başarısız execution'ı arka planda yeniden çalıştırır (**202**). Başarılı olmayan her node yeni bir deneme alır; `{"nodes": [...]}` ile verilen node'lar ve alt akışları başarılı olsalar da yeniden çalışır. Başarılı node'ların çıktısı korunur, başarısız denemeler geçmişte kalır. Başarısız olmayan execution **409** `execution.not_retryable`, bilinmeyen node **422** `execution.unknown_nodes`. Yetki: editor ve üstü |
| `GET /dlq` | Dead letter kayıtları (varsayılan `status=open`; `requeued`, `closed`), yeniden eskiye, cursor sayfalı. Yetki: admin ve üstü |
| `POST /dlq/{id}/requeue` | Kaydın execution'ını yeniden dener (`/retry` gibi), kayıt `requeued` olur (**202**). Açık değilse **409** `dead_letter.resolved` |
| `DELETE /dlq/{id}` | Kaydı hiçbir şey çalıştırmadan kapatır (`closed`); execution `failed` kalır |
| `POST /executions/{id}/cancel` | Bitmemiş execution'ı iptal eder; bekleyen node'lar `cancelled` olur. Çalışan node'lar yalnızca `in_process` modunda durdurulur, kuyruk modunda worker'da sonuna kadar çalışır ve sonucu yok sayılır. Bitmişse **409** `execution.finished` |

### Execution engine çekirdeği

| Konu | Davranış |
|---|---|
| DAG | Sürüm önce doğrulanır, sonra derlenir: node'lar, port bazlı gelen/giden kenarlar, tek trigger, Kahn ile topolojik sıra (eşitlikte tanımdaki sıra) ve geçişli ata kümeleri. Sürümler değişmez olduğundan derlenmiş DAG checksum anahtarlı LRU önbellekte tutulur |
| Durumlar | Execution: `pending → running ⇄ waiting → succeeded / failed / cancelled`. Node run: `pending → queued → running → succeeded / failed / waiting`, `pending → skipped`, iptalde `cancelled`. Geçiş tablosu tek yerde (`executions/state.py`); geçersiz geçiş **409** `execution.illegal_transition`. `started_at` ilk `running`'de, `finished_at` terminal durumda yazılır |
| Veri sözleşmesi | Node'lar item (JSON nesnesi) listesi alır, port bazında item listesi döndürür; sonuç `{"ports": {...}, "metadata": {...}}` olarak saklanır. Node, aktif gelen kenarlarının (kaynağı başarılı ve kenarın portunda item olan) item'larını kenar sırasıyla alır; If'in seçilmeyen kolu boş kalır. Trigger execution input'unu tek item olarak alır. Birden çok giriş portu olan node (Merge) item'ları port bazında da alır (`ctx.inputs`, node run input'unda `ports`). Switch gibi node'ların çıkış portları config'ten gelir; doğrulama ve runner bunları kontrol eder. Config'teki expression'lar yalnızca ata node'ların sonuçlarıyla çözülür: `$node.<id>.output` (ilk item), `.items`, `.ports.<port>`, `.metadata`; atlanan ata `null` okunur. Çözülmüş config ve item'lar node run'ın input'u olarak saklanır |
| Kayıt | `executions`: çalıştırılan sürüm ve workflow'u (sürüm aynı workflow'a ait olmalı, bileşik FK), trigger tipi, input, öncelik (0–9); `(workspace_id, idempotency_key)` unique. `node_runs`: her deneme ayrı satır, `(execution_id, node_id, attempt)` unique (sonuç idempotency anahtarı). Execution geçmişi silinmez |
| Eşzamanlılık | `lock_execution` execution satırını `SELECT … FOR UPDATE` ile kilitler (ADR-0006): bir execution'ı aynı anda tek yazar ilerletir. Kilit ve yarış testleri gerçekten commit eden, ayrı bağlantılı oturumlarla (`committing_sessions`) yazılır; ikinci oturumun kilit beklediği `pg_stat_activity`'den okunur, uyku ile tahmin edilmez |
| Orchestrator | Her adım tek transaction'dır ve execution satırını kilitleyerek başlar: `start` (execution `running`, her node için `pending` node run, trigger kuyruğa), `begin` (node run `running`), `complete` (sonucu yaz, sonra ilerlet), `cancel`. Karar yalnızca DB'deki güncel duruma bakar; geç, tekrar gelen ya da iptalden sonra gelen sonuç yok sayılır. Orchestrator node çalıştırmaz, çalıştırılacak görevleri döndürür |
| Zamanlama | Topolojik sırada tek geçiş: ebeveynlerinin hepsi terminal olan `pending` node, gelen kenarlarından biri item taşıyorsa kuyruğa alınır, taşımıyorsa `skipped` olur; böylece seçilmeyen If kolunun bütün alt ağacı aynı adımda atlanır, birleşen node aktif kolun item'larıyla çalışır. Config expression'ları kuyruğa alınırken çözülür; çözülemezse node çalışmadan `failed` olur |
| Hata ve retry | Hata türleri: `transient` (timeout, ağ, 429/5xx), `permanent` (4xx, beklenmeyen hata), `user` (geçersiz config/expression). Yalnızca `transient` hatalar node'un `retry` politikasıyla tekrar denenir: her deneme yeni node run satırı, gecikme `fixed` ya da `exponential` (üst sınır 5 dk, %50–100 jitter). Kalıcı hata ya da tükenen retry execution'ı `failed` yapar; bekleyen node'lar `skipped`, sıradaki/çalışan node'lar `cancelled` olur, execution'ın `error` alanına node, deneme ve mesaj yazılır. Node timeout'u workflow'daki `timeout_seconds` ya da node tipinin varsayılanıdır; aşılırsa `transient` |
| Dead letter queue | Retry'ı tükenen `transient` hata ya da sonucu kaydedilemeyen node (`engine_error`), execution'ı düşüren transaction'da `dead_letters` satırı bırakır: son hata, node'un bütün denemeleri, son worker. `permanent`/`user` hatalar tekrar aynı şekilde düşeceği için DLQ'ya girmez. Kayıtlar Redis stream yerine PostgreSQL'de: workspace kapsamlı, stream kırpmasından etkilenmez, execution ile ilişkilidir. Execution retry edilince açık kayıtları `requeued` olur |
| Manuel retry | `Orchestrator.retry` başarısız execution'ı yeniden `running` yapar (terminal durumdan tek çıkış, geçiş tablosunun dışında `reopen_execution`) ve yeni denemeleri planlar. Seçilmeyen If kolu yeniden planlanıp yine atlanır. `max_attempts` node'un bütün denemelerini sayar: otomatik retry'ını bitirmiş node her manuel retry'da bir deneme alır. Görevler commit'ten sonra yayımlanamazsa (Redis erişilemez, istek 500) aynı retry ya da requeue çağrısı tekrarlanır: `queued` node run'lar yeniden yayımlanır, çift yayın `begin`'de elenir |
| Idempotency | Trigger: `Idempotency-Key` → `(workspace_id, idempotency_key)` unique. Node: `ctx.idempotency_key` = `execution:node:attempt`, aynı denemenin her teslimatında aynı. Loop/Parallel adımlarında item ve adım numarası da anahtara girer (`execution:loop.{item}.{adım}:attempt`). HTTP Request node'u `idempotency_header` (ör. `Idempotency-Key`) verilirse bu anahtarı gönderir; kullanıcının kendi header'ı önceliklidir |
| Çalıştırma | `InProcessDispatcher` her görevi bir asyncio task'ı olarak API sürecinde çalıştırır; bağımsız node'lar paralel ilerler, aynı execution'ın sonuçları satır kilidiyle sıraya girer. İptal önce DB'yi günceller, sonra yalnızca retry beklemelerini ve node'un kendi kodunu durdurur; orchestrator transaction'ları (satır kilidi tutarken) hiçbir zaman yarıda kesilmez. Node'u çalıştıran `runner.execute_node` her hatayı (çözülen config'in geçersizliği dahil) türüyle birlikte sonuca çevirir |
| Node eşzamanlılığı | Node tipi `max_concurrency` ile aynı anda kaç kopyasının çalışacağını sınırlar (PostgreSQL 10, Redis 20, SMTP 5). Sınır süreç başınadır: N worker en fazla N katı çalıştırır. Görev slot beklerken `queued` kalır, timeout çalışmaya başlayınca işler. Katalogda görünür |
| Bilinen eksikler | `continue_on_fail` yok |

### Kuyruk ve worker'lar

`FLOWCORE_EXECUTION_MODE=queue` (compose'da varsayılan) ile API node çalıştırmaz; görevler Redis Streams üzerinden ayrı worker süreçlerine gider. Varsayılan `in_process` modu tek süreçte çalışır (testler, worker'sız yerel geliştirme).

```powershell
docker compose up -d --build --wait --scale worker=3   # 3 worker (+1 worker-long)
docker compose logs -f worker
# compose dışında, backend/ içinde:
$env:FLOWCORE_EXECUTION_MODE = "queue"; uv run python -m flowcore.worker
```

| Konu | Davranış |
|---|---|
| Akış | API execution'ı kaydedip `fc:control`'e `execution.start` yazar. Orchestrator (API süreçleri, `orchestrators` grubu) başlatır ve hazır node'ları kuyruğa koyar (aşağıda: öncelik). Worker (`workers` grubu) node run'ı `running` yapar, node'u çalıştırır, sonucu `fc:results`'a yazar; orchestrator sonucu kaydedip sıradakileri kuyruğa alır |
| Mesajlar | Yalnızca kimlik ve sonuç taşır (`execution_id`, `node_id`, `attempt`, `node_type`, sonuçta `outcome` JSON). Çözülmüş input, node ayarı ve durum DB'den okunur; doğruluk kaynağı DB'dir. Okunamayan mesaj loglanıp ack'lenir, okuyanı durdurmaz |
| Teslim | At-least-once (ADR-0003): mesaj işi bitip commit edildikten (ve doğurduğu görevler yayımlandıktan) sonra ack'lenir. Tekrar gelen görev `queued` olmadığı için atlanır, tekrar gelen sonuç `handled_at` dolu olduğu için yok sayılır. Stream'ler `MAXLEN ~ 100000` ile kırpılır; sınır aşılırsa okunmamış girdiler de silinir, sınıra ulaşan stream `stream_at_max_length` uyarısı loglar |
| Worker | `FLOWCORE_WORKER_CONCURRENCY` (varsayılan 10) kadar görevi aynı anda çalıştırır; yalnızca boş slot sayısı kadar mesaj okur, böylece meşgul worker iş biriktirmez ve iş boştaki worker'lara gider. `node_runs.worker_id` = `host:pid` |
| Kapanış | SIGTERM/SIGINT: yeni görev alınmaz ve başlatılmaz (node tipi slotu bekleyenler pending kalır), çalışan node'lara `FLOWCORE_WORKER_SHUTDOWN_GRACE_SECONDS` (30 sn) verilir, sonra yalnızca node kodu kesilir; transaction'lar yarıda bırakılmaz. Compose `stop_grace_period: 40s` |
| İptal | DB'de hemen iptal edilir; worker'da hâlâ çalışan node durdurulmaz, bitince sonucu yok sayılır (yan etkisi, örneğin HTTP isteği, gerçekleşir). Worker'a iptal sinyali (`fc:cancel:{execution_id}`) henüz yok |
| Gecikmeli kuyruk | Retry backoff'u süreçte değil Redis'te bekler: `fc:delayed` sorted set, skor = Redis saatine göre bitiş zamanı (ms). Scheduler servisi 500 ms'de bir zamanı gelenleri tek Lua betiğiyle (`ZRANGEBYSCORE` + `ZREM` + `XADD`) hedef stream'e taşır; aynı mesaj iki kez yayımlanamaz, API yeniden başlasa da bekleyen retry kaybolmaz |
| Scheduler | `python -m flowcore.scheduler` (compose: `scheduler`). Lider kilidi `fc:lock:scheduler` (`SET NX PX 10000`, 3 sn'de bir, uzun süren iş sırasında da, yalnızca sahibi Lua ile yeniler); işleri yalnızca lider çalıştırır, `--scale scheduler=2` ile yedek lider ölünce ≤ 10 sn'de devralır, kapanışta kilidi hemen bırakır. İşler: gecikmeli kuyruk (500 ms), cron schedule'ları (1 sn), yayımlanmamış iş taraması (30 sn) |
| Öncelik | Görev üç şeritten birine gider: önceliği 5+ olan execution'ın görevleri `fc:tasks:high`, `long_running` node tipleri `fc:tasks:long`, geri kalanı `fc:tasks:default`. Varsayılan havuz önce `high`'ı, boşsa `default`'u okur ve yalnızca sonuncusunda bekler; her 10 okumadan biri `default`'tan başlar (açlık olmaz). `FLOWCORE_WORKER_POOL=long` ile başlayan worker (`workers-long` grubu, compose'da `worker-long`) yalnızca `long`'u okur |
| Heartbeat | Her worker ve API süreci 5 sn'de bir `fc:worker:{id}` hash'ine (TTL 15 sn) rol, havuz, kapasite, `in_flight`, CPU ve bellek yazar; son vuruş `fc:workers` sorted set'inde tutulur. Kapanışta kaydını siler. Hash'i süresi dolan süreç `offline` sayılır, bir gün sonra listeden düşer |
| Kurtarma | Okuyucular 5 sn'de bir grubun 15 sn'den uzun süredir ack'lenmemiş mesajlarına bakar (`XPENDING`) ve yalnızca sahibi canlı olmayanları (ya da kendi adına kalıp şu an işlemediklerini) `XCLAIM` ile alır. `XAUTOCLAIM` kullanılmaz: uzun süren bir node'un mesajını canlı worker'dan çalardı. Devralınan görevin node run'ı hâlâ `running` ise aynı attempt yeni worker'da baştan çalışır (aynı `idempotency_key`); 3 teslimattan sonra çalıştırılmaz, `transient` hata olarak kaydedilir (retry politikası ve DLQ devreye girer). Orchestrator mesajları da aynı şekilde başka API sürecine geçer |
| İzleme | `GET /api/v1/system/workers` (süreçler, durum, kapasite, CPU/RAM) ve `GET /api/v1/system/queues` (stream uzunluğu, grup başına pending, okunmamış ve en eski bekleme süresi, gecikmeli set). Yalnızca `users.is_platform_admin` (API'den verilmez: `UPDATE users SET is_platform_admin = true WHERE email = '…'`) |
| Yayımlanmamış iş | Commit ile yayımlama arasında süreç ölürse execution `pending`, node run `queued` kalır. Scheduler 30 sn'de bir, 60 sn'den uzun süredir böyle duranları yeniden yayımlar; hedef stream'de okunmamış mesaj varken yayımlamaz, böylece birikmiş kuyruğu büyütmez ([ADR-0012](docs/architecture/adr/0012-node-runs-as-outbox.md)) |

### Trigger'lar

Webhook, schedule ve event yalnızca **aktif** (`is_active`) workflow'u, production ortamına atanan sürümüyle başlatır (atanmamışsa aktif sürümle); manuel çalıştırma her zaman çalışır. Hepsi `queue` modunda çalışan engine'e `fc:control` üzerinden gider.

| Trigger | Kullanım |
|---|---|
| Schedule | `POST /api/v1/workspaces/{ws}/workflows/{id}/schedules` `{"cron": "0 9 * * 1-5", "timezone": "Europe/Istanbul", "input": {}}`; GET / PATCH / DELETE `…/schedules/{sid}`. Beş alanlı cron, IANA saat dilimi (yaz saati dahil). Scheduler zamanı gelen satırları `FOR UPDATE SKIP LOCKED` ile alır, `schedule:{id}:{zaman}` idempotency anahtarıyla execution açar, payload'a `scheduled_at` ekler. Scheduler kapalıyken kaçan çalıştırmalar tek bir çalıştırmaya iner; tekrar açılan schedule şimdiden devam eder |
| Webhook | `POST …/workflows/{id}/webhooks` → `path` ve **bir kez gösterilen** `secret`. Çağıran `POST /hooks/{token}` gönderir, `X-FlowCore-Timestamp: <epoch saniye>` ve `X-FlowCore-Signature: sha256=<"{timestamp}.{gövde}" metninin HMAC-SHA256 hex'i>` ile; gövde (≤ 1 MiB, JSON nesnesi ya da boş) payload olur. `Idempotency-Key` ile aynı olayın tekrarı ilk execution'ı döner. Yanlış imza ya da 5 dakikadan eski (veya ileri) zaman damgası 401: ele geçirilen istek sonradan tekrar gönderilemez; pasif workflow 409. Secret imzayı doğrulamak için düz saklanır; Gün 21'de credential'larla birlikte şifrelenir |
| Event | Workflow `trigger.event` node'u (`{"event": "order.created"}`) ile dinler. `POST /api/v1/workspaces/{ws}/events/{event}` `{"input": {...}}` dinleyen her aktif workflow için bir execution açar (fan-out), editor yetkisi / API key ister |

İmza örneği (PowerShell):

```powershell
$body = '{"order": 42}'
$ts = [DateTimeOffset]::UtcNow.ToUnixTimeSeconds()
$hmac = [System.Security.Cryptography.HMACSHA256]::new([Text.Encoding]::UTF8.GetBytes($secret))
$sig = "sha256=" + (($hmac.ComputeHash([Text.Encoding]::UTF8.GetBytes("$ts.$body")) | ForEach-Object { $_.ToString("x2") }) -join "")
Invoke-RestMethod -Method Post -Uri "http://localhost:8000$path" -Body $body -ContentType "application/json" -Headers @{ "X-FlowCore-Timestamp" = "$ts"; "X-FlowCore-Signature" = $sig }
```

---

## Yol haritası

| Faz | Kapsam |
|---|---|
| 0 | Mimari tasarım |
| 1 | Foundation: iskelet, veritabanı, auth, workspace, workflow CRUD, node sistemi |
| 2 | Execution Engine: DAG, orchestrator, paralel çalışma, node kütüphanesi |
| 3 | Distributed Processing: queue, worker, retry, timeout, idempotency, DLQ |
| 4 | Visual Builder: React Flow editörü, canlı izleme, dashboard |
| 5 | Advanced Features: Time Travel, HITL, Version Control, Simulation, Resource-aware |
| 6 | Production Readiness: güvenlik, monitoring, performans, dokümantasyon |

Günlük plan: [docs/ROADMAP.md](docs/ROADMAP.md) · Ara değerlendirme: [docs/INTERIM_REVIEW.md](docs/INTERIM_REVIEW.md) · Bilinen eksikler: [docs/KNOWN_GAPS.md](docs/KNOWN_GAPS.md)

---

## Katkı kuralları

- Commit mesajları [Conventional Commits](https://www.conventionalcommits.org/) formatında ve atomiktir.
- Her iş kısa ömürlü bir branch'te geliştirilir, PR ile rebase merge yapılır.
- CI (lint, tip kontrolü, testler) geçmeden merge edilmez.
- Ayrıntılar: [CONTRIBUTING.md](CONTRIBUTING.md)
