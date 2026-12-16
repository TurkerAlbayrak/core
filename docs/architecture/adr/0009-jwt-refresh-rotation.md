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
- ✘ Register, e-postanın kayıtlı olduğunu `409 user.email_taken` ile açıkça söylüyor (bilinçli ödünleşim). Login ise bu bilgiyi gizliyor: aynı hata mesajı, eşit süre. Register'da gizlemenin tek tutarlı yolu e-posta doğrulamasıdır: her kayıt `202` "e-postanı kontrol et" döner, kayıtlı adrese "bu adresle zaten hesabın var" e-postası gider. Bunun için SMTP ve doğrulama akışı gerekiyor; Faz 1 planında yok. Sayım (enumeration) riskini Gün 21'deki rate limit (IP ve e-posta başına) sınırlıyor. Doğrulama akışı eklendiğinde register bu davranışa geçecek
- ✘ Aynı refresh token'la eşzamanlı iki istek (ör. iki sekme aynı anda yenilerse) ikincisini reuse saydırır ve o girişin token ailesini iptal eder. **Karar: frontend'de sekmeler arası tek yenileme kuyruğu**, sunucuda tolerans süresi yok. Frontend yenilemeyi `navigator.locks.request("flowcore-refresh", …)` (Web Locks API) içinde yapar: kilit aynı origin'deki tüm sekmelerde ortaktır, sekme başına bir kuyruk bu durumu çözmez. Kilidi alan sekme önce başka bir sekmenin az önce yenileyip yenilemediğine bakar (`BroadcastChannel` ile paylaşılan son access token ve süresi); yenilenmişse onu kullanır, değilse `/auth/refresh` çağırır. Cookie tarayıcıda ortak olduğu için sıradaki istek zaten yeni refresh token'ı gönderir. Tolerans süresi seçilmedi: sunucu yalnızca hash sakladığı için ikinci isteğe aynı yeni token verilemez, ailede ikinci bir dal açmak gerekir; bu da çalınan bir token'ın o süre içinde tespit edilmeden kullanılabilmesi demek. Kalan risk: yenileme yanıtı ağda kaybolursa (cookie yazılmadan) sonraki deneme eski token'ı gönderir ve kullanıcı yeniden giriş yapar; bu nadir durum kabul edildi
- ✘ Kullanıcı adına çalışan bir CLI şimdilik yok (bilinçli karar). API key bir workspace'e ve role bağlıdır, bir kullanıcıya değil: `/me`, workspace listesi, üye ve API key yönetimi API key ile yapılamaz. Bu işlemler tarayıcı oturumu gerektirir; otomasyon yalnızca tek workspace içindeki workflow/execution işlerini yapar. İleride gerekirse kullanıcıya bağlı kişisel erişim token'ı (PAT) veya OAuth device flow ayrı bir ADR ile eklenir

## Alternatifler
- **Sunucu oturumu:** basit ama her istekte depo erişimi.
- **Uzun ömürlü JWT:** iptal edilemez.
