# 08 — Riskler ve Teknik Kararlar

## Teknik kararlar (ADR)

Her önemli karar [`adr/`](adr/) altında **Bağlam → Karar → Sonuçlar → Alternatifler** formatında kayıtlıdır. Kararlar silinmez; değişirse yeni ADR eskisini `Superseded` yapar.

| ADR | Karar | Durum |
|---|---|---|
| [0001](adr/0001-modular-monolith.md) | Modüler monolith, ayrı süreçler | Kabul edildi |
| [0002](adr/0002-redis-streams-queue.md) | Kuyruk olarak Redis Streams | Kabul edildi |
| [0003](adr/0003-at-least-once-delivery.md) | At-least-once teslim + idempotency | Kabul edildi |
| [0004](adr/0004-uuidv7-ids.md) | UUIDv7 birincil anahtarlar | Kabul edildi |
| [0005](adr/0005-immutable-workflow-versions.md) | Değişmez JSONB workflow sürümleri | Kabul edildi |
| [0006](adr/0006-execution-row-lock.md) | Execution satır kilidiyle orchestrator eşzamanlılığı | Kabul edildi |
| [0007](adr/0007-transactional-outbox.md) | Kuyruğa yazımda transactional outbox | Superseded (0012) |
| [0008](adr/0008-restricted-expressions.md) | Kısıtlı expression dili | Kabul edildi |
| [0009](adr/0009-jwt-refresh-rotation.md) | JWT access + dönen refresh token | Kabul edildi |
| [0010](adr/0010-docker-sandbox.md) | Code node için Docker sandbox | Kabul edildi |
| [0011](adr/0011-openapi-generated-types.md) | Frontend tipleri OpenAPI'den | Kabul edildi |
| [0012](adr/0012-node-runs-as-outbox.md) | Outbox olarak node run'lar | Kabul edildi |

## Risk kaydı

Olasılık / etki: D (düşük), O (orta), Y (yüksek).

| # | Risk | Olasılık | Etki | Önlem | Tetikleyici / izleme |
|---|---|:-:|:-:|---|---|
| R1 | Kapsam 23 güne sığmaz | Y | Y | Öncelik sırası (plan §1), Gün 12 tampon, Faz 5 özellikleri bağımsız ve kesilebilir | Gün sonu plan/gerçekleşen farkı > 1 gün |
| R2 | Duplicate veya kayıp görev | O | Y | Yayımlanmamış iş taraması, `(execution, node, attempt)` unique, koşullu UPDATE, chaos testleri | Integration testlerinde duplicate senaryosu |
| R3 | Orchestrator yarış durumu | O | Y | Execution satır kilidi, tek geçiş fonksiyonu, eşzamanlı sonuç testleri | Paralel fan-in testleri |
| R4 | Redis kaybı / yeniden başlatma | D | O | Redis yalnızca taşıma; DB'den kurtarma taraması (`pending` execution ve `queued` node_run'lar) | `/ready` false, kuyruk boş ama `queued` node var |
| R5 | Büyük node çıktıları DB'yi şişirir | O | O | 1 MB çıktı limiti, saklama politikası (Faz 6) | `node_runs` tablo boyutu metriği |
| R6 | Expression dili güvenlik açığı | D | Y | `eval` yok, kendi gramer, ata kısıtı, fuzz testi | Güvenlik testleri |
| R7 | Sandbox kaçışı | D | Y | Ağsız, read-only, seccomp, kullanıcı ≠ root, kaynak limitleri; tam izolasyon garanti edilmez ve belgelenir | Gün 21 güvenlik kontrol listesi |
| R8 | Review gecikmesi akışı durdurur | O | O | Küçük PR'lar, stacked PR, sabit review saati | Açık PR yaşı > 1 gün |
| R9 | Frontend süresi hafife alınır | Y | O | JSON Schema'dan form üretimi, hazır bileşenler, görsel cila sona | Gün 14 sonunda editör kaydetmiyorsa |
| R10 | Windows ↔ Linux ortam farkları | O | D | Her şey Docker'da, CI Linux, `.gitattributes` ile LF | CI'da geçip lokalde kırılan testler |
| R11 | Async SQLAlchemy + pytest karmaşıklığı | O | O | Gün 3'te test altyapısını ilk iş kurmak, transaction rollback fixture | Yavaş / kararsız testler |
| R12 | Tek geliştirici bilgi yoğunlaşması | Y | D | ADR'ler, günlük rapor, PR açıklamaları | — |

## Bilinçli sınırlamalar

Bunlar eksik değil, kapsam kararlarıdır; uygulamadaki eksikler [KNOWN_GAPS.md](../KNOWN_GAPS.md)'dedir:

- Exactly-once yan etki garantisi yok (ADR-0003)
- Tek PostgreSQL örneği; replikasyon/HA yok
- Redis tek örnek; Sentinel/Cluster yok
- Otomatik worker ölçekleme yok (metrikler mevcut, karar manuel)
- Çoklu bölge, çok kiracılı faturalandırma yok
- Loop node'u iç içe alt akış olarak sınırlı derinlikte (varsayılan 3)
