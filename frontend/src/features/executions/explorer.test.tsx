import { screen, waitFor, within } from "@testing-library/react";
import { expect, test } from "vitest";

import { me, openApp, SIGNED_IN } from "../../test/app";
import { FakeSocket } from "../../test/live";
import { failure, type Handlers, membership, ok } from "../../test/server";

const BASE = "/api/v1/workspaces/id-ops";
const RUNS = `${BASE}/executions`;

const execution = (id: string, status: string, extra = {}) => ({
  id,
  workflow_id: "w1",
  workflow_name: "Orders",
  workflow_version_id: "v1",
  status,
  trigger_type: "manual",
  input: {},
  error: status === "failed" ? { node_id: "call", message: "HTTP 500" } : null,
  parent_execution_id: null,
  replay_from_node: null,
  created_by: "ada",
  created_at: "2026-12-29T09:00:00Z",
  started_at: "2026-12-29T09:00:00Z",
  finished_at: status === "running" ? null : "2026-12-29T09:00:04Z",
  ...extra,
});

const nodeRun = (nodeId: string, status: string, start: number, end: number, extra = {}) => ({
  id: nodeId,
  node_id: nodeId,
  attempt: 1,
  status,
  error: status === "failed" ? { message: "HTTP 500" } : null,
  reused: false,
  worker_id: null,
  scheduled_at: status === "skipped" ? null : `2026-12-29T09:00:0${start}Z`,
  started_at: status === "skipped" ? null : `2026-12-29T09:00:0${start}Z`,
  finished_at: `2026-12-29T09:00:0${end}Z`,
  ...extra,
});

const server = (handlers: Handlers, role = "owner"): Handlers => ({
  ...SIGNED_IN,
  ...me(membership("Ops", "ops", role)),
  [`GET ${BASE}/workflows`]: () => ok([{ id: "w1", name: "Orders" }]),
  [`GET ${BASE}/workflows/w1`]: () => ok({ id: "w1", name: "Orders" }),
  [`GET ${RUNS}`]: () => ok([execution("e1", "failed")]),
  [`GET ${RUNS}/e1`]: () => ok(execution("e1", "failed")),
  [`GET ${RUNS}/e1/nodes`]: () =>
    ok([
      nodeRun("start", "succeeded", 0, 1),
      nodeRun("call", "failed", 1, 4),
      nodeRun("after", "skipped", 4, 4),
    ]),
  [`GET ${RUNS}/e1/nodes/call`]: () =>
    ok([nodeRun("call", "failed", 1, 4, { input: { items: [{ order: 7 }] }, output: null })]),
  [`GET ${RUNS}/e1/nodes/after`]: () =>
    ok([nodeRun("after", "skipped", 4, 4, { input: null, output: null })]),
  ...handlers,
});

test("executions can be filtered and opened, and follow live events", async () => {
  let status = "running";
  const { user, requests, router } = await openApp(
    "/w/ops/executions",
    server({ [`GET ${RUNS}`]: () => ok([execution("e1", status)]) }),
  );
  const row = await screen.findByRole("link", { name: /Orders/ });
  expect(row).toHaveTextContent("Çalışıyor");

  status = "failed";
  FakeSocket.last.receive({ type: "execution.failed", execution_id: "e1", workflow_id: "w1" });
  await waitFor(
    () => {
      expect(screen.getByRole("link", { name: /Orders/ })).toHaveTextContent("HTTP 500");
    },
    { timeout: 4000 },
  );

  await user.selectOptions(screen.getByLabelText("Durum"), "failed");
  await user.selectOptions(screen.getByLabelText("İş akışı"), "w1");
  expect(router.state.location.search).toBe("?status=failed&workflow=w1");
  await waitFor(() => {
    expect(requests.at(-1)?.url).toMatch(/workflow_id=w1.*status=failed/);
  });
  await user.click(await screen.findByRole("link", { name: /Orders/ }));
  expect(router.state.location.pathname).toBe("/w/ops/executions/e1");
});

