# ADR-0009: JWT access + dönen refresh token

- **Durum:** Önerildi
- **Tarih:** 2026-12-08

## Bağlam
API hem tarayıcıdan hem otomasyondan kullanılacak. Oturumlar iptal edilebilmeli; her istekte DB sorgusu istenmiyor.

## Karar
- Access token: JWT (HS256 → ileride RS256), 15 dk, `sub`, `jti` içerir; workspace rolü tokene gömülmez, istek başına önbellekli sorgulanır (rol değişikliği anında etkili)
- Refresh token: opak rastgele değer, DB'de SHA-256 hash, 14 gün, her kullanımda yenisi verilir (rotation). Kullanılmış refresh tekrar gelirse **aile** (`family_id`) tamamen iptal edilir
- Tarayıcıda refresh token `httpOnly`, `Secure`, `SameSite=Strict` cookie
- Otomasyon için workspace kapsamlı API key (hash'li, prefix ile tanınır)

## Sonuçlar
- ✔ Çalınan refresh token tespit edilebilir
- ✔ Access doğrulaması stateless
- ✘ Access token 15 dk boyunca iptal edilemez → kısa ömürle sınırlanır

## Alternatifler
- **Sunucu oturumu:** basit ama her istekte depo erişimi.
- **Uzun ömürlü JWT:** iptal edilemez.
