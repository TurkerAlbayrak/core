# ADR-0009: JWT access + dönen refresh token

- **Durum:** Kabul edildi
- **Tarih:** 2026-12-08

## Bağlam
API hem tarayıcıdan hem otomasyondan kullanılacak. Oturumlar iptal edilebilmeli; her istekte DB sorgusu istenmiyor.

## Karar
- Access token: JWT (HS256 → ileride RS256), 15 dk, `sub`, `jti` içerir; workspace rolü tokene gömülmez, istek başına önbellekli sorgulanır (rol değişikliği anında etkili)
- Refresh token: opak rastgele değer, DB'de SHA-256 hash, 14 gün, her kullanımda yenisi verilir (rotation). Kullanılmış refresh tekrar gelirse **aile** (`family_id`) tamamen iptal edilir
- Refresh token **yalnızca** `httpOnly`, `Secure`, `SameSite=Strict` cookie'de taşınır (path `/api/v1/auth`); yanıt gövdesinde dönmez, istek gövdesinde kabul edilmez. Böylece XSS ile çalıştırılan bir script onu okuyamaz
- Tarayıcı dışı istemciler (CLI, otomasyon) refresh token kullanmaz; workspace kapsamlı API key kullanır
- Otomasyon için workspace kapsamlı API key (hash'li, prefix ile tanınır)

## Sonuçlar
- ✔ Çalınan refresh token tespit edilebilir
- ✔ Access doğrulaması stateless
- ✘ Access token 15 dk boyunca iptal edilemez → kısa ömürle sınırlanır
- ✘ Kullanıcı adına çalışan bir CLI şimdilik yok (bilinçli karar). API key bir workspace'e ve role bağlıdır, bir kullanıcıya değil: `/me`, workspace listesi, üye ve API key yönetimi API key ile yapılamaz. Bu işlemler tarayıcı oturumu gerektirir; otomasyon yalnızca tek workspace içindeki workflow/execution işlerini yapar. İleride gerekirse kullanıcıya bağlı kişisel erişim token'ı (PAT) veya OAuth device flow ayrı bir ADR ile eklenir

## Alternatifler
- **Sunucu oturumu:** basit ama her istekte depo erişimi.
- **Uzun ömürlü JWT:** iptal edilemez.
