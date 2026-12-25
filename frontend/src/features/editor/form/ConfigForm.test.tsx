import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { useState } from "react";
import { expect, test } from "vitest";

import { CATALOG } from "../../../test/catalog";
import { ConfigForm } from "./ConfigForm";
import { check, type Schema } from "./schema";
import { formatValue, parseValue } from "./values";

type Config = Record<string, unknown>;

/** Render the form of a real node type; returns a reader of the current config. */
function open(type: string, initial: Config = {}) {
  const schema = CATALOG.get(type)?.config_schema as Schema;
  let config = initial;
  function Form() {
    const [value, setValue] = useState(initial);
    config = value;
    return (
      <ConfigForm
        schema={schema}
        value={value}
        onChange={setValue}
        problems={check(schema, value, schema)}
      />
    );
  }
  render(<Form />);
  return { user: userEvent.setup(), config: () => config };
}

test("only what was filled in is written, and defaults are shown", async () => {
  const { user, config } = open("integration.http_request");

  expect(screen.getByLabelText("Method")).toHaveValue("GET");
  expect(screen.getByLabelText("Fail On Error Status")).toBeChecked();
  await user.type(screen.getByLabelText(/^Url/), "https://example.com");
  await user.selectOptions(screen.getByLabelText("Method"), "POST");
  await user.type(screen.getByLabelText("Timeout Seconds"), "2.5");

  expect(config()).toEqual({ url: "https://example.com", method: "POST", timeout_seconds: 2.5 });

  await user.clear(screen.getByLabelText("Timeout Seconds"));
  expect(config()).not.toHaveProperty("timeout_seconds");
});

test("a field with free keys is edited in rows", async () => {
  const { user, config } = open("integration.http_request");
  const headers = within(screen.getByRole("group", { name: "Headers" }));

  await user.click(headers.getByRole("button", { name: "Satır ekle" }));
  await user.type(headers.getByLabelText("1. anahtar"), "Accept");
  await user.type(headers.getByLabelText("Değer"), "text/csv");
  expect(config()).toEqual({ headers: { Accept: "text/csv" } });

  await user.click(headers.getByRole("button", { name: "Accept satırını sil" }));
  expect(config()).toEqual({});
});

test("nested lists of objects are edited in place", async () => {
  const { user, config } = open("logic.switch");
  const rules = within(screen.getByRole("group", { name: /^Rules/ }));

  await user.click(rules.getByRole("button", { name: "Öğe ekle" }));
  await user.type(rules.getByLabelText(/^Port/), "high");
  const conditions = within(rules.getByRole("group", { name: /^Conditions/ }));
  await user.click(conditions.getByRole("button", { name: "Öğe ekle" }));
  await user.type(conditions.getByLabelText(/^Field/), "total");
  await user.selectOptions(conditions.getByLabelText(/^Operator/), "gt");
  await user.type(conditions.getByLabelText("Value"), "100");

  expect(config()).toEqual({
    rules: [{ port: "high", conditions: [{ field: "total", operator: "gt", value: 100 }] }],
  });
});

test("null can be chosen where it differs from leaving the field empty", async () => {
  const { user, config } = open("logic.switch");

  await user.click(screen.getByRole("checkbox", { name: "Kullanma" }));
  expect(config()).toEqual({ fallback_port: null });

  await user.click(screen.getByRole("checkbox", { name: "Kullanma" }));
  expect(config()).toEqual({});
});

test("broken JSON stays in the field and is reported", async () => {
  const { user, config } = open("trigger.manual", { sample_items: [{ id: 1 }] });
  const item = screen.getByLabelText("1.");

  await user.clear(item);
  await user.type(item, '{{"id": 2');
  expect(item).toHaveValue('{"id": 2');
  expect(item).toHaveAccessibleDescription("Geçerli bir JSON nesnesi olmalı.");

  await user.type(item, "}");
  expect(config()).toEqual({ sample_items: [{ id: 2 }] });
});

test.each(["plain text", "{{ $input.id }}", "42", "true", "", 42, null, { a: [1] }])(
  "a value of any type survives as text: %j",
  (value) => {
    expect(parseValue(formatValue(value)) ?? "").toEqual(value ?? "");
  },
);
