import { useInfiniteQuery, useMutation, useQuery, useQueryClient } from "@tanstack/react-query";

import { api, unwrap } from "../../api/client";
import { toApiError } from "../../api/errors";
import type { components } from "../../api/schema";

export type NodeType = components["schemas"]["NodeTypeOut"];
export type WorkflowDetail = components["schemas"]["WorkflowDetailOut"];

const list = (workspaceId: string) => ["workflows", workspaceId];

/** Every node type the backend knows. It only changes when the backend is deployed. */
export function useNodeCatalog() {
  return useQuery({
    queryKey: ["node-catalog"],
    queryFn: () => unwrap(api.GET("/api/v1/nodes")),
    staleTime: Infinity,
  });
}

export function useWorkflows(workspaceId: string) {
  return useInfiniteQuery({
    queryKey: list(workspaceId),
    queryFn: async ({ pageParam }) => {
      const { data, error, response } = await api.GET(
        "/api/v1/workspaces/{workspace_id}/workflows",
        {
          params: { path: { workspace_id: workspaceId }, query: { cursor: pageParam } },
        },
      );
      if (!data) throw toApiError(error, response);
      return data;
    },
    initialPageParam: undefined as string | undefined,
    getNextPageParam: (page) => page.meta?.next_cursor ?? undefined,
  });
}

/** A workflow to edit. Fetched once per visit: a refetch must not replace what is being edited. */
export function useWorkflow(workspaceId: string, workflowId: string) {
  return useQuery({
    queryKey: ["workflow", workspaceId, workflowId],
    queryFn: () =>
      unwrap(
        api.GET("/api/v1/workspaces/{workspace_id}/workflows/{workflow_id}", {
          params: { path: { workspace_id: workspaceId, workflow_id: workflowId } },
        }),
      ),
    staleTime: 0,
    refetchOnWindowFocus: false,
    refetchOnReconnect: false,
  });
}

export type SaveRequest = {
  /** `null` creates a workflow. */
  workflowId: string | null;
  baseVersionId: string | null;
  name: string;
  definition: Record<string, unknown>;
};

export function useSaveWorkflow(workspaceId: string) {
  const client = useQueryClient();
  return useMutation({
    mutationFn: ({ workflowId, baseVersionId, name, definition }: SaveRequest) =>
      unwrap(
        workflowId === null
          ? api.POST("/api/v1/workspaces/{workspace_id}/workflows", {
              params: { path: { workspace_id: workspaceId } },
              body: { name, definition, description: "", message: "" },
            })
          : api.PATCH("/api/v1/workspaces/{workspace_id}/workflows/{workflow_id}", {
              params: { path: { workspace_id: workspaceId, workflow_id: workflowId } },
              body: { name, definition, base_version_id: baseVersionId, message: "" },
            }),
      ),
    onSuccess: () => {
      void client.invalidateQueries({ queryKey: list(workspaceId) });
    },
  });
}
