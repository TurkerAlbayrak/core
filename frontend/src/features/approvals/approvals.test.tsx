import { screen, waitFor, within } from "@testing-library/react";
import { expect, test } from "vitest";

import { me, openApp, SIGNED_IN } from "../../test/app";
import { FakeSocket } from "../../test/live";
import { failure, type Handlers, membership, ok } from "../../test/server";

const BASE = "/api/v1/workspaces/id-ops";

const approval = (id: string, extra = {}) => ({
  id,
  execution_id: "e1",
  workflow_id: "w1",
  workflow_name: "Orders",
  node_id: "ask",
  attempt: 1,
  status: "pending",
  title: `Pay ${id}?`,
  message: "Supplier: Acme",
  expires_at: null,
  on_timeout: "fail",
  decided_by: null,
  decided_by_name: null,
  comment: null,
  created_at: "2026-12-30T09:00:00Z",
  decided_at: null,
  ...extra,
});

const server = (handlers: Handlers, role = "approver"): Handlers => ({
  ...SIGNED_IN,
  ...me(membership("Ops", "ops", role)),
  ...handlers,
});

test("an approver decides with a comment and the question goes away", async () => {
  let pending = [approval("a1", { expires_at: "2026-12-31T09:00:00Z", on_timeout: "reject" })];
  const { user, requests } = await openApp(
    "/w/ops/approvals",
    server({
      [`GET ${BASE}/approvals`]: () => ok(pending),
      [`POST ${BASE}/approvals/a1/reject`]: () => {
        pending = [];
        return ok(approval("a1", { status: "rejected" }));
      },
    }),
  );

  const card = await screen.findByRole("article", { name: "Pay a1?" });
  expect(card).toHaveTextContent("Supplier: Acme");
  expect(card).toHaveTextContent("Karar verilmezse reddedilmiş sayılır.");
  expect(screen.getByRole("link", { name: /Onaylar/ })).toHaveTextContent("1 bekliyor");

  await user.type(within(card).getByLabelText(/Yorum/), "too expensive");
  await user.click(within(card).getByRole("button", { name: "Reddet" }));

  expect(await screen.findByText("Karar bekleyen bir onay yok.")).toBeInTheDocument();
  expect(screen.getByRole("link", { name: "Onaylar" })).toBeInTheDocument();
  const sent = requests.find(({ method, url }) => method === "POST" && url.includes("/a1/"));
  expect(await sent?.json()).toEqual({ comment: "too expensive" });
});

test("a decision somebody else made first is explained", async () => {
  const { user } = await openApp(
    "/w/ops/approvals",
    server({
      [`GET ${BASE}/approvals`]: () => ok([approval("a1")]),
      [`POST ${BASE}/approvals/a1/approve`]: () => failure(409, "approval.already_decided"),
    }),
  );

  await user.click(await screen.findByRole("button", { name: "Onayla" }));

  expect(await screen.findByRole("alert")).toHaveTextContent("karar zaten verilmiş");
});

test("other roles see the questions without the buttons", async () => {
  await openApp(
    "/w/ops/approvals",
    server({ [`GET ${BASE}/approvals`]: () => ok([approval("a1")]) }, "editor"),
  );

  expect(await screen.findByRole("article", { name: "Pay a1?" })).toBeInTheDocument();
  expect(screen.queryByRole("button", { name: "Onayla" })).not.toBeInTheDocument();
});

test("the history shows who decided what", async () => {
  const { user, requests } = await openApp(
    "/w/ops/approvals",
    server({
      [`GET ${BASE}/approvals`]: ({ url }) =>
        ok(
          url.includes("status=pending")
            ? []
            : [
                approval("a2", {
                  status: "approved",
                  decided_by: "ada",
                  decided_by_name: "Ada",
                  decided_at: "2026-12-30T10:00:00Z",
                  comment: "fine",
                }),
              ],
        ),
    }),
  );

  await user.click(await screen.findByRole("link", { name: "Geçmiş" }));

  const history = await screen.findByRole("list", { name: "Geçmiş onaylar" });
  expect(history).toHaveTextContent(/Pay a2\?.*Onaylandı.*Ada.*fine/);
  expect(requests.at(-1)?.url).toMatch(/status=approved&status=rejected/);
});

test("the menu counts a new question as soon as it is asked", async () => {
  let pending: unknown[] = [];
  await openApp("/w/ops/approvals", server({ [`GET ${BASE}/approvals`]: () => ok(pending) }));
  await screen.findByText("Karar bekleyen bir onay yok.");

  pending = [approval("a1"), approval("a2")];
  FakeSocket.last.receive({ type: "node.waiting", execution_id: "e1", workflow_id: "w1" });

  await waitFor(
    () => {
      expect(screen.getByRole("link", { name: /Onaylar/ })).toHaveTextContent("2 bekliyor");
    },
    { timeout: 4000 },
  );
});

test("a waiting execution can be decided on its own page", async () => {
  const { requests } = await openApp(
    "/w/ops/executions/e1",
    server({
      [`GET ${BASE}/approvals`]: () => ok([approval("a1")]),
      [`GET ${BASE}/executions/e1`]: () =>
        ok({
          id: "e1",
          workflow_id: "w1",
          status: "waiting",
          trigger_type: "manual",
          input: {},
          error: null,
          parent_execution_id: null,
          replay_from_node: null,
          created_at: "2026-12-30T09:00:00Z",
          started_at: "2026-12-30T09:00:00Z",
          finished_at: null,
        }),
      [`GET ${BASE}/executions/e1/nodes`]: () =>
        ok([
          {
            id: "r1",
            node_id: "ask",
            attempt: 1,
            status: "waiting",
            error: null,
            reused: false,
            worker_id: null,
            scheduled_at: "2026-12-30T09:00:00Z",
            started_at: "2026-12-30T09:00:00Z",
            finished_at: null,
            resume_at: null,
          },
        ]),
    }),
  );

  const section = await screen.findByRole("region", { name: "Bekleyen onaylar" });
  expect(within(section).getByRole("button", { name: "Onayla" })).toBeInTheDocument();
  expect(screen.getByRole("status")).toHaveTextContent("Beklemede");
  expect(requests.some(({ url }) => url.includes("execution_id=e1"))).toBe(true);
});
