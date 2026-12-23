# Ara değerlendirme (Gün 12, 23 Aralık 2026)

Faz 1–3 planı ile gerçekleşenin karşılaştırması. Plan: [ROADMAP](ROADMAP.md).

## Özet

- Faz 1–3'ün kodu planlanan günlerde yazıldı. **`main`'de ise yalnızca Gün 4'e kadar olan kısım var** (#1–#4); #5–#34 açık ve zincir halinde birbirine bağlı.
- Test: 1001 geçti, 1 atlandı (yalnızca Linux'ta anlamlı). Backend coverage %97,9; hedef %80 idi, CI eşiği %95'e çıkarıldı.

## Plan ve gerçekleşen

| Gün | Plan | Gerçekleşen | PR |
|---|---|---|---|
| 1–3 | Mimari, iskelet, veri katmanı | Tamam, `main`'de | #1–#3 |
| 4 | Auth, workspace, RBAC | Tamam, `main`'de | #4 |
| 5 | Workflow CRUD, node sistemi | Tamam | #5–#8 |
| 6 | DAG, execution state | Tamam | #9–#12 |
| 7 | Orchestrator | Tamam; `continue_on_fail` yok | #13–#16 |
| 8 | Node kütüphanesi | Tamam | #17–#23 |
| 9 | Queue ve worker | Tamam; ayrı orchestrator süreci yerine API içinde | #24–#27 |
| 10 | Retry, idempotency, DLQ | Tamam | #28–#32 |
| 11 | Dayanıklılık, trigger'lar | Tamam; çökme testi `docker kill` yerine süreç içinde | #33–#34 |
| 12 | Stabilizasyon | İnceleme düzeltmeleri, yayımlanmamış iş taraması, uçtan uca test, dokümanlar | `feat/stabilization` |

## Tasarımdan sapmalar

| Plan | Uygulama | Neden |
|---|---|---|
| `outbox` tablosu ve relay | `pending` / `queued` satırları ve tarama | Satır mesajın bütün bilgisini zaten taşıyor ([ADR-0012](architecture/adr/0012-node-runs-as-outbox.md)) |
| `XAUTOCLAIM` | `XPENDING` + heartbeat + `XCLAIM` | Yavaş ama canlı worker'ın görevi çalınmasın |
| DLQ stream'i | `dead_letters` tablosu | Workspace kapsamlı listeleme, kırpılmaya dayanıklılık |
| Webhook secret'ı hash olarak | Düz metin (Gün 21'de şifreli) | HMAC doğrulaması anahtarın kendisini ister |

## Öğrenilenler ve riskler

- **Birleştirme gecikmesi (R8) gerçekleşti.** 30 açık PR'lık zincirde alttaki her düzeltme üsttekilerin hepsini yeniden taşımayı gerektiriyor; hedefi `main` yapılan her PR da yeniden onay bekliyor. Yeni PR'lar yalnızca güncel `main`'den açılacak.
- **Sahte sunucuyla test yetmedi.** STARTTLS, SMTP node'unun varsayılanı olduğu halde hiç çalışmıyordu; ancak gerçek TLS ile test yazılınca ortaya çıktı.
- **Sonraki risk:** Faz 4 (Gün 13) frontend'i bu API'ye dayanıyor; zincir birleşmeden frontend PR'ları `main`'den açılamaz.

Kalan eksikler: [KNOWN_GAPS.md](KNOWN_GAPS.md).
