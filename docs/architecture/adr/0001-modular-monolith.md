# ADR-0001: Modüler monolith, ayrı süreçler

- **Durum:** Kabul edildi
- **Tarih:** 2026-12-08

## Bağlam
Platformun API, orchestration, node çalıştırma ve zamanlama gibi farklı yük profilleri var. Tek geliştirici ve 23 günlük süre, mikroservislerin getirdiği servis keşfi, dağıtık işlem, ayrı deploy hattı gibi operasyonel yükü kaldıramaz. Buna karşın worker'ların API'den bağımsız ölçeklenmesi şart.

## Karar
Tek repo ve tek Python paketi (`flowcore`) içinde net sınırlı modüller. Çalışma zamanında aynı imajdan dört süreç: `api`, `orchestrator`, `worker`, `scheduler`. Modüller arası çağrı yalnızca `service` katmanından; kurallar `import-linter` ile CI'da zorlanır.

## Sonuçlar
- ✔ Tek deploy birimi, ortak modeller, basit yerel geliştirme
- ✔ Worker ve orchestrator bağımsız ölçeklenir
- ✔ Modül sınırları ileride servis ayrıştırmaya izin verir
- ✘ Tüm süreçler aynı bağımlılık setini taşır (imaj boyutu)
- ✘ Sınır disiplini araçla zorlanmazsa erir → import-linter zorunlu

## Alternatifler
- **Mikroservisler:** operasyonel maliyet süreye sığmaz.
- **Tek süreç monolith:** worker ölçekleme ve çökme izolasyonu yok.
