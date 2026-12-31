import { type SyntheticEvent, useState } from "react";
import { Link, useParams, useSearchParams } from "react-router";

import { errorMessage, fieldErrors } from "../../api/errors";
import { Button } from "../../components/Button";
import { Field } from "../../components/Field";
import { formatDateTime } from "../../lib/format";
import { MAIN_BRANCH, useWorkflow } from "../workflows/queries";
import { canEditWorkflows, canPromoteToProduction } from "../workspaces/roles";
import { useWorkspace } from "../workspaces/WorkspaceLayout";
import {
  type Branch,
  type Environment,
  useBranches,
  useCreateBranch,
  useEnvironments,
  useRestoreVersion,
  useSetEnvironment,
  useVersions,
  versionName,
  type VersionSummary,
} from "./queries";

const ENV_NAMES: Record<Environment["env"], string> = {
  development: "Geliştirme",
  staging: "Test",
  production: "Canlı",
};

const TAB =
  "rounded-md px-3 py-2 text-sm font-medium aria-[current=page]:bg-surface aria-[current=page]:text-accent";
const LINK = "text-accent underline";

export function VersionsPage() {
  const { workflowId = "" } = useParams();
  const { workspace } = useWorkspace();
  const [params] = useSearchParams();
  const branchName = params.get("branch") ?? MAIN_BRANCH;
  const workflow = useWorkflow(workspace.id, workflowId);
  const branches = useBranches(workspace.id, workflowId);
  const environments = useEnvironments(workspace.id, workflowId);

  const failed = [workflow, branches, environments].find((query) => query.error);
  if (failed)
    return (
      <div className="grid justify-items-start gap-3 p-6 md:p-10">
        <p role="alert" className="text-danger">
          {errorMessage(failed.error)}
        </p>
        <Button variant="quiet" onClick={() => void failed.refetch()}>
          Tekrar dene
        </Button>
      </div>
    );
  if (!workflow.data || !branches.data || !environments.data)
    return <p className="p-6 text-muted md:p-10">Yükleniyor…</p>;

  const branch = branches.data.find(({ name }) => name === branchName);
  const main = branches.data.find(({ name }) => name === MAIN_BRANCH);
  const editor = `/w/${workspace.slug}/workflows/${workflowId}`;
  return (
    <div className="grid max-w-5xl gap-8 p-6 md:p-10">
      <header className="grid gap-1">
        <h1 className="text-2xl font-semibold">Sürümler</h1>
        <p>
          <Link to={editor} className={LINK}>
            {workflow.data.name}
          </Link>
        </p>
      </header>
      <Environments workflowId={workflowId} environments={environments.data} />
      <section aria-labelledby="history" className="grid gap-4">
        <h2 id="history" className="text-lg font-semibold">
          Geçmiş
        </h2>
        <nav aria-label="Dallar" className="flex flex-wrap gap-1">
          {branches.data.map(({ name }) => (
            <Link
              key={name}
              to={`?branch=${name}`}
              aria-current={name === branchName ? "page" : undefined}
              className={TAB}
            >
              {name}
            </Link>
          ))}
        </nav>
        {branch && main ? (
          <History
            key={branch.name}
            workflowId={workflowId}
            branch={branch}
            main={main}
            environments={environments.data}
          />
        ) : (
          <p role="alert" className="text-danger">
            Dal bulunamadı.
          </p>
        )}
      </section>
    </div>
  );
}

