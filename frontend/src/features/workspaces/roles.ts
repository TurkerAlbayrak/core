import type { Membership } from "./queries";

export const ROLE_NAMES: Record<Membership["role"], string> = {
  owner: "Sahip",
  admin: "Yönetici",
  editor: "Düzenleyici",
  viewer: "İzleyici",
  approver: "Onaylayan",
};

/** Mirrors the `workflows.write` permission of the backend, which has the final say. */
export function canEditWorkflows(role: Membership["role"]): boolean {
  return role === "owner" || role === "admin" || role === "editor";
}

/** Mirrors the `production.promote` permission. */
export function canPromoteToProduction(role: Membership["role"]): boolean {
  return role === "owner" || role === "admin";
}

/** Mirrors the `approvals.decide` permission. */
export function canDecideApprovals(role: Membership["role"]): boolean {
  return role === "owner" || role === "admin" || role === "approver";
}
