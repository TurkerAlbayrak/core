import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";

import { api, unwrap } from "../../api/client";
import type { components } from "../../api/schema";

export type Me = components["schemas"]["MeOut"];
export type Membership = components["schemas"]["MembershipOut"];

const ME = ["me"];

/** The signed-in user and their workspaces. */
export function useMe() {
  return useQuery({ queryKey: ME, queryFn: () => unwrap(api.GET("/api/v1/me")) });
}

export function useCreateWorkspace() {
  const client = useQueryClient();
  return useMutation({
    mutationFn: (name: string) => unwrap(api.POST("/api/v1/workspaces", { body: { name } })),
    onSuccess: (created) => {
      // Put it in the cache now: the page of the new workspace opens before a refetch ends.
      client.setQueryData<Me>(
        ME,
        (me) => me && { ...me, memberships: [...me.memberships, created] },
      );
      return client.invalidateQueries({ queryKey: ME });
    },
  });
}
