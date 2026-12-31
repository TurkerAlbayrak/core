# 06 — API Endpoint Listesi

Geliştirme başladıktan sonra tek doğruluk kaynağı otomatik üretilen OpenAPI şemasıdır (`/docs`, `/openapi.json`). Bu liste tasarım aşamasındaki sözleşmedir.

## Genel kurallar

| Konu | Kural |
|---|---|
| Önek | `/api/v1` (sistem ve webhook endpoint'leri hariç) |
| Kimlik doğrulama | `Authorization: Bearer <access_token>` veya `X-API-Key: fc_<prefix>_<secret>`. İkisi birlikte gönderilirse `400 auth.ambiguous_credentials` |
| Workspace kapsamı | Path: workspace'e ait her kaynak `/api/v1/workspaces/{ws}/…` altındadır (`{ws}` = workspace id). Kapsam header ile seçilmez. Kullanıcı üye değilse ya da API key başka workspace'e aitse **404** (varlık sızdırılmaz) |
| Başarılı yanıt | `{ "data": …, "meta": { "next_cursor": "…" } }` |
| Hata yanıtı | `{ "error": { "code": "workflow.invalid", "message": "…", "details": [...], "request_id": "…" } }` |
| Pagination | Cursor tabanlı: `?limit=50&cursor=<opak>`; `limit` en fazla 200 |
| Filtre / sıralama | `?status=failed&workflow_id=…&sort=-created_at` |
| Idempotency | Tetikleyen POST'larda `Idempotency-Key` header'ı |
| Zaman | ISO 8601, UTC |
| Uzun işlemler | `202 Accepted` + kaynak id; durum GET ile veya WS ile izlenir |
| Rate limit | `429` + `Retry-After`; varsayılan kullanıcı başı 100 istek/dk · **Gün 21**'de eklenir, o güne kadar uygulanmaz |

Workspace kapsamı için path seçildi: kural tek, kapsam URL'den okunur (log, link, önbellek anahtarı) ve özel header gerektirmediği için tarayıcıda ek CORS izni istemez. Workspace'e bağlı olmayan uçlar (`/auth`, `/me`, `GET/POST /workspaces`, `/nodes`, `/system`, `/hooks`) önek almaz.

## Hata kodları

| HTTP | `error.code` örnekleri |
|---|---|
| 400 | `request.invalid`, `workflow.invalid`, `expression.invalid` |
| 401 | `auth.invalid_credentials`, `auth.token_expired` |
| 403 | `auth.forbidden` (rol yetersiz) |
| 404 | `resource.not_found` |
| 409 | `execution.not_retryable`, `conflict.idempotency`, `version.conflict`, `approval.already_decided`, `approval.expired` |
| 422 | Pydantic doğrulama hataları (`details` alan bazlı) |
| 429 | `rate_limit.exceeded` |
| 500 | `internal` (ayrıntı yalnızca log'da) |

## Rol matrisi

| İzin | owner | admin | editor | viewer | approver |
|---|:-:|:-:|:-:|:-:|:-:|
| Workspace ayarları, silme | ✔ | | | | |
| Üye / API key / credential yönetimi | ✔ | ✔ | | | |
| Workflow oluştur / düzenle / çalıştır | ✔ | ✔ | ✔ | | |
| Görüntüleme (workflow, execution) | ✔ | ✔ | ✔ | ✔ | ✔ |
| Onay ver / reddet | ✔ | ✔ | | | ✔ |
| Production ortamına terfi | ✔ | ✔ | | | |

## Endpoint'ler

### Sistem
| Yöntem | Yol | Açıklama | Yetki | Gün |
|---|---|---|---|---|
| GET | `/health` | Süreç ayakta mı | — | 2 |
| GET | `/ready` | DB + Redis erişilebilir mi | — | 2 |
| GET | `/metrics` | Prometheus metrikleri | iç ağ | 22 |

### Auth
| Yöntem | Yol | Açıklama | Gün |
|---|---|---|---|
| POST | `/api/v1/auth/register` | Yalnızca kullanıcı kaydı; workspace oluşturmaz (ilk workspace `POST /api/v1/workspaces` ile) | 4 |
| POST | `/api/v1/auth/login` | Access token gövdede; refresh token yalnızca `httpOnly` cookie'de ([ADR-0009](adr/0009-jwt-refresh-rotation.md)) | 4 |
| POST | `/api/v1/auth/refresh` | Token rotation (refresh cookie'den okunur) | 4 |
| POST | `/api/v1/auth/logout` | Refresh token ailesini iptal | 4 |
| GET | `/api/v1/me` | Kullanıcı + üyelikler | 4 |

### Workspace & erişim
| Yöntem | Yol | Açıklama | Yetki | Gün |
|---|---|---|---|---|
| GET | `/api/v1/workspaces` | Üye olunan workspace'ler | auth | 4 |
| POST | `/api/v1/workspaces` | Oluştur | auth | 4 |
| GET | `/api/v1/workspaces/{ws}` | Detay | viewer | 4 |
| PATCH | `/api/v1/workspaces/{ws}` | Güncelle | owner | 4 |
| DELETE | `/api/v1/workspaces/{ws}` | Sil | owner | 4 |
| GET | `/api/v1/workspaces/{ws}/members` | Üyeler | viewer | 4 |
| POST | `/api/v1/workspaces/{ws}/members` | Üye ekle | admin | 4 |
| PATCH | `/api/v1/workspaces/{ws}/members/{user_id}` | Rol değiştir | admin | 4 |
| DELETE | `/api/v1/workspaces/{ws}/members/{user_id}` | Üye çıkar | admin | 4 |
| GET / POST / DELETE | `/api/v1/workspaces/{ws}/api-keys[/{id}]` | API key yönetimi | admin | 4 |
| GET / POST / PATCH / DELETE | `/api/v1/workspaces/{ws}/credentials[/{id}]` | Şifreli kimlik bilgileri (değer asla dönmez) | admin | 21 |

### Node kataloğu
| Yöntem | Yol | Açıklama | Gün |
|---|---|---|---|
| GET | `/api/v1/nodes` | Tüm node tipleri, kategori, portlar, config JSON Schema | 5 |
| GET | `/api/v1/nodes/{type}` | Tek node tipi | 5 |

### Workflow
| Yöntem | Yol | Açıklama | Yetki | Gün |
|---|---|---|---|---|
| GET | `/api/v1/workspaces/{ws}/workflows` | Liste (filtre: `is_active`, `q`) | viewer | 5 |
| POST | `/api/v1/workspaces/{ws}/workflows` | Oluştur (ilk sürümle) | editor | 5 |
| GET | `/api/v1/workspaces/{ws}/workflows/{id}` | Detay + aktif sürüm tanımı | viewer | 5 |
| PATCH | `/api/v1/workspaces/{ws}/workflows/{id}` | Ad/açıklama; `definition` verilirse yeni sürüm | editor | 5 |
| DELETE | `/api/v1/workspaces/{ws}/workflows/{id}` | Soft delete | editor | 5 |
| POST | `/api/v1/workspaces/{ws}/workflows/validate` | Kaydetmeden doğrula | editor | 5 |
| GET | `/api/v1/workspaces/{ws}/workflows/{id}/versions` | Sürüm geçmişi (`?branch=`) | viewer | 5 |
| GET | `/api/v1/workspaces/{ws}/workflows/{id}/versions/{vid}` | Sürüm tanımı | viewer | 5 |
| GET | `/api/v1/workspaces/{ws}/workflows/{id}/versions/{a}/diff/{b}` | Yapısal diff | viewer | 18 |
| POST | `/api/v1/workspaces/{ws}/workflows/{id}/versions` | Bir branch'e yeni sürüm kaydet | editor | 18 |
| GET / POST | `/api/v1/workspaces/{ws}/workflows/{id}/branches` | Branch listele / oluştur | viewer / editor | 18 |
| POST | `/api/v1/workspaces/{ws}/workflows/{id}/rollback` | Önceki sürümü (veya başka bir branch'inkini) yeni sürüm olarak kaydet | editor | 18 |
| GET | `/api/v1/workspaces/{ws}/workflows/{id}/environments` | Ortamlar ve sürümleri | viewer | 18 |
| PUT / DELETE | `/api/v1/workspaces/{ws}/workflows/{id}/environments/{env}` | Ortama sürüm ata / ortamı boşalt | editor / prod: admin | 18 |
| POST | `/api/v1/workspaces/{ws}/workflows/{id}/simulate` | Simülasyon raporu | editor | 19 |

### Execution
| Yöntem | Yol | Açıklama | Yetki | Gün |
|---|---|---|---|---|
| POST | `/api/v1/workspaces/{ws}/workflows/{id}/execute` | Manuel çalıştır (`input`, `env` ya da `version_id`, `Idempotency-Key`) → 202 | editor | 7 |
| GET | `/api/v1/workspaces/{ws}/executions` | Liste (filtre: workflow, status, tarih) | viewer | 7 |
| GET | `/api/v1/workspaces/{ws}/executions/{id}` | Durum + özet | viewer | 7 |
| GET | `/api/v1/workspaces/{ws}/executions/{id}/nodes` | Tüm node_run'lar (attempt'ler dahil) | viewer | 7 |
| GET | `/api/v1/workspaces/{ws}/executions/{id}/nodes/{node_id}` | Node input/output/hata | viewer | 7 |
| POST | `/api/v1/workspaces/{ws}/executions/{id}/cancel` | İptal | editor | 7 |
| POST | `/api/v1/workspaces/{ws}/executions/{id}/retry` | Başarısız execution'ı tekrar çalıştırır: başarılı olmayan node'lar + `nodes` ve alt akışları → 202 | editor | 10 |
| POST | `/api/v1/workspaces/{ws}/executions/{id}/replay` | Belirli node'dan yeni execution (Time Travel) | editor | 16 |
| GET | `/api/v1/workspaces/{ws}/executions/{a}/diff/{b}` | Node bazlı karşılaştırma | viewer | 16 |

### Queue, worker, DLQ
Worker'lar ve kuyruklar tek bir workspace'e değil bütün sisteme aittir: bir worker her workspace'in işini alır, bir stream'de birden çok workspace'in mesajı bulunur. Bu yüzden bu iki uç workspace altında değil, sistem seviyesinde `/api/v1/system/…` altındadır. Erişim workspace rolüyle değil, kullanıcı üzerindeki `is_platform_admin` bayrağıyla verilir (`users.is_platform_admin`; API'den verilmez, veritabanında atanır); workspace admin'i başka workspace'lerin yükünü göremez. Workspace kullanıcısı kendi işlerinin durumunu execution listesinden ve workspace kapsamlı DLQ'dan izler. DLQ kayıtları belirli bir workspace'in execution'ına ait olduğu için workspace altında kalır.

| Yöntem | Yol | Açıklama | Yetki | Gün |
|---|---|---|---|---|
| GET | `/api/v1/system/queues` | Stream uzunlukları, pending, en eski bekleme (tüm sistem) | platform admin | 11 |
| GET | `/api/v1/system/workers` | Worker listesi, kapasite, CPU/RAM, durum (tüm sistem) | platform admin | 11 |
| GET | `/api/v1/workspaces/{ws}/dlq` | DLQ kayıtları (workspace kapsamlı, `status` filtresi, varsayılan `open`) | admin | 10 |
| POST | `/api/v1/workspaces/{ws}/dlq/{id}/requeue` | Execution'ı retry eder → 202 | admin | 10 |
| DELETE | `/api/v1/workspaces/{ws}/dlq/{id}` | Kaydı kapat | admin | 10 |

### Trigger
| Yöntem | Yol | Açıklama | Yetki | Gün |
|---|---|---|---|---|
| POST | `/hooks/{path_token}` | Webhook; `X-FlowCore-Timestamp` + `X-FlowCore-Signature: sha256=…` HMAC | imza | 11 |
| GET / POST / DELETE | `/api/v1/workspaces/{ws}/workflows/{id}/webhooks[/{wid}]` | Webhook oluştur (secret bir kez gösterilir), listele, sil | editor (GET: viewer) | 11 |
| POST | `/api/v1/workspaces/{ws}/events/{event}` | HTTP event: `trigger.event` ile dinleyen her aktif workflow'u başlatır | editor | 11 |
| GET / POST / PATCH / DELETE | `/api/v1/workspaces/{ws}/workflows/{id}/schedules[/{sid}]` | Cron tanımları | editor | 11 |

### Approval
| Yöntem | Yol | Açıklama | Yetki | Gün |
|---|---|---|---|---|
| GET | `/api/v1/workspaces/{ws}/approvals` | Bekleyen / geçmiş (`?status=`, tekrarlanabilir; `?execution_id=`) | viewer | 17 |
| POST | `/api/v1/workspaces/{ws}/approvals/{id}/approve` | Onayla (yorum opsiyonel) | approver | 17 |
| POST | `/api/v1/workspaces/{ws}/approvals/{id}/reject` | Reddet | approver | 17 |

### Dashboard & intelligence
| Yöntem | Yol | Açıklama | Gün |
|---|---|---|---|
| GET | `/api/v1/workspaces/{ws}/stats/overview` | Workflow / execution sayıları, başarı oranı, ortalama süre | 15 |
| GET | `/api/v1/workspaces/{ws}/activity` | Son olaylar | 15 |
| GET | `/api/v1/workspaces/{ws}/insights/workflows/{id}` | En yavaş node'lar, hata noktaları, öneriler | 20 |
| GET | `/api/v1/workspaces/{ws}/audit-logs` | Denetim kaydı (admin) | 21 |

### Realtime
| Yol | Açıklama | Gün |
|---|---|---|
| `WS /api/v1/workspaces/{ws}/ws` | İlk mesajda token; olay akışı ([02](02-communication.md#akış-4--canlı-izleme)) · istemci `subscribe {execution_id}` ile filtreler | 15 |

Olaylar yalnızca neyin değiştiğini söyler (`execution.running`, `node.failed`, …), girdi ve çıktı taşımaz; istemci güncel durumu REST'ten okur. `resync` mesajı arada olay kaybolmuş olabileceğini bildirir. Sunucu bağlantıyı 4000 + HTTP durum koduyla kapatır: 4401 token geçersiz ya da süresi dolmuş, 4403 / 4404 workspace'e erişim yok. Erişim, bağlantı açıkken 30 saniyede bir yeniden denetlenir.

## Örnek

```http
POST /api/v1/workspaces/0190a1…/workflows/0190b7…/execute
Authorization: Bearer eyJ…
Idempotency-Key: order-1042

{ "input": { "order_id": 1042 }, "env": "production" }
```
```http
HTTP/1.1 202 Accepted

{ "data": { "execution_id": "0190f2…", "status": "pending" } }
```