function Environments({
  workflowId,
  environments,
}: {
  workflowId: string;
  environments: Environment[];
}) {
  const { workspace, role } = useWorkspace();
  const set = useSetEnvironment(workspace.id, workflowId);
  return (
    <section aria-labelledby="environments" className="grid gap-4">
      <h2 id="environments" className="text-lg font-semibold">
        Ortamlar
      </h2>
      <ul className="grid gap-4 sm:grid-cols-3">
        {environments.map(({ env, version, updated_at }) => (
          <li
            key={env}
            aria-label={ENV_NAMES[env]}
            className="grid content-start justify-items-start gap-1 rounded-md border border-line bg-surface p-4 text-sm"
          >
            <span className="text-muted">{ENV_NAMES[env]}</span>
            <span className="text-base font-medium">{version ? versionName(version) : "Boş"}</span>
            {updated_at && (
              <time dateTime={updated_at} className="text-muted">
                {formatDateTime(updated_at)}
              </time>
            )}
            {env === "production" && (
              <span className="text-muted">
                {version
                  ? "Webhook, zamanlama ve olaylar bu sürümü çalıştırır."
                  : "Webhook, zamanlama ve olaylar main dalının son sürümünü çalıştırır."}
              </span>
            )}
            {version && mayAssign(role, env) && (
              <Button
                variant="quiet"
                className="mt-2"
                disabled={set.isPending}
                aria-label={`${ENV_NAMES[env]} ortamını boşalt`}
                onClick={() => {
                  set.mutate({ env, versionId: null });
                }}
              >
                Boşalt
              </Button>
            )}
          </li>
        ))}
      </ul>
      <ActionError error={set.error} />
    </section>
  );
}

type Role = ReturnType<typeof useWorkspace>["role"];

function mayAssign(role: Role, env: Environment["env"]): boolean {
  return env === "production" ? canPromoteToProduction(role) : canEditWorkflows(role);
}

function ActionError({ error }: { error: Error | null }) {
  if (!error) return null;
  return (
    <p role="alert" className="text-sm text-danger">
      {errorMessage(error)}
    </p>
  );
}

type HistoryProps = {
  workflowId: string;
  branch: Branch;
  main: Branch;
  environments: Environment[];
};

function History({ workflowId, branch, main, environments }: HistoryProps) {
  const { workspace, role } = useWorkspace();
  const versions = useVersions(workspace.id, workflowId, branch.name);
  const restore = useRestoreVersion(workspace.id, workflowId);
  const set = useSetEnvironment(workspace.id, workflowId);
  const items = versions.data?.pages.flatMap((page) => page.data) ?? [];
  const canEdit = canEditWorkflows(role);
  const onMain = branch.name === MAIN_BRANCH;
  const busy = restore.isPending || set.isPending;
  const base = `/w/${workspace.slug}/workflows/${workflowId}`;
  const compare = (left: string, right: string) => `${base}/versions/${left}/compare/${right}`;

  return (
    <>
      <p className="text-sm">
        <Link to={onMain ? base : `${base}?branch=${branch.name}`} className={LINK}>
          {branch.name} dalını editörde aç
        </Link>
      </p>
      {canEdit && !onMain && (
        <p className="max-w-prose text-sm text-muted">
          Bir sürümü main dalına almak, main dalının içeriğinin yerine onu koyar; iki daldaki
          değişiklikler birleştirilmez.
        </p>
      )}
      <ActionError error={restore.error ?? set.error ?? versions.error} />
      {versions.isPending && <p className="text-muted">Yükleniyor…</p>}
      <ul
        aria-label={`${branch.name} sürümleri`}
        className="divide-y divide-line rounded-md border border-line bg-surface empty:hidden"
      >
        {items.map((version) => (
          <li key={version.id} aria-label={versionName(version)} className="grid gap-2 px-4 py-3">
            <p className="flex flex-wrap items-baseline gap-x-3 gap-y-1">
              <span className="font-medium">#{version.number}</span>
              <span className="min-w-0 break-words">{version.message}</span>
              {environments
                .filter((environment) => environment.version?.id === version.id)
                .map(({ env }) => (
                  <span key={env} className="rounded-md border border-line px-2 text-xs">
                    {ENV_NAMES[env]}
                  </span>
                ))}
              <time dateTime={version.created_at} className="ml-auto text-sm text-muted">
                {formatDateTime(version.created_at)}
              </time>
            </p>
            <div className="flex flex-wrap items-center gap-x-4 gap-y-2 text-sm">
              {version.parent_version_id && (
                <Link to={compare(version.parent_version_id, version.id)} className={LINK}>
                  Öncekiyle karşılaştır
                </Link>
              )}
              {version.id !== main.head.id && (
                <Link to={compare(main.head.id, version.id)} className={LINK}>
                  main ile karşılaştır
                </Link>
              )}
              {canEdit && (
                <span className="ml-auto flex flex-wrap gap-2">
                  <Assign
                    version={version}
                    role={role}
                    disabled={busy}
                    assign={(env) => {
                      restore.reset();
                      set.mutate({ env, versionId: version.id });
                    }}
                  />
                  {version.id !== branch.head.id && (
                    <Button
                      variant="quiet"
                      disabled={busy}
                      onClick={() => {
                        set.reset();
                        restore.mutate({ version, head: branch.head });
                      }}
                    >
                      Bu sürüme dön
                    </Button>
                  )}
                  {!onMain && (
                    <Button
                      variant="quiet"
                      disabled={busy || version.checksum === main.head.checksum}
                      onClick={() => {
                        set.reset();
                        restore.mutate({ version, head: main.head });
                      }}
                    >
                      main dalına al
                    </Button>
                  )}
                </span>
              )}
            </div>
          </li>
        ))}
      </ul>
      {versions.hasNextPage && (
        <Button
          variant="quiet"
          className="justify-self-start"
          disabled={versions.isFetchingNextPage}
          onClick={() => void versions.fetchNextPage()}
        >
          Daha fazla göster
        </Button>
      )}
      {canEdit && <NewBranch workflowId={workflowId} from={branch.head} />}
    </>
  );
}

