import { expect, test } from "vitest";

import type { NodeRun } from "./queries";
import { timeline } from "./timeline";

const at = (seconds: number) => new Date(Date.UTC(2026, 11, 29, 9, 0, seconds)).toISOString();

const run = (id: string, start: number | null, end: number | null, reused = false): NodeRun => ({
  id,
  node_id: id,
  attempt: 1,
  status: "succeeded",
  error: null,
  reused,
  worker_id: null,
  scheduled_at: null,
  started_at: start === null ? null : at(start),
  finished_at: end === null ? null : at(end),
  resume_at: null,
});

test("bars share one axis and the slowest is named", () => {
  const { bars, slowest } = timeline([run("a", 0, 2), run("b", 2, 10)], 0);
  expect(bars.map(({ start, width, seconds }) => [start, width, seconds])).toEqual([
    [0, 20, 2],
    [20, 80, 8],
  ]);
  expect(slowest).toBe("b");
});

test("reused and skipped nodes have no bar and do not stretch the axis", () => {
  const { bars, slowest } = timeline(
    [run("old", 0, 5, true), run("skip", null, 9), run("a", 8, 10)],
    0,
  );
  expect(bars.map(({ start }) => start)).toEqual([null, null, 0]);
  expect(slowest).toBeNull();
});

test("a running node reaches until now", () => {
  const { bars } = timeline([run("a", 0, 5), run("b", 5, null)], Date.parse(at(10)));
  expect(bars[1]).toMatchObject({ start: 50, width: 50, seconds: null });
});
