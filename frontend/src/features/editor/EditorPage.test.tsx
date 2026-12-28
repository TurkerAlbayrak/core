import { act, screen, waitFor, within } from "@testing-library/react";
import type { UserEvent } from "@testing-library/user-event";
import { expect, test } from "vitest";

import { me, openApp, SIGNED_IN } from "../../test/app";
import { NODE_TYPES } from "../../test/catalog";
import { FakeSocket } from "../../test/live";
import { failure, type Handlers, membership, ok } from "../../test/server";

const LIST = "/api/v1/workspaces/id-ops/workflows";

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

const workflow = (name: string, version: string, content: unknown = definition) => ({
  id: "w1",
  name,
  description: "",
  is_active: false,
  active_version_id: version,
  created_at: "2026-12-25T09:00:00Z",
  updated_at: "2026-12-25T09:00:00Z",
  active_version: { id: version, number: 1, definition: content },
});

const server = (role = "owner"): Handlers => ({
  ...SIGNED_IN,
  ...me(membership("Ops", "ops", role)),
  "GET /api/v1/nodes": () => ok(NODE_TYPES),
  [`GET ${LIST}`]: () => ok([workflow("Orders", "v1")]),
  [`GET ${LIST}/w1`]: () => ok(workflow("Orders", "v1")),
});

const settings = () => within(screen.getByRole("complementary", { name: "Adım ayarları" }));

/** With the keyboard: d3-drag needs mouse events that jsdom cannot make. */
async function openSettings(user: UserEvent, name: string) {
  const node = (await screen.findByText(name)).closest<HTMLElement>(".react-flow__node");
  act(() => {
    node?.focus();
  });
  await user.keyboard("{Enter}");
}

async function sentBody(requests: Request[], method: string): Promise<unknown> {
  const request = requests.findLast((r) => r.method === method && r.url.includes("/workflows"));
  return request?.json();
}

test("a new workflow is drawn, saved and opened under its own address", async () => {
  const { user, requests, router } = await openApp("/w/ops/workflows", {
    ...server(),
    [`POST ${LIST}`]: async (request) => {
      const body = (await request.json()) as { name: string; definition: unknown };
      return ok(workflow(body.name, "v1", body.definition), 201);
    },
  });

  await user.click(await screen.findByRole("link", { name: "Yeni iş akışı" }));
  await user.type(await screen.findByLabelText("İş akışı adı"), "Nightly");
  await user.click(screen.getByRole("button", { name: "Manual Trigger" }));
  await user.click(screen.getByRole("button", { name: "Kaydet" }));

  await waitFor(() => {
    expect(router.state.location.pathname).toBe("/w/ops/workflows/w1");
  });
  expect(await sentBody(requests, "POST")).toMatchObject({
    name: "Nightly",
    definition: { nodes: [{ id: "manual", type: "trigger.manual", config: {} }], edges: [] },
  });
});

test("an edit is saved on top of the version it started from", async () => {
  const { user, requests } = await openApp("/w/ops/workflows/w1", {
    ...server(),
    [`PATCH ${LIST}/w1`]: () => ok(workflow("Orders", "v2")),
  });
  const saveButton = await screen.findByRole("button", { name: "Kaydet" });
  expect(saveButton).toBeDisabled();

  await openSettings(user, "Call");
  await user.type(settings().getByLabelText(/^Url/), "/orders");
  await user.click(saveButton);

  expect(await screen.findByText("Kaydedildi")).toBeVisible();
  expect(await sentBody(requests, "PATCH")).toMatchObject({
    base_version_id: "v1",
    definition: { nodes: [{}, { config: { url: "https://example.com/orders" } }] },
  });

  await user.type(settings().getByLabelText(/^Url/), "/1");
  await user.click(saveButton);
  await waitFor(async () => {
    expect(await sentBody(requests, "PATCH")).toMatchObject({ base_version_id: "v2" });
  });
});

test("problems are listed on save and lead to the field", async () => {
  const { user, requests } = await openApp("/w/ops/workflows/w1", server());

  await openSettings(user, "Call");
  await user.clear(settings().getByLabelText(/^Url/));
  expect(screen.queryByRole("alert")).not.toBeInTheDocument();
  await user.click(screen.getByRole("button", { name: "Kaydet" }));

  expect(screen.getByRole("alert")).toHaveTextContent("1 sorun");
  expect(settings().getByLabelText(/^Url/)).toHaveAccessibleDescription("Bu alan zorunlu.");
  expect(requests.some((request) => request.method === "PATCH")).toBe(false);

  await user.type(settings().getByLabelText(/^Url/), "https://example.com");
  expect(screen.queryByRole("alert")).not.toBeInTheDocument();
});

