# ADR-0005: Değişmez JSONB workflow sürümleri

- **Durum:** Kabul edildi
- **Tarih:** 2026-12-08

## Bağlam
Bir execution sürerken workflow düzenlenebilir. Execution'ın hangi tanımla çalıştığı her zaman bilinmeli; Time Travel ve Version Control özellikleri sürüm geçmişine dayanır.

## Karar
Workflow tanımı `workflow_versions.definition` (JSONB) içinde tutulur. Sürüm satırları güncellenmez; her değişiklik yeni satırdır (`number`, `branch`, `parent_version_id`, `checksum`). Execution `workflow_version_id`'ye bağlanır. Değişmezlik DB trigger'ıyla da korunur.

## Sonuçlar
- ✔ Execution tekrar üretilebilir; replay ve diff basit
- ✔ Rollback = eski tanımdan yeni sürüm
- ✔ Derlenmiş DAG checksum ile güvenle önbelleklenir
- ✘ Node bazında SQL sorgusu zor (JSONB içinde) → gerekirse GIN index
- ✘ Depolama artar (sürüm başına tam kopya) → tanımlar küçük, kabul edilebilir

## Alternatifler
- **Normalize `nodes`/`edges` tabloları:** sorgulanabilir ama sürümleme ve diff karmaşıklaşır.
- **Event sourcing:** güçlü ama bu süre için fazla.
