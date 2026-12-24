import "./index.css";

import { StrictMode } from "react";
import { createRoot } from "react-dom/client";
import { BrowserRouter } from "react-router";

import { restoreSession } from "./api/session";
import { App } from "./App";
import { applyTheme } from "./lib/theme";

const root = document.getElementById("root");
if (!root) throw new Error("index.html has no #root element");

applyTheme();
void restoreSession();

createRoot(root).render(
  <StrictMode>
    <BrowserRouter>
      <App />
    </BrowserRouter>
  </StrictMode>,
);
