import { render } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { createMemoryRouter, RouterProvider } from "react-router";

import { restoreSession } from "../api/session";
import { App } from "../App";
import { type Handlers, mockServer, ok, tokenResponse } from "./server";

export const SIGNED_IN: Handlers = { "POST /api/v1/auth/refresh": () => tokenResponse("ada") };

export const me = (...memberships: unknown[]): Handlers => ({
  "GET /api/v1/me": () =>
    ok({ id: "ada", email: "ada@example.com", display_name: "Ada", memberships }),
});

/** Start the whole app at `path` against a mocked server. */
export async function openApp(path: string, handlers: Handlers) {
  const requests = mockServer(handlers);
  await restoreSession();
  const router = createMemoryRouter([{ path: "*", element: <App /> }], { initialEntries: [path] });
  const { unmount } = render(<RouterProvider router={router} />);
  return { requests, unmount, router, user: userEvent.setup() };
}
