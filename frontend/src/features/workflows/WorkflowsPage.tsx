import { Link } from "react-router";

import { errorMessage } from "../../api/errors";
import { Button } from "../../components/Button";
import { canEditWorkflows } from "../workspaces/roles";
import { useWorkspace } from "../workspaces/WorkspaceLayout";
import { useWorkflows } from "./queries";

export function WorkflowsPage() {
  const { workspace, role } = useWorkspace();
  const workflows = useWorkflows(workspace.id);
  const items = workflows.data?.pages.flatMap((page) => page.data) ?? [];
  const base = `/w/${workspace.slug}/workflows`;

  return (
    <div className="grid max-w-4xl gap-6 p-6 md:p-10">
      <div className="flex flex-wrap items-center justify-between gap-4">
        <h1 className="text-2xl font-semibold">İş akışları</h1>
        {canEditWorkflows(role) && (
          <Link
            to={`${base}/new`}
            className="grid h-10 place-content-center rounded-md bg-accent px-4 text-sm font-medium text-on-accent hover:opacity-90"
          >
            Yeni iş akışı
          </Link>
        )}
      </div>

      {workflows.isPending && <p className="text-muted">Yükleniyor…</p>}
      {workflows.isError && (
        <div className="grid justify-items-start gap-3">
          <p role="alert" className="text-danger">
            {errorMessage(workflows.error)}
          </p>
          <Button variant="quiet" onClick={() => void workflows.refetch()}>
            Tekrar dene
          </Button>
        </div>
      )}
      {workflows.isSuccess && items.length === 0 && (
        <p className="text-muted">Bu workspace'te henüz iş akışı yok.</p>
      )}
      {items.length > 0 && (
        <ul className="divide-y divide-line rounded-md border border-line bg-surface">
          {items.map((workflow) => (
            <li key={workflow.id}>
              <Link
                to={`${base}/${workflow.id}`}
                className="flex items-baseline justify-between gap-6 px-4 py-3 hover:text-accent"
              >
                <span className="min-w-0 truncate font-medium">{workflow.name}</span>
                <span className="shrink-0 text-sm text-muted">
                  {new Date(workflow.updated_at).toLocaleString("tr-TR", {
                    dateStyle: "medium",
                    timeStyle: "short",
                  })}
                </span>
              </Link>
            </li>
          ))}
        </ul>
      )}
      {workflows.hasNextPage && (
        <Button
          variant="quiet"
          className="justify-self-start"
          disabled={workflows.isFetchingNextPage}
          onClick={() => void workflows.fetchNextPage()}
        >
          Daha fazla göster
        </Button>
      )}
    </div>
  );
}
