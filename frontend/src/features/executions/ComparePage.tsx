import { useState } from "react";
import { Link, useParams } from "react-router";

import { errorMessage } from "../../api/errors";
import { formatDateTime, formatDuration } from "../../lib/format";
import { useWorkspace } from "../workspaces/WorkspaceLayout";
import { findChanges } from "./changes";
import {
  type Execution,
  type ExecutionDiff,
  type NodeDiff,
  type NodeRunDetail,
  useExecutionDiff,
  useNodeAttempts,
} from "./queries";
import { TRIGGER_NAMES } from "./status";
import { StatusLabel } from "./StatusIcon";

const PART_NAMES: Record<NodeDiff["changed"][number], string> = {
  status: "Durum",
  input: "Girdi",
  output: "Çıktı",
  error: "Hata",
};
const MAX_CHANGES = 100;
const MAX_VALUE = 300;

export function ComparePage() {
  const { executionId = "", otherId = "" } = useParams();
  const { workspace } = useWorkspace();
  const diff = useExecutionDiff(workspace.id, executionId, otherId);
  return (
    <div className="grid max-w-6xl gap-6 p-6 md:p-10">
      <h1 className="text-2xl font-semibold">Çalıştırmaları karşılaştır</h1>
      {diff.data ? (
        <Comparison diff={diff.data} />
      ) : diff.error ? (
        <p role="alert" className="text-danger">
          {errorMessage(diff.error)}
        </p>
      ) : (
        <p className="text-muted">Yükleniyor…</p>
      )}
    </div>
  );
}

function Comparison({ diff: { left, right, nodes } }: { diff: ExecutionDiff }) {
  const [open, setOpen] = useState<string | null>(null);
  const changed = nodes.filter((node) => node.changed.length > 0).length;
  return (
    <>
      <div className="grid gap-4 sm:grid-cols-2">
        <Side title="A" execution={left} />
        <Side title="B" execution={right} />
      </div>
      {left.workflow_version_id !== right.workflow_version_id && (
        <p className="text-sm text-muted">
          İki çalıştırma iş akışının farklı sürümlerine ait; adımların ayarları da değişmiş
          olabilir.
        </p>
      )}
      <p>
        {changed === 0
          ? "Adımların sonuçları aynı."
          : `${nodes.length} adımdan ${changed} tanesi farklı.`}
      </p>
      <div className="overflow-x-auto rounded-md border border-line bg-surface">
        <table className="w-full text-left text-sm">
          <thead className="text-muted">
            <tr>
              {["Adım", "A", "B", "Süre farkı", "Değişen"].map((name) => (
                <th key={name} scope="col" className="px-4 py-3 font-medium">
                  {name}
                </th>
              ))}
            </tr>
          </thead>
          <tbody>
            {nodes.map((node) => (
              <NodeRows
                key={node.node_id}
                node={node}
                leftId={left.id}
                rightId={right.id}
                open={open === node.node_id}
                toggle={() => {
                  setOpen(open === node.node_id ? null : node.node_id);
                }}
              />
            ))}
          </tbody>
        </table>
      </div>
    </>
  );
}

function Side({ title, execution }: { title: string; execution: Execution }) {
  const { workspace } = useWorkspace();
  return (
    <Link
      to={`/w/${workspace.slug}/executions/${execution.id}`}
      className="grid gap-1 rounded-md border border-line bg-surface p-4 text-sm hover:border-accent"
    >
      <span className="font-semibold">
        {title} · {formatDateTime(execution.created_at)}
      </span>
      <span className="flex flex-wrap gap-x-3">
        <StatusLabel status={execution.status} />
        <span className="text-muted">
          {TRIGGER_NAMES[execution.trigger_type]}
          {execution.replay_from_node && ` · ${execution.replay_from_node} adımından`}
        </span>
      </span>
    </Link>
  );
}

type NodeRowsProps = {
  node: NodeDiff;
  leftId: string;
  rightId: string;
  open: boolean;
  toggle: () => void;
};

