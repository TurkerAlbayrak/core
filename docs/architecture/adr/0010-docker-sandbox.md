# ADR-0010: Code node için Docker sandbox

- **Durum:** Kabul edildi
- **Tarih:** 2026-12-08

## Bağlam
Code node kullanıcı kodu çalıştırır. Ana worker sürecinde çalıştırmak tüm sisteme erişim demektir.

## Karar
Kod, ayrı bir sandbox runner konteynerinde, her çalıştırma için yeni ve kısa ömürlü bir süreçte çalışır:
- Ağ kapalı (`network_mode: none`), read-only kök FS, yalnızca `/tmp` tmpfs
- root olmayan kullanıcı, `no-new-privileges`, varsayılan seccomp profili, tüm capability'ler düşürülmüş
- CPU, bellek ve süre limiti; aşımda süreç öldürülür
- Girdi/çıktı yalnızca JSON (stdin/stdout), boyut sınırlı

## Sonuçlar
- ✔ Ana süreç ve ağ izolasyonu
- ✘ Soğuk başlangıç gecikmesi (yüzlerce ms)
- ✘ Konteyner izolasyonu çekirdek açıklarına karşı tam koruma değildir → belgelenir; gVisor/Firecracker gelecekteki adım

## Alternatifler
- **subprocess + rlimit:** dosya sistemi ve ağ izolasyonu yok.
- **WebAssembly (Pyodide):** güçlü izolasyon ama kütüphane uyumu ve süre maliyeti.
