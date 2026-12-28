import { useState } from "react";

import { errorMessage } from "../../api/errors";
import { formatDuration, secondsBetween } from "../../lib/format";
import { type NodeRunDetail, useNodeAttempts } from "../executions/queries";
import { StatusLabel } from "../executions/StatusIcon";
import { useWorkspace } from "../workspaces/WorkspaceLayout";

/** Longer data would freeze the page; the API still has all of it. */
const MAX_SHOWN = 20_000;

/** What a node received and produced in the shown execution. */
export function RunData({ executionId, nodeId }: { executionId: string; nodeId: string }) {
  const { workspace } = useWorkspace();
  const attempts = useNodeAttempts(workspace.id, executionId, nodeId);
  const [chosen, setChosen] = useState<number | null>(null);

  if (attempts.error)
    return (
      <p role="alert" className="text-sm text-danger">
        {errorMessage(attempts.error)}
      </p>
    );
  const shown =
    attempts.data?.find(({ attempt }) => attempt === chosen) ?? attempts.data?.at(-1) ?? null;
  if (!attempts.data || !shown) return <p className="text-sm text-muted">Yükleniyor…</p>;

  const seconds = secondsBetween(shown.started_at, shown.finished_at);
  const { items, ports: inputPorts } = readInput(shown);
  const outputPorts = Object.entries((shown.output?.ports ?? {}) as Record<string, unknown[]>);
  return (
    <div className="grid min-w-0 gap-4 text-sm">
      {attempts.data.length > 1 && (
        <label className="flex items-center gap-2">
          Deneme
          <select
            className="h-9 rounded-md border border-line bg-surface px-2"
            value={shown.attempt}
            onChange={(event) => {
              setChosen(Number(event.target.value));
            }}
          >
            {attempts.data.map(({ attempt }) => (
              <option key={attempt} value={attempt}>
                {attempt}
              </option>
            ))}
          </select>
        </label>
      )}
      <p className="flex flex-wrap gap-x-3">
        <StatusLabel status={shown.status} />
        {seconds !== null && <span className="text-muted">{formatDuration(seconds)}</span>}
      </p>
      {typeof shown.error?.message === "string" && (
        <p className="break-words text-danger">{shown.error.message}</p>
      )}
      {inputPorts.length > 1
        ? inputPorts.map(([port, data]) => (
            <Items key={port} title={`Girdi · ${port}`} items={data} />
          ))
        : items && <Items title="Girdi" items={items} />}
      {outputPorts.map(([port, data]) => (
        <Items
          key={port}
          title={outputPorts.length > 1 ? `Çıktı · ${port}` : "Çıktı"}
          items={data}
        />
      ))}
    </div>
  );
}

function readInput({ input }: NodeRunDetail) {
  return {
    items: (input?.items ?? null) as unknown[] | null,
    ports: Object.entries((input?.ports ?? {}) as Record<string, unknown[]>),
  };
}

function Items({ title, items }: { title: string; items: unknown[] }) {
  const text = JSON.stringify(items, null, 2);
  return (
    <section aria-label={title} className="grid min-w-0 gap-1">
      <h3 className="font-medium">
        {title} <span className="font-normal text-muted">{items.length} kayıt</span>
      </h3>
      {items.length > 0 && (
        <pre
          tabIndex={0}
          className="max-h-72 overflow-auto rounded-md border border-line bg-canvas p-2 text-xs"
        >
          {text.slice(0, MAX_SHOWN)}
        </pre>
      )}
      {text.length > MAX_SHOWN && <p className="text-muted">Verinin yalnızca başı gösteriliyor.</p>}
    </section>
  );
}