function NodeRows({ node, leftId, rightId, open, toggle }: NodeRowsProps) {
  const { node_id: id, left, right, changed } = node;
  return (
    <>
      <tr className="border-t border-line">
        <th scope="row" className="px-4 py-3 font-medium">
          {changed.length > 0 && left && right ? (
            <button
              type="button"
              aria-expanded={open}
              className="text-left text-accent underline"
              onClick={toggle}
            >
              {id}
            </button>
          ) : (
            id
          )}
        </th>
        <SideCell side={left} />
        <SideCell side={right} />
        <td className="px-4 py-3 whitespace-nowrap">{durationChange(node)}</td>
        <td className="px-4 py-3">
          {changed.length > 0 ? (
            changed.map((part) => PART_NAMES[part]).join(", ")
          ) : (
            <span className="text-muted">Aynı</span>
          )}
        </td>
      </tr>
      {open && (
        <tr>
          <td colSpan={5} className="bg-canvas px-4 py-3">
            <Changes nodeId={id} leftId={leftId} rightId={rightId} />
          </td>
        </tr>
      )}
    </>
  );
}

function SideCell({ side }: { side: NodeDiff["left"] }) {
  if (!side) return <td className="px-4 py-3 text-muted">Yok</td>;
  return (
    <td className="px-4 py-3">
      <StatusLabel status={side.status} />
      <span className="block text-muted">
        {side.duration_seconds !== null && formatDuration(side.duration_seconds)}
        {side.reused && " (önceki sonuç)"}
      </span>
    </td>
  );
}

/** A reused result was not produced again, so there is no second duration to compare. */
function durationChange({ left, right }: NodeDiff): string {
  if (!left || !right || left.reused || right.reused) return "—";
  if (left.duration_seconds === null || right.duration_seconds === null) return "—";
  const change = right.duration_seconds - left.duration_seconds;
  return `${change < 0 ? "−" : "+"}${formatDuration(Math.abs(change))}`;
}

const content = (run: NodeRunDetail | undefined) => ({
  input: run?.input,
  output: run?.output,
  error: run?.error,
});

function Changes({ nodeId, leftId, rightId }: { nodeId: string; leftId: string; rightId: string }) {
  const { workspace } = useWorkspace();
  const left = useNodeAttempts(workspace.id, leftId, nodeId);
  const right = useNodeAttempts(workspace.id, rightId, nodeId);
  const error = left.error ?? right.error;
  if (error)
    return (
      <p role="alert" className="text-danger">
        {errorMessage(error)}
      </p>
    );
  if (!left.data || !right.data) return <p className="text-muted">Yükleniyor…</p>;
  const changes = findChanges(content(left.data.at(-1)), content(right.data.at(-1)), MAX_CHANGES);
  if (changes.length === 0)
    return <p className="text-muted">Verileri aynı, yalnızca durumu farklı.</p>;
  return (
    <div className="grid gap-2">
      <table aria-label={`${nodeId} farkları`} className="w-full table-fixed text-left text-xs">
        <thead className="text-muted">
          <tr>
            <th scope="col" className="py-1 pr-4 font-medium">
              Alan
            </th>
            <th scope="col" className="py-1 pr-4 font-medium">
              A
            </th>
            <th scope="col" className="py-1 font-medium">
              B
            </th>
          </tr>
        </thead>
        <tbody className="align-top font-mono">
          {changes.map(({ path, before, after }) => (
            <tr key={path} className="border-t border-line">
              <th scope="row" className="py-1 pr-4 font-normal break-words">
                {path}
              </th>
              <td className="py-1 pr-4 break-words">{show(before)}</td>
              <td className="py-1 break-words">{show(after)}</td>
            </tr>
          ))}
        </tbody>
      </table>
      {changes.length === MAX_CHANGES && (
        <p className="text-muted">Yalnızca ilk {MAX_CHANGES} fark gösteriliyor.</p>
      )}
    </div>
  );
}

function show(value: unknown): string {
  if (value === undefined) return "—";
  const text = JSON.stringify(value);
  return text.length > MAX_VALUE ? `${text.slice(0, MAX_VALUE)}…` : text;
}
