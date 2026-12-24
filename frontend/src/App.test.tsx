import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter } from "react-router";
import { expect, test } from "vitest";

import { restoreSession } from "./api/session";
import { App } from "./App";
import { failure, mockServer, tokenResponse } from "./test/server";

type Handlers = Parameters<typeof mockServer>[0];

const NO_COOKIE: Handlers = {
  "POST /api/v1/auth/refresh": () => failure(401, "auth.invalid_token"),
};
const SIGNED_IN: Handlers = { "POST /api/v1/auth/refresh": () => tokenResponse("ada") };

async function open(path: string, handlers: Handlers) {
  mockServer(handlers);
  await restoreSession();
  render(
    <MemoryRouter initialEntries={[path]}>
      <App />
    </MemoryRouter>,
  );
  return { user: userEvent.setup() };
}

test("a wrong password is explained on the form", async () => {
  const { user } = await open("/login", {
    ...NO_COOKIE,
    "POST /api/v1/auth/login": () => failure(401, "auth.invalid_credentials"),
  });

  await user.type(screen.getByLabelText("E-posta"), "ada@example.com");
  await user.type(screen.getByLabelText("Parola"), "wrong");
  await user.click(screen.getByRole("button", { name: "Giriş yap" }));

  expect(await screen.findByRole("alert")).toHaveTextContent("E-posta veya parola hatalı.");
});

test("signing out returns to the sign-in page", async () => {
  const { user } = await open("/", {
    ...SIGNED_IN,
    "POST /api/v1/auth/logout": () => new Response(null, { status: 204 }),
  });

  await user.click(await screen.findByRole("button", { name: "Çıkış yap" }));

  expect(await screen.findByRole("heading", { name: "Giriş yap" })).toBeVisible();
});