test("what only the server finds is shown at the field until the next edit", async () => {
  const { user } = await openApp("/w/ops/workflows/w1", {
    ...server(),
    [`PATCH ${LIST}/w1`]: () =>
      failure(422, "workflow.invalid_definition", [
        {
          loc: ["definition", "nodes", 1, "config", "url"],
          type: "expression.unknown_node",
          message: "Expression refers to unknown node 'x'",
        },
      ]),
  });

  await openSettings(user, "Call");
  const url = settings().getByLabelText(/^Url/);
  await user.type(url, "/{{{{ $node.x.output }}");
  await user.click(screen.getByRole("button", { name: "Kaydet" }));

  await screen.findByRole("alert");
  expect(url).toHaveAccessibleDescription(/olmayan bir adıma başvuruyor/);
  await user.type(url, "y");
  expect(screen.queryByRole("alert")).not.toBeInTheDocument();
});

test("someone else's newer version is not overwritten, and can be loaded", async () => {
  let current = workflow("Orders", "v1");
  const { user } = await openApp("/w/ops/workflows/w1", {
    ...server(),
    [`GET ${LIST}/w1`]: () => ok(current),
    [`PATCH ${LIST}/w1`]: () => failure(409, "workflow.version_conflict"),
  });

  await user.type(await screen.findByLabelText("İş akışı adı"), " mine");
  current = workflow("Orders theirs", "v2");
  await user.click(screen.getByRole("button", { name: "Kaydet" }));
  expect(await screen.findByRole("alert")).toHaveTextContent("başkası kaydetti");
  expect(screen.getByLabelText("İş akışı adı")).toHaveValue("Orders mine");

  await user.click(screen.getByRole("button", { name: /son sürümü yükle/ }));
  await waitFor(() => {
    expect(screen.getByLabelText("İş akışı adı")).toHaveValue("Orders theirs");
  });
});

test("leaving with unsaved changes is confirmed", async () => {
  const { user, router } = await openApp("/w/ops/workflows/w1", server());

  await user.type(await screen.findByLabelText("İş akışı adı"), "!");
  await user.click(screen.getByRole("link", { name: "Genel bakış" }));
  await user.click(await screen.findByRole("button", { name: "Düzenlemeye dön" }));
  expect(screen.getByLabelText("İş akışı adı")).toHaveValue("Orders!");

  await user.click(screen.getByRole("link", { name: "Genel bakış" }));
  await user.click(await screen.findByRole("button", { name: "Kaydetmeden çık" }));
  expect(router.state.location.pathname).toBe("/w/ops");
});

test("a viewer can look but not edit", async () => {
  const { user } = await openApp("/w/ops/workflows/w1", server("viewer"));

  await openSettings(user, "Call");

  expect(settings().getByLabelText(/^Url/)).toBeDisabled();
  expect(screen.queryByRole("button", { name: "Kaydet" })).not.toBeInTheDocument();
  expect(screen.queryByRole("region", { name: "Adımlar" })).not.toBeInTheDocument();
});

const RUNS = "/api/v1/workspaces/id-ops/executions";

const execution = (status: string, version = "v1") => ({
  id: "e1",
  workflow_id: "w1",
  workflow_version_id: version,
  status,
  trigger_type: "manual",
  input: {},
  error: status === "failed" ? { node_id: "call", message: "HTTP 500" } : null,
  created_by: "ada",
  created_at: "2026-12-28T09:00:00Z",
  started_at: "2026-12-28T09:00:00Z",
  finished_at: status === "running" ? null : "2026-12-28T09:00:02Z",
});

const nodeRun = (nodeId: string, status: string, attempt = 1, data = {}) => ({
  id: `${nodeId}-${attempt}`,
  node_id: nodeId,
  attempt,
  status,
  error: status === "failed" ? { message: `attempt ${attempt} failed` } : null,
  worker_id: null,
  scheduled_at: null,
  started_at: "2026-12-28T09:00:00Z",
  finished_at: status === "running" ? null : "2026-12-28T09:00:01Z",
  ...data,
});

