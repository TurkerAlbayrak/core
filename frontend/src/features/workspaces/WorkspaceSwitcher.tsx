import { useNavigate } from "react-router";

import type { Membership } from "./queries";

const NEW = "/workspaces/new";

export function WorkspaceSwitcher({
  memberships,
  current,
}: {
  memberships: Membership[];
  current: string;
}) {
  const navigate = useNavigate();
  return (
    <select
      aria-label="Workspace"
      value={`/w/${current}`}
      onChange={(event) => void navigate(event.target.value)}
      className="h-10 w-full rounded-md border border-line bg-surface px-3 text-sm font-medium"
    >
      {memberships.map(({ workspace }) => (
        <option key={workspace.id} value={`/w/${workspace.slug}`}>
          {workspace.name}
        </option>
      ))}
      <option value={NEW}>+ Yeni workspace</option>
    </select>
  );
}