test("a failed execution opens at the node that failed and can be replayed from it", async () => {
  const { user, requests, router } = await openApp(
    "/w/ops/executions/e1",
    server({
      [`POST ${RUNS}/e1/replay`]: () => ok(execution("e2", "pending"), 202),
      [`GET ${RUNS}/e2`]: () =>
        ok(
          execution("e2", "succeeded", {
            trigger_type: "replay",
            parent_execution_id: "e1",
            replay_from_node: "call",
          }),
        ),
      [`GET ${RUNS}/e2/nodes`]: () =>
        ok([
          nodeRun("start", "succeeded", 0, 1, { reused: true }),
          nodeRun("call", "succeeded", 5, 6),
        ]),
    }),
  );

  const step = await screen.findByRole("region", { name: "call adımı" });
  expect(await within(step).findByRole("region", { name: "Girdi" })).toHaveTextContent(
    '"order": 7',
  );
  const timeline = screen.getByRole("region", { name: "Zaman çizelgesi" });
  expect(within(timeline).getByRole("button", { name: /call/ })).toHaveTextContent("En yavaş");

  await user.click(within(timeline).getByRole("button", { name: /after/ }));
  await screen.findByRole("region", { name: "after adımı" });
  expect(screen.queryByRole("button", { name: "Bu adımdan çalıştır" })).not.toBeInTheDocument();

  await user.click(within(timeline).getByRole("button", { name: /call/ }));
  await user.click(screen.getByRole("button", { name: "Bu adımdan çalıştır" }));
  expect(await screen.findByText("Önceki sonuç kullanıldı")).toBeVisible();
  expect(router.state.location.pathname).toBe("/w/ops/executions/e2");
  const sent = requests.find((request) => request.url.endsWith("/replay"));
  expect(await sent?.json()).toEqual({ node_id: "call" });
  expect(screen.getByRole("link", { name: "Önceki bir çalıştırmanın" })).toHaveAttribute(
    "href",
    "/w/ops/executions/e1",
  );

  await user.selectOptions(screen.getByLabelText("Karşılaştır"), "Kaynak çalıştırma");
  expect(router.state.location.pathname).toBe("/w/ops/executions/e1/compare/e2");
});

test("retry and replay from the start; a refused request is explained", async () => {
  const { user, requests } = await openApp(
    "/w/ops/executions/e1",
    server({
      [`POST ${RUNS}/e1/retry`]: () => ok(execution("e1", "running"), 202),
      [`POST ${RUNS}/e1/replay`]: () => failure(409, "execution.not_finished"),
    }),
  );
  await user.click(await screen.findByRole("button", { name: "Kaldığı yerden dene" }));
  await waitFor(() => {
    expect(requests.some((request) => request.url.endsWith("/retry"))).toBe(true);
  });
  await user.click(screen.getByRole("button", { name: "Baştan çalıştır" }));
  expect(await screen.findByRole("alert")).toHaveTextContent("henüz bitmedi");
  const sent = requests.find((request) => request.url.endsWith("/replay"));
  expect(await sent?.json()).toEqual({ node_id: "start" });
});

test("a viewer can inspect but not run", async () => {
  await openApp("/w/ops/executions/e1", server({}, "viewer"));
  await screen.findByRole("region", { name: "call adımı" });
  expect(screen.queryByRole("button", { name: /dene|çalıştır$/i })).not.toBeInTheDocument();
});

test("a comparison names what changed and shows the values", async () => {
  const side = (status: string, seconds: number, reused = false) => ({
    status,
    attempt: 1,
    reused,
    duration_seconds: seconds,
  });
  const { user } = await openApp(
    "/w/ops/executions/e1/compare/e2",
    server({
      [`GET ${RUNS}/e1/diff/e2`]: () =>
        ok({
          left: execution("e1", "failed"),
          right: execution("e2", "succeeded"),
          nodes: [
            {
              node_id: "start",
              left: side("succeeded", 1),
              right: side("succeeded", 1, true),
              changed: [],
            },
            {
              node_id: "call",
              left: side("failed", 3),
              right: side("succeeded", 1),
              changed: ["status", "output"],
            },
          ],
        }),
      [`GET ${RUNS}/e2/nodes/call`]: () =>
        ok([
          nodeRun("call", "succeeded", 5, 6, {
            input: { items: [{ order: 7 }] },
            output: { ports: { main: [{ total: 42 }] } },
          }),
        ]),
    }),
  );

  expect(await screen.findByText("2 adımdan 1 tanesi farklı.")).toBeVisible();
  expect(screen.getByRole("row", { name: /^start/ })).toHaveTextContent("Aynı");
  const row = screen.getByRole("row", { name: /^call/ });
  expect(row).toHaveTextContent("Durum, Çıktı");
  expect(row).toHaveTextContent("−2 sn");

  await user.click(within(row).getByRole("button", { name: "call" }));
  const changes = await screen.findByRole("table", { name: "call farkları" });
  expect(within(changes).getByRole("row", { name: /^output/ })).toHaveTextContent('"total":42');
  expect(within(changes).queryByText(/^input/)).not.toBeInTheDocument();
});
