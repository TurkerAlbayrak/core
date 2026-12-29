import { useState } from "react";

import { Button } from "../../components/Button";
import { Field } from "../../components/Field";
import type { StepNode } from "./definition";
import { ConfigForm } from "./form/ConfigForm";
import { useShownRun } from "./run";
import { RunData } from "../executions/RunData";
import { useEditor, useEditorStore } from "./store";
import { useProblems } from "./useProblems";

/** The selected node: its settings and, while a run is shown, the data it handled. */
export function StepPanel() {
  const node = useEditor(({ nodes }) => {
    const selected = nodes.filter((n) => n.selected);
    return selected.length === 1 ? selected[0] : undefined;
  });
  const shown = useShownRun();
  const invalid = useProblems().some((problem) => problem.nodeId === node?.id);
  const [view, setView] = useState<View>("data");
  if (!node) return null;

  const executionId = shown?.latest.has(node.id) ? shown.run.execution.id : null;
  // Problems lead to a field, so the fields must be there.
  const showData = executionId !== null && view === "data" && !invalid;
  return (
    <aside
      aria-label={showData ? "Adım verisi" : "Adım ayarları"}
      className="max-h-80 shrink-0 overflow-y-auto border-t border-line bg-surface p-4 lg:max-h-none lg:w-80 lg:border-t-0 lg:border-l"
    >
      {executionId !== null && (
        <div className="mb-4 flex gap-2">
          {VIEWS.map(([name, label]) => (
            <button
              key={name}
              type="button"
              aria-pressed={showData === (name === "data")}
              className="h-9 flex-1 rounded-md border border-line text-sm font-medium aria-pressed:border-accent aria-pressed:text-accent"
              onClick={() => {
                setView(name);
              }}
            >
              {label}
            </button>
          ))}
        </div>
      )}
      {showData ? (
        <RunData key={`${executionId} ${node.id}`} executionId={executionId} nodeId={node.id} />
      ) : (
        <Settings key={node.id} node={node} />
      )}
    </aside>
  );
}

type View = "data" | "settings";
const VIEWS: [View, string][] = [
  ["data", "Veri"],
  ["settings", "Ayarlar"],
];

function Settings({ node: { id, data } }: { node: StepNode }) {
  const { spec } = data;
  const type = useEditor((state) => state.catalog.get(spec.type));
  const readOnly = useEditor((state) => state.readOnly);
  const problems = useProblems().filter((problem) => problem.nodeId === id);
  const { renameNode, configure, removeNode } = useEditorStore().getState();
  const general = problems.filter((problem) => problem.path.length === 0);

  return (
    <fieldset disabled={readOnly} className="grid min-w-0 gap-5">
      <div className="grid gap-1">
        <h2 className="font-semibold">{type?.title ?? spec.type}</h2>
        {type?.description && <p className="text-sm text-muted">{type.description}</p>}
        <p className="text-sm text-muted">
          Çıktısı ifadelerde:{" "}
          <code className="break-all text-ink">{`{{ $node.${id}.output }}`}</code>
        </p>
      </div>
      {general.map(({ message }) => (
        <p key={message} className="text-sm text-danger">
          {message}
        </p>
      ))}
      <Field
        label="Görünen ad"
        maxLength={100}
        placeholder={type?.title ?? ""}
        value={spec.name ?? ""}
        onChange={(event) => {
          renameNode(id, event.target.value);
        }}
      />
      {type && (
        <ConfigForm
          schema={type.config_schema}
          value={spec.config}
          problems={problems}
          onChange={(config) => {
            configure(id, config);
          }}
        />
      )}
      {!readOnly && (
        <Button
          variant="quiet"
          className="justify-self-start text-danger"
          onClick={() => {
            removeNode(id);
          }}
        >
          Adımı sil
        </Button>
      )}
    </fieldset>
  );
}
