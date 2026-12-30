import { useQueryClient } from "@tanstack/react-query";
import { useEffect } from "react";

import { connectLive } from "../../api/live";
import { batch } from "../../lib/batch";
import { approvalsKey } from "../approvals/queries";
import { insightsKey } from "../dashboard/queries";
import { executionKey } from "./queries";

const EXECUTIONS_MS = 200;
const INSIGHTS_MS = 2000;
const BEFORE_WAITING = ["node.queued", "node.running", "node.skipped"];

/**
 * Refresh what is on screen when something happens in the workspace. Events only say what
 * changed; the state itself is always read from the API, so a lost or late event does no harm.
 */
export function useLiveUpdates(workspaceId: string | undefined): void {
  const client = useQueryClient();
  useEffect(() => {
    if (workspaceId === undefined) return;
    // `undefined` stands for every execution.
    const executions = batch<string | undefined>(EXECUTIONS_MS, (ids) =>
      Promise.all(
        [...(ids.has(undefined) ? [undefined] : ids)].map((id) =>
          client.invalidateQueries({ queryKey: executionKey(workspaceId, id) }),
        ),
      ),
    );
    const insights = batch<true>(INSIGHTS_MS, () =>
      client.invalidateQueries({ queryKey: insightsKey(workspaceId) }),
    );
    const lists = batch<true>(INSIGHTS_MS, () =>
      client.invalidateQueries({ queryKey: [...executionKey(workspaceId), "list"] }),
    );
    const approvals = batch<true>(INSIGHTS_MS, () =>
      client.invalidateQueries({ queryKey: approvalsKey(workspaceId) }),
    );
    const disconnect = connectLive(workspaceId, (event) => {
      executions.add(event?.execution_id);
      if (!event || event.type.startsWith("execution.")) {
        insights.add(true);
        lists.add(true);
      }
      // An approval is asked, answered or withdrawn only when a node starts or stops waiting.
      if (!event || !BEFORE_WAITING.includes(event.type)) approvals.add(true);
    });
    return () => {
      disconnect();
      executions.cancel();
      insights.cancel();
      lists.cancel();
      approvals.cancel();
    };
  }, [client, workspaceId]);
}
