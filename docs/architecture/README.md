# Mimari Dokümanları

FlowCore'un Faz 0 (Gün 1) tasarım çıktısı. Diyagramlar Mermaid ile yazılmıştır ve GitHub'da doğrudan render edilir.

| # | Doküman | İçerik |
|---|---|---|
| 01 | [Sistem mimarisi](01-system.md) | Modüler monolith, süreçler, bileşen sorumlulukları, dağıtım görünümü |
| 02 | [İletişim](02-communication.md) | REST, kuyruk, olay akışı; mesaj formatları; sequence diyagramları |
| 03 | [ER diyagramı](03-er.md) | Tablolar, ilişkiler, kısıtlar, index'ler |
| 04 | [Execution engine](04-execution-engine.md) | DAG derleme, durum makineleri, orchestrator algoritması, expression'lar |
| 05 | [Worker & queue](05-worker-queue.md) | Redis Streams, worker yaşam döngüsü, retry, DLQ, scheduler |
| 06 | [API](06-api.md) | Kurallar, rol matrisi, endpoint listesi |
| 07 | [Klasör yapısı](07-folders.md) | Backend / frontend / deploy düzeni, bağımlılık kuralları |
| 08 | [Riskler ve kararlar](08-risks.md) | ADR indeksi, risk kaydı, bilinçli sınırlamalar |

İlgili: [ROADMAP](../ROADMAP.md) · [Implementation plan](../implementation_plan.md)

**Durum:** İnceleme bekliyor. Onaydan sonra ADR durumları "Kabul edildi" olarak güncellenir ve Faz 1'e geçilir.
