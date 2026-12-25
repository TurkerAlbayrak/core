export function same(a: unknown, b: unknown): boolean {
  return JSON.stringify(a) === JSON.stringify(b);
}

export function pretty(value: unknown): string {
  return JSON.stringify(value, null, 2);
}

export function tryJson(text: string): unknown {
  try {
    return JSON.parse(text) as unknown;
  } catch {
    return undefined;
  }
}

/** A value of any type as text: JSON, except that plain text needs no quotes. */
export function formatValue(value: unknown): string {
  return typeof value === "string" && tryJson(value) === undefined ? value : pretty(value);
}

export function parseValue(text: string): unknown {
  if (text === "") return undefined;
  const json = tryJson(text);
  return json === undefined ? text : json;
}
