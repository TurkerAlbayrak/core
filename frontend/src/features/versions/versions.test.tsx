import { act, screen, waitFor, within } from "@testing-library/react";
import { expect, test } from "vitest";

import { me, openApp, SIGNED_IN } from "../../test/app";
import { NODE_TYPES } from "../../test/catalog";
import { failure, type Handlers, membership, ok } from "../../test/server";

const URL_W1 = "/api/v1/workspaces/id-ops/workflows/w1";
const PAGE = "/w/ops/workflows/w1/versions";

const version = (id: string, branch: string, number: number, extra = {}) => ({
  id,
  branch,
  number,
  parent_version_id: null,
  checksum: id,
  message: `note ${id}`,
  created_by: null,
  created_at: "2026-12-31T09:00:00Z",
  ...extra,
});

const m1 = version("m1", "main", 1);
const m2 = version("m2", "main", 2, { parent_version_id: "m1" });
const d1 = version("d1", "dev", 1, { parent_version_id: "m1" });

const definition = {
  schema_version: 1,
  nodes: [
    { id: "start", type: "trigger.manual", name: null, config: {} },
    {
      id: "call",
      type: "integration.http_request",
      name: "Call",
      config: { url: "https://example.com" },
    },
  ],
  edges: [{ from: "start", from_port: "main", to: "call", to_port: "main" }],
  ui: { positions: { start: [0, 0], call: [280, 0] } },
};

const environment = (env: string, assigned: unknown = null) => ({
  env,
  version: assigned,
  updated_by: null,
  updated_at: assigned ? "2026-12-31T10:00:00Z" : null,
});

const server = (handlers: Handlers = {}, role = "owner"): Handlers => ({
  ...SIGNED_IN,
  ...me(membership("Ops", "ops", role)),
  "GET /api/v1/nodes": () => ok(NODE_TYPES),
  [`GET ${URL_W1}`]: () =>
    ok({
      id: "w1",
      name: "Orders",
      description: "",
      is_active: true,
      active_version_id: "m2",
      created_at: "2026-12-31T09:00:00Z",
      updated_at: "2026-12-31T09:00:00Z",
      active_version: { ...m2, definition },
    }),
  [`GET ${URL_W1}/branches`]: () =>
    ok([
      { name: "main", head: m2 },
      { name: "dev", head: d1 },
    ]),
  [`GET ${URL_W1}/environments`]: () =>
    ok([environment("development"), environment("staging", d1), environment("production")]),
  [`GET ${URL_W1}/versions`]: ({ url }) => ok(url.includes("branch=dev") ? [d1] : [m2, m1]),
  [`GET ${URL_W1}/versions/d1`]: () => ok({ ...d1, definition }),
  ...handlers,
});

const sent = (requests: Request[], method: string, path: string): Promise<unknown> | undefined =>
  requests
    .findLast((r) => r.method === method && new URL(r.url).pathname === URL_W1 + path)
    ?.json();

test("an earlier version is restored on top of the newest one", async () => {
  const { user, requests } = await openApp(
    PAGE,
    server({ [`POST ${URL_W1}/rollback`]: () => ok(version("m3", "main", 3), 201) }),
  );

  const newest = await screen.findByRole("listitem", { name: "main #2" });
  expect(within(newest).queryByRole("button", { name: "Bu sürüme dön" })).not.toBeInTheDocument();
  const old = screen.getByRole("listitem", { name: "main #1" });
  await user.click(within(old).getByRole("button", { name: "Bu sürüme dön" }));

  expect(await sent(requests, "POST", "/rollback")).toEqual({
    version_id: "m1",
    branch: "main",
    base_version_id: "m2",
    message: "main #1 içeriği",
  });
});

test("a branch is tested, brought to main and promoted", async () => {
  let production: unknown = null;
  const { user, requests } = await openApp(
    `${PAGE}?branch=dev`,
    server({
      [`GET ${URL_W1}/environments`]: () =>
        ok([
          environment("development"),
          environment("staging", d1),
          environment("production", production),
        ]),
      [`POST ${URL_W1}/rollback`]: () => failure(409, "workflow.version_conflict"),
      [`PUT ${URL_W1}/environments/production`]: () => {
        production = d1;
        return ok(environment("production", d1));
      },
    }),
  );

  const row = await screen.findByRole("listitem", { name: "dev #1" });
  expect(row).toHaveTextContent("Test");
  await user.click(within(row).getByRole("button", { name: "main dalına al" }));
  expect(await screen.findByRole("alert")).toHaveTextContent("başkası kaydetti");
  expect(await sent(requests, "POST", "/rollback")).toMatchObject({
    version_id: "d1",
    branch: "main",
    base_version_id: "m2",
  });

  const live = screen.getByRole("listitem", { name: "Canlı" });
  expect(live).toHaveTextContent("main dalının son sürümünü");
  await user.selectOptions(within(row).getByLabelText("dev #1 için ortam"), "Canlı");
  await user.click(within(row).getByRole("button", { name: "Ortama ata" }));

  await waitFor(() => {
    expect(live).toHaveTextContent("dev #1");
  });
  expect(screen.queryByRole("alert")).not.toBeInTheDocument();
  expect(await sent(requests, "PUT", "/environments/production")).toEqual({ version_id: "d1" });
});