const card = (name: string) =>
  within(
    screen
      .getAllByText(name)
      .map((element) => element.closest<HTMLElement>(".react-flow__node"))
      .find((element) => element !== null) ?? document.body,
  );

test("a run is started with its input and followed live", async () => {
  let status = "running";
  const { user, requests, router } = await openApp("/w/ops/workflows/w1", {
    ...server(),
    [`POST ${LIST}/w1/execute`]: () => ok(execution("pending"), 202),
    [`GET ${RUNS}/e1`]: () => ok(execution(status)),
    [`GET ${RUNS}/e1/nodes`]: () => ok([nodeRun("start", "succeeded"), nodeRun("call", status)]),
  });

  await user.click(await screen.findByRole("button", { name: "Girdi" }));
  const input = screen.getByLabelText(/JSON nesnesi/);
  await user.type(input, "[[1]");
  await user.click(screen.getByRole("button", { name: "Çalıştır" }));
  expect(screen.getByRole("alert")).toHaveTextContent("geçerli bir JSON nesnesi değil");

  await user.clear(input);
  await user.type(input, '{{"order": 7}');
  await user.click(screen.getByRole("button", { name: "Çalıştır" }));

  expect(await screen.findByText("Çalışıyor")).toBeVisible();
  expect(router.state.location.search).toBe("?run=e1");
  const request = requests.find((r) => r.url.endsWith("/execute"));
  expect(await request?.json()).toEqual({ input: { order: 7 } });
  expect(card("Call").getByLabelText("Çalışıyor")).toBeInTheDocument();

  status = "succeeded";
  FakeSocket.last.receive({ type: "execution.succeeded", execution_id: "e1", workflow_id: "w1" });
  await card("Call").findByLabelText("Başarılı");
  expect(screen.queryByRole("button", { name: "İptal et" })).not.toBeInTheDocument();
});

test("the data of each attempt of a step can be read", async () => {
  const { user } = await openApp("/w/ops/workflows/w1?run=e1", {
    ...server("viewer"),
    [`GET ${RUNS}/e1`]: () => ok(execution("succeeded", "v0")),
    [`GET ${RUNS}/e1/nodes`]: () =>
      ok([
        nodeRun("start", "succeeded"),
        nodeRun("call", "failed"),
        nodeRun("call", "succeeded", 2),
      ]),
    [`GET ${RUNS}/e1/nodes/call`]: () =>
      ok([
        nodeRun("call", "failed", 1, {
          input: { items: [{ order: 7 }], config: {} },
          output: null,
        }),
        nodeRun("call", "succeeded", 2, {
          input: { items: [{ order: 7 }], config: {} },
          output: { ports: { main: [{ total: 42 }] }, metadata: {} },
        }),
      ]),
  });
  expect(await screen.findByText(/başka bir sürümüne ait/)).toBeVisible();
  await openSettings(user, "Call");

  expect(await screen.findByRole("region", { name: "Çıktı" })).toHaveTextContent('"total": 42');
  expect(screen.getByRole("region", { name: "Girdi" })).toHaveTextContent('"order": 7');

  await user.selectOptions(screen.getByLabelText("Deneme"), "1");
  expect(screen.getByText("attempt 1 failed")).toBeVisible();
  expect(screen.queryByRole("region", { name: "Çıktı" })).not.toBeInTheDocument();

  await user.click(screen.getByRole("button", { name: "Ayarlar" }));
  expect(settings().getByLabelText(/^Url/)).toBeDisabled();
});

test("a run can be cancelled and closed without losing edits", async () => {
  let status = "running";
  const { user, router } = await openApp("/w/ops/workflows/w1?run=e1", {
    ...server(),
    [`GET ${RUNS}/e1`]: () => ok(execution(status)),
    [`GET ${RUNS}/e1/nodes`]: () => ok([nodeRun("start", status)]),
    [`POST ${RUNS}/e1/cancel`]: () => {
      status = "cancelled";
      return ok(execution(status));
    },
  });
  await user.click(await screen.findByRole("button", { name: "İptal et" }));
  expect(await screen.findByText("İptal edildi")).toBeVisible();

  await user.type(screen.getByLabelText("İş akışı adı"), "!");
  expect(screen.getByRole("button", { name: "Çalıştır" })).toBeDisabled();
  await user.click(screen.getByRole("button", { name: "Çalıştırmayı kapat" }));
  expect(router.state.location.search).toBe("");
  expect(screen.getByLabelText("İş akışı adı")).toHaveValue("Orders!");
});
