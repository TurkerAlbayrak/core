import { useInfiniteQuery, useMutation, useQuery, useQueryClient } from "@tanstack/react-query";

import { api, unwrap } from "../../api/client";
import { ApiError, toApiError } from "../../api/errors";
import type { components } from "../../api/schema";
import { type Version, versionsKey } from "../workflows/queries";

export type VersionSummary = components["schemas"]["VersionSummaryOut"];
export type Branch = components["schemas"]["BranchOut"];
export type Environment = components["schemas"]["EnvironmentOut"];
export type VersionDiff = components["schemas"]["VersionDiffOut"];
export type NodeChange = components["schemas"]["NodeChangeOut"];

const BASE = "/api/v1/workspaces/{workspace_id}/workflows/{workflow_id}";

const pathOf = (workspaceId: string, workflowId: string) => ({
  workspace_id: workspaceId,
  workflow_id: workflowId,
});

function fetchBranches(workspaceId: string, workflowId: string): Promise<Branch[]> {
  return unwrap(api.GET(`${BASE}/branches`, { params: { path: pathOf(workspaceId, workflowId) } }));
}

/** `main` first. */
export function useBranches(workspaceId: string, workflowId: string) {
  return useQuery({
    queryKey: [...versionsKey(workspaceId, workflowId), "branches"],
    queryFn: () => fetchBranches(workspaceId, workflowId),
  });
}

/**
 * The newest version of a branch, to edit; `null` asks for nothing. Like `useWorkflow`, it is
 * fetched once per visit, and saving must not refetch it: its key is not under `versionsKey`.
 */
export function useBranchHead(workspaceId: string, workflowId: string, branch: string | null) {
  return useQuery({
    queryKey: ["branch-head", workspaceId, workflowId, branch],
    enabled: branch !== null,
    queryFn: async (): Promise<Version> => {
      const branches = await fetchBranches(workspaceId, workflowId);
      const head = branches.find(({ name }) => name === branch)?.head;
      if (!head)
        throw new ApiError({
          status: 404,
          code: "workflow_branch.not_found",
          message: "Branch not found",
          request_id: null,
        });
      return unwrap(
        api.GET(`${BASE}/versions/{version_id}`, {
          params: { path: { ...pathOf(workspaceId, workflowId), version_id: head.id } },
        }),
      );
    },
    staleTime: 0,
    refetchOnWindowFocus: false,
    refetchOnReconnect: false,
  });
}

/** Newest first. */
export function useVersions(workspaceId: string, workflowId: string, branch: string) {
  return useInfiniteQuery({
    queryKey: [...versionsKey(workspaceId, workflowId), "list", branch],
    queryFn: async ({ pageParam }) => {
      const { data, error, response } = await api.GET(`${BASE}/versions`, {
        params: { path: pathOf(workspaceId, workflowId), query: { branch, cursor: pageParam } },
      });
      if (!data) throw toApiError(error, response);
      return data;
    },
    initialPageParam: undefined as string | undefined,
    getNextPageParam: (page) => page.meta?.next_cursor ?? undefined,
  });
}

export function useVersionDiff(
  workspaceId: string,
  workflowId: string,
  leftId: string,
  rightId: string,
) {
  return useQuery({
    queryKey: [...versionsKey(workspaceId, workflowId), "diff", leftId, rightId],
    queryFn: () =>
      unwrap(
        api.GET(`${BASE}/versions/{left_id}/diff/{right_id}`, {
          params: {
            path: { ...pathOf(workspaceId, workflowId), left_id: leftId, right_id: rightId },
          },
        }),
      ),
    staleTime: Infinity, // versions never change
  });
}

export function useEnvironments(workspaceId: string, workflowId: string) {
  return useQuery({
    queryKey: [...versionsKey(workspaceId, workflowId), "environments"],
    queryFn: () =>
      unwrap(
        api.GET(`${BASE}/environments`, { params: { path: pathOf(workspaceId, workflowId) } }),
      ),
  });
}

/** Also after an error: somebody else may have changed what is shown. */
function useRefresh(workspaceId: string, workflowId: string) {
  const client = useQueryClient();
  return () => client.invalidateQueries({ queryKey: versionsKey(workspaceId, workflowId) });
}

export function useCreateBranch(workspaceId: string, workflowId: string) {
  return useMutation({
    mutationFn: ({ name, from }: { name: string; from: VersionSummary }) =>
      unwrap(
        api.POST(`${BASE}/branches`, {
          params: { path: pathOf(workspaceId, workflowId) },
          body: { name, from_version_id: from.id, message: `${versionName(from)} kopyası` },
        }),
      ),
    onSettled: useRefresh(workspaceId, workflowId),
  });
}

/** Makes `version` the newest one of the branch whose newest version is `head`. */
export function useRestoreVersion(workspaceId: string, workflowId: string) {
  return useMutation({
    mutationFn: ({ version, head }: { version: VersionSummary; head: VersionSummary }) =>
      unwrap(
        api.POST(`${BASE}/rollback`, {
          params: { path: pathOf(workspaceId, workflowId) },
          body: {
            version_id: version.id,
            branch: head.branch,
            base_version_id: head.id,
            message: `${versionName(version)} içeriği`,
          },
        }),
      ),
    onSettled: useRefresh(workspaceId, workflowId),
  });
}

/** `versionId: null` leaves the environment without a version. */
export function useSetEnvironment(workspaceId: string, workflowId: string) {
  return useMutation({
    mutationFn: async ({
      env,
      versionId,
    }: {
      env: Environment["env"];
      versionId: string | null;
    }) => {
      const params = { path: { ...pathOf(workspaceId, workflowId), env } };
      const url = `${BASE}/environments/{env}` as const;
      if (versionId !== null) {
        await unwrap(api.PUT(url, { params, body: { version_id: versionId } }));
        return;
      }
      const { error, response } = await api.DELETE(url, { params });
      if (!response.ok) throw toApiError(error, response);
    },
    onSettled: useRefresh(workspaceId, workflowId),
  });
}

export function versionName({ branch, number }: VersionSummary): string {
  return `${branch} #${number}`;
}
