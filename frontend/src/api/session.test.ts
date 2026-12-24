import { beforeEach, expect, test, vi } from "vitest";

import { accessToken, failure, mockServer, ok, tokenResponse } from "../test/server";

const URL_ME = "http://localhost:3000/api/v1/me";
const bearer = (request: Request) => request.headers.get("Authorization");

// The session is module state; every "tab" is a fresh copy of the module.
async function openTab() {
  vi.resetModules();
  return import("./session");
}

let session: Awaited<ReturnType<typeof openTab>>;

beforeEach(async () => {
  session = await openTab();
});

test("restores the login from the cookie", async () => {
  mockServer({ "POST /api/v1/auth/refresh": () => tokenResponse("ada") });

  await session.restoreSession();

  expect(session.getSession()).toMatchObject({ status: "signed-in", userId: "ada" });
});

test("a refused cookie means signed out, an unreachable server does not", async () => {
  mockServer({ "POST /api/v1/auth/refresh": () => failure(401, "auth.invalid_token") });
  await session.restoreSession();
  expect(session.getSession().status).toBe("signed-out");

  mockServer({ "POST /api/v1/auth/refresh": () => new Response("Bad gateway", { status: 502 }) });
  await session.restoreSession();
  expect(session.getSession().status).toBe("unreachable");
});

test("requests that expire together share one refresh and are repeated with their body", async () => {
  let serial = 1;
  const requests = mockServer({
    "POST /api/v1/auth/refresh": () => tokenResponse("ada", ++serial),
    "POST /api/v1/me": async (request) =>
      bearer(request) === `Bearer ${accessToken("ada", 3)}`
        ? ok(await request.text())
        : failure(401, "auth.token_expired"),
  });
  await session.restoreSession();

  const send = (body: string) =>
    session.authorizedFetch(new Request(URL_ME, { method: "POST", body }));
  const responses = await Promise.all([send("one"), send("two")]);

  const bodies = await Promise.all(responses.map((r) => r.json() as Promise<{ data: string }>));
  expect(bodies.map(({ data }) => data)).toEqual(["one", "two"]);
  expect(requests.filter((r) => r.url.endsWith("/refresh"))).toHaveLength(2);
});

test("gives up after one repeat", async () => {
  const requests = mockServer({
    "POST /api/v1/auth/refresh": () => tokenResponse("ada"),
    "GET /api/v1/me": () => failure(401, "auth.invalid_token"),
  });
  await session.restoreSession();

  const response = await session.authorizedFetch(new Request(URL_ME));

  expect(response.status).toBe(401);
  expect(requests.filter((r) => r.url === URL_ME)).toHaveLength(2);
});

test("never repeats a request in the name of another user", async () => {
  const users = ["ada", "grace"];
  const requests = mockServer({
    "POST /api/v1/auth/refresh": () => tokenResponse(users.shift() ?? ""),
    "GET /api/v1/me": () => failure(401, "auth.token_expired"),
  });
  await session.restoreSession();

  await session.authorizedFetch(new Request(URL_ME));

  expect(requests.filter((r) => r.url === URL_ME)).toHaveLength(1);
});

test("other tabs follow sign-in and sign-out", async () => {
  mockServer({
    "POST /api/v1/auth/login": () => tokenResponse("ada"),
    "POST /api/v1/auth/logout": () => new Response(null, { status: 204 }),
  });
  const other = await openTab();

  await session.signIn({ email: "ada@example.com", password: "secret" });
  await vi.waitFor(() => {
    expect(other.getSession()).toMatchObject({ status: "signed-in", userId: "ada" });
  });

  await other.signOut();
  await vi.waitFor(() => {
    expect(session.getSession().status).toBe("signed-out");
  });
});

test("stays signed in when the server did not end the login", async () => {
  mockServer({
    "POST /api/v1/auth/login": () => tokenResponse("ada"),
    "POST /api/v1/auth/logout": () => failure(500, "internal"),
  });
  await session.signIn({ email: "ada@example.com", password: "secret" });

  await expect(session.signOut()).rejects.toMatchObject({ code: "internal" });

  expect(session.getSession().status).toBe("signed-in");
});
