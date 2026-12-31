import { useState } from "react";
import { useSearchParams } from "react-router";

import { errorMessage } from "../../api/errors";
import { Button } from "../../components/Button";
import { formatDuration, secondsBetween } from "../../lib/format";
import {
  isFinished,
  type Run,
  useCancelExecution,
  useExecuteWorkflow,
} from "../executions/queries";
import { TRIGGER_NAMES } from "../executions/status";
import { StatusLabel } from "../executions/StatusIcon";
import { MAIN_BRANCH } from "../workflows/queries";
import { useWorkspace } from "../workspaces/WorkspaceLayout";
import { snapshot, useEditor } from "./store";

const RUN_PARAM = "run";

// eslint-disable-next-line react-refresh/only-export-components
export function useRunId(): [string | null, (id: string | null) => void] {
  const [params, setParams] = useSearchParams();
  const show = (id: string | null) => {
    setParams(
      (current) => {
        // The other parameters (the branch) stay as they are.
        if (id === null) current.delete(RUN_PARAM);
        else current.set(RUN_PARAM, id);
        return current;
      },
      { replace: true },
    );
  };
  return [params.get(RUN_PARAM), show];
}

function parseInput(text: string): Record<string, unknown> | null {
  try {
    const value: unknown = JSON.parse(text.trim() || "{}");
    const isObject = typeof value === "object" && value !== null && !Array.isArray(value);
    return isObject ? (value as Record<string, unknown>) : null;
  } catch {
    return null;
  }
}

/** Starts the saved workflow and shows how the run is going. */
export function RunBar({ run, error }: { run: Run | undefined; error: Error | null }) {
  const readOnly = useEditor((state) => state.readOnly);
  const workflowId = useEditor((state) => state.workflowId);
  const [runId] = useRunId();
  if (workflowId === null || (readOnly && runId === null)) return null;
  return (
    <section
      aria-label="Çalıştırma"
      className="flex flex-wrap items-start gap-x-6 gap-y-3 border-b border-line bg-surface px-4 py-3 text-sm"
    >
      {!readOnly && <Start workflowId={workflowId} />}
      {runId !== null && <Shown run={run} error={error} />}
    </section>
  );
}

function Start({ workflowId }: { workflowId: string }) {
  const { workspace } = useWorkspace();
  const dirty = useEditor((state) => snapshot(state) !== state.saved);
  // A run from here is a run of what is on the canvas, not of what main has.
  const versionId = useEditor((state) => (state.branch === MAIN_BRANCH ? null : state.versionId));
  const [, show] = useRunId();
  const execute = useExecuteWorkflow(workspace.id);
  const [text, setText] = useState("");
  const [open, setOpen] = useState(false);
  const input = parseInput(text);

  const start = () => {
    if (!input) {
      setOpen(true);
      return;
    }
    execute.mutate(
      { workflowId, versionId, input },
      {
        onSuccess: ({ id }) => {
          show(id);
        },
      },
    );
  };

  return (
    <div className="grid gap-2">
      <div className="flex flex-wrap items-center gap-3">
        <Button disabled={dirty || execute.isPending} onClick={start}>
          {execute.isPending ? "Başlatılıyor…" : "Çalıştır"}
        </Button>
        <Button
          variant="quiet"
          aria-expanded={open}
          onClick={() => {
            setOpen(!open);
          }}
        >
          Girdi
        </Button>
        {dirty && <p className="text-muted">Çalıştırmak için önce kaydedin.</p>}
      </div>
      {open && (
        <label className="grid gap-1">
          Tetikleyiciye gidecek JSON nesnesi
          <textarea
            rows={4}
            spellCheck={false}
            placeholder="{}"
            aria-invalid={!input}
            className="w-80 max-w-full rounded-md border border-line bg-surface p-2 font-mono text-xs aria-invalid:border-danger"
            value={text}
            onChange={(event) => {
              setText(event.target.value);
            }}
          />
        </label>
      )}
      {!input && (
        <p role="alert" className="text-danger">
          Girdi geçerli bir JSON nesnesi değil.
        </p>
      )}
      {execute.error && (
        <p role="alert" className="text-danger">
          {errorMessage(execute.error)}
        </p>
      )}
    </div>
  );
}

function Shown({ run, error }: { run: Run | undefined; error: Error | null }) {
  const { workspace } = useWorkspace();
  const readOnly = useEditor((state) => state.readOnly);
  const versionId = useEditor((state) => state.versionId);
  const [, show] = useRunId();
  const cancel = useCancelExecution(workspace.id);

  const execution = run?.execution;
  const seconds = execution && secondsBetween(execution.started_at, execution.finished_at);
  const problem = execution?.error?.message;
  return (
    <div className="grid min-w-0 flex-1 gap-2">
      <div className="flex min-h-10 flex-wrap items-center gap-x-4 gap-y-2">
        {execution ? (
          <>
            <p role="status" className="font-medium">
              <StatusLabel status={execution.status} />
            </p>
            <p className="text-muted">
              {TRIGGER_NAMES[execution.trigger_type]} başlatıldı
              {seconds != null && ` · ${formatDuration(seconds)}`}
            </p>
          </>
        ) : (
          !error && <p className="text-muted">Çalıştırma yükleniyor…</p>
        )}
        <div className="ml-auto flex gap-2">
          {execution && !isFinished(execution) && !readOnly && (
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
          <Button
            variant="quiet"
            onClick={() => {
              show(null);
            }}
          >
            Çalıştırmayı kapat
          </Button>
        </div>
      </div>
      {typeof problem === "string" && <p className="break-words text-danger">{problem}</p>}
      {(error ?? cancel.error) && (
        <p role="alert" className="text-danger">
          {errorMessage(error ?? cancel.error)}
        </p>
      )}
      {execution && execution.workflow_version_id !== versionId && (
        <p className="text-muted">
          Bu çalıştırma iş akışının başka bir sürümüne ait; adımlar tuvaldekiyle aynı olmayabilir.
        </p>
      )}
    </div>
  );
}
