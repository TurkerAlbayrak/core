# ADR-0003: At-least-once teslim + idempotency

- **Durum:** Kabul edildi
- **Tarih:** 2026-12-08

## Bağlam
Dağıtık sistemde bir worker, işi bitirip ack göndermeden ölebilir. Exactly-once teslim, dış sistemlerle (HTTP, e-posta) yan etkiler söz konusu olduğunda genel olarak sağlanamaz.

## Karar
Görevler **en az bir kez** teslim edilir. Tekrarlar şu katmanlarda etkisizleştirilir:
1. Trigger: `executions(workspace_id, idempotency_key)` unique
2. Node sonucu: `node_runs(execution_id, node_id, attempt)` unique + `UPDATE … WHERE status='running' AND attempt=:a`
3. Orchestrator: `node_runs.handled_at` ile sonuç bir kez işlenir
4. Dış yan etki: node'a `idempotency_key` verilir; destekleyen sistemlere iletilir

## Sonuçlar
- ✔ Dürüst ve test edilebilir garanti
- ✔ Durum tutarlılığı DB kısıtlarıyla korunur
- ✘ Idempotency desteklemeyen dış sistemde yan etki tekrarlanabilir → belgelenir

## Alternatifler
- **At-most-once:** görev kaybı kabul edilemez.
- **Exactly-once iddiası:** doğru değildir, yanıltıcı olur.
