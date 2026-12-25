import type { NodeType } from "../workflows/queries";

export const CATEGORY_NAMES: Record<NodeType["category"], string> = {
  trigger: "Tetikleyici",
  logic: "Mantık",
  data: "Veri",
  integration: "Entegrasyon",
};
