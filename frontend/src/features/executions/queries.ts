import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";

import { api, unwrap } from "../../api/client";
import type { components } from "../../api/schema";

export type Execution = components["schemas"]["ExecutionOut"];
export type NodeRun = components["schemas"]["NodeRunOut"];
export type NodeRunDetail = components["schemas"]["NodeRunDetailOut"];
/** An execution with every attempt of its nodes, oldest first. */
export type Run = { execution: Execution; nodes: NodeRun[] };

/** Live events drive the updates; polling only covers for events that got lost. */
const POLL_MS = 5000;

export const executionKey = (workspaceId: string, executionId?: string) =>
  executionId === undefined ? ["execution", workspaceId] : ["execution", workspaceId, executionId];

export function isFinished({ status }: Execution): boolean {
  return status === "succeeded" || status === "failed" || status === "cancelled";
}

export function useRun(workspaceId: string, executionId: string | null) {
  return useQuery({
    queryKey: executionKey(workspaceId, executionId ?? ""),
    enabled: executionId !== null,
    queryFn: async (): Promise<Run> => {
      const params = { path: { workspace_id: workspaceId, execution_id: executionId ?? "" } };
      const base = "/api/v1/workspaces/{workspace_id}/executions/{execution_id}";
      // In this order: once the execution is finished, its nodes no longer change.
      const execution = await unwrap(api.GET(base, { params }));
      return { execution, nodes: await unwrap(api.GET(`${base}/nodes`, { params })) };
    },
    refetchInterval: ({ state }) =>
      state.data && !isFinished(state.data.execution) ? POLL_MS : false,
  });
}

/** Every attempt of one node, with its data. */
export function useNodeAttempts(workspaceId: string, executionId: string, nodeId: string) {
  return useQuery({
    queryKey: [...executionKey(workspaceId, executionId), "node", nodeId],
    queryFn: () =>
      unwrap(
        api.GET("/api/v1/workspaces/{workspace_id}/executions/{execution_id}/nodes/{node_id}", {
          params: {
            path: { workspace_id: workspaceId, execution_id: executionId, node_id: nodeId },
          },
        }),
      ),
  });
}

export function useExecuteWorkflow(workspaceId: string) {
  return useMutation({
    mutationFn: ({ workflowId, input }: { workflowId: string; input: Record<string, unknown> }) =>
      unwrap(
        api.POST("/api/v1/workspaces/{workspace_id}/workflows/{workflow_id}/execute", {
          params: { path: { workspace_id: workspaceId, workflow_id: workflowId } },
          body: { input },
        }),
      ),
  });
}

export function useCancelExecution(workspaceId: string) {
  const client = useQueryClient();
  return useMutation({
    mutationFn: (executionId: string) =>
      unwrap(
        api.POST("/api/v1/workspaces/{workspace_id}/executions/{execution_id}/cancel", {
          params: { path: { workspace_id: workspaceId, execution_id: executionId } },
        }),
      ),
    onSettled: (_, __, executionId) =>
      client.invalidateQueries({ queryKey: executionKey(workspaceId, executionId) }),
  });
}
