import { Handle, type NodeProps, Position, useUpdateNodeInternals } from "@xyflow/react";
import { useEffect, useRef } from "react";

import { StatusIcon } from "../executions/StatusIcon";
import { CATEGORY_NAMES } from "./categories";
import type { StepNode } from "./definition";
import { inputPorts, outputPorts, type Port } from "./ports";
import { useShownRun } from "./run";
import { useEditor } from "./store";
import { useProblems } from "./useProblems";

const ROW = 24;
const HEADER = 56;

/** A node on the canvas. Ports get a row each when there is more than one to tell apart. */
export function StepCard({ id, data: { spec }, selected }: NodeProps<StepNode>) {
  const type = useEditor((state) => state.catalog.get(spec.type));
  const invalid = useProblems().some((problem) => problem.nodeId === id);
  const status = useShownRun()?.latest.get(id)?.status;
  const inputs = inputPorts(type);
  const outputs = outputPorts(type, spec.config);
  const rows = Math.max(
    inputs.length > 1 ? inputs.length : 0,
    outputs.length > 1 ? outputs.length : 0,
  );

  // React Flow measures handles when a node appears; tell it when a config change adds or
  // removes some. Not on the first render: that would fit the view to the first node alone.
  const updateInternals = useUpdateNodeInternals();
  const handles = outputs.map((port) => port.id).join();
  const measured = useRef(handles);
  useEffect(() => {
    if (measured.current === handles) return;
    measured.current = handles;
    updateInternals(id);
  }, [id, handles, updateInternals]);

  const active = selected || status === "running";
  const border = invalid ? "border-danger" : active ? "border-accent" : "border-line";
  return (
    <div
      className={`w-52 rounded-md border bg-surface text-ink ${border} ${selected ? "ring-2 ring-accent" : ""} ${status === "skipped" ? "opacity-60" : ""}`}
    >
      <div className="flex items-center gap-2 px-3" style={{ height: HEADER }}>
        <div className="min-w-0 flex-1">
          <p className="truncate text-sm font-medium">{spec.name ?? type?.title ?? spec.type}</p>
          <p className="truncate text-xs text-muted">
            {type ? CATEGORY_NAMES[type.category] : "Bilinmeyen tür"} · {id}
          </p>
        </div>
        {status && <StatusIcon status={status} />}
      </div>
      {rows > 0 && <div className="border-t border-line" style={{ height: rows * ROW }} />}
      <Ports ports={inputs} side="in" />
      <Ports ports={outputs} side="out" />
      {invalid && <span className="sr-only">Bu adımda sorun var</span>}
    </div>
  );
}

function Ports({ ports, side }: { ports: Port[]; side: "in" | "out" }) {
  const named = ports.length > 1;
  return ports.map((port, index) => {
    const top = named ? HEADER + ROW * index + ROW / 2 : HEADER / 2;
    return (
      <div key={port.id}>
        {named && (
          <span
            className={`absolute max-w-24 -translate-y-1/2 truncate text-xs text-muted ${side === "in" ? "left-3" : "right-3"}`}
            style={{ top }}
          >
            {port.name || "(adsız)"}
          </span>
        )}
        <Handle
          id={port.id}
          type={side === "in" ? "target" : "source"}
          position={side === "in" ? Position.Left : Position.Right}
          style={{ top }}
        />
      </div>
    );
  });
}
