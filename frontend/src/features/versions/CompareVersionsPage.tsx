import { Link, useParams } from "react-router";

import { errorMessage } from "../../api/errors";
import { formatDateTime } from "../../lib/format";
import { findChanges } from "../executions/changes";
import { ChangesTable } from "../executions/ChangesTable";
import { useWorkspace } from "../workspaces/WorkspaceLayout";
import {
  type NodeChange,
  useVersionDiff,
  type VersionDiff,
  versionName,
  type VersionSummary,
} from "./queries";

const CHANGE_NAMES: Record<NodeChange["change"], string> = {
  added: "Eklendi",
  removed: "Silindi",
  changed: "Değişti",
};
const MAX_CHANGES = 100;

export function CompareVersionsPage() {
  const { workflowId = "", versionId = "", otherId = "" } = useParams();
  const { workspace } = useWorkspace();
  const diff = useVersionDiff(workspace.id, workflowId, versionId, otherId);
  const versions = `/w/${workspace.slug}/workflows/${workflowId}/versions`;
  return (
    <div className="grid max-w-5xl gap-6 p-6 md:p-10">
      <header className="grid gap-1">
        <h1 className="text-2xl font-semibold">Sürümleri karşılaştır</h1>
        <p>
          <Link
            to={diff.data ? `${versions}?branch=${diff.data.right.branch}` : versions}
            className="text-accent underline"
          >
            Sürümler
          </Link>
        </p>
      </header>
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

function Comparison({
  diff: { left, right, nodes, edges, layout_changed },
}: {
  diff: VersionDiff;
}) {
  return (
    <>
      <div className="grid gap-4 sm:grid-cols-2">
        <Side title="A" version={left} />
        <Side title="B" version={right} />
      </div>
      {nodes.length === 0 && edges.length === 0 && (
        <p>
          {layout_changed
            ? "Yalnızca adımların tuvaldeki yeri değişmiş; ikisi aynı şekilde çalışır."
            : "İki sürüm aynı."}
        </p>
      )}
      {nodes.length > 0 && (
        <section aria-labelledby="nodes" className="grid gap-3">
          <h2 id="nodes" className="text-lg font-semibold">
            Adımlar
          </h2>
          <ul className="divide-y divide-line rounded-md border border-line bg-surface">
            {nodes.map((node) => (
              <li key={node.node_id} aria-label={node.node_id} className="grid gap-2 px-4 py-3">
                <p className="flex flex-wrap gap-x-3">
                  <span className="font-medium">{node.node_id}</span>
                  <span className="text-sm text-muted">
                    {String((node.after ?? node.before)?.type)}
                  </span>
                  <span className="ml-auto text-sm">{CHANGE_NAMES[node.change]}</span>
                </p>
                {node.change === "changed" && (
                  <ChangesTable
                    label={`${node.node_id} farkları`}
                    changes={findChanges(node.before, node.after, MAX_CHANGES)}
                    limit={MAX_CHANGES}
                  />
                )}
              </li>
            ))}
          </ul>
        </section>
      )}
      {edges.length > 0 && (
        <section aria-labelledby="edges" className="grid gap-3">
          <h2 id="edges" className="text-lg font-semibold">
            Bağlantılar
          </h2>
          <ul className="divide-y divide-line rounded-md border border-line bg-surface">
            {edges.map(({ change, source, source_port, target, target_port }) => (
              <li
                key={`${source}.${source_port} ${target}.${target_port}`}
                className="flex flex-wrap justify-between gap-x-3 px-4 py-3"
              >
                <span>
                  {end(source, source_port)} → {end(target, target_port)}
                </span>
                <span className="text-sm">{CHANGE_NAMES[change]}</span>
              </li>
            ))}
          </ul>
        </section>
      )}
    </>
  );
}

const end = (node: string, port: string) => (port === "main" ? node : `${node} (${port})`);

function Side({ title, version }: { title: string; version: VersionSummary }) {
  return (
    <div className="grid gap-1 rounded-md border border-line bg-surface p-4 text-sm">
      <span className="font-semibold">
        {title} · {versionName(version)}
      </span>
      <span className="text-muted">{formatDateTime(version.created_at)}</span>
      {version.message && <span className="break-words">{version.message}</span>}
    </div>
  );
}
