import { expect, test } from "vitest";

import { CATALOG } from "../../test/catalog";
import {
  connectionProblem,
  type Definition,
  EMPTY_DEFINITION,
  newNodeId,
  toDefinition,
  toGraph,
} from "./definition";
import { findProblems } from "./problems";
import { createEditorStore, currentDefinition } from "./store";

const HIGH = { port: "high", conditions: [{ field: "total", operator: "gt", value: 100 }] };
const LOW = { port: "low", conditions: [{ field: "total", operator: "lte", value: 100 }] };

const ROUTING: Definition = {
  schema_version: 1,
  nodes: [
    { id: "start", type: "trigger.manual", config: {} },
    { id: "route", type: "logic.switch", config: { rules: [HIGH, LOW] } },
    {
      id: "notify",
      type: "integration.http_request",
      name: "Notify",
      config: { url: "https://example.com" },
      retry: { max_attempts: 3, backoff: "fixed", delay_seconds: 1 },
      timeout_seconds: 10,
    },
  ],
  edges: [
    { from: "start", from_port: "main", to: "route", to_port: "main" },
    { from: "route", from_port: "low", to: "notify", to_port: "main" },
  ],
  ui: { positions: { start: [0, 0], route: [280, 40], notify: [560, -20] }, zoom: 2 },
};

function editorOf(definition: Definition) {
  return createEditorStore({
    catalog: CATALOG,
    readOnly: false,
    workflowId: "w1",
    branch: "main",
    versionId: "v1",
    name: "Routing",
    definition,
  });
}

test("a definition survives being opened, with what the editor does not show", () => {
  const graph = toGraph(ROUTING, CATALOG);

  expect(toDefinition(graph, CATALOG, ROUTING.ui)).toEqual(ROUTING);
});

test("a definition without positions is laid out from left to right", () => {
  const { nodes } = toGraph({ ...ROUTING, ui: {} }, CATALOG);

  const x = nodes.map((node) => node.position.x);
  expect(x).toEqual([...x].sort((a, b) => a - b));
  expect(new Set(x).size).toBe(3);
});

test("renaming a switch port keeps its edges, also through a name another port has", () => {
  const store = editorOf(ROUTING);

  for (const port of ["", "high", "higher"])
    store.getState().configure("route", { rules: [HIGH, { ...LOW, port }] });

  expect(currentDefinition(store.getState()).edges[1]?.from_port).toBe("higher");
});

test("removing a switch rule removes only its own edges", () => {
  const store = editorOf(ROUTING);

  store.getState().configure("route", { rules: [LOW] });
  expect(currentDefinition(store.getState()).edges[1]?.from_port).toBe("low");

  store.getState().configure("route", { rules: [] });
  expect(currentDefinition(store.getState()).edges).toHaveLength(1);
});

test.each([
  ["notify", "main", "route", "main", "Bu bağlantı döngü oluşturur."],
  ["route", "rule:1", "notify", "main", "Bu bağlantı zaten var."],
  ["route", "rule:0", "route", "main", "Bir adım kendisine bağlanamaz."],
  ["notify", "main", "start", "main", "Tetikleyiciye bağlantı gelemez."],
  ["route", "rule:0", "notify", "main", null],
  ["route", "fallback", "notify", "main", null],
])("connecting %s/%s to %s/%s: %s", (source, sourceHandle, target, targetHandle, problem) => {
  const graph = toGraph(ROUTING, CATALOG);

  expect(connectionProblem({ source, sourceHandle, target, targetHandle }, graph, CATALOG)).toBe(
    problem,
  );
});

test("node ids are readable, valid in expressions and unique", () => {
  expect(newNodeId("integration.http_request", new Set())).toBe("http_request");
  expect(newNodeId("logic.if", new Set(["if", "if_2"]))).toBe("if_3");
  expect(newNodeId("acme.3d-print", new Set())).toBe("_3d_print");
});

test("removing a node removes its edges", () => {
  const store = editorOf(ROUTING);

  store.getState().removeNode("route");

  expect(store.getState().edges).toEqual([]);
});

test("a valid definition has no problems", () => {
  expect(findProblems(toGraph(ROUTING, CATALOG), CATALOG)).toEqual([]);
});

test("problems name the node and the field", () => {
  const definition: Definition = {
    ...EMPTY_DEFINITION,
    nodes: [
      {
        id: "call",
        type: "integration.http_request",
        config: { url: "ftp://x", timeout_seconds: 0 },
      },
      { id: "check", type: "logic.if", config: { conditions: [{ field: "a" }] } },
      { id: "gone", type: "acme.removed" },
    ],
    edges: [{ from: "call", to: "check" }],
  };

  expect(findProblems(toGraph(definition, CATALOG), CATALOG)).toEqual([
    { nodeId: null, path: [], message: "İş akışında bir tetikleyici olmalı." },
    { nodeId: "call", path: [], message: "Bu adıma gelen bağlantı yok." },
    { nodeId: "call", path: ["url"], message: "Biçimi geçersiz." },
    { nodeId: "call", path: ["timeout_seconds"], message: "0 değerinden büyük olmalı." },
    { nodeId: "check", path: ["conditions", 0, "operator"], message: "Bu alan zorunlu." },
    { nodeId: "gone", path: [], message: "Bilinmeyen adım türü: acme.removed" },
  ]);
});
