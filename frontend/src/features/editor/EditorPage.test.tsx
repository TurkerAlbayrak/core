import { act, screen, waitFor, within } from "@testing-library/react";
import type { UserEvent } from "@testing-library/user-event";
import { expect, test } from "vitest";

import { me, openApp, SIGNED_IN } from "../../test/app";
import { NODE_TYPES } from "../../test/catalog";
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
