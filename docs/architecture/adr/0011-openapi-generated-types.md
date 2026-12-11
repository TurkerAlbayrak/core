# ADR-0011: Frontend tipleri OpenAPI'den üretilir

- **Durum:** Kabul edildi
- **Tarih:** 2026-12-08

## Bağlam
Backend şemaları Pydantic ile tanımlı ve FastAPI otomatik OpenAPI üretiyor. Frontend tiplerini elle yazmak senkron dışı kalma riski taşır.

## Karar
`openapi-typescript` ile `frontend/src/api/schema.d.ts` üretilir; istemci `openapi-fetch` ile tip güvenli çağrı yapar. CI'da şema üretilip diff kontrol edilir (üretilmiş dosya güncel değilse hata).

## Sonuçlar
- ✔ Backend değişikliği frontend derlemesinde yakalanır
- ✔ Elle tip bakımı yok
- ✘ Üretim adımı geliştirme akışına eklenir (`pnpm gen:api`)

## Alternatifler
- **Elle yazılmış tipler:** kayma riski.
- **orval / tam istemci üretimi:** daha ağır, React Query hook'larını kendimiz yazmayı tercih ediyoruz.
