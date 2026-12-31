import {
  type Connection,
  type Edge,
  type OnEdgesChange,
  type OnNodesChange,
  type XYPosition,
} from "@xyflow/react";
import { createContext, use } from "react";
import { createStore, type StoreApi, useStore } from "zustand";

import type { NodeType } from "../workflows/queries";
import {
  type Catalog,
  connectionProblem,
  type Definition,
  type Graph,
  newEdge,
  newNodeId,
  type StepNode,
  toDefinition,
  toGraph,
} from "./definition";
import { type Config, movedPort } from "./ports";
import type { Problem } from "./problems";

export type EditorInput = {
  catalog: Catalog;
  readOnly: boolean;
  workflowId: string | null;
  branch: string;
  versionId: string | null;
  name: string;
  definition: Definition;
};

export type EditorState = Graph & {
  catalog: Catalog;
  readOnly: boolean;
  workflowId: string | null;
  /** The branch that saves go to. */
  branch: string;
  /** The version the edits are based on; the server refuses to overwrite a newer one. */
  versionId: string | null;
  name: string;
  ui: Record<string, unknown>;
  /** What the server has, as `snapshot()` writes it. */
  saved: string;
  /** Problems are shown from the first attempt to save on, not while a flow is being drawn. */
  showProblems: boolean;
  /** What the server found in the last save; outdated by the next edit. */
  rejected: Problem[];

  changeNodes: OnNodesChange<StepNode>;
  changeEdges: OnEdgesChange;
  connect: (connection: Connection) => void;
  addNode: (type: NodeType, position: XYPosition) => void;
  removeNode: (id: string) => void;
  select: (id: string) => void;
  rename: (name: string) => void;
  renameNode: (id: string, name: string) => void;
  configure: (id: string, config: Config) => void;
  markSaved: (saved: string, workflowId: string, versionId: string | null) => void;
  reject: (problems: Problem[]) => void;
};

type Document = Pick<EditorState, "name" | "nodes" | "edges" | "catalog" | "ui">;

export function currentDefinition(state: Document): Definition {
  return toDefinition(state, state.catalog, state.ui);
}

/** Name and definition as text, to tell whether there is anything to save. */
export function snapshot(state: Document): string {
  return JSON.stringify([state.name, currentDefinition(state)]);
}

export type EditorStore = StoreApi<EditorState>;

const edited = { rejected: [] };

export function createEditorStore(input: EditorInput): EditorStore {
  const { definition, ...rest } = input;
  const start = { ...rest, ...toGraph(definition, input.catalog), ui: definition.ui };

  return createStore<EditorState>()((set) => {
    const editSpec = (id: string, edit: (spec: StepNode["data"]["spec"]) => typeof spec) => {
      set(({ nodes }) => ({
        ...edited,
        nodes: nodes.map((n) => (n.id === id ? { ...n, data: { spec: edit(n.data.spec) } } : n)),
      }));
    };
    return {
      ...start,
      saved: snapshot(start),
      showProblems: false,
      rejected: [],

      changeNodes: (changes) => {
        set(({ nodes: before, rejected }) => {
          const nodes = changes.applyTo(before);
          return { nodes, rejected: nodes.length < before.length ? [] : rejected };
        });
      },
      changeEdges: (changes) => {
        set(({ edges: before, rejected }) => {
          const edges = changes.applyTo(before);
          return { edges, rejected: edges.length < before.length ? [] : rejected };
        });
      },
      connect: ({ source, sourceHandle, target, targetHandle }) => {
        set((state) => {
          const ends = { source, sourceHandle, target, targetHandle };
          if (connectionProblem(ends, state, state.catalog)) return state;
          const edge = newEdge(source, sourceHandle ?? "", target, targetHandle ?? "");
          return { ...edited, edges: [...state.edges, edge] };
        });
      },
      addNode: ({ type }, position) => {
        set(({ nodes }) => {
          const id = newNodeId(type, new Set(nodes.map((node) => node.id)));
          const added: StepNode = {
            id,
            type: "step",
            position,
            selected: true,
            data: { spec: { id, type, config: {} } },
          };
          return { ...edited, nodes: [...deselected(nodes), added] };
        });
      },
      removeNode: (id) => {
        set(({ nodes, edges }) => ({
          ...edited,
          nodes: nodes.filter((node) => node.id !== id),
          edges: edges.filter((edge) => edge.source !== id && edge.target !== id),
        }));
      },
      select: (id) => {
        set(({ nodes }) => ({ nodes: nodes.map((n) => ({ ...n, selected: n.id === id })) }));
      },
      rename: (name) => {
        set({ name });
      },
      renameNode: (id, name) => {
        editSpec(id, (spec) => ({ ...spec, name: name || null }));
      },
      configure: (id, config) => {
        set(({ nodes, edges, catalog }) => {
          const spec = nodes.find((node) => node.id === id)?.data.spec;
          if (!spec) return {};
          const type = catalog.get(spec.type);
          return { edges: moveEdges(edges, id, (p) => movedPort(type, spec.config, config, p)) };
        });
        editSpec(id, (spec) => ({ ...spec, config }));
      },
      markSaved: (saved, workflowId, versionId) => {
        set({ saved, workflowId, versionId, rejected: [] });
      },
      reject: (rejected) => {
        set({ rejected, showProblems: true });
      },
    };
  });
}

function deselected(nodes: StepNode[]): StepNode[] {
  return nodes.map((node) => (node.selected ? { ...node, selected: false } : node));
}

function moveEdges(edges: Edge[], source: string, move: (port: string) => string | null): Edge[] {
  return edges.flatMap((edge) => {
    if (edge.source !== source) return [edge];
    const port = move(edge.sourceHandle ?? "");
    if (port === null) return [];
    if (port === edge.sourceHandle) return [edge];
    return [newEdge(source, port, edge.target, edge.targetHandle ?? "")];
  });
}

export const EditorContext = createContext<EditorStore | null>(null);

export function useEditorStore(): EditorStore {
  const store = use(EditorContext);
  if (!store) throw new Error("The editor store is only available inside the editor");
  return store;
}

export function useEditor<T>(select: (state: EditorState) => T): T {
  return useStore(useEditorStore(), select);
}
