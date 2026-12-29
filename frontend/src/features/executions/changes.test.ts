import { expect, test } from "vitest";

import { findChanges } from "./changes";

test("names the path of every value that differs", () => {
  const before = { items: [{ id: 1, total: 10 }, { id: 2 }], config: { url: "a" } };
  const after = { items: [{ id: 1, total: 12 }], config: { url: "a", body: null } };
  expect(findChanges(before, after)).toEqual([
    { path: "items[0].total", before: 10, after: 12 },
    { path: "items[1]", before: { id: 2 }, after: undefined },
    { path: "config.body", before: undefined, after: null },
  ]);
});

test("equal values have no changes, whatever the order of their keys", () => {
  expect(findChanges({ a: 1, b: [2] }, { b: [2], a: 1 })).toEqual([]);
});

test("a list and an object are different values", () => {
  expect(findChanges({ a: [] }, { a: {} })).toEqual([{ path: "a", before: [], after: {} }]);
});

test("stops at the limit", () => {
  expect(findChanges([1, 2, 3], [4, 5, 6], 2)).toHaveLength(2);
});
