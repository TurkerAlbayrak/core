import { useInfiniteQuery, useMutation, useQuery, useQueryClient } from "@tanstack/react-query";

import { api, unwrap } from "../../api/client";
import { toApiError } from "../../api/errors";
import type { components } from "../../api/schema";

export type NodeType = components["schemas"]["NodeTypeOut"];
export type Version = components["schemas"]["VersionOut"];
export type WorkflowDetail = components["schemas"]["WorkflowDetailOut"];

export const MAIN_BRANCH = "main";

const list = (workspaceId: string) => ["workflows", workspaceId];

/** Versions, branches and environments of one workflow. */
export const versionsKey = (workspaceId: string, workflowId: string) => [
  "versions",
  workspaceId,
  workflowId,
];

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
  branch: string;
  baseVersionId: string | null;
  name: string;
  definition: Record<string, unknown>;
};

type Saved = { workflowId: string; versionId: string | null };

export function useSaveWorkflow(workspaceId: string) {
  const client = useQueryClient();
  return useMutation({
    mutationFn: async (request: SaveRequest): Promise<Saved> => {
      const { workflowId, branch, baseVersionId, name, definition } = request;
      if (workflowId !== null && branch !== MAIN_BRANCH) {
        const version = await unwrap(
          api.POST("/api/v1/workspaces/{workspace_id}/workflows/{workflow_id}/versions", {
            params: { path: { workspace_id: workspaceId, workflow_id: workflowId } },
            body: { branch, definition, base_version_id: baseVersionId, message: "" },
          }),
        );
        return { workflowId, versionId: version.id };
      }
      const saved = await unwrap(
        workflowId === null
          ? api.POST("/api/v1/workspaces/{workspace_id}/workflows", {
              params: { path: { workspace_id: workspaceId } },
              body: { name, definition, description: "", message: "" },
            })
          : api.PATCH("/api/v1/workspaces/{workspace_id}/workflows/{workflow_id}", {
              params: { path: { workspace_id: workspaceId, workflow_id: workflowId } },
              body: { name, definition, base_version_id: baseVersionId, message: "" },
            }),
      );
      return { workflowId: saved.id, versionId: saved.active_version_id };
    },
    onSuccess: ({ workflowId }) => {
      void client.invalidateQueries({ queryKey: list(workspaceId) });
      void client.invalidateQueries({ queryKey: versionsKey(workspaceId, workflowId) });
    },
  });
}