test("an environment is emptied", async () => {
  const { user, requests } = await openApp(
    PAGE,
    server({
      [`DELETE ${URL_W1}/environments/staging`]: () => new Response(null, { status: 204 }),
    }),
  );

  await user.click(await screen.findByRole("button", { name: "Test ortamını boşalt" }));

  await waitFor(() => {
    expect(requests.filter((r) => r.url.endsWith("/environments")).length).toBe(2);
  });
  expect(screen.queryByRole("alert")).not.toBeInTheDocument();
});

test("a new branch opens from the newest version", async () => {
  const { user, requests, router } = await openApp(
    PAGE,
    server({
      [`POST ${URL_W1}/branches`]: async (request) => {
        const { name } = (await request.json()) as { name: string };
        return name === "dev"
          ? failure(409, "workflow_branch.exists")
          : ok({ name, head: version("f1", name, 1) }, 201);
      },
    }),
  );

  const name = await screen.findByLabelText("Yeni dal");
  await user.type(name, "dev");
  await user.click(screen.getByRole("button", { name: "Dal aç" }));
  expect(await screen.findByRole("alert")).toHaveTextContent("Bu adla bir dal zaten var.");

  await user.clear(name);
  await user.type(name, "fix");
  await user.click(screen.getByRole("button", { name: "Dal aç" }));

  await waitFor(() => {
    expect(router.state.location.search).toBe("?branch=fix");
  });
  expect(await sent(requests, "POST", "/branches")).toMatchObject({
    name: "fix",
    from_version_id: "m2",
  });
});

test("an editor cannot promote to production, a viewer can only look", async () => {
  const first = await openApp(PAGE, server({}, "editor"));
  const choice = await screen.findByLabelText("main #2 için ortam");
  expect(within(choice).queryByRole("option", { name: "Canlı" })).not.toBeInTheDocument();
  first.unmount();

  await openApp(PAGE, server({}, "viewer"));
  const row = await screen.findByRole("listitem", { name: "main #2" });
  expect(within(row).getByRole("link", { name: "Öncekiyle karşılaştır" })).toBeInTheDocument();
  expect(within(row).queryByRole("button")).not.toBeInTheDocument();
  expect(screen.queryByRole("button", { name: "Test ortamını boşalt" })).not.toBeInTheDocument();
  expect(screen.queryByLabelText("Yeni dal")).not.toBeInTheDocument();
});

test("the comparison names changed settings and edges", async () => {
  await openApp(
    `${PAGE}/m1/compare/d1`,
    server({
      [`GET ${URL_W1}/versions/m1/diff/d1`]: () =>
        ok({
          left: m1,
          right: d1,
          layout_changed: true,
          nodes: [
            {
              node_id: "call",
              change: "changed",
              changed: ["config"],
              before: { id: "call", type: "integration.http_request", config: { url: "a" } },
              after: { id: "call", type: "integration.http_request", config: { url: "b" } },
            },
            {
              node_id: "gone",
              change: "removed",
              changed: [],
              before: { id: "gone", type: "data.transform" },
              after: null,
            },
          ],
          edges: [
            {
              change: "added",
              source: "ask",
              source_port: "approved",
              target: "call",
              target_port: "main",
            },
          ],
        }),
    }),
  );

  const table = await screen.findByRole("table", { name: "call farkları" });
  expect(within(table).getByRole("row", { name: /config\.url/ })).toHaveTextContent('"a""b"');
  expect(screen.getByRole("listitem", { name: "gone" })).toHaveTextContent("Silindi");
  expect(screen.getByText("ask (approved) → call")).toBeInTheDocument();
});

test("the editor opens, saves and runs a branch", async () => {
  const { user, requests, router } = await openApp(
    "/w/ops/workflows/w1?branch=dev",
    server({
      [`POST ${URL_W1}/versions`]: () => ok({ ...version("d2", "dev", 2), definition }, 201),
      [`POST ${URL_W1}/execute`]: () => ok({ id: "e1" }, 202),
    }),
  );

  expect(await screen.findByLabelText("İş akışı adı")).toHaveAttribute("readonly");
  expect(screen.getByRole("link", { name: "Sürümler (dev)" })).toBeInTheDocument();
  const step = screen.getByText("Call").closest<HTMLElement>(".react-flow__node");
  act(() => {
    step?.focus();
  });
  await user.keyboard("{Enter}");
  await user.type(await screen.findByLabelText(/^Url/), "/orders");
  await user.click(screen.getByRole("button", { name: "Kaydet" }));
  expect(await screen.findByText("Kaydedildi")).toBeInTheDocument();
  expect(await sent(requests, "POST", "/versions")).toMatchObject({
    branch: "dev",
    base_version_id: "d1",
  });

  await user.click(screen.getByRole("button", { name: "Çalıştır" }));
  await waitFor(() => {
    expect(router.state.location.search).toBe("?branch=dev&run=e1");
  });
  expect(await sent(requests, "POST", "/execute")).toEqual({ input: {}, version_id: "d2" });
});

test("an unknown branch is reported in the editor", async () => {
  await openApp("/w/ops/workflows/w1?branch=nope", server());

  expect(await screen.findByRole("alert")).toHaveTextContent("Dal bulunamadı.");
});
