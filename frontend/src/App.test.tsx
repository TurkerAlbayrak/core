import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter } from "react-router";
import { expect, test } from "vitest";

import { restoreSession } from "./api/session";
import { App } from "./App";
import { failure, membership, mockServer, ok, tokenResponse } from "./test/server";

type Handlers = Parameters<typeof mockServer>[0];

const OPS = membership("Ops", "ops");
const DATA = membership("Data", "data");
const NO_COOKIE: Handlers = {
  "POST /api/v1/auth/refresh": () => failure(401, "auth.invalid_token"),
};
const SIGNED_IN: Handlers = { "POST /api/v1/auth/refresh": () => tokenResponse("ada") };

const me = (...memberships: unknown[]): Handlers => ({
  "GET /api/v1/me": () =>
    ok({ id: "ada", email: "ada@example.com", display_name: "Ada", memberships }),
});

async function open(path: string, handlers: Handlers) {
  const requests = mockServer(handlers);
  await restoreSession();
  const { unmount } = render(
    <MemoryRouter initialEntries={[path]}>
      <App />
    </MemoryRouter>,
  );
  return { requests, unmount, user: userEvent.setup() };
}

test("signing in leads back to the page that was asked for", async () => {
  const { user } = await open("/w/data", {
    ...NO_COOKIE,
    ...me(OPS, DATA),
    "POST /api/v1/auth/login": () => tokenResponse("ada"),
  });

  await user.type(screen.getByLabelText("E-posta"), "ada@example.com");
  await user.type(screen.getByLabelText("Parola"), "correct horse");
  await user.click(screen.getByRole("button", { name: "Giriş yap" }));

  expect(await screen.findByRole("heading", { name: "Data" })).toBeVisible();
});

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

test("a new user registers, creates a workspace and lands in it", async () => {
  const memberships: unknown[] = [];
  const { user, requests } = await open("/register", {
    ...NO_COOKIE,
    "POST /api/v1/auth/register": () => ok({ id: "ada" }, 201),
    "POST /api/v1/auth/login": () => tokenResponse("ada"),
    "GET /api/v1/me": () =>
      ok({ id: "ada", email: "ada@example.com", display_name: "Ada", memberships }),
    "POST /api/v1/workspaces": () => {
      memberships.push(OPS);
      return ok(OPS, 201);
    },
  });

  await user.type(screen.getByLabelText("Ad soyad"), "Ada");
  await user.type(screen.getByLabelText("E-posta"), "ada@example.com");
  await user.type(screen.getByLabelText("Parola"), "correct horse");
  await user.click(screen.getByRole("button", { name: "Hesap oluştur" }));
  await user.type(await screen.findByLabelText("Ad"), "Ops");
  await user.click(screen.getByRole("button", { name: "Workspace oluştur" }));

  expect(await screen.findByRole("heading", { name: "Ops" })).toBeVisible();
  const create = requests.find((r) => r.method === "POST" && r.url.endsWith("/workspaces"));
  expect(await create?.json()).toEqual({ name: "Ops" });
});

test("a field the server refuses is marked", async () => {
  const { user } = await open("/workspaces/new", {
    ...SIGNED_IN,
    ...me(),
    "POST /api/v1/workspaces": () =>
      failure(422, "request.validation_failed", [
        { loc: ["body", "name"], type: "string_too_short", message: "too short" },
      ]),
  });

  await user.type(await screen.findByLabelText("Ad"), " ");
  await user.click(screen.getByRole("button", { name: "Workspace oluştur" }));

  await screen.findByRole("alert");
  expect(screen.getByLabelText("Ad")).toHaveAccessibleDescription("Çok kısa.");
});

test("switching the workspace is remembered for the next visit", async () => {
  const handlers = { ...SIGNED_IN, ...me(OPS, DATA) };
  const { user, unmount } = await open("/", handlers);
  await screen.findByRole("heading", { name: "Ops" });

  await user.selectOptions(screen.getByLabelText("Workspace"), "Data");
  await screen.findByRole("heading", { name: "Data" });

  unmount();
  await open("/", handlers);
  expect(await screen.findByRole("heading", { name: "Data" })).toBeVisible();
});

test("a workspace the user is not a member of is not found", async () => {
  await open("/w/secret", { ...SIGNED_IN, ...me(OPS) });

  expect(await screen.findByRole("heading", { name: "Workspace bulunamadı" })).toBeVisible();
});

test("signing out returns to the sign-in page", async () => {
  const { user } = await open("/w/ops", {
    ...SIGNED_IN,
    ...me(OPS),
    "POST /api/v1/auth/logout": () => new Response(null, { status: 204 }),
  });

  await user.click(await screen.findByRole("button", { name: "Çıkış yap" }));

  expect(await screen.findByRole("heading", { name: "Giriş yap" })).toBeVisible();
});

test("the theme choice is applied and kept", async () => {
  const { user } = await open("/w/ops", { ...SIGNED_IN, ...me(OPS) });

  await user.click(await screen.findByRole("button", { name: "Koyu tema" }));

  expect(document.documentElement.dataset.theme).toBe("dark");
  expect(localStorage.getItem("flowcore.theme")).toBe("dark");
  expect(screen.getByRole("button", { name: "Açık tema" })).toBeVisible();
});
