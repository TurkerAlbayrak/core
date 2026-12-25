import type { Edge, Node, XYPosition } from "@xyflow/react";

import type { NodeType } from "../workflows/queries";
import { type Config, inputPorts, outputPorts } from "./ports";

/** The document stored in a workflow version (docs/implementation_plan.md §6). */
export type NodeSpec = {
  id: string;
  type: string;
  name?: string | null;
  config?: Config;
  retry?: unknown;
  timeout_seconds?: number | null;
};
export type EdgeSpec = { from: string; from_port?: string; to: string; to_port?: string };
export type Definition = {
  schema_version: 1;
  nodes: NodeSpec[];
  edges: EdgeSpec[];
  ui: Record<string, unknown>;
};

export type StepNode = Node<{ spec: NodeSpec & { config: Config } }, "step">;
export type Catalog = ReadonlyMap<string, NodeType>;
export type Graph = { nodes: StepNode[]; edges: Edge[] };

const MAIN = "main";
/** Distance between nodes placed next to each other. */
export const COLUMN = 280;
export const ROW = 130;

export const EMPTY_DEFINITION: Definition = { schema_version: 1, nodes: [], edges: [], ui: {} };

export function newEdge(
  source: string,
  sourceHandle: string,
  target: string,
  targetHandle: string,
) {
  const id = `${source}:${sourceHandle}->${target}:${targetHandle}`;
  return { id, source, sourceHandle, target, targetHandle } satisfies Edge;
}

function isPosition(value: unknown): value is [number, number] {
  return Array.isArray(value) && value.length === 2 && value.every(Number.isFinite);
}

/** Left to right by distance from the start, for definitions written without the editor. */
function layout({ nodes, edges }: Definition): Map<string, XYPosition> {
  const column = new Map(nodes.map(({ id }) => [id, 0]));
  // An acyclic graph settles within one pass per node.
  for (let pass = 0; pass < nodes.length; pass += 1) {
    let changed = false;
    for (const { from, to } of edges) {
      const next = (column.get(from) ?? 0) + 1;
      if (next > (column.get(to) ?? 0)) {
        column.set(to, next);
        changed = true;
      }
    }
    if (!changed) break;
  }
  const used = new Map<number, number>();
  return new Map(
    nodes.map(({ id }) => {
      const x = column.get(id) ?? 0;
      const y = used.get(x) ?? 0;
      used.set(x, y + 1);
      return [id, { x: x * COLUMN, y: y * ROW }];
    }),
  );
}

export function toGraph(definition: Definition, catalog: Catalog): Graph {
  const saved = (definition.ui.positions ?? {}) as Record<string, unknown>;
  const fallback = layout(definition);
  const nodes = definition.nodes.map((spec): StepNode => {
    const at = saved[spec.id];
    return {
      id: spec.id,
      type: "step",
      position: isPosition(at) ? { x: at[0], y: at[1] } : (fallback.get(spec.id) ?? { x: 0, y: 0 }),
      data: { spec: { ...spec, config: spec.config ?? {} } },
    };
  });
  const specs = new Map(nodes.map((node) => [node.id, node.data.spec]));
  const edges = definition.edges.map(({ from, from_port = MAIN, to, to_port = MAIN }) => {
    const spec = specs.get(from);
    const ports = spec ? outputPorts(catalog.get(spec.type), spec.config) : [];
    const port = ports.find(({ name }) => name === from_port);
    return newEdge(from, port?.id ?? from_port, to, to_port);
  });
  return { nodes, edges };
}

/** `ui` is the rest of the editor data, which other tools may have written. */
export function toDefinition(
  { nodes, edges }: Graph,
  catalog: Catalog,
  ui: Record<string, unknown>,
): Definition {
  const specs = new Map(nodes.map((node) => [node.id, node.data.spec]));
  return {
    schema_version: 1,
    nodes: nodes.map((node) => node.data.spec),
    edges: edges.map(({ source, sourceHandle, target, targetHandle }) => {
      const spec = specs.get(source);
      const ports = spec ? outputPorts(catalog.get(spec.type), spec.config) : [];
      const port = ports.find(({ id }) => id === sourceHandle);
      return {
        from: source,
        from_port: port?.name ?? sourceHandle ?? MAIN,
        to: target,
        to_port: targetHandle ?? MAIN,
      };
    }),
    ui: {
      ...ui,
      positions: Object.fromEntries(
        nodes.map(({ id, position }) => [id, [Math.round(position.x), Math.round(position.y)]]),
      ),
    },
  };
}

/** `integration.http_request` → `http_request`, then `http_request_2`: ids appear in expressions. */
export function newNodeId(type: string, taken: ReadonlySet<string>): string {
  const name = type.slice(type.lastIndexOf(".") + 1).replace(/[^A-Za-z0-9_]/g, "_");
  const base = (/^[A-Za-z_]/.test(name) ? name : `_${name}`).slice(0, 58);
  let id = base;
  for (let count = 2; taken.has(id); count += 1) id = `${base}_${count}`;
  return id;
}

type Ends = {
  source: string;
  target: string;
  sourceHandle?: string | null;
  targetHandle?: string | null;
};

/** Why these two ports cannot be connected, or `null` if they can. */
export function connectionProblem(
  { source, target, sourceHandle, targetHandle }: Ends,
  { nodes, edges }: Graph,
  catalog: Catalog,
): string | null {
  const from = nodes.find((node) => node.id === source)?.data.spec;
  const to = nodes.find((node) => node.id === target)?.data.spec;
  if (!from || !to) return "Bağlanacak adım bulunamadı.";
  if (source === target) return "Bir adım kendisine bağlanamaz.";
  if (!outputPorts(catalog.get(from.type), from.config).some(({ id }) => id === sourceHandle))
    return "Bağlantı bir çıkıştan başlamalı.";
  const inputs = inputPorts(catalog.get(to.type));
  if (inputs.length === 0) return "Tetikleyiciye bağlantı gelemez.";
  if (!inputs.some(({ id }) => id === targetHandle)) return "Bağlantı bir girişte bitmeli.";
  if (
    edges.some(
      (edge) =>
        edge.source === source &&
        edge.target === target &&
        edge.sourceHandle === sourceHandle &&
        edge.targetHandle === targetHandle,
    )
  )
    return "Bu bağlantı zaten var.";
  if (reachable([target], edges).has(source)) return "Bu bağlantı döngü oluşturur.";
  return null;
}

/** The given nodes and everything that runs after them. */
export function reachable(from: string[], edges: Edge[]): Set<string> {
  const next = new Map<string, string[]>();
  for (const { source, target } of edges) next.set(source, [...(next.get(source) ?? []), target]);
  const found = new Set<string>();
  const pending = [...from];
  for (let id = pending.pop(); id !== undefined; id = pending.pop()) {
    if (found.has(id)) continue;
    found.add(id);
    pending.push(...(next.get(id) ?? []));
  }
  return found;
}
