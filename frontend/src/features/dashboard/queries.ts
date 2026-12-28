import { keepPreviousData, useQuery } from "@tanstack/react-query";

import { api, unwrap } from "../../api/client";
import type { components } from "../../api/schema";

export type Overview = components["schemas"]["OverviewOut"];
export type Activity =
  components["schemas"]["ExecutionActivity"] | components["schemas"]["VersionActivity"];

export const insightsKey = (workspaceId: string) => ["insights", workspaceId];

export function useOverview(workspaceId: string, days: number) {
  const timezone = Intl.DateTimeFormat().resolvedOptions().timeZone;
  return useQuery({
    queryKey: [...insightsKey(workspaceId), "overview", days],
    queryFn: () =>
      unwrap(
        api.GET("/api/v1/workspaces/{workspace_id}/stats/overview", {
          params: { path: { workspace_id: workspaceId }, query: { days, timezone } },
        }),
      ),
    placeholderData: keepPreviousData,
  });
}

export function useActivity(workspaceId: string) {
  return useQuery({
    queryKey: [...insightsKey(workspaceId), "activity"],
    queryFn: () =>
      unwrap(
        api.GET("/api/v1/workspaces/{workspace_id}/activity", {
          params: { path: { workspace_id: workspaceId } },
        }),
      ),
  });
}
