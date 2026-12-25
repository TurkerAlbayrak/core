import { type ReactNode, useId, useState } from "react";

import {
  type FieldProblem,
  isRecord,
  type Path,
  resolve,
  type Schema,
  valueSchema,
} from "./schema";
import { formatValue, parseValue, pretty, same, tryJson } from "./values";

type FieldProps = {
  name: string;
  schema: Schema;
  root: Schema;
  value: unknown;
  /** `undefined` removes the value, so the default applies. */
  onChange: (value: unknown) => void;
  path: Path;
  problems: FieldProblem[];
  required?: boolean;
};

const INPUT =
  "w-full min-w-0 rounded-md border border-line bg-surface px-2.5 text-sm aria-invalid:border-danger";
const SMALL_BUTTON =
  "rounded-md border border-line px-2.5 py-1 text-sm text-ink hover:border-accent disabled:opacity-60";
const LONG_TEXT = 2048;

/** A form for a config, generated from the JSON Schema in the node catalog. */
export function ConfigForm({
  schema,
  value,
  onChange,
  problems,
}: {
  schema: Schema;
  value: Record<string, unknown>;
  onChange: (value: Record<string, unknown>) => void;
  problems: FieldProblem[];
}) {
  return (
    <Properties
      {...{ schema, value, onChange, problems }}
      root={schema}
      path={[]}
      empty="Bu adımın ayarı yok."
    />
  );
}

function Properties({
  schema,
  root,
  value,
  onChange,
  path,
  problems,
  empty,
}: {
  schema: Schema;
  root: Schema;
  value: Record<string, unknown>;
  onChange: (value: Record<string, unknown>) => void;
  path: Path;
  problems: FieldProblem[];
  empty?: string;
}) {
  const properties = Object.entries(schema.properties ?? {});
  if (properties.length === 0) return empty ? <p className="text-sm text-muted">{empty}</p> : null;
  return (
    <div className="grid gap-4">
      {properties.map(([key, property]) => (
        <SchemaField
          key={key}
          name={key}
          schema={property}
          root={root}
          value={value[key]}
          required={schema.required?.includes(key) ?? false}
          path={[...path, key]}
          problems={problems}
          onChange={(next) => {
            const entries = Object.entries({ ...value, [key]: next });
            onChange(Object.fromEntries(entries.filter(([, entry]) => entry !== undefined)));
          }}
        />
      ))}
    </div>
  );
}

function SchemaField(props: FieldProps) {
  const { name, path, problems, value, onChange, required = false } = props;
  const id = useId();
  const { schema, nullable } = resolve(props.schema, props.root);
  const label = schema.title ?? name;
  const error = problems.find((p) => p.path.join("/") === path.join("/"))?.message;
  const note = error ?? schema.description;
  const control = {
    id,
    "aria-invalid": error !== undefined,
    "aria-describedby": note ? `${id}-note` : undefined,
  };
  const noteText = note && (
    <p id={`${id}-note`} className={`text-xs ${error ? "text-danger" : "text-muted"}`}>
      {note}
    </p>
  );

  if (schema.type === "boolean" && !nullable) {
    return (
      <div className="grid gap-1">
        <label htmlFor={id} className="flex items-center gap-2 text-sm font-medium">
          <input
            {...control}
            type="checkbox"
            className="size-4 accent-accent"
            checked={(value ?? schema.default) === true}
            onChange={(event) => {
              onChange(event.target.checked);
            }}
          />
          {label}
        </label>
        {noteText}
      </div>
    );
  }

  const values = valueSchema(schema);
  if (schema.type === "array" || values || (schema.type === "object" && schema.properties)) {
    return (
      <fieldset
        className="grid min-w-0 gap-2 border-l-2 border-line pl-3"
        aria-describedby={control["aria-describedby"]}
      >
        <legend className="float-left mb-1 text-sm font-medium">
          {label}
          {required && <Required />}
        </legend>
        {noteText}
        {schema.type === "array" ? (
          <ListControl {...props} schema={schema} />
        ) : values ? (
          <MapControl {...props} schema={values} />
        ) : (
          <Properties
            {...{ schema, root: props.root, path, problems, onChange }}
            value={isRecord(value) ? value : {}}
          />
        )}
      </fieldset>
    );
  }

  return (
    <div className="grid min-w-0 gap-1">
      <label htmlFor={id} className="text-sm font-medium">
        {label}
        {required && <Required />}
      </label>
      <ScalarControl {...{ schema, nullable, required, name, value, onChange, control }} />
      {noteText}
    </div>
  );
}

