# ADR-0006: Execution satır kilidiyle orchestrator eşzamanlılığı

- **Durum:** Kabul edildi
- **Tarih:** 2026-12-08

## Bağlam
Paralel dallardan sonuçlar aynı anda gelebilir; birden fazla orchestrator kopyası çalışabilir. Aynı execution'ı iki süreç aynı anda ilerletirse bir node iki kez kuyruğa atılabilir veya merge erken tetiklenebilir.

## Karar
Orchestrator her olayı bir transaction içinde işler ve önce `SELECT … FROM executions WHERE id = :id FOR UPDATE` alır. Karar yalnızca DB'deki güncel duruma göre verilir.

## Sonuçlar
- ✔ Aynı execution için seri, farklı execution'lar için paralel işlem
- ✔ Olay sırasından bağımsız doğruluk
- ✘ Çok geniş fan-in'de kilit beklemesi → kabul edilebilir; transaction'lar kısa tutulur
- ✘ Uzun transaction'dan kaçınmak için node çalıştırma asla bu kilit içinde yapılmaz

## Alternatifler
- **Tek orchestrator süreci:** tek hata noktası.
- **Redis dağıtık kilit:** DB ile atomik değil.
- **Advisory lock:** mümkün; satır kilidi aynı transaction'daki yazımlarla daha doğal.
