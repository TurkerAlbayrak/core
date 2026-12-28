import type { Execution, NodeRun } from "./queries";

export type Status = Execution["status"] | NodeRun["status"];

export const STATUS_NAMES: Record<Status, string> = {
  pending: "Bekliyor",
  queued: "Sırada",
  running: "Çalışıyor",
  waiting: "Beklemede",
  succeeded: "Başarılı",
  failed: "Başarısız",
  skipped: "Atlandı",
  cancelled: "İptal edildi",
};

export const TRIGGER_NAMES: Record<Execution["trigger_type"], string> = {
  manual: "Elle",
  webhook: "Webhook",
  schedule: "Zamanlama",
  event: "Olay",
  replay: "Tekrar oynatma",
};
