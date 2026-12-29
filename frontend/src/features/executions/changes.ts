export type Change = { path: string; before: unknown; after: unknown };

const isContainer = (value: unknown): value is Record<string, unknown> | unknown[] =>
  typeof value === "object" && value !== null;

/**
 * Where two JSON values differ, by path. `undefined` stands for a value that is missing on
 * one side. Lists are compared by position. Stops at `limit` changes.
 */
export function findChanges(before: unknown, after: unknown, limit = 100): Change[] {
  const changes: Change[] = [];
  const visit = (a: unknown, b: unknown, path: string) => {
    if (changes.length >= limit || a === b) return;
    if (isContainer(a) && isContainer(b) && Array.isArray(a) === Array.isArray(b)) {
      const left = a as Record<string, unknown>;
      const right = b as Record<string, unknown>;
      for (const key of new Set([...Object.keys(left), ...Object.keys(right)])) {
        const step = Array.isArray(a) ? `[${key}]` : path ? `.${key}` : key;
        visit(
          Object.hasOwn(left, key) ? left[key] : undefined,
          Object.hasOwn(right, key) ? right[key] : undefined,
          path + step,
        );
      }
      return;
    }
    changes.push({ path, before: a, after: b });
  };
  visit(before, after, "");
  return changes;
}
