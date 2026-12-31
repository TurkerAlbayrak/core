# Bilinen eksikler

Faz 1–3 sonu (Gün 12) itibarıyla çalışmayan ya da sınırlı çalışan kısımlar. Bilinçli kapsam kararları [08-risks.md](architecture/08-risks.md)'dedir.

| Alan | Eksik | Plan |
|---|---|---|
| Engine | `continue_on_fail` yok: başarısız node execution'ı bitirir | Planlanmadı |
| Engine | Kuyruk modunda iptal, worker'da çalışan node'u durdurmaz; sonucu yok sayılır | Planlanmadı |
| Süreçler | Ayrı `orchestrator` süreci yok; orchestrator API sürecinin içinde çalışır, API ile birlikte ölçeklenir | Planlanmadı |
| Node'lar | HTTP, PostgreSQL, Redis ve SMTP item başına değil çalıştırma başına bir kez çalışır (item başına için Loop) | Planlanmadı |
| Node'lar | Loop adımlarında `$node` yok, yalnızca `$input` ve `$loop` | Planlanmadı |
| Node'lar | PostgreSQL'de tek bir satır, Redis'te okunan değer boyut sınırı uygulanmadan belleğe alınır | Güvenlik turu (Gün 21) |
| Güvenlik | Node şifreleri ve webhook secret'ları düz metin saklanır | Gün 21 |
| Güvenlik | Webhook uçlarında istek sınırı (rate limit) yok | Gün 21 |
| Kuyruk | Tarama yalnızca `pending` execution ve `queued` node run'ları kapsar; Redis verisi kaybolursa `running` durumdaki node run'ların sonucu gelmeyebilir ve execution açık kalır | Planlanmadı |
| Kuyruk | Stream'ler yaklaşık 100.000 mesajda kırpılır; kırpılan iş taramayla geri gelir ama gecikir | Yük testinde ölçülecek |
| Arayüz | Adım adları, açıklamaları ve form etiketleri node kataloğundan geldiği için İngilizce | Planlanmadı |
| Arayüz | Çıkışları config'e bağlı tek node Switch olduğundan editör bu kuralı kendi içinde bilir; aynı özellikte bir eklenti node'unun çıkışları görünmez | Planlanmadı |
| Arayüz | Workflow etkinleştirme, silme ve node başına retry / timeout ayarı editörde yok; mevcut değerler korunur | Planlanmadı |
| Canlı izleme | Çıkarılan üye ya da süresi dolan token en fazla 30 saniye daha olay alabilir (yalnızca kimlik ve durum, veri değil) | Planlanmadı |
| Canlı izleme | Kullanıcı başına WebSocket bağlantı sınırı yok | Gün 21 |
| Time Travel | Replay her zaman kaynağın workflow sürümünü ve girdisini kullanır; düzeltilmiş yeni sürümle ya da değiştirilmiş girdiyle replay yapılamaz | Planlanmadı |
| Time Travel | Karşılaştırmada listeler sıraya göre eşleşir: başa eklenen bir kayıt sonrakilerin hepsini farklı gösterir | Planlanmadı |
| Onay | Karar bildirimi (e-posta vb.) yok; bekleyen onaylar yalnızca arayüzde ve API'de görünür | Planlanmadı |
| Onay | Bir çalıştırmayı başlatan kişi yetkisi varsa kendi onayını verebilir; birden çok onay veya belirli kişiye atama yok | Planlanmadı |
| Onay | Bekleme süresi çalıştırma süresine katılır; ortalama süreyi yükseltir | Performans figürleri (Gün 20) |
| Sürümler | Branch'ler birleştirilmez (merge yok): bir branch'in sürümünü `main`'e almak `main`'in içeriğinin yerine geçer | Planlanmadı |
| Sürümler | Branch silinemez ve yeniden adlandırılamaz; sürümler değişmez | Planlanmadı |
| Sürümler | Ortam atamalarının geçmişi tutulmaz, yalnızca son atama ve yapan görünür | Audit log (Gün 21) |
| Sürümler | Execution hangi ortamdan başlatıldığını değil, yalnızca sürümünü kaydeder | Planlanmadı |
| Test | Worker çökmesi süreç içinde canlandırılıyor; gerçek `docker kill` ile denenmedi | Final E2E (Gün 23) |
