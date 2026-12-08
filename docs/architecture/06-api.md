# 06 — API Endpoint Listesi

Geliştirme başladıktan sonra tek doğruluk kaynağı otomatik üretilen OpenAPI şemasıdır (`/docs`, `/openapi.json`). Bu liste tasarım aşamasındaki sözleşmedir.

## Genel kurallar

| Konu | Kural |
|---|---|
| Önek | `/api/v1` (sistem ve webhook endpoint'leri hariç) |
| Kimlik doğrulama | `Authorization: Bearer <access_token>` veya `X-API-Key: fc_<prefix>_<secret>` |
| Workspace kapsamı | `X-Workspace-Id` header'ı; kullanıcı üye değilse **404** (varlık sızdırılmaz) |
| Başarılı yanıt | `{ "data": …, "meta": { "next_cursor": "…" } }` |
| Hata yanıtı | `{ "error": { "code": "workflow.invalid", "message": "…", "details": [...], "request_id": "…" } }` |
| Pagination | Cursor tabanlı: `?limit=50&cursor=<opak>`; `limit` en fazla 200 |
| Filtre / sıralama | `?status=failed&workflow_id=…&sort=-created_at` |
| Idempotency | Tetikleyen POST'larda `Idempotency-Key` header'ı |
| Zaman | ISO 8601, UTC |
| Uzun işlemler | `202 Accepted` + kaynak id; durum GET ile veya WS ile izlenir |
| Rate limit | `429` + `Retry-After`; varsayılan kullanıcı başı 100 istek/dk |

## Hata kodları

| HTTP | `error.code` örnekleri |
|---|---|
| 400 | `request.invalid`, `workflow.invalid`, `expression.invalid` |
| 401 | `auth.invalid_credentials`, `auth.token_expired` |
| 403 | `auth.forbidden` (rol yetersiz) |
| 404 | `resource.not_found` |
| 409 | `execution.not_retryable`, `conflict.idempotency`, `version.conflict` |
| 422 | Pydantic doğrulama hataları (`details` alan bazlı) |
| 429 | `rate_limit.exceeded` |
| 500 | `internal` (ayrıntı yalnızca log'da) |

## Rol matrisi

| İzin | owner | admin | editor | viewer | approver |
|---|:-:|:-:|:-:|:-:|:-:|
| Workspace ayarları, silme | ✔ | | | | |
| Üye / API key / credential yönetimi | ✔ | ✔ | | | |
| Workflow oluştur / düzenle / çalıştır | ✔ | ✔ | ✔ | | |
| Görüntüleme (workflow, execution, worker) | ✔ | ✔ | ✔ | ✔ | ✔ |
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
| POST | `/api/v1/auth/register` | Kayıt + kişisel workspace | 4 |
| POST | `/api/v1/auth/login` | Access + refresh token | 4 |
| POST | `/api/v1/auth/refresh` | Token rotation | 4 |
| POST | `/api/v1/auth/logout` | Refresh token ailesini iptal | 4 |
| GET | `/api/v1/me` | Kullanıcı + üyelikler | 4 |

### Workspace & erişim
| Yöntem | Yol | Açıklama | Yetki | Gün |
|---|---|---|---|---|
| GET | `/api/v1/workspaces` | Üye olunan workspace'ler | auth | 4 |
| POST | `/api/v1/workspaces` | Oluştur | auth | 4 |
| PATCH | `/api/v1/workspaces/{id}` | Güncelle | owner | 4 |
| GET | `/api/v1/workspaces/{id}/members` | Üyeler | viewer | 4 |
| POST | `/api/v1/workspaces/{id}/members` | Üye ekle | admin | 4 |
| PATCH | `/api/v1/workspaces/{id}/members/{user_id}` | Rol değiştir | admin | 4 |
| DELETE | `/api/v1/workspaces/{id}/members/{user_id}` | Üye çıkar | admin | 4 |
| GET / POST / DELETE | `/api/v1/api-keys[/{id}]` | API key yönetimi | admin | 4 |
| GET / POST / PATCH / DELETE | `/api/v1/credentials[/{id}]` | Şifreli kimlik bilgileri (değer asla dönmez) | admin | 21 |

### Node kataloğu
| Yöntem | Yol | Açıklama | Gün |
|---|---|---|---|
| GET | `/api/v1/nodes` | Tüm node tipleri, kategori, portlar, config JSON Schema | 5 |
| GET | `/api/v1/nodes/{type}` | Tek node tipi | 5 |

### Workflow
| Yöntem | Yol | Açıklama | Yetki | Gün |
|---|---|---|---|---|
| GET | `/api/v1/workflows` | Liste (filtre: `is_active`, `q`) | viewer | 5 |
| POST | `/api/v1/workflows` | Oluştur (ilk sürümle) | editor | 5 |
| GET | `/api/v1/workflows/{id}` | Detay + aktif sürüm tanımı | viewer | 5 |
| PATCH | `/api/v1/workflows/{id}` | Ad/açıklama; `definition` verilirse yeni sürüm | editor | 5 |
| DELETE | `/api/v1/workflows/{id}` | Soft delete | editor | 5 |
| POST | `/api/v1/workflows/validate` | Kaydetmeden doğrula | editor | 5 |
| GET | `/api/v1/workflows/{id}/versions` | Sürüm geçmişi (`?branch=`) | viewer | 5 |
| GET | `/api/v1/workflows/{id}/versions/{vid}` | Sürüm tanımı | viewer | 5 |
| GET | `/api/v1/workflows/{id}/versions/{a}/diff/{b}` | Yapısal diff | viewer | 18 |
| GET / POST | `/api/v1/workflows/{id}/branches` | Branch listele / oluştur | editor | 18 |
| POST | `/api/v1/workflows/{id}/rollback` | Önceki sürümü yeni sürüm olarak etkinleştir | editor | 18 |
| PUT | `/api/v1/workflows/{id}/environments/{env}` | Ortama sürüm ata | editor / prod: admin | 18 |
| POST | `/api/v1/workflows/{id}/simulate` | Simülasyon raporu | editor | 19 |

### Execution
| Yöntem | Yol | Açıklama | Yetki | Gün |
|---|---|---|---|---|
| POST | `/api/v1/workflows/{id}/execute` | Manuel çalıştır (`input`, `env`, `Idempotency-Key`) → 202 | editor | 7 |
| GET | `/api/v1/executions` | Liste (filtre: workflow, status, tarih) | viewer | 7 |
| GET | `/api/v1/executions/{id}` | Durum + özet | viewer | 7 |
| GET | `/api/v1/executions/{id}/nodes` | Tüm node_run'lar (attempt'ler dahil) | viewer | 7 |
| GET | `/api/v1/executions/{id}/nodes/{node_id}` | Node input/output/hata | viewer | 7 |
| POST | `/api/v1/executions/{id}/cancel` | İptal | editor | 7 |
| POST | `/api/v1/executions/{id}/retry` | Başarısız node'lardan / belirtilen node'lardan tekrar | editor | 10 |
| POST | `/api/v1/executions/{id}/replay` | Belirli node'dan yeni execution (Time Travel) | editor | 16 |
| GET | `/api/v1/executions/{a}/diff/{b}` | Node bazlı karşılaştırma | viewer | 16 |

### Queue, worker, DLQ
| Yöntem | Yol | Açıklama | Yetki | Gün |
|---|---|---|---|---|
| GET | `/api/v1/queues` | Stream uzunlukları, pending, en eski bekleme | admin | 11 |
| GET | `/api/v1/workers` | Worker listesi, kapasite, CPU/RAM, durum | admin | 11 |
| GET | `/api/v1/dlq` | DLQ kayıtları (workspace kapsamlı) | admin | 10 |
| POST | `/api/v1/dlq/{id}/requeue` | Yeniden kuyruğa al | admin | 10 |
| DELETE | `/api/v1/dlq/{id}` | Kaydı kapat | admin | 10 |

### Trigger
| Yöntem | Yol | Açıklama | Yetki | Gün |
|---|---|---|---|---|
| POST | `/hooks/{path_token}` | Webhook; `X-FlowCore-Signature: sha256=…` HMAC | imza | 11 |
| GET / POST | `/api/v1/workflows/{id}/webhooks` | Webhook oluştur (secret bir kez gösterilir) | editor | 11 |
| GET / POST / PATCH / DELETE | `/api/v1/workflows/{id}/schedules[/{sid}]` | Cron tanımları | editor | 11 |

### Approval
| Yöntem | Yol | Açıklama | Yetki | Gün |
|---|---|---|---|---|
| GET | `/api/v1/approvals` | Bekleyen / geçmiş (`?status=`) | viewer | 17 |
| POST | `/api/v1/approvals/{id}/approve` | Onayla (yorum opsiyonel) | approver | 17 |
| POST | `/api/v1/approvals/{id}/reject` | Reddet | approver | 17 |

### Dashboard & intelligence
| Yöntem | Yol | Açıklama | Gün |
|---|---|---|---|
| GET | `/api/v1/stats/overview` | Workflow / execution sayıları, başarı oranı, ortalama süre | 15 |
| GET | `/api/v1/activity` | Son olaylar | 15 |
| GET | `/api/v1/insights/workflows/{id}` | En yavaş node'lar, hata noktaları, öneriler | 20 |
| GET | `/api/v1/audit-logs` | Denetim kaydı (admin) | 21 |

### Realtime
| Yol | Açıklama | Gün |
|---|---|---|
| `WS /api/v1/ws?workspace_id=…` | İlk mesajda token; olay akışı ([02](02-communication.md#akış-4--canlı-izleme)) · istemci `subscribe {execution_id}` ile filtreler | 15 |

## Örnek

```http
POST /api/v1/workflows/0190b7…/execute
Authorization: Bearer eyJ…
X-Workspace-Id: 0190a1…
Idempotency-Key: order-1042

{ "input": { "order_id": 1042 }, "env": "production" }
```
```http
HTTP/1.1 202 Accepted

{ "data": { "execution_id": "0190f2…", "status": "pending" } }
```
