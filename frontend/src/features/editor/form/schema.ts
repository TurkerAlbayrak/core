/** The part of JSON Schema that Pydantic writes for node configs. */
export type Schema = {
  type?: string;
  title?: string;
  description?: string;
  default?: unknown;
  enum?: unknown[];
  $ref?: string;
  $defs?: Record<string, Schema>;
  anyOf?: Schema[];
  properties?: Record<string, Schema>;
  required?: string[];
  additionalProperties?: boolean | Schema;
  patternProperties?: Record<string, Schema>;
  items?: Schema;
  minItems?: number;
  maxItems?: number;
  minProperties?: number;
  minLength?: number;
  maxLength?: number;
  pattern?: string;
  minimum?: number;
  maximum?: number;
  exclusiveMinimum?: number;
  exclusiveMaximum?: number;
};

export type Path = (string | number)[];

/** Follow `$ref` and unwrap `X | null`. Keys next to a `$ref` (default, description) win. */
export function resolve(schema: Schema, root: Schema): { schema: Schema; nullable: boolean } {
  if (schema.$ref !== undefined) {
    const { $ref, ...own } = schema;
    const target = root.$defs?.[$ref.slice("#/$defs/".length)] ?? {};
    return resolve({ ...target, ...own }, root);
  }
  const options = schema.anyOf?.filter((option) => option.type !== "null");
  if (schema.anyOf && options?.length === 1 && options[0]) {
    const { anyOf, ...own } = schema;
    const inner = resolve({ ...options[0], ...own }, root);
    return { schema: inner.schema, nullable: anyOf.length > 1 || inner.nullable };
  }
  return { schema, nullable: false };
}

/** Schema of the values of an object with free keys, or `null` if it is not such an object. */
export function valueSchema(schema: Schema): Schema | null {
  if (schema.type !== "object" || schema.properties) return null;
  const pattern = Object.values(schema.patternProperties ?? {})[0];
  if (pattern) return pattern;
  return typeof schema.additionalProperties === "object" ? schema.additionalProperties : null;
}

export function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}

export type FieldProblem = { path: Path; message: string };

function matches(pattern: string, value: string): boolean {
  try {
    return new RegExp(pattern, "u").test(value);
  } catch {
    return true; // Python-only syntax; the server checks it
  }
}

function typeProblem(type: string | undefined, value: unknown): string | null {
  switch (type) {
    case "string":
      return typeof value === "string" ? null : "Metin olmalı.";
    case "boolean":
      return typeof value === "boolean" ? null : "Evet ya da hayır olmalı.";
    case "number":
      return typeof value === "number" ? null : "Sayı olmalı.";
    case "integer":
      return Number.isInteger(value) ? null : "Tam sayı olmalı.";
    case "array":
      return Array.isArray(value) ? null : "Liste olmalı.";
    case "object":
      return isRecord(value) ? null : "Geçerli bir JSON nesnesi olmalı.";
    default:
      return null;
  }
}

function limitProblem(schema: Schema, value: unknown): string | null {
  if (schema.enum && !schema.enum.includes(value)) return "Listeden bir değer seçin.";
  if (typeof value === "string") {
    if (value.length < (schema.minLength ?? 0)) return "Bu alan zorunlu.";
    if (value.length > (schema.maxLength ?? Infinity))
      return `En fazla ${schema.maxLength ?? ""} karakter olabilir.`;
    if (schema.pattern && !matches(schema.pattern, value)) return "Biçimi geçersiz.";
  }
  if (typeof value === "number") {
    const { minimum, maximum, exclusiveMinimum, exclusiveMaximum } = schema;
    if (minimum !== undefined && value < minimum) return `En az ${minimum} olmalı.`;
    if (maximum !== undefined && value > maximum) return `En fazla ${maximum} olmalı.`;
    if (exclusiveMinimum !== undefined && value <= exclusiveMinimum)
      return `${exclusiveMinimum} değerinden büyük olmalı.`;
    if (exclusiveMaximum !== undefined && value >= exclusiveMaximum)
      return `${exclusiveMaximum} değerinden küçük olmalı.`;
  }
  if (Array.isArray(value)) {
    if (value.length < (schema.minItems ?? 0)) return `En az ${schema.minItems ?? 0} öğe ekleyin.`;
    if (value.length > (schema.maxItems ?? Infinity))
      return `En fazla ${schema.maxItems ?? ""} öğe olabilir.`;
  }
  if (isRecord(value) && Object.keys(value).length < (schema.minProperties ?? 0))
    return `En az ${schema.minProperties ?? 0} satır ekleyin.`;
  return null;
}

/**
 * Check a config before it is sent. Covers what the form can get wrong; the server checks
 * the same schema again, along with rules a schema cannot express.
 */
export function check(raw: Schema, value: unknown, root: Schema, path: Path = []): FieldProblem[] {
  const { schema, nullable } = resolve(raw, root);
  if (value === null && nullable) return [];
  const message = typeProblem(schema.type, value) ?? limitProblem(schema, value);
  if (message) return [{ path, message }];

  if (Array.isArray(value)) {
    const { items } = schema;
    return items ? value.flatMap((item, i) => check(items, item, root, [...path, i])) : [];
  }
  if (!isRecord(value)) return [];
  const values = valueSchema(schema);
  if (values) return Object.keys(value).flatMap((k) => check(values, value[k], root, [...path, k]));
  return Object.entries(schema.properties ?? {}).flatMap(([key, property]) => {
    if (key in value) return check(property, value[key], root, [...path, key]);
    return schema.required?.includes(key)
      ? [{ path: [...path, key], message: "Bu alan zorunlu." }]
      : [];
  });
}
