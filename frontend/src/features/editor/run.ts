import type { Edge } from "@xyflow/react";
import { createContext, use } from "react";

import type { NodeRun, Run } from "../executions/queries";

/** The execution shown on the canvas, with the latest attempt of each node. */
export type ShownRun = { run: Run; latest: ReadonlyMap<string, NodeRun> };

export const RunContext = createContext<ShownRun | null>(null);

export function useShownRun(): ShownRun | null {
  return use(RunContext);
}

export function shownRun(run: Run): ShownRun {
  // Attempts come oldest first, so the last one of each node stays.
  return { run, latest: new Map(run.nodes.map((node) => [node.node_id, node])) };
}

/** Data moves along the edges into nodes that are about to run or running. */
export function withFlow(edges: Edge[], shown: ShownRun | null): Edge[] {
  if (!shown) return edges;
  return edges.map((edge) => {
    const target = shown.latest.get(edge.target)?.status;
    const moving =
      shown.latest.get(edge.source)?.status === "succeeded" &&
      (target === "queued" || target === "running");
    return moving ? { ...edge, animated: true } : edge;
  });
}