function Assign({
  version,
  role,
  disabled,
  assign,
}: {
  version: VersionSummary;
  role: Role;
  disabled: boolean;
  assign: (env: Environment["env"]) => void;
}) {
  const envs = (Object.keys(ENV_NAMES) as Environment["env"][]).filter((env) =>
    mayAssign(role, env),
  );
  const [env, setEnv] = useState<Environment["env"]>("development");
  return (
    <span className="flex">
      <select
        aria-label={`${versionName(version)} için ortam`}
        className="h-10 rounded-l-md border border-r-0 border-line bg-surface px-2"
        value={env}
        onChange={(event) => {
          setEnv(event.target.value as Environment["env"]);
        }}
      >
        {envs.map((name) => (
          <option key={name} value={name}>
            {ENV_NAMES[name]}
          </option>
        ))}
      </select>
      <Button
        variant="quiet"
        className="rounded-l-none"
        disabled={disabled}
        onClick={() => {
          assign(env);
        }}
      >
        Ortama ata
      </Button>
    </span>
  );
}

function NewBranch({ workflowId, from }: { workflowId: string; from: VersionSummary }) {
  const { workspace } = useWorkspace();
  const [, setParams] = useSearchParams();
  const create = useCreateBranch(workspace.id, workflowId);
  const [name, setName] = useState("");
  const invalid = fieldErrors(create.error).name;

  const submit = (event: SyntheticEvent) => {
    event.preventDefault();
    create.mutate(
      { name, from },
      {
        onSuccess: (created) => {
          setParams({ branch: created.name });
        },
      },
    );
  };
  return (
    <form className="grid max-w-md gap-3" onSubmit={submit}>
      <Field
        label="Yeni dal"
        hint={`${versionName(from)} sürümünden açılır. Küçük harf, rakam, nokta, tire ve alt çizgi.`}
        error={invalid && "Küçük harf, rakam, nokta, tire ve alt çizgi kullanın."}
        required
        maxLength={50}
        autoComplete="off"
        value={name}
        onChange={(event) => {
          setName(event.target.value);
        }}
      />
      {!invalid && <ActionError error={create.error} />}
      <Button type="submit" className="justify-self-start" disabled={create.isPending}>
        {create.isPending ? "Açılıyor…" : "Dal aç"}
      </Button>
    </form>
  );
}