function Required() {
  return (
    <span className="text-muted" aria-hidden="true">
      {" *"}
    </span>
  );
}

type Control = { id: string; "aria-invalid": boolean; "aria-describedby": string | undefined };

function ScalarControl({
  schema,
  nullable,
  required,
  name,
  value,
  onChange,
  control,
}: Pick<FieldProps, "schema" | "name" | "value" | "onChange"> & {
  nullable: boolean;
  required: boolean;
  control: Control;
}) {
  const fallback = schema.default ?? undefined;
  const placeholder = fallback === undefined ? "" : formatValue(fallback);

  if (schema.enum) {
    const current = value ?? fallback;
    return (
      <select
        {...control}
        className={`h-9 ${INPUT}`}
        value={typeof current === "string" ? current : ""}
        onChange={(event) => {
          onChange(event.target.value || undefined);
        }}
      >
        {(fallback === undefined || !current) && (
          <option value="">{required ? "Seçin…" : "Belirtilmedi"}</option>
        )}
        {schema.enum.map((option) => (
          <option key={String(option)}>{String(option)}</option>
        ))}
      </select>
    );
  }

  if (schema.type === "string") {
    const text = typeof value === "string" ? value : "";
    // Only where `null` means something else than leaving the field empty.
    const canTurnOff = nullable && fallback !== undefined;
    return (
      <>
        <TextControl
          {...control}
          placeholder={placeholder}
          long={(schema.maxLength ?? 0) > LONG_TEXT}
          secret={/password|secret|token/i.test(name)}
          text={text}
          disabled={value === null && canTurnOff}
          onText={(next) => {
            onChange(next === "" ? undefined : next);
          }}
        />
        {canTurnOff && (
          <label className="flex items-center gap-2 text-sm">
            <input
              type="checkbox"
              className="size-4 accent-accent"
              checked={value === null}
              onChange={(event) => {
                onChange(event.target.checked ? null : undefined);
              }}
            />
            Kullanma
          </label>
        )}
      </>
    );
  }

  if (schema.type === "number" || schema.type === "integer") {
    return (
      <DraftControl
        {...control}
        type="number"
        placeholder={placeholder}
        value={value}
        format={(v) => (typeof v === "number" ? String(v) : "")}
        parse={(text) => (text === "" ? undefined : Number(text))}
        onChange={onChange}
      />
    );
  }

  if (schema.type === "object") {
    return (
      <DraftControl
        {...control}
        long
        placeholder="{}"
        value={value}
        format={(v) => (typeof v === "string" ? v : v === undefined ? "" : pretty(v))}
        // Text that is not JSON is kept as it is, and reported because it is not an object.
        parse={(text) => (text.trim() === "" ? undefined : (tryJson(text) ?? text))}
        onChange={onChange}
      />
    );
  }

  return (
    <DraftControl
      {...control}
      long
      placeholder='metin, 42, {"a": 1} ya da {{ $input.id }}'
      value={value}
      format={(v) => (v === undefined ? "" : formatValue(v))}
      parse={parseValue}
      onChange={onChange}
      hint={(text) =>
        /^\s*(\{(?!\{)|\[)/.test(text) && tryJson(text) === undefined
          ? "JSON olarak okunamadı; metin olarak gönderilir."
          : null
      }
    />
  );
}

function TextControl({
  text,
  onText,
  long,
  secret,
  ...control
}: Control & {
  text: string;
  onText: (text: string) => void;
  long: boolean;
  secret: boolean;
  placeholder: string;
  disabled: boolean;
}) {
  if (long) {
    return (
      <textarea
        {...control}
        rows={4}
        spellCheck={false}
        className={`py-2 font-mono ${INPUT}`}
        value={text}
        onChange={(event) => {
          onText(event.target.value);
        }}
      />
    );
  }
  return (
    <input
      {...control}
      type={secret ? "password" : "text"}
      autoComplete={secret ? "new-password" : "off"}
      spellCheck={false}
      className={`h-9 ${INPUT}`}
      value={text}
      onChange={(event) => {
        onText(event.target.value);
      }}
    />
  );
}

/** Keeps the text as typed (`1.`, half a JSON document) while the config gets its meaning. */
function DraftControl({
  value,
  format,
  parse,
  onChange,
  long = false,
  type = "text",
  hint,
  ...control
}: Control & {
  value: unknown;
  format: (value: unknown) => string;
  parse: (text: string) => unknown;
  onChange: (value: unknown) => void;
  long?: boolean;
  type?: string;
  placeholder: string;
  hint?: (text: string) => string | null;
}) {
  const [draft, setDraft] = useState(() => format(value));
  const text = same(parse(draft), value) ? draft : format(value);
  const change = (next: string) => {
    setDraft(next);
    onChange(parse(next));
  };
  const note = hint?.(text);
  return (
    <>
      {long ? (
        <textarea
          {...control}
          rows={Math.min(8, Math.max(2, text.split("\n").length))}
          spellCheck={false}
          className={`py-2 font-mono ${INPUT}`}
          value={text}
          onChange={(event) => {
            change(event.target.value);
          }}
        />
      ) : (
        <input
          {...control}
          type={type}
          step="any"
          className={`h-9 ${INPUT}`}
          value={text}
          onChange={(event) => {
            change(event.target.value);
          }}
        />
      )}
      {note && <p className="text-xs text-muted">{note}</p>}
    </>
  );
}

function ListControl({ name, schema, root, value, onChange, path, problems }: FieldProps) {
  const items = Array.isArray(value) ? (value as unknown[]) : [];
  const item = schema.items ?? {};
  const kind = resolve(item, root).schema;
  const blank = kind.type === "object" ? {} : "";
  return (
    <div className="grid gap-3">
      {items.map((entry, index) => (
        // Items have no identity of their own; every control follows its value.
        <Row
          key={index}
          removeLabel={`${index + 1}. öğeyi sil`}
          onRemove={() => {
            const left = items.toSpliced(index, 1);
            // An empty optional list means the same as none.
            onChange(left.length === 0 && !schema.minItems ? undefined : left);
          }}
        >
          <SchemaField
            name={name}
            schema={{ ...item, title: `${index + 1}.` }}
            root={root}
            value={entry}
            path={[...path, index]}
            problems={problems}
            onChange={(next) => {
              onChange(items.with(index, next === undefined ? "" : next));
            }}
          />
        </Row>
      ))}
      <button
        type="button"
        className={`justify-self-start ${SMALL_BUTTON}`}
        onClick={() => {
          onChange([...items, blank]);
        }}
      >
        Öğe ekle
      </button>
    </div>
  );
}

type Entry = [key: string, value: unknown];

const toObject = (entries: Entry[]) => Object.fromEntries(entries.filter(([key]) => key !== ""));

/** An object with free keys, such as headers. Rows may be incomplete while they are typed. */
function MapControl({ name, schema, root, value, onChange, path, problems }: FieldProps) {
  const current = isRecord(value) ? value : {};
  const [draft, setDraft] = useState<Entry[]>(() => Object.entries(current));
  const entries = same(toObject(draft), current) ? draft : Object.entries(current);
  const change = (next: Entry[]) => {
    setDraft(next);
    const object = toObject(next);
    onChange(Object.keys(object).length === 0 ? undefined : object);
  };
  return (
    <div className="grid gap-3">
      {entries.map(([key, entry], index) => {
        const repeated = key !== "" && entries.findIndex(([other]) => other === key) < index;
        return (
          <Row
            key={index}
            removeLabel={`${key || `${index + 1}. satır`} satırını sil`}
            onRemove={() => {
              change(entries.toSpliced(index, 1));
            }}
          >
            <div className="grid min-w-0 gap-1.5">
              <input
                aria-label={`${index + 1}. anahtar`}
                aria-invalid={repeated}
                placeholder="anahtar"
                spellCheck={false}
                className={`h-9 font-mono ${INPUT}`}
                value={key}
                onChange={(event) => {
                  change(entries.with(index, [event.target.value, entry]));
                }}
              />
              {repeated && <p className="text-xs text-danger">Bu anahtar yukarıda da var.</p>}
              <SchemaField
                name={name}
                schema={{ ...schema, title: "Değer" }}
                root={root}
                value={entry}
                path={[...path, key]}
                problems={problems}
                onChange={(next) => {
                  change(entries.with(index, [key, next === undefined ? "" : next]));
                }}
              />
            </div>
          </Row>
        );
      })}
      <button
        type="button"
        className={`justify-self-start ${SMALL_BUTTON}`}
        onClick={() => {
          setDraft([...entries, ["", ""]]);
        }}
      >
        Satır ekle
      </button>
    </div>
  );
}

function Row({
  children,
  removeLabel,
  onRemove,
}: {
  children: ReactNode;
  removeLabel: string;
  onRemove: () => void;
}) {
  return (
    <div className="grid grid-cols-[minmax(0,1fr)_auto] items-start gap-2">
      {children}
      <button type="button" aria-label={removeLabel} className={SMALL_BUTTON} onClick={onRemove}>
        ×
      </button>
    </div>
  );
}
