import { useInfiniteQuery, useMutation, useQuery, useQueryClient } from "@tanstack/react-query";

import { api, unwrap } from "../../api/client";
import { toApiError } from "../../api/errors";
import type { components } from "../../api/schema";

export type Execution = components["schemas"]["ExecutionOut"];
export type NodeRun = components["schemas"]["NodeRunOut"];
export type NodeRunDetail = components["schemas"]["NodeRunDetailOut"];
export type ExecutionDiff = components["schemas"]["ExecutionDiffOut"];
export type NodeDiff = components["schemas"]["NodeDiffOut"];
/** An execution with every attempt of its nodes, oldest first. */
export type Run = { execution: Execution; nodes: NodeRun[] };

/** Live events drive the updates; polling only covers for events that got lost. */
const POLL_MS = 5000;

export const executionKey = (workspaceId: string, executionId?: string) =>
  executionId === undefined ? ["execution", workspaceId] : ["execution", workspaceId, executionId];

export type ExecutionFilter = { workflowId?: string; status?: Execution["status"] };

/** Newest first. */
export function useExecutions(workspaceId: string, { workflowId, status }: ExecutionFilter) {
  return useInfiniteQuery({
    queryKey: [...executionKey(workspaceId), "list", { workflowId, status }],
    queryFn: async ({ pageParam }) => {
      const { data, error, response } = await api.GET(
        "/api/v1/workspaces/{workspace_id}/executions",
        {
          params: {
            path: { workspace_id: workspaceId },
            query: { cursor: pageParam, workflow_id: workflowId, status },
          },
        },
      );
      if (!data) throw toApiError(error, response);
      return data;
    },
    initialPageParam: undefined as string | undefined,
    getNextPageParam: (page) => page.meta?.next_cursor ?? undefined,
  });
}

export function useExecutionDiff(workspaceId: string, leftId: string, rightId: string) {
  return useQuery({
    queryKey: [...executionKey(workspaceId, leftId), "diff", rightId],
    queryFn: () =>
      unwrap(
        api.GET("/api/v1/workspaces/{workspace_id}/executions/{left_id}/diff/{right_id}", {
          params: { path: { workspace_id: workspaceId, left_id: leftId, right_id: rightId } },
        }),
      ),
  });
}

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

type ExecuteRequest = {
  workflowId: string;
  /** `null` runs the active version. */
  versionId: string | null;
  input: Record<string, unknown>;
};

export function useExecuteWorkflow(workspaceId: string) {
  return useMutation({
    mutationFn: ({ workflowId, versionId, input }: ExecuteRequest) =>
      unwrap(
        api.POST("/api/v1/workspaces/{workspace_id}/workflows/{workflow_id}/execute", {
          params: { path: { workspace_id: workspaceId, workflow_id: workflowId } },
          body: versionId === null ? { input } : { input, version_id: versionId },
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

/** Runs what failed again, inside the same execution. */
export function useRetryExecution(workspaceId: string) {
  const client = useQueryClient();
  return useMutation({
    mutationFn: (executionId: string) =>
      unwrap(
        api.POST("/api/v1/workspaces/{workspace_id}/executions/{execution_id}/retry", {
          params: { path: { workspace_id: workspaceId, execution_id: executionId } },
        }),
      ),
    onSettled: () => client.invalidateQueries({ queryKey: executionKey(workspaceId) }),
  });
}

/** Starts a new execution from one node of a finished one. */
export function useReplayExecution(workspaceId: string) {
  const client = useQueryClient();
  return useMutation({
    mutationFn: ({ executionId, nodeId }: { executionId: string; nodeId: string }) =>
      unwrap(
        api.POST("/api/v1/workspaces/{workspace_id}/executions/{execution_id}/replay", {
          params: { path: { workspace_id: workspaceId, execution_id: executionId } },
          body: { node_id: nodeId },
        }),
      ),
    onSuccess: () => client.invalidateQueries({ queryKey: executionKey(workspaceId) }),
  });
}
