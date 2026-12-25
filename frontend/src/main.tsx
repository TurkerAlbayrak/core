import "./index.css";

import { StrictMode } from "react";
import { createRoot } from "react-dom/client";
import { createBrowserRouter, RouterProvider } from "react-router";

import { restoreSession } from "./api/session";
import { App } from "./App";
import { applyTheme } from "./lib/theme";

const root = document.getElementById("root");
if (!root) throw new Error("index.html has no #root element");

applyTheme();
void restoreSession();

// A data router: only these can hold back a navigation that would lose unsaved changes.
const router = createBrowserRouter([{ path: "*", element: <App /> }]);

createRoot(root).render(
  <StrictMode>
    <RouterProvider router={router} />
  </StrictMode>,
);
