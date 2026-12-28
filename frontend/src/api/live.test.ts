import { afterEach, beforeEach, expect, test, vi } from "vitest";

import { FakeSocket } from "../test/live";
import { accessToken, failure, mockServer, tokenResponse } from "../test/server";
import { connectLive } from "./live";
import { restoreSession } from "./session";

let serial = 0;
let disconnect = () => undefined as unknown;
const onChange = vi.fn();
const REFRESH = "POST /api/v1/auth/refresh";

beforeEach(async () => {
  serial = 0;
  mockServer({ [REFRESH]: () => tokenResponse("ada", (serial += 1)) });
  await restoreSession();
  vi.useFakeTimers();
  onChange.mockReset();
  disconnect = connectLive("w1", onChange);
  FakeSocket.last.onopen?.();
});

afterEach(() => {
  disconnect();
  vi.useRealTimers();
});

test("authenticates with its first message and passes events on", () => {
  const socket = FakeSocket.last;
  expect(socket.url.href).toBe("ws://localhost:3000/api/v1/workspaces/w1/ws");
  expect(socket.sent).toEqual([{ type: "auth", token: accessToken("ada", 1) }]);

  const event = { type: "node.running", execution_id: "e1", workflow_id: "f1", node_id: "start" };
  socket.receive({ type: "ready" });
  socket.receive(event);
  socket.receive({ type: "resync" });
  expect(onChange.mock.calls).toEqual([[null], [event], [null]]);
});

test("reconnects after a lost connection, waiting longer each time", async () => {
  FakeSocket.last.drop(1006);
  await vi.advanceTimersByTimeAsync(1000);
  expect(FakeSocket.opened).toHaveLength(2);

  FakeSocket.last.drop(1006);
  await vi.advanceTimersByTimeAsync(999);
  expect(FakeSocket.opened).toHaveLength(2);
  await vi.advanceTimersByTimeAsync(1001);
  expect(FakeSocket.opened).toHaveLength(3);
});

test("an expired token is replaced before reconnecting", async () => {
  FakeSocket.last.drop(4401);
  await vi.advanceTimersByTimeAsync(1000);
  FakeSocket.last.onopen?.();
  expect(FakeSocket.opened).toHaveLength(2);
  expect(FakeSocket.last.sent).toEqual([{ type: "auth", token: accessToken("ada", 2) }]);
});

test("gives up when the login has ended or the workspace is gone", async () => {
  FakeSocket.last.drop(4404);
  await vi.advanceTimersByTimeAsync(60_000);
  expect(FakeSocket.opened).toHaveLength(1);

  mockServer({ [REFRESH]: () => failure(401, "auth.invalid_token") });
  FakeSocket.last.drop(4401);
  await vi.advanceTimersByTimeAsync(60_000);
  expect(FakeSocket.opened).toHaveLength(1);
});

test("stays closed once disconnected", async () => {
  disconnect();
  expect(FakeSocket.last.closed).toBe(true);
  FakeSocket.last.drop(1000);
  await vi.advanceTimersByTimeAsync(60_000);
  expect(FakeSocket.opened).toHaveLength(1);
});
