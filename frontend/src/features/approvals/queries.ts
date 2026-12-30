import { useInfiniteQuery, useMutation, useQueryClient } from "@tanstack/react-query";

import { api, unwrap } from "../../api/client";
import { toApiError } from "../../api/errors";
import type { components } from "../../api/schema";
import { executionKey } from "../executions/queries";

export type Approval = components["schemas"]["ApprovalOut"];

export const PENDING: Approval["status"][] = ["pending"];
export const DECIDED: Approval["status"][] = ["approved", "rejected", "expired", "cancelled"];

export const approvalsKey = (workspaceId: string) => ["approvals", workspaceId];

type Filter = { statuses: Approval["status"][]; executionId?: string; enabled?: boolean };

/** Newest first. */
export function useApprovals(
  workspaceId: string,
  { statuses, executionId, enabled = true }: Filter,
) {
  return useInfiniteQuery({
    queryKey: [...approvalsKey(workspaceId), { statuses, executionId }],
    enabled,
    queryFn: async ({ pageParam }) => {
      const { data, error, response } = await api.GET(
        "/api/v1/workspaces/{workspace_id}/approvals",
        {
          params: {
            path: { workspace_id: workspaceId },
            query: { cursor: pageParam, status: statuses, execution_id: executionId },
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

export function useDecide(workspaceId: string, approvalId: string) {
  const client = useQueryClient();
  return useMutation({
    mutationFn: ({ approve, comment }: { approve: boolean; comment: string }) => {
      const options = {
        params: { path: { workspace_id: workspaceId, approval_id: approvalId } },
        body: { comment },
      };
      const base = "/api/v1/workspaces/{workspace_id}/approvals/{approval_id}";
      return unwrap(
        approve ? api.POST(`${base}/approve`, options) : api.POST(`${base}/reject`, options),
      );
    },
    // Also after an error: somebody else may have decided first.
    onSettled: () =>
      Promise.all([
        client.invalidateQueries({ queryKey: approvalsKey(workspaceId) }),
        client.invalidateQueries({ queryKey: executionKey(workspaceId) }),
      ]),
  });
}
