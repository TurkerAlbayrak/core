import { useState } from "react";
import { Link, useNavigate, useParams } from "react-router";

import { errorMessage } from "../../api/errors";
import { Button } from "../../components/Button";
import { formatDateTime, formatDuration, secondsBetween } from "../../lib/format";
import { ApprovalCard } from "../approvals/ApprovalCard";
import { PENDING, useApprovals } from "../approvals/queries";
import { useWorkflow } from "../workflows/queries";
import { canEditWorkflows } from "../workspaces/roles";
import { useWorkspace } from "../workspaces/WorkspaceLayout";
import {
  type Execution,
  isFinished,
  type Run,
  useCancelExecution,
  useExecutions,
  useReplayExecution,
  useRetryExecution,
  useRun,
} from "./queries";
import { RunData } from "./RunData";
import { TRIGGER_NAMES } from "./status";
import { StatusIcon, StatusLabel } from "./StatusIcon";
import { type Bar, timeline } from "./timeline";

export function ExecutionPage() {
  const { executionId = "" } = useParams();
  const { workspace } = useWorkspace();
  const run = useRun(workspace.id, executionId);
  return (
    <div className="grid max-w-6xl gap-6 p-6 md:p-10">
      <Link
        to={`/w/${workspace.slug}/executions`}
        className="justify-self-start text-sm text-accent underline"
      >
        Tüm çalıştırmalar
      </Link>
      {run.data ? (
        // Another execution starts with nothing selected and no error of the previous one.
        <Details key={executionId} run={run.data} readAt={run.dataUpdatedAt} />
      ) : run.error ? (
        <p role="alert" className="text-danger">
          {errorMessage(run.error)}
        </p>
      ) : (
        <p className="text-muted">Yükleniyor…</p>
      )}
    </div>
  );
}

function Details({ run: { execution, nodes }, readAt }: { run: Run; readAt: number }) {
  const { workspace, role } = useWorkspace();
  const navigate = useNavigate();
  const workflow = useWorkflow(workspace.id, execution.workflow_id);
  const retry = useRetryExecution(workspace.id);
  const replay = useReplayExecution(workspace.id);
  const cancel = useCancelExecution(workspace.id);
  const failedNode = execution.error?.node_id;
  const [chosen, setChosen] = useState<string | null>(null);
  const selected = chosen ?? (typeof failedNode === "string" ? failedNode : null);

  const base = `/w/${workspace.slug}`;
  const seconds = secondsBetween(execution.started_at, execution.finished_at);
  const problem = execution.error?.message;
  const failure = retry.error ?? replay.error ?? cancel.error;
  const finished = isFinished(execution);
  const canRun = canEditWorkflows(role);
  const trigger = nodes[0]?.node_id;
  const waiting = nodes.filter((node) => node.status === "waiting");
  const approvals = useApprovals(workspace.id, {
    statuses: PENDING,
    executionId: execution.id,
    enabled: waiting.length > 0,
  });
  const questions =
    waiting.length > 0 ? (approvals.data?.pages.flatMap((page) => page.data) ?? []) : [];
  const resumeAt = waiting.find((node) => node.node_id === selected)?.resume_at;
  // Never queued: there is no earlier result to start from.
  const reached = nodes.some((node) => node.node_id === selected && node.scheduled_at !== null);

  const replayFrom = (nodeId: string) => {
    replay.mutate(
      { executionId: execution.id, nodeId },
      { onSuccess: ({ id }) => void navigate(`${base}/executions/${id}`) },
    );
  };

  return (
    <>
      <header className="grid gap-3">
        <div className="flex flex-wrap items-center justify-between gap-4">
          <h1 className="min-w-0 text-2xl font-semibold break-words">
            {workflow.data?.name ?? "Çalıştırma"}
          </h1>
          <div className="flex flex-wrap gap-2">
            {canRun && execution.status === "failed" && (
              <Button
                disabled={retry.isPending}
                onClick={() => {
                  retry.mutate(execution.id);
                }}
              >
                Kaldığı yerden dene
              </Button>
            )}
            {canRun && finished && trigger !== undefined && (
              <Button
                variant="quiet"
                disabled={replay.isPending}
                onClick={() => {
                  replayFrom(trigger);
                }}
              >
                Baştan çalıştır
              </Button>
            )}
            {canRun && !finished && (
              <Button
                variant="quiet"
                disabled={cancel.isPending}
                onClick={() => {
                  cancel.mutate(execution.id);
                }}
              >
                İptal et
              </Button>
            )}
            <Link
              to={`${base}/workflows/${execution.workflow_id}?run=${execution.id}`}
              className="grid h-10 place-content-center rounded-md border border-line bg-surface px-4 text-sm font-medium hover:border-accent"
            >
              Editörde aç
            </Link>
          </div>
        </div>
        <p className="flex flex-wrap gap-x-4 gap-y-1 text-sm">
          <span role="status" className="font-medium">
            <StatusLabel status={execution.status} />
          </span>
          <span className="text-muted">{TRIGGER_NAMES[execution.trigger_type]}</span>
          <time dateTime={execution.created_at} className="text-muted">
            {formatDateTime(execution.created_at)}
          </time>
          {seconds !== null && <span className="text-muted">{formatDuration(seconds)}</span>}
        </p>
        {execution.parent_execution_id && (
          <p className="text-sm">
            <Link
              to={`${base}/executions/${execution.parent_execution_id}`}
              className="text-accent underline"
            >
              Önceki bir çalıştırmanın
            </Link>{" "}
            <strong className="font-medium">{execution.replay_from_node}</strong> adımından
            başlatıldı.
          </p>
        )}
        {typeof problem === "string" && (
          <p className="text-sm break-words text-danger">
            {typeof failedNode === "string" && <strong>{failedNode}: </strong>}
            {problem}
          </p>
        )}
        {failure && (
          <p role="alert" className="text-sm text-danger">
            {errorMessage(failure)}
          </p>
        )}
        <Compare execution={execution} />
      </header>

      {questions.length > 0 && (
        <section aria-label="Bekleyen onaylar" className="grid gap-3">
          <h2 className="text-lg font-semibold">Karar bekliyor</h2>
          {questions.map((approval) => (
            <ApprovalCard key={approval.id} approval={approval} />
          ))}
        </section>
      )}

      <div className="grid items-start gap-6 lg:grid-cols-[3fr_2fr]">
        <Timeline run={{ execution, nodes }} now={readAt} selected={selected} select={setChosen} />
        {selected !== null && (
          <section
            aria-label={`${selected} adımı`}
            className="grid min-w-0 gap-4 rounded-md border border-line bg-surface p-4"
          >
            <div className="flex flex-wrap items-center justify-between gap-3">
              <h2 className="min-w-0 font-semibold break-words">{selected}</h2>
              {canRun && finished && reached && (
                <Button
                  variant="quiet"
                  disabled={replay.isPending}
                  onClick={() => {
                    replayFrom(selected);
                  }}
                >
                  Bu adımdan çalıştır
                </Button>
              )}
            </div>
            {resumeAt && (
              <p className="text-sm text-muted">Bekleme sonu: {formatDateTime(resumeAt)}</p>
            )}
            <RunData key={selected} executionId={execution.id} nodeId={selected} />
          </section>
        )}
      </div>
    </>
  );
}

