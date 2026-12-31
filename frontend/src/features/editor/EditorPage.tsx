import { ReactFlowProvider } from "@xyflow/react";
import { useMemo, useState } from "react";
import { Link, useNavigate, useParams, useSearchParams } from "react-router";

import { ApiError, errorMessage } from "../../api/errors";
import { Button } from "../../components/Button";
import { useBranchHead } from "../versions/queries";
import {
  MAIN_BRANCH,
  type NodeType,
  useNodeCatalog,
  useSaveWorkflow,
  useWorkflow,
  type Version,
  type WorkflowDetail,
} from "../workflows/queries";
import { useRun } from "../executions/queries";
import { canEditWorkflows } from "../workspaces/roles";
import { useWorkspace } from "../workspaces/WorkspaceLayout";
import { Canvas } from "./Canvas";
import { type Definition, EMPTY_DEFINITION } from "./definition";
import { LeaveGuard } from "./LeaveGuard";
import { findProblems, type Problem, rejectedProblems } from "./problems";
import { RunContext, shownRun } from "./run";
import { RunBar, useRunId } from "./RunBar";
import { StepPanel } from "./StepPanel";
import {
  createEditorStore,
  currentDefinition,
  EditorContext,
  snapshot,
  useEditor,
  useEditorStore,
} from "./store";
import { ProblemsContext, useProblems } from "./useProblems";

export function NewWorkflowPage() {
  const catalog = useNodeCatalog();
  if (!catalog.data) return <Loading error={catalog.error} retry={() => void catalog.refetch()} />;
  return <Editor types={catalog.data} workflow={null} branch={MAIN_BRANCH} version={null} />;
}

export function EditWorkflowPage() {
  const { workflowId = "" } = useParams();
  const { workspace } = useWorkspace();
  const catalog = useNodeCatalog();
  const workflow = useWorkflow(workspace.id, workflowId);
  const [params] = useSearchParams();
  const branch = params.get("branch") ?? MAIN_BRANCH;
  const onMain = branch === MAIN_BRANCH;
  const head = useBranchHead(workspace.id, workflowId, onMain ? null : branch);

  const error = catalog.error ?? workflow.error ?? head.error;
  // A cached copy may be an old version, and saving on top of it would be refused.
  const fresh = workflow.isFetchedAfterMount && (onMain || head.isFetchedAfterMount);
  const version = onMain ? workflow.data?.active_version : head.data;
  if (error || !catalog.data || !workflow.data || version === undefined || !fresh) {
    const retry = () => {
      if (catalog.error) void catalog.refetch();
      if (workflow.error) void workflow.refetch();
      if (head.error) void head.refetch();
    };
    return <Loading error={error} retry={retry} />;
  }
  return (
    <Editor
      // Another workflow or branch, or a newer version loaded on request, starts a new editor.
      key={`${workflow.data.id} ${branch} ${version?.id ?? ""}`}
      types={catalog.data}
      workflow={workflow.data}
      branch={branch}
      version={version}
      reload={() => void (onMain ? workflow : head).refetch()}
    />
  );
}

function Loading({ error, retry }: { error: Error | null; retry: () => void }) {
  if (!error) return <p className="p-6 text-muted md:p-10">Yükleniyor…</p>;
  return (
    <div className="grid justify-items-start gap-3 p-6 md:p-10">
      <p role="alert" className="text-danger">
        {errorMessage(error)}
      </p>
      <Button variant="quiet" onClick={retry}>
        Tekrar dene
      </Button>
    </div>
  );
}

function Editor({
  types,
  workflow,
  branch,
  version,
  reload,
}: {
  types: NodeType[];
  workflow: WorkflowDetail | null;
  branch: string;
  version: Version | null;
  reload?: () => void;
}) {
  const { role } = useWorkspace();
  const [store] = useState(() =>
    createEditorStore({
      catalog: new Map(types.map((type) => [type.type, type])),
      readOnly: !canEditWorkflows(role),
      workflowId: workflow?.id ?? null,
      branch,
      versionId: version?.id ?? null,
      name: workflow?.name ?? "",
      // The server only stores definitions it has validated.
      definition: (version?.definition as Definition | undefined) ?? EMPTY_DEFINITION,
    }),
  );
  return (
    <EditorContext value={store}>
      <ReactFlowProvider>
        <Workbench reload={reload} />
      </ReactFlowProvider>
    </EditorContext>
  );
}

function useCurrentProblems(): Problem[] {
  const show = useEditor((state) => state.showProblems);
  const nodes = useEditor((state) => state.nodes);
  const edges = useEditor((state) => state.edges);
  const catalog = useEditor((state) => state.catalog);
  const rejected = useEditor((state) => state.rejected);
  return useMemo(
    () => (show ? [...findProblems({ nodes, edges }, catalog), ...rejected] : []),
    [show, nodes, edges, catalog, rejected],
  );
}

