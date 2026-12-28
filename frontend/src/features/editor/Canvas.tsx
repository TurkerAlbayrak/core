import "@xyflow/react/dist/style.css";

import {
  Background,
  Controls,
  type NodeTypes,
  type OnConnectEnd,
  ReactFlow,
  useReactFlow,
} from "@xyflow/react";
import { type DragEvent, useEffect, useMemo, useRef, useState } from "react";

import type { NodeType } from "../workflows/queries";
import { COLUMN, connectionProblem, ROW } from "./definition";
import { DRAG_TYPE, Palette } from "./Palette";
import { useShownRun, withFlow } from "./run";
import { StepCard } from "./StepCard";
import { useEditor, useEditorStore } from "./store";

const NODE_TYPES: NodeTypes = { step: StepCard };
const DELETE_KEYS = ["Delete", "Backspace"];
const LABELS = {
  "controls.ariaLabel": "Tuval kontrolleri",
  "controls.zoomIn.ariaLabel": "Yakınlaştır",
  "controls.zoomOut.ariaLabel": "Uzaklaştır",
  "controls.fitView.ariaLabel": "Tümünü göster",
};

export function Canvas() {
  const store = useEditorStore();
  const nodes = useEditor((state) => state.nodes);
  const edges = useEditor((state) => state.edges);
  const readOnly = useEditor((state) => state.readOnly);
  const shown = useShownRun();
  const flowing = useMemo(() => withFlow(edges, shown), [edges, shown]);
  const { changeNodes, changeEdges, connect, addNode } = store.getState();
  const { screenToFlowPosition, setCenter, getZoom } = useReactFlow();
  const area = useRef<HTMLDivElement>(null);
  const [refusal, setRefusal] = useState<string | null>(null);

  useEffect(() => {
    if (refusal === null) return;
    const timer = setTimeout(() => {
      setRefusal(null);
    }, 4000);
    return () => {
      clearTimeout(timer);
    };
  }, [refusal]);

  const problemOf = (ends: Parameters<typeof connectionProblem>[0]) => {
    const state = store.getState();
    return connectionProblem(ends, state, state.catalog);
  };

  /** Right of the selected node, or in the middle of the canvas. */
  const add = (type: NodeType) => {
    const box = area.current?.getBoundingClientRect();
    if (!box) return;
    const { nodes: placed } = store.getState();
    const selected = placed.find((node) => node.selected);
    const at = selected
      ? { x: selected.position.x + COLUMN, y: selected.position.y }
      : screenToFlowPosition({ x: box.x + box.width / 3, y: box.y + box.height / 3 });
    const taken = () =>
      placed.some(
        ({ position }) => Math.abs(position.x - at.x) < COLUMN && Math.abs(position.y - at.y) < ROW,
      );
    while (taken()) at.y += ROW;
    addNode(type, at);
    if (selected) void setCenter(at.x, at.y, { zoom: getZoom(), duration: 200 });
  };

  const drop = (event: DragEvent) => {
    const type = store.getState().catalog.get(event.dataTransfer.getData(DRAG_TYPE));
    if (!type || readOnly) return;
    event.preventDefault();
    addNode(type, screenToFlowPosition({ x: event.clientX, y: event.clientY }));
  };

  const explainRefusal: OnConnectEnd = (_, { isValid, fromHandle, toHandle }) => {
    if (isValid !== false || !toHandle) return;
    // A connection may also be drawn backwards, from an input to an output.
    const forward = fromHandle.type === "source";
    const [start, end] = forward ? [fromHandle, toHandle] : [toHandle, fromHandle];
    setRefusal(
      problemOf({
        source: start.nodeId,
        sourceHandle: start.id ?? null,
        target: end.nodeId,
        targetHandle: end.id ?? null,
      }),
    );
  };

  return (
    <>
      {!readOnly && <Palette onAdd={add} />}
      <div
        ref={area}
        className="relative min-h-0 min-w-0 flex-1"
        onDragOver={(event) => {
          if (!event.dataTransfer.types.includes(DRAG_TYPE)) return;
          event.preventDefault();
          event.dataTransfer.dropEffect = "copy";
        }}
        onDrop={drop}
      >
        <ReactFlow
          nodes={nodes}
          edges={flowing}
          nodeTypes={NODE_TYPES}
          onNodesChange={changeNodes}
          onEdgesChange={changeEdges}
          onConnect={connect}
          onConnectStart={() => {
            setRefusal(null);
          }}
          onConnectEnd={explainRefusal}
          isValidConnection={(ends) => problemOf(ends) === null}
          nodesDraggable={!readOnly}
          nodesConnectable={!readOnly}
          deleteKeyCode={readOnly ? null : DELETE_KEYS}
          ariaLabelConfig={LABELS}
          fitView
          fitViewOptions={{ maxZoom: 1 }}
        >
          <Background />
          <Controls showInteractive={false} />
        </ReactFlow>
        {nodes.length === 0 && (
          <p className="pointer-events-none absolute inset-0 grid place-content-center p-6 text-center text-muted">
            Bir tetikleyiciyi buraya sürükleyerek başlayın.
          </p>
        )}
        <p
          role="status"
          className="pointer-events-none absolute inset-x-0 top-3 text-center text-sm"
        >
          {refusal && (
            <span className="rounded-md border border-danger bg-surface px-3 py-1.5 text-danger">
              {refusal}
            </span>
          )}
        </p>
      </div>
    </>
  );
}
