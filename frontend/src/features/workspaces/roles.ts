import type { Membership } from "./queries";

export const ROLE_NAMES: Record<Membership["role"], string> = {
  owner: "Sahip",
  admin: "Yönetici",
  editor: "Düzenleyici",
  viewer: "İzleyici",
  approver: "Onaylayan",
};