function Workbench({ reload }: { reload: (() => void) | undefined }) {
  const { workspace } = useWorkspace();
  const store = useEditorStore();
  const navigate = useNavigate();
  const save = useSaveWorkflow(workspace.id);
  const problems = useCurrentProblems();
  const [runId] = useRunId();
  const run = useRun(workspace.id, runId);
  const shown = useMemo(() => (run.data ? shownRun(run.data) : null), [run.data]);
  const creating = save.isPending && save.variables.workflowId === null;

  const submit = () => {
    const state = store.getState();
    const found = findProblems(state, state.catalog);
    if (found.length > 0 || !state.name.trim()) {
      save.reset();
      state.reject([]);
      return;
    }
    const definition = currentDefinition(state);
    const sent = snapshot(state);
    const { workflowId, branch, versionId, name } = state;
    save.mutate(
      { workflowId, branch, baseVersionId: versionId, name, definition },
      {
        onSuccess: (saved) => {
          state.markSaved(sent, saved.workflowId, saved.versionId);
          if (workflowId === null)
            void navigate(`/w/${workspace.slug}/workflows/${saved.workflowId}`, { replace: true });
        },
        onError: (error) => {
          const rejected = rejectedProblems(error, definition);
          if (rejected) state.reject(rejected);
        },
      },
    );
  };

  return (
    <ProblemsContext value={problems}>
      <RunContext value={shown}>
        {/* Creating ends on the page of the new workflow, so edits made meanwhile would be lost. */}
        <div className="flex h-dvh flex-col" inert={creating}>
          <LeaveGuard />
          <Toolbar saving={save.isPending} onSave={submit} />
          <SaveError error={save.error} reload={reload} />
          <RunBar run={run.data} error={run.error} />
          <ProblemList />
          <div className="flex min-h-0 flex-1 flex-col lg:flex-row">
            <Canvas />
            <StepPanel />
          </div>
        </div>
      </RunContext>
    </ProblemsContext>
  );
}

function Toolbar({ saving, onSave }: { saving: boolean; onSave: () => void }) {
  const { workspace } = useWorkspace();
  const name = useEditor((state) => state.name);
  const readOnly = useEditor((state) => state.readOnly);
  const dirty = useEditor((state) => snapshot(state) !== state.saved);
  const workflowId = useEditor((state) => state.workflowId);
  const branch = useEditor((state) => state.branch);
  const nameMissing = useEditor((state) => state.showProblems && !state.name.trim());
  const { rename } = useEditorStore().getState();
  return (
    <header className="flex flex-wrap items-center gap-3 border-b border-line bg-surface px-4 py-3">
      <Link to={`/w/${workspace.slug}/workflows`} className="text-sm text-accent underline">
        İş akışları
      </Link>
      {workflowId !== null && (
        <Link
          to={`/w/${workspace.slug}/workflows/${workflowId}/versions?branch=${branch}`}
          className="text-sm text-accent underline"
        >
          Sürümler ({branch})
        </Link>
      )}
      <input
        aria-label="İş akışı adı"
        aria-invalid={nameMissing}
        placeholder={nameMissing ? "Bir ad yazın" : "İş akışı adı"}
        maxLength={100}
        // The name belongs to the workflow, not to a version of it.
        readOnly={readOnly || branch !== MAIN_BRANCH}
        className="h-10 min-w-40 flex-1 rounded-md border border-line bg-surface px-3 font-medium aria-invalid:border-danger"
        value={name}
        onChange={(event) => {
          rename(event.target.value);
        }}
      />
      {readOnly ? (
        <p className="text-sm text-muted">Salt okunur</p>
      ) : (
        <>
          <p role="status" className="text-sm text-muted">
            {dirty ? "Kaydedilmedi" : "Kaydedildi"}
          </p>
          <Button disabled={saving || !dirty} onClick={onSave}>
            {saving ? "Kaydediliyor…" : "Kaydet"}
          </Button>
        </>
      )}
    </header>
  );
}

function SaveError({ error, reload }: { error: Error | null; reload: (() => void) | undefined }) {
  // An invalid definition is explained by the problem list.
  if (!error || (error instanceof ApiError && error.code === "workflow.invalid_definition"))
    return null;
  const conflict = error instanceof ApiError && error.code === "workflow.version_conflict";
  return (
    <div className="flex flex-wrap items-center gap-3 border-b border-line bg-surface px-4 py-3">
      <p role="alert" className="mr-auto text-sm text-danger">
        {errorMessage(error)}
      </p>
      {conflict && reload && (
        <Button variant="quiet" onClick={reload}>
          Değişikliklerimi sil, son sürümü yükle
        </Button>
      )}
    </div>
  );
}

function ProblemList() {
  const problems = useProblems();
  const nodes = useEditor((state) => state.nodes);
  const catalog = useEditor((state) => state.catalog);
  const { select } = useEditorStore().getState();
  if (problems.length === 0) return null;

  const nameOf = (nodeId: string) => {
    const spec = nodes.find((node) => node.id === nodeId)?.data.spec;
    return spec?.name ?? (spec && catalog.get(spec.type)?.title) ?? nodeId;
  };
  return (
    <section
      aria-label="Sorunlar"
      className="max-h-36 shrink-0 overflow-y-auto border-b border-line bg-surface px-4 py-3 text-sm"
    >
      <p role="alert" className="font-medium text-danger">
        Kaydetmeden önce düzeltilmesi gereken {problems.length} sorun var.
      </p>
      <ul className="mt-1 grid gap-1">
        {problems.map(({ nodeId, path, message }, index) => (
          <li key={index}>
            {nodeId === null ? (
              message
            ) : (
              <button
                type="button"
                className="text-left hover:text-accent"
                onClick={() => {
                  select(nodeId);
                }}
              >
                <span className="font-medium">{nameOf(nodeId)}</span>
                {path.length > 0 && <span className="text-muted"> {path.join(" › ")}</span>}:{" "}
                {message}
              </button>
            )}
          </li>
        ))}
      </ul>
    </section>
  );
}
