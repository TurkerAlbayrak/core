import type { components } from "./schema";

type ErrorBody = components["schemas"]["ErrorBody"];
type ErrorDetail = components["schemas"]["ErrorDetail"];

export class ApiError extends Error {
  readonly status: number;
  readonly code: string;
  readonly details: ErrorDetail[];
  readonly requestId: string | null;

  constructor(body: Omit<ErrorBody, "details"> & { status: number; details?: ErrorDetail[] }) {
    super(body.message);
    this.name = "ApiError";
    this.status = body.status;
    this.code = body.code;
    this.details = body.details ?? [];
    this.requestId = body.request_id ?? null;
  }
}

function isErrorBody(value: unknown): value is { error: ErrorBody } {
  return (
    typeof value === "object" &&
    value !== null &&
    "error" in value &&
    typeof value.error === "object" &&
    value.error !== null &&
    "code" in value.error
  );
}

/** A proxy in front of the API may answer with something other than our error body. */
export function toApiError(error: unknown, response: Response): ApiError {
  const body = isErrorBody(error)
    ? error.error
    : { code: `http.${response.status}`, message: response.statusText };
  return new ApiError({ ...body, status: response.status });
}

const MESSAGES: Record<string, string> = {
  "auth.invalid_credentials": "E-posta veya parola hatalı.",
  "auth.forbidden": "Bu işlem için yetkiniz yok.",
  "user.email_taken": "Bu e-posta adresiyle bir hesap zaten var.",
  "workspace.slug_taken": "Bu kısa ad kullanılıyor, başka bir tane seçin.",
  "workspace.not_found": "Workspace bulunamadı.",
  "workflow.not_found": "İş akışı bulunamadı.",
  "workflow.version_conflict": "Bu iş akışını siz düzenlerken başkası kaydetti.",
  "workflow_version.not_found": "Sürüm bulunamadı.",
  "workflow_branch.not_found": "Dal bulunamadı.",
  "workflow_branch.exists": "Bu adla bir dal zaten var.",
  "workflow_environment.not_assigned": "Bu ortama bir sürüm atanmamış.",
  "execution.not_found": "Çalıştırma bulunamadı.",
  "execution.finished": "Çalıştırma zaten bitmiş.",
  "execution.not_finished": "Çalıştırma henüz bitmedi.",
  "execution.not_retryable": "Yalnızca başarısız bir çalıştırma tekrar denenebilir.",
  "execution.node_not_reached": "Bu adım o çalıştırmada hiç çalışmamış.",
  "execution.different_workflows": "Yalnızca aynı iş akışının çalıştırmaları karşılaştırılabilir.",
  "approval.not_found": "Onay bulunamadı.",
  "approval.already_decided": "Bu onay için karar zaten verilmiş.",
  "approval.expired": "Karar süresi dolmuş.",
  "request.validation_failed": "Bazı alanlar geçersiz.",
};

export function errorMessage(error: unknown): string {
  if (!(error instanceof ApiError)) return "Sunucuya ulaşılamadı. Bağlantınızı kontrol edin.";
  const known = MESSAGES[error.code];
  if (known) return known;
  const reference = error.requestId ? ` (istek no: ${error.requestId})` : "";
  return `Beklenmeyen bir hata oluştu${reference}.`;
}

const FIELD_MESSAGES: Record<string, string> = {
  string_too_short: "Çok kısa.",
  string_too_long: "Çok uzun.",
  string_pattern_mismatch: "Yalnızca küçük harf, rakam ve tire kullanın.",
  missing: "Bu alan zorunlu.",
};

/** Messages of a 422 response by form field name. */
export function fieldErrors(error: unknown): Partial<Record<string, string>> {
  if (!(error instanceof ApiError)) return {};
  return Object.fromEntries(
    error.details.flatMap(({ loc, type, message }) => {
      const field = loc?.[1];
      return field === undefined ? [] : [[String(field), FIELD_MESSAGES[type ?? ""] ?? message]];
    }),
  );
}
