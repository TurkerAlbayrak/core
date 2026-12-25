import { vi } from "vitest";

type Handler = (request: Request) => Response | Promise<Response>;
export type Handlers = Record<string, Handler>;

/** Replace `fetch` with a table of `"METHOD /path"` handlers. Returns the requests received. */
export function mockServer(handlers: Handlers): Request[] {
  const requests: Request[] = [];
  vi.stubGlobal("fetch", async (request: Request) => {
    requests.push(request.clone());
    const handler = handlers[`${request.method} ${new URL(request.url).pathname}`];
    return handler ? handler(request) : failure(404, "resource.not_found");
  });
  return requests;
}

export function ok(data: unknown, status = 200): Response {
  return Response.json({ data, meta: { next_cursor: null } }, { status });
}

export function failure(status: number, code: string, details: unknown[] = []): Response {
  return Response.json(
    { error: { code, message: code, details, request_id: "req-1" } },
    { status },
  );
}

export function accessToken(userId: string, serial = 1): string {
  return `header.${btoa(JSON.stringify({ sub: userId, serial }))}.signature`;
}

export function tokenResponse(userId: string, serial = 1): Response {
  return ok({
    access_token: accessToken(userId, serial),
    token_type: "bearer",
    expires_in: 900,
    refresh_expires_in: 1_209_600,
  });
}

export function membership(name: string, slug: string, role = "owner") {
  return {
    role,
    workspace: {
      id: `id-${slug}`,
      name,
      slug,
      concurrency_limit: 10,
      created_at: "2026-12-24T09:00:00Z",
    },
  };
}