function Compare({ execution }: { execution: Execution }) {
  const { workspace } = useWorkspace();
  const navigate = useNavigate();
  const others = useExecutions(workspace.id, { workflowId: execution.workflow_id });
  const parent = execution.parent_execution_id;
  const options = (others.data?.pages.flatMap((page) => page.data) ?? []).filter(
    ({ id }) => id !== execution.id && id !== parent,
  );
  if (!parent && options.length === 0) return null;
  return (
    <label className="flex flex-wrap items-center gap-2 text-sm">
      Karşılaştır
      <select
        className="h-10 max-w-full rounded-md border border-line bg-surface px-3"
        value=""
        onChange={(event) => {
          // The other one goes on the left: it is what this execution is measured against.
          void navigate(
            `/w/${workspace.slug}/executions/${event.target.value}/compare/${execution.id}`,
          );
        }}
      >
        <option value="" disabled>
          Çalıştırma seçin
        </option>
        {parent && <option value={parent}>Kaynak çalıştırma</option>}
        {options.map((other) => (
          <option key={other.id} value={other.id}>
            {new Date(other.created_at).toLocaleString("tr-TR")} ·{" "}
            {TRIGGER_NAMES[other.trigger_type]}
          </option>
        ))}
      </select>
    </label>
  );
}

type TimelineProps = {
  run: Run;
  now: number;
  selected: string | null;
  select: (nodeId: string) => void;
};

function Timeline({ run: { nodes }, now, selected, select }: TimelineProps) {
  const { bars, slowest } = timeline(nodes, now);
  const attempts = new Set(nodes.filter(({ attempt }) => attempt > 1).map((node) => node.node_id));
  return (
    <section aria-label="Zaman çizelgesi" className="grid min-w-0 gap-3">
      <h2 className="text-lg font-semibold">Zaman çizelgesi</h2>
      {nodes.length === 0 && <p className="text-muted">Henüz bir adım başlamadı.</p>}
      <ol className="divide-y divide-line rounded-md border border-line bg-surface">
        {bars.map((bar) => (
          <li key={bar.run.id}>
            <button
              type="button"
              aria-pressed={bar.run.node_id === selected}
              className="grid w-full grid-cols-[minmax(0,1fr)_auto] items-center gap-x-4 gap-y-2 px-4 py-3 text-left text-sm hover:text-accent aria-pressed:bg-canvas sm:grid-cols-[minmax(0,2fr)_minmax(0,3fr)_6rem]"
              onClick={() => {
                select(bar.run.node_id);
              }}
            >
              <span className="flex min-w-0 items-center gap-2">
                <StatusIcon status={bar.run.status} />
                <span className="truncate font-medium">{bar.run.node_id}</span>
                {attempts.has(bar.run.node_id) && (
                  <span className="shrink-0 text-muted">{bar.run.attempt}. deneme</span>
                )}
              </span>
              <Track bar={bar} />
              <span className="text-right text-muted">
                {bar.seconds !== null && formatDuration(bar.seconds)}
                {bar.run.id === slowest && <span className="block text-ink">En yavaş</span>}
              </span>
            </button>
          </li>
        ))}
      </ol>
    </section>
  );
}

function Track({ bar: { run, start, width } }: { bar: Bar }) {
  if (run.reused)
    return <span className="text-muted max-sm:order-last">Önceki sonuç kullanıldı</span>;
  return (
    <span
      aria-hidden
      className="relative h-2 rounded-full bg-canvas max-sm:order-last max-sm:col-span-2"
    >
      {start !== null && (
        <span
          className={`absolute inset-y-0 min-w-1 rounded-full ${run.status === "failed" ? "bg-failure" : "bg-accent"}`}
          style={{ left: `min(${start}%, 100% - 0.25rem)`, width: `${width}%` }}
        />
      )}
    </span>
  );
}
