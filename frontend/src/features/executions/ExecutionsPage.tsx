import { Link, useSearchParams } from "react-router";

import { errorMessage } from "../../api/errors";
import { Button } from "../../components/Button";
import { formatDateTime, formatDuration, secondsBetween } from "../../lib/format";
import { useWorkflows } from "../workflows/queries";
import { useWorkspace } from "../workspaces/WorkspaceLayout";
import { type Execution, useExecutions } from "./queries";
import { STATUS_NAMES, TRIGGER_NAMES } from "./status";
import { StatusLabel } from "./StatusIcon";

const STATUSES = ["pending", "running", "waiting", "succeeded", "failed", "cancelled"] as const;
const SELECT = "h-10 max-w-60 rounded-md border border-line bg-surface px-3";

/** Every execution of the workspace. The filters live in the address, so they can be shared. */
export function ExecutionsPage() {
  const { workspace } = useWorkspace();
  const [params, setParams] = useSearchParams();
  const workflowId = params.get("workflow") ?? undefined;
  const status = STATUSES.find((name) => name === params.get("status"));
  const executions = useExecutions(workspace.id, { workflowId, status });
  const workflows = useWorkflows(workspace.id);
  const items = executions.data?.pages.flatMap((page) => page.data) ?? [];
  const options = workflows.data?.pages.flatMap((page) => page.data) ?? [];

  const filter = (name: string, value: string) => {
    setParams(
      (current) => {
        if (value) current.set(name, value);
        else current.delete(name);
        return current;
      },
      { replace: true },
    );
  };

  return (
    <div className="grid max-w-5xl gap-6 p-6 md:p-10">
      <h1 className="text-2xl font-semibold">Çalıştırmalar</h1>
      <div className="flex flex-wrap items-center gap-4 text-sm">
        <label className="flex items-center gap-2">
          İş akışı
          <select
            className={SELECT}
            value={workflowId ?? ""}
            onChange={(event) => {
              filter("workflow", event.target.value);
            }}
          >
            <option value="">Hepsi</option>
            {workflowId && !options.some(({ id }) => id === workflowId) && (
              <option value={workflowId}>Seçili iş akışı</option>
            )}
            {options.map(({ id, name }) => (
              <option key={id} value={id}>
                {name}
              </option>
            ))}
          </select>
        </label>
        {workflows.hasNextPage && (
          <Button
            variant="quiet"
            disabled={workflows.isFetchingNextPage}
            onClick={() => void workflows.fetchNextPage()}
          >
            Diğer iş akışları
          </Button>
        )}
        <label className="flex items-center gap-2">
          Durum
          <select
            className={SELECT}
            value={status ?? ""}
            onChange={(event) => {
              filter("status", event.target.value);
            }}
          >
            <option value="">Hepsi</option>
            {STATUSES.map((name) => (
              <option key={name} value={name}>
                {STATUS_NAMES[name]}
              </option>
            ))}
          </select>
        </label>
      </div>

      {executions.isPending && <p className="text-muted">Yükleniyor…</p>}
      {executions.isError && (
        <div className="grid justify-items-start gap-3">
          <p role="alert" className="text-danger">
            {errorMessage(executions.error)}
          </p>
          <Button variant="quiet" onClick={() => void executions.refetch()}>
            Tekrar dene
          </Button>
        </div>
      )}
      {executions.isSuccess && items.length === 0 && (
        <p className="text-muted">
          {workflowId || status ? "Bu filtreye uyan çalıştırma yok." : "Henüz çalıştırma yok."}
        </p>
      )}
      {items.length > 0 && (
        <ul
          aria-label="Çalıştırmalar"
          className="divide-y divide-line rounded-md border border-line bg-surface"
        >
          {items.map((item) => (
            <li key={item.id}>
              <Row execution={item} name={item.workflow_name} />
            </li>
          ))}
        </ul>
      )}
      {executions.hasNextPage && (
        <Button
          variant="quiet"
          className="justify-self-start"
          disabled={executions.isFetchingNextPage}
          onClick={() => void executions.fetchNextPage()}
        >
          Daha fazla göster
        </Button>
      )}
    </div>
  );
}

function Row({ execution, name }: { execution: Execution; name: string }) {
  const { workspace } = useWorkspace();
  const seconds = secondsBetween(execution.started_at, execution.finished_at);
  const problem = execution.error?.message;
  return (
    <Link
      to={`/w/${workspace.slug}/executions/${execution.id}`}
      className="grid gap-x-6 gap-y-1 px-4 py-3 hover:text-accent sm:grid-cols-[1fr_auto]"
    >
      <span className="min-w-0 truncate font-medium">{name}</span>
      <time dateTime={execution.created_at} className="text-sm text-muted sm:text-right">
        {formatDateTime(execution.created_at)}
      </time>
      <span className="flex min-w-0 flex-wrap gap-x-3 text-sm">
        <StatusLabel status={execution.status} />
        <span className="text-muted">{TRIGGER_NAMES[execution.trigger_type]}</span>
        {typeof problem === "string" && (
          <span className="min-w-0 truncate text-danger">{problem}</span>
        )}
      </span>
      <span className="text-sm text-muted sm:text-right">
        {seconds !== null && formatDuration(seconds)}
      </span>
    </Link>
  );
}
