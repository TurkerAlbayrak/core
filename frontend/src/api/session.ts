/**
 * The signed-in session, shared by every tab (ADR-0009).
 *
 * The access token lives in memory only. The refresh token is an httpOnly cookie that scripts
 * never see. The server treats a refresh token sent twice as stolen and ends the login, so all
 * tabs take one lock before anything that changes the cookie.
 */

import createClient from "openapi-fetch";

import { ApiError, toApiError } from "./errors";
import type { components, paths } from "./schema";

type TokenResponse = components["schemas"]["TokenResponse"];
type Credentials = components["schemas"]["LoginRequest"];

interface Token {
  accessToken: string;
  userId: string;
  expiresAt: number;
}

export type Session =
  | { status: "loading" }
  | { status: "unreachable" }
  | { status: "signed-out" }
  | ({ status: "signed-in" } & Token);

type Message = { type: "token"; token: Token } | { type: "signed-out" };

const LOCK = "flowcore-refresh";

// Without the auth wrapper: these endpoints use the cookie, not the access token.
const authClient = createClient<paths>({
  baseUrl: window.location.origin,
  fetch: (request) => fetch(request),
});

let session: Session = { status: "loading" };
const listeners = new Set<() => void>();
const channel = new BroadcastChannel("flowcore-session");

channel.onmessage = (event: MessageEvent<Message>) => {
  update(
    event.data.type === "token"
      ? { status: "signed-in", ...event.data.token }
      : { status: "signed-out" },
  );
};

function update(next: Session): void {
  session = next;
  listeners.forEach((listener) => {
    listener();
  });
}

export function getSession(): Session {
  return session;
}

export function subscribe(listener: () => void): () => void {
  listeners.add(listener);
  return () => listeners.delete(listener);
}

let queue: Promise<unknown> = Promise.resolve();

async function exclusive<T>(task: () => Promise<T>): Promise<T> {
  // Browsers offer Web Locks only on https and localhost. Elsewhere tabs cannot coordinate,
  // so at least keep the calls of this tab in order.
  if ("locks" in navigator) return await navigator.locks.request(LOCK, task);
  const result = queue.then(task);
  queue = result.catch(() => undefined);
  return result;
}

function userIdOf(accessToken: string): string {
  const payload = (accessToken.split(".")[1] ?? "").replaceAll("-", "+").replaceAll("_", "/");
  return (JSON.parse(atob(payload)) as { sub: string }).sub;
}

function accept(response: TokenResponse): Token {
  const token: Token = {
    accessToken: response.access_token,
    userId: userIdOf(response.access_token),
    expiresAt: Date.now() + response.expires_in * 1000,
  };
  update({ status: "signed-in", ...token });
  channel.postMessage({ type: "token", token } satisfies Message);
  return token;
}

/**
 * Get a new access token to replace `stale`. Returns null when the login has ended.
 * Throws when the server cannot be reached: that is not a reason to sign anyone out.
 */
export function refreshSession(stale: string | null): Promise<Token | null> {
  return exclusive(async () => {
    // Another tab, or another request in this one, may have refreshed while we waited.
    if (
      session.status === "signed-in" &&
      session.accessToken !== stale &&
      session.expiresAt > Date.now()
    ) {
      return session;
    }
    const { data, error, response } = await authClient.POST("/api/v1/auth/refresh");
    if (data) return accept(data.data);
    if (response.status !== 401) throw toApiError(error, response);
    update({ status: "signed-out" });
    return null;
  });
}

/** Restore the login from the refresh cookie when the app opens. */
export async function restoreSession(): Promise<void> {
  update({ status: "loading" });
  try {
    await refreshSession(null);
  } catch {
    update({ status: "unreachable" });
  }
}

export function signIn(credentials: Credentials): Promise<void> {
  return exclusive(async () => {
    const { data, error, response } = await authClient.POST("/api/v1/auth/login", {
      body: credentials,
    });
    if (!data) throw toApiError(error, response);
    accept(data.data);
  });
}

export async function register(body: components["schemas"]["RegisterRequest"]): Promise<void> {
  const { data, error, response } = await authClient.POST("/api/v1/auth/register", { body });
  if (!data) throw toApiError(error, response);
  await signIn({ email: body.email, password: body.password });
}

/** Throws if the server did not end the login: the cookie would still be valid. */
export function signOut(): Promise<void> {
  return exclusive(async () => {
    const { error, response } = await authClient.POST("/api/v1/auth/logout");
    if (!response.ok) throw toApiError(error, response);
    update({ status: "signed-out" });
    channel.postMessage({ type: "signed-out" } satisfies Message);
  });
}

/** `fetch` with the access token. An expired token is replaced once and the request repeated. */
export async function authorizedFetch(request: Request): Promise<Response> {
  if (session.status !== "signed-in") {
    throw new ApiError({ status: 401, code: "auth.signed_out", message: "Not signed in" });
  }
  const { accessToken, userId } = session;
  // A body can be read only once, so keep a copy for the second attempt.
  const second = request.clone();

  request.headers.set("Authorization", `Bearer ${accessToken}`);
  const response = await fetch(request);
  if (response.status !== 401) return response;

  const token = await refreshSession(accessToken);
  // Someone else may have signed in from another tab: never repeat a request in their name.
  if (token?.userId !== userId) return response;
  second.headers.set("Authorization", `Bearer ${token.accessToken}`);
  return fetch(second);
}
