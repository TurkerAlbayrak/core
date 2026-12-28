import { getSession, refreshSession } from "./session";

/** Something happened to an execution, e.g. `node.running` or `execution.failed`. */
export interface LiveEvent {
  type: string;
  execution_id: string;
  workflow_id: string;
  node_id?: string;
}

type Message = { type: "ready" } | { type: "resync" } | LiveEvent;

const UNAUTHORIZED = 4401;
/** Malformed request, or no access to the workspace: asking again changes nothing. */
const FINAL = [4400, 4403, 4404];
const FIRST_RETRY_MS = 1000;
const LAST_RETRY_MS = 30_000;

/**
 * Follow a workspace's live events until the returned function is called. `onChange` gets
 * `null` when events may have been missed: after every (re)connection, or if the server says so.
 */
export function connectLive(
  workspaceId: string,
  onChange: (event: LiveEvent | null) => void,
): () => void {
  let socket: WebSocket | undefined;
  let timer: ReturnType<typeof setTimeout> | undefined;
  let stopped = false;
  let failures = 0;

  const retry = async (code: number, staleToken: string, userId: string) => {
    if (FINAL.includes(code)) return;
    if (code === UNAUTHORIZED) {
      try {
        const token = await refreshSession(staleToken);
        if (token?.userId !== userId) return;
      } catch {
        // Unreachable: try again later, like after any lost connection.
      }
    }
    if (stopped) return;
    // Spread out, so a restarted server does not get every client back at once.
    const delay = Math.min(LAST_RETRY_MS, FIRST_RETRY_MS * 2 ** failures);
    failures += 1;
    timer = setTimeout(open, delay * (0.5 + Math.random() / 2));
  };

  const open = () => {
    const session = getSession();
    if (session.status !== "signed-in") return;
    const { accessToken, userId } = session;
    const url = new URL(`/api/v1/workspaces/${workspaceId}/ws`, window.location.href);
    url.protocol = url.protocol === "https:" ? "wss:" : "ws:";

    const opened = new WebSocket(url);
    socket = opened;
    opened.onopen = () => {
      opened.send(JSON.stringify({ type: "auth", token: accessToken }));
    };
    opened.onmessage = ({ data }: MessageEvent<string>) => {
      if (stopped) return;
      const message = JSON.parse(data) as Message;
      if (message.type === "ready") failures = 0;
      onChange("execution_id" in message ? message : null);
    };
    opened.onclose = ({ code }) => {
      if (!stopped) void retry(code, accessToken, userId);
    };
  };

  open();
  return () => {
    stopped = true;
    clearTimeout(timer);
    socket?.close();
  };
}
