import { type ReactNode, useState } from "react";
import { Link } from "react-router";

import { errorMessage } from "../../api/errors";
import { Button } from "../../components/Button";
import { formatDateTime, formatDuration } from "../../lib/format";
import { TRIGGER_NAMES } from "../executions/status";
import { StatusLabel } from "../executions/StatusIcon";
import { ROLE_NAMES } from "../workspaces/roles";
import { useWorkspace } from "../workspaces/WorkspaceLayout";
import { DailyChart } from "./DailyChart";
import { type Activity, type Overview, useActivity, useOverview } from "./queries";

const PERIODS = [7, 30];
const PANEL = "rounded-md border border-line bg-surface";

export function DashboardPage() {
  const { workspace } = useWorkspace();
  const [days, setDays] = useState(7);
  const overview = useOverview(workspace.id, days);
  const activity = useActivity(workspace.id);

  return (
    <div className="grid max-w-5xl gap-8 p-6 md:p-10">
      <div className="flex flex-wrap items-center justify-between gap-4">
        <h1 className="text-2xl font-semibold break-words">{workspace.name}</h1>
        <label className="flex items-center gap-2 text-sm">
          Dönem
          <select
            className="h-10 rounded-md border border-line bg-surface px-3"
            value={days}
            onChange={(event) => {
              setDays(Number(event.target.value));
            }}
          >
            {PERIODS.map((period) => (
              <option key={period} value={period}>
                Son {period} gün
              </option>
            ))}
          </select>
        </label>
      </div>

      <Loaded query={overview}>{(data) => <Figures overview={data} />}</Loaded>

      <section aria-label="Son aktiviteler" className="grid gap-3">
        <h2 className="text-lg font-semibold">Son aktiviteler</h2>
        <Loaded query={activity}>{(entries) => <ActivityList entries={entries} />}</Loaded>
      </section>

      <Facts />
    </div>
  );
}

function Loaded<T>({
  query,
  children,
}: {
  query: { data: T | undefined; error: Error | null; refetch: () => unknown };
  children: (data: T) => ReactNode;
}) {
  // A failed refresh keeps the figures that are already there.
  if (query.data !== undefined) return children(query.data);
  if (!query.error) return <p className="text-muted">Yükleniyor…</p>;
  return (
    <div className="grid justify-items-start gap-3">
      <p role="alert" className="text-danger">
        {errorMessage(query.error)}
      </p>
      <Button variant="quiet" onClick={() => void query.refetch()}>
        Tekrar dene
      </Button>
    </div>
  );
}

function Figures({ overview: { workflows, executions, daily } }: { overview: Overview }) {
  const rate = executions.success_rate;
  const tiles = [
    ["İş akışı", workflows.total.toLocaleString("tr-TR"), `${workflows.active} etkin`],
    [
      "Çalıştırma",
      executions.total.toLocaleString("tr-TR"),
      executions.unfinished > 0 ? `${executions.unfinished} sürüyor` : "",
    ],
    [
      "Başarı oranı",
      rate === null
        ? "—"
        : rate.toLocaleString("tr-TR", { style: "percent", maximumFractionDigits: 1 }),
      `${executions.failed} başarısız`,
    ],
    [
      "Ortalama süre",
      executions.average_seconds === null ? "—" : formatDuration(executions.average_seconds),
      "başarılı çalıştırmalar",
    ],
  ] as const;

  return (
    <div className="grid gap-4">
      <dl className="grid grid-cols-2 gap-4 lg:grid-cols-4">
        {tiles.map(([label, value, note]) => (
          <div key={label} className={`${PANEL} p-4`}>
            <dt className="text-sm text-muted">{label}</dt>
            <dd>
              <span className="text-2xl font-semibold">{value}</span>
              <span className="block min-h-5 text-sm text-muted">{note}</span>
            </dd>
          </div>
        ))}
      </dl>
      <div className={`${PANEL} p-4`}>
        <DailyChart days={daily} />
      </div>
    </div>
  );
}

function ActivityList({ entries }: { entries: Activity[] }) {
  const { workspace } = useWorkspace();
  if (entries.length === 0) return <p className="text-muted">Henüz bir şey olmadı.</p>;
  return (
    <ul className={`divide-y divide-line ${PANEL}`}>
      {entries.map((entry) => {
        const page = `/w/${workspace.slug}/workflows/${entry.workflow_id}`;
        const run = entry.kind === "execution";
        return (
          <li key={run ? entry.execution_id : `${entry.workflow_id} ${entry.number}`}>
            <Link
              to={run ? `${page}?run=${entry.execution_id}` : page}
              className="grid gap-x-6 gap-y-1 px-4 py-3 hover:text-accent sm:grid-cols-[1fr_auto]"
            >
              <span className="min-w-0 truncate font-medium">{entry.workflow_name}</span>
              <time dateTime={entry.at} className="text-sm text-muted sm:text-right">
                {formatDateTime(entry.at)}
              </time>
              <span className="flex flex-wrap gap-x-3 text-sm">
                {run ? (
                  <>
                    <StatusLabel status={entry.status} />
                    <span className="text-muted">{TRIGGER_NAMES[entry.trigger_type]}</span>
                  </>
                ) : (
                  <span>Sürüm {entry.number} kaydedildi</span>
                )}
                {entry.actor && <span className="text-muted">{entry.actor}</span>}
              </span>
            </Link>
          </li>
        );
      })}
    </ul>
  );
}

function Facts() {
  const { workspace, role } = useWorkspace();
  const facts = [
    ["Rolünüz", ROLE_NAMES[role]],
    ["Kısa ad", workspace.slug],
    ["Eşzamanlı çalıştırma sınırı", workspace.concurrency_limit],
    ["Oluşturulma", new Date(workspace.created_at).toLocaleDateString("tr-TR")],
  ] as const;
  return (
    <section aria-label="Workspace bilgileri" className="grid gap-3">
      <h2 className="text-lg font-semibold">Workspace</h2>
      <dl className={`divide-y divide-line ${PANEL}`}>
        {facts.map(([name, value]) => (
          <div key={name} className="flex justify-between gap-6 px-4 py-3">
            <dt className="text-muted">{name}</dt>
            <dd className="min-w-0 text-right font-medium break-words">{value}</dd>
          </div>
        ))}
      </dl>
    </section>
  );
}
