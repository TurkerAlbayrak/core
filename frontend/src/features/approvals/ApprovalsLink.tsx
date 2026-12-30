import { NavLink } from "react-router";

import type { Membership } from "../workspaces/queries";
import { PENDING, useApprovals } from "./queries";

/** The menu entry, with the number of approvals waiting for a decision. */
export function ApprovalsLink({
  workspace,
  className,
}: {
  workspace: Membership["workspace"];
  className: string;
}) {
  const pending = useApprovals(workspace.id, { statuses: PENDING });
  const first = pending.data?.pages[0];
  const count = first?.data.length ?? 0;
  return (
    <NavLink
      to={`/w/${workspace.slug}/approvals`}
      className={`flex items-center justify-between gap-2 ${className}`}
    >
      Onaylar
      {count > 0 && (
        <span className="rounded-full bg-accent px-2 text-xs leading-5 text-on-accent">
          {count}
          {first?.meta?.next_cursor && "+"}
          <span className="sr-only"> bekliyor</span>
        </span>
      )}
    </NavLink>
  );
}
