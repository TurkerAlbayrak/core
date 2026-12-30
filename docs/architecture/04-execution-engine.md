# 04 — Execution Engine Algoritması

Engine üç parçadan oluşur: **derleyici** (tanım → DAG), **durum makineleri** (execution / node run) ve **orchestrator** (DAG'i olaylara göre ilerleten döngü). Node'ları kim çalıştırırsa çalıştırsın (in-process veya worker), engine aynı kalır: aradaki tek arayüz `TaskDispatcher`'dır.

## 1. DAG derleme

Girdi: `workflow_versions.definition` (format: [implementation_plan §6](../implementation_plan.md#6-workflow-tanım-formatı)).

```
compile(definition) -> CompiledDag:
    nodes   = {n.id: NodeSpec(n, registry[n.type])}
    out     = {id: [Edge]}     # port bazlı çıkış kenarları
    in_     = {id: [Edge]}
    trigger = tek trigger node (yoksa / birden fazlaysa hata)
    order   = kahn(nodes, edges)          # döngü varsa CycleError(döngüdeki node'lar)
    ancestors[id] = geçişli ata kümesi    # expression doğrulaması için
    unreachable = nodes - reachable(trigger)  # uyarı
    return CompiledDag(...)
```

**Kahn algoritması** — O(V + E):
```
indeg = {v: len(in_[v])}
queue = [v for v in nodes if indeg[v] == 0]
order = []
while queue:
    v = queue.pop()
    order.append(v)
    for e in out[v]:
        indeg[e.to] -= 1
        if indeg[e.to] == 0: queue.append(e.to)
if len(order) < len(nodes): raise CycleError(nodes - order)
```

Derlenmiş DAG sürüm başına `checksum` anahtarıyla süreç içi LRU önbellekte tutulur (sürümler değişmez, önbellek geçersizleştirme gerekmez).

## 2. Durum makineleri

### Execution

```mermaid
stateDiagram-v2
    [*] --> pending
    pending --> running: orchestrator başlatır
    pending --> cancelled
    running --> waiting: approval / wait node
    waiting --> running: karar / zaman geldi
    running --> succeeded: tüm node'lar terminal, başarısız yok
    running --> failed: retry'ı tükenen node
    running --> cancelled: kullanıcı iptali
    waiting --> cancelled
    waiting --> failed: onay süresi aşıldı (fail politikası)
    succeeded --> [*]
    failed --> [*]
    cancelled --> [*]
```

### Node run

```mermaid
stateDiagram-v2
    [*] --> pending
    pending --> queued: hazır, görev kuyruğa
    pending --> skipped: seçilmeyen kol / üst akış başarısız
    queued --> running: worker aldı
    running --> succeeded
    running --> failed
    running --> waiting: approval / wait
    waiting --> succeeded: onaylandı / süre doldu
    waiting --> failed: reddedildi (alternatif kol yoksa)
    queued --> cancelled
    running --> cancelled
    succeeded --> [*]
    failed --> [*]
    skipped --> [*]
    cancelled --> [*]
```

- Her retry **yeni bir `node_runs` satırıdır** (`attempt + 1`); eski satır `failed` olarak kalır → geçmiş tamdır (Time Travel için gerekli).
- Geçiş tablosu tek bir sözlükte tanımlıdır; `transition(entity, to)` dışında durum değiştirmek yasaktır. Geçersiz geçiş `IllegalTransition` fırlatır.
- Terminal durumlar: `succeeded`, `failed`, `skipped`, `cancelled`.

## 3. Hazırlık (readiness) kuralı

Node'un "etkin" son attempt'i dikkate alınır.

```
is_ready(v):
    v.status == pending
    and all(parent terminal for parent in in_[v])
    and any(edge aktif for edge in in_[v])

edge aktif ⇔ kaynak node succeeded ve kenarın port'u kaynak çıktısında mevcut (boş olmayan port)
```

- **Skip yayılımı:** bir node'un tüm ebeveynleri terminal ama hiçbir gelen kenar aktif değilse → `skipped`. Bu kural tekrar uygulanarak alt ağaç boyunca yayılır.
- **If / Switch:** seçilmeyen port'ların çıktısı boş olur → o kenarlar pasif → alt dal skip.
- **Merge:** tüm gelen kenarlar terminal olana kadar bekler (yukarıdaki kural zaten bunu sağlar); aktif kenarlardaki item'ları birleştirir.
- **Başarısız ebeveyn:** node `continue_on_fail: true` değilse execution `failed` olur ve kalan `pending` node'lar `skipped` işaretlenir.

## 4. Orchestrator döngüsü

```python
async def handle(event):                       # execution.start | node.result | approval.decided | cancel
    async with db.begin():
        ex = await lock_execution(event.execution_id)        # SELECT ... FOR UPDATE
        if ex.status in TERMINAL: return                     # geç gelen/duplicate olay
        if event.kind == "node.result":
            run = await get_run(event.execution_id, event.node_id, event.attempt)
            if run.handled_at is not None: return             # idempotency
            if run.status == "failed":
                if should_retry(run):
                    new = create_attempt(run)                  # pending, attempt+1
                    schedule_delayed(new, backoff(run.attempt))   # outbox
                    return
                if not node(run).continue_on_fail:
                    fail_execution(ex); skip_pending(ex); return
            run.handled_at = now()
        changed = True
        while changed:                                         # skip yayılımı sabit noktaya kadar
            changed = propagate_skips(ex)
        for v in ready_nodes(ex):
            transition(v, "queued")
            outbox.add("task", task_message(ex, v))
        if all_terminal(ex):
            finish_execution(ex)                               # succeeded / failed
        outbox.add("event", ...)                               # UI olayları
```

- **Tek yazar ilkesi:** execution satır kilidi sayesinde aynı execution'ı aynı anda yalnızca bir orchestrator ilerletir; farklı execution'lar paralel işlenir.
- **Olay sırasızlığı:** sonuçlar herhangi bir sırada gelebilir; algoritma yalnızca DB'deki güncel duruma bakar, olay sırasına bağımlı değildir.
- **Kuyruğa yazma:** mesaj transaction içinde değil, commit sonrası yayınlanır; `queued` satırı outbox görevi görür, yukarıdaki `outbox.add` bunu ifade eder ([ADR-0012](adr/0012-node-runs-as-outbox.md)).

### Backoff

```
delay(attempt) = min(max_delay, base * 2^(attempt-1)) * random(0.5, 1.0)   # "equal jitter"
varsayılan: base = 1 sn, max_delay = 5 dk, max_attempts = 3
```

## 5. Veri sözleşmesi ve expression'lar

Node'lar arası veri birimi **item listesidir**:

```json
{ "items": [ { "json": { "id": 1, "total": 40 }, "meta": { "source": "fetch" } } ] }
```

Çıktı port bazındadır: `{ "main": [...] }`, If için `{ "true": [...], "false": [...] }`.

**Expression sözdizimi** ([ADR-0008](adr/0008-restricted-expressions.md)):

| İfade | Anlam |
|---|---|
| `{{ $input.items[0].json.total }}` | Node'un kendi input'u |
| `{{ $node.fetch.output.main[0].json.status }}` | Ata node çıktısı |
| `{{ $execution.id }}`, `{{ $execution.input.order_id }}` | Execution bağlamı |
| `{{ $env.REGION }}` | Workspace değişkeni (secret değil). Workspace değişkenleri gelene kadar kayıtta reddedilir |

- Ayrıştırıcı kendi küçük gramerimizdir (yol erişimi + karşılaştırma + `and/or/not`); `eval` / Jinja kullanılmaz.
- Yalnızca atalara referans verilebilir ve yalnızca motorun sağladığı değişkenler (`$node`, `$input`, `$execution`) kullanılabilir; ikisi de kayıtta doğrulanır (`expression.not_ancestor`, `expression.unknown_variable`).
- Worker, node'u çalıştırmadan önce config'deki expression'ları çözer ve **çözülmüş input'u** `node_runs.input`'a yazar → replay ve diff için deterministik kayıt.

## 6. İptal

`POST /executions/{id}/cancel` → execution `cancelled`, `pending/queued` node'lar `cancelled`. Çalışan node'lar için Redis `fc:cancel:{execution_id}` anahtarı set edilir; worker `NodeContext.cancelled` ile periyodik kontrol eder. İptal sonrası gelen sonuçlar yok sayılır.

### Geçmişten yeniden çalıştırma (replay)

`POST /executions/{id}/replay` bitmiş bir execution'dan **yeni** bir execution üretir; kaynak değişmez. Aynı workflow sürümü ve aynı girdi kullanılır.

- Seçilen node ve alt akışı yeniden çalışır. Bunların dışındaki node'ların başarılı sonuçları, execution'ı oluşturan transaction içinde `reused = true` işaretli `node_runs` satırları olarak kopyalanır; orchestrator onları bitmiş node olarak görür.
- Kaynakta başarılı olmamış diğer node'lar (ör. paralel daldaki hata) yeniden planlanır.
- Kopyalanan satırların zamanları kaynağa aittir; süre ve performans hesaplarına katılmaz.
- Kaynakta hiç kuyruğa girmemiş node'dan başlatılamaz (`execution.node_not_reached`).
- Yeniden çalışan node'ların yan etkileri tekrarlanır: `ctx.idempotency_key` execution'a bağlı olduğundan yeni bir anahtar üretilir.

Retry aynı execution içinde yeni deneme açar ve yalnızca başarısız execution'da çalışır; replay ise başarılı olanlarda da kullanılabilir.

## 7. Bekleme (approval / wait)

Approval ve Wait node'ları sonuç yerine bir bekleme isteği (`NodeResult.wait`) döndürür. Worker bunu diğer sonuçlar gibi yayımlayıp görevi **hemen ack'ler**; orchestrator node run'ı `waiting` yapar. Bekleyen iş worker, zamanlayıcı ya da Redis kaydı tutmaz; bitiş zamanı `node_runs.resume_at` alanındadır, bu yüzden yeniden başlatmadan ve Redis kaybından etkilenmez.

- Kuyrukta ya da çalışan başka node kalmadığında execution da `waiting` olur; paralel dallar bu sırada çalışmaya devam eder.
- **Karar:** `POST /approvals/{id}/approve|reject` execution satırını kilitler, kararı yazar ve sonraki görevleri aynı transaction'da belirler. Aynı anda gelen ikinci karar `approval.already_decided` alır. Yayımlama başarısız olursa node run'lar `queued` kalır ve tarama onları yeniden yayımlar (ADR-0012).
- **Çıkışlar:** girdi item'ları `approved` ya da `rejected` portundan aynen çıkar; karar, veren kişi ve yorum `metadata`'dadır. `rejected` portu bağlı değilse ret execution'ı başarısız yapar; retry soruyu yeniden sorar.
- **Süre aşımı ve Wait:** scheduler saniyede bir zamanı gelenleri arar (`waits.py`); in-process modda bunu API süreci yapar. Süresi dolan onay `expired` olur ve `on_timeout` uygulanır: `fail`, `reject` (`rejected` portu, yoksa hata) ya da `approve`.
- Execution iptal edilir ya da başka bir dalda başarısız olursa bekleyen onaylar `cancelled` olur.
- Bekleyen node'lar Loop / Parallel adımı olamaz.

## 8. Faz geçişi: in-process → dağıtık

```python
class TaskDispatcher(Protocol):
    async def dispatch(self, task: TaskMessage) -> None: ...

InProcessDispatcher   # Gün 7: asyncio.TaskGroup içinde çalıştırır, sonucu doğrudan handle()'a verir
QueueDispatcher       # Gün 9: Redis Streams (fc:control, fc:tasks:*, fc:results)
```

Ayrı bir outbox tablosu yoktur: orchestrator görevi kuyruğa almadan önce node run'ı `queued` olarak commit eder, mesajı ancak görevler yayımlandıktan sonra ack'ler. Commit ile yayımlama arasında süreç ölürse `queued` kalan node run'lar outbox görevi görür; scheduler'ın taraması bunları yeniden kuyruğa alır ([ADR-0012](adr/0012-node-runs-as-outbox.md)).

Engine testleri `InProcessDispatcher` ile hızlı, deterministik çalışır; aynı senaryolar integration testlerinde `QueueDispatcher` ile tekrar koşulur.

## 9. Test edilecek kritik senaryolar

- Doğrusal, paralel (fan-out/fan-in), iç içe If, Switch, Merge
- Döngü tespiti, erişilemeyen node uyarısı
- Aynı sonucun iki kez gelmesi (duplicate delivery)
- Sonuçların ters sırada gelmesi
- Retry sonrası başarı, retry tükenmesi, `continue_on_fail`
- Çalışma sırasında iptal
- Approval bekleme → onay / ret / süre aşımı
