import { screen, waitFor, within } from "@testing-library/react";
import { expect, test } from "vitest";

import { me, openApp, SIGNED_IN } from "../../test/app";
import { FakeSocket } from "../../test/live";
import { type Handlers, membership, ok } from "../../test/server";

const BASE = "/api/v1/workspaces/id-ops";

const overview = (succeeded: number, failed: number) => ({
  days: 2,
  workflows: { total: 3, active: 1 },
  executions: {
    total: succeeded + failed + 1,
    succeeded,
    failed,
    cancelled: 0,
    unfinished: 1,
    success_rate: succeeded + failed ? succeeded / (succeeded + failed) : null,
    average_seconds: succeeded ? 2.5 : null,
  },
  daily: [
    { date: "2026-12-27", succeeded: 0, failed: 0 },
    { date: "2026-12-28", succeeded, failed },
  ],
});

const activity = [
  {
    kind: "execution",
    at: "2026-12-28T09:00:00Z",
    workflow_id: "w1",
    workflow_name: "Orders",
    actor: "Ada",
    execution_id: "e1",
    status: "failed",
    trigger_type: "manual",
  },
  {
    kind: "version",
    at: "2026-12-28T08:00:00Z",
    workflow_id: "w1",
    workflow_name: "Orders",
    actor: "Ada",
    number: 4,
  },
];

const server = (handlers: Handlers): Handlers => ({
  ...SIGNED_IN,
  ...me(membership("Ops", "ops")),
  [`GET ${BASE}/activity`]: () => ok(activity),
  ...handlers,
});

const figure = (name: string) => screen.getByText(name).closest("div");

test("shows figures, days and activity that links to the run", async () => {
  await openApp("/w/ops", server({ [`GET ${BASE}/stats/overview`]: () => ok(overview(3, 1)) }));

  await screen.findByText("Başarı oranı");
  expect(figure("Başarı oranı")).toHaveTextContent("%75");
  expect(figure("Ortalama süre")).toHaveTextContent("2,5 sn");
  expect(figure("Çalıştırma")).toHaveTextContent("5");
  expect(screen.getByRole("row", { name: /28 Ara/, hidden: true })).toHaveTextContent(/31$/);

  const [run, version] = within(
    await screen.findByRole("region", { name: "Son aktiviteler" }),
  ).getAllByRole("link");
  expect(run).toHaveAttribute("href", "/w/ops/workflows/w1?run=e1");
  expect(run).toHaveTextContent("Başarısız");
  expect(version).toHaveTextContent("Sürüm 4 kaydedildi");
});

test("a workspace where nothing ran yet has no rates", async () => {
  await openApp("/w/ops", server({ [`GET ${BASE}/stats/overview`]: () => ok(overview(0, 0)) }));

  await screen.findByText("Başarı oranı");
  expect(figure("Başarı oranı")).toHaveTextContent("—");
  expect(figure("Ortalama süre")).toHaveTextContent("—");
});

test("the period can be changed", async () => {
  const { user, requests } = await openApp(
    "/w/ops",
    server({ [`GET ${BASE}/stats/overview`]: () => ok(overview(3, 1)) }),
  );
  await user.selectOptions(await screen.findByLabelText("Dönem"), "30");
  await waitFor(() => {
    expect(requests.some((request) => request.url.includes("days=30"))).toBe(true);
  });
});

test("figures follow executions as they finish", async () => {
  let succeeded = 1;
  await openApp(
    "/w/ops",
    server({ [`GET ${BASE}/stats/overview`]: () => ok(overview(succeeded, 1)) }),
  );
  await screen.findByText("%50");

  succeeded = 4;
  FakeSocket.last.receive({ type: "execution.succeeded", execution_id: "e2", workflow_id: "w1" });
  expect(await screen.findByText("%80", undefined, { timeout: 4000 })).toBeVisible();
});
